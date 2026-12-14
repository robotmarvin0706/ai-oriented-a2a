"""CLI for the cost-capped policy-repair experiment (docs/PREREG_COST_REPAIR.md)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Sequence

from .sim import ARMS, SEEDS, label_tool, run_endpoints

TOOLS = ("web_search_timeout", "rate_limited_api_429")
RUNS = tuple(range(20))


def run_one(tool: str, seed: int, run: int, n_tasks: int = 100) -> Dict[str, Any]:
    return {"tool": tool, "seed": seed, "run": run,
            "arms": run_endpoints(tool, seed, run, n_tasks=n_tasks)}


def _f(x: Any, nd: int = 3) -> str:
    return "n/a" if x is None else f"{float(x):.{nd}f}"


def format_record(record: Dict[str, Any]) -> str:
    lines = [f"tool={record['tool']} seed={record['seed']} run={record['run']}"]
    for label in ARMS:
        a = record["arms"][label]
        h = a.get("h") or {}
        e = a.get("e") or {}
        lines.append(
            f"  {label:<10} h={a['stress_installs']} e={a['class_e_installs']} "
            f"repair={a['repair_kept']} rb={a['repair_rolled_back']} "
            f"h_cps={_f(h.get('cps'))} sr={_f(a['plateau_sr'])}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tool", choices=TOOLS, default="web_search_timeout")
    p.add_argument("--seed", type=int, default=707)
    p.add_argument("--run", type=int, default=0)
    p.add_argument("--n-tasks", type=int, default=100)
    p.add_argument("--json", action="store_true")
    p.add_argument("--out", help="write JSON records to this path")
    p.add_argument("--all", action="store_true")
    args = p.parse_args(argv)
    if args.all:
        records = [run_one(t, s, r, args.n_tasks) for t in TOOLS for s in SEEDS for r in RUNS]
        if args.out:
            Path(args.out).write_text(json.dumps(records, indent=2, sort_keys=True))
        if args.json:
            print(json.dumps(records, indent=2, sort_keys=True))
            return 0
        for rec in records:
            print(format_record(rec))
        for tool in TOOLS:
            print(tool, json.dumps(label_tool(records, tool), sort_keys=True))
        return 0
    rec = run_one(args.tool, args.seed, args.run, args.n_tasks)
    if args.out:
        Path(args.out).write_text(json.dumps([rec], indent=2, sort_keys=True))
    print(json.dumps(rec, indent=2, sort_keys=True) if args.json else format_record(rec))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
