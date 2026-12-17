"""Runner guard and pilot-record tests for experiment 10."""

from __future__ import annotations

from datetime import datetime

import pytest

from experiments.combination_ablation import run as cr
from experiments.combination_ablation import sim


def test_main_guard_waits_one_day_or_accepts_a_non_author_reviewer():
    early = datetime(2026, 12, 17, 10, 0, tzinfo=cr.TIMEZONE)
    with pytest.raises(RuntimeError):
        cr.guard_main_run(early)
    with pytest.raises(RuntimeError):
        cr.guard_main_run(early, "")
    with pytest.raises(RuntimeError):
        cr.guard_main_run(early, cr.AUTHOR_LOGIN)
    assert "independent review" in cr.guard_main_run(early, "someone-else")
    allowed = datetime(2026, 12, 18, 9, 45, 21, tzinfo=cr.TIMEZONE)
    assert cr.guard_main_run(allowed) == "one-day wait satisfied"


def test_pilot_checks_pass_and_record_has_no_h5_label_or_endpoint_values():
    raw = [sim.simulate_run(cr.PILOT_SEED, run) for run in cr.PILOT_RUNS]
    checks = cr.pilot_checks(raw)
    assert checks["all_passed"]
    assert checks["generator_validation"]["base_packets"] == 80
    assert checks["generator_validation"]["v2_packets"] == 80
    assert checks["decision_table"]["label"] is None
    assert cr.pipeline_complete(raw)
    assert cr.token_identity_holds(raw)

    started = datetime(2026, 12, 17, 10, 0, tzinfo=cr.TIMEZONE)
    finished = started.replace(minute=1)
    md, recorded = cr.pilot_record(raw, started, finished, "deadbeef")
    assert recorded["all_passed"]
    assert "PASS" in md
    assert "`42`" in md and "`100, 101`" in md
    assert "Pilot numbers are not analysed" in md
    assert "no H5 label" in md
    assert "supported" not in md.split("## Bugs found")[0].lower().replace(
        "not an h5 label", "")
    assert "## H5" not in md
    assert "plateau_SR" not in md
    assert "`deadbeef`" in md


def test_parser_requires_explicit_main_run_flag():
    args = cr.build_parser().parse_args(["--phase", "main"])
    assert args.phase == "main" and not args.main_run
    # The main path guards this before doing any simulation.
    assert cr.main(["--phase", "main"]) == 2
