"""Unit tests for experiment-10 contrasts, bootstrap, interactions and H5 table."""

from __future__ import annotations

import pytest

from experiments.combination_ablation import analysis as an
from experiments.combination_ablation.sim import ARMS, ARM_ORDER, FACTORIAL_ARMS
from experiments.timeout_recovery.host import stable_int


# ---------------------------------------------------------------------------
# Synthetic records
# ---------------------------------------------------------------------------


def _run(seed, run, left, right, *, left_sr, right_sr, left_tok, right_tok):
    return {
        "seed": seed, "run": run,
        "arms": {
            left: {"plateau_SR": left_sr, "total_tokens": left_tok},
            right: {"plateau_SR": right_sr, "total_tokens": right_tok},
        },
    }


def _good_decision(**overrides):
    kwargs = dict(
        v1="pass", v2="pass", below_floor=[],
        delta_sr={"lo": 0.06, "hi": 0.12, "estimate": 0.09},
        tokens={"lo": 0.06, "hi": 0.12, "estimate": 0.09},
        harm={"lo": 0.0, "hi": 0.05, "estimate": 0.02},
        delta_sr_best={"lo": 0.0, "hi": 0.08, "estimate": 0.04},
    )
    kwargs.update(overrides)
    return an.h5_decision(**kwargs)


# ---------------------------------------------------------------------------
# Bootstrap and contrast formulas (§8.1, §11.1)
# ---------------------------------------------------------------------------


def test_paired_bootstrap_estimate_and_ratio_formula():
    runs = [
        _run(10, 0, "X", "Y", left_sr=0.6, right_sr=0.4, left_tok=100, right_tok=200),
        _run(10, 1, "X", "Y", left_sr=0.5, right_sr=0.45, left_tok=200, right_tok=200),
        _run(20, 0, "X", "Y", left_sr=0.4, right_sr=0.3, left_tok=150, right_tok=300),
        _run(20, 1, "X", "Y", left_sr=0.7, right_sr=0.6, left_tok=250, right_tok=300),
    ]
    sr = an.paired_metric(runs, "X", "Y", "plateau_SR", b=2000)
    tok = an.paired_metric(runs, "X", "Y", "total_tokens", b=2000)
    assert sr["estimate"] == pytest.approx(0.1125)
    assert tok["estimate"] == pytest.approx(1 - 700 / 1000)
    assert sr["b"] == tok["b"] == 2000
    assert sr["contrast"] == "X-Y-plateau_SR"
    assert tok["contrast"] == "X-Y-tokens"
    assert sr["bootstrap_seed"] == stable_int("combo-bootstrap", "X-Y-plateau_SR")
    assert tok["bootstrap_seed"] == stable_int("combo-bootstrap", "X-Y-tokens")
    assert set(sr["per_seed"]) == {"10", "20"}
    assert sr["per_seed"]["10"]["estimate"] == pytest.approx(0.125)
    assert sr["per_seed"]["20"]["estimate"] == pytest.approx(0.1)
    # Same seed and same inputs reproduce the whole interval.
    assert an.paired_metric(runs, "X", "Y", "plateau_SR", b=2000) == sr
    assert sr["lo"] <= sr["estimate"] <= sr["hi"]


def test_paired_bootstrap_uses_stratified_resampling():
    # One run per seed still resamples only that run; there is no crash and
    # the estimate is the pooled paired mean.
    runs = [
        _run(1, 0, "X", "Y", left_sr=0.7, right_sr=0.4, left_tok=10, right_tok=20),
        _run(2, 0, "X", "Y", left_sr=0.5, right_sr=0.4, left_tok=20, right_tok=20),
    ]
    sr = an.paired_metric(runs, "X", "Y", "plateau_SR", b=50)
    assert sr["estimate"] == pytest.approx(0.2)
    assert sr["lo"] == pytest.approx(0.2)
    assert sr["hi"] == pytest.approx(0.2)
    assert sr["per_seed"]["1"]["runs"] == sr["per_seed"]["2"]["runs"] == 1


def test_best_single_tie_order_is_e_then_s_then_f():
    def best(values):
        arms = {a: {"plateau_SR": v} for a, v in values.items()}
        return an.best_single([{"seed": 1, "run": 0, "arms": arms}])

    assert best({"E": 0.5, "S": 0.5, "F": 0.4}) == "E"
    assert best({"E": 0.4, "S": 0.6, "F": 0.6}) == "S"
    assert best({"E": 0.4, "S": 0.4, "F": 0.5}) == "F"
    assert best({"E": 0.8, "S": 0.2, "F": 0.3}) == "E"


# ---------------------------------------------------------------------------
# §11.2 reading a contrast, §8.3 interaction classes
# ---------------------------------------------------------------------------


def test_contrast_reading_holds_fails_spans():
    ci = {"lo": 0.1, "hi": 0.2}
    assert an.read_contrast(ci, 0.05) == "holds"
    assert an.read_contrast(ci, 0.2) == "spans"   # equality spans
    assert an.read_contrast(ci, 0.25) == "fails"
    assert an.read_contrast({"lo": 0.0, "hi": 0.05}, 0.05) == "spans"
    assert an.read_contrast({"lo": 0.050001, "hi": 0.1}, 0.05) == "holds"
    assert an.read_contrast({"lo": 0.0, "hi": 0.0499}, 0.05) == "fails"


def test_interaction_class_order_and_boundaries():
    assert an.interaction_class({"lo": 0.06, "hi": 0.1}, 0.05) == "synergistic"
    assert an.interaction_class({"lo": -0.1, "hi": -0.06}, 0.05) == "cancelling"
    assert an.interaction_class({"lo": -0.04, "hi": -0.01}, 0.05) == "duplicate"
    assert an.interaction_class({"lo": -0.04, "hi": 0.04}, 0.05) == "additive"
    assert an.interaction_class({"lo": 0.0, "hi": 0.06}, 0.05) == "indeterminate"
    assert an.interaction_class({"lo": -0.06, "hi": 0.01}, 0.05) == "indeterminate"
    # Additive includes its limits; synergy needs strictly above +delta.
    assert an.interaction_class({"lo": -0.05, "hi": 0.05}, 0.05) == "additive"
    assert an.interaction_class({"lo": 0.05, "hi": 0.06}, 0.05) == "indeterminate"


def test_interaction_formula_uses_per_run_linear_contrast():
    run = {
        "seed": 1, "run": 0,
        "arms": {
            "none": {"plateau_SR": 0.10}, "E": {"plateau_SR": 0.20},
            "S": {"plateau_SR": 0.30}, "ES": {"plateau_SR": 0.50},
            "F": {"plateau_SR": 0.40}, "EF": {"plateau_SR": 0.55},
            "SF": {"plateau_SR": 0.52}, "ESF": {"plateau_SR": 0.70},
        },
    }
    es = an.linear_bootstrap([run], an.INTERACTION_TERMS["ES"], "plateau_SR",
                             name="ES-INT-plateau_SR", b=50)
    esf = an.linear_bootstrap([run], an.INTERACTION_TERMS["ESF"], "plateau_SR",
                              name="ESF-INT-plateau_SR", b=50)
    assert es["estimate"] == pytest.approx(0.50 - 0.20 - 0.30 + 0.10)
    # ESF - ES - EF - SF + E + S + F - none
    expected = 0.70 - 0.50 - 0.55 - 0.52 + 0.20 + 0.30 + 0.40 - 0.10
    assert esf["estimate"] == pytest.approx(expected)
    assert es["contrast"] == "ES-INT-plateau_SR"


# ---------------------------------------------------------------------------
# Mechanism floors (§10.3) and validity helpers
# ---------------------------------------------------------------------------


def _mechanism_run(**overrides):
    arms = {}
    for label in ARM_ORDER:
        cfg = ARMS[label]
        ep = {"expired_rejection": 0, "expiry_revert": 0,
              "s_choice_differs_off_order": 0, "fast_path_routes": 0,
              "fast_accept": 0}
        if cfg.expiry:
            ep["expired_rejection"] = 20
        if cfg.selection:
            ep["s_choice_differs_off_order"] = 20
        if cfg.fastpath:
            ep["fast_path_routes"] = 20
            ep["fast_accept"] = 5
        arms[label] = ep
    arms.update(overrides)
    return {"seed": 1, "run": 0, "arms": arms}


def test_mechanism_minimums_apply_to_factorial_arms_not_v1_v2():
    run = _mechanism_run(
        V1={"expired_rejection": 0, "expiry_revert": 0,
            "s_choice_differs_off_order": 0, "fast_path_routes": 0, "fast_accept": 0},
        V2={"expired_rejection": 999, "expiry_revert": 999,
            "s_choice_differs_off_order": 999, "fast_path_routes": 999, "fast_accept": 999},
    )
    check = an.mechanism_check([run])
    assert check["passed"]
    assert not check["below_floor"]
    # E, S, F are each checked only in factorial arms that include the part.
    assert sum(1 for c in check["checks"] if c["part"] == "E") == 4
    assert sum(1 for c in check["checks"] if c["part"] == "S") == 4
    assert sum(1 for c in check["checks"] if c["part"] == "F") == 8
    assert all(c["arm"] in FACTORIAL_ARMS for c in check["checks"])


def test_one_below_floor_arm_is_named_and_makes_not_exercised():
    bad = _mechanism_run()
    bad["arms"]["ES"]["expired_rejection"] = 19
    bad["arms"]["ES"]["expiry_revert"] = 0
    check = an.mechanism_check([bad])
    assert not check["passed"]
    assert any(c["arm"] == "ES" and c["part"] == "E" for c in check["below_floor"])
    decision = _good_decision(below_floor=check["below_floor"])
    assert decision["label"] == "NOT_EXERCISED"
    assert decision["row"] == 1
    assert "ES" in decision["reason"] and "E" in decision["reason"]


# ---------------------------------------------------------------------------
# H5 table: every row, spans, missed-margin and V2 inconclusive (§11.3)
# ---------------------------------------------------------------------------


def test_h5_row_zero_v1_fail_or_v2_void():
    for kwargs in ({"v1": "fail"}, {"v2": "VOID"}):
        result = _good_decision(**kwargs)
        assert result["label"] == "VOID"
        assert result["row"] == 0
        assert result["reason"]


def test_h5_row_two_supported_is_scoped():
    result = _good_decision()
    assert result["label"] == "supported"
    assert result["row"] == 2
    assert result["scoped"] is True
    assert "deterministic-rule-host-v1" in result["scope"]
    assert "web_search" in result["scope"]


def test_h5_row_three_each_decisive_reason():
    cost = _good_decision(tokens={"lo": -0.3, "hi": -0.1, "estimate": -0.2})
    assert cost["label"] == "not supported" and cost["row"] == 3
    assert cost["reasons"] == ["cost"]

    harm = _good_decision(harm={"lo": 0.2, "hi": 0.3, "estimate": 0.25})
    assert harm["label"] == "not supported"
    assert harm["reasons"] == ["harm"]

    cancel_a = _good_decision(delta_sr={"lo": -0.2, "hi": -0.1, "estimate": -0.15})
    assert cancel_a["label"] == "not supported"
    assert cancel_a["reasons"] == ["cancel"]

    cancel_b = _good_decision(
        delta_sr_best={"lo": -0.2, "hi": -0.1, "estimate": -0.15})
    assert cancel_b["label"] == "not supported"
    assert cancel_b["reasons"] == ["cancel"]

    multiple = _good_decision(
        tokens={"lo": -0.3, "hi": -0.1, "estimate": -0.2},
        harm={"lo": 0.2, "hi": 0.3, "estimate": 0.25},
    )
    assert multiple["reasons"] == ["harm", "cost"]


def test_h5_row_four_ci_spanning_margin_or_v2_inconclusive():
    spans = _good_decision(delta_sr={"lo": 0.01, "hi": 0.10, "estimate": 0.06})
    assert spans["label"] == "inconclusive"
    assert spans["row"] == 4

    v2 = _good_decision(v2="inconclusive")
    assert v2["label"] == "inconclusive"
    assert v2["row"] == 4
    assert "V2" in v2["reason"]


def test_h5_row_five_missed_margin_without_decisive_negative_is_inconclusive():
    # Entire CI below the bundle +delta_SR margin, but still above -delta_SR:
    # this is neither a decisive negative nor a spanning interval.
    missed = _good_decision(delta_sr={"lo": 0.01, "hi": 0.03, "estimate": 0.02})
    assert missed["label"] == "inconclusive"
    assert missed["row"] == 5
    assert missed["label"] != "not supported"


def test_bundle_token_margin_is_a_lower_bound_not_a_point_rule():
    # A large point estimate with a lower bound below +delta_tok does not meet M.
    low = _good_decision(tokens={"lo": 0.02, "hi": 0.20, "estimate": 0.12})
    assert low["label"] == "inconclusive"
    assert low["row"] == 4  # interval spans the +0.05 margin


def test_h5_harm_cap_accepts_equality_at_the_boundary():
    at_cap = _good_decision(harm={"lo": 0.0, "hi": 0.10, "estimate": 0.05})
    assert at_cap["label"] == "supported"
    over = _good_decision(harm={"lo": 0.05, "hi": 0.11, "estimate": 0.08})
    assert over["label"] == "inconclusive"


def test_h5_row_five_when_all_effects_are_small_and_intervals_do_not_span():
    # Well-defined but uniformly below the M margins and not decisively bad.
    result = _good_decision(
        delta_sr={"lo": -0.04, "hi": 0.02, "estimate": -0.01},
        tokens={"lo": 0.01, "hi": 0.03, "estimate": 0.02},
    )
    assert result["label"] == "inconclusive"
