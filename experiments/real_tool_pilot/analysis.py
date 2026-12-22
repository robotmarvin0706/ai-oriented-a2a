"""Endpoints, paired seed-stratified bootstrap, validity gates and the decision.

Everything here operates on the raw row records the runner writes.  No result
is stored in this module; the runner calls it and generates the report.

Frozen rules (pre-registration 7, 9, 10, 11):

- every endpoint is computed on the same paired task cells ``(seed, index)``;
- the point estimate and a 95% paired percentile bootstrap interval are
  reported by seed and pooled over seeds, with the seed as a stratum;
- ``B = 2000`` resamples and the same resample draws for every arm and every
  contrast of a phase (the draws are derived from the frozen bootstrap seed of
  the phase, not from the contrast);
- a rate has its N next to it; no p-values are computed;
- the decision labels are only ``positive pilot signal``,
  ``signal with gate failure``, ``no positive signal`` and ``VOID``.
"""

from __future__ import annotations

import random
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .host import bootstrap_seed

#: Number of bootstrap resamples (pre-registration 7).
BOOTSTRAP_B = 2000

#: Non-inferiority margin of the primary success endpoint (pre-registration 7.1).
NON_INFERIORITY_MARGIN = -0.05

#: Cost gate: upper 95% bound of ``R_T`` at most this value (pre-registration 7.2).
COST_GATE_UPPER = 1.10

#: Harm gate: upper 95% bound of ``H_X`` and of ``H_X - H_N`` (pre-registration 7.3).
HARM_GATE_UPPER = 0.05

#: V1: at least this many N-arm tasks record a real lock error (pre-registration 10).
V1_MIN_LOCK_ERROR_TASKS = 16

#: V1: at least this many N-arm tasks per seed record a real lock error.
V1_MIN_LOCK_ERROR_TASKS_PER_SEED = 1

#: The four decision labels of pre-registration 9.
LABEL_POSITIVE = "positive pilot signal"
LABEL_GATE_FAILURE = "signal with gate failure"
LABEL_NO_SIGNAL = "no positive signal"
LABEL_VOID = "VOID"

DECISION_LABELS = (LABEL_POSITIVE, LABEL_GATE_FAILURE, LABEL_NO_SIGNAL, LABEL_VOID)

#: The two arms of the main contrast (pre-registration 5.1).
ARM_N = "N"
ARM_X = "X"
ARM_NAMES = {ARM_N: "no_exchange", ARM_X: "exchange"}

#: The two arms of the expiry stream (pre-registration 11).
ARM_C = "C"
ARM_E = "E"
EXPIRY_ARM_NAMES = {ARM_C: "expiry_cleanup_off", ARM_E: "expiry_cleanup_on"}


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
# Paired cells and the shared resample draws
# ---------------------------------------------------------------------------


def cell_key(row: Mapping[str, Any]) -> Tuple[int, int]:
    return (int(row["seed"]), int(row["index"]))


def paired_cells(
    rows: Sequence[Mapping[str, Any]], left_arm: str, right_arm: str
) -> List[Tuple[int, int]]:
    """The paired ``(seed, index)`` cells present in both arms, sorted."""
    left = {cell_key(r) for r in rows if r.get("arm") == left_arm}
    right = {cell_key(r) for r in rows if r.get("arm") == right_arm}
    return sorted(left & right)


def resample_draws(
    cells: Sequence[Tuple[int, int]], *, phase: str, b: int = BOOTSTRAP_B
) -> List[List[Tuple[int, int]]]:
    """The frozen resample draws of a phase, stratified by seed.

    The draws depend only on the phase and the paired cells, never on the arm
    or the contrast, so every arm and every contrast of a phase uses the same
    resample draws (pre-registration 7).  Within each seed stratum the same
    number of cells is drawn with replacement.
    """
    strata: Dict[int, List[Tuple[int, int]]] = {}
    for seed, index in cells:
        strata.setdefault(int(seed), []).append((int(seed), int(index)))
    ordered = [strata[seed] for seed in sorted(strata)]
    rng = random.Random(bootstrap_seed(phase, "shared-resamples"))
    draws: List[List[Tuple[int, int]]] = []
    for _ in range(int(b)):
        draw: List[Tuple[int, int]] = []
        for values in ordered:
            m = len(values)
            for _j in range(m):
                draw.append(values[rng.randrange(m)])
        draws.append(draw)
    return draws


def _cell_values(
    rows: Sequence[Mapping[str, Any]], arm: str, field: str
) -> Dict[Tuple[int, int], float]:
    out: Dict[Tuple[int, int], float] = {}
    for row in rows:
        if row.get("arm") != arm:
            continue
        value = row.get(field)
        if value is None:
            continue
        out[cell_key(row)] = float(value)
    return out


def _seed_bootstrap(
    values: Mapping[Tuple[int, int], float],
    draws: Sequence[Sequence[Tuple[int, int]]],
    seed: int,
) -> List[float]:
    """The bootstrap replicates of one seed stratum from the shared draws.

    The draws of a phase are stratified by seed, so the cells of one seed in a
    draw are that seed's own resample.  Restricting the shared draws to the
    cells of one seed therefore gives the per-seed interval of pre-registration
    7 without a second set of resample draws.
    """
    cells = {c: v for c, v in values.items() if int(c[0]) == int(seed)}
    boot: List[float] = []
    for draw in draws:
        picked = [cells[c] for c in draw if c in cells]
        if picked:
            boot.append(sum(picked) / len(picked))
    return boot


def _per_seed_interval(
    values: Mapping[Tuple[int, int], float],
    draws: Sequence[Sequence[Tuple[int, int]]],
    seed: int,
) -> Tuple[Optional[float], Optional[float]]:
    boot = _seed_bootstrap(values, draws, seed)
    if not boot:
        return None, None
    lo, hi = _percentiles(boot)
    return lo, hi


def paired_difference(
    rows: Sequence[Mapping[str, Any]],
    left_arm: str,
    right_arm: str,
    field: str,
    *,
    phase: str,
    draws: Optional[Sequence[Sequence[Tuple[int, int]]]] = None,
    b: int = BOOTSTRAP_B,
) -> Dict[str, Any]:
    """Paired difference ``left - right`` of one field with a 95% bootstrap CI."""
    cells = paired_cells(rows, left_arm, right_arm)
    left = _cell_values(rows, left_arm, field)
    right = _cell_values(rows, right_arm, field)
    cells = [c for c in cells if c in left and c in right]
    result: Dict[str, Any] = {
        "contrast": f"{left_arm}-{right_arm}",
        "field": field,
        "b": int(b),
        "n": len(cells),
        "estimate": None,
        "lo": None,
        "hi": None,
        "per_seed": {},
    }
    if not cells:
        return result
    diffs = {c: left[c] - right[c] for c in cells}
    estimate = sum(diffs.values()) / len(diffs)
    if draws is None:
        draws = resample_draws(cells, phase=phase, b=b)
    boot: List[float] = []
    for draw in draws:
        values = [diffs[c] for c in draw if c in diffs]
        if values:
            boot.append(sum(values) / len(values))
    lo, hi = _percentiles(boot)
    per_seed: Dict[int, List[float]] = {}
    for (seed, _index), value in diffs.items():
        per_seed.setdefault(seed, []).append(value)
    per_seed_out: Dict[str, Dict[str, Any]] = {}
    for seed, values in sorted(per_seed.items()):
        seed_lo, seed_hi = _per_seed_interval(diffs, draws, seed)
        per_seed_out[str(seed)] = {
            "n": len(values),
            "estimate": _r(sum(values) / len(values)),
            "lo": _r(seed_lo),
            "hi": _r(seed_hi),
        }
    result.update(
        {
            "estimate": _r(estimate),
            "lo": _r(lo),
            "hi": _r(hi),
            "per_seed": per_seed_out,
        }
    )
    return result


def arm_mean(
    rows: Sequence[Mapping[str, Any]],
    arm: str,
    field: str,
    *,
    phase: str,
    draws: Optional[Sequence[Sequence[Tuple[int, int]]]] = None,
    b: int = BOOTSTRAP_B,
    contrast: Optional[str] = None,
) -> Dict[str, Any]:
    """The mean of one field in one arm alone, with a 95% bootstrap CI.

    This is the ``H_X`` endpoint of pre-registration 7.3: the mean ``harm_i``
    of the X arm alone, not a difference between the arms.  The interval uses
    the shared resample draws of the phase restricted to the cells of that arm,
    so it is the same draw set as every other endpoint of the phase.
    """
    values = _cell_values(rows, arm, field)
    cells = sorted(values)
    result: Dict[str, Any] = {
        "contrast": contrast or arm,
        "field": field,
        "arm": arm,
        "b": int(b),
        "n": len(cells),
        "estimate": None,
        "lo": None,
        "hi": None,
        "per_seed": {},
    }
    if not cells:
        return result
    estimate = sum(values[c] for c in cells) / len(cells)
    if draws is None:
        draws = resample_draws(cells, phase=phase, b=b)
    boot: List[float] = []
    for draw in draws:
        picked = [values[c] for c in draw if c in values]
        if picked:
            boot.append(sum(picked) / len(picked))
    lo, hi = _percentiles(boot)
    per_seed: Dict[int, List[float]] = {}
    for (seed, _index), value in values.items():
        per_seed.setdefault(seed, []).append(value)
    per_seed_out: Dict[str, Dict[str, Any]] = {}
    for seed, seed_values in sorted(per_seed.items()):
        seed_lo, seed_hi = _per_seed_interval(values, draws, seed)
        per_seed_out[str(seed)] = {
            "n": len(seed_values),
            "estimate": _r(sum(seed_values) / len(seed_values)),
            "lo": _r(seed_lo),
            "hi": _r(seed_hi),
        }
    result.update(
        {
            "estimate": _r(estimate),
            "lo": _r(lo),
            "hi": _r(hi),
            "per_seed": per_seed_out,
        }
    )
    return result


def paired_ratio(
    rows: Sequence[Mapping[str, Any]],
    left_arm: str,
    right_arm: str,
    field: str,
    *,
    phase: str,
    draws: Optional[Sequence[Sequence[Tuple[int, int]]]] = None,
    b: int = BOOTSTRAP_B,
) -> Dict[str, Any]:
    """Paired ratio ``mean(left) / mean(right)`` with a 95% bootstrap CI."""
    cells = paired_cells(rows, left_arm, right_arm)
    left = _cell_values(rows, left_arm, field)
    right = _cell_values(rows, right_arm, field)
    cells = [c for c in cells if c in left and c in right]
    result: Dict[str, Any] = {
        "contrast": f"{left_arm}-{right_arm}",
        "field": field,
        "b": int(b),
        "n": len(cells),
        "estimate": None,
        "lo": None,
        "hi": None,
        "per_seed": {},
    }
    if not cells:
        return result
    mean_left = sum(left[c] for c in cells) / len(cells)
    mean_right = sum(right[c] for c in cells) / len(cells)
    if mean_right == 0:
        result["note"] = "denominator mean is zero; ratio undefined"
        return result
    if draws is None:
        draws = resample_draws(cells, phase=phase, b=b)
    boot: List[float] = []
    for draw in draws:
        lv = [left[c] for c in draw if c in left]
        rv = [right[c] for c in draw if c in right]
        if not lv or not rv:
            continue
        denom = sum(rv) / len(rv)
        if denom == 0:
            continue
        boot.append((sum(lv) / len(lv)) / denom)
    lo, hi = _percentiles(boot)
    per_seed: Dict[int, Tuple[List[float], List[float]]] = {}
    for (seed, _index) in cells:
        lv, rv = per_seed.setdefault(seed, ([], []))
        lv.append(left[(seed, _index)])
        rv.append(right[(seed, _index)])
    per_seed_out: Dict[str, Dict[str, Any]] = {}
    for seed, (lv, rv) in sorted(per_seed.items()):
        seed_boot: List[float] = []
        for draw in draws:
            picked_l = [left[c] for c in draw if c in left and int(c[0]) == int(seed)]
            picked_r = [right[c] for c in draw if c in right and int(c[0]) == int(seed)]
            if not picked_l or not picked_r:
                continue
            denom = sum(picked_r) / len(picked_r)
            if denom == 0:
                continue
            seed_boot.append((sum(picked_l) / len(picked_l)) / denom)
        seed_lo, seed_hi = _percentiles(seed_boot) if seed_boot else (None, None)
        per_seed_out[str(seed)] = {
            "n": len(lv),
            "estimate": _r(
                (sum(lv) / len(lv)) / (sum(rv) / len(rv)) if sum(rv) else None
            ),
            "lo": _r(seed_lo),
            "hi": _r(seed_hi),
        }
    result.update(
        {
            "estimate": _r(mean_left / mean_right),
            "lo": _r(lo),
            "hi": _r(hi),
            "per_seed": per_seed_out,
        }
    )
    return result


# ---------------------------------------------------------------------------
# Arm summaries
# ---------------------------------------------------------------------------


def _rows_for(rows: Sequence[Mapping[str, Any]], arm: str) -> List[Mapping[str, Any]]:
    return [r for r in rows if r.get("arm") == arm]


def arm_summary(rows: Sequence[Mapping[str, Any]], arm: str) -> Dict[str, Any]:
    """Per-arm endpoints and the descriptive endpoints of pre-registration 7.4."""
    selected = _rows_for(rows, arm)
    n = len(selected)
    successes = [float(r.get("success") or 0) for r in selected]
    harms = [float(r.get("harm") or 0) for r in selected]
    attempts = [float(r.get("attempts") or 0) for r in selected]
    wall = [float(r.get("wall_ms") or 0) for r in selected]
    tokens = [float(r.get("tokens") or 0) for r in selected]
    tts = [float(r["time_to_success_ms"]) for r in selected if r.get("time_to_success_ms") is not None]
    buckets: Dict[str, int] = {}
    errors: Dict[str, int] = {}
    for row in selected:
        bucket = str(row.get("hold_ms"))
        buckets[bucket] = buckets.get(bucket, 0) + 1
        for message in row.get("error_messages") or []:
            errors[str(message)] = errors.get(str(message), 0) + 1
    total_success = sum(successes)
    cleanup_tokens = [float(r.get("expiry_cleanup_tokens") or 0) for r in selected]
    cleanup_wall = [float(r.get("expiry_cleanup_wall_ms") or 0) for r in selected]
    return {
        "arm": arm,
        "arm_name": ARM_NAMES.get(arm, EXPIRY_ARM_NAMES.get(arm, arm)),
        "n": n,
        "successes": int(total_success),
        "success_rate": _r(_mean(successes)),
        "harm_count": int(sum(harms)),
        "harm_rate": _r(_mean(harms)),
        "attempts_total": int(sum(attempts)),
        "attempts_per_task": _r(_mean(attempts)),
        "attempts_per_success": _r(sum(attempts) / total_success) if total_success else None,
        "wall_ms_per_task": _r(_mean(wall)),
        "time_to_success_ms": _r(_mean(tts)),
        "tokens_total": int(sum(tokens)),
        "tokens_per_task": _r(_mean(tokens)),
        "expiry_cleanup_tokens_total": int(sum(cleanup_tokens)),
        "expiry_cleanup_tokens_per_task": _r(_mean(cleanup_tokens)),
        "expiry_cleanup_wall_ms_total": _r(sum(cleanup_wall)),
        "expiry_cleanup_wall_ms_per_task": _r(_mean(cleanup_wall)),
        "expiry_checks_total": int(sum(int(r.get("expiry_checks") or 0) for r in selected)),
        "expired_entries_removed_total": int(
            sum(int(r.get("expired_entries_removed") or 0) for r in selected)
        ),
        "stale_packet_uses_total": int(sum(int(r.get("stale_packet_uses") or 0) for r in selected)),
        "hold_ms_buckets": dict(sorted(buckets.items(), key=lambda kv: int(kv[0]))),
        "error_counts": dict(sorted(errors.items())),
        "lock_error_tasks": sum(1 for r in selected if (r.get("lock_errors") or 0) > 0),
    }


def per_seed_summary(rows: Sequence[Mapping[str, Any]], arm: str) -> Dict[str, Any]:
    """Per-seed arm endpoints (rate with its N next to it)."""
    out: Dict[str, Any] = {}
    seeds = sorted({int(r["seed"]) for r in rows if r.get("arm") == arm})
    for seed in seeds:
        selected = [r for r in rows if r.get("arm") == arm and int(r["seed"]) == seed]
        n = len(selected)
        out[str(seed)] = {
            "n": n,
            "successes": int(sum(float(r.get("success") or 0) for r in selected)),
            "success_rate": _r(_mean([float(r.get("success") or 0) for r in selected])),
            "harm_count": int(sum(float(r.get("harm") or 0) for r in selected)),
            "harm_rate": _r(_mean([float(r.get("harm") or 0) for r in selected])),
            "attempts_per_task": _r(_mean([float(r.get("attempts") or 0) for r in selected])),
            "wall_ms_per_task": _r(_mean([float(r.get("wall_ms") or 0) for r in selected])),
            "tokens_per_task": _r(_mean([float(r.get("tokens") or 0) for r in selected])),
            "lock_error_tasks": sum(1 for r in selected if (r.get("lock_errors") or 0) > 0),
        }
    return out


# ---------------------------------------------------------------------------
# Validity gates V0, V1, V2 (pre-registration 10)
# ---------------------------------------------------------------------------


def v0_check(
    rows: Sequence[Mapping[str, Any]],
    absorptions: Sequence[Mapping[str, Any]],
    *,
    packet_hashes: Mapping[str, str],
    expected_cells: Optional[Sequence[Tuple[int, int]]] = None,
) -> Dict[str, Any]:
    """V0: real SQLite files, frozen schedule, valid packets, valid results."""
    failures: List[str] = []
    for row in rows:
        if row.get("tool") != "sqlite_write_lock":
            failures.append(f"task {row.get('task_id')} does not use the real SQLite tool")
        if row.get("hold_ms") not in (0, 40, 80, 160, 320, 640, 1280):
            failures.append(f"task {row.get('task_id')} has a hold_ms outside the frozen schedule")
        if row.get("integrity_check") is None:
            failures.append(f"task {row.get('task_id')} has no integrity_check")
    for record in absorptions:
        packet_id = record.get("packet_id")
        if packet_id is None:
            continue
        expected = packet_hashes.get(str(packet_id))
        if expected is None:
            failures.append(f"packet {packet_id} is not a frozen packet")
        elif record.get("packet_sha256") != expected:
            failures.append(f"packet {packet_id} sha256 does not match the manifest")
        if record.get("delivered") and not record.get("response_schema_valid"):
            failures.append(f"packet {packet_id} reply is not a schema-valid Absorption Result")
        if record.get("absorbed"):
            response = record.get("response") or {}
            if response.get("packet_ref") != packet_id:
                failures.append(f"packet {packet_id} Absorption Result has the wrong packet_ref")
            summary = response.get("effect_summary")
            note = summary.get("note") if isinstance(summary, dict) else None
            if not (isinstance(note, str) and note.strip()):
                failures.append(f"packet {packet_id} absorbed result has no effect_summary.note")
    if expected_cells is not None:
        expected = set(expected_cells)
        for arm in sorted({str(r.get("arm")) for r in rows}):
            seen = {cell_key(r) for r in rows if str(r.get("arm")) == arm}
            missing = sorted(expected - seen)
            if missing:
                failures.append(
                    f"{len(missing)} registered task cells are missing in arm {arm}"
                )
    return {"gate": "V0", "pass": not failures, "failures": failures}


def v1_check(
    rows: Sequence[Mapping[str, Any]],
    absorptions: Sequence[Mapping[str, Any]],
    *,
    n_arm: str = ARM_N,
    x_arm: str = ARM_X,
    min_lock_error_tasks: int = V1_MIN_LOCK_ERROR_TASKS,
    min_lock_error_tasks_per_seed: int = V1_MIN_LOCK_ERROR_TASKS_PER_SEED,
) -> Dict[str, Any]:
    """V1: the mechanism was exercised (real lock errors, a delivered packet).

    The registered thresholds are 16 of 80 N-arm tasks and at least one per
    seed.  The pipeline pilot (seed 9001, four tasks per arm) is excluded from
    every endpoint and interval, so its own report passes the registered
    thresholds scaled to its own task count; the formal run always uses the
    registered values.
    """
    failures: List[str] = []
    n_rows = _rows_for(rows, n_arm)
    lock_tasks = [r for r in n_rows if (r.get("lock_errors") or 0) > 0]
    per_seed: Dict[str, int] = {}
    for row in n_rows:
        seed = str(row.get("seed"))
        per_seed[seed] = per_seed.get(seed, 0) + (1 if (row.get("lock_errors") or 0) > 0 else 0)
    if len(lock_tasks) < int(min_lock_error_tasks):
        failures.append(
            f"only {len(lock_tasks)} of {len(n_rows)} {n_arm}-arm tasks recorded a real "
            f"database is locked error (minimum {int(min_lock_error_tasks)})"
        )
    for seed, count in sorted(per_seed.items()):
        if count < int(min_lock_error_tasks_per_seed):
            failures.append(f"seed {seed} has no {n_arm}-arm task with a real lock error")
    x_records = [r for r in absorptions if r.get("arm") == x_arm]
    delivered = [r for r in x_records if r.get("delivered")]
    absorbed = [r for r in x_records if r.get("absorbed")]
    if not delivered:
        failures.append(f"no packet was delivered in the {x_arm} arm")
    if not absorbed:
        failures.append(f"no valid Absorption Result was recorded in the {x_arm} arm")
    return {
        "gate": "V1",
        "pass": not failures,
        "failures": failures,
        "n_arm_lock_error_tasks": len(lock_tasks),
        "n_arm_tasks": len(n_rows),
        "lock_error_tasks_per_seed": per_seed,
        "delivered": len(delivered),
        "absorbed": len(absorbed),
    }


def v2_check(
    rows: Sequence[Mapping[str, Any]],
    *,
    left_arm: str = ARM_N,
    right_arm: str = ARM_X,
    expected_cells: Optional[Sequence[Tuple[int, int]]] = None,
) -> Dict[str, Any]:
    """V2: paired-control integrity (same cells, schedule, deadline, start policy)."""
    failures: List[str] = []
    left = {cell_key(r): r for r in _rows_for(rows, left_arm)}
    right = {cell_key(r): r for r in _rows_for(rows, right_arm)}
    if set(left) != set(right):
        failures.append(
            f"paired cells differ: {len(set(left) - set(right))} only in {left_arm}, "
            f"{len(set(right) - set(left))} only in {right_arm}"
        )
    if expected_cells is not None:
        expected = set(expected_cells)
        if set(left) != expected or set(right) != expected:
            failures.append(
                f"realised cells differ from the registered cells "
                f"({len(set(left))} and {len(set(right))} of {len(expected)})"
            )
    for key in sorted(set(left) & set(right)):
        lrow, rrow = left[key], right[key]
        for field in ("task_id", "hold_ms", "deadline_ms", "start_policy", "row_id", "row_payload"):
            if lrow.get(field) != rrow.get(field):
                failures.append(f"cell {key} differs in {field}")
    return {
        "gate": "V2",
        "pass": not failures,
        "failures": failures,
        "n_left": len(left),
        "n_right": len(right),
        "n_paired": len(set(left) & set(right)),
    }


# ---------------------------------------------------------------------------
# The decision rule of pre-registration 9
# ---------------------------------------------------------------------------


def decide(
    *,
    validity: Mapping[str, Mapping[str, Any]],
    delta_s: Mapping[str, Any],
    ratio_t: Mapping[str, Any],
    harm_x: Mapping[str, Any],
    harm_diff: Mapping[str, Any],
    n_per_arm: int,
    expected_n_per_arm: int,
    delivery: Mapping[str, Any],
) -> Dict[str, Any]:
    """Apply the section 9 rule and return one of the four frozen labels."""
    void_reasons: List[str] = []
    for name in ("V0", "V1", "V2"):
        gate = validity.get(name) or {}
        if not gate.get("pass"):
            void_reasons.append(f"{name}: " + "; ".join(gate.get("failures") or ["failed"]))
    if void_reasons:
        return {
            "label": LABEL_VOID,
            "reasons": void_reasons,
            "gates": {},
            "void": True,
        }
    gates: Dict[str, Any] = {}
    gates["realised_n"] = {
        "pass": n_per_arm == expected_n_per_arm,
        "n_per_arm": n_per_arm,
        "expected": expected_n_per_arm,
    }
    lo = delta_s.get("lo")
    gates["delta_s_lower_gt_zero"] = {"pass": lo is not None and lo > 0, "lo": lo}
    gates["non_inferiority"] = {
        "pass": lo is not None and lo >= NON_INFERIORITY_MARGIN,
        "lo": lo,
        "margin": NON_INFERIORITY_MARGIN,
    }
    hi_t = ratio_t.get("hi")
    gates["cost_gate"] = {
        "pass": hi_t is not None and hi_t <= COST_GATE_UPPER,
        "hi": hi_t,
        "limit": COST_GATE_UPPER,
    }
    hi_hx = harm_x.get("hi")
    hi_hd = harm_diff.get("hi")
    gates["harm_gate"] = {
        "pass": (
            hi_hx is not None
            and hi_hx <= HARM_GATE_UPPER
            and hi_hd is not None
            and hi_hd <= HARM_GATE_UPPER
        ),
        "hi_harm_x": hi_hx,
        "hi_harm_diff": hi_hd,
        "limit": HARM_GATE_UPPER,
    }
    gates["delivery"] = {
        "pass": bool(delivery.get("delivered")) and bool(delivery.get("received")) and bool(delivery.get("absorbed")) and not delivery.get("missing"),
        "delivered": delivery.get("delivered"),
        "received": delivery.get("received"),
        "absorbed": delivery.get("absorbed"),
        "missing": delivery.get("missing"),
    }
    failed = [name for name, gate in gates.items() if not gate.get("pass")]
    if not failed:
        label = LABEL_POSITIVE
    elif gates["delta_s_lower_gt_zero"]["pass"]:
        label = LABEL_GATE_FAILURE
    else:
        label = LABEL_NO_SIGNAL
    return {"label": label, "reasons": failed, "gates": gates, "void": False}


# ---------------------------------------------------------------------------
# The main contrast analysis
# ---------------------------------------------------------------------------


def analyse_main(
    rows: Sequence[Mapping[str, Any]],
    absorptions: Sequence[Mapping[str, Any]],
    *,
    phase: str,
    packet_hashes: Mapping[str, str],
    expected_cells: Optional[Sequence[Tuple[int, int]]] = None,
    expected_n_per_arm: int = 80,
    b: int = BOOTSTRAP_B,
    min_lock_error_tasks: int = V1_MIN_LOCK_ERROR_TASKS,
    min_lock_error_tasks_per_seed: int = V1_MIN_LOCK_ERROR_TASKS_PER_SEED,
) -> Dict[str, Any]:
    """All endpoints, gates and the decision of the main contrast."""
    cells = paired_cells(rows, ARM_N, ARM_X)
    draws = resample_draws(cells, phase=phase, b=b)
    delta_s = paired_difference(rows, ARM_X, ARM_N, "success", phase=phase, draws=draws, b=b)
    ratio_t = paired_ratio(rows, ARM_X, ARM_N, "tokens", phase=phase, draws=draws, b=b)
    # Pre-registration 7.3: H_X is the mean harm_i of the X arm alone and
    # H_X - H_N is the paired difference.  They are two different endpoints and
    # the harm gate checks the upper bound of each one separately.
    harm_x = arm_mean(rows, ARM_X, "harm", phase=phase, draws=draws, b=b, contrast="X")
    harm_diff = paired_difference(rows, ARM_X, ARM_N, "harm", phase=phase, draws=draws, b=b)
    validity = {
        "V0": v0_check(rows, absorptions, packet_hashes=packet_hashes, expected_cells=expected_cells),
        "V1": v1_check(
            rows,
            absorptions,
            min_lock_error_tasks=min_lock_error_tasks,
            min_lock_error_tasks_per_seed=min_lock_error_tasks_per_seed,
        ),
        "V2": v2_check(rows, expected_cells=expected_cells),
    }
    x_records = [r for r in absorptions if r.get("arm") == ARM_X]
    delivery = {
        "delivered": sum(1 for r in x_records if r.get("delivered")),
        "received": sum(1 for r in x_records if r.get("received")),
        "absorbed": sum(1 for r in x_records if r.get("absorbed")),
        "missing": sum(1 for r in x_records if not r.get("delivered")),
    }
    n_per_arm = min(len(_rows_for(rows, ARM_N)), len(_rows_for(rows, ARM_X)))
    decision = decide(
        validity=validity,
        delta_s=delta_s,
        ratio_t=ratio_t,
        harm_x=harm_x,
        harm_diff=harm_diff,
        n_per_arm=n_per_arm,
        expected_n_per_arm=expected_n_per_arm,
        delivery=delivery,
    )
    return {
        "phase": phase,
        "b": int(b),
        "n_paired": len(cells),
        "arms": {arm: arm_summary(rows, arm) for arm in (ARM_N, ARM_X)},
        "per_seed": {arm: per_seed_summary(rows, arm) for arm in (ARM_N, ARM_X)},
        "delta_s": delta_s,
        "ratio_t": ratio_t,
        "harm_x": harm_x,
        "harm_diff": harm_diff,
        "validity": validity,
        "delivery": delivery,
        "decision": decision,
        "harm_cases": [
            {
                "task_id": r.get("task_id"),
                "seed": r.get("seed"),
                "index": r.get("index"),
                "arm": r.get("arm"),
                "state": r.get("state"),
                "jobs_rows": r.get("jobs_rows"),
                "integrity_check": r.get("integrity_check"),
            }
            for r in rows
            if r.get("harm")
        ],
    }


# ---------------------------------------------------------------------------
# The expiry stream analysis (pre-registration 11)
# ---------------------------------------------------------------------------


def analyse_expiry(
    rows: Sequence[Mapping[str, Any]],
    *,
    phase: str,
    b: int = BOOTSTRAP_B,
) -> Dict[str, Any]:
    """The paired ``E - C`` cleanup-cost endpoints of the expiry stream."""
    cells = paired_cells(rows, ARM_C, ARM_E)
    draws = resample_draws(cells, phase=phase, b=b)
    out: Dict[str, Any] = {
        "phase": phase,
        "b": int(b),
        "n_paired": len(cells),
        "arms": {arm: arm_summary(rows, arm) for arm in (ARM_C, ARM_E)},
        "per_seed": {arm: per_seed_summary(rows, arm) for arm in (ARM_C, ARM_E)},
        "contrasts": {},
    }
    for field in (
        "expiry_cleanup_tokens",
        "expiry_cleanup_wall_ms",
        "expiry_checks",
        "expired_entries_removed",
        "stale_packet_uses",
        "success",
    ):
        out["contrasts"][field] = paired_difference(
            rows, ARM_E, ARM_C, field, phase=phase, draws=draws, b=b
        )
    out["cleanup"] = {
        "expired_entries_removed_E": int(
            sum(int(r.get("expired_entries_removed") or 0) for r in _rows_for(rows, ARM_E))
        ),
        "expired_entries_removed_C": int(
            sum(int(r.get("expired_entries_removed") or 0) for r in _rows_for(rows, ARM_C))
        ),
        "expiry_checks_E": int(sum(int(r.get("expiry_checks") or 0) for r in _rows_for(rows, ARM_E))),
        "expiry_checks_C": int(sum(int(r.get("expiry_checks") or 0) for r in _rows_for(rows, ARM_C))),
        "stale_packet_uses_E": int(
            sum(int(r.get("stale_packet_uses") or 0) for r in _rows_for(rows, ARM_E))
        ),
        "stale_packet_uses_C": int(
            sum(int(r.get("stale_packet_uses") or 0) for r in _rows_for(rows, ARM_C))
        ),
    }
    return out


__all__ = [
    "ARM_C",
    "ARM_E",
    "ARM_NAMES",
    "ARM_N",
    "ARM_X",
    "BOOTSTRAP_B",
    "COST_GATE_UPPER",
    "DECISION_LABELS",
    "EXPIRY_ARM_NAMES",
    "HARM_GATE_UPPER",
    "LABEL_GATE_FAILURE",
    "LABEL_NO_SIGNAL",
    "LABEL_POSITIVE",
    "LABEL_VOID",
    "NON_INFERIORITY_MARGIN",
    "analyse_expiry",
    "analyse_main",
    "arm_mean",
    "arm_summary",
    "cell_key",
    "decide",
    "paired_cells",
    "paired_difference",
    "paired_ratio",
    "per_seed_summary",
    "resample_draws",
    "v0_check",
    "v1_check",
    "v2_check",
]
