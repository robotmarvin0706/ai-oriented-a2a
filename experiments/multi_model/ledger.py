"""One shared CNY 100.00 ledger for the three pinned models of experiment 5.

``docs/PREREG_MULTI_MODEL.md`` §13 freezes a single money cap: "The three models
share one ledger and one CNY 100.00 total cap. There are no per-model caps. ...
All calls of this experiment count toward the cap ... Experiment 4's spend is not
in this ledger." This module implements exactly that ledger.

It duck-types the object ``experiments.llm_host.model.LLMClient`` uses
(``check_before_call``, ``record_attempt``, ``record_call_ok``, ``tokens_total``,
``prompt_tokens``, ``completion_tokens``, ``stopped`` and ``as_dict``), so the
unchanged experiment-4 client can drive it, but it does **not** subclass
``CostLedger``: that class carries experiment 4's CNY prices and its token cap,
which must not leak into experiment 5 (§13: "They are not the CNY 0.80 / 2.00
table frozen for experiment 4.").

Non-normative: this module is not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from experiments.llm_host.model import CALL_TZ, CostCapReached, usage_tokens

from . import config

__all__ = ["LOGGER_NAME", "NullSharedLedger", "SharedLedger", "logger"]

#: Every message of this package goes through this logger; no key or URL in it.
LOGGER_NAME = "experiments.multi_model"

logger = logging.getLogger(LOGGER_NAME)

#: The per-model counters: five integers, then the model's own spend in CNY.
COUNTERS = ("prompt_tokens", "completion_tokens", "http_attempts", "calls_ok", "usage_missing")

STOPPED_COST_CAP = "cost_cap_reached"


def _is_count(value: Any) -> bool:
    """Whether ``value`` is a non-negative integer that a file may restore."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_amount(value: Any) -> bool:
    """Whether ``value`` is a non-negative finite amount that a file may restore."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return value >= 0 and value == value and value != float("inf")


class SharedLedger:
    """Spend and usage of every call of experiment 5, in one CNY 100.00 cap (§13).

    One instance is shared by all three models and by the trial of §15 and the
    main run (§13): when ``path`` already exists it is loaded, so a second
    process continues the same accounting instead of starting from zero.

    Spend is accumulated **per attempt**, because the price of an attempt depends
    on its model and, for ``deepseek-v4.1-flash``, on the call time (§13: the
    published rate that applies at the call time in UTC+8). It is therefore
    stored, not recomputed from token totals.

    ``clock`` returns an aware datetime and defaults to the UTC+8 wall clock. A
    ledger that has stopped is never resumed and its cap is never raised (§13
    items 2 and 4).
    """

    def __init__(
        self,
        path: Optional[Path] = None,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.path: Optional[Path] = Path(path) if path is not None else None
        self.clock: Callable[[], datetime] = (
            clock if clock is not None else (lambda: datetime.now(CALL_TZ))
        )
        self.current_model: Optional[str] = None
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.http_attempts = 0
        self.calls_ok = 0
        self.usage_missing = 0
        #: Unrounded total spend in CNY; ``spend_cny`` is its rounded view.
        self.unrounded_spend = 0.0
        self.warned = False
        self.stopped: Optional[str] = None
        #: ``model_id -> counters`` for every pinned model, zeros initially.
        self.per_model: Dict[str, Dict[str, Any]] = {
            model_id: {name: 0 for name in COUNTERS} | {"spend_cny": 0.0}
            for model_id in config.MODELS
        }
        # The frozen constants of §13 always win over what a file claims.
        self.cap_cny = config.CAP_CNY
        self.fx_cny_per_usd = config.FX_CNY_PER_USD
        self.reserve_tokens = config.RESERVE_TOKENS
        self.warn_share = config.WARN_SHARE
        if self.path is not None and self.path.exists():
            self._load()

    # -- model selection ---------------------------------------------------

    def set_model(self, model_id: str) -> str:
        """Set the model the next attempts are made with; validated (§4.3, §9.3)."""
        self.current_model = config.check_model(model_id)
        return self.current_model

    def _require_model(self) -> str:
        if self.current_model is None:
            raise RuntimeError("no current model: call set_model(model_id) first")
        return self.current_model

    # -- derived values ----------------------------------------------------

    @property
    def tokens_total(self) -> int:
        """Prompt plus completion tokens of every attempt that reported usage."""
        return self.prompt_tokens + self.completion_tokens

    @property
    def spend_cny(self) -> float:
        """Total spend in CNY, rounded to six decimals (§13)."""
        return round(self.unrounded_spend, 6)

    # -- persistence -------------------------------------------------------

    def as_dict(self) -> Dict[str, Any]:
        """The persisted view: totals, per-model figures and the frozen constants."""
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "http_attempts": self.http_attempts,
            "calls_ok": self.calls_ok,
            "usage_missing": self.usage_missing,
            "spend_cny": self.spend_cny,
            "per_model": {
                model_id: dict(entry, spend_cny=round(float(entry["spend_cny"]), 6))
                for model_id, entry in self.per_model.items()
            },
            "warned": self.warned,
            "stopped": self.stopped,
            "cap_cny": self.cap_cny,
            "fx_cny_per_usd": self.fx_cny_per_usd,
            "reserve_tokens": self.reserve_tokens,
            "warn_share": self.warn_share,
            "price_table_usd_per_million": copy.deepcopy(config.PRICE_TABLE_USD_PER_M),
            "price_basis": config.PRICE_BASIS,
            "prereg": config.PREREG_PATH,
        }

    def _load(self) -> None:
        """Restore counts and stored spend; malformed values are ignored (§13)."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for name in COUNTERS:
            value = data.get(name)
            if _is_count(value):
                setattr(self, name, value)
        spend = data.get("spend_cny")
        if _is_amount(spend):
            self.unrounded_spend = float(spend)
        self.warned = bool(data.get("warned"))
        stopped = data.get("stopped")
        self.stopped = stopped if isinstance(stopped, str) else None
        self._load_per_model(data.get("per_model"))

    def _load_per_model(self, stored: Any) -> None:
        if not isinstance(stored, dict):
            return
        for model_id in config.MODELS:
            entry = stored.get(model_id)
            if not isinstance(entry, dict):
                continue
            target = self.per_model[model_id]
            for name in COUNTERS:
                value = entry.get(name)
                if _is_count(value):
                    target[name] = value
            spend = entry.get("spend_cny")
            if _is_amount(spend):
                target["spend_cny"] = float(spend)

    def _persist(self) -> None:
        """Atomic write: ``<name>.tmp`` then ``os.replace`` (§13)."""
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.as_dict(), sort_keys=True) + "\n", encoding="utf-8")
        os.replace(str(tmp), str(self.path))

    # -- the stop rule -----------------------------------------------------

    def check_before_call(self) -> None:
        """Refuse a call that could break the cap; sets ``stopped`` first (§13 item 1).

        Current spend plus the reserve of 1,000 tokens at the current model's
        output price must stay ``<=`` ``CAP_CNY``; equality is allowed. A ledger
        that already stopped raises at once: after a stop no run is resumed and
        no cap is raised (§13 items 2 and 4).
        """
        model_id = self._require_model()
        if self.stopped == STOPPED_COST_CAP:
            raise CostCapReached(
                "the shared ledger already stopped at the cost cap: no run is resumed and "
                "no cap is raised (PREREG_MULTI_MODEL.md section 13)"
            )
        when = self.clock()
        if self.unrounded_spend + config.reserve_cny(model_id, when) > self.cap_cny:
            self.stopped = STOPPED_COST_CAP
            self._persist()
            raise CostCapReached(
                "cost cap reached: spend CNY "
                + format(self.spend_cny, ".6f")
                + " plus the reserve would exceed the CNY "
                + format(self.cap_cny, ".2f")
                + " cap, so no further model call is made "
                "(PREREG_MULTI_MODEL.md section 13)"
            )

    # -- updates -----------------------------------------------------------

    def record_attempt(self, usage: Optional[Dict[str, Any]] = None) -> None:
        """Count one HTTP attempt and, if reported, its usage and spend (§7, §13).

        A failed attempt with provider-reported usage is charged to the shared
        cap only (§7: "Failed HTTP attempts that produce no usable reply are not
        charged to an arm; they count toward the cost cap only"). An attempt
        without usage counts ``usage_missing`` and adds no spend.
        """
        model_id = self._require_model()
        when = self.clock()
        self.http_attempts += 1
        self.per_model[model_id]["http_attempts"] += 1
        tokens = usage_tokens(usage)
        if tokens is None:
            self.usage_missing += 1
            self.per_model[model_id]["usage_missing"] += 1
        else:
            prompt, completion = tokens
            self.prompt_tokens += prompt
            self.completion_tokens += completion
            self.per_model[model_id]["prompt_tokens"] += prompt
            self.per_model[model_id]["completion_tokens"] += completion
            cost = config.spend_cny(model_id, prompt, completion, when)
            self.unrounded_spend += cost
            self.per_model[model_id]["spend_cny"] += cost
        self._warn_once()
        self._persist()

    def record_call_ok(self) -> None:
        """Count one call that returned usable parameters (§13)."""
        model_id = self._require_model()
        self.calls_ok += 1
        self.per_model[model_id]["calls_ok"] += 1
        self._persist()

    def _warn_once(self) -> None:
        """Log one warning when spend first reaches 75% of the cap (§13 item 1)."""
        if self.warned or self.unrounded_spend < self.warn_share * self.cap_cny:
            return
        self.warned = True
        logger.warning(
            "cost warning: spend CNY %s has reached %.0f%% of the CNY %s cap "
            "(PREREG_MULTI_MODEL.md section 13)",
            format(self.spend_cny, ".6f"),
            100.0 * self.warn_share,
            format(self.cap_cny, ".2f"),
        )


class NullSharedLedger(SharedLedger):
    """The ledger of a replay: no file and no cap, but it still counts (§4.4)."""

    def __init__(self, clock: Optional[Callable[[], datetime]] = None) -> None:
        super().__init__(None, clock)

    def check_before_call(self) -> None:  # no cap for a replay
        return None

    def _persist(self) -> None:  # no file for a replay
        return None
