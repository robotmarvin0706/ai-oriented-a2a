"""Tests for the static Agent Card template in deploy/.

Reads deploy/agent-card.json from the repository. It does not contact the
public relay host: the template is not hung on the domain yet, and
GET /.well-known/agent-card.json on the application itself remains 404
(see tests/interop/test_relay.py).
"""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CARD_PATH = REPO / "deploy" / "agent-card.json"
MAPPING_PATH = REPO / "docs" / "MAPPING_A2A_MCP.md"
RELAY_PATH = REPO / "docs" / "RELAY.md"

REQUIRED_FIELDS = (
    "name",
    "description",
    "supportedInterfaces",
    "version",
    "capabilities",
    "defaultInputModes",
    "defaultOutputModes",
    "skills",
)

DISCLAIMER = "Public demo. Content is untrusted. Not for production."

# Dotted quads only; version strings such as 0.4.7 are not four octets.
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def _load_card():
    return json.loads(CARD_PATH.read_text(encoding="utf-8"))


def _extension_uri_from_mapping() -> str:
    """The fenced URI under the Extension URI v0.4 heading in MAPPING.md."""
    text = MAPPING_PATH.read_text(encoding="utf-8")
    heading = "## Extension URI v0.4"
    start = text.index(heading)
    fence = "```"
    open_fence = text.index(fence, start)
    # Skip a language tag on the opening fence, if any.
    line_end = text.index("\n", open_fence)
    close_fence = text.index(fence, line_end)
    return text[line_end + 1 : close_fence].strip()


def _documented_sendmessage_url() -> str:
    """The SendMessage URL locked in docs/RELAY.md."""
    text = RELAY_PATH.read_text(encoding="utf-8")
    match = re.search(
        r"documented URL for the JSON-RPC entry is\s+`(https://[^`]+)`",
        text,
    )
    assert match, "docs/RELAY.md must lock the documented SendMessage URL"
    return match.group(1)


def test_card_is_valid_json_with_required_fields():
    card = _load_card()
    assert isinstance(card, dict)
    for field in REQUIRED_FIELDS:
        assert field in card, f"missing required field: {field}"
    interfaces = card["supportedInterfaces"]
    assert isinstance(interfaces, list) and len(interfaces) == 1
    assert interfaces[0]["protocolBinding"] == "JSONRPC"
    skills = card["skills"]
    assert isinstance(skills, list) and len(skills) == 1
    for key in ("id", "name", "description"):
        assert key in skills[0] and skills[0][key]


def test_protocol_version_is_1_0():
    card = _load_card()
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"


def test_extension_uri_matches_mapping_character_for_character():
    card = _load_card()
    expected = _extension_uri_from_mapping()
    extensions = card["capabilities"]["extensions"]
    assert len(extensions) == 1
    assert extensions[0]["uri"] == expected


def test_description_contains_disclaimer():
    card = _load_card()
    assert DISCLAIMER in card["description"]


def test_interface_url_matches_relay_documented_sendmessage_url():
    card = _load_card()
    documented = _documented_sendmessage_url()
    assert documented == "https://relay.modelfar.fun/a2a/v1"
    assert card["supportedInterfaces"][0]["url"] == documented


def test_card_has_no_secrets_or_internal_addresses():
    raw = CARD_PATH.read_text(encoding="utf-8")
    assert "127.0.0.1" not in raw
    for token in _IPV4_RE.findall(raw):
        address = ipaddress.ip_address(token)
        assert not address.is_loopback, f"loopback address in card: {token}"
        assert not address.is_private, f"private IPv4 in card: {token}"
        assert not address.is_link_local, f"link-local address in card: {token}"
        assert not address.is_reserved, f"reserved address in card: {token}"
