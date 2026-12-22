"""Runner for the stage 3 real-tool pilot phases.

The implementation PR commits no result.  The runner writes its work only to
an explicit ``--out`` directory, records every task, call and delivery, and
generates the report from those raw records.  No hosted model is called and no
non-loopback endpoint is contacted: the tool is a real SQLite file and the two
peers are loopback HTTP servers.

Phases:

- ``pilot``: seed 9001, four tasks per arm, excluded from every endpoint;
- ``main``: seeds 8001, 8003, 8009, 8011, indices 1..20, N versus X;
- ``expiry``: seeds 8101, 8103, 8109, 8111, indices 1001..1020, C versus E,
  with the real schema migration after index 1010.

Cost caps (pre-registration 12) are checked before every task: 4,000,000 host
accounting tokens for the pilot plus the formal run (the ledger lives in
``--out`` so a later phase in the same directory carries the pilot total),
CNY 0 paid spend, 2,000 SQLite attempts per arm and 2 hours wall clock for the
formal run.  On a stop no further task is run, nothing is restarted and
nothing is dropped from the reported N.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import analysis as A
from . import expiry_stream as E
from . import packets as P
from .host import (
    ACCOUNTED_MESSAGES,
    ACCOUNTING_CONVENTION,
    PROVIDER_TOKENS,
    SPEND_CNY,
    STARTING_POLICY_DICT,
    PilotHost,
    policy_dict,
    policy_label,
    starting_policy,
)
from .peers import ReceiverPeer, deliver_packet, no_delivery_record
from .tool import (
    DEADLINE_MS,
    HOLD_MS_SCHEDULE,
    INITIAL_ROW,
    MAIN_USER_VERSION,
    MIGRATED_USER_VERSION,
    MIGRATION_SQL,
    POST_MIGRATION_SCHEMA,
    TOOL_ID,
    contender_row_for,
    copy_task_db,
    create_task_db,
    hold_ms_for,
    job_row_for,
    read_user_version,
    run_one_task,
    sqlite_versions,
    task_id_for,
)

#: The pre-registration file and its frozen sha256.
PREREG_PATH = "docs/PREREG_REAL_TOOL_PILOT.md"
PREREG_SHA256 = "ae3ce93400ec0db28665504d3edb335984e5af5ccbe76d087d3610b8e77d55c2"
PREREG_COMMIT = "2e0efb5e09a8b0b0fc2f3423a6fc20c402510338"

#: The stage 2 pre-registration, checked as well (not modified by this pilot).
PREREG_STAGE2_PATH = "docs/PREREG_NEGOTIATION_FILTER.md"
PREREG_STAGE2_SHA256 = "dee96f6928359252f543e71edeec9ce9ec95b1887825982eaa929eb1c9fa28d5"

#: The registered seeds and index ranges (pre-registration 8).
MAIN_SEEDS: Tuple[int, ...] = (8001, 8003, 8009, 8011)
MAIN_INDICES: Tuple[int, ...] = tuple(range(1, 21))
PILOT_SEED = 9001
PILOT_INDICES: Tuple[int, ...] = (1, 2, 3, 4)

#: The cost caps (pre-registration 12).
TOKEN_CAP = 4_000_000
SPEND_CAP_CNY = 0.0
ATTEMPTS_CAP_PER_ARM = 2000
WALL_CLOCK_CAP_S = 2 * 3600

#: The phase names.
PHASES = ("pilot", "main", "expiry")

#: The arm order of the main contrast: alternating per seed (pre-registration 5.1).
ARM_ORDER = {0: (A.ARM_N, A.ARM_X), 1: (A.ARM_X, A.ARM_N)}

#: The arm order of the expiry stream: alternating per seed.
EXPIRY_ARM_ORDER = {0: (A.ARM_C, A.ARM_E), 1: (A.ARM_E, A.ARM_C)}

#: The ledger file name inside ``--out``.
LEDGER_NAME = "cost_ledger.json"

#: How the gate work of a delivery is charged to the host accounting ``T_i``
#: (pre-registration 7.2, ``IMPLEMENTATION_CHOICES.md`` section 6).
GATE_CHARGE_RULE = (
    "the gate tokens of a delivery are charged once to the host accounting T_i "
    "of the first task of the arm block that follows the delivery (the X arm of "
    "the main contrast, both arms of the expiry stream); zero for an arm that "
    "received no delivery (the N arm). The expiry-cleanup work of the expiry "
    "stream is kept separate in expiry_cleanup_tokens and is never part of the "
    "gate charge."
)

#: V1 thresholds of the pipeline pilot: the registered 16 of 80 (20%) and one
#: per seed, scaled to the pilot's four tasks per arm.  The pilot is excluded
#: from every endpoint and interval of the formal run, which always uses the
#: registered thresholds.
PILOT_V1_MIN_LOCK_ERROR_TASKS = 1
PILOT_V1_MIN_LOCK_ERROR_TASKS_PER_SEED = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_ms() -> float:
    return time.monotonic() * 1000.0


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:  # pragma: no cover - defensive
        return "unknown"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    """Write a record file fresh; a phase never appends to an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


#: The manifest file name of each phase (pre-registration 13 lists
#: ``manifest.json`` and ``manifest-pilot.json``; the expiry stream has its own
#: phase name and therefore its own manifest, so the phases of one ``--out``
#: never overwrite each other's manifest).
MANIFEST_NAMES: Dict[str, str] = {
    "pilot": "manifest-pilot.json",
    "main": "manifest.json",
    "expiry": "manifest-expiry.json",
}


def manifest_name(phase: str) -> str:
    """The manifest file name of one phase."""
    try:
        return MANIFEST_NAMES[phase]
    except KeyError:  # pragma: no cover - defensive
        raise ValueError(f"unknown phase {phase!r}") from None


def phase_output_names(phase: str) -> Tuple[str, ...]:
    """Every record file one phase writes into ``--out`` (pre-registration 13)."""
    return (
        manifest_name(phase),
        f"rows-{phase}.jsonl",
        f"calls-{phase}.jsonl",
        f"absorptions-{phase}.jsonl",
        f"summary-{phase}.json",
        f"RESULTS-{phase}.md",
    )


def existing_phase_outputs(phase: str, out_dir: Path) -> List[Path]:
    """The non-empty output files of ``phase`` already present in ``out_dir``.

    Only the files of this phase are checked: the outputs of another phase in
    the same ``--out`` and the shared cost ledger never block a phase.
    """
    out_dir = Path(out_dir)
    found: List[Path] = []
    for name in phase_output_names(phase):
        path = out_dir / name
        try:
            if path.is_file() and path.stat().st_size > 0:
                found.append(path)
        except OSError:  # pragma: no cover - defensive
            found.append(path)
    return found


def check_phase_outputs_are_fresh(phase: str, out_dir: Path) -> None:
    """Refuse to run a phase into an ``--out`` that already holds its records.

    The record files are written fresh, never appended, so a second run of the
    same phase into the same directory would silently replace the first run's
    records.  The runner therefore refuses before it writes anything and before
    the first task runs, and leaves every existing file untouched.
    """
    existing = existing_phase_outputs(phase, out_dir)
    if existing:
        names = ", ".join(sorted(p.name for p in existing))
        raise FileExistsError(
            f"refusing to run phase {phase!r} into {str(out_dir)!r}: the phase "
            f"already has output there ({names}); use a fresh --out directory"
        )


def _sha256_file(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:  # pragma: no cover - defensive
        return None


# ---------------------------------------------------------------------------
# Cost ledger and caps
# ---------------------------------------------------------------------------


class CostLedger:
    """Host accounting-token ledger shared by the pilot and the formal run.

    The ledger lives in ``--out`` so a later phase in the same directory
    carries the pilot total (pre-registration 12).  It also holds the paid
    spend (always 0) and the SQLite attempts per arm of the current phase.
    """

    def __init__(self, path: Path, *, token_cap: int = TOKEN_CAP, spend_cap_cny: float = SPEND_CAP_CNY) -> None:
        self.path = Path(path)
        self.token_cap = int(token_cap)
        self.spend_cap_cny = float(spend_cap_cny)
        self.tokens_total = 0
        self.spend_cny = 0.0
        self.provider_tokens = 0
        self.attempts_by_arm: Dict[str, int] = {}
        self.phases: List[str] = []
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.tokens_total = int(data.get("tokens_total") or 0)
        self.spend_cny = float(data.get("spend_cny") or 0.0)
        self.provider_tokens = int(data.get("provider_tokens") or 0)
        self.attempts_by_arm = {str(k): int(v) for k, v in (data.get("attempts_by_arm") or {}).items()}
        self.phases = list(data.get("phases") or [])

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.as_dict(), ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "tokens_total": self.tokens_total,
            "token_cap": self.token_cap,
            "spend_cny": self.spend_cny,
            "spend_cap_cny": self.spend_cap_cny,
            "provider_tokens": self.provider_tokens,
            "attempts_by_arm": dict(self.attempts_by_arm),
            "attempts_cap_per_arm": ATTEMPTS_CAP_PER_ARM,
            "phases": list(self.phases),
        }

    def add_tokens(self, tokens: int) -> None:
        self.tokens_total += int(tokens)

    def add_attempts(self, arm: str, attempts: int) -> None:
        self.attempts_by_arm[arm] = self.attempts_by_arm.get(arm, 0) + int(attempts)

    def cap_reached(
        self,
        *,
        arm: str,
        wall_clock_s: Optional[float] = None,
        attempts_cap: Optional[int] = None,
        wall_clock_cap_s: Optional[float] = None,
    ) -> Optional[str]:
        """Return the cap that stops the run before the next task, or ``None``."""
        attempts_limit = ATTEMPTS_CAP_PER_ARM if attempts_cap is None else int(attempts_cap)
        wall_limit = WALL_CLOCK_CAP_S if wall_clock_cap_s is None else float(wall_clock_cap_s)
        if self.tokens_total >= self.token_cap:
            return f"token_cap: {self.tokens_total} >= {self.token_cap} host accounting tokens"
        if self.spend_cny > self.spend_cap_cny:
            return f"spend_cap: {self.spend_cny} > {self.spend_cap_cny} CNY"
        if self.attempts_by_arm.get(arm, 0) >= attempts_limit:
            return (
                f"attempts_cap: arm {arm} has {self.attempts_by_arm.get(arm, 0)} "
                f">= {attempts_limit} SQLite attempts"
            )
        if wall_clock_s is not None and wall_clock_s >= wall_limit:
            return f"wall_clock_cap: {wall_clock_s:.1f} s >= {wall_limit} s"
        return None


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------


def build_manifest(
    phase: str,
    *,
    runner_commit: str,
    started_at: str,
    non_author_review: bool,
    prereg_sha256: Optional[str],
    prereg_stage2_sha256: Optional[str],
) -> Dict[str, Any]:
    """The manifest of one phase, written before the first task."""
    if phase == "pilot":
        seeds: Sequence[int] = (PILOT_SEED,)
        indices: Sequence[int] = PILOT_INDICES
        arms: Sequence[str] = (A.ARM_N, A.ARM_X)
        arm_names = dict(A.ARM_NAMES)
        arm_order = {str(PILOT_SEED): list(ARM_ORDER[0])}
        expected_n_per_arm = len(PILOT_INDICES)
        user_version = MAIN_USER_VERSION
    elif phase == "main":
        seeds = MAIN_SEEDS
        indices = MAIN_INDICES
        arms = (A.ARM_N, A.ARM_X)
        arm_names = dict(A.ARM_NAMES)
        arm_order = {
            str(seed): list(ARM_ORDER[i % 2]) for i, seed in enumerate(MAIN_SEEDS)
        }
        expected_n_per_arm = len(MAIN_SEEDS) * len(MAIN_INDICES)
        user_version = MAIN_USER_VERSION
    else:
        seeds = E.EXPIRY_SEEDS
        indices = E.EXPIRY_INDICES
        arms = (A.ARM_C, A.ARM_E)
        arm_names = dict(A.EXPIRY_ARM_NAMES)
        arm_order = {
            str(seed): list(EXPIRY_ARM_ORDER[i % 2]) for i, seed in enumerate(E.EXPIRY_SEEDS)
        }
        expected_n_per_arm = len(E.EXPIRY_SEEDS) * len(E.EXPIRY_INDICES)
        user_version = MAIN_USER_VERSION
    schedule = [
        {
            "seed": int(seed),
            "index": int(index),
            "task_id": task_id_for(seed, index),
            "hold_ms": hold_ms_for(seed, index),
            "row_id": job_row_for(seed, index)[0],
            "row_payload": job_row_for(seed, index)[1],
            "contender_row_id": contender_row_for(seed, index)[0],
            "contender_row_payload": contender_row_for(seed, index)[1],
        }
        for seed in seeds
        for index in indices
    ]
    return {
        "phase": phase,
        "prereg_path": PREREG_PATH,
        "prereg_commit": PREREG_COMMIT,
        "prereg_sha256": prereg_sha256,
        "prereg_sha256_expected": PREREG_SHA256,
        "prereg_stage2_path": PREREG_STAGE2_PATH,
        "prereg_stage2_sha256": prereg_stage2_sha256,
        "prereg_stage2_sha256_expected": PREREG_STAGE2_SHA256,
        "runner_commit": runner_commit,
        "started_at": started_at,
        "non_author_review": bool(non_author_review),
        "seeds": [int(s) for s in seeds],
        "indices": [int(i) for i in indices],
        "arms": list(arms),
        "arm_names": arm_names,
        "arm_order": arm_order,
        "expected_n_per_arm": expected_n_per_arm,
        "schedule": schedule,
        "tool": {
            "id": TOOL_ID,
            "journal_mode": "DELETE (SQLite default rollback journal)",
            "deadline_ms": DEADLINE_MS,
            "hold_ms_schedule": list(HOLD_MS_SCHEDULE),
            "hold_ms_mapping": "H[stable_int(seed, index) % len(H)]",
            "initial_row": {"id": INITIAL_ROW[0], "payload": INITIAL_ROW[1]},
            "jobs_table_sql": "CREATE TABLE jobs(id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
            "contender_table_sql": "CREATE TABLE IF NOT EXISTS contender_log(id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
            "contender_insert_sql": "INSERT INTO contender_log(id, payload) VALUES (?, ?)",
            "user_version": user_version,
            "migration_sql": list(MIGRATION_SQL),
            "post_migration_schema": list(POST_MIGRATION_SCHEMA),
            "migrated_user_version": MIGRATED_USER_VERSION,
            "migration_after_index": E.EXPIRY_MIGRATION_AFTER_INDEX,
        },
        "policies": {
            "starting": dict(STARTING_POLICY_DICT),
            "starting_constructed": "Policy(backoff=False, base_backoff_ms=0, max_attempts=1, drop_stale_partials=False)",
            "candidate": dict(P.CANDIDATE_POLICY),
            "arm_N": dict(STARTING_POLICY_DICT),
            "arm_X": dict(P.CANDIDATE_POLICY),
            "arm_C": dict(P.CANDIDATE_POLICY),
            "arm_E": dict(P.CANDIDATE_POLICY),
        },
        "packets": P.frozen_packets(),
        "gate": {
            "name": "real_tool_pilot_gate",
            "definition": (
                "parse content with parse_recovery_params; when the parsed parameters are "
                "non-empty, build the policy with policy_from_params, install it and return "
                "an Absorption Result with status absorbed and a non-empty "
                "effect_summary.note; otherwise return rejected with a reason. No isolation "
                "and no regression check."
            ),
        },
        "accounting": {
            "convention": ACCOUNTING_CONVENTION,
            "accounted_messages": list(ACCOUNTED_MESSAGES),
            "gate_charge": GATE_CHARGE_RULE,
            "expiry_cleanup_separate": True,
            "provider_tokens": PROVIDER_TOKENS,
            "spend_cny": SPEND_CNY,
        },
        "caps": {
            "tokens": TOKEN_CAP,
            "spend_cny": SPEND_CAP_CNY,
            "attempts_per_arm": ATTEMPTS_CAP_PER_ARM,
            "wall_clock_s": WALL_CLOCK_CAP_S,
        },
        "bootstrap": {
            "b": A.BOOTSTRAP_B,
            "frozen": True,
            "cli_override": False,
            "seed_derivation": "stable_int('rtp-bootstrap', phase, 'shared-resamples')",
            "shared_resamples": True,
            "stratified_by": "seed",
        },
        "expiry_predicate": {
            "choice": E.EXPIRY_PREDICATE_CHOICE,
            "statement": E.EXPIRY_PREDICATE_STATEMENT,
            "tool": E.OPTION_B_TOOL,
            "convention": "tool-version/0",
        },
        "versions": sqlite_versions(),
    }


# ---------------------------------------------------------------------------
# One task
# ---------------------------------------------------------------------------


def _task_definition(seed: int, index: int) -> Dict[str, Any]:
    row_id, row_payload = job_row_for(seed, index)
    contender_id, contender_payload = contender_row_for(seed, index)
    return {
        "seed": int(seed),
        "index": int(index),
        "task_id": task_id_for(seed, index),
        "hold_ms": hold_ms_for(seed, index),
        "deadline_ms": DEADLINE_MS,
        "row_id": row_id,
        "row_payload": row_payload,
        "contender_row_id": contender_id,
        "contender_row_payload": contender_payload,
    }


def run_task_cell(
    *,
    phase: str,
    arm: str,
    seed: int,
    index: int,
    host: PilotHost,
    template_db: Path,
    work_dir: Path,
    retain_dir: Path,
    ledger: CostLedger,
    user_version: int = MAIN_USER_VERSION,
    cleanup: Optional[Any] = None,
    gate_tokens: int = 0,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Run one task cell and return its row record and its call records.

    ``gate_tokens`` is the gate work of the delivery charged to this task
    (pre-registration 7.2 and ``IMPLEMENTATION_CHOICES.md`` section 6): the
    delivery gate tokens are charged once, to the first task of the arm block
    that follows the delivery, and are zero for an arm that received no
    delivery.  The expiry-cleanup work of the expiry stream is kept separate
    in ``expiry_cleanup_tokens`` and is never part of the gate charge.
    """
    task = _task_definition(seed, index)
    db_path = work_dir / f"{task['task_id']}-{arm}.sqlite"
    copy_task_db(template_db, db_path)
    if user_version != MAIN_USER_VERSION:
        # The template of the expiry stream is already migrated after index
        # 1010; a fresh copy of a v1 template is migrated here instead.
        from .tool import migrate_to_v2

        if read_user_version(db_path) != int(user_version):
            migrate_to_v2(db_path)
    observed_version = read_user_version(db_path)
    if observed_version != int(user_version):  # pragma: no cover - defensive
        raise RuntimeError(
            f"task {task['task_id']} arm {arm}: user_version {observed_version} "
            f"does not match the registered version {user_version}"
        )

    cleanup_work = E.CleanupWork()
    if cleanup is not None:
        cleanup_work = cleanup(host, db_path) or E.CleanupWork()

    policy = host.policy
    accounting = host.account_task(task, policy, gate_tokens=int(gate_tokens))

    started = _now_ms()
    outcome, observed, retained = run_one_task(
        db_path,
        (task["row_id"], task["row_payload"]),
        policy,
        hold_ms=task["hold_ms"],
        contender_row=(task["contender_row_id"], task["contender_row_payload"]),
        deadline_ms=task["deadline_ms"],
        retain_dir=retain_dir,
        retain_name=f"{task['task_id']}-{arm}.sqlite",
    )
    wall_ms = _now_ms() - started

    row: Dict[str, Any] = {
        "phase": phase,
        "arm": arm,
        "arm_name": A.ARM_NAMES.get(arm, A.EXPIRY_ARM_NAMES.get(arm, arm)),
        "seed": task["seed"],
        "index": task["index"],
        "task_id": task["task_id"],
        "tool": TOOL_ID,
        "hold_ms": task["hold_ms"],
        "deadline_ms": task["deadline_ms"],
        "row_id": task["row_id"],
        "row_payload": task["row_payload"],
        "start_policy": dict(STARTING_POLICY_DICT),
        "policy": policy_dict(policy),
        "policy_label": policy_label(policy),
        "success": int(observed.success),
        "harm": int(observed.harm),
        "state": observed.state,
        "jobs_rows": observed.jobs_rows,
        "contender_rows": observed.contender_rows,
        "integrity_check": observed.integrity_check,
        "user_version": observed.user_version,
        "attempts": outcome.attempts_used,
        "lock_errors": outcome.lock_errors,
        "error_messages": outcome.error_messages,
        "reason": outcome.reason,
        "wall_ms": round(wall_ms, 3),
        "time_to_success_ms": (
            None if outcome.time_to_success_ms is None else round(outcome.time_to_success_ms, 3)
        ),
        "tokens": accounting.total,
        "accounting": accounting.as_dict(),
        "gate_tokens_charged": int(accounting.gate),
        "retained_db": retained,
        "expiry_cleanup_tokens": int(cleanup_work.tokens),
        "expiry_cleanup_wall_ms": round(cleanup_work.wall_ms, 3),
        "expiry_checks": int(cleanup_work.checks),
        "expired_entries_removed": int(cleanup_work.removed),
        "stale_packet_uses": 0,
        "expiry_cleanup": cleanup_work.as_dict(),
    }
    calls: List[Dict[str, Any]] = []
    for attempt in outcome.attempts:
        calls.append(
            {
                "phase": phase,
                "arm": arm,
                "seed": task["seed"],
                "index": task["index"],
                "task_id": task["task_id"],
                "kind": "sqlite_attempt",
                "attempt": attempt.attempt,
                "ok": attempt.ok,
                "error": attempt.error,
                "wait_ms": attempt.wait_ms,
                "duration_ms": round(attempt.duration_ms, 3),
                "started_ms": round(attempt.started_ms, 3),
                "connection_reopened": attempt.connection_reopened,
                "policy": policy_dict(policy),
            }
        )
    calls.append(
        {
            "phase": phase,
            "arm": arm,
            "seed": task["seed"],
            "index": task["index"],
            "task_id": task["task_id"],
            "kind": "host_accounting",
            "tokens": accounting.total,
            "accounting": accounting.as_dict(),
            "provider_tokens": PROVIDER_TOKENS,
            "spend_cny": SPEND_CNY,
        }
    )
    ledger.add_tokens(accounting.total)
    ledger.add_attempts(arm, outcome.attempts_used)
    return row, calls


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------


def _template_db(work_dir: Path, user_version: int = MAIN_USER_VERSION) -> Path:
    path = work_dir / "template.sqlite"
    create_task_db(path, user_version=user_version)
    return path


def _run_arm_block(
    *,
    phase: str,
    arm: str,
    seeds: Sequence[int],
    indices: Sequence[int],
    host: PilotHost,
    template_db: Path,
    work_dir: Path,
    retain_dir: Path,
    ledger: CostLedger,
    rows: List[Dict[str, Any]],
    calls: List[Dict[str, Any]],
    started_monotonic: float,
    wall_clock_cap: bool,
    cleanup: Optional[Any] = None,
    user_version_for: Optional[Any] = None,
    attempts_cap: Optional[int] = None,
    wall_clock_cap_s: Optional[float] = None,
    gate_tokens: int = 0,
) -> Optional[str]:
    """Run one arm's task block; return the cap stop reason when it stops.

    ``gate_tokens`` is the gate work of the delivery that precedes this arm
    block.  It is charged to the host accounting ``T_i`` of the first task of
    the block, once, and is zero for an arm that received no delivery
    (``IMPLEMENTATION_CHOICES.md`` section 6).  A block that runs no task
    charges nothing: the gate work is never dropped into another arm.
    """
    pending_gate_tokens = int(gate_tokens)
    for seed in seeds:
        for index in indices:
            reason = ledger.cap_reached(
                arm=arm,
                wall_clock_s=(time.monotonic() - started_monotonic) if wall_clock_cap else None,
                attempts_cap=attempts_cap,
                wall_clock_cap_s=wall_clock_cap_s,
            )
            if reason is not None:
                return reason
            version = user_version_for(index) if user_version_for else MAIN_USER_VERSION
            row, cell_calls = run_task_cell(
                phase=phase,
                arm=arm,
                seed=seed,
                index=index,
                host=host,
                template_db=template_db,
                work_dir=work_dir,
                retain_dir=retain_dir,
                ledger=ledger,
                user_version=version,
                cleanup=cleanup,
                gate_tokens=pending_gate_tokens,
            )
            pending_gate_tokens = 0
            rows.append(row)
            calls.extend(cell_calls)
    return None


def run_phase(
    phase: str,
    out_dir: Path,
    *,
    runner_commit: Optional[str] = None,
    non_author_review: bool = False,
    token_cap: int = TOKEN_CAP,
    attempts_cap_per_arm: int = ATTEMPTS_CAP_PER_ARM,
    wall_clock_cap_s: int = WALL_CLOCK_CAP_S,
) -> Dict[str, Any]:
    """Run one phase and write the section 13 record files into ``out_dir``.

    ``B = 2000`` is frozen (pre-registration 7): the number of bootstrap
    resamples is not a parameter of the runner and has no CLI override.
    """
    if phase not in PHASES:
        raise ValueError(f"unknown phase {phase!r}")
    b = A.BOOTSTRAP_B
    out_dir = Path(out_dir)
    # Refuse before anything is written and before the first task runs: the
    # record files of a phase are written fresh, never appended, so a re-run
    # into the same --out would replace the earlier records.
    check_phase_outputs_are_fresh(phase, out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    started_at = _now()
    started_monotonic = time.monotonic()
    commit = runner_commit or git_commit()
    prereg_sha = _sha256_file(Path(PREREG_PATH))
    prereg_stage2_sha = _sha256_file(Path(PREREG_STAGE2_PATH))
    manifest = build_manifest(
        phase,
        runner_commit=commit,
        started_at=started_at,
        non_author_review=non_author_review,
        prereg_sha256=prereg_sha,
        prereg_stage2_sha256=prereg_stage2_sha,
    )
    manifest["caps"]["attempts_per_arm"] = int(attempts_cap_per_arm)
    manifest["caps"]["wall_clock_s"] = int(wall_clock_cap_s)
    manifest["caps"]["tokens"] = int(token_cap)
    _write_text(
        out_dir / manifest_name(phase),
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
    )

    ledger = CostLedger(out_dir / LEDGER_NAME, token_cap=token_cap)
    if phase not in ledger.phases:
        ledger.phases.append(phase)
    ledger.save()

    rows: List[Dict[str, Any]] = []
    calls: List[Dict[str, Any]] = []
    absorptions: List[Dict[str, Any]] = []
    stop_reason: Optional[str] = None
    migration: Optional[Dict[str, Any]] = None

    with tempfile.TemporaryDirectory(prefix="rtp-work-") as tmp:
        work_dir = Path(tmp)
        retain_dir = out_dir / "retained"
        template = _template_db(work_dir)

        if phase in ("pilot", "main"):
            seeds = (PILOT_SEED,) if phase == "pilot" else MAIN_SEEDS
            indices = PILOT_INDICES if phase == "pilot" else MAIN_INDICES
            for position, seed in enumerate(seeds):
                order = ARM_ORDER[position % 2]
                for arm in order:
                    if stop_reason is not None:
                        break
                    host = PilotHost(arm=arm)
                    receiver = ReceiverPeer(host)
                    receiver.start()
                    try:
                        if arm == A.ARM_X:
                            record = deliver_packet(
                                receiver,
                                P.PACKET_V1,
                                P.PACKET_V1_SHA256,
                                len(P.PACKET_V1_BYTES),
                                phase=phase,
                                arm=arm,
                            )
                            absorptions.append(record.as_dict())
                            # The gate work of the delivery is charged to the
                            # host accounting T_i of the X arm, once, on the
                            # first task of the arm block after the delivery.
                            gate_tokens = int(record.gate_tokens)
                        else:
                            absorptions.append(no_delivery_record(phase, arm))
                            gate_tokens = 0
                        stop_reason = _run_arm_block(
                            phase=phase,
                            arm=arm,
                            seeds=(seed,),
                            indices=indices,
                            host=host,
                            template_db=template,
                            work_dir=work_dir,
                            retain_dir=retain_dir,
                            ledger=ledger,
                            rows=rows,
                            calls=calls,
                            started_monotonic=started_monotonic,
                            wall_clock_cap=True,
                            attempts_cap=attempts_cap_per_arm,
                            wall_clock_cap_s=wall_clock_cap_s,
                            gate_tokens=gate_tokens,
                        )
                    finally:
                        receiver.stop()
                if stop_reason is not None:
                    break
        else:
            # The expiry stream runs the version timeline once per seed: the
            # v1 packet is delivered before index 1001, the real migration runs
            # after index 1010 and the same sender delivers the v2 packet
            # before index 1011.  Both arms of a seed share that timeline and
            # the same packet feed; the arm order alternates per seed.
            for position, seed in enumerate(E.EXPIRY_SEEDS):
                order = EXPIRY_ARM_ORDER[position % 2]
                seed_template = _template_db(work_dir / f"seed-{seed}", MAIN_USER_VERSION)
                migrated = False
                for arm in order:
                    if stop_reason is not None:
                        break
                    host = PilotHost(arm=arm)
                    receiver = ReceiverPeer(host)
                    receiver.start()
                    # Each arm starts from its own v1 template, so the v1
                    # indices of the second arm of a seed still run on v1.
                    arm_template = _template_db(
                        work_dir / f"seed-{seed}-{arm}", MAIN_USER_VERSION
                    )
                    try:
                        record = deliver_packet(
                            receiver,
                            P.PACKET_V1,
                            P.PACKET_V1_SHA256,
                            len(P.PACKET_V1_BYTES),
                            phase=phase,
                            arm=arm,
                        )
                        absorptions.append(record.as_dict())
                        cleanup = E.cleanup_on if arm == A.ARM_E else E.cleanup_off
                        # The gate work of the v1 delivery is charged once, to
                        # the first task of this arm block; the v2 delivery
                        # after the migration is charged the same way.
                        pending_gate_tokens = int(record.gate_tokens)
                        for index in E.EXPIRY_INDICES:
                            reason = ledger.cap_reached(
                                arm=arm,
                                wall_clock_s=time.monotonic() - started_monotonic,
                                attempts_cap=attempts_cap_per_arm,
                                wall_clock_cap_s=wall_clock_cap_s,
                            )
                            if reason is not None:
                                stop_reason = reason
                                break
                            if index == E.EXPIRY_MIGRATION_AFTER_INDEX + 1:
                                migration = E.migrate_stream_db(arm_template)
                                migrated = True
                                record_v2 = deliver_packet(
                                    receiver,
                                    P.PACKET_V2,
                                    P.PACKET_V2_SHA256,
                                    len(P.PACKET_V2_BYTES),
                                    phase=phase,
                                    arm=arm,
                                )
                                absorptions.append(record_v2.as_dict())
                                pending_gate_tokens += int(record_v2.gate_tokens)
                            row, cell_calls = run_task_cell(
                                phase=phase,
                                arm=arm,
                                seed=seed,
                                index=index,
                                host=host,
                                template_db=arm_template,
                                work_dir=work_dir,
                                retain_dir=retain_dir,
                                ledger=ledger,
                                user_version=E.version_for_index(index),
                                cleanup=cleanup,
                                gate_tokens=pending_gate_tokens,
                            )
                            pending_gate_tokens = 0
                            label = E.observed_version_label(row["user_version"])
                            row["stale_packet_uses"] = E.stale_packet_uses(host, label)
                            rows.append(row)
                            calls.extend(cell_calls)
                    finally:
                        receiver.stop()
                if stop_reason is not None:
                    break

    ledger.save()
    missing_records: List[str] = []
    for name, records in (
        (f"rows-{phase}.jsonl", rows),
        (f"calls-{phase}.jsonl", calls),
        (f"absorptions-{phase}.jsonl", absorptions),
    ):
        try:
            _write_jsonl(out_dir / name, records)
        except OSError as exc:  # pragma: no cover - defensive
            missing_records.append(f"{name}: {exc}")
    if missing_records:
        # A runner that cannot write the full set of records stops and is
        # reported as a missing-record deviation (pre-registration 13).
        raise RuntimeError(
            "missing-record deviation: " + "; ".join(missing_records)
        )

    packet_hashes = {
        P.PACKET_V1_ID: P.PACKET_V1_SHA256,
        P.PACKET_V2_ID: P.PACKET_V2_SHA256,
    }
    if phase in ("pilot", "main"):
        expected_cells = [
            (seed, index)
            for seed in ((PILOT_SEED,) if phase == "pilot" else MAIN_SEEDS)
            for index in (PILOT_INDICES if phase == "pilot" else MAIN_INDICES)
        ]
        analysis = A.analyse_main(
            rows,
            absorptions,
            phase=phase,
            packet_hashes=packet_hashes,
            expected_cells=expected_cells,
            expected_n_per_arm=manifest["expected_n_per_arm"],
            b=b,
            min_lock_error_tasks=(
                PILOT_V1_MIN_LOCK_ERROR_TASKS if phase == "pilot" else A.V1_MIN_LOCK_ERROR_TASKS
            ),
            min_lock_error_tasks_per_seed=(
                PILOT_V1_MIN_LOCK_ERROR_TASKS_PER_SEED
                if phase == "pilot"
                else A.V1_MIN_LOCK_ERROR_TASKS_PER_SEED
            ),
        )
    else:
        analysis = A.analyse_expiry(rows, phase=phase, b=b)
        analysis["migration"] = migration

    summary = {
        "phase": phase,
        "manifest": manifest,
        "analysis": analysis,
        "ledger": ledger.as_dict(),
        "stopped": stop_reason,
        "stop_reason": stop_reason,
        "completed_at": _now(),
        "n_rows": len(rows),
        "n_calls": len(calls),
        "n_absorptions": len(absorptions),
        "missing_records": missing_records,
    }
    _write_text(
        out_dir / f"summary-{phase}.json",
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
    )
    from .report import report_markdown

    _write_text(out_dir / f"RESULTS-{phase}.md", report_markdown(summary))
    return summary


def build_parser() -> argparse.ArgumentParser:
    """The CLI of the runner.

    ``B = 2000`` is frozen (pre-registration 7) and there is no CLI override
    for it: the number of bootstrap resamples is not a run-time choice.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=list(PHASES), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runner-commit", default=None)
    parser.add_argument("--non-author-review", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = run_phase(
            args.phase,
            args.out,
            runner_commit=args.runner_commit,
            non_author_review=args.non_author_review,
        )
    except FileExistsError as exc:
        # A phase never overwrites its own earlier records: the CLI reports the
        # refusal and exits non-zero without touching any existing file.
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "phase": summary["phase"],
                "completed_at": summary["completed_at"],
                "n_rows": summary["n_rows"],
                "stopped": summary["stopped"],
            }
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - live command
    raise SystemExit(main())
