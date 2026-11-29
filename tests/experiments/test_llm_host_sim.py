"""Tests for ``experiments/llm_host/sim.py`` (PREREG_LLM_HOST §4.1-§8).

Checks the parts of ``docs/PREREG_LLM_HOST.md`` that can be verified offline:
the arm table without D1 (§4.1), one recorded model call per run shared by arms
C, D2 and V2 (§4.4), the measured-usage and the proxy-only token ledgers (§7),
the model-call figures (§8.3), the deterministic run record and the call trace,
and that a client exception propagates out of ``simulate_run`` (§13).

Every transport here is the shared fake of ``llm_host_fakes.py``: it answers like
the rule parser and takes a fixed ``usage``. No network, no API key, no real model
call. ``n_tasks=100`` is used with a few runs only, so the whole file runs in a
couple of seconds.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiments.llm_host import model as lm  # noqa: E402
from experiments.llm_host import sim  # noqa: E402
from experiments.llm_host.stream import build_stream  # noqa: E402
from experiments.llm_host.tools import TOOL_RATE_LIMIT, TOOL_TIMEOUT  # noqa: E402
from experiments.timeout_recovery.host import (  # noqa: E402
    RuleStrategyModel,
    approx_tokens,
    unwrap_block,
)
from llm_host_fakes import (  # noqa: E402
    CALLED_AT,
    LLM_KEYS,
    AbortingTransport,
    EmptyTransport,
    OneErrorTransport,
    RuleTransport,
    block_and_params,
    client_of,
    noop_sleep,
    reply_object,
)

TOOLS = (TOOL_TIMEOUT, TOOL_RATE_LIMIT)
SEED = 42
RUN = 0
N_TASKS = 100
MODEL_ARMS = ("C", "D2", "V2")
#: The wall-clock fields of a trace record: the latency a call measured and the
#: call time ``called_at``. Both are readings of a clock, not properties of the
#: simulation, so a trace comparison leaves them out (§14).
WALL_CLOCK_KEYS = ("called_at", "latency_ms")


def without_wall_clock(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The trace rows without the wall-clock fields of ``WALL_CLOCK_KEYS`` (§14)."""
    return [{k: v for k, v in row.items() if k not in WALL_CLOCK_KEYS} for row in rows]


def run_of(
    tool: str, transport: Any, seed: int = SEED, run: int = RUN
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """One full run: ``(record, trace)`` at ``n_tasks=100``."""
    return sim.run_with_trace(tool, seed, run, client_of(transport), n_tasks=N_TASKS)


# ---------------------------------------------------------------------------
# Module-scope runs: a few simulations, shared by the tests (fast)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def equal_runs() -> Dict[str, Any]:
    """Usage equal to the proxy absorb block, both tools."""
    return {tool: run_of(tool, RuleTransport(extra=0)) for tool in TOOLS}


@pytest.fixture(scope="module")
def larger_runs() -> Dict[str, Any]:
    """Usage larger than the proxy absorb block, both tools."""
    return {tool: run_of(tool, RuleTransport(extra=100)) for tool in TOOLS}


@pytest.fixture(scope="module")
def empty_runs() -> Dict[str, Any]:
    """A fake that answers ``{}`` to everything, both tools."""
    return {tool: run_of(tool, EmptyTransport()) for tool in TOOLS}


# ---------------------------------------------------------------------------
# Arms and record shape (§4.1, §8)
# ---------------------------------------------------------------------------


def test_arms_and_order_without_d1() -> None:
    assert sim.ARMS == {
        "A": "no_sharing",
        "C": "always_full_gate",
        "D2": "repro_guarded_fast_path",
        "V1": "content_stub",
        "V2": "random_skip",
    }
    assert sim.ARM_ORDER == ("A", "C", "D2", "V1", "V2")
    assert "D1" not in sim.ARMS
    assert "D1" not in sim.ARM_ORDER
    assert not hasattr(sim, "_blind_install")


def test_run_record_shape_and_json(equal_runs) -> None:
    for tool in TOOLS:
        record, trace = equal_runs[tool]
        assert record["tool"] == tool
        assert record["seed"] == SEED
        assert record["run"] == RUN
        assert record["run_seed"] == build_stream(tool, SEED, RUN).run_seed
        assert set(record["arms"]) == set(sim.ARM_ORDER)
        assert len(trace) == record["calls"]["n_calls"]
        for arm in sim.ARM_ORDER:
            ep = record["arms"][arm]
            assert ep["arm"] == arm
            assert ep["name"] == sim.ARMS[arm]
            assert ep["tool"] == tool
            for key in ("task_tokens", "gate_tokens", "repro_overhead_tokens",
                        "verification_tokens", "total_tokens",
                        "gate_tokens_proxy", "repro_overhead_tokens_proxy",
                        "verification_tokens_proxy", "total_tokens_proxy",
                        "model_derives", "derive_status", "plateau_SR"):
                assert key in ep
            assert ep["verification_tokens"] == (
                ep["gate_tokens"] + ep["repro_overhead_tokens"]
            )
            assert ep["total_tokens"] == ep["task_tokens"] + ep["verification_tokens"]
            assert ep["verification_tokens_proxy"] == (
                ep["gate_tokens_proxy"] + ep["repro_overhead_tokens_proxy"]
            )
            assert ep["total_tokens_proxy"] == (
                ep["task_tokens"] + ep["verification_tokens_proxy"]
            )
            assert set(ep["derive_status"]) == set(sim.DERIVE_STATUSES)
        json.dumps(record, sort_keys=True)  # JSON-serialisable; the record has no clock
        json.dumps(trace, sort_keys=True)


def test_no_latency_or_wall_clock_in_the_record(equal_runs) -> None:
    for tool in TOOLS:
        record, trace = equal_runs[tool]
        text = json.dumps(record)
        assert "latency" not in text
        assert "elapsed" not in text
        # every trace record carries the latency the call measured (§14)
        assert all("latency_ms" in row for row in trace)


def test_the_fake_client_stamps_every_call_with_one_fixed_call_time(equal_runs) -> None:
    # ``client_of`` injects the fixed clock of the fakes, so ``called_at`` is no
    # reading of the wall clock and two runs of the same triples stay comparable (§14).
    for tool in TOOLS:
        _record, trace = equal_runs[tool]
        assert trace
        assert {row["called_at"] for row in trace} == {CALLED_AT}


# ---------------------------------------------------------------------------
# Token accounting (§7)
# ---------------------------------------------------------------------------


def test_equal_usage_makes_the_two_ledgers_agree(equal_runs) -> None:
    for tool in TOOLS:
        record, _trace = equal_runs[tool]
        for arm in sim.ARM_ORDER:
            ep = record["arms"][arm]
            assert ep["gate_tokens"] == ep["gate_tokens_proxy"]
            assert ep["repro_overhead_tokens"] == ep["repro_overhead_tokens_proxy"]
            assert ep["verification_tokens"] == ep["verification_tokens_proxy"]
            assert ep["total_tokens"] == ep["total_tokens_proxy"]


def test_larger_usage_raises_the_measured_ledger_only(larger_runs, equal_runs) -> None:
    for tool in TOOLS:
        large, _trace = larger_runs[tool]
        small, _small_trace = equal_runs[tool]
        for arm in MODEL_ARMS:
            ep = large["arms"][arm]
            base = small["arms"][arm]
            assert ep["verification_tokens"] > ep["verification_tokens_proxy"]
            assert ep["total_tokens"] > ep["total_tokens_proxy"]
            # decisions use the proxy, so the outcome does not move
            assert ep["task_tokens"] == ep["total_tokens"] - ep["verification_tokens"]
            assert ep["task_tokens"] == base["task_tokens"]
            assert ep["plateau_SR"] == base["plateau_SR"]
            assert ep["n_fast_reject"] == base["n_fast_reject"]
            assert ep["n_fast_accept"] == base["n_fast_accept"]
            assert ep["escalations"] == base["escalations"]
            assert ep["policy_changes"] == base["policy_changes"]
            assert ep["gate_tokens_proxy"] == base["gate_tokens_proxy"]
            assert ep["repro_overhead_tokens_proxy"] == base["repro_overhead_tokens_proxy"]


def test_arms_without_a_model_call_have_one_ledger(larger_runs) -> None:
    for tool in TOOLS:
        record, _trace = larger_runs[tool]
        for arm in ("A", "V1"):
            ep = record["arms"][arm]
            assert ep["total_tokens"] == ep["total_tokens_proxy"]
            assert ep["gate_tokens"] == ep["gate_tokens_proxy"]
            assert ep["model_derives"] == 0
            assert ep["derive_status"] == {"params": 0, "empty": 0, "error": 0}


# ---------------------------------------------------------------------------
# The recorded model of one run (§4.4, §8.3)
# ---------------------------------------------------------------------------


def test_at_most_forty_calls_one_per_distinct_packet(equal_runs) -> None:
    for tool in TOOLS:
        record, trace = equal_runs[tool]
        calls = record["calls"]
        assert 0 < calls["n_calls"] <= 40
        shas = [row["request_sha256"] for row in trace]
        assert len(set(shas)) == len(shas) == calls["n_calls"]
        packet_ids = [row["packet_id"] for row in trace]
        assert len(set(packet_ids)) == len(packet_ids)
        assert calls["usage_total"] == calls["prompt_tokens"] + calls["completion_tokens"]
        assert calls["match"] == sum(1 for row in trace if row["match"])
        assert sum(row["n"] for row in calls["by_packet_class"].values()) == calls["n_calls"]
        for row in calls["by_packet_class"].values():
            assert row["params"] + row["empty"] + row["error"] == row["n"]
        assert calls["derive_status"]["params"] == calls["match"]


def test_every_call_serves_c_and_the_arms_pay_again(equal_runs) -> None:
    for tool in TOOLS:
        record, trace = equal_runs[tool]
        for row in trace:
            assert "C" in row["used_by"]  # C runs first and reads every candidate
            assert row["first_arm"] in sim.ARMS
            assert row["tool"] == tool
            assert row["seed"] == SEED
            assert row["run"] == RUN
            assert row["packet_class"] in ("E", "Mm", "X", "S", "M0")
            assert row["packet_family"] in ("effective", "mediocre", "harmful")
        assert record["arms"]["C"]["model_derives"] == 40


def test_a_and_v1_make_no_model_call(equal_runs) -> None:
    for tool in TOOLS:
        record, trace = equal_runs[tool]
        used_by = {arm for row in trace for arm in row["used_by"]}
        assert used_by <= set(MODEL_ARMS)


def test_v2_repeats_d2s_fast_path_counts(equal_runs) -> None:
    for tool in TOOLS:
        record, _trace = equal_runs[tool]
        d2 = record["arms"]["D2"]
        v2 = record["arms"]["V2"]
        assert v2["n_fast_reject"] == d2["n_fast_reject"]
        assert v2["n_fast_accept"] == d2["n_fast_accept"]
        assert v2["fast_path_rate"] == d2["fast_path_rate"]


def test_v2_positions_are_tool_dependent_and_distinct() -> None:
    rej, acc = sim.v2_positions(TOOL_TIMEOUT, SEED, RUN, 5, 3)
    assert len(rej) == 5 and len(acc) == 3
    assert len(set(rej) | set(acc)) == 8
    assert all(0 <= p < 40 for p in rej + acc)
    other = sim.v2_positions(TOOL_RATE_LIMIT, SEED, RUN, 5, 3)
    assert other != (rej, acc)


# ---------------------------------------------------------------------------
# Empty and error replies (§6, §7)
# ---------------------------------------------------------------------------


def test_empty_replies_keep_c_naive_and_escalate_d2(empty_runs) -> None:
    for tool in TOOLS:
        record, trace = empty_runs[tool]
        c = record["arms"]["C"]
        a = record["arms"]["A"]
        assert c["policy_changes"] == 0
        assert c["gate_tokens"] == c["gate_tokens_proxy"]  # only proxy absorbs
        assert c["plateau_SR"] == a["plateau_SR"]
        assert c["final_policy"] == a["final_policy"]
        d2 = record["arms"]["D2"]
        assert d2["derive_status"]["empty"] > 0
        assert d2["escalations"] == d2["n_fast_accept"]
        assert d2["policy_changes"] == 0
        assert record["calls"]["derive_status"]["empty"] == record["calls"]["n_calls"]
        assert all(row["derive_status"] == "empty" for row in trace)


def test_one_error_reply_is_recorded_and_rejected_before_isolation() -> None:
    tool = TOOL_TIMEOUT
    stream = build_stream(tool, SEED, RUN)
    packet = stream.packets[0]
    transport = OneErrorTransport(packet["id"])
    model = lm.RecordedModel(client_of(transport))
    model.arm = "C"
    state = sim.run_arm(
        "C", SEED, RUN, stream, sim.EvalCache(stream.run_seed, tool), tool, model,
        n_tasks=N_TASKS,
    )
    bad = [row for row in model.records if row["packet_id"] == packet["id"]]
    assert len(bad) == 1
    assert bad[0]["derive_status"] == "error"
    assert bad[0]["status"] == 400
    assert bad[0]["usage_total"] == 0
    rejected = [e for e in state.events if e["packet_id"] == packet["id"]]
    assert [e["event"] for e in rejected] == ["gate_rejected"]
    assert rejected[0]["tokens"] == 0  # no isolation window is run
    assert "no recovery parameters found" in rejected[0]["reason"]
    status = sim.endpoints(state)["derive_status"]
    assert status["error"] == 1
    assert status["params"] == len(model.records) - 1


# ---------------------------------------------------------------------------
# Determinism and the stop rule (§7, §13)
# ---------------------------------------------------------------------------


def test_two_simulations_give_identical_records() -> None:
    first, first_trace = run_of(TOOL_TIMEOUT, RuleTransport(extra=7))
    second, second_trace = run_of(TOOL_TIMEOUT, RuleTransport(extra=7))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    # ``latency_ms`` and ``called_at`` are wall-clock readings of the client, so the
    # trace is compared without them: two runs of the same triples are identical.
    strip = without_wall_clock(first_trace)
    strip_second = without_wall_clock(second_trace)
    assert json.dumps(strip, sort_keys=True) == json.dumps(strip_second, sort_keys=True)


def test_run_aborted_propagates() -> None:
    transport = AbortingTransport()
    with pytest.raises(lm.RunAborted):
        sim.simulate_run(TOOL_TIMEOUT, SEED, RUN, client_of(transport), n_tasks=N_TASKS)
    assert transport.bodies  # it did try
    assert len(transport.bodies) == 1 + len(lm.RETRY_WAITS_S)


def test_stop_runner_propagates() -> None:
    class Unauthorized(RuleTransport):
        def answer(self, body: bytes) -> lm.TransportReply:
            return lm.TransportReply(status=401, payload=None, error_text="unauthorized")

    with pytest.raises(lm.StopRunner):
        sim.simulate_run(TOOL_TIMEOUT, SEED, RUN, client_of(Unauthorized()), n_tasks=N_TASKS)


class CappedLedger:
    """A ledger whose hard cap is already reached: no call is made (§13)."""

    def check_before_call(self) -> None:
        raise lm.CostCapReached("cost cap reached")


def test_cost_cap_reached_propagates() -> None:
    transport = RuleTransport()
    client = lm.LLMClient(transport, CappedLedger(), sleep=noop_sleep)
    with pytest.raises(lm.CostCapReached):
        sim.simulate_run(TOOL_TIMEOUT, SEED, RUN, client, n_tasks=N_TASKS)
    assert not transport.bodies  # the cap stops the run before the first call


def test_simulate_run_returns_the_record_of_run_with_trace() -> None:
    record, _trace = run_of(TOOL_TIMEOUT, RuleTransport())
    again = sim.simulate_run(
        TOOL_TIMEOUT, SEED, RUN, client_of(RuleTransport()), n_tasks=N_TASKS
    )
    assert json.dumps(record, sort_keys=True) == json.dumps(again, sort_keys=True)


def test_run_endpoints_matches_the_record(equal_runs) -> None:
    for tool in TOOLS:
        record, _trace = equal_runs[tool]
        arms = sim.run_endpoints(tool, SEED, RUN, client_of(RuleTransport()), n_tasks=N_TASKS)
        assert json.dumps(arms, sort_keys=True) == json.dumps(record["arms"], sort_keys=True)


def test_v2_without_d2_is_refused() -> None:
    with pytest.raises(ValueError):
        sim.run_with_trace(TOOL_TIMEOUT, SEED, RUN, client_of(RuleTransport()), arms=("V2",))


def test_unknown_tool_is_refused() -> None:
    with pytest.raises(ValueError):
        sim.simulate_run("web_search", SEED, RUN, client_of(RuleTransport()))
