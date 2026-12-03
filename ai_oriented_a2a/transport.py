"""Minimal HTTP binding for AI-oriented A2A v0.4 (standard library only).

Import it explicitly; it is not re-exported from the top-level package, so
``import ai_oriented_a2a`` does not load ``http.server`` or ``urllib``::

    from ai_oriented_a2a.transport import send_message, make_server, serve

Client: ``send_message(url, message, *, timeout=30.0, sign_key=None,
add_replay_fields=False, ed25519_private_key=None)`` POSTs one message to
``url + "/a2a/message"`` and returns the peer's JSON reply.

Signing stays HMAC-SHA256 by default (``sign_key``); the optional Ed25519
path needs the ``ed25519`` extra and is enabled only by passing
``ed25519_private_key`` (client) or ``ed25519_keys`` (server). Passing both an
HMAC key and an Ed25519 key to ``send_message`` raises ``ValueError``: one
message carries one signature. When neither is passed, nothing is signed and
no signature is checked.

Server: subclass ``A2ARequestHandler`` and override ``handle_message``, or
pass a callback to ``make_handler`` / ``make_server`` / ``serve``. The
handler does everything docs/TRANSPORT.md requires before your code runs:
404 for other paths, HTTP 400 + a legal Absorption Result for invalid JSON,
then ``check_incoming`` (version first, optional signature and replay
window). Your callback only sees messages that passed. Its result is passed
through the hard gate (``guard_result``) before it is sent. If
``check_incoming`` or the callback raises, the peer gets HTTP 500 and a legal
rejected Absorption Result with the reason
``internal_error: message handler failed`` (no exception text).

Request bodies are capped at ``MAX_BODY_BYTES``. A missing, invalid, or
too-large ``Content-Length`` gets HTTP 413 and a rejected Absorption Result
whose reason starts with ``payload_too_large:``; the body is not read.

The server has three knobs of its own, all on by default:

* ``read_timeout`` (``DEFAULT_READ_TIMEOUT`` = 15.0 seconds) is the *idle*
  timeout between two successful reads on the accepted socket, so a client
  that goes quiet while sending the request headers or body is cut off.
* ``request_timeout`` (``DEFAULT_REQUEST_TIMEOUT`` = 15.0 seconds) is a
  wall-clock deadline that starts when the connection is accepted and covers
  the whole request: header read, body read, and the reply write. A client
  that keeps trickling bytes just fast enough to reset the idle timer is still
  cut off when the deadline expires.
* ``max_threads`` (``DEFAULT_MAX_THREADS`` = 32) caps the handler threads
  actually running.

``DEFAULT_TIMEOUT`` (30.0 seconds) is a different knob: it is the *client*
timeout of ``send_message``, independent of both server limits. All three
server knobs are keyword-only arguments of ``make_server`` and ``serve``.
When ``max_threads`` handler threads are already running, an arriving
connection is dropped: its socket is closed and no thread is started for it
(the accept loop does not wait for a free slot). The listen backlog
(``LISTEN_BACKLOG``, 128) is only the kernel accept queue and is not the thread
cap.

The replay window state is one ``ReplayCache`` (seen set + lock) per handler
class, shared by every request thread of the server. ``make_handler`` injects
a fresh one; it is never per request instance, because
``BaseHTTPRequestHandler`` builds a new instance for each request.

The package does not decide absorption: the host's callback does. Packet
``content`` is untrusted data (SPEC §2.1): a callback SHOULD reply with
``ai_oriented_a2a.content_policy_rejection(msg)`` when it is not None, and
MUST wrap content with ``wrap_untrusted`` before any ``prompt_injection``.
"""

from __future__ import annotations

import io
import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Iterable, Optional, Set, Tuple, Union

from .protocol import (
    RESERVED_PACKET_REF,
    ReplayCache,
    check_incoming,
    new_id,
    reject_result,
    sign_message,
)

ENDPOINT = "/a2a/message"
DEFAULT_TIMEOUT = 30.0  # CLIENT timeout of send_message; docs/TRANSPORT.md: clients SHOULD use >= 30 s
DEFAULT_READ_TIMEOUT = 15.0  # SERVER idle read timeout between successful reads
DEFAULT_REQUEST_TIMEOUT = 15.0  # SERVER wall-clock deadline per request, from accept to reply
DEFAULT_MAX_THREADS = 32  # max concurrent handler threads; extra connections are dropped
INTERNAL_ERROR_REASON = "internal_error: message handler failed"
INVALID_JSON_REASON = "invalid json"
MAX_BODY_BYTES = 1_048_576
PAYLOAD_TOO_LARGE_REASON = f"payload_too_large: request body exceeds {MAX_BODY_BYTES} bytes"
LENGTH_REQUIRED_REASON = "payload_too_large: missing or invalid Content-Length"
LISTEN_BACKLOG = 128  # socketserver's default of 5 resets bursts of concurrent peers

# Guards the lazy creation of a handler class's ReplayCache.
_CACHE_INIT_LOCK = threading.Lock()

Message = Dict[str, Any]
MessageHandler = Callable[[Message], Message]

log = logging.getLogger(__name__)

# On Python 3.8 ``socket.timeout`` is not a ``TimeoutError``; catch both.
_READ_TIMEOUT_ERRORS = (socket.timeout, TimeoutError)


class TransportError(Exception):
    """Network failure, timeout, or a reply body that is not a JSON object."""


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects instead of following them.

    urllib follows 301/302 only for GET, but a 303 turns a POST into a GET and
    returns the new body: a peer could point the client at an internal URL and
    the client would hand its body back, bypassing ``A2A_ALLOWED_PEERS``.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def send_message(
    url: str,
    message: Message,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    sign_key: Optional[str] = None,
    add_replay_fields: bool = False,
    ed25519_private_key: Optional[str] = None,
) -> Message:
    """POST ``message`` to ``url`` + ``/a2a/message`` and return the JSON reply.

    ``add_replay_fields`` attaches a fresh ``nonce`` and the current integer
    ``timestamp`` (needed when the peer has a replay window enabled).
    ``sign_key`` signs the message last (HMAC-SHA256 over canonical JSON).
    ``ed25519_private_key`` (keyword-only, needs the ``ed25519`` extra) instead
    signs the message last with RFC 8032 Ed25519 via ``sign_ed25519``; it signs
    after the replay fields are attached, in the same position as ``sign_key``.
    Passing both ``sign_key`` and ``ed25519_private_key`` raises ``ValueError``.
    An Ed25519 reply from the peer is not verified here; that is the caller's
    job, exactly as it already is for HMAC replies.

    An HTTP error status whose body is a JSON object (for example the 400
    ``invalid json`` Absorption Result) is returned like a normal reply.
    Raises TransportError on network errors, timeouts, or a non-JSON body.
    The reply is not validated; a peer's ``rejected`` result is a normal
    return value.
    """
    if sign_key and ed25519_private_key:
        raise ValueError("pass sign_key or ed25519_private_key, not both")
    if add_replay_fields:
        message = dict(message)
        message["nonce"] = new_id("nonce")
        message["timestamp"] = int(time.time())
    if sign_key:
        message = sign_message(message, sign_key)
    elif ed25519_private_key:
        from .ed25519 import sign_ed25519

        message = sign_ed25519(message, ed25519_private_key)
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise TransportError(f"unsupported scheme in {url!r}: only http and https are allowed")
    data = json.dumps(message).encode("utf-8")
    request = urllib.request.Request(
        url.rstrip("/") + ENDPOINT,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _OPENER.open(request, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise TransportError(
                f"peer redirected ({exc.code}) to {exc.headers.get('Location')!r}; redirects are not followed"
            ) from exc
        raw = exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise TransportError(f"cannot reach {url}: {exc}") from exc
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise TransportError("reply body is not JSON") from exc
    if not isinstance(body, dict):
        raise TransportError("reply body is not a JSON object")
    return body


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


def guard_result(result: Message) -> Message:
    """Apply the SPEC §3.1 hard gate to a reply before it is sent.

    ``status=absorbed`` without a non-empty ``effect_summary.note``, or with
    the reserved ``packet_ref`` ``unknown``, becomes a rejected result.
    Anything else (other statuses, acks) is returned unchanged.
    """
    if not isinstance(result, dict) or result.get("status") != "absorbed":
        return result
    if result.get("packet_ref") == RESERVED_PACKET_REF:
        return reject_result(
            result, "reserved packet_ref 'unknown' cannot be used for successful absorption"
        )
    summary = result.get("effect_summary")
    note = summary.get("note") if isinstance(summary, dict) else None
    if not (isinstance(note, str) and note.strip()):
        return reject_result(
            result, "hard-gate violation: absorbed result missing non-empty effect_summary.note"
        )
    return result


def _is_legal_reply(reply: Message) -> bool:
    """True when a handler's return value may be sent as a peer reply.

    SPEC §3.1 requires an Absorption Result after a packet, and TRANSPORT
    promises HTTP 500 with ``internal_error:`` for a handler that returns
    something else. Without this check a callback returning ``None``, a list
    or a bare dict would reach the wire with HTTP 200.
    """
    if not isinstance(reply, dict):
        return False
    if "status" in reply:
        ref = reply.get("packet_ref")
        return reply["status"] in ("absorbed", "rejected", "isolated") and isinstance(ref, str) and bool(ref.strip())
    return reply.get("ack") is True


class A2ARequestHandler(BaseHTTPRequestHandler):
    """``POST /a2a/message`` handler. Override ``handle_message``.

    Configuration is read from class attributes so a subclass (or
    ``make_handler``) can set it: ``sign_key`` enables HMAC-SHA256
    verification and HMAC-signed replies, ``ed25519_keys`` (one trusted
    Ed25519 public key as 64 hex characters, or an iterable of them) enables
    Ed25519 request verification, ``ed25519_private_key`` signs replies with
    Ed25519, ``replay_window`` (seconds) enables the replay window, and
    ``seen_nonces`` is the replay state shared by every request on the
    server: a ``ReplayCache`` (set + lock). ``make_handler`` injects a fresh
    one. A subclass may also assign a bare set; it is wrapped in a
    ``ReplayCache`` (same set object, one lock) on first use. When left as
    ``None`` each handler class gets its own cache on first use; the base
    class never hands one mutable set to every subclass.

    HMAC stays the default: with only ``sign_key`` set, an Ed25519 packet is
    rejected with ``signature verification failed``, and replies are
    HMAC-signed unless ``sign_key`` is unset and ``ed25519_private_key`` is
    set. Both Ed25519 attributes need the optional ``ed25519`` extra.
    """

    sign_key: Optional[str] = None
    ed25519_keys: Optional[Union[str, Iterable[str]]] = None
    ed25519_private_key: Optional[str] = None
    replay_window: Optional[float] = None
    seen_nonces: Optional[Union[ReplayCache, Set[Tuple[str, str]]]] = None

    def handle_message(self, msg: Message) -> Message:
        """Return the reply for a message that passed ``check_incoming``."""
        raise NotImplementedError("override handle_message or use make_handler(on_message)")

    def do_POST(self) -> None:  # noqa: N802 (http.server API)
        if self.path != ENDPOINT:
            self.send_error(404)
            return
        length = _content_length(self.headers.get("Content-Length"))
        if length is None:
            self._reject_payload(LENGTH_REQUIRED_REASON)
            return
        if length > MAX_BODY_BYTES:
            self._reject_payload(PAYLOAD_TOO_LARGE_REASON)
            return
        try:
            body = self.rfile.read(length)
        except _READ_TIMEOUT_ERRORS:
            # Slow client: the server read timeout fired. Drop the connection.
            # The packet bytes are never logged and never echoed back.
            self.close_connection = True
            log.warning("A2A request body read timed out; connection closed")
            return
        if len(body) > MAX_BODY_BYTES:  # defensive: never trust a short read
            self._reject_payload(PAYLOAD_TOO_LARGE_REASON)
            return
        try:
            msg = json.loads(body.decode())
            if not isinstance(msg, dict):
                raise ValueError("message must be a JSON object")
        except Exception:
            self._reply(reject_result(None, INVALID_JSON_REASON), status=400)
            return

        try:
            rejected = check_incoming(
                msg,
                sign_key=self.sign_key,
                replay_window=self.replay_window,
                seen=self._replay_cache() if self.replay_window is not None else None,
                ed25519_keys=self.ed25519_keys,
            )
            reply = rejected if rejected else guard_result(self.handle_message(msg))
            if not _is_legal_reply(reply):
                log.error(
                    "A2A message handler returned %s, not an Absorption Result or ack; replying 500",
                    type(reply).__name__,
                )
                self._reply(reject_result(msg, INTERNAL_ERROR_REASON), status=500)
                return
        except Exception:
            # Log locally; never send exception text, paths, or tracebacks.
            log.exception("A2A message handler failed")
            self._reply(reject_result(msg, INTERNAL_ERROR_REASON), status=500)
            return
        self._reply(reply)

    def _replay_cache(self) -> ReplayCache:
        """Return this handler class's shared ReplayCache, creating it once."""
        cls = type(self)
        cache = cls.seen_nonces
        if isinstance(cache, ReplayCache):
            return cache
        with _CACHE_INIT_LOCK:
            cache = cls.seen_nonces
            if not isinstance(cache, ReplayCache):
                cache = ReplayCache(cache if isinstance(cache, set) else None)
                cls.seen_nonces = cache
            return cache

    def _reject_payload(self, reason: str) -> None:
        # The body was not read; close the connection so leftover bytes are
        # never parsed as a new request.
        self.close_connection = True
        self._reply(reject_result(None, reason), status=413)

    def _reply(self, payload: Message, status: int = 200) -> None:
        if self.sign_key:
            payload = sign_message(payload, self.sign_key)
        elif self.ed25519_private_key:
            from .ed25519 import sign_ed25519

            payload = sign_ed25519(payload, self.ed25519_private_key)
        data = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except _READ_TIMEOUT_ERRORS:
            # The socket read timeout also bounds writes: a stalled peer gets
            # no reply, and the connection is closed instead of retried.
            self.close_connection = True
            log.warning("A2A reply write timed out; connection closed")


def _content_length(raw: Optional[str]) -> Optional[int]:
    """Parse a Content-Length header; None if missing or not a non-negative int."""
    if raw is None:
        return None
    text = raw.strip()
    if not (text.isascii() and text.isdigit()):  # rejects "", "-1", "+1", "1.0", "0x10"
        return None
    try:
        return int(text)
    except ValueError:  # e.g. more digits than int() accepts
        return None


def make_handler(
    on_message: MessageHandler,
    *,
    sign_key: Optional[str] = None,
    replay_window: Optional[float] = None,
    ed25519_keys: Optional[Union[str, Iterable[str]]] = None,
    ed25519_private_key: Optional[str] = None,
) -> type:
    """Return an ``A2ARequestHandler`` subclass that calls ``on_message``.

    Each returned class has its own ``ReplayCache`` (replay set + lock),
    shared by every request the server handles.

    ``sign_key`` (HMAC-SHA256) stays the default signing mode.
    ``ed25519_keys`` and ``ed25519_private_key`` are assigned to the handler
    class the same way and need the optional ``ed25519`` extra:
    ``ed25519_keys`` is one trusted Ed25519 public key (64 hex characters) or
    an iterable of them for request verification, ``ed25519_private_key`` is
    the RFC 8032 seed (64 hex characters) used to sign replies when
    ``sign_key`` is unset.
    """
    callback = on_message

    class _Handler(A2ARequestHandler):
        def handle_message(self, msg: Message) -> Message:
            return callback(msg)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            log.debug("%s - %s", self.address_string(), format % args)

    _Handler.sign_key = sign_key
    _Handler.replay_window = replay_window
    _Handler.ed25519_keys = ed25519_keys
    _Handler.ed25519_private_key = ed25519_private_key
    _Handler.seen_nonces = ReplayCache()
    return _Handler


class _DeadlineSocket:
    """Socket wrapper that enforces a wall-clock deadline on every I/O call.

    ``BaseHTTPRequestHandler`` reads the request headers through ``rfile``,
    which it builds with ``makefile``. To bound the *total* request duration,
    ``makefile`` here builds ``io.SocketIO`` on *this* wrapper (exactly as
    ``socket.socket.makefile`` does in the standard library), so every read and
    write of ``rfile`` / ``wfile`` goes through ``recv`` / ``recv_into`` /
    ``send`` below.

    Before each I/O call the deadline is checked. When it has passed,
    ``socket.timeout`` is raised and the caller's existing timeout handling
    closes the connection without logging or echoing request bytes.
    Otherwise the raw socket timeout is set to
    ``min(read_timeout, time left until the deadline)``: the idle limit still
    applies, and a peer that keeps trickling bytes cannot extend the deadline.
    """

    def __init__(self, sock: Any, deadline: float, read_timeout: float) -> None:
        self._sock = sock
        self._deadline = deadline
        self._read_timeout = read_timeout
        self._io_refs = 0  # open makefile() streams, as in socket.socket
        self._closed = False

    # -- deadline arming ---------------------------------------------------
    def _arm(self) -> None:
        """Set the raw socket timeout for one I/O call or raise ``socket.timeout``."""
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("A2A request deadline expired")
        self._sock.settimeout(min(self._read_timeout, remaining))

    # -- I/O methods used by ``io.SocketIO`` and by the handler -------------
    def recv(self, bufsize: int, flags: int = 0) -> bytes:
        self._arm()
        return self._sock.recv(bufsize, flags)

    def recv_into(self, buffer: Any, nbytes: int = 0, flags: int = 0) -> int:
        self._arm()
        return self._sock.recv_into(buffer, nbytes, flags)

    def send(self, data: Any, flags: int = 0) -> int:
        self._arm()
        return self._sock.send(data, flags)

    def sendall(self, data: Any, flags: int = 0) -> None:
        # Re-arm before every chunk: delegating to the raw socket's sendall
        # would arm the timeout once and never re-check the deadline.
        view = memoryview(data)
        sent = 0
        while sent < len(view):
            self._arm()
            chunk = self._sock.send(view[sent:], flags)
            if chunk <= 0:
                raise OSError("socket connection broken")
            sent += chunk

    def makefile(
        self,
        mode: str = "r",
        buffering: Optional[int] = None,
        *,
        encoding: Optional[str] = None,
        errors: Optional[str] = None,
        newline: Optional[str] = None,
    ) -> Any:
        """Mirror ``socket.socket.makefile``, with ``SocketIO`` on this wrapper."""
        if not set(mode) <= {"r", "w", "b"}:
            raise ValueError("invalid mode %r (only r, w, b allowed)" % (mode,))
        writing = "w" in mode
        reading = "r" in mode or not writing
        assert reading or writing
        binary = "b" in mode
        rawmode = ""
        if reading:
            rawmode += "r"
        if writing:
            rawmode += "w"
        raw = socket.SocketIO(self, rawmode)  # type: ignore[arg-type]
        self._io_refs += 1
        if buffering is None:
            buffering = -1
        if buffering < 0:
            buffering = io.DEFAULT_BUFFER_SIZE
        if buffering == 0:
            if not binary:
                raise ValueError("unbuffered streams must be binary")
            return raw
        if reading and writing:
            buffer = io.BufferedRWPair(raw, raw, buffering)
        elif reading:
            buffer = io.BufferedReader(raw, buffering)
        else:
            buffer = io.BufferedWriter(raw, buffering)
        if binary:
            return buffer
        text = io.TextIOWrapper(buffer, encoding, errors, newline)
        text.mode = mode  # type: ignore[misc]
        return text

    # -- socket surface used by socketserver and by the handler -------------
    def fileno(self) -> int:
        return self._sock.fileno()

    def setblocking(self, flag: bool) -> None:
        self._sock.setblocking(flag)

    def settimeout(self, value: Optional[float]) -> None:
        # Only the raw socket is changed. The next I/O still arms
        # min(read_timeout, remaining), so this cannot lift the deadline.
        self._sock.settimeout(value)

    def gettimeout(self) -> Optional[float]:
        return self._sock.gettimeout()

    def shutdown(self, how: int) -> None:
        self._sock.shutdown(how)

    def close(self) -> None:
        self._closed = True
        if self._io_refs <= 0:
            self._real_close()

    def _real_close(self) -> None:
        self._sock.close()

    def _decref_socketios(self) -> None:
        if self._io_refs > 0:
            self._io_refs -= 1
        if self._closed:
            self._real_close()

    def getpeername(self) -> Any:
        return self._sock.getpeername()

    def getsockname(self) -> Any:
        return self._sock.getsockname()

    def setsockopt(self, *args: Any) -> None:
        self._sock.setsockopt(*args)

    def getsockopt(self, *args: Any) -> Any:
        return self._sock.getsockopt(*args)

    def __getattr__(self, name: str) -> Any:
        # Everything else (family, type, proto, ...) comes from the raw socket.
        # Guard against recursion during unpickling / before __init__ finished.
        if name in ("_sock", "_deadline", "_read_timeout", "_io_refs", "_closed"):
            raise AttributeError(name)
        return getattr(self._sock, name)


class _ThreadingA2AServer(ThreadingHTTPServer):
    """``ThreadingHTTPServer`` with a listen backlog, two timeouts, and a thread cap.

    ``socketserver`` defaults to a backlog of 5, so a burst of concurrent
    peers can see connection resets before a request thread even starts; the
    backlog here is ``LISTEN_BACKLOG`` (128). The backlog is the kernel accept
    queue, not a cap on running handler threads.

    Three further knobs are enforced, not merely stored:

    * ``read_timeout`` (seconds, ``DEFAULT_READ_TIMEOUT`` = 15.0) is the *idle*
      limit between two successful reads on an accepted client socket, so
      reading the request headers and body is bounded. A client that stalls is
      cut off: the handler sees a socket timeout, closes the connection, and
      neither logs nor echoes the request bytes.
    * ``request_timeout`` (seconds, ``DEFAULT_REQUEST_TIMEOUT`` = 15.0) is a
      wall-clock deadline that starts when the connection is accepted and
      covers request header read, body read, and the reply write. It is
      enforced by the ``_DeadlineSocket`` wrapper returned from
      ``get_request``: every read and write re-checks the deadline, so a client
      that keeps trickling bytes (and therefore keeps resetting the idle timer)
      is still cut off when the deadline expires, with the same handling as an
      idle timeout.
    * ``max_threads`` (``DEFAULT_MAX_THREADS`` = 32) caps the number of handler
      threads running at once, via a ``BoundedSemaphore``. When the cap is
      reached, an arriving connection is *dropped*: the client socket is closed
      and no thread is started for it. The accept loop never blocks waiting for
      a free slot, so a full server refuses new work instead of queueing it.

    ``daemon_threads`` stays on. ``DEFAULT_TIMEOUT`` is the *client* knob of
    ``send_message`` and is independent of both server timeouts.
    """

    daemon_threads = True
    request_queue_size = LISTEN_BACKLOG

    def __init__(
        self,
        server_address: Tuple[str, int],
        handler_class: type,
        *,
        read_timeout: float = DEFAULT_READ_TIMEOUT,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        max_threads: int = DEFAULT_MAX_THREADS,
    ) -> None:
        _check_read_timeout(read_timeout)
        _check_request_timeout(request_timeout)
        _check_max_threads(max_threads)
        self.read_timeout = float(read_timeout)
        self.request_timeout = float(request_timeout)
        self.max_threads = max_threads
        self._thread_slots = threading.BoundedSemaphore(max_threads)
        super().__init__(server_address, handler_class)

    def get_request(self) -> Tuple[Any, Any]:
        sock, addr = super().get_request()
        # The wall-clock deadline starts here, at accept. A one-shot
        # sock.settimeout(request_timeout) is not enough: a trickling client
        # would reset it on every successful read.
        deadline = time.monotonic() + self.request_timeout
        return _DeadlineSocket(sock, deadline, self.read_timeout), addr

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._thread_slots.acquire(blocking=False):
            # All handler threads are busy: drop this connection instead of
            # starting another thread or blocking the accept loop.
            log.warning(
                "A2A server at %s busy (%d handler threads); dropping a connection",
                self.server_address,
                self.max_threads,
            )
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._thread_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._thread_slots.release()


def _check_positive_number(name: str, value: Any) -> None:
    """Raise ``ValueError`` unless ``value`` is a number > 0 (bools and NaN rejected)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number > 0")
    if not value > 0:  # also rejects NaN
        raise ValueError(f"{name} must be > 0")


def _check_read_timeout(read_timeout: float) -> None:
    """Raise ``ValueError`` unless ``read_timeout`` is a number > 0."""
    _check_positive_number("read_timeout", read_timeout)


def _check_request_timeout(request_timeout: float) -> None:
    """Raise ``ValueError`` unless ``request_timeout`` is a number > 0."""
    _check_positive_number("request_timeout", request_timeout)


def _check_max_threads(max_threads: int) -> None:
    """Raise ``ValueError`` unless ``max_threads`` is an int >= 1."""
    if isinstance(max_threads, bool) or not isinstance(max_threads, int):
        raise ValueError("max_threads must be an int >= 1")
    if max_threads < 1:
        raise ValueError("max_threads must be >= 1")


def make_server(
    on_message: MessageHandler,
    port: int = 0,
    host: str = "127.0.0.1",
    *,
    sign_key: Optional[str] = None,
    replay_window: Optional[float] = None,
    read_timeout: float = DEFAULT_READ_TIMEOUT,
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    max_threads: int = DEFAULT_MAX_THREADS,
    ed25519_keys: Optional[Union[str, Iterable[str]]] = None,
    ed25519_private_key: Optional[str] = None,
) -> ThreadingHTTPServer:
    """Build (but do not start) a threaded server; ``port=0`` picks a free port.

    Start it with ``server.serve_forever()`` (for example in a thread) and
    stop it with ``server.shutdown()`` and ``server.server_close()``. The
    listen backlog is ``LISTEN_BACKLOG`` (128) rather than socketserver's 5.

    ``read_timeout`` (default ``DEFAULT_READ_TIMEOUT`` = 15.0 s) is the idle
    limit between two successful reads on an accepted connection: a client
    that goes quiet while sending the request headers or body is cut off.
    ``request_timeout`` (default ``DEFAULT_REQUEST_TIMEOUT`` = 15.0 s) is a
    wall-clock deadline that starts at accept and covers the whole request:
    header read, body read, and the reply write. A client that keeps sending
    bytes slowly is still cut off when that deadline expires. ``max_threads``
    (default ``DEFAULT_MAX_THREADS`` = 32) caps the handler threads running at
    once, and a connection that arrives when every slot is busy is dropped
    (socket closed, no extra thread). All three are keyword-only and
    validated: the two timeouts must be numbers > 0 and ``max_threads`` must
    be an int >= 1, otherwise ``ValueError``. ``DEFAULT_TIMEOUT`` (30.0 s) is
    the *client* timeout of ``send_message`` and is a different knob.

    ``sign_key`` keeps the HMAC-SHA256 behaviour. ``ed25519_keys`` (one
    trusted Ed25519 public key as 64 hex characters, or an iterable of them)
    and ``ed25519_private_key`` (RFC 8032 seed as 64 hex characters, used for
    replies when ``sign_key`` is unset) are optional and forwarded to
    ``make_handler``; both need the ``ed25519`` extra.
    """
    handler = make_handler(
        on_message,
        sign_key=sign_key,
        replay_window=replay_window,
        ed25519_keys=ed25519_keys,
        ed25519_private_key=ed25519_private_key,
    )
    return _ThreadingA2AServer(
        (host, port),
        handler,
        read_timeout=read_timeout,
        request_timeout=request_timeout,
        max_threads=max_threads,
    )


def serve(
    on_message: MessageHandler,
    port: int,
    host: str = "127.0.0.1",
    *,
    sign_key: Optional[str] = None,
    replay_window: Optional[float] = None,
    read_timeout: float = DEFAULT_READ_TIMEOUT,
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    max_threads: int = DEFAULT_MAX_THREADS,
    ed25519_keys: Optional[Union[str, Iterable[str]]] = None,
    ed25519_private_key: Optional[str] = None,
) -> None:
    """Serve ``POST /a2a/message`` until interrupted (blocks).

    ``read_timeout``, ``request_timeout``, and ``max_threads`` are forwarded to
    ``make_server`` and mean the same there: an idle read timeout on accepted
    connections (default 15.0 s), a wall-clock deadline per request starting at
    accept and covering header read, body read, and the reply write (default
    15.0 s), and a cap on running handler threads (default 32) with
    drop-when-full behaviour. ``sign_key``, ``ed25519_keys``, and
    ``ed25519_private_key`` are forwarded too and mean the same as in
    ``make_server``.
    """
    server = make_server(
        on_message,
        port,
        host,
        sign_key=sign_key,
        replay_window=replay_window,
        read_timeout=read_timeout,
        request_timeout=request_timeout,
        max_threads=max_threads,
        ed25519_keys=ed25519_keys,
        ed25519_private_key=ed25519_private_key,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


__all__ = [
    "A2ARequestHandler",
    "DEFAULT_MAX_THREADS",
    "DEFAULT_READ_TIMEOUT",
    "DEFAULT_REQUEST_TIMEOUT",
    "DEFAULT_TIMEOUT",
    "ENDPOINT",
    "INTERNAL_ERROR_REASON",
    "MAX_BODY_BYTES",
    "ReplayCache",
    "TransportError",
    "guard_result",
    "make_handler",
    "make_server",
    "send_message",
    "serve",
]
