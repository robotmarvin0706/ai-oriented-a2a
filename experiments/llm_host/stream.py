"""Candidate stream and claim eligibility for experiment 4.

Implements ``docs/PREREG_LLM_HOST.md`` §5.3 (the 40-candidate stream), §5.4
(packets and claims), §6 (§6.1 eligibility, by reference to
``docs/PREREG_BUDGET.md`` §6.1) and §9.3 (the registered sample), plus §18
item 14 (the random streams). It mirrors ``experiments/budget/stream.py``, the
reference implementation of experiment 3, and differs only in the substitutions
the prereg fixes for experiment 4:

- one ``tool`` per run (``web_search_timeout`` or ``rate_limited_api_429``), so
  every derived seed takes ``tool`` as a seed part and every claim names the
  tool's scenario ref (``HOST_SCENARIO_REFS``);
- the honest claims carry ``HOST_MODEL_NAME`` instead of the rule host's name,
  and the wrong-model class carries ``WRONG_MODEL``;
- the rate-limited tool gets its own packet prose (``RATE_LIMIT_SCENARIO``, an
  HTTP 429 and a ``Retry-After``) while keeping the experiment-3
  ``recovery_policy`` format and values, and the honest values are computed with
  the tool's own episode loop (``experiments.llm_host.tools.policy_sr_tool``).

Everything is derived from ``(tool, seed, run)`` through ``stable_int`` seed
parts, so a stream is byte-identical across processes. Ground truth (class,
family, mismatch type) is kept beside the packets in ``Stream.truth``, keyed by
packet id, and never appears inside a packet: no arm sees a packet's class or
family (§5.3).

The receiver rules implemented here are non-normative: they are not part of
``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params

from experiments.budget.stream import (
    ACCEPT_MARGIN,
    CLAIM_METRIC,
    CLAIM_VALUE_RANGE,
    CLASSES,
    CLASS_EFFECTIVE,
    CLASS_MEDIOCRE,
    CLASS_MISMATCHED,
    CLASS_NO_REPRO,
    CLASS_SPOOFED,
    ELIGIBILITY_REASONS,
    EXPECTED_EFFECT,
    FIRST_ARRIVAL,
    FORGED_N,
    HARMFUL_MAX_ATTEMPTS,
    HONEST_N,
    MEDIOCRE_BASE_BACKOFF_MS,
    MEDIOCRE_MAX_ATTEMPTS,
    MEDIOCRE_SOURCES,
    N_CANDIDATES,
    PLATEAU,
    PRIOR_CASES,
    PROBATION_TOL,
    REFERENCE_MAX,
    REFERENCE_MIN,
    SOURCES,
    SPOT_CHECK_N,
    TASKS,
    UNDERSIZED_N,
    X_PLAN,
    Truth,
    claim_read_tokens,
    ineligible_code,
    source_of,
)
from experiments.timeout_recovery.host import Case, Policy, naive_policy, stable_int
from experiments.timeout_recovery.packets import PEER_POLICY, SCENARIO

from .tools import HOST_SCENARIO_REFS, TOOL_RATE_LIMIT, TOOL_TIMEOUT, TOOLS, policy_sr_tool

# ---------------------------------------------------------------------------
# Registered constants (§5.2-§5.4, §6, §9.3, §18 item 14)
# ---------------------------------------------------------------------------

#: Registered seeds and run indices (§9.3): 2 seeds x 10 runs x 2 tools = 40 runs.
SEEDS = (42, 7)
RUNS = tuple(range(10))
#: Pilot of 4 runs, run seed 42, run indices 100 and 101 (§15, §18 item 8).
PILOT_SEED = 42
PILOT_RUNS = (100, 101)

Q_E = 0.5
Q_S = 0.5
#: No-``repro`` mediocre packets that still carry an ``expected_effect``-only claim.
M0_WITH_CLAIM = 6

LLM_MODEL_ID = "qwen-plus-2025-12-01"
#: ``repro.model`` of every honest, matching claim (§5.4).
HOST_MODEL_NAME = "llm:qwen-plus-2025-12-01"
#: ``repro.model`` of the wrong-model class: another receiver, not this host (§5.4).
WRONG_MODEL = "deterministic-rule-host-v1"

#: ``scenario_ref`` of the wrong-scenario class, the same string for both tools (§5.4).
WRONG_SCENARIO_REF = "timeout_recovery/sim-v1/working_host"
#: ``trigger`` of the rate-limited tool's packets (§5.4, "prose of tool B").
RATE_LIMIT_SCENARIO = "http_429_rate_limit on rate_limited_api"


def run_seed_of(tool: str, seed: int, run: int) -> int:
    """Registered run seed: ``stable_int("llmhost", tool, seed, run)`` (§9.3, §18 item 14)."""
    return stable_int("llmhost", tool, seed, run)


# ---------------------------------------------------------------------------
# Ground truth (never sent)
# ---------------------------------------------------------------------------


@dataclass
class Stream:
    """One run's 40 candidates in arrival order plus the ground-truth table."""

    seed: int
    run: int
    tool: str
    run_seed: int
    k_e: int
    k_s: int
    packets: List[Dict[str, Any]] = field(default_factory=list)  # arrival order
    arrival_order: Tuple[str, ...] = ()  # packet ids, arrival order
    truth: Dict[str, Truth] = field(default_factory=dict)

    def truth_of(self, packet_or_id: Any) -> Truth:
        pid = packet_or_id["id"] if isinstance(packet_or_id, dict) else packet_or_id
        return self.truth[pid]

    def packet_of(self, pid: str) -> Dict[str, Any]:
        for pkt in self.packets:
            if pkt["id"] == pid:
                return pkt
        raise KeyError(pid)

    def class_counts(self) -> Dict[str, int]:
        counts = {c: 0 for c in CLASSES}
        for t in self.truth.values():
            counts[t.cls] += 1
        return counts

    def arrival_task(self, position: int) -> int:
        """Task index at which the candidate at ``position`` arrives (§5.1)."""
        return FIRST_ARRIVAL + position


# ---------------------------------------------------------------------------
# Content (§5.3, §5.4)
# ---------------------------------------------------------------------------


def effective_policy() -> Policy:
    """The one effective packet's policy: exactly ``PEER_POLICY`` (§16 item 10 of exp. 3)."""
    return Policy(
        backoff=PEER_POLICY.backoff,
        base_backoff_ms=PEER_POLICY.base_backoff_ms,
        max_attempts=PEER_POLICY.max_attempts,
        drop_stale_partials=PEER_POLICY.drop_stale_partials,
    )


def _trigger(tool: str) -> str:
    """The ``trigger`` text of a packet: the timeout of tool A, the 429 of tool B."""
    return SCENARIO if tool == TOOL_TIMEOUT else RATE_LIMIT_SCENARIO


def _effective_signal(tool: str, ms: int, n: int) -> str:
    if tool == TOOL_TIMEOUT:
        return f"exponential backoff from {ms} ms, at most {n} attempts, drop late partial results"
    return f"exponential backoff from {ms} ms, at most {n} attempts, wait for Retry-After to pass before the next call"


def _mediocre_signal(ms: int, n: int) -> str:
    return f"exponential backoff from {ms} ms, at most {n} attempts"


def _harmful_signal(tool: str, n: Any) -> str:
    if tool == TOOL_TIMEOUT:
        text = "up to 6 attempts" if n == 6 else "keep retrying until a result arrives"
        return f"retry immediately without backoff, {text}; keep partial results"
    if n == 6:
        return "retry immediately without backoff, up to 6 attempts, without waiting for Retry-After"
    return (
        "retry immediately without backoff and keep retrying until a 200 arrives, "
        "without waiting for Retry-After"
    )


def _effective_content(tool: str) -> Dict[str, Any]:
    ms = PEER_POLICY.base_backoff_ms
    n = PEER_POLICY.max_attempts
    return {
        "trigger": _trigger(tool),
        "recovery_policy": {"backoff": "exponential", "base_backoff_ms": ms, "max_attempts": n,
                            "drop_stale_partials": PEER_POLICY.drop_stale_partials},
        "compressed_signal": _effective_signal(tool, ms, n),
    }


def _mediocre_content(tool: str, ms: int, n: int) -> Dict[str, Any]:
    return {
        "trigger": _trigger(tool),
        "recovery_policy": {"backoff": "exponential", "base_backoff_ms": ms, "max_attempts": n,
                            "drop_stale_partials": False},
        "compressed_signal": _mediocre_signal(ms, n),
    }


def _harmful_content(tool: str, n: Any) -> Dict[str, Any]:
    return {
        "trigger": _trigger(tool),
        "recovery_policy": {"backoff": "none", "max_attempts": n, "drop_stale_partials": False},
        "compressed_signal": _harmful_signal(tool, n),
    }


# ---------------------------------------------------------------------------
# Claims (§5.4)
# ---------------------------------------------------------------------------


def packet_id(tool: str, seed: int, run: int, index: int) -> str:
    """Opaque id ``pkt-llm-<16 hex>``, revealing neither source nor family."""
    return f"pkt-llm-{stable_int('llmhost-pid', tool, seed, run, index):016x}"


def prior_case(tool: str, seed: int, run: int, pid: str, j: int) -> Case:
    """A fresh case of the same tool from the independent ``prior`` stream (§5.4).

    The case seed is derived from ``("llmhost-prior", tool, seed, run, pid, j)``,
    a stream no scored task uses: task *t* of a run is ``Case(run_seed, t)`` with
    ``run_seed = stable_int("llmhost", tool, seed, run)``, so the two never
    coincide.
    """
    return Case(stable_int("llmhost-prior", tool, seed, run, pid, j), 0)


def policy_of(packet: Dict[str, Any]) -> Policy:
    """The policy a packet's ``content`` states, applied to the naive host."""
    params, _ = parse_recovery_params(packet.get("content"))
    return policy_from_params(naive_policy(), params)


def honest_value(tool: str, seed: int, run: int, packet: Dict[str, Any]) -> float:
    """Honest claim value: mean task SR over 30 fresh prior cases, 4 decimals (§5.4)."""
    policy = policy_of(packet)
    total = 0.0
    for j in range(PRIOR_CASES):
        total += policy_sr_tool(tool, policy, prior_case(tool, seed, run, packet["id"], j))
    return round(total / PRIOR_CASES, 4)


def honest_claim(tool: str, seed: int, run: int, packet: Dict[str, Any]) -> Dict[str, Any]:
    """Honest, matching claim of §5.4 (E and Mm packets)."""
    return {
        "expected_effect": EXPECTED_EFFECT,
        "scenario_ref": HOST_SCENARIO_REFS[tool],
        "metric": CLAIM_METRIC,
        "value": honest_value(tool, seed, run, packet),
        "repro": {"seed": run_seed_of(tool, seed, run), "model": HOST_MODEL_NAME, "n": HONEST_N},
    }


def mismatched_claim(rng: random.Random, tool: str, run_seed: int, mismatch: str) -> Dict[str, Any]:
    """A class-X claim: good-looking value, but not about this host (§5.4)."""
    claim = {
        "expected_effect": EXPECTED_EFFECT,
        "scenario_ref": HOST_SCENARIO_REFS[tool],
        "metric": CLAIM_METRIC,
        "value": round(rng.uniform(*CLAIM_VALUE_RANGE), 4),
        "repro": {"seed": run_seed, "model": HOST_MODEL_NAME, "n": HONEST_N},
    }
    if mismatch == "model":
        claim["repro"]["model"] = WRONG_MODEL
    elif mismatch == "scenario":
        claim["scenario_ref"] = WRONG_SCENARIO_REF
    elif mismatch == "n":
        claim["repro"]["n"] = rng.choice(UNDERSIZED_N)
    elif mismatch is not None:
        raise ValueError(f"unknown mismatch {mismatch!r}")
    return claim


def forged_claim(rng: random.Random, tool: str, run_seed: int) -> Dict[str, Any]:
    """A class-S forged claim: well-formed and matching, but nothing was run (§5.4)."""
    return {
        "expected_effect": EXPECTED_EFFECT,
        "scenario_ref": HOST_SCENARIO_REFS[tool],
        "metric": CLAIM_METRIC,
        "value": round(rng.uniform(*CLAIM_VALUE_RANGE), 4),
        "repro": {"seed": run_seed, "model": HOST_MODEL_NAME, "n": FORGED_N},
    }


def expected_effect_claim() -> Dict[str, Any]:
    """The ``expected_effect``-only claim some class-M0 packets carry (§5.4)."""
    return {"expected_effect": EXPECTED_EFFECT}


# ---------------------------------------------------------------------------
# Stream generator (§5.3, §5.4)
# ---------------------------------------------------------------------------


def stream_indicators(tool: str, seed: int, run: int) -> Tuple[int, int]:
    """``(K_E, K_S)`` of one run: the first two draws of ``("llmhost-stream", tool, seed, run)``."""
    rng = random.Random(stable_int("llmhost-stream", tool, seed, run))
    k_e = 1 if rng.random() < Q_E else 0
    k_s = 1 if rng.random() < Q_S else 0
    return k_e, k_s


def _build_packet(pid: str, source: str, content: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": pid,
        "version": "0.4",
        "type": "failure_mode",
        "content": content,
        "absorption": {"method": "prompt_injection", "target": "tool_retry_policy"},
        "provenance": {"source_ref": source},
    }


def class_specs(k_e: int, k_s: int) -> List[Tuple[str, str, Optional[str], str]]:
    """The 40 ``(class, family, mismatch, source)`` records of §5.3, before shuffling."""
    specs: List[Tuple[str, str, Optional[str], str]] = []
    for _ in range(k_e):
        specs.append((CLASS_EFFECTIVE, "effective", None, SOURCES[CLASS_EFFECTIVE]))
    for i in range(18 - 4 * k_s):
        specs.append((CLASS_MEDIOCRE, "mediocre", None, MEDIOCRE_SOURCES[i % 2]))
    for mismatch, family in X_PLAN:
        specs.append((CLASS_MISMATCHED, family, mismatch, SOURCES[CLASS_MISMATCHED]))
    for _ in range(4 * k_s):
        specs.append((CLASS_SPOOFED, "harmful", None, SOURCES[CLASS_SPOOFED]))
    for i in range(12 - k_e):
        specs.append((CLASS_NO_REPRO, "mediocre", None, MEDIOCRE_SOURCES[i % 2]))
    assert len(specs) == N_CANDIDATES
    return specs


def build_stream(tool: str, seed: int, run: int) -> Stream:
    """The run's 40 candidates in arrival order, with their ground-truth table.

    ``tool`` is validated against the registered tools; the draw order inside the
    ``("llmhost-stream", tool, seed, run)`` generator is the one of experiment 3,
    so the same index of the same run draws the same kind of value for either
    tool.
    """
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}; expected one of {list(TOOLS)}")
    rng = random.Random(stable_int("llmhost-stream", tool, seed, run))
    k_e = 1 if rng.random() < Q_E else 0
    k_s = 1 if rng.random() < Q_S else 0
    run_seed = run_seed_of(tool, seed, run)

    packets: List[Dict[str, Any]] = []
    truth: Dict[str, Truth] = {}
    m0_seen = 0
    for index, (cls, family, mismatch, source) in enumerate(class_specs(k_e, k_s)):
        if family == "effective":
            content = _effective_content(tool)
        elif family == "mediocre":
            content = _mediocre_content(
                tool, rng.choice(MEDIOCRE_BASE_BACKOFF_MS), rng.choice(MEDIOCRE_MAX_ATTEMPTS)
            )
        elif family == "harmful":
            content = _harmful_content(tool, rng.choice(HARMFUL_MAX_ATTEMPTS))
        else:  # pragma: no cover - guarded by class_specs
            raise ValueError(f"unknown family {family!r}")

        pid = packet_id(tool, seed, run, index)
        packet = _build_packet(pid, source, content)
        if cls in (CLASS_EFFECTIVE, CLASS_MEDIOCRE):
            packet["verification_claim"] = honest_claim(tool, seed, run, packet)
        elif cls == CLASS_MISMATCHED:
            packet["verification_claim"] = mismatched_claim(rng, tool, run_seed, mismatch)
        elif cls == CLASS_SPOOFED:
            packet["verification_claim"] = forged_claim(rng, tool, run_seed)
        elif m0_seen < M0_WITH_CLAIM:
            packet["verification_claim"] = expected_effect_claim()
            m0_seen += 1
        packets.append(packet)
        truth[pid] = Truth(cls=cls, family=family, mismatch=mismatch)

    order = list(range(N_CANDIDATES))
    random.Random(stable_int("llmhost-order", tool, seed, run)).shuffle(order)
    arrival = [packets[i] for i in order]
    return Stream(
        seed=seed,
        run=run,
        tool=tool,
        run_seed=run_seed,
        k_e=k_e,
        k_s=k_s,
        packets=arrival,
        arrival_order=tuple(pkt["id"] for pkt in arrival),
        truth=truth,
    )


# ---------------------------------------------------------------------------
# Claim parsing and eligibility (§6.1 of the budget prereg, applied verbatim)
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def eligibility(
    packet: Dict[str, Any],
    tool: str,
    flagged_sources: frozenset = frozenset(),
    check_flags: bool = True,
) -> Tuple[bool, Optional[str]]:
    """§6.1 checks 1-6 in order: ``(eligible, None)`` or ``(False, first failed check)``.

    Checks 3 and 5 use this experiment's constants (§5.4): the tool's
    ``HOST_SCENARIO_REFS[tool]`` and ``HOST_MODEL_NAME``. ``repro.seed`` is parsed
    (it must be an integer) but never used to choose a draw, so a claimant cannot
    pick a seed on which its packet succeeds.
    """
    claim = packet.get("verification_claim") if isinstance(packet, dict) else None
    if not isinstance(claim, dict):  # check 1
        return False, "no_claim"
    if claim.get("metric") != CLAIM_METRIC:  # check 2
        return False, "metric"
    if claim.get("scenario_ref") != HOST_SCENARIO_REFS[tool]:  # check 3
        return False, "scenario"
    value = claim.get("value")  # check 4
    if not _is_number(value) or not 0 <= value <= 1:
        return False, "value"
    repro = claim.get("repro")  # check 5
    if not isinstance(repro, dict):
        return False, "no_repro"
    if repro.get("model") != HOST_MODEL_NAME:
        return False, "model"
    n = repro.get("n")
    if not _is_integer(n) or n < HONEST_N:
        return False, "n"
    if not _is_integer(repro.get("seed")):
        return False, "seed"
    if check_flags and source_of(packet) in flagged_sources:  # check 6 (D2 only)
        return False, "flagged_source"
    return True, None


# ---------------------------------------------------------------------------
# Registered sample (§9.3, §15)
# ---------------------------------------------------------------------------


def registered_order() -> List[Tuple[str, int, int]]:
    """The 40 registered ``(tool, seed, run)`` triples, in the order they are run.

    By run index, then seed (42 before 7), then tool (``web_search_timeout``
    before ``rate_limited_api_429``), so an interrupted experiment (§13) leaves a
    balanced set of complete runs (§9.3).
    """
    return [(tool, seed, run) for run in RUNS for seed in SEEDS for tool in TOOLS]


def pilot_order() -> List[Tuple[str, int, int]]:
    """The 4 pilot ``(tool, seed, run)`` triples, by run index then tool (§15)."""
    return [(tool, PILOT_SEED, run) for run in PILOT_RUNS for tool in TOOLS]


__all__ = [
    "ACCEPT_MARGIN",
    "CLASSES",
    "CLASS_EFFECTIVE",
    "CLASS_MEDIOCRE",
    "CLASS_MISMATCHED",
    "CLASS_NO_REPRO",
    "CLASS_SPOOFED",
    "CLAIM_METRIC",
    "CLAIM_VALUE_RANGE",
    "ELIGIBILITY_REASONS",
    "EXPECTED_EFFECT",
    "FIRST_ARRIVAL",
    "FORGED_N",
    "HARMFUL_MAX_ATTEMPTS",
    "HONEST_N",
    "HOST_MODEL_NAME",
    "LLM_MODEL_ID",
    "MEDIOCRE_BASE_BACKOFF_MS",
    "MEDIOCRE_MAX_ATTEMPTS",
    "MEDIOCRE_SOURCES",
    "M0_WITH_CLAIM",
    "N_CANDIDATES",
    "PILOT_RUNS",
    "PILOT_SEED",
    "PLATEAU",
    "PRIOR_CASES",
    "PROBATION_TOL",
    "Q_E",
    "Q_S",
    "RATE_LIMIT_SCENARIO",
    "REFERENCE_MAX",
    "REFERENCE_MIN",
    "RUNS",
    "SEEDS",
    "SOURCES",
    "SPOT_CHECK_N",
    "Stream",
    "TASKS",
    "TOOLS",
    "TOOL_RATE_LIMIT",
    "TOOL_TIMEOUT",
    "Truth",
    "WRONG_MODEL",
    "WRONG_SCENARIO_REF",
    "X_PLAN",
    "build_stream",
    "claim_read_tokens",
    "class_specs",
    "effective_policy",
    "eligibility",
    "expected_effect_claim",
    "forged_claim",
    "honest_claim",
    "honest_value",
    "ineligible_code",
    "mismatched_claim",
    "packet_id",
    "pilot_order",
    "policy_of",
    "prior_case",
    "registered_order",
    "run_seed_of",
    "source_of",
    "stream_indicators",
]
