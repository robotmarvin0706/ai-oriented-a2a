"""The two loopback HTTP peers of the stage 3 real-tool pilot.

Two separate in-repo Python receiver instances run on ``127.0.0.1`` using the
existing ``POST /a2a/message`` binding (``ai_oriented_a2a.transport.make_server``
and ``send_message``):

- the **source peer** is the sender of the frozen packet.  It is a source of
  the packet, not a third evaluated arm;
- the **receiver peer** is the object of both arms.  Its message order is the
  existing one: ``check_incoming`` (done by the server before the callback),
  ``content_policy_rejection``, then this pilot's gate.

The pilot gate is frozen here: parse ``content`` with
``parse_recovery_params``; when the parsed parameters are non-empty, build the
policy with ``policy_from_params``, install it on the host and return an
Absorption Result with ``status == "absorbed"`` and a non-empty
``effect_summary.note``; otherwise return ``rejected`` with a reason.  The
gate does not isolate and does not run a regression check: ``Host.absorb``,
``Receiver.absorb`` and the minimal template receiver gate are not called.

No negotiation message, no ``negotiation_id``, no ``NegotiationGuard`` and no
judge are used.  The loopback URL and port are recorded by hash only
(pre-registration 5.2): the delivery record carries ``url_sha256``, the sha256
of the loopback URL, and no raw port field.  The URL contains the port, so the
hash covers both the URL and the port.
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from ai_oriented_a2a.content import content_policy_rejection
from ai_oriented_a2a.protocol import canonical, packet_ref_of, reject_result
from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params
from ai_oriented_a2a.transport import TransportError, make_server, send_message
from ai_oriented_a2a.validate import validate

from experiments.timeout_recovery.host import approx_tokens

from .host import PilotHost, policy_dict, policy_label

#: The gate name recorded in the Absorption Result metrics.
GATE_NAME = "real_tool_pilot_gate"

#: The loopback host of both peers.
LOOPBACK_HOST = "127.0.0.1"


def url_hash(url: str) -> str:
    """sha256 of a loopback URL; the URL itself is never recorded.

    The loopback URL contains the port, so this hash is the only record of the
    URL and of the port (pre-registration 5.2).
    """
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def packet_sha256(packet: Dict[str, Any]) -> str:
    """sha256 of the canonical bytes of a packet object."""
    return hashlib.sha256(canonical(packet)).hexdigest()


def _now_ms() -> float:
    return time.monotonic() * 1000.0


# ---------------------------------------------------------------------------
# The receiver peer
# ---------------------------------------------------------------------------


@dataclass
class GateOutcome:
    """What the pilot gate did for one message."""

    status: str
    reason: Optional[str]
    packet_ref: str
    params: Dict[str, Any]
    policy_before: Dict[str, Any]
    policy_after: Dict[str, Any]
    gate_tokens: int
    result: Dict[str, Any]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "packet_ref": self.packet_ref,
            "params": self.params,
            "policy_before": self.policy_before,
            "policy_after": self.policy_after,
            "gate_tokens": self.gate_tokens,
        }


class ReceiverPeer:
    """The receiver peer: a loopback HTTP endpoint with the pilot gate."""

    def __init__(self, host: PilotHost) -> None:
        self.host = host
        self.gate_log: List[GateOutcome] = []
        self.received_messages: List[Dict[str, Any]] = []
        self.rejected_messages: List[Dict[str, Any]] = []
        self._server: Optional[Any] = None
        self._thread: Optional[threading.Thread] = None
        self.port: Optional[int] = None

    # -- the gate ----------------------------------------------------------

    def gate(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        """The frozen pilot gate: parse, install, absorb; else reject."""
        packet_ref = packet_ref_of(msg)
        before = policy_dict(self.host.policy)
        params, evidence = parse_recovery_params(msg.get("content"))
        if not params:
            reason = (
                "no_recovery_params: content states no recovery parameter; "
                "local policy unchanged"
            )
            result = reject_result(msg, reason)
            self.gate_log.append(
                GateOutcome(
                    status="rejected",
                    reason=reason,
                    packet_ref=packet_ref,
                    params={},
                    policy_before=before,
                    policy_after=before,
                    gate_tokens=approx_tokens({"gate": GATE_NAME, "params": {}, "evidence": evidence}),
                    result=result,
                )
            )
            return result
        candidate = policy_from_params(self.host.policy, params)
        self.host.policy = candidate
        # The receiver holds the packet it absorbed: the newest received
        # packet is the active one in both arms (pre-registration 11).
        self.host.store_packet(msg, packet_sha256(msg), _now_ms())
        after = policy_dict(candidate)
        note = (
            f"policy installed: {policy_label(candidate)} "
            f"(was {policy_label_from_dict(before)}); parsed from {', '.join(evidence) or 'content'}"
        )
        result = {
            "packet_ref": packet_ref,
            "status": "absorbed",
            "effect_summary": {
                "note": note,
                "metrics": {
                    "gate": GATE_NAME,
                    "policy_before": policy_label_from_dict(before),
                    "policy_after": policy_label(candidate),
                    "params_parsed": len(params),
                },
            },
        }
        self.gate_log.append(
            GateOutcome(
                status="absorbed",
                reason=None,
                packet_ref=packet_ref,
                params=dict(params),
                policy_before=before,
                policy_after=after,
                gate_tokens=approx_tokens({"gate": GATE_NAME, "params": params, "evidence": evidence}),
                result=result,
            )
        )
        return result

    # -- the message callback ---------------------------------------------

    def on_message(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        """Callback of the HTTP server: content policy, then the pilot gate.

        ``received_messages`` holds only the messages the receiver accepted
        after ``check_incoming`` and ``content_policy_rejection``: a message
        rejected by content policy is not received (pre-registration 6).
        """
        rejection = content_policy_rejection(msg)
        if rejection is not None:
            self.rejected_messages.append(msg)
            return rejection
        self.received_messages.append(msg)
        if "id" in msg and "absorption" in msg:
            return self.gate(msg)
        return reject_result(
            msg,
            "schema_invalid: not an Experience Packet (needs id and absorption); "
            "local policy unchanged",
        )

    # -- the server --------------------------------------------------------

    def start(self) -> str:
        """Start the loopback HTTP server and return its base URL."""
        self._server = make_server(self.on_message, port=0, host=LOOPBACK_HOST)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK_HOST}:{self.port}"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None


def policy_label_from_dict(policy: Dict[str, Any]) -> str:
    """Label of a policy dictionary (same shape as ``host.policy_label``)."""
    backoff = f"exp{int(policy.get('base_backoff_ms') or 0)}ms" if policy.get("backoff") else "none"
    attempts = policy.get("max_attempts")
    attempts_text = "unbounded" if attempts is None else str(int(attempts))
    return (
        f"backoff={backoff},max_attempts={attempts_text},"
        f"drop_stale={bool(policy.get('drop_stale_partials'))}"
    )


# ---------------------------------------------------------------------------
# The source peer and the delivery record
# ---------------------------------------------------------------------------


@dataclass
class DeliveryRecord:
    """One packet delivery, with the four pre-registered flags of section 6."""

    phase: str
    arm: str
    packet_id: str
    packet_sha256: str
    packet_bytes: int
    delivered: bool
    received: bool
    absorbed: bool
    measured_stronger: Optional[bool]
    status: Optional[str]
    reason: Optional[str]
    packet_ref: Optional[str]
    effect_summary: Optional[Dict[str, Any]]
    response: Optional[Dict[str, Any]]
    response_schema_valid: bool
    response_error: Optional[str]
    url_sha256: str
    sent_at_ms: float
    latency_ms: float
    gate_tokens: int = 0
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        """The record written to ``absorptions-<phase>.jsonl``.

        The loopback URL and its port are recorded by hash only
        (pre-registration 5.2): ``url_sha256`` is the sha256 of the loopback
        URL, which contains the port.  No raw port field is written.
        """
        return {
            "phase": self.phase,
            "arm": self.arm,
            "packet_id": self.packet_id,
            "packet_sha256": self.packet_sha256,
            "packet_bytes": self.packet_bytes,
            "delivered": self.delivered,
            "received": self.received,
            "absorbed": self.absorbed,
            "measured_stronger": self.measured_stronger,
            "status": self.status,
            "reason": self.reason,
            "packet_ref": self.packet_ref,
            "effect_summary": self.effect_summary,
            "response": self.response,
            "response_schema_valid": self.response_schema_valid,
            "response_error": self.response_error,
            "url_sha256": self.url_sha256,
            "sent_at_ms": round(self.sent_at_ms, 3),
            "latency_ms": round(self.latency_ms, 3),
            "gate_tokens": self.gate_tokens,
            "extra": self.extra,
        }


def _response_schema_valid(response: Any) -> Tuple[bool, Optional[str]]:
    if not isinstance(response, dict):
        return False, "response is not a JSON object"
    try:
        validate(response, "absorption-result")
    except Exception as exc:  # noqa: BLE001 - recorded, never retried
        return False, f"{type(exc).__name__}: {exc}"
    return True, None


def _is_absorbed(response: Any) -> bool:
    if not isinstance(response, dict):
        return False
    if response.get("status") != "absorbed":
        return False
    summary = response.get("effect_summary")
    note = summary.get("note") if isinstance(summary, dict) else None
    return isinstance(note, str) and bool(note.strip())


def deliver_packet(
    receiver: ReceiverPeer,
    packet: Dict[str, Any],
    packet_sha256: str,
    packet_bytes: int,
    *,
    phase: str,
    arm: str,
    sender: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
    timeout: float = 30.0,
) -> DeliveryRecord:
    """Send one frozen packet from the source peer to the receiver peer.

    ``delivered`` is true when the sender's HTTP request returned HTTP 200 and
    a schema-valid JSON body; ``received`` when the receiver accepted the
    message after ``check_incoming`` and ``content_policy_rejection`` (the
    packet was not rejected before the gate); ``absorbed`` when the returned
    Absorption Result has ``status == "absorbed"`` and a non-empty
    ``effect_summary.note``.  ``isolated``, ``rejected``, missing or malformed
    responses are not absorbed.
    """
    url = receiver.url
    send = sender or (lambda u, m: send_message(u, m, timeout=timeout))
    before_received = len(receiver.received_messages)
    before_gate = len(receiver.gate_log)
    sent_at = _now_ms()
    response: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    try:
        response = send(url, packet)
    except TransportError as exc:
        error = f"TransportError: {exc}"
    except Exception as exc:  # noqa: BLE001 - recorded, never retried
        error = f"{type(exc).__name__}: {exc}"
    latency = _now_ms() - sent_at
    schema_ok, schema_error = _response_schema_valid(response)
    delivered = bool(response is not None and schema_ok)
    received = len(receiver.received_messages) > before_received
    gate_ran = len(receiver.gate_log) > before_gate
    absorbed = bool(delivered and _is_absorbed(response))
    gate_tokens = receiver.gate_log[-1].gate_tokens if gate_ran else 0
    status = response.get("status") if isinstance(response, dict) else None
    reason = response.get("reason") if isinstance(response, dict) else None
    packet_ref = response.get("packet_ref") if isinstance(response, dict) else None
    effect_summary = response.get("effect_summary") if isinstance(response, dict) else None
    return DeliveryRecord(
        phase=phase,
        arm=arm,
        packet_id=str(packet.get("id")),
        packet_sha256=packet_sha256,
        packet_bytes=int(packet_bytes),
        delivered=delivered,
        received=received,
        absorbed=absorbed,
        measured_stronger=None,
        status=status,
        reason=reason,
        packet_ref=packet_ref,
        effect_summary=effect_summary,
        response=response,
        response_schema_valid=schema_ok,
        response_error=error or schema_error,
        url_sha256=url_hash(url),
        sent_at_ms=sent_at,
        latency_ms=latency,
        gate_tokens=gate_tokens,
        extra={"gate_ran": gate_ran},
    )


def no_delivery_record(phase: str, arm: str) -> Dict[str, Any]:
    """The record of an arm that sends nothing (the N arm of the main contrast).

    No peer is contacted, so there is no loopback URL and no port to record,
    not even by hash: ``url_sha256`` is ``None`` and no raw port field exists.
    """
    return {
        "phase": phase,
        "arm": arm,
        "packet_id": None,
        "packet_sha256": None,
        "packet_bytes": 0,
        "delivered": False,
        "received": False,
        "absorbed": False,
        "measured_stronger": None,
        "status": None,
        "reason": "no_delivery: this arm sends no packet",
        "packet_ref": None,
        "effect_summary": None,
        "response": None,
        "response_schema_valid": False,
        "response_error": None,
        "url_sha256": None,
        "sent_at_ms": 0.0,
        "latency_ms": 0.0,
        "gate_tokens": 0,
        "extra": {"gate_ran": False},
    }


__all__ = [
    "DeliveryRecord",
    "GATE_NAME",
    "GateOutcome",
    "LOOPBACK_HOST",
    "ReceiverPeer",
    "deliver_packet",
    "no_delivery_record",
    "policy_label_from_dict",
    "url_hash",
]
