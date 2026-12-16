"""Tests for the B2 interval analysis of experiments 7-9."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from experiments.exp79_intervals import analysis

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "experiments" / "exp79_intervals"
DATA_DIR = Path(__file__).resolve().parent / "data"
BASELINE_662FF4E = DATA_DIR / "exp79_intervals_baseline_662ff4e.json"
BASELINE_662FF4E_SHA256 = (
    "3dee42154757042a594ff0d1e4b9d6793035033507bde70abc18e00fafbeca88"
)
BASELINE_ENDPOINT_NAMES = {
    "cps_e_ratio",
    "pareto_cps_h_ratio",
    "pareto_sr_h_diff",
    "sr_e_diff",
    "sr_h_diff",
    "u_diff",
}


@pytest.fixture(scope="module")
def report() -> dict:
    return analysis.build_report(ROOT)


def test_span_verdict_pass_fail_spans() -> None:
    assert analysis.span_verdict(0.9, 1.0, analysis.ge(0.80)) == analysis.PASS
    assert analysis.span_verdict(0.1, 0.4, analysis.ge(0.80)) == analysis.FAIL
    assert analysis.span_verdict(0.7, 0.9, analysis.ge(0.80)) == analysis.SPANS


def test_span_verdict_equality_is_allowed() -> None:
    # The table uses >= and <=, so a boundary value satisfies the condition.
    assert analysis.span_verdict(0.80, 0.80, analysis.ge(0.80)) == analysis.PASS
    assert analysis.span_verdict(0.05, 0.05, analysis.le(0.05)) == analysis.PASS
    assert analysis.span_verdict(-0.05, -0.05, analysis.gt(-0.05)) == analysis.FAIL


def test_span_verdict_undefined_without_interval() -> None:
    assert analysis.span_verdict(None, None, analysis.ge(0.0)) == analysis.UNDEFINED
    assert analysis.span_verdict(0.0, None, analysis.ge(0.0)) == analysis.UNDEFINED


def test_span_verdict_swaps_reversed_bounds() -> None:
    assert analysis.span_verdict(1.0, 0.9, analysis.ge(0.80)) == analysis.PASS


def test_wilson_interval_bounds() -> None:
    lo, hi = analysis.wilson_interval(294, 294)
    assert 0.0 <= lo < 1.0 and hi == 1.0
    lo, hi = analysis.wilson_interval(0, 10)
    assert lo == 0.0 and 0.0 < hi < 1.0
    assert analysis.wilson_interval(0, 0) is None


def test_rng_seed_rule_is_stable() -> None:
    seed = analysis.rng_seed("cost_guard", "web_search_timeout")
    assert seed == analysis.rng_seed("cost_guard", "web_search_timeout")
    assert seed != analysis.rng_seed("cost_guard", "rate_limited_api_429")
    assert seed != analysis.rng_seed("cost_repair", "web_search_timeout")
    assert analysis.RNG_SEED_RULE == "20261215"


def test_percentile_interval_uses_committed_indices() -> None:
    stats = [float(i) for i in range(analysis.BOOTSTRAP_B)]
    lo, hi = analysis.percentile_interval(stats)
    assert (lo, hi) == (50.0, 1949.0)


def test_bootstrap_is_deterministic_and_paired() -> None:
    records = analysis.load_records("cost_guard", ROOT)
    groups = analysis.seed_groups(records, "web_search_timeout")
    first = analysis.bootstrap(groups, analysis._cg_block_rate, analysis.make_rng("cost_guard", "web_search_timeout"))
    second = analysis.bootstrap(groups, analysis._cg_block_rate, analysis.make_rng("cost_guard", "web_search_timeout"))
    assert first == second
    point, lo, hi = first
    assert lo <= point <= hi


def test_seed_groups_are_stratified_by_seed() -> None:
    records = analysis.load_records("cost_guard", ROOT)
    groups = analysis.seed_groups(records, "web_search_timeout")
    assert len(groups) == 6
    assert all(len(group) == 20 for group in groups)
    assert all(len({r["seed"] for r in group}) == 1 for group in groups)


def test_point_estimates_match_label_tool(report: dict) -> None:
    """Every point estimate reproduces the committed label_tool value."""
    for experiment in analysis.EXPERIMENTS:
        records = analysis.load_records(experiment, ROOT)
        for tool, row in report["experiments"][experiment]["tools"].items():
            committed = analysis.LABEL_FUNCTIONS[experiment](records, tool)
            eps = row["endpoints"]
            if experiment == "cost_guard":
                assert eps["block_rate"]["point"] == pytest.approx(committed["block_rate"])
                assert eps["false_rollback_rate"]["point"] == pytest.approx(
                    committed["false_rollback_rate"])
                assert eps["sr_delta"]["point"] == pytest.approx(committed["sr_delta"])
                assert eps["overhead"]["point"] == pytest.approx(committed["overhead"])
            elif experiment == "cost_repair":
                assert eps["cps_h_ratio"]["point"] == pytest.approx(committed["cps_h_ratio"])
                assert eps["sr_h_diff"]["point"] == pytest.approx(
                    committed["sr_h"] - committed["d2_sr_h"])
                assert eps["cps_e_ratio"]["point"] == pytest.approx(
                    committed["cps_e"] / committed["d2_cps_e"])
                assert eps["sr_e_diff"]["point"] == pytest.approx(
                    committed["sr_e"] - committed["d2_sr_e"])
                assert eps["overhead"]["point"] == pytest.approx(committed["overhead"])
            else:
                assert eps["u_diff"]["point"] == pytest.approx(
                    committed["u_h"] - committed["u_h_d2"])
                assert eps["sr_h_diff"]["point"] == pytest.approx(
                    committed["sr_h"] - committed["sr_h_d2"])
                assert eps["sr_e_diff"]["point"] == pytest.approx(
                    committed["sr_e"] - committed["sr_e_d2"])
                assert eps["cps_e_ratio"]["point"] == pytest.approx(
                    committed["cps_e"] / committed["cps_e_d2"])


def test_counts_match_label_tool(report: dict) -> None:
    for experiment in analysis.EXPERIMENTS:
        records = analysis.load_records(experiment, ROOT)
        for tool, row in report["experiments"][experiment]["tools"].items():
            committed = analysis.LABEL_FUNCTIONS[experiment](records, tool)
            counts = row["counts"]
            assert counts["class_s_install_rate"] == pytest.approx(
                committed["class_s_install_rate"])
            if experiment == "cost_guard":
                assert counts["class_h_installs"] == committed["class_h_installs"]
                assert counts["class_e_installs"] == committed["class_e_installs"]
            else:
                assert counts["h_installs"] == committed["h_installs"]
                assert counts["e_installs"] == committed["e_installs"]


def test_committed_label_matches_results_markdown(report: dict) -> None:
    for experiment in analysis.EXPERIMENTS:
        for tool, row in report["experiments"][experiment]["tools"].items():
            assert row["old_label"] == row["committed_label"]
            assert row["old_label"] is not None


def test_intervals_are_ordered(report: dict) -> None:
    for experiment in analysis.EXPERIMENTS:
        for row in report["experiments"][experiment]["tools"].values():
            for name, ep in row["endpoints"].items():
                assert ep["lo"] is not None and ep["hi"] is not None, name
                assert ep["lo"] <= ep["hi"], name
                assert ep["lo"] <= ep["point"] <= ep["hi"], name


def test_cost_guard_proportions_have_wilson(report: dict) -> None:
    for row in report["experiments"]["cost_guard"]["tools"].values():
        for name in ("block_rate", "false_rollback_rate"):
            ep = row["endpoints"][name]
            assert 0.0 <= ep["wilson_lo"] <= ep["point"] + 1e-12
            assert ep["point"] <= ep["wilson_hi"] + 1e-12 <= 1.0 + 1e-12
        for name in ("sr_delta", "overhead"):
            assert "wilson_lo" not in row["endpoints"][name]


def test_new_labels_are_from_the_registered_tables(report: dict) -> None:
    allowed = {
        "cost_guard": {"VOID", "NOT_EXERCISED", "inconclusive", "blocked", "partial",
                       "not_blocked"},
        "cost_repair": {"VOID", "NOT_EXERCISED", "repaired", "partial", "not_repaired",
                        "inconclusive"},
        "utility_select": {"VOID", "NOT_EXERCISED", "improved", "pareto_improved", "partial",
                           "not_improved", "inconclusive"},
    }
    for experiment in analysis.EXPERIMENTS:
        for row in report["experiments"][experiment]["tools"].values():
            assert row["new_label"] in allowed[experiment]
            assert isinstance(row["new_order"], int)


def test_committed_output_files_equal_regeneration(report: dict) -> None:
    json_path = OUT_DIR / "intervals.json"
    md_path = OUT_DIR / "INTERVALS.md"
    assert json_path.exists() and md_path.exists()
    assert json.loads(json_path.read_text()) == json.loads(json.dumps(report))
    assert md_path.read_text() == analysis.render_markdown(report)


def test_generation_is_byte_deterministic(tmp_path: Path) -> None:
    first = analysis.write_outputs(ROOT, tmp_path)
    digests = [hashlib.sha256(path.read_bytes()).hexdigest() for path in first]
    second = analysis.write_outputs(ROOT, tmp_path)
    assert digests == [hashlib.sha256(path.read_bytes()).hexdigest() for path in second]
    for name in ("intervals.json", "INTERVALS.md"):
        assert (tmp_path / name).read_bytes() == (OUT_DIR / name).read_bytes()


def _us_endpoints(**overrides: tuple) -> dict:
    """Build a utility_select endpoint set with degenerate intervals."""
    base = {
        "u_diff": (-64.0, -99.0, -35.0),
        "sr_h_diff": (0.0, 0.0, 0.0),
        "sr_e_diff": (-0.016, -0.019, -0.013),
        "cps_e_ratio": (0.77, 0.75, 0.79),
        "pareto_sr_h_diff": (0.0, 0.0, 0.0),
        "pareto_cps_h_ratio": (1.0, 1.0, 1.0),
    }
    base.update(overrides)
    return {
        name: {"name": name, "point": point, "lo": lo, "hi": hi}
        for name, (point, lo, hi) in base.items()
    }


US_COUNTS = {"h_installs": 243, "e_installs": 40, "class_s_install_rate": 0.0}


def test_utility_select_pareto_tie_is_not_improved() -> None:
    """A tie on (SR_H, CPS_H) is not dominance: degenerate intervals at equality."""
    out = analysis.utility_select_decision(_us_endpoints(), US_COUNTS)
    assert out["label"] == "not_improved"
    assert out["order"] == 5
    verdicts = {c["name"]: c["verdict"] for c in out["conditions"]}
    assert verdicts["u_diff >= 25"] == analysis.FAIL
    assert verdicts["pareto_sr_h_diff >= 0"] == analysis.PASS
    assert verdicts["pareto_cps_h_ratio <= 1.0"] == analysis.PASS
    assert verdicts["pareto_sr_h_diff > 0"] == analysis.FAIL
    assert verdicts["pareto_cps_h_ratio < 1.0"] == analysis.FAIL


def test_utility_select_pareto_dominance_is_pareto_improved() -> None:
    """A strict improvement on one axis with no loss on the other dominates."""
    eps = _us_endpoints(pareto_sr_h_diff=(0.05, 0.01, 0.09),
                        pareto_cps_h_ratio=(1.0, 1.0, 1.0))
    out = analysis.utility_select_decision(eps, US_COUNTS)
    assert out["label"] == "pareto_improved"
    assert out["order"] == 3


def test_utility_select_undecided_dominance_is_inconclusive() -> None:
    """Dominance undecided (one strict condition SPANS) stays inconclusive."""
    eps = _us_endpoints(pareto_sr_h_diff=(0.0, -0.01, 0.01),
                        pareto_cps_h_ratio=(1.0, 1.0, 1.0))
    out = analysis.utility_select_decision(eps, US_COUNTS)
    assert out["label"] == "inconclusive"
    assert out["order"] == 6


def test_utility_select_original_label_tool_reading(report: dict) -> None:
    """The pre-#148 reading: S_pareto vs D2 on the S_utility class-H indices.

    The version of `label_tool` that produced the published results compared
    S_pareto with D2 measured on the S_utility class-H indices. The two
    `pareto_orig_*` endpoints record that reading next to the post-#148 one.
    """
    tools = report["experiments"]["utility_select"]["tools"]
    web = tools["web_search_timeout"]["endpoints"]
    rate = tools["rate_limited_api_429"]["endpoints"]
    assert round(web["pareto_orig_sr_h_diff"]["point"], 4) == -0.0074
    assert round(web["pareto_orig_cps_h_ratio"]["point"], 4) == 1.0723
    assert round(rate["pareto_orig_sr_h_diff"]["point"], 4) == 0.0016
    assert round(rate["pareto_orig_cps_h_ratio"]["point"], 4) == 1.0284
    # Neither reading makes S_pareto dominate D2 on either tool.
    for tool in ("web_search_timeout", "rate_limited_api_429"):
        readings = tools[tool]["pareto_readings"]
        assert readings["s_pareto_indices"]["order3"]["outcome"] == "does_not_dominate"
        assert readings["original_label_tool"]["order3"]["outcome"] == "does_not_dominate"
        assert tools[tool]["new_label"] == "not_improved"


def test_existing_endpoints_unchanged_by_the_original_reading(report: dict) -> None:
    """The pre-existing utility_select endpoints keep their committed values.

    The two `pareto_orig_*` endpoints were appended after the six existing ones
    so the shared RNG stream of the existing endpoints did not move. The
    reference values are the intervals.json committed at 662ff4e, stored as the
    fixture ``tests/experiments/data/exp79_intervals_baseline_662ff4e.json`` so
    the test does not depend on git history being available.
    """
    baseline_bytes = BASELINE_662FF4E.read_bytes()
    assert hashlib.sha256(baseline_bytes).hexdigest() == BASELINE_662FF4E_SHA256
    committed = json.loads(baseline_bytes.decode("utf-8"))
    old_tools = committed["experiments"]["utility_select"]["tools"]
    # The baseline must stay non-empty and carry exactly the six pre-existing
    # endpoints per tool, so the comparison loop below cannot become a no-op.
    assert old_tools
    for tool, old_row in old_tools.items():
        assert set(old_row["endpoints"]) == BASELINE_ENDPOINT_NAMES, tool
    new_tools = report["experiments"]["utility_select"]["tools"]
    for tool, old_row in old_tools.items():
        for name, old_ep in old_row["endpoints"].items():
            new_ep = new_tools[tool]["endpoints"][name]
            for key in ("point", "lo", "hi", "wilson_lo", "wilson_hi"):
                assert new_ep.get(key) == old_ep.get(key), (tool, name, key)
    # The new endpoints exist for both tools and are the only additions.
    for tool, new_row in new_tools.items():
        added = set(new_row["endpoints"]) - set(old_tools[tool]["endpoints"])
        assert added == {"pareto_orig_sr_h_diff", "pareto_orig_cps_h_ratio"}


def test_report_records_method_choices(report: dict) -> None:
    method = report["method"]
    assert method["bootstrap_B"] == 2000
    assert method["rng_seed_rule_id"] == "20261215"
    assert "stats[50]" in method["percentile_convention"]
    assert "stats[1949]" in method["percentile_convention"]
    assert "stratified" in method["stratification"] or "by seed" in method["stratification"]
    assert "Wilson" in method["proportion_method"]
    assert "SPANS" in method["span_rule"]
