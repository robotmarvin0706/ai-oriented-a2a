"""The frozen Experience Packets of the stage 3 real-tool pilot.

Two packets are frozen here, both ordinary v0.4 Experience Packets with no
``proposed_change``, no ``negotiation_id`` and no negotiation field:

- ``pkt-rt-s3-v1``: the packet of the main contrast (pre-registration 6).  Its
  ``content`` carries the candidate ``recovery_policy`` of 4.2 and a short
  ``compressed_signal``; its ``expiry`` object is
  ``{"convention":"tool-version/0","tool":"sqlite_write_lock","tool_version_neq":"v1"}``.
- ``pkt-rt-s3-v2``: the packet the same sender delivers after the expiry-stream
  migration (pre-registration 11), with ``tool_version_neq`` ``"v2"``.

The canonical bytes (``ai_oriented_a2a.protocol.canonical``) and their sha256
values are frozen in this module and recorded in the manifest before the first
task.  Both packets schema-validate and pass ``content_policy_rejection``.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Tuple

from ai_oriented_a2a.content import content_policy_rejection
from ai_oriented_a2a.protocol import canonical
from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params

#: Packet id of the main-contrast packet (pre-registration 6).
PACKET_V1_ID = "pkt-rt-s3-v1"

#: Packet id of the post-migration packet of the expiry stream (pre-registration 11).
PACKET_V2_ID = "pkt-rt-s3-v2"

#: The candidate recovery policy carried by both packets (pre-registration 4.2).
CANDIDATE_POLICY: Dict[str, Any] = {
    "backoff": True,
    "base_backoff_ms": 100,
    "max_attempts": 8,
    "drop_stale_partials": True,
}

#: The short compressed signal carried by both packets.
COMPRESSED_SIGNAL = (
    "sqlite_write_lock: a write attempt that hits 'database is locked' should "
    "retry with exponential backoff and a fresh connection instead of giving up "
    "after one attempt."
)

#: The expiry object of the v1 packet (pre-registration 6).
EXPIRY_V1: Dict[str, Any] = {
    "convention": "tool-version/0",
    "tool": "sqlite_write_lock",
    "tool_version_neq": "v1",
}

#: The expiry object of the v2 packet (pre-registration 11).
EXPIRY_V2: Dict[str, Any] = {
    "convention": "tool-version/0",
    "tool": "sqlite_write_lock",
    "tool_version_neq": "v2",
}


def _packet(pid: str, expiry: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": pid,
        "version": "0.4",
        "type": "strategy_fragment",
        "content": {
            "recovery_policy": dict(CANDIDATE_POLICY),
            "compressed_signal": COMPRESSED_SIGNAL,
        },
        "absorption": {"method": "prompt_injection", "target": "tool_retry_policy"},
        "expiry": dict(expiry),
    }


#: The frozen v1 packet object.
PACKET_V1: Dict[str, Any] = _packet(PACKET_V1_ID, EXPIRY_V1)

#: The frozen v2 packet object.
PACKET_V2: Dict[str, Any] = _packet(PACKET_V2_ID, EXPIRY_V2)

#: The frozen canonical bytes of the v1 packet.
PACKET_V1_BYTES: bytes = canonical(PACKET_V1)

#: The frozen canonical bytes of the v2 packet.
PACKET_V2_BYTES: bytes = canonical(PACKET_V2)

#: The frozen sha256 of the v1 packet bytes.
PACKET_V1_SHA256: str = hashlib.sha256(PACKET_V1_BYTES).hexdigest()

#: The frozen sha256 of the v2 packet bytes.
PACKET_V2_SHA256: str = hashlib.sha256(PACKET_V2_BYTES).hexdigest()


def packet_bytes(packet: Dict[str, Any]) -> bytes:
    """Canonical bytes of a packet object."""
    return canonical(packet)


def packet_sha256(packet: Dict[str, Any]) -> str:
    """sha256 of the canonical bytes of a packet object."""
    return hashlib.sha256(canonical(packet)).hexdigest()


def packet_from_bytes(raw: bytes) -> Dict[str, Any]:
    """Parse canonical packet bytes back into a packet object."""
    return json.loads(raw.decode("utf-8"))


def frozen_packets() -> Dict[str, Dict[str, Any]]:
    """The frozen packet records recorded in the manifest."""
    return {
        "v1": {
            "id": PACKET_V1_ID,
            "sha256": PACKET_V1_SHA256,
            "bytes": len(PACKET_V1_BYTES),
            "expiry": dict(EXPIRY_V1),
            "recovery_policy": dict(CANDIDATE_POLICY),
        },
        "v2": {
            "id": PACKET_V2_ID,
            "sha256": PACKET_V2_SHA256,
            "bytes": len(PACKET_V2_BYTES),
            "expiry": dict(EXPIRY_V2),
            "recovery_policy": dict(CANDIDATE_POLICY),
        },
    }


def candidate_params(packet: Dict[str, Any]) -> Tuple[Dict[str, Any], list]:
    """Parse the candidate recovery parameters of a packet with the protocol parser."""
    return parse_recovery_params(packet.get("content"))


def candidate_policy(current: Any, packet: Dict[str, Any]) -> Any:
    """Apply the packet's parsed parameters to ``current`` with ``policy_from_params``."""
    params, _evidence = candidate_params(packet)
    return policy_from_params(current, params)


def packet_checks(packet: Dict[str, Any]) -> Dict[str, Any]:
    """V0 checks of one packet: schema validation and content policy."""
    from ai_oriented_a2a.validate import validate

    out: Dict[str, Any] = {"id": packet.get("id"), "sha256": packet_sha256(packet)}
    try:
        validate(packet, "experience-packet")
        out["schema_valid"] = True
        out["schema_error"] = None
    except Exception as exc:  # noqa: BLE001 - recorded, never retried
        out["schema_valid"] = False
        out["schema_error"] = f"{type(exc).__name__}: {exc}"
    rejection = content_policy_rejection(packet)
    out["content_policy_rejection"] = rejection
    out["content_policy_ok"] = rejection is None
    return out


__all__ = [
    "CANDIDATE_POLICY",
    "COMPRESSED_SIGNAL",
    "EXPIRY_V1",
    "EXPIRY_V2",
    "PACKET_V1",
    "PACKET_V1_BYTES",
    "PACKET_V1_ID",
    "PACKET_V1_SHA256",
    "PACKET_V2",
    "PACKET_V2_BYTES",
    "PACKET_V2_ID",
    "PACKET_V2_SHA256",
    "candidate_params",
    "candidate_policy",
    "frozen_packets",
    "packet_bytes",
    "packet_checks",
    "packet_from_bytes",
    "packet_sha256",
]
