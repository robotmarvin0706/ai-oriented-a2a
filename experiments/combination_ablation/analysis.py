"""Endpoints, paired bootstrap, interactions and the H5 decision table.

This module implements ``docs/PREREG_COMBINATION.md`` §8-§11.  It is pure:
it takes the per-run endpoint records produced by ``sim.simulate_run`` and
returns JSON-serialisable dictionaries.  Nothing here invokes a host or uses
pilot data to change a rule.

Bootstrap convention (fixed here and recorded in IMPLEMENTATION_CHOICES.md):
one canonical name per statistic, ``<left>-<right>-<metric>`` for pair
contrasts and ``<arm>-INT-<metric>`` for interaction contrasts, is passed to
``stable_int("combo-bootstrap", name)``.  Runs are resampled within seed, with
the same resampled runs for both arms of a contrast.  B = 2000.

The best single arm B is chosen once from the full run's means and held fixed
in every bootstrap resample (open point 9 in the pre-registration brief).
"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Sequence, Tuple

from experiments.timeout_recovery.host import stable_int

from .sim import ARMS, FACTORIAL_ARMS

# ---------------------------------------------------------------------------
# Frozen constants (§9, §10, §11)
# ---------------------------------------------------------------------------

BOOTSTRAP_B = 2000
BOOTSTRAP_SEED_PREFIX = "combo-bootstrap"

DELTA_SR = 0.05
DELTA_TOK = 0.05
C_HARM = 0.10
DELTA_INT_SR = 0.05
DELTA_INT_HARM = 0.05
DELTA_INT_TOK_FACTOR = 0.05

PLAN_HALF_WIDTH_TOK = 0.024
PLAN_HALF_WIDTH_SR = 0.019
PLAN_HALF_WIDTH_HARM = 0.038

MIN_E_EVENTS = 20
MIN_S_CHOICES = 20
MIN_F_ROUTES = 20
MIN_F_FAST_ACCEPTS = 5

BEST_SINGLE_ARMS: Tuple[str, ...] = ("E", "S", "F")
BEST_SINGLE_TIE_ORDER = BEST_SINGLE_ARMS

INTERACTION_METRICS: Tuple[str, ...] = (
    "plateau_SR", "total_tokens", "harmful_absorption_rate"
)
SHORT_METRIC = {
    "plateau_SR": "plateau_SR",
    "total_tokens": "tokens",
    "harmful_absorption_rate": "harm",
    "task_tokens": "task_tokens",
    "gate_tokens": "gate_tokens",
    "overhead_tokens": "overhead_tokens",
    "verification_tokens": "verification_tokens",
    "full_sequence_SR": "full_sequence_SR",
    "pre_shift_SR": "pre_shift_SR",
    "recovery_window_SR": "recovery_window_SR",
}
RATIO_METRICS: Tuple[str, ...] = (
    "total_tokens", "task_tokens", "gate_tokens", "overhead_tokens",
    "verification_tokens",
)
DIFF_METRICS: Tuple[str, ...] = (
    "plateau_SR", "full_sequence_SR", "pre_shift_SR", "recovery_window_SR",
    "harmful_absorption_rate",
)
PRIMARY_METRICS: Tuple[str, ...] = (
    "plateau_SR", "total_tokens", "harmful_absorption_rate",
)

LABEL_VOID = "VOID"
LABEL_NOT_EXERCISED = "NOT_EXERCISED"
LABEL_SUPPORTED = "supported"
LABEL_NOT_SUPPORTED = "not supported"
LABEL_INCONCLUSIVE = "inconclusive"

SCOPE = (
    "deterministic-rule-host-v1, the web_search simulation and the stream of "
    "docs/PREREG_COMBINATION.md §5"
)
H5_LABELS = (LABEL_VOID, LABEL_NOT_EXERCISED, LABEL_SUPPORTED,
             LABEL_NOT_SUPPORTED, LABEL_INCONCLUSIVE)

#: terms for the interaction contrasts of §8.3.
INTERACTION_TERMS: Dict[str, Tuple[Tuple[int, str], ...]] = {
    "ES": ((1, "ES"), (-1, "E"), (-1, "S"), (1, "none")),
    "EF": ((1, "EF"), (-1, "E"), (-1, "F"), (1, "none")),
    "SF": ((1, "SF"), (-1, "S"), (-1, "F"), (1, "none")),
    "ESF": (
        (1, "ESF"), (-1, "ES"), (-1, "EF"), (-1, "SF"),
        (1, "E"), (1, "S"), (1, "F"), (-1, "none"),
    ),
}
BUNDLE_TERMS = ((1, "ESF"), (-1, "none"))


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------


def _r(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x) + 0.0, 6)


def _metric_value(run: Dict[str, Any], arm: str, metric: str) -> float:
    ep = run["arms"][arm]
    if metric == "harmful_absorption_rate":
        if "harmful_absorption_rate" in ep:
            return float(ep["harmful_absorption_rate"])
        return 1.0 if ep.get("harmful_absorbed") else 0.0
    return float(ep[metric])


def _mean(values: Sequence[float]) -> Optional[float]:
    return (sum(values) / len(values)) if values else None


def _percentiles(values: Sequence[float]) -> Tuple[float, float]:
    """The 2.5/97.5 percentile pairs used by the earlier experiment runners."""
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0, 0.0
    lo_i = min(max(int(0.025 * n), 0), n - 1)
    hi_i = min(max(int(0.975 * n) - 1, 0), n - 1)
    return s[lo_i], s[max(hi_i, lo_i)]


def _short(metric: str) -> str:
    return SHORT_METRIC.get(metric, metric)


def canonical_name(left: str, right: str, metric: str) -> str:
    """Canonical bootstrap name for a pair contrast (see module docstring)."""
    return "%s-%s-%s" % (left, right, _short(metric))


def interaction_name(arm: str, metric: str) -> str:
    return "%s-INT-%s" % (arm, _short(metric))


def _stat_from_lists(left: Sequence[float], right: Sequence[float],
                     metric: str) -> Optional[float]:
    n = len(left)
    if n == 0 or len(right) != n:
        return None
    if metric in RATIO_METRICS:
        denom = sum(right)
        if denom == 0:
            return None
        return 1.0 - (sum(left) / denom)
    return sum(a - b for a, b in zip(left, right)) / n


def _bootstrap_pair_values(runs: Sequence[Dict[str, Any]], left: str,
                           right: str, metric: str, name: str,
                           b: int) -> Dict[str, Any]:
    """Paired percentile bootstrap of one metric and one arm contrast."""
    usable = [r for r in runs
              if left in r.get("arms", {}) and right in r.get("arms", {})]
    rng = random.Random(stable_int(BOOTSTRAP_SEED_PREFIX, name))
    seed_of_rng = stable_int(BOOTSTRAP_SEED_PREFIX, name)
    empty = {
        "metric": metric, "contrast": name, "left": left, "right": right,
        "runs": 0, "b": b, "bootstrap_seed": seed_of_rng, "rng": rng,
        "estimate": None, "lo": None, "hi": None, "half_width": None,
        "per_seed": {}, "stratified": True,
        "undefined": True,
    }
    if not usable:
        return empty

    by_seed: Dict[Any, List[int]] = {}
    for i, run in enumerate(usable):
        by_seed.setdefault(run.get("seed"), []).append(i)
    keys = sorted(by_seed, key=str)
    left_all = [_metric_value(r, left, metric) for r in usable]
    right_all = [_metric_value(r, right, metric) for r in usable]
    num_points = _stat_from_lists(left_all, right_all, metric)
    if num_points is None:
        empty.update(runs=len(usable), per_seed=_per_seed_pair(
            usable, by_seed, left, right, metric))
        return empty

    draws: List[float] = []
    for _ in range(b):
        left_pick: List[float] = []
        right_pick: List[float] = []
        for key in keys:
            members = by_seed[key]
            m = len(members)
            for _j in range(m):
                idx = members[rng.randrange(m)]
                left_pick.append(left_all[idx])
                right_pick.append(right_all[idx])
        value = _stat_from_lists(left_pick, right_pick, metric)
        if value is not None:
            draws.append(value)
    if draws:
        lo, hi = _percentiles(draws)
        lo_r, hi_r = _r(lo), _r(hi)
        hw = (hi - lo) / 2.0
    else:
        lo_r = hi_r = hw = None
    return {
        "metric": metric, "contrast": name, "left": left, "right": right,
        "runs": len(usable), "b": b, "bootstrap_seed": seed_of_rng,
        "bootstrap_seed_text": "%s:%s" % (BOOTSTRAP_SEED_PREFIX, name),
        "estimate": _r(num_points), "lo": _r(lo_r), "hi": _r(hi_r),
        "half_width": _r(hw), "per_seed": _per_seed_pair(
            usable, by_seed, left, right, metric),
        "per_seed_estimates": _per_seed_pair(
            usable, by_seed, left, right, metric),
        "stratified": True, "undefined": False,
    }


def _per_seed_pair(usable: Sequence[Dict[str, Any]], by_seed: Dict[Any, List[int]],
                   left: str, right: str, metric: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in sorted(by_seed, key=str):
        vals = [usable[i] for i in by_seed[key]]
        l = [_metric_value(r, left, metric) for r in vals]
        rr = [_metric_value(r, right, metric) for r in vals]
        out[str(key)] = {"runs": len(vals),
                         "estimate": _r(_stat_from_lists(l, rr, metric))}
    return out


def paired_metric(runs: Sequence[Dict[str, Any]], left: str, right: str,
                  metric: str, name: Optional[str] = None,
                  b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """Bootstrap one pair contrast metric.

    ``name`` is the fixed canonical contrast name.  By default it is
    ``<left>-<right>-<metric>``.  If a caller passes a name that differs, the
    RNG stream is the one named by the caller; the result records that name.
    """
    name = name or canonical_name(left, right, metric)
    result = _bootstrap_pair_values(runs, left, right, metric, name, b)
    result.pop("rng", None)
    return result


def _seed_groups(runs: Sequence[Dict[str, Any]]) -> List[Tuple[Any, List[int]]]:
    by_seed: Dict[Any, List[int]] = {}
    for i, run in enumerate(runs):
        by_seed.setdefault(run.get("seed"), []).append(i)
    return [(key, by_seed[key]) for key in sorted(by_seed, key=str)]


def _bootstrap_linear_values(runs: Sequence[Dict[str, Any]],
                             values: Sequence[float], name: str,
                             b: int) -> Dict[str, Any]:
    """Percentile bootstrap of a mean over run-level values, within seed."""
    rng = random.Random(stable_int(BOOTSTRAP_SEED_PREFIX, name))
    groups = _seed_groups(runs)
    n = len(values)
    if n == 0:
        return {
            "contrast": name, "runs": 0, "b": b,
            "bootstrap_seed": stable_int(BOOTSTRAP_SEED_PREFIX, name),
            "estimate": None, "lo": None, "hi": None, "half_width": None,
            "per_seed": {}, "stratified": True, "undefined": True,
        }
    draws: List[float] = []
    for _ in range(b):
        total = 0.0
        for _key, members in groups:
            m = len(members)
            for _j in range(m):
                total += values[members[rng.randrange(m)]]
        draws.append(total / n)
    if draws:
        lo, hi = _percentiles(draws)
        lo_r, hi_r = _r(lo), _r(hi)
        hw = (hi - lo) / 2.0
    else:
        lo_r = hi_r = hw = None
    per_seed: Dict[str, Any] = {}
    for key, members in groups:
        per_seed[str(key)] = {
            "runs": len(members),
            "estimate": _r(sum(values[i] for i in members) / len(members)),
        }
    return {
        "contrast": name, "runs": n, "b": b,
        "bootstrap_seed": stable_int(BOOTSTRAP_SEED_PREFIX, name),
        "estimate": _r(sum(values) / n), "lo": _r(lo_r), "hi": _r(hi_r),
        "half_width": _r(hw), "per_seed": per_seed,
        "per_seed_estimates": per_seed, "stratified": True, "undefined": False,
    }


def linear_term_values(runs: Sequence[Dict[str, Any]],
                       terms: Sequence[Tuple[int, str]], metric: str) -> List[float]:
    return [sum(coef * _metric_value(run, arm, metric) for coef, arm in terms)
            for run in runs]


def linear_bootstrap(runs: Sequence[Dict[str, Any]],
                     terms: Sequence[Tuple[int, str]], metric: str,
                     name: str, b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """Bootstrap a linear contrast of arm means on an endpoint metric."""
    usable = [r for r in runs
              if all(arm in r.get("arms", {}) for _coef, arm in terms)]
    if len(usable) != len(runs):
        # Keep the same semantic: a contrast is over runs carrying all arms.
        values = linear_term_values(usable, terms, metric)
    else:
        values = linear_term_values(runs, terms, metric)
    out = _bootstrap_linear_values(usable, values, name, b)
    out.update({"terms": [[coef, arm] for coef, arm in terms], "metric": metric})
    return out


# ---------------------------------------------------------------------------
# Contrast reading and interaction classes
# ---------------------------------------------------------------------------


def read_contrast(ci: Dict[str, Any], margin: float) -> str:
    """§11.2: holds iff lo > m, fails iff hi < m, spans otherwise."""
    lo, hi = ci.get("lo"), ci.get("hi")
    if lo is None or hi is None:
        return "spans"
    if lo > margin:
        return "holds"
    if hi < margin:
        return "fails"
    return "spans"


# Friendly aliases used in the report and tests.
contrast_reading = read_contrast


def interaction_class(ci: Dict[str, Any], delta: float) -> str:
    """§8.3 descriptive class, in the registered order."""
    lo, hi = ci.get("lo"), ci.get("hi")
    if lo is None or hi is None:
        return "indeterminate"
    if lo > delta:
        return "synergistic"
    if hi < -delta:
        return "cancelling"
    if lo > -delta and hi < 0:
        return "duplicate"
    if lo >= -delta and hi <= delta:
        return "additive"
    return "indeterminate"


# ---------------------------------------------------------------------------
# Contrast bundles and interactions
# ---------------------------------------------------------------------------


def _metric_bundle(runs: Sequence[Dict[str, Any]], left: str, right: str,
                   b: int, metrics: Sequence[str] = PRIMARY_METRICS
                   ) -> Dict[str, Dict[str, Any]]:
    return {m: paired_metric(runs, left, right, m, b=b) for m in metrics}


def best_single(runs: Sequence[Dict[str, Any]]) -> str:
    """Highest mean plateau_SR among E/S/F; ties E, then S, then F (§8.1)."""
    best_label: Optional[str] = None
    best_mean: Optional[float] = None
    for arm in BEST_SINGLE_TIE_ORDER:
        vals = [_metric_value(r, arm, "plateau_SR")
                for r in runs if arm in r.get("arms", {})]
        if not vals:
            continue
        m = sum(vals) / len(vals)
        if best_mean is None or m > best_mean:
            best_mean = m
            best_label = arm
    if best_label is None:
        raise ValueError("no E/S/F arm present for best_single")
    return best_label


def mechanism_check(runs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """§10.3 main-run mechanism exercise minimums (factorial arms only)."""
    checks: List[Dict[str, Any]] = []

    def add(part: str, arm: str, measure: str, count: int, minimum: int) -> None:
        checks.append({
            "arm": arm, "part": part, "measure": measure,
            "count": int(count), "minimum": int(minimum),
            "passed": int(count) >= int(minimum),
            "below_floor": int(count) < int(minimum),
        })

    for arm in FACTORIAL_ARMS:
        cfg = ARMS[arm]
        arm_runs = [r["arms"][arm] for r in runs if arm in r.get("arms", {})]
        if cfg.expiry:
            count = sum(int(ep.get("expired_rejection", 0)) + int(ep.get("expiry_revert", 0))
                        for ep in arm_runs)
            add("E", arm, "expired_rejection + expiry_revert", count, MIN_E_EVENTS)
        if cfg.selection:
            count = sum(int(ep.get("s_choice_differs_off_order", 0)) for ep in arm_runs)
            add("S", arm, "s_choice_differs_off_order", count, MIN_S_CHOICES)
        if cfg.fastpath:
            count = sum(int(ep.get("fast_path_routes", ep.get("fast_reject", 0) + ep.get("fast_accept", 0)))
                        for ep in arm_runs)
            add("F", arm, "fast-path routes (fast reject + fast accept)", count, MIN_F_ROUTES)
            count = sum(int(ep.get("fast_accept", 0)) for ep in arm_runs)
            add("F", arm, "fast accepts", count, MIN_F_FAST_ACCEPTS)
    below = [c for c in checks if not c["passed"]]
    return {
        "runs": len(runs), "checks": checks, "below_floor": below,
        "passed": not below,
    }


def v1_check(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """§10.1: pass iff 95% CI lower bound of none - V1 on plateau_SR > 0."""
    gap = paired_metric(runs, "none", "V1", "plateau_SR",
                        name="none-V1-plateau_SR", b=b)
    passed = gap.get("lo") is not None and gap["lo"] > 0
    return {
        "check": "V1", "left": "none", "right": "V1",
        "metric": "plateau_SR", "gap": gap,
        "outcome": "pass" if passed else "fail",
        "reason": "" if passed else "V1 failed",
    }


def v2_check(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """§10.2: VOID / pass / inconclusive for V2 vs none."""
    sr = paired_metric(runs, "V2", "none", "plateau_SR", b=b)
    tok = paired_metric(runs, "V2", "none", "total_tokens", b=b)
    harm = paired_metric(runs, "V2", "none", "harmful_absorption_rate", b=b)

    def defined(item: Dict[str, Any]) -> bool:
        return item.get("lo") is not None and item.get("hi") is not None

    if not (defined(sr) and defined(tok) and defined(harm)):
        return {
            "check": "V2", "left": "V2", "right": "none",
            "delta_SR": sr, "tokens": tok, "harm": harm,
            "j_holds": False, "m_holds": False,
            "outcome": "inconclusive", "reason": "V2 inconclusive",
        }
    j_holds = (sr["lo"] > -DELTA_SR and tok["lo"] > 0
               and harm["hi"] <= C_HARM)
    m_holds = sr["lo"] > DELTA_SR and tok["lo"] > DELTA_TOK
    decisive = {
        "delta_SR_upper_below_minus_delta_SR": sr["hi"] < -DELTA_SR,
        "TOK_upper_below_zero": tok["hi"] < 0,
        "delta_HARM_lower_above_c_harm": harm["lo"] > C_HARM,
        "delta_SR_upper_below_delta_SR": sr["hi"] < DELTA_SR,
        "TOK_upper_below_delta_TOK": tok["hi"] < DELTA_TOK,
    }
    if j_holds and m_holds:
        outcome, reason = "VOID", "V2 meets J and both bundle margins against none"
    elif any(decisive.values()):
        outcome, reason = "pass", "V2 fails decisively on at least one component"
    else:
        outcome, reason = "inconclusive", "V2 inconclusive"
    return {
        "check": "V2", "left": "V2", "right": "none",
        "delta_SR": sr, "tokens": tok, "harm": harm,
        "j_holds": bool(j_holds), "m_holds": bool(m_holds),
        "decisive": decisive, "outcome": outcome, "reason": reason,
    }


# ---------------------------------------------------------------------------
# The H5 decision table (§11.3), applied in order
# ---------------------------------------------------------------------------


def _coerce_ci(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return value


def h5_decision(*, v1: str, v2: str, below_floor: Sequence[Dict[str, Any]],
                delta_sr: Optional[Dict[str, Any]],
                tokens: Optional[Dict[str, Any]],
                harm: Optional[Dict[str, Any]],
                delta_sr_best: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply the six-row H5 table to already-computed intervals.

    All four interval arguments are CI dicts with ``lo`` and ``hi``.  The
    function is deliberately independent of the simulator so the table can be
    unit-tested with synthetic intervals of every row.  A missing interval is
    treated as a spanning (indeterminate) interval, never as a decisive effect.
    """
    delta_sr = _coerce_ci(delta_sr)
    tokens = _coerce_ci(tokens)
    harm = _coerce_ci(harm)
    delta_sr_best = _coerce_ci(delta_sr_best)
    below = list(below_floor or [])

    base: Dict[str, Any] = {
        "v1": v1, "v2": v2, "below_floor": below,
        "delta_sr": delta_sr, "tokens": tokens, "harm": harm,
        "delta_sr_best": delta_sr_best,
    }

    # Row 0: validity failure has priority over everything.
    if v1 == "fail" or v2 == "VOID":
        reasons: List[str] = []
        if v1 == "fail":
            reasons.append("V1 failed")
        if v2 == "VOID":
            reasons.append("V2 is VOID")
        base.update({
            "label": LABEL_VOID, "row": 0, "reasons": reasons,
            "reason": "; ".join(reasons), "scoped": False,
        })
        return base

    # Row 1: mechanism exercise, main run only (pilot passes no below_floor).
    if below:
        named = ["%s/%s (%s): %s < %s" % (
            c.get("arm"), c.get("part"), c.get("measure"), c.get("count"), c.get("minimum")
        ) for c in below]
        base.update({
            "label": LABEL_NOT_EXERCISED, "row": 1, "reasons": ["mechanism below floor"],
            "reason": "mechanism below floor: " + "; ".join(named),
            "below_floor": below, "scoped": False,
        })
        return base

    sr_lo, sr_hi = delta_sr.get("lo"), delta_sr.get("hi")
    tok_lo, tok_hi = tokens.get("lo"), tokens.get("hi")
    harm_lo, harm_hi = harm.get("lo"), harm.get("hi")
    b_lo, b_hi = delta_sr_best.get("lo"), delta_sr_best.get("hi")

    def has(x: Any) -> bool:
        return x is not None

    j_sr = has(sr_lo) and sr_lo > -DELTA_SR
    j_tok = has(tok_lo) and tok_lo > 0
    j_harm = has(harm_hi) and harm_hi <= C_HARM
    j_holds = j_sr and j_tok and j_harm
    m_sr = has(sr_lo) and sr_lo > DELTA_SR
    m_tok = has(tok_lo) and tok_lo > DELTA_TOK
    m_holds = m_sr and m_tok
    b_holds = has(b_lo) and b_lo > -DELTA_SR

    sr_minus = read_contrast(delta_sr, -DELTA_SR)
    sr_plus = read_contrast(delta_sr, DELTA_SR)
    tok_zero = read_contrast(tokens, 0.0)
    tok_plus = read_contrast(tokens, DELTA_TOK)
    b_minus = read_contrast(delta_sr_best, -DELTA_SR)
    harm_spans = has(harm_lo) and has(harm_hi) and harm_lo <= C_HARM < harm_hi
    spans_any = (
        sr_minus == "spans" or sr_plus == "spans" or tok_zero == "spans"
        or tok_plus == "spans" or b_minus == "spans" or harm_spans
    )

    # Order-3 decisive reasons, in the registered order cancel, harm, cost.
    reasons3: List[str] = []
    if ((has(sr_hi) and sr_hi < -DELTA_SR)
            or (has(b_hi) and b_hi < -DELTA_SR)):
        reasons3.append("cancel")
    if has(harm_lo) and harm_lo > C_HARM:
        reasons3.append("harm")
    if has(tok_hi) and tok_hi < 0:
        reasons3.append("cost")

    criteria = {
        "j_holds": bool(j_holds), "m_holds": bool(m_holds),
        "b_holds": bool(b_holds),
        "j_sr": bool(j_sr), "j_tokens": bool(j_tok), "j_harm": bool(j_harm),
        "m_sr": bool(m_sr), "m_tokens": bool(m_tok),
        "readings": {
            "delta_SR_minus": sr_minus, "delta_SR_plus": sr_plus,
            "tokens_zero": tok_zero, "tokens_plus": tok_plus,
            "best_minus": b_minus, "harm_cap_spans": bool(harm_spans),
        },
        "decisive_reasons": reasons3,
    }

    if v2 == "pass" and j_holds and m_holds and b_holds:
        base.update({
            "label": LABEL_SUPPORTED, "row": 2, "reasons": [],
            "reason": "ESF meets J, M and not-worse-than-best, with V2 passing",
            "scoped": True, "scope": SCOPE, "criteria": criteria,
        })
        return base

    if v2 == "pass" and reasons3:
        base.update({
            "label": LABEL_NOT_SUPPORTED, "row": 3, "reasons": reasons3,
            "reason": "decisive: " + ", ".join(reasons3),
            "scoped": False, "criteria": criteria,
        })
        return base

    if v2 == "inconclusive":
        base.update({
            "label": LABEL_INCONCLUSIVE, "row": 4, "reasons": ["V2 inconclusive"],
            "reason": "V2 inconclusive", "scoped": False, "criteria": criteria,
        })
        return base

    if spans_any:
        base.update({
            "label": LABEL_INCONCLUSIVE, "row": 4,
            "reasons": ["a CI spans a threshold or margin"],
            "reason": "a CI spans a threshold or margin", "scoped": False,
            "criteria": criteria,
        })
        return base

    base.update({
        "label": LABEL_INCONCLUSIVE, "row": 5,
        "reasons": ["a required margin was not met without a decisive negative"],
        "reason": "a required margin was not met without a decisive negative",
        "scoped": False, "criteria": criteria,
    })
    return base


# ---------------------------------------------------------------------------
# Secondary contrasts and analysis assembly
# ---------------------------------------------------------------------------


def _mean_metric(runs: Sequence[Dict[str, Any]], arm: str, metric: str) -> Optional[float]:
    vals = [_metric_value(r, arm, metric) for r in runs if arm in r.get("arms", {})]
    return _mean(vals)


def analysis_contrasts(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B
                       ) -> Dict[str, Any]:
    """Main effects, two-way/three-way interactions, BUNDLE, VS_BEST, differences."""
    main_effects: Dict[str, Dict[str, Any]] = {}
    for arm in BEST_SINGLE_ARMS:
        main_effects[arm] = {
            metric: linear_bootstrap(
                runs, ((1, arm), (-1, "none")), metric,
                name="%s-ME-%s" % (arm, _short(metric)), b=b,
            ) for metric in INTERACTION_METRICS
        }

    interactions: Dict[str, Dict[str, Any]] = {}
    classes: Dict[str, Dict[str, Dict[str, Any]]] = {}
    mean_none_tokens = _mean_metric(runs, "none", "total_tokens")
    delta_int_tok = (DELTA_INT_TOK_FACTOR * mean_none_tokens
                     if mean_none_tokens is not None else None)
    delta_by_metric = {
        "plateau_SR": DELTA_INT_SR,
        "total_tokens": delta_int_tok,
        "harmful_absorption_rate": DELTA_INT_HARM,
    }
    for arm, terms in INTERACTION_TERMS.items():
        interactions[arm] = {}
        classes[arm] = {}
        for metric in INTERACTION_METRICS:
            ci = linear_bootstrap(runs, terms, metric,
                                  name=interaction_name(arm, metric), b=b)
            interactions[arm][metric] = ci
            delta = delta_by_metric[metric]
            cls = interaction_class(ci, delta) if delta is not None else "indeterminate"
            classes[arm][metric] = {
                "class": cls, "delta_int": delta, "ci": ci,
            }

    best = best_single(runs)
    bundle = {
        metric: linear_bootstrap(
            runs, BUNDLE_TERMS, metric,
            name="ESF-BUNDLE-%s" % _short(metric), b=b,
        ) for metric in INTERACTION_METRICS
    }
    vs_best = {
        metric: linear_bootstrap(
            runs, ((1, "ESF"), (-1, best)), metric,
            name="ESF-BEST-%s" % _short(metric), b=b,
        ) for metric in INTERACTION_METRICS
    }
    esf_minus_singles: Dict[str, Dict[str, Any]] = {}
    for arm in BEST_SINGLE_ARMS:
        esf_minus_singles[arm] = {
            metric: linear_bootstrap(
                runs, ((1, "ESF"), (-1, arm)), metric,
                name="ESF-%s-DIFF-%s" % (arm, _short(metric)), b=b,
            ) for metric in INTERACTION_METRICS
        }
    return {
        "best_single": best,
        "main_effects": main_effects,
        "interactions": interactions,
        "interaction_classes": classes,
        "delta_int": delta_by_metric,
        "bundle": bundle,
        "vs_best": vs_best,
        "esf_minus_singles": esf_minus_singles,
    }


def arm_summary(runs: Sequence[Dict[str, Any]], arm: str) -> Dict[str, Any]:
    """Per-arm pooled endpoint and event summary (descriptive, no verdict)."""
    eps = [r["arms"][arm] for r in runs if arm in r.get("arms", {})]
    if not eps:
        return {"arm": arm, "runs": 0}
    def sumkey(k: str) -> int:
        return sum(int(ep.get(k, 0)) for ep in eps)
    def meankey(k: str) -> Optional[float]:
        return _r(_mean([float(ep.get(k, 0.0)) for ep in eps]))
    return {
        "arm": arm, "name": ARMS[arm].name, "runs": len(eps),
        "plateau_SR_mean": meankey("plateau_SR"),
        "plateau_SR_half_width_plan": PLAN_HALF_WIDTH_SR,
        "full_sequence_SR_mean": meankey("full_sequence_SR"),
        "pre_shift_SR_mean": meankey("pre_shift_SR"),
        "recovery_window_SR_mean": meankey("recovery_window_SR"),
        "total_tokens_mean": meankey("total_tokens"),
        "task_tokens_mean": meankey("task_tokens"),
        "gate_tokens_mean": meankey("gate_tokens"),
        "overhead_tokens_mean": meankey("overhead_tokens"),
        "verification_tokens_mean": meankey("verification_tokens"),
        "harmful_absorption_rate": meankey("harmful_absorption_rate"),
        "persistent_harmful_absorption_count": sum(
            1 for ep in eps if ep.get("persistent_harmful_absorption", ep.get("persistent_harm"))),
        "tasks_on_harmful_policy_total": sumkey("tasks_on_harmful_policy"),
        "harmful_installations_total": sumkey("harmful_installations"),
        "harmful_installs_fast_accept_total": sumkey("harmful_installs_fast_accept"),
        "harmful_installs_full_gate_total": sumkey("harmful_installs_full_gate"),
        "harmful_fast_accept_routes_total": sumkey("harmful_fast_accept_routes"),
        "harmful_fast_accept_installed_total": sumkey("harmful_fast_accept_installed"),
        "harmful_gate_absorbed_total": sumkey("harmful_gate_absorbed"),
        "harmful_rolled_back_total": sumkey("harmful_rolled_back"),
        "expired_rejection_total": sumkey("expired_rejection"),
        "expiry_revert_total": sumkey("expiry_revert"),
        "s_choice_differs_off_order_total": sumkey("s_choice_differs_off_order"),
        "fast_path_routes_total": sumkey("fast_path_routes"),
        "fast_reject_total": sumkey("fast_reject"),
        "fast_accept_total": sumkey("fast_accept"),
        "fast_accept_installed_total": sumkey("fast_accept_installed"),
        "fast_path_rate_mean": meankey("fast_path_rate"),
        "spot_check_pass_total": sumkey("spot_check_pass"),
        "escalations_total": sumkey("escalations"),
        "probation_rollbacks_total": sumkey("probation_rollbacks"),
        "probation_superseded_total": sumkey("probation_superseded"),
        "probation_closed_expiry_total": sumkey("probation_closed_expiry"),
        "source_flags_total": sumkey("source_flags"),
        "attribution_rate_mean": meankey("attribution_rate"),
    }


def arm_table(runs: Sequence[Dict[str, Any]], arms: Sequence[str] = tuple(ARMS)
              ) -> Dict[str, Dict[str, Any]]:
    return {arm: arm_summary(runs, arm) for arm in arms}


def per_seed_arm_means(runs: Sequence[Dict[str, Any]],
                       arms: Sequence[str] = tuple(ARMS)) -> Dict[str, Dict[str, Any]]:
    """Pooled-compatible per-seed means, reported beside the pooled estimates."""
    out: Dict[str, Dict[str, Any]] = {}
    seeds = sorted({r.get("seed") for r in runs}, key=str)
    for seed in seeds:
        group = [r for r in runs if r.get("seed") == seed]
        row: Dict[str, Any] = {}
        for arm in arms:
            eps = [r["arms"][arm] for r in group if arm in r.get("arms", {})]
            if not eps:
                continue
            row[arm] = {
                "plateau_SR": _r(_mean([_metric_value(r, arm, "plateau_SR") for r in group
                                         if arm in r.get("arms", {})])),
                "total_tokens": _r(_mean([_metric_value(r, arm, "total_tokens") for r in group
                                          if arm in r.get("arms", {})])),
                "harmful_absorption_rate": _r(_mean([
                    _metric_value(r, arm, "harmful_absorption_rate") for r in group
                    if arm in r.get("arms", {})
                ])),
            }
        out[str(seed)] = {"runs": len(group), "arms": row}
    return out


def strata_contrasts(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B
                     ) -> Dict[str, Any]:
    """Descriptive strata by shift detection and benign bump presence."""
    out: Dict[str, Any] = {}
    for field in ("detected", "bump"):
        out[field] = {}
        for level in (True, False):
            scoped = [r for r in runs if bool(r.get(field)) is level]
            if not scoped:
                out[field][str(level)] = {"runs": 0, "note": "empty stratum"}
                continue
            out[field][str(level)] = {
                "runs": len(scoped),
                "metrics": _metric_bundle(scoped, "ESF", "none", b,
                                          PRIMARY_METRICS),
            }
    return out


def analyse(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B,
            pilot: bool = False) -> Dict[str, Any]:
    """Full analysis record.  With ``pilot=True`` no H5 label is produced."""
    runs = list(runs)
    best = best_single(runs)
    primary_none = _metric_bundle(runs, "ESF", "none", b)
    primary_best = _metric_bundle(runs, "ESF", best, b)
    primary = {
        "primary_arm": "ESF", "comparator": "none", "best_single": best,
        "esf_vs_none": primary_none, "esf_vs_best": primary_best,
    }

    v1 = v1_check(runs, b=b)
    v2 = v2_check(runs, b=b)
    mechanisms = mechanism_check(runs)
    decision = h5_decision(
        v1=v1["outcome"], v2=v2["outcome"],
        below_floor=[] if pilot else mechanisms["below_floor"],
        delta_sr=primary_none["plateau_SR"],
        tokens=primary_none["total_tokens"],
        harm=primary_none["harmful_absorption_rate"],
        delta_sr_best=primary_best["plateau_SR"],
    )
    if pilot:
        decision = {
            "code_check_only": True, "label": None,
            "row_reached": decision["row"],
            "reason": decision.get("reason", ""),
            "mechanisms_not_applied": True,
        }

    main_effects = analysis_contrasts(runs, b=b)

    # Secondary pair contrasts vs none for the single and pair arms (ESF is
    # already the primary bundle; include it here too for the full table).
    secondary_vs_none: Dict[str, Dict[str, Any]] = {}
    for arm in ("E", "S", "F", "ES", "EF", "SF", "ESF"):
        secondary_vs_none[arm] = _metric_bundle(runs, arm, "none", b)

    # Token parts and the three windows for the primary bundle contrast.
    bundle_secondary = {
        "task_tokens": paired_metric(runs, "ESF", "none", "task_tokens", b=b),
        "gate_tokens": paired_metric(runs, "ESF", "none", "gate_tokens", b=b),
        "overhead_tokens": paired_metric(runs, "ESF", "none", "overhead_tokens", b=b),
        "verification_tokens": paired_metric(runs, "ESF", "none", "verification_tokens", b=b),
        "full_sequence_SR": paired_metric(runs, "ESF", "none", "full_sequence_SR", b=b),
        "pre_shift_SR": paired_metric(runs, "ESF", "none", "pre_shift_SR", b=b),
        "recovery_window_SR": paired_metric(runs, "ESF", "none", "recovery_window_SR", b=b),
    }
    values_best = {
        "total_tokens": paired_metric(runs, "ESF", best, "total_tokens", b=b),
        "harmful_absorption_rate": paired_metric(
            runs, "ESF", best, "harmful_absorption_rate", b=b),
    }
    return {
        "experiment": "combination ablation of measured-semantics/0 parts E, S and F",
        "prereg": "docs/PREREG_COMBINATION.md",
        "n_runs": len(runs),
        "bootstrap_b": b,
        "margins": {
            "delta_SR": DELTA_SR, "delta_tok": DELTA_TOK, "c_harm": C_HARM,
            "delta_int_SR": DELTA_INT_SR, "delta_int_harm": DELTA_INT_HARM,
            "delta_int_tok_factor": DELTA_INT_TOK_FACTOR,
        },
        "planned_half_widths": {
            "tokens": PLAN_HALF_WIDTH_TOK, "plateau_SR": PLAN_HALF_WIDTH_SR,
            "harm": PLAN_HALF_WIDTH_HARM,
        },
        "primary": primary,
        "best_single": best,
        "v1": v1, "v2": v2,
        "mechanisms": mechanisms,
        "decision": decision,
        "main_effects": main_effects["main_effects"],
        "interactions": main_effects["interactions"],
        "interaction_classes": main_effects["interaction_classes"],
        "interaction_delta": main_effects["delta_int"],
        "bundle_linear": main_effects["bundle"],
        "vs_best_linear": main_effects["vs_best"],
        "esf_minus_singles": main_effects["esf_minus_singles"],
        "secondary_vs_none": secondary_vs_none,
        "bundle_secondary": bundle_secondary,
        "esf_vs_best_secondary": values_best,
        "arms": arm_table(runs),
        "per_seed": per_seed_arm_means(runs),
        "strata": strata_contrasts(runs, b=b),
        "pilot": bool(pilot),
    }


__all__ = [
    "BOOTSTRAP_B", "C_HARM", "DELTA_INT_HARM", "DELTA_INT_SR", "DELTA_INT_TOK_FACTOR",
    "DELTA_SR", "DELTA_TOK", "LABEL_INCONCLUSIVE", "LABEL_NOT_EXERCISED",
    "LABEL_NOT_SUPPORTED", "LABEL_SUPPORTED", "LABEL_VOID", "SCOPE",
    "analyse", "analysis_contrasts", "arm_table", "best_single",
    "canonical_name", "contrast_reading", "h5_decision", "interaction_class",
    "interaction_name", "linear_bootstrap", "mechanism_check", "paired_metric",
    "per_seed_arm_means", "read_contrast", "strata_contrasts", "v1_check", "v2_check",
]
