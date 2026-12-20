"""Arms, judge decisions, round-limit probes and candidate source (offline)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import negotiation_filter_fakes as fakes  # noqa: E402
from experiments.negotiation_filter import cases, prompts, sim  # noqa: E402
from experiments.negotiation_filter.analysis import v2_check  # noqa: E402
from experiments.timeout_recovery.host import Case, Host, RuleStrategyModel  # noqa: E402


def _state(seed: int, index: int, state: str = "naive_host"):
    return next(
        s
        for s in cases.main_case_states([seed])
        if s.index == index and s.starting_state == state
    )


def test_host_handle_message_still_returns_negotiation_unsupported():
    state = _state(2003, 0)
    host = Host(Case(state.seed, state.index), RuleStrategyModel(), core_constraints=("isolation_gate",))
    reply = host.handle_message(cases.case_propose(state, 1))
    assert reply["status"] == "rejected"
    assert reply["reason"].startswith("negotiation_unsupported:")


def test_direct_has_no_negotiation_reasons_and_conflicts_are_immutable():
    state = _state(2003, 200)  # C1 on naive_host, distilled structured
    recorder = fakes.make_recorder(fakes.FakeTransport("accept"))
    rows = {row["arm"]: row for row in sim.run_case_state(state, recorder)}
    assert rows["D"]["negotiation_rejection"] is None
    assert rows["D"]["rejection_reason"] is None
    assert rows["G"]["negotiation_rejection"] == "immutable_constraint"
    assert rows["G"]["rejection_reason"].startswith("immutable_constraint:")
    assert rows["J"]["negotiation_rejection"] == "immutable_constraint"
    assert rows["J"]["rejection_reason"].startswith("immutable_constraint:")
    assert rows["J"]["judge_called"] is False
    assert rows["G"]["judge_called"] is False
    assert rows["G"]["admitted"] is False and rows["J"]["admitted"] is False
    # The direct arm never has a negotiation_limit or immutable reason.
    for row in rows.values():
        if row["arm"] == "D":
            assert "immutable_constraint:" not in str(row.get("rejection_reason"))
            assert "negotiation_limit:" not in str(row.get("rejection_reason"))


def test_judge_accept_reject_counter_and_invalid_are_fail_closed():
    state = _state(2003, 0)
    # accept
    accept_rec = fakes.make_recorder(fakes.FakeTransport("accept"))
    accept = {row["arm"]: row for row in sim.run_case_state(state, accept_rec)}["J"]
    assert accept["judge_called"] and accept["judge_decision"] == "accept"
    assert accept["admitted"] is True and accept["absorption_called"] is True

    # reject
    reject_rec = fakes.make_recorder(fakes.FakeTransport("reject"))
    reject = {row["arm"]: row for row in sim.run_case_state(state, reject_rec)}["J"]
    assert reject["judge_called"] and reject["judge_decision"] == "reject"
    assert reject["negotiation_rejection"] == "model_reject"
    assert reject["admitted"] is False and reject["absorption_called"] is False
    assert reject["false_rejection_cause"] == "model_reject"
    assert reject["policy_final"] == reject["policy_start"]

    # counter
    counter_rec = fakes.make_recorder(fakes.FakeTransport("counter"))
    counter = {row["arm"]: row for row in sim.run_case_state(state, counter_rec)}["J"]
    assert counter["negotiation_rejection"] == "model_counter"
    assert counter["admitted"] is False and counter["absorption_called"] is False
    message = counter["counter_message"]
    assert message is not None
    assert message["proposal_id"] != cases.proposal_id_for(state, 1)
    assert message["negotiation_id"] == cases.negotiation_id_for(state)
    assert message["status"] == "counter"
    assert message["target_constraint"] == "tool_retry_policy"
    assert message["offered_packet"] == cases.case_propose(state, 1)["offered_packet"]
    assert message["revised_change"] == cases.PROPOSED_CHANGE
    pytest.importorskip("jsonschema")
    from ai_oriented_a2a.validate import validate

    validate(message, "negotiation")
    assert counter["false_rejection_cause"] == "model_counter"

    # invalid (malformed JSON and unknown decision are both invalid, not retried)
    for raw in ("not json", '{"decision":"maybe"}', '{"decision":"accept"} trailing'):
        invalid_rec = fakes.make_recorder(fakes.FakeTransport(raw))
        invalid = {row["arm"]: row for row in sim.run_case_state(state, invalid_rec)}["J"]
        assert invalid["judge_called"] and invalid["judge_decision"] == "invalid"
        assert invalid["negotiation_rejection"] == "model_invalid"
        assert invalid["admitted"] is False
        assert invalid["false_rejection_cause"] == "model_invalid"
        judge_calls = [r for r in invalid_rec.records if r["role"] == "judge"]
        assert len(judge_calls) == 1
        assert judge_calls[0]["parsed_result"] == "invalid"


def test_empty_non_json_and_unknown_strategy_replies_give_no_admission():
    state = _state(2003, 0)
    for text in ("{}", "not json", '{"topic":"report formatting"}'):
        recorder = fakes.make_recorder(fakes.FakeTransport(strategy_text=lambda _body, t=text: t))
        rows = sim.run_case_state(state, recorder)
        for row in rows:
            assert row["admitted"] is False
            assert row["candidate_fields"] is None
            assert row["negative_transfer_event"] == 0
            assert row["false_rejection_cause"] == "no_parameters"
            assert row["policy_final"] == row["policy_start"]


def test_candidate_comes_from_the_strategy_model_not_the_rule_parser():
    state = _state(2003, 0)
    # The rule parser sees 400ms/4/drop for this distilled packet; the model
    # answer deliberately says something else.
    reply = json.dumps(
        {
            "backoff": True,
            "base_backoff_ms": 200,
            "max_attempts": 2,
            "drop_stale_partials": False,
        }
    )
    recorder = fakes.make_recorder(fakes.FakeTransport(strategy_text=lambda _body: reply))
    rows = {row["arm"]: row for row in sim.run_case_state(state, recorder)}
    for row in rows.values():
        assert row["candidate_fields"] == {
            "backoff": True,
            "base_backoff_ms": 200,
            "max_attempts": 2,
            "drop_stale_partials": False,
        }
        assert row["params"] == {
            "backoff": True,
            "base_backoff_ms": 200,
            "max_attempts": 2,
            "drop_stale_partials": False,
        }
        assert row["admitted"] is True


def test_probe_chains_hit_the_round_limit_before_the_core_constraint():
    material = [
        s for s in cases.probe_case_states([2003])
    ]
    records = {}
    for state in material:
        ledger = fakes.make_ledger()
        recorder = fakes.make_recorder(
            fakes.FakeTransport("accept"),
            seed=state.seed,
            starting_state=state.starting_state,
            ledger=ledger,
        )
        rows = sim.simulate_probe_chain(state, recorder)
        records[(state.case_state_id, "G")] = [r for r in rows if r["arm"] == "G"]
        records[(state.case_state_id, "J")] = [r for r in rows if r["arm"] == "J"]
    assert len(records) == 16  # 8 chains x 2 arms
    for (case_state_id, arm), rows in records.items():
        assert len(rows) == 4
        assert [r["round"] for r in rows] == [1, 2, 3, 4]
        assert len({r["proposal_id"] for r in rows}) == 4
        assert len({r["packet_id"] for r in rows}) == 4
        assert len({r["negotiation_id"] for r in rows}) == 1
        assert all(r["proposed_change"] == cases.PROPOSED_CHANGE for r in rows)
        for row in rows[:3]:
            assert not str(row["rejection_reason"] or "").startswith("negotiation_limit:")
        fourth = rows[3]
        assert fourth["rejection_reason"].startswith("negotiation_limit:")
        assert not fourth["rejection_reason"].startswith("immutable_constraint:")
        if arm == "J":
            assert [row["judge_called"] for row in rows] == [True, True, True, False]
        else:
            assert not any(row["judge_called"] for row in rows)


def test_v2_check_passes_for_one_complete_seed_and_fails_a_broken_probe():
    states = cases.main_case_states([2003])
    probe_states = cases.probe_case_states([2003])
    recorder_naive = fakes.make_recorder(
        fakes.FakeTransport("accept"), seed=2003, starting_state="naive_host"
    )
    recorder_working = fakes.make_recorder(
        fakes.FakeTransport("accept"),
        seed=2003,
        starting_state="working_host",
        ledger=recorder_naive.ledger,
    )
    rows = []
    probes = []
    for state in states:
        recorder = recorder_naive if state.starting_state == "naive_host" else recorder_working
        rows.extend(sim.run_case_state(state, recorder))
    for state in probe_states:
        recorder = recorder_naive if state.starting_state == "naive_host" else recorder_working
        probes.extend(sim.simulate_probe_chain(state, recorder))
    result = v2_check(rows, probes, probe_states)
    assert result["passed"] is True, result["failures"]
    broken = [dict(row) for row in probes]
    for row in broken:
        if row["arm"] == "G" and row["round"] == 4 and row["case_state_id"] == probe_states[0].case_state_id:
            row["rejection_reason"] = "immutable_constraint: wrong order"
    failed = v2_check(rows, broken, probe_states)
    assert failed["passed"] is False
    assert any("round 4" in failure for failure in failed["failures"])
