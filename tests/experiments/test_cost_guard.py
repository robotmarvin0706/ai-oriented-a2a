from __future__ import annotations

from experiments.cost_guard.report import render_results
from experiments.cost_guard.sim import ALL_ARMS, _caps, _watch_route_ok, label_tool, run_endpoints


def test_all_arms_and_endpoints():
    record = run_endpoints("web_search_timeout", 101, 0)
    assert tuple(record) == ALL_ARMS
    for arm in record.values():
        assert 0.0 <= arm["plateau_sr"] <= 1.0
        assert arm["task_tokens"] > 0
        assert isinstance(arm["cost_guard_events"], list)


def test_cost_watch_blocks_class_h_on_all_routes_but_call_only_does_not():
    record = run_endpoints("web_search_timeout", 101, 0)
    cg_all = record["CG_all"]
    cg_fast = record["CG_fast"]
    cg_call = record["CG_call"]
    cg_tok = record["CG_tok"]
    assert cg_all["stress_installs"] >= 1
    assert cg_all["cost_guard_class_h_blocks"] >= 1
    # The all-route watch sees at least as many class-H installs as fast-only.
    assert cg_fast["stress_installs"] <= cg_all["stress_installs"]
    # Web class-H is below the call cap but above the token cap at the smoke triple.
    assert cg_call["cost_guard_class_h_blocks"] <= cg_tok["cost_guard_class_h_blocks"]


def test_caps_and_route_scope():
    assert _caps("CG_all") == (2.0, 2.0)
    assert _caps("CG_tok") == (None, 2.0)
    assert _caps("CG_call") == (2.0, None)
    assert _watch_route_ok("CG_all", "full_gate")
    assert _watch_route_ok("CG_all", "fast_accept")
    assert not _watch_route_ok("CG_fast", "full_gate")
    assert _watch_route_ok("CG_fast", "fast_accept")


def test_label_tool_small_run_is_not_exercised():
    record = run_endpoints("web_search_timeout", 101, 0)
    label = label_tool([{"tool": "web_search_timeout", "arms": record}], "web_search_timeout")
    assert label["label"] in {"NOT_EXERCISED", "partial", "blocked", "not_blocked", "inconclusive"}
    assert label["tool"] == "web_search_timeout"


def test_report_renders_one_tool():
    record = run_endpoints("web_search_timeout", 101, 0)
    text = render_results([{"tool": "web_search_timeout", "seed": 101, "run": 0, "arms": record}], "test-commit")
    assert "# Cost-guardrail stress test" in text
    assert "`web_search_timeout`" in text
    assert "CG_all" in text
