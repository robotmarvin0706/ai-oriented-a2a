"""Cost stop rule: token and spend caps stop before the call."""
from __future__ import annotations

import pytest

from experiments.negotiation_filter.cost import CostCapReached, CostLedger


def test_token_cap_stops_before_call() -> None:
    ledger = CostLedger(token_cap=1500, spend_cap_cny=60.0, precheck_tokens=1000)
    ledger.record_attempt({"prompt_tokens": 600, "completion_tokens": 0}, model="m")
    with pytest.raises(CostCapReached):
        ledger.check_before_call(model="m")
    assert ledger.stopped == "cost_cap_reached"


def test_spend_cap_stops_before_call() -> None:
    prices = {"m": {"input_cny_per_m": 1000.0, "output_cny_per_m": 1000.0}}
    ledger = CostLedger(
        token_cap=4_000_000,
        spend_cap_cny=1.0,
        precheck_tokens=1000,
        prices=prices,
    )
    # One attempt that spends almost the whole cap
    ledger.record_attempt({"prompt_tokens": 900_000, "completion_tokens": 0}, model="m")
    with pytest.raises(CostCapReached):
        ledger.check_before_call(model="m")
    assert ledger.stopped == "cost_cap_reached"
