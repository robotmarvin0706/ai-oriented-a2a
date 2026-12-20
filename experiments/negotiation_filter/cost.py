"""Token and spend ledger for the negotiation-filter experiment (prereg §15.6).

Spend uses the account's published per-token prices that must be recorded on
the ledger before the first call. Silent zero prices are not allowed: without
configured prices, `check_before_call` and `record_attempt` raise
`PricesNotConfigured`.

Published rates that `configure_published_prices` may load (cited, not invented):

- `qwen-plus-2025-12-01`: CNY 0.8 input / 2.0 output per million tokens from
  `experiments/llm_host/model.py` (`PRICE_INPUT_CNY_PER_M` / `PRICE_OUTPUT_CNY_PER_M`).
- `deepseek-v4.1-flash`: peak USD 0.30 / 1.20 per million from
  `experiments/multi_model/config.py` `PRICE_TABLE_USD_PER_M`, converted with
  `FX_CNY_PER_USD = 6.7069` from the same module (conservative peak rate for
  the precheck). The basis string on the ledger names those sources.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

TOKEN_CAP = 4_000_000
SPEND_CAP_CNY = 60.0
WARN_SHARE = 0.75
PRECHECK_TOKENS = 1000

QWEN = "qwen-plus-2025-12-01"
DEEPSEEK = "deepseek-v4.1-flash"

# Cited published CNY rates (see module docstring). Not applied until configure_published_prices.
PUBLISHED_CNY_PER_M: Dict[str, Dict[str, float]] = {
    QWEN: {
        "input_cny_per_m": 0.8,
        "output_cny_per_m": 2.0,
    },
    DEEPSEEK: {
        # 0.30 * 6.7069, 1.20 * 6.7069 (peak USD * FX from multi_model/config.py)
        "input_cny_per_m": 2.01207,
        "output_cny_per_m": 8.04828,
    },
}

PUBLISHED_PRICE_BASIS = (
    "qwen: experiments/llm_host/model.py PRICE_INPUT_CNY_PER_M=0.8 "
    "PRICE_OUTPUT_CNY_PER_M=2.0 (published list, non-thinking); "
    "deepseek: experiments/multi_model/config.py PRICE_TABLE_USD_PER_M peak "
    "0.30/1.20 USD per M * FX_CNY_PER_USD 6.7069 (conservative peak for precheck)"
)


class CostCapReached(Exception):
    """The next call would cross the token or the spend cap."""


class PricesNotConfigured(Exception):
    """Spend cannot be checked or recorded until prices are set for the model."""


def usage_tokens(usage: Optional[Dict[str, Any]]) -> Optional[tuple]:
    """Return (prompt_tokens, completion_tokens) from a provider usage object."""
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    if not isinstance(prompt, int) or not isinstance(completion, int):
        # some providers nest under prompt_tokens etc. as floats
        try:
            prompt = int(prompt)  # type: ignore[arg-type]
            completion = int(completion)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
    if prompt < 0 or completion < 0:
        return None
    return prompt, completion


class CostLedger:
    """Token and spend accounting; prices must be set before any call."""

    def __init__(
        self,
        token_cap: int = TOKEN_CAP,
        spend_cap_cny: float = SPEND_CAP_CNY,
        warn_share: float = WARN_SHARE,
        precheck_tokens: int = PRECHECK_TOKENS,
    ) -> None:
        self.token_cap = token_cap
        self.spend_cap_cny = spend_cap_cny
        self.warn_share = warn_share
        self.precheck_tokens = precheck_tokens
        self.prices: Dict[str, Dict[str, Any]] = {}
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.http_attempts = 0
        self.calls_ok = 0
        self.usage_missing = 0
        self.warned = False
        self.stopped: Optional[str] = None
        self.spend_cny = 0.0

    @property
    def tokens_total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def token_share(self) -> float:
        return self.tokens_total / self.token_cap if self.token_cap else 0.0

    @property
    def spend_share(self) -> float:
        return self.spend_cny / self.spend_cap_cny if self.spend_cap_cny else 0.0

    def set_prices(
        self,
        model: str,
        input_cny_per_m: float,
        output_cny_per_m: float,
        basis: str = "",
    ) -> None:
        if float(input_cny_per_m) < 0 or float(output_cny_per_m) < 0:
            raise ValueError("prices must be non-negative")
        if float(input_cny_per_m) == 0.0 and float(output_cny_per_m) == 0.0:
            raise ValueError("refusing inert zero prices; supply published rates")
        self.prices[str(model)] = {
            "input_cny_per_m": float(input_cny_per_m),
            "output_cny_per_m": float(output_cny_per_m),
            "basis": str(basis),
        }

    def require_prices(self, model: str) -> Dict[str, Any]:
        price = self.prices.get(str(model))
        if not price:
            raise PricesNotConfigured(
                "no prices recorded for model "
                + repr(model)
                + "; call set_prices or configure_published_prices before the first call"
            )
        return price

    def estimate_spend(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        price = self.require_prices(model)
        return (
            prompt_tokens * float(price["input_cny_per_m"]) / 1e6
            + completion_tokens * float(price["output_cny_per_m"]) / 1e6
        )

    def reserve_spend(self, model: str) -> float:
        """Cost of the 1,000-token reserve, priced at the output rate (llm_host pattern)."""
        price = self.require_prices(model)
        return self.precheck_tokens * float(price["output_cny_per_m"]) / 1e6

    def check_before_call(self, model: str = "") -> None:
        if not model:
            raise PricesNotConfigured("check_before_call needs the pinned model id")
        self.require_prices(model)
        over_tokens = self.tokens_total + self.precheck_tokens > self.token_cap
        over_spend = self.spend_cny + self.reserve_spend(model) > self.spend_cap_cny
        if over_tokens or over_spend:
            self.stopped = "cost_cap_reached"
            raise CostCapReached(
                "cost cap reached: no further model call is made and the run stops"
            )

    def record_attempt(self, usage: Optional[Dict[str, Any]] = None, model: str = "") -> None:
        if not model:
            raise PricesNotConfigured("record_attempt needs the pinned model id")
        self.require_prices(model)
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
            "prices": {key: dict(value) for key, value in self.prices.items()},
        }

    def save(self, path: Any) -> None:
        """Write the ledger JSON to `path` (outside the committed tree)."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.as_dict(), sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )

    @classmethod
    def load(cls, path: Any) -> "CostLedger":
        """Reload counters, prices and stop flags from a ledger file.

        Caps come from the constructor defaults unless the file stores them.
        """
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        ledger = cls(
            token_cap=int(data.get("token_cap", TOKEN_CAP)),
            spend_cap_cny=float(data.get("spend_cap_cny", SPEND_CAP_CNY)),
            warn_share=float(data.get("warn_share", WARN_SHARE)),
            precheck_tokens=int(data.get("precheck_tokens", PRECHECK_TOKENS)),
        )
        for name in (
            "prompt_tokens",
            "completion_tokens",
            "http_attempts",
            "calls_ok",
            "usage_missing",
        ):
            value = data.get(name)
            if isinstance(value, int) and value >= 0:
                setattr(ledger, name, value)
        ledger.spend_cny = float(data.get("spend_cny") or 0.0)
        ledger.warned = bool(data.get("warned"))
        stopped = data.get("stopped")
        ledger.stopped = str(stopped) if isinstance(stopped, str) else None
        prices = data.get("prices") or {}
        if isinstance(prices, dict):
            for model, rate in prices.items():
                if isinstance(rate, dict):
                    ledger.set_prices(
                        str(model),
                        float(rate["input_cny_per_m"]),
                        float(rate["output_cny_per_m"]),
                        basis=str(rate.get("basis") or "reloaded"),
                    )
        return ledger


def save_ledger(ledger: CostLedger, path: Any) -> None:
    """Module-level alias of ``CostLedger.save``."""
    ledger.save(path)


def load_ledger(path: Any) -> CostLedger:
    """Module-level alias of ``CostLedger.load``."""
    return CostLedger.load(path)


def load_or_create_ledger(path: Any = None) -> CostLedger:
    """Load `path` if it exists; otherwise a fresh ledger with published prices."""
    if path is None:
        return configure_published_prices(CostLedger())
    target = Path(path)
    if target.exists():
        return CostLedger.load(target)
    return configure_published_prices(CostLedger())


def configure_published_prices(ledger: CostLedger) -> CostLedger:
    """Load cited published CNY rates onto `ledger` (see module docstring)."""
    for model, rates in PUBLISHED_CNY_PER_M.items():
        ledger.set_prices(
            model,
            input_cny_per_m=float(rates["input_cny_per_m"]),
            output_cny_per_m=float(rates["output_cny_per_m"]),
            basis=PUBLISHED_PRICE_BASIS,
        )
    return ledger


__all__ = [
    "CostCapReached",
    "CostLedger",
    "DEEPSEEK",
    "PRECHECK_TOKENS",
    "PUBLISHED_CNY_PER_M",
    "PUBLISHED_PRICE_BASIS",
    "PricesNotConfigured",
    "QWEN",
    "SPEND_CAP_CNY",
    "TOKEN_CAP",
    "WARN_SHARE",
    "configure_published_prices",
    "load_ledger",
    "load_or_create_ledger",
    "save_ledger",
    "usage_tokens",
]
