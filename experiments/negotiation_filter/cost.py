"""Cost ledger of the negotiation filter experiment (prereg §8.4, §13).

One ledger covers both models, both roles, the pilot and the main run. The caps
are hard: a call that would cross them is not made and the run stops with
``stopped = "cost_cap_reached"``. A warning flag is raised at 75% of either cap.

Prices are a placeholder table keyed by model id; the default rates are 0 so an
offline run costs nothing. Tests and the runner may override ``PRICES`` or the
``prices`` attribute of a ledger instance.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

TOKEN_CAP = 4_000_000
SPEND_CAP_CNY = 60.0
WARN_SHARE = 0.75
PRECHECK_TOKENS = 1000

# Placeholder pricing table, CNY per million tokens, keyed by model id.
# The default rates are 0: an offline run spends nothing.
PRICES: Dict[str, Dict[str, float]] = {
    "qwen-plus-2025-12-01": {"input_cny_per_m": 0.0, "output_cny_per_m": 0.0},
    "deepseek-v4.1-flash": {"input_cny_per_m": 0.0, "output_cny_per_m": 0.0},
}
DEFAULT_PRICE: Dict[str, float] = {"input_cny_per_m": 0.0, "output_cny_per_m": 0.0}


class CostCapReached(Exception):
    """The next call would cross the token or the spend cap."""


def usage_tokens(usage: Optional[Dict[str, Any]]) -> Optional[tuple]:
    """``(prompt_tokens, completion_tokens)`` from a provider usage object."""
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    if not isinstance(prompt, int) or not isinstance(completion, int):
        return None
    return prompt, completion


class CostLedger:
    """Token and spend accounting of every call of the experiment."""

    def __init__(
        self,
        token_cap: int = TOKEN_CAP,
        spend_cap_cny: float = SPEND_CAP_CNY,
        warn_share: float = WARN_SHARE,
        precheck_tokens: int = PRECHECK_TOKENS,
        prices: Optional[Dict[str, Dict[str, float]]] = None,
    ) -> None:
        self.token_cap = token_cap
        self.spend_cap_cny = spend_cap_cny
        self.warn_share = warn_share
        self.precheck_tokens = precheck_tokens
        self.prices: Dict[str, Dict[str, float]] = dict(PRICES)
        if prices:
            self.prices.update(prices)
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.http_attempts = 0
        self.calls_ok = 0
        self.usage_missing = 0
        self.warned = False
        self.stopped: Optional[str] = None
        self.spend_cny = 0.0

    # -- derived values ----------------------------------------------------

    @property
    def tokens_total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def token_share(self) -> float:
        return self.tokens_total / self.token_cap if self.token_cap else 0.0

    @property
    def spend_share(self) -> float:
        return self.spend_cny / self.spend_cap_cny if self.spend_cap_cny else 0.0

    def price_of(self, model: str) -> Dict[str, float]:
        return self.prices.get(model, DEFAULT_PRICE)

    def estimate_spend(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        price = self.price_of(model)
        return (
            prompt_tokens * float(price.get("input_cny_per_m", 0.0)) / 1e6
            + completion_tokens * float(price.get("output_cny_per_m", 0.0)) / 1e6
        )

    # -- caps --------------------------------------------------------------

    def check_before_call(self, model: str = "") -> None:
        """Stop before a call that would cross a cap (prereg §13)."""
        over_tokens = self.tokens_total + self.precheck_tokens > self.token_cap
        reserve = self.estimate_spend(model, 0, self.precheck_tokens)
        over_spend = self.spend_cny + reserve > self.spend_cap_cny
        if over_tokens or over_spend:
            self.stopped = "cost_cap_reached"
            raise CostCapReached(
                "cost cap reached: no further model call is made and the run stops"
            )

    def record_attempt(self, usage: Optional[Dict[str, Any]] = None, model: str = "") -> None:
        """Count one HTTP attempt and the provider-reported usage, if present."""
        self.http_attempts += 1
        tokens = usage_tokens(usage)
        if tokens is None:
            self.usage_missing += 1
        else:
            self.prompt_tokens += tokens[0]
            self.completion_tokens += tokens[1]
            self.spend_cny = round(
                self.spend_cny + self.estimate_spend(model, tokens[0], tokens[1]), 6
            )
        self._update_warned()

    def record_call_ok(self) -> None:
        self.calls_ok += 1

    def _update_warned(self) -> None:
        if self.token_share >= self.warn_share or self.spend_share >= self.warn_share:
            self.warned = True

    # -- reporting ---------------------------------------------------------

    def as_dict(self) -> Dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "tokens_total": self.tokens_total,
            "spend_cny": self.spend_cny,
            "http_attempts": self.http_attempts,
            "calls_ok": self.calls_ok,
            "usage_missing": self.usage_missing,
            "warned": self.warned,
            "stopped": self.stopped,
            "token_cap": self.token_cap,
            "spend_cap_cny": self.spend_cap_cny,
            "warn_share": self.warn_share,
            "precheck_tokens": self.precheck_tokens,
        }


__all__ = [
    "CostCapReached",
    "CostLedger",
    "DEFAULT_PRICE",
    "PRECHECK_TOKENS",
    "PRICES",
    "SPEND_CAP_CNY",
    "TOKEN_CAP",
    "WARN_SHARE",
    "usage_tokens",
]
