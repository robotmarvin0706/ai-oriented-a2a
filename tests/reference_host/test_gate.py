"""Explicit absorption, verification and single-step rollback."""

from __future__ import annotations

import json

import pytest

from conftest import (
    audit_events,
    demo_packet,
    good_policy,
    no_params_packet,
    regression_packet,
)

from reference_host import gate
from reference_host.checks import RecoveryPolicy
from reference_host.gate import GateError, absorb, build_absorption_result, rollback
from reference_host.store import HostStore, sha256_of


def _quarantine(store: HostStore, packet) -> None:
    store.put_packet(packet, state="quarantined", local_reason="isolated: test")


def _absorb_good_baseline(store: HostStore, scope: str = "timeout_handling") -> dict:
    """Absorb the good demo packet so the scope policy is the good one.

    The regression packet only regresses against a policy that already
    passes the fixture; against the bare baseline it is merely no better.
    """
    packet = demo_packet(id="pkt-good-baseline")
    _quarantine(store, packet)
    result = absorb(store, packet["id"], scope)
    assert result["status"] == "absorbed", result
    return result


# ---------------------------------------------------------------------------
# absorb: passing check
# ---------------------------------------------------------------------------


def test_absorb_with_passing_check_activates_the_delta(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")

    assert result["status"] == "absorbed"
    assert result["delta_id"]
    assert result["check_record"]["passed"] is True

    delta = store.get_delta(result["delta_id"])
    assert delta["status"] == "active"
    assert delta["packet_id"] == packet["id"]
    assert delta["scope"] == "timeout_handling"
    assert delta["packet_sha256"] == sha256_of(packet)
    assert delta["rollback_token"]
    assert delta["policy_before"] == RecoveryPolicy().to_dict()
    assert delta["policy_after"] == {
        "backoff": True,
        "base_backoff_ms": 400,
        "max_attempts": 4,
        "drop_stale_partials": True,
    }
    assert store.get_packet(packet["id"])["state"] == "absorbed"
    assert store.get_policy("timeout_handling").to_dict() == delta["policy_after"]


def test_absorb_audit_order_is_applied_then_absorbed(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    events = audit_events(store, packet["id"])
    assert events == ["quarantined", "applied_pending_check", "absorbed"]
    assert events.index("applied_pending_check") < events.index("absorbed")
    absorbed = [e for e in store.audit_log(packet["id"]) if e["event"] == "absorbed"][0]
    assert absorbed["delta_id"] == result["delta_id"]
    assert absorbed["check_record"]["passed"] is True


def test_absorb_uses_the_parsed_parameters(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["params"]["backoff"] is True
    assert result["params"]["base_backoff_ms"] == 400
    assert result["params"]["max_attempts"] == 4
    assert result["params"]["drop_stale_partials"] is True
    assert result["evidence"]


def test_absorb_caps_unbounded_attempts(store):
    packet = demo_packet(id="pkt-unbounded")
    packet["content"]["recovery_policy"] = {"max_attempts": "unbounded"}
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["policy_after"]["max_attempts"] == gate.UNBOUNDED_ATTEMPTS_CAP


def test_absorb_keeps_parameters_the_packet_does_not_state(store):
    store.set_policy("timeout_handling", RecoveryPolicy(base_backoff_ms=250))
    packet = demo_packet(id="pkt-partial")
    packet["content"]["recovery_policy"] = {"max_attempts": 3}
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["policy_after"]["base_backoff_ms"] == 250
    assert result["policy_after"]["max_attempts"] == 3


# ---------------------------------------------------------------------------
# absorb: failing check
# ---------------------------------------------------------------------------


def test_absorb_with_failing_check_restores_the_snapshot(store):
    good = demo_packet()
    _quarantine(store, good)
    first = absorb(store, good["id"], "timeout_handling")
    assert first["status"] == "absorbed"
    policy_after_first = store.get_policy("timeout_handling").to_dict()

    bad = regression_packet()
    _quarantine(store, bad)
    result = absorb(store, bad["id"], "timeout_handling")

    assert result["status"] == "rejected"
    assert result["restored_verified"] is True
    assert result["check_record"]["passed"] is False
    assert result["check_record"]["rollback_triggered"] is True
    assert result["check_record"]["regressed_cases"]

    delta = store.get_delta(result["delta_id"])
    assert delta["status"] == "check_failed_rolled_back"
    assert delta["restored_verified"] is True
    assert delta["rollback_reason"]
    assert delta["rolled_back_at"]
    assert store.get_packet(bad["id"])["state"] == "rejected_local"
    assert store.get_packet(bad["id"])["state"] != "absorbed"
    # The snapshot from before this delta is back, byte for byte.
    assert store.get_policy("timeout_handling").to_dict() == policy_after_first


def test_failed_check_is_recorded_in_the_audit_log(store):
    _absorb_good_baseline(store)
    packet = regression_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["status"] == "rejected"
    events = audit_events(store, packet["id"])
    assert events == ["quarantined", "applied_pending_check", "check_failed_rolled_back"]
    assert "absorbed" not in events
    record = [e for e in store.audit_log(packet["id"]) if e["event"] == "check_failed_rolled_back"][0]
    assert record["delta_id"] == result["delta_id"]
    assert record["check_record"]["rollback_triggered"] is True


def test_failed_check_is_never_auto_reactivated(store):
    baseline = _absorb_good_baseline(store)
    packet = regression_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    delta = store.get_delta(result["delta_id"])
    assert delta["status"] == "check_failed_rolled_back"
    assert [d["delta_id"] for d in store.active_deltas()] == [baseline["delta_id"]]
    assert store.get_policy("timeout_handling").to_dict() == baseline["policy_after"]
    # A second absorb attempt runs the check again and fails again; it never
    # promotes the old delta.
    again = absorb(store, packet["id"], "timeout_handling")
    assert again["status"] == "rejected"
    assert store.get_delta(result["delta_id"])["status"] == "check_failed_rolled_back"
    assert store.get_policy("timeout_handling").to_dict() == baseline["policy_after"]


def test_failed_check_leaves_other_scopes_untouched(store):
    store.set_policy("other_scope", RecoveryPolicy(backoff=True, max_attempts=5))
    _absorb_good_baseline(store)
    packet = regression_packet()
    _quarantine(store, packet)
    absorb(store, packet["id"], "timeout_handling")
    assert store.get_policy("other_scope").to_dict() == {
        "backoff": True,
        "base_backoff_ms": 100,
        "max_attempts": 5,
        "drop_stale_partials": False,
    }


# ---------------------------------------------------------------------------
# absorb: refusals
# ---------------------------------------------------------------------------


def test_absorb_unknown_packet_is_refused(store):
    with pytest.raises(GateError):
        absorb(store, "pkt-does-not-exist", "timeout_handling")
    assert store.list_deltas() == []
    assert store.audit_log() == []


def test_absorb_requires_a_scope(store):
    packet = demo_packet()
    _quarantine(store, packet)
    with pytest.raises(GateError):
        absorb(store, packet["id"], "  ")
    assert store.list_deltas() == []


def test_duplicate_active_packet_id_is_refused(store):
    packet = demo_packet()
    _quarantine(store, packet)
    first = absorb(store, packet["id"], "timeout_handling")
    assert first["status"] == "absorbed"
    with pytest.raises(GateError):
        absorb(store, packet["id"], "timeout_handling")
    assert len(store.active_deltas()) == 1
    assert store.get_delta(first["delta_id"])["status"] == "active"


def test_duplicate_active_packet_id_is_refused_on_another_scope(store):
    packet = demo_packet()
    _quarantine(store, packet)
    absorb(store, packet["id"], "timeout_handling")
    with pytest.raises(GateError):
        absorb(store, packet["id"], "other_scope")
    assert store.get_policy("other_scope").to_dict() == RecoveryPolicy().to_dict()


def test_packet_without_recovery_params_is_rejected_locally(store):
    packet = no_params_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["status"] == "rejected"
    assert result["delta_id"] is None
    assert result["params"] == {}
    assert store.get_packet(packet["id"])["state"] == "rejected_local"
    assert store.list_deltas() == []
    assert store.get_policy("timeout_handling").to_dict() == RecoveryPolicy().to_dict()
    assert audit_events(store, packet["id"]) == ["quarantined", "rejected_local"]


def test_packet_with_string_content_is_rejected_locally(store):
    packet = demo_packet(id="pkt-string-content")
    packet["content"] = "no parameters here"
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["status"] == "rejected"
    assert store.get_packet(packet["id"])["state"] == "rejected_local"


def test_absorb_after_rollback_is_allowed(store):
    packet = demo_packet()
    _quarantine(store, packet)
    first = absorb(store, packet["id"], "timeout_handling")
    rollback(store, first["delta_id"], "manual check")
    second = absorb(store, packet["id"], "timeout_handling")
    assert second["status"] == "absorbed"
    assert second["delta_id"] != first["delta_id"]
    assert store.get_delta(first["delta_id"])["status"] == "rolled_back"
    assert store.get_delta(second["delta_id"])["status"] == "active"


# ---------------------------------------------------------------------------
# rollback
# ---------------------------------------------------------------------------


def test_rollback_restores_the_snapshot_and_records_the_reason(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    out = rollback(store, result["delta_id"], "manual check")

    assert out["status"] == "rolled_back"
    assert out["restored_verified"] is True
    assert out["reason"] == "manual check"
    delta = store.get_delta(result["delta_id"])
    assert delta["status"] == "rolled_back"
    assert delta["rollback_reason"] == "manual check"
    assert delta["rolled_back_at"]
    assert delta["restored_verified"] is True
    assert store.get_policy("timeout_handling").to_dict() == RecoveryPolicy().to_dict()
    assert store.get_packet(packet["id"])["state"] == "quarantined"
    assert audit_events(store, packet["id"])[-1] == "rolled_back"


def test_rollback_requires_a_reason(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    for bad in ("", "   ", None):
        with pytest.raises(GateError):
            rollback(store, result["delta_id"], bad)
    assert store.get_delta(result["delta_id"])["status"] == "active"
    assert store.get_policy("timeout_handling").to_dict() == result["policy_after"]


def test_rollback_of_an_unknown_delta_changes_nothing(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    before_audit = store.audit_log()
    with pytest.raises(GateError):
        rollback(store, "delta-nope", "manual check")
    assert store.audit_log() == before_audit
    assert store.get_delta(result["delta_id"])["status"] == "active"
    assert store.get_policy("timeout_handling").to_dict() == result["policy_after"]


def test_rollback_of_an_inactive_delta_changes_nothing(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    rollback(store, result["delta_id"], "first")
    before_audit = store.audit_log()
    with pytest.raises(GateError):
        rollback(store, result["delta_id"], "second")
    assert store.audit_log() == before_audit
    assert store.get_delta(result["delta_id"])["rollback_reason"] == "first"


def test_rollback_of_a_failed_delta_changes_nothing(store):
    _absorb_good_baseline(store)
    packet = regression_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["status"] == "rejected"
    before_audit = store.audit_log()
    with pytest.raises(GateError):
        rollback(store, result["delta_id"], "manual check")
    assert store.audit_log() == before_audit


def test_rollback_leaves_other_scopes_untouched(store):
    first = demo_packet(id="pkt-scope-a")
    second = demo_packet(id="pkt-scope-b")
    _quarantine(store, first)
    _quarantine(store, second)
    a = absorb(store, first["id"], "scope_a")
    b = absorb(store, second["id"], "scope_b")
    assert a["status"] == "absorbed" and b["status"] == "absorbed"

    rollback(store, a["delta_id"], "undo scope_a only")

    assert store.get_delta(a["delta_id"])["status"] == "rolled_back"
    assert store.get_delta(b["delta_id"])["status"] == "active"
    assert store.get_policy("scope_a").to_dict() == RecoveryPolicy().to_dict()
    assert store.get_policy("scope_b").to_dict() == b["policy_after"]
    assert store.get_packet(second["id"])["state"] == "absorbed"


def test_rollback_leaves_other_deltas_on_the_same_scope_untouched(store):
    first = demo_packet(id="pkt-same-scope-1")
    second = demo_packet(id="pkt-same-scope-2")
    second["content"]["recovery_policy"] = {
        "backoff": True,
        "base_backoff_ms": 800,
        "max_attempts": 6,
        "drop_stale_partials": True,
    }
    _quarantine(store, first)
    _quarantine(store, second)
    a = absorb(store, first["id"], "timeout_handling")
    b = absorb(store, second["id"], "timeout_handling")
    assert a["status"] == "absorbed" and b["status"] == "absorbed"
    assert store.get_policy("timeout_handling").to_dict() == b["policy_after"]

    rollback(store, a["delta_id"], "undo the first delta only")

    assert store.get_delta(a["delta_id"])["status"] == "rolled_back"
    assert store.get_delta(b["delta_id"])["status"] == "active"
    # The remaining active delta on the scope is still in force.
    assert store.get_policy("timeout_handling").to_dict() == b["policy_after"]
    assert store.get_packet(second["id"])["state"] == "absorbed"
    assert store.get_packet(first["id"])["state"] == "quarantined"


def test_rollback_of_the_latest_delta_restores_the_previous_policy(store):
    first = demo_packet(id="pkt-latest-1")
    second = demo_packet(id="pkt-latest-2")
    second["content"]["recovery_policy"] = {
        "backoff": True,
        "base_backoff_ms": 800,
        "max_attempts": 6,
        "drop_stale_partials": True,
    }
    _quarantine(store, first)
    _quarantine(store, second)
    a = absorb(store, first["id"], "timeout_handling")
    b = absorb(store, second["id"], "timeout_handling")

    rollback(store, b["delta_id"], "undo the latest delta")

    assert store.get_delta(b["delta_id"])["status"] == "rolled_back"
    assert store.get_delta(a["delta_id"])["status"] == "active"
    assert store.get_policy("timeout_handling").to_dict() == a["policy_after"]


def test_rollback_verifies_the_restored_snapshot(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    out = rollback(store, result["delta_id"], "manual check")
    assert out["restored_verified"] is True
    assert out["policy_restored"] == RecoveryPolicy().to_dict()
    assert store.get_delta(result["delta_id"])["restored_verified"] is True


def test_rollback_records_the_event_with_the_reason(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    rollback(store, result["delta_id"], "manual check")
    events = [e for e in store.audit_log(packet["id"]) if e["event"] == "rolled_back"]
    assert len(events) == 1
    assert events[0]["reason"] == "manual check"
    assert events[0]["delta_id"] == result["delta_id"]


# ---------------------------------------------------------------------------
# Absorption Result reporting
# ---------------------------------------------------------------------------


def test_build_absorption_result_for_an_active_delta(store, result_validator):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    delta = store.get_delta(result["delta_id"])
    message = build_absorption_result(delta)
    result_validator.validate(message)
    assert message["status"] == "absorbed"
    assert message["packet_ref"] == packet["id"]
    assert message["effect_summary"]["note"].strip()
    assert "local verification passed" in message["effect_summary"]["note"]
    metrics = message["effect_summary"]["metrics"]
    assert metrics["success_rate_after"] >= metrics["success_rate_before"]
    assert metrics["regressed_cases"] == 0
    assert metrics["delta_id"] == result["delta_id"]


def test_build_absorption_result_for_a_failed_delta(store, result_validator):
    _absorb_good_baseline(store)
    packet = regression_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert result["status"] == "rejected"
    delta = store.get_delta(result["delta_id"])
    message = build_absorption_result(delta)
    result_validator.validate(message)
    assert message["status"] == "rejected"
    assert message["reason"].strip()
    assert "effect_summary" not in message


def test_build_absorption_result_for_a_rolled_back_delta(store, result_validator):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    rollback(store, result["delta_id"], "manual check")
    delta = store.get_delta(result["delta_id"])
    message = build_absorption_result(delta)
    result_validator.validate(message)
    assert message["status"] == "rejected"
    assert message["reason"].strip()


def test_absorbed_results_always_have_a_non_empty_note(store, result_validator):
    for packet in (demo_packet(), demo_packet(id="pkt-second")):
        _quarantine(store, packet)
        result = absorb(store, packet["id"], "timeout_handling")
        delta = store.get_delta(result["delta_id"])
        message = build_absorption_result(delta)
        result_validator.validate(message)
        if message["status"] == "absorbed":
            assert message["effect_summary"]["note"].strip()


def test_reporting_is_off_by_default(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert "report_reply" not in result


def test_reporting_sends_the_absorption_result(store, host_factory):
    from ai_oriented_a2a.transport import send_message

    peer = host_factory("peer")
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling", report_url=peer["url"])
    assert result["status"] == "absorbed"
    assert result["report_reply"] == {"ack": True, "type": "result_ack"}
    # The peer received the Absorption Result, not the packet.
    assert peer["store"].list_packets() == []


def test_reporting_is_skipped_when_the_check_fails(store, host_factory):
    peer = host_factory("peer")
    _absorb_good_baseline(store)
    packet = regression_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling", report_url=peer["url"])
    assert result["status"] == "rejected"
    assert "report_reply" not in result


def test_report_message_validates_against_the_schema(store, host_factory, result_validator):
    peer = host_factory("peer")
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling", report_url=peer["url"])
    delta = store.get_delta(result["delta_id"])
    result_validator.validate(build_absorption_result(delta))


# ---------------------------------------------------------------------------
# Custom hook
# ---------------------------------------------------------------------------


def test_a_custom_hook_can_fail_a_good_packet(store):
    calls = []

    def hook(before, after, scope):
        calls.append((before.to_dict(), after.to_dict(), scope))
        return {
            "check_name": "always_fails",
            "fixture_sha256": "0" * 64,
            "before": {"success_rate": 1.0, "cases": 1},
            "after": {"success_rate": 0.0, "cases": 1},
            "passed": False,
            "reason": "synthetic failure",
            "regressed_cases": ["case-001"],
        }

    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling", check_fn=hook)
    assert result["status"] == "rejected"
    assert len(calls) == 1
    assert calls[0][2] == "timeout_handling"
    assert store.get_policy("timeout_handling").to_dict() == RecoveryPolicy().to_dict()
    assert store.get_delta(result["delta_id"])["status"] == "check_failed_rolled_back"


def test_a_custom_hook_can_pass_a_regression_packet(store):
    def hook(before, after, scope):
        return {
            "check_name": "always_passes",
            "fixture_sha256": "0" * 64,
            "before": {"success_rate": 0.5, "cases": 2},
            "after": {"success_rate": 0.5, "cases": 2},
            "passed": True,
            "reason": "synthetic pass",
            "regressed_cases": [],
        }

    packet = regression_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling", check_fn=hook)
    assert result["status"] == "absorbed"
    assert store.get_delta(result["delta_id"])["status"] == "active"


def test_the_hook_receives_the_before_and_after_policies(store):
    seen = {}

    def hook(before, after, scope):
        seen["before"] = before.to_dict()
        seen["after"] = after.to_dict()
        return {
            "check_name": "spy",
            "fixture_sha256": "0" * 64,
            "before": {"success_rate": 1.0, "cases": 1},
            "after": {"success_rate": 1.0, "cases": 1},
            "passed": True,
            "reason": "spy",
            "regressed_cases": [],
        }

    packet = demo_packet()
    _quarantine(store, packet)
    absorb(store, packet["id"], "timeout_handling", check_fn=hook)
    assert seen["before"] == RecoveryPolicy().to_dict()
    assert seen["after"] == good_policy().to_dict()


def test_absorb_result_is_json_serialisable(store):
    packet = demo_packet()
    _quarantine(store, packet)
    result = absorb(store, packet["id"], "timeout_handling")
    assert json.loads(json.dumps(result)) == result
