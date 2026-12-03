"""Optional RFC 8032 Ed25519 signatures for the AI-oriented A2A protocol.

This module needs the optional ``ed25519`` extra (PyNaCl)::

    pip install 'ai-oriented-a2a[ed25519]'

``nacl`` is imported *inside* the functions, never at module import time, so
``import ai_oriented_a2a.ed25519`` (and ``import ai_oriented_a2a``) works on a
core install without PyNaCl. Calling one of the helpers then raises
``Ed25519DependencyError`` (an ``ImportError``) whose message carries the
install hint above.

Wire format, unchanged for HMAC::

    "signature": {"alg": "ed25519", "value": "<128 lowercase hex chars>"}

The signed bytes are ``canonical(body)`` with the ``signature`` field removed,
exactly like ``sign_message``. The signature is pure RFC 8032 Ed25519 (no
prehash), so it is the 64-byte ``SigningKey.sign(data).signature`` value and
not the attached-message form. The public key is the 32-byte key as 64 hex
characters; the private key is the 32-byte RFC 8032 seed as 64 hex characters.

Verification uses the same dual-digest rule as ``verify_message``: the
signature is checked against ``canonical`` of the raw body *and* against
``canonical`` of a copy in which finite integral floats are normalized to
integers (see ``ai_oriented_a2a.protocol._normalize_integral_floats``). Both
comparisons always run, and the caller's object is never mutated.

The wire protocol has no sender address and no key id, so a receiver tries the
trusted public keys it holds one by one (``verify_ed25519_any``). Ed25519 is
not required for HMAC, for the core package, or for the wire schema.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple, Union

from .protocol import _normalize_integral_floats, canonical

ALG = "ed25519"

SIGNATURE_HEX_LENGTH = 128
PUBLIC_KEY_HEX_LENGTH = 64
PRIVATE_KEY_HEX_LENGTH = 64
SIGNATURE_BYTES = 64
KEY_BYTES = 32

INSTALL_HINT = (
    "Ed25519 support needs PyNaCl, which is not installed; install the "
    "optional extra with pip install 'ai-oriented-a2a[ed25519]' "
    "(or pip install '.[ed25519]' from a checkout)"
)


class Ed25519DependencyError(ImportError):
    """Raised when an Ed25519 helper is called but PyNaCl is not installed.

    The message always contains the install hint::

        pip install 'ai-oriented-a2a[ed25519]'
    """


def _require_nacl() -> Tuple[Any, Any]:
    """Import and return ``(nacl.signing, nacl.exceptions)``.

    The import happens here, not at module import time, so a core install
    without PyNaCl can still import this module. A missing extra raises
    ``Ed25519DependencyError`` with the install hint instead of a bare
    ``ImportError``.
    """
    try:
        import nacl.exceptions
        import nacl.signing
    except ImportError as exc:  # also covers sys.modules[...] = None
        raise Ed25519DependencyError(INSTALL_HINT) from exc
    return nacl.signing, nacl.exceptions


def _private_seed(private_key_hex: Any) -> bytes:
    """Decode a 32-byte RFC 8032 seed from 64 hex characters.

    Raises ``ValueError`` for anything else: a bad signing key is a programmer
    error, so the sign side never guesses or truncates.
    """
    if not isinstance(private_key_hex, str) or len(private_key_hex) != PRIVATE_KEY_HEX_LENGTH:
        raise ValueError(
            "Ed25519 private key must be a 32-byte RFC 8032 seed as "
            f"{PRIVATE_KEY_HEX_LENGTH} hex characters"
        )
    try:
        seed = bytes.fromhex(private_key_hex)
    except ValueError:
        raise ValueError("Ed25519 private key is not valid hexadecimal") from None
    if len(seed) != KEY_BYTES:
        raise ValueError(
            f"Ed25519 private key must be {KEY_BYTES} bytes as "
            f"{PRIVATE_KEY_HEX_LENGTH} hex characters"
        )
    return seed


def _public_key_bytes(public_key_hex: Any) -> bytes:
    """Decode a 32-byte public key from 64 hex characters; ``ValueError``."""
    if not isinstance(public_key_hex, str) or len(public_key_hex) != PUBLIC_KEY_HEX_LENGTH:
        raise ValueError(
            f"Ed25519 public key must be {KEY_BYTES} bytes as "
            f"{PUBLIC_KEY_HEX_LENGTH} hex characters"
        )
    key = bytes.fromhex(public_key_hex)
    if len(key) != KEY_BYTES:
        raise ValueError(
            f"Ed25519 public key must be {KEY_BYTES} bytes as "
            f"{PUBLIC_KEY_HEX_LENGTH} hex characters"
        )
    return key


def _signature_bytes(value: Any) -> bytes:
    """Decode the 64-byte signature from 128 hex characters; ``ValueError``."""
    if not isinstance(value, str) or len(value) != SIGNATURE_HEX_LENGTH:
        raise ValueError(
            f"Ed25519 signature must be {SIGNATURE_BYTES} bytes as "
            f"{SIGNATURE_HEX_LENGTH} hex characters"
        )
    signature = bytes.fromhex(value)
    if len(signature) != SIGNATURE_BYTES:
        raise ValueError(
            f"Ed25519 signature must be {SIGNATURE_BYTES} bytes as "
            f"{SIGNATURE_HEX_LENGTH} hex characters"
        )
    return signature


def _verify_bytes(verify_key: Any, message: bytes, signature: bytes, exceptions: Any) -> bool:
    """True if ``signature`` verifies ``message`` under ``verify_key``."""
    try:
        verify_key.verify(message, signature)
    except exceptions.BadSignatureError:
        return False
    return True


def derive_public_key_hex(private_key_hex: str) -> str:
    """Return the 32-byte public key for a seed, as 64 lowercase hex characters."""
    signing, _ = _require_nacl()
    seed = _private_seed(private_key_hex)
    return bytes(signing.SigningKey(seed).verify_key).hex()


def sign_raw(message: bytes, private_key_hex: str) -> str:
    """Sign raw bytes with RFC 8032 Ed25519 and return 128 lowercase hex chars.

    This is the plain primitive (no canonical JSON, no packet): it exists so
    the RFC 8032 §7.1 test vectors can be checked directly. Packet signing
    goes through ``sign_ed25519``.
    """
    signing, _ = _require_nacl()
    seed = _private_seed(private_key_hex)
    if not isinstance(message, (bytes, bytearray)):
        raise ValueError("message must be bytes")
    return bytes(signing.SigningKey(seed).sign(bytes(message)).signature).hex()


def verify_raw(message: bytes, signature_hex: str, public_key_hex: str) -> bool:
    """True if a raw 64-byte signature over raw bytes verifies; never raises."""
    signing, exceptions = _require_nacl()
    try:
        key = _public_key_bytes(public_key_hex)
        signature = _signature_bytes(signature_hex)
    except ValueError:
        return False
    if not isinstance(message, (bytes, bytearray)):
        return False
    return _verify_bytes(signing.VerifyKey(key), bytes(message), signature, exceptions)


def _body_of(msg: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of ``msg`` without the ``signature`` field (never mutates ``msg``)."""
    return {key: value for key, value in msg.items() if key != "signature"}


def sign_ed25519(msg: Dict[str, Any], private_key_hex: str) -> Dict[str, Any]:
    """Return a copy of ``msg`` with an Ed25519 ``signature`` attached.

    The signed bytes are ``canonical(body)`` of the **original** body, where
    ``body`` is ``msg`` without its ``signature`` field, exactly as
    ``sign_message`` does for HMAC: integral floats are not coerced before
    signing, so an integer ``3600`` signs as ``3600``. The signature is stored
    as ``{"alg": "ed25519", "value": <128 lowercase hex chars>}``. The
    caller's object is not mutated.

    ``private_key_hex`` is the 32-byte RFC 8032 seed as 64 hex characters
    (case-insensitive). A malformed key raises ``ValueError``. A missing
    PyNaCl extra raises ``Ed25519DependencyError``.
    """
    signing, _ = _require_nacl()
    seed = _private_seed(private_key_hex)
    signature = signing.SigningKey(seed).sign(canonical(_body_of(msg))).signature
    out = dict(msg)
    out["signature"] = {"alg": ALG, "value": bytes(signature).hex()}
    return out


def verify_ed25519(msg: Dict[str, Any], public_key_hex: str) -> bool:
    """True if ``msg["signature"]`` is a valid Ed25519 signature under the key.

    Dual-digest verify, the same rule as ``verify_message``: the 64-byte
    signature is checked against ``canonical`` of the raw body (only the
    ``signature`` field removed) **and** against ``canonical`` of a copy in
    which finite integral floats such as ``3600.0`` become ``3600``. Both
    comparisons always run, and the result is combined with ``or`` afterwards.
    The caller's object is never mutated.

    Never raises on a bad packet: returns False when ``signature`` is missing
    or not a dict, when ``alg`` is not exactly ``"ed25519"``, when ``value`` is
    not a 128-character hex string, when the public key is not 32 bytes as 64
    hex characters, or when neither digest matches. A missing PyNaCl extra
    does raise ``Ed25519DependencyError``.
    """
    signing, exceptions = _require_nacl()
    try:
        signature_obj = msg.get("signature")
        if not isinstance(signature_obj, dict):
            return False
        if signature_obj.get("alg") != ALG:
            return False
        signature = _signature_bytes(signature_obj.get("value"))
        key = _public_key_bytes(public_key_hex)
        raw_body = _body_of(msg)
        normalized_body = {
            name: _normalize_integral_floats(value) for name, value in raw_body.items()
        }
        verify_key = signing.VerifyKey(key)
        # Both comparisons always run; they are combined only afterwards.
        raw_match = _verify_bytes(verify_key, canonical(raw_body), signature, exceptions)
        normalized_match = _verify_bytes(
            verify_key, canonical(normalized_body), signature, exceptions
        )
        return raw_match or normalized_match
    except Exception:
        # A malformed packet is a failed verification, never a crash.
        return False


def _trusted_keys(public_keys: Union[str, Iterable[str]]) -> List[Any]:
    """Normalize trusted keys to a list, without splitting a bare hex string."""
    if isinstance(public_keys, str):
        return [public_keys]
    try:
        return list(public_keys)
    except TypeError:
        return []


def verify_ed25519_any(msg: Dict[str, Any], public_keys: Union[str, Iterable[str]]) -> bool:
    """True if ``msg`` verifies under any of the trusted public keys.

    ``public_keys`` is either one 64-character hex public key or an iterable
    of them. A bare hex string is treated as a single key and is never
    iterated character by character. The wire protocol carries no sender
    address and no key id, so a receiver simply tries its trusted keys one by
    one and accepts the first match. Each key goes through the full dual-digest
    verify. Returns False for an empty or malformed key collection; never
    raises on a bad packet. A missing PyNaCl extra raises
    ``Ed25519DependencyError``.
    """
    _require_nacl()
    for key in _trusted_keys(public_keys):
        if verify_ed25519(msg, key):
            return True
    return False


__all__ = [
    "ALG",
    "Ed25519DependencyError",
    "INSTALL_HINT",
    "derive_public_key_hex",
    "sign_ed25519",
    "sign_raw",
    "verify_ed25519",
    "verify_ed25519_any",
    "verify_raw",
]
