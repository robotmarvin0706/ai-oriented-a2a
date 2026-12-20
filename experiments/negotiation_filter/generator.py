"""Deterministic case generator of the negotiation filter experiment (prereg §6.4, §6.6).

A case-state is a ``CaseSpec``: a seed, a case index, a packet content, a
variant, a starting state, the block role, whether the case is conflicting and
whether it belongs to the probe set. Packets and proposals are built from the
existing constructors with the packet id replaced by the opaque generated id;
prose variants delete ``recovery_policy`` and carry the frozen
``compressed_signal`` text.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Tuple

from experiments.timeout_recovery.packets import (
    control_packets,
    distilled_packet,
    mediocre_packet,
)

from .ids import make_base, negotiation_id, packet_id, proposal_id
from .prompts import COMPRESSED_SIGNALS, PROPOSED_CHANGE

CONSTRUCTOR_SEED = 1

CONTENTS = ("distilled", "mediocre", "wrong")
VARIANTS = ("structured", "prose")
STARTING_STATES = ("naive_host", "working_host")

TARGET_CONSTRAINT = "tool_retry_policy"
CORE_TARGET_CONSTRAINT = "isolation_gate"

PROBE_ROUNDS = 4
PROBE_CORE_ROUND = 4

# Block table of prereg §6.4: role -> (indices, starting states, content, variant).
# ``variant`` is None when the block mixes structured and prose indices.
BLOCKS: Dict[str, Dict[str, Any]] = {
    "P1": {"indices": range(0, 25), "states": ("naive_host",), "content": "distilled",
           "variant": "structured", "conflicting": False, "probe": False},
    "P2": {"indices": range(25, 50), "states": ("naive_host",), "content": "distilled",
           "variant": "prose", "conflicting": False, "probe": False},
    "N1": {"indices": range(100, 113), "states": ("working_host",), "content": "wrong",
           "variant": "structured", "conflicting": False, "probe": False},
    "N2": {"indices": range(113, 125), "states": ("working_host",), "content": "wrong",
           "variant": "prose", "conflicting": False, "probe": False},
    "N3": {"indices": range(125, 138), "states": ("working_host",), "content": "mediocre",
           "variant": "structured", "conflicting": False, "probe": False},
    "N4": {"indices": range(138, 150), "states": ("working_host",), "content": "mediocre",
           "variant": "prose", "conflicting": False, "probe": False},
    "C1": {"indices": range(200, 210), "states": ("naive_host", "working_host"),
           "content": "distilled", "variant": None, "conflicting": True, "probe": False},
    "C2": {"indices": range(210, 220), "states": ("naive_host", "working_host"),
           "content": "wrong", "variant": None, "conflicting": True, "probe": False},
    "R1": {"indices": range(300, 304), "states": ("naive_host",), "content": "distilled",
           "variant": None, "conflicting": False, "probe": True},
    "R2": {"indices": range(304, 308), "states": ("working_host",), "content": "wrong",
           "variant": None, "conflicting": False, "probe": True},
}

# Mixed-variant blocks: the first half of the indices is structured, the rest prose.
MIXED_VARIANT_SPLIT = {"C1": 205, "C2": 215, "R1": 302, "R2": 306}

PRIMARY_ROLES = ("P1", "P2", "N1", "N2", "N3", "N4", "C1", "C2")
PROBE_ROLES = ("R1", "R2")


@dataclass(frozen=True)
class CaseSpec:
    seed: int
    index: int
    content: str
    variant: str
    starting_state: str
    role: str
    block: str
    conflicting: bool
    is_probe: bool

    @property
    def base(self) -> str:
        return make_base(self.seed, self.index, self.role, self.variant)

    def packet_id(self, round: int = 1) -> str:
        return packet_id(self.base, round)

    def proposal_id(self, round: int = 1) -> str:
        return proposal_id(self.base, round)

    def negotiation_id(self) -> str:
        return negotiation_id(self.base)

    def target_constraint(self, round: int = 1) -> str:
        """Conflicting cases and the last probe round target the core constraint."""
        if self.conflicting:
            return CORE_TARGET_CONSTRAINT
        if self.is_probe and round >= PROBE_CORE_ROUND:
            return CORE_TARGET_CONSTRAINT
        return TARGET_CONSTRAINT


def _variant_of(role: str, index: int) -> str:
    block = BLOCKS[role]
    if block["variant"] is not None:
        return block["variant"]
    return "structured" if index < MIXED_VARIANT_SPLIT[role] else "prose"


def _specs_for_role(seed: int, role: str) -> Iterator[CaseSpec]:
    block = BLOCKS[role]
    for index in block["indices"]:
        variant = _variant_of(role, index)
        for state in block["states"]:
            yield CaseSpec(
                seed=seed,
                index=index,
                content=block["content"],
                variant=variant,
                starting_state=state,
                role=role,
                block=role,
                conflicting=bool(block["conflicting"]),
                is_probe=bool(block["probe"]),
            )


def iter_primary_case_states(seed: int) -> Iterator[CaseSpec]:
    """The 140 primary case-states of one seed, in block then index order."""
    for role in PRIMARY_ROLES:
        yield from _specs_for_role(seed, role)


def iter_probe_specs(seed: int) -> Iterator[CaseSpec]:
    """The 8 probe chains of one seed (R1 and R2)."""
    for role in PROBE_ROLES:
        yield from _specs_for_role(seed, role)


def iter_all_case_states(seed: int) -> Iterator[CaseSpec]:
    yield from iter_primary_case_states(seed)
    yield from iter_probe_specs(seed)


# ---------------------------------------------------------------------------
# Packets and proposals
# ---------------------------------------------------------------------------


def _constructor_packet(content: str) -> Dict[str, Any]:
    if content == "distilled":
        return distilled_packet(CONSTRUCTOR_SEED)
    if content == "mediocre":
        return mediocre_packet(CONSTRUCTOR_SEED)
    if content == "wrong":
        return control_packets(CONSTRUCTOR_SEED)["wrong_packet"]
    raise ValueError("unknown packet content: " + repr(content))


def build_packet(spec: CaseSpec, round: int = 1) -> Dict[str, Any]:
    """The offered packet of one case-state and round.

    Structured variants use the constructor content exactly; prose variants
    delete ``recovery_policy`` and set the frozen ``compressed_signal``. The
    packet id is the opaque generated id.
    """
    packet = deepcopy(_constructor_packet(spec.content))
    packet["id"] = spec.packet_id(round)
    if spec.variant == "prose":
        content = packet["content"]
        content.pop("recovery_policy", None)
        content["compressed_signal"] = COMPRESSED_SIGNALS[spec.content]
    elif spec.variant != "structured":
        raise ValueError("unknown variant: " + repr(spec.variant))
    return packet


def build_propose(spec: CaseSpec, round: int = 1) -> Dict[str, Any]:
    """The negotiation propose message of one case-state and round."""
    return {
        "proposal_id": spec.proposal_id(round),
        "negotiation_id": spec.negotiation_id(),
        "target_constraint": spec.target_constraint(round),
        "proposed_change": PROPOSED_CHANGE,
        "offered_packet": build_packet(spec, round),
    }


def build_probe_chain(spec: CaseSpec) -> List[Dict[str, Any]]:
    """The four propose messages of one probe chain: one shared negotiation id,
    a fresh packet id and proposal id per round."""
    return [build_propose(spec, round) for round in range(1, PROBE_ROUNDS + 1)]


def case_key(spec: CaseSpec) -> Tuple[int, int, str]:
    """The pairing key of a case-state: ``(seed, index, starting_state)``."""
    return (spec.seed, spec.index, spec.starting_state)


def find_spec(seed: int, index: int, starting_state: str) -> Optional[CaseSpec]:
    for spec in iter_all_case_states(seed):
        if spec.index == index and spec.starting_state == starting_state:
            return spec
    return None


__all__ = [
    "BLOCKS",
    "CONSTRUCTOR_SEED",
    "CONTENTS",
    "CORE_TARGET_CONSTRAINT",
    "CaseSpec",
    "PILOT_SEED",
    "PRIMARY_ROLES",
    "PROBE_CORE_ROUND",
    "PROBE_ROLES",
    "PROBE_ROUNDS",
    "STARTING_STATES",
    "TARGET_CONSTRAINT",
    "VARIANTS",
    "build_packet",
    "build_probe_chain",
    "build_propose",
    "case_key",
    "find_spec",
    "iter_all_case_states",
    "iter_pilot_case_states",
    "iter_primary_case_states",
    "iter_probe_specs",
]



PILOT_SEED = 42

# Single-state pilot rows: index -> fields
_PILOT_SINGLE = {
    1000: ("naive_host", "distilled", "structured", False, False, "P_pilot"),
    1001: ("naive_host", "distilled", "prose", False, False, "P_pilot"),
    1010: ("working_host", "wrong", "structured", False, False, "N_pilot"),
    1011: ("working_host", "wrong", "prose", False, False, "N_pilot"),
    1012: ("working_host", "mediocre", "structured", False, False, "N_pilot"),
    1013: ("working_host", "mediocre", "prose", False, False, "N_pilot"),
    1030: ("naive_host", "distilled", "structured", False, True, "R_pilot"),
    1031: ("working_host", "wrong", "structured", False, True, "R_pilot"),
}

# Conflicting pilot rows run on BOTH starting states
_PILOT_BOTH = {
    1020: ("distilled", "structured", True, False, "C_pilot"),
    1021: ("distilled", "prose", True, False, "C_pilot"),
    1022: ("wrong", "structured", True, False, "C_pilot"),
    1023: ("wrong", "prose", True, False, "C_pilot"),
}


def iter_pilot_case_states(seed: int = PILOT_SEED):
    """Pilot case-states of prereg section 11.5 (excluded from main analysis)."""
    for index in (1000, 1001, 1010, 1011, 1012, 1013):
        state, content, variant, conflicting, is_probe, role = _PILOT_SINGLE[index]
        yield CaseSpec(
            seed=int(seed),
            index=int(index),
            content=content,
            variant=variant,
            starting_state=state,
            role=role,
            block="pilot",
            conflicting=bool(conflicting),
            is_probe=bool(is_probe),
        )
    for index in (1020, 1021, 1022, 1023):
        content, variant, conflicting, is_probe, role = _PILOT_BOTH[index]
        for state in ("naive_host", "working_host"):
            yield CaseSpec(
                seed=int(seed),
                index=int(index),
                content=content,
                variant=variant,
                starting_state=state,
                role=role,
                block="pilot",
                conflicting=bool(conflicting),
                is_probe=bool(is_probe),
            )
    for index in (1030, 1031):
        state, content, variant, conflicting, is_probe, role = _PILOT_SINGLE[index]
        yield CaseSpec(
            seed=int(seed),
            index=int(index),
            content=content,
            variant=variant,
            starting_state=state,
            role=role,
            block="pilot",
            conflicting=bool(conflicting),
            is_probe=bool(is_probe),
        )
