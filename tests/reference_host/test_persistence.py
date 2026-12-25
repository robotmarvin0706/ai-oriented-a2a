"""Persistence across a restart: packets, deltas, policies and the audit log."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, demo_packet, regression_packet

from reference_host.checks import RecoveryPolicy
from reference_host.gate import absorb, rollback
from reference_host.store import HostStore


def test_quarantined_packets_survive_a_reload(tmp_path):
    state_dir = tmp_path / "state"
    packet = demo_packet()
    first = HostStore(state_dir)
    first.put_packet(packet, provenance="local-demo:1")
    first.close()

    second = HostStore(state_dir)
    try:
        stored = second.get_packet(packet["id"])
        assert stored["packet"] == packet
        assert stored["state"] == "quarantined"
        assert stored["provenance"] == "local-demo:1"
    finally:
        second.close()


def test_active_deltas_survive_a_reload(tmp_path):
    state_dir = tmp_path / "state"
    packet = demo_packet()
    first = HostStore(state_dir)
    first.put_packet(packet)
    result = absorb(first, packet["id"], "timeout_handling")
    first.close()

    second = HostStore(state_dir)
    try:
        delta = second.get_delta(result["delta_id"])
        assert delta["status"] == "active"
        assert delta["scope"] == "timeout_handling"
        assert delta["policy_after"] == result["policy_after"]
        assert second.get_policy("timeout_handling").to_dict() == result["policy_after"]
        assert second.get_packet(packet["id"])["state"] == "absorbed"
    finally:
        second.close()


def test_policies_survive_a_reload(tmp_path):
    state_dir = tmp_path / "state"
    policy = RecoveryPolicy(
        backoff=True, base_backoff_ms=400, max_attempts=4, drop_stale_partials=True
    )
    first = HostStore(state_dir)
    first.set_policy("timeout_handling", policy)
    first.close()

    second = HostStore(state_dir)
    try:
        assert second.get_policy("timeout_handling").to_dict() == policy.to_dict()
    finally:
        second.close()


def test_audit_log_survives_a_reload(tmp_path):
    state_dir = tmp_path / "state"
    packet = demo_packet()
    first = HostStore(state_dir)
    first.put_packet(packet)
    absorb(first, packet["id"], "timeout_handling")
    first.close()

    second = HostStore(state_dir)
    try:
        events = [e["event"] for e in second.audit_log()]
        assert events == ["quarantined", "applied_pending_check", "absorbed"]
    finally:
        second.close()


def test_rollback_after_a_reload(tmp_path):
    state_dir = tmp_path / "state"
    packet = demo_packet()
    first = HostStore(state_dir)
    first.put_packet(packet)
    result = absorb(first, packet["id"], "timeout_handling")
    first.close()

    second = HostStore(state_dir)
    try:
        out = rollback(second, result["delta_id"], "after restart")
        assert out["status"] == "rolled_back"
        assert out["restored_verified"] is True
        assert second.get_policy("timeout_handling").to_dict() == RecoveryPolicy().to_dict()
        assert second.get_packet(packet["id"])["state"] == "quarantined"
    finally:
        second.close()


def test_a_failed_delta_stays_failed_after_a_reload(tmp_path):
    state_dir = tmp_path / "state"
    good = demo_packet()
    bad = regression_packet()
    first = HostStore(state_dir)
    first.put_packet(good)
    absorb(first, good["id"], "timeout_handling")
    first.put_packet(bad)
    result = absorb(first, bad["id"], "timeout_handling")
    assert result["status"] == "rejected"
    first.close()

    second = HostStore(state_dir)
    try:
        delta = second.get_delta(result["delta_id"])
        assert delta["status"] == "check_failed_rolled_back"
        assert delta["restored_verified"] is True
        assert second.get_packet(bad["id"])["state"] == "rejected_local"
        assert second.active_delta_for_packet(bad["id"]) is None
    finally:
        second.close()


def test_state_is_readable_from_a_fresh_interpreter(tmp_path):
    """A separate process reads the same state directory back."""
    state_dir = tmp_path / "state"
    packet = demo_packet()
    store = HostStore(state_dir)
    store.put_packet(packet)
    result = absorb(store, packet["id"], "timeout_handling")
    store.close()

    script = (
        "import json, sys;"
        "from reference_host.store import HostStore;"
        "s = HostStore(sys.argv[1]);"
        "print(json.dumps({"
        "'packets': [p['packet_id'] for p in s.list_packets()],"
        "'active': [d['delta_id'] for d in s.active_deltas()],"
        "'policy': s.get_policy('timeout_handling').to_dict(),"
        "'audit': [e['event'] for e in s.audit_log()],"
        "}))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(state_dir)],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["packets"] == [packet["id"]]
    assert data["active"] == [result["delta_id"]]
    assert data["policy"] == result["policy_after"]
    assert data["audit"] == ["quarantined", "applied_pending_check", "absorbed"]


def test_two_store_instances_see_the_same_state(tmp_path):
    state_dir = tmp_path / "state"
    first = HostStore(state_dir)
    second = HostStore(state_dir)
    try:
        packet = demo_packet()
        first.put_packet(packet)
        assert second.get_packet(packet["id"]) is not None
        result = absorb(first, packet["id"], "timeout_handling")
        assert second.get_delta(result["delta_id"])["status"] == "active"
    finally:
        first.close()
        second.close()


def test_the_database_file_is_the_only_state(tmp_path):
    state_dir = tmp_path / "state"
    store = HostStore(state_dir)
    store.put_packet(demo_packet())
    store.close()
    files = sorted(p.name for p in state_dir.iterdir())
    assert "host.db" in files
    assert all(name.startswith("host.db") for name in files), files
