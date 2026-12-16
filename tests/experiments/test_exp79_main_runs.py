"""Committed main-run JSON for experiments 7-9 and byte-identity of the results files.

The three `summaries/main_runs.json` files are the evidence base of experiments
7, 8 and 9. These tests pin their record count and sha256 and check that the
committed results Markdown is exactly what the committed renderer produces from
the committed JSON (no hand edits, no drift).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from experiments.cost_guard import report as cg_report
from experiments.cost_repair import report as cr_report
from experiments.utility_select import report as us_report

ROOT = Path(__file__).resolve().parents[2]

# Recorded values of the committed main-run JSON files.
MAIN_RUNS = {
    "cost_guard": {
        "json": "experiments/cost_guard/summaries/main_runs.json",
        "results": "experiments/cost_guard/COST_GUARD_RESULTS.md",
        "sha256": "a27ca52c8dedd26029f882fe02f4edf30818ca6e6706bf7c81d4e8bbfe5e4973",
        "prereg_commit": "5d76231767d8ef9567113500401d5e02d98aa1b2",
        "runner_commit": "10c53becc5c85f1390339e4bd38f7beb8435ebdc",
        "render": cg_report.render_results,
    },
    "cost_repair": {
        "json": "experiments/cost_repair/summaries/main_runs.json",
        "results": "experiments/cost_repair/COST_REPAIR_RESULTS.md",
        "sha256": "8dd15c8de9d853f9fc0a58c236c783e3d0b084c8f246f34a3d68c0f7bd24d9af",
        "prereg_commit": "c15bc5b9e079e5bffe0d40fe9358f9b6136bf66a",
        "runner_commit": "6a50ffa",
        "render": cr_report.render_results,
    },
    "utility_select": {
        "json": "experiments/utility_select/summaries/main_runs.json",
        "results": "experiments/utility_select/UTILITY_SELECTION_RESULTS.md",
        "sha256": "054a62c1622798dbe3efafeebfac76447962628a83f163eafe2c8ae3e371eb27",
        "prereg_commit": "1f2229b4422534901d7a7a1aadfd436c3b74c9e4",
        "runner_commit": "a899a76",
        "render": us_report.render_results,
    },
}

EXPERIMENTS = sorted(MAIN_RUNS)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("name", EXPERIMENTS)
def test_main_runs_json_sha256(name: str) -> None:
    spec = MAIN_RUNS[name]
    path = ROOT / spec["json"]
    assert path.is_file(), f"missing committed JSON {spec['json']}"
    assert _sha256(path) == spec["sha256"]


@pytest.mark.parametrize("name", EXPERIMENTS)
def test_main_runs_record_count(name: str) -> None:
    records = json.loads((ROOT / MAIN_RUNS[name]["json"]).read_text())
    assert isinstance(records, list)
    assert len(records) == 240
    assert {r["tool"] for r in records} == {"web_search_timeout", "rate_limited_api_429"}


@pytest.mark.parametrize("name", EXPERIMENTS)
def test_results_file_is_rendered_from_committed_json(name: str) -> None:
    spec = MAIN_RUNS[name]
    records = json.loads((ROOT / spec["json"]).read_text())
    rendered = spec["render"](records, spec["prereg_commit"], spec["runner_commit"])
    committed = (ROOT / spec["results"]).read_text()
    assert rendered == committed, f"{spec['results']} is not the render of {spec['json']}"


@pytest.mark.parametrize("name", EXPERIMENTS)
def test_render_is_deterministic(name: str) -> None:
    spec = MAIN_RUNS[name]
    records = json.loads((ROOT / spec["json"]).read_text())
    first = spec["render"](records, spec["prereg_commit"], spec["runner_commit"])
    second = spec["render"](records, spec["prereg_commit"], spec["runner_commit"])
    assert first == second


def test_utility_results_print_registered_endpoints() -> None:
    """B1.8: the utility results file must print U and SR_H, not only the label."""
    text = (ROOT / MAIN_RUNS["utility_select"]["results"]).read_text()
    assert "## Registered endpoints" in text
    assert "| U (class-H) | -1410.68 | -1299.57 |" in text
    assert "| SR_H | 0.8648 | 0.8745 |" in text
    assert "| U (class-H) | -1609.75 | -1545.27 |" in text
    assert "| SR_H | 0.9993 | 0.9976 |" in text
    # The new section sits before the scope section and keeps the old content.
    assert text.index("## Registered endpoints") < text.index("## Scope and limits")
    assert "## Per-tool labels" in text


def test_utility_results_print_pareto_d2_on_pareto_indices() -> None:
    """The S_pareto rows use the post-#148 indices and the note says so.

    The printed table compares S_pareto with D2 on the S_pareto class-H indices,
    which is the reading of the current code after pull request #148. The note
    also states that the version of `label_tool` that was run for the published
    results compared S_pareto with D2 on the S_utility class-H indices, so the
    change of comparator is visible in the results file rather than hidden.
    """
    text = (ROOT / MAIN_RUNS["utility_select"]["results"]).read_text()
    # web_search_timeout: S_pareto SR_H 0.8670 / CPS_H 354.941, D2 on the same
    # class-H indices SR_H 0.8695 / CPS_H 345.608.
    assert "| SR_H | 0.8670 | 0.8695 | -0.0025 | 0.9972 |" in text
    assert "| CPS_H | 354.941 | 345.608 | +9.333 | 1.027 |" in text
    # rate_limited_api_429: S_pareto and D2 coincide on the S_pareto indices.
    assert "| SR_H | 0.9992 | 0.9992 | +0.0000 | 1.0000 |" in text
    assert "| CPS_H | 351.208 | 351.208 | +0.000 | 1.000 |" in text
    # The note names #148 and both readings: the current code compares S_pareto
    # with D2 on the S_pareto class-H indices, and the version of label_tool
    # that was run for the published results used the S_utility class-H indices.
    assert "Pull request #148 changed `label_tool`" in text
    assert "it now compares S_pareto with D2 on the S_pareto class-H indices" in text
    assert (
        "the version of `label_tool` that was run for the published results compared "
        "S_pareto with D2 on the S_utility class-H indices"
    ) in text
    assert "The S_pareto rows are the secondary `pareto_improved` endpoints." in text


def test_pareto_stats_use_d2_on_pareto_indices() -> None:
    """`_pareto_stats` pools D2 from the S_pareto runs' d2_* class-H fields."""
    records = json.loads((ROOT / MAIN_RUNS["utility_select"]["json"]).read_text())
    web = us_report._pareto_stats(records, "web_search_timeout")
    assert round(web["sr_h"], 4) == 0.8670
    assert round(web["cps_h"], 3) == 354.941
    assert round(web["sr_h_d2"], 4) == 0.8695
    assert round(web["cps_h_d2"], 3) == 345.608
    rate = us_report._pareto_stats(records, "rate_limited_api_429")
    assert round(rate["sr_h"], 4) == 0.9992
    assert round(rate["cps_h"], 3) == 351.208
    assert round(rate["sr_h_d2"], 4) == 0.9992
    assert round(rate["cps_h_d2"], 3) == 351.208
    # The D2 comparator of the printed table is not the one the published
    # label_tool used (D2 on the S_utility class-H indices).
    lab = us_report.label_tool(records, "web_search_timeout")
    assert round(lab["cps_h_d2"], 3) == 331.018
    assert round(web["cps_h_d2"], 3) != round(lab["cps_h_d2"], 3)
