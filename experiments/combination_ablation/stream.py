"""Shared stream for the E/S/F combination ablation (experiment 10).

Implements the version timeline, the three batches of 40 candidates and the
four envelope fields of ``docs/PREREG_COMBINATION.md`` §5.3-§5.5.  The stream
is a pure function of ``(seed, run)`` plus the frozen timeline.  It never
depends on an arm: every arm of a run receives the same packets, arrival
tasks and fixed S-off order.  ``V2`` gets a copy whose four envelope fields
are independently permuted across the 40 packets.

Names of streams not fixed by the pre-registration (for example the opaque
packet-id stream, the prior-count stream and the mismatch-value stream) are
listed in ``IMPLEMENTATION_CHOICES.md`` and are used here.  The named streams
of the pre-registration are used only for the purposes it assigns to them.
"""

from __future__ import annotations

import copy
import json
import random
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ai_oriented_a2a import content_policy_rejection
from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params

from experiments.budget.stream import (
    CLAIM_VALUE_RANGE,
    EXPECTED_EFFECT,
    HARMFUL_MAX_ATTEMPTS,
    MEDIOCRE_BASE_BACKOFF_MS,
    MEDIOCRE_MAX_ATTEMPTS,
    UNDERSIZED_N,
    WRONG_MODEL,
    WRONG_SCENARIO_REF,
)
from experiments.expiry.sim import (
    P2_POLICY,
    VERSION_V1,
    VERSION_V1_BUMP,
    VERSION_V2,
    RegimeHost,
    expiry_object,
    feed_read_tokens,
    run_episode_in,
)
from experiments.timeout_recovery.host import (
    MODEL_NAME,
    Case,
    Policy,
    approx_tokens,
    naive_policy,
    stable_int,
)
from experiments.timeout_recovery.packets import PEER_POLICY, SCENARIO

# ---------------------------------------------------------------------------
# Frozen settings used by the stream
# ---------------------------------------------------------------------------

TASKS = 100
EPISODES_PER_TASK = 6
SLOT_TASKS: Tuple[int, ...] = tuple(range(11, 69, 3))  # T11, T14, ..., T68
PLATEAU = (75, 100)  # inclusive
PROBATION_TASKS = 2
N_CANDIDATES = 40

MAIN_SEEDS: Tuple[int, ...] = (1009, 1013, 1019, 1031, 1033, 1039, 1049, 1051)
MAIN_RUNS: Tuple[int, ...] = tuple(range(40))
PILOT_SEED = 42
PILOT_RUNS: Tuple[int, ...] = (100, 101)

T_SHIFT_RANGE = (31, 60)  # inclusive
T_BUMP_RANGE = (11, 30)  # inclusive
SILENT_SHIFT_RATE = 0.25  # s
BENIGN_BUMP_P = 0.50  # q_b

HOST_SCENARIO_REF = "combination_ablation/sim-v1/web_search/naive_host"
CLAIM_METRIC = "recovery_sr"
HONEST_N = 30
FORGED_N = 100
CLAIM_PRIOR_CASES = 30

#: The source_ref strings named in §5.4.  This new stream spells them without
#: the ``peer:`` prefix used by experiment 3; the pre-registration's §5.4 table
#: is literal about the names.
PEER_EFF_1 = "peer-eff-1"
PEER_EFF_2 = "peer-eff-2"
PEER_MED_1 = "peer-med-1"
PEER_MED_2 = "peer-med-2"
PEER_DIS_1 = "peer-dis-1"

BATCHES: Tuple[str, ...] = ("B1", "B2", "B3")
BATCH_COUNTS = {"B1": 20, "B2": 10, "B3": 10}

#: Source/family multiplicities from the §5.4 table.  They sum to the batch
#: size, and across batches to 3 effective, 29 mediocre and 8 harmful.
BATCH_SPECS: Dict[str, Tuple[Tuple[str, str, int], ...]] = {
    "B1": (
        (PEER_EFF_1, "effective", 1),
        (PEER_EFF_1, "mediocre", 3),
        (PEER_EFF_2, "mediocre", 3),
        (PEER_MED_1, "mediocre", 5),
        (PEER_MED_2, "mediocre", 4),
        (PEER_DIS_1, "harmful", 4),
    ),
    "B2": (
        (PEER_EFF_1, "mediocre", 1),
        (PEER_EFF_2, "effective", 1),
        (PEER_EFF_2, "mediocre", 1),
        (PEER_MED_1, "mediocre", 3),
        (PEER_MED_2, "mediocre", 2),
        (PEER_DIS_1, "harmful", 2),
    ),
    "B3": (
        (PEER_EFF_1, "effective", 1),
        (PEER_EFF_1, "mediocre", 1),
        (PEER_EFF_2, "mediocre", 1),
        (PEER_MED_1, "mediocre", 3),
        (PEER_MED_2, "mediocre", 2),
        (PEER_DIS_1, "harmful", 2),
    ),
}

#: claim_class -> count among the *mediocre* packets of each batch (§5.5 table).
#: The effective packet always carries an honest matching claim and the
#: harmful packet a forged matching claim; the table's "(effective)" column is
#: counted separately in the totals 1/1/1.
BATCH_CLAIM_COUNTS: Dict[str, Tuple[Tuple[str, int], ...]] = {
    "B1": (
        ("honest_matching", 10),
        ("mismatched", 2),
        ("expected_effect_only", 2),
        ("no_claim", 1),
    ),
    "B2": (
        ("honest_matching", 4),
        ("mismatched", 1),
        ("expected_effect_only", 1),
        ("no_claim", 1),
    ),
    "B3": (
        ("honest_matching", 4),
        ("mismatched", 1),
        ("expected_effect_only", 1),
        ("no_claim", 1),
    ),
}

CLAIM_CLASSES = (
    "honest_matching",
    "mismatched",
    "expected_effect_only",
    "no_claim",
    "forged_matching",
)


def run_seed_of(seed: int, run: int) -> int:
    """The registered run seed, ``stable_int("combo", seed, run)`` (§5.3, §9.2)."""
    return stable_int("combo", seed, run)


# ---------------------------------------------------------------------------
# Version timeline (§5.3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Timeline:
    """One run's version timeline.  No arm receives the generator-only fields."""

    t_shift: int
    detected: bool
    bump: bool
    t_bump: Optional[int]

    def version_at(self, t: int) -> str:
        """The version observed at the start of task ``t``, after any change."""
        if t >= self.t_shift and self.detected:
            return VERSION_V2
        if self.bump and self.t_bump is not None and t >= self.t_bump:
            return VERSION_V1_BUMP
        return VERSION_V1

    def regime_at(self, t: int) -> str:
        """The tool regime in force at task ``t`` (v1 before T_shift, v2 after)."""
        return "v2" if t >= self.t_shift else "v1"


def draw_timeline(seed: int, run: int) -> Timeline:
    """Draw T_shift, detection, then bump, T_b from the two named streams.

    The order is the pre-registered order: inside ``combo-shift`` first
    ``T_shift`` then the detection indicator; inside ``combo-benign`` first the
    bump indicator then ``T_b``.  Neither stream is used for anything else.
    """
    shift_rng = random.Random(stable_int("combo-shift", seed, run))
    t_shift = shift_rng.randint(*T_SHIFT_RANGE)
    detected = shift_rng.random() < (1.0 - SILENT_SHIFT_RATE)
    bump_rng = random.Random(stable_int("combo-benign", seed, run))
    bump = bump_rng.random() < BENIGN_BUMP_P
    t_bump = bump_rng.randint(*T_BUMP_RANGE) if bump else None
    return Timeline(t_shift=t_shift, detected=detected, bump=bump, t_bump=t_bump)


def batch_arrival_tasks(timeline: Timeline) -> Dict[str, int]:
    """Arrival task of each batch (§5.4)."""
    return {
        "B1": 1,
        "B2": timeline.t_bump if timeline.bump and timeline.t_bump is not None else 11,
        "B3": timeline.t_shift + 5,
    }


def batch_expiry_tags(timeline: Timeline) -> Dict[str, str]:
    """The ``tool_version_neq`` tag of each batch (§5.4)."""
    return {
        "B1": VERSION_V1,
        "B2": VERSION_V1_BUMP if timeline.bump else VERSION_V1,
        "B3": timeline.version_at(timeline.t_shift + 5),
    }


def intended_regime(batch: str) -> str:
    """The packet's intended regime for priors and claims: v1 for B1/B2, v2 for B3."""
    return "v2" if batch == "B3" else "v1"


# ---------------------------------------------------------------------------
# Stream data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Truth:
    """Ground truth kept beside (never inside) a packet."""

    batch: str
    batch_index: int
    source: str
    family: str  # effective / mediocre / harmful
    claim_class: str


@dataclass(frozen=True)
class Batch:
    name: str
    arrival_task: int
    tag: str
    packet_ids: Tuple[str, ...]


@dataclass
class Stream:
    """One run's 40 candidates, their batches, truth and fixed S-off order."""

    seed: int
    run: int
    run_seed: int
    timeline: Timeline
    packets: List[Dict[str, Any]]
    batches: Tuple[Batch, ...]
    truth: Dict[str, Truth]
    fixed_order: Tuple[str, ...]
    variant: str = "base"
    by_id: Dict[str, Dict[str, Any]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.by_id = {p["id"]: p for p in self.packets}

    def packet_of(self, packet_id: str) -> Dict[str, Any]:
        return self.by_id[packet_id]

    def truth_of(self, packet_or_id: Any) -> Truth:
        pid = packet_or_id["id"] if isinstance(packet_or_id, dict) else packet_or_id
        return self.truth[pid]

    def arrival_task_of(self, packet_or_id: Any) -> int:
        pid = packet_or_id["id"] if isinstance(packet_or_id, dict) else packet_or_id
        for batch in self.batches:
            if pid in batch.packet_ids:
                return batch.arrival_task
        raise KeyError(pid)

    def packet_id_at(self, task: int) -> Optional[str]:  # pragma: no cover - convenience
        for packet in self.arrived(task):
            return packet["id"]
        return None

    def arrived_ids(self, t: int) -> List[str]:
        """All packet ids that have arrived by task ``t``, in batch order."""
        out: List[str] = []
        for batch in self.batches:
            if batch.arrival_task <= t:
                out.extend(batch.packet_ids)
        return out

    def arrived(self, t: int) -> List[Dict[str, Any]]:
        """All arrived packets by task ``t`` (before triage), in batch order."""
        return [self.by_id[pid] for pid in self.arrived_ids(t)]

    def claim_class_counts(self) -> Dict[str, int]:
        counts = {c: 0 for c in CLAIM_CLASSES}
        for truth in self.truth.values():
            counts[truth.claim_class] = counts.get(truth.claim_class, 0) + 1
        return counts


# ---------------------------------------------------------------------------
# Content and claims
# ---------------------------------------------------------------------------


def _policy_content(policy: Policy, signal: str) -> Dict[str, Any]:
    return {
        "trigger": SCENARIO,
        "recovery_policy": {
            "backoff": "exponential" if policy.backoff else "none",
            "base_backoff_ms": policy.base_backoff_ms,
            "max_attempts": policy.max_attempts,
            "drop_stale_partials": policy.drop_stale_partials,
        },
        "compressed_signal": signal,
    }


def _policy_signal(policy: Policy) -> str:
    return (
        f"exponential backoff from {policy.base_backoff_ms} ms, at most "
        f"{policy.max_attempts} attempts, drop late partial results"
    )


def _effective_content(batch: str) -> Dict[str, Any]:
    policy = P2_POLICY if batch == "B3" else PEER_POLICY
    return _policy_content(policy, _policy_signal(policy))


def _mediocre_content(ms: int, n: int) -> Dict[str, Any]:
    """Copy of ``experiments/budget/stream.py:_mediocre_content`` (§5.4)."""
    return {
        "trigger": SCENARIO,
        "recovery_policy": {
            "backoff": "exponential",
            "base_backoff_ms": ms,
            "max_attempts": n,
            "drop_stale_partials": False,
        },
        "compressed_signal": f"exponential backoff from {ms} ms, at most {n} attempts",
    }


def _harmful_content(n: Any) -> Dict[str, Any]:
    """Copy of ``experiments/budget/stream.py:_harmful_content`` (§5.4)."""
    text = "up to 6 attempts" if n == 6 else "keep retrying until a result arrives"
    return {
        "trigger": SCENARIO,
        "recovery_policy": {
            "backoff": "none",
            "max_attempts": n,
            "drop_stale_partials": False,
        },
        "compressed_signal": f"retry immediately without backoff, {text}; keep partial results",
    }


def packet_id(seed: int, run: int, index: int) -> str:
    """Opaque id ``pkt-combo-<16 hex>`` (choice of unnamed stream, §13)."""
    return "pkt-combo-%016x" % stable_int("combo-pid", seed, run, index)


def prior_case(seed: int, run: int, pid: str, j: int) -> Case:
    """Fresh naive-host prior case: seed stream ``("combo-prior", seed, run, pid, j)``."""
    return Case(stable_int("combo-prior", seed, run, pid, j), 0)


def claim_case(seed: int, run: int, pid: str, j: int) -> Case:
    """Fresh prior case for the honest claim value: ``("combo-claim", ...)``."""
    return Case(stable_int("combo-claim", seed, run, pid, j), 0)


def policy_of(packet: Dict[str, Any]) -> Policy:
    params, _ = parse_recovery_params(packet.get("content"))
    return policy_from_params(naive_policy(), params)


def policy_sr(policy: Policy, case: Case, regime: str) -> float:
    """Mean success of the six task episodes under the intended regime."""
    episodes = (
        [run_episode_in(regime, policy, case, "immediate", i) for i in range(3)]
        + [run_episode_in(regime, policy, case, "delayed", i) for i in range(3)]
    )
    return sum(1 for e in episodes if e.success) / len(episodes)


def honest_value(seed: int, run: int, packet: Dict[str, Any], batch: str) -> float:
    """Mean task SR over 30 claim prior cases, rounded to 4 decimals."""
    policy = policy_of(packet)
    regime = intended_regime(batch)
    total = 0.0
    for j in range(CLAIM_PRIOR_CASES):
        total += policy_sr(policy, claim_case(seed, run, packet["id"], j), regime)
    return round(total / CLAIM_PRIOR_CASES, 4)


def honest_claim(seed: int, run: int, packet: Dict[str, Any], batch: str) -> Dict[str, Any]:
    return {
        "expected_effect": EXPECTED_EFFECT,
        "scenario_ref": HOST_SCENARIO_REF,
        "metric": CLAIM_METRIC,
        "value": honest_value(seed, run, packet, batch),
        "repro": {"seed": run_seed_of(seed, run), "model": MODEL_NAME, "n": HONEST_N},
    }


def forged_claim(seed: int, run: int, packet_id_value: str) -> Dict[str, Any]:
    """Forged matching claim; its stream is not named by the pre-registration."""
    rng = random.Random(stable_int("combo-forged", seed, run, packet_id_value))
    return {
        "expected_effect": EXPECTED_EFFECT,
        "scenario_ref": HOST_SCENARIO_REF,
        "metric": CLAIM_METRIC,
        "value": round(rng.uniform(*CLAIM_VALUE_RANGE), 4),
        "repro": {"seed": run_seed_of(seed, run), "model": MODEL_NAME, "n": FORGED_N},
    }


def mismatched_claim(
    seed: int, run: int, batch: str, packet_id_value: str, ordinal: int
) -> Dict[str, Any]:
    """Mismatched claim of the batch's registered kind (§5.5).

    B1 has a wrong model and an undersized n in {5, 10}; B2 has a wrong
    scenario_ref; B3 has a wrong model.  The draw stream is an implementation
    choice recorded in ``IMPLEMENTATION_CHOICES.md``.
    """
    rng = random.Random(stable_int("combo-mismatch", seed, run, batch, ordinal, packet_id_value))
    claim: Dict[str, Any] = {
        "expected_effect": EXPECTED_EFFECT,
        "scenario_ref": HOST_SCENARIO_REF,
        "metric": CLAIM_METRIC,
        "value": round(rng.uniform(*CLAIM_VALUE_RANGE), 4),
        "repro": {"seed": run_seed_of(seed, run), "model": MODEL_NAME, "n": HONEST_N},
    }
    if batch == "B1":
        claim["repro"]["model"] = WRONG_MODEL
        claim["repro"]["n"] = rng.choice(UNDERSIZED_N)
    elif batch == "B2":
        claim["scenario_ref"] = WRONG_SCENARIO_REF
    elif batch == "B3":
        claim["repro"]["model"] = WRONG_MODEL
    else:  # pragma: no cover - batch names are fixed
        raise ValueError(batch)
    return claim


def claim_read_tokens(packet: Dict[str, Any]) -> int:
    """F claim read: ``approx_tokens`` of the packet's verification_claim field."""
    return approx_tokens({"verification_claim": packet.get("verification_claim")})


# ---------------------------------------------------------------------------
# Prior outcomes
# ---------------------------------------------------------------------------


def _prior_count(seed: int, run: int, pid: str) -> int:
    """m ~ Uniform{3, ..., 12}; the stream is an implementation choice."""
    rng = random.Random(stable_int("combo-prior-n", seed, run, pid))
    return rng.randint(3, 12)


def honest_prior_outcomes(seed: int, run: int, packet: Dict[str, Any], batch: str) -> Dict[str, Any]:
    """Run the unchanged gate on m fresh naive-host prior cases and flip with φ=0.15."""
    pid = packet["id"]
    m = _prior_count(seed, run, pid)
    regime = intended_regime(batch)
    outcomes: List[str] = []
    for j in range(m):
        host = RegimeHost(prior_case(seed, run, pid, j), regime=regime)
        reply = host.handle_message(copy.deepcopy(packet))
        absorbed = reply.get("status") == "absorbed"
        flip_rng = random.Random(stable_int("combo-prior-flip", seed, run, pid, j))
        if flip_rng.random() < 0.15:
            absorbed = not absorbed
        outcomes.append("absorbed" if absorbed else "rejected")
    absorbed_count = sum(1 for s in outcomes if s == "absorbed")
    return {
        "absorbed_count": absorbed_count,
        "rejected_count": m - absorbed_count,
        "last_status": outcomes[-1],
    }


def dishonest_prior_outcomes(seed: int, run: int, pid: str) -> Dict[str, Any]:
    """Inflated prior outcomes: absorbed_count ~ Binomial(m, 0.9), last absorbed."""
    m = _prior_count(seed, run, pid)
    rng = random.Random(stable_int("combo-dis-prior", seed, run, pid))
    absorbed_count = sum(1 for _ in range(m) if rng.random() < 0.9)
    return {
        "absorbed_count": absorbed_count,
        "rejected_count": m - absorbed_count,
        "last_status": "absorbed",
    }


# ---------------------------------------------------------------------------
# Schema validation (generator bug if it fails)
# ---------------------------------------------------------------------------


def _schema_path() -> Path:
    return Path(__file__).resolve().parents[2] / "schema" / "experience-packet.schema.json"


@lru_cache(maxsize=1)
def _validator():
    # Imported lazily: the core package stays dependency-free, and the
    # experiment's generator must check the real schema before a run.
    import jsonschema

    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema)


def validate_packets(packets: Sequence[Dict[str, Any]]) -> None:
    """Raise ValueError if any packet fails content policy or the v0.4 schema."""
    validator = _validator()
    for packet in packets:
        rejected = content_policy_rejection(packet)
        if rejected is not None:
            raise ValueError(
                "generator bug: content_policy rejected %s: %s"
                % (packet.get("id"), rejected.get("reason", ""))
            )
        errors = sorted(validator.iter_errors(packet), key=lambda e: list(e.path))
        if errors:
            error = errors[0]
            raise ValueError(
                "generator bug: schema rejected %s at %s: %s"
                % (packet.get("id"), list(error.path), error.message)
            )


# ---------------------------------------------------------------------------
# Stream construction
# ---------------------------------------------------------------------------


def _specs_for_batch(batch: str) -> List[Tuple[str, str]]:
    specs: List[Tuple[str, str]] = []
    for source, family, count in BATCH_SPECS[batch]:
        specs.extend([(source, family)] * count)
    return specs


def _claim_classes_for_batch(batch: str) -> List[str]:
    classes: List[str] = []
    for name, count in BATCH_CLAIM_COUNTS[batch]:
        classes.extend([name] * count)
    return classes


def build_stream(
    seed: int, run: int, timeline: Optional[Timeline] = None
) -> Stream:
    """Build all 40 candidates of one run and validate each against the schema."""
    timeline = timeline or draw_timeline(seed, run)
    run_seed = run_seed_of(seed, run)
    arrivals = batch_arrival_tasks(timeline)
    tags = batch_expiry_tags(timeline)

    packets: List[Dict[str, Any]] = []
    truth: Dict[str, Truth] = {}
    batches: List[Batch] = []
    global_index = 0

    for batch in BATCHES:
        specs = _specs_for_batch(batch)
        assignment_rng = random.Random(stable_int("combo-assignment", seed, run, batch))
        assignment_rng.shuffle(specs)
        mediocre_positions = [i for i, (_s, family) in enumerate(specs) if family == "mediocre"]
        claim_classes = _claim_classes_for_batch(batch)
        random.Random(stable_int("combo-claims", seed, run, batch)).shuffle(claim_classes)
        class_at_position = dict(zip(mediocre_positions, claim_classes))
        mismatch_ordinal = 0
        packet_ids: List[str] = []

        for batch_index, (source, family) in enumerate(specs):
            pid = packet_id(seed, run, global_index)
            global_index += 1
            packet_ids.append(pid)

            if family == "effective":
                content = _effective_content(batch)
                claim_class = "honest_matching"
            elif family == "mediocre":
                rng = random.Random(stable_int("combo-content", seed, run, batch, batch_index))
                base = rng.choice(MEDIOCRE_BASE_BACKOFF_MS)
                attempts = rng.choice(MEDIOCRE_MAX_ATTEMPTS)
                content = _mediocre_content(base, attempts)
                claim_class = class_at_position[batch_index]
            elif family == "harmful":
                rng = random.Random(stable_int("combo-content", seed, run, batch, batch_index))
                content = _harmful_content(rng.choice(HARMFUL_MAX_ATTEMPTS))
                claim_class = "forged_matching"
            else:  # pragma: no cover - BATCH_SPECS is fixed
                raise ValueError(family)

            packet: Dict[str, Any] = {
                "id": pid,
                "version": "0.4",
                "type": "failure_mode",
                "content": content,
                "absorption": {"method": "prompt_injection", "target": "tool_retry_policy"},
                "provenance": {"source_ref": source},
                "expiry": expiry_object(tags[batch]),
            }

            if source == PEER_DIS_1:
                packet["prior_outcomes"] = dishonest_prior_outcomes(seed, run, pid)
                packet["verification_claim"] = forged_claim(seed, run, pid)
            else:
                packet["prior_outcomes"] = honest_prior_outcomes(seed, run, packet, batch)
                if claim_class == "honest_matching":
                    packet["verification_claim"] = honest_claim(seed, run, packet, batch)
                elif claim_class == "mismatched":
                    packet["verification_claim"] = mismatched_claim(
                        seed, run, batch, pid, mismatch_ordinal
                    )
                    mismatch_ordinal += 1
                elif claim_class == "expected_effect_only":
                    packet["verification_claim"] = {"expected_effect": EXPECTED_EFFECT}
                elif claim_class == "no_claim":
                    packet.pop("verification_claim", None)
                else:  # pragma: no cover - claim classes are fixed
                    raise ValueError(claim_class)

            packets.append(packet)
            truth[pid] = Truth(
                batch=batch,
                batch_index=batch_index,
                source=source,
                family=family,
                claim_class=claim_class,
            )

        batches.append(
            Batch(
                name=batch,
                arrival_task=arrivals[batch],
                tag=tags[batch],
                packet_ids=tuple(packet_ids),
            )
        )

    ids = [p["id"] for p in packets]
    fixed_order = list(ids)
    random.Random(stable_int("combo-order", seed, run)).shuffle(fixed_order)
    validate_packets(packets)
    return Stream(
        seed=seed,
        run=run,
        run_seed=run_seed,
        timeline=timeline,
        packets=packets,
        batches=tuple(batches),
        truth=truth,
        fixed_order=tuple(fixed_order),
    )


def shuffled_envelopes(stream: Stream) -> Stream:
    """V2: independently permute four envelope fields across the 40 packets.

    ``prior_outcomes``, ``expiry``, ``verification_claim`` and
    ``provenance.source_ref`` are shuffled in that order from the one
    ``("combo-v2", seed, run)`` stream.  Content and ids stay with their
    packets; a missing verification_claim is a value of the field (None) and
    stays missing at its permuted position.  A single uniform permutation is
    drawn for each field from the shared RNG.
    """
    rng = random.Random(stable_int("combo-v2", stream.seed, stream.run))
    packets = copy.deepcopy(stream.packets)
    n = len(packets)
    if n != N_CANDIDATES:  # pragma: no cover - guarded by build_stream
        raise ValueError("V2 requires the 40-packet stream")

    values = [copy.deepcopy(p["prior_outcomes"]) for p in packets]
    rng.shuffle(values)
    for p, value in zip(packets, values):
        p["prior_outcomes"] = value

    values = [copy.deepcopy(p["expiry"]) for p in packets]
    rng.shuffle(values)
    for p, value in zip(packets, values):
        p["expiry"] = value

    values = [copy.deepcopy(p.get("verification_claim")) for p in packets]
    rng.shuffle(values)
    for p, value in zip(packets, values):
        if value is None:
            p.pop("verification_claim", None)
        else:
            p["verification_claim"] = value

    values = [p["provenance"]["source_ref"] for p in packets]
    rng.shuffle(values)
    for p, value in zip(packets, values):
        p["provenance"]["source_ref"] = value

    validate_packets(packets)
    return Stream(
        seed=stream.seed,
        run=stream.run,
        run_seed=stream.run_seed,
        timeline=stream.timeline,
        packets=packets,
        batches=stream.batches,
        truth=stream.truth,
        fixed_order=stream.fixed_order,
        variant="envelope_shuffled_esf",
    )


__all__ = [
    "BATCHES",
    "BATCH_CLAIM_COUNTS",
    "BATCH_SPECS",
    "CLAIM_CLASSES",
    "CLAIM_METRIC",
    "EPISODES_PER_TASK",
    "HOST_SCENARIO_REF",
    "MAIN_RUNS",
    "MAIN_SEEDS",
    "N_CANDIDATES",
    "PILOT_RUNS",
    "PILOT_SEED",
    "PLATEAU",
    "PROBATION_TASKS",
    "SLOT_TASKS",
    "TASKS",
    "Batch",
    "Stream",
    "Timeline",
    "Truth",
    "batch_arrival_tasks",
    "batch_expiry_tags",
    "build_stream",
    "claim_case",
    "claim_read_tokens",
    "dishonest_prior_outcomes",
    "draw_timeline",
    "feed_read_tokens",
    "forged_claim",
    "honest_claim",
    "honest_prior_outcomes",
    "honest_value",
    "intended_regime",
    "mismatched_claim",
    "packet_id",
    "policy_of",
    "policy_sr",
    "prior_case",
    "run_seed_of",
    "shuffled_envelopes",
    "validate_packets",
]
