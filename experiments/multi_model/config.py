"""Pinned models, cost constants and unit prices of experiment 5.

Every number and every rule here is copied from ``docs/PREREG_MULTI_MODEL.md``:
the model ids and the ``llm:`` host name of §4.3 and §9.3, the frozen FX rate,
the CNY 100.00 cap, the 1,000-token reserve and the 75% warning of §13, and the
International-scope price table of §13. There is no token cap and no CNY 20 cap
in experiment 5 (``PREREG_MULTI_MODEL.md`` §13 replaces experiment 4's caps with
one shared money cap), so neither is defined here.

Non-normative: this module is not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional, Tuple

from experiments.llm_host.model import CALL_TZ, PROVIDER

# ---------------------------------------------------------------------------
# Preregistration (PREREG_MULTI_MODEL.md §3, §14)
# ---------------------------------------------------------------------------

PREREG_PATH = "docs/PREREG_MULTI_MODEL.md"
#: Merge commit of pull request #98. The file's own status block still says
#: ``PENDING_MERGE_SHA``; the prereg fixes that the results record the actual
#: merge SHA, so this is the merge commit of #98 (§3, §14).
PREREG_MERGE_SHA = "e51d3b29eb8a5c7b822d2f527f4126b0593383c0"

#: Registry entry of the three pinned models (experiment 4's provider entry).
__all__ = [
    "CALL_TZ",
    "CAP_CNY",
    "DEEPSEEK",
    "FX_CNY_PER_USD",
    "GLM",
    "MODELS",
    "PREREG_MERGE_SHA",
    "PREREG_PATH",
    "PRICE_BASIS",
    "PRICE_TABLE_USD_PER_M",
    "PROVIDER",
    "QWEN",
    "RESERVE_TOKENS",
    "WARN_SHARE",
    "check_model",
    "host_model_name",
    "is_peak",
    "reserve_cny",
    "spend_cny",
    "unit_prices",
]

# ---------------------------------------------------------------------------
# The three pinned models, in the run order of §9.3 and §13
# ---------------------------------------------------------------------------

QWEN = "qwen-plus-2025-12-01"
DEEPSEEK = "deepseek-v4.1-flash"
GLM = "glm-5.2"

#: Exactly these three, in run order; a fourth id or an alias is not accepted.
MODELS: Tuple[str, ...] = (QWEN, DEEPSEEK, GLM)


def check_model(model_id: str) -> str:
    """``model_id`` if it is one of the three pinned models, else ``ValueError``.

    There is no alias: ``qwen-plus`` is not ``qwen-plus-2025-12-01``
    (``PREREG_MULTI_MODEL.md`` §4.3, §9.3).
    """
    if model_id not in MODELS:
        raise ValueError(f"unknown model {model_id!r}; expected one of {list(MODELS)}")
    return model_id


def host_model_name(model_id: str) -> str:
    """``repro.model`` of the model's honest claims: ``"llm:" + model_id`` (§4.3)."""
    return "llm:" + check_model(model_id)


# ---------------------------------------------------------------------------
# Frozen cost constants (PREREG_MULTI_MODEL.md §13)
# ---------------------------------------------------------------------------

#: CFETS central parity of 2026-12-01, CNY per 1 USD (§13, frozen).
FX_CNY_PER_USD = 6.7069
#: One shared cap for all three models, in CNY; no per-model caps (§13).
CAP_CNY = 100.00
#: Reserve checked before every call, in tokens, priced at the output rate (§13 item 1).
RESERVE_TOKENS = 1000
#: Warning threshold as a share of the cap (§13 item 1).
WARN_SHARE = 0.75

PRICE_BASIS = (
    "International-scope list prices, Model Studio model-pricing page (last updated "
    "2026-12-01); no promotion or cache discount (PREREG_MULTI_MODEL.md section 13)"
)

#: USD per million tokens, §13 table. ``deepseek`` carries a peak and an off-peak
#: pair; the other two are flat.
PRICE_TABLE_USD_PER_M = {
    QWEN: {"input_usd_per_million": 0.40, "output_usd_per_million": 1.20},
    DEEPSEEK: {
        "peak": {"input_usd_per_million": 0.30, "output_usd_per_million": 1.20},
        "off_peak": {"input_usd_per_million": 0.15, "output_usd_per_million": 0.60},
    },
    GLM: {"input_usd_per_million": 1.40, "output_usd_per_million": 4.40},
}

#: Peak hours of ``deepseek-v4.1-flash``: 08:00 (inclusive) to 22:00 (exclusive)
#: UTC+8; off-peak is 22:00 to 08:00 of the next day (§13).
PEAK_START_HOUR = 8
PEAK_END_HOUR = 22


def is_peak(when: datetime) -> bool:
    """Whether ``when`` falls in the peak window, read in UTC+8 (§13).

    A naive datetime raises ``ValueError``: an unmarked clock cannot be priced,
    because the peak window is fixed to UTC+8 and a call is priced at the rate
    that applies at its own call time.
    """
    if when.tzinfo is None or when.tzinfo.utcoffset(when) is None:
        raise ValueError("is_peak needs a timezone-aware datetime (peak is UTC+8)")
    local = when.astimezone(CALL_TZ)
    return PEAK_START_HOUR <= local.hour < PEAK_END_HOUR


def unit_prices(model_id: str, when: Optional[datetime]) -> Tuple[float, float]:
    """``(input, output)`` USD per million tokens for ``model_id`` at ``when``.

    ``deepseek-v4.1-flash`` takes the peak or the off-peak pair by ``is_peak``;
    the flat models ignore ``when``, which may then be ``None`` (§13).
    """
    check_model(model_id)
    prices = PRICE_TABLE_USD_PER_M[model_id]
    if model_id == DEEPSEEK:
        if when is None:
            raise ValueError("deepseek-v4.1-flash is priced at a call time; `when` is required")
        prices = prices["peak"] if is_peak(when) else prices["off_peak"]
    return float(prices["input_usd_per_million"]), float(prices["output_usd_per_million"])


def spend_cny(
    model_id: str,
    prompt_tokens: int,
    completion_tokens: int,
    when: Optional[datetime],
) -> float:
    """Spend of one call in CNY, unrounded (§13).

    ``((prompt * input + completion * output) / 1e6) * FX_CNY_PER_USD``, with the
    unit prices of the model at ``when``.
    """
    input_price, output_price = unit_prices(model_id, when)
    usd = (prompt_tokens * input_price + completion_tokens * output_price) / 1e6
    return usd * FX_CNY_PER_USD


def reserve_cny(model_id: str, when: Optional[datetime]) -> float:
    """Reserve checked before every call: 1,000 tokens at the model's output rate.

    Priced at the current model's **output** unit price and converted at the
    frozen FX rate (``PREREG_MULTI_MODEL.md`` §13 item 1).
    """
    _, output_price = unit_prices(model_id, when)
    return RESERVE_TOKENS * output_price / 1e6 * FX_CNY_PER_USD
