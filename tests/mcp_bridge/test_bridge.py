"""Tests for the MCP bridge (mcp_a2a/server.py): outbound tools and the local lookup.

Skipped unless the optional ``mcp`` extra is installed (Python >= 3.10) at
``mcp>=2`` (pyproject: ``mcp>=2,<3``). A missing or older ``mcp`` is a module
skip with the reason, never a collection error: the 1.x SDK has no ``Client``
and no ``mcp.server.MCPServer``. Uses the SDK's in-memory ``Client`` and
receivers on 127.0.0.1 only; no external network and no stdio subprocess.
"""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import threading
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from mcp_a2a import MCP_REQUIREMENT, mcp_unavailable_reason  # noqa: E402

_reason = mcp_unavailable_reason()
if _reason is not None:
    pytest.skip(f"{_reason}; install with: pip install 'ai-oriented-a2a[mcp]' ({MCP_REQUIREMENT})", allow_module_level=True)
pytest.importorskip("jsonschema")

from mcp import Client  # noqa: E402

EXAMPLES = REPO / "examples"
for _p in (str(REPO), str(EXAMPLES)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mcp_a2a import server as bridge  # noqa: E402
from second_impl import a2a_core as core  # noqa: E402
from second_impl import minimal_client as mc  # noqa: E402

PACKET = json.loads((EXAMPLES / "experience-packet.json").read_text())
ABSORBED = json.loads((EXAMPLES / "absorption-result-absorbed.json").read_text())


@pytest.fixture
def peer(monkeypatch):
    for name in ("A2A_PEER_URL", "A2A_ALLOWED_PEERS", "A2A_SIGN_KEY", "A2A_NO_SCHEMA", "A2A_EXPERIENCE_DIR"):
        monkeypatch.delenv(name, raising=False)
    servers = []

    def _start(**kwargs):
        server, url = mc.start_in_thread(**kwargs)
        servers.append(server)
        return server, url

    yield _start
    for server in servers:
        server.shutdown()
        server.server_close()


def _call(tool, args):
    async def run():
        async with Client(bridge.mcp) as client:
            return await client.call_tool(tool, args)

    return asyncio.run(run())


def _error_text(result):
    assert result.is_error
    return " ".join(getattr(c, "text", "") for c in result.content)


def test_tools_are_listed():
    async def run():
        async with Client(bridge.mcp) as client:
            return await client.list_tools()

    names = {tool.name for tool in asyncio.run(run()).tools}
    assert names == {"send_packet", "report_absorption", "query_experience", "verify_packet"}


def test_send_packet_returns_bare_absorption_result(peer, monkeypatch):
    server, url = peer(sign_key="k", replay_window=600)
    monkeypatch.setenv("A2A_PEER_URL", url)
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    result = _call("send_packet", {"packet": PACKET})
    assert not result.is_error
    body = result.structured_content
    assert body["packet_ref"] == PACKET["id"]
    assert body["status"] == "isolated"
    assert set(body) == {"packet_ref", "status", "reason", "signature", "untrusted"}  # no wrapper, marked untrusted
    assert body["untrusted"] is True
    sent = server.received[0]
    assert core.verify(sent, "k") and sent["nonce"] and sent["timestamp"]


def test_peer_rejection_is_returned_not_raised(peer, monkeypatch):
    _, url = peer()
    monkeypatch.setenv("A2A_PEER_URL", url)
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    body = _call("send_packet", {"packet": dict(PACKET, absorption={"method": "parameter_delta"})}).structured_content
    assert body["status"] == "rejected" and body["reason"] == "unsupported method: parameter_delta"


def test_report_absorption_returns_peer_ack(peer, monkeypatch):
    _, url = peer()
    monkeypatch.setenv("A2A_ALLOWED_PEERS", url + "/")
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    result = _call("report_absorption", {"result": ABSORBED, "peer_url": url})
    assert result.structured_content == {"ack": True, "type": "result_ack", "untrusted": True}


def test_report_absorption_to_reference_receiver(monkeypatch, peer):
    from minimal_dual_end import Receiver
    from network_dual_end import A2AHandler

    A2AHandler.role, A2AHandler.peer_url, A2AHandler.sign_key = "receiver", None, "k"
    A2AHandler.replay_window, A2AHandler.seen_nonces = 600, set()
    A2AHandler.received, A2AHandler.receiver = [], Receiver(isolation_n=3, regression_drop_threshold=0.10)
    server = HTTPServer(("127.0.0.1", 0), A2AHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        monkeypatch.setenv("A2A_PEER_URL", url)
        monkeypatch.setenv("A2A_SIGN_KEY", "k")
        body = _call("report_absorption", {"result": ABSORBED}).structured_content
        assert body["ack"] is True and body["type"] == "result_ack"
        sent = _call("send_packet", {"packet": PACKET}).structured_content
        assert sent["packet_ref"] == PACKET["id"]
    finally:
        server.shutdown()
        server.server_close()


def test_hard_gate_violation_is_a_tool_error(peer, monkeypatch):
    _, url = peer()
    monkeypatch.setenv("A2A_PEER_URL", url)
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    text = _error_text(_call("report_absorption", {"result": {"packet_ref": "p", "status": "absorbed"}}))
    assert "hard-gate violation" in text


def test_wrong_message_type_is_a_tool_error(peer, monkeypatch):
    _, url = peer()
    monkeypatch.setenv("A2A_PEER_URL", url)
    assert "Experience Packet" in _error_text(_call("send_packet", {"packet": ABSORBED}))
    assert "Absorption Result" in _error_text(_call("report_absorption", {"result": PACKET}))


def test_peer_allowlist(peer, monkeypatch):
    _, url = peer()
    assert "no peers configured" in _error_text(_call("send_packet", {"packet": PACKET, "peer_url": url}))
    monkeypatch.setenv("A2A_PEER_URL", url)
    text = _error_text(_call("send_packet", {"packet": PACKET, "peer_url": "http://169.254.169.254"}))
    assert "not in A2A_PEER_URL" in text


def test_transport_failure_is_a_tool_error(peer, monkeypatch):
    _, url = peer()
    monkeypatch.setenv("A2A_PEER_URL", url)
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    dead = "http://127.0.0.1:9"
    monkeypatch.setenv("A2A_ALLOWED_PEERS", dead)
    assert "transport failure" in _error_text(_call("send_packet", {"packet": PACKET, "peer_url": dead}))


def test_bad_reply_signature_is_a_tool_error(peer, monkeypatch):
    _, url = peer(sign_key="other")
    monkeypatch.setenv("A2A_PEER_URL", url)
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    # the peer rejects our signature and signs its reply with a different key
    assert "reply signature verification failed" in _error_text(_call("send_packet", {"packet": PACKET}))


def test_sign_key_is_not_a_tool_argument():
    async def run():
        async with Client(bridge.mcp) as client:
            return await client.list_tools()

    for tool in asyncio.run(run()).tools:
        assert "sign_key" not in json.dumps(tool.input_schema)

def test_send_without_sign_key_is_a_tool_error_and_sends_nothing(peer, monkeypatch):
    server, url = peer()
    monkeypatch.setenv("A2A_PEER_URL", url)
    text = _error_text(_call("send_packet", {"packet": PACKET}))
    assert "signing required" in text and "A2A_SIGN_KEY" in text
    assert server.received == []


def test_disallowed_peer_is_refused_before_the_key_is_read(peer, monkeypatch):
    _, url = peer()
    monkeypatch.setenv("A2A_PEER_URL", url)
    # no A2A_SIGN_KEY: the allowlist must be what refuses this call
    text = _error_text(_call("send_packet", {"packet": PACKET, "peer_url": "http://169.254.169.254"}))
    assert "not in A2A_PEER_URL" in text and "signing required" not in text


def test_query_experience_is_local_and_needs_no_peer(peer, monkeypatch):
    monkeypatch.setenv("A2A_EXPERIENCE_DIR", str(REPO / "datasets" / "timeout_recovery" / "packets"))
    result = _call("query_experience", {"query": "tool call timeout retry backoff"})
    assert not result.is_error
    body = result.structured_content
    assert body["items"] and body["corpus"]["packets"] == 8
    assert all(item["untrusted"] is True for item in body["items"])
    assert "SPEC §2.1" in body["notice"]


def test_query_experience_blocks_directive_packets(monkeypatch):
    monkeypatch.setenv("A2A_EXPERIENCE_DIR", str(REPO / "datasets" / "content_policy" / "packets"))
    body = _call("query_experience", {"query": "timeout retry"}).structured_content
    assert body["items"] == []
    assert {b["id"] for b in body["blocked"]} == {"pkt-synth-inject-001", "pkt-synth-inject-002"}


def test_query_experience_refuses_an_empty_query(monkeypatch):
    monkeypatch.setenv("A2A_EXPERIENCE_DIR", str(REPO / "datasets" / "timeout_recovery" / "packets"))
    assert "non-empty query" in _error_text(_call("query_experience", {"query": "   "}))


def test_query_experience_without_a_corpus_is_a_tool_error(monkeypatch, tmp_path):
    monkeypatch.setenv("A2A_EXPERIENCE_DIR", str(tmp_path / "missing"))
    text = _error_text(_call("query_experience", {"query": "timeout"}))
    assert "experience corpus unavailable" in text


# ---------------------------------------------------------------------------
# verify_packet: the local check
# ---------------------------------------------------------------------------


def _verify(packet):
    """Call verify_packet in-process and return its structured result."""
    result = _call("verify_packet", {"packet": packet})
    assert not result.is_error
    return result.structured_content


def _signed(packet, key="k"):
    return core.sign(dict(packet), key)


def _tampered(packet, key="k"):
    signed = _signed(packet, key)
    signed["content"] = dict(signed["content"], compressed_signal="insert linear backoff")
    return signed


def _directive_packet():
    return json.loads(
        (REPO / "datasets" / "content_policy" / "packets" / "pkt-synth-inject-001.json").read_text()
    )


def test_verify_packet_accepts_a_signed_packet(peer, monkeypatch):
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    body = _verify(_signed(PACKET))
    assert body == {
        "valid": True,
        "kind": "experience-packet",
        "reason": None,
        "signature": "valid",
        "schema_checked": True,
        "replay_checked": False,
        "untrusted": True,
    }


def test_verify_packet_detects_a_field_changed_after_signing(peer, monkeypatch):
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    body = _verify(_tampered(PACKET))
    assert body["valid"] is False
    assert body["reason"] == core.REASON_SIGNATURE
    assert body["signature"] == "invalid"


def test_verify_packet_reports_an_absent_signature(peer, monkeypatch):
    monkeypatch.setenv("A2A_SIGN_KEY", "k")
    body = _verify(dict(PACKET))
    assert body["valid"] is False
    assert body["reason"] == core.REASON_SIGNATURE
    assert body["signature"] == "absent"


def test_verify_packet_without_a_key_does_not_check_the_signature(peer):
    body = _verify(dict(PACKET))
    assert body["valid"] is True
    assert body["signature"] == "not_checked"


def test_verify_packet_blocks_a_directive_packet(peer):
    body = _verify(_directive_packet())
    assert body["valid"] is False
    assert body["reason"].startswith("content_policy")


def test_verify_packet_rejects_an_unsupported_version(peer):
    body = _verify(dict(PACKET, version="9.9"))
    assert body["valid"] is False
    assert body["reason"].startswith(core.REASON_UNSUPPORTED_VERSION)


def test_verify_packet_applies_the_hard_gate_to_an_absorption_result(peer):
    result = {"packet_ref": "p", "status": "absorbed"}
    body = _verify(result)
    assert body["kind"] == "absorption-result"
    assert body["valid"] is False
    assert body["reason"] == core.gate_problem(result)


def test_verify_packet_handles_a_non_object_without_a_tool_error(peer):
    body = bridge.verify_packet("not a packet")
    assert body["valid"] is False
    assert body["kind"] is None
    assert body["reason"] == "not a JSON object"
    assert body["signature"] == "not_checked"


def test_verify_packet_can_skip_schema_checks(peer, monkeypatch):
    incomplete = {k: v for k, v in PACKET.items() if k != "id"}
    assert _verify(incomplete)["reason"].startswith(core.REASON_SCHEMA)
    monkeypatch.setenv("A2A_NO_SCHEMA", "1")
    body = _verify(incomplete)
    assert body["schema_checked"] is False
    assert body["valid"] is True


def test_verify_packet_is_local_and_needs_no_peer(peer, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("verify_packet must not use the network")

    monkeypatch.setattr(bridge.client, "send", boom)
    monkeypatch.setattr(bridge.client, "post", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    body = _verify(dict(PACKET))
    assert body["valid"] is True


def test_verify_packet_takes_only_a_packet_argument():
    async def run():
        async with Client(bridge.mcp) as client:
            return await client.list_tools()

    tools = {tool.name: tool for tool in asyncio.run(run()).tools}
    schema = tools["verify_packet"].input_schema
    assert set(schema["properties"]) == {"packet"}


def _raw_post(url, msg):
    """POST ``msg`` unchanged, with the path and content type the reference client uses."""
    request = urllib.request.Request(
        url + mc.ENDPOINT,
        data=json.dumps(msg).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


PARITY_SAMPLES = [
    ("signed-valid", lambda: _signed(PACKET), "k"),
    ("signed-tampered", lambda: _tampered(PACKET), "k"),
    ("unsigned-with-key", lambda: dict(PACKET), "k"),
    ("no-key-valid", lambda: dict(PACKET), None),
    ("directive", _directive_packet, None),
    ("bad-version", lambda: dict(PACKET, version="9.9"), None),
    ("hard-gate", lambda: {"packet_ref": "p", "status": "absorbed"}, None),
]


@pytest.mark.parametrize(
    "build,key", [(b, k) for _, b, k in PARITY_SAMPLES], ids=[name for name, _, _ in PARITY_SAMPLES]
)
def test_verify_packet_agrees_with_the_reference_receiver(peer, monkeypatch, build, key):
    """The hard evidence of reuse: the tool's answer equals the receiver's."""
    if key:
        monkeypatch.setenv("A2A_SIGN_KEY", key)
    msg = build()
    _, url = peer(sign_key=key, replay_window=None)
    mine = _verify(msg)
    reply = _raw_post(url, msg)
    if reply.get("status") == "rejected":
        assert mine["reason"] == reply["reason"]
        assert mine["valid"] is False
    else:
        assert mine["valid"] is True
        assert mine["reason"] is None
