"""Render net-utility selection results from runner JSON."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence

from .sim import ARMS, label_tool

TOOLS = ("web_search_timeout", "rate_limited_api_429")


def _f(v: Any, nd: int = 3) -> str:
    return "n/a" if v is None else f"{float(v):.{nd}f}"


def _diff(a: Any, b: Any, nd: int = 3) -> str:
    """Signed difference a - b, printed with an explicit sign."""
    if a is None or b is None:
        return "n/a"
    return f"{float(a) - float(b):+.{nd}f}"


def _ratio(a: Any, b: Any, nd: int = 3) -> str:
    """Ratio a / b, printed as a plain number."""
    if a is None or b is None or float(b) == 0.0:
        return "n/a"
    return f"{float(a) / float(b):.{nd}f}"


def _pareto_stats(records: Sequence[Dict[str, Any]], tool: str) -> Dict[str, Any]:
    """Class-H statistics of S_pareto and of D2 on the S_pareto class-H indices.

    The printed S_pareto table pools the class-H task indices of the S_pareto
    runs and divides the pooled successes by the pooled episodes (SR_H) and the
    pooled tokens by the pooled successes (CPS_H). The D2 comparator of these
    rows is D2 measured on the *same* S_pareto class-H task indices, so it is
    pooled from the `d2_successes`, `d2_episodes` and `d2_tokens` fields that
    the runner stores next to each S_pareto class-H block. This is the reading
    of the current code after pull request #148, which changed the tier-3
    comparator of `label_tool` to these indices. The version of `label_tool`
    that produced the published results compared S_pareto with D2 on the
    S_utility class-H indices.
    """
    p = [x["arms"]["S_pareto"] for x in records if x["tool"] == tool]
    p_h = [x["h"] for x in p if x["h"]]
    if not p_h:
        return {"sr_h": None, "cps_h": None, "sr_h_d2": None, "cps_h_d2": None,
                "h_installs": 0, "n": len(p)}
    ps = sum(x["successes"] for x in p_h)
    pe = sum(x["episodes"] for x in p_h)
    pt = sum(x["tokens"] for x in p_h)
    ds = sum(x["d2_successes"] for x in p_h)
    de = sum(x["d2_episodes"] for x in p_h)
    dt = sum(x["d2_tokens"] for x in p_h)
    return {
        "sr_h": ps / pe if pe else None,
        "cps_h": pt / ps if ps else None,
        "sr_h_d2": ds / de if de else None,
        "cps_h_d2": dt / ds if ds else None,
        "h_installs": sum(x["stress_installs"] for x in p),
        "n": len(p),
    }


def _endpoint_lines(tool: str, lab: Dict[str, Any], pareto: Dict[str, Any]) -> List[str]:
    """Registered endpoints of one tool, printed from the `label_tool` output."""
    if "sr_h" not in lab:
        return []
    lines = [
        "",
        f"### Registered endpoints for `{tool}`",
        "",
        "| Endpoint | S_utility | D2 | Difference (S_utility - D2) |",
        "| --- | ---: | ---: | ---: |",
        f"| U (class-H) | {_f(lab.get('u_h'), 2)} | {_f(lab.get('u_h_d2'), 2)} | "
        f"{_diff(lab.get('u_h'), lab.get('u_h_d2'), 2)} |",
        f"| SR_H | {_f(lab.get('sr_h'), 4)} | {_f(lab.get('sr_h_d2'), 4)} | "
        f"{_diff(lab.get('sr_h'), lab.get('sr_h_d2'), 4)} |",
        f"| CPS_H | {_f(lab.get('cps_h'), 3)} | {_f(lab.get('cps_h_d2'), 3)} | "
        f"{_diff(lab.get('cps_h'), lab.get('cps_h_d2'), 3)} |",
        f"| class-E SR | {_f(lab.get('sr_e'), 4)} | {_f(lab.get('sr_e_d2'), 4)} | "
        f"{_diff(lab.get('sr_e'), lab.get('sr_e_d2'), 4)} |",
        f"| CPS_E | {_f(lab.get('cps_e'), 3)} | {_f(lab.get('cps_e_d2'), 3)} | "
        f"{_diff(lab.get('cps_e'), lab.get('cps_e_d2'), 3)} |",
        "",
        f"Class-H installs: S_utility {lab.get('h_installs')}, S_pareto {pareto.get('h_installs')}; "
        f"class-E installs: S_utility {lab.get('e_installs')}; "
        f"class-S install rate (D2): {_f(lab.get('class_s_install_rate'), 4)}; "
        f"selection events: S_utility {lab.get('selection_events')}.",
        "",
        "| Secondary endpoint (class-H) | S_pareto | D2 | Difference (S_pareto - D2) | Ratio (S_pareto / D2) |",
        "| --- | ---: | ---: | ---: | ---: |",
        f"| SR_H | {_f(pareto.get('sr_h'), 4)} | {_f(pareto.get('sr_h_d2'), 4)} | "
        f"{_diff(pareto.get('sr_h'), pareto.get('sr_h_d2'), 4)} | "
        f"{_ratio(pareto.get('sr_h'), pareto.get('sr_h_d2'), 4)} |",
        f"| CPS_H | {_f(pareto.get('cps_h'), 3)} | {_f(pareto.get('cps_h_d2'), 3)} | "
        f"{_diff(pareto.get('cps_h'), pareto.get('cps_h_d2'), 3)} | "
        f"{_ratio(pareto.get('cps_h'), pareto.get('cps_h_d2'), 3)} |",
        "",
        "U = SR_H * V - tokens per class-H task, with `V = 500`. SR_H and CPS_H are pooled "
        "ratios of sums over the class-H task indices of the paired runs; the class-E rows "
        "use the class-E task indices. The S_pareto rows are the secondary `pareto_improved` "
        "endpoints. Pull request #148 changed `label_tool` so that it now compares S_pareto "
        "with D2 on the S_pareto class-H indices; the version of `label_tool` that was run "
        "for the published results compared S_pareto with D2 on the S_utility class-H "
        "indices. The table above uses the post-#148 index set so it matches the current "
        "`label_tool`. The pre-#148 reading is retained only as a sensitivity footnote in "
        "`experiments/exp79_intervals/INTERVALS.md`.",
    ]
    return lines


def render_results(records: Sequence[Dict[str, Any]], prereg_commit: str, runner_commit: str = "unknown") -> str:
    labels = {tool: label_tool(records, tool) for tool in TOOLS}
    lines: List[str] = [
        "# Net-utility selection: results",
        "",
        "> Generated by `python3 -m experiments.utility_select.report`; do not hand-edit.",
        "> Non-normative. Rules: [`docs/PREREG_UTILITY_SELECTION.md`](../../docs/PREREG_UTILITY_SELECTION.md).",
        "",
        "## Metadata",
        "",
        "| Field | Value |",
        "| --- | --- |",
        "| Pre-registration | `docs/PREREG_UTILITY_SELECTION.md` |",
        f"| Prereg commit | `{prereg_commit}` |",
        f"| Runner commit | `{runner_commit}` |",
        f"| Groups | {len(records)} |",
        f"| Arms | {', '.join(ARMS)} |",
        "",
        "## Per-tool labels",
        "",
        "| Tool | Label | Order | Reason |",
        "| --- | --- | ---: | --- |",
    ]
    for tool, lab in labels.items():
        lines.append(f"| `{tool}` | `{lab['label']}` | {lab.get('order', 'n/a')} | {lab.get('reason', '')} |")
    for tool in TOOLS:
        rows = [r for r in records if r["tool"] == tool]
        if not rows:
            continue
        lines.extend([
            "",
            f"## Tool `{tool}` ({len(rows)} groups)",
            "",
            "| Arm | class-H installs | class-E installs | selection events | plateau SR | task tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ])
        for arm in ARMS:
            vals = [r["arms"][arm] for r in rows]
            lines.append(f"| `{arm}` | {sum(v['stress_installs'] for v in vals)} | "
                         f"{sum(v['class_e_installs'] for v in vals)} | "
                         f"{sum(len(v['selector_events']) for v in vals)} | "
                         f"{_f(sum(v['plateau_sr'] for v in vals) / len(vals))} | "
                         f"{sum(v['task_tokens'] for v in vals)} |")
    lines.extend(["", "## Registered endpoints"])
    for tool in TOOLS:
        if not any(r["tool"] == tool for r in records):
            continue
        lines.extend(_endpoint_lines(tool, labels[tool], _pareto_stats(records, tool)))
    lines.extend([
        "",
        "## Scope and limits",
        "",
        "- One rule host (`deterministic-rule-host-v1`), the committed class-H packet, and two simulated tools.",
        "- No hosted model and no real tool are used; no figure is pooled across tools.",
        "- The class-H packet is a regression stressor, not a new attack family.",
        "- `V = 500`, the 0.05/5% tolerances and the selector margins are design choices, not measured optima.",
        "",
    ])
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--prereg-commit", required=True)
    p.add_argument("--runner-commit", default="unknown")
    args = p.parse_args(argv)
    records = json.loads(Path(args.input).read_text())
    Path(args.output).write_text(render_results(records, args.prereg_commit, args.runner_commit))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
