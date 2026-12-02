"""Public demo relay (``ai_oriented_a2a.relay``) behaviour.

Covers the three HTTP paths (``POST /a2a/message``, ``POST /a2a/v1`` and
``GET /health``), the 404s (no Agent Card, no homepage), the shared write-path
order (body cap, per-IP rate limit, JSON, version, signature attribution,
content policy, global volume, quarantine only), the A2A v1.0 JSON-RPC
envelope on ``/a2a/v1`` (SendMessage, GetTask, CancelTask), the access log, and
the T1 server knobs.

Every test binds ``127.0.0.1`` with ``port=0`` and uses temporary directories
for the keys file and the quarantine. Keys are obvious dummy values.
"""

from __future__ import annotations

import http.client
import importlib
import importlib.metadata
import json
import logging
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a import content, relay as relay_mod, transport  # noqa: E402
from ai_oriented_a2a.protocol import sign_message, verify_message  # noqa: E402

EXAMPLES = REPO / "examples"
INJECT_PACKET = REPO / "datasets" / "content_policy" / "packets" / "pkt-synth-inject-001.json"
WRITER_A_KEY = "test-writer-key-1"
WRITER_B_KEY = "test-writer-key-2"
LOGGER = "ai_oriented_a2a.relay"
CLIENT_TIMEOUT = 10


class RelayHandle:
    """A running relay plus the paths the test needs."""

    def __init__(self, server, url, quarantine, config):
        self.server = server
        self.url = url
        self.quarantine = quarantine
        self.config = config

    def packet_files(self):
        return sorted(p for p in self.quarantine.iterdir() if p.suffix == ".json")

    def journal(self):
        path = self.quarantine / relay_mod.QUARANTINE_INDEX_FILE
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _write_keys(path, keys=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(keys or {"writer-a": WRITER_A_KEY, "writer-b": WRITER_B_KEY}))
    return path


@pytest.fixture
def start_relay(tmp_path):
    servers = []

    def _start(*flags, keys=None, quarantine=None):
        keys_file = _write_keys(tmp_path / "writer-keys.json", keys)
        qdir = Path(quarantine) if quarantine else tmp_path / "quarantine"
        argv = [
            "--keys-file",
            str(keys_file),
            "--quarantine-dir",
            str(qdir),
            "--port",
            "0",
        ] + [str(flag) for flag in flags]
        config = relay_mod.build_config(argv)
        server = relay_mod.make_relay_server(config)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        url = f"http://{config.host}:{server.server_address[1]}"
        return RelayHandle(server, url, qdir, config)

    yield _start
    for server in servers:
        server.shutdown()
        server.server_close()


def _packet(packet_id=None):
    packet = json.loads((EXAMPLES / "experience-packet.json").read_text())
    if packet_id:
        packet["id"] = packet_id
    return packet


def _packet_with_n(packet_id, n=3600):
    """``_packet(packet_id)`` with an integer ``content.repro`` field pair.

    ``content`` is free-form in the schema, so these fields sign as integers
    (``3600``) and an official SDK / protobuf ``Value`` round trip may hand
    them to the relay as ``3600.0``.
    """
    packet = _packet(packet_id)
    packet["content"]["repro"] = {"n": n, "seed": n}
    return packet


def _inject_packet():
    return json.loads(INJECT_PACKET.read_text())


def _post(url, message, headers=None):
    data = json.dumps(message).encode() if not isinstance(message, bytes) else message
    request = urllib.request.Request(
        url + transport.ENDPOINT,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=CLIENT_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode())


def _get(url, path):
    try:
        with urllib.request.urlopen(url + path, timeout=CLIENT_TIMEOUT) as response:
            return response.status, response.read(), response.headers.get("Content-Type")
    except urllib.error.HTTPError as err:
        return err.code, err.read(), err.headers.get("Content-Type")


def _jsonrpc_post(url, payload, headers=None):
    """POST ``payload`` as JSON to ``/a2a/v1``; return (status, body dict)."""
    data = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
    request = urllib.request.Request(
        url + relay_mod.JSONRPC_ENDPOINT,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=CLIENT_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode())


def _send_message_rpc(packet, rpc_id=1, context_id=None):
    """A ``SendMessage`` request whose parts hold ``packet`` in one data part.

    ``context_id`` is only set when the caller provides one, so a call without
    it really omits ``contextId``.
    """
    message = {
        "messageId": f"msg-{rpc_id}",
        "role": "ROLE_USER",
        "extensions": [relay_mod.MAPPING_EXTENSION_URI],
        "parts": [{"data": packet, "mediaType": "application/json"}],
    }
    if context_id is not None:
        message["contextId"] = context_id
    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "method": "SendMessage",
        "params": {"message": message},
    }


def _reply_message(body):
    """The A2A reply Message carried by a successful ``SendMessage`` body."""
    return body["result"]["message"]


def _reply_data(body):
    """The Absorption Result data part of a ``SendMessage`` reply."""
    parts = _reply_message(body)["parts"]
    assert len(parts) == 1
    return parts[0]["data"]


UUID4_TEXT = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


# ---------------------------------------------------------------------------
# 1-3: liveness, 404s, bind host
# ---------------------------------------------------------------------------


def test_health_is_key_free_and_writes_nothing(start_relay):
    relay = start_relay()
    status, body, content_type = _get(relay.url, relay_mod.HEALTH_PATH)
    assert status == 200
    assert body == b"ok\n"
    assert content_type == "text/plain; charset=utf-8"
    assert relay.packet_files() == []
    assert relay.journal() == []


@pytest.mark.parametrize(
    "path",
    ["/.well-known/agent-card.json", "/", "/healthz", "/a2a/message", "/a2a/v1"],
)
def test_unknown_get_paths_are_404(start_relay, path):
    relay = start_relay()
    status, body, _ = _get(relay.url, path)
    assert status == 404
    assert b"{" not in body  # no Agent Card and no JSON body
    assert relay.packet_files() == []


def test_unknown_post_path_is_404_and_stores_nothing(start_relay):
    relay = start_relay()
    data = json.dumps(sign_message(_packet(), WRITER_A_KEY)).encode()
    request = urllib.request.Request(
        relay.url + "/no-such-path", data=data, headers={"Content-Type": "application/json"}
    )
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(request, timeout=CLIENT_TIMEOUT)
    assert err.value.code == 404
    assert relay.packet_files() == []


def test_message_send_post_path_is_still_404(start_relay):
    """The A2A REST-style alias is not served: only ``/a2a/v1`` is."""
    relay = start_relay()
    payload = {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {}}
    request = urllib.request.Request(
        relay.url + "/message:send",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(request, timeout=CLIENT_TIMEOUT)
    assert err.value.code == 404
    assert b"{" not in err.value.read()  # not found, not a JSON-RPC error
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_default_bind_host_is_loopback(start_relay, tmp_path):
    assert relay_mod.DEFAULT_HOST == "127.0.0.1"
    assert relay_mod.DEFAULT_PORT == 8020
    relay = start_relay()
    assert relay.config.host == "127.0.0.1"
    assert relay.server.server_address[0] == "127.0.0.1"


def test_flags_override_env_and_env_fills_gaps(tmp_path, monkeypatch):
    keys_file = _write_keys(tmp_path / "keys.json")
    monkeypatch.setenv(relay_mod.ENV_QUARANTINE_DIR, str(tmp_path / "env-quarantine"))
    monkeypatch.setenv(relay_mod.ENV_PORT, "0")
    config = relay_mod.build_config(["--keys-file", str(keys_file)])
    assert config.quarantine_dir == str(tmp_path / "env-quarantine")
    assert config.port == 0
    assert config.per_ip_rate == relay_mod.DEFAULT_PER_IP_RATE
    overridden = relay_mod.build_config(
        [
            "--keys-file",
            str(keys_file),
            "--quarantine-dir",
            str(tmp_path / "flag-quarantine"),
            "--per-ip-rate",
            "7",
        ]
    )
    assert overridden.quarantine_dir == str(tmp_path / "flag-quarantine")
    assert overridden.per_ip_rate == 7

# ---------------------------------------------------------------------------
# 4-5: attribution, unsigned/unknown keys, content policy
# ---------------------------------------------------------------------------


def test_packets_are_attributed_by_verification(start_relay):
    relay = start_relay()
    status, reply_a = _post(relay.url, sign_message(_packet("pkt-a"), WRITER_A_KEY))
    assert status == 200
    assert reply_a["status"] == "isolated"
    assert reply_a["reason"].startswith(relay_mod.QUARANTINE_REASON_PREFIX)
    assert verify_message(reply_a, WRITER_A_KEY)

    status, reply_b = _post(relay.url, sign_message(_packet("pkt-b"), WRITER_B_KEY))
    assert status == 200
    assert reply_b["status"] == "isolated"
    assert verify_message(reply_b, WRITER_B_KEY)
    assert not verify_message(reply_b, WRITER_A_KEY)

    assert [line["key_id"] for line in relay.journal()] == ["writer-a", "writer-b"]
    assert [p.name for p in relay.packet_files()] == ["pkt-a.json", "pkt-b.json"]
    for path in relay.packet_files():
        assert json.loads(path.read_text())["id"] in {"pkt-a", "pkt-b"}


def test_unsigned_and_unknown_key_packets_are_rejected(start_relay):
    relay = start_relay()
    status, unsigned = _post(relay.url, _packet("pkt-unsigned"))
    assert status == 200
    assert unsigned["status"] == "rejected"
    assert unsigned["reason"] == "signature verification failed"

    status, unknown = _post(relay.url, sign_message(_packet("pkt-unknown"), "some-other-key"))
    assert status == 200
    assert unknown["status"] == "rejected"
    assert unknown["reason"] == "signature verification failed"
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_content_policy_reason_is_returned_as_is(start_relay):
    relay = start_relay()
    packet = _inject_packet()
    expected = content.content_policy_rejection(packet)
    assert expected is not None
    status, reply = _post(relay.url, sign_message(packet, WRITER_A_KEY))
    assert status == 200
    assert reply["reason"] == expected["reason"]
    assert reply["reason"].startswith("content_policy:")
    assert reply["status"] == "rejected"
    assert relay.packet_files() == []


# ---------------------------------------------------------------------------
# 6-8: quarantine only, per-IP limit, global volume
# ---------------------------------------------------------------------------


def test_accepted_write_lands_only_in_quarantine(start_relay, tmp_path, monkeypatch):
    corpus = tmp_path / "experience-corpus"
    corpus.mkdir()
    monkeypatch.setenv("A2A_EXPERIENCE_DIR", str(corpus))
    quarantine = tmp_path / "quarantine"
    relay = start_relay(quarantine=quarantine)
    status, reply = _post(relay.url, sign_message(_packet("pkt-quarantined"), WRITER_A_KEY))
    assert status == 200
    assert reply["status"] == "isolated"
    assert Path(relay.quarantine) == quarantine
    assert [p.name for p in relay.packet_files()] == ["pkt-quarantined.json"]
    assert list(corpus.iterdir()) == []


def test_per_ip_rate_limit_with_trusted_real_ip(start_relay):
    relay = start_relay("--per-ip-rate", "2", "--per-ip-window", "60")
    for n in (1, 2):
        status, reply = _post(relay.url, sign_message(_packet(f"pkt-ip-{n}"), WRITER_A_KEY))
        assert status == 200
        assert reply["status"] == "isolated"

    status, limited = _post(relay.url, sign_message(_packet("pkt-ip-3"), WRITER_A_KEY))
    assert status == 429
    assert limited["status"] == "rejected"
    assert limited["reason"].startswith("rate_limit: per-ip")
    assert [p.name for p in relay.packet_files()] == ["pkt-ip-1.json", "pkt-ip-2.json"]

    # The loopback peer is trusted to relay X-Real-IP: another client proceeds.
    other = {"X-Real-IP": "198.51.100.7"}
    for n in (4, 5):
        status, reply = _post(
            relay.url, sign_message(_packet(f"pkt-ip-{n}"), WRITER_A_KEY), headers=other
        )
        assert status == 200
        assert reply["status"] == "isolated"
    status, limited = _post(
        relay.url, sign_message(_packet("pkt-ip-6"), WRITER_A_KEY), headers=other
    )
    assert status == 429
    assert limited["reason"].startswith("rate_limit: per-ip")
    assert len(relay.packet_files()) == 4


def test_effective_client_ip_header_trust_rule():
    trust = relay_mod.effective_client_ip
    # A loopback peer is the reverse proxy: its headers are believed.
    assert trust("127.0.0.1", {"X-Real-IP": "198.51.100.7"}) == "198.51.100.7"
    assert trust("::1", {"X-Real-IP": "198.51.100.7"}) == "198.51.100.7"
    assert trust("127.0.0.1", {"X-Forwarded-For": "198.51.100.9, 10.0.0.1"}) == "198.51.100.9"
    # No usable header: the immediate peer address.
    assert trust("127.0.0.1", {}) == "127.0.0.1"
    assert trust("127.0.0.1", {"X-Real-IP": "not-an-ip"}) == "127.0.0.1"
    # A remote peer cannot spoof either header.
    assert trust("203.0.113.5", {"X-Real-IP": "198.51.100.7"}) == "203.0.113.5"
    assert trust("203.0.113.5", {"X-Forwarded-For": "198.51.100.9"}) == "203.0.113.5"


def test_global_volume_caps_accepted_writes(start_relay):
    relay = start_relay("--global-volume", "1", "--global-window", "3600", "--per-ip-rate", "50")
    status, first = _post(relay.url, sign_message(_packet("pkt-vol-1"), WRITER_A_KEY))
    assert status == 200
    assert first["status"] == "isolated"

    status, second = _post(relay.url, sign_message(_packet("pkt-vol-2"), WRITER_A_KEY))
    assert status == 429
    assert second["status"] == "rejected"
    assert second["reason"].startswith("rate_limit: global_volume")
    assert [p.name for p in relay.packet_files()] == ["pkt-vol-1.json"]


# ---------------------------------------------------------------------------
# The A2A v1.0 JSON-RPC entry: SendMessage, GetTask, CancelTask
# ---------------------------------------------------------------------------


def test_jsonrpc_signed_send_message_is_quarantined_only(start_relay, tmp_path, monkeypatch):
    corpus = tmp_path / "experience-corpus"
    corpus.mkdir()
    monkeypatch.setenv("A2A_EXPERIENCE_DIR", str(corpus))
    quarantine = tmp_path / "quarantine"
    relay = start_relay(quarantine=quarantine)
    packet = sign_message(_packet("pkt-rpc-1"), WRITER_A_KEY)
    status, body = _jsonrpc_post(relay.url, _send_message_rpc(packet, rpc_id=7))
    assert status == 200
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 7
    assert "task" not in body["result"]
    message = _reply_message(body)
    assert message["role"] == "ROLE_AGENT"
    assert relay_mod.MAPPING_EXTENSION_URI in message["extensions"]
    assert "kind" not in message
    assert len(message["parts"]) == 1
    part = message["parts"][0]
    assert part["mediaType"] == "application/json"
    data = part["data"]
    assert data["status"] == "isolated"
    assert data["reason"].startswith(relay_mod.QUARANTINE_REASON_PREFIX)
    assert verify_message(data, WRITER_A_KEY)
    assert [p.name for p in relay.packet_files()] == ["pkt-rpc-1.json"]
    assert list(corpus.iterdir()) == []


def test_jsonrpc_send_message_rejects_bad_or_missing_signature(start_relay):
    relay = start_relay()
    for rpc_id, packet, context_id in (
        (1, _packet("pkt-rpc-unsigned"), "Ctx-Sig-Missing"),
        (2, sign_message(_packet("pkt-rpc-unknown"), "some-other-key"), None),
    ):
        status, body = _jsonrpc_post(
            relay.url, _send_message_rpc(packet, rpc_id=rpc_id, context_id=context_id)
        )
        assert status == 200
        assert "error" not in body
        assert "task" not in body["result"]
        reply = _reply_message(body)
        if context_id is None:
            assert UUID4_TEXT.match(reply["contextId"])
        else:
            assert reply["contextId"] == context_id
        data = _reply_data(body)
        assert data["status"] == "rejected"
        assert data["reason"] == relay_mod.SIGNATURE_FAILED_REASON
    assert relay.packet_files() == []
    assert relay.journal() == []


@pytest.mark.parametrize("method", ["GetTask", "CancelTask"])
def test_jsonrpc_task_methods_report_no_task(start_relay, method):
    relay = start_relay()
    payload = {"jsonrpc": "2.0", "id": 3, "method": method, "params": {"id": "task-1"}}
    status, body = _jsonrpc_post(relay.url, payload)
    assert status == 200
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 3
    assert body["error"]["code"] == -32001
    assert relay_mod.RPC_TASK_NOT_FOUND == -32001
    assert "result" not in body
    assert set(body["error"]) == {"code", "message"}
    dumped = json.dumps(body)
    # JSON-RPC errors carry no reply Message, so no contextId is invented here.
    assert "contextId" not in dumped
    assert "taskId" not in dumped
    assert "artifact" not in dumped
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_jsonrpc_content_policy_reply_and_no_store(start_relay):
    relay = start_relay()
    packet = sign_message(_inject_packet(), WRITER_A_KEY)
    status, body = _jsonrpc_post(relay.url, _send_message_rpc(packet, rpc_id=4))
    assert status == 200
    assert "error" not in body
    assert "task" not in body["result"]
    data = _reply_data(body)
    assert data["status"] == "rejected"
    assert data["reason"].startswith("content_policy:")
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_jsonrpc_reply_message_echoes_request_context_id(start_relay):
    """A non-empty string ``contextId`` comes back unchanged, not reformatted."""
    relay = start_relay()
    packet = sign_message(_packet("pkt-ctx-echo"), WRITER_A_KEY)
    status, body = _jsonrpc_post(
        relay.url, _send_message_rpc(packet, rpc_id=21, context_id="Ctx-Echo-1")
    )
    assert status == 200
    assert "error" not in body
    message = _reply_message(body)
    assert message["contextId"] == "Ctx-Echo-1"
    assert message["role"] == "ROLE_AGENT"
    assert _reply_data(body)["status"] == "isolated"
    # messageId is freshly generated and is never the request messageId.
    assert message["messageId"].startswith("pkt-")
    assert message["messageId"] != "msg-21"
    assert [p.name for p in relay.packet_files()] == ["pkt-ctx-echo.json"]


def test_jsonrpc_reply_message_generates_a_fresh_context_id(start_relay):
    """A missing, empty, or non-string ``contextId`` becomes a new UUID."""
    relay = start_relay()
    generated = []
    for rpc_id, packet_id in ((31, "pkt-ctx-gen-1"), (32, "pkt-ctx-gen-2")):
        packet = sign_message(_packet(packet_id), WRITER_A_KEY)
        status, body = _jsonrpc_post(relay.url, _send_message_rpc(packet, rpc_id=rpc_id))
        assert status == 200
        value = _reply_message(body)["contextId"]
        assert isinstance(value, str) and value
        assert UUID4_TEXT.match(value)
        generated.append(value)
    # A new value per request: no reuse and no context store.
    assert generated[0] != generated[1]
    for rpc_id, unusable in ((33, ""), (34, 7)):
        packet = sign_message(_packet(f"pkt-ctx-bad-{rpc_id}"), WRITER_A_KEY)
        status, body = _jsonrpc_post(
            relay.url, _send_message_rpc(packet, rpc_id=rpc_id, context_id=unusable)
        )
        assert status == 200
        assert UUID4_TEXT.match(_reply_message(body)["contextId"])


def test_jsonrpc_content_policy_reply_carries_context_id(start_relay):
    """A content-policy rejection goes through the same reply Message builder."""
    relay = start_relay()
    packet = sign_message(_inject_packet(), WRITER_A_KEY)
    status, body = _jsonrpc_post(
        relay.url, _send_message_rpc(packet, rpc_id=41, context_id="Ctx-Policy")
    )
    assert status == 200
    assert _reply_message(body)["contextId"] == "Ctx-Policy"
    assert _reply_data(body)["reason"].startswith("content_policy:")


def test_native_message_path_reply_has_no_context_id(start_relay):
    """The bare ``POST /a2a/message`` reply stays an Absorption Result."""
    relay = start_relay()
    status, reply = _post(relay.url, sign_message(_packet("pkt-bare-ctx"), WRITER_A_KEY))
    assert status == 200
    assert reply["status"] == "isolated"
    assert "contextId" not in json.dumps(reply)


def test_jsonrpc_envelope_errors(start_relay):
    relay = start_relay()
    # Invalid JSON: parse error.
    status, body = _jsonrpc_post(relay.url, b"{not json")
    assert status == 200
    assert body["jsonrpc"] == "2.0"
    assert body["error"]["code"] == -32700
    assert "result" not in body
    # An unknown method is method-not-found, never a pipeline run.
    status, body = _jsonrpc_post(
        relay.url, {"jsonrpc": "2.0", "id": 5, "method": "Ping", "params": {}}
    )
    assert status == 200
    assert body["id"] == 5
    assert body["error"]["code"] == -32601
    assert "result" not in body
    # Valid JSON that is not a Request is Invalid Request, never a parse error:
    # an empty array, a batch array (no batch support: the inner request is
    # never processed), and a scalar number.
    not_requests = (
        [],
        [{"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {}}],
        5,
        "a string",
        True,
        None,
    )
    for payload in not_requests:
        status, body = _jsonrpc_post(relay.url, payload)
        assert status == 200
        assert body["jsonrpc"] == "2.0"
        assert body["error"]["code"] == -32600
        assert body["id"] is None
        assert "result" not in body
    # An object that is not a JSON-RPC 2.0 Request is Invalid Request too.
    # A usable id is echoed, an unusable one becomes null.
    invalid_requests = (
        ({"id": 1, "method": "SendMessage", "params": {}}, 1),  # jsonrpc missing
        ({"jsonrpc": "1.0", "id": 2, "method": "SendMessage"}, 2),  # wrong version
        ({"jsonrpc": "2.0", "id": 8, "method": 123}, 8),  # non-string method
        ({"jsonrpc": "2.0", "id": 9}, 9),  # method missing
        ({"jsonrpc": "2.0", "id": True, "method": "SendMessage"}, None),  # bool id
        ({"jsonrpc": "2.0", "id": {"a": 1}, "method": "SendMessage"}, None),
        ({"jsonrpc": "2.0", "id": [1], "method": "SendMessage"}, None),
    )
    for payload, expected_id in invalid_requests:
        status, body = _jsonrpc_post(relay.url, payload)
        assert status == 200
        assert body["jsonrpc"] == "2.0"
        assert body["error"]["code"] == -32600
        assert body["id"] == expected_id
        assert "result" not in body
    # Parts must be exactly one data part carrying the packet.
    bad_parts = (
        [],
        [{"data": _packet("pkt-parts-a")}, {"data": _packet("pkt-parts-b")}],
        [{"text": "hello"}],
    )
    for parts in bad_parts:
        payload = {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "SendMessage",
            "params": {"message": {"messageId": "msg-6", "role": "ROLE_USER", "parts": parts}},
        }
        status, body = _jsonrpc_post(relay.url, payload)
        assert status == 200
        assert body["error"]["code"] == -32602
        assert "result" not in body
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_shared_per_ip_rate_limit_spans_both_write_paths(start_relay):
    relay = start_relay("--per-ip-rate", "2", "--per-ip-window", "60")
    status, reply = _post(relay.url, sign_message(_packet("pkt-shared-1"), WRITER_A_KEY))
    assert status == 200
    assert reply["status"] == "isolated"
    # A key-free health GET never consumes the write budget.
    assert _get(relay.url, relay_mod.HEALTH_PATH)[0] == 200
    status, body = _jsonrpc_post(
        relay.url, _send_message_rpc(sign_message(_packet("pkt-shared-2"), WRITER_A_KEY))
    )
    assert status == 200
    assert _reply_data(body)["status"] == "isolated"

    # The third write, on either path, is the bare pre-body 429.
    status, limited = _post(relay.url, sign_message(_packet("pkt-shared-3"), WRITER_A_KEY))
    assert status == 429
    assert limited["packet_ref"] == "unknown"
    assert "result" not in limited  # bare Absorption Result, no JSON-RPC envelope
    assert limited["reason"].startswith("rate_limit: per-ip")

    # Still over budget: a declared but unsent body is not waited for.
    status, bare = _raw_post(relay.url, "100", path=relay_mod.JSONRPC_ENDPOINT)
    assert status == 429
    assert bare["status"] == "rejected"
    assert bare["reason"].startswith("rate_limit: per-ip")
    assert [p.name for p in relay.packet_files()] == ["pkt-shared-1.json", "pkt-shared-2.json"]


def test_jsonrpc_global_volume_429_keeps_envelope_and_status(start_relay):
    """A global-volume cap keeps the Message envelope but reports HTTP 429."""
    relay = start_relay("--global-volume", "1", "--global-window", "3600", "--per-ip-rate", "50")
    status, body = _jsonrpc_post(
        relay.url, _send_message_rpc(sign_message(_packet("pkt-rpc-vol-1"), WRITER_A_KEY))
    )
    assert status == 200
    assert _reply_data(body)["status"] == "isolated"

    status, body = _jsonrpc_post(
        relay.url,
        _send_message_rpc(
            sign_message(_packet("pkt-rpc-vol-2"), WRITER_A_KEY), context_id="Ctx-Vol"
        ),
    )
    assert status == 429
    assert body["jsonrpc"] == "2.0"
    assert _reply_message(body)["contextId"] == "Ctx-Vol"
    data = _reply_data(body)
    assert data["status"] == "rejected"
    assert data["reason"].startswith("rate_limit: global_volume")
    assert [p.name for p in relay.packet_files()] == ["pkt-rpc-vol-1.json"]


# ---------------------------------------------------------------------------
# Integral floats on the verify path (both write paths)
# ---------------------------------------------------------------------------


def _float_repro(packet, value):
    """A copy of ``packet`` whose ``content.repro`` fields are ``value``."""
    out = json.loads(json.dumps(packet))
    out["content"]["repro"] = {"n": value, "seed": value}
    return out


def test_integral_float_repro_is_accepted_on_both_write_paths(start_relay):
    relay = start_relay()
    signed = sign_message(_packet_with_n("pkt-float-bare"), WRITER_A_KEY)
    repro = signed["content"]["repro"]
    assert (repro["n"], repro["seed"]) == (3600, 3600)
    assert all(isinstance(value, int) and not isinstance(value, bool) for value in repro.values())
    status, reply = _post(relay.url, _float_repro(signed, 3600.0))
    assert status == 200
    assert reply["status"] == "isolated"
    assert reply["reason"].startswith(relay_mod.QUARANTINE_REASON_PREFIX)
    assert relay_mod.SIGNATURE_FAILED_REASON not in reply["reason"]

    signed = sign_message(_packet_with_n("pkt-float-rpc"), WRITER_A_KEY)
    status, body = _jsonrpc_post(relay.url, _send_message_rpc(_float_repro(signed, 3600.0)))
    assert status == 200
    assert "error" not in body
    data = _reply_data(body)
    assert data["status"] == "isolated"
    assert data["reason"].startswith(relay_mod.QUARANTINE_REASON_PREFIX)
    assert [p.name for p in relay.packet_files()] == ["pkt-float-bare.json", "pkt-float-rpc.json"]


def test_integer_repro_is_still_accepted_on_both_write_paths(start_relay):
    relay = start_relay()
    status, reply = _post(relay.url, sign_message(_packet_with_n("pkt-int-bare"), WRITER_A_KEY))
    assert status == 200
    assert reply["status"] == "isolated"

    packet = sign_message(_packet_with_n("pkt-int-rpc"), WRITER_A_KEY)
    status, body = _jsonrpc_post(relay.url, _send_message_rpc(packet))
    assert status == 200
    assert "error" not in body
    assert _reply_data(body)["status"] == "isolated"
    assert [p.name for p in relay.packet_files()] == ["pkt-int-bare.json", "pkt-int-rpc.json"]


def test_non_integral_float_repro_fails_on_both_write_paths(start_relay):
    relay = start_relay()
    signed = sign_message(_packet_with_n("pkt-half-bare"), WRITER_A_KEY)
    status, reply = _post(relay.url, _float_repro(signed, 3600.5))
    assert status == 200
    assert reply["status"] == "rejected"
    assert reply["reason"] == relay_mod.SIGNATURE_FAILED_REASON

    signed = sign_message(_packet_with_n("pkt-half-rpc"), WRITER_A_KEY)
    status, body = _jsonrpc_post(relay.url, _send_message_rpc(_float_repro(signed, 3600.5)))
    assert status == 200
    assert "error" not in body
    data = _reply_data(body)
    assert data["status"] == "rejected"
    assert data["reason"] == relay_mod.SIGNATURE_FAILED_REASON
    assert relay.packet_files() == []
    assert relay.journal() == []


# ---------------------------------------------------------------------------
# A2A-Version on POST /a2a/v1
# ---------------------------------------------------------------------------

GET_TASK = {"jsonrpc": "2.0", "id": 3, "method": "GetTask", "params": {"id": "task-1"}}


def test_a2a_version_absent_and_accepted_values_are_unchanged(start_relay):
    relay = start_relay()
    assert relay_mod.RPC_VERSION_NOT_SUPPORTED == -32009
    for headers in (
        None,
        {"A2A-Version": "1.0"},
        {"A2A-Version": "1.0.0"},
        {"A2A-Version": "1.0.1"},
    ):
        status, body = _jsonrpc_post(relay.url, GET_TASK, headers=headers)
        assert status == 200
        assert body["id"] == 3
        assert body["error"]["code"] == -32001
        assert "result" not in body
    packet = sign_message(_packet("pkt-ver-ok"), WRITER_A_KEY)
    status, body = _jsonrpc_post(
        relay.url, _send_message_rpc(packet), headers={"A2A-Version": "1.0"}
    )
    assert status == 200
    assert "error" not in body
    assert _reply_data(body)["status"] == "isolated"
    assert [p.name for p in relay.packet_files()] == ["pkt-ver-ok.json"]


@pytest.mark.parametrize("value", ["9.9", "", "foo", "v1.0", "1.1", "0.3"])
def test_a2a_version_unsupported_is_32009_on_get_task(start_relay, value):
    relay = start_relay()
    status, body = _jsonrpc_post(relay.url, GET_TASK, headers={"A2A-Version": value})
    assert status == 200
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 3
    assert body["error"]["code"] == -32009
    assert "VersionNotSupportedError" in body["error"]["message"]
    assert "result" not in body
    assert "packet_ref" not in body
    assert "status" not in body
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_a2a_version_unsupported_rejects_signed_send_message(start_relay):
    relay = start_relay()
    packet = sign_message(_packet("pkt-ver-bad"), WRITER_A_KEY)
    status, body = _jsonrpc_post(
        relay.url, _send_message_rpc(packet, rpc_id=11), headers={"A2A-Version": "9.9"}
    )
    assert status == 200
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 11
    assert body["error"]["code"] == -32009
    assert "VersionNotSupportedError" in body["error"]["message"]
    assert "result" not in body
    # A JSON-RPC error, never an Absorption Result.
    assert "packet_ref" not in body
    assert "status" not in body
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_a2a_version_header_does_not_replace_parse_error(start_relay):
    relay = start_relay()
    status, body = _jsonrpc_post(relay.url, b"{not json", headers={"A2A-Version": "9.9"})
    assert status == 200
    assert body["error"]["code"] == -32700
    assert relay.packet_files() == []
    assert relay.journal() == []


def test_a2a_version_header_is_ignored_on_the_bare_message_path(start_relay):
    relay = start_relay()
    packet = sign_message(_packet("pkt-ver-bare"), WRITER_A_KEY)
    status, reply = _post(relay.url, packet, headers={"A2A-Version": "9.9"})
    assert status == 200
    assert reply["status"] == "isolated"
    assert [p.name for p in relay.packet_files()] == ["pkt-ver-bare.json"]


# ---------------------------------------------------------------------------
# 9-11: body cap, logging, server knobs and CLI surface
# ---------------------------------------------------------------------------


def _raw_post(url, content_length, body=b"", headers=None, path=None):
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=CLIENT_TIMEOUT)
    try:
        conn.putrequest("POST", path or transport.ENDPOINT)
        conn.putheader("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            conn.putheader(name, value)
        if content_length is not None:
            conn.putheader("Content-Length", content_length)
        conn.endheaders()
        if body:
            conn.send(body)
        response = conn.getresponse()
        return response.status, json.loads(response.read().decode())
    finally:
        conn.close()


def test_oversized_body_is_413_before_rate_limiting(start_relay):
    relay = start_relay("--per-ip-rate", "1")
    status, reply = _raw_post(relay.url, str(transport.MAX_BODY_BYTES + 1))
    assert status == 413
    assert reply["packet_ref"] == "unknown"
    assert reply["reason"].startswith("payload_too_large:")
    assert relay.packet_files() == []

def test_oversized_jsonrpc_body_is_413_before_rate_limiting(start_relay):
    relay = start_relay("--per-ip-rate", "1")
    status, reply = _raw_post(
        relay.url, str(transport.MAX_BODY_BYTES + 1), path=relay_mod.JSONRPC_ENDPOINT
    )
    assert status == 413
    assert reply["packet_ref"] == "unknown"
    assert reply["reason"].startswith("payload_too_large:")
    assert "result" not in reply  # bare Absorption Result, not a JSON-RPC envelope
    assert relay.packet_files() == []

def _log_text(caplog):
    """All captured relay log messages as one string."""
    return "\n".join(record.getMessage() for record in caplog.records)


def _wait_for_log(caplog, needle, timeout=3.0):
    """Wait until a captured relay log line contains ``needle`` (thread race)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if needle in _log_text(caplog):
            return _log_text(caplog)
        time.sleep(0.02)
    return _log_text(caplog)


def test_access_log_line_and_no_key_or_packet_material(start_relay, caplog):
    relay = start_relay()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        status, reply = _post(relay.url, sign_message(_packet("pkt-log"), WRITER_A_KEY))
        assert status == 200
        assert reply["status"] == "isolated"
        listed, _, _ = _get(relay.url, relay_mod.HEALTH_PATH)
        assert listed == 200
        text = _wait_for_log(caplog, "path=/health")
    assert "path=/a2a/message" in text
    assert "path=/health" in text
    assert "status=200" in text
    assert "ip=127.0.0.1" in text
    assert "key=writer-a" in text
    assert "key=-" in text  # the key-free GET /health line
    assert "size=" in text
    assert WRITER_A_KEY not in text
    assert WRITER_B_KEY not in text
    assert "retry_loop" not in text  # never the packet body
    assert "signature" not in text


def test_jsonrpc_access_log_line_and_no_key_or_packet_material(start_relay, caplog):
    relay = start_relay()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        status, body = _jsonrpc_post(
            relay.url, _send_message_rpc(sign_message(_packet("pkt-rpc-log"), WRITER_A_KEY))
        )
        assert status == 200
        assert _reply_data(body)["status"] == "isolated"
        text = _wait_for_log(caplog, "path=" + relay_mod.JSONRPC_ENDPOINT)
    assert "path=/a2a/v1" in text
    assert "method=POST" in text
    assert "status=200" in text
    assert "key=writer-a" in text
    assert WRITER_A_KEY not in text
    assert WRITER_B_KEY not in text
    assert "signature" not in text
    assert "retry_loop" not in text


def test_handler_exception_logs_type_only(start_relay, caplog, monkeypatch):
    relay = start_relay()

    def boom(msg):
        raise RuntimeError(f"leaky detail {WRITER_A_KEY} retry_loop")

    monkeypatch.setattr(relay_mod, "content_policy_rejection", boom)
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        status, reply = _post(relay.url, sign_message(_packet("pkt-boom"), WRITER_A_KEY))
    assert status == 500
    assert reply["reason"].startswith("internal_error:")
    text = _log_text(caplog)
    assert "RuntimeError" in text
    assert "leaky detail" not in text
    assert "retry_loop" not in text
    assert WRITER_A_KEY not in text
    assert relay.packet_files() == []


def test_relay_uses_library_thread_cap_and_read_timeout(start_relay):
    relay = start_relay(
        "--read-timeout", "2.5", "--request-timeout", "4.5", "--max-threads", "3"
    )
    server = relay.server
    assert isinstance(server, transport._ThreadingA2AServer)
    assert server.read_timeout == 2.5
    assert server.request_timeout == 4.5
    assert server.max_threads == 3
    assert relay.config.read_timeout == 2.5
    assert relay.config.request_timeout == 4.5
    assert relay.config.max_threads == 3
    # The defaults are the T1 defaults, not an uncapped reimplementation.
    assert relay_mod.DEFAULT_READ_TIMEOUT == transport.DEFAULT_READ_TIMEOUT == 15.0
    assert relay_mod.DEFAULT_MAX_THREADS == transport.DEFAULT_MAX_THREADS == 32
    assert (
        relay_mod.DEFAULT_REQUEST_TIMEOUT
        == transport.DEFAULT_REQUEST_TIMEOUT
        == 15.0
    )


def test_request_timeout_flag_and_env(tmp_path, monkeypatch):
    """``A2A_RELAY_REQUEST_TIMEOUT`` fills a gap; ``--request-timeout`` overrides it."""
    keys_file = _write_keys(tmp_path / "keys.json")
    monkeypatch.setenv(relay_mod.ENV_QUARANTINE_DIR, str(tmp_path / "quarantine"))
    monkeypatch.setenv(relay_mod.ENV_REQUEST_TIMEOUT, "6.5")
    config = relay_mod.build_config(["--keys-file", str(keys_file)])
    assert config.request_timeout == 6.5
    overridden = relay_mod.build_config(
        ["--keys-file", str(keys_file), "--request-timeout", "1.5"]
    )
    assert overridden.request_timeout == 1.5
    assert "request_timeout=1.5" in repr(overridden)
    # A non-positive value is a usage error, like the other numeric knobs.
    with pytest.raises(relay_mod.RelayUsageError, match="--request-timeout must be > 0"):
        relay_mod.build_config(["--keys-file", str(keys_file), "--request-timeout", "0"])


FLAGS = (
    "--host",
    "--port",
    "--keys-file",
    "--quarantine-dir",
    "--read-timeout",
    "--request-timeout",
    "--max-threads",
    "--per-ip-rate",
    "--per-ip-window",
    "--global-volume",
    "--global-window",
)


def test_python_dash_m_help_lists_every_flag():
    completed = subprocess.run(
        [sys.executable, "-m", "ai_oriented_a2a.relay", "--help"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0
    for flag in FLAGS:
        assert flag in completed.stdout
    normalized = " ".join(completed.stdout.split())
    assert "Public demo. Content is untrusted. Not for production." in normalized


def test_console_script_entry_point():
    assert 'a2a-relay = "ai_oriented_a2a.relay:main"' in (REPO / "pyproject.toml").read_text()
    module = importlib.import_module("ai_oriented_a2a.relay")
    assert callable(module.main)
    entry_points = importlib.metadata.entry_points()
    if hasattr(entry_points, "select"):
        matches = entry_points.select(group="console_scripts", name="a2a-relay")
    else:  # pragma: no cover - Python 3.8/3.9 mapping API
        matches = [ep for ep in entry_points.get("console_scripts", []) if ep.name == "a2a-relay"]
    for entry in matches:
        assert entry.value == "ai_oriented_a2a.relay:main"
    script = Path(sys.executable).with_name("a2a-relay")
    if script.exists():
        completed = subprocess.run(
            [str(script), "--help"], capture_output=True, text=True, timeout=120
        )
        assert completed.returncode == 0
        assert "--keys-file" in completed.stdout
    with pytest.raises(SystemExit) as err:
        module.main(["--help"])
    assert err.value.code == 0


def test_missing_keys_file_exits_2(tmp_path, capsys):
    code = relay_mod.main(
        [
            "--keys-file",
            str(tmp_path / "absent.json"),
            "--quarantine-dir",
            str(tmp_path / "q"),
        ]
    )
    assert code == 2
    assert "keys file" in capsys.readouterr().err


def test_missing_keys_flag_exits_2(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv(relay_mod.ENV_KEYS_FILE, raising=False)
    assert relay_mod.main(["--quarantine-dir", str(tmp_path / "q")]) == 2
    assert "--keys-file" in capsys.readouterr().err


def test_empty_keys_file_exits_2(tmp_path, capsys):
    keys = tmp_path / "empty.json"
    keys.write_text("{}")
    code = relay_mod.main(["--keys-file", str(keys), "--quarantine-dir", str(tmp_path / "q")])
    assert code == 2
    assert "no keys" in capsys.readouterr().err


def test_bind_error_exits_2(start_relay, tmp_path, capsys):
    relay = start_relay()
    busy_port = relay.server.server_address[1]
    keys = _write_keys(tmp_path / "keys-bind.json")
    code = relay_mod.main(
        [
            "--keys-file",
            str(keys),
            "--quarantine-dir",
            str(relay.quarantine),
            "--port",
            str(busy_port),
        ]
    )
    assert code == 2
    assert "cannot bind" in capsys.readouterr().err
