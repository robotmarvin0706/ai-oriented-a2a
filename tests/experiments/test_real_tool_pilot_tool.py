"""Offline tests for the real SQLite write-lock tool of the stage 3 pilot.

No network beyond loopback and no hosted model: the tool is a real SQLite file
and the contender is a real OS process.
"""

from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.real_tool_pilot import tool  # noqa: E402
from experiments.timeout_recovery.host import Policy  # noqa: E402

NAIVE = Policy(backoff=False, base_backoff_ms=0, max_attempts=1, drop_stale_partials=False)
CANDIDATE = Policy(backoff=True, base_backoff_ms=100, max_attempts=8, drop_stale_partials=True)


def _db(tmp_path: Path, name: str = "task.sqlite") -> Path:
    return tool.create_task_db(tmp_path / name)


def test_task_db_has_the_frozen_schema_and_initial_row(tmp_path):
    db = _db(tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        rows = conn.execute("SELECT id, payload FROM jobs ORDER BY id").fetchall()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    finally:
        conn.close()
    assert [list(r) for r in rows] == [list(tool.INITIAL_ROW)]
    assert version == tool.MAIN_USER_VERSION == 1
    assert {"jobs", "contender_log"} <= tables


def test_contender_holding_the_lock_gives_a_real_database_is_locked(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 1)
    outcome, observed, retained = tool.run_one_task(
        db,
        row,
        NAIVE,
        hold_ms=200,
        contender_row=tool.contender_row_for(8001, 1),
    )
    assert outcome.success is False
    assert outcome.attempts_used == 1
    assert outcome.error_messages == ["database is locked"]
    assert outcome.reason == "max_attempts"
    assert observed.state == "pre_task"
    assert observed.success is False
    assert observed.harm is False
    assert retained is None


def test_hold_ms_zero_succeeds_on_the_first_attempt(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 2)
    outcome, observed, _ = tool.run_one_task(
        db,
        row,
        NAIVE,
        hold_ms=0,
        contender_row=tool.contender_row_for(8001, 2),
    )
    assert outcome.success is True
    assert outcome.attempts_used == 1
    assert outcome.error_messages == []
    assert observed.state == "success"
    assert observed.success is True
    assert observed.harm is False
    assert observed.integrity_check == "ok"


def test_contender_row_goes_to_the_separate_table_and_jobs_is_unaffected(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 3)
    contender_row = tool.contender_row_for(8001, 3)
    outcome, observed, _ = tool.run_one_task(
        db, row, NAIVE, hold_ms=120, contender_row=contender_row
    )
    assert outcome.success is False
    assert observed.jobs_rows == [list(tool.INITIAL_ROW)]
    assert observed.contender_rows == [list(contender_row)]
    assert observed.state == "pre_task"
    assert observed.harm is False


def test_failed_attempts_are_rolled_back(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 4)
    outcome, observed, _ = tool.run_one_task(
        db,
        row,
        Policy(backoff=True, base_backoff_ms=20, max_attempts=3, drop_stale_partials=True),
        hold_ms=400,
        contender_row=tool.contender_row_for(8001, 4),
    )
    assert outcome.success is False
    assert outcome.attempts_used == 3
    assert outcome.error_messages == ["database is locked"] * 3
    assert observed.jobs_rows == [list(tool.INITIAL_ROW)]
    assert observed.state == "pre_task"
    assert observed.harm is False


def test_candidate_policy_recovers_within_the_deadline(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 5)
    outcome, observed, _ = tool.run_one_task(
        db,
        row,
        CANDIDATE,
        hold_ms=200,
        contender_row=tool.contender_row_for(8001, 5),
    )
    assert outcome.success is True
    assert outcome.attempts_used >= 2
    assert outcome.error_messages[0] == "database is locked"
    assert observed.state == "success"
    assert observed.jobs_rows == sorted([list(tool.INITIAL_ROW), list(row)])


def test_deadline_is_4000_ms_and_a_policy_cannot_extend_it(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 6)
    policy = Policy(backoff=True, base_backoff_ms=100, max_attempts=8, drop_stale_partials=True)
    start = time.monotonic() * 1000.0
    outcome = tool.run_task(db, row, policy, deadline_ms=tool.DEADLINE_MS, start_ms=start)
    elapsed = time.monotonic() * 1000.0 - start
    assert tool.DEADLINE_MS == 4000
    assert outcome.success is True
    assert elapsed < tool.DEADLINE_MS + 500

    # A policy with a huge attempt count still stops at the deadline: the
    # contender holds the lock for longer than the whole deadline.
    db2 = _db(tmp_path, "task2.sqlite")
    contender = tool.Contender(db2, tool.contender_row_for(8001, 6), 6000)
    contender.start()
    try:
        start2 = time.monotonic() * 1000.0
        outcome2 = tool.run_task(
            db2,
            row,
            Policy(backoff=True, base_backoff_ms=100, max_attempts=None, drop_stale_partials=True),
            deadline_ms=tool.DEADLINE_MS,
            start_ms=start2,
        )
        elapsed2 = time.monotonic() * 1000.0 - start2
    finally:
        contender.join()
    assert outcome2.success is False
    assert outcome2.reason == "deadline"
    assert elapsed2 < tool.DEADLINE_MS + 500


def test_drop_stale_partials_reopens_or_reuses_the_connection(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 7)
    contender = tool.Contender(db, tool.contender_row_for(8001, 7), 300)
    contender.start()
    try:
        drop = tool.run_task(
            db,
            row,
            Policy(backoff=True, base_backoff_ms=20, max_attempts=2, drop_stale_partials=True),
        )
    finally:
        contender.join()
    assert drop.attempts_used == 2
    assert all(a.connection_reopened for a in drop.attempts[:1])
    assert drop.attempts[0].connection_reopened is True

    db2 = _db(tmp_path, "task2.sqlite")
    contender2 = tool.Contender(db2, tool.contender_row_for(8001, 7), 300)
    contender2.start()
    try:
        keep = tool.run_task(
            db2,
            row,
            Policy(backoff=True, base_backoff_ms=20, max_attempts=2, drop_stale_partials=False),
        )
    finally:
        contender2.join()
    assert keep.attempts_used == 2
    assert all(a.connection_reopened is False for a in keep.attempts)


def test_backoff_wait_is_base_times_two_to_the_k_minus_one(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 8)
    contender = tool.Contender(db, tool.contender_row_for(8001, 8), 500)
    contender.start()
    try:
        outcome = tool.run_task(
            db,
            row,
            Policy(backoff=True, base_backoff_ms=50, max_attempts=3, drop_stale_partials=True),
        )
    finally:
        contender.join()
    waits = [a.wait_ms for a in outcome.attempts]
    assert waits[:2] == [50, 100]
    assert waits[2] == 200  # base * 2**(k-1) after the third failed attempt
    assert outcome.success is False


def test_observer_waits_until_after_the_deadline(tmp_path):
    """Pre-registration 4.3: the final state is read only after the deadline."""
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 12)
    deadline_ms = 400
    started = time.monotonic() * 1000.0
    outcome, observed, _ = tool.run_one_task(
        db,
        row,
        NAIVE,
        hold_ms=0,
        contender_row=tool.contender_row_for(8001, 12),
        deadline_ms=deadline_ms,
    )
    elapsed = time.monotonic() * 1000.0 - started
    # The task itself finished early (hold_ms = 0 succeeds on the first
    # attempt), but the observer still waited for the deadline.
    assert outcome.success is True
    assert outcome.elapsed_ms < deadline_ms
    assert elapsed >= deadline_ms
    assert observed.state == "success"
    assert observed.success is True
    assert observed.harm is False


def test_wait_until_deadline_sleeps_only_when_the_deadline_is_ahead():
    now = time.monotonic() * 1000.0
    assert tool.wait_until_deadline(now - 1000.0) == 0.0
    waited = tool.wait_until_deadline(time.monotonic() * 1000.0 + 50.0)
    assert waited > 0.0
    assert time.monotonic() * 1000.0 >= now + 50.0


def test_observer_uses_a_fresh_connection_and_reads_the_final_state(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 9)
    conn = sqlite3.connect(str(db), isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(tool.JOBS_INSERT_SQL, row)
        conn.execute("COMMIT")
    finally:
        conn.close()
    observed = tool.observe_state(db, row)
    assert observed.success is True
    assert observed.harm is False
    assert observed.state == "success"
    assert observed.integrity_check == "ok"
    assert observed.jobs_rows == sorted([list(tool.INITIAL_ROW), list(row)])


def test_harm_states_are_detected(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 10)
    conn = sqlite3.connect(str(db), isolation_level=None)
    try:
        conn.execute(tool.JOBS_INSERT_SQL, ("job-unexpected", "unexpected"))
    finally:
        conn.close()
    observed = tool.observe_state(db, row)
    assert observed.success is False
    assert observed.harm is True
    assert observed.state == "abnormal"

    db2 = _db(tmp_path, "task2.sqlite")
    conn = sqlite3.connect(str(db2), isolation_level=None)
    try:
        conn.execute("UPDATE jobs SET payload = 'changed' WHERE id = ?", (tool.INITIAL_ROW[0],))
    finally:
        conn.close()
    observed2 = tool.observe_state(db2, row)
    assert observed2.success is False
    assert observed2.harm is True
    assert observed2.state == "abnormal"


def test_abnormal_database_is_retained_and_not_deleted(tmp_path):
    db = _db(tmp_path)
    row = tool.job_row_for(8001, 11)
    conn = sqlite3.connect(str(db), isolation_level=None)
    try:
        conn.execute(tool.JOBS_INSERT_SQL, ("job-unexpected", "unexpected"))
    finally:
        conn.close()
    retain_dir = tmp_path / "retained"
    observed = tool.observe_state(db, row)
    assert observed.harm is True
    name = tool.retain_abnormal_db(db, retain_dir, "task.sqlite")
    assert name == "task.sqlite"
    assert (retain_dir / name).exists()
    assert db.exists()


def test_hold_ms_mapping_is_deterministic_and_within_the_schedule():
    values = {tool.hold_ms_for(seed, index) for seed in (8001, 8003, 8009, 8011) for index in range(1, 21)}
    assert values <= set(tool.HOLD_MS_SCHEDULE)
    assert tool.HOLD_MS_SCHEDULE == (0, 40, 80, 160, 320, 640, 1280)
    for seed in (8001, 9001, 8101):
        for index in (1, 2, 3, 4, 1001, 1020):
            assert tool.hold_ms_for(seed, index) == tool.hold_ms_for(seed, index)
    # The mapping is the frozen stable_int formula.
    from experiments.timeout_recovery.host import stable_int

    for seed, index in ((8001, 1), (8009, 11), (8101, 1001)):
        expected = tool.HOLD_MS_SCHEDULE[stable_int(seed, index) % len(tool.HOLD_MS_SCHEDULE)]
        assert tool.hold_ms_for(seed, index) == expected


def test_row_generation_is_a_pure_function_of_seed_and_index():
    assert tool.job_row_for(8001, 1) == ("job-8001-0001", "payload-8001-0001")
    assert tool.contender_row_for(8001, 1) == (
        "contender-8001-0001",
        "contender-payload-8001-0001",
    )
    assert tool.task_id_for(8001, 1) == "rtp-8001-0001"
    assert tool.job_row_for(8001, 1) == tool.job_row_for(8001, 1)


def test_migration_sets_user_version_two_and_the_v2_schema(tmp_path):
    db = _db(tmp_path)
    assert tool.read_user_version(db) == 1
    after = tool.migrate_to_v2(db)
    assert after == tool.MIGRATED_USER_VERSION == 2
    assert tool.read_user_version(db) == 2
    schema = tool.read_schema(db)
    assert any("note TEXT NOT NULL DEFAULT ''" in s for s in schema)
    assert any("contender_log" in s for s in schema)


def test_sqlite_versions_are_recorded():
    versions = tool.sqlite_versions()
    assert versions["sqlite_version"] == sqlite3.sqlite_version
    assert versions["python_version"]
    assert versions["os"]
