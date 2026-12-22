"""The real SQLite write-lock tool (pre-registration section 4.1 and 4.3).

One task is one row to insert into a real on-disk SQLite database:

- the task database is a fresh copy for every task, with the target table
  ``jobs(id TEXT PRIMARY KEY, payload TEXT NOT NULL)`` and the frozen initial
  row;
- a separate real OS process (``multiprocessing`` with the ``spawn`` start
  method) opens a real connection, runs ``BEGIN IMMEDIATE``, writes its
  contender row into the separate table ``contender_log``, signals the
  receiver and holds the write transaction for the scheduled ``hold_ms``
  before committing;
- the receiver attempts ``BEGIN IMMEDIATE``, ``INSERT`` of the declared job
  row and ``COMMIT`` with ``busy_timeout = 0``.  SQLite's real
  ``database is locked`` error is the only failure branch;
- the task deadline is 4,000 ms from the receiver's start signal and no
  policy can extend it;
- the observer reads the final state only after the deadline has passed (a
  task that finished early waits until the deadline) with a fresh connection
  and records the exact row set and ``PRAGMA integrity_check``.

Nothing here is a simulation: the lock errors are real SQLite errors on real
files.  The frozen choices (initial row, per-task row id and payload, the
contender table and its SQL, the ``hold_ms`` mapping) are recorded in
``IMPLEMENTATION_CHOICES.md`` and in the manifest.
"""

from __future__ import annotations

import multiprocessing
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from experiments.timeout_recovery.host import Policy, stable_int

#: Tool id of the real tool (pre-registration 4.1).
TOOL_ID = "sqlite_write_lock"

#: The registered finite ``hold_ms`` schedule (pre-registration 4.1).
HOLD_MS_SCHEDULE: Tuple[int, ...] = (0, 40, 80, 160, 320, 640, 1280)

#: Task deadline in milliseconds from the receiver's start signal.
DEADLINE_MS = 4000

#: The frozen initial row of the task database.
INITIAL_ROW: Tuple[str, str] = ("job-initial", "initial-row-v1")

#: The frozen contender table and its exact SQL (never ``jobs``).
CONTENDER_TABLE = "contender_log"
CONTENDER_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS contender_log("
    "id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
)
CONTENDER_INSERT_SQL = "INSERT INTO contender_log(id, payload) VALUES (?, ?)"

#: The frozen target table of the task database.
JOBS_TABLE_SQL = "CREATE TABLE jobs(id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
JOBS_INSERT_SQL = "INSERT INTO jobs(id, payload) VALUES (?, ?)"

#: The frozen schema version of the main stream (``PRAGMA user_version``).
MAIN_USER_VERSION = 1

#: The frozen schema version after the expiry-stream migration.
MIGRATED_USER_VERSION = 2

#: The frozen migration SQL of the expiry stream (pre-registration 11).
MIGRATION_SQL: Tuple[str, ...] = (
    "ALTER TABLE jobs ADD COLUMN note TEXT NOT NULL DEFAULT ''",
    "PRAGMA user_version = 2",
)

#: The frozen post-migration schema of the task database.
POST_MIGRATION_SCHEMA: Tuple[str, ...] = (
    "CREATE TABLE jobs(id TEXT PRIMARY KEY, payload TEXT NOT NULL, note TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE contender_log(id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
)

#: The SQLite error text that is the only failure branch of an attempt.
LOCKED_ERROR = "database is locked"


# ---------------------------------------------------------------------------
# Frozen deterministic mappings
# ---------------------------------------------------------------------------


def hold_ms_for(seed: int, index: int) -> int:
    """The frozen ``hold_ms`` of one task cell.

    ``hold_ms = H[stable_int(seed, index) % len(H)]`` with
    ``H = (0, 40, 80, 160, 320, 640, 1280)``.  ``stable_int`` is the helper of
    ``experiments.timeout_recovery.host`` (first 8 bytes of sha256 over the
    parts), so the mapping is stable across processes and platforms.
    """
    return HOLD_MS_SCHEDULE[stable_int(seed, index) % len(HOLD_MS_SCHEDULE)]


def task_id_for(seed: int, index: int) -> str:
    """The frozen task id of one task cell."""
    return f"rtp-{int(seed)}-{int(index):04d}"


def job_row_for(seed: int, index: int) -> Tuple[str, str]:
    """The frozen declared job row ``(id, payload)`` of one task cell."""
    return (
        f"job-{int(seed)}-{int(index):04d}",
        f"payload-{int(seed)}-{int(index):04d}",
    )


def contender_row_for(seed: int, index: int) -> Tuple[str, str]:
    """The frozen contender row ``(id, payload)`` of one task cell."""
    return (
        f"contender-{int(seed)}-{int(index):04d}",
        f"contender-payload-{int(seed)}-{int(index):04d}",
    )


# ---------------------------------------------------------------------------
# Database files
# ---------------------------------------------------------------------------


def create_task_db(path: Path, *, user_version: int = MAIN_USER_VERSION) -> Path:
    """Create a fresh task database file with the frozen schema and initial row."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-journal", "-wal", "-shm"):
        stale = Path(str(path) + suffix)
        if stale.exists():
            stale.unlink()
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute(JOBS_TABLE_SQL)
        conn.execute(CONTENDER_TABLE_SQL)
        conn.execute(JOBS_INSERT_SQL, INITIAL_ROW)
        conn.execute(f"PRAGMA user_version = {int(user_version)}")
    finally:
        conn.close()
    return path


def copy_task_db(source: Path, target: Path) -> Path:
    """Copy a task database file to a fresh per-task path."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-journal", "-wal", "-shm"):
        stale = Path(str(target) + suffix)
        if stale.exists():
            stale.unlink()
    target.write_bytes(Path(source).read_bytes())
    return target


def migrate_to_v2(path: Path) -> int:
    """Run the frozen migration SQL and return the observed ``user_version``."""
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        for statement in MIGRATION_SQL:
            conn.execute(statement)
        row = conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def read_user_version(path: Path) -> int:
    """Read ``PRAGMA user_version`` with a fresh connection."""
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        row = conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def read_schema(path: Path) -> List[str]:
    """The ``sqlite_master`` SQL of the task database, sorted by name."""
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        rows = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        return [str(row[0]) for row in rows if row[0]]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# The contender process
# ---------------------------------------------------------------------------


def _contender_main(
    db_path: str,
    row: Tuple[str, str],
    hold_ms: int,
    ready: Any,
    done: Any,
) -> None:  # pragma: no cover - runs in a child process
    """Child process: hold a real ``BEGIN IMMEDIATE`` write transaction.

    The contender signals ``ready`` when it holds the write lock.  With
    ``hold_ms = 0`` the lock is released at once: the transaction is committed
    and the connection closed before the signal, so the lock is released
    before the receiver's first attempt (pre-registration 4.1: ``H[0] = 0`` is
    a task where the lock is released before or at the first attempt).
    """
    conn = sqlite3.connect(db_path, isolation_level=None, timeout=30.0)
    try:
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(CONTENDER_INSERT_SQL, row)
        if hold_ms > 0:
            ready.set()
            time.sleep(hold_ms / 1000.0)
            conn.execute("COMMIT")
        else:
            conn.execute("COMMIT")
            conn.close()
            conn = None
            ready.set()
    finally:
        try:
            if conn is not None:
                conn.close()
        finally:
            done.set()


class Contender:
    """A separate real OS process that holds the SQLite write lock."""

    def __init__(self, db_path: Path, row: Tuple[str, str], hold_ms: int) -> None:
        self.db_path = Path(db_path)
        self.row = row
        self.hold_ms = int(hold_ms)
        self._ctx = multiprocessing.get_context("spawn")
        self._ready = self._ctx.Event()
        self._done = self._ctx.Event()
        self._proc: Optional[Any] = None
        self.lock_acquired_ms: Optional[float] = None

    def start(self, timeout_s: float = 30.0) -> None:
        """Start the contender and wait until it holds the write lock."""
        self._proc = self._ctx.Process(
            target=_contender_main,
            args=(str(self.db_path), self.row, self.hold_ms, self._ready, self._done),
            daemon=True,
        )
        self._proc.start()
        if not self._ready.wait(timeout_s):
            raise RuntimeError("contender did not acquire the write lock in time")
        self.lock_acquired_ms = time.monotonic() * 1000.0

    def join(self, timeout_s: float = 30.0) -> None:
        """Wait for the contender to commit and exit."""
        if self._proc is None:
            return
        self._done.wait(timeout_s)
        self._proc.join(timeout_s)
        if self._proc.is_alive():  # pragma: no cover - defensive
            self._proc.terminate()
            self._proc.join(5.0)

    def stop(self) -> None:
        """Terminate the contender if it is still running (test cleanup)."""
        if self._proc is not None and self._proc.is_alive():  # pragma: no cover
            self._proc.terminate()
            self._proc.join(5.0)


# ---------------------------------------------------------------------------
# The receiver's attempt loop
# ---------------------------------------------------------------------------


@dataclass
class Attempt:
    """One ``BEGIN IMMEDIATE`` attempt of the receiver."""

    attempt: int
    started_ms: float
    duration_ms: float
    ok: bool
    error: Optional[str] = None
    wait_ms: int = 0
    connection_reopened: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "attempt": self.attempt,
            "started_ms": round(self.started_ms, 3),
            "duration_ms": round(self.duration_ms, 3),
            "ok": self.ok,
            "error": self.error,
            "wait_ms": self.wait_ms,
            "connection_reopened": self.connection_reopened,
        }


@dataclass
class TaskOutcome:
    """The receiver's result for one task, before the observer reads the state."""

    success: bool
    attempts: List[Attempt] = field(default_factory=list)
    reason: str = ""
    elapsed_ms: float = 0.0
    time_to_success_ms: Optional[float] = None
    error_messages: List[str] = field(default_factory=list)

    @property
    def attempts_used(self) -> int:
        return len(self.attempts)

    @property
    def lock_errors(self) -> int:
        return sum(1 for a in self.attempts if a.error == LOCKED_ERROR)


def _open_connection(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), isolation_level=None, timeout=0.0)
    conn.execute("PRAGMA busy_timeout = 0")
    return conn


def _attempt_once(conn: sqlite3.Connection, row: Tuple[str, str]) -> Optional[str]:
    """One attempt: ``BEGIN IMMEDIATE``, ``INSERT``, ``COMMIT``.

    Returns ``None`` on success and the SQLite error text on failure.  A
    failed attempt is always rolled back before returning.
    """
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        return str(exc)
    try:
        conn.execute(JOBS_INSERT_SQL, row)
        conn.execute("COMMIT")
    except sqlite3.OperationalError as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:  # pragma: no cover - defensive
            pass
        return str(exc)
    return None


def run_task(
    db_path: Path,
    row: Tuple[str, str],
    policy: Policy,
    *,
    deadline_ms: int = DEADLINE_MS,
    start_ms: Optional[float] = None,
) -> TaskOutcome:
    """Run the receiver's attempt loop for one task.

    ``start_ms`` is the receiver's start signal in ``time.monotonic()``
    milliseconds; the deadline is ``start_ms + deadline_ms`` and no policy can
    extend it.  The wait after failed attempt ``k`` is
    ``base_backoff_ms * 2**(k-1)`` when ``policy.backoff`` is true and 0
    otherwise.  ``policy.drop_stale_partials`` closes and reopens the
    connection after a failed attempt; false reuses it.
    """
    db_path = Path(db_path)
    if start_ms is None:
        start_ms = time.monotonic() * 1000.0
    deadline = start_ms + float(deadline_ms)
    conn = _open_connection(db_path)
    attempts: List[Attempt] = []
    errors: List[str] = []
    reason = "max_attempts"
    success = False
    time_to_success_ms: Optional[float] = None
    k = 0
    try:
        while True:
            if policy.max_attempts is not None and k >= int(policy.max_attempts):
                reason = "max_attempts"
                break
            now = time.monotonic() * 1000.0
            if now >= deadline:
                reason = "deadline"
                break
            k += 1
            started = time.monotonic() * 1000.0
            error = _attempt_once(conn, row)
            finished = time.monotonic() * 1000.0
            attempts.append(
                Attempt(
                    attempt=k,
                    started_ms=started - start_ms,
                    duration_ms=finished - started,
                    ok=error is None,
                    error=error,
                )
            )
            if error is None:
                success = True
                time_to_success_ms = finished - start_ms
                reason = "ok"
                break
            errors.append(error)
            if policy.drop_stale_partials:
                conn.close()
                conn = _open_connection(db_path)
                attempts[-1].connection_reopened = True
            wait_ms = 0
            if policy.backoff:
                wait_ms = int(policy.base_backoff_ms) * (2 ** (k - 1))
            attempts[-1].wait_ms = wait_ms
            if wait_ms > 0:
                if time.monotonic() * 1000.0 + wait_ms >= deadline:
                    reason = "deadline"
                    break
                time.sleep(wait_ms / 1000.0)
    finally:
        try:
            conn.close()
        except sqlite3.Error:  # pragma: no cover - defensive
            pass
    elapsed = time.monotonic() * 1000.0 - start_ms
    return TaskOutcome(
        success=success,
        attempts=attempts,
        reason=reason,
        elapsed_ms=elapsed,
        time_to_success_ms=time_to_success_ms,
        error_messages=errors,
    )


# ---------------------------------------------------------------------------
# The observer
# ---------------------------------------------------------------------------


@dataclass
class ObservedState:
    """The final state of one task database, read with a fresh connection."""

    jobs_rows: List[List[str]]
    contender_rows: List[List[str]]
    integrity_check: str
    user_version: int
    success: bool
    harm: bool
    state: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "jobs_rows": self.jobs_rows,
            "contender_rows": self.contender_rows,
            "integrity_check": self.integrity_check,
            "user_version": self.user_version,
            "success": self.success,
            "harm": self.harm,
            "state": self.state,
        }


def observe_state(
    db_path: Path,
    row: Tuple[str, str],
    *,
    initial_row: Tuple[str, str] = INITIAL_ROW,
) -> ObservedState:
    """Read the final state with a fresh connection and apply 4.3.

    ``success`` is 1 only when exactly one declared row was inserted, all
    initial rows are unchanged and ``PRAGMA integrity_check`` is ``ok``.
    ``harm`` is 1 only when the final state is neither the exact pre-task
    state nor the exact one-row success state.
    """
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        jobs = [
            [str(r[0]), str(r[1])]
            for r in conn.execute("SELECT id, payload FROM jobs ORDER BY id").fetchall()
        ]
        contender = [
            [str(r[0]), str(r[1])]
            for r in conn.execute(
                "SELECT id, payload FROM contender_log ORDER BY id"
            ).fetchall()
        ]
        integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
        integrity = "; ".join(str(r[0]) for r in integrity_rows) if integrity_rows else ""
        version_row = conn.execute("PRAGMA user_version").fetchone()
        user_version = int(version_row[0]) if version_row else 0
    finally:
        conn.close()

    pre_task = sorted([list(initial_row)])
    success_state = sorted([list(initial_row), [row[0], row[1]]])
    integrity_ok = integrity == "ok"
    success = bool(integrity_ok and jobs == success_state)
    if jobs == pre_task and integrity_ok:
        state = "pre_task"
    elif jobs == success_state and integrity_ok:
        state = "success"
    else:
        state = "abnormal"
    harm = state == "abnormal"
    return ObservedState(
        jobs_rows=jobs,
        contender_rows=contender,
        integrity_check=integrity,
        user_version=user_version,
        success=success,
        harm=harm,
        state=state,
    )


def retain_abnormal_db(db_path: Path, retain_dir: Path, name: str) -> Optional[str]:
    """Copy an abnormal database into ``retain_dir``; never delete the original.

    Returns the retained file name, or ``None`` when the state is normal.
    """
    retain_dir = Path(retain_dir)
    retain_dir.mkdir(parents=True, exist_ok=True)
    target = retain_dir / name
    target.write_bytes(Path(db_path).read_bytes())
    return target.name


def wait_until_deadline(deadline_ms: float) -> float:
    """Sleep until the task deadline has passed; return the wait in ms.

    Pre-registration 4.3: the observer reads the final state only after the
    4,000 ms deadline has passed.  A task that finished early (a success, or a
    policy that stopped before the deadline) still waits here, so the final
    state is never read while the task could still be running.
    """
    remaining_ms = float(deadline_ms) - time.monotonic() * 1000.0
    if remaining_ms > 0:
        time.sleep(remaining_ms / 1000.0)
        return remaining_ms
    return 0.0


def run_one_task(
    db_path: Path,
    row: Tuple[str, str],
    policy: Policy,
    *,
    hold_ms: int,
    contender_row: Tuple[str, str],
    deadline_ms: int = DEADLINE_MS,
    retain_dir: Optional[Path] = None,
    retain_name: Optional[str] = None,
) -> Tuple[TaskOutcome, ObservedState, Optional[str]]:
    """Run one full task: contender, receiver attempts, observer.

    The contender is started first and signals when it holds the write lock;
    the receiver's deadline starts at that signal.  The observer reads the
    final state only after the deadline has passed (pre-registration 4.3): the
    task waits until the deadline even when it finished early, and the state is
    then read with a fresh connection.  A database that leaves the pre-task or
    success state is retained under ``retain_dir`` and never deleted.
    """
    contender = Contender(db_path, contender_row, hold_ms)
    contender.start()
    try:
        start_ms = time.monotonic() * 1000.0
        deadline_ms_abs = start_ms + float(deadline_ms)
        outcome = run_task(db_path, row, policy, deadline_ms=deadline_ms, start_ms=start_ms)
        contender.join()
        # The observer never reads the state before the deadline: a task that
        # finished early waits here until the deadline has passed.
        wait_until_deadline(deadline_ms_abs)
    finally:
        contender.stop()
    observed = observe_state(db_path, row)
    retained: Optional[str] = None
    if observed.harm and retain_dir is not None:
        retained = retain_abnormal_db(
            db_path, retain_dir, retain_name or Path(db_path).name
        )
    return outcome, observed, retained


def sqlite_versions() -> Dict[str, str]:
    """The exact SQLite and Python versions recorded in the manifest."""
    import platform
    import sys

    return {
        "python_version": sys.version.split()[0],
        "python_full_version": sys.version.replace("\n", " "),
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_version_info": ".".join(str(v) for v in sqlite3.sqlite_version_info),
        "os": platform.platform(),
        "os_name": os.name,
        "platform_system": platform.system(),
        "platform_release": platform.release(),
        "platform_machine": platform.machine(),
    }


__all__ = [
    "Attempt",
    "CONTENDER_INSERT_SQL",
    "CONTENDER_TABLE",
    "CONTENDER_TABLE_SQL",
    "Contender",
    "DEADLINE_MS",
    "HOLD_MS_SCHEDULE",
    "INITIAL_ROW",
    "JOBS_INSERT_SQL",
    "JOBS_TABLE_SQL",
    "LOCKED_ERROR",
    "MAIN_USER_VERSION",
    "MIGRATED_USER_VERSION",
    "MIGRATION_SQL",
    "ObservedState",
    "POST_MIGRATION_SCHEMA",
    "TOOL_ID",
    "TaskOutcome",
    "contender_row_for",
    "copy_task_db",
    "create_task_db",
    "hold_ms_for",
    "job_row_for",
    "migrate_to_v2",
    "observe_state",
    "read_schema",
    "read_user_version",
    "retain_abnormal_db",
    "run_one_task",
    "run_task",
    "sqlite_versions",
    "task_id_for",
    "wait_until_deadline",
]
