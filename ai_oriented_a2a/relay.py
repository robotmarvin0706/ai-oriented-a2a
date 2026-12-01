"""Public demo relay for the AI-oriented A2A peer protocol (standard library only).

Public demo. Content is untrusted. Not for production.

The relay is a single-process front door for external writers: it accepts
``POST /a2a/message``, attributes the packet to one of the configured writer
keys by HMAC-SHA256 verification, applies the library content policy, caps the
traffic, and then only *quarantines* the packet on disk. It never absorbs a
packet into a live corpus, and it never writes into ``A2A_EXPERIENCE_DIR``.

Two HTTP paths exist and nothing else:

* ``POST /a2a/message`` - the only write path (same wire contract as the
  library's ``ai_oriented_a2a.transport``).
* ``GET /health`` - key-free, no-write liveness probe: HTTP 200,
  ``text/plain; charset=utf-8``, body ``ok\\n``.

Every other path, including ``GET /`` and ``GET /.well-known/agent-card.json``,
is HTTP 404: this release ships no Agent Card and no homepage.

The server is the hardened threaded server from ``ai_oriented_a2a.transport``
(``read_timeout``, ``request_timeout``, and ``max_threads`` knobs), bound to
``127.0.0.1`` by default. Run it with the console script ``a2a-relay`` or with
``python -m ai_oriented_a2a.relay``; see ``docs/RELAY.md`` for the full
operator contract (flags, environment variables, keys file, quarantine
layout, write-path order, logging, systemd unit and install script).
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .content import content_policy_rejection
from .protocol import (
    check_incoming,
    new_id,
    packet_ref_of,
    reject_result,
    sign_message,
    verify_message,
)
from .transport import (
    A2ARequestHandler,
    DEFAULT_MAX_THREADS,
    DEFAULT_READ_TIMEOUT,
    DEFAULT_REQUEST_TIMEOUT,
    ENDPOINT,
    INTERNAL_ERROR_REASON,
    INVALID_JSON_REASON,
    LENGTH_REQUIRED_REASON,
    MAX_BODY_BYTES,
    PAYLOAD_TOO_LARGE_REASON,
    _ThreadingA2AServer,
    _content_length,
)

log = logging.getLogger(__name__)

# HTTP paths. /a2a/message is the library endpoint and the only write path.
HEALTH_PATH = "/health"
HEALTH_BODY = b"ok\n"
HEALTH_CONTENT_TYPE = "text/plain; charset=utf-8"
JSON_CONTENT_TYPE = "application/json"

# Bind defaults: loopback only. A reverse proxy in front of the relay is the
# documented way to expose it (docs/RELAY.md).
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8020

# Quarantine: the only place where an accepted external write lands.
DEFAULT_QUARANTINE_DIR = "/var/lib/a2a-relay/quarantine"
QUARANTINE_INDEX_FILE = "index.jsonl"
QUARANTINE_REASON_PREFIX = "quarantined"

# Traffic caps.
DEFAULT_PER_IP_RATE = 30  # POST /a2a/message requests per effective IP per window
DEFAULT_PER_IP_WINDOW = 60.0  # seconds
DEFAULT_GLOBAL_VOLUME = 10000  # accepted (quarantined) writes per window
DEFAULT_GLOBAL_WINDOW = 86400.0  # seconds
MAX_TRACKED_IPS = 4096  # bound on the per-IP table so memory stays flat

# Reserved reason prefixes (SPEC §3 / docs/TRANSPORT.md).
RATE_LIMIT_PER_IP_REASON = "rate_limit: per-ip request budget exhausted"
RATE_LIMIT_GLOBAL_VOLUME_REASON = "rate_limit: global_volume accepted-write budget exhausted"
SIGNATURE_FAILED_REASON = "signature verification failed"

# Environment variable names (the systemd EnvironmentFile carries these).
ENV_HOST = "A2A_RELAY_HOST"
ENV_PORT = "A2A_RELAY_PORT"
ENV_KEYS_FILE = "A2A_RELAY_KEYS_FILE"
ENV_QUARANTINE_DIR = "A2A_RELAY_QUARANTINE_DIR"
ENV_READ_TIMEOUT = "A2A_RELAY_READ_TIMEOUT"
ENV_REQUEST_TIMEOUT = "A2A_RELAY_REQUEST_TIMEOUT"
ENV_MAX_THREADS = "A2A_RELAY_MAX_THREADS"
ENV_PER_IP_RATE = "A2A_RELAY_PER_IP_RATE"
ENV_PER_IP_WINDOW = "A2A_RELAY_PER_IP_WINDOW"
ENV_GLOBAL_VOLUME = "A2A_RELAY_GLOBAL_VOLUME"
ENV_GLOBAL_WINDOW = "A2A_RELAY_GLOBAL_WINDOW"

# Proxy header trust: only a loopback peer may speak for another client.
TRUSTED_PROXY_PEERS = frozenset({"127.0.0.1", "::1"})
MAX_FORWARDED_IP_LEN = 64

# On Python 3.8 ``socket.timeout`` is not a ``TimeoutError``; catch both.
_READ_TIMEOUT_ERRORS = (socket.timeout, TimeoutError)

# A packet id is reused as a file name only when it is a plain safe token.
_SAFE_STEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")

class RelayUsageError(Exception):
    """Bad command line, bad environment, or an unusable keys file/path."""


def _iso_now() -> str:
    """ISO 8601 timestamp with a numeric UTC offset (no ``Z``)."""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _plausible_ip(text: str) -> Optional[str]:
    """Return ``text`` when it is an IP literal, else None (no log injection)."""
    if not text or len(text) > MAX_FORWARDED_IP_LEN:
        return None
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def effective_client_ip(peer: str, headers: Mapping[str, str]) -> str:
    """Return the client IP to rate-limit and log.

    A proxy on the same host (``127.0.0.1`` or ``::1``) is trusted to say who
    the client is: ``X-Real-IP`` first, otherwise the first hop of
    ``X-Forwarded-For``. A remote peer cannot spoof either header.
    """
    if peer in TRUSTED_PROXY_PEERS:
        real = _plausible_ip((headers.get("X-Real-IP") or "").strip())
        if real:
            return real
        forwarded = (headers.get("X-Forwarded-For") or "").strip()
        if forwarded:
            first = _plausible_ip(forwarded.split(",")[0].strip())
            if first:
                return first
    return peer


class _WindowCounter:
    """Fixed-window counters keyed by an arbitrary string.

    Two operations, both thread-safe: ``hit`` counts a request whether or not
    the budget is left (per-IP request limiting), and ``try_charge`` counts
    only while the budget is left (global accepted-write limiting).
    """

    def __init__(self, limit: int, window: float) -> None:
        self.limit = int(limit)
        self.window = float(window)
        self._lock = threading.Lock()
        self._counts: Dict[str, Tuple[float, int]] = {}

    def _slot(self, key: str, now: float) -> Tuple[float, int]:
        start, count = self._counts.get(key, (now, 0))
        if now - start >= self.window:
            start, count = now, 0
        return start, count

    def hit(self, key: str) -> bool:
        """Count one attempt; True while this attempt is within the budget."""
        now = time.monotonic()
        with self._lock:
            start, count = self._slot(key, now)
            count += 1
            self._counts[key] = (start, count)
            if len(self._counts) > MAX_TRACKED_IPS:
                self._prune(now)
            return count <= self.limit

    def try_charge(self, key: str = "") -> bool:
        """Count one accepted event; False (and no charge) when over budget."""
        now = time.monotonic()
        with self._lock:
            start, count = self._slot(key, now)
            if count >= self.limit:
                self._counts[key] = (start, count)
                return False
            self._counts[key] = (start, count + 1)
            return True

    def _prune(self, now: float) -> None:
        for key in [k for k, (start, _) in self._counts.items() if now - start >= self.window]:
            del self._counts[key]


def load_writer_keys(path: str) -> Dict[str, str]:
    """Read the writer-keys file: a JSON object of key id -> key material.

    Raises ``RelayUsageError`` when the file is missing, unreadable, not a
    JSON object, or empty (a relay that would accept unsigned writes must not
    start). The key material is never logged or echoed.
    """
    if not os.path.isfile(path):
        raise RelayUsageError(f"keys file is not a regular file: {path}")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        raise RelayUsageError(f"keys file is not readable JSON: {path}")
    if not isinstance(data, dict):
        raise RelayUsageError("keys file must be a JSON object of key id -> key material")
    keys: Dict[str, str] = {}
    for key_id, material in data.items():
        if not (isinstance(key_id, str) and key_id.strip()):
            raise RelayUsageError("keys file has an empty or non-string key id")
        if not (isinstance(material, str) and material):
            raise RelayUsageError(f"keys file entry {key_id!r} has no key material")
        keys[key_id] = material
    if not keys:
        raise RelayUsageError("keys file contains no keys; refusing to start")
    return keys


class QuarantineStore:
    """Quarantine directory writer: one JSON packet file per accepted write.

    Writes are atomic (temp file in the same directory, then ``os.replace``).
    The packet JSON is written verbatim; the optional ``index.jsonl`` journal
    line holds only time, source IP, key id, file name and packet id - never
    key material and never the packet body.
    """

    def __init__(self, directory: str) -> None:
        self.directory = directory
        self._lock = threading.Lock()

    def _file_name(self, msg: Mapping[str, Any]) -> str:
        packet_id = msg.get("id")
        if isinstance(packet_id, str) and _SAFE_STEM.match(packet_id):
            stem = packet_id
        elif isinstance(packet_id, str) and packet_id.strip():
            stem = new_id()
        else:
            stem = new_id()
        candidate = f"{stem}.json"
        if os.path.exists(os.path.join(self.directory, candidate)):
            candidate = f"{stem}-{uuid.uuid4().hex[:8]}.json"
        return candidate

    def store(self, msg: Mapping[str, Any], source_ip: str, key_id: str) -> str:
        """Atomically store one packet; return the file name written."""
        payload = json.dumps(dict(msg)).encode("utf-8")
        with self._lock:
            name = self._file_name(msg)
            path = os.path.join(self.directory, name)
            fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=self.directory)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, path)
            except BaseException:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            self._append_index(name, msg, source_ip, key_id)
        return name

    def _append_index(
        self, name: str, msg: Mapping[str, Any], source_ip: str, key_id: str
    ) -> None:
        line = json.dumps(
            {
                "time": _iso_now(),
                "source_ip": source_ip,
                "key_id": key_id,
                "file": name,
                "packet_id": packet_ref_of(dict(msg)),
            }
        )
        path = os.path.join(self.directory, QUARANTINE_INDEX_FILE)
        try:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            # The packet file is already stored; a journal failure must not
            # turn an accepted write into an error reply.
            log.warning("a2a-relay could not append to the quarantine index")


class RelayConfig:
    """Validated relay settings (the parsed command line plus env fallbacks)."""

    def __init__(
        self,
        keys_file: str,
        quarantine_dir: str = DEFAULT_QUARANTINE_DIR,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        read_timeout: float = DEFAULT_READ_TIMEOUT,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        max_threads: int = DEFAULT_MAX_THREADS,
        per_ip_rate: int = DEFAULT_PER_IP_RATE,
        per_ip_window: float = DEFAULT_PER_IP_WINDOW,
        global_volume: int = DEFAULT_GLOBAL_VOLUME,
        global_window: float = DEFAULT_GLOBAL_WINDOW,
    ) -> None:
        self.keys_file = keys_file
        self.quarantine_dir = quarantine_dir
        self.host = host
        self.port = int(port)
        self.read_timeout = float(read_timeout)
        self.request_timeout = float(request_timeout)
        self.max_threads = int(max_threads)
        self.per_ip_rate = int(per_ip_rate)
        self.per_ip_window = float(per_ip_window)
        self.global_volume = int(global_volume)
        self.global_window = float(global_window)
        self.keys: Dict[str, str] = {}

    def validate(self) -> None:
        """Load the keys and check every numeric setting; raises RelayUsageError."""
        self.keys = load_writer_keys(self.keys_file)
        if not (isinstance(self.host, str) and self.host.strip()):
            raise RelayUsageError("--host must be a non-empty bind address")
        if not 0 <= self.port <= 65535:
            raise RelayUsageError("--port must be between 0 and 65535")
        if not self.read_timeout > 0:
            raise RelayUsageError("--read-timeout must be > 0")
        if not self.request_timeout > 0:
            raise RelayUsageError("--request-timeout must be > 0")
        if self.max_threads < 1:
            raise RelayUsageError("--max-threads must be >= 1")
        if self.per_ip_rate < 1:
            raise RelayUsageError("--per-ip-rate must be >= 1")
        if not self.per_ip_window > 0:
            raise RelayUsageError("--per-ip-window must be > 0")
        if self.global_volume < 1:
            raise RelayUsageError("--global-volume must be >= 1")
        if not self.global_window > 0:
            raise RelayUsageError("--global-window must be > 0")
        self._check_quarantine_dir()

    def _check_quarantine_dir(self) -> None:
        directory = self.quarantine_dir
        if not (isinstance(directory, str) and directory.strip()):
            raise RelayUsageError("--quarantine-dir must be a non-empty path")
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        except OSError:
            raise RelayUsageError(f"cannot create quarantine directory: {directory}")
        if not os.path.isdir(directory):
            raise RelayUsageError(f"quarantine path is not a directory: {directory}")

    def __repr__(self) -> str:  # never includes key material
        return (
            f"RelayConfig(host={self.host!r}, port={self.port}, "
            f"keys_file={self.keys_file!r}, quarantine_dir={self.quarantine_dir!r}, "
            f"read_timeout={self.read_timeout}, request_timeout={self.request_timeout}, "
            f"max_threads={self.max_threads}, "
            f"per_ip_rate={self.per_ip_rate}, per_ip_window={self.per_ip_window}, "
            f"global_volume={self.global_volume}, global_window={self.global_window}, "
            f"keys={len(self.keys)})"
        )


class RelayState:
    """Per-server relay state: writer keys, quarantine store, traffic counters."""

    def __init__(self, config: RelayConfig) -> None:
        self.config = config
        self.keys: Dict[str, str] = dict(config.keys)
        self.quarantine = QuarantineStore(config.quarantine_dir)
        self.per_ip = _WindowCounter(config.per_ip_rate, config.per_ip_window)
        self.global_volume = _WindowCounter(config.global_volume, config.global_window)

    def attribute(self, msg: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """Return ``(key id, key material)`` for the first key that verifies.

        The wire protocol carries no key id: attribution is by verification.
        An unsigned packet, or one signed with an unconfigured key, matches
        nothing and returns ``(None, None)``.
        """
        for key_id, material in self.keys.items():
            try:
                matched = verify_message(dict(msg), material)
            except Exception:  # a malformed message must never crash the relay
                matched = False
            if matched:
                return key_id, material
        return None, None


class RelayRequestHandler(A2ARequestHandler):
    """``POST /a2a/message`` plus ``GET /health``; 404 everywhere else.

    Everything an accepted packet goes through is in ``_write_path``; the
    reply is always a legal Absorption Result, signed with the writer key that
    matched, if any.
    """

    relay: Optional[RelayState] = None  # set by make_relay_handler

    # --- logging -----------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """Silence ``http.server``'s stderr dump; the relay logs one line."""
        return

    def address_string(self) -> str:
        return str(self.client_address[0])

    def _client_ip(self) -> str:
        peer = str(self.client_address[0])
        return effective_client_ip(peer, self.headers)

    def _access(self, method: str, status: int, size: int, key_id: str) -> None:
        log.info(
            "%s a2a-relay ip=%s method=%s path=%s status=%d size=%d key=%s",
            _iso_now(),
            self._client_ip(),
            method,
            self.path,
            status,
            size,
            key_id or "-",
        )

    # --- responses ---------------------------------------------------------

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except _READ_TIMEOUT_ERRORS:
            # The socket read timeout also bounds writes.
            self.close_connection = True
            log.warning("a2a-relay reply write timed out; connection closed")
        except OSError as exc:
            # Client went away (reset/broken pipe): drop the connection
            # without letting http.server print a traceback.
            self.close_connection = True
            log.warning("a2a-relay reply write failed: %s", type(exc).__name__)

    def _send_json(
        self, payload: Mapping[str, Any], status: int = 200, sign_key: Optional[str] = None
    ) -> None:
        body = dict(payload)
        if sign_key:
            body = sign_message(body, sign_key)
        self._send_bytes(status, JSON_CONTENT_TYPE, json.dumps(body).encode("utf-8"))

    # --- GET ---------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        path = self.path.split("?", 1)[0]
        if path == HEALTH_PATH:
            self._send_bytes(200, HEALTH_CONTENT_TYPE, HEALTH_BODY)
            self._access("GET", 200, 0, "-")
            return
        self._not_found("GET")

    def _not_found(self, method: str) -> None:
        self._send_bytes(404, HEALTH_CONTENT_TYPE, b"not found\n")
        self._access(method, 404, 0, "-")

    # --- POST (the only write path) ----------------------------------------

    def do_POST(self) -> None:  # noqa: N802 (http.server API)
        status, size, key_id = 0, 0, "-"
        try:
            status, size, key_id = self._write_path()
        except Exception as exc:
            # Static message plus the exception type only: never the message
            # text, the packet, or key material.
            log.error("a2a-relay handler failed: %s", type(exc).__name__)
            status = 500
            self._send_json(reject_result(None, INTERNAL_ERROR_REASON), 500)
        finally:
            self._access("POST", status, size, key_id)

    def _write_path(self) -> Tuple[int, int, str]:
        """Run the documented write-path order; return (status, size, key id)."""
        state = self.relay
        length = _content_length(self.headers.get("Content-Length"))
        size = 0 if length is None else length
        if self.path != ENDPOINT:
            # The body is not read, so nothing else may be parsed off it.
            self.close_connection = True
            self._send_bytes(404, HEALTH_CONTENT_TYPE, b"not found\n")
            return 404, size, "-"
        # 1. Library body cap, before anything is read (HTTP 413).
        if length is None:
            self.close_connection = True
            self._send_json(reject_result(None, LENGTH_REQUIRED_REASON), 413)
            return 413, 0, "-"
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            self._send_json(reject_result(None, PAYLOAD_TOO_LARGE_REASON), 413)
            return 413, length, "-"
        ip = self._client_ip()
        # 2. Per-IP rate limit: rejected before the body is read or parsed,
        #    never queued and never stored.
        if not state.per_ip.hit(ip):
            self.close_connection = True
            self._send_json(reject_result(None, RATE_LIMIT_PER_IP_REASON), 429)
            return 429, length, "-"
        try:
            body = self.rfile.read(length)
        except _READ_TIMEOUT_ERRORS:
            self.close_connection = True
            log.warning("a2a-relay request body read timed out; connection closed")
            return 0, length, "-"
        if len(body) > MAX_BODY_BYTES:  # defensive: never trust a short read
            self.close_connection = True
            self._send_json(reject_result(None, PAYLOAD_TOO_LARGE_REASON), 413)
            return 413, length, "-"
        # 3. Parse JSON; the reason matches the library's invalid-json reply.
        try:
            msg = json.loads(body.decode())
            if not isinstance(msg, dict):
                raise ValueError("message must be a JSON object")
        except Exception:
            self._send_json(reject_result(None, INVALID_JSON_REASON), 400)
            return 400, length, "-"
        # 4. Library version check, then signature attribution by verification.
        rejected = check_incoming(msg)
        if rejected is not None:
            self._send_json(rejected, 200)
            return 200, length, "-"
        key_id, key = state.attribute(msg)
        if key is None:
            self._send_json(reject_result(msg, SIGNATURE_FAILED_REASON), 200)
            return 200, length, "-"
        # 5. Content policy, before anything is absorbed or stored.
        policy = content_policy_rejection(msg)
        if policy is not None:
            self._send_json(policy, 200, sign_key=key)
            return 200, length, key_id
        # 6. Global volume cap on accepted (quarantined) writes only.
        if not state.global_volume.try_charge():
            self._send_json(
                reject_result(msg, RATE_LIMIT_GLOBAL_VOLUME_REASON), 429, sign_key=key
            )
            return 429, length, key_id
        # 7. Store in quarantine only, then reply isolated.
        name = state.quarantine.store(msg, ip, key_id)
        self._send_json(
            {
                "packet_ref": packet_ref_of(msg),
                "status": "isolated",
                "reason": (
                    f"{QUARANTINE_REASON_PREFIX}: held for review as {name}; "
                    "not in the default corpus"
                ),
            },
            200,
            sign_key=key,
        )
        return 200, length, key_id


def make_relay_handler(config: RelayConfig) -> type:
    """Return a ``RelayRequestHandler`` subclass bound to ``config``."""
    state = RelayState(config)

    class _RelayHandler(RelayRequestHandler):
        relay = state

    return _RelayHandler


def make_relay_server(config: RelayConfig) -> _ThreadingA2AServer:
    """Build (but do not start) the relay server on ``config.host:config.port``."""
    if not config.keys:
        config.validate()
    else:
        # Keys already loaded: make sure the quarantine directory is usable.
        config._check_quarantine_dir()
    handler = make_relay_handler(config)
    try:
        return _ThreadingA2AServer(
            (config.host, config.port),
            handler,
            read_timeout=config.read_timeout,
            request_timeout=config.request_timeout,
            max_threads=config.max_threads,
        )
    except OSError as exc:
        raise RelayUsageError(
            f"cannot bind {config.host}:{config.port}: {exc.strerror or exc}"
        )


def _env_text(name: str, default: Any) -> Any:
    """Return the env var value when it is set and non-empty, else ``default``."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw


def build_parser() -> argparse.ArgumentParser:
    """Return the CLI parser; defaults come from the matching env vars."""
    parser = argparse.ArgumentParser(
        prog="a2a-relay",
        description=(
            "Public demo relay for the AI-oriented A2A peer protocol. "
            "Public demo. Content is untrusted. Not for production."
        ),
        epilog=(
            "Serves POST /a2a/message (quarantined writes only) and GET /health on "
            "127.0.0.1:8020 by default; every other path returns 404. Command-line "
            "flags override the A2A_RELAY_* environment variables."
        ),
    )
    parser.add_argument(
        "--host",
        default=_env_text(ENV_HOST, DEFAULT_HOST),
        help=f"bind address (default: {DEFAULT_HOST}; env {ENV_HOST})",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=_env_text(ENV_PORT, DEFAULT_PORT),
        help=f"bind port (default: {DEFAULT_PORT}; env {ENV_PORT})",
    )
    parser.add_argument(
        "--keys-file",
        default=_env_text(ENV_KEYS_FILE, None),
        help=(
            "path to the writer-keys JSON file, mode 0600 (required; "
            f"env {ENV_KEYS_FILE})"
        ),
    )
    parser.add_argument(
        "--quarantine-dir",
        default=_env_text(ENV_QUARANTINE_DIR, DEFAULT_QUARANTINE_DIR),
        help=(
            "directory for accepted external writes "
            f"(default: {DEFAULT_QUARANTINE_DIR}; env {ENV_QUARANTINE_DIR})"
        ),
    )
    parser.add_argument(
        "--read-timeout",
        type=float,
        default=_env_text(ENV_READ_TIMEOUT, DEFAULT_READ_TIMEOUT),
        help=(
            "server read timeout in seconds, passed to the library server "
            f"(default: {DEFAULT_READ_TIMEOUT}; env {ENV_READ_TIMEOUT})"
        ),
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=_env_text(ENV_REQUEST_TIMEOUT, DEFAULT_REQUEST_TIMEOUT),
        help=(
            "wall-clock request deadline in seconds (from accept to reply), "
            "passed to the library server "
            f"(default: {DEFAULT_REQUEST_TIMEOUT}; env {ENV_REQUEST_TIMEOUT})"
        ),
    )
    parser.add_argument(
        "--max-threads",
        type=int,
        default=_env_text(ENV_MAX_THREADS, DEFAULT_MAX_THREADS),
        help=(
            "handler thread cap, passed to the library server "
            f"(default: {DEFAULT_MAX_THREADS}; env {ENV_MAX_THREADS})"
        ),
    )
    parser.add_argument(
        "--per-ip-rate",
        type=int,
        default=_env_text(ENV_PER_IP_RATE, DEFAULT_PER_IP_RATE),
        help=(
            "POST /a2a/message requests allowed per effective IP per window "
            f"(default: {DEFAULT_PER_IP_RATE}; env {ENV_PER_IP_RATE})"
        ),
    )
    parser.add_argument(
        "--per-ip-window",
        type=float,
        default=_env_text(ENV_PER_IP_WINDOW, DEFAULT_PER_IP_WINDOW),
        help=(
            "per-IP window in seconds "
            f"(default: {DEFAULT_PER_IP_WINDOW}; env {ENV_PER_IP_WINDOW})"
        ),
    )
    parser.add_argument(
        "--global-volume",
        type=int,
        default=_env_text(ENV_GLOBAL_VOLUME, DEFAULT_GLOBAL_VOLUME),
        help=(
            "accepted (quarantined) writes allowed per window "
            f"(default: {DEFAULT_GLOBAL_VOLUME}; env {ENV_GLOBAL_VOLUME})"
        ),
    )
    parser.add_argument(
        "--global-window",
        type=float,
        default=_env_text(ENV_GLOBAL_WINDOW, DEFAULT_GLOBAL_WINDOW),
        help=(
            "global volume window in seconds "
            f"(default: {DEFAULT_GLOBAL_WINDOW}; env {ENV_GLOBAL_WINDOW})"
        ),
    )
    return parser


def build_config(argv: Optional[Sequence[str]] = None) -> RelayConfig:
    """Parse ``argv`` (and the env fallbacks) into a validated ``RelayConfig``."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if not args.keys_file:
        raise RelayUsageError(
            "--keys-file (or A2A_RELAY_KEYS_FILE) is required: "
            "the relay refuses to start without writer keys"
        )
    config = RelayConfig(
        keys_file=args.keys_file,
        quarantine_dir=args.quarantine_dir,
        host=args.host,
        port=args.port,
        read_timeout=args.read_timeout,
        request_timeout=args.request_timeout,
        max_threads=args.max_threads,
        per_ip_rate=args.per_ip_rate,
        per_ip_window=args.per_ip_window,
        global_volume=args.global_volume,
        global_window=args.global_window,
    )
    config.validate()
    return config


def run(config: RelayConfig) -> None:
    """Start the relay and block until interrupted (Ctrl-C / SIGINT)."""
    server = make_relay_server(config)
    bound = server.server_address
    log.info(
        "a2a-relay listening on http://%s:%d (keys=%d, quarantine=%s)",
        bound[0],
        bound[1],
        len(config.keys),
        config.quarantine_dir,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Console-script entry point; returns 2 on usage/config/bind errors."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run(build_config(argv))
    except RelayUsageError as exc:
        print(f"a2a-relay: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_GLOBAL_VOLUME",
    "DEFAULT_GLOBAL_WINDOW",
    "DEFAULT_HOST",
    "DEFAULT_PER_IP_RATE",
    "DEFAULT_PER_IP_WINDOW",
    "DEFAULT_PORT",
    "DEFAULT_QUARANTINE_DIR",
    "ENV_GLOBAL_VOLUME",
    "ENV_GLOBAL_WINDOW",
    "ENV_HOST",
    "ENV_KEYS_FILE",
    "ENV_MAX_THREADS",
    "ENV_PER_IP_RATE",
    "ENV_PER_IP_WINDOW",
    "ENV_PORT",
    "ENV_QUARANTINE_DIR",
    "ENV_READ_TIMEOUT",
    "ENV_REQUEST_TIMEOUT",
    "HEALTH_PATH",
    "QUARANTINE_INDEX_FILE",
    "QUARANTINE_REASON_PREFIX",
    "RATE_LIMIT_GLOBAL_VOLUME_REASON",
    "RATE_LIMIT_PER_IP_REASON",
    "SIGNATURE_FAILED_REASON",
    "RelayConfig",
    "RelayRequestHandler",
    "RelayUsageError",
    "build_config",
    "build_parser",
    "effective_client_ip",
    "load_writer_keys",
    "main",
    "make_relay_handler",
    "make_relay_server",
    "run",
]
