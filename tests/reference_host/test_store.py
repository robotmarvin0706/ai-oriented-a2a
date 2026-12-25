"""Local SQLite store: schema, invariants, append-only audit log, persistence."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from conftest import demo_packet

from reference_host.checks import RecoveryPolicy
from reference_host.store import (
    AUDIT_EVENTS,
    DB_NAME,
    DELTA_STATES,
    PACKET_STATES,
    HostStore,
    StoreError,
    sha256_of,
)


def test_database_file_is_created_in_the_state_dir(tmp_path):
    store = HostStore(tmp_path / "state")
    try:
        assert store.db_path == tmp_path / "state" / DB_NAME
        assert store.db_path.exists()
    finally:
        store.close()


def test_wal_mode_is_enabled(tmp_path):
    store = HostStore(tmp_path / "state")
    try:
        mode = store._conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"
    finally:
        store.close()


def test_expected_tables_exist(tmp_path):
    store = HostStore(tmp_path / "state")
    try:
        names = {
            row[0]
            for row in store._conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"packets", "policies", "deltas", "audit_log"} <= names
    finally:
        store.close()


def test_packet_round_trip(store):
    packet = demo_packet()
    store.put_packet(
        packet,
        reply_sent={"packet_ref": packet["id"], "status": "isolated", "reason": "x"},
        provenance="local-demo:1",
    )
    stored = store.get_packet(packet["id"])
    assert stored["packet"] == packet
    assert stored["sha256"] == sha256_of(packet)
    assert stored["state"] == "quarantined"
    assert stored["provenance"] == "local-demo:1"
    assert stored["reply_sent"]["status"] == "isolated"
    assert stored["received_at"] and stored["updated_at"]


def test_packet_without_id_is_refused(store):
    with pytest.raises(StoreError):
        store.put_packet({"content": {}})


def test_unknown_packet_state_is_refused(store):
    with pytest.raises(StoreError):
        store.put_packet(demo_packet(), state="absorbed_ish")


def test_default_policy_is_the_baseline(store):
    policy = store.get_policy("timeout_handling")
    assert policy.to_dict() == {
        "backoff": False,
        "base_backoff_ms": 100,
        "max_attempts": 1,
        "drop_stale_partials": False,
    }


def test_policy_round_trip(store):
    policy = RecoveryPolicy(
        backoff=True, base_backoff_ms=400, max_attempts=4, drop_stale_partials=True
    )
    store.set_policy("timeout_handling", policy)
    assert store.get_policy("timeout_handling").to_dict() == policy.to_dict()
    assert store.get_policy("other_scope").to_dict() == {
        "backoff": False,
        "base_backoff_ms": 100,
        "max_attempts": 1,
        "drop_stale_partials": False,
    }


def test_unbounded_attempts_round_trip(store):
    store.set_policy("s", RecoveryPolicy(max_attempts=None))
    assert store.get_policy("s").max_attempts is None


def test_delta_round_trip(store):
    before = RecoveryPolicy()
    after = RecoveryPolicy(backoff=True, max_attempts=4)
    store.create_delta(
        delta_id="delta-1",
        packet_id="pkt-1",
        packet_sha256="abc",
        scope="timeout_handling",
        rollback_token="rb-1",
        policy_before=before,
        policy_after=after,
    )
    delta = store.get_delta("delta-1")
    assert delta["status"] == "applied_pending_check"
    assert delta["policy_before"] == before.to_dict()
    assert delta["policy_after"] == after.to_dict()
    assert delta["rollback_reason"] is None
    assert delta["restored_verified"] is None


def test_two_active_deltas_for_one_packet_are_refused(store):
    store.create_delta(
        delta_id="delta-1",
        packet_id="pkt-1",
        packet_sha256="abc",
        scope="s",
        rollback_token="rb-1",
        policy_before=RecoveryPolicy(),
        policy_after=RecoveryPolicy(backoff=True),
        status="active",
    )
    with pytest.raises(StoreError):
        store.create_delta(
            delta_id="delta-2",
            packet_id="pkt-1",
            packet_sha256="abc",
            scope="s",
            rollback_token="rb-2",
            policy_before=RecoveryPolicy(),
            policy_after=RecoveryPolicy(backoff=True),
            status="active",
        )
    assert store.active_delta_for_packet("pkt-1")["delta_id"] == "delta-1"


def test_promoting_a_second_delta_for_one_packet_is_refused(store):
    store.create_delta(
        delta_id="delta-1",
        packet_id="pkt-1",
        packet_sha256="abc",
        scope="s",
        rollback_token="rb-1",
        policy_before=RecoveryPolicy(),
        policy_after=RecoveryPolicy(backoff=True),
        status="active",
    )
    store.create_delta(
        delta_id="delta-2",
        packet_id="pkt-1",
        packet_sha256="abc",
        scope="s",
        rollback_token="rb-2",
        policy_before=RecoveryPolicy(),
        policy_after=RecoveryPolicy(backoff=True),
    )
    with pytest.raises(StoreError):
        store.set_delta_status("delta-2", "active")


def test_the_same_packet_can_be_active_again_after_rollback(store):
    store.create_delta(
        delta_id="delta-1",
        packet_id="pkt-1",
        packet_sha256="abc",
        scope="s",
        rollback_token="rb-1",
        policy_before=RecoveryPolicy(),
        policy_after=RecoveryPolicy(backoff=True),
        status="active",
    )
    store.set_delta_status("delta-1", "rolled_back", rollback_reason="manual")
    store.create_delta(
        delta_id="delta-2",
        packet_id="pkt-1",
        packet_sha256="abc",
        scope="s",
        rollback_token="rb-2",
        policy_before=RecoveryPolicy(),
        policy_after=RecoveryPolicy(backoff=True),
        status="active",
    )
    assert store.active_delta_for_packet("pkt-1")["delta_id"] == "delta-2"


def test_unknown_delta_status_is_refused(store):
    with pytest.raises(StoreError):
        store.set_delta_status("nope", "active")


def test_audit_log_is_append_only(store):
    store.append_audit("quarantined", packet_id="pkt-1", reason="first")
    store.append_audit("absorbed", packet_id="pkt-1", delta_id="delta-1", reason="second")
    events = store.audit_log()
    assert [e["event"] for e in events] == ["quarantined", "absorbed"]
    assert [e["id"] for e in events] == sorted(e["id"] for e in events)
    assert all(e["actor"] == "local" for e in events)
    assert not hasattr(store, "delete_audit")
    assert not hasattr(store, "update_audit")


def test_unknown_audit_event_is_refused(store):
    with pytest.raises(StoreError):
        store.append_audit("absorbed_by_magic", packet_id="pkt-1")


def test_audit_events_are_the_documented_set():
    assert set(AUDIT_EVENTS) == {
        "quarantined",
        "applied_pending_check",
        "absorbed",
        "check_failed_rolled_back",
        "rolled_back",
        "rejected_local",
    }
    assert set(PACKET_STATES) == {"quarantined", "absorbed", "rejected_local"}
    assert set(DELTA_STATES) == {
        "applied_pending_check",
        "active",
        "check_failed_rolled_back",
        "rolled_back",
    }


def test_audit_log_filters_by_packet(store):
    store.append_audit("quarantined", packet_id="pkt-1")
    store.append_audit("quarantined", packet_id="pkt-2")
    assert [e["packet_id"] for e in store.audit_log("pkt-1")] == ["pkt-1"]


def test_state_survives_a_new_store_instance(tmp_path):
    state_dir = tmp_path / "state"
    first = HostStore(state_dir)
    packet = demo_packet()
    first.put_packet(packet, provenance="local-demo:1")
    first.set_policy("timeout_handling", RecoveryPolicy(backoff=True, max_attempts=4))
    first.create_delta(
        delta_id="delta-1",
        packet_id=packet["id"],
        packet_sha256=sha256_of(packet),
        scope="timeout_handling",
        rollback_token="rb-1",
        policy_before=RecoveryPolicy(),
        policy_after=RecoveryPolicy(backoff=True, max_attempts=4),
        status="active",
    )
    first.append_audit("absorbed", packet_id=packet["id"], delta_id="delta-1")
    first.close()

    second = HostStore(state_dir)
    try:
        assert second.get_packet(packet["id"])["state"] == "quarantined"
        assert second.get_policy("timeout_handling").to_dict() == {
            "backoff": True,
            "base_backoff_ms": 100,
            "max_attempts": 4,
            "drop_stale_partials": False,
        }
        assert second.get_delta("delta-1")["status"] == "active"
        assert [e["event"] for e in second.audit_log()] == ["quarantined", "absorbed"]
    finally:
        second.close()


def test_status_summary_counts(store):
    packet = demo_packet()
    store.put_packet(packet)
    store.create_delta(
        delta_id="delta-1",
        packet_id=packet["id"],
        packet_sha256=sha256_of(packet),
        scope="timeout_handling",
        rollback_token="rb-1",
        policy_before=RecoveryPolicy(),
        policy_after=RecoveryPolicy(backoff=True),
        status="active",
    )
    summary = store.status()
    assert summary["packets"]["total"] == 1
    assert summary["packets"]["by_state"] == {"quarantined": 1}
    assert summary["deltas"]["by_status"] == {"active": 1}
    assert summary["deltas"]["active"][0]["delta_id"] == "delta-1"
    assert summary["audit_events"] == 1


def test_database_is_a_plain_sqlite_file(tmp_path):
    state_dir = tmp_path / "state"
    store = HostStore(state_dir)
    store.put_packet(demo_packet())
    store.close()
    conn = sqlite3.connect(str(state_dir / DB_NAME))
    try:
        rows = conn.execute("SELECT packet_id, state FROM packets").fetchall()
    finally:
        conn.close()
    assert rows == [(demo_packet()["id"], "quarantined")]
