"""Unit tests for the experiment-10 E/S/F switch matrix and token identity."""

from __future__ import annotations

import pytest

from experiments.combination_ablation import sim
from experiments.combination_ablation.stream import (
    PROBATION_TASKS,
    SLOT_TASKS,
    build_stream,
    draw_timeline,
    shuffled_envelopes,
)


def _states(seed: int, run: int):
    timeline = draw_timeline(seed, run)
    base = build_stream(seed, run, timeline)
    v2 = shuffled_envelopes(base)
    cache = sim.EvalCache(base.run_seed)
    states = {}
    for label in sim.ARM_ORDER:
        stream = v2 if label == "V2" else base
        states[label] = sim.run_arm(label, seed, run, timeline, stream, cache)
    return timeline, base, v2, states, cache


@pytest.fixture(scope="module")
def run101():
    return sim.simulate_run(42, 101)


@pytest.fixture(scope="module")
def states101():
    return _states(42, 101)


# ---------------------------------------------------------------------------
# Arms and off states (§4)
# ---------------------------------------------------------------------------


def test_all_arms_have_registered_labels_and_switches():
    assert sim.FACTORIAL_ARMS == ("none", "E", "S", "F", "ES", "EF", "SF", "ESF")
    assert sim.ARM_ORDER[8:] == ("V1", "V2")
    assert [sim.ARMS[a].name for a in sim.ARM_ORDER] == [
        "all_off", "expiry_only", "selection_only", "fastpath_only",
        "expiry_selection", "expiry_fastpath", "selection_fastpath",
        "expiry_selection_fastpath", "content_stub", "envelope_shuffled_esf",
    ]
    switches = {
        "none": (False, False, False), "E": (True, False, False),
        "S": (False, True, False), "F": (False, False, True),
        "ES": (True, True, False), "EF": (True, False, True),
        "SF": (False, True, True), "ESF": (True, True, True),
        "V1": (False, False, False), "V2": (True, True, True),
    }
    for arm, (e, s, f) in switches.items():
        cfg = sim.ARMS[arm]
        assert (cfg.expiry, cfg.selection, cfg.fastpath) == (e, s, f), arm
    assert sim.ARMS["V1"].stub and not sim.ARMS["V1"].shuffle
    assert sim.ARMS["V2"].shuffle and not sim.ARMS["V2"].stub


def test_off_states_produce_no_events_or_charges(run101):
    for label, ep in run101["arms"].items():
        cfg = sim.ARMS[label]
        if not cfg.expiry:
            assert ep["expired_rejection"] == 0, label
            assert ep["expiry_revert"] == 0, label
            assert ep["overhead_parts"]["expiry_read_tokens"] == 0, label
        if not cfg.selection:
            assert ep["s_choice_differs_off_order"] == 0, label
            assert ep["overhead_parts"]["s_order_tokens"] == 0, label
        if not cfg.fastpath:
            assert ep["fast_path_reached"] == 0, label
            assert ep["fast_reject"] == ep["fast_accept"] == 0, label
            assert ep["fast_path_routes"] == 0, label
            assert ep["overhead_parts"]["claim_read_tokens"] == 0, label
            assert ep["overhead_parts"]["fast_accept_absorb_tokens"] == 0, label
            assert ep["overhead_parts"]["spot_check_tokens"] == 0, label
            assert ep["gate_attempts"] == 20 - ep["expired_rejection"], label


def test_all_arms_run_and_shared_timeline(states101, run101):
    timeline, base, v2, states, _cache = states101
    assert set(states) == set(sim.ARM_ORDER)
    assert set(run101["arms"]) == set(sim.ARM_ORDER)
    for label, state in states.items():
        assert state.label == label
        assert state.seed == 42 and state.run == 101
        assert len(state.task_successes) == 100
        assert state.stream.timeline == timeline
        ep = run101["arms"][label]
        assert ep["t_shift"] == timeline.t_shift
        assert ep["detected"] == timeline.detected
        assert ep["bump"] == timeline.bump
        assert ep["expiry_revert"] == state.count("expiry_revert")
        if label != "V2":
            assert state.stream is base
        else:
            assert state.stream is v2
    # V2 keeps ids/content of the base stream and only its four envelopes move.
    assert [p["id"] for p in v2.packets] == [p["id"] for p in base.packets]
    assert [p["content"] for p in v2.packets] == [p["content"] for p in base.packets]
    assert v2.variant == "envelope_shuffled_esf"
    assert all(run101["arms"][a]["variant"] == "base" for a in sim.ARM_ORDER if a != "V2")


def test_s_off_uses_shared_fixed_order_and_no_envelope_read(states101):
    _timeline, base, _v2, states, _cache = states101
    expected = []
    tried = set()
    for task in SLOT_TASKS:
        arrived = [p for p in base.arrived(task) if p["id"] not in tried]
        first = next(base.packet_of(pid) for pid in base.fixed_order
                     if pid in {p["id"] for p in arrived})
        expected.append((task, first["id"]))
        tried.add(first["id"])
    for label, state in states.items():
        if sim.ARMS[label].selection:
            continue
        assert [(s["task"], s["packet_id"]) for s in state.selections] == expected, label
        assert state.tokens["s_order_tokens"] == 0, label
        assert state.count("s_choice_differs_off_order") == 0, label
    assert len(expected) == 20
    assert expected[0][0] == 11 and expected[-1][0] == 68


def test_s_on_counterfactual_and_order_charge_are_consistent(states101):
    _timeline, _base, _v2, states, _cache = states101
    for label, state in states.items():
        if not sim.ARMS[label].selection:
            continue
        differs = sum(1 for s in state.selections
                      if s["packet_id"] != s["off_order_first"])
        assert differs == state.count("s_choice_differs_off_order"), label
        assert differs <= len(state.selections) <= 20, label
        assert state.tokens["s_order_tokens"] > 0, label


def test_e_off_has_no_expiry_rejections_and_e_on_counts_each_expired_selection(
        states101, run101):
    _timeline, _base, _v2, states, _cache = states101
    for label, state in states.items():
        if not sim.ARMS[label].expiry:
            assert state.count("expired_rejection") == 0
            assert state.count("expiry_revert") == 0
            continue
        expired_events = [e for e in state.events if e["event"] == "expired_rejection"]
        assert len(expired_events) == state.count("expired_rejection")
        # Expired packets are marked tried and consume the slot: every slot
        # selects exactly one candidate, so there are exactly 20 selections.
        assert len(state.selections) == 20
        assert state.tokens["expiry_read_tokens"] >= 0


def test_v1_uses_the_stub_and_never_installs(states101):
    _timeline, _base, _v2, states, _cache = states101
    state = states["V1"]
    assert state.config.stub and not state.config.expiry
    assert state.host.model.name == "stub-empty-derive"
    assert state.count("policy_changes") == 0
    assert state.installed is None
    assert state.count("gate_attempts") == 20
    assert all(rec.status == "rejected" for rec in state.host.log)
    # All-off means no claim, expiry or ordering overhead.
    assert sum(state.tokens[k] for k in (
        "s_order_tokens", "expiry_read_tokens", "claim_read_tokens",
        "fast_accept_absorb_tokens", "spot_check_tokens", "rollback_replay_tokens",
    )) == 0


def test_f_off_every_non_expired_candidate_goes_to_full_gate(run101):
    for label, ep in run101["arms"].items():
        if sim.ARMS[label].fastpath:
            continue
        assert ep["gate_attempts"] + ep["expired_rejection"] == 20, label
        assert ep["fast_path_reached"] == 0, label
        assert ep["overhead_parts"]["claim_read_tokens"] == 0, label


def test_f_on_route_counts_and_gate_attempts(run101):
    for label, ep in run101["arms"].items():
        if not sim.ARMS[label].fastpath:
            continue
        assert ep["fast_path_reached"] == 20 - ep["expired_rejection"], label
        assert ep["fast_path_routes"] == ep["fast_reject"] + ep["fast_accept"], label
        assert ep["fast_path_rate"] == pytest.approx(
            ep["fast_path_routes"] / ep["fast_path_reached"]), label
        assert ep["spot_check_pass"] == ep["fast_accept_installed"], label
        assert ep["spot_check_fail"] == ep["escalations"], label
        assert ep["spot_check_pass"] <= ep["fast_accept"], label
        # A fast accept that fails spot check escalates to the same full gate.
        assert ep["gate_attempts"] <= ep["fast_path_reached"], label


def test_e_revert_has_priority_over_due_probation():
    # This trace has both a fast-accept probation and an expiry revert.  On the
    # affected task the E revert closes the probation; no probation verdict runs.
    _timeline, _base, _v2, states, _cache = _states(42, 0)
    state = states["ESF"]
    closed = [e for e in state.events if e["event"] == "probation_closed_expiry"]
    assert closed, "test trace should exercise probation_closed_expiry"
    for event in closed:
        same_task = [e for e in state.events if e["task"] == event["task"]]
        assert any(e["event"] == "expiry_reverted" for e in same_task)
        assert not any(e["event"] == "probation_rolled_back" for e in same_task)
    assert state.count("probation_closed_expiry") == len(closed)
    assert state.probation is None
    assert state.count("expiry_revert") >= 1


def test_probation_is_checked_two_tasks_after_install():
    _timeline, _base, _v2, states, _cache = _states(42, 101)
    for state in states.values():
        for event in state.events:
            if event["event"] not in ("probation_passed", "probation_rolled_back"):
                continue
            opened = [e for e in state.events
                      if e["packet_id"] == event["packet_id"]
                      and e["event"] == "spot_check_pass"
                      and e["task"] < event["task"]]
            assert opened, event
            assert event["task"] - opened[-1]["task"] == PROBATION_TASKS
    # Spacing of the fixed slot tasks: a check at t+2 lands before the next slot.
    assert all(b - a == 3 for a, b in zip(SLOT_TASKS, SLOT_TASKS[1:]))
    assert PROBATION_TASKS == 2


def test_token_identity_in_all_ten_arms(run101):
    for label, ep in run101["arms"].items():
        assert ep["total_tokens"] == (
            ep["task_tokens"] + ep["gate_tokens"] + ep["overhead_tokens"]
        ), label
        assert ep["verification_tokens"] == ep["gate_tokens"] + ep["overhead_tokens"], label
        assert ep["total_tokens"] == ep["task_tokens"] + ep["verification_tokens"], label
        assert ep["overhead_tokens"] == sum(ep["overhead_parts"].values()), label
        assert all(v >= 0 for v in ep["overhead_parts"].values()), label
        assert ep["rollbacks"]["total"] == (
            ep["rollbacks"]["gate"] + ep["rollbacks"]["probation"]
            + ep["rollbacks"]["expiry"]
        ), label


def test_token_identity_on_the_other_pilot_run():
    run = sim.simulate_run(42, 100)
    for label, ep in run["arms"].items():
        assert ep["total_tokens"] == (
            ep["task_tokens"] + ep["gate_tokens"] + ep["overhead_tokens"]
        ), label
        assert ep["verification_tokens"] == ep["gate_tokens"] + ep["overhead_tokens"], label


def test_run_is_deterministic_and_endpoints_are_json_serialisable(run101):
    import json

    again = sim.simulate_run(42, 101)
    assert again == run101
    assert isinstance(json.dumps(run101), str)
    assert run101["arms"] == run101["arms"]


def test_harm_configuration_is_not_an_extra_arm():
    assert "H" not in sim.ARM_ORDER
    assert all("stress_cost" not in p["id"] for p in build_stream(42, 101).packets)
