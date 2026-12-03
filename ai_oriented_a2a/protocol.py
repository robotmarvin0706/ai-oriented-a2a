"""Stdlib helpers for the AI-oriented A2A peer protocol (v0.4).

No mandatory signature or replay checks and no central components (the
HTTP binding lives in ``ai_oriented_a2a.transport``). Signature and replay stay off unless the caller
passes ``sign_key`` or ``replay_window``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import threading
import time
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any, ContextManager, Dict, Iterable, Optional, Set, Tuple, Union

RESERVED_PACKET_REF = "unknown"
VERSION_PATTERN = re.compile(r"^\d+\.\d+(\.\d+)?$")
# Protocol v0.4 sends "0.4". A 0.4 receiver still accepts the 0.3 line
# (docs/VERSIONING.md); 0.3 messages are processed under the 0.4 rules.
PROTOCOL_VERSION = "0.4"
CURRENT_MAJOR_MINOR = (0, 4)
SUPPORTED_MAJOR_MINOR: Tuple[Tuple[int, int], ...] = ((0, 3), (0, 4))


def new_id(prefix: str = "pkt") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def canonical(obj: Dict[str, Any]) -> bytes:
    """Return canonical JSON bytes used for HMAC-SHA256 signatures.

    The canonical form is the UTF-8 encoding of
    ``json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False)``.
    The caller MUST pass an object that already excludes the ``signature``
    field; other fields (including ``version``, ``nonce``, and ``timestamp``)
    are included. ``sort_keys=True`` applies recursively. Integer Unix
    seconds are recommended for ``timestamp`` so float formatting does not
    affect the digest. Integers and floats stay distinct here: ``3600`` and
    ``3600.0`` canonicalize differently. The verify path therefore accepts
    *two* digests (see ``verify_message``): the raw canonical digest of the
    body exactly as received, and the canonical digest of the same body after
    finite integral floats are normalized to integers. That dual-digest rule
    is what keeps a message signed with an integer ``3600`` verifiable after
    an official A2A SDK / protobuf ``Value`` transport rewrites it to
    ``3600.0``, while still accepting bodies that were signed as JSON floats.
    """
    return json.dumps(
        obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode("utf-8")


def sign_message(msg: Dict[str, Any], key: str) -> Dict[str, Any]:
    body = {k: v for k, v in msg.items() if k != "signature"}
    sig = hmac.new(key.encode(), canonical(body), hashlib.sha256).hexdigest()
    out = dict(msg)
    out["signature"] = {"alg": "hmac-sha256", "value": sig}
    return out


def _normalize_integral_floats(value: Any) -> Any:
    """Copy ``value`` with finite integral floats turned into ``int``.

    Used on the verify path only, so the digest can be recomputed from a body
    that an official A2A SDK / protobuf ``Value`` round trip may have changed:
    a signed integer such as ``3600`` can come back as the double ``3600.0``.
    ``bool`` is left alone (``True`` is an ``int`` subclass in Python), so JSON
    ``true`` / ``false`` never become ``1`` / ``0``. Non-integral floats
    (``3600.5``) and non-finite floats (``NaN``, ``Infinity``, ``-Infinity``,
    where ``int()`` would raise) are kept as they are. Objects and arrays are
    walked recursively; dict keys are never touched.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else value
    if isinstance(value, dict):
        return {key: _normalize_integral_floats(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_integral_floats(item) for item in value]
    return value


def verify_message(msg: Dict[str, Any], key: str) -> bool:
    """True if ``msg["signature"]`` verifies the HMAC-SHA256 over ``msg``.

    Two digests are computed from *copies* of the body and the signature is
    accepted if it matches either one:

    * the **raw** body, with only the ``signature`` field removed (bytes
      identical to what ``sign_message`` signed), and
    * the **normalized** body, in which finite integral floats such as
      ``3600.0`` are treated as the integer ``3600`` (see
      ``_normalize_integral_floats``).

    The raw form keeps messages that were *signed* as JSON floats valid, for
    example an Absorption Result whose ``effect_summary.metrics`` hold Python
    floats such as ``1.0``. The normalized form covers the other direction,
    where an official A2A SDK / protobuf ``Value`` transport turns a signed
    integer ``3600`` into ``3600.0``. Both comparisons always run (the result
    is combined, never short-circuited) so timing does not reveal which form
    matched. ``canonical`` and ``sign_message`` are unchanged, and the
    caller's object is never mutated.
    """
    sig_obj = msg.get("signature")
    if not isinstance(sig_obj, dict) or sig_obj.get("alg") != "hmac-sha256":
        return False
    value = sig_obj.get("value", "")
    if not isinstance(value, str):
        return False
    raw_body = {k: v for k, v in msg.items() if k != "signature"}
    normalized_body = {k: _normalize_integral_floats(v) for k, v in raw_body.items()}
    raw_expected = hmac.new(key.encode(), canonical(raw_body), hashlib.sha256).hexdigest()
    normalized_expected = hmac.new(
        key.encode(), canonical(normalized_body), hashlib.sha256
    ).hexdigest()
    raw_match = hmac.compare_digest(raw_expected, value)
    normalized_match = hmac.compare_digest(normalized_expected, value)
    return raw_match or normalized_match


def packet_ref_of(msg: Optional[Dict[str, Any]]) -> str:
    """Usable packet_ref for an Absorption Result, or the reserved literal."""
    if not msg:
        return RESERVED_PACKET_REF
    for key in ("id", "packet_ref"):
        val = msg.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return RESERVED_PACKET_REF


def reject_result(msg: Optional[Dict[str, Any]], reason: str) -> Dict[str, Any]:
    return {
        "packet_ref": packet_ref_of(msg),
        "status": "rejected",
        "reason": reason,
    }


def parse_timestamp(ts: Any) -> Optional[float]:
    """Parse a unix-seconds number or an ISO-8601 string into epoch seconds.

    Naive (no timezone) strings are treated as UTC. This is compatibility
    behaviour only: the published schemas require a timezone, and strict
    receivers MAY reject such strings with ``schema_invalid:``. A trailing
    ``Z`` is accepted. Returns None if the value cannot be parsed, including
    non-finite numbers (``NaN``, ``Infinity``, ``-Infinity``; ``json.loads``
    accepts them) and integers too large for a float.
    """
    if isinstance(ts, bool):
        return None
    if isinstance(ts, (int, float)):
        try:
            value = float(ts)
        except OverflowError:
            return None
        return value if math.isfinite(value) else None
    if isinstance(ts, str) and ts.strip():
        text = ts.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return None


def supported_version(value: str) -> bool:
    """True if an on-wire version string is on a supported minor line.

    Supported lines are ``SUPPORTED_MAJOR_MINOR``: 0.4 (current) and 0.3.
    """
    if not isinstance(value, str) or not VERSION_PATTERN.match(value):
        return False
    parts = value.split(".")
    # A segment this long is not a version anyone implements, and int() would
    # raise ValueError past CPython's 4300-digit limit (a 500 instead of the
    # 200 + unsupported_version that TRANSPORT promises).
    if any(len(part) > 9 for part in parts):
        return False
    return (int(parts[0]), int(parts[1])) in SUPPORTED_MAJOR_MINOR


def version_rejection(msg: Dict[str, Any]) -> Optional[str]:
    """Return an unsupported_version reason, or None if the message is fine.

    Omitted version is treated as the current normative version (0.4).
    ``"0.3"`` (and ``"0.3.x"``) is still accepted and processed under the
    0.4 rules. A leading ``v`` or any other pattern failure, and any
    recognized-pattern value that is not the 0.3 or 0.4 line, MUST be
    rejected.
    """
    if "version" not in msg:
        return None
    raw = msg["version"]
    display = raw if isinstance(raw, str) else repr(raw)
    if not isinstance(raw, str) or not supported_version(raw):
        return f"unsupported_version: received {display[:60]}"
    return None


# Replay cache bounds. ``seen`` stays a plain ``set`` of ``(nonce, str(int(ts)))``
# keys; when it grows past SEEN_MAX it is trimmed to SEEN_TRIM_TO, dropping
# expired keys first and then the oldest timestamps (never arbitrary keys).
SEEN_MAX = 1000
SEEN_TRIM_TO = 800

INVALID_TIMESTAMP_REASON = "replay_or_stale: invalid timestamp"

SeenSet = Set[Tuple[str, str]]


class ReplayCache:
    """A replay ``seen`` set bound to the ``threading.Lock`` that guards it.

    Share one instance between every thread that checks messages for the same
    receiver (for example all request threads of one ``ThreadingHTTPServer``).
    The duplicate check, the insert, and the eviction all run under ``lock``.
    ``seen`` may be an existing set; it is used as is, not copied.
    """

    __slots__ = ("seen", "lock")

    def __init__(self, seen: Optional[SeenSet] = None) -> None:
        self.seen: SeenSet = set() if seen is None else seen
        self.lock = threading.Lock()

    def __len__(self) -> int:
        return len(self.seen)


def _key_ts(key: Tuple[str, str]) -> float:
    try:
        return float(key[1])
    except (TypeError, ValueError, IndexError):
        return float("-inf")


def _evict(seen: SeenSet, now: float, window_seconds: float) -> None:
    """Trim ``seen`` to SEEN_TRIM_TO: expired keys first, then oldest timestamp.

    Expired keys can never be accepted again (the timestamp check runs
    first), so dropping them is free. Dropping a key that is still inside
    the window means that nonce could be replayed; keep the window short
    if that matters (docs/SECURITY.md). The caller holds the cache lock.
    """
    for key in [k for k in seen if abs(now - _key_ts(k)) > window_seconds]:
        seen.discard(key)
    excess = len(seen) - SEEN_TRIM_TO
    if excess > 0:
        for key in sorted(seen, key=lambda k: (_key_ts(k), k))[:excess]:
            seen.discard(key)


def _is_non_finite_number(ts: Any) -> bool:
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return False
    try:
        return not math.isfinite(float(ts))
    except OverflowError:
        return True


def _seen_and_guard(
    seen: Union[SeenSet, ReplayCache], lock: Optional[Any]
) -> Tuple[SeenSet, ContextManager[Any]]:
    if isinstance(seen, ReplayCache):
        return seen.seen, seen.lock
    return seen, (lock if lock is not None else nullcontext())


def check_replay(
    msg: Dict[str, Any],
    seen: Union[SeenSet, ReplayCache],
    window_seconds: float,
    lock: Optional[Any] = None,
) -> Optional[str]:
    """Return reason string if replay/stale, else None. Mutates seen on accept.

    Called only when a replay window has been enabled.
    Both nonce and timestamp are required when the window is on.

    A nonce is a duplicate if it is already in ``seen``, whatever its
    timestamp (the same nonce with a different timestamp is rejected).
    ``seen`` is a plain set of ``(nonce, str(int(timestamp)))`` keys, or a
    ``ReplayCache`` that bundles that set with its lock; when it exceeds
    SEEN_MAX it is trimmed to SEEN_TRIM_TO by dropping expired keys first and
    then the oldest timestamps.

    Non-finite numeric timestamps (``NaN``, ``Infinity``, ``-Infinity``) are
    rejected with ``replay_or_stale: invalid timestamp``.

    Thread safety: the duplicate check, insert, and eviction run under one
    lock. Pass a ``ReplayCache`` (its own lock is used), or a bare set plus
    ``lock``. A bare set without ``lock`` is unguarded: that is fine for a
    single thread, but threads sharing one set MUST share one lock too, or
    concurrent requests can fail with ``Set changed size during iteration``.
    """
    nonce = msg.get("nonce")
    ts = msg.get("timestamp")
    if nonce is None or ts is None:
        return "replay_or_stale: nonce and timestamp required when replay window is enabled"
    if not isinstance(nonce, str) or not nonce:
        return "replay_or_stale: missing or empty nonce"
    if _is_non_finite_number(ts):
        return INVALID_TIMESTAMP_REASON
    parsed = parse_timestamp(ts)
    if parsed is None:
        return "replay_or_stale: missing or unparsable timestamp"
    now = time.time()
    if abs(now - parsed) > window_seconds:
        return "replay_or_stale: timestamp outside window"
    keys, guard = _seen_and_guard(seen, lock)
    with guard:
        if any(key[0] == nonce for key in keys):
            return "replay_or_stale: duplicate nonce"
        keys.add((nonce, str(int(parsed))))
        if len(keys) > SEEN_MAX:
            _evict(keys, now, window_seconds)
    return None


def check_incoming(
    msg: Dict[str, Any],
    sign_key: Optional[str] = None,
    replay_window: Optional[float] = None,
    seen: Optional[Union[SeenSet, ReplayCache]] = None,
    lock: Optional[Any] = None,
    *,
    ed25519_keys: Optional[Union[str, Iterable[str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Return a rejected Absorption Result if checks fail, else None.

    Check order is fixed: version first, then signature (only if a key is
    passed), then replay (only if ``replay_window`` is passed). Default
    leaves signature and replay off. When a replay window is enabled, both
    ``nonce`` and ``timestamp`` are required. The reserved packet_ref
    ``"unknown"`` is used for early failures that have no usable id; it MUST
    NOT be used for a successful absorption.

    Signature keys:

    * ``sign_key`` is the HMAC-SHA256 key (``verify_message``, unchanged).
    * ``ed25519_keys`` (keyword-only) is one trusted Ed25519 public key as 64
      hex characters or an iterable of them, verified with
      ``ai_oriented_a2a.ed25519.verify_ed25519_any``. That module needs the
      optional ``ed25519`` extra; it is imported lazily, only in the branches
      that use it, so an HMAC-only caller never needs PyNaCl.
    * Only ``ed25519_keys``: the packet must carry a valid Ed25519 signature;
      an HMAC packet is rejected (``alg`` is not ``ed25519``).
    * Both: the signature ``alg`` decides. ``hmac-sha256`` packets use
      ``sign_key``, ``ed25519`` packets use ``ed25519_keys``, and any other
      or missing ``alg`` fails. An HMAC packet is never checked as Ed25519
      and vice versa.
    * Neither (the default): no signature check at all.

    Any signature failure is the exact reason ``signature verification
    failed``.

    ``seen`` is the sliding window of ``(nonce, timestamp)`` keys: a plain
    set or a ``ReplayCache``. The caller MUST pass and reuse the same one
    across calls when replay is on; if it is omitted, a fresh empty set is
    used for this call only (duplicate detection will not persist). When
    several threads share it, pass a ``ReplayCache`` (or a bare set plus one
    shared ``lock``); see ``check_replay``.
    """
    version_reason = version_rejection(msg)
    if version_reason:
        return reject_result(msg, version_reason)
    if ed25519_keys:
        signature = msg.get("signature")
        alg = signature.get("alg") if isinstance(signature, dict) else None
        if alg == "ed25519":  # same value as ai_oriented_a2a.ed25519.ALG
            from .ed25519 import verify_ed25519_any

            verified = verify_ed25519_any(msg, ed25519_keys)
        elif sign_key and alg == "hmac-sha256":
            verified = verify_message(msg, sign_key)
        elif sign_key:
            # Unknown or missing alg: no path may verify it.
            verified = False
        else:
            # Ed25519-only receiver: an HMAC packet fails here (alg mismatch).
            from .ed25519 import verify_ed25519_any

            verified = verify_ed25519_any(msg, ed25519_keys)
        if not verified:
            return reject_result(msg, "signature verification failed")
    elif sign_key:
        if not verify_message(msg, sign_key):
            return reject_result(msg, "signature verification failed")
    if replay_window is not None:
        if seen is None:
            seen = set()
        replay_reason = check_replay(msg, seen, replay_window, lock=lock)
        if replay_reason:
            return reject_result(msg, replay_reason)
    return None
