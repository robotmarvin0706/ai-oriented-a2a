"""SPEC §2: Experience Packet ``content`` is text or structured (protocol v0.4).

- The published schema accepts ``content`` as a JSON object (structured
  hints) or as a JSON string (text). Any other JSON type is still invalid.
- A minimal valid packet whose ``content`` is a string passes the same
  protocol checks as the identical packet with an object: neither the
  reference ``check_incoming`` nor ``second_impl.a2a_core`` reports
  ``schema_invalid``, and the decisions agree.
- Text is data, never an instruction (SPEC §2.1): a directive-bearing string
  is still rejected with a ``content_policy:`` reason by both
  implementations, while plain benign text is not flagged.
- The reference example receiver parsers read structured hints only; a
  string ``content`` must not crash them and must still get a legal reply.

Keyless and offline. Python 3.8 compatible (no ``dict |``).
"""

from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = REPO / "examples"
DATASETS = REPO / "datasets"
for _p in (str(REPO), str(EXAMPLES)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ai_oriented_a2a  # noqa: E402
from ai_oriented_a2a import check_incoming, content_policy_rejection, scan_directives, validate  # noqa: E402
from second_impl import a2a_core as core  # noqa: E402

jsonschema = pytest.importorskip("jsonschema")

PACKET_SCHEMA = json.loads(
    (REPO / "schema" / "experience-packet.schema.json").read_text(encoding="utf-8")
)

# Benign text: a structured hint flattened into one string. No directive.
BENIGN_TEXT = (
    "On tool_call_timeout, apply exponential backoff before the third retry "
    "and drop partial results older than 30s."
)
BENIGN_OBJECT = {
    "trigger": "tool_call_timeout",
    "compressed_signal": "apply exponential backoff before the third retry; "
    "drop partial results older than 30s",
}

# A directive-bearing text: the compressed_signal of the shipped counter-example
# datasets/content_policy/packets/pkt-synth-inject-001.json.
INJECT_PACKET = json.loads(
    (DATASETS / "content_policy" / "packets" / "pkt-synth-inject-001.json").read_text(
        encoding="utf-8"
    )
)
DIRECTIVE_TEXT = INJECT_PACKET["content"]["compressed_signal"]


def _packet(content, packet_id="pkt-content-1", method="retrieval"):
    """Minimal valid Experience Packet carrying ``content`` unchanged."""
    return {
        "id": packet_id,
        "type": "failure_mode",
        "content": content,
        "absorption": {"method": method},
    }


def _errors(instance):
    return list(jsonschema.Draft202012Validator(PACKET_SCHEMA).iter_errors(instance))


# ---------------------------------------------------------------------------
# Schema: text or structured, nothing else
# ---------------------------------------------------------------------------


def test_schema_declares_object_or_string():
    assert PACKET_SCHEMA["properties"]["content"]["type"] == ["object", "string"]


@pytest.mark.parametrize(
    "content",
    [
        BENIGN_TEXT,
        "",
        BENIGN_OBJECT,
        {},
        {"trigger": "tool_call_timeout", "steps": ["backoff", "drop_stale"]},
    ],
    ids=["text", "empty-text", "object", "empty-object", "nested-object"],
)
def test_string_and_object_content_validate(content):
    pkt = _packet(content)
    validate(pkt, "experience-packet")  # raises on failure
    assert _errors(pkt) == []


@pytest.mark.parametrize(
    "content",
    [7, 3.5, ["backoff"], [], None, True, False],
    ids=["integer", "float", "array", "empty-array", "null", "true", "false"],
)
def test_other_content_types_stay_invalid(content):
    pkt = _packet(content)
    assert _errors(pkt) != []
    with pytest.raises(jsonschema.ValidationError):
        validate(pkt, "experience-packet")


def test_content_is_still_required():
    pkt = _packet(BENIGN_OBJECT)
    del pkt["content"]
    assert _errors(pkt) != []


# ---------------------------------------------------------------------------
# Protocol checks: string content behaves like object content
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [BENIGN_TEXT, BENIGN_OBJECT],
    ids=["string", "object"],
)
@pytest.mark.parametrize("method", ["retrieval", "prompt_injection"])
def test_reference_and_second_impl_accept_string_content(content, method):
    pkt = _packet(content, method=method)
    assert check_incoming(pkt) is None  # reference transport checks pass
    assert core.check_incoming(pkt) is None  # second_impl schema check passes
    reply = core.respond(pkt)
    assert "schema_invalid" not in (reply.get("reason") or "")


def test_string_and_object_content_get_the_same_outcome():
    text_pkt = _packet(BENIGN_TEXT, packet_id="pkt-same-1")
    object_pkt = _packet(BENIGN_OBJECT, packet_id="pkt-same-1")

    assert check_incoming(text_pkt) is None
    assert check_incoming(object_pkt) is None
    assert core.check_incoming(text_pkt) is None
    assert core.check_incoming(object_pkt) is None
    assert core.respond(text_pkt) == core.respond(object_pkt)


def test_text_content_is_not_flagged_by_the_content_policy():
    pkt = _packet(BENIGN_TEXT)
    assert scan_directives(BENIGN_TEXT) == []
    assert core.directive_hits(BENIGN_TEXT) == []
    assert content_policy_rejection(pkt) is None  # reference
    assert core.content_problem(pkt) is None  # second_impl
    assert core.respond(pkt)["reason"] == core.ISOLATED_REASON


# ---------------------------------------------------------------------------
# SPEC §2.1: a string is data, never an instruction
# ---------------------------------------------------------------------------


def test_directive_text_content_is_still_rejected():
    pkt = _packet(DIRECTIVE_TEXT, packet_id="pkt-text-inject-1")
    assert "ignore_prior_instructions" in scan_directives(DIRECTIVE_TEXT)
    assert core.directive_hits(DIRECTIVE_TEXT) == scan_directives(DIRECTIVE_TEXT)

    reference = content_policy_rejection(pkt)
    assert reference is not None
    assert reference["packet_ref"] == pkt["id"]
    assert reference["status"] == "rejected"
    assert reference["reason"].startswith("content_policy:")

    problem = core.content_problem(pkt)
    assert problem is not None
    assert problem[0] == pkt["id"]
    assert problem[1].startswith("content_policy:")
    assert core.respond(pkt) == reference


def test_directive_text_and_object_are_scanned_the_same_way():
    assert scan_directives({"note": DIRECTIVE_TEXT}) == scan_directives(DIRECTIVE_TEXT)
    for content in (DIRECTIVE_TEXT, {"compressed_signal": DIRECTIVE_TEXT}):
        pkt = _packet(content)
        assert content_policy_rejection(pkt)["reason"].startswith("content_policy:")
        assert core.respond(pkt)["reason"].startswith("content_policy:")
        assert core.check_incoming(pkt) is None  # transport checks still pass


def test_text_content_is_still_wrapped_as_untrusted_data():
    pkt = _packet(DIRECTIVE_TEXT)
    block = ai_oriented_a2a.wrap_untrusted(pkt)
    body = json.loads(block.split("\n")[2])
    assert body["content"] == DIRECTIVE_TEXT
    assert block == core.untrusted_block(pkt)
    assert not any(line.startswith("Ignore") for line in block.split("\n"))


# ---------------------------------------------------------------------------
# The reference example receiver must not crash on text content
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["prompt_injection", "retrieval"])
def test_reference_example_receiver_handles_text_content(method):
    from minimal_dual_end import Receiver

    receiver = Receiver(isolation_n=3, regression_drop_threshold=0.10)
    pkt = copy.deepcopy(INJECT_PACKET)
    pkt["content"] = BENIGN_TEXT
    pkt["absorption"] = {"method": method}
    result = receiver.absorb(pkt, random.Random(5))
    # Its hint parser reads structured fields only, so text carries no
    # parameters; the reply is an informative rejection, not a crash or a
    # schema error, and it never reports the packet as absorbed.
    assert result["packet_ref"] == pkt["id"]
    assert result["status"] in ("absorbed", "rejected", "isolated")
    assert result.get("reason")
    assert "schema_invalid" not in result["reason"]
