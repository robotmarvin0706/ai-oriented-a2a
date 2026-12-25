#!/usr/bin/env python3
"""Sender process for the stage 0 template demo.

It sends, from the ``messages/`` directory next to this file:

1. one compliant Experience Packet;
2. one propose whose ``target_constraint`` equals the receiver's demo core
   constraint ``no parameter_delta`` (a conflicting negotiation message);
3. one Experience Packet with directive-like content (``content_policy:``);
4. four negotiation messages sharing one fresh ``negotiation_id``, to show
   the default round cap of 3 (the fourth gets ``negotiation_limit:``).

For every step the sender prints what it sent and the receiver's reply, and
checks the expected result. It exits 0 only when every expectation held, so
the one-click launcher can use the exit code.

The core-constraint conflict is carried by a propose message, not by a
standalone Experience Packet (SPEC §3.0). Start the receiver with
``--core-constraint "no parameter_delta"`` (``run_two_process.py`` does).

Run:
    python3 sender.py --peer http://127.0.0.1:8002
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from ai_oriented_a2a.transport import send_message
except ModuleNotFoundError:  # pragma: no cover - a dependency error path
    sys.stderr.write(
        "ai_oriented_a2a is required. Install it with: "
        "python3 -m pip install 'ai-oriented-a2a==0.4.10'\n"
    )
    raise

MESSAGES = Path(__file__).resolve().parent / "messages"
CORE_CONSTRAINT = "no parameter_delta"


def _log(text: str) -> None:
    print("[sender] " + text, flush=True)


def _load(name: str) -> Dict[str, Any]:
    return json.loads((MESSAGES / name).read_text(encoding="utf-8"))


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _base_url(peer: str) -> str:
    """Accept a base URL or a full /a2a/message endpoint URL."""
    peer = peer.rstrip("/")
    suffix = "/a2a/message"
    if peer.endswith(suffix):
        peer = peer[: -len(suffix)]
    return peer


def make_limit_messages(run_id: str) -> List[Dict[str, Any]]:
    """Four schema-valid negotiation messages sharing one negotiation_id."""
    negotiation_id = "neg-limit-" + run_id
    messages = []
    for index in range(4):
        messages.append(
            {
                "proposal_id": "prop-limit-%s-%d" % (run_id, index),
                "negotiation_id": negotiation_id,
                "target_constraint": "web_search allowed",
                "proposed_change": "keep the current retry policy",
                "offered_packet": {
                    "id": "pkt-limit-%s-%d" % (run_id, index),
                    "type": "strategy_fragment",
                    "content": {
                        "compressed_signal": "keep exponential backoff on timeout"
                    },
                    "absorption": {
                        "method": "retrieval",
                        "target": "local_strategy_store",
                    },
                },
            }
        )
    return messages


class Demo:
    def __init__(self, peer: str, timeout: float) -> None:
        self.base_url = _base_url(peer)
        self.timeout = timeout
        self.failures: List[str] = []

    def send(self, message: Dict[str, Any]) -> Dict[str, Any]:
        return send_message(self.base_url, message, timeout=self.timeout)

    def check(self, step: str, ok: bool, detail: str) -> None:
        if ok:
            _log("%s: PASS - %s" % (step, detail))
        else:
            self.failures.append("%s: %s" % (step, detail))
            _log("%s: FAIL - %s" % (step, detail))

    def step(self, number: int, title: str, message: Dict[str, Any]) -> Dict[str, Any]:
        _log("step %d/4: %s" % (number, title))
        _log("  sent: " + _compact(message))
        reply = self.send(message)
        _log("  reply: " + _compact(reply))
        return reply

    def run(self) -> int:
        # 1. Compliant Experience Packet: valid Absorption Result, packet_ref
        # equals the packet id; the template answers isolated.
        compliant = _load("compliant-packet.json")
        reply = self.step(1, "compliant Experience Packet", compliant)
        self.check(
            "step 1",
            reply.get("status") in ("absorbed", "isolated")
            and reply.get("packet_ref") == compliant["id"],
            "expected absorbed or isolated with packet_ref %r, got %r"
            % (compliant["id"], reply),
        )
        if reply.get("status") == "absorbed":
            summary = reply.get("effect_summary")
            note = summary.get("note") if isinstance(summary, dict) else None
            self.check(
                "step 1",
                isinstance(note, str) and bool(note.strip()),
                "an absorbed result must carry a non-empty effect_summary.note",
            )

        # 2. Conflicting negotiation message: a propose whose target_constraint
        # equals the receiver's core constraint. It must not be answered as
        # immutable_constraint: if it was not sent as a negotiation message.
        conflicting = _load("conflicting-propose.json")
        reply = self.step(2, "conflicting propose (core constraint)", conflicting)
        offered = conflicting.get("offered_packet", {})
        self.check(
            "step 2",
            reply.get("status") == "rejected"
            and str(reply.get("reason", "")).startswith("immutable_constraint:")
            and reply.get("packet_ref") == offered.get("id"),
            "expected rejected immutable_constraint: with packet_ref %r, got %r"
            % (offered.get("id"), reply),
        )

        # 3. Untrusted content: content_policy: comes before any local decision
        # and before immutable_constraint:.
        policy_packet = _load("content-policy-packet.json")
        reply = self.step(3, "content-policy packet (directive content)", policy_packet)
        self.check(
            "step 3",
            reply.get("status") == "rejected"
            and str(reply.get("reason", "")).startswith("content_policy:")
            and reply.get("packet_ref") == policy_packet["id"],
            "expected rejected content_policy: with packet_ref %r, got %r"
            % (policy_packet["id"], reply),
        )

        # 4. Round cap: four messages with one fresh negotiation_id. The first
        # three are not negotiation_limit:; the fourth is.
        messages = make_limit_messages(uuid.uuid4().hex[:12])
        replies = []
        for index, message in enumerate(messages[:3], start=1):
            _log("step 4/4: round %d/4 (same negotiation_id)" % index)
            _log("  sent: " + _compact(message))
            reply = self.send(message)
            _log("  reply: " + _compact(reply))
            replies.append(reply)
            self.check(
                "step 4 round %d" % index,
                not str(reply.get("reason", "")).startswith("negotiation_limit:"),
                "round %d of a fresh negotiation_id must not be negotiation_limit:"
                % index,
            )
        last = messages[3]
        _log("step 4/4: round 4/4 (same negotiation_id)")
        _log("  sent: " + _compact(last))
        reply = self.send(last)
        _log("  reply: " + _compact(reply))
        self.check(
            "step 4 round 4",
            reply.get("status") == "rejected"
            and str(reply.get("reason", "")).startswith("negotiation_limit:"),
            "the 4th message of one negotiation_id must be negotiation_limit:, got %r"
            % (reply,),
        )

        if self.failures:
            _log("RESULT: FAIL - %d expectation(s) did not hold" % len(self.failures))
            for failure in self.failures:
                _log("  " + failure)
            return 1
        _log("RESULT: PASS - all scenario expectations held")
        return 0


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sender for the stage 0 template demo.")
    parser.add_argument(
        "--peer",
        required=True,
        help="receiver base URL, for example http://127.0.0.1:8002",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP timeout in seconds (default 30)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    args = parse_args(argv)
    return Demo(args.peer, args.timeout).run()


if __name__ == "__main__":
    raise SystemExit(main())
