"""Stacked partial-field deltas on one scope and rollback recomputation.

Two deltas on the same scope can each declare only a subset of the recovery
parameters. Rolling one back must recompute the scope policy from the scope
baseline plus the remaining active deltas, each replayed with its **own**
parsed parameters, so a field that only the rolled back delta introduced does
not stay in force.
"""

from __future__ import annotations

import json

import pytest

from conftest import DEMO_PACKET, load_json

from ai_oriented_a2a.recovery import parse_recovery_params
from reference_host.checks import RecoveryPolicy
from reference_host.gate import GateError, absorb, rollback
from reference_host.store import HostStore

SCOPE = "timeout_handling"


def partial_packet(packet_id: str, recovery_policy: dict) -> dict:
    """A demo packet whose content states exactly ``recovery_policy``.

    The text fields of the demo fixture would add parameters of their own, so
    ``content`` is replaced with the structured object only.
    """
    packet = load_json(DEMO_PACKET)
    packet["id"] = packet_id
    packet["content"] = {"recovery_policy": dict(recovery_policy)}
    return packet


def _quarantine(store: HostStore, packet: dict) -> None:
    store.put_packet(packet, state="quarantined", local_reason="isolated: test")


def _absorb(store: HostStore, packet: dict, scope: str = SCOPE) -> dict:
    _quarantine(store, packet)
    result = absorb(store, packet["id"], scope)
    assert result["status"] == "absorbed", result
    return result


def _backoff_packet(packet_id: str) -> dict:
    return partial_packet(packet_id, {"backoff": True})


def _attempts_packet(packet_id: str) -> dict:
    return partial_packet(packet_id, {"max_attempts": 6})


def _stale_packet(packet_id: str) -> dict:
    return partial_packet(packet_id, {"drop_stale_partials": True})


# ---------------------------------------------------------------------------
# The packets parse to exactly the intended subset
# ---------------------------------------------------------------------------


def test_stacked_partial_packets_parse_to_their_own_subset():
    first = _backoff_packet("pkt-stacked-1")
    second = _attempts_packet("pkt-stacked-2")

    params_first, _ = parse_recovery_params(first["content"])
    params_second, _ = parse_recovery_params(second["content"])

    assert params_first == {"backoff": True}
    assert params_second == {"max_attempts": 6}
    assert "max_attempts" not in params_first
    assert "backoff" not in params_second


def test_stacked_delta_stores_its_own_parsed_params(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-params-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-params-2"))

    assert store.get_delta(first["delta_id"])["parsed_params"] == {"backoff": True}
    assert store.get_delta(second["delta_id"])["parsed_params"] == {"max_attempts": 6}


# ---------------------------------------------------------------------------
# Scenario A: roll back the first delta, the second stays active
# ---------------------------------------------------------------------------


def test_stacked_rollback_of_the_first_delta_drops_only_its_field(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-a-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-a-2"))
    assert store.get_policy(SCOPE).to_dict() == {
        "backoff": True,
        "base_backoff_ms": 100,
        "max_attempts": 6,
        "drop_stale_partials": False,
    }

    out = rollback(store, first["delta_id"], "undo the backoff delta")

    assert out["status"] == "rolled_back"
    assert out["restored_verified"] is True
    policy = store.get_policy(SCOPE).to_dict()
    assert policy["backoff"] is False
    assert policy["max_attempts"] == 6
    assert policy == out["policy_restored"]
    assert store.get_delta(first["delta_id"])["status"] == "rolled_back"
    assert store.get_delta(second["delta_id"])["status"] == "active"
    assert [d["delta_id"] for d in store.active_deltas(SCOPE)] == [second["delta_id"]]


# ---------------------------------------------------------------------------
# Scenario B: roll back the second delta, the first stays active
# ---------------------------------------------------------------------------


def test_stacked_rollback_of_the_second_delta_keeps_the_first_field(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-b-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-b-2"))

    out = rollback(store, second["delta_id"], "undo the max_attempts delta")

    assert out["status"] == "rolled_back"
    assert out["restored_verified"] is True
    policy = store.get_policy(SCOPE).to_dict()
    assert policy["backoff"] is True
    assert policy["max_attempts"] == RecoveryPolicy().max_attempts == 1
    assert store.get_delta(first["delta_id"])["status"] == "active"
    assert store.get_delta(second["delta_id"])["status"] == "rolled_back"


# ---------------------------------------------------------------------------
# Scenario C: roll back both, the scope returns to the baseline
# ---------------------------------------------------------------------------


def test_stacked_rollback_of_both_deltas_restores_the_baseline(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-c-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-c-2"))

    out_first = rollback(store, first["delta_id"], "undo the backoff delta")
    out_second = rollback(store, second["delta_id"], "undo the max_attempts delta")

    assert out_first["status"] == "rolled_back"
    assert out_second["status"] == "rolled_back"
    assert out_second["restored_verified"] is True
    assert store.get_policy(SCOPE).to_dict() == RecoveryPolicy().to_dict()
    assert store.active_deltas(SCOPE) == []
    assert store.get_packet("pkt-stacked-c-1")["state"] == "quarantined"
    assert store.get_packet("pkt-stacked-c-2")["state"] == "quarantined"


# ---------------------------------------------------------------------------
# Three stacked deltas, the middle one rolled back
# ---------------------------------------------------------------------------


def test_stacked_three_deltas_rolling_back_the_middle_one(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-m-1"))
    middle = _absorb(store, _attempts_packet("pkt-stacked-m-2"))
    last = _absorb(store, _stale_packet("pkt-stacked-m-3"))
    assert store.get_policy(SCOPE).to_dict() == {
        "backoff": True,
        "base_backoff_ms": 100,
        "max_attempts": 6,
        "drop_stale_partials": True,
    }

    out = rollback(store, middle["delta_id"], "undo the middle delta")

    assert out["status"] == "rolled_back"
    assert out["restored_verified"] is True
    policy = store.get_policy(SCOPE).to_dict()
    assert policy == {
        "backoff": True,
        "base_backoff_ms": 100,
        "max_attempts": 1,
        "drop_stale_partials": True,
    }
    assert store.get_delta(middle["delta_id"])["status"] == "rolled_back"
    assert [d["delta_id"] for d in store.active_deltas(SCOPE)] == [
        first["delta_id"],
        last["delta_id"],
    ]
    assert store.get_packet("pkt-stacked-m-2")["state"] == "quarantined"
    assert store.get_packet("pkt-stacked-m-1")["state"] == "absorbed"
    assert store.get_packet("pkt-stacked-m-3")["state"] == "absorbed"


def test_stacked_three_deltas_rolling_back_the_first_one(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-f-1"))
    _absorb(store, _attempts_packet("pkt-stacked-f-2"))
    _absorb(store, _stale_packet("pkt-stacked-f-3"))

    out = rollback(store, first["delta_id"], "undo the first delta")

    assert out["restored_verified"] is True
    assert store.get_policy(SCOPE).to_dict() == {
        "backoff": False,
        "base_backoff_ms": 100,
        "max_attempts": 6,
        "drop_stale_partials": True,
    }


# ---------------------------------------------------------------------------
# The baseline is the scope policy before any delta, not the delta's own
# policy_before
# ---------------------------------------------------------------------------


def test_stacked_rollback_uses_the_scope_baseline_not_the_delta_policy_before(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-base-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-base-2"))
    # The second delta's policy_before already carries backoff=True.
    assert store.get_delta(second["delta_id"])["policy_before"]["backoff"] is True

    rollback(store, first["delta_id"], "undo the backoff delta")
    rollback(store, second["delta_id"], "undo the max_attempts delta")

    assert store.get_policy(SCOPE).to_dict() == RecoveryPolicy().to_dict()


def test_stacked_rollback_keeps_other_scopes_untouched(store):
    other = _absorb(store, _backoff_packet("pkt-stacked-other"), scope="other_scope")
    first = _absorb(store, _backoff_packet("pkt-stacked-scope-1"))
    _absorb(store, _attempts_packet("pkt-stacked-scope-2"))

    rollback(store, first["delta_id"], "undo the backoff delta")

    assert store.get_policy("other_scope").to_dict() == other["policy_after"]
    assert store.get_delta(other["delta_id"])["status"] == "active"


# ---------------------------------------------------------------------------
# Legacy rows: no parsed_params stored, derived from the delta's own packet
# ---------------------------------------------------------------------------


def test_stacked_rollback_derives_params_for_a_legacy_delta_row(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-legacy-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-legacy-2"))
    # Simulate a row written before the parsed_params column existed.
    with store._lock:
        with store._conn:
            store._conn.execute(
                "UPDATE deltas SET parsed_params_json = NULL WHERE delta_id = ?",
                (second["delta_id"],),
            )
    assert store.get_delta(second["delta_id"])["parsed_params"] is None

    out = rollback(store, first["delta_id"], "undo the backoff delta")

    assert out["restored_verified"] is True
    policy = store.get_policy(SCOPE).to_dict()
    assert policy["backoff"] is False
    assert policy["max_attempts"] == 6


def test_stacked_rollback_of_a_legacy_delta_keeps_the_other_field(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-legacy-3"))
    second = _absorb(store, _attempts_packet("pkt-stacked-legacy-4"))
    with store._lock:
        with store._conn:
            store._conn.execute(
                "UPDATE deltas SET parsed_params_json = NULL WHERE delta_id = ?",
                (first["delta_id"],),
            )

    out = rollback(store, second["delta_id"], "undo the max_attempts delta")

    assert out["restored_verified"] is True
    policy = store.get_policy(SCOPE).to_dict()
    assert policy["backoff"] is True
    assert policy["max_attempts"] == 1


# ---------------------------------------------------------------------------
# Refusals still change nothing
# ---------------------------------------------------------------------------


def test_stacked_rollback_of_an_unknown_delta_changes_nothing(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-refuse-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-refuse-2"))
    before_audit = store.audit_log()
    before_policy = store.get_policy(SCOPE).to_dict()

    with pytest.raises(Exception):
        rollback(store, "delta-nope", "manual check")

    assert store.audit_log() == before_audit
    assert store.get_policy(SCOPE).to_dict() == before_policy
    assert store.get_delta(first["delta_id"])["status"] == "active"
    assert store.get_delta(second["delta_id"])["status"] == "active"


def test_stacked_rollback_result_is_json_serialisable(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-json-1"))
    _absorb(store, _attempts_packet("pkt-stacked-json-2"))
    out = rollback(store, first["delta_id"], "undo the backoff delta")
    assert json.loads(json.dumps(out)) == out


# ---------------------------------------------------------------------------
# Insertion-order tie-break: two stacked deltas with the same applied_at
# ---------------------------------------------------------------------------

TIED_APPLIED_AT = "2024-01-01T00:00:00.000Z"


def _tie_applied_at(store: HostStore, *delta_ids: str) -> None:
    """Force the same ``applied_at`` on the given deltas.

    ``applied_at`` has millisecond precision, so two absorbs in a row can
    share it; the tie-break is then the insertion order (the SQLite rowid),
    which is what these tests pin down.
    """
    with store._lock:
        with store._conn:
            for delta_id in delta_ids:
                store._conn.execute(
                    "UPDATE deltas SET applied_at = ? WHERE delta_id = ?",
                    (TIED_APPLIED_AT, delta_id),
                )


def test_stacked_deltas_expose_their_rowid_for_the_tie_break(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-tie-rowid-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-tie-rowid-2"))

    rowid_first = store.get_delta(first["delta_id"])["rowid"]
    rowid_second = store.get_delta(second["delta_id"])["rowid"]

    assert isinstance(rowid_first, int)
    assert isinstance(rowid_second, int)
    assert rowid_first < rowid_second
    assert store.active_delta_for_packet("pkt-stacked-tie-rowid-1")["rowid"] == rowid_first
    assert [d["rowid"] for d in store.list_deltas(SCOPE)] == [rowid_first, rowid_second]


def test_stacked_deltas_with_the_same_applied_at_replay_in_insertion_order(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-tie-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-tie-2"))
    _tie_applied_at(store, first["delta_id"], second["delta_id"])

    deltas = store.list_deltas(SCOPE)
    assert [d["applied_at"] for d in deltas] == [TIED_APPLIED_AT, TIED_APPLIED_AT]
    assert [d["delta_id"] for d in deltas] == [first["delta_id"], second["delta_id"]]
    assert [d["rowid"] for d in deltas] == sorted(d["rowid"] for d in deltas)


def test_stacked_deltas_with_the_same_applied_at_ignore_the_delta_id_order(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-tie-id-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-tie-id-2"))
    _tie_applied_at(store, first["delta_id"], second["delta_id"])
    # Rename the deltas so that the delta_id order is the opposite of the
    # insertion order: only the rowid tie-break can still produce the
    # insertion order.
    with store._lock:
        with store._conn:
            store._conn.execute(
                "UPDATE deltas SET delta_id = ? WHERE delta_id = ?",
                ("delta-zzz-first", first["delta_id"]),
            )
            store._conn.execute(
                "UPDATE deltas SET delta_id = ? WHERE delta_id = ?",
                ("delta-aaa-second", second["delta_id"]),
            )

    deltas = store.list_deltas(SCOPE)

    assert [d["delta_id"] for d in deltas] == ["delta-zzz-first", "delta-aaa-second"]
    assert [d["rowid"] for d in deltas] == sorted(d["rowid"] for d in deltas)
    assert [d["applied_at"] for d in deltas] == [TIED_APPLIED_AT, TIED_APPLIED_AT]


def test_stacked_rollback_with_tied_applied_at_uses_the_insertion_order(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-tie-rb-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-tie-rb-2"))
    _tie_applied_at(store, first["delta_id"], second["delta_id"])

    out = rollback(store, second["delta_id"], "undo the max_attempts delta")

    assert out["restored_verified"] is True
    assert out["remaining_active_deltas"] == [first["delta_id"]]
    policy = store.get_policy(SCOPE).to_dict()
    assert policy["backoff"] is True
    assert policy["max_attempts"] == RecoveryPolicy().max_attempts == 1
    assert store.get_delta(first["delta_id"])["status"] == "active"
    assert store.get_delta(second["delta_id"])["status"] == "rolled_back"


def test_stacked_scope_baseline_with_tied_applied_at_is_the_earliest_inserted(store):
    first = _absorb(store, _backoff_packet("pkt-stacked-tie-base-1"))
    second = _absorb(store, _attempts_packet("pkt-stacked-tie-base-2"))
    _tie_applied_at(store, first["delta_id"], second["delta_id"])
    # The earliest inserted delta is the one whose policy_before is the scope
    # baseline, even though its delta_id sorts after the other one.
    assert store.get_delta(first["delta_id"])["policy_before"] == RecoveryPolicy().to_dict()
    assert store.get_delta(second["delta_id"])["policy_before"]["backoff"] is True

    rollback(store, first["delta_id"], "undo the backoff delta")
    rollback(store, second["delta_id"], "undo the max_attempts delta")

    assert store.get_policy(SCOPE).to_dict() == RecoveryPolicy().to_dict()
