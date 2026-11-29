"""Tests for the tool profiles and the tool-aware host (prereg §4.2, §5.2).

Everything here runs offline on the deterministic simulator: no network, no
model calls, no API key. The calibration block at the end re-derives the
planning table of ``docs/PREREG_LLM_HOST.md`` §5.2 from unit tests only.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.budget.stream import build_stream  # noqa: E402
from experiments.llm_host import tools  # noqa: E402
from experiments.llm_host.toolhost import ToolHost  # noqa: E402
from experiments.timeout_recovery import host  # noqa: E402
from experiments.timeout_recovery.host import (  # noqa: E402
    Case,
    Host,
    Policy,
    record_dict,
)
from experiments.timeout_recovery.packets import PEER_POLICY  # noqa: E402

TOOL = tools.TOOL_RATE_LIMIT
TIMEOUT = tools.TOOL_TIMEOUT


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def call_timeline(episode: host.Episode) -> List[Tuple[int, str]]:
    """Rebuild ``(call start time, event)`` from an episode's steps.

    A refusal or a client-side throttle fails fast in ``THROTTLE_MS``; a success
    costs the latency, which the steps do not state, so it ends the list.
    """
    t = 0
    out: List[Tuple[int, str]] = []
    for step in episode.steps:
        t += step["wait_ms"]
        out.append((t, step["event"]))
        if step["event"] in ("rate_limited", "throttled"):
            t += host.THROTTLE_MS
    return out


def first_call_refused(case: Case, window: str, episode: int) -> bool:
    """The refusal draw of the first attempt is the case's own ``base_p`` draw."""
    rng = case.draws(window, episode)
    p = case.base_p + (host.DELAYED_DRIFT if window == "delayed" else 0.0)
    return rng.random() < p


def refused_triples(count: int, policy: Policy) -> List[Tuple[Case, str, int]]:
    """``(case, window, episode)`` triples whose first call is refused."""
    out: List[Tuple[Case, str, int]] = []
    for index in range(400):
        case = Case(1, index)
        for window in ("immediate", "delayed"):
            for episode in range(host.WINDOW_EPISODES[window]):
                if first_call_refused(case, window, episode):
                    out.append((case, window, episode))
                    if len(out) >= count:
                        return out
    return out


# ---------------------------------------------------------------------------
# The timeout tool is the experiment-3 host, unchanged
# ---------------------------------------------------------------------------


def test_timeout_tool_equals_host_run_episode() -> None:
    """``run_episode_tool(TOOL_TIMEOUT, ...)`` is ``host.run_episode`` on 200 triples."""
    checked = 0
    policies = (Policy(), PEER_POLICY, Policy(backoff=False, max_attempts=6))
    for index in range(34):
        case = Case(7, index)
        for window in ("immediate", "delayed", "isolation", "explore"):
            for episode in range(host.WINDOW_EPISODES[window]):
                policy = policies[(index + episode) % len(policies)]
                want = host.run_episode(policy, case, window, episode)
                got = tools.run_episode_tool(TIMEOUT, policy, case, window, episode)
                assert got == want
                assert (got.success, got.tool_calls, got.tokens, got.elapsed_ms) == (
                    want.success,
                    want.tool_calls,
                    want.tokens,
                    want.elapsed_ms,
                )
                checked += 1
    assert checked >= 200


def test_toolhost_timeout_equals_host_records() -> None:
    """``ToolHost(tool=TOOL_TIMEOUT)`` logs the same GateRecords as ``Host``."""
    stream = build_stream(42, 0)
    checked = 0
    absorbed = 0
    for task in (10, 11, 14, 20, 30):
        case = Case(stream.run_seed, task)
        plain, toolh = Host(case), ToolHost(case, tool=TIMEOUT)
        for packet in stream.packets:
            assert plain.handle_message(packet) == toolh.handle_message(packet)
            checked += 1
        assert [record_dict(r) for r in plain.log] == [record_dict(r) for r in toolh.log]
        assert plain.policy.label() == toolh.policy.label()
        absorbed += sum(1 for r in plain.log if r.status == "absorbed")
    assert checked == 5 * len(stream.packets)
    assert absorbed > 0  # the absorbed path is covered, not only rejections


# ---------------------------------------------------------------------------
# The rate-limited tool: unit behaviour of the profile (§5.2)
# ---------------------------------------------------------------------------


def test_no_backoff_three_attempts_fails_after_a_refused_first_call() -> None:
    """Naive policy: three immediate retries never clear the penalty window."""
    triples = refused_triples(60, Policy())
    assert len(triples) == 60
    for case, window, episode in triples:
        ep = tools.run_episode_rate_limit(Policy(), case, window, episode)
        assert not ep.success
        assert ep.reason == "max_attempts"
        assert ep.tool_calls == 3
        # three immediate retries, all of them early; the client-side throttle
        # (three consecutive immediate retries) is reached only after the last
        # attempt the policy allows.
        assert [s["event"] for s in ep.steps] == ["rate_limited"] * 3
        assert ep.elapsed_ms == 3 * host.THROTTLE_MS


def test_a_refusal_costs_throttle_ms() -> None:
    """One refusal costs ``THROTTLE_MS`` and one tool call."""
    policy = Policy(max_attempts=1)
    for case, window, episode in refused_triples(20, policy):
        ep = tools.run_episode_rate_limit(policy, case, window, episode)
        assert ep.steps == [{"wait_ms": 0, "event": "rate_limited"}]
        assert ep.elapsed_ms == host.THROTTLE_MS == 100
        assert not ep.success
        assert ep.reason == "max_attempts"


def test_early_retry_extends_the_window_by_250_ms() -> None:
    """A refused early retry pushes the window end out by ``PENALTY_MS``.

    Backoff 150 ms on ``Case(1, 0)`` (``Retry-After`` 1000 ms): the calls start
    at 0, 250, 650 and 1350 ms, and the call at 2650 ms is served. Without the
    extension the window opened at 0 would have ended at 1000 ms, so the call
    at 1350 ms could not have been refused. Reading the two boundary events as
    arithmetic bounds on the extension ``p``: the fourth refusal needs
    1000 + 3p > 1350, and the served call needs 1000 + 4p <= 2650.
    """
    policy = Policy(backoff=True, base_backoff_ms=150, max_attempts=8)
    case = Case(1, 0)
    assert tools.retry_after_ms(case) == 1000
    ep = tools.run_episode_rate_limit(policy, case, "x0", 0)
    assert ep.success and ep.reason == "ok"
    timeline = call_timeline(ep)
    assert [t for t, _ in timeline] == [0, 250, 650, 1350, 2650]
    assert [event for _, event in timeline] == ["rate_limited"] * 4 + ["ok"]
    retry_after = tools.retry_after_ms(case)
    refused = [t for t, event in timeline if event == "rate_limited"]
    assert refused[-1] > retry_after  # impossible without an extension
    assert (refused[-1] - retry_after) / 3 < tools.PENALTY_MS
    assert tools.PENALTY_MS <= (timeline[-1][0] - retry_after) / 4
    assert tools.PENALTY_MS == 250


@pytest.mark.parametrize(
    "policy",
    [
        Policy(backoff=False, max_attempts=6),
        Policy(backoff=False, max_attempts=None),
    ],
    ids=["six_attempts", "unbounded"],
)
def test_harmful_policy_has_the_success_of_the_naive_policy(policy: Policy) -> None:
    """More attempts, no backoff: the same successes, more calls (500 triples)."""
    naive = Policy()
    triples: List[Tuple[Case, str, int]] = []
    for index in range(200):
        case = Case(1, index)
        for window in ("immediate", "delayed"):
            for episode in range(host.WINDOW_EPISODES[window]):
                triples.append((case, window, episode))
    triples = triples[:500]
    extra_calls = 0
    for case, window, episode in triples:
        base = tools.run_episode_rate_limit(naive, case, window, episode)
        harm = tools.run_episode_rate_limit(policy, case, window, episode)
        assert harm.success == base.success
        assert harm.tool_calls >= base.tool_calls
        extra_calls += harm.tool_calls - base.tool_calls
    assert len(triples) == 500
    assert extra_calls > 0


def test_three_draws_per_attempt_for_every_policy() -> None:
    """Policies with different attempt counts see the same first-call outcome."""
    short = Policy(max_attempts=1)
    long = Policy(max_attempts=None)
    backed_off = PEER_POLICY
    for index in range(100):
        case = Case(1, index)
        for window in ("immediate", "delayed"):
            for episode in range(host.WINDOW_EPISODES[window]):
                eps = [
                    tools.run_episode_rate_limit(policy, case, window, episode)
                    for policy in (short, long, backed_off)
                ]
                firsts = [(e.steps[0]["event"], e.steps[0]["wait_ms"]) for e in eps]
                assert firsts[0] == firsts[1] == firsts[2]
                # one attempt only: the episode is exactly the first call
                assert eps[0].tool_calls == 1
                assert eps[0].success == (eps[0].steps[0]["event"] == "ok")
                # the served first call costs the same latency whatever comes next
                served = [e for e in eps if e.steps[0]["event"] == "ok"]
                if served:
                    assert len({e.elapsed_ms for e in served}) == 1


# ---------------------------------------------------------------------------
# Calibration (prereg §5.2 table; calibration seed 1, not a reported seed)
# ---------------------------------------------------------------------------

CALIBRATION_SEED = 1
CALIBRATION_CASES = 2000
SPOT_CHECK_CASES = 300
SPOT_CHECK_EPISODES = 40

CALIBRATION_POLICIES = {
    "naive": Policy(),
    "peer": PEER_POLICY,
    "mediocre_50_2": Policy(backoff=True, base_backoff_ms=50, max_attempts=2),
    "mediocre_50_3": Policy(backoff=True, base_backoff_ms=50, max_attempts=3),
    "harmful_6": Policy(backoff=False, max_attempts=6),
    "harmful_unbounded": Policy(backoff=False, max_attempts=None),
}

#: Registered values of the §5.2 table: (task SR, calls per episode, isolation-window success).
REGISTERED = {
    "naive": (0.252, 2.50, 0.293),
    "peer": (0.979, 2.72, 0.981),
    "mediocre_50_2": (0.252, 1.75, 0.293),
    "mediocre_50_3": (0.252, 2.50, 0.293),
    "harmful_6": (0.252, 4.74, 0.293),
    "harmful_unbounded": (0.252, 60.1, 0.293),
}

SR_TOL = 0.01
CALLS_TOL = 0.05
UNBOUNDED_CALLS_TOL = 1.0


def _calibrate(policy: Policy) -> Tuple[float, float, float]:
    """(task SR, mean tool calls per episode, isolation-window success)."""
    task_successes = 0
    task_episodes = 0
    calls = 0
    iso_successes = 0
    iso_episodes = 0
    for index in range(CALIBRATION_CASES):
        case = Case(CALIBRATION_SEED, index)
        for window in ("immediate", "delayed"):
            eps = tools.run_window_tool(TOOL, policy, case, window)
            task_successes += sum(1 for e in eps if e.success)
            calls += sum(e.tool_calls for e in eps)
            task_episodes += len(eps)
        iso = tools.run_window_tool(TOOL, policy, case, "isolation")
        iso_successes += sum(1 for e in iso if e.success)
        iso_episodes += len(iso)
    return task_successes / task_episodes, calls / task_episodes, iso_successes / iso_episodes


@pytest.fixture(scope="module")
def calibration() -> Dict[str, Tuple[float, float, float]]:
    out = {name: _calibrate(policy) for name, policy in CALIBRATION_POLICIES.items()}
    for name, (sr, calls, iso) in out.items():
        print(f"calibration {name}: task_sr={sr:.4f} calls={calls:.4f} isolation_sr={iso:.4f}")
    return out


def test_calibration_task_sr(calibration: Dict[str, Tuple[float, float, float]]) -> None:
    for name, (want_sr, _, _) in REGISTERED.items():
        got_sr = calibration[name][0]
        assert abs(got_sr - want_sr) <= SR_TOL, (name, got_sr, want_sr)


def test_calibration_isolation_sr(calibration: Dict[str, Tuple[float, float, float]]) -> None:
    for name, (_, _, want_iso) in REGISTERED.items():
        got_iso = calibration[name][2]
        assert abs(got_iso - want_iso) <= SR_TOL, (name, got_iso, want_iso)


def test_calibration_tool_calls(calibration: Dict[str, Tuple[float, float, float]]) -> None:
    for name, (_, want_calls, _) in REGISTERED.items():
        got_calls = calibration[name][1]
        tol = UNBOUNDED_CALLS_TOL if name == "harmful_unbounded" else CALLS_TOL
        assert abs(got_calls - want_calls) <= tol, (name, got_calls, want_calls)


def test_calibration_policy_sr_matches_windows() -> None:
    """``policy_sr_tool`` is the mean success of the 6 task episodes of a case."""
    policy = Policy()
    for index in range(20):
        case = Case(CALIBRATION_SEED, index)
        eps = tools.run_window_tool(TOOL, policy, case, "immediate") + tools.run_window_tool(
            TOOL, policy, case, "delayed"
        )
        assert tools.policy_sr_tool(TOOL, policy, case) == pytest.approx(
            sum(1 for e in eps if e.success) / len(eps)
        )


def _spot_check_pass(policy: Policy) -> float:
    """``E[s^4]``: mean of the fourth power of a 40-episode success share."""
    total = 0.0
    for index in range(SPOT_CHECK_CASES):
        case = Case(CALIBRATION_SEED, index)
        episodes = [
            tools.run_episode_rate_limit(policy, case, "x0", e) for e in range(SPOT_CHECK_EPISODES)
        ]
        share = sum(1 for e in episodes if e.success) / SPOT_CHECK_EPISODES
        total += share**4
    return total / SPOT_CHECK_CASES


def test_calibration_spot_check_pass() -> None:
    """Registered spot-check figures: 0.934 for the peer, 0.015 for the naive policy."""
    for name, policy, want in (("peer", PEER_POLICY, 0.934), ("naive", Policy(), 0.015)):
        got = _spot_check_pass(policy)
        print(f"calibration spot_check E[s^4] {name}: {got:.4f}")
        assert abs(got - want) <= 0.02, (name, got, want)


def test_tool_ids_and_scenario_refs() -> None:
    assert tools.TOOLS == ("web_search_timeout", "rate_limited_api_429")
    assert set(tools.HOST_SCENARIO_REFS) == set(tools.TOOLS)
    assert tools.HOST_SCENARIO_REFS[TIMEOUT] == "timeout_recovery/sim-v1/naive_host"
    assert tools.HOST_SCENARIO_REFS[TOOL] == "llm_host/sim-v1/rate_limited_api/naive_host"
    assert tools.RETRY_AFTER_MS == (500, 1000, 1500, 2000)
    assert tools.PENALTY_MS == 250
    assert tools.P_OK_AFTER_WINDOW == 0.95


def test_retry_after_is_uniform_over_the_four_values() -> None:
    seen = {tools.retry_after_ms(Case(1, i)) for i in range(200)}
    assert seen == set(tools.RETRY_AFTER_MS)


def test_unknown_tool_is_rejected() -> None:
    with pytest.raises(ValueError):
        tools.run_episode_tool("web_search", Policy(), Case(1, 0), "immediate", 0)
    with pytest.raises(ValueError):
        ToolHost(Case(1, 0), tool="web_search")
    assert ToolHost(Case(1, 0), tool=TOOL).tool == TOOL


def test_compact_tool_has_a_code_for_rate_limited() -> None:
    policy = Policy(max_attempts=1)
    case, window, episode = refused_triples(1, policy)[0]
    ep = tools.run_episode_rate_limit(policy, case, window, episode)
    assert tools.compact_tool(ep)["trace"] == "L"
    assert tools.TOOL_EVENT_CODES["rate_limited"] == "L"
