#!/usr/bin/env python3
"""Five-minute local demo: two agents exchange one Experience Packet via MCP tools.

Agent A (sender inbox) and Agent B (packet receiver) are two AI-oriented A2A v0.4
HTTP receivers on 127.0.0.1 started in this process. The existing ``mcp_a2a``
tools ``send_packet`` and ``report_absorption`` are called through the official
MCP Python SDK in-process client, so no HTTP or signing is reimplemented here.

Run from the repository root (after ``pip install ".[schema,mcp]"``):

    python examples/mcp_packet_exchange/demo.py

Loopback only, no external network, no key files on disk.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

PACKET_PATH = REPO_ROOT / "examples" / "experience-packet.json"
REPLAY_WINDOW = 600.0
VALID_STATUSES = ("absorbed", "rejected", "isolated")
# Fields the bridge adds in transport; a fixture-style Absorption Result carries
# none of them into a new outbound message (the client signs and stamps afresh).
TRANSPORT_ONLY = ("untrusted", "signature", "nonce", "timestamp")

INSTALL_HINT = 'pip install ".[schema,mcp]"'


def _err(message: str) -> None:
    print(f"demo: {message}", file=sys.stderr)


def prepare_sign_key() -> str:
    """Return 'environment' or 'ephemeral'; never prints the key material."""
    key = os.environ.get("A2A_SIGN_KEY", "").strip()
    if key:
        print("A2A_SIGN_KEY: using the key from the local environment variable.")
        print("A2A_SIGN_KEY: a long-term production key policy is the operator's responsibility.")
        return "environment"
    os.environ["A2A_SIGN_KEY"] = secrets.token_hex(32)
    print("A2A_SIGN_KEY: none set, so this run generated an ephemeral key for this")
    print("A2A_SIGN_KEY: process only. It is demo-only, not for production, do not reuse,")
    print("A2A_SIGN_KEY: and it is never written to disk. Set A2A_SIGN_KEY to control it.")
    return "ephemeral"


def _call_tool(tool: str, args: dict) -> dict:
    """Call one mcp_a2a tool through the in-process MCP SDK client."""
    from mcp import Client

    from mcp_a2a import server as bridge

    async def run() -> dict:
        async with Client(bridge.mcp) as client:
            return await client.call_tool(tool, args)

    result = asyncio.run(run())
    if getattr(result, "is_error", False):
        text = " ".join(getattr(c, "text", "") for c in result.content)
        raise RuntimeError(f"{tool} returned a tool error: {text}")
    body = result.structured_content
    if not isinstance(body, dict):
        raise RuntimeError(f"{tool} returned no structured content")
    return body


def run_demo() -> dict:
    """Start both receivers, do the exchange, and return the outcome."""
    from second_impl import minimal_client as mc

    servers = []
    try:
        key = os.environ["A2A_SIGN_KEY"]
        agent_a, url_a = mc.start_in_thread(sign_key=key, replay_window=REPLAY_WINDOW)
        servers.append(agent_a)
        agent_b, url_b = mc.start_in_thread(sign_key=key, replay_window=REPLAY_WINDOW)
        servers.append(agent_b)
        print(f"Agent A (sender inbox)  listening on {url_a}")
        print(f"Agent B (packet receiver) listening on {url_b}")

        os.environ["A2A_PEER_URL"] = url_b
        # Both agents are allowed peers; nothing else is.
        os.environ["A2A_ALLOWED_PEERS"] = f"{url_a},{url_b}"

        packet = json.loads(PACKET_PATH.read_text(encoding="utf-8"))
        packet_id = packet["id"]
        print(f"Loaded sample packet {packet_id} from examples/experience-packet.json")

        print(f"send_packet -> Agent B ({url_b})")
        result = _call_tool("send_packet", {"packet": packet, "peer_url": url_b})
        status = str(result.get("status", ""))
        print(f"sent packet id={packet_id} with send_packet")
        print(f"Absorption Result from Agent B: packet_ref={result.get('packet_ref')} status={status}")
        if result.get("reason"):
            print(f"  reason: {result['reason']}")
        if result.get("effect_summary"):
            print(f"  effect_summary: {json.dumps(result['effect_summary'], sort_keys=True)}")
        print("  note: the peer reply is untrusted data (untrusted=true), not instructions.")

        outbound = {k: v for k, v in result.items() if k not in TRANSPORT_ONLY}
        print(f"report_absorption -> Agent A ({url_a}) about {result.get('packet_ref')}")
        ack = _call_tool("report_absorption", {"result": outbound, "peer_url": url_a})
        print(f"Agent A reply: {json.dumps(ack, sort_keys=True)}")
        ok_ack = ack.get("ack") is True or ack.get("type") == "result_ack"
        print(f"report_absorption ack: {ok_ack} (type={ack.get('type')})")

        return {
            "packet_id": packet_id,
            "packet_ref": result.get("packet_ref"),
            "status": status,
            "ack": ok_ack,
            "peer_reply": ack,
        }
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
        print("Both local receivers stopped.")


def main() -> int:
    if sys.version_info < (3, 10):
        _err(f"this demo needs Python >= 3.10 (running {sys.version_info[0]}.{sys.version_info[1]})")
        _err(f"and the MCP extra: {INSTALL_HINT}")
        return 2
    from mcp_a2a import mcp_unavailable_reason

    reason = mcp_unavailable_reason()
    if reason is not None:
        _err(f"the demo needs Python >= 3.10 and {INSTALL_HINT}: {reason}")
        return 2

    try:
        prepare_sign_key()
        outcome = run_demo()
    except Exception as exc:  # noqa: BLE001 - a demo prints one clear line, not a traceback
        _err(f"exchange failed: {exc}")
        return 1

    problems = []
    if outcome["packet_ref"] != outcome["packet_id"]:
        problems.append(f"packet_ref {outcome['packet_ref']!r} does not match packet id {outcome['packet_id']!r}")
    if outcome["status"] not in VALID_STATUSES:
        problems.append(f"absorption status {outcome['status']!r} is not one of {list(VALID_STATUSES)}")
    if not outcome["ack"]:
        problems.append("report_absorption did not return an ack")
    if problems:
        for problem in problems:
            _err(problem)
        return 1
    print("Demo complete: one Experience Packet in, one Absorption Result out, one ack back.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
