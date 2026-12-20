"""Runner for smoke, pilot and main phases (prereg §11.5, §15).

Live network calls are never made unless a live transport is injected. Offline
mode uses the fake StrategyTransport and writes only under `--out` (never into
`experiments/negotiation_filter/`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from experiments.llm_host import model as lm

from .client import RecordingClient, request_sha256
from .cost import CostLedger, configure_published_prices
from .generator import (
    CaseSpec,
    iter_primary_case_states,
    iter_probe_specs,
    iter_pilot_case_states,
)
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


def smoke_spec(seed: int = SMOKE_SEED, index: int = SMOKE_INDEX) -> CaseSpec:
    for spec in iter_primary_case_states(seed):
        if spec.index == index and spec.starting_state == "naive_host":
            return spec
    raise ValueError("smoke spec not found")


def offline_transport() -> Any:
    """Fake transport: strategy params from packet content; judge accepts.

    The fake `StrategyTransport` scripts strategy replies by packet content but
    would answer a judge request with a strategy reply. This wrapper keeps the
    strategy behaviour and answers every judge request with `JUDGE_ACCEPT`.
    """
    # Imported lazily so importing run without tests still works.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "experiments"))
    from negotiation_filter_fakes import (  # type: ignore
        JUDGE_ACCEPT,
        StrategyTransport,
        ok_reply,
        request_parts,
        role_of,
    )

    class OfflineTransport(StrategyTransport):
        """Strategy replies by packet content; judge replies always accept.

        The response `model` echoes the model of the request, so the pinned-id
        check of `NegFilterModelClient` passes for either pinned model.
        """

        def reply_text_for(self, body: bytes) -> str:
            if role_of(body) == "judge":
                return JUDGE_ACCEPT
            return super().reply_text_for(body)

        def __call__(self, body: bytes) -> Any:
            self.bodies.append(body)
            self.shas.append(request_sha256(body))
            self.roles.append(role_of(body))
            reply = ok_reply(self.reply_text_for(body), self.usage)
            payload = dict(reply.payload or {})
            payload["model"] = request_parts(body)[0]
            return lm.TransportReply(
                status=reply.status, payload=payload, error_text=reply.error_text
            )

    return OfflineTransport(default="{}", by_sha={})


def build_client(model: str, ledger: CostLedger, transport: Any) -> RecordingClient:
    return RecordingClient(model, transport=transport, ledger=ledger, sleep=lambda _s: None)


def _write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def _arm_order() -> Sequence[str]:
    return ARMS  # D, G, J


def run_smoke(model: str, out: Optional[Path] = None, transport: Any = None) -> Dict[str, Any]:
    ledger = CostLedger()
    configure_published_prices(ledger)
    tr = transport if transport is not None else offline_transport()
    client = build_client(model, ledger, tr)
    spec = smoke_spec()
    client.reset_scope(spec.seed, spec.starting_state)
    records = []
    for arm in _arm_order():
        records.append(run_case_arm(spec, arm, client))
    result = {
        "phase": "smoke",
        "model": model,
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
) -> Dict[str, Any]:
    ledger = CostLedger()
    configure_published_prices(ledger)
    tr = transport if transport is not None else offline_transport()
    client = build_client(model, ledger, tr)
    specs = list(iter_pilot_case_states(PILOT_SEED))
    if offline_limit_cases is not None:
        specs = specs[: max(0, int(offline_limit_cases))]
    case_rows: List[Dict[str, Any]] = []
    for spec in specs:
        client.reset_scope(spec.seed, spec.starting_state)
        if spec.is_probe:
            for arm in _arm_order():
                case_rows.append(run_probe_chain(spec, arm, client))
        else:
            for arm in _arm_order():
                case_rows.append(run_case_arm(spec, arm, client))
    result = {
        "phase": "pilot",
        "model": model,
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
) -> Dict[str, Any]:
    ledger = CostLedger()
    configure_published_prices(ledger)
    tr = transport if transport is not None else offline_transport()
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
    result = {
        "phase": "main",
        "model": model,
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
) -> Dict[str, Any]:
    """Dispatch smoke / pilot / main. `offline=True` forces the fake transport."""
    if phase not in PHASES:
        raise ValueError("unknown phase: " + repr(phase))
    if model not in MODELS:
        raise ValueError("unknown model: " + repr(model))
    tr = transport
    if offline and tr is None:
        tr = offline_transport()
    if phase == "smoke":
        return run_smoke(model, out, transport=tr)
    if phase == "pilot":
        return run_pilot(model, out, transport=tr, offline_limit_cases=offline_limit_cases)
    return run_main(model, out, transport=tr, offline_limit_cases=offline_limit_cases)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Negotiation filter experiment runner")
    parser.add_argument("--phase", choices=PHASES, default="smoke")
    parser.add_argument("--model", choices=MODELS, default=MODELS[0])
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--offline-limit-cases", type=int, default=None)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    result = run_phase(
        args.phase,
        args.model,
        out=args.out,
        offline=bool(args.offline),
        offline_limit_cases=args.offline_limit_cases,
    )
    print(json.dumps({"phase": result["phase"], "model": result["model"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
