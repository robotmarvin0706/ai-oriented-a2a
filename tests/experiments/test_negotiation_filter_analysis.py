"""Analysis endpoints on synthetic fake rows only."""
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


def test_net_delta_sr_and_bootstrap() -> None:
    rows = [
        _row(arm="D", **{"class": "positive", "content": "distilled", "delta_sr_final": 0.1}),
        _row(arm="D", **{"class": "negative", "content": "wrong", "delta_sr_final": -0.05}),
        _row(arm="G", **{"class": "positive", "content": "distilled", "delta_sr_final": 0.0}),
    ]
    mean = an.net_delta_sr(rows, "D")
    assert mean is not None
    # Adapt to actual paired_bootstrap signature in analysis.py
    try:
        point, lo, hi = an.paired_bootstrap([0.1, 0.2, -0.05], [0.0, 0.1, -0.1], seed_int=1, B=200)
    except TypeError:
        point, lo, hi = an.paired_bootstrap([0.1, 0.2, -0.05], [0.0, 0.1, -0.1], 1, B=200)
    assert lo <= point <= hi


def test_rollback_and_cost() -> None:
    rows = [
        _row(arm="J", rollback_triggered=True, tokens=50, spend_cny=0.02),
        _row(arm="J", rollback_triggered=False, tokens=30, spend_cny=0.01),
    ]
    assert an.rollback_count(rows, "J") == 1
    assert an.rollback_rate(rows, "J") == 0.5
    summary = an.cost_summary(rows, "J")
    assert summary["tokens"] == 80
