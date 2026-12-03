"""The machine-checkable ``expiry`` predicate ``tool-version/0`` (SPEC §2).

Covers:
  - The ``expiry`` field stays OPTIONAL and stays ``"type": "object"``, and an
    object of the ``tool-version/0`` convention validates only with string
    ``tool`` and string ``tool_version_neq``.
  - Every other ``expiry`` object (a ``condition`` object, an empty object,
    unknown keys) stays schema-valid and is not evaluable; a non-object
    ``expiry`` (a string) is still invalid.
  - ``examples/experience-packet.json`` still validates and its ``expiry`` is
    not evaluable.
  - ``ai_oriented_a2a.expiry`` mirrors the receiver semantics of
    ``experiments/expiry/sim.py`` (``docs/PREREG_EXPIRY.md`` §6.1) exactly.

Keyless: no network, no signing, no experiment run.

Run: pytest tests/interop/test_expiry_tool_version.py -q
Requires: pytest, jsonschema
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

try:
    import jsonschema
except ImportError:
    pytest.skip("jsonschema not installed", allow_module_level=True)

REPO = Path(__file__).resolve().parents[2]
SCHEMA_DIR = REPO / "schema"
EXAMPLES = REPO / "examples"
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a import expiry as expiry_helper  # noqa: E402

PACKET_SCHEMA = json.loads((SCHEMA_DIR / "experience-packet.schema.json").read_text(encoding="utf-8"))
EXPIRY_SCHEMA = PACKET_SCHEMA["properties"]["expiry"]

EVALUABLE = {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": "v1"}


def _packet(expiry=...):
    """A minimal valid packet, optionally carrying ``expiry``."""
    packet = {
        "id": "pkt-expiry-test",
        "type": "failure_mode",
        "content": {"trigger": "tool_call_timeout on web_search"},
        "absorption": {"method": "prompt_injection", "target": "system_or_tool_instruction"},
    }
    if expiry is not ...:
        packet["expiry"] = expiry
    return packet


def _valid(expiry):
    """Is ``expiry`` accepted by the packet schema?"""
    try:
        jsonschema.validate(_packet(expiry), PACKET_SCHEMA)
    except jsonschema.ValidationError:
        return False
    return True


def _load_sim():
    """Load ``experiments/expiry/sim.py`` by path, or ``None`` if not importable."""
    path = REPO / "experiments" / "expiry" / "sim.py"
    name = "_expiry_sim_for_interop_tests"
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # dataclasses look the class' module up here
        spec.loader.exec_module(module)
        return module
    except Exception:  # pragma: no cover - only if the experiment is unavailable
        sys.modules.pop(name, None)
    try:  # pragma: no cover - fallback for an environment without the path trick
        from experiments.expiry import sim as module
    except Exception:
        return None
    return module


SIM = _load_sim()


# ---------------------------------------------------------------------------
# The schema grammar
# ---------------------------------------------------------------------------


def test_expiry_stays_optional_open_object():
    assert "expiry" in PACKET_SCHEMA["properties"]
    assert "expiry" not in PACKET_SCHEMA["required"]
    assert EXPIRY_SCHEMA["type"] == "object"
    assert "additionalProperties" not in EXPIRY_SCHEMA
    assert "description" in EXPIRY_SCHEMA and EXPIRY_SCHEMA["description"]
    assert _valid(...)  # a packet without expiry is valid


def test_evaluable_tool_version_object_validates():
    assert _valid(dict(EVALUABLE))
    # extra keys are allowed: the object stays open
    assert _valid(dict(EVALUABLE, note="measured on web_search v1"))


def test_empty_version_string_is_a_string():
    assert _valid(dict(EVALUABLE, tool_version_neq=""))


@pytest.mark.parametrize(
    "expiry",
    [
        {"convention": "tool-version/0", "tool_version_neq": "v1"},  # missing tool
        {"convention": "tool-version/0"},  # both tool fields missing
        {"convention": "tool-version/0", "tool": "web_search"},  # missing tool_version_neq
        {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": 1},
        {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": None},
        {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": True},
        {"convention": "tool-version/0", "tool": 5, "tool_version_neq": "v1"},
        {"convention": "tool-version/0", "tool": None, "tool_version_neq": "v1"},
        {"convention": "tool-version/0", "tool": ["web_search"], "tool_version_neq": "v1"},
    ],
)
def test_incomplete_tool_version_object_is_invalid(expiry):
    assert not _valid(expiry)


def test_other_expiry_objects_stay_valid():
    for expiry in (
        {"condition": "after_local_absorption_or_24h"},  # the published example
        {},
        {"convention": "tool-version/1", "tool": "web_search", "tool_version_neq": "v1"},
        {"condition": "after_local_absorption_or_24h", "discard_if": "constraint removed"},
        {"note": {"nested": [1, 2, {"deep": True}]}},
        {"tool": "web_search", "tool_version_neq": "v1"},  # no convention: not the grammar
    ):
        assert _valid(expiry), expiry


def test_expiry_as_string_is_still_invalid():
    assert not _valid("tool-version/0")
    assert not _valid("after_local_absorption_or_24h")
    assert not _valid(["tool-version/0", "web_search", "v1"])
    assert not _valid(7)
    assert not _valid(None)


def test_example_packet_validates_and_is_not_evaluable():
    instance = json.loads((EXAMPLES / "experience-packet.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance, PACKET_SCHEMA)
    assert "expiry" in instance
    assert not expiry_helper.expiry_evaluable(instance["expiry"])
    assert expiry_helper.expiry_expired(instance["expiry"], "v2") is None


# ---------------------------------------------------------------------------
# The helper: same semantics as experiments/expiry/sim.py §6.1
# ---------------------------------------------------------------------------

#: (expiry object, observed version, evaluable, expired) -- the expectations
#: are the ones a reader gets from ``sim.expiry_evaluable`` / ``expiry_expired``.
CASES = [
    (dict(EVALUABLE), "v1", True, False),
    (dict(EVALUABLE), "v2", True, True),
    (dict(EVALUABLE), "", True, True),
    (dict(EVALUABLE, tool_version_neq=""), "", True, False),
    (dict(EVALUABLE, tool_version_neq=""), "v1", True, True),
    ({"convention": "tool-version/1", "tool": "web_search", "tool_version_neq": "v1"}, "v2", False, None),
    ({"convention": 1, "tool": "web_search", "tool_version_neq": "v1"}, "v2", False, None),
    ({"tool": "web_search", "tool_version_neq": "v1"}, "v2", False, None),
    ({"convention": "tool-version/0", "tool": "sql_exec", "tool_version_neq": "v1"}, "v2", False, None),
    ({"convention": "tool-version/0", "tool_version_neq": "v1"}, "v2", False, None),
    ({"convention": "tool-version/0", "tool": "web_search"}, "v2", False, None),
    ({"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": 1}, "1", False, None),
    ({"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": None}, "v2", False, None),
    ({"condition": "after_local_absorption_or_24h"}, "v2", False, None),
    ({}, "v2", False, None),
    (None, "v2", False, None),
    ("tool-version/0", "v2", False, None),
    (["tool-version/0", "web_search", "v1"], "v2", False, None),
    (7, "v2", False, None),
]


@pytest.mark.parametrize("expiry,observed,evaluable,expired", CASES)
def test_helper_matches_expected_semantics(expiry, observed, evaluable, expired):
    assert expiry_helper.expiry_evaluable(expiry) is evaluable
    assert expiry_helper.expiry_expired(expiry, observed) is expired


def test_helper_matches_sim_module():
    if SIM is None:  # pragma: no cover - sim.py is in the repo
        pytest.skip("experiments/expiry/sim.py is not importable here")
    for expiry, observed, evaluable, expired in CASES:
        assert expiry_helper.expiry_evaluable(expiry) is SIM.expiry_evaluable(expiry), expiry
        assert expiry_helper.expiry_expired(expiry, observed) is SIM.expiry_expired(expiry, observed), expiry
        # and the hardcoded expectation above is what sim.py says
        assert SIM.expiry_evaluable(expiry) is evaluable, expiry
        assert SIM.expiry_expired(expiry, observed) is expired, expiry


def test_helper_constants_match_sim_module():
    if SIM is None:  # pragma: no cover - sim.py is in the repo
        pytest.skip("experiments/expiry/sim.py is not importable here")
    assert expiry_helper.EXPIRY_CONVENTION == SIM.EXPIRY_CONVENTION == "tool-version/0"
    assert expiry_helper.EXPIRY_TOOL == SIM.EXPIRY_TOOL
    assert SIM.expiry_evaluable(SIM.expiry_object("v1")) is True


def test_helper_returns_none_never_raises_on_odd_input():
    for expiry in (None, "", 0, [], (), object()):
        assert expiry_helper.expiry_evaluable(expiry) is False
        assert expiry_helper.expiry_expired(expiry, "v1") is None


def test_helper_does_not_mutate_the_object():
    expiry = dict(EVALUABLE)
    expiry_helper.expiry_expired(expiry, "v2")
    assert expiry == EVALUABLE
