"""Cost stop rule: prices required; spend cap not inert."""
from __future__ import annotations

import pytest

from experiments.negotiation_filter.cost import (
    CostCapReached,
    CostLedger,
    PricesNotConfigured,
    configure_published_prices,
)


def test_missing_prices_raise() -> None:
    ledger = CostLedger()
    with pytest.raises(PricesNotConfigured):
        ledger.check_before_call(model="qwen-plus-2025-12-01")


def test_spend_cap_triggers_with_prices() -> None:
    ledger = CostLedger(spend_cap_cny=0.001, token_cap=4_000_000, precheck_tokens=1000)
    ledger.set_prices(
        "qwen-plus-2025-12-01",
        input_cny_per_m=0.8,
        output_cny_per_m=2.0,
        basis="test",
    )
    with pytest.raises(CostCapReached):
        ledger.check_before_call(model="qwen-plus-2025-12-01")
    assert ledger.stopped == "cost_cap_reached"


def test_configure_published_prices_allows_precheck() -> None:
    ledger = CostLedger()
    configure_published_prices(ledger)
    ledger.check_before_call(model="deepseek-v4.1-flash")
