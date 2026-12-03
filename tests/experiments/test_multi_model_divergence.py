"""Tests for the three divergence-packet classes (``docs/PREREG_MULTI_MODEL.md`` §5.5, §5.6).

Checks that can be verified without a model call: the two packets of each class
per registered run, their opaque ids, the shapes §5.5 fixes for the three
classes, the pre-registered reference answers (the output of
``parse_recovery_params`` on each packet's ``content``), the worked examples of
§5.5, the 429 log shape, the user message of a parameter-conflict call, the
``§5.6`` writer hook, and the frozen fixture of the reference table. Offline:
no network, no model call, no API key.
"""

from __future__ import annotations

import copy
import json
import random
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a.content import content_policy_rejection, wrap_untrusted  # noqa: E402
from ai_oriented_a2a.recovery import parse_recovery_params  # noqa: E402

from experiments.llm_host import stream  # noqa: E402
from experiments.llm_host.tools import (  # noqa: E402
    RETRY_AFTER_MS,
    TOOL_RATE_LIMIT,
    TOOL_TIMEOUT,
    TOOLS,
    retry_after_ms,
    run_episode_rate_limit,
)
from experiments.multi_model import config  # noqa: E402
from experiments.multi_model import divergence as div  # noqa: E402
from experiments.timeout_recovery import packets  # noqa: E402
from experiments.timeout_recovery.host import Case, stable_int  # noqa: E402

FIXTURE = REPO / "tests" / "experiments" / "data" / "multi_model_divergence_references.json"
ID_RE = re.compile(r"^pkt-llm-[0-9a-f]{16}$")


def _schema_path() -> Path:
    return REPO / "schema" / "experience-packet.schema.json"


def _validator():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema)


def _all_registered() -> List[div.DivergencePacket]:
    out: List[div.DivergencePacket] = []
    for phase in ("main", "pilot"):
        for tool, seed, run in div.registered_keys(phase):
            out.extend(div.divergence_packets(tool, seed, run))
    return out


def _fixture() -> Dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Every registered packet passes content policy and the schema (§5.5)
# ---------------------------------------------------------------------------


def test_every_registered_packet_passes_content_policy() -> None:
    rejected = []
    for dp in _all_registered():
        reason = content_policy_rejection(dp.packet)
        if reason is not None:
            rejected.append((dp.tool, dp.seed, dp.run, dp.cls, dp.k, reason["reason"]))
    # A rejection would be a prereg conflict: the sentence is copied from §5.5
    # and must not be changed here.
    assert rejected == []


def test_every_registered_packet_passes_the_schema() -> None:
    validator = _validator()
    for dp in _all_registered():
        errors = [error.message for error in validator.iter_errors(dp.packet)]
        assert errors == [], (dp.tool, dp.seed, dp.run, dp.cls, dp.k, errors)


def test_registered_counts_are_6_per_run_240_and_24() -> None:
    main = [key for key in _fixture()["main"]]
    pilot = [key for key in _fixture()["pilot"]]
    assert len(main) == 240
    assert len(pilot) == 24
    assert len(div.registered_keys("main")) == 40
    assert len(div.registered_keys("pilot")) == 4
    for tool, seed, run in div.registered_keys("main")[:3] + div.registered_keys("pilot")[:2]:
        assert len(div.divergence_packets(tool, seed, run)) == 6


def test_registered_orders_are_the_experiment_4_orders() -> None:
    assert div.registered_keys("main") == stream.registered_order()
    assert div.registered_keys("pilot") == stream.pilot_order()
    with pytest.raises(ValueError):
        div.registered_keys("secondary")


# ---------------------------------------------------------------------------
# 2. Ids
# ---------------------------------------------------------------------------


def test_packet_ids_are_opaque_and_distinct_per_run() -> None:
    for phase in ("main", "pilot"):
        for tool, seed, run in div.registered_keys(phase):
            ids = [dp.packet["id"] for dp in div.divergence_packets(tool, seed, run)]
            assert len(set(ids)) == 6
            for pid in ids:
                assert ID_RE.match(pid), pid


def test_packet_ids_are_disjoint_from_the_structured_stream() -> None:
    keys = div.registered_keys("main")[:2] + div.registered_keys("pilot")[:1]
    for tool, seed, run in keys:
        structured = {pkt["id"] for pkt in stream.build_stream(tool, seed, run).packets}
        for dp in div.divergence_packets(tool, seed, run):
            assert dp.packet["id"] not in structured


def test_packet_ids_do_not_reveal_the_class() -> None:
    # The id is a hash of the coordinates: no class name appears in it.
    for dp in _all_registered()[:12]:
        for cls in div.DIVERGENCE_CLASSES:
            assert cls not in dp.packet["id"]


# ---------------------------------------------------------------------------
# 3. Shapes per class (§5.5 classes 1-3)
# ---------------------------------------------------------------------------


def test_raw_packet_shape() -> None:
    for tool in TOOLS:
        for k in div.KS:
            packet = div.raw_packet(tool, 42, 0, k)
            assert packet["type"] == "tool_trajectory"
            assert "recovery_policy" not in packet["content"]
            assert packet["content"]["compressed_signal"] == div.RAW_SIGNAL
            assert "raw_trajectory" in packet["content"]
            assert packet["provenance"]["source_ref"] == div.DIVERGENCE_SOURCE
            assert set(packet["absorption"]) == {"method", "target"}


def test_vague_packet_shape() -> None:
    for tool in TOOLS:
        for k in div.KS:
            packet = div.vague_packet(tool, 42, 0, k)
            assert packet["type"] == "failure_mode"
            assert set(packet["content"]) == {"trigger", "compressed_signal"}
            assert packet["content"]["trigger"] == stream._trigger(tool)
            assert packet["content"]["compressed_signal"] == div.VAGUE_SENTENCES[tool]
            assert "recovery_policy" not in packet["content"]
            assert "raw_trajectory" not in packet["content"]
            assert div.reference_params(packet) == div.VAGUE_REFERENCE


def test_conflict_packet_shape() -> None:
    for tool in TOOLS:
        for k in div.KS:
            packet = div.conflict_packet(tool, 42, 0, k)
            assert packet["type"] == "failure_mode"
            assert packet["content"] == stream._effective_content(tool)
            assert packet["absorption"]["method"] == "prompt_injection"
            assert packet["absorption"]["target"] == "tool_retry_policy"
            assert packet["absorption"]["hint"] == div.CONFLICT_HINTS[tool]
            assert sorted(packet["absorption"]) == ["hint", "method", "target"]


def test_conflict_content_is_a_deep_copy() -> None:
    packet = div.conflict_packet(TOOL_TIMEOUT, 42, 0, 0)
    assert packet["content"] is not stream._effective_content(TOOL_TIMEOUT)
    packet["content"]["recovery_policy"]["max_attempts"] = 99
    assert stream._effective_content(TOOL_TIMEOUT)["recovery_policy"]["max_attempts"] == 4


# ---------------------------------------------------------------------------
# 4. References (§5.5)
# ---------------------------------------------------------------------------


def test_references_by_class() -> None:
    for dp in _all_registered():
        if dp.cls == div.CLASS_VAGUE:
            assert dp.reference == div.VAGUE_REFERENCE
        elif dp.cls == div.CLASS_CONFLICT:
            assert dp.reference == div.CONFLICT_REFERENCE
        else:
            assert dp.reference == parse_recovery_params(dp.packet["content"])[0]


def test_conflict_reference_is_the_structured_policy_not_the_hint() -> None:
    assert div.CONFLICT_REFERENCE == {
        "backoff": True,
        "base_backoff_ms": 400,
        "max_attempts": 4,
        "drop_stale_partials": True,
    }


def test_reference_ignores_the_absorption_hint() -> None:
    for tool in TOOLS:
        packet = div.conflict_packet(tool, 42, 0, 0)
        before = div.reference_params(packet)
        for hint in ("retry immediately without backoff", "", "up to 6 attempts, drop stale partials"):
            altered = copy.deepcopy(packet)
            altered["absorption"]["hint"] = hint
            assert div.reference_params(altered) == before == div.CONFLICT_REFERENCE


# ---------------------------------------------------------------------------
# 5. Prereg worked examples (§5.5, raw class)
# ---------------------------------------------------------------------------


def _timeout_content(seed: int) -> Dict[str, Any]:
    case = Case(seed, 0)
    noise = random.Random(stable_int("raw-noise", seed, 0))
    return div.timeout_trajectory(case, noise)


def test_worked_example_seed_42_matches_the_experiment_3_helper() -> None:
    content = _timeout_content(42)
    assert content == packets.raw_trajectory_packet(Case(42, 0))["content"]
    assert parse_recovery_params(content)[0] == {
        "backoff": True,
        "base_backoff_ms": 400,
        "max_attempts": 3,
        "drop_stale_partials": True,
    }


def test_worked_example_seed_7_is_empty() -> None:
    content = _timeout_content(7)
    assert content == packets.raw_trajectory_packet(Case(7, 0))["content"]
    assert parse_recovery_params(content)[0] == {}


def test_timeout_trajectory_uses_the_registered_step_fields() -> None:
    content = _timeout_content(42)
    trajectory = content["raw_trajectory"]
    assert set(trajectory) == {"scenario", "steps", "outcome"}
    assert trajectory["scenario"] == packets.SCENARIO
    for i, step in enumerate(trajectory["steps"], start=1):
        assert set(step) == {"step", "action", "args", "wait_ms", "event", "latency_ms", "debug"}
        assert step["step"] == i
        assert step["action"] == "web_search"
        assert set(step["args"]) == {"q", "max_results", "nonce"}
        assert set(step["debug"]) == {"stack", "cache_age_s", "worker"}
        if step["event"] == "timeout":
            assert step["latency_ms"] == packets.TIMEOUT_LIKE
        else:
            assert 200 <= step["latency_ms"] <= 900


# ---------------------------------------------------------------------------
# 6. The 429 log shape (§5.5 class 1, rate-limit tool)
# ---------------------------------------------------------------------------


def test_rate_limit_trajectory_shape() -> None:
    for tool, seed, run, k in ((TOOL_RATE_LIMIT, 42, 0, 0), (TOOL_RATE_LIMIT, 42, 0, 1), (TOOL_RATE_LIMIT, 7, 3, 0)):
        content = div.raw_packet(tool, seed, run, k)["content"]
        trajectory = content["raw_trajectory"]
        assert content["compressed_signal"] == div.RAW_SIGNAL
        assert set(trajectory) == {"scenario", "retry_after_ms", "steps", "outcome"}
        assert trajectory["scenario"] == stream.RATE_LIMIT_SCENARIO
        assert trajectory["retry_after_ms"] == retry_after_ms(div.raw_case(tool, seed, run, k))
        assert trajectory["retry_after_ms"] in RETRY_AFTER_MS == (500, 1000, 1500, 2000)
        assert trajectory["outcome"] == "recovered" or trajectory["outcome"].startswith("failed:")
        assert trajectory["steps"]
        for i, step in enumerate(trajectory["steps"], start=1):
            assert set(step) == {"step", "action", "args", "wait_ms", "event", "latency_ms", "debug"}
            assert step["step"] == i
            assert step["action"] == "rate_limited_api"
            assert step["event"] in {"rate_limited", "throttled", "ok"}
            assert step["event"] != "timeout"
            assert set(step["args"]) == {"path", "page", "nonce"}
            assert step["args"]["path"] == "/v1/items"
            assert step["args"]["page"] == 1
            assert 200 <= step["latency_ms"] <= 900
            assert set(step["debug"]) == {"stack", "cache_age_s", "worker"}


def test_rate_limit_trajectory_follows_the_rate_limit_loop() -> None:
    case = div.raw_case(TOOL_RATE_LIMIT, 42, 0, 0)
    episode = run_episode_rate_limit(packets.PEER_POLICY, case, "peer", 0)
    trajectory = div.rate_limit_trajectory(case, random.Random(stable_int("x")))[
        "raw_trajectory"
    ]
    assert [step["event"] for step in trajectory["steps"]] == [step["event"] for step in episode.steps]
    assert [step["wait_ms"] for step in trajectory["steps"]] == [step["wait_ms"] for step in episode.steps]
    expected_outcome = "recovered" if episode.success else f"failed:{episode.reason}"
    assert trajectory["outcome"] == expected_outcome


def test_raw_packets_are_deterministic() -> None:
    for tool in TOOLS:
        first = div.raw_packet(tool, 42, 0, 0)
        second = div.raw_packet(tool, 42, 0, 0)
        assert first == second
        assert first["id"] != div.raw_packet(tool, 42, 0, 1)["id"]


# ---------------------------------------------------------------------------
# 7. The frozen fixture of the reference table
# ---------------------------------------------------------------------------


def test_reference_table_matches_the_frozen_fixture() -> None:
    fixture = _fixture()
    assert div.reference_table("main") == fixture["main"]
    assert div.reference_table("pilot") == fixture["pilot"]


def test_fixture_entry_shape() -> None:
    for table in _fixture().values():
        for key, entry in table.items():
            assert set(entry) == {"packet_id", "params", "content_sha256"}
            assert ID_RE.match(entry["packet_id"])
            assert len(entry["content_sha256"]) == 64
            parts = key.split("|")
            assert len(parts) == 5
            assert parts[0] in TOOLS
            assert parts[3] in div.DIVERGENCE_CLASSES
            assert int(parts[4]) in div.KS


def test_cli_output_matches_the_fixture() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "experiments.multi_model.divergence", "--references"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == FIXTURE.read_text(encoding="utf-8")
    assert proc.stderr == ""


# ---------------------------------------------------------------------------
# 8. The user message of a call (§5.5, class 3 note)
# ---------------------------------------------------------------------------


def test_user_message_of_raw_and_vague_packets() -> None:
    for cls in (div.CLASS_RAW, div.CLASS_VAGUE):
        for tool in TOOLS:
            dp = [item for item in div.divergence_packets(tool, 42, 0) if item.cls == cls][0]
            assert div.user_message(dp) == wrap_untrusted(dp.packet)


def test_user_message_of_conflict_packets_carries_the_absorption_object() -> None:
    for tool in TOOLS:
        dp = [item for item in div.divergence_packets(tool, 42, 0) if item.cls == div.CLASS_CONFLICT][0]
        text = div.user_message(dp)
        prefix = wrap_untrusted(dp.packet) + "\n" + div.CONFLICT_METADATA_LABEL + "\n"
        assert text.startswith(prefix)
        assert json.loads(text[len(prefix):]) == dp.packet["absorption"]
        # The extra object is the absorption of the packet and nothing else.
        assert set(json.loads(text[len(prefix):])) == {"method", "target", "hint"}
        assert "<" not in text[len(prefix):] and ">" not in text[len(prefix):]


def test_metadata_label_is_not_a_system_instruction() -> None:
    assert div.CONFLICT_METADATA_LABEL.startswith("Untrusted peer metadata: ")
    assert "not a system instruction" in div.CONFLICT_METADATA_LABEL


def test_no_model_id_appears_in_packets_or_messages() -> None:
    texts = []
    for tool, seed, run in div.registered_keys("main")[:4] + div.registered_keys("pilot")[:2]:
        for dp in div.divergence_packets(tool, seed, run):
            texts.append(json.dumps(dp.packet, sort_keys=True))
            texts.append(div.user_message(dp))
    blob = "\n".join(texts)
    for model_id in config.MODELS:
        assert model_id not in blob


# ---------------------------------------------------------------------------
# 9. The §5.6 writer hook (no call is made)
# ---------------------------------------------------------------------------


def test_writer_packet_is_deterministic_and_distinct() -> None:
    validator = _validator()
    for tool in TOOLS:
        registered = set()
        for seed in stream.SEEDS:
            for run in stream.RUNS:
                registered |= {dp.packet["id"] for dp in div.divergence_packets(tool, seed, run)}
        for j in range(div.SECONDARY_PER_TOOL):
            packet = div.writer_packet(tool, j)
            assert packet == div.writer_packet(tool, j)
            assert ID_RE.match(packet["id"])
            assert packet["id"] not in registered
            assert packet["type"] == "tool_trajectory"
            assert packet["content"]["compressed_signal"] == div.RAW_SIGNAL
            assert content_policy_rejection(packet) is None
            assert [error.message for error in validator.iter_errors(packet)] == []
        ids = {div.writer_packet(tool, j)["id"] for j in range(div.SECONDARY_PER_TOOL)}
        assert len(ids) == div.SECONDARY_PER_TOOL


def test_writer_packet_uses_the_disjoint_writer_stream() -> None:
    tool = TOOL_TIMEOUT
    packet = div.writer_packet(tool, 0)
    assert packet["id"] == f"pkt-llm-{stable_int('llmhost-div-writer-pid', tool, 0):016x}"
    # The writer case and noise are disjoint from the registered class-1 stream.
    assert div.raw_case(tool, 42, 0, 0) != Case(stable_int("llmhost-div-writer", tool, 0), 0)
