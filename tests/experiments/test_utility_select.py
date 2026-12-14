from __future__ import annotations

from experiments.utility_select.report import render_results
from experiments.utility_select.sim import ARMS, label_tool, run_endpoints


def test_all_arms_and_endpoints():
    record = run_endpoints("web_search_timeout", 1313, 0)
    assert tuple(record) == ARMS
    assert record["S_utility"]["selector_events"] is not None
    assert record["A"]["stress_installs"] == 0


def test_label_and_report_render():
    record = run_endpoints("web_search_timeout", 1313, 0)
    lab = label_tool([{"tool": "web_search_timeout", "arms": record}], "web_search_timeout")
    assert lab["tool"] == "web_search_timeout"
    text = render_results([{"tool": "web_search_timeout", "seed": 1313, "run": 0, "arms": record}], "test", "runner")
    assert "# Net-utility selection" in text
    assert "S_utility" in text
