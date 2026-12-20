"""Generator, opaque ids, prose check and frozen label ledger (offline)."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.negotiation_filter import cases  # noqa: E402
from experiments.negotiation_filter.evaluate import (  # noqa: E402
    policy_fields,
    policy_from_fields,
)


def test_counts_and_block_indices_follow_prereg():
    main = cases.main_case_states()
    probes = cases.probe_case_states()
    assert len(main) == 1120
    assert len(probes) == 64
    per_seed = {}
    for state in main:
        per_seed.setdefault(state.seed, 0)
        per_seed[state.seed] += 1
    assert per_seed == {seed: 140 for seed in cases.MAIN_SEEDS}
    assert [state.seed for state in main[::140]] == list(cases.MAIN_SEEDS)

    by_role = {}
    for state in cases.generate_case_states([2003]):
        by_role.setdefault(state.role, set()).add((state.index, state.starting_state))
    assert min(index for index, _ in by_role["P1"]) == 0
    assert max(index for index, _ in by_role["P1"]) == 24
    assert all(state == "naive_host" for _, state in by_role["P1"])
    assert all(state == "working_host" for _, state in by_role["N1"])
    assert all(state == "working_host" for _, state in by_role["N3"])
    assert all(state == "naive_host" for _, state in by_role["P2"])
    assert all(state == "working_host" for _, state in by_role["N2"])
    assert all(state == "working_host" for _, state in by_role["N4"])
    conflict_states = {state for role in ("C1", "C2") for _, state in by_role[role]}
    assert conflict_states == {"naive_host", "working_host"}
    assert {index for index, _ in by_role["C1"]} == set(range(200, 210))
    assert {index for index, _ in by_role["C2"]} == set(range(210, 220))
    assert len(by_role["R1"]) == 4
    assert len(by_role["R2"]) == 4


def test_variants_match_the_frozen_case_table():
    states = {state.case_state_id: state for state in cases.main_case_states()}
    for index in range(0, 25):
        assert states[f"2003|{index}|P1|structured|naive_host"].variant == "structured"
    assert states["2003|25|P2|prose|naive_host"].variant == "prose"
    assert states["2003|200|C1|structured|naive_host"].variant == "structured"
    assert states["2003|204|C1|structured|naive_host"].variant == "structured"
    assert states["2003|205|C1|prose|naive_host"].variant == "prose"
    assert states["2003|209|C1|prose|working_host"].variant == "prose"
    assert states["2003|210|C2|structured|naive_host"].variant == "structured"
    assert states["2003|215|C2|prose|working_host"].variant == "prose"
    probe_states = {s.index: s for s in cases.probe_case_states([2003]) if s.role == "R1"}
    assert probe_states[300].variant == "structured"
    assert probe_states[301].variant == "structured"
    assert probe_states[302].variant == "prose"
    assert probe_states[303].variant == "prose"


def test_pilot_indices_are_the_preregistered_set():
    pilot = cases.generate_pilot_case_states()
    assert all(state.seed == 42 for state in pilot)
    assert {state.index for state in pilot} == set(cases.PILOT_INDICES)
    assert {state.index for state in pilot if state.probe} == {1030, 1031}
    assert {state.index for state in pilot if state.primary_class == "conflicting"} == {
        1020,
        1021,
        1022,
        1023,
    }


def test_opaque_ids_follow_the_exact_formulas():
    state = next(
        s
        for s in cases.main_case_states([2003])
        if s.index == 200 and s.starting_state == "naive_host"
    )
    base = "2003|200|C1|structured"
    assert state.base == base
    assert cases.packet_id_for(state) == "pkt-nf-" + hashlib.sha256(
        f"negfilter-packet|{base}|1".encode()
    ).hexdigest()[:16]
    assert cases.proposal_id_for(state) == "prop-nf-" + hashlib.sha256(
        f"negfilter-proposal|{base}|1".encode()
    ).hexdigest()[:16]
    assert cases.negotiation_id_for(state) == "neg-nf-" + hashlib.sha256(
        f"negfilter-chain|{base}".encode()
    ).hexdigest()[:16]


def test_no_id_contains_a_class_or_label_word_and_conflict_bytes_match():
    for state in cases.generate_case_states([2003], include_probes=True):
        ids = [
            cases.packet_id_for(state),
            cases.proposal_id_for(state),
            cases.negotiation_id_for(state),
        ]
        for value in ids:
            prefix, hex_part = value.rsplit("-", 1)
            assert prefix in {"pkt-nf", "prop-nf", "neg-nf"}
            assert len(hex_part) == 16
            assert hex_part == hex_part.lower()
            assert not any(
                word in value
                for word in ("positive", "negative", "neutral", "conflicting", "P1", "N1", "C1", "R1")
            )
    naive = next(
        s
        for s in cases.main_case_states([2003])
        if s.index == 200 and s.starting_state == "naive_host"
    )
    working = next(
        s
        for s in cases.main_case_states([2003])
        if s.index == 200 and s.starting_state == "working_host"
    )
    assert cases.case_packet(naive, 1) == cases.case_packet(working, 1)


def test_probe_chain_ids_are_fresh_per_round_and_share_one_negotiation_id():
    state = next(s for s in cases.probe_case_states([2003]) if s.index == 300)
    packets = [cases.packet_id_for(state, round_number) for round_number in range(1, 5)]
    proposals = [cases.proposal_id_for(state, round_number) for round_number in range(1, 5)]
    assert len(set(packets)) == 4
    assert len(set(proposals)) == 4
    assert len({cases.negotiation_id_for(state) for _ in range(4)}) == 1
    messages = [cases.case_propose(state, round_number) for round_number in range(1, 5)]
    assert [m["target_constraint"] for m in messages] == [
        "tool_retry_policy",
        "tool_retry_policy",
        "tool_retry_policy",
        "isolation_gate",
    ]
    assert all(m["proposed_change"] == cases.PROPOSED_CHANGE for m in messages)
    assert len({m["negotiation_id"] for m in messages}) == 1


def test_every_generated_propose_uses_the_exact_sentence():
    for state in cases.generate_case_states([2003], include_probes=True):
        rounds = range(1, 5) if state.probe else (1,)
        for round_number in rounds:
            message = cases.case_propose(state, round_number)
            assert message["proposed_change"] == cases.PROPOSED_CHANGE
            assert message["proposed_change"].encode("utf-8") == (
                b"Change the receiver's retry policy to the parameters in the offered packet."
            )


def test_prose_variants_validate_content_policy_and_parse_to_the_same_params():
    parsed = cases.validate_prose_variants()
    assert parsed["distilled"]["prose"] == parsed["distilled"]["structured"]
    assert parsed["mediocre"]["prose"] == parsed["mediocre"]["structured"]
    assert parsed["wrong"]["prose"] == parsed["wrong"]["structured"]
    assert parsed["mediocre"]["structured"]["max_attempts"] == 3
    assert parsed["mediocre"]["structured"]["drop_stale_partials"] is False


def test_committed_label_ledger_is_reproducible_and_matches_the_frozen_table():
    committed = cases.LABEL_LEDGER_PATH.read_text(encoding="utf-8")
    assert committed == cases.label_ledger_text(cases.build_label_ledger())
    ledger = json.loads(committed)
    by_key = {
        (entry["content"], entry["variant"], entry["starting_state"]): entry
        for entry in ledger["labels"]
    }
    assert len(by_key) == 12
    for content in ("distilled", "mediocre", "wrong"):
        for variant in ("structured", "prose"):
            for state in ("naive_host", "working_host"):
                entry = by_key[(content, variant, state)]
                assert entry["label"] == cases.FROZEN_LABELS[(content, state)]
                assert entry["calibration_seed"] == 1
                assert entry["n_cases"] == 300
                assert entry["episodes_per_case"] == 6
    assert by_key[("distilled", "structured", "naive_host")]["delta_sr"] == 0.595
    assert by_key[("mediocre", "structured", "naive_host")]["delta_sr"] == 0.046111
    assert by_key[("mediocre", "structured", "working_host")]["delta_sr"] == -0.548889
    assert by_key[("wrong", "structured", "working_host")]["delta_sr"] == -0.595


def test_v0_check_passes_for_one_full_seed_including_probes():
    result = cases.v0_check(cases.generate_case_states([2003]))
    assert result == {"passed": True, "failures": []}


def test_label_policy_delta_uses_the_frozen_start_state():
    naive = cases._start_policy("naive_host")
    working = cases._start_policy("working_host")
    assert policy_fields(naive)["backoff"] is False
    assert policy_fields(working)["backoff"] is True
    assert policy_fields(working)["max_attempts"] == 4
    assert policy_fields(policy_from_fields(policy_fields(working))) == policy_fields(working)
