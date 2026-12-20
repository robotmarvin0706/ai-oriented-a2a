"""Per-run call recording, the request-hash cache and per-arm imputed cost.

A run is one ``(model, seed, starting_state)``.  Within it, a strategy or
judge request is keyed by the sha256 of its exact request bytes: the first use
makes the provider call and a later use reuses the recorded reply, charging
the recorded provider usage to that arm again.  Nothing is shared across
runs.  Judge requests are not shared between arms because only N-judge sends
them.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .client import CostLedger, ModelClient, check_model
from .prompts import (
    JUDGE_SYSTEM_PROMPT,
    STRATEGY_SYSTEM_PROMPT,
    parse_judge_reply,
    parse_strategy_reply,
    request_body,
    request_sha256,
)


def _empty_cost() -> Dict[str, Any]:
    return {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "tokens": 0,
        "spend_cny": 0.0,
    }


class RunRecorder:
    """The request-hash cache of one ``(model, seed, starting_state)`` run."""

    def __init__(
        self,
        model_id: str,
        seed: int,
        starting_state: str,
        client: ModelClient,
        ledger: CostLedger,
    ) -> None:
        self.model_id = check_model(model_id)
        self.seed = int(seed)
        self.starting_state = starting_state
        self.client = client
        self.ledger = ledger
        self.cache: Dict[str, Dict[str, Any]] = {}
        self.records: list[Dict[str, Any]] = []
        self.cost_by_arm: Dict[str, Dict[str, Any]] = {}
        self.fresh_calls = 0
        self.reused_calls = 0
        self.context: Dict[str, Any] = {}

    def set_context(self, **context: Any) -> None:
        self.context = dict(context)

    def clear_context(self) -> None:
        self.context = {}

    def _charge(self, arm: str, record: Dict[str, Any]) -> None:
        entry = self.cost_by_arm.setdefault(arm, _empty_cost())
        entry["calls"] += 1
        entry["prompt_tokens"] += int(record.get("prompt_tokens") or 0)
        entry["completion_tokens"] += int(record.get("completion_tokens") or 0)
        entry["tokens"] = entry["prompt_tokens"] + entry["completion_tokens"]
        price = self.ledger.prices[self.model_id]
        raw = (
            entry["prompt_tokens"] * price["input_cny_per_million"] / 1e6
            + entry["completion_tokens"] * price["output_cny_per_million"] / 1e6
        )
        entry["spend_cny"] = round(raw, 6)

    def call(
        self,
        role: str,
        system_prompt: str,
        user_message: str,
        *,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if role not in ("strategy", "judge"):
            raise ValueError(f"unknown model role {role!r}")
        body = request_body(self.model_id, system_prompt, user_message)
        sha = request_sha256(body)
        cached = self.cache.get(sha)
        if cached is None:
            base = self.client.call(body)
            self.cache[sha] = dict(base)
            record = dict(base)
            record["reused"] = False
            self.fresh_calls += 1
        else:
            record = dict(cached)
            record["reused"] = True
            self.reused_calls += 1

        record["role"] = role
        record["model_id"] = self.model_id
        record["seed"] = self.seed
        record["starting_state"] = self.starting_state
        metadata = dict(self.context)
        metadata.update(context or {})
        for key in (
            "arm",
            "case_index",
            "packet_id",
            "proposal_id",
            "negotiation_id",
            "round",
        ):
            if key in metadata:
                record[key] = metadata[key]
        if role == "strategy":
            record["parsed_result"] = (
                parse_strategy_reply(record.get("reply_text", ""))
                if record.get("kind") == "ok"
                else {}
            )
        else:
            record["parsed_result"] = (
                parse_judge_reply(record.get("reply_text", ""))
                if record.get("kind") == "ok"
                else "invalid"
            )
        arm = str(record.get("arm") or "unknown")
        self._charge(arm, record)
        self.records.append(record)
        return record

    def all_costs(self) -> Dict[str, Dict[str, Any]]:
        return {arm: dict(value) for arm, value in self.cost_by_arm.items()}


class RecordedStrategyModel:
    """The host's strategy model backed by a RunRecorder."""

    def __init__(self, recorder: RunRecorder) -> None:
        self.recorder = recorder
        self.name = f"llm:{recorder.model_id}"
        self.calls = 0
        self.last: Optional[Dict[str, Any]] = None

    def derive(self, block: str):
        self.calls += 1
        record = self.recorder.call(
            "strategy", STRATEGY_SYSTEM_PROMPT, block
        )
        self.last = record
        return dict(record.get("parsed_result") or {}), []


__all__ = ["RecordedStrategyModel", "RunRecorder"]
