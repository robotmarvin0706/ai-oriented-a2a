"""Evaluation SR for one case and the four retry fields of a host policy.

The pre-registration defines the evaluation SR as the mean success indicator
over the three immediate and three delayed episodes of a case (section 10.1).
Every arm uses the same ``Case(seed, index)`` draws.  Evaluations are cached by
the four retry fields because the simulated success depends on those fields
only; the cache never changes a draw or a result.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, Mapping, Tuple

from experiments.timeout_recovery.host import Case, Policy, run_window, sr

RETRY_FIELDS: Tuple[str, ...] = (
    "backoff",
    "base_backoff_ms",
    "max_attempts",
    "drop_stale_partials",
)
EVALUATION_WINDOWS: Tuple[str, str] = ("immediate", "delayed")


def policy_fields(policy: Any) -> Dict[str, Any]:
    """The four retry fields of a policy, as plain JSON values."""
    return {name: getattr(policy, name) for name in RETRY_FIELDS}


def policy_from_fields(fields: Mapping[str, Any]) -> Policy:
    """A fresh ``Policy`` with exactly the four retry fields in ``fields``."""
    return Policy(
        backoff=bool(fields.get("backoff", False)),
        base_backoff_ms=int(fields.get("base_backoff_ms", 200)),
        max_attempts=fields.get("max_attempts", 3),
        drop_stale_partials=bool(fields.get("drop_stale_partials", False)),
    )


def fields_key(fields: Mapping[str, Any]) -> Tuple[Any, ...]:
    """A hashable key with the four fields in the frozen order."""
    return tuple(fields.get(name) for name in RETRY_FIELDS)


def fields_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Whether two policies have the same four retry fields."""
    return fields_key(left) == fields_key(right)


@lru_cache(maxsize=None)
def _evaluate_key(
    backoff: bool,
    base_backoff_ms: int,
    max_attempts: Any,
    drop_stale_partials: bool,
    seed: int,
    index: int,
) -> Tuple[float, float, float]:
    policy = Policy(
        backoff=backoff,
        base_backoff_ms=base_backoff_ms,
        max_attempts=max_attempts,
        drop_stale_partials=drop_stale_partials,
    )
    case = Case(seed, index)
    immediate = sr(run_window(policy, case, "immediate"))
    delayed = sr(run_window(policy, case, "delayed"))
    return immediate, delayed, (immediate + delayed) / 2.0


def evaluation_from_fields(fields: Mapping[str, Any], seed: int, index: int) -> Dict[str, float]:
    """Immediate, delayed and combined evaluation SR of a policy on one case."""
    immediate, delayed, combined = _evaluate_key(
        bool(fields["backoff"]),
        int(fields["base_backoff_ms"]),
        fields["max_attempts"],
        bool(fields["drop_stale_partials"]),
        int(seed),
        int(index),
    )
    return {
        "immediate_sr": immediate,
        "delayed_sr": delayed,
        "evaluation_sr": combined,
    }


def evaluation(policy: Any, seed: int, index: int) -> Dict[str, float]:
    """The registered evaluation of ``policy`` on ``Case(seed, index)``."""
    return evaluation_from_fields(policy_fields(policy), seed, index)


def clear_cache() -> None:
    """Drop the derived-value cache (the deterministic results stay the same)."""
    _evaluate_key.cache_clear()


__all__ = [
    "EVALUATION_WINDOWS",
    "RETRY_FIELDS",
    "clear_cache",
    "evaluation",
    "evaluation_from_fields",
    "fields_equal",
    "fields_key",
    "policy_fields",
    "policy_from_fields",
]
