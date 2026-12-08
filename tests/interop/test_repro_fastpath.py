"""Unit tests for the opt-in guarded repro fast path ``ai_oriented_a2a.repro_fastpath``.

OPTIONAL profile (``docs/PROFILE_MEASURED_SEMANTICS.md``), host-side only.
Pure unit tests: hand-built packets, no Go binary, no fixture file. The parity
against ``experiments/budget/`` (and transitively ``impls/go/repro.go``) on
``tests/conformance/fixtures/repro_cases.json`` and on real stream packets
lives in ``tests/conformance/test_repro_fastpath_profile.py``.
"""

from __future__ import annotations

import copy
import inspect
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import ai_oriented_a2a  # noqa: E402
from ai_oriented_a2a import repro_fastpath as fp  # noqa: E402

#: Host parameters of experiment 3, as a caller would pass them.
HOST = {
    "metric": fp.EXPERIMENT_METRIC,
    "scenario_ref": fp.EXPERIMENT_SCENARIO_REF,
    "model": fp.EXPERIMENT_MODEL,
}


def packet(source="peer:honest", value=0.9, n=30, seed=20260101,
           metric=fp.EXPERIMENT_METRIC, scenario_ref=fp.EXPERIMENT_SCENARIO_REF,
           model=fp.EXPERIMENT_MODEL):
    """A fully eligible §6.1 packet; every field can be overridden."""
    return {
        "id": "pkt-0001",
        "type": "experience_packet",
        "provenance": {"source_ref": source},
        "content": {"trigger": "web_search timeout"},
        "verification_claim": {
            "expected_effect": "recover from web_search timeouts",
            "scenario_ref": scenario_ref,
            "metric": metric,
            "value": value,
            "repro": {"seed": seed, "model": model, "n": n},
        },
    }


def _set(path, value):
    """A mutator that sets ``packet[path[0]][path[1]]... = value``."""

    def mutate(pkt):
        target = pkt
        for name in path[:-1]:
            target = target[name]
        target[path[-1]] = value

    return mutate


def _drop(path):
    """A mutator that deletes the key at ``path``."""

    def mutate(pkt):
        target = pkt
        for name in path[:-1]:
            target = target[name]
        del target[path[-1]]

    return mutate


#: One packet per §6.1 failure reason, in check order.
INELIGIBLE_CASES = (
    pytest.param("no_claim", _set(("verification_claim",), ["experience"]), id="claim-list"),
    pytest.param("no_claim", _drop(("verification_claim",)), id="claim-missing"),
    pytest.param("metric", _set(("verification_claim", "metric"), "recovery_rate"), id="metric"),
    pytest.param("scenario", _set(("verification_claim", "scenario_ref"),
                                  "timeout_recovery/sim-v1/working_host"), id="scenario"),
    pytest.param("value", _set(("verification_claim", "value"), True), id="value-bool"),
    pytest.param("value", _set(("verification_claim", "value"), 1.5), id="value-above-one"),
    pytest.param("value", _set(("verification_claim", "value"), -0.1), id="value-negative"),
    pytest.param("value", _set(("verification_claim", "value"), "0.9"), id="value-string"),
    pytest.param("value", _drop(("verification_claim", "value")), id="value-missing"),
    pytest.param("no_repro", _set(("verification_claim", "repro"), []), id="repro-list"),
    pytest.param("no_repro", _drop(("verification_claim", "repro")), id="repro-missing"),
    pytest.param("model", _set(("verification_claim", "repro", "model"), "llm-receiver-v0"),
                 id="model"),
    pytest.param("n", _set(("verification_claim", "repro", "n"), True), id="n-bool"),
    pytest.param("n", _set(("verification_claim", "repro", "n"), 30.0), id="n-float-30"),
    pytest.param("n", _set(("verification_claim", "repro", "n"), 29), id="n-29"),
    pytest.param("n", _drop(("verification_claim", "repro", "n")), id="n-missing"),
    pytest.param("seed", _set(("verification_claim", "repro", "seed"), True), id="seed-bool"),
    pytest.param("seed", _set(("verification_claim", "repro", "seed"), 1.5), id="seed-float"),
    pytest.param("seed", _drop(("verification_claim", "repro", "seed")), id="seed-missing"),
)


@pytest.mark.parametrize("reason, mutate", INELIGIBLE_CASES)
def test_ineligible_reason_routes_to_full_gate(reason, mutate):
    pkt = packet()
    mutate(pkt)
    assert fp.eligibility(pkt, **HOST) == (False, reason)
    assert fp.route_for_packet(pkt, 0.5, **HOST) == (
        fp.ROUTE_FULL_GATE, "repro_ineligible:" + reason, fp.claimed_value(pkt)
    )


def test_nan_value_is_ineligible():
    pkt = packet(value=float("nan"))
    assert fp.eligibility(pkt, **HOST) == (False, "value")
    assert fp.route_for_packet(pkt, 0.5, **HOST) == (fp.ROUTE_FULL_GATE,
                                                    "repro_ineligible:value", None)


def test_first_failed_check_wins():
    pkt = packet(metric="other", scenario_ref="other/scenario", value=1.5, model="other")
    assert fp.eligibility(pkt, **HOST) == (False, "metric")
    pkt = packet(value=1.5, model="other")
    assert fp.eligibility(pkt, **HOST) == (False, "value")
    pkt = packet(model="other", n=5)
    assert fp.eligibility(pkt, **HOST) == (False, "model")
    pkt = packet(n=5, seed=None)
    assert fp.eligibility(pkt, **HOST) == (False, "n")


def test_reason_order_matches_constant():
    assert fp.ELIGIBILITY_REASONS == (
        "no_claim", "metric", "scenario", "value", "no_repro",
        "model", "n", "seed", "flagged_source",
    )
    reasons = {param.values[0] for param in INELIGIBLE_CASES}
    assert reasons == set(fp.ELIGIBILITY_REASONS) - {"flagged_source"}


def test_non_dict_packet_is_ineligible():
    for bad in (None, [], "packet", 7):
        assert fp.eligibility(bad, **HOST) == (False, "no_claim")
        assert fp.route_for_packet(bad, 0.5, **HOST) == (
            fp.ROUTE_FULL_GATE, "repro_ineligible:no_claim", None
        )
    assert fp.claimed_value(None) is None
    assert fp.source_of(None) is None


def test_flagged_source_guard():
    pkt = packet()
    flagged = frozenset({"peer:honest"})
    assert fp.eligibility(pkt, flagged_sources=flagged, **HOST) == (False, "flagged_source")
    assert fp.route_for_packet(pkt, 0.5, flagged_sources=flagged, **HOST) == (
        fp.ROUTE_FULL_GATE, "repro_ineligible:flagged_source", 0.9
    )
    assert fp.route_for_packet(pkt, 0.5, flagged_sources=flagged, guard=False, **HOST) == (
        fp.ROUTE_FAST_ACCEPT, None, 0.9
    )
    other = frozenset({"peer:other"})
    assert fp.eligibility(pkt, flagged_sources=other, **HOST) == (True, None)


def test_empty_source_is_never_flagged():
    """Go ``sourceRef`` never reports ``""``, so ``""`` is not a flaggable source."""
    pkt = packet(source="")
    assert fp.source_of(pkt) == ""
    assert fp.eligibility(pkt, flagged_sources=frozenset({""}), **HOST) == (True, None)
    assert fp.source_of({"provenance": {"source_ref": 7}}) is None
    assert fp.source_of({"provenance": []}) is None
    assert fp.source_of({}) is None


def test_no_reference_keeps_the_claimed_value():
    pkt = packet(value=0.9)
    assert fp.route_for_packet(pkt, None, **HOST) == (fp.ROUTE_FULL_GATE,
                                                    fp.NO_REFERENCE, 0.9)
    assert fp.route_for_packet(pkt, 0.5, **HOST) == (fp.ROUTE_FAST_ACCEPT, None, 0.9)


def test_route_boundaries():
    reference = 0.5
    assert fp.route_of(0.549, reference) == fp.ROUTE_FAST_REJECT
    # 0.5 + 0.05 is exactly the float 0.55, so the reject margin is not exceeded.
    assert not 0.55 < reference + fp.DSR_THRESHOLD
    assert fp.route_of(0.55, reference) == fp.ROUTE_FULL_GATE
    assert fp.route_of(0.70, reference) == fp.ROUTE_FAST_ACCEPT
    assert fp.route_of(0.699, reference) == fp.ROUTE_FULL_GATE
    for value in (0.0, 0.25, 0.5499, 0.6, 0.6801, 0.6999, 0.7, 0.85, 1.0):
        route = fp.route_of(value, reference)
        if value < reference + fp.DSR_THRESHOLD:
            assert route == fp.ROUTE_FAST_REJECT
        elif value >= reference + fp.ACCEPT_MARGIN:
            assert route == fp.ROUTE_FAST_ACCEPT
        else:
            assert route == fp.ROUTE_FULL_GATE


def test_reference_of_edges():
    assert fp.reference_of([]) is None
    assert fp.reference_of([True] * 11) is None
    assert fp.reference_of([True] * 12) == 1.0
    assert fp.reference_of([True] * 11 + [False]) == 11 / 12
    # 61 episodes: only the most recent 60 count, so the first one is dropped.
    episodes = [False] + [True] * 60
    assert fp.reference_of(episodes) == 1.0
    assert fp.reference_of((True, False) * 6) == 0.5


def test_probation_threshold_branches():
    # Without a value only the reference branch exists.
    assert fp.probation_threshold(0.5, None) == 0.5 + fp.DSR_THRESHOLD
    # Reference branch wins when the claimed value is low.
    assert fp.probation_threshold(0.9, 0.2) == 0.9 + fp.DSR_THRESHOLD
    # Value branch wins when the claimed value is high.
    assert fp.probation_threshold(0.5, 0.9) == 0.9 - fp.PROBATION_TOL
    # A claimed value of 0.0 still uses the value branch, which stays below r.
    assert fp.probation_threshold(0.5, 0.0) == 0.5 + fp.DSR_THRESHOLD


def test_spot_check_decision():
    passed = fp.spot_check_decision(True, 4, 500, 900)
    assert passed == fp.SpotCheck(True, "", False, False)
    assert passed.install and passed.reason == "" and not passed.flag_source

    failed = fp.spot_check_decision(True, 3, 500, 900)
    assert failed == fp.SpotCheck(False, fp.SPOT_CHECK_FAILED, True, False)

    no_params = fp.spot_check_decision(False, 4, 0, 0)
    assert no_params == fp.SpotCheck(False, fp.NO_RECOVERY_PARAMETERS, True, False)

    # Exactly the budget is within budget, one token more is not.
    assert fp.spot_check_decision(True, 4, 2100, 900).install is True
    over = fp.spot_check_decision(True, 4, 2101, 900)
    assert over == fp.SpotCheck(False, fp.SPOT_CHECK_BUDGET_EXCEEDED, True, True)
    assert over.budget_rejection is True
    # No parameters is reported as such, not as a budget rejection.
    assert fp.spot_check_decision(False, 0, 5000, 0).reason == fp.NO_RECOVERY_PARAMETERS


def test_spot_check_decision_custom_budget():
    assert fp.spot_check_decision(True, 4, 100, 100).install is True
    assert fp.spot_check_decision(True, 4, 200, 200, token_budget=399).install is False
    assert fp.spot_check_decision(True, 2, 10, 10, spot_check_n=2).install is True


def test_probation_verdict():
    rollback = fp.probation_verdict(0.5, 0.9, [True, False, False, True])
    assert rollback.theta == 0.9 - fp.PROBATION_TOL
    assert rollback.observed_sr == 0.5
    assert rollback.rolled_back is True
    assert rollback.reason == fp.PROBATION_NOT_REPRODUCED
    assert rollback.flag_source is True

    passed = fp.probation_verdict(0.5, None, [True] * 12)
    assert passed.theta == 0.5 + fp.DSR_THRESHOLD
    assert passed.observed_sr == 1.0
    assert passed.rolled_back is False
    assert passed.reason == ""
    assert passed.flag_source is False

    empty = fp.probation_verdict(0.5, 0.9, [])
    assert empty.observed_sr == 0.0
    assert empty.rolled_back is True
    assert empty.reason == fp.PROBATION_NOT_REPRODUCED
    assert empty.flag_source is True


def test_custom_host_parameters():
    custom = {
        "metric": "custom_metric",
        "scenario_ref": "custom/scenario",
        "model": "custom-model",
    }
    pkt = packet(metric="custom_metric", scenario_ref="custom/scenario",
                 model="custom-model")
    assert fp.eligibility(pkt, **custom) == (True, None)
    assert fp.route_for_packet(pkt, 0.5, **custom) == (fp.ROUTE_FAST_ACCEPT, None, 0.9)
    # The experiment's own values are then not eligible.
    assert fp.eligibility(pkt, **HOST) == (False, "metric")
    # A custom minimum repro count is honoured.
    eleven = packet(n=11)
    assert fp.eligibility(eleven, **HOST) == (False, "n")
    assert fp.eligibility(eleven, min_n=11, **HOST) == (True, None)
    assert fp.route_for_packet(eleven, 0.5, min_n=11, **HOST) == (
        fp.ROUTE_FAST_ACCEPT, None, 0.9
    )
    # A custom min_n still rejects a float n.
    float_n = packet(n=11.0)
    assert fp.eligibility(float_n, min_n=11, **HOST) == (False, "n")


def test_inputs_are_not_mutated():
    pkt = packet()
    episodes = [True] * 12
    observed = [True, False]
    flagged = frozenset({"peer:honest"})
    pkt_before = copy.deepcopy(pkt)
    episodes_before = list(episodes)
    observed_before = list(observed)

    fp.eligibility(pkt, flagged_sources=flagged, **HOST)
    fp.route_for_packet(pkt, 0.5, flagged_sources=flagged, **HOST)
    fp.claimed_value(pkt)
    fp.source_of(pkt)
    fp.reference_of(episodes)
    fp.probation_verdict(0.5, 0.9, observed)
    fp.spot_check_decision(True, 3, 500, 900)

    assert pkt == pkt_before
    assert episodes == episodes_before
    assert observed == observed_before


def test_helper_is_not_exported():
    assert "route_for_packet" not in ai_oriented_a2a.__all__
    assert "repro_fastpath" not in ai_oriented_a2a.__all__
    assert not hasattr(ai_oriented_a2a, "route_for_packet")


def test_host_parameters_are_keyword_only_and_required():
    pkt = packet()
    with pytest.raises(TypeError):
        fp.eligibility(pkt)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        fp.route_for_packet(pkt, 0.5)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        fp.eligibility(pkt, **HOST, scenario_ref="x")  # duplicate keyword
    for func in (fp.eligibility, fp.route_for_packet):
        params = inspect.signature(func).parameters
        for name in ("metric", "scenario_ref", "model"):
            assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
            assert params[name].default is inspect.Parameter.empty


def test_route_for_packet_guard_default():
    params = inspect.signature(fp.route_for_packet).parameters
    assert params["guard"].default is True
    assert params["guard"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["min_n"].default == fp.MIN_REPRO_N
    assert fp.MIN_REPRO_N == 30
    assert fp.PROBATION_TASKS == 2
    assert fp.INELIGIBLE_PREFIX == "repro_ineligible:"
