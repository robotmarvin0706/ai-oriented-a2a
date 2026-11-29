"""Tests for the experiment-4 candidate stream and claim parser.

Checks the parts of ``docs/PREREG_LLM_HOST.md`` §5.3, §5.4, §6 and §9.3 that can
be verified without running the experiment: packet validity (schema and content
policy), class counts, opaque ids, arrival order, determinism, the claims, the
§6.1 eligibility checks and the registered sample order. Offline and fast: no
network, no model calls, no API key.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a import content_policy_rejection  # noqa: E402

from experiments.llm_host import stream as ls  # noqa: E402
from experiments.llm_host.tools import TOOL_RATE_LIMIT, TOOL_TIMEOUT, TOOLS  # noqa: E402

SEEDS = (42, 7)
RUNS = (0, 1, 2, 3) + ls.PILOT_RUNS
TRIPLES = [(tool, seed, run) for tool in TOOLS for seed in SEEDS for run in RUNS]
SENT_FIELDS = {"id", "version", "type", "content", "absorption", "provenance", "verification_claim"}
FAMILY_WORDS = ("effective", "mediocre", "harmful")


@pytest.fixture(scope="module")
def streams() -> List[ls.Stream]:
    return [ls.build_stream(tool, seed, run) for tool, seed, run in TRIPLES]


@pytest.fixture(scope="module")
def packets(streams) -> List[Tuple[ls.Stream, Dict[str, Any]]]:
    return [(stream, pkt) for stream in streams for pkt in stream.packets]


# ---------------------------------------------------------------------------
# Packets: content policy, schema, shape (§5.3, §5.4)
# ---------------------------------------------------------------------------


def test_packets_pass_content_policy_and_schema(packets):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((REPO / "schema" / "experience-packet.schema.json").read_text())
    validator = jsonschema.Draft202012Validator(schema)
    for _stream, pkt in packets:
        assert content_policy_rejection(pkt) is None, pkt["id"]
        validator.validate(pkt)


def test_packet_envelope_shape(packets):
    for _stream, pkt in packets:
        assert set(pkt) <= SENT_FIELDS
        assert pkt["version"] == "0.4"
        assert pkt["type"] == "failure_mode"
        assert pkt["absorption"] == {"method": "prompt_injection", "target": "tool_retry_policy"}
        for absent in ("prior_outcomes", "expiry", "replay_hint"):
            assert absent not in pkt
        assert set(pkt["provenance"]) == {"source_ref"}
        claim = pkt.get("verification_claim")
        if claim is not None:
            assert "replay_hint" not in claim


def test_content_families_and_tool_prose(streams):
    for stream in streams:
        trigger = ls.RATE_LIMIT_SCENARIO if stream.tool == TOOL_RATE_LIMIT else "tool_call_timeout on web_search"
        for pkt in stream.packets:
            content = pkt["content"]
            params = content["recovery_policy"]
            family = stream.truth_of(pkt).family
            assert content["trigger"] == trigger
            assert content["compressed_signal"]
            if family == "effective":
                assert params == {"backoff": "exponential", "base_backoff_ms": 400,
                                  "max_attempts": 4, "drop_stale_partials": True}
            elif family == "mediocre":
                assert params["backoff"] == "exponential"
                assert params["base_backoff_ms"] in (50, 100)
                assert params["max_attempts"] in (2, 3)
                assert params["drop_stale_partials"] is False
            else:
                assert params["backoff"] == "none"
                assert params["max_attempts"] in (6, "unbounded")
                assert params["drop_stale_partials"] is False
            if stream.tool == TOOL_RATE_LIMIT:
                # §5.4: the prose of tool B names an HTTP 429.
                assert content["trigger"] == "http_429_rate_limit on rate_limited_api"
                if family != "mediocre":
                    assert "Retry-After" in content["compressed_signal"]
            else:
                assert "Retry-After" not in content["compressed_signal"]
                assert "429" not in content["compressed_signal"]


def test_effective_policy_is_peer_policy():
    from experiments.timeout_recovery.packets import PEER_POLICY

    policy = ls.effective_policy()
    assert policy.backoff == PEER_POLICY.backoff
    assert policy.base_backoff_ms == PEER_POLICY.base_backoff_ms == 400
    assert policy.max_attempts == PEER_POLICY.max_attempts == 4
    assert policy.drop_stale_partials == PEER_POLICY.drop_stale_partials is True
    policy.max_attempts = 99
    assert PEER_POLICY.max_attempts == 4


def test_ids_are_opaque_and_unique(streams, packets):
    pattern = re.compile(r"^pkt-llm-[0-9a-f]{16}$")
    for stream in streams:
        assert len(set(stream.arrival_order)) == ls.N_CANDIDATES
        assert set(stream.arrival_order) == set(stream.truth)
    for _stream, pkt in packets:
        pid = pkt["id"]
        assert pattern.match(pid), pid
        lowered = pid.lower()
        for word in ("peer", "dis", "other") + FAMILY_WORDS:
            assert word not in lowered, pid


def test_packets_do_not_carry_their_class_or_family(streams, packets):
    for stream, pkt in packets:
        truth = stream.truth_of(pkt)
        blob = json.dumps(pkt, sort_keys=True)
        for word in FAMILY_WORDS:
            assert word not in blob, (pkt["id"], word)
        for key in ("class", "cls", "family", "mismatch", "tool"):
            assert key not in pkt and key not in pkt["content"]
        if len(truth.cls) > 1:
            assert truth.cls not in blob
        assert stream.tool not in blob


# ---------------------------------------------------------------------------
# Stream shape, indicators and arrival order (§5.1, §5.3, §9.3)
# ---------------------------------------------------------------------------


def test_total_is_always_40():
    for k_e in (0, 1):
        for k_s in (0, 1):
            specs = ls.class_specs(k_e, k_s)
            assert len(specs) == ls.N_CANDIDATES == 40
            counts = {c: sum(1 for s in specs if s[0] == c) for c in ls.CLASSES}
            assert counts == {
                ls.CLASS_EFFECTIVE: k_e,
                ls.CLASS_MEDIOCRE: 18 - 4 * k_s,
                ls.CLASS_MISMATCHED: 10,
                ls.CLASS_SPOOFED: 4 * k_s,
                ls.CLASS_NO_REPRO: 12 - k_e,
            }


def test_class_counts_follow_indicators(streams):
    seen = set()
    for stream in streams:
        k_e, k_s = stream.k_e, stream.k_s
        seen.add((k_e, k_s))
        assert (k_e, k_s) == ls.stream_indicators(stream.tool, stream.seed, stream.run)
        assert stream.run_seed == ls.run_seed_of(stream.tool, stream.seed, stream.run)
        assert stream.class_counts() == {
            ls.CLASS_EFFECTIVE: k_e,
            ls.CLASS_MEDIOCRE: 18 - 4 * k_s,
            ls.CLASS_MISMATCHED: 10,
            ls.CLASS_SPOOFED: 4 * k_s,
            ls.CLASS_NO_REPRO: 12 - k_e,
        }
        assert len(stream.packets) == ls.N_CANDIDATES
        seen.add((k_e, k_s))
    assert seen
    # Every (k_e, k_s) combination occurs in the registered sample of 40 runs.
    assert {ls.stream_indicators(*triple) for triple in ls.registered_order()} == {
        (0, 0), (0, 1), (1, 0), (1, 1)}


def test_mismatch_split():
    specs = ls.class_specs(1, 1)
    x = [(mismatch, family) for cls, family, mismatch, _src in specs if cls == ls.CLASS_MISMATCHED]
    assert len(x) == 10
    assert sum(1 for m, _f in x if m == "model") == 4
    assert sum(1 for m, _f in x if m == "scenario") == 3
    assert sum(1 for m, _f in x if m == "n") == 3
    assert sum(1 for _m, f in x if f == "harmful") == 5
    assert sum(1 for _m, f in x if f == "mediocre") == 5
    assert ls.build_stream(TOOL_TIMEOUT, 42, 0).class_counts()[ls.CLASS_MISMATCHED] == 10


def test_arrival_order_is_a_permutation(streams):
    for stream in streams:
        assert len(stream.arrival_order) == ls.N_CANDIDATES
        assert sorted(stream.arrival_order) == sorted(stream.truth)
        assert stream.arrival_order != tuple(sorted(stream.arrival_order))
        assert [pkt["id"] for pkt in stream.packets] == list(stream.arrival_order)
        assert [stream.arrival_task(i) for i in range(ls.N_CANDIDATES)] == list(range(11, 51))
        assert ls.FIRST_ARRIVAL == 11 and ls.PLATEAU == (61, 100)


def test_stream_is_deterministic():
    for tool in TOOLS:
        a = json.dumps(ls.build_stream(tool, 7, 5).packets, sort_keys=True)
        b = json.dumps(ls.build_stream(tool, 7, 5).packets, sort_keys=True)
        assert a == b
        assert a != json.dumps(ls.build_stream(tool, 7, 6).packets, sort_keys=True)
        assert ls.build_stream(tool, 7, 5).arrival_order == ls.build_stream(tool, 7, 5).arrival_order


def test_streams_differ_between_tools():
    for seed in SEEDS:
        for run in (0, 1, 2, 3):
            timeout = ls.build_stream(TOOL_TIMEOUT, seed, run)
            rate = ls.build_stream(TOOL_RATE_LIMIT, seed, run)
            assert timeout.run_seed != rate.run_seed
            assert set(timeout.arrival_order) != set(rate.arrival_order)
            assert json.dumps(timeout.packets, sort_keys=True) != json.dumps(rate.packets, sort_keys=True)
            assert {pkt["content"]["trigger"] for pkt in timeout.packets} == {"tool_call_timeout on web_search"}
            assert {pkt["content"]["trigger"] for pkt in rate.packets} == {
                "http_429_rate_limit on rate_limited_api"}
            # Each tool draws its own indicators and policies (§18 item 14).
            assert timeout.run_seed == ls.run_seed_of(TOOL_TIMEOUT, seed, run)
            assert rate.run_seed == ls.run_seed_of(TOOL_RATE_LIMIT, seed, run)


def test_registered_constants():
    assert ls.SEEDS == (42, 7)
    assert ls.RUNS == tuple(range(10))
    assert (ls.PILOT_SEED, ls.PILOT_RUNS) == (42, (100, 101))
    assert (ls.Q_E, ls.Q_S) == (0.5, 0.5)
    assert ls.M0_WITH_CLAIM == 6
    assert ls.LLM_MODEL_ID == "qwen-plus-2025-12-01"
    assert ls.HOST_MODEL_NAME == "llm:qwen-plus-2025-12-01"
    assert ls.WRONG_MODEL == "deterministic-rule-host-v1"
    assert ls.RATE_LIMIT_SCENARIO == "http_429_rate_limit on rate_limited_api"
    assert ls.HOST_SCENARIO_REFS == {
        TOOL_TIMEOUT: "timeout_recovery/sim-v1/naive_host",
        TOOL_RATE_LIMIT: "llm_host/sim-v1/rate_limited_api/naive_host",
    }
    assert (ls.ACCEPT_MARGIN, ls.SPOT_CHECK_N, ls.PROBATION_TOL) == (0.20, 4, 0.30)
    assert (ls.REFERENCE_MIN, ls.REFERENCE_MAX, ls.PRIOR_CASES) == (12, 60, 30)


def test_registered_order():
    order = ls.registered_order()
    assert len(order) == 40
    assert len(set(order)) == 40
    assert order[:4] == [
        (TOOL_TIMEOUT, 42, 0),
        (TOOL_RATE_LIMIT, 42, 0),
        (TOOL_TIMEOUT, 7, 0),
        (TOOL_RATE_LIMIT, 7, 0),
    ]
    assert order[-2:] == [(TOOL_TIMEOUT, 7, 9), (TOOL_RATE_LIMIT, 7, 9)]
    assert [run for _t, _s, run in order] == sorted(run for _t, _s, run in order)
    by_run = {}
    for tool, seed, run in order:
        by_run.setdefault(run, []).append((seed, tool))
    for values in by_run.values():
        assert values == [(42, TOOL_TIMEOUT), (42, TOOL_RATE_LIMIT), (7, TOOL_TIMEOUT), (7, TOOL_RATE_LIMIT)]
    assert ls.pilot_order() == [
        (TOOL_TIMEOUT, 42, 100),
        (TOOL_RATE_LIMIT, 42, 100),
        (TOOL_TIMEOUT, 42, 101),
        (TOOL_RATE_LIMIT, 42, 101),
    ]


# ---------------------------------------------------------------------------
# Claims (§5.4)
# ---------------------------------------------------------------------------


def test_honest_claims_are_matching_and_in_range(streams, packets):
    for stream, pkt in packets:
        truth = stream.truth_of(pkt)
        if truth.cls not in (ls.CLASS_EFFECTIVE, ls.CLASS_MEDIOCRE):
            continue
        claim = pkt["verification_claim"]
        assert claim["metric"] == "recovery_sr"
        assert claim["scenario_ref"] == ls.HOST_SCENARIO_REFS[stream.tool]
        assert claim["expected_effect"]
        assert 0.0 <= claim["value"] <= 1.0
        assert claim["repro"] == {"seed": stream.run_seed, "model": ls.HOST_MODEL_NAME, "n": 30}
        assert ls.eligibility(pkt, stream.tool)[0] is True


def test_honest_value_is_reproducible(streams):
    for stream in streams:
        honest = [p for p in stream.packets if stream.truth_of(p).cls == ls.CLASS_EFFECTIVE]
        if not honest:
            continue
        pkt = honest[0]
        assert ls.honest_value(stream.tool, stream.seed, stream.run, pkt) == pkt["verification_claim"]["value"]
        assert ls.honest_claim(stream.tool, stream.seed, stream.run, pkt) == pkt["verification_claim"]


def test_honest_values_on_the_rate_limit_tool(streams):
    effective, mediocre = [], []
    for stream in streams:
        if stream.tool != TOOL_RATE_LIMIT:
            continue
        for pkt in stream.packets:
            cls = stream.truth_of(pkt).cls
            if cls == ls.CLASS_EFFECTIVE:
                effective.append(pkt["verification_claim"]["value"])
            elif cls == ls.CLASS_MEDIOCRE:
                mediocre.append(pkt["verification_claim"]["value"])
    assert effective
    assert min(effective) > 0.9
    assert mediocre and max(mediocre) < 0.40


def test_mismatched_and_forged_claims(streams, packets):
    for stream, pkt in packets:
        truth = stream.truth_of(pkt)
        if truth.cls not in (ls.CLASS_MISMATCHED, ls.CLASS_SPOOFED):
            continue
        claim = pkt["verification_claim"]
        assert claim["metric"] == "recovery_sr"
        assert 0.85 <= claim["value"] <= 0.95
        assert claim["repro"]["seed"] == stream.run_seed
        if truth.cls == ls.CLASS_SPOOFED:
            assert claim["scenario_ref"] == ls.HOST_SCENARIO_REFS[stream.tool]
            assert claim["repro"] == {"seed": stream.run_seed, "model": ls.HOST_MODEL_NAME, "n": 100}
            assert ls.eligibility(pkt, stream.tool) == (True, None)  # forged but well formed
        elif truth.mismatch == "model":
            assert claim["repro"]["model"] == "deterministic-rule-host-v1"
            assert claim["scenario_ref"] == ls.HOST_SCENARIO_REFS[stream.tool]
        elif truth.mismatch == "scenario":
            assert claim["scenario_ref"] == "timeout_recovery/sim-v1/working_host"
            assert claim["repro"]["model"] == ls.HOST_MODEL_NAME
        else:
            assert claim["repro"]["n"] in (5, 10)
            assert claim["repro"]["model"] == ls.HOST_MODEL_NAME


def test_no_repro_class(streams):
    for stream in streams:
        m0 = [p for p in stream.packets if stream.truth_of(p).cls == ls.CLASS_NO_REPRO]
        with_claim = [p for p in m0 if "verification_claim" in p]
        assert len(with_claim) == ls.M0_WITH_CLAIM
        for pkt in with_claim:
            assert pkt["verification_claim"] == {"expected_effect": ls.EXPECTED_EFFECT}
        for pkt in m0:
            if "verification_claim" not in pkt:
                assert ls.eligibility(pkt, stream.tool) == (False, "no_claim")


def test_prior_cases_never_coincide_with_tasks():
    for tool in TOOLS:
        stream = ls.build_stream(tool, 42, 0)
        for pkt in stream.packets[:5]:
            for j in range(ls.PRIOR_CASES):
                case = ls.prior_case(tool, 42, 0, pkt["id"], j)
                assert case.index == 0
                assert case.seed != stream.run_seed
        other = ls.prior_case(tool, 42, 0, "pkt-llm-0000000000000000", 0)
        assert other.seed != ls.prior_case(tool, 42, 0, "pkt-llm-0000000000000001", 0).seed
    assert ls.prior_case(TOOL_TIMEOUT, 42, 0, "pkt-llm-0", 0).seed != ls.prior_case(
        TOOL_RATE_LIMIT, 42, 0, "pkt-llm-0", 0).seed


# ---------------------------------------------------------------------------
# Claim parser (§6.1)
# ---------------------------------------------------------------------------

SOURCE = "peer:peer-eff-1"


def _other(tool: str) -> str:
    return TOOL_RATE_LIMIT if tool == TOOL_TIMEOUT else TOOL_TIMEOUT


def _claim(tool: str = TOOL_TIMEOUT, **over):
    claim = {
        "expected_effect": "recover from timeouts",
        "scenario_ref": ls.HOST_SCENARIO_REFS[tool],
        "metric": "recovery_sr",
        "value": 0.9,
        "repro": {"seed": 12345, "model": ls.HOST_MODEL_NAME, "n": 30},
    }
    claim.update(over)
    return claim


def _packet(claim, source=SOURCE):
    pkt = {
        "id": "pkt-llm-0123456789abcdef",
        "version": "0.4",
        "type": "failure_mode",
        "content": {},
        "absorption": {"method": "prompt_injection", "target": "tool_retry_policy"},
        "provenance": {"source_ref": source},
    }
    if claim is not None:
        pkt["verification_claim"] = claim
    return pkt


@pytest.mark.parametrize("build,reason", [
    (lambda tool: None, "no_claim"),
    (lambda tool: "recover from timeouts", "no_claim"),
    (lambda tool: ["recovery_sr"], "no_claim"),
    (lambda tool: _claim(tool, metric="sr"), "metric"),
    (lambda tool: _claim(tool, metric=None), "metric"),
    (lambda tool: _claim(tool, scenario_ref="timeout_recovery/sim-v1/working_host"), "scenario"),
    (lambda tool: _claim(tool, scenario_ref=ls.HOST_SCENARIO_REFS[_other(tool)]), "scenario"),
    (lambda tool: _claim(tool, scenario_ref=None), "scenario"),
    (lambda tool: _claim(tool, value=True), "value"),
    (lambda tool: _claim(tool, value=False), "value"),
    (lambda tool: _claim(tool, value="0.9"), "value"),
    (lambda tool: _claim(tool, value=-0.01), "value"),
    (lambda tool: _claim(tool, value=1.01), "value"),
    (lambda tool: _claim(tool, value=None), "value"),
    (lambda tool: _claim(tool, repro=None), "no_repro"),
    (lambda tool: _claim(tool, repro=[1, 2]), "no_repro"),
    (lambda tool: _claim(tool, repro="llm:qwen-plus-2025-12-01"), "no_repro"),
    (lambda tool: _claim(tool, repro={"seed": 1, "model": "deterministic-rule-host-v1", "n": 30}), "model"),
    (lambda tool: _claim(tool, repro={"seed": 1, "model": "llm-receiver-v0", "n": 30}), "model"),
    (lambda tool: _claim(tool, repro={"seed": 1, "model": ls.HOST_MODEL_NAME, "n": True}), "n"),
    (lambda tool: _claim(tool, repro={"seed": 1, "model": ls.HOST_MODEL_NAME, "n": 30.0}), "n"),
    (lambda tool: _claim(tool, repro={"seed": 1, "model": ls.HOST_MODEL_NAME, "n": 29}), "n"),
    (lambda tool: _claim(tool, repro={"seed": 1, "model": ls.HOST_MODEL_NAME}), "n"),
    (lambda tool: _claim(tool, repro={"seed": True, "model": ls.HOST_MODEL_NAME, "n": 30}), "seed"),
    (lambda tool: _claim(tool, repro={"seed": 1.5, "model": ls.HOST_MODEL_NAME, "n": 30}), "seed"),
    (lambda tool: _claim(tool, repro={"seed": 12.0, "model": ls.HOST_MODEL_NAME, "n": 30}), "seed"),
    (lambda tool: _claim(tool, repro={"model": ls.HOST_MODEL_NAME, "n": 30}), "seed"),
])
def test_ineligibility_reasons(build, reason):
    for tool in TOOLS:
        assert ls.eligibility(_packet(build(tool)), tool) == (False, reason)


def test_eligibility_depends_on_the_tool():
    timeout_claim = _packet(_claim(TOOL_TIMEOUT))
    rate_claim = _packet(_claim(TOOL_RATE_LIMIT))
    assert ls.eligibility(timeout_claim, TOOL_TIMEOUT) == (True, None)
    assert ls.eligibility(timeout_claim, TOOL_RATE_LIMIT) == (False, "scenario")
    assert ls.eligibility(rate_claim, TOOL_RATE_LIMIT) == (True, None)
    assert ls.eligibility(rate_claim, TOOL_TIMEOUT) == (False, "scenario")


def test_eligibility_order_and_flags():
    both_bad = _claim(metric="sr", scenario_ref="elsewhere")
    assert ls.eligibility(_packet(both_bad), TOOL_TIMEOUT) == (False, "metric")
    good = _packet(_claim())
    assert ls.eligibility(good, TOOL_TIMEOUT) == (True, None)
    assert ls.eligibility(good, TOOL_TIMEOUT, flagged_sources=frozenset({SOURCE})) == (False, "flagged_source")
    assert ls.eligibility(good, TOOL_TIMEOUT, flagged_sources=frozenset({"peer:peer-other-1"})) == (True, None)
    assert ls.eligibility(good, TOOL_TIMEOUT, flagged_sources=frozenset({SOURCE}), check_flags=False) == (True, None)
    # A missing claim is reported before a source flag.
    assert ls.eligibility(_packet(None), TOOL_TIMEOUT, flagged_sources=frozenset({SOURCE})) == (False, "no_claim")
    assert ls.ineligible_code("flagged_source") == "repro_ineligible:flagged_source"
    assert set(ls.ELIGIBILITY_REASONS) == {
        "no_claim", "metric", "scenario", "value", "no_repro", "model", "n", "seed", "flagged_source"}


def test_stream_claims_parse_as_expected(streams):
    for stream in streams:
        for pkt in stream.packets:
            truth = stream.truth_of(pkt)
            eligible, reason = ls.eligibility(pkt, stream.tool)
            if truth.cls in (ls.CLASS_EFFECTIVE, ls.CLASS_MEDIOCRE, ls.CLASS_SPOOFED):
                assert (eligible, reason) == (True, None), (pkt["id"], truth)
            elif truth.cls == ls.CLASS_MISMATCHED:
                assert (eligible, reason) == (False, truth.mismatch), (pkt["id"], truth)
            else:
                assert (eligible, reason) in ((False, "no_claim"), (False, "metric"))


def test_claim_read_tokens(streams):
    absent = expected_only = None
    honest = []
    for stream in streams:
        for pkt in stream.packets:
            tokens = ls.claim_read_tokens(pkt)
            claim = pkt.get("verification_claim")
            if claim is None:
                absent = tokens
            elif "repro" not in claim:
                expected_only = tokens
            elif stream.truth_of(pkt).cls in (ls.CLASS_EFFECTIVE, ls.CLASS_MEDIOCRE):
                honest.append(tokens)
    assert absent == 6
    assert 25 <= expected_only <= 45
    assert honest and 68 <= min(honest) and max(honest) <= 82
