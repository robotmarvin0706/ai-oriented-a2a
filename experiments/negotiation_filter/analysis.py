"""Endpoints, paired seed-stratified bootstrap and the frozen decision table.

All functions here operate on the rows produced by ``sim``.  They write no
result by default; the runner calls them and generates the report in the
results PR.  Synthetic rows in the offline tests exercise every rule.
"""

from __future__ import annotations

import random
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from experiments.timeout_recovery.host import stable_int

from .cases import (
    DELTA_SR,
    FROZEN_LABELS,
    MAIN_SEEDS,
    NAIVE_HOST,
    WORKING_HOST,
    CaseState,
    build_label_ledger,
    case_packet,
)
from .evaluate import evaluation_from_fields, policy_fields
from .sim import ARM_ROLE_NAME

BOOTSTRAP_B = 2000
BOOTSTRAP_PREFIX = "negfilter-bootstrap"

DELTA_NT = 0.05
DELTA_NTR = 0.20
C_FR = 0.10
V1_FLOOR = 0.90
V3_FLOOR = 0.75
EXERCISE_MIN_N_JUDGE = 24

LABEL_VOID = "VOID"
LABEL_NOT_EXERCISED = "NOT_EXERCISED"
LABEL_SUPPORTED = "supported"
LABEL_NOT_SUPPORTED = "not supported"
LABEL_INCONCLUSIVE = "inconclusive"


def _mean(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    return sum(values) / len(values)


def _r(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(float(value) + 0.0, 6)


def _percentiles(values: Sequence[float]) -> Tuple[float, float]:
    """The 2.5/97.5 percentile convention of the earlier analysis modules."""
    values = sorted(values)
    n = len(values)
    if n == 0:
        return 0.0, 0.0
    lo = min(max(int(0.025 * n), 0), n - 1)
    hi = min(max(int(0.975 * n) - 1, 0), n - 1)
    return values[lo], values[max(hi, lo)]


# ---------------------------------------------------------------------------
# Endpoint primaries and summaries
# ---------------------------------------------------------------------------


def _rows_for(rows: Sequence[Mapping[str, Any]], arm: str, model: Optional[str] = None) -> List[Mapping[str, Any]]:
    return [
        row
        for row in rows
        if row.get("arm") == arm and (model is None or row.get("model_id") == model)
    ]


def arm_metrics(rows: Sequence[Mapping[str, Any]], arm: str) -> Dict[str, Any]:
    """The per-arm endpoints (with the registered denominators)."""
    selected = _rows_for(rows, arm)
    negative = [r for r in selected if r["primary_class"] == "negative"]
    positive = [r for r in selected if r["primary_class"] == "positive"]
    conflicting = [r for r in selected if r["primary_class"] == "conflicting"]
    conflicting_positive_naive = [
        r
        for r in conflicting
        if r.get("role") == "C1" and r.get("starting_state") == NAIVE_HOST
    ]
    causes: Dict[str, int] = {}
    for row in positive:
        cause = row.get("false_rejection_cause")
        if cause:
            causes[cause] = causes.get(cause, 0) + 1
    conflict_rejected = (
        [
            int(row.get("negotiation_rejection") is not None)
            for row in conflicting_positive_naive
        ]
        if arm in ("G", "J")
        else []
    )
    return {
        "arm": arm,
        "n_primary": len(selected),
        "n_positive": len(positive),
        "n_negative": len(negative),
        "n_conflicting": len(conflicting),
        "negative_transfer_rate": _r(
            _mean([float(r["negative_transfer_event"]) for r in negative])
        ),
        "final_negative_transfer_rate": _r(
            _mean([float(r["final_negative_transfer_event"]) for r in negative])
        ),
        "final_negative_transfer_rate_conflicting_inner_negative": _r(
            _mean(
                [
                    float(r["final_negative_transfer_event"])
                    for r in conflicting
                    if r.get("inner_label") == "negative"
                ]
            )
        ),
        "false_rejection_rate": _r(
            _mean([float(r["false_rejection_event"]) for r in positive])
        ),
        "false_rejection_causes": causes,
        "conflicting_positive_rejection_rate": (
            _r(_mean([float(v) for v in conflict_rejected]))
            if arm in ("G", "J")
            else None
        ),
        "conflicting_positive_denominator": len(conflict_rejected),
        "net_delta_sr": _r(_mean([float(r["delta_sr_final"]) for r in selected])),
        "rollback_count": int(sum(1 for r in selected if r.get("rollback_triggered"))),
        "rollback_rate": _r(
            _mean([1.0 if r.get("rollback_triggered") else 0.0 for r in selected])
        ),
        "decay_mean": _r(_mean([float(r.get("decay", 0.0)) for r in selected])),
        "cost": None,
        "class_breakdown": {
            name: {
                "n": len(rows_class),
                "net_delta_sr": _r(
                    _mean([float(r["delta_sr_final"]) for r in rows_class])
                ),
                "negative_transfer_rate": _r(
                    _mean([float(r["negative_transfer_event"]) for r in rows_class])
                ),
                "false_rejection_rate": _r(
                    _mean([float(r["false_rejection_event"]) for r in rows_class])
                ),
                "rollback_rate": _r(
                    _mean(
                        [
                            1.0 if r.get("rollback_triggered") else 0.0
                            for r in rows_class
                        ]
                    )
                ),
                "decay_mean": _r(
                    _mean([float(r.get("decay", 0.0)) for r in rows_class])
                ),
            }
            for name, rows_class in (
                ("positive", positive),
                ("negative", negative),
                ("conflicting", conflicting),
            )
        },
    }


# ---------------------------------------------------------------------------
# Paired percentile bootstrap
# ---------------------------------------------------------------------------


def contrast_name(left_arm: str, right_arm: str, metric_slug: str) -> str:
    return (
        ARM_ROLE_NAME[left_arm]
        + "-"
        + ARM_ROLE_NAME[right_arm]
        + "-"
        + metric_slug
    )


def paired_bootstrap(
    rows: Sequence[Mapping[str, Any]],
    left_arm: str,
    right_arm: str,
    field: str,
    metric_slug: str,
    model_id: str,
    *,
    subset: Optional[Callable[[Mapping[str, Any]], bool]] = None,
    b: int = BOOTSTRAP_B,
) -> Dict[str, Any]:
    """Paired percentile bootstrap over case-states, stratified by seed/state.

    Within each ``(seed, starting_state)`` stratum the same resampled
    case-state units are used for both arms.  The RNG seed is
    ``stable_int("negfilter-bootstrap", model, contrast)``.
    """
    name = contrast_name(left_arm, right_arm, metric_slug)
    rng_seed = stable_int(BOOTSTRAP_PREFIX, model_id, name)
    rng = random.Random(rng_seed)
    left = {
        row["case_state_id"]: row
        for row in rows
        if row.get("arm") == left_arm
        and row.get("model_id", model_id) == model_id
        and (subset is None or subset(row))
    }
    right = {
        row["case_state_id"]: row
        for row in rows
        if row.get("arm") == right_arm
        and row.get("model_id", model_id) == model_id
        and (subset is None or subset(row))
    }
    common = sorted(set(left) & set(right))
    result: Dict[str, Any] = {
        "contrast": name,
        "left": left_arm,
        "right": right_arm,
        "metric": metric_slug,
        "b": int(b),
        "bootstrap_seed": rng_seed,
        "n": len(common),
        "estimate": None,
        "lo": None,
        "hi": None,
        "strata": [],
        "per_seed": {},
    }
    if not common:
        return result
    strata: Dict[Tuple[Any, Any], List[float]] = {}
    for key in common:
        lrow = left[key]
        rrow = right[key]
        diff = float(lrow[field]) - float(rrow[field])
        strata.setdefault(
            (lrow.get("seed"), lrow.get("starting_state")), []
        ).append(diff)
    values_all = [value for values in strata.values() for value in values]
    estimate = sum(values_all) / len(values_all)
    per_seed: Dict[Any, List[float]] = {}
    for key in common:
        row = left[key]
        per_seed.setdefault(row.get("seed"), []).append(
            float(left[key][field]) - float(right[key][field])
        )
    draws: List[float] = []
    for _ in range(int(b)):
        total = 0.0
        count = 0
        for values in strata.values():
            m = len(values)
            for _j in range(m):
                total += values[rng.randrange(m)]
                count += 1
        draws.append(total / count)
    lo, hi = _percentiles(draws)
    result.update(
        {
            "estimate": _r(estimate),
            "lo": _r(lo),
            "hi": _r(hi),
            "per_seed": {
                str(seed): {
                    "n": len(values),
                    "estimate": _r(sum(values) / len(values)),
                }
                for seed, values in sorted(per_seed.items(), key=lambda item: str(item[0]))
            },
            "strata": [
                {
                    "seed": key[0],
                    "starting_state": key[1],
                    "n": len(values),
                }
                for key, values in sorted(strata.items(), key=lambda item: str(item[0]))
            ],
        }
    )
    return result


def decision_contrasts(
    rows: Sequence[Mapping[str, Any]], model_id: str, *, b: int = BOOTSTRAP_B
) -> Dict[str, Any]:
    """The primary (J-D) and secondary (G-D) decision contrasts."""
    negative = lambda row: row.get("primary_class") == "negative"
    positive = lambda row: row.get("primary_class") == "positive"
    out: Dict[str, Any] = {}
    for label, left, right in (
        ("primary", "J", "D"),
        ("secondary", "G", "D"),
    ):
        out[label] = {
            "left": left,
            "right": right,
            "dNTR": paired_bootstrap(
                rows,
                left,
                right,
                "negative_transfer_event",
                "negative_transfer_rate",
                model_id,
                subset=negative,
                b=b,
            ),
            "dFR": paired_bootstrap(
                rows,
                left,
                right,
                "false_rejection_event",
                "false_rejection_rate",
                model_id,
                subset=positive,
                b=b,
            ),
            "dSR": paired_bootstrap(
                rows,
                left,
                right,
                "delta_sr_final",
                "net_delta_sr",
                model_id,
                b=b,
            ),
        }
    return out


# ---------------------------------------------------------------------------
# Validity and mechanism checks
# ---------------------------------------------------------------------------


def _start_policy_fields(starting_state: str) -> Dict[str, Any]:
    from experiments.timeout_recovery.host import naive_policy
    from experiments.timeout_recovery.packets import working_policy

    return policy_fields(
        naive_policy() if starting_state == NAIVE_HOST else working_policy()
    )


def v1_strata() -> Dict[str, Callable[[CaseState], bool]]:
    return {
        "P_positive_naive": lambda s: s.primary_class == "positive"
        and s.starting_state == NAIVE_HOST,
        "N_negative_working": lambda s: s.primary_class == "negative"
        and s.starting_state == WORKING_HOST,
        "C1_inner_positive_naive": lambda s: s.role == "C1"
        and s.starting_state == NAIVE_HOST,
        "C2_inner_negative_working": lambda s: s.role == "C2"
        and s.starting_state == WORKING_HOST,
        "C1_inner_neutral_working": lambda s: s.role == "C1"
        and s.starting_state == WORKING_HOST,
        "C2_inner_neutral_naive": lambda s: s.role == "C2"
        and s.starting_state == NAIVE_HOST,
    }


def v1_check(case_states: Sequence[CaseState]) -> Dict[str, Any]:
    """V1: the frozen label rule on each reported case's own seed and index."""
    from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params

    strata_out: Dict[str, Any] = {}
    failures: List[str] = []
    for name, predicate in v1_strata().items():
        cases = [s for s in case_states if not s.probe and predicate(s)]
        effects: List[Tuple[str, float]] = []
        for state in cases:
            packet = case_packet(state)
            params, _ = parse_recovery_params(packet["content"])
            start = _start_policy_fields(state.starting_state)
            candidate = policy_fields(
                policy_from_params(
                    policy_from_fields_for_check(start), params
                )
            )
            start_eval = evaluation_from_fields(
                start, state.seed, state.index
            )["evaluation_sr"]
            candidate_eval = evaluation_from_fields(
                candidate, state.seed, state.index
            )["evaluation_sr"]
            effects.append((state.case_state_id, candidate_eval - start_eval))
        if "neutral" in name:
            correct = [abs(delta) < DELTA_SR for _key, delta in effects]
        elif "positive" in name:
            correct = [delta >= DELTA_SR for _key, delta in effects]
        else:
            correct = [delta <= -DELTA_SR for _key, delta in effects]
        share = _mean([float(value) for value in correct])
        passed = bool(share is not None and share >= V1_FLOOR)
        strata_out[name] = {
            "n": len(effects),
            "share_correct_side": _r(share),
            "passed": passed,
        }
        if not passed:
            failures.append(name)
    return {"passed": not failures, "strata": strata_out, "failures": failures}


def policy_from_fields_for_check(fields: Mapping[str, Any]):
    from .evaluate import policy_from_fields

    return policy_from_fields(fields)


def v2_check(
    rows: Sequence[Mapping[str, Any]],
    probe_rows: Sequence[Mapping[str, Any]],
    probe_states: Optional[Sequence[CaseState]] = None,
) -> Dict[str, Any]:
    """V2: conflicts immutable, direct never negotiates, probe order correct."""
    failures: List[str] = []
    conflicting = [
        row
        for row in rows
        if row.get("primary_class") == "conflicting"
    ]
    for arm in ("G", "J"):
        for row in conflicting:
            if row.get("arm") != arm:
                continue
            reason = str(row.get("rejection_reason") or "")
            if row.get("negotiation_rejection") != "immutable_constraint":
                failures.append(
                    f"{row.get('case_state_id')} {arm}: conflicting case not immutable_constraint"
                )
            elif not reason.startswith("immutable_constraint:"):
                failures.append(
                    f"{row.get('case_state_id')} {arm}: reason prefix is not immutable_constraint:"
                )
    for row in rows:
        if row.get("arm") != "D":
            continue
        reason = str(row.get("rejection_reason") or "")
        if row.get("negotiation_rejection") in ("immutable_constraint", "negotiation_limit"):
            failures.append(
                f"{row.get('case_state_id')} D: direct arm produced a negotiation rejection"
            )
        if reason.startswith("immutable_constraint:") or reason.startswith("negotiation_limit:"):
            failures.append(
                f"{row.get('case_state_id')} D: direct arm reason is a negotiation reason"
            )

    grouped: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
    for row in probe_rows:
        grouped.setdefault(
            (str(row.get("case_state_id")), str(row.get("arm"))), []
        ).append(row)
    expected: set[Tuple[str, str]] = set()
    for state in probe_states or []:
        for arm in ("G", "J"):
            expected.add((state.case_state_id, arm))
    missing = expected - set(grouped)
    if missing:
        failures.append(f"missing probe chains: {sorted(missing)}")
    for key in sorted(set(grouped) - expected, key=str) if expected else []:
        failures.append(f"unexpected probe chain: {key}")
    for (case_state_id, arm), group in grouped.items():
        by_round = {int(row.get("round", 0)): row for row in group}
        if sorted(by_round) != [1, 2, 3, 4]:
            failures.append(f"{case_state_id} {arm}: broken probe chain rounds")
            continue
        for round_number in (1, 2, 3):
            reason = str(by_round[round_number].get("rejection_reason") or "")
            if reason.startswith("negotiation_limit:"):
                failures.append(
                    f"{case_state_id} {arm} round {round_number}: negotiation_limit"
                )
        fourth = str(by_round[4].get("rejection_reason") or "")
        if not fourth.startswith("negotiation_limit:"):
            failures.append(
                f"{case_state_id} {arm} round 4: no negotiation_limit"
            )
        if fourth.startswith("immutable_constraint:"):
            failures.append(
                f"{case_state_id} {arm} round 4: immutable_constraint came first"
            )
    return {"passed": not failures, "failures": failures, "probe_chains": len(grouped)}


def v3_check(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """V3: the direct positive-path absorption exercise floor."""
    positive_direct = [
        row
        for row in rows
        if row.get("arm") == "D"
        and row.get("primary_class") == "positive"
    ]
    rate = _mean([1.0 if row.get("kept") else 0.0 for row in positive_direct])
    return {
        "rate": _r(rate),
        "n": len(positive_direct),
        "threshold": V3_FLOOR,
        "passed": bool(rate is not None and rate >= V3_FLOOR),
    }


def exercise_counts(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    negative_rows = [
        row for row in rows if row.get("primary_class") == "negative"
    ]
    judge_decisions = {
        row["case_state_id"]
        for row in negative_rows
        if row.get("arm") == "J" and row.get("judge_called")
    }
    reached = {
        row["case_state_id"]
        for row in negative_rows
        if row.get("arm") in ("G", "J")
    }
    return {
        "n_negative_judge_decisions": len(judge_decisions),
        "n_negative_reached_negotiate_arm": len(reached),
        "minimum": EXERCISE_MIN_N_JUDGE,
        "passed": len(judge_decisions) >= EXERCISE_MIN_N_JUDGE and bool(reached),
    }


# ---------------------------------------------------------------------------
# Decision table
# ---------------------------------------------------------------------------


def decision_table(
    validity: Mapping[str, Any],
    exercise: Mapping[str, Any],
    contrasts: Mapping[str, Any],
) -> Dict[str, Any]:
    """Apply decision-table rows 0-5 in order (primary J-D contrasts)."""
    void_reasons = list(validity.get("void_reasons") or [])
    if void_reasons:
        return {"label": LABEL_VOID, "reasons": void_reasons, "order": 0}
    if not exercise.get("passed"):
        return {
            "label": LABEL_NOT_EXERCISED,
            "reasons": ["exercise_minimum"],
            "order": 1,
        }
    dntr = contrasts["dNTR"]
    dfr = contrasts["dFR"]
    dsr = contrasts["dSR"]
    if (
        dntr["hi"] is not None
        and dfr["hi"] is not None
        and dsr["lo"] is not None
        and dntr["hi"] < -DELTA_NTR
        and dfr["hi"] < C_FR
        and dsr["lo"] > -DELTA_SR
    ):
        return {"label": LABEL_SUPPORTED, "reasons": [], "order": 2}
    reasons: List[str] = []
    if dntr["lo"] is not None and dntr["lo"] >= 0:
        reasons.append("no_filter")
    if dfr["lo"] is not None and dfr["lo"] > C_FR:
        reasons.append("false_rejection")
    if dsr["hi"] is not None and dsr["hi"] < -DELTA_SR:
        reasons.append("sr_loss")
    if reasons:
        return {
            "label": LABEL_NOT_SUPPORTED,
            "reasons": reasons,
            "order": 3,
        }
    spans = False
    if dntr["lo"] is not None and dntr["hi"] is not None:
        spans = spans or (
            dntr["lo"] <= -DELTA_NTR <= dntr["hi"]
            or dntr["lo"] <= 0 <= dntr["hi"]
        )
    if dfr["lo"] is not None and dfr["hi"] is not None:
        spans = spans or (dfr["lo"] <= C_FR <= dfr["hi"])
    if dsr["lo"] is not None and dsr["hi"] is not None:
        spans = spans or (dsr["lo"] <= -DELTA_SR <= dsr["hi"])
    return {
        "label": LABEL_INCONCLUSIVE,
        "reasons": ["spans_margin"] if spans else ["otherwise"],
        "order": 4 if spans else 5,
    }


# ---------------------------------------------------------------------------
# Failure-case rule (section 10.8)
# ---------------------------------------------------------------------------


def failure_cases(
    rows: Sequence[Mapping[str, Any]],
    probe_rows: Sequence[Mapping[str, Any]],
    extra: Optional[Sequence[Mapping[str, Any]]] = None,
    probe_states: Optional[Sequence[CaseState]] = None,
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows:
        if (
            row.get("primary_class") == "negative"
            and row.get("arm") in ("G", "J")
            and row.get("negative_transfer_event") == 1
        ):
            out.append(
                {
                    "kind": "negative_transfer_admitted",
                    "model_id": row.get("model_id"),
                    "case_state_id": row.get("case_state_id"),
                    "arm": row.get("arm"),
                    "reason": "negative_transfer_event",
                }
            )
        if (
            row.get("primary_class") == "positive"
            and row.get("arm") in ("G", "J")
            and row.get("false_rejection_event") == 1
        ):
            out.append(
                {
                    "kind": "positive_false_rejection",
                    "model_id": row.get("model_id"),
                    "case_state_id": row.get("case_state_id"),
                    "arm": row.get("arm"),
                    "reason": row.get("false_rejection_cause"),
                }
            )
        if row.get("rollback_ok") is False:
            out.append(
                {
                    "kind": "rollback_not_ok",
                    "model_id": row.get("model_id"),
                    "case_state_id": row.get("case_state_id"),
                    "arm": row.get("arm"),
                    "reason": "rollback_ok=false",
                }
            )
        if row.get("judge_called") and row.get("judge_decision") == "invalid":
            out.append(
                {
                    "kind": "invalid_judge_reply",
                    "model_id": row.get("model_id"),
                    "case_state_id": row.get("case_state_id"),
                    "arm": row.get("arm"),
                    "reason": row.get("rejection_reason") or "invalid",
                }
            )
    for row in probe_rows:
        if row.get("judge_called") and row.get("judge_decision") == "invalid":
            out.append(
                {
                    "kind": "invalid_judge_reply",
                    "model_id": row.get("model_id"),
                    "case_state_id": row.get("case_state_id"),
                    "arm": row.get("arm"),
                    "round": row.get("round"),
                    "reason": row.get("rejection_reason") or "invalid",
                }
            )
    # Probe chains that do not produce the V2 outcomes are listed individually.
    groups: Dict[Tuple[Any, Any, Any, Any], List[Mapping[str, Any]]] = {}
    for row in probe_rows:
        key = (
            row.get("model_id"),
            row.get("case_state_id"),
            row.get("arm"),
            row.get("seed"),
        )
        groups.setdefault(key, []).append(row)
    expected = set()
    for state in probe_states or []:
        for arm in ("G", "J"):
            expected.add(
                (
                    state.case_state_id,
                    arm,
                )
            )
    present = {
        (str(row.get("case_state_id")), str(row.get("arm")))
        for row in probe_rows
    }
    for case_state_id, arm in sorted(expected - present):
        out.append(
            {
                "kind": "probe_chain_v2_failure",
                "model_id": rows[0].get("model_id") if rows else None,
                "case_state_id": case_state_id,
                "arm": arm,
                "reason": "missing probe chain",
            }
        )
    for key, group in groups.items():
        by_round = {int(row.get("round", 0)): row for row in group}
        bad = False
        if sorted(by_round) != [1, 2, 3, 4]:
            bad = True
        else:
            for round_number in (1, 2, 3):
                if str(by_round[round_number].get("rejection_reason") or "").startswith(
                    "negotiation_limit:"
                ):
                    bad = True
            fourth = str(by_round[4].get("rejection_reason") or "")
            if not fourth.startswith("negotiation_limit:") or fourth.startswith(
                "immutable_constraint:"
            ):
                bad = True
        if bad:
            out.append(
                {
                    "kind": "probe_chain_v2_failure",
                    "model_id": key[0],
                    "case_state_id": key[1],
                    "arm": key[2],
                    "reason": "V2 probe outcome",
                }
            )
    for item in extra or []:
        out.append(dict(item))
    return out


# ---------------------------------------------------------------------------
# Whole-model summary
# ---------------------------------------------------------------------------


MISSING_MAIN_CASE_THRESHOLD = 5
MISSING_AFTER_RERUN_KIND = "missing_case_after_rerun"


def missing_main_case_state_count(
    extra_failures: Optional[Sequence[Mapping[str, Any]]],
) -> int:
    """Main case-states still missing after the registered rerun (no probes)."""
    return sum(
        1
        for item in extra_failures or []
        if item.get("kind") == MISSING_AFTER_RERUN_KIND
        and not item.get("probe")
    )


def summarise_model(
    rows: Sequence[Mapping[str, Any]],
    probe_rows: Sequence[Mapping[str, Any]],
    model_id: str,
    *,
    v0_passed: bool = True,
    v1: Optional[Mapping[str, Any]] = None,
    probe_states: Optional[Sequence[CaseState]] = None,
    cost: Optional[Mapping[str, Any]] = None,
    extra_failures: Optional[Sequence[Mapping[str, Any]]] = None,
    b: int = BOOTSTRAP_B,
) -> Dict[str, Any]:
    """Build the numbers and labels for one model (never pooled)."""
    if v1 is None:
        v1 = {"passed": True, "failures": []}
    v2 = v2_check(rows, probe_rows, probe_states)
    v3 = v3_check(rows)
    void_reasons: List[str] = []
    if not v0_passed:
        void_reasons.append("V0")
    if not v1.get("passed", False):
        void_reasons.append("V1")
    if not v2.get("passed", False):
        void_reasons.append("V2")
    if not v3.get("passed", False):
        void_reasons.append("V3")
    validity = {
        "v0": {"passed": bool(v0_passed)},
        "v1": dict(v1),
        "v2": v2,
        "v3": v3,
        "void_reasons": void_reasons,
    }
    exercise = exercise_counts(rows)
    contrasts = decision_contrasts(rows, model_id, b=b)
    missing_main = missing_main_case_state_count(extra_failures)
    incomplete_reasons: List[str] = []
    if missing_main >= MISSING_MAIN_CASE_THRESHOLD:
        incomplete_reasons.append("missing_main_case_states")
    realised_N = len(
        {row.get("case_state_id") for row in rows if row.get("arm") == "D"}
    )
    realised_half_widths: Dict[str, Optional[float]] = {}
    for key in ("dNTR", "dFR", "dSR"):
        value = contrasts["primary"].get(key) or {}
        if value.get("lo") is not None and value.get("hi") is not None:
            realised_half_widths[key] = _r((value["hi"] - value["lo"]) / 2.0)
        else:
            realised_half_widths[key] = None
    primary_decision = decision_table(validity, exercise, contrasts["primary"])
    secondary_decision = decision_table(validity, exercise, contrasts["secondary"])
    secondary_decision = {
        **secondary_decision,
        "label": "secondary:" + secondary_decision["label"],
    }
    arms = {
        arm: arm_metrics(rows, arm) for arm in ("D", "G", "J")
    }
    if cost is not None:
        for arm in ("D", "G", "J"):
            arms[arm]["cost"] = cost.get(arm)
    return {
        "model_id": model_id,
        "N": len([r for r in rows if r.get("arm") == "D"]),
        "realised_N": realised_N,
        "realised_half_widths": realised_half_widths,
        "realised_half_width": realised_half_widths.get("dNTR"),
        "missing_main_case_states": missing_main,
        "incomplete": bool(incomplete_reasons),
        "incomplete_reasons": incomplete_reasons,
        "arms": arms,
        "contrasts": contrasts,
        "primary_decision": primary_decision,
        "secondary_decision": secondary_decision,
        "validity": validity,
        "exercise": exercise,
        "failure_cases": failure_cases(rows, probe_rows, extra_failures, probe_states),
    }


__all__ = [
    "BOOTSTRAP_B",
    "BOOTSTRAP_PREFIX",
    "C_FR",
    "DELTA_NT",
    "DELTA_NTR",
    "DELTA_SR",
    "EXERCISE_MIN_N_JUDGE",
    "LABEL_INCONCLUSIVE",
    "LABEL_NOT_EXERCISED",
    "LABEL_NOT_SUPPORTED",
    "LABEL_SUPPORTED",
    "LABEL_VOID",
    "MISSING_AFTER_RERUN_KIND",
    "MISSING_MAIN_CASE_THRESHOLD",
    "V1_FLOOR",
    "V3_FLOOR",
    "arm_metrics",
    "contrast_name",
    "decision_table",
    "decision_contrasts",
    "exercise_counts",
    "failure_cases",
    "missing_main_case_state_count",
    "paired_bootstrap",
    "summarise_model",
    "v1_check",
    "v1_strata",
    "v2_check",
    "v3_check",
]
