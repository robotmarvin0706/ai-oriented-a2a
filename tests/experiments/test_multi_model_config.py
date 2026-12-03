"""Tests for the pinned models, the cost constants and the price table of experiment 5.

Checks the parts of ``docs/PREREG_MULTI_MODEL.md`` §4.3 (three pinned model ids
and the ``llm:`` host name), §9.3 (run order) and §13 (frozen FX rate, one CNY
100.00 cap, reserve, peak window, unit prices and planning arithmetic) that can
be verified without any model call. Offline and fast: no network, no API key.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.multi_model import config  # noqa: E402

UTC8 = timezone(timedelta(hours=8))

#: §13 planning table: tokens per model, and the deepseek rate used for planning.
PLAN_PROMPT_TOKENS = 555_147
PLAN_COMPLETION_TOKENS = 54_193


def _at(hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 12, 15, hour, minute, second, tzinfo=UTC8)


# ---------------------------------------------------------------------------
# §4.3, §9.3: the three pinned models
# ---------------------------------------------------------------------------


def test_models_are_exactly_the_three_pinned_ids_in_run_order():
    assert config.QWEN == "qwen-plus-2025-12-01"
    assert config.DEEPSEEK == "deepseek-v4.1-flash"
    assert config.GLM == "glm-5.2"
    assert config.MODELS == (config.QWEN, config.DEEPSEEK, config.GLM)
    assert len(config.MODELS) == 3


def test_host_model_name_prefixes_llm_and_validates():
    for model_id in config.MODELS:
        assert config.check_model(model_id) == model_id
        assert config.host_model_name(model_id) == "llm:" + model_id
    assert config.host_model_name(config.GLM) == "llm:glm-5.2"


@pytest.mark.parametrize("bad", ["qwen-plus", "qwen-plus-latest", "glm-5", "", "GLM-5.2"])
def test_unknown_id_and_alias_raise(bad):
    with pytest.raises(ValueError):
        config.check_model(bad)
    with pytest.raises(ValueError):
        config.host_model_name(bad)


def test_provider_is_the_experiment_4_registry_entry():
    from experiments.llm_host.model import PROVIDER

    assert config.PROVIDER == PROVIDER


# ---------------------------------------------------------------------------
# §13: frozen constants, and the caps experiment 5 does not have
# ---------------------------------------------------------------------------


def test_frozen_cost_constants():
    assert config.FX_CNY_PER_USD == 6.7069
    assert config.CAP_CNY == 100.0
    assert config.RESERVE_TOKENS == 1000
    assert config.WARN_SHARE == 0.75


def test_no_token_cap_and_no_per_model_money_cap():
    """Experiment 5 has one shared money cap and no token cap (§13)."""
    assert not hasattr(config, "TOKEN_CAP")
    assert not hasattr(config, "SPEND_CAP_CNY")


def test_prereg_location_and_merge_sha():
    assert config.PREREG_PATH == "docs/PREREG_MULTI_MODEL.md"
    assert config.PREREG_MERGE_SHA == "e51d3b29eb8a5c7b822d2f527f4126b0593383c0"
    assert len(config.PREREG_MERGE_SHA) == 40
    assert (REPO / config.PREREG_PATH).is_file()


# ---------------------------------------------------------------------------
# §13: peak window, in UTC+8
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "when,expected",
    [
        (_at(7, 59, 59), False),
        (_at(8, 0, 0), True),
        (_at(21, 59, 59), True),
        (_at(22, 0, 0), False),
    ],
)
def test_is_peak_boundaries_in_utc8(when, expected):
    assert config.is_peak(when) is expected


def test_is_peak_reads_the_instant_in_utc8():
    assert config.is_peak(datetime(2026, 12, 15, 1, 0, tzinfo=timezone.utc)) is True
    assert config.is_peak(datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc)) is False


def test_is_peak_rejects_a_naive_datetime():
    with pytest.raises(ValueError):
        config.is_peak(datetime(2026, 12, 15, 9, 0))


def test_call_tz_is_the_experiment_4_timezone():
    from experiments.llm_host.model import CALL_TZ

    assert config.CALL_TZ is CALL_TZ


# ---------------------------------------------------------------------------
# §13: unit prices and spend
# ---------------------------------------------------------------------------


def test_unit_prices_of_the_frozen_table():
    assert config.unit_prices(config.QWEN, None) == (0.40, 1.20)
    assert config.unit_prices(config.GLM, None) == (1.40, 4.40)
    assert config.unit_prices(config.DEEPSEEK, _at(9)) == (0.30, 1.20)
    assert config.unit_prices(config.DEEPSEEK, _at(23)) == (0.15, 0.60)


def test_deepseek_needs_a_call_time_but_the_flat_models_do_not():
    with pytest.raises(ValueError):
        config.unit_prices(config.DEEPSEEK, None)


def test_spend_cny_arithmetic_for_qwen():
    spend = config.spend_cny(config.QWEN, 1_000_000, 1_000_000, None)
    assert spend == pytest.approx(1.6 * 6.7069)


def test_deepseek_off_peak_is_exactly_half_the_peak_spend():
    peak = config.spend_cny(config.DEEPSEEK, PLAN_PROMPT_TOKENS, PLAN_COMPLETION_TOKENS, _at(9))
    off_peak = config.spend_cny(
        config.DEEPSEEK, PLAN_PROMPT_TOKENS, PLAN_COMPLETION_TOKENS, _at(23)
    )
    assert peak == pytest.approx(2 * off_peak)


def test_planning_table_reproduces_section_13():
    """§13 planning table: 1.93, 1.55 and 6.81 CNY, 10.29 CNY for the three."""
    spends = [
        config.spend_cny(m, PLAN_PROMPT_TOKENS, PLAN_COMPLETION_TOKENS, _at(9))
        for m in config.MODELS
    ]
    assert [round(s, 2) for s in spends] == [1.93, 1.55, 6.81]
    assert round(sum(spends), 2) == 10.29


def test_reserve_cny_is_priced_at_the_output_rate():
    assert config.reserve_cny(config.GLM, None) == pytest.approx(1000 * 4.40 / 1e6 * 6.7069)
    assert config.reserve_cny(config.DEEPSEEK, _at(9)) == pytest.approx(
        1000 * 1.20 / 1e6 * 6.7069
    )
    assert config.reserve_cny(config.DEEPSEEK, _at(23)) == pytest.approx(
        1000 * 0.60 / 1e6 * 6.7069
    )
