"""Re-delivery of a packet that was already absorbed.

A peer may send the same ``packet_id`` again, with the same or with a
different payload. Once the packet is absorbed (or has an active delta) the
stored row is the record of what was absorbed: a re-delivery must not
overwrite the packet JSON, the sha256, the state or the reply that was sent,
and it must not touch the scope policy or the active delta. The duplicate is
noted in the audit log and the receiver still answers ``isolated``.
"""

from __future__ import annotations

import copy

from conftest import audit_events, demo_packet

from reference_host.checks import RecoveryPolicy
from reference_host.gate import absorb
from reference_host.receiver import ISOLATED_REASON, ReferenceReceiver
from reference_host.store import DUPLICATE_DELIVERY_REASON, HostStore, sha256_of

SCOPE = "timeout_handling"


def _quarantine(store: HostStore, packet: dict) -> None:
    store.put_packet(packet, state="quarantined", local_reason="isolated: test")


def _absorbed(store: HostStore, packet: dict, scope: str = SCOPE) -> dict:
    """Store ``packet``, absorb it and return the absorb result."""
    _quarantine(store, packet)
    result = absorb(store, packet["id"], scope)
    assert result["status"] == "absorbed", result
    return result


def _modified(packet: dict) -> dict:
    """The same packet_id with a different payload."""
    other = copy.deepcopy(packet)
    other["content"]["recovery_policy"] = {
        "backoff": False,
        "base_backoff_ms": 999,
        "max_attempts": 9,
        "drop_stale_partials": False,
    }
    other["content"]["compressed_signal"] = "a different recommendation entirely"
    return other


def _snapshot(store: HostStore, packet_id: str) -> dict:
    """Everything a re-delivery must leave alone."""
    stored = store.get_packet(packet_id)
    return {
        "state": stored["state"],
        "packet": stored["packet"],
        "sha256": stored["sha256"],
        "reply_sent": stored["reply_sent"],
        "provenance": stored["provenance"],
        "local_reason": stored["local_reason"],
        "received_at": stored["received_at"],
        "policy": store.get_policy(SCOPE).to_dict(),
        "active_deltas": [d["delta_id"] for d in store.active_deltas(SCOPE)],
    }


# ---------------------------------------------------------------------------
# HostStore.put_packet: the stored row of an absorbed packet is frozen
# ---------------------------------------------------------------------------


def test_redelivery_through_put_packet_keeps_the_absorbed_row(store):
    packet = demo_packet()
    result = _absorbed(store, packet)
    before = _snapshot(store, packet["id"])
    assert before["state"] == "absorbed"
    assert before["sha256"] == sha256_of(packet)

    store.put_packet(
        _modified(packet),
        reply_sent={"packet_ref": packet["id"], "status": "isolated", "reason": "x"},
        provenance="local-demo:redelivery",
        state="quarantined",
        local_reason="isolated: re-delivered",
    )

    after = _snapshot(store, packet["id"])
    assert after == before
    assert after["state"] == "absorbed"
    assert after["packet"] == packet
    assert after["sha256"] == sha256_of(packet)
    assert store.get_delta(result["delta_id"])["status"] == "active"
    assert store.get_policy(SCOPE).to_dict() == result["policy_after"]


def test_redelivery_through_put_packet_is_noted_in_the_audit_log(store):
    packet = demo_packet()
    _absorbed(store, packet)
    before_events = audit_events(store, packet["id"])

    store.put_packet(_modified(packet), state="quarantined", local_reason="isolated: x")

    events = audit_events(store, packet["id"])
    assert events[: len(before_events)] == before_events
    assert events[len(before_events):] == ["quarantined"]
    duplicate = store.audit_log(packet["id"])[-1]
    assert duplicate["reason"] == DUPLICATE_DELIVERY_REASON
    assert duplicate["delta_id"] is None
    assert "absorbed" not in events[len(before_events):]


def test_redelivery_through_put_packet_does_not_undo_the_absorption(store):
    packet = demo_packet()
    result = _absorbed(store, packet)

    for _ in range(3):
        store.put_packet(
            _modified(packet), state="quarantined", local_reason="isolated: again"
        )

    assert store.get_packet(packet["id"])["state"] == "absorbed"
    assert store.get_delta(result["delta_id"])["status"] == "active"
    assert [d["delta_id"] for d in store.active_deltas(SCOPE)] == [result["delta_id"]]
    assert store.get_policy(SCOPE).to_dict() == result["policy_after"]
    # A second absorb is still refused: the active delta is still there.
    assert store.active_delta_for_packet(packet["id"])["delta_id"] == result["delta_id"]


# ---------------------------------------------------------------------------
# Receiver path: the HTTP reply is still isolated, the row is untouched
# ---------------------------------------------------------------------------


def test_redelivery_through_the_receiver_keeps_the_absorbed_row(host, post):
    packet = demo_packet()
    first_reply = post(packet)
    assert first_reply["status"] == "isolated"
    result = absorb(host["store"], packet["id"], SCOPE)
    assert result["status"] == "absorbed", result
    before = _snapshot(host["store"], packet["id"])

    reply = post(_modified(packet))

    assert reply["status"] == "isolated"
    assert reply["packet_ref"] == packet["id"]
    assert reply["reason"] == ISOLATED_REASON
    after = _snapshot(host["store"], packet["id"])
    assert after == before
    assert after["state"] == "absorbed"
    assert after["packet"] == packet
    assert after["sha256"] == sha256_of(packet)
    assert host["store"].get_delta(result["delta_id"])["status"] == "active"
    assert host["store"].get_policy(SCOPE).to_dict() == result["policy_after"]


def test_redelivery_through_the_receiver_handler_keeps_the_absorbed_row(store):
    packet = demo_packet()
    receiver = ReferenceReceiver(store)
    assert receiver.handle_message(packet)["status"] == "isolated"
    result = absorb(store, packet["id"], SCOPE)
    assert result["status"] == "absorbed", result
    before = _snapshot(store, packet["id"])

    reply = receiver.handle_message(_modified(packet))

    assert reply["status"] == "isolated"
    assert _snapshot(store, packet["id"]) == before
    assert store.get_delta(result["delta_id"])["status"] == "active"


# ---------------------------------------------------------------------------
# A packet that is not absorbed but has an active delta
# ---------------------------------------------------------------------------


def test_redelivery_keeps_a_packet_that_is_not_absorbed_but_has_an_active_delta(store):
    packet = demo_packet()
    result = _absorbed(store, packet)
    # A state that is not "absorbed" while the delta is still active: the
    # store allows it (set_packet_state accepts any known state), so the
    # re-delivery guard must not depend on the state alone.
    store.set_packet_state(packet["id"], "quarantined", "manual state change")
    before = _snapshot(store, packet["id"])
    assert before["state"] == "quarantined"
    assert before["active_deltas"] == [result["delta_id"]]

    store.put_packet(
        _modified(packet),
        reply_sent={"packet_ref": packet["id"], "status": "isolated", "reason": "x"},
        state="quarantined",
        local_reason="isolated: re-delivered",
    )

    after = _snapshot(store, packet["id"])
    assert after == before
    assert after["packet"] == packet
    assert after["sha256"] == sha256_of(packet)
    assert store.get_delta(result["delta_id"])["status"] == "active"
    assert store.get_policy(SCOPE).to_dict() == result["policy_after"]
    assert store.audit_log(packet["id"])[-1]["reason"] == DUPLICATE_DELIVERY_REASON


def test_redelivery_through_the_receiver_keeps_a_packet_with_an_active_delta(host, post):
    packet = demo_packet()
    assert post(packet)["status"] == "isolated"
    result = absorb(host["store"], packet["id"], SCOPE)
    assert result["status"] == "absorbed", result
    host["store"].set_packet_state(packet["id"], "rejected_local", "manual state change")
    before = _snapshot(host["store"], packet["id"])

    reply = post(_modified(packet))

    assert reply["status"] == "isolated"
    assert _snapshot(host["store"], packet["id"]) == before
    assert host["store"].get_delta(result["delta_id"])["status"] == "active"


# ---------------------------------------------------------------------------
# A packet that is still quarantined keeps the refresh behaviour
# ---------------------------------------------------------------------------


def test_redelivery_of_a_quarantined_packet_still_refreshes_the_row(store):
    packet = demo_packet()
    _quarantine(store, packet)
    assert store.get_packet(packet["id"])["state"] == "quarantined"

    other = _modified(packet)
    store.put_packet(other, state="quarantined", local_reason="isolated: refreshed")

    stored = store.get_packet(packet["id"])
    assert stored["state"] == "quarantined"
    assert stored["packet"] == other
    assert stored["sha256"] == sha256_of(other)
    assert stored["local_reason"] == "isolated: refreshed"
    assert store.list_deltas() == []
    assert store.get_policy(SCOPE).to_dict() == RecoveryPolicy().to_dict()


def test_redelivery_of_a_quarantined_packet_through_the_receiver_refreshes(host, post):
    packet = demo_packet()
    assert post(packet)["status"] == "isolated"
    other = _modified(packet)

    reply = post(other)

    assert reply["status"] == "isolated"
    stored = host["store"].get_packet(packet["id"])
    assert stored["state"] == "quarantined"
    assert stored["packet"] == other
    assert stored["sha256"] == sha256_of(other)
    assert host["store"].active_deltas() == []
