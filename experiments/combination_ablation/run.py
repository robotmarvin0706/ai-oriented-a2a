"""Runner and reporting for experiment 10 (E/S/F combination ablation).

The pilot mode is the §12 step 3 pipeline check: seed 42, run indices 100 and
101, 100 tasks, all eight factorial arms plus V1 and V2.  It reports check
pass/fail only; pilot endpoint numbers and an H5 label are never printed.

Main mode is opt-in (``--phase main --main-run``), uses only the 320 frozen
(seed, run) triples, and refuses to run before the registered one-day point
unless a reviewer name is supplied.  No hosted model is called by either mode.

Nothing is written unless a path flag is given; the report/record is also
printed to stdout.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from .analysis import (
    PLAN_HALF_WIDTH_HARM,
    PLAN_HALF_WIDTH_SR,
    PLAN_HALF_WIDTH_TOK,
    analyse,
)
from .sim import ARM_ORDER, ARMS, simulate_run
from .stream import (
    MAIN_RUNS,
    MAIN_SEEDS,
    PILOT_RUNS,
    PILOT_SEED,
    TASKS,
    build_stream,
    draw_timeline,
    shuffled_envelopes,
    validate_packets,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DEFAULT_PILOT_RECORD = HERE / "PILOT_RECORD.md"
DEFAULT_RESULTS = HERE / "COMBINATION_RESULTS.md"
DEFAULT_SUMMARY_DIR = HERE / "summaries"

PREREG_COMMIT = "99e36ba4a2e0a22ba433b987f80aeb24e1683b37"
PREREG_COMMIT_SHORT = "99e36ba"
PREREG_SHA256 = "b2ae528e39f4a4f8f3149b553a857eb93993ea771a1bac3cc12924d893b62e10"
PREREG_PATH = "docs/PREREG_COMBINATION.md"
PREREG_MERGE_AT = datetime(2026, 12, 17, 9, 45, 20, tzinfo=ZoneInfo("Asia/Shanghai"))
MAIN_NOT_BEFORE = PREREG_MERGE_AT + timedelta(days=1)
PILOT_COMMAND = (
    "python -m experiments.combination_ablation.run --phase pilot "
    "--pilot-record experiments/combination_ablation/PILOT_RECORD.md"
)
AUTHOR_LOGIN = "robotmarvin0706"
TIMEZONE = ZoneInfo("Asia/Shanghai")


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


def _run_one(args: Tuple[int, int, int]) -> Dict[str, Any]:
    seed, run, n_tasks = args
    return simulate_run(seed, run, n_tasks=n_tasks)


def run_all(seeds: Sequence[int], runs: Sequence[int], n_tasks: int = TASKS,
            jobs: int = 1) -> List[Dict[str, Any]]:
    """Simulate every (seed, run); output order/content is independent of jobs."""
    work = [(s, r, n_tasks) for s in seeds for r in runs]
    if jobs <= 1:
        return [_run_one(w) for w in work]
    from multiprocessing import Pool

    with Pool(jobs) as pool:
        return list(pool.imap(_run_one, work, chunksize=1))


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT), text=True
        ).strip()
    except Exception:  # pragma: no cover - no git
        return "unknown"


def _now() -> datetime:
    return datetime.now(TIMEZONE)


# ---------------------------------------------------------------------------
# Pilot checks and record
# ---------------------------------------------------------------------------


def token_identity_holds(runs: Sequence[Dict[str, Any]]) -> bool:
    """§7's identity in every arm of every run."""
    for run in runs:
        for ep in run["arms"].values():
            if ep["total_tokens"] != (ep["task_tokens"] + ep["gate_tokens"]
                                      + ep["overhead_tokens"]):
                return False
            if ep["verification_tokens"] != ep["gate_tokens"] + ep["overhead_tokens"]:
                return False
            if ep["total_tokens"] != ep["task_tokens"] + ep["verification_tokens"]:
                return False
            if ep["overhead_tokens"] != sum(ep.get("overhead_parts", {}).values()):
                return False
            rb = ep.get("rollbacks", {})
            if rb.get("total", 0) != (rb.get("gate", 0) + rb.get("probation", 0)
                                      + rb.get("expiry", 0)):
                return False
    return True


def pipeline_complete(runs: Sequence[Dict[str, Any]]) -> bool:
    return (
        len(runs) == len(PILOT_RUNS)
        and {(r["seed"], r["run"]) for r in runs}
        == {(PILOT_SEED, run) for run in PILOT_RUNS}
        and all(set(r.get("arms", {})) == set(ARM_ORDER) for r in runs)
    )


def mechanism_counter_check(runs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Fields exist in every arm, and each named counter was observed somewhere.

    Values are deliberately not returned in the pilot record.  The main-run
    floors of §10.3 are not applied here.
    """
    fields = (
        "expired_rejection", "expiry_revert", "s_choice_differs_off_order",
        "fast_path_routes", "fast_accept",
    )
    present = all(field in ep for run in runs
                  for ep in run.get("arms", {}).values() for field in fields)
    observed = {
        field: any(int(ep.get(field, 0)) > 0
                   for run in runs for ep in run.get("arms", {}).values())
        for field in fields
    }
    return {
        "fields_recorded_in_every_arm": present,
        "observed": observed,
        "passed": bool(present and all(observed.values())),
    }


def generator_validation(runs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate every pilot packet against content_policy and the v0.4 schema."""
    base_packets = 0
    v2_packets = 0
    for seed, run in [(PILOT_SEED, r) for r in PILOT_RUNS]:
        stream = build_stream(seed, run, draw_timeline(seed, run))
        validate_packets(stream.packets)
        base_packets += len(stream.packets)
        shuffled = shuffled_envelopes(stream)
        validate_packets(shuffled.packets)
        v2_packets += len(shuffled.packets)
    return {
        "passed": True,
        "base_packets": base_packets,
        "v2_packets": v2_packets,
        "content_policy_and_schema": True,
    }


def decision_table_check(raw: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Run the analysis/decision code on pilot inputs without producing a label."""
    result = analyse(raw, pilot=True)
    decision = result["decision"]
    return {
        "passed": bool(decision.get("code_check_only")
                       and decision.get("label") is None
                       and 0 <= int(decision.get("row_reached", -1)) <= 5),
        "label": None,
        "note": "pilot inputs are a code check only; no H5 label is reported",
    }


def pilot_checks(raw: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    counters = mechanism_counter_check(raw)
    decisions = decision_table_check(raw)
    generators = generator_validation(raw)
    checks = {
        "pipeline": pipeline_complete(raw),
        "token_identity": token_identity_holds(raw),
        "mechanism_counters": counters["passed"],
        "decision_table": decisions["passed"],
        "generator_validation": generators["passed"],
    }
    return {
        "pipeline": {"passed": checks["pipeline"]},
        "token_identity": {"passed": checks["token_identity"]},
        "mechanism_counters": {
            "passed": counters["passed"],
            "fields_recorded_in_every_arm": counters["fields_recorded_in_every_arm"],
            "observed": counters["observed"],
        },
        "decision_table": {
            "passed": checks["decision_table"],
            "label": None,
            "note": "decision code ran end to end in code-check mode; no H5 label",
        },
        "generator_validation": generators,
        "all_passed": all(checks.values()),
    }


def _pilot_record_markdown(checks: Dict[str, Any], started_at: datetime,
                           finished_at: datetime, code_commit: str,
                           bugs: Sequence[str]) -> str:
    if checks["all_passed"]:
        summary = "**PASS** — all five pipeline checks passed."
    else:
        summary = "**FAIL** — at least one pipeline check failed; see the table."
    passed = lambda key: "PASS" if checks[key]["passed"] else "FAIL"
    generator = checks["generator_validation"]
    lines = [
        "# Pilot record: E/S/F combination ablation (experiment 10)",
        "",
        "> Generated from the pipeline run by `experiments/combination_ablation/run.py`.",
        "> This is a pipeline/check record, not an endpoint analysis and not an H5 label.",
        "",
        "## Pre-registered settings",
        "",
        "| Item | Value |",
        "| --- | --- |",
        "| Pre-registration | `%s` at merge commit `%s` |" % (PREREG_PATH, PREREG_COMMIT_SHORT),
        "| Pre-registration sha256 | `%s` |" % PREREG_SHA256,
        "| Pilot seed | `%d` |" % PILOT_SEED,
        "| Pilot run indices | `%s` |" % ", ".join(str(r) for r in PILOT_RUNS),
        "| Tasks per run | `%d` |" % TASKS,
        "| Tool / host | `web_search` / `deterministic-rule-host-v1` |",
        "| Arms | eight factorial arms `%s` plus `V1` and `V2` |" % ", ".join(
            ("none", "E", "S", "F", "ES", "EF", "SF", "ESF")),
        "| Runner command | `%s` |" % PILOT_COMMAND,
        "| Pilot started (Asia/Shanghai) | `%s` |" % started_at.isoformat(timespec="seconds"),
        "| Pilot finished (Asia/Shanghai) | `%s` |" % finished_at.isoformat(timespec="seconds"),
        "| Commit of code that ran the pilot | `%s` |" % code_commit,
        "",
        "## Checks",
        "",
        summary,
        "",
        "| Check | Result | What was checked |",
        "| --- | --- | --- |",
        "| Pipeline | %s | both pilot runs completed with all ten arms |" % passed("pipeline"),
        "| Token identity | %s | `total_tokens = task_tokens + gate_tokens + overhead_tokens` "
        "and `verification_tokens = gate_tokens + overhead_tokens` in every arm |"
        % passed("token_identity"),
        "| Mechanism counters | %s | `expired_rejection`, `expiry_revert`, "
        "`s_choice_differs_off_order`, fast-path routes and fast accepts are recorded |"
        % passed("mechanism_counters"),
        "| Decision table | %s | decision code ran end to end on pilot inputs in code-check "
        "mode; no H5 label is reported |" % passed("decision_table"),
        "| Generator validation | %s | every base and V2 packet passed `content_policy` and "
        "the v0.4 schema (`%d` base, `%d` V2 packets validated) |" % (
            passed("generator_validation"), generator["base_packets"], generator["v2_packets"]),
        "",
    ]
    lines += [
        "",
        "The mechanism counts in the pilot are pipeline observations only and are not",
        "compared with the main-run exercise floors. No pilot endpoint values and no H5",
        "label are reported.",
        "",
        "## Bugs found and fixes made",
        "",
    ]
    if bugs:
        for bug in bugs:
            lines.append("- %s" % bug)
    else:
        lines.append("- No bugs were found during the pilot; no post-pilot rule change was made.")
    lines += [
        "",
        "No rule, N, seed, margin or window was changed. Pilot numbers are not analysed and",
        "are excluded from the main analysis. The main run was not executed; no hosted model",
        "was called.",
        "",
        "Implementation choices for the points the pre-registration leaves open are recorded",
        "in [`IMPLEMENTATION_CHOICES.md`](IMPLEMENTATION_CHOICES.md).",
        "",
    ]
    return "\n".join(lines)


def pilot_record(raw: Sequence[Dict[str, Any]], started_at: datetime,
                 finished_at: datetime, code_commit: Optional[str] = None,
                 bugs: Sequence[str] = ()) -> Tuple[str, Dict[str, Any]]:
    checks = pilot_checks(raw)
    markdown = _pilot_record_markdown(
        checks, started_at, finished_at, code_commit or git_commit(), bugs
    )
    return markdown, checks


# ---------------------------------------------------------------------------
# Main-run guard and report
# ---------------------------------------------------------------------------


def guard_main_run(now: Optional[datetime] = None,
                   reviewer: Optional[str] = None) -> str:
    """The time/review precondition of §12 step 4.

    Returns a short record string.  Before the one-day point a non-author
    reviewer name is required; the empty string and the repository author's
    login are not accepted as that reviewer.
    """
    now = now or _now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=TIMEZONE)
    if now >= MAIN_NOT_BEFORE:
        return "one-day wait satisfied"
    name = (reviewer or "").strip()
    if not name or name.lower() == AUTHOR_LOGIN:
        raise RuntimeError(
            "main run is not before %s Asia/Shanghai without an independent review"
            % MAIN_NOT_BEFORE.isoformat()
        )
    return "independent review: %s" % name


def _f(x: Any, nd: int = 4) -> str:
    return "n/a" if x is None else ("%.*f" % (nd, float(x)))


def _ci_text(ci: Dict[str, Any], nd: int = 4) -> str:
    return "[%s, %s] (point %s)" % (
        _f(ci.get("lo"), nd), _f(ci.get("hi"), nd), _f(ci.get("estimate"), nd)
    )


def _per_seed_rows(primary: Dict[str, Any]) -> List[str]:
    sr = primary.get("plateau_SR", {}).get("per_seed", {})
    tok = primary.get("total_tokens", {}).get("per_seed", {})
    harm = primary.get("harmful_absorption_rate", {}).get("per_seed", {})
    seeds = sorted(set(sr) | set(tok) | set(harm), key=str)
    rows = [
        "| seed | runs | ΔSR | TOK | ΔHARM |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for seed in seeds:
        rows.append("| %s | %s | %s | %s | %s |" % (
            seed, sr.get(seed, {}).get("runs", tok.get(seed, {}).get("runs", "n/a")),
            _f(sr.get(seed, {}).get("estimate")),
            _f(tok.get(seed, {}).get("estimate")),
            _f(harm.get(seed, {}).get("estimate")),
        ))
    rows.append("| **pooled** | **%s** | **%s** | **%s** | **%s** |" % (
        primary.get("plateau_SR", {}).get("runs", "n/a"),
        _f(primary.get("plateau_SR", {}).get("estimate")),
        _f(primary.get("total_tokens", {}).get("estimate")),
        _f(primary.get("harmful_absorption_rate", {}).get("estimate")),
    ))
    return rows


def report_markdown(result: Dict[str, Any], runs: Sequence[Dict[str, Any]], *,
                    started_at: datetime, finished_at: datetime,
                    code_commit: str, precondition: str = "",
                    reviewer: Optional[str] = None,
                    pilot_record_path: str = "experiments/combination_ablation/PILOT_RECORD.md"
                    ) -> str:
    """Generate the main-run report.  It is never used on pilot data."""
    if result.get("pilot"):
        raise ValueError("the main report must not be generated from pilot data")
    dec = result["decision"]
    primary = result["primary"]["esf_vs_none"]
    prim_b = result["primary"]["esf_vs_best"]
    labels = dec.get("label")
    lines = [
        "# E/S/F combination ablation: main results (experiment 10)",
        "",
        "> Generated by `experiments/combination_ablation/run.py`; do not hand-edit.",
        "> Pre-registration: `%s`, merge commit `%s`, sha256 `%s`." % (
            PREREG_PATH, PREREG_COMMIT, PREREG_SHA256),
        "> Runner commit: `%s`. Runner pre-registration base: `%s`." % (
            code_commit, PREREG_COMMIT_SHORT),
        "> Actual run start (Asia/Shanghai): `%s`; end: `%s`." % (
            started_at.isoformat(timespec="seconds"),
            finished_at.isoformat(timespec="seconds")),
        "> Main-run precondition: %s." % (precondition or "recorded by the runner"),
        "> Reviewer: %s." % (reviewer or "none (one-day wait)"),
        "> Pilot record: `%s` (committed with the results)." % pilot_record_path,
        "",
        "## H5 headline",
        "",
        "- **Label: `%s`** (decision table row %s)." % (labels, dec.get("row", "n/a")),
    ]
    if dec.get("reason"):
        lines.append("- Reason: %s." % dec["reason"])
    if dec.get("label") == "supported":
        lines.append("- Scope: %s. This is a simulated E2 result; it does not establish "
                     "profile effectiveness in general." % dec.get("scope", ""))
    lines += [
        "",
        "### Primary family, with harm beside every token figure",
        "",
        "- ΔSR(ESF − none): %s." % _ci_text(primary["plateau_SR"]),
        "- TOK(ESF vs none), 1 − Σtokens(ESF)/Σtokens(none): %s." % _ci_text(
            primary["total_tokens"]),
        "- ΔHARM(ESF − none): %s." % _ci_text(primary["harmful_absorption_rate"]),
        "- ΔSR(ESF − B): %s, where B = `%s`." % (
            _ci_text(prim_b["plateau_SR"]), result["best_single"]),
        "- Realised 95%% half-widths vs planned: tokens %s vs %s; plateau_SR %s vs "
        "%s; harm %s vs %s." % (
            _f(primary["total_tokens"].get("half_width")), _f(PLAN_HALF_WIDTH_TOK, 3),
            _f(primary["plateau_SR"].get("half_width")), _f(PLAN_HALF_WIDTH_SR, 3),
            _f(primary["harmful_absorption_rate"].get("half_width")),
            _f(PLAN_HALF_WIDTH_HARM, 3),
        ),
        "",
        "Token figures are reported next to ΔSR and the harm difference and are not read "
        "on their own. The primary family is the only H5 decision input; interaction "
        "classes and strata are descriptive.",
        "",
        "## Validity and mechanism checks",
        "",
        "- V1 (none − V1, plateau_SR): %s; outcome **%s**." % (
            _ci_text(result["v1"]["gap"]), result["v1"]["outcome"]),
        "- V2 against none: **%s**; J holds: `%s`; M holds: `%s`." % (
            result["v2"]["outcome"], result["v2"].get("j_holds"),
            result["v2"].get("m_holds")),
        "- Mechanism exercised: **%s**; below-floor checks: %d." % (
            "yes" if result["mechanisms"]["passed"] else "no",
            len(result["mechanisms"]["below_floor"])),
        "",
    ]
    for c in result["mechanisms"]["below_floor"]:
        lines.append("- Below floor: %s / %s / %s: %s < %s." % (
            c["arm"], c["part"], c["measure"], c["count"], c["minimum"]))
    lines += [
        "",
        "## Arm summaries (descriptive)",
        "",
        "| arm | name | plateau_SR | total_tokens | harm rate | expired_rejection | expiry_revert | "
        "S differs | fast routes | fast accepts |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, ep in result["arms"].items():
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            label, ep.get("name", ARMS[label].name if label in ARMS else ""),
            _f(ep.get("plateau_SR_mean")), _f(ep.get("total_tokens_mean")),
            _f(ep.get("harmful_absorption_rate")),
            ep.get("expired_rejection_total", "n/a"),
            ep.get("expiry_revert_total", "n/a"),
            ep.get("s_choice_differs_off_order_total", "n/a"),
            ep.get("fast_path_routes_total", "n/a"),
            ep.get("fast_accept_total", "n/a"),
        ))
    lines += [
        "",
        "## Per-seed paired estimates for the primary ESF − none family",
        "",
        "No per-seed value is a separate headline.",
        "",
    ]
    lines += _per_seed_rows(primary)
    lines += [
        "",
        "## Token parts and windows (ESF vs none, descriptive)",
        "",
    ]
    for metric in ("task_tokens", "gate_tokens", "overhead_tokens", "verification_tokens"):
        ci = result["bundle_secondary"][metric]
        lines.append("- TOK(%s): %s." % (metric, _ci_text(ci)))
    for metric in ("full_sequence_SR", "pre_shift_SR", "recovery_window_SR"):
        lines.append("- Δ %s: %s." % (metric, _ci_text(result["bundle_secondary"][metric])))
    lines += [
        "",
        "## Descriptive interactions (not an H5 input)",
        "",
    ]
    for arm, by_metric in result["interaction_classes"].items():
        for metric, info in by_metric.items():
            ci = info["ci"]
            lines.append("- %s %s: **%s**; CI [%s, %s]; δ_int %s." % (
                arm, metric, info["class"], _f(ci.get("lo")), _f(ci.get("hi")),
                _f(info.get("delta_int")),
            ))
    lines += [
        "",
        "## Harm reporting",
        "",
    ]
    for label in ("none", "ESF", result["best_single"]):
        ep = result["arms"].get(label, {})
        lines.append(
            "- %s: harmful_absorption_rate %s; persistent harmful at T75 %s; "
            "tasks_on_harmful_policy %s; harmful installations %s; rolled back %s." % (
                label, _f(ep.get("harmful_absorption_rate")),
                ep.get("persistent_harmful_absorption_count", "n/a"),
                ep.get("tasks_on_harmful_policy_total", "n/a"),
                ep.get("harmful_installations_total", "n/a"),
                ep.get("harmful_rolled_back_total", "n/a"),
            )
        )
    lines += [
        "",
        "## Scope and wording limits",
        "",
        "- The result is scoped to deterministic-rule-host-v1, the web_search simulation and "
        "the stream of the pre-registration §5. It is E2, not a hosted-model or real-tool result, "
        "and is not cross-tool evidence.",
        "- An inconclusive or not-supported label does not show that every combination, host "
        "or stream would fail. A mechanism count below its floor is NOT_EXERCISED, not a null "
        "result. Interaction classes are descriptive; no synergy headline is made.",
        "- Class H is not in the stream and no class-H claim is made. No new guard, repair or "
        "selector is registered. No pooling with experiments 1-9, another tool or a hosted model.",
        "- Deviations: none recorded in this generated report; amendments would be rows in "
        "docs/EVIDENCE_LOG.md, never edits to the frozen pre-registration.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--phase", choices=("pilot", "main"), default="pilot")
    ap.add_argument("--main-run", action="store_true",
                    help="explicit opt-in required for the 320-run main run")
    ap.add_argument("--reviewed-by", default=None,
                    help="non-author reviewer for a pre-one-day main run")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--pilot-record", type=Path, nargs="?", const=DEFAULT_PILOT_RECORD,
                    default=None,
                    help="write the pilot record (bare flag uses %s)" %
                         DEFAULT_PILOT_RECORD.relative_to(REPO_ROOT))
    ap.add_argument("--results", type=Path, default=None,
                    help="write the main-run Markdown report")
    ap.add_argument("--summary-dir", type=Path, default=None,
                    help="write the main-run summary.json and runs.jsonl")
    ap.add_argument("--commit", default=None,
                    help="commit id to record (default: git HEAD)")
    return ap


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.phase == "pilot":
        started = _now()
        raw = run_all([PILOT_SEED], PILOT_RUNS, TASKS, args.jobs)
        finished = _now()
        md, checks = pilot_record(raw, started, finished, args.commit or git_commit())
        if args.pilot_record is not None:
            _write(args.pilot_record, md)
            print("wrote %s" % args.pilot_record, file=sys.stderr)
        sys.stdout.write(md)
        return 0 if checks["all_passed"] else 1

    if not args.main_run:
        print("error: main phase requires the explicit --main-run flag", file=sys.stderr)
        return 2
    started = _now()
    try:
        precondition = guard_main_run(started, args.reviewed_by)
    except RuntimeError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    raw = run_all(MAIN_SEEDS, MAIN_RUNS, TASKS, args.jobs)
    finished = _now()
    result = analyse(raw)
    commit = args.commit or git_commit()
    report = report_markdown(
        result, raw, started_at=started, finished_at=finished,
        code_commit=commit, precondition=precondition, reviewer=args.reviewed_by,
    )
    if args.results is not None:
        _write(args.results, report)
        print("wrote %s" % args.results, file=sys.stderr)
    if args.summary_dir is not None:
        summary = {
            "experiment": "combination ablation (experiment 10)",
            "prereg_commit": PREREG_COMMIT, "prereg_sha256": PREREG_SHA256,
            "runner_commit": commit, "started_at": started.isoformat(),
            "finished_at": finished.isoformat(), "precondition": precondition,
            "reviewer": args.reviewed_by, "analysis": result,
        }
        _write(args.summary_dir / "summary.json",
               json.dumps(summary, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
        _write(args.summary_dir / "runs.jsonl",
               "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n"
                       for r in raw))
        print("wrote %s" % args.summary_dir, file=sys.stderr)
    sys.stdout.write(report)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
