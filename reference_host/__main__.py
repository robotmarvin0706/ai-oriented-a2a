"""Command line interface for the standalone reference host.

Every subcommand prints JSON to stdout so the output is machine readable.

    serve      --port N --state-dir DIR [--sign-key K] [--replay-window S]
               [--core-constraint TEXT ...] [--max-rounds N]
    demo-send  --url URL [--packet PATH] [--sign-key K]
    list       --state-dir DIR
    show       PACKET_ID --state-dir DIR
    absorb     PACKET_ID --scope SCOPE --state-dir DIR [--report-url URL]
               [--sign-key K]
    rollback   DELTA_ID --reason TEXT --state-dir DIR
    status     --state-dir DIR
    audit      --state-dir DIR

``serve`` binds to 127.0.0.1 only. ``absorb`` and ``rollback`` are local
commands: no network message can reach them.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from ai_oriented_a2a import DEFAULT_MAX_NEGOTIATION_ROUNDS

from . import gate
from .checks import FIXTURES_DIR
from .receiver import serve as serve_receiver
from .store import HostStore

DEFAULT_DEMO_PACKET = FIXTURES_DIR / "demo_packet_timeout_recovery.json"


def _emit(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def _fail(message: str, code: int = 2) -> int:
    sys.stderr.write("reference_host: %s\n" % (message,))
    return code


def _load_packet(path: Optional[str]) -> Dict[str, Any]:
    packet_path = Path(path) if path else DEFAULT_DEMO_PACKET
    return json.loads(packet_path.read_text(encoding="utf-8"))


def cmd_serve(args: argparse.Namespace) -> int:
    return serve_receiver(
        args.state_dir,
        port=args.port,
        sign_key=args.sign_key,
        replay_window=args.replay_window,
        core_constraints=args.core_constraint,
        max_rounds=args.max_rounds,
    )


def cmd_demo_send(args: argparse.Namespace) -> int:
    from ai_oriented_a2a.transport import send_message

    packet = _load_packet(args.packet)
    reply = send_message(args.url, packet, sign_key=args.sign_key)
    _emit(reply)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    with HostStore(args.state_dir) as store:
        packets = store.list_packets()
    _emit(
        {
            "state_dir": str(args.state_dir),
            "count": len(packets),
            "packets": [
                {
                    "packet_id": p["packet_id"],
                    "state": p["state"],
                    "received_at": p["received_at"],
                    "sha256": p["sha256"],
                    "provenance": p["provenance"],
                    "local_reason": p["local_reason"],
                }
                for p in packets
            ],
        }
    )
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    with HostStore(args.state_dir) as store:
        packet = store.get_packet(args.packet_id)
        if packet is None:
            return _fail("no packet with id %s" % (args.packet_id,), 1)
        deltas = [d for d in store.list_deltas() if d["packet_id"] == args.packet_id]
        audit = store.audit_log(args.packet_id)
    _emit({"packet": packet, "deltas": deltas, "audit": audit})
    return 0


def cmd_absorb(args: argparse.Namespace) -> int:
    with HostStore(args.state_dir) as store:
        try:
            result = gate.absorb(
                store,
                args.packet_id,
                args.scope,
                report_url=args.report_url,
                sign_key=args.sign_key,
            )
        except gate.GateError as exc:
            return _fail(str(exc), 1)
    _emit(result)
    return 0 if result.get("status") == "absorbed" else 1


def cmd_rollback(args: argparse.Namespace) -> int:
    with HostStore(args.state_dir) as store:
        try:
            result = gate.rollback(store, args.delta_id, args.reason)
        except gate.GateError as exc:
            return _fail(str(exc), 1)
    _emit(result)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    with HostStore(args.state_dir) as store:
        _emit(store.status())
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    with HostStore(args.state_dir) as store:
        events = store.audit_log()
    _emit({"state_dir": str(args.state_dir), "count": len(events), "events": events})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reference_host",
        description=(
            "Standalone local reference host for AI-oriented A2A v0.4: "
            "quarantine, explicit absorption, local verification and rollback."
        ),
    )
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="run the loopback receiver")
    p_serve.add_argument("--port", type=int, default=8010)
    p_serve.add_argument("--state-dir", required=True)
    p_serve.add_argument("--sign-key", default=None)
    p_serve.add_argument("--replay-window", type=float, default=None)
    p_serve.add_argument("--core-constraint", action="append", default=[])
    p_serve.add_argument(
        "--max-rounds", type=int, default=DEFAULT_MAX_NEGOTIATION_ROUNDS
    )
    p_serve.set_defaults(func=cmd_serve)

    p_send = sub.add_parser("demo-send", help="send the demo packet to a host")
    p_send.add_argument("--url", required=True)
    p_send.add_argument("--packet", default=None)
    p_send.add_argument("--sign-key", default=None)
    p_send.set_defaults(func=cmd_demo_send)

    p_list = sub.add_parser("list", help="list quarantined packets")
    p_list.add_argument("--state-dir", required=True)
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="show one packet with its deltas and audit")
    p_show.add_argument("packet_id")
    p_show.add_argument("--state-dir", required=True)
    p_show.set_defaults(func=cmd_show)

    p_absorb = sub.add_parser("absorb", help="absorb one quarantined packet")
    p_absorb.add_argument("packet_id")
    p_absorb.add_argument("--scope", required=True)
    p_absorb.add_argument("--state-dir", required=True)
    p_absorb.add_argument("--report-url", default=None)
    p_absorb.add_argument("--sign-key", default=None)
    p_absorb.set_defaults(func=cmd_absorb)

    p_rollback = sub.add_parser("rollback", help="undo one active delta")
    p_rollback.add_argument("delta_id")
    p_rollback.add_argument("--reason", required=True)
    p_rollback.add_argument("--state-dir", required=True)
    p_rollback.set_defaults(func=cmd_rollback)

    p_status = sub.add_parser("status", help="show host state")
    p_status.add_argument("--state-dir", required=True)
    p_status.set_defaults(func=cmd_status)

    p_audit = sub.add_parser("audit", help="show the append-only audit log")
    p_audit.add_argument("--state-dir", required=True)
    p_audit.set_defaults(func=cmd_audit)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
