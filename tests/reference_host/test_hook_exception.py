"""A verification hook that raises or returns a non-dict must not escape.

The hook is pluggable local code and it runs after the candidate policy has
been applied to the scope. A broken hook therefore has to be treated exactly
like a failed check: the pre-change snapshot goes back in one step, the delta
is marked ``check_failed_rolled_back`` (never left ``applied_pending_check``),
the packet is not absorbed and the failure is recorded in the audit log and in
the delta's check record.
"""

from __future__ import annotations

import pytest

from conftest import audit_events, demo_packet

from reference_host.checks import RecoveryPolicy
from reference_host.gate import absorb
from reference_host.store import HostStore

SCOPE = "timeout_handling"


def _quarantine(store: HostStore, packet: dict) -> None:
    store.put_packet(packet, state="quarantined", local_reason="isolated: test")


def _raising_hook(before, after, scope):
    raise RuntimeError("boom")


def _non_dict_hook(before, after, scope):
    return ["not", "a", "check", "result"]


def _passing_hook(before, after, scope):
    return {
        "check_name": "always_passes",
        "fixture_sha256": "0" * 64,
        "before": {"success_rate": 1.0, "cases": 1},
        "after": {"success_rate": 1.0, "cases": 1},
        "passed": True,
        "reason": "synthetic pass",
        "regressed_cases": [],
    }


def _failed_absorb(store: HostStore, hook, packet: dict) -> dict:
    """Absorb ``packet`` with ``hook`` and return the (rejected) result."""
    _quarantine(store, packet)
    return absorb(store, packet["id"], SCOPE, check_fn=hook)


# ---------------------------------------------------------------------------
# A hook that raises
# ---------------------------------------------------------------------------


def test_hook_exception_is_rejected_and_restores_the_policy(store):
    store.set_policy(SCOPE, RecoveryPolicy(backoff=True, max_attempts=5))
    snapshot = store.get_policy(SCOPE).to_dict()
    packet = demo_packet()

    result = _failed_absorb(store, _raising_hook, packet)

    assert result["status"] == "rejected"
    assert result["restored_verified"] is True
    assert store.get_policy(SCOPE).to_dict() == snapshot
    assert store.get_policy(SCOPE).to_dict() != result["policy_after"]


def test_hook_exception_marks_the_delta_check_failed_rolled_back(store):
    packet = demo_packet()

    result = _failed_absorb(store, _raising_hook, packet)

    delta = store.get_delta(result["delta_id"])
    assert delta["status"] == "check_failed_rolled_back"
    assert delta["status"] != "applied_pending_check"
    assert delta["status"] != "active"
    assert delta["restored_verified"] is True
    assert delta["rollback_reason"]
    assert delta["rolled_back_at"]
    assert store.active_deltas(SCOPE) == []
    assert store.active_delta_for_packet(packet["id"]) is None


def test_hook_exception_leaves_the_packet_not_absorbed(store):
    packet = demo_packet()

    result = _failed_absorb(store, _raising_hook, packet)

    stored = store.get_packet(packet["id"])
    assert stored["state"] != "absorbed"
    assert stored["state"] == "rejected_local"
    assert "absorbed" not in audit_events(store, packet["id"])
    assert result["delta_id"]


def test_hook_exception_is_recorded_in_the_audit_log(store):
    packet = demo_packet()

    result = _failed_absorb(store, _raising_hook, packet)

    events = audit_events(store, packet["id"])
    assert events == ["quarantined", "applied_pending_check", "check_failed_rolled_back"]
    entry = [
        e for e in store.audit_log(packet["id"]) if e["event"] == "check_failed_rolled_back"
    ][0]
    assert entry["delta_id"] == result["delta_id"]
    assert entry["check_record"]["rollback_triggered"] is True
    assert entry["check_record"]["passed"] is False


def test_hook_exception_is_recorded_in_the_delta_check_record(store):
    packet = demo_packet()

    result = _failed_absorb(store, _raising_hook, packet)

    record = store.get_delta(result["delta_id"])["check_record"]
    assert record["passed"] is False
    assert record["rollback_triggered"] is True
    assert record["restored_verified"] is True
    assert record["error_type"] == "RuntimeError"
    assert "boom" in record["error_message"]
    assert "RuntimeError" in record["reason"]
    assert "boom" in record["reason"]
    assert record["delta_id"] == result["delta_id"]
    assert record["packet_id"] == packet["id"]
    assert record["scope"] == SCOPE
    # The same record is what the absorb result carries back.
    assert result["check_record"]["error_type"] == "RuntimeError"
    assert result["check_record"]["rollback_triggered"] is True


def test_hook_exception_leaves_other_scopes_untouched(store):
    store.set_policy("other_scope", RecoveryPolicy(backoff=True, max_attempts=5))
    other_before = store.get_policy("other_scope").to_dict()
    packet = demo_packet()

    _failed_absorb(store, _raising_hook, packet)

    assert store.get_policy("other_scope").to_dict() == other_before
    assert store.get_policy(SCOPE).to_dict() == RecoveryPolicy().to_dict()


# ---------------------------------------------------------------------------
# A hook that returns something that is not a CheckResult dict
# ---------------------------------------------------------------------------


def test_hook_exception_non_dict_return_is_rejected_and_restores_the_policy(store):
    store.set_policy(SCOPE, RecoveryPolicy(backoff=True, max_attempts=5))
    snapshot = store.get_policy(SCOPE).to_dict()
    packet = demo_packet()

    result = _failed_absorb(store, _non_dict_hook, packet)

    assert result["status"] == "rejected"
    assert result["restored_verified"] is True
    assert store.get_policy(SCOPE).to_dict() == snapshot
    delta = store.get_delta(result["delta_id"])
    assert delta["status"] == "check_failed_rolled_back"
    assert delta["status"] != "applied_pending_check"
    assert store.get_packet(packet["id"])["state"] == "rejected_local"
    assert store.get_packet(packet["id"])["state"] != "absorbed"
    assert audit_events(store, packet["id"]) == [
        "quarantined",
        "applied_pending_check",
        "check_failed_rolled_back",
    ]
    record = delta["check_record"]
    assert record["passed"] is False
    assert record["rollback_triggered"] is True
    assert record["error_type"] == "GateError"
    assert "list" in record["error_message"]
    assert "list" in record["reason"]


def test_hook_exception_none_return_is_rejected_and_restores_the_policy(store):
    packet = demo_packet()

    result = _failed_absorb(store, lambda before, after, scope: None, packet)

    assert result["status"] == "rejected"
    assert store.get_policy(SCOPE).to_dict() == RecoveryPolicy().to_dict()
    assert store.get_delta(result["delta_id"])["status"] == "check_failed_rolled_back"
    assert store.get_packet(packet["id"])["state"] == "rejected_local"


# ---------------------------------------------------------------------------
# The failed absorb leaves nothing stuck: the packet can be absorbed again
# ---------------------------------------------------------------------------


def test_hook_exception_does_not_leave_the_packet_stuck(store):
    packet = demo_packet()
    failed = _failed_absorb(store, _raising_hook, packet)
    assert failed["status"] == "rejected"
    assert store.get_delta(failed["delta_id"])["status"] == "check_failed_rolled_back"

    # The packet is rejected_local, not absorbed, and has no active delta, so
    # the default hook can absorb it afterwards.
    again = absorb(store, packet["id"], SCOPE)

    assert again["status"] == "absorbed", again
    assert again["delta_id"] != failed["delta_id"]
    assert store.get_delta(again["delta_id"])["status"] == "active"
    assert store.get_delta(failed["delta_id"])["status"] == "check_failed_rolled_back"
    assert store.get_packet(packet["id"])["state"] == "absorbed"
    assert store.get_policy(SCOPE).to_dict() == again["policy_after"]
    assert [d["delta_id"] for d in store.active_deltas(SCOPE)] == [again["delta_id"]]


def test_hook_exception_then_a_passing_hook_absorbs_the_packet(store):
    packet = demo_packet()
    failed = _failed_absorb(store, _raising_hook, packet)

    again = absorb(store, packet["id"], SCOPE, check_fn=_passing_hook)

    assert again["status"] == "absorbed", again
    assert store.get_delta(again["delta_id"])["status"] == "active"
    assert store.get_delta(failed["delta_id"])["status"] == "check_failed_rolled_back"
    assert store.get_packet(packet["id"])["state"] == "absorbed"


def test_hook_exception_result_is_json_serialisable(store):
    import json

    packet = demo_packet()
    result = _failed_absorb(store, _raising_hook, packet)
    assert json.loads(json.dumps(result)) == result


def test_hook_exception_does_not_escape_absorb(store):
    packet = demo_packet()
    _quarantine(store, packet)
    # No exception may propagate out of absorb().
    try:
        result = absorb(store, packet["id"], SCOPE, check_fn=_raising_hook)
    except Exception as exc:  # pragma: no cover - the assertion below fails
        pytest.fail("absorb() let the hook exception escape: %r" % (exc,))
    assert result["status"] == "rejected"
