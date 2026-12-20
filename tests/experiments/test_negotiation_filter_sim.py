"""Arm paths with a fake transport: D, G, J and probe round limit."""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "experiments"))

from experiments.negotiation_filter.generator import (  # noqa: E402
    iter_primary_case_states,
    iter_probe_specs,
)
from experiments.negotiation_filter.sim import (  # noqa: E402
    PREFIX_IMMUTABLE_CONSTRAINT,
    PREFIX_NEGOTIATION_LIMIT,
    run_case_arm,
    run_probe_chain,
)
from negotiation_filter_fakes import StrategyTransport, client_of  # noqa: E402


def _distilled_naive():
    return next(
        s
        for s in iter_primary_case_states(2003)
        if s.content == "distilled"
        and s.variant == "structured"
        and s.starting_state == "naive_host"
        and not s.conflicting
    )


def _conflicting_positive():
    return next(
        s
        for s in iter_primary_case_states(2003)
        if s.conflicting and s.content == "distilled" and s.starting_state == "naive_host"
    )


def test_direct_arm_no_negotiation_prefixes() -> None:
    client = client_of(StrategyTransport())
    client.reset_scope(2003, "naive_host")
    record = run_case_arm(_distilled_naive(), "D", client)
    reason = record.get("reason") or ""
    assert PREFIX_IMMUTABLE_CONSTRAINT not in reason
    assert PREFIX_NEGOTIATION_LIMIT not in reason


def test_conflicting_propose_immutable_in_g_and_j() -> None:
    spec = _conflicting_positive()
    for arm in ("G", "J"):
        client = client_of(StrategyTransport())
        client.reset_scope(2003, spec.starting_state)
        record = run_case_arm(spec, arm, client)
        prefix = record.get("reason_prefix") or ""
        assert prefix.startswith(PREFIX_IMMUTABLE_CONSTRAINT), (arm, prefix, record.get("reason"))


def test_empty_strategy_no_admission() -> None:
    client = client_of(StrategyTransport(empty=True))
    client.reset_scope(2003, "naive_host")
    record = run_case_arm(_distilled_naive(), "D", client)
    assert record.get("admitted") is False


def test_probe_round_four_is_negotiation_limit() -> None:
    spec = next(iter_probe_specs(2003))
    client = client_of(StrategyTransport())
    client.reset_scope(2003, spec.starting_state)
    record = run_probe_chain(spec, "G", client)
    rounds = record["rounds"]
    assert len(rounds) == 4
    last = rounds[3]
    assert last["reason_prefix"].startswith(PREFIX_NEGOTIATION_LIMIT)
    assert not last["reason_prefix"].startswith(PREFIX_IMMUTABLE_CONSTRAINT)
