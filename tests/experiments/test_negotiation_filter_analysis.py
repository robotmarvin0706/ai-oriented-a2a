"""Analysis endpoints, decision table, and V0-V3 on synthetic rows."""
from __future__ import annotations

from experiments.negotiation_filter import analysis as an


def _row(**kwargs):
    base = {
        "arm": "D",
        "class": "negative",
        "content": "wrong",
        "admitted": False,
        "kept": False,
        "delta_sr_candidate": 0.0,
        "delta_sr_final": 0.0,
        "fr_cause": None,
        "rollback_triggered": False,
        "tokens": 10,
        "spend_cny": 0.01,
        "seed": 2003,
        "starting_state": "working_host",
    }
    base.update(kwargs)
    return base


def test_negative_transfer_and_false_rejection() -> None:
    rows = [
        _row(arm="D", **{"class": "negative", "content": "wrong", "admitted": True, "delta_sr_candidate": -0.2}),
        _row(arm="D", **{"class": "negative", "content": "mediocre", "admitted": False, "delta_sr_candidate": 0.0}),
        _row(
            arm="G",
            **{
                "class": "positive",
                "content": "distilled",
                "admitted": False,
                "kept": False,
                "fr_cause": "negotiation_reject",
            },
        ),
        _row(
            arm="G",
            **{"class": "positive", "content": "distilled", "admitted": True, "kept": True, "fr_cause": None},
        ),
    ]
    ntr = an.negative_transfer_rate(rows, "D")
    assert ntr is not None and 0.0 <= ntr <= 1.0
    fr = an.false_rejection_rate(rows, "G")
    assert fr is not None and 0.0 <= fr <= 1.0


def test_decision_void_not_exercised_supported_not_supported_inconclusive() -> None:
    assert an.decision_label({"validity_ok": False, "validity_reason": "V2"})["label"] == "VOID"
    assert (
        an.decision_label(
            {
                "validity_ok": True,
                "n_judge_negative_decisions": 0,
                "reached_negotiate_negative": False,
                "dNTR_lo": -0.5,
                "dNTR_hi": -0.3,
                "dFR_lo": -0.01,
                "dFR_hi": 0.05,
                "dSR_lo": 0.0,
                "dSR_hi": 0.1,
            }
        )["label"]
        == "NOT_EXERCISED"
    )
    assert (
        an.decision_label(
            {
                "validity_ok": True,
                "n_judge_negative_decisions": 30,
                "reached_negotiate_negative": True,
                "dNTR_lo": -0.5,
                "dNTR_hi": -0.25,
                "dFR_lo": -0.01,
                "dFR_hi": 0.05,
                "dSR_lo": 0.0,
                "dSR_hi": 0.1,
            }
        )["label"]
        == "supported"
    )
    ns = an.decision_label(
        {
            "validity_ok": True,
            "n_judge_negative_decisions": 30,
            "reached_negotiate_negative": True,
            "dNTR_lo": 0.0,
            "dNTR_hi": 0.1,
            "dFR_lo": -0.01,
            "dFR_hi": 0.05,
            "dSR_lo": 0.0,
            "dSR_hi": 0.1,
        }
    )
    assert ns["label"] == "not supported"
    assert "no_filter" in ns["reasons"]
    inc = an.decision_label(
        {
            "validity_ok": True,
            "n_judge_negative_decisions": 30,
            "reached_negotiate_negative": True,
            "dNTR_lo": -0.25,
            "dNTR_hi": -0.10,
            "dFR_lo": -0.01,
            "dFR_hi": 0.05,
            "dSR_lo": 0.0,
            "dSR_hi": 0.1,
        }
    )
    assert inc["label"] == "inconclusive"


def test_validity_helpers_synthetic() -> None:
    assert an.validity_v0(
        {
            "packets_valid": True,
            "content_policy_ok": True,
            "prose_params_match": True,
            "proposed_change_ok": True,
            "ids_opaque": True,
        }
    )["ok"]
    assert not an.validity_v1({"P": 0.5})["ok"]
    assert an.validity_v3(0.8)["ok"]
    assert not an.validity_v3(0.5)["ok"]


def test_net_delta_sr_and_bootstrap() -> None:
    rows = [
        _row(arm="D", **{"class": "positive", "content": "distilled", "delta_sr_final": 0.1}),
        _row(arm="D", **{"class": "negative", "content": "wrong", "delta_sr_final": -0.05}),
    ]
    assert an.net_delta_sr(rows, "D") is not None
    point, lo, hi = an.paired_bootstrap([0.1, 0.2, -0.05], [0.0, 0.1, -0.1], seed_int=1, B=200)
    assert lo <= point <= hi
