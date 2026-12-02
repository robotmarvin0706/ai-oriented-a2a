"""Tests for the experiment-5 validity gate and cross-model decision.

Checks ``experiments/multi_model/gate.py`` against
``docs/PREREG_MULTI_MODEL.md`` §8.4 (validity gate), §8.5 (cross-model
decision), §11, §12 and §13: the pooled and per-class divergence match rate on
main-phase rows only, discarded classes, the ``no divergence, not cross-model
evidence`` mark, the scored/unscored slots of §8.5 and the cross-model label
including its ``undetermined`` reasons. Every input here is synthetic: no file,
ledger, model call or network is touched.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.multi_model import gate  # noqa: E402
from experiments.multi_model.config import DEEPSEEK, GLM, MODELS, QWEN  # noqa: E402
from experiments.multi_model.divergence import (  # noqa: E402
    CLASS_CONFLICT,
    CLASS_RAW,
    CLASS_VAGUE,
    DIVERGENCE_CLASSES,
)

# ---------------------------------------------------------------------------
# Helpers: synthetic divergence call rows and slots
# ---------------------------------------------------------------------------


def rows(
    per_class: Dict[str, int] = None,
    *,
    phase: str = "main",
    n: int = gate.PLANNED_PER_CLASS,
    divergence: bool = True,
) -> List[Dict[str, Any]]:
    """Divergence rows of one phase; ``per_class`` gives the matches per class."""
    matches = dict(per_class or {cls: n for cls in DIVERGENCE_CLASSES})
    out: List[Dict[str, Any]] = []
    for cls in DIVERGENCE_CLASSES:
        for i in range(n):
            out.append(
                {
                    "phase": phase,
                    "divergence": divergence,
                    "divergence_class": cls,
                    "match": i < matches[cls],
                }
            )
    return out


def all_match_rows() -> List[Dict[str, Any]]:
    """240 main-phase divergence rows, all matching."""
    return rows()


def one_miss_rows() -> List[Dict[str, Any]]:
    """240 main-phase divergence rows, 239 matching."""
    return rows({CLASS_RAW: 80, CLASS_VAGUE: 80, CLASS_CONFLICT: 79})


def marked_rates() -> Dict[str, Any]:
    """Gate rates of a model with a 1.000 divergence match rate (§8.4 mark)."""
    return gate.divergence_match_rates(all_match_rows())


def plain_rates() -> Dict[str, Any]:
    """Gate rates of a model with one miss (no mark)."""
    return gate.divergence_match_rates(one_miss_rows())


def slot(
    model: str,
    rule: Optional[str] = gate.R1A,
    *,
    attempted: bool = True,
    stop: Optional[str] = None,
    rates: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """One §8.5 slot; the default is a scored R1a model without a gate mark."""
    return gate.model_slot(
        model,
        main_attempted_all=attempted,
        stop_reason=stop,
        headline_rule=rule,
        rates=plain_rates() if rates is None else rates,
    )


def label_for(*slots: Dict[str, Any]) -> Dict[str, Any]:
    return gate.cross_model_label(list(slots))


# ---------------------------------------------------------------------------
# 1. §8.4 rates: main phase only, discarded classes dropped, rounding
# ---------------------------------------------------------------------------


def test_rates_per_class_and_pooled() -> None:
    records = rows({CLASS_RAW: 80, CLASS_VAGUE: 78, CLASS_CONFLICT: 79})
    rates = gate.divergence_match_rates(records)
    assert rates["phase"] == "main"
    assert rates["planned"] == {"per_class": 80, "total": 240}
    assert rates["discarded_classes"] == []
    assert set(rates["per_class"]) == set(DIVERGENCE_CLASSES)
    assert rates["per_class"][CLASS_RAW] == {"n": 80, "matches": 80, "rate": 1.0}
    assert rates["per_class"][CLASS_VAGUE] == {"n": 80, "matches": 78, "rate": 0.975}
    assert rates["pooled"] == {"n": 240, "matches": 237, "rate": 0.9875}


def test_rates_ignore_pilot_secondary_and_structured_rows() -> None:
    records = rows({CLASS_RAW: 80, CLASS_VAGUE: 78, CLASS_CONFLICT: 79})
    pilot = rows(phase="pilot", n=80)  # all matching pilot rows must not help the gate
    secondary = rows(phase="secondary", n=10)
    structured = rows(divergence=False)
    rates = gate.divergence_match_rates(records + pilot + secondary + structured)
    assert rates["pooled"] == {"n": 240, "matches": 237, "rate": 0.9875}
    assert rates["per_class"][CLASS_VAGUE]["n"] == 80


def test_rates_phase_pilot_computes_counters_but_is_never_the_gate() -> None:
    records = rows({CLASS_RAW: 80, CLASS_VAGUE: 78, CLASS_CONFLICT: 79})
    records += rows(
        {CLASS_RAW: 5, CLASS_VAGUE: 5, CLASS_CONFLICT: 5}, phase="pilot", n=5
    )
    pilot = gate.divergence_match_rates(records, phase="pilot")
    assert pilot["phase"] == "pilot"
    assert pilot["pooled"] == {"n": 15, "matches": 15, "rate": 1.0}
    assert pilot["planned"] == {"per_class": 80, "total": 240}
    assert gate.divergence_match_rates(records)["pooled"]["n"] == 240


def test_rates_discarded_class_drops_from_numerator_and_denominator() -> None:
    records = rows({CLASS_RAW: 80, CLASS_VAGUE: 78, CLASS_CONFLICT: 79})
    rates = gate.divergence_match_rates(records, discarded_classes=(CLASS_VAGUE,))
    assert rates["discarded_classes"] == [CLASS_VAGUE]
    assert rates["pooled"] == {"n": 160, "matches": 159, "rate": 0.99375}
    assert rates["per_class"][CLASS_VAGUE] == {"n": 0, "matches": 0, "rate": None}
    assert rates["per_class"][CLASS_RAW] == {"n": 80, "matches": 80, "rate": 1.0}
    assert not gate.gate_mark(rates)


def test_rates_discarded_classes_stay_sorted_and_validated() -> None:
    rates = gate.divergence_match_rates([], discarded_classes=(CLASS_VAGUE, CLASS_CONFLICT))
    assert rates["discarded_classes"] == [CLASS_CONFLICT, CLASS_VAGUE]
    assert rates["pooled"]["n"] == 0
    with pytest.raises(ValueError):
        gate.divergence_match_rates([], discarded_classes=("structured_prose",))


def test_rates_rounding_to_six_decimals() -> None:
    records = rows({"raw_trajectory": 0, "vague_prose": 0, "parameter_conflict": 0}, n=0)
    records.append(
        {"phase": "main", "divergence": True, "divergence_class": CLASS_RAW, "match": True}
    )
    for _ in range(6):
        records.append(
            {"phase": "main", "divergence": True, "divergence_class": CLASS_RAW, "match": False}
        )
    rates = gate.divergence_match_rates(records)
    assert rates["per_class"][CLASS_RAW] == {"n": 7, "matches": 1, "rate": 0.142857}
    assert rates["pooled"] == {"n": 7, "matches": 1, "rate": 0.142857}
    assert rates["per_class"][CLASS_VAGUE] == {"n": 0, "matches": 0, "rate": None}


# ---------------------------------------------------------------------------
# 2. §8.4 gate mark and status
# ---------------------------------------------------------------------------


def test_gate_all_240_match_is_marked() -> None:
    rates = marked_rates()
    assert rates["pooled"] == {"n": 240, "matches": 240, "rate": 1.0}
    assert gate.gate_mark(rates) == gate.GATE_NO_DIVERGENCE
    assert gate.gate_mark(rates) == "no divergence, not cross-model evidence"
    assert gate.gate_status(rates) == "no_divergence"


def test_gate_239_of_240_is_not_marked() -> None:
    rates = gate.divergence_match_rates(one_miss_rows())
    assert rates["pooled"]["n"] == 240
    assert rates["pooled"]["matches"] == 239
    assert gate.gate_mark(rates) is None
    assert gate.gate_status(rates) == "divergence_observed"


def test_gate_without_realised_calls_is_not_computed() -> None:
    empty = gate.divergence_match_rates([])
    assert empty["pooled"] == {"n": 0, "matches": 0, "rate": None}
    assert gate.gate_mark(empty) is None
    assert gate.gate_status(empty) == "not_computed"
    assert gate.gate_status(None) == "not_computed"
    assert gate.gate_mark(None) is None


# ---------------------------------------------------------------------------
# 3. §8.5 slots and the cross-model label
# ---------------------------------------------------------------------------


def test_slot_scored_and_reached_r1a() -> None:
    s = slot(QWEN)
    assert s["model"] == QWEN
    assert s["scored"] is True
    assert s["unscored_reason"] is None
    assert s["headline_rule"] == "R1a"
    assert s["gate_mark"] is None
    assert s["gate_status"] == "divergence_observed"
    assert s["reached_r1a"] is True


def test_slot_gate_marked_does_not_reach_r1a() -> None:
    s = slot(QWEN, rates=marked_rates())
    assert s["scored"] is True
    assert s["gate_mark"] == gate.GATE_NO_DIVERGENCE
    assert s["reached_r1a"] is False


@pytest.mark.parametrize("rule", ["R1b", "R2", "R3", "R4", "V"])
def test_slot_other_rules_do_not_reach_r1a(rule: str) -> None:
    s = slot(GLM, rule)
    assert s["scored"] is True
    assert s["reached_r1a"] is False


def test_slot_unscored_reasons() -> None:
    cost = slot(GLM, "R4", attempted=False, stop="cost_cap_reached")
    assert cost["scored"] is False
    assert cost["unscored_reason"] == "cost_cap_reached"
    assert cost["reached_r1a"] is False
    config = slot(GLM, None, attempted=False, stop="stop_runner")
    assert config["unscored_reason"] == gate.REASON_CONFIGURATION
    not_run = slot(GLM, None, attempted=False)
    assert not_run["scored"] is False
    assert not_run["unscored_reason"] == "not_run"
    # A stop cuts the slot even when every registered run had been attempted.
    cut = slot(GLM, "R4", stop="cost_cap_reached")
    assert cut["scored"] is False
    assert cut["unscored_reason"] == "cost_cap_reached"


def test_slot_rejects_unknown_stop_and_rule() -> None:
    with pytest.raises(ValueError):
        slot(GLM, "R4", stop="network_error")
    with pytest.raises(ValueError):
        slot(GLM, "R9")


def test_cross_model_a_two_r1a_replicate() -> None:
    out = label_for(slot(QWEN), slot(DEEPSEEK), slot(GLM, "R3"))
    assert out["label"] == gate.CROSS_REPLICATED
    assert out["label"] == "replicated under at least two models"
    assert out["models_r1a"] == [QWEN, DEEPSEEK]
    assert out["limits_required"] is True
    assert out["n_scored"] == 3
    assert out["n_r1a"] == 2
    assert out["pooled"] is False
    assert "reason" not in out


def test_cross_model_b_two_gate_marked_is_host_specific() -> None:
    out = label_for(
        slot(QWEN, rates=marked_rates()),
        slot(DEEPSEEK, rates=marked_rates()),
        slot(GLM),
    )
    assert out["label"] == "host-specific"
    assert out["label"] != "undetermined"
    assert out["n_scored"] == 3
    assert out["n_r1a"] == 1
    assert out["slots"][2]["reached_r1a"] is True


def test_cross_model_c_r1a_r1b_void_is_host_specific() -> None:
    out = label_for(slot(QWEN), slot(DEEPSEEK, "R1b"), slot(GLM, "V"))
    assert out["label"] == "host-specific"
    assert out["n_scored"] == 3
    assert out["n_r1a"] == 1
    assert out["pooled"] is False


def test_cross_model_d_configuration_halt_is_undetermined() -> None:
    out = label_for(
        slot(QWEN),
        slot(DEEPSEEK),
        slot(GLM, None, attempted=False, stop="stop_runner"),
    )
    assert out["label"] == "undetermined"
    assert out["reason"] == "configuration_error"
    assert out["n_scored"] == 2
    assert out["n_r1a"] == 2
    assert out["pooled"] is False


def test_cross_model_e_cost_cap_then_not_run_is_undetermined() -> None:
    out = label_for(
        slot(QWEN),
        slot(DEEPSEEK, "R4", attempted=False, stop="cost_cap_reached"),
        slot(GLM, None, attempted=False),
    )
    assert out["label"] == "undetermined"
    assert out["reason"] == "cost_cap_reached"
    assert out["n_scored"] == 1
    assert out["n_r1a"] == 1


def test_cross_model_f_infrastructure_r4_of_a_complete_run_is_scored() -> None:
    out = label_for(
        slot(QWEN),
        slot(DEEPSEEK),
        slot(GLM, "R4", attempted=True, stop=None),
    )
    assert out["n_scored"] == 3
    assert out["slots"][2]["scored"] is True
    assert out["slots"][2]["unscored_reason"] is None
    assert out["label"] == gate.CROSS_REPLICATED
    assert out["models_r1a"] == [QWEN, DEEPSEEK]
    assert out["limits_required"] is True
    assert out["n_r1a"] == 2


def test_cross_model_g_not_run_slots_take_the_closing_stop() -> None:
    out = label_for(
        slot(QWEN, None, attempted=False, stop="stop_runner"),
        slot(DEEPSEEK, None, attempted=False),
        slot(GLM, None, attempted=False),
    )
    assert out["label"] == "undetermined"
    assert out["reason"] == "configuration_error"
    assert out["n_scored"] == 0
    assert out["n_r1a"] == 0


def test_cross_model_not_run_without_recorded_stop_is_infrastructure() -> None:
    out = label_for(
        slot(QWEN, None, attempted=False),
        slot(DEEPSEEK, None, attempted=False),
        slot(GLM, None, attempted=False),
    )
    assert out["label"] == "undetermined"
    assert out["reason"] == "infrastructure"


def test_cross_model_h_wrong_number_of_slots() -> None:
    with pytest.raises(ValueError):
        gate.cross_model_label([slot(QWEN), slot(DEEPSEEK)])
    with pytest.raises(ValueError):
        gate.cross_model_label([])
    with pytest.raises(ValueError):
        gate.cross_model_label([slot(QWEN), slot(DEEPSEEK), slot(GLM), slot(GLM)])
    with pytest.raises(ValueError):
        gate.cross_model_label([slot(QWEN), slot(DEEPSEEK), slot(DEEPSEEK)])


# ---------------------------------------------------------------------------
# 4. The three models are never pooled (§8.5)
# ---------------------------------------------------------------------------


def test_pooled_is_always_false() -> None:
    scenarios = [
        [slot(QWEN), slot(DEEPSEEK), slot(GLM)],
        [slot(QWEN), slot(DEEPSEEK), slot(GLM, "R1b")],
        [slot(QWEN), slot(DEEPSEEK, rates=marked_rates()), slot(GLM, "V")],
        [
            slot(QWEN),
            slot(DEEPSEEK, "R4", attempted=False, stop="cost_cap_reached"),
            slot(GLM, None, attempted=False),
        ],
        [
            slot(QWEN, None, attempted=False),
            slot(DEEPSEEK, None, attempted=False),
            slot(GLM, None, attempted=False),
        ],
    ]
    for slots in scenarios:
        out = gate.cross_model_label(slots)
        assert out["pooled"] is False
        assert len(out["slots"]) == len(MODELS)
