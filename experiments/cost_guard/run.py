"""CLI for the cost-guardrail experiment (``docs/PREREG_COST_GUARD.md``).

This module runs the simulation; it is not normative and does not call a model.
The pilot and main-run triples are not hard-coded here: the caller passes
``--seed``/``--run`` or uses ``--all`` for the six registered seeds.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from .sim import ALL_ARMS, label_tool, run_endpoints

TOOLS = ("web_search_timeout", "rate_limited_api_429")
SEEDS = (101, 202, 303, 404, 505, 606)
RUNS = tuple(range(20))


def run_one(tool: str, seed: int, run: int, n_tasks: int = 100) -> Dict[str, Any]:
    return {"tool": tool, "seed": seed, "run": run,
            "arms": run_endpoints(tool, seed, run, n_tasks=n_tasks)}


def _fmt(x: Any, nd: int = 3) -> str:
    return "n/a" if x is None else f"{float(x):.{nd}f}"


def format_record(record: Dict[str, Any]) -> str:
    lines = [f"tool={record['tool']} seed={record['seed']} run={record['run']}"]
    for label in ALL_ARMS:
        arm = record["arms"][label]
        lines.append(
            f"  {label:<7} h_installs={arm['stress_installs']} "
            f"h_blocks={arm['cost_guard_class_h_blocks']} "
            f"E_installs={arm['class_e_installs']} "
            f"E_false={arm['cost_guard_false_rollbacks']} "
            f"plSR={_fmt(arm['plateau_sr'])} tokens={arm['task_tokens']} "
            f"routes={[r['route'] for r in arm.get('residences', [])][:4]}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", choices=TOOLS, default="web_search_timeout")
    parser.add_argument("--seed", type=int, default=101)
    parser.add_argument("--run", type=int, default=0)
    parser.add_argument("--n-tasks", type=int, default=100)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", help="write the JSON records to this path")
    parser.add_argument("--all", action="store_true",
                        help="run the six registered seeds x 20 runs for both tools")
    args = parser.parse_args(argv)
    if args.all:
        records = []
        for tool in TOOLS:
            for seed in SEEDS:
                for run in RUNS:
                    records.append(run_one(tool, seed, run, args.n_tasks))
        if args.out:
            Path(args.out).write_text(json.dumps(records, indent=2, sort_keys=True))
        if args.json:
            print(json.dumps(records, indent=2, sort_keys=True))
            return 0
        for record in records:
            print(format_record(record))
        for tool in TOOLS:
            print(tool, json.dumps(label_tool(records, tool), sort_keys=True))
        return 0
    record = run_one(args.tool, args.seed, args.run, args.n_tasks)
    if args.out:
        Path(args.out).write_text(json.dumps([record], indent=2, sort_keys=True))
    print(json.dumps(record, indent=2, sort_keys=True) if args.json else format_record(record))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
