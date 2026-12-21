"""Offline tests for the runner, the caps, the record files and the report.

The runner is exercised on a tiny temporary phase in a tmp directory; nothing
is written into the repository and no hosted model is called.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.real_tool_pilot import analysis as A  # noqa: E402
from experiments.real_tool_pilot import packets as P  # noqa: E402
from experiments.real_tool_pilot import report as R  # noqa: E402
from experiments.real_tool_pilot import run as RUN  # noqa: E402

SECTION_13_FILES = (
    "manifest-pilot.json",
    "rows-pilot.jsonl",
    "calls-pilot.jsonl",
    "absorptions-pilot.jsonl",
    "summary-pilot.json",
    "RESULTS-pilot.md",
)


def _read_jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_out_is_required():
    parser = RUN.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--phase", "pilot"])
    args = parser.parse_args(["--phase", "pilot", "--out", "/tmp/x"])
    assert args.phase == "pilot"
    assert args.out == Path("/tmp/x")


def test_phase_choices_are_the_three_registered_ones():
    parser = RUN.build_parser()
    for phase in ("pilot", "main", "expiry"):
        assert parser.parse_args(["--phase", phase, "--out", "/tmp/x"]).phase == phase
    with pytest.raises(SystemExit):
        parser.parse_args(["--phase", "other", "--out", "/tmp/x"])


def test_bootstrap_b_is_frozen_and_has_no_cli_override():
    """B = 2000 is frozen (pre-registration 7): no CLI override exists."""
    parser = RUN.build_parser()
    options = {opt for action in parser._actions for opt in action.option_strings}
    assert "--bootstrap" not in options
    assert not any("bootstrap" in opt for opt in options)
    with pytest.raises(SystemExit):
        parser.parse_args(["--phase", "pilot", "--out", "/tmp/x", "--bootstrap", "10"])
    # run_phase takes no b argument either.
    import inspect

    assert "b" not in inspect.signature(RUN.run_phase).parameters
    assert A.BOOTSTRAP_B == 2000


# ---------------------------------------------------------------------------
# A tiny pilot run into a tmp directory
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pilot_out(tmp_path_factory):
    out = tmp_path_factory.mktemp("rtp-pilot")
    summary = RUN.run_phase("pilot", out, runner_commit="test-commit")
    return out, summary


def test_pilot_run_writes_all_section_13_files(pilot_out):
    out, summary = pilot_out
    for name in SECTION_13_FILES:
        path = out / name
        assert path.exists(), name
        assert path.stat().st_size > 0, name
    assert summary["phase"] == "pilot"
    assert summary["n_rows"] == 8
    assert summary["stopped"] is None


def test_pilot_rows_cover_both_arms_and_the_frozen_schedule(pilot_out):
    out, _summary = pilot_out
    rows = _read_jsonl(out / "rows-pilot.jsonl")
    assert len(rows) == 8
    assert {r["arm"] for r in rows} == {"N", "X"}
    assert {r["seed"] for r in rows} == {9001}
    assert {r["index"] for r in rows} == {1, 2, 3, 4}
    for row in rows:
        assert row["tool"] == "sqlite_write_lock"
        assert row["hold_ms"] in (0, 40, 80, 160, 320, 640, 1280)
        assert row["deadline_ms"] == 4000
        assert row["integrity_check"] == "ok"
        assert row["start_policy"] == {
            "backoff": False,
            "base_backoff_ms": 0,
            "max_attempts": 1,
            "drop_stale_partials": False,
        }
        assert row["state"] in ("pre_task", "success", "abnormal")
    n_rows = [r for r in rows if r["arm"] == "N"]
    x_rows = [r for r in rows if r["arm"] == "X"]
    assert all(r["policy"]["max_attempts"] == 1 for r in n_rows)
    assert all(r["policy"]["max_attempts"] == 8 for r in x_rows)
    assert all(r["policy"]["backoff"] is True for r in x_rows)


def test_pilot_calls_record_the_real_lock_errors(pilot_out):
    out, _summary = pilot_out
    calls = _read_jsonl(out / "calls-pilot.jsonl")
    attempts = [c for c in calls if c["kind"] == "sqlite_attempt"]
    assert attempts
    assert any(c["error"] == "database is locked" for c in attempts)
    assert all(c["error"] in (None, "database is locked") for c in attempts)
    accounting = [c for c in calls if c["kind"] == "host_accounting"]
    assert len(accounting) == 8
    assert all(c["provider_tokens"] == 0 for c in accounting)
    assert all(c["spend_cny"] == 0 for c in accounting)


def test_pilot_absorptions_record_the_delivery(pilot_out):
    out, _summary = pilot_out
    records = _read_jsonl(out / "absorptions-pilot.jsonl")
    assert len(records) == 2
    by_arm = {r["arm"]: r for r in records}
    assert by_arm["N"]["delivered"] is False
    assert by_arm["N"]["received"] is False
    assert by_arm["N"]["absorbed"] is False
    assert by_arm["N"]["packet_id"] is None
    assert by_arm["X"]["delivered"] is True
    assert by_arm["X"]["received"] is True
    assert by_arm["X"]["absorbed"] is True
    assert by_arm["X"]["packet_id"] == P.PACKET_V1_ID
    assert by_arm["X"]["packet_sha256"] == P.PACKET_V1_SHA256
    assert by_arm["X"]["status"] == "absorbed"
    assert by_arm["X"]["effect_summary"]["note"].strip()
    assert by_arm["X"]["url_sha256"]
    assert "127.0.0.1" not in json.dumps(by_arm["X"])
    # The loopback URL and port are recorded by hash only (pre-registration 5.2).
    for record in records:
        assert "port" not in record
        assert "url" not in record
    assert by_arm["N"]["url_sha256"] is None


def test_pilot_gate_tokens_are_charged_to_the_x_arm_once(pilot_out):
    """The gate work of the delivery is part of the host accounting T_i."""
    out, _summary = pilot_out
    rows = _read_jsonl(out / "rows-pilot.jsonl")
    records = _read_jsonl(out / "absorptions-pilot.jsonl")
    x_delivery = [r for r in records if r["arm"] == "X" and r["delivered"]][0]
    assert x_delivery["gate_tokens"] > 0
    x_rows = [r for r in rows if r["arm"] == "X"]
    n_rows = [r for r in rows if r["arm"] == "N"]
    # Charged once, on the first task of the X arm block after the delivery.
    assert x_rows[0]["accounting"]["gate"] == x_delivery["gate_tokens"]
    assert all(r["accounting"]["gate"] == 0 for r in x_rows[1:])
    assert sum(r["accounting"]["gate"] for r in x_rows) == x_delivery["gate_tokens"]
    # The N arm received no delivery and is charged zero gate tokens.
    assert all(r["accounting"]["gate"] == 0 for r in n_rows)
    # The gate charge is part of the row total T_i.
    for row in rows:
        acc = row["accounting"]
        assert row["tokens"] == acc["total"]
        assert acc["total"] == (
            acc["task_state"] + acc["packet_context"] + acc["policy_check"] + acc["gate"]
        )
    # The expiry-cleanup work is kept separate and is zero in the main contrast.
    assert all(r["expiry_cleanup_tokens"] == 0 for r in rows)


def test_pilot_manifest_records_the_frozen_choices(pilot_out):
    out, _summary = pilot_out
    manifest = json.loads((out / "manifest-pilot.json").read_text(encoding="utf-8"))
    assert manifest["phase"] == "pilot"
    assert manifest["prereg_sha256"] == RUN.PREREG_SHA256
    assert manifest["prereg_sha256_expected"] == RUN.PREREG_SHA256
    assert manifest["prereg_stage2_sha256"] == RUN.PREREG_STAGE2_SHA256
    assert manifest["runner_commit"] == "test-commit"
    assert manifest["seeds"] == [9001]
    assert manifest["indices"] == [1, 2, 3, 4]
    assert manifest["arms"] == ["N", "X"]
    assert manifest["arm_names"] == {"N": "no_exchange", "X": "exchange"}
    assert manifest["arm_order"] == {"9001": ["N", "X"]}
    assert manifest["expected_n_per_arm"] == 4
    assert len(manifest["schedule"]) == 4
    assert manifest["policies"]["starting"] == {
        "backoff": False,
        "base_backoff_ms": 0,
        "max_attempts": 1,
        "drop_stale_partials": False,
    }
    assert manifest["policies"]["candidate"] == {
        "backoff": True,
        "base_backoff_ms": 100,
        "max_attempts": 8,
        "drop_stale_partials": True,
    }
    assert manifest["packets"]["v1"]["sha256"] == P.PACKET_V1_SHA256
    assert manifest["packets"]["v2"]["sha256"] == P.PACKET_V2_SHA256
    assert manifest["accounting"]["provider_tokens"] == 0
    assert manifest["accounting"]["spend_cny"] == 0
    assert "approx_tokens" in manifest["accounting"]["convention"]
    assert manifest["caps"]["tokens"] == 4_000_000
    assert manifest["caps"]["spend_cny"] == 0.0
    assert manifest["caps"]["attempts_per_arm"] == 2000
    assert manifest["caps"]["wall_clock_s"] == 7200
    assert manifest["bootstrap"]["b"] == 2000
    assert manifest["bootstrap"]["frozen"] is True
    assert manifest["bootstrap"]["cli_override"] is False
    assert manifest["accounting"]["gate_charge"] == RUN.GATE_CHARGE_RULE
    assert manifest["accounting"]["expiry_cleanup_separate"] is True
    assert manifest["expiry_predicate"]["choice"] == "option_b"
    assert "sqlite_write_lock" in manifest["expiry_predicate"]["statement"]
    assert manifest["versions"]["sqlite_version"]
    assert manifest["versions"]["python_version"]
    assert manifest["versions"]["os"]
    assert manifest["tool"]["hold_ms_schedule"] == [0, 40, 80, 160, 320, 640, 1280]
    assert manifest["tool"]["user_version"] == 1
    assert manifest["tool"]["migrated_user_version"] == 2
    assert manifest["tool"]["migration_after_index"] == 1010


def test_pilot_report_is_generated_and_states_scope_and_option_b(pilot_out):
    out, _summary = pilot_out
    text = (out / "RESULTS-pilot.md").read_text(encoding="utf-8")
    assert "Generated by `experiments.real_tool_pilot.run`" in text
    assert RUN.PREREG_SHA256 in text
    assert "test-commit" in text
    assert "Scope (pre-registration section 2)" in text
    assert "Option B" in text
    assert "sqlite_write_lock" in text
    assert "experiment-internal extension" in text
    assert "does not change the specification" in text
    assert "positive pilot signal" in text
    assert "signal with gate failure" in text
    assert "no positive signal" in text
    assert "VOID" in text
    assert "Decision label:" in text
    # No other verdict wording is used as a decision.
    decision_line = [l for l in text.splitlines() if l.startswith("Decision label:")][0]
    assert "supported" not in decision_line.lower()
    assert "not supported" not in decision_line.lower()


def test_pilot_summary_has_the_analysis_and_the_ledger(pilot_out):
    out, summary = pilot_out
    stored = json.loads((out / "summary-pilot.json").read_text(encoding="utf-8"))
    assert stored["phase"] == "pilot"
    assert stored["analysis"]["n_paired"] == 4
    assert stored["analysis"]["decision"]["label"] in A.DECISION_LABELS
    assert stored["ledger"]["tokens_total"] > 0
    assert stored["ledger"]["provider_tokens"] == 0
    assert stored["ledger"]["spend_cny"] == 0.0
    assert stored["missing_records"] == []


# ---------------------------------------------------------------------------
# Caps
# ---------------------------------------------------------------------------


def test_token_cap_stops_before_the_next_task_and_keeps_completed_data(tmp_path):
    out = tmp_path / "capped"
    summary = RUN.run_phase("pilot", out, runner_commit="test-commit", token_cap=1)
    assert summary["stopped"] is not None
    assert "token_cap" in summary["stopped"]
    rows = _read_jsonl(out / "rows-pilot.jsonl")
    # The cap is checked before every task: the first task runs, the next one
    # does not, and the completed data is kept.
    assert len(rows) == 1
    assert summary["n_rows"] == 1
    assert summary["ledger"]["tokens_total"] >= 1
    assert (out / "RESULTS-pilot.md").exists()
    assert "Stopped by a cap: token_cap" in (out / "RESULTS-pilot.md").read_text(encoding="utf-8")


def test_attempts_cap_stops_before_the_next_task_and_keeps_completed_data(tmp_path):
    out = tmp_path / "capped-attempts"
    summary = RUN.run_phase(
        "pilot", out, runner_commit="test-commit", attempts_cap_per_arm=1
    )
    assert summary["stopped"] is not None
    assert "attempts_cap" in summary["stopped"]
    rows = _read_jsonl(out / "rows-pilot.jsonl")
    assert len(rows) >= 1
    assert len(rows) < 8
    assert summary["n_rows"] == len(rows)
    # The completed rows are kept and the ledger records the attempts.
    assert summary["ledger"]["attempts_by_arm"]


def test_wall_clock_cap_stops_before_the_next_task(tmp_path):
    out = tmp_path / "capped-wall"
    summary = RUN.run_phase(
        "pilot", out, runner_commit="test-commit", wall_clock_cap_s=0
    )
    assert summary["stopped"] is not None
    assert "wall_clock_cap" in summary["stopped"]
    # The wall clock is already past the cap before the first task, so no task
    # runs and nothing is dropped from the reported N.
    assert summary["n_rows"] == 0
    assert _read_jsonl(out / "rows-pilot.jsonl") == []


def test_ledger_carries_the_pilot_total_into_a_later_phase(tmp_path):
    out = tmp_path / "shared"
    first = RUN.run_phase("pilot", out, runner_commit="test-commit")
    ledger = json.loads((out / RUN.LEDGER_NAME).read_text(encoding="utf-8"))
    assert ledger["tokens_total"] == first["ledger"]["tokens_total"]
    assert "pilot" in ledger["phases"]
    # A later phase in the same --out starts from the pilot total.  The same
    # phase is never re-run into the same --out (the runner refuses it), so the
    # carry-over is checked with a fresh ledger that loads the pilot total.
    carried = RUN.CostLedger(out / RUN.LEDGER_NAME)
    assert carried.tokens_total == first["ledger"]["tokens_total"]
    carried.add_tokens(7)
    assert carried.tokens_total == first["ledger"]["tokens_total"] + 7
    # A refused re-run of the pilot leaves the ledger unchanged.
    with pytest.raises(FileExistsError):
        RUN.run_phase("pilot", out, runner_commit="test-commit")
    ledger_after = json.loads((out / RUN.LEDGER_NAME).read_text(encoding="utf-8"))
    assert ledger_after == ledger


def test_manifest_names_are_phase_specific():
    assert RUN.manifest_name("pilot") == "manifest-pilot.json"
    assert RUN.manifest_name("main") == "manifest.json"
    assert RUN.manifest_name("expiry") == "manifest-expiry.json"
    assert len({RUN.manifest_name(p) for p in RUN.PHASES}) == 3
    with pytest.raises(ValueError):
        RUN.manifest_name("other")
    for phase in RUN.PHASES:
        names = RUN.phase_output_names(phase)
        assert RUN.manifest_name(phase) in names
        assert f"rows-{phase}.jsonl" in names
        assert f"calls-{phase}.jsonl" in names
        assert f"absorptions-{phase}.jsonl" in names
        assert f"summary-{phase}.json" in names
        assert f"RESULTS-{phase}.md" in names


def test_manifests_of_different_phases_coexist_in_one_out(tmp_path):
    """The manifest of one phase never overwrites the manifest of another."""
    out = tmp_path / "shared-manifests"
    out.mkdir()
    for phase in RUN.PHASES:
        manifest = RUN.build_manifest(
            phase,
            runner_commit="test-commit",
            started_at="t0",
            non_author_review=False,
            prereg_sha256=RUN.PREREG_SHA256,
            prereg_stage2_sha256=RUN.PREREG_STAGE2_SHA256,
        )
        (out / RUN.manifest_name(phase)).write_text(
            json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )
    for phase in RUN.PHASES:
        path = out / RUN.manifest_name(phase)
        assert path.exists() and path.stat().st_size > 0
        assert json.loads(path.read_text(encoding="utf-8"))["phase"] == phase
    assert sorted(p.name for p in out.iterdir()) == [
        "manifest-expiry.json",
        "manifest-pilot.json",
        "manifest.json",
    ]


def test_a_second_run_of_the_same_phase_is_refused_and_keeps_the_records(tmp_path):
    out = tmp_path / "rerun"
    first = RUN.run_phase("pilot", out, runner_commit="test-commit")
    rows_before = (out / "rows-pilot.jsonl").read_text(encoding="utf-8")
    summary_before = (out / "summary-pilot.json").read_text(encoding="utf-8")
    manifest_before = (out / "manifest-pilot.json").read_text(encoding="utf-8")
    ledger_before = (out / RUN.LEDGER_NAME).read_text(encoding="utf-8")
    assert len(rows_before.splitlines()) == 8
    assert first["n_rows"] == 8
    with pytest.raises(FileExistsError):
        RUN.run_phase("pilot", out, runner_commit="test-commit")
    assert (out / "rows-pilot.jsonl").read_text(encoding="utf-8") == rows_before
    assert len((out / "rows-pilot.jsonl").read_text(encoding="utf-8").splitlines()) == 8
    assert (out / "summary-pilot.json").read_text(encoding="utf-8") == summary_before
    assert (out / "manifest-pilot.json").read_text(encoding="utf-8") == manifest_before
    assert (out / RUN.LEDGER_NAME).read_text(encoding="utf-8") == ledger_before


def test_the_cli_exits_non_zero_when_a_phase_is_refused(tmp_path, capsys):
    out = tmp_path / "cli-rerun"
    assert RUN.main(["--phase", "pilot", "--out", str(out), "--runner-commit", "test-commit"]) == 0
    rows_before = (out / "rows-pilot.jsonl").read_text(encoding="utf-8")
    assert RUN.main(["--phase", "pilot", "--out", str(out), "--runner-commit", "test-commit"]) != 0
    captured = capsys.readouterr()
    assert "refusing" in captured.err
    assert (out / "rows-pilot.jsonl").read_text(encoding="utf-8") == rows_before
    assert len(rows_before.splitlines()) == 8


def test_outputs_of_another_phase_do_not_block_a_phase(tmp_path):
    """Only the files of this phase block it; the ledger never does."""
    out = tmp_path / "other-phase"
    out.mkdir()
    (out / "manifest-pilot.json").write_text("{}\n", encoding="utf-8")
    (out / "rows-pilot.jsonl").write_text("{}\n", encoding="utf-8")
    (out / RUN.LEDGER_NAME).write_text(
        json.dumps({"tokens_total": 5, "phases": ["pilot"]}) + "\n", encoding="utf-8"
    )
    assert RUN.existing_phase_outputs("pilot", out)
    assert RUN.existing_phase_outputs("main", out) == []
    assert RUN.existing_phase_outputs("expiry", out) == []
    # An empty file of this phase does not block it either.
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "rows-main.jsonl").write_text("", encoding="utf-8")
    assert RUN.existing_phase_outputs("main", empty) == []


def test_cap_reached_reports_each_cap():
    ledger = RUN.CostLedger(Path("/tmp/rtp-nonexistent-ledger.json"), token_cap=10)
    assert ledger.cap_reached(arm="N") is None
    ledger.add_tokens(10)
    assert "token_cap" in ledger.cap_reached(arm="N")
    ledger2 = RUN.CostLedger(Path("/tmp/rtp-nonexistent-ledger2.json"))
    ledger2.add_attempts("N", 2000)
    assert "attempts_cap" in ledger2.cap_reached(arm="N")
    assert ledger2.cap_reached(arm="X") is None
    ledger3 = RUN.CostLedger(Path("/tmp/rtp-nonexistent-ledger3.json"))
    assert "wall_clock_cap" in ledger3.cap_reached(arm="N", wall_clock_s=7200)


# ---------------------------------------------------------------------------
# Report wording
# ---------------------------------------------------------------------------


def test_report_never_uses_supported_as_a_decision():
    summary = {
        "phase": "main",
        "manifest": {
            "phase": "main",
            "prereg_path": RUN.PREREG_PATH,
            "prereg_commit": RUN.PREREG_COMMIT,
            "prereg_sha256": RUN.PREREG_SHA256,
            "prereg_sha256_expected": RUN.PREREG_SHA256,
            "prereg_stage2_sha256": RUN.PREREG_STAGE2_SHA256,
            "runner_commit": "abc",
            "started_at": "t0",
            "non_author_review": False,
            "seeds": [8001],
            "indices": [1],
            "arms": ["N", "X"],
            "arm_names": {"N": "no_exchange", "X": "exchange"},
            "arm_order": {"8001": ["N", "X"]},
            "expected_n_per_arm": 1,
            "packets": P.frozen_packets(),
            "policies": {"starting_constructed": "Policy(...)", "candidate": P.CANDIDATE_POLICY},
            "accounting": {"convention": "approx_tokens", "accounted_messages": [], "provider_tokens": 0, "spend_cny": 0},
            "caps": {"tokens": 4000000, "spend_cny": 0.0, "attempts_per_arm": 2000, "wall_clock_s": 7200},
            "versions": {"python_version": "3", "sqlite_version": "3", "os": "linux"},
        },
        "analysis": {
            "n_paired": 1,
            "arms": {},
            "per_seed": {},
            "delta_s": {"estimate": 0.0, "lo": 0.0, "hi": 0.0, "n": 1},
            "ratio_t": {"estimate": 1.0, "lo": 1.0, "hi": 1.0, "n": 1},
            "harm_x": {"estimate": 0.0, "lo": 0.0, "hi": 0.0, "n": 1},
            "harm_diff": {"estimate": 0.0, "lo": 0.0, "hi": 0.0, "n": 1},
            "validity": {"V0": {"pass": True, "failures": []}, "V1": {"pass": True, "failures": []}, "V2": {"pass": True, "failures": []}},
            "delivery": {"delivered": 1, "received": 1, "absorbed": 1, "missing": 0},
            "decision": {"label": A.LABEL_NO_SIGNAL, "reasons": ["delta_s_lower_gt_zero"], "gates": {}},
            "harm_cases": [],
        },
        "ledger": {"tokens_total": 1, "token_cap": 4000000, "spend_cny": 0.0, "provider_tokens": 0, "attempts_by_arm": {}},
        "stopped": None,
        "completed_at": "t1",
        "n_rows": 2,
        "n_calls": 3,
        "n_absorptions": 2,
        "missing_records": [],
    }
    text = R.report_markdown(summary)
    assert "no positive signal" in text
    assert "supported" not in text.lower()
    assert "Option B" in text
    assert "Scope (pre-registration section 2)" in text


def test_report_expiry_section_mentions_the_control_and_the_migration():
    summary = {
        "phase": "expiry",
        "manifest": {
            "phase": "expiry",
            "prereg_path": RUN.PREREG_PATH,
            "prereg_commit": RUN.PREREG_COMMIT,
            "prereg_sha256": RUN.PREREG_SHA256,
            "prereg_sha256_expected": RUN.PREREG_SHA256,
            "prereg_stage2_sha256": RUN.PREREG_STAGE2_SHA256,
            "runner_commit": "abc",
            "started_at": "t0",
            "non_author_review": False,
            "seeds": [8101],
            "indices": [1001],
            "arms": ["C", "E"],
            "arm_names": {"C": "expiry_cleanup_off", "E": "expiry_cleanup_on"},
            "arm_order": {"8101": ["C", "E"]},
            "expected_n_per_arm": 1,
            "packets": P.frozen_packets(),
            "policies": {"starting_constructed": "Policy(...)", "candidate": P.CANDIDATE_POLICY},
            "accounting": {"convention": "approx_tokens", "accounted_messages": [], "provider_tokens": 0, "spend_cny": 0},
            "caps": {"tokens": 4000000, "spend_cny": 0.0, "attempts_per_arm": 2000, "wall_clock_s": 7200},
            "versions": {"python_version": "3", "sqlite_version": "3", "os": "linux"},
        },
        "analysis": {
            "n_paired": 1,
            "arms": {},
            "per_seed": {},
            "contrasts": {"expiry_cleanup_tokens": {"estimate": 1.0, "lo": 1.0, "hi": 1.0, "n": 1}},
            "cleanup": {
                "expired_entries_removed_E": 1,
                "expired_entries_removed_C": 0,
                "expiry_checks_E": 1,
                "expiry_checks_C": 0,
                "stale_packet_uses_E": 0,
                "stale_packet_uses_C": 1,
            },
            "migration": {"user_version_before": 1, "user_version_after": 2, "expected_after": 2, "ok": True},
        },
        "ledger": {"tokens_total": 1, "token_cap": 4000000, "spend_cny": 0.0, "provider_tokens": 0, "attempts_by_arm": {}},
        "stopped": None,
        "completed_at": "t1",
        "n_rows": 2,
        "n_calls": 3,
        "n_absorptions": 2,
        "missing_records": [],
    }
    text = R.report_markdown(summary)
    assert "expiry-cleanup control stream" in text
    assert "not pooled with the main contrast" in text
    assert "user_version 1 -> 2" in text
    assert "Option B" in text
    assert "supported" not in text.lower()
