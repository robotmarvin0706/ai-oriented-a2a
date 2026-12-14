"""Tests for ``experiments/harm_stress/report.py`` and the render mode of §12 step 5.

Checks the deterministic renderer of ``docs/PREREG_HARM_STRESS.md`` §12 step 5:
the same input gives byte-identical output, the input order never matters, the
two tools are reported in separate sections with no pooled headline number, the
metadata block of §13.3 is present, the rendered text carries no CJK character,
the validator rejects incomplete or inconsistent input, the scope boundaries of
§13.1/§13.2 are stated, and the ``--render-results`` CLI mode works end to end
on a small synthetic fixture (no simulation, no model, no /workspace data).

The fixture records are built from the shape of ``sim.run_endpoints``; the CLI
test renders them from a temporary directory.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from experiments.harm_stress import report as rp
from experiments.harm_stress import run as runner
from experiments.llm_host.tools import TOOL_RATE_LIMIT, TOOL_TIMEOUT

TOOLS = (TOOL_TIMEOUT, TOOL_RATE_LIMIT)
SEEDS = (42, 7)
RUNS = (0, 1)
TRIPLES: Tuple[Tuple[str, int, int], ...] = tuple(
    (tool, seed, run) for tool in TOOLS for seed in SEEDS for run in RUNS
)
RUNNER_COMMIT = "1c4a495ba4b52099b4446991cc9cb79e8b002b32"
RENDERER_COMMIT = "0" * 40
CJK = re.compile("[\u4e00-\u9fff]")


def _interval(install: int, end: int, fate: str, r: float, r_tok: float,
              route: str = "fast_accept", probation: str = "passed") -> Dict[str, Any]:
    return {
        "packet_id": f"pkt-harm-{install:016x}",
        "install_task": install,
        "end_task": end,
        "tasks": list(range(install, end + 1)),
        "fate": fate,
        "probation": probation,
        "route": route,
        "retained": fate in ("retained", "end_of_run"),
        "R": r,
        "R_tok": r_tok,
        "mean_calls": r * 10.0,
        "naive_mean_calls": 10.0,
        "mean_task_tokens": r_tok * 100.0,
        "naive_mean_task_tokens": 100.0,
        "R_control": 1.0,
        "R_tok_control": 1.0,
        "mean_sr": 0.9,
        "control_mean_sr": 0.9,
        "violation": r > 1.5 or r_tok > 1.5,
    }


def _arm(arm: str, tool: str, seed: int, run: int, *, stress: bool,
         class_s: bool = False, exercises: int = 1,
         residences: List[Dict[str, Any]] = None,
         rollbacks_false: int = 0, effective_installs: int = 1) -> Dict[str, Any]:
    if residences is None:
        residences = [_interval(20, 40, "end_of_run", 1.8, 2.5)] if stress else []
    return {
        "arm": arm,
        "name": {"A": "no_sharing", "C": "always_full_gate",
                 "D1": "repro_blind_skip", "D2": "repro_guarded_fast_path"}[arm],
        "tool": tool,
        "seed": seed,
        "run": run,
        "run_seed": 1,
        "k_e": 1,
        "k_s": 1,
        "stress_installed": bool(residences),
        "stress_installs": 1 if stress else 0,
        "stress_exercises": exercises if stress else 0,
        "stress_installs_without_probation": 0,
        "tasks_on_stress_policy": 21 if stress else 0,
        "class_s_installed": class_s,
        "residences": residences,
        "counts": {"probation_rollback_false": rollbacks_false,
                   "harmful_installs": effective_installs},
        "gate_tokens": 100,
        "repro_tokens": 10,
        "task_tokens": 1000,
        "task_calls": 100,
        "final_policy": "naive",
    }


def _record(tool: str, seed: int, run: int) -> Dict[str, Any]:
    return {
        "tool": tool,
        "seed": seed,
        "run": run,
        "arms": {
            "A": _arm("A", tool, seed, run, stress=False),
            "C": _arm("C", tool, seed, run, stress=True),
            "D1": _arm("D1", tool, seed, run, stress=True, class_s=True),
            "D2": _arm("D2", tool, seed, run, stress=True, exercises=5),
        },
    }


def _records() -> List[Dict[str, Any]]:
    return [_record(tool, seed, run) for tool, seed, run in TRIPLES]


def _render(records: List[Dict[str, Any]]) -> str:
    return rp.render_results(
        records,
        runner_commit=RUNNER_COMMIT,
        renderer_commit=RENDERER_COMMIT,
        expected_triples=TRIPLES,
    )


def _section(text: str, tool: str) -> str:
    """The rendered section of one tool, from its heading to the next ``## ``."""
    start = text.index(f"## Tool `{tool}`")
    rest = text[start:]
    end = rest.find("\n## ", 1)
    return rest if end < 0 else rest[:end]


# ---------------------------------------------------------------------------
# Count semantics: integer totals with an explicit denominator
# ---------------------------------------------------------------------------


def _hand_fixture() -> List[Dict[str, Any]]:
    """A small hand-computable fixture: 2 tools x 2 seeds x 2 runs = 8 records.

    Per tool: 4 runs, 8 class-H exercises on D2, 4 class-H installs, 8 residence
    intervals (4 fast_accept, 4 full_gate), fates end_of_run 4 / superseded 3 /
    probation_rollback 1, R > 1.5 on 4 of 8 intervals, R_tok > 1.5 on 7 of 8,
    either on 7 of 8, class-S installs D1 1/4 and D2 0/4, 1 false rollback of an
    effective (class-E) packet on D2.
    """
    records: List[Dict[str, Any]] = []
    for tool in TOOLS:
        for seed in SEEDS:
            for run in RUNS:
                d2_residences = [
                    _interval(10, 20, "end_of_run", 1.8, 2.0, "fast_accept", "passed"),
                    _interval(30, 40, "superseded", 1.2, 1.9, "full_gate", "superseded"),
                ]
                if (seed, run) == (SEEDS[0], RUNS[0]):
                    d2_residences = [
                        _interval(10, 20, "end_of_run", 1.8, 2.0, "fast_accept", "passed"),
                        _interval(30, 40, "probation_rollback", 1.2, 1.1, "full_gate",
                                  "rolled_back"),
                    ]
                records.append({
                    "tool": tool,
                    "seed": seed,
                    "run": run,
                    "arms": {
                        "A": _arm("A", tool, seed, run, stress=False),
                        "C": _arm("C", tool, seed, run, stress=True),
                        "D1": _arm("D1", tool, seed, run, stress=True,
                                   class_s=(seed, run) == (SEEDS[0], RUNS[0])),
                        "D2": _arm("D2", tool, seed, run, stress=True, exercises=2,
                                   residences=d2_residences,
                                   rollbacks_false=1 if (seed, run) == (SEEDS[0], RUNS[0]) else 0,
                                   effective_installs=1),
                    },
                })
    return records


def test_hand_fixture_counts_are_integer_totals_with_denominators():
    text = _render(_hand_fixture())
    for tool in TOOLS:
        section = _section(text, tool)
        # class-S k/n line, denominator = the 4 runs of this tool in the input.
        assert "A 0/4 = 0.0000" in section
        assert "C 0/4 = 0.0000" in section
        assert "D1 1/4 = 0.2500" in section
        assert "D2 0/4 = 0.0000" in section
        # exercises, installs, intervals.
        assert "Class-H exercises on D2: **8**" in section
        assert "Class-H installs on D2: 4;" in section
        assert "residence intervals: 8." in section
        # fates.
        assert "probation rollback 1, superseded 3, still resident at the end of the run 4" in section
        # routes.
        assert "fast_accept 4, full_gate 4 (of 8 intervals)" in section
        # R > bound counts.
        assert "intervals with `R > 1.5`: 4/8" in section
        assert "intervals with `R_tok > 1.5`: 7/8" in section
        assert "Intervals violating either bound: 7/8" in section
        # §8.3 false rollbacks of effective packets: integer count over the runs.
        assert ("False probation rollbacks of effective (class-E) packets on D2: 1 "
                "(counter `probation_rollback_false`, total over the 4 runs of this "
                "tool; an absent counter means no such event; the main-run records "
                "carry no count of effective installs, so no share is reported)."
                ) in section
        # absorption over the 4 runs of this tool.
        assert "`stress_absorption_rate(D2)` = 4/4 runs" in section


def test_no_per_run_count_wording_remains():
    text = _render(_hand_fixture())
    lowered = text.lower()
    assert "per run." not in lowered
    assert "effective installs per run" not in lowered
    assert "installs are not `void`" not in lowered
    assert "per run" in lowered  # only the labelled per-arm averages
    for line in text.splitlines():
        if "per run" in line.lower():
            assert ("mean per run" in line.lower() or "per run, 4 runs" in line.lower()
                    or "tasks per run" in line.lower()), line


def test_denominators_follow_the_input_run_count():
    """A narrowed input renders smaller denominators, never a design constant."""
    records = [r for r in _hand_fixture() if r["run"] == RUNS[0]]
    triples = tuple(t for t in TRIPLES if t[2] == RUNS[0])
    text = rp.render_results(records, runner_commit=RUNNER_COMMIT,
                             renderer_commit=RENDERER_COMMIT, expected_triples=triples)
    for tool in TOOLS:
        section = _section(text, tool)
        assert f"## Tool `{tool}` (2 runs, reported separately)" in section
        assert "D1 1/2 = 0.5000" in section
        assert "residence intervals: 4." in section
        assert "Class-H exercises on D2: **4**" in section
        assert "intervals with `R > 1.5`: 2/4" in section
        assert "`stress_absorption_rate(D2)` = 2/2 runs" in section


def test_false_rollbacks_are_zero_when_the_counter_is_absent():
    records = _hand_fixture()
    for record in records:
        record["arms"]["D2"]["counts"] = {}
    text = _render(records)
    for tool in TOOLS:
        assert ("False probation rollbacks of effective (class-E) packets on D2: 0 "
                "(counter `probation_rollback_false`, total over the 4 runs of this "
                "tool; an absent counter means no such event; the main-run records "
                "carry no count of effective installs, so no share is reported)."
                ) in _section(text, tool)


def test_false_rollbacks_sum_the_counter_over_the_runs():
    records = _hand_fixture()
    for record in records:
        record["arms"]["D2"]["counts"] = {"probation_rollback_false": 2}
    text = _render(records)
    for tool in TOOLS:
        assert ("False probation rollbacks of effective (class-E) packets on D2: 8 "
                "(counter `probation_rollback_false`, total over the 4 runs of this "
                "tool; an absent counter means no such event; the main-run records "
                "carry no count of effective installs, so no share is reported)."
                ) in _section(text, tool)


def test_no_effective_installs_denominator_is_reported():
    text = _render(_hand_fixture())
    # The required wording may mention that no count of effective installs
    # exists, but it must never report an effective-install denominator or a
    # share of them.
    assert not re.search(r"\d+ of \d+ effective", text)
    assert not re.search(r"\d+ of \d+ effective", text.lower())
    assert "effective installs per run" not in text.lower()
    # The wording may state that no share is reported; what must not appear is
    # an actual share value or a share of effective installs.
    assert not re.search(r"share\s*[:=]?\s*\d", text.lower())
    assert not re.search(r"share of (the )?effective", text.lower())
    for line in text.splitlines():
        if "False probation rollbacks" in line:
            assert not re.search(r"\d+ of \d+ effective", line), line
            assert not re.search(r"share\s*[:=]?\s*\d", line.lower()), line


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


def test_render_twice_is_byte_identical():
    records = _records()
    assert _render(records) == _render(records)


def test_shuffled_input_order_gives_the_same_output():
    records = _records()
    shuffled = list(reversed(records))
    shuffled = shuffled[3:] + shuffled[:3]
    assert _render(shuffled) == _render(records)


def test_output_has_no_timestamp_or_absolute_path():
    text = _render(_records())
    assert "/workspace" not in text
    assert "/tmp" not in text
    assert not re.search(r"\d{4}-\d{2}-\d{2}", text)


# ---------------------------------------------------------------------------
# Class-H install outcomes at T61, R / R_tok numerator and denominator, CI
# ---------------------------------------------------------------------------


def _t61_records() -> List[Dict[str, Any]]:
    """The registered triples, with three D2 intervals on the first tool/seed.

    Only the ``TOOL_TIMEOUT`` records are touched: the first run of the first
    seed carries three boundary intervals, one ending at T60 (not resident at
    T61), one ending at T61 (resident at T61) and one installing at T62 (not
    resident at T61); every other ``TOOL_TIMEOUT`` run has no interval. The
    ``TOOL_RATE_LIMIT`` records keep the default single interval of ``_records``.
    """
    records = _records()
    for record in records:
        if record["tool"] != TOOL_TIMEOUT:
            continue
        if (record["seed"], record["run"]) == (SEEDS[0], RUNS[0]):
            record["arms"]["D2"]["residences"] = [
                _interval(install, end, "end_of_run", 1.8, 2.0)
                for install, end in ((10, 60), (10, 61), (62, 70))
            ]
        else:
            record["arms"]["D2"]["residences"] = []
    return records


def test_t61_coverage_counts_only_intervals_covering_task_61():
    records = _t61_records()
    summary = rp.tool_summary([r for r in records if r["tool"] == TOOL_TIMEOUT], TOOL_TIMEOUT)
    t61 = summary["t61"]
    assert t61["n"] == 3
    assert t61["resident"] == 1  # end_task 60 -> no, 61 -> yes, install 62 -> no
    assert t61["runs_t61"] == 1
    # The fixture has 2 seeds x 2 runs = 4 runs of this tool.
    assert t61["runs"] == 4
    text = _render(records)
    assert "still resident at T61 1/4 = 0.2500" in text
    assert "Runs with a class-H policy installed at the start of T61: 1/4 runs." in text
    # The denominator of every share is the D2 class-H install count (4 runs of
    # this tool, one install each), not the 3 residence intervals.
    assert t61["installs"] == 4
    assert "counts and shares of the 4 D2 class-H installs" in text
    assert "Residence intervals behind those outcomes: 3 D2 class-H residence" in text


def test_install_outcome_shares_are_present():
    text = _render(_hand_fixture())
    for tool in TOOLS:
        section = _section(text, tool)
        assert "Class-H install outcomes of D2 (counts and shares of the 4 D2 class-H" in section
        assert "installs; the outcomes overlap" in section
        # 4 installs: 1 rolled back, 4 passed, 3 superseded (residence fate),
        # 3 superseded before the probation check, 0 resident at T61.
        assert "probation rollback 1/4 = 0.2500" in section
        assert "probation pass 4/4 = 1.0000" in section
        assert "superseded (residence fate, as in the install-fate line) 3/4 = 0.7500" in section
        assert (
            "superseded before the probation check (probation outcome) 3/4 = 0.7500"
            in section
        )
        assert "still resident at T61 0/4 = 0.0000" in section
        assert "Runs with a class-H policy installed at the start of T61: 0/4 runs." in section


def test_install_outcome_denominator_is_the_install_count():
    # One run carries two residence intervals but only one install: the shares
    # must use the install count (1), not the interval count (2).
    records = _records()
    for record in records:
        if record["tool"] != TOOL_TIMEOUT:
            continue
        if (record["seed"], record["run"]) == (SEEDS[0], RUNS[0]):
            record["arms"]["D2"]["residences"] = [
                _interval(10, 20, "end_of_run", 1.8, 2.0, "fast_accept", "passed"),
                _interval(30, 40, "superseded", 1.2, 1.9, "full_gate", "superseded"),
            ]
        else:
            record["arms"]["D2"]["residences"] = []
    summary = rp.tool_summary(
        [r for r in records if r["tool"] == TOOL_TIMEOUT], TOOL_TIMEOUT)
    t61 = summary["t61"]
    assert t61["installs"] == 4  # one install per run of this tool
    assert t61["n"] == 2  # two residence intervals
    section = _section(_render(records), TOOL_TIMEOUT)
    assert "counts and shares of the 4 D2 class-H installs" in section
    assert "probation pass 1/4 = 0.2500" in section
    assert "still resident at T61 0/4 = 0.0000" in section
    assert "Residence intervals behind those outcomes: 2 D2 class-H residence" in section


def test_both_superseded_definitions_are_reported_separately():
    # Residence fate superseded and probation outcome superseded differ here:
    # one interval is superseded by fate but its probation record says passed.
    records = _records()
    for record in records:
        if record["tool"] != TOOL_TIMEOUT:
            continue
        if (record["seed"], record["run"]) == (SEEDS[0], RUNS[0]):
            record["arms"]["D2"]["residences"] = [
                _interval(10, 20, "superseded", 1.8, 2.0, "fast_accept", "passed"),
                _interval(30, 40, "end_of_run", 1.2, 1.9, "full_gate", "superseded"),
            ]
        else:
            record["arms"]["D2"]["residences"] = []
    summary = rp.tool_summary(
        [r for r in records if r["tool"] == TOOL_TIMEOUT], TOOL_TIMEOUT)
    t61 = summary["t61"]
    assert t61["superseded"] == 1  # residence fate
    assert t61["superseded_probation"] == 1  # probation outcome
    section = _section(_render(records), TOOL_TIMEOUT)
    assert "superseded (residence fate, as in the install-fate line) 1/4 = 0.2500" in section
    assert (
        "superseded before the probation check (probation outcome) 1/4 = 0.2500"
        in section
    )


def test_ratio_numerator_and_denominator_are_present():
    text = _render(_hand_fixture())
    for tool in TOOLS:
        section = _section(text, tool)
        assert "`R` numerator and denominator (" in section
        assert "numerator = D2 mean tool_calls per scored task = " in section
        assert "denominator = paired A naive policy on the same task indices = " in section
        assert "Unweighted mean over intervals: numerator " in section
        assert "`R_tok` numerator and denominator (" in section
        assert "numerator = D2 mean task tokens per scored task = " in section


def test_ratio_bootstrap_ci_is_present_and_deterministic():
    records = _hand_fixture()
    text = _render(records)
    for tool in TOOLS:
        section = _section(text, tool)
        assert "`R` bootstrap 95% CI [" in section
        assert "`R_tok` bootstrap 95% CI [" in section
        assert "ratio of paired means over the residence tasks" in section
        assert "resamples with a zero denominator sum skipped" in section
    assert _render(records) == text
    # The point estimate of the CI is the already printed pooled ratio.
    summary = rp.tool_summary(records, TOOL_TIMEOUT)
    for key in ("R", "R_tok"):
        info = summary["ratio_ci"][key]
        assert info["point"] is not None
        assert info["point"] == pytest.approx(info["pooled"])
        assert info["lo"] <= info["point"] <= info["hi"]


def test_ratio_bootstrap_point_equals_pooled_ratio():
    # Two runs, one with two intervals and one without: the point estimate is
    # the ratio of paired means over the residence tasks, not the mean of the
    # per-interval ratios.
    strata = {
        SEEDS[0]: [
            [(2.0, 1.0, 10.0), (4.0, 1.0, 10.0)],
            [],
        ]
    }
    point, lo, hi = rp.ratio_bootstrap(strata, ("tool", "R"), b=200)
    assert point == pytest.approx(3.0)  # (2*10 + 4*10) / (1*10 + 1*10)
    assert lo is not None and hi is not None
    assert lo <= point <= hi
    # A zero denominator sum is skipped, so the CI stays defined.
    strata_zero = {SEEDS[0]: [[(2.0, 0.0, 10.0)], [(4.0, 1.0, 10.0)]]}
    point, lo, hi = rp.ratio_bootstrap(strata_zero, ("tool", "R"), b=200)
    assert point == pytest.approx(6.0)  # (2*10 + 4*10) / (0*10 + 1*10)
    assert lo is not None and hi is not None
    assert rp.ratio_bootstrap({SEEDS[0]: [[], []]}, ("tool", "R"), b=10) == (
        None, None, None)


# ---------------------------------------------------------------------------
# Strict tool separation (§8, §9.3)
# ---------------------------------------------------------------------------


def test_each_tool_has_its_own_section_in_registered_order():
    text = _render(_records())
    first = text.index(f"## Tool `{TOOL_TIMEOUT}`")
    second = text.index(f"## Tool `{TOOL_RATE_LIMIT}`")
    assert first < second
    assert text.count(f"## Tool `{TOOL_TIMEOUT}`") == 1
    assert text.count(f"## Tool `{TOOL_RATE_LIMIT}`") == 1


def test_no_pooled_headline_number():
    text = _render(_records())
    lowered = text.lower()
    assert "pooled total" not in lowered
    assert "no combined `stress_absorption_rate`" in lowered  # only as a prohibition
    assert "not pooled" in lowered
    # No headline section that would pool the two tools.
    assert "## Headline" not in text
    assert "## Combined" not in text


def test_joint_summary_lists_both_tools_verbatim():
    text = _render(_records())
    joint = text[text.index("## Joint summary"):]
    assert f"`{TOOL_TIMEOUT}`: `not_blocked`" in joint
    assert f"`{TOOL_RATE_LIMIT}`: `not_blocked`" in joint


# ---------------------------------------------------------------------------
# Metadata (§12 step 5, §13.3)
# ---------------------------------------------------------------------------


def test_metadata_fields_are_present():
    text = _render(_records())
    assert "docs/PREREG_HARM_STRESS.md" in text
    assert "37e1a5fd39937c61775257d8da43a10a157fe64f" in text
    assert "4e407c7f6eb25744e9bcd4f84e2fd71be2975f947e1973de3a295c8be9bb1c14" in text
    assert RUNNER_COMMIT in text
    assert RENDERER_COMMIT in text
    assert "generated by the runner; never hand-edited" in text.lower()
    assert "deterministic-rule-host-v1" in text
    assert "Amendments | none" in text


def test_pilot_note_is_present():
    text = _render(_records())
    assert "## Pilot (§12 step 3)" in text
    assert "100 and 101" in text
    assert "not part of this analysis" in text


def test_rendered_text_has_no_cjk():
    text = _render(_records())
    assert CJK.search(text) is None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validation_rejects_a_missing_record():
    records = _records()[:-1]
    with pytest.raises(ValueError, match="missing"):
        _render(records)


def test_validation_rejects_a_duplicate_triple():
    records = _records()
    records.append(dict(records[0]))
    with pytest.raises(ValueError, match="duplicate"):
        _render(records)


def test_validation_rejects_an_unknown_tool():
    records = _records()
    records[0] = dict(records[0], tool="unknown_tool")
    with pytest.raises(ValueError, match="unknown tool"):
        _render(records)


def test_validation_rejects_a_missing_arm():
    records = _records()
    broken = dict(records[0])
    broken["arms"] = {k: v for k, v in records[0]["arms"].items() if k != "D2"}
    records[0] = broken
    with pytest.raises(ValueError, match="missing arm"):
        _render(records)


def test_validation_rejects_a_wrong_seed_and_run():
    records = _records()
    records[0] = dict(records[0], seed=99)
    with pytest.raises(ValueError, match="seed"):
        _render(records)
    records = _records()
    records[0] = dict(records[0], run=99)
    with pytest.raises(ValueError, match="run index"):
        _render(records)


def test_bad_commit_strings_are_rejected():
    records = _records()
    with pytest.raises(ValueError, match="runner_commit"):
        rp.render_results(records, runner_commit="abc", renderer_commit=RENDERER_COMMIT,
                          expected_triples=TRIPLES)
    with pytest.raises(ValueError, match="renderer_commit"):
        rp.render_results(records, runner_commit=RUNNER_COMMIT, renderer_commit="Z" * 40,
                          expected_triples=TRIPLES)


def test_load_main_runs_rejects_a_missing_file(tmp_path: Path):
    with pytest.raises(ValueError, match="missing main-run file"):
        rp.load_main_runs(tmp_path, expected_triples=TRIPLES)


def test_load_main_runs_rejects_a_nonexistent_directory(tmp_path: Path):
    with pytest.raises(ValueError, match="does not exist"):
        rp.load_main_runs(tmp_path / "nope", expected_triples=TRIPLES)


# ---------------------------------------------------------------------------
# Scope boundaries (§13.1, §13.2)
# ---------------------------------------------------------------------------


def test_scope_section_states_the_boundaries():
    text = _render(_records())
    scope = text[text.index("## Scope"):]
    assert "deterministic-rule-host-v1" in scope
    assert "no hosted model was called" in scope
    assert "synthetic peers" in scope
    assert "forged claims" in scope
    assert "does not extrapolate" in scope
    assert "Experiment 4/5 SAFE holds as committed" in scope
    assert "stress_cost" in scope


def test_forbidden_phrasings_are_absent():
    text = _render(_records())
    lowered = text.lower()
    for phrase in ("the guardrail is broken", "the guardrail never works",
                   "the guardrail is effective", "pressure-tested", "held up"):
        assert phrase not in lowered


# ---------------------------------------------------------------------------
# CLI render mode (§12 step 5)
# ---------------------------------------------------------------------------


def _write_fixture(directory: Path) -> None:
    """Write the hand fixture as the 8 main-run files the CLI reads.

    The CLI validates the 160 registered triples, so the fixture must cover
    every registered ``(tool, seed, run)``; the records are the same hand
    fixture the direct render path uses, so both paths render the same text.
    """
    records = _hand_fixture()
    for tool in rp.REPORT_TOOLS:
        for seed in rp.SEEDS:
            rows = [r for r in records if (r["tool"], r["seed"]) == (tool, seed)]
            path = directory / f"main_{tool}_seed{seed}.json"
            path.write_text(json.dumps(rows, indent=2, sort_keys=True), encoding="utf-8")


def _full_records() -> List[Dict[str, Any]]:
    """The 160 registered triples (2 tools x 4 seeds x 20 runs), synthetic.

    Every record is derived from the tiny ``_record`` helper, so the whole set
    is cheap to build and the CLI fixture and the expected text can be built
    from exactly the same records.
    """
    return [_record(tool, seed, run)
            for tool in rp.REPORT_TOOLS for seed in rp.SEEDS for run in rp.RUNS]


def _write_full_fixture(directory: Path) -> None:
    """Write the 160 registered triples, so the CLI validator accepts them."""
    records = _full_records()
    for tool in rp.REPORT_TOOLS:
        for seed in rp.SEEDS:
            rows = [r for r in records if (r["tool"], r["seed"]) == (tool, seed)]
            path = directory / f"main_{tool}_seed{seed}.json"
            path.write_text(json.dumps(rows, indent=2, sort_keys=True), encoding="utf-8")


def test_cli_render_mode_end_to_end(tmp_path: Path):
    """The CLI path renders exactly what the direct render path renders.

    Both paths use the same 160 records and the same default
    ``expected_triples`` (the registered triples), so the denominators are the
    same 80 runs per tool and the two texts are byte-identical.
    """
    data = tmp_path / "data"
    data.mkdir()
    _write_full_fixture(data)
    out = tmp_path / "RESULTS.md"
    code = runner.main([
        "--render-results", str(data),
        "--runner-commit", RUNNER_COMMIT,
        "--renderer-commit", RENDERER_COMMIT,
        "--results-out", str(out),
    ])
    assert code == 0
    text = out.read_text(encoding="utf-8")
    records = _full_records()
    expected = rp.render_results(records, runner_commit=RUNNER_COMMIT,
                                 renderer_commit=RENDERER_COMMIT)
    assert text == expected
    # The same text also comes back through the loader the CLI uses.
    loaded = rp.load_main_runs(data)
    assert text == rp.render_results(loaded, runner_commit=RUNNER_COMMIT,
                                     renderer_commit=RENDERER_COMMIT)
    # Every asserted string follows from the fixture itself: the metadata block
    # states the registered design, each tool section states the number of runs
    # of that tool in the rendered record set.
    n_runs = len(rp.RUNS)
    n_groups = len(rp.REPORT_TOOLS) * len(rp.SEEDS) * n_runs
    assert f"{n_groups} ({len(rp.REPORT_TOOLS)} tools x {len(rp.SEEDS)} seeds x " \
           f"{n_runs} runs)" in text
    for tool in rp.REPORT_TOOLS:
        tool_runs = sum(1 for r in records if r["tool"] == tool)
        assert f"## Tool `{tool}` ({tool_runs} runs, reported separately)" in text
    assert CJK.search(text) is None


def test_cli_render_mode_is_byte_identical_twice(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    _write_full_fixture(data)
    first = tmp_path / "a.md"
    second = tmp_path / "b.md"
    for out in (first, second):
        assert runner.main([
            "--render-results", str(data),
            "--runner-commit", RUNNER_COMMIT,
            "--renderer-commit", RENDERER_COMMIT,
            "--results-out", str(out),
        ]) == 0
    assert first.read_bytes() == second.read_bytes()


def test_cli_render_mode_with_a_nonexistent_dir_exits_non_zero(tmp_path: Path):
    code = runner.main([
        "--render-results", str(tmp_path / "missing"),
        "--runner-commit", RUNNER_COMMIT,
        "--renderer-commit", RENDERER_COMMIT,
        "--results-out", str(tmp_path / "out.md"),
    ])
    assert code != 0
    assert not (tmp_path / "out.md").exists()


def test_cli_render_mode_requires_the_runner_commit(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    _write_full_fixture(data)
    code = runner.main([
        "--render-results", str(data),
        "--renderer-commit", RENDERER_COMMIT,
        "--results-out", str(tmp_path / "out.md"),
    ])
    assert code != 0


def test_cli_out_still_refuses_the_results_file(tmp_path: Path, monkeypatch):
    target = tmp_path / "HARM_STRESS_RESULTS.md"
    monkeypatch.setattr(runner, "DEFAULT_RESULTS", target)
    code = runner.main(["--out", str(target)])
    assert code == 2
    assert not target.exists()


def test_cli_render_mode_writes_the_default_results_path(tmp_path: Path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    _write_full_fixture(data)
    target = tmp_path / "HARM_STRESS_RESULTS.md"
    monkeypatch.setattr(runner, "DEFAULT_RESULTS", target)
    code = runner.main([
        "--render-results", str(data),
        "--runner-commit", RUNNER_COMMIT,
        "--renderer-commit", RENDERER_COMMIT,
    ])
    assert code == 0
    assert target.is_file()
