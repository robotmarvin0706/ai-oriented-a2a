"""Post-hoc CPS diagnostic on the class-H residence tasks of ``R_cap_watch``.

This is *not* a registered endpoint: it only re-reads the committed
deterministic simulation and reports, for the task indices that arm
``R_cap_watch`` spends in a class-H residence, the cost per success (CPS) and
the success rate (SR) of arms ``A``, ``D2`` and ``R_cap_watch``.

For each tool, over the registered main-run groups (``SEEDS`` x run indices
0..19), the class-H residence task indices of ``R_cap_watch`` are collected
with ``hs.residence_intervals``; on exactly those indices every arm is scored:

* CPS = total task tokens / total successful episodes
* SR  = total successful episodes / total episodes

Counts are pooled over all groups of a tool before the ratios are taken.
"""

from __future__ import annotations

import argparse
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from experiments.cost_repair.sim import SEEDS, run_arm
from experiments.harm_stress import sim as hs

TOOLS: Tuple[str, ...] = ("web_search_timeout", "rate_limited_api_429")
RUNS: Tuple[int, ...] = tuple(range(20))
ARMS: Tuple[str, ...] = ("A", "D2", "R_cap_watch")
REFERENCE_ARM = "R_cap_watch"

HEADER = ("| Tool | A CPS | D2 CPS | R_cap_watch CPS | A SR | D2 SR | R_cap_watch SR |")
RULE = "| --- | --- | --- | --- | --- | --- | --- |"


def _empty_counts() -> Dict[str, int]:
    return {"tokens": 0, "successes": 0, "episodes": 0}


def _add(counts: Dict[str, int], state: Any, tasks: Iterable[int]) -> None:
    for task in tasks:
        i = task - 1
        counts["tokens"] += state.task_tokens[i]
        outcomes = state.task_successes[i]
        counts["successes"] += sum(1 for s in outcomes if s)
        counts["episodes"] += len(outcomes)


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def _finish(counts: Dict[str, int]) -> Dict[str, Any]:
    return {
        "tokens": counts["tokens"],
        "successes": counts["successes"],
        "episodes": counts["episodes"],
        "cps": _ratio(counts["tokens"], counts["successes"]),
        "sr": _ratio(counts["successes"], counts["episodes"]),
    }


def group_states(tool: str, seed: int, run: int) -> Dict[str, Any]:
    """Build the arm states of one main-run group (same construction as run_endpoints)."""
    stream = hs.stream_mod.build_stream(tool, seed, run)
    cache = hs.EvalCache(stream.run_seed, tool)
    return {label: run_arm(label, seed, run, stream, cache, tool) for label in ARMS}


def residence_tasks(state: Any) -> List[int]:
    """The class-H residence task indices of one arm state."""
    return [t for interval in hs.residence_intervals(state) for t in interval["tasks"]]


def diagnose_tool(tool: str, seeds: Sequence[int] = SEEDS,
                  runs: Sequence[int] = RUNS) -> Dict[str, Any]:
    """Pooled CPS/SR of arms A, D2 and R_cap_watch on the R_cap_watch residence tasks."""
    counts = {label: _empty_counts() for label in ARMS}
    groups = 0
    for seed in seeds:
        for run in runs:
            states = group_states(tool, seed, run)
            tasks = residence_tasks(states[REFERENCE_ARM])
            groups += 1
            for label in ARMS:
                _add(counts[label], states[label], tasks)
    out: Dict[str, Any] = {"tool": tool, "groups": groups, "arms": {}}
    for label in ARMS:
        out["arms"][label] = _finish(counts[label])
    return out


def diagnose(tools: Sequence[str] = TOOLS, seeds: Sequence[int] = SEEDS,
             runs: Sequence[int] = RUNS) -> List[Dict[str, Any]]:
    return [diagnose_tool(tool, seeds, runs) for tool in tools]


def _fmt(value: float | None, nd: int) -> str:
    return "n/a" if value is None else f"{value:.{nd}f}"


def format_row(result: Dict[str, Any]) -> str:
    arms = result["arms"]
    cells = [result["tool"]]
    cells += [_fmt(arms[label]["cps"], 1) for label in ARMS]
    cells += [_fmt(arms[label]["sr"], 3) for label in ARMS]
    return "| " + " | ".join(cells) + " |"


def render_table(results: Sequence[Dict[str, Any]]) -> str:
    lines = [HEADER, RULE]
    lines += [format_row(r) for r in results]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tool", choices=TOOLS, action="append",
                   help="restrict to one tool (repeatable); default: both")
    args = p.parse_args(argv)
    tools = tuple(args.tool) if args.tool else TOOLS
    print(render_table(diagnose(tools)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
