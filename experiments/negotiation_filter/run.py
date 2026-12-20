"""Runner for the stage 2 negotiation-filter pilot and main phases.

The implementation PR commits no result.  The runner writes its work to an
explicit ``--out`` directory, records every call and writes the summary that
the results PR publishes.  Offline tests use fake transports; no unit test
calls ``HttpTransport``.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

from .analysis import BOOTSTRAP_B, summarise_model, v1_check
from .cases import (
    LABEL_LEDGER_PATH,
    MAIN_SEEDS,
    PILOT_SEED,
    PREREG_COMMIT,
    PREREG_SHA256,
    CaseState,
    generate_case_states,
    generate_pilot_case_states,
    label_ledger_text,
    probe_case_states,
    v0_check,
)
from .client import (
    MODELS,
    SPEND_CAP_CNY,
    TOKEN_CAP,
    CostCapReached,
    CostLedger,
    HttpTransport,
    ModelClient,
    RunAborted,
    StopRunner,
    Transport,
    UsageMissing,
    validate_price_table,
)
from .prompts import prompt_hashes
from .recording import RunRecorder
from .sim import ARM_ORDER, PROBE_ARMS, run_case_state, simulate_probe_chain

TZ = ZoneInfo("Asia/Shanghai")
PREREG_MERGE_AT = datetime(2026, 12, 19, 11, 46, 5, tzinfo=TZ)
MAIN_NOT_BEFORE = PREREG_MERGE_AT + timedelta(days=1)


def _now() -> datetime:
    return datetime.now(TZ)


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return "unknown"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _append_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def load_prices(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("prices"), dict):
        data = data["prices"]
    return validate_price_table(data)


def _empty_cost() -> Dict[str, Any]:
    return {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "tokens": 0,
        "spend_cny": 0.0,
    }


def _merge_cost(dest: Dict[str, Any], src: Dict[str, Any]) -> None:
    for key in ("calls", "prompt_tokens", "completion_tokens", "tokens"):
        dest[key] = int(dest.get(key, 0)) + int(src.get(key, 0))
    dest["spend_cny"] = round(float(dest.get("spend_cny", 0.0)) + float(src.get("spend_cny", 0.0)), 6)


def _case_states(phase: str) -> List[CaseState]:
    if phase == "pilot":
        return generate_pilot_case_states()
    return generate_case_states(MAIN_SEEDS, include_probes=True)


def run_phase(
    phase: str,
    out_dir: Path,
    prices: Dict[str, Any],
    *,
    transport_factory: Optional[Callable[[str], Transport]] = None,
    runner_commit: Optional[str] = None,
    now: Optional[datetime] = None,
    non_author_review: bool = False,
    b: int = BOOTSTRAP_B,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Run one phase; all writes go under ``out_dir``."""
    if phase not in ("pilot", "main"):
        raise ValueError("phase must be pilot or main")
    now = now or _now()
    if phase == "main" and now < MAIN_NOT_BEFORE and not non_author_review:
        raise ValueError(
            "main run waits until one day after the prereg merge "
            f"({MAIN_NOT_BEFORE.isoformat()}) or a non-author review first"
        )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    prices = validate_price_table(prices)
    ledger_path = out_dir / "cost_ledger.json"
    ledger = CostLedger(prices, path=ledger_path)
    states = _case_states(phase)
    probes = [state for state in states if state.probe]

    manifest: Dict[str, Any] = {
        "phase": phase,
        "prereg_commit": PREREG_COMMIT,
        "prereg_sha256": PREREG_SHA256,
        "prereg_merge_at": PREREG_MERGE_AT.isoformat(),
        "runner_commit": runner_commit or git_commit(),
        "started_at": now.isoformat(),
        "main_not_before": MAIN_NOT_BEFORE.isoformat(),
        "condition_applied": (
            "non_author_review"
            if phase == "main" and now < MAIN_NOT_BEFORE and non_author_review
            else ("one_day_wait" if phase == "main" else None)
        ),
        "models": list(MODELS),
        "prompt_hashes": prompt_hashes(),
        "prices": prices,
        "caps": {
            "tokens": TOKEN_CAP,
            "spend_cny": SPEND_CAP_CNY,
        },
        "seeds": [PILOT_SEED] if phase == "pilot" else list(MAIN_SEEDS),
        "n_case_states": len(states),
        "n_probe_chains": len(probes),
    }
    _write_text(out_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n")

    calls_path = out_dir / f"calls-{phase}.jsonl"
    rows_path = out_dir / f"rows-{phase}.jsonl"
    probes_path = out_dir / f"probes-{phase}.jsonl"
    for path in (calls_path, rows_path, probes_path):
        if path.exists():
            path.unlink()

    rows_by_model: Dict[str, List[Dict[str, Any]]] = {model: [] for model in MODELS}
    probes_by_model: Dict[str, List[Dict[str, Any]]] = {model: [] for model in MODELS}
    cost_by_model: Dict[str, Dict[str, Dict[str, Any]]] = {
        model: {arm: _empty_cost() for arm in ARM_ORDER} for model in MODELS
    }
    extra_failures: Dict[str, List[Dict[str, Any]]] = {model: [] for model in MODELS}
    completed_models: set[str] = set()
    stop_kind: Optional[str] = None
    stop_reason: Optional[str] = None

    def factory(model_id: str) -> Transport:
        if transport_factory is not None:
            return transport_factory(model_id)
        return HttpTransport(model_id)

    try:
        for model_id in MODELS:
            client = ModelClient(model_id, factory(model_id), ledger)
            for seed in manifest["seeds"]:
                for state_name in ("naive_host", "working_host"):
                    run_states = sorted(
                        [
                            state
                            for state in states
                            if state.seed == seed and state.starting_state == state_name
                        ],
                        key=lambda state: (state.index, state.role, state.variant),
                    )
                    if not run_states:
                        continue
                    recorder = RunRecorder(model_id, seed, state_name, client, ledger)
                    aborted: List[CaseState] = []
                    try:
                        for state in run_states:
                            if progress is not None:
                                progress(
                                    f"{model_id} seed={seed} state={state_name} index={state.index}"
                                )
                            try:
                                if state.probe:
                                    probe_rows = simulate_probe_chain(state, recorder)
                                    probes_by_model[model_id].extend(probe_rows)
                                    _append_jsonl(probes_path, probe_rows)
                                else:
                                    rows = run_case_state(state, recorder)
                                    rows_by_model[model_id].extend(rows)
                                    _append_jsonl(rows_path, rows)
                            except RunAborted:
                                aborted.append(state)
                            if ledger.usage_missing_stopped:
                                raise UsageMissing(
                                    "provider usage is missing: further calls are stopped"
                                )
                        # One rerun of each aborted case, in the same run cache.
                        for state in aborted:
                            try:
                                if state.probe:
                                    probe_rows = simulate_probe_chain(state, recorder)
                                    probes_by_model[model_id].extend(probe_rows)
                                    _append_jsonl(probes_path, probe_rows)
                                else:
                                    rows = run_case_state(state, recorder)
                                    rows_by_model[model_id].extend(rows)
                                    _append_jsonl(rows_path, rows)
                            except RunAborted as exc:
                                extra_failures[model_id].append(
                                    {
                                        "kind": "missing_case_after_rerun",
                                        "model_id": model_id,
                                        "case_state_id": state.case_state_id,
                                        "probe": bool(state.probe),
                                        "reason": "provider_run_aborted_after_rerun: " + str(exc),
                                    }
                                )
                            if ledger.usage_missing_stopped:
                                raise UsageMissing(
                                    "provider usage is missing: further calls are stopped"
                                )
                        if ledger.warned and progress is not None:
                            progress("warning: 75% of the shared cost cap was reached")
                    finally:
                        _append_jsonl(calls_path, recorder.records)
                        for arm, cost in recorder.cost_by_arm.items():
                            _merge_cost(cost_by_model[model_id][arm], cost)
            completed_models.add(model_id)
    except CostCapReached as exc:
        stop_kind = "cost_cap_reached"
        stop_reason = str(exc)
    except UsageMissing as exc:
        stop_kind = "usage_missing"
        stop_reason = str(exc)

    unfinished_models = [model_id for model_id in MODELS if model_id not in completed_models]
    if stop_kind is not None:
        for model_id in unfinished_models:
            extra_failures[model_id].append(
                {
                    "kind": stop_kind,
                    "model_id": model_id,
                    "reason": str(stop_reason),
                }
            )

    v0 = v0_check(states)
    v1 = v1_check(states)
    summaries = {}

    for model_id in MODELS:
        summary = summarise_model(
            rows_by_model[model_id],
            probes_by_model[model_id],
            model_id,
            v0_passed=v0["passed"],
            v1=v1,
            probe_states=probes,
            cost=cost_by_model[model_id],
            extra_failures=extra_failures[model_id],
            b=b,
        )
        if model_id in unfinished_models and stop_kind == "cost_cap_reached":
            summary["incomplete"] = True
            summary.setdefault("incomplete_reasons", []).append("cost_cap_reached")
            summary["validity"]["void_reasons"].append("cost_cap_reached")
            summary["primary_decision"] = {
                "label": "VOID",
                "reasons": ["cost_cap_reached"],
                "order": 0,
            }
            summary["secondary_decision"]["label"] = "secondary:VOID"
            summary["secondary_decision"]["reasons"] = ["cost_cap_reached"]
        if model_id in unfinished_models and stop_kind == "usage_missing":
            summary["incomplete"] = True
            summary.setdefault("incomplete_reasons", []).append("usage_missing")
        summaries[model_id] = summary

    summary_all = {
        "phase": phase,
        "manifest": manifest,
        "v0": v0,
        "v1": v1,
        "models": summaries,
        "ledger": ledger.as_dict(),
        "calls_by_model": dict(ledger.calls_by_model),
        "stopped": stop_kind,
        "stop_reason": stop_reason,
        "completed_at": _now().isoformat(),
    }
    _write_text(
        out_dir / f"summary-{phase}.json",
        json.dumps(summary_all, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
    )
    from .report import report_markdown

    _write_text(out_dir / f"RESULTS-{phase}.md", report_markdown(summary_all))
    return summary_all


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=["pilot", "main"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prices", type=Path, required=True)
    parser.add_argument("--runner-commit", default=None)
    parser.add_argument("--non-author-review", action="store_true")
    parser.add_argument("--bootstrap", type=int, default=BOOTSTRAP_B)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    prices = load_prices(args.prices)
    summary = run_phase(
        args.phase,
        args.out,
        prices,
        runner_commit=args.runner_commit,
        non_author_review=args.non_author_review,
        b=args.bootstrap,
    )
    print(json.dumps({"phase": summary["phase"], "completed_at": summary["completed_at"]}))
    return 0


if __name__ == "__main__":  # pragma: no cover - live command
    raise SystemExit(main())
