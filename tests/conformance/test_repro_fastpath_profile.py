"""Parity test: ``ai_oriented_a2a.repro_fastpath`` vs the experiment oracle.

The opt-in helper ``ai_oriented_a2a.repro_fastpath`` (OPTIONAL profile,
``docs/PROFILE_MEASURED_SEMANTICS.md``) packages the guarded ``repro`` fast path
of ``docs/PREREG_BUDGET.md`` §6.1-§6.4 (experiment arm D2). This module checks
that it agrees exactly with the Python oracle
(``experiments.budget.sim``, ``experiments.budget.stream``) on
``tests/conformance/fixtures/repro_cases.json`` and on packets built at test
time from real ``build_stream`` runs. The fixture is not duplicated here.

No Go binary is needed: ``impls/go/repro.go`` is already checked against the
same oracle by ``tests/conformance/test_rules_parity.py``, so library == oracle
implies library == Go. Floats are compared with ``==``; they must be
bit-identical, not merely close.

This module does not use ``start_receiver``, so it adds no implementation ids
to the HTTP conformance parametrization.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a import repro_fastpath as fastpath  # noqa: E402
from experiments.budget.sim import (  # noqa: E402
    probation_threshold,
    reference_of,
    route_for_packet,
)
from experiments.budget.stream import (  # noqa: E402
    ACCEPT_MARGIN,
    ELIGIBILITY_REASONS,
    PROBATION_TOL,
    REFERENCE_MAX,
    REFERENCE_MIN,
    SPOT_CHECK_N,
    build_stream,
    eligibility,
    source_of,
)
from experiments.timeout_recovery.host import (  # noqa: E402
    DSR_THRESHOLD,
    TOTAL_TOKEN_BUDGET,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "repro_cases.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))
ROUTE_CASES = CASES["route_cases"]
THRESHOLD_CASES = CASES["threshold_cases"]
SPOT_CHECK_CASES = CASES["spot_check_cases"]
PROBATION_CASES = CASES["probation_cases"]

#: Host parameters of experiment 3, used by both sides of every comparison.
HOST = {
    "metric": fastpath.EXPERIMENT_METRIC,
    "scenario_ref": fastpath.EXPERIMENT_SCENARIO_REF,
    "model": fastpath.EXPERIMENT_MODEL,
}

#: Stream seeds and runs whose packets are replayed against the oracle.
STREAM_SEEDS = (42, 7)
STREAM_RUNS = (0, 1)
STREAM_REFERENCES = (None, 0.0, 0.3, 0.34, 0.5, 0.7, 0.75, 1.0)


def _names(cases):
    return [case["name"] for case in cases]


# ---------------------------------------------------------------------------
# Python oracle (mirrors tests/conformance/test_rules_parity.py)
# ---------------------------------------------------------------------------


def _py_route(case):
    """Oracle for one route case: ``route``, ``code``, ``value``, ``reference``."""
    episodes = list(case.get("episodes") or [])
    flagged = frozenset(case.get("flagged_sources") or [])
    guard = case.get("guard", True)
    reference = reference_of(episodes)
    route, code, value = route_for_packet(case.get("packet"), reference, flagged, guard=guard)
    return {"route": route, "code": code, "value": value, "reference": reference}


def _py_spot_check(case):
    """Oracle for one spot-check case: the sim's inline §6.4 decision."""
    has_params = bool(case["has_params"])
    successes = case["successes"]
    within_budget = has_params and (
        case["absorb_tokens"] + case["spot_tokens"] <= TOTAL_TOKEN_BUDGET
    )
    budget_rejection = has_params and not within_budget
    if has_params and successes == SPOT_CHECK_N and within_budget:
        return {"install": True, "reason": "", "flag_source": False,
                "budget_rejection": budget_rejection}
    reason = "spot_check_failed" if has_params else "no_recovery_parameters"
    if has_params and not within_budget:
        reason = "spot_check_budget_exceeded"
    return {"install": False, "reason": reason, "flag_source": True,
            "budget_rejection": budget_rejection}


def _py_probation(case):
    """Oracle for one probation case: the sim's inline ``_check_probation`` verdict."""
    theta = probation_threshold(case["reference"], case.get("value"))
    observed = list(case.get("observed") or [])
    observed_sr = sum(1 for success in observed if success) / len(observed) if observed else 0.0
    rolled_back = observed_sr < theta
    return {"theta": theta, "observed_sr": observed_sr, "rolled_back": rolled_back,
            "reason": "probation_claim_not_reproduced" if rolled_back else "",
            "flag_source": rolled_back}


def _py_threshold(case):
    """Oracle for one threshold case: the §6.4 probation threshold."""
    return {"theta": probation_threshold(case["reference"], case.get("value"))}


# ---------------------------------------------------------------------------
# Library side
# ---------------------------------------------------------------------------


def _lib_route(case):
    """The library's route triple plus its own reference for one route case."""
    episodes = list(case.get("episodes") or [])
    flagged = frozenset(case.get("flagged_sources") or [])
    guard = case.get("guard", True)
    reference = fastpath.reference_of(episodes)
    route, code, value = fastpath.route_for_packet(
        case.get("packet"), reference, flagged_sources=flagged, guard=guard, **HOST
    )
    return {"route": route, "code": code, "value": value, "reference": reference}


def _lib_spot_check(case):
    """The library's spot-check verdict as a plain dict."""
    out = fastpath.spot_check_decision(
        case["has_params"], case["successes"], case["absorb_tokens"], case["spot_tokens"]
    )
    return {"install": out.install, "reason": out.reason,
            "flag_source": out.flag_source, "budget_rejection": out.budget_rejection}


def _lib_probation(case):
    """The library's probation verdict as a plain dict."""
    out = fastpath.probation_verdict(
        case["reference"], case.get("value"), case.get("observed") or []
    )
    return {"theta": out.theta, "observed_sr": out.observed_sr,
            "rolled_back": out.rolled_back, "reason": out.reason,
            "flag_source": out.flag_source}


# ---------------------------------------------------------------------------
# Fixture parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", ROUTE_CASES, ids=_names(ROUTE_CASES))
def test_route_case_matches_oracle(case):
    assert _lib_route(case) == _py_route(case)


@pytest.mark.parametrize("case", THRESHOLD_CASES, ids=_names(THRESHOLD_CASES))
def test_threshold_case_matches_oracle(case):
    assert fastpath.probation_threshold(
        case["reference"], case.get("value")
    ) == _py_threshold(case)["theta"]


@pytest.mark.parametrize("case", SPOT_CHECK_CASES, ids=_names(SPOT_CHECK_CASES))
def test_spot_check_case_matches_oracle(case):
    assert _lib_spot_check(case) == _py_spot_check(case)


@pytest.mark.parametrize("case", PROBATION_CASES, ids=_names(PROBATION_CASES))
def test_probation_case_matches_oracle(case):
    assert _lib_probation(case) == _py_probation(case)


@pytest.mark.parametrize("check_flags", (True, False))
@pytest.mark.parametrize("case", ROUTE_CASES, ids=_names(ROUTE_CASES))
def test_eligibility_matches_oracle(case, check_flags):
    flagged = frozenset(case.get("flagged_sources") or [])
    packet = case.get("packet")
    expected = eligibility(packet, flagged, check_flags=check_flags)
    got = fastpath.eligibility(
        packet, flagged_sources=flagged, check_flags=check_flags, **HOST
    )
    assert got == expected


# ---------------------------------------------------------------------------
# Real stream packets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", STREAM_SEEDS)
@pytest.mark.parametrize("run", STREAM_RUNS)
@pytest.mark.parametrize("reference", STREAM_REFERENCES)
def test_stream_packets_match_oracle(seed, run, reference):
    stream = build_stream(seed, run)
    assert len(stream.packets) == 40
    for packet in stream.packets:
        for flagged in (frozenset(), frozenset({source_of(packet)})):
            expected = route_for_packet(packet, reference, flagged)
            got = fastpath.route_for_packet(
                packet, reference, flagged_sources=flagged, **HOST
            )
            assert got == expected


# ---------------------------------------------------------------------------
# Constants and module surface
# ---------------------------------------------------------------------------


def test_constants_match_experiment():
    assert fastpath.DSR_THRESHOLD == DSR_THRESHOLD
    assert fastpath.ACCEPT_MARGIN == ACCEPT_MARGIN
    assert fastpath.SPOT_CHECK_N == SPOT_CHECK_N
    assert fastpath.PROBATION_TOL == PROBATION_TOL
    assert fastpath.REFERENCE_MIN == REFERENCE_MIN
    assert fastpath.REFERENCE_MAX == REFERENCE_MAX
    assert fastpath.TOTAL_TOKEN_BUDGET == TOTAL_TOKEN_BUDGET
    assert fastpath.ELIGIBILITY_REASONS == ELIGIBILITY_REASONS


def test_module_docstrings():
    """This module keeps the conformance convention note; the helper is opt-in."""
    assert "does not use ``start_receiver``" in (__doc__ or "")
    assert "OPTIONAL profile" in (fastpath.__doc__ or "")
    assert "start_receiver" not in (fastpath.__doc__ or "")
