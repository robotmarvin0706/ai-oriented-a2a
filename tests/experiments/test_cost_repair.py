from __future__ import annotations

from experiments.cost_repair.report import render_results
from experiments.cost_repair.sim import ARMS, label_tool, repair_policy, run_endpoints
from experiments.timeout_recovery.host import Policy


def test_repair_policy_caps_attempts():
    p = Policy(max_attempts=8, drop_stale_partials=False)
    record = repair_policy(p)
    assert record["changed"] is True
    assert p.max_attempts == 3
    assert p.drop_stale_partials is True


def test_repair_policy_noop_below_cap():
    p = Policy(max_attempts=3, drop_stale_partials=True)
    record = repair_policy(p)
    assert record["changed"] is False


def test_all_arms_and_repair_endpoints():
    record = run_endpoints("web_search_timeout", 707, 0)
    assert tuple(record) == ARMS
    assert record["R_cap"]["repair_kept"] >= 0
    assert record["R_cap_watch"]["repair_kept"] >= 0
    assert record["RB"]["repair_kept"] == 0


def test_label_and_report_render():
    record = run_endpoints("web_search_timeout", 707, 0)
    lab = label_tool([{"tool": "web_search_timeout", "arms": record}], "web_search_timeout")
    assert lab["tool"] == "web_search_timeout"
    text = render_results([{"tool": "web_search_timeout", "seed": 707, "run": 0, "arms": record}], "test", "runner")
    assert "# Cost-capped policy repair" in text
    assert "R_cap_watch" in text
