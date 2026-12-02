"""Validity gate and cross-model decision of experiment 5.

The rules implemented here are quoted from ``docs/PREREG_MULTI_MODEL.md``:

- §8.4 (validity gate, frozen): the gate is computed only on the three
  divergence packet classes; the denominator is the number of main-run
  divergence-packet calls, 240 planned, 80 per class, as in §5.5; a class
  discarded for a generator bug is dropped from both the numerator and the
  denominator; the gate statistic is the pooled rate over the realised
  divergence calls of all three classes, and is also reported per class. A
  divergence ``derive_match_rate`` of 1.000 marks that model's result
  ``no divergence, not cross-model evidence``, and the mark is applied before
  the cross-model rule of §8.5.
- §8.5 (cross-model decision, frozen): each model gets its own §12 R-label, the
  three labels are compared, fewer than two of the three reaching R1a is
  ``host-specific``, gate-invalid models count as not reaching R1a and stay in
  the denominator of three, the three models are never pooled, and if the
  shared cap or an infrastructure stop closes the experiment before three
  slots have been scored the label is ``undetermined``. If two or three models
  reach R1a the report may state replication under each of them and must in the
  same paragraph state the limits of §16.
- §11 and §12: a ``VOID`` verdict (V1 fail or V2 VOID) has not reached R1a;
  R1b, R2, R3 and R4 have not reached R1a either.
- §13: the shared CNY 100.00 cap stops the runner; a run in progress is
  discarded and counted as incomplete, and that model's verdict is R4
  ``undetermined`` with the reason ``cost_cap_reached``.

Every function here is pure: it takes plain dictionaries and lists and returns
plain dictionaries. There is no file, ledger or network access, so the gate and
the cross-model label can be recomputed from any recorded table.

Non-normative: this module is not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from .config import MODELS
from .divergence import DIVERGENCE_CLASSES

__all__ = [
    "CROSS_HOST_SPECIFIC",
    "CROSS_REPLICATED",
    "CROSS_UNDETERMINED",
    "GATE_NO_DIVERGENCE",
    "GATE_STATUS_DIVERGENCE_OBSERVED",
    "GATE_STATUS_NO_DIVERGENCE",
    "GATE_STATUS_NOT_COMPUTED",
    "HEADLINE_RULES",
    "PLANNED_PER_CLASS",
    "PLANNED_TOTAL",
    "R1A",
    "REASON_CONFIGURATION",
    "REASON_COST_CAP",
    "REASON_INFRASTRUCTURE",
    "REASON_NOT_RUN",
    "cross_model_label",
    "divergence_match_rates",
    "gate_mark",
    "gate_status",
    "model_slot",
]

# ---------------------------------------------------------------------------
# Registered constants (§8.4, §8.5, §12, §13)
# ---------------------------------------------------------------------------

#: Verbatim §8.4 mark of a model whose divergence match rate is 1.000.
GATE_NO_DIVERGENCE = "no divergence, not cross-model evidence"

#: §5.5 Counts / §8.4: 240 planned main-run divergence calls, 80 per class.
PLANNED_PER_CLASS = 80
PLANNED_TOTAL = 240

#: §8.5 labels. ``host-specific`` and ``undetermined`` are the prereg's words.
CROSS_HOST_SPECIFIC = "host-specific"
CROSS_UNDETERMINED = "undetermined"

#: §8.5's "two or three models reach R1a" branch. The prereg gives no label
#: string for it -- it prescribes only the wording "replicated under each of
#: those models" plus the §16 limits in the same paragraph -- so this
#: descriptive name is chosen by this implementation, not copied from the
#: prereg. The report wording itself still comes from §8.5 and PREREG_LLM_HOST
#: §12.
CROSS_REPLICATED = "replicated under at least two models"

#: §8.5 / §13 reason codes of an ``undetermined`` cross-model label.
REASON_COST_CAP = "cost_cap_reached"
REASON_INFRASTRUCTURE = "infrastructure"

#: Reason for a slot left unscored by a §13 configuration-error halt (for
#: instance glm-5.3 returning thinking content that PREREG_MULTI_MODEL.md §4.3
#: forbids). §8.5 names only ``cost_cap_reached`` and ``infrastructure``
#: because it lists the two stops that close the experiment early; a
#: configuration error is a third stop of §13 ("no model is substituted").
#: This code reports the actual cause instead of mislabelling it as either of
#: the two named reasons.
REASON_CONFIGURATION = "configuration_error"

#: Reason for a model slot whose main phase never started (§9.3 run order:
#: a stop earlier in the order leaves later models unstarted).
REASON_NOT_RUN = "not_run"

#: The §12 headline rule of a model that reached the R1a row.
R1A = "R1a"

#: Every headline rule ``experiments.llm_host.analysis.decide`` can return;
#: "V" is VOID (§12 row V).
HEADLINE_RULES: Tuple[str, ...] = ("R1a", "R1b", "R2", "R3", "R4", "V")

#: The three gate statuses of ``gate_status``.
GATE_STATUS_NOT_COMPUTED = "not_computed"
GATE_STATUS_NO_DIVERGENCE = "no_divergence"
GATE_STATUS_DIVERGENCE_OBSERVED = "divergence_observed"

#: Main-phase stop reasons this module accepts beside ``None`` (§13).
STOP_COST_CAP = "cost_cap_reached"
STOP_RUNNER = "stop_runner"


# ---------------------------------------------------------------------------
# §8.4 validity gate
# ---------------------------------------------------------------------------

def _counters() -> Dict[str, Any]:
    """A zeroed ``{"n", "matches", "rate"}`` counter."""
    return {"n": 0, "matches": 0, "rate": None}


def _finish(counter: Dict[str, Any]) -> Dict[str, Any]:
    """Fill ``rate`` from ``matches / n``, rounded to 6 decimals; None if n == 0."""
    n = counter["n"]
    counter["rate"] = round(counter["matches"] / n, 6) if n else None
    return counter


def divergence_match_rates(
    records: Iterable[Mapping[str, Any]],
    discarded_classes: Sequence[str] = (),
    phase: str = "main",
) -> Dict[str, Any]:
    """Pooled and per-class divergence match rate of one phase (§8.4).

    ``records`` are divergence call rows with the keys ``phase``,
    ``divergence`` (``True`` for a divergence packet), ``divergence_class`` and
    ``match`` (``True`` when the parsed parameters equal the frozen reference
    exactly, §5.5 and experiment 4 §8.3). A row counts when its ``phase`` is the
    requested phase and its ``divergence`` is ``True``; a row of an unregistered
    class is ignored because §8.4 restricts the gate to the three registered
    divergence classes.

    The gate itself always uses the default ``phase="main"``: pilot rows and the
    optional secondary analysis rows (§5.6) are excluded from the gate by §5.5
    Counts and §8.4. ``phase="pilot"`` exists only so the trial of §15 step 3 can
    check that the counters compute; a pilot result is never a gate result.

    A class listed in ``discarded_classes`` (a generator bug had to be discarded,
    §8.4) is dropped from both the numerator and the denominator, and its counter
    stays at ``n == 0`` with ``rate`` None.

    Returns ``{"phase", "per_class", "pooled", "planned", "discarded_classes"}``
    with one counter for every class of ``DIVERGENCE_CLASSES``.
    """
    discarded = frozenset(discarded_classes)
    unknown = discarded - set(DIVERGENCE_CLASSES)
    if unknown:
        raise ValueError(
            f"discarded_classes {sorted(unknown)} are not divergence classes "
            f"{list(DIVERGENCE_CLASSES)}"
        )
    per_class: Dict[str, Dict[str, Any]] = {cls: _counters() for cls in DIVERGENCE_CLASSES}
    pooled = _counters()
    for row in records:
        if row.get("phase") != phase:
            continue
        if row.get("divergence") is not True:
            continue
        cls = row.get("divergence_class")
        if cls not in per_class:
            continue
        if cls in discarded:
            continue
        match = 1 if row.get("match") is True else 0
        per_class[cls]["n"] += 1
        per_class[cls]["matches"] += match
        pooled["n"] += 1
        pooled["matches"] += match
    return {
        "phase": phase,
        "per_class": {cls: _finish(c) for cls, c in per_class.items()},
        "pooled": _finish(pooled),
        "planned": {"per_class": PLANNED_PER_CLASS, "total": PLANNED_TOTAL},
        "discarded_classes": sorted(discarded),
    }


def gate_mark(rates: Optional[Mapping[str, Any]]) -> Optional[str]:
    """§8.4 mark, or None.

    The mark applies when at least one divergence call was realised (``n > 0``)
    and every realised divergence call matched its reference (pooled rate
    1.000). A model with no realised divergence call (``n == 0``) is not marked:
    §8.4 marks a rate of 1.000, and an empty table proves nothing.
    """
    if not rates:
        return None
    pooled = rates.get("pooled") or {}
    n = pooled.get("n") or 0
    matches = pooled.get("matches") or 0
    if n > 0 and matches == n:
        return GATE_NO_DIVERGENCE
    return None


def gate_status(rates: Optional[Mapping[str, Any]]) -> str:
    """``not_computed`` (n == 0), ``no_divergence`` (marked) or ``divergence_observed``."""
    if not rates:
        return GATE_STATUS_NOT_COMPUTED
    pooled = rates.get("pooled") or {}
    if not (pooled.get("n") or 0):
        return GATE_STATUS_NOT_COMPUTED
    if gate_mark(rates) is not None:
        return GATE_STATUS_NO_DIVERGENCE
    return GATE_STATUS_DIVERGENCE_OBSERVED


# ---------------------------------------------------------------------------
# §8.5 cross-model decision
# ---------------------------------------------------------------------------

def model_slot(
    model_id: str,
    *,
    main_attempted_all: bool,
    stop_reason: Optional[str],
    headline_rule: Optional[str],
    rates: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """One model slot of §8.5.

    A slot is **scored** when that model's main phase attempted all 40
    registered runs of §5.5 without a stop (``main_attempted_all`` and
    ``stop_reason is None``). §8.5 lists the scored cases as "a complete main
    run, a gate mark, or a §12 label including R4": an infrastructure R4 for five
    or more missing runs (§12, §13) is a §12 label of a completed main run and is
    therefore scored, while a main run that is still running when a stop hits is
    not (§13 item 3: "a run in progress is discarded and counted as incomplete").

    ``stop_reason`` is the main phase's stop: ``None``, ``"cost_cap_reached"``
    (§13 shared cap) or ``"stop_runner"`` (the runner halted before analysis,
    e.g. a §13 configuration error such as glm-5.3 thinking content, see
    ``experiments.multi_model.guard``). Any other value raises ``ValueError``.
    A model that never started has ``main_attempted_all`` false and
    ``stop_reason`` None.

    An unscored slot's ``unscored_reason``:
    ``cost_cap_reached`` for a run cut by the shared cap, ``configuration_error``
    for a run cut by a configuration halt, ``not_run`` for a model that never
    started.

    Reading of §8.5 / §13 item 3 flagged for review: this implementation treats
    a model whose main run was cut short -- even one whose §12 verdict is R4
    ``cost_cap_reached`` -- as *unscored* rather than as a scored R4 label.
    §8.5's parenthesis ("a complete main run, a gate mark, or a §12 label
    including R4") can be read either way; the reading chosen here follows the
    following sentence of §8.5, that a shortfall of completed models is not
    evidence that the result holds only for a specific host, which is also
    §13 item 3's "counted as incomplete".

    ``reached_r1a`` is true only for a scored slot whose §12 headline rule is R1a
    and which is not gate-invalid; R1b, R2, R3, R4, ``VOID`` ("V") and a §8.4
    mark do not reach R1a (§8.5, §11).

    Returns ``{"model", "scored", "unscored_reason", "headline_rule",
    "gate_mark", "gate_status", "reached_r1a"}``.
    """
    if headline_rule is not None and headline_rule not in HEADLINE_RULES:
        raise ValueError(
            f"headline_rule {headline_rule!r} is not one of {list(HEADLINE_RULES)}"
        )
    if stop_reason not in (None, STOP_COST_CAP, STOP_RUNNER):
        raise ValueError(
            f"stop_reason {stop_reason!r} is not one of [None, {STOP_COST_CAP!r}, {STOP_RUNNER!r}]"
        )
    scored = bool(main_attempted_all) and stop_reason is None
    if scored:
        unscored_reason: Optional[str] = None
    elif stop_reason == STOP_COST_CAP:
        unscored_reason = REASON_COST_CAP
    elif stop_reason == STOP_RUNNER:
        unscored_reason = REASON_CONFIGURATION
    else:
        unscored_reason = REASON_NOT_RUN
    mark = gate_mark(rates)
    return {
        "model": model_id,
        "scored": scored,
        "unscored_reason": unscored_reason,
        "headline_rule": headline_rule,
        "gate_mark": mark,
        "gate_status": gate_status(rates),
        "reached_r1a": bool(scored and headline_rule == R1A and mark is None),
    }


def _slot_order(slots: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Check one slot per model of ``MODELS`` and return slots in ``MODELS`` order."""
    materialised = list(slots)
    if len(materialised) != len(MODELS):
        raise ValueError(
            f"expected {len(MODELS)} model slots, got {len(materialised)}"
        )
    by_model: Dict[str, Mapping[str, Any]] = {}
    for slot in materialised:
        model = slot.get("model")
        if model not in MODELS:
            raise ValueError(f"unknown model slot {model!r}; expected one of {list(MODELS)}")
        if model in by_model:
            raise ValueError(f"duplicate model slot {model!r}")
        by_model[model] = slot
    ordered = [by_model[model] for model in MODELS]
    return {"ordered": ordered, "by_model": by_model}


def cross_model_label(slots: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """§8.5 cross-model label from exactly one slot per model of ``MODELS``.

    Requires one slot per model, in any order (else ``ValueError``).

    If any slot is unscored the label is ``undetermined`` with the reason of the
    first unscored slot in ``MODELS`` run order, except that a slot that never
    ran takes the reason of the stop that closed the experiment: the first
    non-``not_run`` unscored reason if there is one, else ``infrastructure``
    (an experiment that closed without any recorded stop reason is treated as an
    infrastructure stop, §8.5).

    If all three slots are scored, at least two models reaching R1a give the
    replication label with ``models_r1a`` and ``limits_required``: §8.5 lets the
    report state replication under each of those models only if the same
    paragraph states the limits of §16. Fewer than two give ``host-specific``;
    gate-invalid models were already counted as not reaching R1a and stay in the
    denominator of three (§8.5).

    ``"pooled": False`` is always present: the three models are never pooled into
    one estimate and are never merged with experiment 3 or 4 (§8.5, §12).
    """
    ordered = _slot_order(slots)["ordered"]
    unscored = [slot for slot in ordered if not slot.get("scored")]
    n_r1a = sum(1 for slot in ordered if slot.get("reached_r1a"))
    out: Dict[str, Any] = {}
    if unscored:
        reason = unscored[0].get("unscored_reason") or REASON_INFRASTRUCTURE
        if reason == REASON_NOT_RUN:
            stops = [
                slot.get("unscored_reason")
                for slot in unscored
                if slot.get("unscored_reason") not in (None, REASON_NOT_RUN)
            ]
            reason = stops[0] if stops else REASON_INFRASTRUCTURE
        out["label"] = CROSS_UNDETERMINED
        out["reason"] = reason
    else:
        models_r1a = [slot["model"] for slot in ordered if slot.get("reached_r1a")]
        if len(models_r1a) >= 2:
            out["label"] = CROSS_REPLICATED
            out["models_r1a"] = models_r1a
            out["limits_required"] = True
        else:
            out["label"] = CROSS_HOST_SPECIFIC
    out["n_scored"] = sum(1 for slot in ordered if slot.get("scored"))
    out["n_r1a"] = n_r1a
    out["slots"] = list(slots)
    out["pooled"] = False
    return out
