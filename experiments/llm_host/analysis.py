"""Analysis and decision rules of experiment 4 (PREREG_LLM_HOST §8-§13, §16).

Implements ``docs/PREREG_LLM_HOST.md`` §8 (endpoints), §9.2-§9.4 (power, registered
sample, non-saturation), §10 (margins, noise floor, heterogeneity note), §11 (V1 and
V2), §12 (estimates, CIs, the rule table and the R4 reason codes), §13 (cost cap and
missing runs) and §16 (reporting wording). It is a port of
``experiments/budget/analysis.py``, the experiment-3 reference, with exactly these
changes:

- the bootstrap is stratified by **tool** instead of by seed (runs resampled within
  each of the two simulated tools, the same resampled runs for both arms), seeded
  with ``stable_int("llmhost-bootstrap", contrast)``;
- every contrast carries the ratio metrics of the measured ledger *and* of the
  proxy-only ledger of §7 (``*_proxy``), plus the same three difference metrics;
- R3 requires a **decisive** failure of NI or SAFE (§12, §18 item 9): "not shown"
  goes to R4, whose reason codes are always stated;
- the headline can be overridden by V2 being inconclusive, by the cost cap of §13
  and by five or more missing runs (§13), in addition to the V rule;
- per-tool and per-seed means, the heterogeneity note of §10, and the model-call
  figures of §8.3 are reported.

The unit of analysis is the run (100 tasks, 40 candidates). Contrasts are paired per
run: every arm of a run shares the stream, the arrival order and the task draws.
The primary contrast is D2 ``repro_guarded_fast_path`` vs C ``always_full_gate``,
and only that contrast can produce a headline (§4.1, §12). Every other contrast --
D2 vs V2, D2 vs C per tool, the ``k_s`` and ``k_e`` strata, C vs A -- is labelled
secondary or report-only and never carries a headline.

Nothing here is normative: the receiver rules of this experiment are not part of
``SPEC.md`` or of the wire protocol. The result is one simulated experiment with two
simulated tools, synthetic peers and forged claims.
"""

from __future__ import annotations

import random
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from experiments.timeout_recovery.host import stable_int

# ``_r`` (6 d.p. rounding) and ``_percentiles`` (the experiment-3 percentile indices)
# are imported unchanged from the reference implementation; the bootstrap itself is
# re-implemented here because the stratum and the metric list change (§12).
from experiments.budget.analysis import _percentiles, _r

from .sim import ARMS, ARM_ORDER
from .tools import TOOLS

# ---------------------------------------------------------------------------
# Constants (§10, §12, §13)
# ---------------------------------------------------------------------------

#: §12: bootstrap resamples.
BOOTSTRAP_B = 2000

#: §10 margins. No other margin appears in the pre-registration.
DELTA_TOK = 0.10
DELTA_SR = 0.05
C_HARM = 0.10

#: §10 noise floor: a realised primary token half-width above this is flagged; the
#: realised ``Δ_SR`` half-width is merely reported against 0.053.
TOK_HALF_WIDTH_FLAG = 0.093
SR_HALF_WIDTH_PLAN = 0.053

#: §9.4: a realised C or D2 mean ``plateau_SR`` outside this band is saturation.
SATURATION_BOUNDS = (0.10, 0.90)

#: §13: five or more missing runs (more than 10% of 40) give R4 ``infrastructure``.
MISSING_RUNS_LIMIT = 5

#: §13: the runner's stop reason after the hard token or spend cap is reached.
STOP_COST_CAP = "cost_cap_reached"

CONTROL_ARM = "C"
PRIMARY_ARM = "D2"
V1_ARM = "V1"
V2_ARM = "V2"
NO_SHARING_ARM = "A"

#: Verdict labels, verbatim from §12 (R1a carries the §16 "under an LLM host" limit).
LABEL_VOID = "VOID"
LABEL_R1A = ("supported: the repro fast path reduces total run tokens by at least the "
             "margin, with non-inferior plateau SR and harm within the cap, under an "
             "LLM host")
LABEL_R1B = "positive but below the 0.10 token margin; not practically significant"
LABEL_R3_PREFIX = "not supported: the fast path fails the joint criterion"
LABEL_R2 = "equivalent within ±0.10 relative total tokens"
LABEL_R4 = "undetermined"

#: §8.3 wording for endpoints that are reported without a verdict.
RULE_NO_VERDICT = "n/a"
LABEL_REPORTED = "reported, no verdict (§8.3)"

#: R3 reason codes, in the registered order (§12).
REASON_MORE_TOKENS = "more_tokens"
REASON_SR_INFERIOR = "plateau_SR_inferior"
REASON_HARM = "harm_cap_breached"
REASON_ORDER = (REASON_MORE_TOKENS, REASON_SR_INFERIOR, REASON_HARM)

#: R4 reason codes, in the registered order (§12, §13). One or more are always stated.
REASON_TOKEN_CI = "token_ci_crosses_margin"
REASON_NI_NOT_SHOWN = "ni_not_shown"
REASON_SAFE_NOT_SHOWN = "safe_not_shown"
REASON_V2_INCONCLUSIVE = "v2_inconclusive"
REASON_COST_CAP = "cost_cap_reached"
REASON_INFRASTRUCTURE = "infrastructure"
R4_REASON_ORDER = (REASON_TOKEN_CI, REASON_NI_NOT_SHOWN, REASON_SAFE_NOT_SHOWN,
                   REASON_V2_INCONCLUSIVE, REASON_COST_CAP, REASON_INFRASTRUCTURE)

#: The R4 codes that follow from the primary contrast's own intervals (§12). When the
#: headline is capped at R4 by an override, these still apply and are still stated: §12
#: asks for every applicable code, not only the one that triggered the override.
R4_CONTRAST_REASONS: Tuple[str, ...] = (REASON_TOKEN_CI, REASON_NI_NOT_SHOWN,
                                       REASON_SAFE_NOT_SHOWN)

#: Statistics carried by every contrast. The first group is reduced with the §8.1
#: ratio of paired sums (``1 - sum(X) / sum(C)``), the second group as a mean of
#: paired per-run differences. The ``*_proxy`` entries are the report-only proxy-only
#: ledger of §7 / §8.3.
RATIO_METRICS: Tuple[str, ...] = (
    "total_tokens", "task_tokens", "gate_tokens", "repro_overhead_tokens",
    "verification_tokens", "total_tokens_proxy", "verification_tokens_proxy",
    "gate_tokens_proxy",
)
DIFF_METRICS: Tuple[str, ...] = ("plateau_SR", "full_sequence_SR", "harmful_absorbed")
N_RATIO = len(RATIO_METRICS)
N_COLUMNS = 2 * N_RATIO + len(DIFF_METRICS)

#: §8.3 token parts reported for D2 vs C and V2 vs C (the §8.1 ratio formula).
TOKEN_PARTS: Tuple[str, ...] = ("gate_tokens", "repro_overhead_tokens",
                                "verification_tokens", "task_tokens")

#: §7 / §8.3: the proxy-only ledger reported next to the measured one.
PROXY_METRICS: Tuple[str, ...] = ("total_tokens_proxy", "verification_tokens_proxy",
                                 "gate_tokens_proxy")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _mean(xs: Sequence[float]) -> Optional[float]:
    return _r(sum(xs) / len(xs)) if xs else None


def _rate(xs: Sequence[float]) -> Optional[float]:
    return _mean([1.0 if x else 0.0 for x in xs])


def _arm_order(arms: Sequence[str]) -> List[str]:
    return [a for a in ARM_ORDER if a in arms] + sorted(a for a in arms if a not in ARM_ORDER)


def _metric(arm: str, ep: Dict[str, Any], name: str) -> float:
    """One endpoint value as a float; a missing metric is an error, never a zero."""
    try:
        return float(ep[name])
    except KeyError:
        raise ValueError(f"endpoint of arm {arm!r} carries no {name!r}") from None


def _tool_order(tools: Iterable[str]) -> List[str]:
    seen = list(dict.fromkeys(tools))
    return [t for t in TOOLS if t in seen] + sorted(t for t in seen if t not in TOOLS)


def normalise_runs(per_run_endpoints: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Accept ``simulate_run`` records or bare ``run_endpoints`` dicts (§8 unit = run).

    Each returned record is ``{"tool", "seed", "run", "k_e", "k_s", "arms", "calls"}``.
    A bare ``{arm: endpoint}`` dict is used as is; ``tool``/``seed``/``run``/``k_e``/
    ``k_s`` are taken from the record, else from an endpoint. The tool is the bootstrap
    stratum of §12, so a record without one is rejected instead of silently pooled.
    """
    out: List[Dict[str, Any]] = []
    for index, rec in enumerate(per_run_endpoints):
        if not isinstance(rec, dict):
            raise TypeError(f"run record {index} is not a dict")
        arms = rec.get("arms")
        if not isinstance(arms, dict):
            arms = {k: v for k, v in rec.items()
                    if isinstance(v, dict) and "plateau_SR" in v}
        if not arms:
            raise ValueError(f"run record {index} carries no arm endpoints")
        first = arms[_arm_order(arms)[0]]
        control = arms.get(CONTROL_ARM, first)
        tool = rec.get("tool", control.get("tool", first.get("tool", "")))
        seed = rec.get("seed", control.get("seed", first.get("seed", index)))
        run = rec.get("run", control.get("run", first.get("run", index)))
        out.append({
            "tool": str(tool),
            "seed": seed,
            "run": run,
            "k_e": int(rec.get("k_e", control.get("k_e", 0)) or 0),
            "k_s": int(rec.get("k_s", control.get("k_s", 0)) or 0),
            "arms": arms,
            "calls": rec.get("calls"),
        })
    return out


# ---------------------------------------------------------------------------
# Paired stratified percentile bootstrap (§8.1, §12)
# ---------------------------------------------------------------------------


def _row(left: Dict[str, Any], right: Dict[str, Any], left_arm: str = "",
         right_arm: str = "") -> Tuple[float, ...]:
    """The per-run paired record: X sums, C sums, then the paired differences."""
    row = [_metric(left_arm, left, m) for m in RATIO_METRICS]
    row.extend(_metric(right_arm, right, m) for m in RATIO_METRICS)
    for m in DIFF_METRICS:
        row.append(_metric(left_arm, left, m) - _metric(right_arm, right, m))
    return tuple(row)


def _stats(acc: Sequence[float], n_units: int) -> Dict[str, float]:
    """§8.1: ratio of paired sums for token counts, mean paired difference for the rest."""
    out: Dict[str, float] = {}
    for i, m in enumerate(RATIO_METRICS):
        c = acc[N_RATIO + i]
        out[m] = 1.0 - acc[i] / c if c else 0.0
    for j, m in enumerate(DIFF_METRICS):
        out[m] = acc[2 * N_RATIO + j] / n_units if n_units else 0.0
    return out


def _usable_runs(runs: Sequence[Dict[str, Any]], left: str,
                 right: str) -> List[Dict[str, Any]]:
    """Runs carrying both arms, in a fixed order, so the result never depends on input
    order (a shuffled input gives identical draws)."""
    usable = [r for r in runs if left in r["arms"] and right in r["arms"]]
    return sorted(usable, key=lambda r: (str(r.get("tool", "")), str(r.get("seed", "")),
                                         str(r.get("run", ""))))


def paired_bootstrap(runs: Sequence[Dict[str, Any]], left: str, right: str,
                     name: str, b: int = BOOTSTRAP_B
                     ) -> Tuple[Dict[str, Dict[str, float]], Dict[str, Any]]:
    """Point estimate, 95% CI and half-width of every statistic of one contrast.

    Runs are resampled within each tool, the same resampled runs for both arms, so the
    numerator and the denominator of the §8.1 token ratio are recomputed together on
    every resample. If any stratum (tool) holds fewer than two runs of the contrast,
    the scope is resampled as a single pool with a note instead of crashing.
    """
    usable = _usable_runs(runs, left, right)
    metrics = RATIO_METRICS + DIFF_METRICS
    meta: Dict[str, Any] = {
        "contrast": name,
        "left": left,
        "right": right,
        "runs": len(usable),
        "b": b,
        "seed": f"stable_int('llmhost-bootstrap', {name!r})",
        "stratum": "tool",
        "stratified": True,
        "note": "",
    }
    if not usable:
        zero = {"estimate": 0.0, "lo": 0.0, "hi": 0.0, "half_width": 0.0}
        meta.update(runs=0, stratified=False, per_tool={}, undefined_parts=[],
                    left_means={m: None for m in RATIO_METRICS},
                    right_sums={m: 0.0 for m in RATIO_METRICS},
                    note="no run carries both arms of this contrast; estimates are 0.0")
        return {m: dict(zero) for m in metrics}, meta

    rows_by_tool: Dict[str, List[Tuple[float, ...]]] = {}
    for r in usable:
        rows_by_tool.setdefault(str(r["tool"]), []).append(
            _row(r["arms"][left], r["arms"][right], left, right))
    tool_keys = _tool_order(rows_by_tool)
    sizes = {t: len(rows_by_tool[t]) for t in tool_keys}
    groups = {t: rows_by_tool[t] for t in tool_keys}
    if min(sizes.values()) < 2:
        pooled = [row for t in tool_keys for row in rows_by_tool[t]]
        groups = {"*": pooled}
        sizes = {"*": len(pooled)}
        tool_keys = ["*"]
        meta.update(stratified=False,
                    note=("a stratum (tool) holds fewer than 2 runs: the contrast is "
                          "resampled as one pool (unstratified fallback), never a crash"))
    cols = {t: tuple(tuple(row[j] for row in groups[t]) for j in range(N_COLUMNS))
            for t in tool_keys}

    rng = random.Random(stable_int("llmhost-bootstrap", name))
    units = len(usable)
    draws: Dict[str, List[float]] = {m: [] for m in metrics}
    for _ in range(b):
        acc = [0.0] * N_COLUMNS
        for t in tool_keys:
            m_t = sizes[t]
            idx = [rng.randrange(m_t) for _ in range(m_t)]
            for j, col in enumerate(cols[t]):
                acc[j] += sum(map(col.__getitem__, idx))
        for stat_name, value in _stats(acc, units).items():
            draws[stat_name].append(value)

    total = [0.0] * N_COLUMNS
    for r in usable:
        for j, v in enumerate(_row(r["arms"][left], r["arms"][right], left, right)):
            total[j] += v
    point = _stats(total, units)

    out: Dict[str, Optional[Dict[str, float]]] = {}
    for m in metrics:
        lo, hi = _percentiles(draws[m], b)
        out[m] = {"estimate": _r(point[m]), "lo": _r(lo), "hi": _r(hi),
                  "half_width": _r((hi - lo) / 2)}
    # A ratio of paired sums is undefined when the right-hand arm sums to zero for that
    # metric (e.g. C is never charged ``repro_overhead_tokens``): report ``None``, never
    # a spurious ``1 - 0/0 = 0``. The left-hand mean is kept for the "n/a" wording.
    undefined = [m for i, m in enumerate(RATIO_METRICS) if not total[N_RATIO + i]]
    for m in undefined:
        out[m] = None
    meta["undefined_parts"] = undefined
    meta["left_means"] = {m: _mean([_metric(left, r["arms"][left], m) for r in usable])
                          for m in RATIO_METRICS}
    meta["right_sums"] = {m: _r(total[N_RATIO + i]) for i, m in enumerate(RATIO_METRICS)}
    meta["per_tool"] = {t: sizes[t] for t in _tool_order(sizes)}
    return out, meta


def per_tool_estimates(runs: Sequence[Dict[str, Any]], left: str,
                       right: str) -> Dict[str, Dict[str, Any]]:
    """Per-tool means of the primary statistics (§12: reported, no verdict)."""
    usable = _usable_runs(runs, left, right)
    buckets: Dict[str, List[Tuple[float, ...]]] = {}
    for r in usable:
        buckets.setdefault(str(r["tool"]), []).append(
            _row(r["arms"][left], r["arms"][right], left, right))
    out: Dict[str, Dict[str, Any]] = {}
    for tool in _tool_order(buckets):
        rows = buckets[tool]
        total = [sum(row[j] for row in rows) for j in range(N_COLUMNS)]
        st = _stats(total, len(rows))
        out[tool] = {"runs": len(rows),
                     "rel_token_reduction": _r(st["total_tokens"]),
                     "delta_SR": _r(st["plateau_SR"]),
                     "harm_difference": _r(st["harmful_absorbed"])}
    return out


def per_seed_estimates(runs: Sequence[Dict[str, Any]], left: str,
                       right: str) -> Dict[str, Dict[str, Any]]:
    """Per-seed means of the same primary statistics (§12: reported, no verdict)."""
    usable = _usable_runs(runs, left, right)
    buckets: Dict[Any, List[Tuple[float, ...]]] = {}
    for r in usable:
        buckets.setdefault(r["seed"], []).append(
            _row(r["arms"][left], r["arms"][right], left, right))
    out: Dict[str, Dict[str, Any]] = {}
    for seed in sorted(buckets, key=str):
        rows = buckets[seed]
        total = [sum(row[j] for row in rows) for j in range(N_COLUMNS)]
        st = _stats(total, len(rows))
        out[str(seed)] = {"runs": len(rows),
                          "rel_token_reduction": _r(st["total_tokens"]),
                          "delta_SR": _r(st["plateau_SR"]),
                          "harm_difference": _r(st["harmful_absorbed"])}
    return out


# ---------------------------------------------------------------------------
# Contrasts and the rule table (§12)
# ---------------------------------------------------------------------------


def r4_reason_codes(tokens: Dict[str, float], non_inferior: bool, safe: bool,
                    ni_decisive_fail: bool = False, safe_decisive_fail: bool = False,
                    delta_tok: float = DELTA_TOK) -> List[str]:
    """§12 R4 reason codes that follow from the primary contrast's own intervals."""
    lo, hi = tokens["lo"], tokens["hi"]
    codes: List[str] = []
    if not (lo > 0 or hi < 0 or (-delta_tok <= lo and hi <= delta_tok)):
        codes.append(REASON_TOKEN_CI)
    if not non_inferior and not ni_decisive_fail:
        codes.append(REASON_NI_NOT_SHOWN)
    if not safe and not safe_decisive_fail:
        codes.append(REASON_SAFE_NOT_SHOWN)
    return codes


def rule_of(tokens: Dict[str, float], non_inferior: bool, safe: bool,
            ni_decisive_fail: bool = False, safe_decisive_fail: bool = False,
            delta_tok: float = DELTA_TOK) -> Tuple[str, str, List[str]]:
    """§12 rows R1a, R1b, R3, R2, R4 in the registered order (row V is separate).

    R3 fires only on a **decisive** failure (§12, §18 item 9): the token CI upper
    bound below zero, or the ``Δ_SR`` CI upper bound below ``-δ_SR``, or the harm CI
    lower bound above ``c_harm``. "Not shown" goes to R4 with its reason codes.
    """
    lo, hi, est = tokens["lo"], tokens["hi"], tokens["estimate"]
    if lo > 0 and est >= delta_tok and non_inferior and safe:
        return "R1a", LABEL_R1A, []
    if lo > 0 and est < delta_tok and non_inferior and safe:
        return "R1b", LABEL_R1B, []
    reasons: List[str] = []
    if hi < 0:
        reasons.append(REASON_MORE_TOKENS)
    if ni_decisive_fail:
        reasons.append(REASON_SR_INFERIOR)
    if safe_decisive_fail:
        reasons.append(REASON_HARM)
    if reasons:
        ordered = [r for r in REASON_ORDER if r in reasons]
        return "R3", f"{LABEL_R3_PREFIX} ({', '.join(ordered)})", ordered
    if -delta_tok <= lo and hi <= delta_tok and non_inferior and safe:
        return "R2", LABEL_R2, []
    return "R4", LABEL_R4, r4_reason_codes(tokens, non_inferior, safe,
                                          ni_decisive_fail, safe_decisive_fail,
                                          delta_tok)


def contrast(runs: Sequence[Dict[str, Any]], left: str, right: str, name: str,
             role: str = "secondary", b: int = BOOTSTRAP_B, apply_rule: bool = True,
             note: str = "") -> Dict[str, Any]:
    """One paired contrast: the three joint statistics of §8.1 plus the §8.3 parts."""
    stats, meta = paired_bootstrap(runs, left, right, name, b=b)
    tok = stats["total_tokens"]
    dsr = stats["plateau_SR"]
    harm = stats["harmful_absorbed"]
    non_inferior = dsr["lo"] > -DELTA_SR
    ni_decisive_fail = dsr["hi"] < -DELTA_SR
    safe = harm["hi"] <= C_HARM
    safe_decisive_fail = harm["lo"] > C_HARM
    rule, label, reasons = rule_of(tok, non_inferior, safe, ni_decisive_fail,
                                  safe_decisive_fail)
    if not apply_rule:
        rule, label, reasons = RULE_NO_VERDICT, LABEL_REPORTED, []
    return {
        "contrast": name,
        "left": left,
        "right": right,
        "role": role,
        "runs": meta["runs"],
        "b": meta["b"],
        "bootstrap_seed": meta["seed"],
        "stratified": meta["stratified"],
        "bootstrap_stratum": meta["stratum"],
        "bootstrap_note": meta["note"] or note,
        "tokens": {
            "rel_token_reduction": tok,
            "noisier_than_planned": tok["half_width"] > TOK_HALF_WIDTH_FLAG,
            "half_width_flag": TOK_HALF_WIDTH_FLAG,
            "formula": ("1 - sum(total_tokens(X)) / sum(total_tokens(C)) over the "
                        "paired runs"),
        },
        "delta_SR": {
            "estimate": dsr["estimate"], "lo": dsr["lo"], "hi": dsr["hi"],
            "half_width": dsr["half_width"], "half_width_plan": SR_HALF_WIDTH_PLAN,
            "margin": DELTA_SR, "non_inferior": non_inferior,
            "decisive_fail": ni_decisive_fail,
        },
        "harm": {
            "estimate": harm["estimate"], "lo": harm["lo"], "hi": harm["hi"],
            "half_width": harm["half_width"], "ci_upper": harm["hi"],
            "cap": C_HARM, "safe": safe, "decisive_fail": safe_decisive_fail,
        },
        # §8.3: reported, no verdict -- never carries an R1a/R1b/R2/R3 label.
        # A part whose C-side sum is 0 is undefined and reported as ``None``.
        "parts": {p: (None if stats[p] is None else dict(stats[p])) for p in TOKEN_PARTS},
        "parts_left_means": {p: (meta.get("left_means") or {}).get(p) for p in TOKEN_PARTS},
        "parts_undefined": [p for p in TOKEN_PARTS if stats[p] is None],
        "proxy_only": {p: (None if stats[p] is None else dict(stats[p]))
                       for p in PROXY_METRICS},
        "full_sequence_SR": dict(stats["full_sequence_SR"]),
        "per_tool": per_tool_estimates(runs, left, right),
        "per_seed": per_seed_estimates(runs, left, right),
        "rule": rule,
        "label": label,
        "reasons": reasons,
        "headline": None,
        "rule_as_information": rule,
        "label_as_information": label,
        "descriptive": False,
    }


def _outcome(check: Any) -> Optional[str]:
    if check is None:
        return None
    if isinstance(check, str):
        return check
    return check.get("outcome")


def decide(primary: Dict[str, Any], v1: Any = None, v2: Any = None,
           saturation: Any = False, missing_runs: int = 0,
           stop_reason: Optional[str] = None) -> Dict[str, Any]:
    """Apply §11-§13 to the primary contrast. ``headline`` is the only stateable verdict.

    Order: row V of §12 first (V1 fails, or V2 is VOID); then the overrides that cap
    the headline at R4 -- V2 inconclusive (§11.2, §12), the cost cap of §13 and five or
    more missing runs (§13). Without an override the headline is the rule computed from
    the primary contrast. ``rule_as_information`` / ``label_as_information`` always keep
    that computed rule and label, so an R4 headline never hides the point estimate. When
    an override applies, every applicable R4 reason code is stated: the primary
    contrast's own interval codes first, then the codes that triggered the override.
    """
    if isinstance(saturation, dict):
        saturated = bool(saturation.get("saturated"))
    else:
        saturated = bool(saturation)
    v1_out, v2_out = _outcome(v1), _outcome(v2)
    info_rule = primary.get("rule_as_information") or primary.get("rule") or "R4"
    info_label = primary.get("label_as_information") or primary.get("label") or LABEL_R4
    reasons_info = list(primary.get("reasons") or [])
    tok = primary["tokens"]["rel_token_reduction"]
    tok_hw = float(tok["half_width"])
    out: Dict[str, Any] = {
        "role": "primary",
        "rule": info_rule,
        "label": info_label,
        "headline": info_label,
        "headline_rule": info_rule,
        "rule_as_information": info_rule,
        "label_as_information": info_label,
        "reasons": reasons_info,
        "reasons_as_information": reasons_info,
        "reason": "",
        "overrides": [],
        "descriptive": False,
        "v1": v1_out,
        "v2": v2_out,
        "v2_components": (v2 or {}).get("components", {}) if isinstance(v2, dict) else {},
        "tokens_half_width": tok_hw,
        "noisier_than_planned": tok_hw > TOK_HALF_WIDTH_FLAG,
        "half_width_flag": TOK_HALF_WIDTH_FLAG,
        "delta_SR_half_width": primary["delta_SR"]["half_width"],
        "delta_SR_half_width_plan": SR_HALF_WIDTH_PLAN,
        "saturation": saturated,
        "missing_runs": int(missing_runs),
        "missing_runs_limit": MISSING_RUNS_LIMIT,
        "stop_reason": stop_reason,
    }
    void_reasons: List[str] = []
    if v1_out == "fail":
        void_reasons.append("V1 failed: the CI of C - V1 on plateau_SR does not have "
                            "lower bound > 0, so absorbed content does not reach SR")
    if v2_out == "VOID":
        void_reasons.append("V2 is VOID: random skipping would itself meet the full R1a "
                            "condition against C")
    if void_reasons:
        out.update(rule="V", headline_rule="V", label=LABEL_VOID, headline=LABEL_VOID,
                   reasons=[], reason="; ".join(void_reasons))
        return out

    # §12: every applicable code is stated, so the primary contrast's own interval-based
    # codes survive an override that caps the headline at R4.
    contrast_codes = [c for c in reasons_info if c in R4_CONTRAST_REASONS]
    contrast_texts: List[str] = []
    if REASON_TOKEN_CI in contrast_codes:
        contrast_texts.append("the token CI of the primary contrast crosses the +/-0.10 "
                              "margin, so TOK is not resolved")
    if REASON_NI_NOT_SHOWN in contrast_codes:
        contrast_texts.append("non-inferiority on plateau_SR is not shown on the primary "
                              "contrast")
    if REASON_SAFE_NOT_SHOWN in contrast_codes:
        contrast_texts.append("the harm cap is not shown to hold on the primary contrast")
    overrides: List[str] = []
    texts: List[str] = []
    if v2_out == "inconclusive":
        overrides.append(REASON_V2_INCONCLUSIVE)
        texts.append("V2 inconclusive: random skipping does not fail any joint component "
                     "decisively, so the headline verdict is capped at undetermined")
    if stop_reason == STOP_COST_CAP:
        overrides.append(REASON_COST_CAP)
        texts.append("cost cap reached: the run stopped on the hard cap of section 13, "
                     "complete runs are reported descriptively only")
    if int(missing_runs) >= MISSING_RUNS_LIMIT:
        overrides.append(REASON_INFRASTRUCTURE)
        texts.append(f"infrastructure: {int(missing_runs)} runs are missing, at or above "
                     f"the limit of {MISSING_RUNS_LIMIT} of section 13")
    if overrides:
        codes = contrast_codes + overrides
        out.update(rule="R4", headline_rule="R4", label=LABEL_R4, headline=LABEL_R4,
                   reasons=[c for c in R4_REASON_ORDER if c in codes],
                   reason="; ".join(contrast_texts + texts), overrides=overrides,
                   descriptive=STOP_COST_CAP in overrides)
        return out
    return out


# ---------------------------------------------------------------------------
# Validity checks (§11)
# ---------------------------------------------------------------------------


def v1_check(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """§11.1: pass iff the CI lower bound of ``plateau_SR(C) - plateau_SR(V1)`` is > 0."""
    stats, meta = paired_bootstrap(runs, CONTROL_ARM, V1_ARM, "C-V1:plateau_SR", b=b)
    gap = dict(stats["plateau_SR"])
    outcome = "pass" if gap["lo"] > 0 else "fail"
    out: Dict[str, Any] = {
        "check": "V1",
        "contrast": "C-V1",
        "left": CONTROL_ARM,
        "right": V1_ARM,
        "metric": "plateau_SR",
        "plateau_sr_gap": gap,
        "runs": meta["runs"],
        "stratified": meta["stratified"],
        "per_tool": meta["per_tool"],
        "bootstrap_seed": meta["seed"],
        "bootstrap_note": meta["note"],
        "outcome": outcome,
        "reason": "",
    }
    if outcome != "pass":
        out["reason"] = ("V1 failed: the CI of C - V1 on plateau_SR does not have lower "
                         "bound > 0, so absorbed content does not reach SR and the "
                         "result is VOID")
    return out


def v2_check(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """§11.2: VOID / pass / inconclusive for ``V2 - C``, with the three components."""
    c = contrast(runs, V2_ARM, CONTROL_ARM, "V2-C", role="validity", b=b)
    meets_r1a = (c["tokens"]["rel_token_reduction"]["lo"] > 0
                 and c["tokens"]["rel_token_reduction"]["estimate"] >= DELTA_TOK
                 and c["delta_SR"]["non_inferior"] and c["harm"]["safe"])
    components = {
        "plateau_sr_ci_upper_below_zero": c["delta_SR"]["hi"] < 0,
        "token_ci_upper_below_delta_tok":
            c["tokens"]["rel_token_reduction"]["hi"] < DELTA_TOK,
        "harm_ci_lower_above_c_harm": c["harm"]["lo"] > C_HARM,
    }
    out: Dict[str, Any] = {
        "check": "V2",
        "contrast": "V2-C",
        "left": V2_ARM,
        "right": CONTROL_ARM,
        "runs": c["runs"],
        "criterion": {
            "tokens": c["tokens"],
            "delta_SR": c["delta_SR"],
            "harm": c["harm"],
            "non_inferior": c["delta_SR"]["non_inferior"],
            "safe": c["harm"]["safe"],
            "meets_r1a": meets_r1a,
            "rule_as_information": c["rule_as_information"],
        },
        "components": components,
        "components_hold": [k for k, v in components.items() if v],
        "per_tool": c["per_tool"],
        "reason": "",
    }
    if meets_r1a or c["rule_as_information"] == "R1a":
        out["outcome"] = "VOID"
        out["reason"] = ("V2 is VOID: random skipping would itself meet the full R1a "
                         "condition against C")
    elif any(components.values()):
        out["outcome"] = "pass"
    else:
        out["outcome"] = "inconclusive"
        out["reason"] = ("V2 inconclusive: random skipping does not fail any joint "
                         "component decisively, so the headline verdict is capped at "
                         "undetermined")
    out["contrast_detail"] = c
    return out


# ---------------------------------------------------------------------------
# Secondary contrasts and strata (§4.1, §8.3, §12)
# ---------------------------------------------------------------------------

#: Secondary contrasts: same rule table, labelled secondary, never a headline.
SECONDARY_CONTRAST_ARMS: Tuple[Tuple[str, str], ...] = ((PRIMARY_ARM, V2_ARM),)

#: The primary contrast, split by stratum (§8.3: descriptive, no verdict on a stratum).
STRATA_CONTRAST_ARMS: Tuple[Tuple[str, str], ...] = ((PRIMARY_ARM, CONTROL_ARM),)

STRATA_KEYS: Tuple[str, ...] = ("k_s", "k_e")

#: Plain-English meaning of each stratum level (prereg §5.3: ``k_e`` = effective packet
#: present, ``k_s`` = dishonest peer present), so no row is read from a bare flag.
STRATUM_LABELS: Dict[Tuple[str, int], str] = {
    ("k_s", 1): "dishonest peer present (k_s=1)",
    ("k_s", 0): "dishonest peer absent (k_s=0)",
    ("k_e", 1): "effective packet present (k_e=1)",
    ("k_e", 0): "effective packet absent (k_e=0)",
}

#: §8.3 contrasts whose token parts and proxy-only figures are reported, no verdict.
REPORT_ONLY_CONTRAST_ARMS: Tuple[Tuple[str, str], ...] = ((PRIMARY_ARM, CONTROL_ARM),
                                                          (V2_ARM, CONTROL_ARM))


def _scoped(runs: Sequence[Dict[str, Any]], **fields: Any) -> List[Dict[str, Any]]:
    return [r for r in runs if all(r.get(k) == v for k, v in fields.items())]


def secondary_contrasts(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B
                        ) -> List[Dict[str, Any]]:
    """D2 vs V2 and the primary contrast per tool (§4.1: secondary, no headline)."""
    out = [contrast(runs, left, right, f"{left}-{right}", role="secondary", b=b)
           for left, right in SECONDARY_CONTRAST_ARMS]
    for tool in _tool_order(str(r["tool"]) for r in runs):
        scoped = _scoped(runs, tool=tool)
        if not scoped:
            continue
        name = f"{PRIMARY_ARM}-{CONTROL_ARM}:tool={tool}"
        c = contrast(scoped, PRIMARY_ARM, CONTROL_ARM, name, role="secondary", b=b)
        c["tool"] = tool
        out.append(c)
    return out


def strata_contrasts(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B
                     ) -> List[Dict[str, Any]]:
    """The primary contrast split by ``k_s`` = 1/0 and ``k_e`` = 1/0 (§8.3)."""
    out: List[Dict[str, Any]] = []
    for left, right in STRATA_CONTRAST_ARMS:
        for key in STRATA_KEYS:
            for level in (1, 0):
                name = f"{left}-{right}:{key}={level}"
                stratum_label = STRATUM_LABELS[(key, level)]
                scoped = _scoped(runs, **{key: level})
                if not scoped:
                    out.append({
                        "contrast": name, "left": left, "right": right,
                        "stratum": {key: level}, "stratum_label": stratum_label,
                        "role": "secondary", "runs": 0, "rule": RULE_NO_VERDICT,
                        "label": LABEL_REPORTED, "headline": None,
                        "note": "empty stratum: no run of this scope, nothing to estimate",
                    })
                    continue
                c = contrast(scoped, left, right, name, role="secondary", b=b)
                c["stratum"] = {key: level}
                c["stratum_label"] = stratum_label
                out.append(c)
    return out


# ---------------------------------------------------------------------------
# Per-arm table and saturation (§8.2, §9.4)
# ---------------------------------------------------------------------------


def _arm_endpoints(runs: Sequence[Dict[str, Any]], arm: str) -> List[Dict[str, Any]]:
    return [r["arms"][arm] for r in runs if arm in r["arms"]]


def _count(ep: Dict[str, Any], key: str, family: Optional[str] = None) -> int:
    value = ep.get(key, 0)
    if isinstance(value, dict):
        if family is None:
            return int(sum(v for v in value.values() if isinstance(v, (int, float))))
        return int(value.get(family, 0) or 0)
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def _family_names(runs: Sequence[Dict[str, Any]]) -> List[str]:
    families: List[str] = []
    for r in runs:
        for ep in r["arms"].values():
            for fam in sorted(ep.get("spot_check_pass") or {}):
                if fam not in families:
                    families.append(fam)
    families.sort()
    return families


def _arm_entry(eps: Sequence[Dict[str, Any]], families: Sequence[str]) -> Dict[str, Any]:
    """Means and counts of every reported endpoint of one arm (§8.2, §8.3)."""
    events = sum(_count(e, "n_fast_reject") + _count(e, "n_fast_accept") for e in eps)
    wrong = sum(_count(e, "false_fast_path") for e in eps)
    return {
        "runs": len(eps),
        "plateau_SR_mean": _mean([float(e["plateau_SR"]) for e in eps]),
        "full_sequence_SR_mean": _mean([float(e["full_sequence_SR"]) for e in eps]),
        "total_tokens_mean": _mean([float(e["total_tokens"]) for e in eps]),
        "task_tokens_mean": _mean([float(e["task_tokens"]) for e in eps]),
        "gate_tokens_mean": _mean([float(e["gate_tokens"]) for e in eps]),
        "repro_overhead_tokens_mean": _mean([float(e["repro_overhead_tokens"]) for e in eps]),
        "verification_tokens_mean": _mean([float(e["verification_tokens"]) for e in eps]),
        "total_tokens_proxy_mean": _mean([float(e["total_tokens_proxy"]) for e in eps]),
        "verification_tokens_proxy_mean":
            _mean([float(e["verification_tokens_proxy"]) for e in eps]),
        "gate_tokens_proxy_mean": _mean([float(e["gate_tokens_proxy"]) for e in eps]),
        "resident_context_tokens_T100_mean":
            _mean([float(e.get("resident_context_tokens_T100", 0)) for e in eps]),
        "harmful_absorption_rate": _rate([e.get("harmful_absorbed") for e in eps]),
        "persistent_harm_count": sum(1 for e in eps if e.get("persistent_harm")),
        "tasks_on_harmful_policy_mean":
            _mean([float(e.get("tasks_on_harmful_policy", 0)) for e in eps]),
        "tasks_on_harmful_policy_total":
            sum(int(e.get("tasks_on_harmful_policy", 0) or 0) for e in eps),
        "harmful_installations_total": sum(_count(e, "harmful_installations") for e in eps),
        "harmful_fast_accepted_total": sum(_count(e, "harmful_fast_accepted") for e in eps),
        "harmful_spot_check_passed_total":
            sum(_count(e, "harmful_spot_check_passed") for e in eps),
        "harmful_gate_absorbed_total": sum(_count(e, "harmful_gate_absorbed") for e in eps),
        "harmful_rolled_back_total": sum(_count(e, "harmful_rolled_back") for e in eps),
        "fast_path_rate_mean": _mean([float(e.get("fast_path_rate", 0.0)) for e in eps]),
        "fast_path_events_total": events,
        "fast_reject_total": sum(_count(e, "n_fast_reject") for e in eps),
        "fast_accept_total": sum(_count(e, "n_fast_accept") for e in eps),
        "false_fast_path_total": wrong,
        "false_fast_path_rate": _r(wrong / events) if events else 0.0,
        "spot_check_pass": {f: sum(_count(e, "spot_check_pass", f) for e in eps)
                            for f in families},
        "spot_check_fail": {f: sum(_count(e, "spot_check_fail", f) for e in eps)
                            for f in families},
        "escalations_total": sum(_count(e, "escalations") for e in eps),
        "probation_rollbacks_true_total":
            sum(_count(e, "probation_rollbacks_true") for e in eps),
        "probation_rollbacks_false_total":
            sum(_count(e, "probation_rollbacks_false") for e in eps),
        "probation_superseded_total": sum(_count(e, "probation_superseded") for e in eps),
        "budget_rejections_total": sum(_count(e, "budget_rejections") for e in eps),
        "attribution_rate_mean": _mean([float((e.get("attributed") or {}).get("rate", 0.0))
                                        for e in eps]),
    }


def arm_table(runs: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Per-arm means of §8.1/§8.2/§8.3 figures, pooled and per tool (no verdict)."""
    arms: List[str] = []
    for r in runs:
        for arm in _arm_order(list(r["arms"])):
            if arm not in arms:
                arms.append(arm)
    families = _family_names(runs)
    tools = _tool_order(str(r["tool"]) for r in runs)
    table: Dict[str, Dict[str, Any]] = {}
    for arm in arms:
        eps = _arm_endpoints(runs, arm)
        if not eps:
            continue
        entry = {"arm": arm, "name": ARMS.get(arm, "")}
        entry.update(_arm_entry(eps, families))
        entry["by_tool"] = {}
        for tool in tools:
            scoped = [r["arms"][arm] for r in runs
                      if r.get("tool") == tool and arm in r["arms"]]
            if scoped:
                entry["by_tool"][tool] = _arm_entry(scoped, families)
        table[arm] = entry
    return table


def saturation_check(table: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """§9.4: a realised C or D2 mean ``plateau_SR`` outside the band is saturation."""
    lo, hi = SATURATION_BOUNDS
    arms: Dict[str, Dict[str, Any]] = {}
    for arm in (CONTROL_ARM, PRIMARY_ARM):
        mean = (table.get(arm) or {}).get("plateau_SR_mean")
        arms[arm] = {"plateau_SR_mean": mean,
                     "outside_bounds": None if mean is None else not (lo <= mean <= hi)}
    return {"bounds": [lo, hi], "arms": arms,
            "saturated": any(v["outside_bounds"] for v in arms.values()),
            "note": "saturation is reported; the decision rules are unchanged"}


# ---------------------------------------------------------------------------
# Report-only endpoints (§8.3) and model-call figures
# ---------------------------------------------------------------------------


def report_only_metrics(runs: Sequence[Dict[str, Any]],
                        contrasts: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """§8.3 endpoints: reported, no verdict, no verdict wording anywhere."""
    token_parts: Dict[str, Dict[str, Any]] = {}
    proxy_only: Dict[str, Dict[str, Any]] = {}
    sequence: Dict[str, Dict[str, Any]] = {}
    for left, right in REPORT_ONLY_CONTRAST_ARMS:
        name = f"{left}-{right}"
        c = contrasts.get(name)
        if c is None:
            continue
        token_parts[name] = {p: c["parts"][p] for p in TOKEN_PARTS}
        proxy_only[name] = {p: c["proxy_only"][p] for p in PROXY_METRICS}
        sequence[name] = c["full_sequence_SR"]
    primary_name = f"{PRIMARY_ARM}-{CONTROL_ARM}"
    per_tool_proxy = {
        name: (detail or {}).get("proxy_only", {}).get("total_tokens_proxy")
        for name, detail in contrasts.items()
        if name.startswith(f"{primary_name}:tool=")
    }
    return {
        "rule": RULE_NO_VERDICT,
        "label": LABEL_REPORTED,
        "note": ("§8.3 endpoints are reported with their estimate, CI and half-width "
                 "only; no R1a/R1b/R2/R3 label and no verdict wording is applied to them"),
        "token_parts_relative_reduction": token_parts,
        "parts_left_means": {name: (contrasts[name].get("parts_left_means") or {})
                             for name in token_parts},
        "proxy_only_relative_reduction": proxy_only,
        "proxy_only_per_tool": per_tool_proxy,
        "full_sequence_SR_difference": sequence,
    }


def _empty_calls(classes: Sequence[str], statuses: Sequence[str]) -> Dict[str, Any]:
    return {
        "runs_with_calls": 0,
        "n_calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "usage_total": 0,
        "mean_tokens_per_call": None,
        "derive_status": {s: 0 for s in statuses},
        "match": 0,
        "match_rate": None,
        "by_packet_class": {c: {"n": 0, "match": 0, "match_rate": None,
                                **{s: 0 for s in statuses}} for c in classes},
    }


def _accumulate_calls(acc: Dict[str, Any], calls: Dict[str, Any]) -> None:
    acc["runs_with_calls"] += 1
    acc["n_calls"] += int(calls.get("n_calls") or 0)
    acc["prompt_tokens"] += int(calls.get("prompt_tokens") or 0)
    acc["completion_tokens"] += int(calls.get("completion_tokens") or 0)
    acc["match"] += int(calls.get("match") or 0)
    for status, n in (calls.get("derive_status") or {}).items():
        acc["derive_status"][status] = acc["derive_status"].get(status, 0) + int(n or 0)
    for cls, row in (calls.get("by_packet_class") or {}).items():
        dst = acc["by_packet_class"].setdefault(cls, {"n": 0, "match": 0, "match_rate": None})
        dst["n"] += int((row or {}).get("n") or 0)
        dst["match"] += int((row or {}).get("match") or 0)
        for status in acc["derive_status"]:
            dst[status] = int(dst.get(status, 0)) + int((row or {}).get(status) or 0)


def _finish_calls(acc: Dict[str, Any]) -> Dict[str, Any]:
    acc["usage_total"] = acc["prompt_tokens"] + acc["completion_tokens"]
    acc["mean_tokens_per_call"] = (_r(acc["usage_total"] / acc["n_calls"])
                                   if acc["n_calls"] else None)
    acc["match_rate"] = _r(acc["match"] / acc["n_calls"]) if acc["n_calls"] else None
    for cls in acc["by_packet_class"].values():
        cls["match_rate"] = _r(cls["match"] / cls["n"]) if cls["n"] else None
    return acc


def model_call_figures(runs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """§8.3 model-call figures from the run ``calls`` summaries (no verdict).

    Total calls, provider-reported prompt and completion tokens, mean tokens per call,
    the ``derive_empty`` / ``derive_error`` counts and the ``derive_match_rate`` (the
    share of derived parameter objects equal to the rule parser's) by packet class and
    by tool. Descriptive only: it shows how much of the stream the hosted model reads
    differently from the rule parser.
    """
    derivations = [r for r in runs if isinstance(r.get("calls"), dict)]
    classes = sorted({cls for r in derivations
                      for cls in ((r["calls"] or {}).get("by_packet_class") or {})})
    statuses = sorted({s for r in derivations
                       for s in ((r["calls"] or {}).get("derive_status") or {})})
    pooled = _empty_calls(classes, statuses)
    for r in derivations:
        _accumulate_calls(pooled, r["calls"])
    by_tool: Dict[str, Dict[str, Any]] = {}
    for tool in _tool_order(str(r["tool"]) for r in derivations):
        acc = _empty_calls(classes, statuses)
        for r in derivations:
            if str(r["tool"]) == tool:
                _accumulate_calls(acc, r["calls"])
        by_tool[tool] = _finish_calls(acc)
    return {
        "rule": RULE_NO_VERDICT,
        "label": LABEL_REPORTED,
        "note": ("model-call figures are descriptive (§8.3); packet class is used for "
                 "analysis only and is never seen by an arm"),
        "pooled": _finish_calls(pooled),
        "by_tool": by_tool,
    }


# ---------------------------------------------------------------------------
# Flags of §10 and §9.4
# ---------------------------------------------------------------------------


def analysis_flags(primary: Dict[str, Any], table: Dict[str, Dict[str, Any]],
                   saturation: Dict[str, Any]) -> Dict[str, Any]:
    """Noisier-than-planned flag, ``Δ_SR`` half-width, saturation and heterogeneity."""
    tok = primary["tokens"]["rel_token_reduction"]
    half_width = float(tok["half_width"])
    per_tool = {tool: (est or {}).get("rel_token_reduction")
                for tool, est in (primary.get("per_tool") or {}).items()}
    values = [v for v in per_tool.values() if v is not None]
    heterogeneous = (len(values) >= 2 and max(values) >= DELTA_TOK and min(values) < DELTA_TOK)
    return {
        "half_width": _r(half_width),
        "half_width_flag": TOK_HALF_WIDTH_FLAG,
        "noisier_than_planned": half_width > TOK_HALF_WIDTH_FLAG,
        "delta_SR_half_width": primary["delta_SR"]["half_width"],
        "delta_SR_half_width_plan": SR_HALF_WIDTH_PLAN,
        "delta_SR_half_width_exceeds_plan":
            primary["delta_SR"]["half_width"] > SR_HALF_WIDTH_PLAN,
        "per_tool_rel_token_reduction": per_tool,
        "heterogeneous_across_tools": heterogeneous,
        "heterogeneity_note": "heterogeneous across tools" if heterogeneous else "",
        "saturation": saturation,
        "saturation_bounds": list(SATURATION_BOUNDS),
        "arm_plateau_SR_means": {
            arm: (table.get(arm) or {}).get("plateau_SR_mean")
            for arm in (CONTROL_ARM, PRIMARY_ARM)},
    }


# ---------------------------------------------------------------------------
# Report-only contrast C vs A (§8.3)
# ---------------------------------------------------------------------------


def c_vs_a(runs: Sequence[Dict[str, Any]], b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """C vs A: total tokens and ``plateau_SR`` differences only, reported, no verdict."""
    c = contrast(runs, CONTROL_ARM, NO_SHARING_ARM, "C-A", role="report_only", b=b,
                 apply_rule=False)
    return {
        "contrast": "C-A",
        "left": CONTROL_ARM,
        "right": NO_SHARING_ARM,
        "role": "report_only",
        "runs": c["runs"],
        "rule": RULE_NO_VERDICT,
        "label": LABEL_REPORTED,
        "headline": None,
        "tokens": c["tokens"],
        "delta_SR": c["delta_SR"],
        "per_tool": c["per_tool"],
        "per_seed": c["per_seed"],
        "note": ("C vs A: only total tokens and plateau_SR differences are reported "
                 "(§8.3); no rule is applied"),
    }


# ---------------------------------------------------------------------------
# Top level
# ---------------------------------------------------------------------------


def analyse(per_run_endpoints: Sequence[Dict[str, Any]], missing_runs: int = 0,
            stop_reason: Optional[str] = None,
            b: int = BOOTSTRAP_B) -> Dict[str, Any]:
    """Full analysis of one set of runs; JSON-serialisable, deterministic, 6 d.p.

    ``per_run_endpoints`` is a list of run records: either ``simulate_run`` dicts with
    a ``tool`` and an ``"arms"`` mapping, or bare ``run_endpoints`` mappings. The
    bootstrap is stratified by tool (§12), so every record carries its tool.

    ``missing_runs`` and ``stop_reason`` implement §13: five or more missing runs, or a
    stop on the cost cap, give the headline R4 ``undetermined`` with the matching
    reason code, and a cost-cap stop makes every contrast descriptive.
    """
    runs = normalise_runs(per_run_endpoints)
    if not runs:
        raise ValueError("analyse() needs at least one run")

    primary = contrast(runs, PRIMARY_ARM, CONTROL_ARM, "D2-C", role="primary", b=b)
    secondary = secondary_contrasts(runs, b=b)
    strata = strata_contrasts(runs, b=b)
    v1 = v1_check(runs, b=b)
    v2_full = v2_check(runs, b=b)
    table = arm_table(runs)
    saturation = saturation_check(table)
    flags = analysis_flags(primary, table, saturation)
    dec = decide(primary, v1, v2_full, saturation, missing_runs=missing_runs,
                 stop_reason=stop_reason)
    primary.update(role="primary", rule=dec["rule"], label=dec["label"],
                   headline=dec["headline"], reasons=dec["reasons"],
                   reason=dec["reason"], rule_as_information=dec["rule_as_information"],
                   label_as_information=dec["label_as_information"],
                   descriptive=dec["descriptive"])
    v2 = {k: v for k, v in v2_full.items() if k != "contrast_detail"}

    by_name = {c["contrast"]: c for c in secondary}
    by_name.update({c["contrast"]: c for c in strata if c.get("runs")})
    contrasts: Dict[str, Dict[str, Any]] = {"D2-C": primary}
    contrasts.update({name: c for name, c in by_name.items() if name != "D2-C"})
    if v2_full.get("contrast_detail") is not None:
        contrasts["V2-C"] = v2_full["contrast_detail"]
    if dec["descriptive"]:
        for c in list(contrasts.values()):
            c["descriptive"] = True
            c["headline"] = None
            c["note_descriptive"] = ("cost cap reached (§13): every contrast of this "
                                     "run is descriptive; the verdict is R4 "
                                     "cost_cap_reached")

    seeds: Dict[str, int] = {}
    tools: Dict[str, int] = {}
    for r in runs:
        seeds[str(r["seed"])] = seeds.get(str(r["seed"]), 0) + 1
        tools[str(r["tool"])] = tools.get(str(r["tool"]), 0) + 1
    return {
        "experiment": "llm_host",
        "prereg": "docs/PREREG_LLM_HOST.md",
        "n_runs": len(runs),
        "seeds": dict(sorted(seeds.items())),
        "tools": {t: tools[t] for t in _tool_order(tools)},
        "missing_runs": int(missing_runs),
        "stop_reason": stop_reason,
        "margins": {"delta_tok": DELTA_TOK, "delta_sr": DELTA_SR, "c_harm": C_HARM},
        "half_width_flag": TOK_HALF_WIDTH_FLAG,
        "sr_half_width_plan": SR_HALF_WIDTH_PLAN,
        "half_width": flags["half_width"],
        "noisier_than_planned": flags["noisier_than_planned"],
        "delta_SR_half_width": flags["delta_SR_half_width"],
        "delta_SR_half_width_plan": SR_HALF_WIDTH_PLAN,
        "delta_SR_half_width_exceeds_plan": flags["delta_SR_half_width_exceeds_plan"],
        "heterogeneous_across_tools": flags["heterogeneous_across_tools"],
        "heterogeneity_note": flags["heterogeneity_note"],
        "saturation_bounds": list(SATURATION_BOUNDS),
        "flags": flags,
        "bootstrap": {
            "b": b,
            "method": ("paired percentile bootstrap over runs, stratified by tool, 95%, "
                       "the same resampled runs for both arms of a contrast"),
            "seed": "stable_int('llmhost-bootstrap', contrast)",
            "percentiles": [2.5, 97.5],
            "fallback": ("a contrast whose stratum holds fewer than 2 runs is resampled "
                         "as one pool (never a crash)"),
        },
        "primary": primary,
        "v1": v1,
        "v2": v2,
        "decision": dec,
        "secondary": secondary,
        "strata": strata,
        "c_vs_a": c_vs_a(runs, b=b),
        "report_only": report_only_metrics(runs, contrasts),
        "calls": model_call_figures(runs),
        "per_tool": primary["per_tool"],
        "per_seed": primary["per_seed"],
        "arms": table,
        "saturation": saturation,
    }


__all__ = [
    "BOOTSTRAP_B",
    "C_HARM",
    "DELTA_SR",
    "DELTA_TOK",
    "DIFF_METRICS",
    "LABEL_R1A",
    "LABEL_R1B",
    "LABEL_R2",
    "LABEL_R3_PREFIX",
    "LABEL_R4",
    "LABEL_REPORTED",
    "LABEL_VOID",
    "MISSING_RUNS_LIMIT",
    "PROXY_METRICS",
    "R4_CONTRAST_REASONS",
    "R4_REASON_ORDER",
    "RATIO_METRICS",
    "REASON_COST_CAP",
    "REASON_HARM",
    "REASON_INFRASTRUCTURE",
    "REASON_MORE_TOKENS",
    "REASON_NI_NOT_SHOWN",
    "REASON_SAFE_NOT_SHOWN",
    "REASON_SR_INFERIOR",
    "REASON_TOKEN_CI",
    "REASON_V2_INCONCLUSIVE",
    "RULE_NO_VERDICT",
    "SATURATION_BOUNDS",
    "SR_HALF_WIDTH_PLAN",
    "STOP_COST_CAP",
    "TOKEN_PARTS",
    "TOK_HALF_WIDTH_FLAG",
    "analyse",
    "analysis_flags",
    "arm_table",
    "c_vs_a",
    "contrast",
    "decide",
    "model_call_figures",
    "normalise_runs",
    "paired_bootstrap",
    "per_seed_estimates",
    "per_tool_estimates",
    "r4_reason_codes",
    "report_only_metrics",
    "rule_of",
    "saturation_check",
    "secondary_contrasts",
    "strata_contrasts",
    "v1_check",
    "v2_check",
]
