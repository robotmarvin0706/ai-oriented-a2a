"""Deterministic local verification hook for the reference host.

The hook is a plain callable::

    check(before_policy, after_policy, scope) -> CheckResult dict

``CheckResult`` keys: ``check_name``, ``fixture_sha256``, ``before``,
``after``, ``passed``, ``reason``, ``regressed_cases``.

The default hook replays a fixed fixture of timeout-recovery cases against a
simulated tool. Every case has a fixed seed and the simulated tool draws from
a per-case random stream, so two policies on the same case see the same tool
behaviour and the result is reproducible byte for byte. There is no network
call, no model call and no ``time.sleep``: simulated waits are integers in
milliseconds.

This is **local verification only**. A passing check says that the candidate
policy did not regress on this fixture; it is not evidence of a real-task
benefit and it is not adoption evidence.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
DEFAULT_FIXTURE = FIXTURES_DIR / "timeout_recovery_cases.json"

# Simulated tool constants. Fixed before the first run; they are the same
# numbers the timeout-recovery experiment uses, so a policy that helps there
# helps here and a policy that hurts there hurts here.
CALL_TOKENS = 40
TIMEOUT_MS = 1500
THROTTLE_MS = 100
DEADLINE_MS = 8000
THROTTLE_AFTER_IMMEDIATE = 3
STORM_STEP = 0.05
RECOVERY_MS = 1000.0
STALE_ARRIVAL_P = 0.5
LATENCY_RANGE = (200, 900)
MAX_STEPS = 200

METRIC = "success_rate"


def stable_int(*parts: Any) -> int:
    """First 8 bytes of sha256 over the parts, as an int (stable across processes)."""
    text = "\x1f".join(str(p) for p in parts)
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")


@dataclass
class RecoveryPolicy:
    """Host retry policy. ``max_attempts=None`` means unbounded."""

    backoff: bool = False
    base_backoff_ms: int = 100
    max_attempts: Optional[int] = 1
    drop_stale_partials: bool = False

    def label(self) -> str:
        attempts = "unbounded" if self.max_attempts is None else str(self.max_attempts)
        backoff = "exp%sms" % self.base_backoff_ms if self.backoff else "none"
        return "backoff=%s,max_attempts=%s,drop_stale=%s" % (
            backoff,
            attempts,
            self.drop_stale_partials,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "backoff": bool(self.backoff),
            "base_backoff_ms": int(self.base_backoff_ms),
            "max_attempts": self.max_attempts,
            "drop_stale_partials": bool(self.drop_stale_partials),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "RecoveryPolicy":
        if not isinstance(data, dict):
            return cls()
        attempts = data.get("max_attempts", 1)
        if attempts is not None:
            attempts = max(1, int(attempts))
        return cls(
            backoff=bool(data.get("backoff", False)),
            base_backoff_ms=int(data.get("base_backoff_ms", 100)),
            max_attempts=attempts,
            drop_stale_partials=bool(data.get("drop_stale_partials", False)),
        )


def baseline_policy() -> RecoveryPolicy:
    """The host's default policy for a scope that has no stored policy."""
    return RecoveryPolicy()


@dataclass(frozen=True)
class Case:
    case_id: str
    seed: int
    base_timeout_p: float

    def draws(self, episode: int) -> random.Random:
        return random.Random(stable_int("episode", self.seed, self.case_id, episode))


def run_episode(policy: RecoveryPolicy, case: Case, episode: int) -> Dict[str, Any]:
    """One task attempt: call the tool until success, failure, or deadline.

    Each attempt draws a fixed number of uniforms whether or not they are
    used, so two policies on the same stream see the same tool behaviour.
    """
    rng = case.draws(episode)
    base_p = case.base_timeout_p
    t = 0
    calls = 0
    consecutive_immediate = 0
    pending_stale = False
    reason = "max_attempts"
    success = False
    attempt = 0
    while attempt < MAX_STEPS:
        u_timeout, u_stale, u_latency = rng.random(), rng.random(), rng.random()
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
            continue
        discarded = False
        if pending_stale and u_stale < STALE_ARRIVAL_P:
            pending_stale = False
            if not policy.drop_stale_partials:
                reason = "stale_result_accepted"
                break
            discarded = True
        waited = wait
        if discarded:
            wait = 0
        if waited > 0:
            p = base_p * math.exp(-waited / RECOVERY_MS)
        else:
            p = min(0.98, base_p + STORM_STEP * consecutive_immediate)
        if u_timeout < p:
            t += TIMEOUT_MS
            pending_stale = True
            continue
        latency = int(LATENCY_RANGE[0] + u_latency * (LATENCY_RANGE[1] - LATENCY_RANGE[0]))
        if t + latency > DEADLINE_MS:
            t += latency
            reason = "deadline"
            break
        t += latency
        success = True
        reason = "ok"
        break
    else:
        reason = "loop_guard"
    if not success and reason == "max_attempts" and t >= DEADLINE_MS:
        reason = "deadline"
    return {
        "case_id": case.case_id,
        "episode": episode,
        "success": success,
        "reason": reason,
        "tool_calls": calls,
        "elapsed_ms": t,
        "tokens": calls * CALL_TOKENS,
    }


def load_fixture(path: Optional[Path] = None) -> Tuple[Dict[str, Any], str]:
    """Return ``(fixture, sha256 of the fixture bytes)``."""
    fixture_path = Path(path) if path is not None else DEFAULT_FIXTURE
    raw = fixture_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    return json.loads(raw.decode("utf-8")), digest


def _cases_of(fixture: Dict[str, Any]) -> List[Case]:
    cases = []
    for item in fixture.get("cases") or []:
        if not isinstance(item, dict):
            continue
        cases.append(
            Case(
                case_id=str(item.get("case_id")),
                seed=int(item.get("seed", fixture.get("seed", 0))),
                base_timeout_p=float(item.get("base_timeout_p", 0.6)),
            )
        )
    return cases


def _run_policy(policy: RecoveryPolicy, cases: Sequence[Case]) -> Dict[str, Any]:
    episodes = [run_episode(policy, case, 0) for case in cases]
    successes = sum(1 for e in episodes if e["success"])
    total = len(episodes)
    return {
        "policy": policy.to_dict(),
        "policy_label": policy.label(),
        "cases": total,
        "successes": successes,
        "success_rate": round(successes / total, 6) if total else 0.0,
        "tool_calls": sum(e["tool_calls"] for e in episodes),
        "tokens": sum(e["tokens"] for e in episodes),
        "per_case": [
            {
                "case_id": e["case_id"],
                "success": e["success"],
                "reason": e["reason"],
                "tool_calls": e["tool_calls"],
            }
            for e in episodes
        ],
    }


def timeout_recovery_check(
    before_policy: RecoveryPolicy,
    after_policy: RecoveryPolicy,
    scope: str,
    fixture_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Default verification hook: deterministic timeout-recovery check.

    Passes only when (1) no case that succeeded under ``before_policy`` fails
    under ``after_policy`` and (2) the declared metric ``success_rate`` does
    not get worse.
    """
    fixture, fixture_sha256 = load_fixture(fixture_path)
    cases = _cases_of(fixture)
    before = _run_policy(before_policy, cases)
    after = _run_policy(after_policy, cases)

    regressed = [
        b["case_id"]
        for b, a in zip(before["per_case"], after["per_case"])
        if b["success"] and not a["success"]
    ]
    metric_ok = after[METRIC] >= before[METRIC]
    passed = not regressed and metric_ok

    if passed:
        reason = (
            "local verification passed: no case regressed and %s did not get worse "
            "(%s %s -> %s)" % (METRIC, METRIC, before[METRIC], after[METRIC])
        )
    elif regressed:
        reason = (
            "local verification failed: %d case(s) that succeeded before now fail: %s"
            % (len(regressed), ", ".join(regressed))
        )
    else:
        reason = (
            "local verification failed: %s got worse (%s -> %s)"
            % (METRIC, before[METRIC], after[METRIC])
        )

    return {
        "check_name": str(fixture.get("check_name") or "timeout_recovery_local_check"),
        "fixture_sha256": fixture_sha256,
        "scope": scope,
        "before": before,
        "after": after,
        "passed": passed,
        "reason": reason,
        "regressed_cases": regressed,
    }


CheckFn = Callable[[RecoveryPolicy, RecoveryPolicy, str], Dict[str, Any]]


def default_check(
    before_policy: RecoveryPolicy,
    after_policy: RecoveryPolicy,
    scope: str,
) -> Dict[str, Any]:
    """The hook the host uses when the caller passes no ``check_fn``."""
    return timeout_recovery_check(before_policy, after_policy, scope)


__all__ = [
    "CheckFn",
    "DEFAULT_FIXTURE",
    "FIXTURES_DIR",
    "METRIC",
    "RecoveryPolicy",
    "baseline_policy",
    "default_check",
    "load_fixture",
    "run_episode",
    "stable_int",
    "timeout_recovery_check",
]
