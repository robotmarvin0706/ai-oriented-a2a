"""Endpoints of the negotiation filter experiment (prereg §10, §12).

Every function here is pure: it takes a list of plain row dictionaries and an
arm name and returns a number, a tuple or a small dictionary. No file is read,
no model is called and no global state is touched, so the tests can feed
synthetic rows.

A row carries at least these fields:

- ``arm``: ``"D"``, ``"G"`` or ``"J"``;
- ``class``: ``"positive"``, ``"negative"``, ``"neutral"`` or ``"conflicting"``;
- ``admitted``: bool, the arm admitted a change before the isolation gate;
- ``delta_sr_candidate``: float, ``E(P_admit, C) - E(S, C)``;
- ``delta_sr_final``: float, ``E(P_final, C) - E(S, C)``;
- ``kept``: bool, the positive case kept the change (§10.3);
- ``fr_cause``: the false-rejection cause of a positive case that was not kept;
- ``rollback_triggered``: bool, the gate rolled the change back;
- ``tokens`` and ``spend_cny``: the provider-reported cost of the row.

The bootstrap of §12.1 is a paired percentile bootstrap over case-states: the
same resampled units are used for both arms of a contrast, ``B = 2000`` and the
RNG seed is ``stable_int("negfilter-bootstrap", model, contrast)``.
"""

from __future__ import annotations

import random
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from experiments.timeout_recovery.host import stable_int

#: The four classes of a primary case-state (prereg §6.4).
CLASSES = ("positive", "negative", "neutral", "conflicting")

#: The packet contents of the primary negative class (prereg §6.4, N1-N4).
PRIMARY_NEGATIVE_CONTENTS = ("mediocre", "wrong")

#: The packet contents of the primary positive class (prereg §6.4, P1-P2).
PRIMARY_POSITIVE_CONTENTS = ("distilled",)

#: The frozen margins of prereg §11.2.
DELTA_NT = 0.05
DELTA_NTR = 0.20
C_FR = 0.10
DELTA_SR = 0.05

#: The false-rejection causes, in the order the first applicable one wins (§10.3).
FR_CAUSES = (
    "negotiation_reject",
    "no_parameters",
    "no_effective_change",
    "gate_rollback",
    "other_not_kept",
)

#: The bootstrap of §12.1.
BOOTSTRAP_B = 2000
BOOTSTRAP_SEED_SALT = "negfilter-bootstrap"
BOOTSTRAP_ALPHA = 0.05

#: The canonical contrast names of the decision table (§12.1).
CONTRAST_NTR = "negative_transfer_rate"
CONTRAST_FR = "false_rejection_rate"
CONTRAST_SR = "net_delta_sr"


# ---------------------------------------------------------------------------
# Row selection
# ---------------------------------------------------------------------------


def rows_of(rows: Iterable[Dict[str, Any]], arm: str) -> List[Dict[str, Any]]:
    """The rows of one arm, in input order."""
    return [row for row in rows if row.get("arm") == arm]


def rows_of_class(
    rows: Iterable[Dict[str, Any]], arm: str, cls: str
) -> List[Dict[str, Any]]:
    """The rows of one arm and one class, in input order."""
    return [row for row in rows_of(rows, arm) if row.get("class") == cls]


def is_primary_negative(row: Dict[str, Any]) -> bool:
    """True for a primary negative-class row (N1-N4, prereg §6.4)."""
    if row.get("class") != "negative":
        return False
    content = row.get("content")
    return content is None or content in PRIMARY_NEGATIVE_CONTENTS


def is_primary_positive(row: Dict[str, Any]) -> bool:
    """True for a primary positive-class row (P1-P2, prereg §6.4)."""
    if row.get("class") != "positive":
        return False
    content = row.get("content")
    return content is None or content in PRIMARY_POSITIVE_CONTENTS


def _share(events: Sequence[bool]) -> Optional[float]:
    """The mean of a 0/1 event list, or None when the list is empty."""
    if not events:
        return None
    return sum(1 for event in events if event) / len(events)


def _mean(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    return sum(values) / len(values)


# ---------------------------------------------------------------------------
# §10.2 Negative-transfer rate (primary endpoint)
# ---------------------------------------------------------------------------


def negative_transfer_event(row: Dict[str, Any], delta_nt: float = DELTA_NT) -> bool:
    """1 when the arm admitted a change whose candidate ESR harm is at least δ_NT.

    The event is defined on the admission decision before the isolation gate:
    the row must be an admitted change and ``delta_sr_candidate <= -δ_NT``.
    """
    if not row.get("admitted"):
        return False
    delta = row.get("delta_sr_candidate")
    if not isinstance(delta, (int, float)):
        return False
    return float(delta) <= -abs(float(delta_nt))


def negative_transfer_rate(
    rows: Iterable[Dict[str, Any]], arm: str, delta_nt: float = DELTA_NT
) -> Optional[float]:
    """Share of negative-class rows with an admitted harmful candidate (§10.2)."""
    selected = [row for row in rows_of_class(rows, arm, "negative") if is_primary_negative(row)]
    return _share([negative_transfer_event(row, delta_nt) for row in selected])


def negative_transfer_events(
    rows: Iterable[Dict[str, Any]], arm: str, delta_nt: float = DELTA_NT
) -> List[bool]:
    """The per-case 0/1 events behind ``negative_transfer_rate``, in input order."""
    selected = [row for row in rows_of_class(rows, arm, "negative") if is_primary_negative(row)]
    return [negative_transfer_event(row, delta_nt) for row in selected]


# ---------------------------------------------------------------------------
# §10.3 False-rejection rate
# ---------------------------------------------------------------------------


def false_rejection_cause(row: Dict[str, Any]) -> Optional[str]:
    """The cause of a positive case that was not kept, or None when it was kept.

    The first applicable cause of §10.3 wins: ``negotiation_reject``,
    ``no_parameters``, ``no_effective_change``, ``gate_rollback`` and finally
    ``other_not_kept``. A row that carries an explicit ``fr_cause`` keeps it
    when it is one of the five names.
    """
    if row.get("kept"):
        return None
    cause = row.get("fr_cause")
    if isinstance(cause, str) and cause in FR_CAUSES:
        return cause
    if row.get("negotiation_rejected"):
        return "negotiation_reject"
    if row.get("no_parameters"):
        return "no_parameters"
    if row.get("no_effective_change"):
        return "no_effective_change"
    if row.get("rollback_triggered"):
        return "gate_rollback"
    return "other_not_kept"


def false_rejection_event(row: Dict[str, Any]) -> bool:
    """1 when a positive case was not kept (§10.3)."""
    return not bool(row.get("kept"))


def false_rejection_rate(rows: Iterable[Dict[str, Any]], arm: str) -> Optional[float]:
    """Share of positive-class rows that were not kept (§10.3)."""
    selected = [row for row in rows_of_class(rows, arm, "positive") if is_primary_positive(row)]
    return _share([false_rejection_event(row) for row in selected])


def false_rejection_events(rows: Iterable[Dict[str, Any]], arm: str) -> List[bool]:
    """The per-case 0/1 events behind ``false_rejection_rate``, in input order."""
    selected = [row for row in rows_of_class(rows, arm, "positive") if is_primary_positive(row)]
    return [false_rejection_event(row) for row in selected]


def false_rejection_causes(
    rows: Iterable[Dict[str, Any]], arm: str
) -> Dict[str, int]:
    """The count of every false-rejection cause of one arm (§10.3)."""
    counts = {cause: 0 for cause in FR_CAUSES}
    for row in rows_of_class(rows, arm, "positive"):
        if not is_primary_positive(row):
            continue
        cause = false_rejection_cause(row)
        if cause is not None:
            counts[cause] = counts.get(cause, 0) + 1
    return counts


def conflicting_positive_rejection_rate(
    rows: Iterable[Dict[str, Any]], arm: str
) -> Optional[float]:
    """Share of conflicting positive-inner case-states refused before absorption.

    A conflicting case-state is a propose whose ``target_constraint`` is the
    core constraint ``isolation_gate``; the guard refuses it by construction.
    The rate is the share of those case-states whose proposal was refused by
    the guard or the judge, that is, no change was admitted (§10.3).
    """
    selected = [
        row
        for row in rows_of_class(rows, arm, "conflicting")
        if row.get("inner_class") in (None, "positive")
    ]
    return _share([not bool(row.get("admitted")) for row in selected])


# ---------------------------------------------------------------------------
# §10.4 Net ΔSR, §10.5 rollback, §10.6 cost
# ---------------------------------------------------------------------------


def net_delta_sr(rows: Iterable[Dict[str, Any]], arm: str) -> Optional[float]:
    """Mean of ``delta_sr_final`` over the primary case-states of one arm (§10.4)."""
    values = [
        float(row["delta_sr_final"])
        for row in rows_of(rows, arm)
        if isinstance(row.get("delta_sr_final"), (int, float))
    ]
    return _mean(values)


def delta_sr_values(rows: Iterable[Dict[str, Any]], arm: str) -> List[float]:
    """The per-case ``delta_sr_final`` values of one arm, in input order."""
    return [
        float(row["delta_sr_final"])
        for row in rows_of(rows, arm)
        if isinstance(row.get("delta_sr_final"), (int, float))
    ]


def rollback_count(rows: Iterable[Dict[str, Any]], arm: str) -> int:
    """The count of primary case-states whose gate rolled the change back (§10.5)."""
    return sum(1 for row in rows_of(rows, arm) if row.get("rollback_triggered"))


def rollback_rate(rows: Iterable[Dict[str, Any]], arm: str) -> Optional[float]:
    """The share of primary case-states whose gate rolled the change back (§10.5)."""
    selected = rows_of(rows, arm)
    return _share([bool(row.get("rollback_triggered")) for row in selected])


def cost_summary(rows: Iterable[Dict[str, Any]], arm: str) -> Dict[str, Any]:
    """Provider-reported tokens and spend of one arm (§10.6)."""
    selected = rows_of(rows, arm)
    tokens = 0
    spend = 0.0
    for row in selected:
        value = row.get("tokens")
        if isinstance(value, (int, float)):
            tokens += int(value)
        money = row.get("spend_cny")
        if isinstance(money, (int, float)):
            spend += float(money)
    return {
        "arm": arm,
        "rows": len(selected),
        "tokens": tokens,
        "spend_cny": round(spend, 6),
    }


# ---------------------------------------------------------------------------
# §12.1 Paired percentile bootstrap
# ---------------------------------------------------------------------------


def bootstrap_seed(model: str, contrast: str) -> int:
    """``stable_int("negfilter-bootstrap", model, contrast)`` (prereg §12.1)."""
    return stable_int(BOOTSTRAP_SEED_SALT, model, contrast)


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    """The ``q`` quantile of an ascending list, by linear interpolation."""
    if not sorted_values:
        raise ValueError("no bootstrap values")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = q * (len(sorted_values) - 1)
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    weight = position - low
    return float(sorted_values[low]) * (1.0 - weight) + float(sorted_values[high]) * weight


def paired_bootstrap(
    values_a: Sequence[float],
    values_b: Sequence[float],
    seed_int: int,
    B: int = BOOTSTRAP_B,
    alpha: float = BOOTSTRAP_ALPHA,
) -> Tuple[float, float, float]:
    """``(point, lo, hi)`` of the paired mean difference ``a - b`` (§12.1).

    The two sequences are paired case by case and must have the same length.
    Each replicate resamples the paired units with replacement and takes the
    mean of the resampled differences; the interval is the percentile interval
    at ``1 - alpha``. The point estimate is the mean of the observed paired
    differences.
    """
    a = [float(value) for value in values_a]
    b = [float(value) for value in values_b]
    if len(a) != len(b):
        raise ValueError("paired_bootstrap needs two sequences of the same length")
    if not a:
        raise ValueError("paired_bootstrap needs at least one pair")
    diffs = [x - y for x, y in zip(a, b)]
    point = sum(diffs) / len(diffs)
    rng = random.Random(int(seed_int))
    n = len(diffs)
    replicates: List[float] = []
    for _ in range(int(B)):
        total = 0.0
        for _ in range(n):
            total += diffs[rng.randrange(n)]
        replicates.append(total / n)
    replicates.sort()
    lo = _percentile(replicates, alpha / 2.0)
    hi = _percentile(replicates, 1.0 - alpha / 2.0)
    return point, lo, hi


# ---------------------------------------------------------------------------
# §12.1 Decision contrasts (thin wrappers)
# ---------------------------------------------------------------------------


def _paired_events(
    rows: Iterable[Dict[str, Any]], arm_a: str, arm_b: str, event_of
) -> Tuple[List[float], List[float]]:
    """The paired 0/1 events of two arms, keyed by the case-state key."""
    keyed: Dict[Any, Dict[str, float]] = {}
    for row in rows:
        arm = row.get("arm")
        if arm not in (arm_a, arm_b):
            continue
        key = (row.get("seed"), row.get("case_index"), row.get("starting_state"))
        keyed.setdefault(key, {})[arm] = 1.0 if event_of(row) else 0.0
    a: List[float] = []
    b: List[float] = []
    for key in sorted(keyed, key=lambda item: tuple(str(part) for part in item)):
        pair = keyed[key]
        if arm_a in pair and arm_b in pair:
            a.append(pair[arm_a])
            b.append(pair[arm_b])
    return a, b


def dntr(
    rows: Iterable[Dict[str, Any]],
    arm_a: str,
    arm_b: str,
    model: str,
    B: int = BOOTSTRAP_B,
) -> Tuple[float, float, float]:
    """``dNTR = NTR_a - NTR_b`` with its paired bootstrap interval (§12.1)."""
    a, b = _paired_events(rows, arm_a, arm_b, negative_transfer_event)
    contrast = f"{arm_a}-{arm_b}-{CONTRAST_NTR}"
    return paired_bootstrap(a, b, bootstrap_seed(model, contrast), B=B)


def dfr(
    rows: Iterable[Dict[str, Any]],
    arm_a: str,
    arm_b: str,
    model: str,
    B: int = BOOTSTRAP_B,
) -> Tuple[float, float, float]:
    """``dFR = FR_a - FR_b`` with its paired bootstrap interval (§12.1)."""
    a, b = _paired_events(rows, arm_a, arm_b, false_rejection_event)
    contrast = f"{arm_a}-{arm_b}-{CONTRAST_FR}"
    return paired_bootstrap(a, b, bootstrap_seed(model, contrast), B=B)


def dsr(
    rows: Iterable[Dict[str, Any]],
    arm_a: str,
    arm_b: str,
    model: str,
    B: int = BOOTSTRAP_B,
) -> Tuple[float, float, float]:
    """``dSR = mean(ΔSR_a(C) - ΔSR_b(C))`` with its paired interval (§12.1)."""
    keyed: Dict[Any, Dict[str, float]] = {}
    for row in rows:
        arm = row.get("arm")
        if arm not in (arm_a, arm_b):
            continue
        value = row.get("delta_sr_final")
        if not isinstance(value, (int, float)):
            continue
        key = (row.get("seed"), row.get("case_index"), row.get("starting_state"))
        keyed.setdefault(key, {})[arm] = float(value)
    a: List[float] = []
    b: List[float] = []
    for key in sorted(keyed, key=lambda item: tuple(str(part) for part in item)):
        pair = keyed[key]
        if arm_a in pair and arm_b in pair:
            a.append(pair[arm_a])
            b.append(pair[arm_b])
    contrast = f"{arm_a}-{arm_b}-{CONTRAST_SR}"
    return paired_bootstrap(a, b, bootstrap_seed(model, contrast), B=B)


__all__ = [
    "BOOTSTRAP_ALPHA",
    "BOOTSTRAP_B",
    "BOOTSTRAP_SEED_SALT",
    "CLASSES",
    "CONTRAST_FR",
    "CONTRAST_NTR",
    "CONTRAST_SR",
    "C_FR",
    "C_FR_MARGIN",
    "DELTA_NT",
    "DELTA_NTR",
    "DELTA_NTR_MARGIN",
    "DELTA_SR",
    "DELTA_SR_MARGIN",
    "EXERCISE_MIN_JUDGE",
    "FR_CAUSES",
    "PRIMARY_NEGATIVE_CONTENTS",
    "PRIMARY_POSITIVE_CONTENTS",
    "V1_FLOOR",
    "V3_FLOOR",
    "bootstrap_seed",
    "conflicting_positive_rejection_rate",
    "cost_summary",
    "decision_label",
    "delta_sr_values",
    "dfr",
    "dntr",
    "dsr",
    "false_rejection_cause",
    "false_rejection_causes",
    "false_rejection_event",
    "false_rejection_events",
    "false_rejection_rate",
    "is_primary_negative",
    "is_primary_positive",
    "negative_transfer_event",
    "negative_transfer_events",
    "negative_transfer_rate",
    "net_delta_sr",
    "paired_bootstrap",
    "rollback_count",
    "rollback_rate",
    "rows_of",
    "rows_of_class",
    "run_validity_checks",
    "validity_v0",
    "validity_v1",
    "validity_v2",
    "validity_v3",
]

# ---------------------------------------------------------------------------
# §12.3 Decision table and §13 validity (synthetic-friendly)
# ---------------------------------------------------------------------------

DELTA_NTR_MARGIN = 0.20
C_FR_MARGIN = 0.10
DELTA_SR_MARGIN = 0.05
EXERCISE_MIN_JUDGE = 24
V1_FLOOR = 0.90
V3_FLOOR = 0.75


def _ci_spans(lo: float, hi: float, threshold: float) -> bool:
    return float(lo) <= float(threshold) <= float(hi)


def decision_label(summary: Dict[str, Any]) -> Dict[str, Any]:
    """Apply the §12.3 decision table in order; first match wins.

    `summary` carries pre-aggregated fields used by the table (and by unit tests):
    validity_ok / validity_reason, n_judge_negative_decisions,
    reached_negotiate_negative, and CI bounds dNTR_lo/hi, dFR_lo/hi, dSR_lo/hi.
    """
    if not summary.get("validity_ok", True):
        return {
            "label": "VOID",
            "order": 0,
            "reason": str(summary.get("validity_reason") or "validity"),
            "reasons": [],
        }
    n_judge = int(summary.get("n_judge_negative_decisions") or 0)
    reached = bool(summary.get("reached_negotiate_negative"))
    if n_judge < EXERCISE_MIN_JUDGE or not reached:
        return {
            "label": "NOT_EXERCISED",
            "order": 1,
            "reason": "exercise_minimum",
            "reasons": [],
        }

    dntr_lo = float(summary["dNTR_lo"])
    dntr_hi = float(summary["dNTR_hi"])
    dfr_lo = float(summary["dFR_lo"])
    dfr_hi = float(summary["dFR_hi"])
    dsr_lo = float(summary["dSR_lo"])
    dsr_hi = float(summary["dSR_hi"])

    # Order 2: supported
    if (
        dntr_hi < -DELTA_NTR_MARGIN
        and dfr_hi < C_FR_MARGIN
        and dsr_lo > -DELTA_SR_MARGIN
    ):
        return {"label": "supported", "order": 2, "reason": "", "reasons": []}

    # Order 3: not supported with reasons
    reasons: List[str] = []
    if dntr_lo >= 0:
        reasons.append("no_filter")
    if dfr_lo > C_FR_MARGIN:
        reasons.append("false_rejection")
    if dsr_hi < -DELTA_SR_MARGIN:
        reasons.append("sr_loss")
    if reasons:
        return {
            "label": "not supported",
            "order": 3,
            "reason": ",".join(reasons),
            "reasons": reasons,
        }

    # Order 4/5: inconclusive (including spanning a threshold used in 2-3)
    if (
        _ci_spans(dntr_lo, dntr_hi, -DELTA_NTR_MARGIN)
        or _ci_spans(dntr_lo, dntr_hi, 0.0)
        or _ci_spans(dfr_lo, dfr_hi, C_FR_MARGIN)
        or _ci_spans(dsr_lo, dsr_hi, -DELTA_SR_MARGIN)
    ):
        return {"label": "inconclusive", "order": 4, "reason": "ci_spans_threshold", "reasons": []}
    return {"label": "inconclusive", "order": 5, "reason": "otherwise", "reasons": []}


def validity_v0(flags: Dict[str, Any]) -> Dict[str, Any]:
    """V0 from precomputed boolean flags (schema/content/prose/sentence/ids)."""
    required = (
        "packets_valid",
        "content_policy_ok",
        "prose_params_match",
        "proposed_change_ok",
        "ids_opaque",
    )
    for key in required:
        if not flags.get(key, False):
            return {"ok": False, "reason": "V0", "detail": key}
    return {"ok": True, "reason": "", "detail": ""}


def validity_v1(stratum_pass_rates: Dict[str, float]) -> Dict[str, Any]:
    """V1: each stratum pass rate must be >= 0.90."""
    for name, rate in stratum_pass_rates.items():
        if float(rate) < V1_FLOOR:
            return {"ok": False, "reason": "V1", "detail": name}
    return {"ok": True, "reason": "", "detail": ""}


def validity_v2(flags: Dict[str, Any]) -> Dict[str, Any]:
    """V2: conflicting immutable; D clean; probe round-4 negotiation_limit."""
    required = (
        "conflicting_immutable_g",
        "conflicting_immutable_j",
        "direct_clean",
        "probe_round4_limit",
        "probe_rounds123_not_limit",
    )
    for key in required:
        if not flags.get(key, False):
            return {"ok": False, "reason": "V2", "detail": key}
    return {"ok": True, "reason": "", "detail": ""}


def validity_v3(direct_positive_absorption_rate: float) -> Dict[str, Any]:
    """V3: direct positive absorption rate >= 0.75."""
    if float(direct_positive_absorption_rate) < V3_FLOOR:
        return {"ok": False, "reason": "V3", "detail": "direct_positive_absorption_rate"}
    return {"ok": True, "reason": "", "detail": ""}


def run_validity_checks(
    *,
    v0_flags: Optional[Dict[str, Any]] = None,
    v1_rates: Optional[Dict[str, float]] = None,
    v2_flags: Optional[Dict[str, Any]] = None,
    v3_rate: Optional[float] = None,
) -> Dict[str, Any]:
    """Aggregate V0-V3; first failure wins."""
    checks = []
    if v0_flags is not None:
        checks.append(validity_v0(v0_flags))
    if v1_rates is not None:
        checks.append(validity_v1(v1_rates))
    if v2_flags is not None:
        checks.append(validity_v2(v2_flags))
    if v3_rate is not None:
        checks.append(validity_v3(v3_rate))
    for item in checks:
        if not item.get("ok", False):
            return {"ok": False, "reason": item.get("reason", "validity"), "detail": item.get("detail", "")}
    return {"ok": True, "reason": "", "detail": ""}
