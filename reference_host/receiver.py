"""Receive and validate Experience Packets for the reference host.

The HTTP binding, the version check, the signature check, the replay window,
the body-size limit, the invalid-JSON reply and the reply hard gate all come
from ``ai_oriented_a2a.transport.make_server``. The content policy, the
negotiation guards, the packet-ref helper and the optional schema validation
come from ``ai_oriented_a2a`` as well. Nothing here re-implements a protocol
rule.

What this module adds is the host's own decision: a clean packet is stored in
the local SQLite quarantine and answered ``status: isolated``. Receiving never
absorbs, never applies a policy, never runs the verification hook and has no
auto-absorb flag. Absorption is a separate local command
(``reference_host.gate.absorb``).

Handler order mirrors ``templates/python_minimal_receiver/receiver.py``:

1. ``content_policy_rejection`` for packets and negotiation messages;
2. ``NegotiationGuard.check`` for negotiation messages (always run, so every
   negotiation message with a ``negotiation_id`` counts a round even when the
   content policy rejects it);
3. the content-policy rejection, if any;
4. the negotiation guard reply, else ``negotiation_unsupported:``;
5. ``{"ack": True, "type": "profile_ack"}`` for an Agent Profile;
6. for a packet: missing id, unsupported method, optional schema validation,
   then quarantine + ``isolated``;
7. for an Absorption Result pushed by a peer: the hard gate, then
   ``{"ack": True, "type": "result_ack"}``;
8. anything else: ``{"ack": True}``.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, Iterable, Optional

from ai_oriented_a2a import (
    DEFAULT_MAX_NEGOTIATION_ROUNDS,
    RESERVED_PACKET_REF,
    NegotiationGuard,
    SchemaDependencyError,
    content_policy_rejection,
    packet_ref_of,
    reject_result,
    validate,
)
from ai_oriented_a2a.transport import make_server

from .store import HostStore

# Absorption methods this host is willing to answer without rejecting as
# unsupported. It does not run either one on receipt: a clean packet is
# quarantined and answered isolated. Anything else (including parameter_delta)
# is rejected explicitly.
SUPPORTED_METHODS = frozenset({"prompt_injection", "retrieval"})

ISOLATED_REASON = (
    "isolated: stored in local quarantine; not absorbed"
)
NEGOTIATION_UNSUPPORTED_REASON = (
    "negotiation_unsupported: this reference host does not implement "
    "negotiation beyond the content policy, round cap and core-constraint "
    "guards; nested packets are not processed"
)
MISSING_ID_REASON = (
    "missing_id: a packet with no usable id cannot be absorbed or attributed"
)
SCHEMA_INVALID_REASON = "schema_invalid: packet does not match the experience-packet schema"


def negotiation_rejection(msg: Dict[str, Any]) -> Dict[str, Any]:
    """Legal rejected Absorption Result for an unsupported negotiation.

    ``packet_ref`` is ``offered_packet.id`` when usable, else ``"unknown"``.
    """
    offered = msg.get("offered_packet")
    ref = offered.get("id") if isinstance(offered, dict) else None
    if not (isinstance(ref, str) and ref.strip()):
        ref = RESERVED_PACKET_REF
    return {
        "packet_ref": ref,
        "status": "rejected",
        "reason": NEGOTIATION_UNSUPPORTED_REASON,
    }


def _provenance_of(msg: Dict[str, Any]) -> Optional[str]:
    provenance = msg.get("provenance")
    if isinstance(provenance, dict):
        source_ref = provenance.get("source_ref")
        if isinstance(source_ref, str) and source_ref.strip():
            return source_ref
    return None


class ReferenceReceiver:
    """Callback for ``ai_oriented_a2a.transport.make_server``.

    One instance holds the host's core constraints, its negotiation round
    state and the local store. A protocol message never changes the core
    constraints or the round cap.
    """

    def __init__(
        self,
        store: HostStore,
        core_constraints: Optional[Iterable[str]] = None,
        max_rounds: int = DEFAULT_MAX_NEGOTIATION_ROUNDS,
        *,
        validate_schema: bool = True,
    ) -> None:
        self.store = store
        self.core_constraints = tuple(core_constraints or ())
        self.negotiation_guard = NegotiationGuard(max_rounds=max_rounds)
        self.validate_schema = validate_schema

    def __call__(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        return self.handle_message(msg)

    def handle_message(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        """Reply to a message that passed the transport checks."""
        is_packet = "absorption" in msg
        is_negotiation = "proposal_id" in msg

        # SPEC §2.1: untrusted content is checked first, also for the nested
        # offered_packet / conditional_packet of a negotiation message.
        policy = (
            content_policy_rejection(msg) if is_packet or is_negotiation else None
        )
        # SPEC §3: every negotiation message with a negotiation_id counts as a
        # round for that id, even one that content_policy rejects below. The
        # guard checks negotiation_limit: then immutable_constraint:.
        limited = (
            self.negotiation_guard.check(msg, self.core_constraints)
            if is_negotiation
            else None
        )

        if policy is not None:
            return policy
        if is_negotiation:
            if limited is not None:
                return limited
            return negotiation_rejection(msg)
        if "constraints" in msg:
            # Agent Profile: accepted. A peer profile never changes this
            # host's configured core_constraints.
            return {"ack": True, "type": "profile_ack"}
        if is_packet:
            return self._handle_packet(msg)
        if "packet_ref" in msg:
            # An Absorption Result pushed by a peer: apply the hard gate.
            if msg.get("status") == "absorbed":
                summary = msg.get("effect_summary")
                note = summary.get("note") if isinstance(summary, dict) else None
                if not (isinstance(note, str) and note.strip()):
                    return reject_result(
                        msg,
                        "hard-gate violation: absorbed result missing "
                        "non-empty effect_summary.note",
                    )
            return {"ack": True, "type": "result_ack"}
        # Unknown message shape: acknowledge rather than guessing a type.
        return {"ack": True}

    def _handle_packet(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        ref = packet_ref_of(msg)
        if ref == RESERVED_PACKET_REF:
            # The reserved literal "unknown" may not be the packet_ref of a
            # successful absorption.
            return reject_result(msg, MISSING_ID_REASON)
        absorption = msg.get("absorption")
        method = absorption.get("method") if isinstance(absorption, dict) else None
        if method not in SUPPORTED_METHODS:
            return reject_result(msg, "unsupported method: %s" % (method,))
        if self.validate_schema:
            invalid = self._schema_rejection(msg)
            if invalid is not None:
                return invalid
        reply = {
            "packet_ref": ref,
            "status": "isolated",
            "reason": ISOLATED_REASON,
        }
        # Quarantine only: the packet is stored, never applied, never checked
        # and never answered absorbed.
        self.store.put_packet(
            msg,
            reply_sent=reply,
            provenance=_provenance_of(msg),
            state="quarantined",
            local_reason=ISOLATED_REASON,
        )
        return reply

    def _schema_rejection(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Reject a packet that fails the published schema, if jsonschema is installed.

        Without the optional ``schema`` extra the check is skipped: the host
        still answers legally, it just cannot validate the schema.
        """
        try:
            validate(msg, "experience-packet")
        except SchemaDependencyError:
            return None
        except Exception as exc:  # jsonschema.ValidationError and friends
            detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            return reject_result(msg, "%s (%s)" % (SCHEMA_INVALID_REASON, detail))
        return None


def _log_receiver(text: str) -> None:
    print("[reference_host] " + text, flush=True)


def build_server(
    store: HostStore,
    *,
    port: int = 0,
    sign_key: Optional[str] = None,
    replay_window: Optional[float] = None,
    core_constraints: Optional[Iterable[str]] = None,
    max_rounds: int = DEFAULT_MAX_NEGOTIATION_ROUNDS,
    validate_schema: bool = True,
) -> Any:
    """Build (but do not start) the host's HTTP server on 127.0.0.1."""
    receiver = ReferenceReceiver(
        store,
        core_constraints=core_constraints,
        max_rounds=max_rounds,
        validate_schema=validate_schema,
    )

    def on_message(msg: Dict[str, Any]) -> Dict[str, Any]:
        _log_receiver("received: " + json.dumps(msg, ensure_ascii=False, sort_keys=True))
        reply = receiver(msg)
        _log_receiver("reply: " + json.dumps(reply, ensure_ascii=False, sort_keys=True))
        return reply

    return make_server(
        on_message,
        port=port,
        host="127.0.0.1",
        sign_key=sign_key,
        replay_window=replay_window,
    )


def serve(
    state_dir: Any,
    *,
    port: int = 0,
    sign_key: Optional[str] = None,
    replay_window: Optional[float] = None,
    core_constraints: Optional[Iterable[str]] = None,
    max_rounds: int = DEFAULT_MAX_NEGOTIATION_ROUNDS,
    validate_schema: bool = True,
) -> int:
    """Run the host receiver until interrupted. Loopback only."""
    store = HostStore(state_dir)
    server = build_server(
        store,
        port=port,
        sign_key=sign_key,
        replay_window=replay_window,
        core_constraints=core_constraints,
        max_rounds=max_rounds,
        validate_schema=validate_schema,
    )
    bound = server.server_address[1]
    window = "off" if replay_window is None else "%ss" % replay_window
    _log_receiver(
        "listening on http://127.0.0.1:%d/a2a/message (sign=%s, replay=%s, "
        "core_constraints=%s, state_dir=%s)"
        % (
            bound,
            "on" if sign_key else "off",
            window,
            json.dumps(list(core_constraints or ()), ensure_ascii=False),
            store.state_dir,
        )
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()
    return 0


__all__ = [
    "ISOLATED_REASON",
    "MISSING_ID_REASON",
    "NEGOTIATION_UNSUPPORTED_REASON",
    "ReferenceReceiver",
    "SCHEMA_INVALID_REASON",
    "SUPPORTED_METHODS",
    "build_server",
    "negotiation_rejection",
    "serve",
]
