"""Runner skeleton of the negotiation filter experiment (prereg §11, §15).

Only the smoke path is wired here: it builds the cost ledger, the recording
client over a fake transport and runs one case-state under the three arms
without any network call. The pilot and main phases are declared and refuse to
run until the full runner is written; importing this module never runs a phase.

Usage::

    python3 -m experiments.negotiation_filter.run --phase smoke --out /tmp/nf
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .client import RecordingClient
from .cost import CostLedger
from .generator import CaseSpec, iter_primary_case_states
from .sim import ARMS, run_case_all_arms

#: The two pinned models of prereg §8.1, in run order.
MODELS = ("qwen-plus-2025-12-01", "deepseek-v4.1-flash")

#: The eight main seeds of prereg §11.1, in this order.
MAIN_SEEDS = (2003, 2011, 2017, 2027, 2029, 2039, 2053, 2063)

#: The pilot seed of prereg §11.5; its indices are outside every main range.
PILOT_SEED = 42

#: The pilot indices of prereg §11.5.
PILOT_INDICES = (1000, 1001, 1010, 1011, 1012, 1013, 1020, 1021, 1022, 1023, 1030, 1031)

PHASES = ("smoke", "pilot", "main")

#: The smoke case: the first primary case-state of the first main seed.
SMOKE_SEED = MAIN_SEEDS[0]
SMOKE_INDEX = 0


def smoke_spec(seed: int = SMOKE_SEED, index: int = SMOKE_INDEX) -> CaseSpec:
    """The one case-state the smoke phase runs: the first primary case-state."""
    for spec in iter_primary_case_states(seed):
        if spec.index == index:
            return spec
    raise ValueError("no primary case-state at index " + repr(index))


def smoke_transport() -> Any:
    """The offline transport of the smoke phase: no network, no API key.

    The smoke phase answers every request with the empty strategy reply and the
    reject judge reply, so the run exercises the plumbing (ledger, client,
    request bytes, admission path) without a model call.
    """
    from experiments.llm_host import model as lm

    def transport(body: bytes) -> lm.TransportReply:
        return lm.TransportReply(
            status=200,
            payload={
                "model": lm.MODEL_ID,
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            },
            error_text="",
        )

    return transport


def build_client(model: str, ledger: CostLedger, transport: Any) -> RecordingClient:
    """The recording client of one model over ``transport``, with no sleeping."""
    return RecordingClient(model, ledger=ledger, transport=transport, sleep=lambda _s: None)


def run_smoke(model: str, out: Optional[Path] = None) -> Dict[str, Any]:
    """Run one case-state under the three arms offline and return the record."""
    ledger = CostLedger()
    client = build_client(model, ledger, smoke_transport())
    spec = smoke_spec()
    client.reset_scope(seed=spec.seed, starting_state=spec.starting_state)
    arms = run_case_all_arms(spec, client)
    record = {
        "phase": "smoke",
        "model": model,
        "seed": spec.seed,
        "case_index": spec.index,
        "starting_state": spec.starting_state,
        "content": spec.content,
        "variant": spec.variant,
        "role": spec.role,
        "arms": arms,
        "cost": ledger.as_dict(),
        "calls": len(client.records),
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return record


def run_phase(phase: str, model: str, out: Optional[Path] = None) -> Dict[str, Any]:
    """Dispatch one phase. Only ``smoke`` is implemented in this skeleton."""
    if phase not in PHASES:
        raise ValueError("unknown phase: " + repr(phase))
    if phase == "smoke":
        return run_smoke(model, out)
    raise NotImplementedError(
        "the " + phase + " phase needs the full runner: it is not part of this skeleton"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m experiments.negotiation_filter.run",
        description="Negotiation filter experiment runner (smoke path only).",
    )
    parser.add_argument("--phase", choices=PHASES, default="smoke")
    parser.add_argument("--model", choices=MODELS, default=MODELS[0])
    parser.add_argument("--out", default=None, help="output directory or file")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    out = Path(args.out) if args.out else None
    if out is not None and out.suffix == "":
        out = out / (args.phase + "-" + args.model + ".json")
    try:
        record = run_phase(args.phase, args.model, out)
    except NotImplementedError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps({"phase": record["phase"], "model": record["model"],
                      "arms": sorted(record["arms"])}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
