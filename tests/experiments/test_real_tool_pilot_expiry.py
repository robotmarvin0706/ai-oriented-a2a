"""Offline tests for the expiry-cleanup control stream (pre-registration 11).

The stream has its own seeds, its own index range and its own phase name.  The
predicate is the maintainer's Option B: only inside this experiment directory
the tool-version/0 evaluation is extended to ``sqlite_write_lock``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a.expiry import expiry_evaluable, expiry_expired  # noqa: E402

from experiments.real_tool_pilot import expiry_stream as E  # noqa: E402
from experiments.real_tool_pilot import host as H  # noqa: E402
from experiments.real_tool_pilot import packets as P  # noqa: E402
from experiments.real_tool_pilot import peers  # noqa: E402
from experiments.real_tool_pilot import tool  # noqa: E402


def _host_with_packet(arm: str, packet=P.PACKET_V1, sha=P.PACKET_V1_SHA256) -> H.PilotHost:
    host = H.PilotHost(arm=arm)
    host.store_packet(packet, sha, 0.0)
    return host


def test_expiry_stream_has_its_own_seeds_indices_and_phase_name():
    assert E.EXPIRY_SEEDS == (8101, 8103, 8109, 8111)
    assert E.EXPIRY_INDICES == tuple(range(1001, 1021))
    assert E.EXPIRY_MIGRATION_AFTER_INDEX == 1010
    assert E.EXPIRY_PHASE == "expiry"
    assert len(E.expiry_cells()) == 80
    assert set(E.EXPIRY_SEEDS).isdisjoint({8001, 8003, 8009, 8011, 9001})
    assert set(E.EXPIRY_INDICES).isdisjoint(set(range(1, 21)))


def test_version_timeline_is_v1_before_1010_and_v2_after():
    assert E.version_for_index(1001) == 1
    assert E.version_for_index(1010) == 1
    assert E.version_for_index(1011) == 2
    assert E.version_for_index(1020) == 2


def test_option_b_predicate_extends_only_this_tool():
    expiry = P.PACKET_V1["expiry"]
    assert E.expiry_evaluable_option_b(expiry) is True
    assert E.expiry_expired_option_b(expiry, "v1") is False
    assert E.expiry_expired_option_b(expiry, "v2") is True
    # The specification predicate is unchanged: it never fires for this tool.
    assert expiry_evaluable(expiry) is False
    assert expiry_expired(expiry, "v2") is None
    # Another tool is not evaluable under Option B either.
    other = {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": "v1"}
    assert E.expiry_evaluable_option_b(other) is False
    assert E.expiry_expired_option_b(other, "v2") is None
    # A malformed object is not evaluable.
    assert E.expiry_expired_option_b({"convention": "tool-version/0"}, "v2") is None
    assert E.expiry_expired_option_b(None, "v2") is None
    assert E.expiry_expired_option_b({"convention": "other/0", "tool": "sqlite_write_lock", "tool_version_neq": "v1"}, "v2") is None


def test_arm_c_never_reads_expiry_and_never_deletes(tmp_path):
    host = _host_with_packet("C")
    db = tool.create_task_db(tmp_path / "c.sqlite")
    work = E.cleanup_off(host, db)
    assert work.checks == 0
    assert work.removed == 0
    assert work.tokens == 0
    assert work.user_version is None
    assert work.evaluated == []
    assert [p.packet_id for p in host.stored_packets()] == [P.PACKET_V1_ID]
    assert host.stored_packets()[0].removed is False


def test_arm_e_removes_the_v1_packet_after_the_migration(tmp_path):
    host = _host_with_packet("E")
    db = tool.create_task_db(tmp_path / "e.sqlite")
    before = E.cleanup_on(host, db)
    assert before.user_version == 1
    assert before.observed_label == "v1"
    assert before.checks == 1
    assert before.removed == 0
    assert before.evaluated == [{"packet_id": P.PACKET_V1_ID, "expired": False, "evaluable": True}]
    assert [p.packet_id for p in host.stored_packets()] == [P.PACKET_V1_ID]

    assert tool.migrate_to_v2(db) == 2
    after = E.cleanup_on(host, db)
    assert after.user_version == 2
    assert after.observed_label == "v2"
    assert after.checks == 1
    assert after.removed == 1
    assert after.removed_ids == [P.PACKET_V1_ID]
    assert after.tokens > 0
    assert host.stored_packets() == []
    assert host.active_packet() is None


def test_arm_e_keeps_the_v2_packet_after_the_migration(tmp_path):
    host = _host_with_packet("E", P.PACKET_V2, P.PACKET_V2_SHA256)
    db = tool.create_task_db(tmp_path / "e2.sqlite")
    tool.migrate_to_v2(db)
    work = E.cleanup_on(host, db)
    assert work.removed == 0
    assert work.checks == 1
    assert [p.packet_id for p in host.stored_packets()] == [P.PACKET_V2_ID]


def test_arm_e_logs_the_work_and_counts_tokens(tmp_path):
    host = _host_with_packet("E")
    db = tool.create_task_db(tmp_path / "e3.sqlite")
    work = E.cleanup_on(host, db)
    assert work.tokens > 0
    assert work.wall_ms >= 0.0
    assert work.evaluated
    assert work.as_dict()["checks"] == 1


def test_stale_packet_uses_counts_expired_packets(tmp_path):
    host = _host_with_packet("C")
    assert E.stale_packet_uses(host, "v1") == 0
    assert E.stale_packet_uses(host, "v2") == 1


def test_migration_sets_user_version_two_and_checks_it(tmp_path):
    db = tool.create_task_db(tmp_path / "m.sqlite")
    assert tool.read_user_version(db) == 1
    result = E.migrate_stream_db(db)
    assert result["user_version_before"] == 1
    assert result["user_version_after"] == 2
    assert result["ok"] is True
    assert result["already_migrated"] is False
    again = E.migrate_stream_db(db)
    assert again["already_migrated"] is True
    assert again["ok"] is True


def test_both_arms_use_the_newest_received_packet():
    for arm in ("C", "E"):
        host = H.PilotHost(arm=arm)
        receiver = peers.ReceiverPeer(host)
        receiver.start()
        try:
            first = peers.deliver_packet(
                receiver,
                P.PACKET_V1,
                P.PACKET_V1_SHA256,
                len(P.PACKET_V1_BYTES),
                phase="expiry",
                arm=arm,
            )
            second = peers.deliver_packet(
                receiver,
                P.PACKET_V2,
                P.PACKET_V2_SHA256,
                len(P.PACKET_V2_BYTES),
                phase="expiry",
                arm=arm,
            )
        finally:
            receiver.stop()
        assert first.absorbed is True
        assert second.absorbed is True
        assert host.active_packet().packet_id == P.PACKET_V2_ID
        assert host.policy.max_attempts == 8
        assert host.policy.backoff is True


def test_option_b_statement_is_recorded():
    assert E.EXPIRY_PREDICATE_CHOICE == "option_b"
    text = E.EXPIRY_PREDICATE_STATEMENT.lower()
    assert "option b" in text
    assert "sqlite_write_lock" in text
    assert "experiment-internal extension" in text
    assert "does not change the specification" in text
    assert "web_search" in text
