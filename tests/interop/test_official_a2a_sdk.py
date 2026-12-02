"""Official Python A2A SDK (``a2a-sdk==1.4.0``) interop against a local relay.

This tests one narrow path: the official package's ``JsonRpcTransport``
``SendMessage`` against a local ``POST /a2a/v1`` on ``127.0.0.1``, carrying a
signed Experience Packet whose integer fields the SDK rewrites to doubles on
the wire (``json_format`` turns ``3600`` into ``3600.0``). It asserts that the
relay's HMAC verification still passes, that the write is accepted on the
``1.0`` ``A2A-Version`` line, and that the official SDK parses the reply
Message, including its ``contextId``.

It does not cover other language SDKs (JS/Java), streaming, the HTTP+JSON
``/message:send`` binding, gRPC, or the live host. The SDK is a test-only
dependency: ``pip install '.[schema,official-a2a]'``. Without it, this module
is skipped, and the rest of the local suite does not need it.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
# The small local-server helpers live next to this file; import them as a
# plain module instead of declaring a pytest plugin (that would collect the
# relay tests twice).
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

pytest.importorskip("a2a")

if sys.version_info < (3, 10):
    pytest.skip("the official A2A SDK needs Python >= 3.10", allow_module_level=True)

import httpx  # noqa: E402
from google.protobuf import json_format, struct_pb2  # noqa: E402
from a2a.client.transports.jsonrpc import JsonRpcTransport  # noqa: E402
from a2a.types.a2a_pb2 import (  # noqa: E402
    AgentCard,
    Message,
    Part,
    Role,
    SendMessageRequest,
)

from ai_oriented_a2a import relay as relay_mod  # noqa: E402
from ai_oriented_a2a.protocol import sign_message, verify_message  # noqa: E402
from test_relay import WRITER_A_KEY, _packet_with_n, _write_keys  # noqa: E402

REQUEST_CONTEXT_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


@pytest.fixture
def local_relay(tmp_path):
    """A relay bound to the default host with ``port=0`` and temp directories."""
    keys_file = _write_keys(tmp_path / "writer-keys.json")
    quarantine = tmp_path / "quarantine"
    config = relay_mod.build_config(
        ["--keys-file", str(keys_file), "--quarantine-dir", str(quarantine), "--port", "0"]
    )
    assert config.host == "127.0.0.1"
    server = relay_mod.make_relay_server(config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    endpoint = f"http://{config.host}:{server.server_address[1]}{relay_mod.JSONRPC_ENDPOINT}"
    try:
        yield endpoint, quarantine
    finally:
        server.shutdown()
        server.server_close()


def _value_to_python(value):
    """Convert a protobuf ``Value`` into plain Python objects."""
    kind = value.WhichOneof("kind")
    if kind == "struct_value":
        return {key: _value_to_python(item) for key, item in value.struct_value.fields.items()}
    if kind == "list_value":
        return [_value_to_python(item) for item in value.list_value.values]
    if kind == "bool_value":
        return value.bool_value
    if kind == "number_value":
        return value.number_value
    if kind == "string_value":
        return value.string_value
    return None


def _send_via_official_sdk(url, packet):
    """Send ``packet`` with the official SDK and return the reply Message."""
    value = struct_pb2.Value()
    # This rewriting of integers to doubles on the wire is the point of the test.
    json_format.ParseDict(packet, value)
    request = SendMessageRequest(
        message=Message(
            message_id="msg-sdk-1",
            context_id=REQUEST_CONTEXT_ID,
            role=Role.ROLE_USER,
            parts=[Part(data=value, media_type="application/json")],
            extensions=[relay_mod.MAPPING_EXTENSION_URI],
        )
    )

    async def _roundtrip():
        async with httpx.AsyncClient(timeout=10) as client:
            # In-memory AgentCard: no Agent Card fetch, and GET
            # /.well-known/agent-card.json stays 404 on the relay.
            transport = JsonRpcTransport(client, AgentCard(), url)
            return await transport.send_message(request)

    response = asyncio.run(_roundtrip())
    assert response.WhichOneof("payload") == "message"
    return response.message


def test_official_sdk_send_message_is_isolated_and_echoes_context_id(local_relay):
    """A signed write over the official SDK passes HMAC and gets a reply."""
    url, quarantine = local_relay
    packet = sign_message(_packet_with_n("pkt-sdk-1", n=3600), WRITER_A_KEY)
    message = _send_via_official_sdk(url, packet)

    # The SDK parses the reply Message, with the agent role.
    assert message.role == Role.ROLE_AGENT
    assert relay_mod.MAPPING_EXTENSION_URI in message.extensions
    assert len(message.parts) == 1
    assert message.parts[0].media_type == "application/json"
    data = _value_to_python(message.parts[0].data)

    # HMAC still passes after the SDK doubled the signed integers.
    result = verify_message(data, WRITER_A_KEY)
    assert result is True
    assert data["status"] == "isolated"
    assert data["reason"].startswith(relay_mod.QUARANTINE_REASON_PREFIX)

    # The reply echoes the request contextId; messageId is newly generated.
    assert message.context_id == REQUEST_CONTEXT_ID
    assert message.message_id.startswith("pkt-")
    assert message.message_id != "msg-sdk-1"

    # The write was accepted: a 1.0-line request, quarantined once. The stored
    # packet proves the SDK rewrote the signed integer 3600 to the double 3600.0.
    stored = sorted(p for p in quarantine.iterdir() if p.suffix == ".json")
    assert [p.name for p in stored] == ["pkt-sdk-1.json"]
    written = json.loads(stored[0].read_text())
    assert written["content"]["repro"]["n"] == 3600.0
    assert isinstance(written["content"]["repro"]["n"], float)
