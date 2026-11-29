"""Tool profiles of experiment 4 (prereg ``docs/PREREG_LLM_HOST.md`` §4.2 and §5.2).

Each run of the experiment uses exactly one tool. The tool-call loop of
``experiments/timeout_recovery/host.py`` (attempt counter, waits, ``MAX_STEPS``,
``DEADLINE_MS``, ``CALL_TOKENS``, the client-side throttle after
``THROTTLE_AFTER_IMMEDIATE`` immediate retries) is unchanged for both tools;
only the failure branch differs:

- ``web_search_timeout``: the host of experiment 3, reused unchanged
  (``host.run_episode``);
- ``rate_limited_api_429``: a metered HTTP API whose calls are refused with
  HTTP 429 and a ``Retry-After``; an early retry is refused again and extends
  the penalty window (§5.2).

Every constant below is the registered value from the prereg (``Retry-After``
in ``{500, 1000, 1500, 2000}`` ms, ``PENALTY_MS = 250``,
``P_OK_AFTER_WINDOW = 0.95``). Nothing here is tuned to a run.

The receiver rules implemented by these profiles are non-normative: they are
not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

from typing import Any, Dict, List

from experiments.timeout_recovery import host
from experiments.timeout_recovery.host import (
    CALL_TOKENS,
    DEADLINE_MS,
    DELAYED_DRIFT,
    LATENCY_RANGE,
    MAX_STEPS,
    THROTTLE_AFTER_IMMEDIATE,
    THROTTLE_MS,
    WINDOW_EPISODES,
    Case,
    Episode,
    Policy,
    stable_int,
)

# ---------------------------------------------------------------------------
# Registered tool ids and constants (§5.2)
# ---------------------------------------------------------------------------

TOOL_TIMEOUT = "web_search_timeout"
TOOL_RATE_LIMIT = "rate_limited_api_429"
#: Registered run order: the timeout tool first, then the rate-limited one.
TOOLS = (TOOL_TIMEOUT, TOOL_RATE_LIMIT)

HOST_SCENARIO_REFS = {
    TOOL_TIMEOUT: "timeout_recovery/sim-v1/naive_host",
    TOOL_RATE_LIMIT: "llm_host/sim-v1/rate_limited_api/naive_host",
}

RETRY_AFTER_MS = (500, 1000, 1500, 2000)
PENALTY_MS = 250  # an early retry extends the penalty window by this much
P_OK_AFTER_WINDOW = 0.95  # a call at or after the window end succeeds this often


def retry_after_ms(case: Case) -> int:
    """The case's ``Retry-After``: uniform over ``RETRY_AFTER_MS`` (stable)."""
    return RETRY_AFTER_MS[stable_int("retry_after", case.seed, case.index) % 4]


def run_episode_rate_limit(policy: Policy, case: Case, window: str, episode: int) -> Episode:
    """One task attempt on ``rate_limited_api_429`` (§5.2).

    The loop, the waits, the throttle and the token accounting are those of
    ``host.run_episode``; only the failure branch is replaced. Each attempt
    draws three uniforms whether or not they are used, so two policies on the
    same stream see the same tool behaviour.
    """
    rng = case.draws(window, episode)
    R = retry_after_ms(case)
    base_p = case.base_p + (DELAYED_DRIFT if window == "delayed" else 0.0)
    t = 0
    calls = 0
    consecutive_immediate = 0
    window_end = None
    steps: List[Dict[str, Any]] = []
    reason = "max_attempts"
    success = False
    attempt = 0
    while attempt < MAX_STEPS:
        u_limit, u_ok, u_latency = rng.random(), rng.random(), rng.random()
        if policy.max_attempts is not None and attempt >= policy.max_attempts:
            reason = "max_attempts"
            break
        wait = 0
        if attempt > 0 and policy.backoff:
            wait = policy.base_backoff_ms * (2 ** (attempt - 1))
            consecutive_immediate = 0
        elif attempt > 0:
            consecutive_immediate += 1
        if t + wait >= DEADLINE_MS:
            reason = "deadline"
            break
        t += wait
        calls += 1
        attempt += 1
        if consecutive_immediate >= THROTTLE_AFTER_IMMEDIATE:
            t += THROTTLE_MS
            steps.append({"wait_ms": wait, "event": "throttled"})
            continue
        if window_end is None:
            if u_limit < base_p:
                window_end = t + R
                t += THROTTLE_MS
                steps.append({"wait_ms": wait, "event": "rate_limited"})
                continue
        else:
            if t < window_end:
                window_end += PENALTY_MS
                t += THROTTLE_MS
                steps.append({"wait_ms": wait, "event": "rate_limited"})
                continue
            if u_ok >= P_OK_AFTER_WINDOW:
                window_end = t + R
                t += THROTTLE_MS
                steps.append({"wait_ms": wait, "event": "rate_limited"})
                continue
        latency = int(LATENCY_RANGE[0] + u_latency * (LATENCY_RANGE[1] - LATENCY_RANGE[0]))
        if t + latency > DEADLINE_MS:
            t += latency
            steps.append({"wait_ms": wait, "event": "ok"})
            reason = "deadline"
            break
        t += latency
        steps.append({"wait_ms": wait, "event": "ok"})
        success = True
        reason = "ok"
        break
    else:
        reason = "loop_guard"
    if not success and reason == "max_attempts" and t >= DEADLINE_MS:
        reason = "deadline"
    tokens = calls * CALL_TOKENS + policy.context_tokens
    tokens_b = calls * CALL_TOKENS + policy.param_tokens
    return Episode(window, episode, success, reason, calls, tokens, t, steps, tokens_b)


def run_episode_tool(tool: str, policy: Policy, case: Case, window: str, episode: int) -> Episode:
    """One episode on ``tool``; the timeout tool is ``host.run_episode`` unchanged."""
    if tool == TOOL_TIMEOUT:
        return host.run_episode(policy, case, window, episode)
    if tool == TOOL_RATE_LIMIT:
        return run_episode_rate_limit(policy, case, window, episode)
    raise ValueError(f"unknown tool {tool!r}; expected one of {list(TOOLS)}")


def run_window_tool(tool: str, policy: Policy, case: Case, window: str) -> List[Episode]:
    """A registered window on ``tool`` (``host.WINDOW_EPISODES`` episode counts)."""
    return [run_episode_tool(tool, policy, case, window, i) for i in range(WINDOW_EPISODES[window])]


def policy_sr_tool(tool: str, policy: Policy, case: Case) -> float:
    """Task SR: mean success over the ``immediate`` and ``delayed`` windows (6 episodes)."""
    episodes = run_window_tool(tool, policy, case, "immediate") + run_window_tool(tool, policy, case, "delayed")
    return sum(1 for e in episodes if e.success) / len(episodes)


#: Event codes of the rate-limited tool. ``host.Episode.compact`` does not know
#: ``rate_limited``, so this tool has its own map (§5.2).
TOOL_EVENT_CODES = {
    "ok": "O",
    "throttled": "R",
    "rate_limited": "L",
    "timeout": "T",
    "stale_discarded": "D",
    "stale_accepted": "A",
}


def compact_tool(episode: Episode) -> Dict[str, Any]:
    """``Episode.compact`` with a code for ``rate_limited`` (``L``)."""
    trace = " ".join(
        (f"{s['wait_ms']}:" if s.get("wait_ms") else "") + TOOL_EVENT_CODES[s["event"]]
        for s in episode.steps
    )
    return {
        "window": episode.window,
        "episode": episode.index,
        "success": episode.success,
        "reason": episode.reason,
        "tool_calls": episode.tool_calls,
        "tokens": episode.tokens,
        "tokens_params_only": episode.tokens_b,
        "elapsed_ms": episode.elapsed_ms,
        "trace": trace,
    }


__all__ = [
    "HOST_SCENARIO_REFS",
    "PENALTY_MS",
    "P_OK_AFTER_WINDOW",
    "RETRY_AFTER_MS",
    "TOOLS",
    "TOOL_EVENT_CODES",
    "TOOL_RATE_LIMIT",
    "TOOL_TIMEOUT",
    "compact_tool",
    "policy_sr_tool",
    "retry_after_ms",
    "run_episode_rate_limit",
    "run_episode_tool",
    "run_window_tool",
]
