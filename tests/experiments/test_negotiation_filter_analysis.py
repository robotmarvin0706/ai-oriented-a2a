"""Endpoints, paired bootstrap, validity floors and decision-table orders."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.negotiation_filter import analysis  # noqa: E402
from experiments.timeout_recovery.host import stable_int  # noqa: E402


def _row(
    model: str,
    seed: int,
    index: int,
    state: str,
    arm: str,
    cls: str,
    **extra,
):
    base = {
        "model_id": model,
        "seed": seed,
        "index": index,
        "starting_state": state,
        "arm": arm,
        "primary_class": cls,
        "role": {"positive": "P1", "negative": "N1", "conflicting": "C1"}[cls],
        "inner_label": "positive" if cls == "positive" else "negative" if cls == "negative" else "positive",
        "case_state_id": f"{model}|{seed}|{index}|{state}",
        "negative_transfer_event": 0,
        "final_negative_transfer_event": 0,
        "false_rejection_event": 0,
        "false_rejection_cause": None,
        "negotiation_rejection": None,
        "rejection_reason": None,
        "delta_sr_final": 0.0,
        "rollback_triggered": False,
        "rollback_ok": None,
        "decay": 0.0,
        "kept": False,
        "judge_called": False,
        "judge_decision": None,
    }
    base.update(extra)
    return base


def test_decision_table_orders_zero_through_five():
    good = {
        "dNTR": {"lo": -0.5, "hi": -0.3, "estimate": -0.4, "n": 400},
        "dFR": {"lo": -0.01, "hi": 0.02, "estimate": 0.0, "n": 400},
        "dSR": {"lo": 0.01, "hi": 0.03, "estimate": 0.02, "n": 1120},
    }
    exercise = {"passed": True}
    assert analysis.decision_table({"void_reasons": ["V1"]}, exercise, good)["label"] == "VOID"
    assert analysis.decision_table({"void_reasons": []}, {"passed": False}, good)["label"] == "NOT_EXERCISED"
    assert analysis.decision_table({"void_reasons": []}, exercise, good)["label"] == "supported"
    no_filter = {
        **good,
        "dNTR": {"lo": 0.01, "hi": 0.1, "estimate": 0.05, "n": 400},
    }
    false_rejection = {
        **good,
        "dFR": {"lo": 0.2, "hi": 0.3, "estimate": 0.25, "n": 400},
    }
    sr_loss = {
        **good,
        "dSR": {"lo": -0.2, "hi": -0.1, "estimate": -0.15, "n": 1120},
    }
    assert analysis.decision_table({"void_reasons": []}, exercise, no_filter)["reasons"] == ["no_filter"]
    assert analysis.decision_table({"void_reasons": []}, exercise, false_rejection)["reasons"] == [
        "false_rejection"
    ]
    assert analysis.decision_table({"void_reasons": []}, exercise, sr_loss)["reasons"] == ["sr_loss"]
    inconclusive = {
        **good,
        "dNTR": {"lo": -0.5, "hi": 0.01, "estimate": -0.2, "n": 400},
    }
    result = analysis.decision_table({"void_reasons": []}, exercise, inconclusive)
    assert result["label"] == "inconclusive"
    assert result["order"] in (4, 5)


def test_paired_bootstrap_is_paired_seeded_and_stratified():
    rows = []
    for seed in (1, 2):
        for i in range(6):
            for arm, value in (("D", 1 if i < 3 else 0), ("J", 0 if i < 5 else 1)):
                rows.append(
                    _row(
                        "m",
                        seed,
                        i,
                        "working_host",
                        arm,
                        "negative",
                        negative_transfer_event=value,
                    )
                )
    result = analysis.paired_bootstrap(
        rows,
        "J",
        "D",
        "negative_transfer_event",
        "negative_transfer_rate",
        "m",
        subset=lambda r: r["primary_class"] == "negative",
        b=50,
    )
    assert result["contrast"] == "judge-direct-negative_transfer_rate"
    assert result["bootstrap_seed"] == stable_int(
        "negfilter-bootstrap", "m", "judge-direct-negative_transfer_rate"
    )
    assert result["n"] == 12
    assert result["estimate"] == round(-1 / 3, 6)
    same = analysis.paired_bootstrap(
        rows,
        "J",
        "D",
        "negative_transfer_event",
        "negative_transfer_rate",
        "m",
        subset=lambda r: r["primary_class"] == "negative",
        b=50,
    )
    assert same == result
    assert [stratum["n"] for stratum in result["strata"]] == [6, 6]


def test_arm_metrics_use_the_registered_denominators_and_causes():
    rows = [
        _row("m", 1, 0, "working_host", "D", "negative", negative_transfer_event=1),
        _row("m", 1, 1, "working_host", "D", "negative", negative_transfer_event=0),
        _row("m", 1, 2, "naive_host", "D", "positive", false_rejection_event=0, kept=True),
        _row(
            "m",
            1,
            3,
            "naive_host",
            "D",
            "positive",
            false_rejection_event=1,
            kept=False,
            false_rejection_cause="gate_rollback",
        ),
        _row(
            "m",
            1,
            4,
            "naive_host",
            "G",
            "conflicting",
            negotiation_rejection="immutable_constraint",
        ),
    ]
    d = analysis.arm_metrics(rows, "D")
    assert d["n_primary"] == 4
    assert d["negative_transfer_rate"] == 0.5
    assert d["false_rejection_rate"] == 0.5
    assert d["false_rejection_causes"] == {"gate_rollback": 1}
    assert d["net_delta_sr"] == 0.0
    g = analysis.arm_metrics(rows, "G")
    assert g["conflicting_positive_rejection_rate"] == 1.0
    assert g["conflicting_positive_denominator"] == 1
    assert analysis.arm_metrics(rows, "J")["negative_transfer_rate"] is None


def test_v3_floor_and_exercise_minimum():
    rows = []
    for i in range(4):
        rows.append(
            _row(
                "m",
                1,
                i,
                "naive_host",
                "D",
                "positive",
                kept=i < 3,
            )
        )
    assert analysis.v3_check(rows)["rate"] == 0.75
    assert analysis.v3_check(rows)["passed"] is True
    rows[0]["kept"] = False
    assert analysis.v3_check(rows)["passed"] is False
    negative_rows = [
        _row(
            "m",
            1,
            i,
            "working_host",
            "J",
            "negative",
            judge_called=True,
        )
        for i in range(24)
    ]
    assert analysis.exercise_counts(negative_rows)["passed"] is True
    assert analysis.exercise_counts(negative_rows[:23])["passed"] is False


def test_summarise_model_supported_uses_only_the_pairwise_contrasts():
    rows = []
    for i in range(24):
        rows.append(
            _row(
                "m",
                1,
                i,
                "working_host",
                "D",
                "negative",
                negative_transfer_event=1,
                delta_sr_final=0.0,
            )
        )
        rows.append(
            _row(
                "m",
                1,
                i,
                "working_host",
                "J",
                "negative",
                negative_transfer_event=0,
                delta_sr_final=0.1,
                judge_called=True,
            )
        )
    for i in range(24, 28):
        for arm in ("D", "J"):
            rows.append(
                _row(
                    "m",
                    1,
                    i,
                    "naive_host",
                    arm,
                    "positive",
                    kept=arm == "D",
                    delta_sr_final=0.0 if arm == "D" else 0.1,
                    judge_called=arm == "J",
                )
            )
    summary = analysis.summarise_model(
        rows,
        [],
        "m",
        v0_passed=True,
        v1={"passed": True},
        probe_states=[],
        b=50,
    )
    assert summary["primary_decision"]["label"] == "supported"
    assert summary["secondary_decision"]["label"].startswith("secondary:")
    assert summary["arms"]["D"]["negative_transfer_rate"] == 1.0
    assert summary["arms"]["J"]["negative_transfer_rate"] == 0.0
    assert summary["arms"]["J"]["false_rejection_rate"] == 0.0
    assert summary["validity"]["v2"]["passed"] is True
    assert summary["validity"]["v3"]["passed"] is True


def test_v1_check_passes_for_the_frozen_main_case_labels():
    from experiments.negotiation_filter import cases

    result = analysis.v1_check(cases.main_case_states())
    assert result["passed"] is True, result
    assert set(result["strata"]) == set(analysis.v1_strata())
