"""The expiry-cleanup control stream (pre-registration 11).

The stream has its own seeds (``8101, 8103, 8109, 8111``) and its own index
range (``1001..1020``), disjoint from the main contrast, and its own phase
name.  It is not pooled with the main stream.

- indices ``1001..1010`` run on tool version ``v1`` (``PRAGMA user_version = 1``);
- after index ``1010`` the implementation performs a real schema migration and
  checks ``PRAGMA user_version = 2``;
- indices ``1011..1020`` run on ``v2``;
- before the migration the receiver holds the v1 packet; after it the same
  sender delivers the v2 packet.  Both arms use the newest received packet, so
  expiry handling does not change the active policy in this control.

Arm C (``expiry_cleanup_off``) never reads or evaluates ``expiry`` and never
deletes a stored packet.  Arm E (``expiry_cleanup_on``) reads
``PRAGMA user_version`` before every task, evaluates the ``tool-version/0``
predicate on every stored packet, deletes expired entries and logs the work.

**Option B (maintainer decision).**  Only inside this experiment directory the
evaluation of the ``tool-version/0`` predicate is extended to
``expiry.tool == "sqlite_write_lock"``: a packet is expired when the observed
``PRAGMA user_version`` label differs from ``tool_version_neq``; the object
grammar is otherwise the same as ``ai_oriented_a2a.expiry``.  This is an
experiment-internal extension and does not change the specification: ``SPEC.md``
defines ``tool-version/0`` only for ``web_search``, and ``SPEC.md``, ``schema/``
and ``ai_oriented_a2a/expiry.py`` are not modified.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ai_oriented_a2a.expiry import EXPIRY_CONVENTION
from experiments.timeout_recovery.host import approx_tokens

from .host import PilotHost, StoredPacket
from .tool import (
    MAIN_USER_VERSION,
    MIGRATED_USER_VERSION,
    TOOL_ID,
    migrate_to_v2,
    read_user_version,
)

#: The phase name of the expiry stream (its own phase, never pooled with main).
EXPIRY_PHASE = "expiry"

#: The seeds of the expiry stream (pre-registration 11).
EXPIRY_SEEDS: Tuple[int, ...] = (8101, 8103, 8109, 8111)

#: The index range of the expiry stream.
EXPIRY_INDICES: Tuple[int, ...] = tuple(range(1001, 1021))

#: The last index that runs on tool version v1.
EXPIRY_MIGRATION_AFTER_INDEX = 1010

#: The tool string the Option B extension evaluates.
OPTION_B_TOOL = TOOL_ID

#: The expiry predicate choice recorded in the manifest and the report.
EXPIRY_PREDICATE_CHOICE = "option_b"
EXPIRY_PREDICATE_STATEMENT = (
    "Option B: only inside experiments/real_tool_pilot/ the evaluation of the "
    "tool-version/0 predicate is extended to expiry.tool == \"sqlite_write_lock\" "
    "(expired when the observed PRAGMA user_version label differs from "
    "tool_version_neq; same object grammar otherwise). This is an "
    "experiment-internal extension and does not change the specification: SPEC.md "
    "defines tool-version/0 only for web_search, and SPEC.md, schema/ and "
    "ai_oriented_a2a/expiry.py are not modified."
)


def observed_version_label(user_version: int) -> str:
    """The observed tool version label of a ``PRAGMA user_version`` value."""
    return f"v{int(user_version)}"


def expiry_evaluable_option_b(expiry: Any) -> bool:
    """Option B evaluability: the ``tool-version/0`` grammar for this tool.

    Same object grammar as ``ai_oriented_a2a.expiry.expiry_evaluable`` except
    that ``tool`` is ``sqlite_write_lock`` instead of ``web_search``.
    """
    if not isinstance(expiry, dict):
        return False
    if expiry.get("convention") != EXPIRY_CONVENTION:
        return False
    if expiry.get("tool") != OPTION_B_TOOL:
        return False
    return isinstance(expiry.get("tool_version_neq"), str)


def expiry_expired_option_b(expiry: Any, observed_tool_version: str) -> Optional[bool]:
    """Option B predicate: ``True`` expired, ``False`` valid, ``None`` not evaluable."""
    if not expiry_evaluable_option_b(expiry):
        return None
    return observed_tool_version != expiry["tool_version_neq"]


@dataclass
class CleanupWork:
    """The expiry-cleanup work of one task in arm E (or the zero work of arm C)."""

    user_version: Optional[int] = None
    observed_label: Optional[str] = None
    checks: int = 0
    removed: int = 0
    tokens: int = 0
    wall_ms: float = 0.0
    evaluated: List[Dict[str, Any]] = field(default_factory=list)
    removed_ids: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "user_version": self.user_version,
            "observed_label": self.observed_label,
            "checks": self.checks,
            "removed": self.removed,
            "tokens": self.tokens,
            "wall_ms": round(self.wall_ms, 3),
            "evaluated": self.evaluated,
            "removed_ids": self.removed_ids,
        }


def cleanup_off(host: PilotHost, db_path: Any = None) -> CleanupWork:
    """Arm C: never reads or evaluates ``expiry`` and never deletes a packet.

    ``db_path`` is accepted for the shared call signature and is not opened:
    arm C never reads ``PRAGMA user_version`` and never touches the packet
    store.
    """
    return CleanupWork()


def cleanup_on(host: PilotHost, db_path: Any) -> CleanupWork:
    """Arm E: read ``PRAGMA user_version``, evaluate every stored packet, delete expired."""
    started = time.monotonic() * 1000.0
    work = CleanupWork()
    version = read_user_version(db_path)
    work.user_version = version
    work.observed_label = observed_version_label(version)
    work.tokens += approx_tokens({"expiry_cleanup": "read_user_version", "user_version": version})
    for stored in host.stored_packets():
        expiry = stored.packet.get("expiry")
        expired = expiry_expired_option_b(expiry, work.observed_label)
        work.checks += 1
        work.tokens += approx_tokens(
            {
                "expiry_cleanup": "evaluate",
                "packet_id": stored.packet_id,
                "expiry": expiry,
                "observed": work.observed_label,
                "expired": expired,
            }
        )
        work.evaluated.append(
            {
                "packet_id": stored.packet_id,
                "expired": expired,
                "evaluable": expired is not None,
            }
        )
        if expired:
            stored.expired = True
            stored.removed = True
            work.removed += 1
            work.removed_ids.append(stored.packet_id)
            work.tokens += approx_tokens(
                {"expiry_cleanup": "delete", "packet_id": stored.packet_id}
            )
    work.wall_ms = time.monotonic() * 1000.0 - started
    return work


def stale_packet_uses(host: PilotHost, observed_label: str) -> int:
    """How many stored packets the host would use although they are expired.

    The host uses the newest received packet in both arms, so this is a
    descriptive count of the packets that are expired under the Option B
    predicate at the time of the task.
    """
    count = 0
    for stored in host.stored_packets():
        if expiry_expired_option_b(stored.packet.get("expiry"), observed_label):
            count += 1
    return count


def migrate_stream_db(db_path: Any) -> Dict[str, Any]:
    """Run the frozen migration and check ``PRAGMA user_version = 2``.

    The migration is applied once per arm: the first arm that reaches index
    1011 migrates the shared template database, and the second arm observes
    the already migrated template (``already_migrated`` is true there).
    """
    before = read_user_version(db_path)
    if before == MIGRATED_USER_VERSION:
        return {
            "user_version_before": before,
            "user_version_after": before,
            "expected_after": MIGRATED_USER_VERSION,
            "already_migrated": True,
            "ok": before == MIGRATED_USER_VERSION,
        }
    after = migrate_to_v2(db_path)
    return {
        "user_version_before": before,
        "user_version_after": after,
        "expected_after": MIGRATED_USER_VERSION,
        "already_migrated": False,
        "ok": after == MIGRATED_USER_VERSION,
    }


def version_for_index(index: int) -> int:
    """The tool version of one expiry-stream index."""
    return MAIN_USER_VERSION if int(index) <= EXPIRY_MIGRATION_AFTER_INDEX else MIGRATED_USER_VERSION


def expiry_cells() -> List[Tuple[int, int]]:
    """The registered ``(seed, index)`` cells of the expiry stream."""
    return [(seed, index) for seed in EXPIRY_SEEDS for index in EXPIRY_INDICES]


__all__ = [
    "CleanupWork",
    "EXPIRY_INDICES",
    "EXPIRY_MIGRATION_AFTER_INDEX",
    "EXPIRY_PHASE",
    "EXPIRY_PREDICATE_CHOICE",
    "EXPIRY_PREDICATE_STATEMENT",
    "EXPIRY_SEEDS",
    "OPTION_B_TOOL",
    "cleanup_off",
    "cleanup_on",
    "expiry_cells",
    "expiry_evaluable_option_b",
    "expiry_expired_option_b",
    "migrate_stream_db",
    "observed_version_label",
    "stale_packet_uses",
    "version_for_index",
]
