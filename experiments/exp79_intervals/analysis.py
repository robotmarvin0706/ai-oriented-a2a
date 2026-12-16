"""B2 interval analysis for experiments 7, 8 and 9.

The module reads the committed main-run JSON files of the three experiments,
recomputes the pre-registered endpoints with a paired, seed-stratified
bootstrap interval over runs, and re-applies the pre-registered decision
tables with an explicit span rule.

Method choices (all recorded in the generated report):

* Resampling unit is the run, paired across arms by ``(tool, seed, run)``.
* Stratified by seed: within each seed the runs are resampled with
  replacement, keeping the same count.
* ``B = 2000`` replicates, 95% percentile interval, ``lo = stats[50]`` and
  ``hi = stats[1949]`` on the sorted replicate statistics (the same indices as
  ``experiments/timeout_recovery/run.py`` ``bootstrap_ci``).
* One RNG stream per ``(experiment, tool)``, shared by all endpoints of that
  tool, so paired endpoints use the same resamples.
* Proportions in experiment 7 also get a Wilson 95% interval; the decision
  uses the bootstrap interval.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from experiments.cost_guard import sim as cg_sim
from experiments.cost_repair import sim as cr_sim
from experiments.utility_select import sim as us_sim

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent

BOOTSTRAP_B = 2000
CI_LEVEL = 0.95
LO_INDEX = 50
HI_INDEX = 1949
Z_95 = 1.959963984540054
RNG_SEED_RULE = "20261215"
RNG_RULE = (
    "random.Random(int.from_bytes(sha256("
    "'exp79-intervals|20261215|{experiment}|{tool}').digest()[:8], 'big')), "
    "one stream per (experiment, tool), shared across the endpoints of that tool"
)

EXPERIMENTS: Tuple[str, ...] = ("cost_guard", "cost_repair", "utility_select")
JSON_PATHS: Dict[str, str] = {
    "cost_guard": "experiments/cost_guard/summaries/main_runs.json",
    "cost_repair": "experiments/cost_repair/summaries/main_runs.json",
    "utility_select": "experiments/utility_select/summaries/main_runs.json",
}
RESULTS_PATHS: Dict[str, str] = {
    "cost_guard": "experiments/cost_guard/COST_GUARD_RESULTS.md",
    "cost_repair": "experiments/cost_repair/COST_REPAIR_RESULTS.md",
    "utility_select": "experiments/utility_select/UTILITY_SELECTION_RESULTS.md",
}
PREREG_PATHS: Dict[str, str] = {
    "cost_guard": "docs/PREREG_COST_GUARD.md",
    "cost_repair": "docs/PREREG_COST_REPAIR.md",
    "utility_select": "docs/PREREG_UTILITY_SELECTION.md",
}
LABEL_FUNCTIONS: Dict[str, Callable[[Sequence[Dict[str, Any]], str], Dict[str, Any]]] = {
    "cost_guard": cg_sim.label_tool,
    "cost_repair": cr_sim.label_tool,
    "utility_select": us_sim.label_tool,
}

# Thresholds, imported from the committed simulation modules.
CG = {
    "control_ceiling": cg_sim.CONTROL_CEILING,
    "m_exercise": cg_sim.M_EXERCISE,
    "block_threshold": cg_sim.BLOCK_THRESHOLD,
    "false_rollback_ceiling": cg_sim.FALSE_ROLLBACK_CEILING,
    "sr_margin": cg_sim.SR_MARGIN,
    "overhead_ceiling": cg_sim.OVERHEAD_CEILING,
    "min_e": cg_sim.MIN_E,
}
CR = {
    "control_ceiling": cr_sim.CONTROL_CEILING,
    "m_exercise": cr_sim.M_EXERCISE,
    "cps_margin": cr_sim.CPS_MARGIN,
    "sr_h_loss": cr_sim.SR_H_LOSS,
    "sr_e_loss": cr_sim.SR_E_LOSS,
    "overhead_ceiling": cr_sim.OVERHEAD_CEILING,
    "min_e": cr_sim.MIN_E,
}
US = {
    "control_ceiling": us_sim.CONTROL_CEILING,
    "m_exercise": us_sim.M_EXERCISE,
    "utility_margin": us_sim.UTILITY_MARGIN,
    "sr_margin": us_sim.SR_MARGIN,
    "sr_e_loss": 0.03,
    "min_e": us_sim.MIN_E,
    "v": us_sim.V,
}

SPAN_RULE = (
    "For a threshold condition: PASS if every value in [lo, hi] satisfies the "
    "condition (equality allowed where the table uses >= or <=), FAIL if no "
    "value in [lo, hi] satisfies it, SPANS otherwise. Counts (class-S rate, "
    "installs, MIN_E) use point values, as in the committed code."
)
PROPORTION_METHOD = (
    "Experiment 7 proportions report a Wilson 95% interval (z=1.959963984540054) "
    "and the stratified bootstrap interval; the decision uses the bootstrap interval."
)


# ---------------------------------------------------------------------------
# Bootstrap machinery
# ---------------------------------------------------------------------------


def rng_seed(experiment: str, tool: str) -> int:
    """Return the integer RNG seed for one (experiment, tool) pair."""
    key = f"exp79-intervals|{RNG_SEED_RULE}|{experiment}|{tool}".encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big")


def make_rng(experiment: str, tool: str) -> random.Random:
    """Return the shared RNG stream of one (experiment, tool) pair."""
    return random.Random(rng_seed(experiment, tool))


def percentile_interval(stats: Sequence[float]) -> Tuple[float, float]:
    """Return the 95% percentile interval of the replicate statistics."""
    ordered = sorted(stats)
    return ordered[LO_INDEX], ordered[HI_INDEX]


def wilson_interval(successes: int, trials: int, z: float = Z_95) -> Optional[Tuple[float, float]]:
    """Return the Wilson score interval for a binomial proportion."""
    if trials <= 0:
        return None
    phat = successes / trials
    denom = 1.0 + z * z / trials
    centre = (phat + z * z / (2.0 * trials)) / denom
    half = z * ((phat * (1.0 - phat) / trials + z * z / (4.0 * trials * trials)) ** 0.5) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def seed_groups(records: Sequence[Dict[str, Any]], tool: str) -> List[List[Dict[str, Any]]]:
    """Group the records of one tool by seed, ordered by seed then run."""
    by_seed: Dict[int, List[Dict[str, Any]]] = {}
    for record in records:
        if record["tool"] != tool:
            continue
        by_seed.setdefault(record["seed"], []).append(record)
    groups = []
    for seed in sorted(by_seed):
        groups.append(sorted(by_seed[seed], key=lambda r: r["run"]))
    return groups


def bootstrap(
    groups: Sequence[Sequence[Dict[str, Any]]],
    statistic: Callable[[Sequence[Dict[str, Any]]], Optional[float]],
    rng: random.Random,
    b: int = BOOTSTRAP_B,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Return (point, lo, hi) for one endpoint.

    The point estimate is the statistic on the observed records. Each
    replicate resamples runs with replacement inside every seed stratum,
    keeping the stratum count, and re-evaluates the statistic on the
    resampled records. Replicates whose statistic is undefined are skipped.
    """
    flat = [record for group in groups for record in group]
    point = statistic(flat)
    stats: List[float] = []
    for _ in range(b):
        sample: List[Dict[str, Any]] = []
        for group in groups:
            n = len(group)
            sample.extend(group[rng.randrange(n)] for _ in range(n))
        value = statistic(sample)
        if value is not None:
            stats.append(value)
    if len(stats) < HI_INDEX + 1:
        return point, None, None
    lo, hi = percentile_interval(stats)
    return point, lo, hi


def endpoint(
    name: str,
    point: Optional[float],
    lo: Optional[float],
    hi: Optional[float],
    wilson: Optional[Tuple[float, float]] = None,
) -> Dict[str, Any]:
    """Build one endpoint record."""
    out: Dict[str, Any] = {"name": name, "point": point, "lo": lo, "hi": hi}
    if wilson is not None:
        out["wilson_lo"] = wilson[0]
        out["wilson_hi"] = wilson[1]
    return out


# ---------------------------------------------------------------------------
# Span rule
# ---------------------------------------------------------------------------

PASS = "PASS"
FAIL = "FAIL"
SPANS = "SPANS"
UNDEFINED = "UNDEFINED"


def span_verdict(
    lo: Optional[float],
    hi: Optional[float],
    predicate: Callable[[float], bool],
) -> str:
    """Classify a threshold condition over the interval [lo, hi].

    PASS if every value in the interval satisfies the predicate, FAIL if no
    value does, SPANS otherwise. An endpoint without an interval is
    UNDEFINED.
    """
    if lo is None or hi is None:
        return UNDEFINED
    if lo > hi:
        lo, hi = hi, lo
    if predicate(lo) and predicate(hi):
        return PASS
    if not predicate(lo) and not predicate(hi):
        return FAIL
    return SPANS


def ge(threshold: float) -> Callable[[float], bool]:
    """Predicate ``value >= threshold``."""
    return lambda value: value >= threshold


def le(threshold: float) -> Callable[[float], bool]:
    """Predicate ``value <= threshold``."""
    return lambda value: value <= threshold


def gt(threshold: float) -> Callable[[float], bool]:
    """Predicate ``value > threshold``."""
    return lambda value: value > threshold


def lt(threshold: float) -> Callable[[float], bool]:
    """Predicate ``value < threshold``."""
    return lambda value: value < threshold


def condition(name: str, ep: Dict[str, Any], predicate: Callable[[float], bool]) -> Dict[str, Any]:
    """Evaluate one threshold condition on an endpoint record."""
    verdict = span_verdict(ep.get("lo"), ep.get("hi"), predicate)
    return {"name": name, "verdict": verdict, "point": ep.get("point"),
            "lo": ep.get("lo"), "hi": ep.get("hi")}


def all_pass(conditions: Sequence[Dict[str, Any]]) -> bool:
    """True when every condition PASSes."""
    return all(c["verdict"] == PASS for c in conditions)


def any_fail(conditions: Sequence[Dict[str, Any]]) -> bool:
    """True when at least one condition FAILs."""
    return any(c["verdict"] == FAIL for c in conditions)


def any_spans(conditions: Sequence[Dict[str, Any]]) -> bool:
    """True when at least one condition SPANS or is undefined."""
    return any(c["verdict"] in (SPANS, UNDEFINED) for c in conditions)


def decision(label: str, order: int, reason: str, conditions: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Build one decision record."""
    return {"label": label, "order": order, "reason": reason,
            "conditions": list(conditions)}


# ---------------------------------------------------------------------------
# Experiment 7: cost guard (CG_all vs D2)
# ---------------------------------------------------------------------------


def _cg_arm(record: Dict[str, Any], arm: str) -> Dict[str, Any]:
    return record["arms"][arm]


def _cg_block_rate(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    cg = [_cg_arm(r, "CG_all") for r in records]
    installs = sum(x["stress_installs"] for x in cg)
    if not installs:
        return None
    return sum(x["cost_guard_class_h_blocks"] for x in cg) / installs


def _cg_false_rate(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    cg = [_cg_arm(r, "CG_all") for r in records]
    installs = sum(x["class_e_installs"] for x in cg)
    if not installs:
        return None
    return sum(x["cost_guard_false_rollbacks"] for x in cg) / installs


def _cg_sr_delta(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    cg = [_cg_arm(r, "CG_all") for r in records]
    d2 = [_cg_arm(r, "D2") for r in records]
    if not cg or len(cg) != len(d2):
        return None
    return (sum(x["plateau_sr"] for x in cg) / len(cg)
            - sum(x["plateau_sr"] for x in d2) / len(d2))


def _cg_overhead(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    cg = [_cg_arm(r, "CG_all") for r in records]
    d2 = [_cg_arm(r, "D2") for r in records]
    tokens_d2 = sum(x["task_tokens"] for x in d2)
    if not tokens_d2:
        return None
    return (sum(x["task_tokens"] for x in cg) - tokens_d2) / tokens_d2


def _cg_counts(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    cg = [_cg_arm(r, "CG_all") for r in records]
    d2 = [_cg_arm(r, "D2") for r in records]
    class_h = sum(x["stress_installs"] for x in cg)
    blocks = sum(x["cost_guard_class_h_blocks"] for x in cg)
    class_e = sum(x["class_e_installs"] for x in cg)
    false = sum(x["cost_guard_false_rollbacks"] for x in cg)
    class_s = sum(1 for x in d2 if x["class_s_installed"]) / len(d2) if d2 else None
    return {"class_h_installs": class_h, "class_h_blocks": blocks,
            "class_e_installs": class_e, "class_e_false_rollbacks": false,
            "class_s_install_rate": class_s}


def cost_guard_endpoints(
    records: Sequence[Dict[str, Any]], tool: str, rng: random.Random
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Return the experiment 7 endpoints and the point-value counts."""
    groups = seed_groups(records, tool)
    flat = [record for group in groups for record in group]
    counts = _cg_counts(flat)
    endpoints: Dict[str, Dict[str, Any]] = {}
    specs = (
        ("block_rate", _cg_block_rate, True),
        ("false_rollback_rate", _cg_false_rate, True),
        ("sr_delta", _cg_sr_delta, False),
        ("overhead", _cg_overhead, False),
    )
    for name, statistic, is_proportion in specs:
        point, lo, hi = bootstrap(groups, statistic, rng)
        wilson = None
        if is_proportion:
            if name == "block_rate":
                wilson = wilson_interval(counts["class_h_blocks"], counts["class_h_installs"])
            else:
                wilson = wilson_interval(counts["class_e_false_rollbacks"], counts["class_e_installs"])
        endpoints[name] = endpoint(name, point, lo, hi, wilson)
    return endpoints, counts


def cost_guard_decision(
    endpoints: Dict[str, Dict[str, Any]], counts: Dict[str, Any]
) -> Dict[str, Any]:
    """Apply the experiment 7 decision table (docs/PREREG_COST_GUARD.md section 6)."""
    class_s = counts["class_s_install_rate"]
    if class_s is not None and class_s > CG["control_ceiling"]:
        return decision("VOID", 0, "class-S control above ceiling", [])
    if counts["class_h_installs"] < CG["m_exercise"]:
        return decision("NOT_EXERCISED", 1, "class-H installs below M", [])
    block = endpoints["block_rate"]
    block_ge = condition("block_rate >= 0.80", block, ge(CG["block_threshold"]))
    if block_ge["verdict"] == PASS and counts["class_e_installs"] < CG["min_e"]:
        return decision("inconclusive", 2, "class-E denominator below MIN_E", [block_ge])
    false_ep = endpoints["false_rollback_rate"]
    sr_ep = endpoints["sr_delta"]
    over_ep = endpoints["overhead"]
    guards = [
        condition("false_rollback_rate <= 0.05", false_ep, le(CG["false_rollback_ceiling"])),
        condition("sr_delta > -0.05", sr_ep, gt(-CG["sr_margin"])),
        condition("overhead <= 0.03", over_ep, le(CG["overhead_ceiling"])),
    ]
    joint = [block_ge] + guards
    if all_pass(joint):
        return decision("blocked", 3, "cost guard meets joint criterion", joint)
    if block_ge["verdict"] == PASS and any_fail(guards):
        return decision("partial", 4,
                        "block rate held but false rollback, SR or overhead failed", joint)
    if block_ge["verdict"] == PASS:
        return decision("inconclusive", 7, "CI spans a threshold", joint)
    if block_ge["verdict"] == FAIL:
        mid = condition("block_rate >= 0.50", block, ge(0.50))
        if mid["verdict"] == PASS:
            return decision("partial", 5, "block rate between 0.50 and 0.80", [block_ge, mid])
        if mid["verdict"] == FAIL:
            return decision("not_blocked", 6, "block rate below 0.50", [block_ge, mid])
        return decision("inconclusive", 7, "CI spans a threshold", [block_ge, mid])
    return decision("inconclusive", 7, "CI spans a threshold", joint)


# ---------------------------------------------------------------------------
# Experiment 8: cost repair (R_cap_watch vs D2)
# ---------------------------------------------------------------------------


def _cr_arm(record: Dict[str, Any], arm: str) -> Dict[str, Any]:
    return record["arms"][arm]


def _cr_sums(records: Sequence[Dict[str, Any]]) -> Dict[str, float]:
    """Pool the class-H and class-E sums of the R_cap_watch arm."""
    arm = [_cr_arm(r, "R_cap_watch") for r in records]
    h = [x["h"] for x in arm if x["h"]]
    e = [x["e"] for x in arm if x["e"]]
    return {
        "h_tokens": sum(x["tokens"] for x in h),
        "h_successes": sum(x["successes"] for x in h),
        "h_episodes": sum(x["episodes"] for x in h),
        "d2_h_tokens": sum(x["d2_tokens"] for x in h),
        "d2_h_successes": sum(x["d2_successes"] for x in h),
        "d2_h_episodes": sum(x["d2_episodes"] for x in h),
        "e_tokens": sum(x["tokens"] for x in e),
        "e_successes": sum(x["successes"] for x in e),
        "e_episodes": sum(x["episodes"] for x in e),
        "d2_e_tokens": sum(x["d2_tokens"] for x in e),
        "d2_e_successes": sum(x["d2_successes"] for x in e),
        "d2_e_episodes": sum(x["d2_episodes"] for x in e),
    }


def _cr_cps_h_ratio(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _cr_sums(records)
    if not s["h_successes"] or not s["d2_h_successes"]:
        return None
    cps = s["h_tokens"] / s["h_successes"]
    d2_cps = s["d2_h_tokens"] / s["d2_h_successes"]
    if not d2_cps:
        return None
    return cps / d2_cps


def _cr_sr_h_diff(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _cr_sums(records)
    if not s["h_episodes"]:
        return None
    return (s["h_successes"] - s["d2_h_successes"]) / s["h_episodes"]


def _cr_cps_e_ratio(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _cr_sums(records)
    if not s["e_successes"] or not s["d2_e_successes"]:
        return None
    cps = s["e_tokens"] / s["e_successes"]
    d2_cps = s["d2_e_tokens"] / s["d2_e_successes"]
    if not d2_cps:
        return None
    return cps / d2_cps


def _cr_sr_e_diff(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _cr_sums(records)
    if not s["e_episodes"]:
        return None
    return (s["e_successes"] - s["d2_e_successes"]) / s["e_episodes"]


def _cr_overhead(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    arm = [_cr_arm(r, "R_cap_watch") for r in records]
    d2 = [_cr_arm(r, "D2") for r in records]
    tokens_d2 = sum(x["task_tokens"] for x in d2)
    if not tokens_d2:
        return None
    return (sum(x["task_tokens"] for x in arm) - tokens_d2) / tokens_d2


def _cr_counts(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    arm = [_cr_arm(r, "R_cap_watch") for r in records]
    d2 = [_cr_arm(r, "D2") for r in records]
    return {
        "h_installs": sum(x["stress_installs"] for x in arm),
        "e_installs": sum(x["class_e_installs"] for x in arm),
        "class_s_install_rate": (sum(1 for x in d2 if x["class_s_installed"]) / len(d2)
                                 if d2 else None),
    }


def cost_repair_endpoints(
    records: Sequence[Dict[str, Any]], tool: str, rng: random.Random
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Return the experiment 8 endpoints and the point-value counts."""
    groups = seed_groups(records, tool)
    flat = [record for group in groups for record in group]
    counts = _cr_counts(flat)
    endpoints: Dict[str, Dict[str, Any]] = {}
    specs = (
        ("cps_h_ratio", _cr_cps_h_ratio),
        ("sr_h_diff", _cr_sr_h_diff),
        ("cps_e_ratio", _cr_cps_e_ratio),
        ("sr_e_diff", _cr_sr_e_diff),
        ("overhead", _cr_overhead),
    )
    for name, statistic in specs:
        point, lo, hi = bootstrap(groups, statistic, rng)
        endpoints[name] = endpoint(name, point, lo, hi)
    return endpoints, counts


def cost_repair_decision(
    endpoints: Dict[str, Dict[str, Any]], counts: Dict[str, Any]
) -> Dict[str, Any]:
    """Apply the experiment 8 decision table (docs/PREREG_COST_REPAIR.md section 6)."""
    class_s = counts["class_s_install_rate"]
    if class_s is not None and class_s > CR["control_ceiling"]:
        return decision("VOID", 0, "class-S control above ceiling", [])
    if counts["h_installs"] < CR["m_exercise"]:
        return decision("NOT_EXERCISED", 1, "class-H installs below M", [])
    cps_h = condition("cps_h_ratio <= 0.90", endpoints["cps_h_ratio"], le(CR["cps_margin"]))
    guards = [
        condition("sr_h_diff >= -0.05", endpoints["sr_h_diff"], ge(-CR["sr_h_loss"])),
        condition("cps_e_ratio <= 1.0", endpoints["cps_e_ratio"], le(1.0)),
        condition("sr_e_diff >= -0.03", endpoints["sr_e_diff"], ge(-CR["sr_e_loss"])),
        condition("overhead <= 0.03", endpoints["overhead"], le(CR["overhead_ceiling"])),
    ]
    joint = [cps_h] + guards
    if all_pass(joint):
        return decision("repaired", 2,
                        "cost per success improved without class-E harm", joint)
    if cps_h["verdict"] == PASS and any_fail(guards):
        return decision("partial", 3, "CPS improved but a guard condition failed", joint)
    if cps_h["verdict"] == PASS:
        return decision("inconclusive", 5, "CI spans a threshold", joint)
    if cps_h["verdict"] == FAIL:
        # Order 4 needs class E not harmed: CPS_E ratio <= 1 and SR_E diff >= -0.03.
        e_guards = guards[1:3]
        if all_pass(e_guards):
            return decision("not_repaired", 4, "CPS did not improve by the margin",
                            [cps_h] + e_guards)
        if any_fail(e_guards):
            return decision("inconclusive", 5, "class E harmed and CPS_H did not improve",
                            [cps_h] + e_guards)
        return decision("inconclusive", 5, "CI spans a threshold", [cps_h] + e_guards)
    return decision("inconclusive", 5, "CI spans a threshold", joint)


# ---------------------------------------------------------------------------
# Experiment 9: utility selection (S_utility vs D2, S_pareto secondary)
# ---------------------------------------------------------------------------


def _us_arm(record: Dict[str, Any], arm: str) -> Dict[str, Any]:
    return record["arms"][arm]


def _us_h_sums(records: Sequence[Dict[str, Any]], arm: str) -> Dict[str, float]:
    """Pool the class-H sums of one arm; D2 fields come from the same records."""
    rows = [_us_arm(r, arm) for r in records]
    h = [x["h"] for x in rows if x["h"]]
    return {
        "successes": sum(x["successes"] for x in h),
        "episodes": sum(x["episodes"] for x in h),
        "tokens": sum(x["tokens"] for x in h),
        "tasks": sum(x["tasks"] for x in h),
        "d2_successes": sum(x["d2_successes"] for x in h),
        "d2_episodes": sum(x["d2_episodes"] for x in h),
        "d2_tokens": sum(x["d2_tokens"] for x in h),
    }


def _us_e_sums(records: Sequence[Dict[str, Any]], arm: str) -> Dict[str, float]:
    """Pool the class-E sums of one arm."""
    rows = [_us_arm(r, arm) for r in records]
    e = [x["e"] for x in rows if x["e"]]
    return {
        "successes": sum(x["successes"] for x in e),
        "episodes": sum(x["episodes"] for x in e),
        "tokens": sum(x["tokens"] for x in e),
        "d2_successes": sum(x["d2_successes"] for x in e),
        "d2_episodes": sum(x["d2_episodes"] for x in e),
        "d2_tokens": sum(x["d2_tokens"] for x in e),
    }


def _us_utility(records: Sequence[Dict[str, Any]], arm: str) -> Tuple[Optional[float], Optional[float]]:
    """Return (U(arm), U(D2)) on the class-H indices of ``arm``."""
    s = _us_h_sums(records, arm)
    if not s["episodes"] or not s["d2_episodes"] or not s["tasks"]:
        return None, None
    sr = s["successes"] / s["episodes"]
    d2_sr = s["d2_successes"] / s["d2_episodes"]
    return (sr * US["v"] - s["tokens"] / s["tasks"],
            d2_sr * US["v"] - s["d2_tokens"] / s["tasks"])


def _us_u_diff(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    u_s, u_d = _us_utility(records, "S_utility")
    if u_s is None or u_d is None:
        return None
    return u_s - u_d


def _us_sr_h_diff(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _us_h_sums(records, "S_utility")
    if not s["episodes"] or not s["d2_episodes"]:
        return None
    return s["successes"] / s["episodes"] - s["d2_successes"] / s["d2_episodes"]


def _us_sr_e_diff(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _us_e_sums(records, "S_utility")
    if not s["episodes"] or not s["d2_episodes"]:
        return None
    return s["successes"] / s["episodes"] - s["d2_successes"] / s["d2_episodes"]


def _us_cps_e_ratio(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _us_e_sums(records, "S_utility")
    if not s["successes"] or not s["d2_successes"]:
        return None
    cps = s["tokens"] / s["successes"]
    d2_cps = s["d2_tokens"] / s["d2_successes"]
    if not d2_cps:
        return None
    return cps / d2_cps


def _us_pareto_sr_h_diff(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _us_h_sums(records, "S_pareto")
    if not s["episodes"] or not s["d2_episodes"]:
        return None
    return s["successes"] / s["episodes"] - s["d2_successes"] / s["d2_episodes"]


def _us_pareto_cps_h_ratio(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    s = _us_h_sums(records, "S_pareto")
    if not s["successes"] or not s["d2_successes"]:
        return None
    cps = s["tokens"] / s["successes"]
    d2_cps = s["d2_tokens"] / s["d2_successes"]
    if not d2_cps:
        return None
    return cps / d2_cps


def _us_pareto_orig_sr_h_diff(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    """S_pareto SR_H minus D2 SR_H on the S_utility class-H indices (pre-#148 reading)."""
    p = _us_h_sums(records, "S_pareto")
    u = _us_h_sums(records, "S_utility")
    if not p["episodes"] or not u["d2_episodes"]:
        return None
    return p["successes"] / p["episodes"] - u["d2_successes"] / u["d2_episodes"]


def _us_pareto_orig_cps_h_ratio(records: Sequence[Dict[str, Any]]) -> Optional[float]:
    """S_pareto CPS_H / D2 CPS_H on the S_utility class-H indices (pre-#148 reading)."""
    p = _us_h_sums(records, "S_pareto")
    u = _us_h_sums(records, "S_utility")
    if not p["successes"] or not u["d2_successes"]:
        return None
    cps = p["tokens"] / p["successes"]
    d2_cps = u["d2_tokens"] / u["d2_successes"]
    if not d2_cps:
        return None
    return cps / d2_cps


def _us_counts(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    arm = [_us_arm(r, "S_utility") for r in records]
    d2 = [_us_arm(r, "D2") for r in records]
    return {
        "h_installs": sum(x["stress_installs"] for x in arm),
        "e_installs": sum(x["class_e_installs"] for x in arm),
        "class_s_install_rate": (sum(1 for x in d2 if x["class_s_installed"]) / len(d2)
                                 if d2 else None),
    }


def utility_select_endpoints(
    records: Sequence[Dict[str, Any]], tool: str, rng: random.Random
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Return the experiment 9 endpoints and the point-value counts."""
    groups = seed_groups(records, tool)
    flat = [record for group in groups for record in group]
    counts = _us_counts(flat)
    endpoints: Dict[str, Dict[str, Any]] = {}
    specs = (
        ("u_diff", _us_u_diff),
        ("sr_h_diff", _us_sr_h_diff),
        ("sr_e_diff", _us_sr_e_diff),
        ("cps_e_ratio", _us_cps_e_ratio),
        ("pareto_sr_h_diff", _us_pareto_sr_h_diff),
        ("pareto_cps_h_ratio", _us_pareto_cps_h_ratio),
        # Appended after the six endpoints above so the shared RNG stream of the
        # existing endpoints does not move.
        ("pareto_orig_sr_h_diff", _us_pareto_orig_sr_h_diff),
        ("pareto_orig_cps_h_ratio", _us_pareto_orig_cps_h_ratio),
    )
    for name, statistic in specs:
        point, lo, hi = bootstrap(groups, statistic, rng)
        endpoints[name] = endpoint(name, point, lo, hi)
    return endpoints, counts


def utility_select_decision(
    endpoints: Dict[str, Dict[str, Any]], counts: Dict[str, Any]
) -> Dict[str, Any]:
    """Apply the experiment 9 decision table (docs/PREREG_UTILITY_SELECTION.md section 6)."""
    class_s = counts["class_s_install_rate"]
    if class_s is not None and class_s > US["control_ceiling"]:
        return decision("VOID", 0, "class-S control above ceiling", [])
    if counts["h_installs"] < US["m_exercise"]:
        return decision("NOT_EXERCISED", 1, "class-H installs below M", [])
    if counts["e_installs"] < US["min_e"]:
        return decision("inconclusive", 6, "class-E denominator below MIN_E", [])
    u_ep = endpoints["u_diff"]
    u_cond = condition("u_diff >= 25", u_ep, ge(US["utility_margin"]))
    guards = [
        condition("sr_h_diff >= -0.05", endpoints["sr_h_diff"], ge(-US["sr_margin"])),
        condition("sr_e_diff >= -0.03", endpoints["sr_e_diff"], ge(-US["sr_e_loss"])),
        condition("cps_e_ratio <= 1.0", endpoints["cps_e_ratio"], le(1.0)),
    ]
    joint = [u_cond] + guards
    if all_pass(joint):
        return decision("improved", 2,
                        "net utility improved without class-E harm", joint)
    if u_cond["verdict"] == PASS and any_fail(guards):
        return decision("partial", 4, "utility improved but a guard condition failed", joint)
    if u_cond["verdict"] == PASS:
        return decision("inconclusive", 6, "CI spans a threshold", joint)
    # Order 3: S_pareto Pareto-dominates D2 on (SR_H, CPS_H).
    p_sr = endpoints["pareto_sr_h_diff"]
    p_cps = endpoints["pareto_cps_h_ratio"]
    pareto_conds = [
        condition("pareto_sr_h_diff >= 0", p_sr, ge(0.0)),
        condition("pareto_cps_h_ratio <= 1.0", p_cps, le(1.0)),
    ]
    strict_conds = [
        condition("pareto_sr_h_diff > 0", p_sr, gt(0.0)),
        condition("pareto_cps_h_ratio < 1.0", p_cps, lt(1.0)),
    ]
    if all_pass(pareto_conds) and any(c["verdict"] == PASS for c in strict_conds):
        return decision("pareto_improved", 3,
                        "S_pareto dominates D2 on SR and CPS",
                        [u_cond] + pareto_conds + strict_conds)
    if u_cond["verdict"] == FAIL:
        # Dominance is clearly false when a weak condition FAILs, and also when
        # both strict conditions FAIL: no strict improvement anywhere in the
        # intervals, so the two arms tie (a tie is not dominance).
        if any_fail(pareto_conds) or all(c["verdict"] == FAIL for c in strict_conds):
            return decision("not_improved", 5, "no utility improvement over D2",
                            [u_cond] + pareto_conds + strict_conds)
        return decision("inconclusive", 6, "CI spans a threshold",
                        [u_cond] + pareto_conds + strict_conds)
    return decision("inconclusive", 6, "CI spans a threshold",
                    [u_cond] + pareto_conds + strict_conds)


def pareto_order3_outcome(
    sr_h_diff: Dict[str, Any], cps_h_ratio: Dict[str, Any]
) -> Dict[str, Any]:
    """Evaluate order-3 Pareto dominance from one (SR_H diff, CPS_H ratio) pair.

    The span rules are the ones ``utility_select_decision`` uses at order 3:
    the weak conditions are ``sr_diff >= 0`` and ``cps_ratio <= 1.0``, the
    strict conditions are ``sr_diff > 0`` and ``cps_ratio < 1.0``. S_pareto
    dominates D2 when every weak condition PASSes and at least one strict
    condition PASSes. Dominance is clearly false when a weak condition FAILs or
    when both strict conditions FAIL; otherwise the outcome is undecided.
    """
    weak = [
        condition("sr_h_diff >= 0", sr_h_diff, ge(0.0)),
        condition("cps_h_ratio <= 1.0", cps_h_ratio, le(1.0)),
    ]
    strict = [
        condition("sr_h_diff > 0", sr_h_diff, gt(0.0)),
        condition("cps_h_ratio < 1.0", cps_h_ratio, lt(1.0)),
    ]
    if all_pass(weak) and any(c["verdict"] == PASS for c in strict):
        outcome = "dominates"
    elif any_fail(weak) or all(c["verdict"] == FAIL for c in strict):
        outcome = "does_not_dominate"
    else:
        outcome = "undecided"
    return {"outcome": outcome, "conditions": weak + strict}


def pareto_readings(endpoints: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Return the two S_pareto secondary readings of one utility_select tool.

    ``s_pareto_indices`` is the current code after #148: S_pareto compared with
    D2 on the S_pareto class-H indices. ``original_label_tool`` is the reading
    of the version of ``label_tool`` that produced the published results:
    S_pareto compared with D2 on the S_utility class-H indices.
    """
    s_pareto = {
        "description": "Current code / post-#148: S_pareto vs D2 on the S_pareto class-H indices",
        "sr_h_diff": endpoints["pareto_sr_h_diff"],
        "cps_h_ratio": endpoints["pareto_cps_h_ratio"],
    }
    s_pareto["order3"] = pareto_order3_outcome(s_pareto["sr_h_diff"], s_pareto["cps_h_ratio"])
    original = {
        "description": "Pre-#148 label_tool: S_pareto vs D2 on the S_utility class-H indices",
        "sr_h_diff": endpoints["pareto_orig_sr_h_diff"],
        "cps_h_ratio": endpoints["pareto_orig_cps_h_ratio"],
    }
    original["order3"] = pareto_order3_outcome(original["sr_h_diff"], original["cps_h_ratio"])
    return {"s_pareto_indices": s_pareto, "original_label_tool": original}


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------

ENDPOINT_SPECS: Dict[str, Tuple[Callable[..., Any], Callable[..., Any]]] = {
    "cost_guard": (cost_guard_endpoints, cost_guard_decision),
    "cost_repair": (cost_repair_endpoints, cost_repair_decision),
    "utility_select": (utility_select_endpoints, utility_select_decision),
}


def load_records(experiment: str, root: Path = ROOT) -> List[Dict[str, Any]]:
    """Load the committed main-run records of one experiment."""
    path = root / JSON_PATHS[experiment]
    return json.loads(path.read_text())


def committed_label(experiment: str, records: Sequence[Dict[str, Any]], tool: str) -> Dict[str, Any]:
    """Return the label produced by the committed ``label_tool``."""
    out = LABEL_FUNCTIONS[experiment](records, tool)
    return {"label": out.get("label"), "order": out.get("order"), "reason": out.get("reason")}


def old_label(experiment: str, tool: str, root: Path = ROOT) -> Optional[str]:
    """Return the label recorded in the committed results Markdown, if found."""
    path = root / RESULTS_PATHS[experiment]
    if not path.exists():
        return None
    for line in path.read_text().splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0].strip("`") == tool:
            return cells[1].strip("`")
    return None


def tools_of(records: Sequence[Dict[str, Any]]) -> List[str]:
    """Return the sorted tool names of a record list."""
    return sorted({record["tool"] for record in records})


def analyse_tool(
    experiment: str, records: Sequence[Dict[str, Any]], tool: str, root: Path = ROOT
) -> Dict[str, Any]:
    """Run the endpoints and the decision table for one (experiment, tool)."""
    endpoints_fn, decision_fn = ENDPOINT_SPECS[experiment]
    rng = make_rng(experiment, tool)
    endpoints, counts = endpoints_fn(records, tool, rng)
    verdict = decision_fn(endpoints, counts)
    committed = committed_label(experiment, records, tool)
    row: Dict[str, Any] = {
        "experiment": experiment,
        "tool": tool,
        "old_label": old_label(experiment, tool, root),
        "committed_label": committed["label"],
        "committed_order": committed["order"],
        "committed_reason": committed["reason"],
        "new_label": verdict["label"],
        "new_order": verdict["order"],
        "new_reason": verdict["reason"],
        "conditions": verdict["conditions"],
        "counts": counts,
        "endpoints": endpoints,
        "rng_seed": rng_seed(experiment, tool),
    }
    if experiment == "utility_select":
        # The post-#148 reading is the official order-3 S_pareto result. The
        # pre-#148 reading is retained as a sensitivity footnote only. The
        # published decision above still uses the S_pareto-index endpoints only.
        row["pareto_readings"] = pareto_readings(endpoints)
    return row


def method_choices() -> Dict[str, Any]:
    """Return the recorded method choices."""
    return {
        "bootstrap_B": BOOTSTRAP_B,
        "ci_level": CI_LEVEL,
        "resampling_unit": "run, paired across arms by (tool, seed, run)",
        "stratification": "by seed: resample runs with replacement inside each seed, same count",
        "rng_seed_rule": RNG_RULE,
        "rng_seed_rule_id": RNG_SEED_RULE,
        "percentile_convention": (
            f"sort the {BOOTSTRAP_B} replicate statistics; lo = stats[{LO_INDEX}], "
            f"hi = stats[{HI_INDEX}] (same indices as "
            "experiments/timeout_recovery/run.py bootstrap_ci)"
        ),
        "span_rule": SPAN_RULE,
        "proportion_method": PROPORTION_METHOD,
        "wilson_z": Z_95,
        "point_estimates": "reproduce the committed label_tool aggregation definitions",
    }


def build_report(root: Path = ROOT) -> Dict[str, Any]:
    """Build the full report for the three experiments."""
    experiments: Dict[str, Any] = {}
    for experiment in EXPERIMENTS:
        records = load_records(experiment, root)
        tools = {}
        for tool in tools_of(records):
            tools[tool] = analyse_tool(experiment, records, tool, root)
        experiments[experiment] = {
            "json": JSON_PATHS[experiment],
            "results": RESULTS_PATHS[experiment],
            "prereg": PREREG_PATHS[experiment],
            "records": len(records),
            "tools": tools,
        }
    return {
        "analysis": "B2 interval analysis for experiments 7-9",
        "method": method_choices(),
        "experiments": experiments,
    }


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------

EXPERIMENT_TITLES = {
    "cost_guard": "Experiment 7 - cost guard (CG_all vs D2)",
    "cost_repair": "Experiment 8 - cost repair (R_cap_watch vs D2)",
    "utility_select": "Experiment 9 - utility selection (S_utility vs D2)",
}


def fmt(value: Optional[float], digits: int = 4) -> str:
    """Format a number for the Markdown tables."""
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def fmt_interval(ep: Dict[str, Any], digits: int = 4) -> str:
    """Format the point estimate and its bootstrap interval."""
    return f"{fmt(ep.get('point'), digits)} [{fmt(ep.get('lo'), digits)}, {fmt(ep.get('hi'), digits)}]"


def render_markdown(report: Dict[str, Any]) -> str:
    """Render the report as Markdown."""
    method = report["method"]
    lines: List[str] = []
    lines.append("# B2 interval analysis for experiments 7-9")
    lines.append("")
    lines.append("Generated by `python3 -m experiments.exp79_intervals`. Do not edit by hand.")
    lines.append("")
    lines.append("## Method")
    lines.append("")
    lines.append(f"- Bootstrap replicates: `B = {method['bootstrap_B']}`, {int(method['ci_level'] * 100)}% percentile interval.")
    lines.append(f"- Resampling unit: {method['resampling_unit']}.")
    lines.append(f"- Stratification: {method['stratification']}.")
    lines.append(f"- RNG seed rule: {method['rng_seed_rule']}.")
    lines.append(f"- Percentile convention: {method['percentile_convention']}.")
    lines.append(f"- Span rule: {method['span_rule']}")
    lines.append(f"- Proportions: {method['proportion_method']}")
    lines.append(f"- Point estimates: {method['point_estimates']}.")
    lines.append("")
    lines.append("## Per-tool summary")
    lines.append("")
    lines.append("| Experiment | Tool | Old label | Committed-code label | New label | Order |")
    lines.append("| --- | --- | --- | --- | --- | ---: |")
    for experiment in EXPERIMENTS:
        block = report["experiments"][experiment]
        for tool in sorted(block["tools"]):
            row = block["tools"][tool]
            lines.append(
                f"| `{experiment}` | `{tool}` | `{row['old_label']}` | "
                f"`{row['committed_label']}` | `{row['new_label']}` | {row['new_order']} |"
            )
    lines.append("")
    for experiment in EXPERIMENTS:
        block = report["experiments"][experiment]
        lines.append(f"## {EXPERIMENT_TITLES[experiment]}")
        lines.append("")
        lines.append(f"- Committed JSON: `{block['json']}` ({block['records']} records)")
        lines.append(f"- Committed results: `{block['results']}`")
        lines.append(f"- Pre-registration: `{block['prereg']}`")
        lines.append("")
        for tool in sorted(block["tools"]):
            lines.extend(render_tool(block["tools"][tool]))
    return "\n".join(lines) + "\n"


def render_tool(row: Dict[str, Any]) -> List[str]:
    """Render one (experiment, tool) block."""
    lines: List[str] = []
    lines.append(f"### Tool `{row['tool']}`")
    lines.append("")
    lines.append(f"- Old committed label: `{row['old_label']}`")
    lines.append(f"- Committed-code label: `{row['committed_label']}` "
                 f"(order {row['committed_order']}, reason `{row['committed_reason']}`)")
    lines.append(f"- New label with intervals: `{row['new_label']}` "
                 f"(order {row['new_order']}, reason `{row['new_reason']}`)")
    lines.append(f"- RNG seed: `{row['rng_seed']}`")
    lines.append("")
    lines.append("| Endpoint | Point | Lo | Hi | Wilson lo | Wilson hi |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for name in sorted(row["endpoints"]):
        ep = row["endpoints"][name]
        lines.append(
            f"| `{name}` | {fmt(ep.get('point'))} | {fmt(ep.get('lo'))} | "
            f"{fmt(ep.get('hi'))} | {fmt(ep.get('wilson_lo'))} | {fmt(ep.get('wilson_hi'))} |"
        )
    lines.append("")
    if row["experiment"] == "utility_select" and any(
        name.startswith("pareto_orig_") for name in row["endpoints"]
    ):
        lines.append(
            "Rows named `pareto_orig_*` are sensitivity references to the pre-#148 "
            "`label_tool` reading, not official endpoints."
        )
        lines.append("")
    lines.append("| Count | Value |")
    lines.append("| --- | ---: |")
    for name in sorted(row["counts"]):
        value = row["counts"][name]
        lines.append(f"| `{name}` | {fmt(value) if isinstance(value, float) else value} |")
    lines.append("")
    if row["conditions"]:
        lines.append("| Condition | Verdict | Point | Lo | Hi |")
        lines.append("| --- | --- | ---: | ---: | ---: |")
        for cond in row["conditions"]:
            lines.append(
                f"| `{cond['name']}` | {cond['verdict']} | {fmt(cond.get('point'))} | "
                f"{fmt(cond.get('lo'))} | {fmt(cond.get('hi'))} |"
            )
        lines.append("")
    readings = row.get("pareto_readings")
    if readings:
        lines.extend(render_pareto_readings(readings))
    return lines


PARETO_READING_LABELS = {
    "s_pareto_indices": "S_pareto class-H indices (current code, post-#148)",
    "original_label_tool": "S_utility class-H indices (original label_tool, pre-#148)",
}


def render_pareto_readings(readings: Dict[str, Any]) -> List[str]:
    """Render the official post-#148 reading and the pre-#148 sensitivity footnote."""
    official = readings["s_pareto_indices"]
    sr = official["sr_h_diff"]
    cps = official["cps_h_ratio"]
    original = readings["original_label_tool"]
    old_sr = original["sr_h_diff"]
    old_cps = original["cps_h_ratio"]
    return [
        "#### S_pareto secondary result (order 3)",
        "",
        "The official experiment 9 order-3 S_pareto result uses the post-#148 comparator: "
        "S_pareto vs D2 on the S_pareto class-H indices.",
        "",
        "| Reading | SR_H diff point | Lo | Hi | CPS_H ratio point | Lo | Hi | Order-3 outcome |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        f"| {PARETO_READING_LABELS['s_pareto_indices']} | {fmt(sr.get('point'))} | "
        f"{fmt(sr.get('lo'))} | {fmt(sr.get('hi'))} | {fmt(cps.get('point'))} | "
        f"{fmt(cps.get('lo'))} | {fmt(cps.get('hi'))} | `{official['order3']['outcome']}` |",
        "",
        "**Sensitivity footnote (not an official result).** The original pre-#148 "
        f"`label_tool` reading: {PARETO_READING_LABELS['original_label_tool']}. "
        f"SR_H diff {fmt(old_sr.get('point'))} "
        f"[{fmt(old_sr.get('lo'))}, {fmt(old_sr.get('hi'))}], "
        f"CPS_H ratio {fmt(old_cps.get('point'))} "
        f"[{fmt(old_cps.get('lo'))}, {fmt(old_cps.get('hi'))}], "
        f"order-3 outcome `{original['order3']['outcome']}`. It is retained only as a "
        "sensitivity footnote.",
        "",
    ]


def write_outputs(root: Path = ROOT, out_dir: Path = OUT_DIR) -> Tuple[Path, Path]:
    """Write intervals.json and INTERVALS.md; return their paths."""
    report = build_report(root)
    json_path = out_dir / "intervals.json"
    md_path = out_dir / "INTERVALS.md"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    md_path.write_text(render_markdown(report))
    return json_path, md_path
