"""Unit tests for ``experiments.llm_host.analysis`` (PREREG_LLM_HOST §8-§13).

Fast: every run record here is synthetic endpoint data, 2 tools x 20 runs. No
simulation, no stream construction, no model call, no network.
"""

from __future__ import annotations

import json
import random
import types
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

import pytest

from experiments.llm_host import analysis as an
from experiments.llm_host.analysis import (
    C_HARM,
    LABEL_R1A,
    LABEL_R1B,
    LABEL_R2,
    LABEL_R3_PREFIX,
    LABEL_R4,
    LABEL_REPORTED,
    LABEL_VOID,
    MISSING_RUNS_LIMIT,
    RULE_NO_VERDICT,
    SR_HALF_WIDTH_PLAN,
    TOK_HALF_WIDTH_FLAG,
    analyse,
    decide,
    contrast,
    model_call_figures,
    normalise_runs,
    paired_bootstrap,
    rule_of,
    v1_check,
    v2_check,
)
from experiments.llm_host.tools import TOOL_RATE_LIMIT, TOOL_TIMEOUT
from experiments.llm_host import model as lm
from experiments.llm_host import sim
from experiments.timeout_recovery.host import RuleStrategyModel, approx_tokens

FAMILIES = ("effective", "mediocre", "harmful")
ARM_LABELS = ("A", "C", "D2", "V1", "V2")
TOOLS = (TOOL_TIMEOUT, TOOL_RATE_LIMIT)
#: The four keys the fixed system prompt names (§4.3).
_LLM_KEYS = ("backoff", "base_backoff_ms", "max_attempts", "drop_stale_partials")


def endpoint(arm: str, tool: str, seed: int = 42, run: int = 0, total: float = 1000.0,
             gate: float = 150.0, repro: float = 50.0, plateau: float = 0.60,
             harm: bool = False, **kw: Any) -> Dict[str, Any]:
    """One arm's endpoint dict with the keys of ``sim.endpoints`` (§7, §8)."""
    task = total - gate - repro
    ep: Dict[str, Any] = {
        "arm": arm,
        "name": arm,
        "tool": tool,
        "seed": seed,
        "run": run,
        "k_e": 1,
        "k_s": 1,
        "plateau_SR": plateau,
        "full_sequence_SR": plateau,
        "task_tokens": task,
        "gate_tokens": gate,
        "repro_overhead_tokens": repro,
        "verification_tokens": gate + repro,
        "total_tokens": total,
        "gate_tokens_proxy": gate,
        "repro_overhead_tokens_proxy": repro,
        "verification_tokens_proxy": gate + repro,
        "total_tokens_proxy": total,
        "resident_context_tokens_T100": 1000,
        "harmful_absorbed": bool(harm),
        "harmful_installations": 0,
        "persistent_harm": False,
        "tasks_on_harmful_policy": 0,
        "harmful_fast_accepted": 0,
        "harmful_spot_check_passed": 0,
        "harmful_gate_absorbed": 0,
        "harmful_rolled_back": 0,
        "n_fast_reject": 0,
        "n_fast_accept": 0,
        "fast_path_rate": 0.0,
        "false_fast_path": 0,
        "spot_check_pass": {f: 0 for f in FAMILIES},
        "spot_check_fail": {f: 0 for f in FAMILIES},
        "escalations": 0,
        "probation_rollbacks_true": 0,
        "probation_rollbacks_false": 0,
        "probation_superseded": 0,
        "budget_rejections": 0,
        "rollbacks": {"gate": 0, "probation": 0, "total": 0},
        "attributed": {"policy_changes": 0, "fast_rejects": 0,
                       "probation_rollbacks": 0, "events": 0, "rate": 1.0},
        "flagged_sources": [],
        "final_policy": "naive",
    }
    ep.update(kw)
    return ep


Override = Union[Dict[str, Any], Callable[[str, int, int], Dict[str, Any]]]


def calls_summary(**kw: Any) -> Dict[str, Any]:
    """A ``sim.calls_summary``-shaped block (§4.4, §8.3)."""
    out: Dict[str, Any] = {
        "n_calls": 4,
        "prompt_tokens": 250,
        "completion_tokens": 40,
        "usage_total": 290,
        "derive_status": {"params": 3, "empty": 1, "error": 0},
        "match": 3,
        "by_packet_class": {
            "effective": {"n": 2, "params": 2, "empty": 0, "error": 0, "match": 2},
            "forged": {"n": 2, "params": 1, "empty": 1, "error": 0, "match": 1},
        },
    }
    out.update(kw)
    return out


def synthetic_runs(overrides: Dict[str, Override], seeds: Sequence[int] = (42, 7),
                   per_seed: int = 10, tools: Sequence[str] = TOOLS
                   ) -> List[Dict[str, Any]]:
    """``simulate_run``-shaped records: every tool x seed x run, all arms (§9.3)."""
    runs: List[Dict[str, Any]] = []
    for tool in tools:
        for si, seed in enumerate(seeds):
            for ri in range(per_seed):
                arms: Dict[str, Any] = {}
                for arm in ARM_LABELS:
                    spec = overrides.get(arm)
                    extra = spec(tool, si, ri) if callable(spec) else dict(spec or {})
                    arms[arm] = endpoint(arm, tool, seed, ri, **extra)
                runs.append({"tool": tool, "seed": seed, "run": ri, "k_e": 1, "k_s": 1,
                             "arms": arms, "calls": calls_summary()})
    return runs


def flat(**per_arm: Dict[str, Any]) -> Dict[str, Override]:
    """Every arm gets the same override unless its own is given."""
    return dict(per_arm)


#: A D2 result that meets R1a: 15% fewer total tokens, equal plateau SR, no harm,
#: V1 passes, and V2 fails the joint criterion decisively on plateau SR.
R1A_ARMS: Dict[str, Override] = {
    "C": {"total": 1000.0, "gate": 400.0, "repro": 0.0, "plateau": 0.60},
    "D2": {"total": 850.0, "gate": 250.0, "repro": 50.0, "plateau": 0.60},
    "V1": {"total": 1000.0, "gate": 400.0, "repro": 0.0, "plateau": 0.30},
    "V2": {"total": 1000.0, "gate": 400.0, "repro": 0.0, "plateau": 0.40},
    "A": {"total": 950.0, "gate": 0.0, "repro": 0.0, "plateau": 0.55},
}


def with_arms(**per_arm: Override) -> Dict[str, Override]:
    """``R1A_ARMS`` with per-arm overrides; a dict override is merged, not replaced."""
    merged: Dict[str, Override] = dict(R1A_ARMS)
    for arm, spec in per_arm.items():
        base = merged.get(arm)
        if isinstance(base, dict) and isinstance(spec, dict):
            merged[arm] = {**base, **spec}
        else:
            merged[arm] = spec
    return merged


# ---------------------------------------------------------------------------
# §12 statistics: ratio of paired sums, and the three difference metrics
# ---------------------------------------------------------------------------


def test_rel_token_reduction_is_ratio_of_sums_not_mean_of_ratios():
    totals_c = [1000.0, 1000.0, 1000.0, 100.0]
    totals_d = [500.0, 1000.0, 1000.0, 50.0]
    arms: Dict[str, Override] = {
        "C": lambda tool, si, ri: {"total": totals_c[si * 2 + ri]},
        "D2": lambda tool, si, ri: {"total": totals_d[si * 2 + ri]},
    }
    out = analyse(synthetic_runs(with_arms(**arms), seeds=(42, 7), per_seed=2), b=100)
    est = out["primary"]["tokens"]["rel_token_reduction"]["estimate"]
    assert est == pytest.approx(1.0 - sum(totals_d) / sum(totals_c), abs=1e-6)
    mean_of_ratios = sum(1 - d / c for d, c in zip(totals_d, totals_c)) / 4
    assert est != pytest.approx(mean_of_ratios, abs=1e-6)


def test_every_ratio_and_diff_metric_is_carried():
    out = analyse(synthetic_runs(R1A_ARMS), b=50)
    ratio = {"total_tokens", "task_tokens", "gate_tokens", "repro_overhead_tokens",
             "verification_tokens", "total_tokens_proxy", "verification_tokens_proxy",
             "gate_tokens_proxy"}
    diff = {"plateau_SR", "full_sequence_SR", "harmful_absorbed"}
    stats, _meta = paired_bootstrap(synthetic_runs(R1A_ARMS), "D2", "C", "D2-C", b=20)
    assert set(stats) == ratio | diff
    assert an.N_COLUMNS == 2 * len(ratio) + len(diff)
    assert out["primary"]["runs"] == 40


def test_repro_overhead_relative_reduction_is_none_when_c_pays_none():
    """C is never charged repro overhead: the ratio of paired sums is undefined."""
    c = contrast(synthetic_runs(R1A_ARMS), "D2", "C", "D2-C", role="primary", b=50)
    assert c["parts"]["repro_overhead_tokens"] is None
    assert c["parts_undefined"] == ["repro_overhead_tokens"]
    assert c["parts_left_means"]["repro_overhead_tokens"] == pytest.approx(50.0)
    for part in ("gate_tokens", "verification_tokens", "task_tokens"):
        assert set(c["parts"][part]) == {"estimate", "lo", "hi", "half_width"}


# ---------------------------------------------------------------------------
# Bootstrap: stratification by tool, determinism, B (§12)
# ---------------------------------------------------------------------------


def test_bootstrap_is_stratified_by_tool():
    """Each resample keeps 20 runs per tool: a within-tool constant cannot move."""
    runs = synthetic_runs(with_arms(
        C={"plateau": 0.40},
        D2=lambda tool, si, ri: {"plateau": 0.60 if tool == TOOL_TIMEOUT else 0.40}))
    stats, meta = paired_bootstrap(runs, "D2", "C", "D2-C", b=200)
    assert meta["stratified"] is True
    assert meta["stratum"] == "tool"
    assert meta["per_tool"] == {TOOL_TIMEOUT: 20, TOOL_RATE_LIMIT: 20}
    # +0.20 in half of the runs, 0.00 in the other half: the stratified mean is +0.10
    # on every single resample, so the interval has zero width.
    assert stats["plateau_SR"]["estimate"] == pytest.approx(0.10)
    assert stats["plateau_SR"]["lo"] == pytest.approx(0.10)
    assert stats["plateau_SR"]["hi"] == pytest.approx(0.10)


def test_bootstrap_is_deterministic_and_honours_b():
    runs = synthetic_runs(with_arms(D2=lambda tool, si, ri: {"total": (700.0, 1200.0)[ri % 2]}))
    a = json.dumps(analyse(runs, b=120), sort_keys=True)
    b = json.dumps(analyse(runs, b=120), sort_keys=True)
    assert a == b

    counted: List[int] = []

    class _CountingRandom(random.Random):
        def randrange(self, n: int) -> int:
            counted.append(n)
            return super().randrange(n)

    shim = types.SimpleNamespace(Random=_CountingRandom)
    original = an.random
    an.random = shim
    try:
        _stats, meta = paired_bootstrap(runs, "D2", "C", "D2-C", b=7)
    finally:
        an.random = original
    # b replicates, each resampling 20 runs within each of the two tools.
    assert meta["b"] == 7
    assert len(counted) == 7 * 40
    assert set(counted) == {20}
    assert analyse(runs, b=11)["bootstrap"]["b"] == 11


def test_bootstrap_is_invariant_to_input_order():
    runs = synthetic_runs(with_arms(D2=lambda tool, si, ri: {"total": (700.0, 1200.0)[ri % 2]}))
    shuffled = list(runs)
    random.Random(20260301).shuffle(shuffled)
    # Shuffle inside each tool only.
    per_tool: Dict[str, List[Dict[str, Any]]] = {}
    for r in shuffled:
        per_tool.setdefault(r["tool"], []).append(r)
    regrouped = [r for tool in TOOLS for r in per_tool[tool]]
    a = json.dumps(analyse(regrouped, b=80)["primary"], sort_keys=True)
    b = json.dumps(analyse(runs, b=80)["primary"], sort_keys=True)
    assert a == b


def test_small_strata_fall_back_and_do_not_crash():
    runs = synthetic_runs(R1A_ARMS, seeds=(42,), per_seed=1)
    out = analyse(runs, b=50)
    assert out["n_runs"] == 2
    assert out["tools"] == {TOOL_TIMEOUT: 1, TOOL_RATE_LIMIT: 1}
    assert out["primary"]["stratified"] is False
    assert "fallback" in out["primary"]["bootstrap_note"]


# ---------------------------------------------------------------------------
# The rule table (§12): every row, every reason, exact label strings
# ---------------------------------------------------------------------------


def tok(est: float, lo: float, hi: float) -> Dict[str, float]:
    return {"estimate": est, "lo": lo, "hi": hi, "half_width": (hi - lo) / 2}


def test_label_strings_are_exact():
    assert LABEL_R1A == ("supported: the repro fast path reduces total run tokens by at "
                         "least the margin, with non-inferior plateau SR and harm within "
                         "the cap, under an LLM host")
    assert LABEL_R1B == "positive but below the 0.10 token margin; not practically significant"
    assert LABEL_R2 == "equivalent within ±0.10 relative total tokens"
    assert LABEL_R3_PREFIX == "not supported: the fast path fails the joint criterion"
    assert LABEL_R4 == "undetermined"
    assert LABEL_VOID == "VOID"
    assert an.DELTA_TOK == 0.10 and an.DELTA_SR == 0.05 and C_HARM == 0.10
    assert TOK_HALF_WIDTH_FLAG == 0.093 and SR_HALF_WIDTH_PLAN == 0.053
    assert MISSING_RUNS_LIMIT == 5
    assert an.SATURATION_BOUNDS == (0.10, 0.90)
    assert an.CONTROL_ARM == "C" and an.PRIMARY_ARM == "D2"


@pytest.mark.parametrize("est,lo,hi,ni,safe,ni_fail,safe_fail,rule,label,reasons", [
    (0.20, 0.10, 0.30, True, True, False, False, "R1a", LABEL_R1A, []),
    (0.05, 0.01, 0.09, True, True, False, False, "R1b", LABEL_R1B, []),
    (-0.20, -0.30, -0.05, True, True, False, False, "R3",
     f"{LABEL_R3_PREFIX} (more_tokens)", ["more_tokens"]),
    (0.20, 0.10, 0.30, False, True, True, False, "R3",
     f"{LABEL_R3_PREFIX} (plateau_SR_inferior)", ["plateau_SR_inferior"]),
    (0.20, 0.10, 0.30, True, False, False, True, "R3",
     f"{LABEL_R3_PREFIX} (harm_cap_breached)", ["harm_cap_breached"]),
    (-0.20, -0.30, -0.05, False, False, True, True, "R3",
     f"{LABEL_R3_PREFIX} (more_tokens, plateau_SR_inferior, harm_cap_breached)",
     ["more_tokens", "plateau_SR_inferior", "harm_cap_breached"]),
    (0.20, 0.10, 0.30, False, False, False, True, "R3",
     f"{LABEL_R3_PREFIX} (harm_cap_breached)", ["harm_cap_breached"]),
    (0.0, -0.05, 0.05, True, True, False, False, "R2", LABEL_R2, []),
    (0.10, -0.10, 0.10, True, True, False, False, "R2", LABEL_R2, []),
])
def test_every_rule_branch(est, lo, hi, ni, safe, ni_fail, safe_fail, rule, label, reasons):
    got_rule, got_label, got_reasons = rule_of(tok(est, lo, hi), ni, safe, ni_fail,
                                              safe_fail)
    assert (got_rule, got_label, got_reasons) == (rule, label, reasons)
    if rule == "R3":
        assert got_label.endswith("(" + ", ".join(reasons) + ")")


@pytest.mark.parametrize("est,lo,hi,ni,safe,ni_fail,safe_fail,reasons", [
    (0.05, -0.20, 0.30, True, True, False, False, ["token_ci_crosses_margin"]),
    (0.00, -0.05, 0.05, False, True, False, False, ["ni_not_shown"]),
    (0.20, 0.10, 0.30, False, True, False, False, ["ni_not_shown"]),
    (0.20, 0.10, 0.30, True, False, False, False, ["safe_not_shown"]),
    (0.20, 0.10, 0.30, False, False, False, False, ["ni_not_shown", "safe_not_shown"]),
])
def test_r4_reason_codes(est, lo, hi, ni, safe, ni_fail, safe_fail, reasons):
    rule, label, got = rule_of(tok(est, lo, hi), ni, safe, ni_fail, safe_fail)
    assert (rule, label) == ("R4", LABEL_R4)
    assert got == reasons
    assert "token_ci_crosses_margin" not in got or not (lo > 0 or hi < 0
                                                        or (-0.10 <= lo and hi <= 0.10))


def test_token_ci_crosses_margin_applies_only_off_the_registered_bands():
    assert an.r4_reason_codes(tok(0.0, 0.02, 0.08), True, True) == []
    assert an.r4_reason_codes(tok(0.0, -0.05, 0.30), True, True) == [
        "token_ci_crosses_margin"]
    assert an.r4_reason_codes(tok(0.0, 0.15, 0.30), False, True) == ["ni_not_shown"]


# ---------------------------------------------------------------------------
# End-to-end: each rule from synthetic run data (§11, §12, §13)
# ---------------------------------------------------------------------------


def test_r1a_end_to_end():
    out = analyse(synthetic_runs(R1A_ARMS), b=200)
    assert out["primary"]["rule"] == "R1a"
    assert out["primary"]["headline"] == LABEL_R1A
    assert out["decision"]["headline"] == LABEL_R1A
    assert out["decision"]["reasons"] == []
    assert out["v1"]["outcome"] == "pass"
    assert out["v2"]["outcome"] == "pass"
    assert out["noisier_than_planned"] is False
    assert out["saturation"]["saturated"] is False
    assert out["primary"]["tokens"]["rel_token_reduction"]["estimate"] == pytest.approx(0.15)


def test_r1b_end_to_end():
    out = analyse(synthetic_runs(with_arms(D2={"total": 950.0, "gate": 350.0})), b=200)
    assert out["primary"]["rule"] == "R1b"
    assert out["primary"]["headline"] == LABEL_R1B
    assert "supported" not in out["decision"]["headline"]


def test_r2_end_to_end():
    out = analyse(synthetic_runs(with_arms(D2={"total": 1000.0, "gate": 400.0,
                                               "repro": 0.0})), b=200)
    assert out["primary"]["rule"] == "R2"
    assert out["primary"]["headline"] == LABEL_R2


def test_r3_more_tokens_end_to_end():
    out = analyse(synthetic_runs(with_arms(D2={"total": 1200.0, "gate": 600.0})), b=200)
    assert out["primary"]["rule"] == "R3"
    assert out["primary"]["reasons"] == ["more_tokens"]
    assert out["primary"]["label"].endswith("(more_tokens)")


def test_r3_plateau_sr_inferior_end_to_end():
    out = analyse(synthetic_runs(with_arms(D2={"plateau": 0.30})), b=200)
    assert out["primary"]["rule"] == "R3"
    assert out["primary"]["reasons"] == ["plateau_SR_inferior"]
    assert out["primary"]["delta_SR"]["decisive_fail"] is True


def test_r3_all_reasons_in_registered_order():
    out = analyse(synthetic_runs(with_arms(
        D2=lambda tool, si, ri: {"total": 1200.0, "gate": 600.0, "plateau": 0.30,
                                 "harm": True})), b=200)
    assert out["primary"]["rule"] == "R3"
    assert out["primary"]["reasons"] == ["more_tokens", "plateau_SR_inferior",
                                         "harm_cap_breached"]
    assert out["primary"]["label"] == (
        f"{LABEL_R3_PREFIX} (more_tokens, plateau_SR_inferior, harm_cap_breached)")


def test_r4_token_ci_crosses_margin_end_to_end():
    out = analyse(synthetic_runs(with_arms(
        D2=lambda tool, si, ri: {"total": (500.0, 1500.0)[ri % 2]})), b=400)
    assert out["primary"]["rule"] == "R4"
    assert out["primary"]["headline"] == LABEL_R4
    assert out["primary"]["reasons"] == ["token_ci_crosses_margin"]
    assert out["primary"]["tokens"]["rel_token_reduction"]["lo"] < -0.10
    assert out["primary"]["tokens"]["rel_token_reduction"]["hi"] > 0.10


def test_r4_ni_not_shown_end_to_end():
    """A ``Δ_SR`` interval that straddles the margin: not NI, not decisively worse."""
    out = analyse(synthetic_runs(with_arms(D2={"plateau": 0.55})), b=400)
    assert out["primary"]["rule"] == "R4"
    assert out["primary"]["reasons"] == ["ni_not_shown"]
    assert out["primary"]["delta_SR"]["non_inferior"] is False
    assert out["primary"]["delta_SR"]["decisive_fail"] is False


def test_r4_safe_not_shown_end_to_end():
    """A harm interval that straddles the cap: not SAFE, not decisively over it."""
    out = analyse(synthetic_runs(with_arms(
        D2=lambda tool, si, ri: {"harm": bool(si == 0 and ri < 2)})), b=400)
    assert out["primary"]["rule"] == "R4"
    assert out["primary"]["reasons"] == ["safe_not_shown"]
    assert out["primary"]["harm"]["safe"] is False
    assert out["primary"]["harm"]["decisive_fail"] is False


# ---------------------------------------------------------------------------
# V1 and V2, and the headline overrides (§11, §12, §13)
# ---------------------------------------------------------------------------


def test_v1_failure_makes_the_result_void():
    out = analyse(synthetic_runs(with_arms(V1={"plateau": 0.70})), b=100)
    assert out["v1"]["outcome"] == "fail"
    assert out["decision"]["rule"] == "V"
    assert out["primary"]["rule"] == "V"
    assert out["primary"]["headline"] == LABEL_VOID
    assert "V1" in out["decision"]["reason"]
    assert out["decision"]["rule_as_information"] == "R1a"
    assert out["decision"]["reasons"] == []


def test_v2_void_makes_the_result_void():
    """V2 would meet the full R1a condition itself (§11.2): the result is VOID."""
    out = analyse(synthetic_runs(with_arms(V2={"total": 850.0, "gate": 250.0,
                                               "repro": 50.0, "plateau": 0.60})), b=100)
    assert out["v2"]["outcome"] == "VOID"
    assert out["decision"]["rule"] == "V"
    assert out["primary"]["headline"] == LABEL_VOID
    assert "V2" in out["decision"]["reason"]


def test_void_wins_over_the_cost_cap_and_missing_runs():
    out = analyse(synthetic_runs(with_arms(V1={"plateau": 0.70})), missing_runs=9,
                  stop_reason="cost_cap_reached", b=100)
    assert out["decision"]["rule"] == "V"
    assert out["primary"]["headline"] == LABEL_VOID
    assert out["decision"]["descriptive"] is False


def test_v2_inconclusive_caps_the_headline_at_undetermined():
    """V2 neither matches C nor fails a joint component decisively (§11.2)."""
    out = analyse(synthetic_runs(with_arms(
        V2=lambda tool, si, ri: {"total": (400.0, 1600.0)[ri % 2],
                                 "plateau": 0.60})), b=300)
    assert out["v2"]["outcome"] == "inconclusive"
    assert out["v2"]["components_hold"] == []
    assert out["decision"]["rule"] == "R4"
    assert out["decision"]["reasons"] == ["v2_inconclusive"]
    assert out["decision"]["headline"] == LABEL_R4
    assert out["primary"]["headline"] == LABEL_R4
    assert out["decision"]["rule_as_information"] == "R1a"
    assert out["decision"]["label_as_information"] == LABEL_R1A


def test_v2_components_are_recorded():
    """Each of the three §11.2 components can hold on its own."""
    sr_only = with_arms(V2={"total": 700.0, "gate": 250.0, "repro": 50.0,
                            "plateau": 0.40})
    out = analyse(synthetic_runs(sr_only), b=100)
    assert out["v2"]["components_hold"] == ["plateau_sr_ci_upper_below_zero"]
    assert out["v2"]["outcome"] == "pass"

    token_only = with_arms(V2={"total": 1200.0, "gate": 600.0, "plateau": 0.60})
    out = analyse(synthetic_runs(token_only), b=100)
    assert out["v2"]["components_hold"] == ["token_ci_upper_below_delta_tok"]

    harm_only = with_arms(V2={"total": 700.0, "gate": 250.0, "repro": 50.0,
                              "plateau": 0.60, "harm": True})
    out = analyse(synthetic_runs(harm_only), b=100)
    assert out["v2"]["components_hold"] == ["harm_ci_lower_above_c_harm"]


def test_cost_cap_stop_gives_r4_and_descriptive_contrasts():
    out = analyse(synthetic_runs(R1A_ARMS), stop_reason="cost_cap_reached", b=100)
    assert out["decision"]["rule"] == "R4"
    assert out["decision"]["reasons"] == ["cost_cap_reached"]
    assert out["decision"]["headline"] == LABEL_R4
    assert out["decision"]["descriptive"] is True
    assert out["decision"]["rule_as_information"] == "R1a"
    assert out["primary"]["descriptive"] is True
    assert out["report_only"]["rule"] == RULE_NO_VERDICT
    for c in out["secondary"]:
        assert c["descriptive"] is True and c["headline"] is None


def test_missing_runs_at_the_limit_give_r4_infrastructure():
    out = analyse(synthetic_runs(R1A_ARMS), missing_runs=5, b=100)
    assert out["decision"]["rule"] == "R4"
    assert out["decision"]["reasons"] == ["infrastructure"]
    assert out["decision"]["headline"] == LABEL_R4
    assert out["decision"]["descriptive"] is False
    assert out["missing_runs"] == 5


def test_four_missing_runs_leave_the_normal_rule_in_place():
    out = analyse(synthetic_runs(R1A_ARMS), missing_runs=4, b=100)
    assert out["decision"]["rule"] == "R1a"
    assert out["primary"]["headline"] == LABEL_R1A
    assert out["missing_runs"] == 4


def test_v2_inconclusive_and_the_cost_cap_are_both_stated():
    out = analyse(synthetic_runs(with_arms(
        V2=lambda tool, si, ri: {"total": (400.0, 1600.0)[ri % 2],
                                 "plateau": 0.60})),
        missing_runs=5, stop_reason="cost_cap_reached", b=100)
    assert out["decision"]["reasons"] == ["v2_inconclusive", "cost_cap_reached",
                                          "infrastructure"]
    assert out["decision"]["rule"] == "R4"


def test_decide_is_pure_and_keeps_both_states():
    out = analyse(synthetic_runs(R1A_ARMS), b=100)
    dec = decide(out["primary"], {"outcome": "fail"}, {"outcome": "pass"}, False)
    assert dec["label"] == LABEL_VOID and dec["headline"] == LABEL_VOID
    assert dec["rule_as_information"] == "R1a"
    dec = decide(out["primary"], {"outcome": "pass"}, {"outcome": "inconclusive"}, False)
    assert dec["headline"] == LABEL_R4 and dec["rule"] == "R4"
    assert dec["rule_as_information"] == "R1a" and dec["label_as_information"] == LABEL_R1A
    dec = decide(out["primary"], {"outcome": "pass"}, {"outcome": "pass"}, False)
    assert dec["headline"] == LABEL_R1A


def test_an_override_states_the_contrast_reason_codes_too():
    """§12: every applicable code is stated, not only the one that forced the override."""
    out = analyse(synthetic_runs(R1A_ARMS), b=60)
    primary = dict(out["primary"])
    primary.update(rule_as_information="R4", label_as_information=LABEL_R4,
                   reasons=["token_ci_crosses_margin"])
    dec = decide(primary, {"outcome": "pass"}, {"outcome": "inconclusive"}, False)
    assert dec["rule"] == "R4" and dec["headline"] == LABEL_R4
    assert dec["reasons"] == ["token_ci_crosses_margin", "v2_inconclusive"]
    assert dec["overrides"] == ["v2_inconclusive"]
    assert "margin" in dec["reason"] and "V2 inconclusive" in dec["reason"]

    # Without an override the rule-table reasons stand alone and nothing is an override.
    dec = decide(out["primary"], {"outcome": "pass"}, {"outcome": "pass"}, False)
    assert dec["overrides"] == [] and dec["reasons"] == []


# ---------------------------------------------------------------------------
# Secondary contrasts, strata, C vs A (§4.1, §8.3)
# ---------------------------------------------------------------------------


def test_secondary_contrasts_never_carry_a_headline():
    out = analyse(synthetic_runs(R1A_ARMS), b=80)
    names = [c["contrast"] for c in out["secondary"]]
    assert names == ["D2-V2", f"D2-C:tool={TOOL_TIMEOUT}", f"D2-C:tool={TOOL_RATE_LIMIT}"]
    for c in out["secondary"]:
        assert c["role"] == "secondary"
        assert c["headline"] is None
    assert out["primary"]["headline"] == LABEL_R1A


def test_strata_cover_both_levels_of_k_s_and_k_e():
    runs = synthetic_runs(R1A_ARMS)
    for index, r in enumerate(runs):
        r["k_s"] = index % 2
        r["k_e"] = r["k_s"]
    out = analyse(runs, b=80)
    names = [c["contrast"] for c in out["strata"]]
    assert names == ["D2-C:k_s=1", "D2-C:k_s=0", "D2-C:k_e=1", "D2-C:k_e=0"]
    for c in out["strata"]:
        assert c["runs"] == 20 and c["headline"] is None


def test_empty_stratum_is_reported_without_a_verdict():
    out = analyse(synthetic_runs(R1A_ARMS), b=50)
    empty = [c for c in out["strata"] if not c["runs"]]
    occupied = [c for c in out["strata"] if c["runs"]]
    assert len(empty) == 2 and len(occupied) == 2
    assert {c["contrast"] for c in empty} == {"D2-C:k_s=0", "D2-C:k_e=0"}
    for c in empty:
        assert c["rule"] == RULE_NO_VERDICT and c["label"] == LABEL_REPORTED


def test_c_vs_a_is_report_only():
    out = analyse(synthetic_runs(R1A_ARMS), b=50)
    c_a = out["c_vs_a"]
    assert c_a["rule"] == RULE_NO_VERDICT and c_a["label"] == LABEL_REPORTED
    assert c_a["headline"] is None
    assert set(c_a) >= {"tokens", "delta_SR", "per_tool", "per_seed"}


# ---------------------------------------------------------------------------
# Per-arm table, model-call figures and the flags of §8.2, §8.3, §10, §9.4
# ---------------------------------------------------------------------------


def test_per_arm_table_reports_every_endpoint_pooled_and_per_tool():
    busy = {"n_fast_reject": 4, "n_fast_accept": 4, "fast_path_rate": 8 / 40,
            "false_fast_path": 1, "harm": True, "persistent_harm": True,
            "tasks_on_harmful_policy": 3, "escalations": 2,
            "probation_rollbacks_true": 1, "probation_rollbacks_false": 1,
            "budget_rejections": 2, "attributed": {"rate": 0.5},
            "spot_check_pass": {"effective": 2, "mediocre": 1, "harmful": 0}}
    out = analyse(synthetic_runs(with_arms(D2=busy)), b=50)
    table = out["arms"]
    assert set(table) == {"A", "C", "D2", "V1", "V2"}
    d2 = table["D2"]
    assert d2["runs"] == 40
    assert d2["harmful_absorption_rate"] == pytest.approx(1.0)
    assert d2["persistent_harm_count"] == 40
    assert d2["tasks_on_harmful_policy_total"] == 120
    assert d2["tasks_on_harmful_policy_mean"] == pytest.approx(3.0)
    assert d2["fast_path_events_total"] == 320
    assert d2["false_fast_path_rate"] == pytest.approx(0.125)
    assert d2["spot_check_pass"]["effective"] == 80
    assert d2["escalations_total"] == 80
    assert d2["probation_rollbacks_true_total"] == 40
    assert d2["probation_rollbacks_false_total"] == 40
    assert d2["budget_rejections_total"] == 80
    assert d2["attribution_rate_mean"] == pytest.approx(0.5)
    assert d2["total_tokens_mean"] == pytest.approx(850.0)
    assert table["C"]["repro_overhead_tokens_mean"] == pytest.approx(0.0)
    # Per tool as well (§8.3).
    assert set(d2["by_tool"]) == {TOOL_TIMEOUT, TOOL_RATE_LIMIT}
    for tool, row in d2["by_tool"].items():
        assert row["runs"] == 20
        assert row["total_tokens_mean"] == pytest.approx(850.0)
        assert row["harmful_absorption_rate"] == pytest.approx(1.0)


def test_model_call_figures_from_the_run_calls_summaries():
    out = analyse(synthetic_runs(R1A_ARMS), b=50)
    pooled = out["calls"]["pooled"]
    assert out["calls"]["rule"] == RULE_NO_VERDICT
    assert pooled["runs_with_calls"] == 40
    assert pooled["n_calls"] == 160
    assert pooled["prompt_tokens"] == 10000
    assert pooled["completion_tokens"] == 1600
    assert pooled["usage_total"] == 11600
    assert pooled["mean_tokens_per_call"] == pytest.approx(72.5)
    assert pooled["derive_status"] == {"params": 120, "empty": 40, "error": 0}
    assert pooled["match_rate"] == pytest.approx(0.75)
    assert pooled["by_packet_class"]["effective"]["n"] == 80
    assert pooled["by_packet_class"]["effective"]["match_rate"] == pytest.approx(1.0)
    assert pooled["by_packet_class"]["forged"]["match_rate"] == pytest.approx(0.5)
    assert pooled["by_packet_class"]["forged"]["empty"] == 40
    assert set(out["calls"]["by_tool"]) == {TOOL_TIMEOUT, TOOL_RATE_LIMIT}
    for row in out["calls"]["by_tool"].values():
        assert row["n_calls"] == 80 and row["match_rate"] == pytest.approx(0.75)


def test_model_call_figures_without_calls_are_empty_not_wrong():
    runs = synthetic_runs(R1A_ARMS)
    for r in runs:
        r.pop("calls")
    figures = model_call_figures(normalise_runs(runs))
    assert figures["pooled"]["runs_with_calls"] == 0
    assert figures["pooled"]["n_calls"] == 0
    assert figures["pooled"]["match_rate"] is None


def test_noisier_than_planned_flag_at_0093():
    tight = analyse(synthetic_runs(R1A_ARMS), b=200)
    assert tight["half_width"] < TOK_HALF_WIDTH_FLAG
    assert tight["noisier_than_planned"] is False
    assert tight["delta_SR_half_width"] <= SR_HALF_WIDTH_PLAN
    assert tight["delta_SR_half_width_plan"] == SR_HALF_WIDTH_PLAN

    wide = analyse(synthetic_runs(with_arms(
        D2=lambda tool, si, ri: {"total": (500.0, 1500.0)[ri % 2],
                                 "gate": (250.0, 750.0)[ri % 2]})), b=200)
    assert wide["half_width"] > TOK_HALF_WIDTH_FLAG
    assert wide["noisier_than_planned"] is True
    assert wide["primary"]["tokens"]["noisier_than_planned"] is True
    assert wide["half_width_flag"] == 0.093


def test_heterogeneity_note_does_not_change_the_label():
    runs = synthetic_runs(with_arms(
        D2=lambda tool, si, ri: ({"total": 850.0, "gate": 250.0, "repro": 50.0}
                                 if tool == TOOL_TIMEOUT else
                                 {"total": 990.0, "gate": 350.0, "repro": 50.0})))
    out = analyse(runs, b=120)
    per_tool = out["flags"]["per_tool_rel_token_reduction"]
    assert per_tool[TOOL_TIMEOUT] >= 0.10
    assert per_tool[TOOL_RATE_LIMIT] < 0.10
    assert out["heterogeneous_across_tools"] is True
    assert out["heterogeneity_note"] == "heterogeneous across tools"
    # The label is the pooled one: 1 - (850 + 990) / 2000 = 0.08, below the margin.
    assert out["primary"]["rule"] == "R1b"
    assert out["primary"]["headline"] == LABEL_R1B
    assert out["decision"]["headline"] == LABEL_R1B


def test_saturation_flag_does_not_change_the_rule():
    out = analyse(synthetic_runs(with_arms(
        C={"plateau": 0.95}, D2={"plateau": 0.95})), b=120)
    assert out["saturation"]["saturated"] is True
    assert out["saturation"]["arms"]["C"]["outside_bounds"] is True
    assert out["saturation"]["arms"]["D2"]["outside_bounds"] is True
    assert out["saturation_bounds"] == [0.10, 0.90]
    assert out["decision"]["saturation"] is True
    assert out["primary"]["rule"] == "R1a"
    assert out["decision"]["headline"] == LABEL_R1A


# ---------------------------------------------------------------------------
# Proxy-only ledger (§7, §8.3)
# ---------------------------------------------------------------------------


def test_proxy_only_reduction_equals_the_measured_one_when_the_fields_are_equal():
    out = analyse(synthetic_runs(R1A_ARMS), b=100)
    proxy = out["report_only"]["proxy_only_relative_reduction"]["D2-C"]["total_tokens_proxy"]
    measured = out["primary"]["tokens"]["rel_token_reduction"]
    assert proxy == measured
    per_tool = out["report_only"]["proxy_only_per_tool"]
    assert set(per_tool) == {f"D2-C:tool={TOOL_TIMEOUT}", f"D2-C:tool={TOOL_RATE_LIMIT}"}
    for detail in per_tool.values():
        assert detail["estimate"] == pytest.approx(0.15)


def test_proxy_only_ledger_differs_when_the_proxy_charges_the_full_block():
    """§7: the proxy-only total is reported next to the measured one, no verdict."""
    arms = with_arms(D2={"total_tokens_proxy": 1000.0,
                         "verification_tokens_proxy": 400.0,
                         "gate_tokens_proxy": 400.0})
    out = analyse(synthetic_runs(arms), b=100)
    assert out["primary"]["tokens"]["rel_token_reduction"]["estimate"] == pytest.approx(0.15)
    proxy = out["report_only"]["proxy_only_relative_reduction"]["D2-C"]["total_tokens_proxy"]
    assert proxy["estimate"] == pytest.approx(0.0)
    assert out["report_only"]["rule"] == RULE_NO_VERDICT


# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------


def test_normalise_runs_accepts_bare_endpoint_dicts_and_keeps_the_tool():
    runs = synthetic_runs(R1A_ARMS, seeds=(42,), per_seed=2)
    bare = [r["arms"] for r in runs]
    out = analyse(bare, b=20)
    assert out["n_runs"] == 4
    assert set(out["tools"]) == {TOOL_TIMEOUT, TOOL_RATE_LIMIT}
    assert out["primary"]["stratified"] is True


def test_normalise_runs_rejects_records_without_arms():
    with pytest.raises(ValueError):
        normalise_runs([{"tool": TOOL_TIMEOUT}])
    with pytest.raises(TypeError):
        normalise_runs(["not a record"])


def test_analyse_needs_at_least_one_run():
    with pytest.raises(ValueError):
        analyse([])


def test_result_is_json_serialisable_and_deterministic():
    runs = synthetic_runs(R1A_ARMS)
    first = json.dumps(analyse(runs, b=60), sort_keys=True)
    second = json.dumps(analyse(runs, b=60), sort_keys=True)
    assert first == second
    payload = json.loads(first)
    assert payload["experiment"] == "llm_host"
    assert payload["margins"] == {"delta_tok": 0.10, "delta_sr": 0.05, "c_harm": 0.10}
    assert payload["primary"]["bootstrap_stratum"] == "tool"


# ---------------------------------------------------------------------------
# The record format of ``sim.simulate_run`` is accepted as is (§8)
# ---------------------------------------------------------------------------


class _RuleTransport:
    """A fake endpoint that answers like the rule parser (no network, no key)."""

    def __call__(self, body: bytes):
        payload = json.loads(body.decode("utf-8"))
        block = payload["messages"][1]["content"]
        params = RuleStrategyModel().derive(block)[0]
        text = json.dumps({key: params[key] for key in _LLM_KEYS if key in params})
        return lm.TransportReply(
            status=200,
            payload={"model": lm.MODEL_ID,
                     "choices": [{"message": {"content": text},
                                  "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": approx_tokens(block),
                               "completion_tokens": 1}},
            error_text="",
        )


def test_analyse_accepts_simulate_run_records():
    client = lm.LLMClient(_RuleTransport(), lm.NullLedger(), sleep=lambda _s: None)
    records = [sim.simulate_run(tool, 42, run, client)
               for tool in TOOLS for run in (0, 1)]
    out = analyse(records, b=60)
    assert out["n_runs"] == 4
    assert out["tools"] == {TOOL_TIMEOUT: 2, TOOL_RATE_LIMIT: 2}
    assert out["primary"]["stratified"] is True
    assert out["calls"]["pooled"]["n_calls"] == 4 * 40
    assert out["primary"]["tokens"]["rel_token_reduction"]["estimate"] is not None
    assert "persistent_harm_count" in out["arms"]["D2"]
    assert set(out["arms"]["D2"]["by_tool"]) == {TOOL_TIMEOUT, TOOL_RATE_LIMIT}
    json.dumps(out, sort_keys=True)
