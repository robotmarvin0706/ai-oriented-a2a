"""Explicit absorption, verification and single-step rollback.

Nothing in this module is reachable from the network. ``absorb`` and
``rollback`` are local commands only: the receiver stores a packet in
quarantine and answers ``isolated``; a human or a local script decides whether
to absorb it.

The gate follows the AbsorptionDelta rules in ``docs/ABSORPTION_STATE.md``:

* a delta is ``active`` only after the local verification hook passed;
* the same ``packet_id`` cannot have two ``active`` deltas;
* ``rollback(delta_id)`` undoes only that delta and leaves other active deltas
  untouched;
* a delta that failed its check is never re-activated automatically.

The verification hook is **local verification only**. A passing check means
the candidate policy did not regress on the local fixture; it is not evidence
of a real-task benefit and it is not adoption evidence.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params

from .checks import RecoveryPolicy, default_check
from .store import HostStore, StoreError, now_iso

UNBOUNDED_ATTEMPTS_CAP = 10

ABSORBED_NOTE_PREFIX = "local verification passed"
ROLLBACK_NOTE_PREFIX = "local verification failed; snapshot restored"


class GateError(RuntimeError):
    """Raised when an absorb or rollback request is refused."""


def _new_delta_id() -> str:
    return "delta-" + uuid.uuid4().hex[:12]


def _new_rollback_token() -> str:
    return "rb-" + uuid.uuid4().hex


def _policy_of(value: Any) -> RecoveryPolicy:
    if isinstance(value, RecoveryPolicy):
        return value
    return RecoveryPolicy.from_dict(value)


def _check_record_summary(record: Dict[str, Any]) -> Dict[str, Any]:
    """The parts of a check record that go into an Absorption Result."""
    before = record.get("before") or {}
    after = record.get("after") or {}
    return {
        "check_name": record.get("check_name"),
        "fixture_sha256": record.get("fixture_sha256"),
        "passed": bool(record.get("passed")),
        "reason": record.get("reason"),
        "regressed_cases": list(record.get("regressed_cases") or []),
        "before": {
            "policy_label": before.get("policy_label"),
            "success_rate": before.get("success_rate"),
            "cases": before.get("cases"),
        },
        "after": {
            "policy_label": after.get("policy_label"),
            "success_rate": after.get("success_rate"),
            "cases": after.get("cases"),
        },
    }


def build_absorption_result(delta: Dict[str, Any]) -> Dict[str, Any]:
    """Build the Absorption Result for a delta, matching the published schema.

    ``status`` is ``absorbed`` only for an ``active`` delta whose check
    passed; every other delta yields a ``rejected`` result with a non-empty
    reason. An ``absorbed`` result always carries a non-empty
    ``effect_summary.note`` built from the check record.
    """
    record = delta.get("check_record") or {}
    summary = _check_record_summary(record)
    before = summary["before"]
    after = summary["after"]
    packet_ref = delta.get("packet_id") or "unknown"

    if delta.get("status") == "active" and summary["passed"]:
        note = "%s: %s %s -> %s on %s case(s) (%s)" % (
            ABSORBED_NOTE_PREFIX,
            "success_rate",
            before.get("success_rate"),
            after.get("success_rate"),
            after.get("cases"),
            summary.get("check_name"),
        )
        metrics: Dict[str, Any] = {
            "success_rate_before": _number(before.get("success_rate")),
            "success_rate_after": _number(after.get("success_rate")),
            "cases": _number(after.get("cases")),
            "regressed_cases": len(summary["regressed_cases"]),
            "check_name": str(summary.get("check_name") or "unknown"),
            "fixture_sha256": str(summary.get("fixture_sha256") or "unknown"),
            "scope": str(delta.get("scope") or "unknown"),
            "delta_id": str(delta.get("delta_id") or "unknown"),
        }
        return {
            "packet_ref": packet_ref,
            "status": "absorbed",
            "effect_summary": {"note": note, "metrics": metrics},
        }

    reason = "%s: %s" % (
        ROLLBACK_NOTE_PREFIX,
        summary.get("reason") or "delta is not active",
    )
    return {
        "packet_ref": packet_ref,
        "status": "rejected",
        "reason": reason,
    }


def _number(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    return 0


def absorb(
    store: HostStore,
    packet_id: str,
    scope: str,
    *,
    check_fn: Optional[Any] = None,
    report_url: Optional[str] = None,
    sign_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Absorb one quarantined packet into ``scope``, with a local check.

    Returns a dict with ``status`` (``absorbed`` or ``rejected``),
    ``delta_id``, ``packet_id``, ``scope``, ``check_record`` and, when a
    report was sent, ``report_reply``. Raises :class:`GateError` when the
    request is refused before any state change.
    """
    if not (isinstance(packet_id, str) and packet_id.strip()):
        raise GateError("packet_id is required")
    if not (isinstance(scope, str) and scope.strip()):
        raise GateError("scope is required")

    packet_row = store.get_packet(packet_id)
    if packet_row is None:
        raise GateError("no quarantined packet with id %s" % (packet_id,))
    if store.active_delta_for_packet(packet_id) is not None:
        raise GateError(
            "packet_id %s already has an active delta; roll it back first" % (packet_id,)
        )

    packet = packet_row.get("packet") or {}
    content = packet.get("content") if isinstance(packet, dict) else None
    params, evidence = parse_recovery_params(content)
    if not params:
        reason = (
            "rejected_local: packet content states no recovery parameter; "
            "nothing to absorb"
        )
        store.set_packet_state(packet_id, "rejected_local", reason)
        store.append_audit(
            "rejected_local",
            packet_id=packet_id,
            delta_id=None,
            reason=reason,
        )
        return {
            "status": "rejected",
            "packet_id": packet_id,
            "scope": scope,
            "delta_id": None,
            "reason": reason,
            "params": {},
            "evidence": list(evidence),
            "check_record": None,
        }

    policy_before = store.get_policy(scope)
    policy_after = policy_from_params(
        policy_before, params, unbounded_attempts=UNBOUNDED_ATTEMPTS_CAP
    )
    delta_id = _new_delta_id()
    rollback_token = _new_rollback_token()

    store.create_delta(
        delta_id=delta_id,
        packet_id=packet_id,
        packet_sha256=packet_row.get("sha256") or "",
        scope=scope,
        rollback_token=rollback_token,
        policy_before=policy_before,
        policy_after=policy_after,
        status="applied_pending_check",
    )
    store.set_policy(scope, policy_after)
    store.append_audit(
        "applied_pending_check",
        packet_id=packet_id,
        delta_id=delta_id,
        reason="applied candidate policy to scope %s; local check pending" % (scope,),
    )

    hook = check_fn if check_fn is not None else default_check
    record = hook(policy_before, policy_after, scope)
    if not isinstance(record, dict):
        raise GateError("check hook must return a CheckResult dict")
    record = dict(record)
    record.setdefault("check_name", "unknown")
    record.setdefault("fixture_sha256", "unknown")
    record.setdefault("passed", False)
    record.setdefault("reason", "")
    record.setdefault("regressed_cases", [])
    record["scope"] = scope
    record["delta_id"] = delta_id
    record["packet_id"] = packet_id

    if record.get("passed"):
        store.set_delta_status(delta_id, "active", check_record=record)
        store.set_packet_state(packet_id, "absorbed", "absorbed after local verification")
        store.append_audit(
            "absorbed",
            packet_id=packet_id,
            delta_id=delta_id,
            reason=str(record.get("reason") or "local verification passed"),
            check_record=record,
        )
        result: Dict[str, Any] = {
            "status": "absorbed",
            "packet_id": packet_id,
            "scope": scope,
            "delta_id": delta_id,
            "params": params,
            "evidence": list(evidence),
            "policy_before": policy_before.to_dict(),
            "policy_after": policy_after.to_dict(),
            "check_record": record,
        }
        if report_url:
            result["report_reply"] = _send_report(
                store, delta_id, report_url, sign_key=sign_key
            )
        return result

    # The check failed: restore the snapshot in one step and verify it.
    store.set_policy(scope, policy_before)
    restored = store.get_policy(scope)
    restored_verified = restored.to_dict() == policy_before.to_dict()
    record["rollback_triggered"] = True
    record["restored_verified"] = restored_verified
    store.set_delta_status(
        delta_id,
        "check_failed_rolled_back",
        rollback_reason=str(record.get("reason") or "local verification failed"),
        rolled_back_at=now_iso(),
        restored_verified=restored_verified,
        check_record=record,
    )
    store.set_packet_state(
        packet_id, "rejected_local", "local verification failed; snapshot restored"
    )
    store.append_audit(
        "check_failed_rolled_back",
        packet_id=packet_id,
        delta_id=delta_id,
        reason=str(record.get("reason") or "local verification failed"),
        check_record=record,
    )
    return {
        "status": "rejected",
        "packet_id": packet_id,
        "scope": scope,
        "delta_id": delta_id,
        "reason": str(record.get("reason") or "local verification failed"),
        "params": params,
        "evidence": list(evidence),
        "policy_before": policy_before.to_dict(),
        "policy_after": policy_after.to_dict(),
        "restored_verified": restored_verified,
        "check_record": record,
    }


def _send_report(
    store: HostStore, delta_id: str, report_url: str, *, sign_key: Optional[str] = None
) -> Dict[str, Any]:
    """Send the Absorption Result for ``delta_id`` to ``report_url``.

    Reporting is explicit and off by default: it happens only when the caller
    passes ``report_url``. The message goes through
    ``ai_oriented_a2a.transport.send_message``, so the wire rules are the
    library's, not a copy.
    """
    from ai_oriented_a2a.transport import send_message

    delta = store.get_delta(delta_id)
    if delta is None:
        raise GateError("unknown delta_id: %s" % (delta_id,))
    result = build_absorption_result(delta)
    return send_message(report_url, result, sign_key=sign_key)


def rollback(store: HostStore, delta_id: str, reason: str) -> Dict[str, Any]:
    """Undo only ``delta_id``; other active deltas stay untouched.

    ``reason`` must be non-empty. An unknown or non-active ``delta_id`` raises
    :class:`GateError` and changes nothing.
    """
    if not (isinstance(reason, str) and reason.strip()):
        raise GateError("rollback requires a non-empty reason")
    delta = store.get_delta(delta_id)
    if delta is None:
        raise GateError("unknown delta_id: %s" % (delta_id,))
    if delta["status"] != "active":
        raise GateError(
            "delta %s is not active (status=%s); nothing to roll back"
            % (delta_id, delta["status"])
        )

    scope = delta["scope"]
    policy_before = _policy_of(delta["policy_before"])
    remaining = [
        d for d in store.active_deltas(scope) if d["delta_id"] != delta_id
    ]

    if remaining:
        # Recompute the scope policy from the baseline plus the remaining
        # active deltas, in applied_at order.
        expected = _replay_scope_policy(store, scope, remaining)
    else:
        expected = policy_before

    store.set_policy(scope, expected)
    restored = store.get_policy(scope)
    restored_verified = restored.to_dict() == expected.to_dict()

    store.set_delta_status(
        delta_id,
        "rolled_back",
        rollback_reason=reason,
        rolled_back_at=now_iso(),
        restored_verified=restored_verified,
    )
    if store.active_delta_for_packet(delta["packet_id"]) is None:
        store.set_packet_state(
            delta["packet_id"], "quarantined", "rolled back: %s" % (reason,)
        )
    store.append_audit(
        "rolled_back",
        packet_id=delta["packet_id"],
        delta_id=delta_id,
        reason=reason,
    )
    return {
        "status": "rolled_back",
        "delta_id": delta_id,
        "packet_id": delta["packet_id"],
        "scope": scope,
        "reason": reason,
        "restored_verified": restored_verified,
        "policy_restored": expected.to_dict(),
        "remaining_active_deltas": [d["delta_id"] for d in remaining],
    }


def _replay_scope_policy(
    store: HostStore, scope: str, remaining: List[Dict[str, Any]]
) -> RecoveryPolicy:
    """Baseline policy plus the remaining active deltas, in applied_at order."""
    policy = _policy_of(store.get_policy(scope))
    for other in sorted(remaining, key=lambda d: (d["applied_at"], d["delta_id"])):
        policy = _policy_of(other["policy_after"])
    return policy


def absorb_summary(result: Dict[str, Any]) -> Dict[str, Any]:
    """Compact JSON-safe view of an absorb result for CLI output."""
    return json.loads(json.dumps(result, ensure_ascii=False, sort_keys=True))


__all__ = [
    "GateError",
    "StoreError",
    "absorb",
    "absorb_summary",
    "build_absorption_result",
    "rollback",
]
