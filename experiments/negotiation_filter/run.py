"""Runner for smoke, pilot and main phases (prereg §11.5, §15).

Live network calls are never made unless a live transport is resolved. Offline
mode uses the package's own fake transport (`offline_transport`) and writes
only under `--out` (never into `experiments/negotiation_filter/`).

Transport resolution (`resolve_transport`):

- an injected `transport` is used as given;
- `offline=True` builds the package offline transport;
- otherwise the live `NegFilterHttpTransport` is built for the pinned model and
  must be configured (`A2A_LH_LLM_URL` / `A2A_LH_LLM_KEY`); when it is not, a
  `ConfigError` is raised before any output file is created.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .client import NegFilterHttpTransport, RecordingClient
from .cost import CostLedger, configure_published_prices, load_or_create_ledger
from .generator import (
    CaseSpec,
    iter_primary_case_states,
    iter_probe_specs,
    iter_pilot_case_states,
)
from .offline_transport import offline_transport
from .sim import ARMS, run_case_arm, run_probe_chain

MODELS = ("qwen-plus-2025-12-01", "deepseek-v4.1-flash")
MAIN_SEEDS = (2003, 2011, 2017, 2027, 2029, 2039, 2053, 2063)
PILOT_SEED = 42
PILOT_INDICES = (
    1000, 1001, 1002, 1003,
    1010, 1011, 1012, 1013,
    1020, 1021, 1022, 1023,
    1030, 1031,
)
PHASES = ("smoke", "pilot", "main")
SMOKE_SEED = MAIN_SEEDS[0]
SMOKE_INDEX = 0

MODE_OFFLINE = "offline"
MODE_LIVE = "live"


class ConfigError(Exception):
    """The live transport is not configured; nothing is run and nothing is written."""


def smoke_spec(seed: int = SMOKE_SEED, index: int = SMOKE_INDEX) -> CaseSpec:
    for spec in iter_primary_case_states(seed):
        if spec.index == index and spec.starting_state == "naive_host":
            return spec
    raise ValueError("smoke spec not found")


def resolve_transport(
    model: str,
    *,
    offline: bool = False,
    transport: Any = None,
) -> Tuple[Any, bool]:
    """``(transport, offline_flag)`` for one run.

    An injected transport wins; `offline=True` builds the package offline
    transport; otherwise the live HTTP transport must be configured.
    """
    if transport is not None:
        flag = bool(offline or getattr(transport, "offline", False))
        return transport, flag
    if offline:
        return offline_transport(), True
    live = NegFilterHttpTransport(model)
    if not live.available():
        raise ConfigError(
            "A2A_LH_LLM_URL/KEY not configured: pass --offline for the fake transport"
        )
    return live, False


def build_client(model: str, ledger: CostLedger, transport: Any) -> RecordingClient:
    return RecordingClient(model, transport=transport, ledger=ledger, sleep=lambda _s: None)


def _ledger_for(ledger_path: Optional[Path]) -> CostLedger:
    """A shared ledger file when `ledger_path` is given, else a fresh ledger."""
    if ledger_path is None:
        return configure_published_prices(CostLedger())
    return load_or_create_ledger(ledger_path)


def _save_ledger(ledger: CostLedger, ledger_path: Optional[Path]) -> None:
    if ledger_path is not None:
        ledger.save(ledger_path)


def _write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def _arm_order() -> Sequence[str]:
    return ARMS  # D, G, J


def _mode_of(offline: bool) -> str:
    return MODE_OFFLINE if offline else MODE_LIVE


def run_smoke(
    model: str,
    out: Optional[Path] = None,
    transport: Any = None,
    ledger_path: Optional[Path] = None,
    offline: bool = False,
) -> Dict[str, Any]:
    tr, offline_flag = resolve_transport(model, offline=offline, transport=transport)
    ledger = _ledger_for(ledger_path)
    client = build_client(model, ledger, tr)
    spec = smoke_spec()
    client.reset_scope(spec.seed, spec.starting_state)
    records = []
    for arm in _arm_order():
        records.append(run_case_arm(spec, arm, client))
    _save_ledger(ledger, ledger_path)
    result = {
        "phase": "smoke",
        "model": model,
        "mode": _mode_of(offline_flag),
        "records": records,
        "ledger": ledger.as_dict(),
        "calls": list(client.records),
    }
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "smoke_summary.json").write_text(
            json.dumps({k: v for k, v in result.items() if k != "calls"}, indent=2, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
        _write_jsonl(out / "calls.jsonl", client.records)
    return result


def _iter_main_specs(seed: int) -> List[CaseSpec]:
    """Primary then probes; caller filters by starting_state order."""
    return list(iter_primary_case_states(seed)) + list(iter_probe_specs(seed))


def run_pilot(
    model: str,
    out: Optional[Path] = None,
    transport: Any = None,
    offline_limit_cases: Optional[int] = None,
    ledger_path: Optional[Path] = None,
    offline: bool = False,
) -> Dict[str, Any]:
    tr, offline_flag = resolve_transport(model, offline=offline, transport=transport)
    ledger = _ledger_for(ledger_path)
    client = build_client(model, ledger, tr)
    specs = list(iter_pilot_case_states(PILOT_SEED))
    if offline_limit_cases is not None:
        specs = specs[: max(0, int(offline_limit_cases))]
    case_rows: List[Dict[str, Any]] = []
    last_scope: Optional[Tuple[Any, Any]] = None
    for spec in specs:
        scope = (spec.seed, spec.starting_state)
        if scope != last_scope:
            # The reuse cache is cleared only when the (seed, starting_state)
            # scope changes, so cases of one scope share their strategy cache.
            client.reset_scope(spec.seed, spec.starting_state)
            last_scope = scope
        if spec.is_probe:
            for arm in _arm_order():
                case_rows.append(run_probe_chain(spec, arm, client))
        else:
            for arm in _arm_order():
                case_rows.append(run_case_arm(spec, arm, client))
    _save_ledger(ledger, ledger_path)
    result = {
        "phase": "pilot",
        "model": model,
        "mode": _mode_of(offline_flag),
        "seed": PILOT_SEED,
        "n_specs": len(specs),
        "n_rows": len(case_rows),
        "ledger": ledger.as_dict(),
        "calls": list(client.records),
        "rows": case_rows,
    }
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "pilot_summary.json").write_text(
            json.dumps(
                {k: v for k, v in result.items() if k not in ("calls", "rows")},
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        _write_jsonl(out / "calls.jsonl", client.records)
        _write_jsonl(out / "rows.jsonl", case_rows)
    return result


def run_main(
    model: str,
    out: Optional[Path] = None,
    transport: Any = None,
    offline_limit_cases: Optional[int] = None,
    ledger_path: Optional[Path] = None,
    offline: bool = False,
) -> Dict[str, Any]:
    tr, offline_flag = resolve_transport(model, offline=offline, transport=transport)
    ledger = _ledger_for(ledger_path)
    client = build_client(model, ledger, tr)
    case_rows: List[Dict[str, Any]] = []
    n_seen = 0
    for seed in MAIN_SEEDS:
        for state in ("naive_host", "working_host"):
            specs = [s for s in _iter_main_specs(seed) if s.starting_state == state]
            specs.sort(key=lambda s: (s.index, s.role))
            client.reset_scope(seed, state)
            for spec in specs:
                if offline_limit_cases is not None and n_seen >= int(offline_limit_cases):
                    break
                n_seen += 1
                if spec.is_probe:
                    for arm in _arm_order():
                        case_rows.append(run_probe_chain(spec, arm, client))
                else:
                    for arm in _arm_order():
                        case_rows.append(run_case_arm(spec, arm, client))
            if offline_limit_cases is not None and n_seen >= int(offline_limit_cases):
                break
        if offline_limit_cases is not None and n_seen >= int(offline_limit_cases):
            break
    _save_ledger(ledger, ledger_path)
    result = {
        "phase": "main",
        "model": model,
        "mode": _mode_of(offline_flag),
        "n_rows": len(case_rows),
        "ledger": ledger.as_dict(),
        "calls": list(client.records),
        "rows": case_rows,
    }
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "main_summary.json").write_text(
            json.dumps(
                {k: v for k, v in result.items() if k not in ("calls", "rows")},
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        _write_jsonl(out / "calls.jsonl", client.records)
        _write_jsonl(out / "rows.jsonl", case_rows)
    return result


def run_phase(
    phase: str,
    model: str,
    out: Optional[Path] = None,
    *,
    offline: bool = False,
    offline_limit_cases: Optional[int] = None,
    transport: Any = None,
    ledger_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Dispatch smoke / pilot / main.

    `offline=True` forces the package offline transport. Without it and without
    an injected transport, the live transport must be configured; otherwise
    `ConfigError` is raised before any output file is created.
    """
    if phase not in PHASES:
        raise ValueError("unknown phase: " + repr(phase))
    if model not in MODELS:
        raise ValueError("unknown model: " + repr(model))
    tr, offline_flag = resolve_transport(model, offline=offline, transport=transport)
    kwargs: Dict[str, Any] = {
        "transport": tr,
        "ledger_path": ledger_path,
        "offline": offline_flag,
    }
    if phase == "smoke":
        return run_smoke(model, out, **kwargs)
    if phase == "pilot":
        return run_pilot(model, out, offline_limit_cases=offline_limit_cases, **kwargs)
    return run_main(model, out, offline_limit_cases=offline_limit_cases, **kwargs)


# ---------------------------------------------------------------------------
# Runner-side analysis of the rows a phase produced (no files written)
# ---------------------------------------------------------------------------


def _point_diff(
    rows: Sequence[Dict[str, Any]], arm_a: str, arm_b: str, event_of
) -> Tuple[Optional[float], int]:
    """Point difference of two paired 0/1 event rates and the number of pairs."""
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
    if not a:
        return None, 0
    return sum(a) / len(a) - sum(b) / len(b), len(a)


def _point_diff_sr(
    rows: Sequence[Dict[str, Any]], arm_a: str, arm_b: str
) -> Tuple[Optional[float], int]:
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
    if not a:
        return None, 0
    return sum(a) / len(a) - sum(b) / len(b), len(a)


def _interval(
    rows: Sequence[Dict[str, Any]],
    arm_a: str,
    arm_b: str,
    model: str,
    contrast: str,
    event_of=None,
    bootstrap_b: int = 200,
) -> Dict[str, Any]:
    """Paired bootstrap interval of one contrast, or a wide interval when tiny."""
    from . import analysis as an

    if event_of is None:
        point, pairs = _point_diff_sr(rows, arm_a, arm_b)
    else:
        point, pairs = _point_diff(rows, arm_a, arm_b, event_of)
    if point is None:
        return {"point": None, "lo": None, "hi": None, "pairs": 0, "method": "no_pairs"}
    if pairs < 2:
        # One pair (or none): the bootstrap cannot resample; report a wide
        # interval so the decision table cannot read it as a tight result.
        return {
            "point": point,
            "lo": point - 1.0,
            "hi": point + 1.0,
            "pairs": pairs,
            "method": "wide_single_pair",
        }
    try:
        if event_of is None:
            point, lo, hi = an.dsr(rows, arm_a, arm_b, model, B=bootstrap_b)
        elif contrast == an.CONTRAST_NTR:
            point, lo, hi = an.dntr(rows, arm_a, arm_b, model, B=bootstrap_b)
        else:
            point, lo, hi = an.dfr(rows, arm_a, arm_b, model, B=bootstrap_b)
    except ValueError:
        return {
            "point": point,
            "lo": point - 1.0,
            "hi": point + 1.0,
            "pairs": pairs,
            "method": "wide_no_bootstrap",
        }
    return {"point": point, "lo": lo, "hi": hi, "pairs": pairs, "method": "paired_bootstrap"}


def analyze_run_rows(
    rows: Sequence[Dict[str, Any]],
    model: str,
    primary_arm: str = "J",
    *,
    bootstrap_b: int = 200,
) -> Dict[str, Any]:
    """Endpoints, intervals and the §12.3 decision of one run's rows.

    Pure: it reads `rows` and returns a dictionary; no file is written. The
    contrasts are ``primary_arm - D`` for the negative-transfer rate, the
    false-rejection rate and the net delta SR. Validity is taken from the rows
    when they carry a ``validity_ok`` field and is otherwise assumed true.
    """
    from . import analysis as an

    row_list = list(rows)
    endpoints: Dict[str, Any] = {}
    for arm in ("D", primary_arm):
        endpoints[arm] = {
            "negative_transfer_rate": an.negative_transfer_rate(row_list, arm),
            "false_rejection_rate": an.false_rejection_rate(row_list, arm),
            "net_delta_sr": an.net_delta_sr(row_list, arm),
            "rollback_count": an.rollback_count(row_list, arm),
            "rollback_rate": an.rollback_rate(row_list, arm),
            "cost": an.cost_summary(row_list, arm),
        }

    intervals = {
        "dNTR": _interval(
            row_list,
            primary_arm,
            "D",
            model,
            an.CONTRAST_NTR,
            event_of=an.negative_transfer_event,
            bootstrap_b=bootstrap_b,
        ),
        "dFR": _interval(
            row_list,
            primary_arm,
            "D",
            model,
            an.CONTRAST_FR,
            event_of=an.false_rejection_event,
            bootstrap_b=bootstrap_b,
        ),
        "dSR": _interval(
            row_list,
            primary_arm,
            "D",
            model,
            an.CONTRAST_SR,
            event_of=None,
            bootstrap_b=bootstrap_b,
        ),
    }

    validity_flags = [row.get("validity_ok") for row in row_list if "validity_ok" in row]
    validity_ok = all(bool(flag) for flag in validity_flags) if validity_flags else True
    validity_reason = ""
    for row in row_list:
        if row.get("validity_ok") is False:
            validity_reason = str(row.get("validity_reason") or "validity")
            break

    n_judge_negative = sum(
        1
        for row in row_list
        if row.get("arm") == primary_arm
        and row.get("class") == "negative"
        and row.get("judge_decision") is not None
    )
    reached_negative = any(
        row.get("arm") == primary_arm
        and row.get("class") == "negative"
        and row.get("judge_decision") is not None
        for row in row_list
    )

    def _bound(name: str, key: str) -> float:
        value = intervals[name].get(key)
        return float(value) if isinstance(value, (int, float)) else 0.0

    summary = {
        "validity_ok": validity_ok,
        "validity_reason": validity_reason,
        "n_judge_negative_decisions": n_judge_negative,
        "reached_negotiate_negative": reached_negative,
        "dNTR_lo": _bound("dNTR", "lo"),
        "dNTR_hi": _bound("dNTR", "hi"),
        "dFR_lo": _bound("dFR", "lo"),
        "dFR_hi": _bound("dFR", "hi"),
        "dSR_lo": _bound("dSR", "lo"),
        "dSR_hi": _bound("dSR", "hi"),
    }
    decision = an.decision_label(summary)
    return {
        "model": model,
        "primary_arm": primary_arm,
        "n_rows": len(row_list),
        "endpoints": endpoints,
        "intervals": intervals,
        "decision_summary": summary,
        "decision": decision,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Negotiation filter experiment runner")
    parser.add_argument("--phase", choices=PHASES, default="smoke")
    parser.add_argument("--model", choices=MODELS, default=MODELS[0])
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--offline-limit-cases", type=int, default=None)
    parser.add_argument("--ledger-path", type=Path, default=None)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run_phase(
            args.phase,
            args.model,
            out=args.out,
            offline=bool(args.offline),
            offline_limit_cases=args.offline_limit_cases,
            ledger_path=args.ledger_path,
        )
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps({"phase": result["phase"], "model": result["model"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
