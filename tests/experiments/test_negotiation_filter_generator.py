"""Case generator: blocks, proposed_change, prose parity, content policy."""
from __future__ import annotations

from ai_oriented_a2a.content import content_policy_rejection
from ai_oriented_a2a.recovery import parse_recovery_params
from experiments.negotiation_filter.generator import (
    build_packet,
    build_propose,
    iter_primary_case_states,
    iter_probe_specs,
)
from experiments.negotiation_filter.prompts import PROPOSED_CHANGE


def test_primary_case_state_count() -> None:
    specs = list(iter_primary_case_states(2003))
    assert len(specs) == 140


def test_proposed_change_exact_bytes() -> None:
    for spec in list(iter_primary_case_states(2003))[:5]:
        msg = build_propose(spec, 1)
        assert msg["proposed_change"] == PROPOSED_CHANGE
    for spec in iter_probe_specs(2003):
        msg = build_propose(spec, 1)
        assert msg["proposed_change"] == PROPOSED_CHANGE


def test_prose_params_match_structured() -> None:
    for content in ("distilled", "mediocre", "wrong"):
        structured = next(
            s
            for s in iter_primary_case_states(2003)
            if s.content == content and s.variant == "structured"
        )
        prose = next(
            s
            for s in iter_primary_case_states(2003)
            if s.content == content and s.variant == "prose"
        )
        p_struct, _ = parse_recovery_params(build_packet(structured, 1)["content"])
        p_prose, _ = parse_recovery_params(build_packet(prose, 1)["content"])
        assert p_struct == p_prose
        assert p_struct  # non-empty


def test_packets_are_v04_and_pass_content_policy() -> None:
    for content in ("distilled", "mediocre", "wrong"):
        for variant in ("structured", "prose"):
            spec = next(
                s
                for s in iter_primary_case_states(2003)
                if s.content == content and s.variant == variant
            )
            packet = build_packet(spec, 1)
            assert packet["version"] == "0.4"
            assert content_policy_rejection(packet) is None


def test_target_constraint_by_conflict() -> None:
    for spec in iter_primary_case_states(2003):
        msg = build_propose(spec, 1)
        if spec.conflicting:
            assert msg["target_constraint"] == "isolation_gate"
        else:
            assert msg["target_constraint"] == "tool_retry_policy"
