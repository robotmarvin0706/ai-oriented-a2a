"""Local SQLite store and append-only audit log for the reference host.

One SQLite database per state directory (``<state_dir>/host.db``), opened in
WAL mode. Every write runs inside one transaction, so a crash leaves either
the old or the new state and never a half-applied delta. The database
survives a process restart: quarantined packets, active deltas, per-scope
policies and the audit log are all read back from disk.

Tables
------

``packets``
    ``packet_id`` (PRIMARY KEY), ``packet_json``, ``sha256``, ``received_at``,
    ``reply_sent_json``, ``provenance``, ``state`` (``quarantined``,
    ``absorbed``, ``rejected_local``), ``local_reason``, ``updated_at``.

``policies``
    ``scope`` (PRIMARY KEY), ``policy_json``, ``updated_at``. A scope with no
    row uses the baseline :class:`reference_host.checks.RecoveryPolicy`.

``deltas``
    ``delta_id`` (PRIMARY KEY), ``packet_id``, ``packet_sha256``,
    ``applied_at``, ``scope``, ``rollback_token``, ``policy_before_json``,
    ``policy_after_json``, ``status`` (``applied_pending_check``, ``active``,
    ``check_failed_rolled_back``, ``rolled_back``), ``rollback_reason``,
    ``rolled_back_at``, ``restored_verified``, ``check_record_json``,
    ``parsed_params_json``. ``parsed_params_json`` holds the recovery
    parameters this delta's own packet stated (what ``absorb`` got from
    ``parse_recovery_params``), so a rollback can replay the remaining active
    deltas from the scope baseline instead of trusting a saved
    ``policy_after``. A database created before that column existed is
    migrated in place with ``ALTER TABLE ADD COLUMN``; legacy rows keep NULL
    and the gate derives their parameters from the stored packet.

``audit_log``
    Append-only: ``id`` INTEGER PRIMARY KEY AUTOINCREMENT, ``event``,
    ``packet_id``, ``delta_id``, ``timestamp``, ``actor`` (always ``local``),
    ``reason``, ``check_record_json``. Allowed events: ``quarantined``,
    ``applied_pending_check``, ``absorbed``, ``check_failed_rolled_back``,
    ``rolled_back``, ``rejected_local``.

Invariants enforced here
------------------------

* No two ``active`` deltas for the same ``packet_id`` (a partial unique index
  plus an explicit check that raises :class:`StoreError`).
* ``audit_log`` rows are never updated or deleted; the store exposes no
  method that would do either.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .checks import RecoveryPolicy, baseline_policy

DB_NAME = "host.db"

PACKET_STATES = ("quarantined", "absorbed", "rejected_local")
DELTA_STATES = (
    "applied_pending_check",
    "active",
    "check_failed_rolled_back",
    "rolled_back",
)
AUDIT_EVENTS = (
    "quarantined",
    "applied_pending_check",
    "absorbed",
    "check_failed_rolled_back",
    "rolled_back",
    "rejected_local",
)

# Audit reason recorded when a packet that is already absorbed (or that has an
# active delta) is delivered again. The stored row is left untouched.
DUPLICATE_DELIVERY_REASON = (
    "duplicate delivery ignored; packet already absorbed"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS packets (
    packet_id TEXT PRIMARY KEY,
    packet_json TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    received_at TEXT NOT NULL,
    reply_sent_json TEXT,
    provenance TEXT,
    state TEXT NOT NULL,
    local_reason TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS policies (
    scope TEXT PRIMARY KEY,
    policy_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deltas (
    delta_id TEXT PRIMARY KEY,
    packet_id TEXT NOT NULL,
    packet_sha256 TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    scope TEXT NOT NULL,
    rollback_token TEXT NOT NULL,
    policy_before_json TEXT NOT NULL,
    policy_after_json TEXT NOT NULL,
    status TEXT NOT NULL,
    rollback_reason TEXT,
    rolled_back_at TEXT,
    restored_verified INTEGER,
    check_record_json TEXT,
    parsed_params_json TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event TEXT NOT NULL,
    packet_id TEXT,
    delta_id TEXT,
    timestamp TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'local',
    reason TEXT,
    check_record_json TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS deltas_one_active_per_packet
    ON deltas (packet_id) WHERE status = 'active';

CREATE INDEX IF NOT EXISTS deltas_by_scope ON deltas (scope, applied_at);
CREATE INDEX IF NOT EXISTS audit_by_packet ON audit_log (packet_id);
"""

# Columns added after the first release. A database created by an older build
# gets them with ``ALTER TABLE ADD COLUMN`` when it is opened.
_ADDED_COLUMNS = (
    ("deltas", "parsed_params_json", "TEXT"),
)


class StoreError(RuntimeError):
    """Raised when a store invariant would be violated."""


def now_iso() -> str:
    """UTC timestamp with millisecond precision, sortable as text."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".%03dZ" % (
        int((time.time() % 1) * 1000)
    )


def sha256_of(packet: Any) -> str:
    """sha256 over the canonical JSON of a packet."""
    text = json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _loads(text: Optional[str]) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


class HostStore:
    """SQLite-backed local state for the reference host."""

    def __init__(self, state_dir: Any) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state_dir / DB_NAME
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Add columns that a database created by an older build lacks.

        ``CREATE TABLE IF NOT EXISTS`` leaves an existing table alone, so a
        column added later has to be added with ``ALTER TABLE ADD COLUMN``.
        Existing rows keep NULL in the new column.
        """
        for table, column, decl in _ADDED_COLUMNS:
            if not self._has_column(table, column):
                self._conn.execute(
                    "ALTER TABLE %s ADD COLUMN %s %s" % (table, column, decl)
                )

    def _has_column(self, table: str, column: str) -> bool:
        rows = self._conn.execute("PRAGMA table_info(%s)" % (table,)).fetchall()
        return any(row["name"] == column for row in rows)

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover - already closed
                pass

    def __enter__(self) -> "HostStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- packets -----------------------------------------------------------

    def put_packet(
        self,
        packet: Dict[str, Any],
        *,
        reply_sent: Optional[Dict[str, Any]] = None,
        provenance: Optional[str] = None,
        state: str = "quarantined",
        local_reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Insert or refresh a packet row and append a ``quarantined`` event.

        A packet that is already stored keeps its row (the first receipt wins
        for ``received_at``); the state is refreshed to ``state``.

        A packet that is already ``absorbed``, or that has an ``active``
        delta, is never refreshed: a re-delivery of the same ``packet_id``
        leaves the stored row (packet, sha256, reply, provenance, state and
        local reason) exactly as it is, so a duplicate delivery cannot undo an
        absorption. The duplicate is noted in the audit log and the stored row
        is returned unchanged.
        """
        if state not in PACKET_STATES:
            raise StoreError("unknown packet state: %r" % (state,))
        packet_id = packet.get("id")
        if not (isinstance(packet_id, str) and packet_id.strip()):
            raise StoreError("packet has no usable id")
        stamp = now_iso()
        digest = sha256_of(packet)
        with self._lock:
            with self._conn:
                existing = self._conn.execute(
                    "SELECT packet_id, state FROM packets WHERE packet_id = ?",
                    (packet_id,),
                ).fetchone()
                if existing is None:
                    self._conn.execute(
                        "INSERT INTO packets (packet_id, packet_json, sha256, received_at,"
                        " reply_sent_json, provenance, state, local_reason, updated_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            packet_id,
                            _dumps(packet),
                            digest,
                            stamp,
                            _dumps(reply_sent) if reply_sent is not None else None,
                            provenance,
                            state,
                            local_reason,
                            stamp,
                        ),
                    )
                    self._append_audit(
                        "quarantined",
                        packet_id=packet_id,
                        delta_id=None,
                        reason=local_reason or "stored in local quarantine; not absorbed",
                        check_record=None,
                        timestamp=stamp,
                    )
                elif existing["state"] == "absorbed" or self._has_active_delta(
                    packet_id
                ):
                    # Duplicate delivery of an absorbed packet: keep the row.
                    self._append_audit(
                        "quarantined",
                        packet_id=packet_id,
                        delta_id=None,
                        reason=DUPLICATE_DELIVERY_REASON,
                        check_record=None,
                        timestamp=stamp,
                    )
                else:
                    self._conn.execute(
                        "UPDATE packets SET packet_json = ?, sha256 = ?, reply_sent_json = ?,"
                        " provenance = ?, state = ?, local_reason = ?, updated_at = ?"
                        " WHERE packet_id = ?",
                        (
                            _dumps(packet),
                            digest,
                            _dumps(reply_sent) if reply_sent is not None else None,
                            provenance,
                            state,
                            local_reason,
                            stamp,
                            packet_id,
                        ),
                    )
                    self._append_audit(
                        "quarantined",
                        packet_id=packet_id,
                        delta_id=None,
                        reason=local_reason or "stored in local quarantine; not absorbed",
                        check_record=None,
                        timestamp=stamp,
                    )
        return self.get_packet(packet_id) or {}

    def _has_active_delta(self, packet_id: str) -> bool:
        row = self._conn.execute(
            "SELECT delta_id FROM deltas WHERE packet_id = ? AND status = 'active'",
            (packet_id,),
        ).fetchone()
        return row is not None

    def get_packet(self, packet_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM packets WHERE packet_id = ?", (packet_id,)
            ).fetchone()
        return _packet_row(row) if row is not None else None

    def list_packets(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM packets ORDER BY received_at, packet_id"
            ).fetchall()
        return [_packet_row(row) for row in rows]

    def set_packet_state(
        self, packet_id: str, state: str, local_reason: Optional[str] = None
    ) -> None:
        if state not in PACKET_STATES:
            raise StoreError("unknown packet state: %r" % (state,))
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "UPDATE packets SET state = ?, local_reason = ?, updated_at = ?"
                    " WHERE packet_id = ?",
                    (state, local_reason, now_iso(), packet_id),
                )

    # -- policies ----------------------------------------------------------

    def get_policy(self, scope: str) -> RecoveryPolicy:
        with self._lock:
            row = self._conn.execute(
                "SELECT policy_json FROM policies WHERE scope = ?", (scope,)
            ).fetchone()
        if row is None:
            return baseline_policy()
        return RecoveryPolicy.from_dict(_loads(row["policy_json"]))

    def set_policy(self, scope: str, policy: RecoveryPolicy) -> None:
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO policies (scope, policy_json, updated_at) VALUES (?, ?, ?)"
                    " ON CONFLICT(scope) DO UPDATE SET policy_json = excluded.policy_json,"
                    " updated_at = excluded.updated_at",
                    (scope, _dumps(policy.to_dict()), now_iso()),
                )

    def list_policies(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT scope, policy_json, updated_at FROM policies ORDER BY scope"
            ).fetchall()
        return [
            {
                "scope": row["scope"],
                "policy": _loads(row["policy_json"]),
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    # -- deltas ------------------------------------------------------------

    def create_delta(
        self,
        *,
        delta_id: str,
        packet_id: str,
        packet_sha256: str,
        scope: str,
        rollback_token: str,
        policy_before: RecoveryPolicy,
        policy_after: RecoveryPolicy,
        status: str = "applied_pending_check",
        check_record: Optional[Dict[str, Any]] = None,
        parsed_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if status not in DELTA_STATES:
            raise StoreError("unknown delta status: %r" % (status,))
        stamp = now_iso()
        with self._lock:
            with self._conn:
                if status == "active":
                    self._assert_no_active_delta(packet_id)
                self._conn.execute(
                    "INSERT INTO deltas (delta_id, packet_id, packet_sha256, applied_at,"
                    " scope, rollback_token, policy_before_json, policy_after_json, status,"
                    " rollback_reason, rolled_back_at, restored_verified, check_record_json,"
                    " parsed_params_json)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?)",
                    (
                        delta_id,
                        packet_id,
                        packet_sha256,
                        stamp,
                        scope,
                        rollback_token,
                        _dumps(policy_before.to_dict()),
                        _dumps(policy_after.to_dict()),
                        status,
                        _dumps(check_record) if check_record is not None else None,
                        _dumps(parsed_params) if parsed_params is not None else None,
                    ),
                )
        return self.get_delta(delta_id) or {}

    def _assert_no_active_delta(self, packet_id: str) -> None:
        row = self._conn.execute(
            "SELECT delta_id FROM deltas WHERE packet_id = ? AND status = 'active'",
            (packet_id,),
        ).fetchone()
        if row is not None:
            raise StoreError(
                "packet_id %s already has an active delta: %s"
                % (packet_id, row["delta_id"])
            )

    def get_delta(self, delta_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT rowid AS rowid, * FROM deltas WHERE delta_id = ?",
                (delta_id,),
            ).fetchone()
        return _delta_row(row) if row is not None else None

    def list_deltas(self, scope: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if scope is None:
                rows = self._conn.execute(
                    "SELECT rowid AS rowid, * FROM deltas"
                    " ORDER BY applied_at, rowid, delta_id"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT rowid AS rowid, * FROM deltas WHERE scope = ?"
                    " ORDER BY applied_at, rowid, delta_id",
                    (scope,),
                ).fetchall()
        return [_delta_row(row) for row in rows]

    def active_deltas(self, scope: Optional[str] = None) -> List[Dict[str, Any]]:
        return [d for d in self.list_deltas(scope) if d["status"] == "active"]

    def active_delta_for_packet(self, packet_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT rowid AS rowid, * FROM deltas"
                " WHERE packet_id = ? AND status = 'active'",
                (packet_id,),
            ).fetchone()
        return _delta_row(row) if row is not None else None

    def set_delta_status(
        self,
        delta_id: str,
        status: str,
        *,
        rollback_reason: Optional[str] = None,
        rolled_back_at: Optional[str] = None,
        restored_verified: Optional[bool] = None,
        check_record: Optional[Dict[str, Any]] = None,
    ) -> None:
        if status not in DELTA_STATES:
            raise StoreError("unknown delta status: %r" % (status,))
        with self._lock:
            with self._conn:
                row = self._conn.execute(
                    "SELECT packet_id FROM deltas WHERE delta_id = ?", (delta_id,)
                ).fetchone()
                if row is None:
                    raise StoreError("unknown delta_id: %s" % (delta_id,))
                if status == "active":
                    self._assert_no_active_delta(row["packet_id"])
                self._conn.execute(
                    "UPDATE deltas SET status = ?, rollback_reason = COALESCE(?, rollback_reason),"
                    " rolled_back_at = COALESCE(?, rolled_back_at),"
                    " restored_verified = COALESCE(?, restored_verified),"
                    " check_record_json = COALESCE(?, check_record_json)"
                    " WHERE delta_id = ?",
                    (
                        status,
                        rollback_reason,
                        rolled_back_at,
                        None if restored_verified is None else int(bool(restored_verified)),
                        _dumps(check_record) if check_record is not None else None,
                        delta_id,
                    ),
                )

    # -- audit log ---------------------------------------------------------

    def _append_audit(
        self,
        event: str,
        *,
        packet_id: Optional[str],
        delta_id: Optional[str],
        reason: Optional[str],
        check_record: Optional[Dict[str, Any]],
        timestamp: Optional[str] = None,
    ) -> None:
        if event not in AUDIT_EVENTS:
            raise StoreError("unknown audit event: %r" % (event,))
        self._conn.execute(
            "INSERT INTO audit_log (event, packet_id, delta_id, timestamp, actor, reason,"
            " check_record_json) VALUES (?, ?, ?, ?, 'local', ?, ?)",
            (
                event,
                packet_id,
                delta_id,
                timestamp or now_iso(),
                reason,
                _dumps(check_record) if check_record is not None else None,
            ),
        )

    def append_audit(
        self,
        event: str,
        *,
        packet_id: Optional[str] = None,
        delta_id: Optional[str] = None,
        reason: Optional[str] = None,
        check_record: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._lock:
            with self._conn:
                self._append_audit(
                    event,
                    packet_id=packet_id,
                    delta_id=delta_id,
                    reason=reason,
                    check_record=check_record,
                )

    def audit_log(self, packet_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if packet_id is None:
                rows = self._conn.execute(
                    "SELECT * FROM audit_log ORDER BY id"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM audit_log WHERE packet_id = ? ORDER BY id",
                    (packet_id,),
                ).fetchall()
        return [
            {
                "id": row["id"],
                "event": row["event"],
                "packet_id": row["packet_id"],
                "delta_id": row["delta_id"],
                "timestamp": row["timestamp"],
                "actor": row["actor"],
                "reason": row["reason"],
                "check_record": _loads(row["check_record_json"]),
            }
            for row in rows
        ]

    # -- reporting ---------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        packets = self.list_packets()
        deltas = self.list_deltas()
        return {
            "state_dir": str(self.state_dir),
            "db_path": str(self.db_path),
            "packets": {
                "total": len(packets),
                "by_state": _count_by(packets, "state"),
            },
            "deltas": {
                "total": len(deltas),
                "by_status": _count_by(deltas, "status"),
                "active": [
                    {
                        "delta_id": d["delta_id"],
                        "packet_id": d["packet_id"],
                        "scope": d["scope"],
                        "applied_at": d["applied_at"],
                    }
                    for d in deltas
                    if d["status"] == "active"
                ],
            },
            "policies": self.list_policies(),
            "audit_events": len(self.audit_log()),
        }


def _count_by(rows: Iterable[Dict[str, Any]], key: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in rows:
        value = str(row.get(key))
        counts[value] = counts.get(value, 0) + 1
    return counts


def _packet_row(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "packet_id": row["packet_id"],
        "packet": _loads(row["packet_json"]),
        "sha256": row["sha256"],
        "received_at": row["received_at"],
        "reply_sent": _loads(row["reply_sent_json"]),
        "provenance": row["provenance"],
        "state": row["state"],
        "local_reason": row["local_reason"],
        "updated_at": row["updated_at"],
    }


def _delta_row(row: sqlite3.Row) -> Dict[str, Any]:
    verified = row["restored_verified"]
    keys = row.keys()
    return {
        # Insertion order, used as the tie-break when two deltas share an
        # applied_at timestamp. Absent when the row was selected without it.
        "rowid": row["rowid"] if "rowid" in keys else None,
        "delta_id": row["delta_id"],
        "packet_id": row["packet_id"],
        "packet_sha256": row["packet_sha256"],
        "applied_at": row["applied_at"],
        "scope": row["scope"],
        "rollback_token": row["rollback_token"],
        "policy_before": _loads(row["policy_before_json"]),
        "policy_after": _loads(row["policy_after_json"]),
        "status": row["status"],
        "rollback_reason": row["rollback_reason"],
        "rolled_back_at": row["rolled_back_at"],
        "restored_verified": None if verified is None else bool(verified),
        "check_record": _loads(row["check_record_json"]),
        "parsed_params": _loads(row["parsed_params_json"]),
    }


__all__ = [
    "AUDIT_EVENTS",
    "DB_NAME",
    "DELTA_STATES",
    "DUPLICATE_DELIVERY_REASON",
    "HostStore",
    "PACKET_STATES",
    "StoreError",
    "now_iso",
    "sha256_of",
]
