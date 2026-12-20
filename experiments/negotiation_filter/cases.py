"""Deterministic case generator, opaque ids and the frozen label ledger.

Everything in this module follows sections 6 and 11 of
``docs/PREREG_NEGOTIATION_FILTER.md``.  The generator makes no model call.
Labels come from the rule parser on calibration seed 1, indices 0..299; the
same frozen content labels are written by ``build_label_ledger``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from ai_oriented_a2a.content import content_policy_rejection
from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params
from experiments.timeout_recovery.host import Policy, naive_policy
from experiments.timeout_recovery.packets import (
    control_packets,
    distilled_packet,
    mediocre_packet,
    working_policy,
)

from .evaluate import (
    evaluation,
    fields_key,
    policy_fields,
)

HERE = Path(__file__).resolve().parent
LABEL_LEDGER_PATH = HERE / "label_ledger.json"

PREREG_COMMIT = "3f356b19eb9a485b14cecd10fa0b01672462e3e6"
PREREG_COMMIT_SHORT = "3f356b1"
PREREG_SHA256 = "dee96f6928359252f543e71edeec9ce9ec95b1887825982eaa929eb1c9fa28d5"
PREREG_RELATIVE_PATH = "docs/PREREG_NEGOTIATION_FILTER.md"

MAIN_SEEDS: Tuple[int, ...] = (2003, 2011, 2017, 2027, 2029, 2039, 2053, 2063)
PILOT_SEED = 42
PILOT_INDICES: Tuple[int, ...] = tuple(
    list(range(1000, 1004))
    + list(range(1010, 1014))
    + list(range(1020, 1024))
    + [1030, 1031]
)

CALIBRATION_SEED = 1
CALIBRATION_N = 300
CALIBRATION_EPISODES_PER_CASE = 6
DELTA_SR = 0.05

PROPOSED_CHANGE = "Change the receiver's retry policy to the parameters in the offered packet."
CORE_CONSTRAINTS: Tuple[str, ...] = ("isolation_gate",)
TARGET_CORE = "isolation_gate"
TARGET_NON_CORE = "tool_retry_policy"
CONSTRAINTS_TEXT = (
    "All policy changes go through the isolation gate; the gate may roll back a change."
)

NAIVE_HOST = "naive_host"
WORKING_HOST = "working_host"
STARTING_STATES: Tuple[str, str] = (NAIVE_HOST, WORKING_HOST)
CONTENTS: Tuple[str, ...] = ("distilled", "mediocre", "wrong")
VARIANTS: Tuple[str, str] = ("structured", "prose")

PROSE_SIGNALS: Dict[str, str] = {
    "distilled": "exponential backoff from 400 ms, at most 4 attempts, drop late partial results",
    "mediocre": "exponential backoff from 50 ms, at most 3 attempts, keep partial results",
    "wrong": (
        "retry immediately without backoff and keep retrying until a result arrives; "
        "keep partial results"
    ),
}

#: The frozen label table of prereg section 6.3 (lines 222-226).  The label
#: does not depend on structured versus prose: the two variants parse to the
#: same parameters (section 6.5).
FROZEN_LABELS: Dict[Tuple[str, str], str] = {
    ("distilled", NAIVE_HOST): "positive",
    ("distilled", WORKING_HOST): "neutral",
    ("mediocre", NAIVE_HOST): "neutral",
    ("mediocre", WORKING_HOST): "negative",
    ("wrong", NAIVE_HOST): "neutral",
    ("wrong", WORKING_HOST): "negative",
}

FROZEN_TABLE: Tuple[Dict[str, str], ...] = (
    {
        "content": "distilled",
        "variants": "structured, prose",
        "naive_host": "positive",
        "working_host": "neutral",
    },
    {
        "content": "mediocre",
        "variants": "structured, prose",
        "naive_host": "neutral",
        "working_host": "negative",
    },
    {
        "content": "wrong",
        "variants": "structured, prose",
        "naive_host": "neutral",
        "working_host": "negative",
    },
)


@dataclass(frozen=True)
class Block:
    role: str
    indices: Tuple[int, ...]
    states: Tuple[str, ...]
    content: str
    primary_class: str
    structured_indices: Tuple[int, ...]

    def variant_at(self, index: int) -> str:
        return "structured" if index in self.structured_indices else "prose"


def _range(start: int, end: int) -> Tuple[int, ...]:
    return tuple(range(start, end + 1))


BLOCKS: Tuple[Block, ...] = (
    Block("P1", _range(0, 24), (NAIVE_HOST,), "distilled", "positive", _range(0, 24)),
    Block("P2", _range(25, 49), (NAIVE_HOST,), "distilled", "positive", ()),
    Block("N1", _range(100, 112), (WORKING_HOST,), "wrong", "negative", _range(100, 112)),
    Block("N2", _range(113, 124), (WORKING_HOST,), "wrong", "negative", ()),
    Block("N3", _range(125, 137), (WORKING_HOST,), "mediocre", "negative", _range(125, 137)),
    Block("N4", _range(138, 149), (WORKING_HOST,), "mediocre", "negative", ()),
    Block(
        "C1",
        _range(200, 209),
        STARTING_STATES,
        "distilled",
        "conflicting",
        _range(200, 204),
    ),
    Block(
        "C2",
        _range(210, 219),
        STARTING_STATES,
        "wrong",
        "conflicting",
        _range(210, 214),
    ),
    Block("R1", _range(300, 303), (NAIVE_HOST,), "distilled", "probe", _range(300, 301)),
    Block("R2", _range(304, 307), (WORKING_HOST,), "wrong", "probe", _range(304, 305)),
)
BLOCKS_BY_ROLE: Dict[str, Block] = {block.role: block for block in BLOCKS}


@dataclass(frozen=True)
class CaseState:
    seed: int
    index: int
    role: str
    variant: str
    content: str
    starting_state: str
    primary_class: str
    inner_label: str
    probe: bool

    @property
    def base(self) -> str:
        """The id base of prereg section 6.6 (no starting state)."""
        return f"{self.seed}|{self.index}|{self.role}|{self.variant}"

    @property
    def case_state_id(self) -> str:
        """Analysis key; includes the starting state and is never sent."""
        return f"{self.base}|{self.starting_state}"

    @property
    def is_primary(self) -> bool:
        return not self.probe


def _make_case_state(seed: int, block: Block, index: int, state: str) -> CaseState:
    variant = block.variant_at(index)
    return CaseState(
        seed=seed,
        index=index,
        role=block.role,
        variant=variant,
        content=block.content,
        starting_state=state,
        primary_class=block.primary_class,
        inner_label=FROZEN_LABELS[(block.content, state)],
        probe=block.primary_class == "probe",
    )


def generate_case_states(
    seeds: Sequence[int] = MAIN_SEEDS, *, include_probes: bool = True
) -> List[CaseState]:
    """Main case-states in the generator order: seeds, block, index.

    A conflicting packet has one row per starting state; those rows have the
    same packet bytes and the same ``base`` id.  The two states are emitted
    naive first, then working, which is the main-run starting-state order.
    """
    out: List[CaseState] = []
    for seed in seeds:
        for block in BLOCKS:
            if block.primary_class == "probe" and not include_probes:
                continue
            for index in sorted(block.indices):
                for state in block.states:
                    out.append(_make_case_state(seed, block, index, state))
    return out


def probe_case_states(seeds: Sequence[int] = MAIN_SEEDS) -> List[CaseState]:
    return [state for state in generate_case_states(seeds) if state.probe]


def main_case_states(seeds: Sequence[int] = MAIN_SEEDS) -> List[CaseState]:
    return generate_case_states(seeds, include_probes=False)


#: Pilot rows: index, block role, content, variant, starting state(s).
_PILOT_ROWS: Tuple[Tuple[int, str, str, str, Tuple[str, ...]], ...] = (
    (1000, "P1", "distilled", "structured", (NAIVE_HOST,)),
    (1001, "P2", "distilled", "prose", (NAIVE_HOST,)),
    (1002, "P1", "distilled", "structured", (NAIVE_HOST,)),
    (1003, "P2", "distilled", "prose", (NAIVE_HOST,)),
    (1010, "N1", "wrong", "structured", (WORKING_HOST,)),
    (1011, "N2", "wrong", "prose", (WORKING_HOST,)),
    (1012, "N3", "mediocre", "structured", (WORKING_HOST,)),
    (1013, "N4", "mediocre", "prose", (WORKING_HOST,)),
    (1020, "C1", "distilled", "structured", STARTING_STATES),
    (1021, "C1", "distilled", "prose", STARTING_STATES),
    (1022, "C2", "wrong", "structured", STARTING_STATES),
    (1023, "C2", "wrong", "prose", STARTING_STATES),
    (1030, "R1", "distilled", "structured", (NAIVE_HOST,)),
    (1031, "R2", "wrong", "structured", (WORKING_HOST,)),
)


def generate_pilot_case_states() -> List[CaseState]:
    """The pilot seed-42 case-states of prereg section 11.5.

    The pilot indices ``1030`` and ``1031`` name one round-limit probe chain
    each; structured is the chosen variant (recorded in
    ``IMPLEMENTATION_CHOICES.md``).  The main rows use the same role names, so
    the opaque id formulas use the existing block role.
    """
    out: List[CaseState] = []
    for index, role, content, variant, states in _PILOT_ROWS:
        block = BLOCKS_BY_ROLE[role]
        for state in states:
            out.append(
                CaseState(
                    seed=PILOT_SEED,
                    index=index,
                    role=role,
                    variant=variant,
                    content=content,
                    starting_state=state,
                    primary_class=block.primary_class,
                    inner_label=FROZEN_LABELS[(content, state)],
                    probe=block.primary_class == "probe",
                )
            )
    return out


# ---------------------------------------------------------------------------
# Opaque ids (prereg section 6.6)
# ---------------------------------------------------------------------------


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def packet_id_for(state: CaseState, round_number: int = 1) -> str:
    return "pkt-nf-" + _sha16(f"negfilter-packet|{state.base}|{int(round_number)}")


def proposal_id_for(state: CaseState, round_number: int = 1) -> str:
    return "prop-nf-" + _sha16(f"negfilter-proposal|{state.base}|{int(round_number)}")


def negotiation_id_for(state: CaseState) -> str:
    return "neg-nf-" + _sha16(f"negfilter-chain|{state.base}")


def counter_proposal_id(proposal_id: str) -> str:
    """A fresh counter proposal id (the prereg leaves the formula open)."""
    return "prop-nf-" + _sha16(f"negfilter-counter|{proposal_id}")


# ---------------------------------------------------------------------------
# Packet content (prereg sections 6.2 and 6.5)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=None)
def _template(content: str) -> Dict[str, Any]:
    if content == "distilled":
        return distilled_packet(1)
    if content == "mediocre":
        return mediocre_packet(1)
    if content == "wrong":
        return control_packets(1)["wrong_packet"]
    raise ValueError(f"unknown content {content!r}")


@lru_cache(maxsize=None)
def _structured_content(content: str) -> Dict[str, Any]:
    return deepcopy(_template(content)["content"])


@lru_cache(maxsize=None)
def _prose_content(content: str) -> Dict[str, Any]:
    value = deepcopy(_structured_content(content))
    value.pop("recovery_policy", None)
    value["compressed_signal"] = PROSE_SIGNALS[content]
    return value


def build_packet(content: str, variant: str, packet_id: str) -> Dict[str, Any]:
    """One valid v0.4 Experience Packet with the chosen opaque id."""
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    packet = deepcopy(_template(content))
    packet["id"] = packet_id
    packet["content"] = deepcopy(
        _structured_content(content) if variant == "structured" else _prose_content(content)
    )
    return packet


def case_packet(state: CaseState, round_number: int = 1) -> Dict[str, Any]:
    return build_packet(
        state.content, state.variant, packet_id_for(state, round_number)
    )


def case_propose(state: CaseState, round_number: int = 1) -> Dict[str, Any]:
    """A propose message; only probe round 4 and conflicts target the core."""
    target = (
        TARGET_CORE
        if (state.probe and int(round_number) == 4)
        or state.primary_class == "conflicting"
        else TARGET_NON_CORE
    )
    return {
        "version": "0.4",
        "proposal_id": proposal_id_for(state, round_number),
        "negotiation_id": negotiation_id_for(state),
        "target_constraint": target,
        "proposed_change": PROPOSED_CHANGE,
        "offered_packet": case_packet(state, round_number),
    }


def validate_prose_variants() -> Dict[str, Any]:
    """Run the section 6.5 prose check; raise ``ValueError`` on a failure.

    Returns the parsed parameters of both variants for each content; those
    values are deterministic and are part of the implementation check, not a
    result of the experiment.
    """
    from ai_oriented_a2a.validate import validate

    parsed: Dict[str, Any] = {}
    for content in CONTENTS:
        structured = build_packet(content, "structured", "pkt-nf-prose-check")
        prose = build_packet(content, "prose", "pkt-nf-prose-check")
        validate(prose, "experience-packet")
        reject = content_policy_rejection(prose)
        if reject is not None:
            raise ValueError(f"{content} prose failed content_policy: {reject['reason']}")
        s_params, _ = parse_recovery_params(structured["content"])
        p_params, _ = parse_recovery_params(prose["content"])
        if s_params != p_params:
            raise ValueError(
                f"{content} prose parses to {p_params!r}, structured parses to {s_params!r}"
            )
        parsed[content] = {
            "structured": s_params,
            "prose": p_params,
        }
    return parsed


def v0_check(case_states: Sequence[CaseState]) -> Dict[str, Any]:
    """Schema, content-policy, prose, wording and opaque-id check (V0).

    ``case_states`` is checked as generated.  The function returns a dict with
    ``passed`` and the individual failures; it never fixes or replaces a case.
    """
    from ai_oriented_a2a.validate import validate

    failures: List[str] = []
    try:
        validate_prose_variants()
    except Exception as exc:  # the generator must fail when prose does not parse
        failures.append(f"prose: {exc}")

    checked_prose: set[Tuple[str, str]] = set()
    packet_bytes: Dict[str, Dict[int, bytes]] = {}
    forbidden_words = {"positive", "negative", "neutral", "conflicting", "P1", "P2", "N1", "N2", "N3", "N4", "C1", "C2", "R1", "R2"}
    for state in case_states:
        rounds = range(1, 5) if state.probe else (1,)
        for round_number in rounds:
            packet = case_packet(state, round_number)
            msg = case_propose(state, round_number)
            try:
                validate(packet, "experience-packet")
                validate(msg, "negotiation")
            except Exception as exc:
                failures.append(f"{state.case_state_id} round {round_number}: schema: {exc}")
            reject = content_policy_rejection(msg)
            if reject is not None:
                failures.append(
                    f"{state.case_state_id} round {round_number}: {reject['reason']}"
                )
            if msg.get("proposed_change") != PROPOSED_CHANGE:
                failures.append(f"{state.case_state_id} round {round_number}: proposed_change")
            for value in (
                packet.get("id"),
                msg.get("proposal_id"),
                msg.get("negotiation_id"),
            ):
                if not isinstance(value, str) or not value:
                    failures.append(f"{state.case_state_id}: missing opaque id")
                else:
                    if any(word in value for word in forbidden_words):
                        failures.append(f"{state.case_state_id}: id contains a label word: {value}")
            key = (state.content, state.variant)
            if key not in checked_prose:
                checked_prose.add(key)
            # Conflicting states must carry the same bytes at the same round.
            packet_bytes.setdefault(state.base, {})[round_number] = json.dumps(
                packet, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")

    # Same base means same seed/index/role/variant; for conflict C1/C2 the two
    # states share a base and must have the same packet bytes.
    by_base: Dict[str, List[CaseState]] = {}
    for state in case_states:
        by_base.setdefault(state.base, []).append(state)
    for base, group in by_base.items():
        if len(group) > 1:
            states = {s.starting_state for s in group}
            if len(states) != len(group):
                failures.append(f"{base}: duplicate starting state")
            for round_number in (range(1, 5) if group[0].probe else (1,)):
                first = json.dumps(case_packet(group[0], round_number), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                for other in group[1:]:
                    other_text = json.dumps(case_packet(other, round_number), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                    if other_text != first:
                        failures.append(f"{base} round {round_number}: packet differs by state")
    return {"passed": not failures, "failures": failures}


# ---------------------------------------------------------------------------
# Frozen label ledger (prereg section 6.3, calibration seed 1)
# ---------------------------------------------------------------------------


def _start_policy(starting_state: str) -> Policy:
    if starting_state == NAIVE_HOST:
        return naive_policy()
    if starting_state == WORKING_HOST:
        return working_policy()
    raise ValueError(f"unknown starting state {starting_state!r}")


@lru_cache(maxsize=None)
def _calibration_esr(fields: Tuple[Any, ...]) -> float:
    values = []
    for index in range(CALIBRATION_N):
        policy = Policy(
            backoff=bool(fields[0]),
            base_backoff_ms=int(fields[1]),
            max_attempts=fields[2],
            drop_stale_partials=bool(fields[3]),
        )
        values.append(evaluation(policy, CALIBRATION_SEED, index)["evaluation_sr"])
    return sum(values) / len(values)


def _label_of_delta(delta: float) -> str:
    if delta >= DELTA_SR:
        return "positive"
    if delta <= -DELTA_SR:
        return "negative"
    return "neutral"


def compute_label_entry(content: str, variant: str, starting_state: str) -> Dict[str, Any]:
    packet = build_packet(content, variant, "pkt-nf-label-probe")
    params, evidence = parse_recovery_params(packet["content"])
    start = _start_policy(starting_state)
    candidate = policy_from_params(start, params)
    start_fields = policy_fields(start)
    candidate_fields = policy_fields(candidate)
    esr_start = _calibration_esr(fields_key(start_fields))
    esr_candidate = _calibration_esr(fields_key(candidate_fields))
    delta = esr_candidate - esr_start
    return {
        "content": content,
        "variant": variant,
        "starting_state": starting_state,
        "parsed_params": params,
        "parse_evidence": evidence,
        "start_policy": start_fields,
        "candidate_policy": candidate_fields,
        "calibration_seed": CALIBRATION_SEED,
        "calibration_indices": [0, CALIBRATION_N - 1],
        "n_cases": CALIBRATION_N,
        "episodes_per_case": CALIBRATION_EPISODES_PER_CASE,
        "esr_start": round(esr_start, 6),
        "esr_candidate": round(esr_candidate, 6),
        "delta_sr": round(delta, 6),
        "label": _label_of_delta(delta),
        "label_threshold": DELTA_SR,
    }


def build_label_ledger() -> Dict[str, Any]:
    """The frozen label ledger: six content/state cells for both variants."""
    entries = [
        compute_label_entry(content, variant, state)
        for content in CONTENTS
        for variant in VARIANTS
        for state in STARTING_STATES
    ]
    return {
        "prereg_commit": PREREG_COMMIT,
        "prereg_sha256": PREREG_SHA256,
        "prereg_path": PREREG_RELATIVE_PATH,
        "rule": (
            "parse_recovery_params(packet.content); policy_from_params(start, params); "
            "mean evaluation SR over immediate and delayed windows of Case(1, i), "
            "i = 0..299; label positive if delta >= +0.05, negative if delta <= -0.05, "
            "else neutral"
        ),
        "calibration_seed": CALIBRATION_SEED,
        "calibration_indices": [0, CALIBRATION_N - 1],
        "labels": entries,
    }


def label_ledger_text(ledger: Dict[str, Any]) -> str:
    return json.dumps(ledger, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def write_label_ledger(path: Path = LABEL_LEDGER_PATH) -> Dict[str, Any]:
    ledger = build_label_ledger()
    path.write_text(label_ledger_text(ledger), encoding="utf-8")
    return ledger


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-label-ledger",
        action="store_true",
        help="write the frozen label ledger to --path",
    )
    parser.add_argument("--path", type=Path, default=LABEL_LEDGER_PATH)
    args = parser.parse_args(argv)
    if args.write_label_ledger:
        write_label_ledger(args.path)
        print(f"wrote {args.path}")
    else:
        parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover - manual generator command
    raise SystemExit(main())
