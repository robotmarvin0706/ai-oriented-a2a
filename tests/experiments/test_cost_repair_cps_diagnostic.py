from __future__ import annotations

from experiments.cost_repair import cps_diagnostic as diag
from experiments.cost_repair.sim import SEEDS

EXPECTED = {
    "web_search_timeout": {
        "cps": {"A": 241.5, "D2": 331.6, "R_cap_watch": 630.5},
        "sr": {"A": 0.341, "D2": 0.877, "R_cap_watch": 0.619},
    },
    "rate_limited_api_429": {
        "cps": {"A": 393.1, "D2": 339.3, "R_cap_watch": 1574.7},
        "sr": {"A": 0.254, "D2": 0.997, "R_cap_watch": 0.254},
    },
}


def test_registered_groups():
    assert SEEDS == (707, 808, 909, 1010, 1111, 1212)
    assert diag.RUNS == tuple(range(20))
    assert diag.TOOLS == ("web_search_timeout", "rate_limited_api_429")
    assert diag.ARMS == ("A", "D2", "R_cap_watch")


def test_residence_tasks_are_class_h_indices():
    states = diag.group_states("web_search_timeout", 707, 0)
    tasks = diag.residence_tasks(states["R_cap_watch"])
    assert tasks, "R_cap_watch must spend at least one task in a class-H residence"
    assert all(1 <= t <= 100 for t in tasks)
    assert len(tasks) == len(set(tasks))


def test_pooled_cps_and_sr_match_expected():
    results = {r["tool"]: r for r in diag.diagnose()}
    assert tuple(results) == diag.TOOLS
    for tool, expected in EXPECTED.items():
        arms = results[tool]["arms"]
        assert results[tool]["groups"] == len(SEEDS) * len(diag.RUNS)
        for label in diag.ARMS:
            assert round(arms[label]["cps"], 1) == expected["cps"][label], (tool, label)
            assert round(arms[label]["sr"], 3) == expected["sr"][label], (tool, label)
            assert arms[label]["episodes"] > 0
            assert arms[label]["successes"] > 0


def test_rendered_table():
    text = diag.render_table(diag.diagnose())
    lines = text.splitlines()
    assert lines[0] == (
        "| Tool | A CPS | D2 CPS | R_cap_watch CPS | A SR | D2 SR | R_cap_watch SR |"
    )
    assert lines[2] == (
        "| web_search_timeout | 241.5 | 331.6 | 630.5 | 0.341 | 0.877 | 0.619 |"
    )
    assert lines[3] == (
        "| rate_limited_api_429 | 393.1 | 339.3 | 1574.7 | 0.254 | 0.997 | 0.254 |"
    )


def test_cli_prints_table(capsys):
    assert diag.main([]) == 0
    out = capsys.readouterr().out
    assert "| Tool | A CPS | D2 CPS | R_cap_watch CPS | A SR | D2 SR | R_cap_watch SR |" in out
    assert "| web_search_timeout | 241.5 | 331.6 | 630.5 | 0.341 | 0.877 | 0.619 |" in out
    assert "| rate_limited_api_429 | 393.1 | 339.3 | 1574.7 | 0.254 | 0.997 | 0.254 |" in out
