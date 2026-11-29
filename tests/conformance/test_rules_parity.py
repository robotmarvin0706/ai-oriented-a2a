"""Parity test: the Go ``expiry`` and ``repro`` subcommands vs the Python oracle.

``impls/go`` now implements two non-normative receiver helpers next to the
``rank`` subcommand: the ``tool-version/0`` expiry convention of
``docs/PREREG_EXPIRY.md`` §6.1 and the fast-path receiver convention of
``docs/PREREG_BUDGET.md`` §6.1-§6.4 (claim eligibility, the reference SR, the
§6.3 routing table, and the D2 spot-check and probation of §6.4). The Go code
is clean-room: it was written from those PREREG documents only, never from the
experiment code.

This test checks that both subcommands agree exactly with the Python oracle
(``experiments.expiry.sim``, ``experiments.budget.sim``,
``experiments.budget.stream``) on
``tests/conformance/fixtures/expiry_cases.json`` and
``tests/conformance/fixtures/repro_cases.json``, and on a case document built
at test time from real ``build_stream`` packets. Python is only the oracle
here; nothing in this module is a source for the Go code.

The Go binary is built once per module into a pytest ``tmp_path``; set
``A2A_GO_BIN`` to use an existing binary instead. Without Go on ``PATH`` and
without ``A2A_GO_BIN`` the module is skipped, so a CI job without a Go
toolchain does not fail.

This module does not use ``start_receiver``, so it adds no implementation ids
to the HTTP conformance parametrization.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.budget.sim import (  # noqa: E402
    probation_threshold,
    reference_of,
    route_for_packet,
)
from experiments.budget.stream import (  # noqa: E402
    ELIGIBILITY_REASONS,
    SPOT_CHECK_N,
    build_stream,
    eligibility,
    source_of,
)
from experiments.expiry.sim import (  # noqa: E402
    expiry_evaluable,
    expiry_expired,
    expiry_object,
)
from experiments.timeout_recovery.host import TOTAL_TOKEN_BUDGET  # noqa: E402

GO_DIR = REPO / "impls" / "go"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
EXPIRY_FIXTURE = FIXTURE_DIR / "expiry_cases.json"
REPRO_FIXTURE = FIXTURE_DIR / "repro_cases.json"

ROUTE_FAST_REJECT = "fast_reject"
ROUTE_FAST_ACCEPT = "fast_accept"
ROUTE_FULL_GATE = "full_gate"
ROUTES = (ROUTE_FAST_REJECT, ROUTE_FAST_ACCEPT, ROUTE_FULL_GATE)


# ---------------------------------------------------------------------------
# Go binary
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def go_bin(tmp_path_factory):
    """Path to the Go binary under test (built once per module)."""
    env_bin = os.environ.get("A2A_GO_BIN")
    if env_bin:
        path = Path(env_bin)
        if not path.is_file():
            pytest.fail(f"A2A_GO_BIN={env_bin!r} is not a file")
        return str(path)
    go = shutil.which("go")
    if go is None:
        pytest.skip("go is not on PATH and A2A_GO_BIN is not set")
    out = tmp_path_factory.mktemp("go-bin") / "a2a-go"
    proc = subprocess.run(
        [go, "build", "-o", str(out), "."],
        cwd=str(GO_DIR),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        pytest.fail(f"go build failed:\n{proc.stdout}\n{proc.stderr}")
    return str(out)


def _run_go(go_bin, subcommand, cases_path):
    """Run one subcommand on a cases file and return its parsed report."""
    proc = subprocess.run(
        [go_bin, subcommand, "--cases", str(cases_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"{subcommand} failed: {proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _load(path):
    """Read one static JSON fixture and return the document."""
    doc = json.loads(path.read_text())
    assert isinstance(doc, dict), f"{path.name} is not a JSON object"
    assert isinstance(doc.get("description"), str), f"{path.name} has no description"
    return doc


EXPIRY_DOC = _load(EXPIRY_FIXTURE)
REPRO_DOC = _load(REPRO_FIXTURE)
EXPIRY_CASES = EXPIRY_DOC["cases"]
EXPIRY_OBJECTS = EXPIRY_DOC["objects"]
ROUTE_CASES = REPRO_DOC["route_cases"]
THRESHOLD_CASES = REPRO_DOC["threshold_cases"]
SPOT_CHECK_CASES = REPRO_DOC["spot_check_cases"]
PROBATION_CASES = REPRO_DOC["probation_cases"]

EXPIRY_BY_NAME = {case["name"]: case for case in EXPIRY_CASES}
EXPIRY_OBJECTS_BY_NAME = {entry["name"]: entry for entry in EXPIRY_OBJECTS}
ROUTE_BY_NAME = {case["name"]: case for case in ROUTE_CASES}
THRESHOLD_BY_NAME = {case["name"]: case for case in THRESHOLD_CASES}
SPOT_CHECK_BY_NAME = {case["name"]: case for case in SPOT_CHECK_CASES}
PROBATION_BY_NAME = {case["name"]: case for case in PROBATION_CASES}


@pytest.fixture(scope="module")
def expiry_report(go_bin):
    """The Go ``expiry`` report for the static fixture, indexed by case name."""
    doc = _run_go(go_bin, "expiry", EXPIRY_FIXTURE)
    return {entry["name"]: entry for entry in doc["cases"]}, {
        entry["name"]: entry for entry in doc["objects"]
    }


@pytest.fixture(scope="module")
def repro_report(go_bin):
    """The Go ``repro`` report for the static fixture, indexed by case name."""
    doc = _run_go(go_bin, "repro", REPRO_FIXTURE)
    return {
        "route_cases": {entry["name"]: entry for entry in doc["route_cases"]},
        "threshold_cases": {entry["name"]: entry for entry in doc["threshold_cases"]},
        "spot_check_cases": {entry["name"]: entry for entry in doc["spot_check_cases"]},
        "probation_cases": {entry["name"]: entry for entry in doc["probation_cases"]},
    }


def _names(cases):
    return [case["name"] for case in cases]


# ---------------------------------------------------------------------------
# Python oracle: expiry (§6.1 of docs/PREREG_EXPIRY.md)
# ---------------------------------------------------------------------------


def _py_expiry_case(case):
    """Oracle for one expiry case: the sim's evaluable/expired pair."""
    expiry = case.get("expiry")
    observed = case["observed_version"]
    return {"evaluable": expiry_evaluable(expiry), "expired": expiry_expired(expiry, observed)}


# ---------------------------------------------------------------------------
# Python oracle: routes, thresholds, spot check and probation
# (docs/PREREG_BUDGET.md §6.1-§6.4)
# ---------------------------------------------------------------------------


def _py_route(case):
    """Oracle for one route case: ``route``, ``code``, ``value`` and ``reference``.

    ``reference_of`` is §6.2, ``route_for_packet`` is §6.1 checks 1-6 plus §6.3.
    """
    episodes = list(case.get("episodes") or [])
    flagged = frozenset(case.get("flagged_sources") or [])
    guard = case.get("guard", True)
    reference = reference_of(episodes)
    route, code, value = route_for_packet(case.get("packet"), reference, flagged, guard=guard)
    return {"route": route, "code": code, "value": value, "reference": reference}


def _go_route(entry):
    """The four route fields of one Go report entry."""
    return {
        "route": entry["route"],
        "code": entry["code"],
        "value": entry["value"],
        "reference": entry["reference"],
    }


def _py_spot_check(case):
    """Oracle for one D2 spot-check case.

    The sim inlines this decision in ``_guarded_fast_accept``
    (experiments/budget/sim.py), so the expressions of
    docs/PREREG_BUDGET.md §6.4 are mirrored here: a pass installs only with
    recovery parameters, all ``SPOT_CHECK_N`` spot-check episodes successful and
    the absorb block plus the spot-check episodes inside ``TOTAL_TOKEN_BUDGET``;
    every other outcome flags the source and escalates to the full gate.
    """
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
    """Oracle for one probation case.

    The sim inlines this verdict in ``_check_probation`` (experiments/budget/sim.py),
    so docs/PREREG_BUDGET.md §6.4 is mirrored here with ``probation_threshold``:
    an observed SR below theta rolls back, records
    ``probation_claim_not_reproduced`` and flags the source; an empty window has
    an observed SR of 0.
    """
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
# Expiry parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case_name", _names(EXPIRY_CASES))
def test_expiry_case_matches_python(expiry_report, case_name):
    cases, _ = expiry_report
    case = EXPIRY_BY_NAME[case_name]
    got = {"evaluable": cases[case_name]["evaluable"], "expired": cases[case_name]["expired"]}
    expected = _py_expiry_case(case)
    assert got == expected, f"expiry case {case_name!r}: Go {got} != Python {expected}"


@pytest.mark.parametrize("object_name", _names(EXPIRY_OBJECTS))
def test_expiry_object_matches_python(expiry_report, object_name):
    _, objects = expiry_report
    entry = EXPIRY_OBJECTS_BY_NAME[object_name]
    got = objects[object_name]["expiry"]
    expected = expiry_object(entry["tool_version_neq"])
    assert got == expected, f"expiry object {object_name!r}: Go {got} != Python {expected}"


# ---------------------------------------------------------------------------
# Route parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case_name", _names(ROUTE_CASES))
def test_route_case_matches_python(repro_report, case_name):
    cases = repro_report["route_cases"]
    case = ROUTE_BY_NAME[case_name]
    got = _go_route(cases[case_name])
    expected = _py_route(case)
    assert got == expected, f"route case {case_name!r}: Go {got} != Python {expected}"


@pytest.mark.parametrize("case_name", _names(THRESHOLD_CASES))
def test_threshold_case_matches_python(repro_report, case_name):
    cases = repro_report["threshold_cases"]
    case = THRESHOLD_BY_NAME[case_name]
    got = {"theta": cases[case_name]["theta"]}
    expected = _py_threshold(case)
    assert got == expected, f"threshold case {case_name!r}: Go {got} != Python {expected}"


@pytest.mark.parametrize("case_name", _names(SPOT_CHECK_CASES))
def test_spot_check_case_matches_python(repro_report, case_name):
    cases = repro_report["spot_check_cases"]
    case = SPOT_CHECK_BY_NAME[case_name]
    entry = cases[case_name]
    got = {
        "install": entry["install"],
        "reason": entry["reason"],
        "flag_source": entry["flag_source"],
        "budget_rejection": entry["budget_rejection"],
    }
    expected = _py_spot_check(case)
    assert got == expected, f"spot-check case {case_name!r}: Go {got} != Python {expected}"


@pytest.mark.parametrize("case_name", _names(PROBATION_CASES))
def test_probation_case_matches_python(repro_report, case_name):
    cases = repro_report["probation_cases"]
    case = PROBATION_BY_NAME[case_name]
    entry = cases[case_name]
    got = {
        "theta": entry["theta"],
        "observed_sr": entry["observed_sr"],
        "rolled_back": entry["rolled_back"],
        "reason": entry["reason"],
        "flag_source": entry["flag_source"],
    }
    expected = _py_probation(case)
    assert got == expected, f"probation case {case_name!r}: Go {got} != Python {expected}"


# ---------------------------------------------------------------------------
# Parity on real stream packets (cases file built at test time)
# ---------------------------------------------------------------------------

STREAM_SEEDS = (42, 7)
STREAM_RUNS = (1, 2)
STREAM_HISTORIES = {
    "no-history": [],
    "12-successes": [True] * 12,
    "40-mixed": [True] * 24 + [False] * 16,
    "70-mixed": [True] * 35 + [False] * 35,
}


def _stream_route_cases():
    """Route cases over every candidate of four streams, with expected routes."""
    cases = []
    expected = {}
    for seed in STREAM_SEEDS:
        for run in STREAM_RUNS:
            stream = build_stream(seed, run)
            first_source = source_of(stream.packets[0])
            flagged_sets = {"no-flags": [], "first-source": [first_source]}
            for packet in stream.packets:
                for history_name, episodes in STREAM_HISTORIES.items():
                    for flags_name, flagged in flagged_sets.items():
                        for guard in (True, False):
                            name = (
                                f"seed-{seed}-run-{run}-{packet['id']}"
                                f"-{history_name}-{flags_name}-guard-{guard}"
                            )
                            case = {
                                "name": name,
                                "packet": packet,
                                "episodes": list(episodes),
                                "flagged_sources": list(flagged),
                                "guard": guard,
                            }
                            cases.append(case)
                            expected[name] = _py_route(case)
    return cases, expected


def test_stream_packets_match_python(go_bin, tmp_path):
    cases, expected = _stream_route_cases()
    assert cases, "no stream route case was built"
    cases_path = tmp_path / "stream_route_cases.json"
    cases_path.write_text(json.dumps({"route_cases": cases}, indent=2))

    doc = _run_go(go_bin, "repro", cases_path)
    got = doc["route_cases"]
    assert [entry["name"] for entry in got] == [case["name"] for case in cases], (
        "the Go report does not follow the input order"
    )
    mismatches = []
    for entry in got:
        want = expected[entry["name"]]
        have = _go_route(entry)
        if have != want:
            mismatches.append(f"{entry['name']}: Go {have} != Python {want}")
    assert not mismatches, "stream route mismatches:\n" + "\n".join(mismatches[:10])


# ---------------------------------------------------------------------------
# The fixtures must actually exercise the interesting cases
# ---------------------------------------------------------------------------


def test_fixture_covers_every_ineligibility_reason():
    seen = set()
    for case in ROUTE_CASES:
        _, reason = eligibility(
            case.get("packet"), frozenset(case.get("flagged_sources") or []),
            check_flags=case.get("guard", True),
        )
        if reason is not None:
            seen.add(reason)
    missing = set(ELIGIBILITY_REASONS) - seen
    assert not missing, f"route fixture lacks ineligibility reasons: {sorted(missing)}"


def test_fixture_covers_every_route():
    routes = {_py_route(case)["route"] for case in ROUTE_CASES}
    missing = set(ROUTES) - routes
    assert not missing, f"route fixture lacks routes: {sorted(missing)}"


def test_fixture_covers_reference_edge_cases():
    """No reference, exactly 12 episodes and a truncated window must all appear."""
    lengths = {len(case.get("episodes") or []) for case in ROUTE_CASES}
    assert max(lengths) > 60, "route fixture has no history longer than the 60-episode window"
    assert 11 in lengths and 12 in lengths, "route fixture lacks the 11 and 12 episode cases"
    refs = [_py_route(case)["reference"] for case in ROUTE_CASES]
    assert None in refs, "route fixture has no candidate without a reference"
    assert any(ref is not None and ref > 0.9 for ref in refs), "no high reference"
    assert any(ref is not None and ref < 0.1 for ref in refs), "no low reference"


def test_fixture_covers_spot_check_outcomes():
    seen = {_py_spot_check(case)["reason"] for case in SPOT_CHECK_CASES}
    expected = {"", "no_recovery_parameters", "spot_check_failed", "spot_check_budget_exceeded"}
    missing = expected - seen
    assert not missing, f"spot-check fixture lacks outcomes: {sorted(missing)}"
    budgets = {_py_spot_check(case)["budget_rejection"] for case in SPOT_CHECK_CASES}
    assert budgets == {True, False}, "spot-check fixture must cover both budget outcomes"


def test_fixture_covers_both_probation_outcomes():
    rolled_back = [_py_probation(case)["rolled_back"] for case in PROBATION_CASES]
    assert True in rolled_back and False in rolled_back, "probation fixture lacks an outcome"
    values = [case.get("value") for case in PROBATION_CASES]
    assert None in values, "probation fixture has no case without a value"


def test_fixture_covers_threshold_branches():
    """Either branch of ``max(r + 0.05, v - 0.30)`` must win somewhere."""
    reference_wins = value_wins = 0
    for case in THRESHOLD_CASES:
        theta = _py_threshold(case)["theta"]
        if case.get("value") is None:
            continue
        if theta == case["reference"] + 0.05:
            reference_wins += 1
        elif theta == case["value"] - 0.30:
            value_wins += 1
    assert reference_wins >= 1, "no threshold case where the reference branch wins"
    assert value_wins >= 1, "no threshold case where the value branch wins"
    assert any(case.get("value") is None for case in THRESHOLD_CASES), (
        "no threshold case without a value"
    )


def test_expiry_fixture_covers_evaluable_and_expired():
    outcomes = [_py_expiry_case(case) for case in EXPIRY_CASES]
    evaluable = {outcome["evaluable"] for outcome in outcomes}
    expired = {outcome["expired"] for outcome in outcomes}
    assert evaluable == {True, False}, "expiry fixture must have evaluable and unevaluable cases"
    assert expired == {True, False, None}, "expiry fixture must cover expired true, false and null"
    versions = {entry["tool_version_neq"] for entry in EXPIRY_OBJECTS}
    assert {"v1", "v2", ""} <= versions, f"expiry objects lack v1, v2 and the empty version: {versions}"


def test_route_fixture_covers_guard_and_flagged_source():
    """The D2 flag check must be exercised with the guard on and off."""
    flagged_cases = [
        case for case in ROUTE_CASES
        if isinstance(case.get("packet"), dict)
        and source_of(case["packet"]) in (case.get("flagged_sources") or [])
    ]
    assert flagged_cases, "route fixture has no case whose source is flagged"
    guards = {case.get("guard", True) for case in flagged_cases}
    assert guards == {True, False}, f"flagged cases must cover both guards, got {guards}"
