#!/usr/bin/env python3
"""Minimal copyable Python receiver template for AI-oriented A2A v0.4.

This is a receiver process for the HTTP binding ``POST /a2a/message``. It
reuses the protocol rules from the ``ai_oriented_a2a`` library instead of
re-implementing them:

- ``ai_oriented_a2a.transport.make_server`` does the HTTP handling, the
  version/signature/replay checks, the body-size limit, invalid JSON, legal
  error replies and the reply hard gate; it is a threaded server.
- ``ai_oriented_a2a.content_policy_rejection`` rejects directive-like
  content in a packet or a nested offered/conditional packet with
  ``content_policy:`` before any local decision.
- ``ai_oriented_a2a.NegotiationGuard`` enforces the default cap of 3
  negotiation rounds per ``negotiation_id`` (``negotiation_limit:``) and
  rejects a propose/counter that targets a host core constraint
  (``immutable_constraint:``).

The template answers a clean Experience Packet with ``status: isolated``.
It runs no local absorption or regression check and never replies
``absorbed``. Full negotiation is not implemented: any negotiation message
that is not rejected by the guards above is answered with
``negotiation_unsupported:``.

CLI flags mirror the ones the conformance runner appends:
``--port``, ``--sign-key``, ``--replay-window``, ``--core-constraint``
(repeatable). ``--max-rounds`` is an optional local knob (default 3).

Run:
    python3 receiver.py --port 8002 --core-constraint "no parameter_delta"

The README describes the scope, the one-click two-process demo, and the
conformance baseline.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Iterable, Optional

try:
    from ai_oriented_a2a import (
        DEFAULT_MAX_NEGOTIATION_ROUNDS,
        RESERVED_PACKET_REF,
        NegotiationGuard,
        content_policy_rejection,
        packet_ref_of,
        reject_result,
    )
    from ai_oriented_a2a.transport import make_server
except ModuleNotFoundError:  # pragma: no cover - a dependency error path
    sys.stderr.write(
        "ai_oriented_a2a is required. Install it with: "
        "python3 -m pip install 'ai-oriented-a2a==0.4.10'\n"
    )
    raise

# Absorption methods this template is willing to answer without rejecting as
# unsupported. It does not actually run either one; a clean packet is
# isolated. Anything else (including parameter_delta) is rejected explicitly.
SUPPORTED_METHODS = frozenset({"prompt_injection", "retrieval"})

ISOLATED_REASON = (
    "isolated: the template receiver runs no local absorption check"
)
NEGOTIATION_UNSUPPORTED_REASON = (
    "negotiation_unsupported: this template receiver does not implement "
    "negotiation beyond the content policy, round cap and core-constraint "
    "guards; nested packets are not processed"
)
MISSING_ID_REASON = (
    "missing_id: a packet with no usable id cannot be absorbed or attributed"
)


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


class TemplateReceiver:
    """Callback for ``ai_oriented_a2a.transport.make_server``.

    One instance holds this receiver's host-core constraints and its
    negotiation round state. A protocol message never changes either.
    """

    def __init__(
        self,
        core_constraints: Optional[Iterable[str]] = None,
        max_rounds: int = DEFAULT_MAX_NEGOTIATION_ROUNDS,
    ) -> None:
        self.core_constraints = tuple(core_constraints or ())
        self.negotiation_guard = NegotiationGuard(max_rounds=max_rounds)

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
        # SPEC §3: every negotiation message with a negotiation_id counts as
        # a round for that id, even one that content_policy rejects below.
        # The guard checks negotiation_limit: then immutable_constraint:.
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
            # receiver's host-configured core_constraints.
            return {"ack": True, "type": "profile_ack"}
        if is_packet:
            ref = packet_ref_of(msg)
            if ref == RESERVED_PACKET_REF:
                # The reserved literal "unknown" may not be the packet_ref of
                # a successful absorption.
                return reject_result(msg, MISSING_ID_REASON)
            absorption = msg.get("absorption")
            method = absorption.get("method") if isinstance(absorption, dict) else None
            if method not in SUPPORTED_METHODS:
                return reject_result(msg, "unsupported method: %s" % (method,))
            # No local absorption/regression check runs in this template.
            return {
                "packet_ref": ref,
                "status": "isolated",
                "reason": ISOLATED_REASON,
            }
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


def _log_receiver(text: str) -> None:
    print("[receiver] " + text, flush=True)


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Minimal AI-oriented A2A v0.4 receiver template (POST /a2a/message)."
        )
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8002,
        help="TCP port to listen on (127.0.0.1); 0 picks a free port",
    )
    parser.add_argument(
        "--sign-key",
        default=None,
        help="optional HMAC-SHA256 key; passing it enables signature checks",
    )
    parser.add_argument(
        "--replay-window",
        type=float,
        default=None,
        metavar="SECONDS",
        help=(
            "optional replay window in seconds; passing it requires nonce and "
            "timestamp on incoming messages"
        ),
    )
    parser.add_argument(
        "--core-constraint",
        action="append",
        default=[],
        metavar="TEXT",
        help=(
            "a host core constraint (SPEC §3, repeatable): a propose/counter "
            "whose target_constraint equals it is rejected with "
            "immutable_constraint:"
        ),
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=DEFAULT_MAX_NEGOTIATION_ROUNDS,
        metavar="N",
        help="negotiation round cap per negotiation_id (default 3)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    args = parse_args(argv)
    receiver = TemplateReceiver(args.core_constraint, args.max_rounds)

    def on_message(msg: Dict[str, Any]) -> Dict[str, Any]:
        _log_receiver("received: " + json.dumps(msg, ensure_ascii=False, sort_keys=True))
        reply = receiver(msg)
        _log_receiver("reply: " + json.dumps(reply, ensure_ascii=False, sort_keys=True))
        return reply

    server = make_server(
        on_message,
        port=args.port,
        sign_key=args.sign_key,
        replay_window=args.replay_window,
    )
    port = server.server_address[1]
    window = "off" if args.replay_window is None else "%ss" % args.replay_window
    _log_receiver(
        "listening on http://127.0.0.1:%d/a2a/message (sign=%s, replay=%s, "
        "core_constraints=%s)"
        % (
            port,
            "on" if args.sign_key else "off",
            window,
            json.dumps(list(args.core_constraint), ensure_ascii=False),
        )
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
