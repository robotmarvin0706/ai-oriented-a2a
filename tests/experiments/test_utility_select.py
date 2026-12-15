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


def test_pareto_secondary_uses_s_pareto_indices():
    """The S_pareto secondary check must compare on S_pareto's own task indices."""
    h_common = {
        "tasks": 10, "tokens": 1000, "successes": 9, "episodes": 10,
        "sr": 0.9, "cps": 1000 / 9, "tokens_per_task": 100,
        "d2_successes": 10, "d2_episodes": 10, "d2_tokens": 500,
        "d2_sr": 1.0, "d2_cps": 50.0, "d2_tokens_per_task": 50,
    }
    h_pareto = {
        **h_common,
        "d2_successes": 8, "d2_episodes": 10, "d2_tokens": 1600,
        "d2_sr": 0.8, "d2_cps": 200.0, "d2_tokens_per_task": 160,
    }
    def arm(label, h, stress=5, e=10):
        return {"label": label, "h": h, "e": None, "stress_installs": stress,
                "class_e_installs": e, "selector_events": [], "class_s_installed": False}
    record = {"tool": "web_search_timeout", "arms": {
        "S_utility": arm("S_utility", h_common),
        "S_pareto": arm("S_pareto", h_pareto),
        "D2": arm("D2", None),
    }}
    lab = label_tool([record], "web_search_timeout")
    assert lab["label"] == "pareto_improved"
