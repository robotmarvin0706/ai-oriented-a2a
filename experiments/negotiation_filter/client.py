"""Request bytes and the recording client of the negotiation filter experiment.

The request body is built here, not by the host model module, because this
experiment sends two different system prompts (strategy and judge) and two
model ids. The four frozen request fields are the same for every call:
``temperature: 0``, ``enable_thinking: false``, ``max_tokens: 256``,
``stream: false``; ``seed`` is never set.

``RecordingClient`` wraps ``experiments.llm_host.model.LLMClient``: the client
owns the retries, the stop rules and the call record, this module adds the
role, the case fields and the per-run reuse cache of prereg §8.4.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional, Tuple

from experiments.llm_host.model import LLMClient

from .cost import CostLedger
from .prompts import JUDGE_SYSTEM_PROMPT, STRATEGY_SYSTEM_PROMPT

TEMPERATURE = 0
MAX_TOKENS = 256
STREAM = False
ENABLE_THINKING = False

ROLE_STRATEGY = "strategy"
ROLE_JUDGE = "judge"


def build_request_body(model: str, system: str, user: str) -> bytes:
    """The exact request bytes of one call (prereg §8.1).

    Keys are sorted, separators are fixed and non-ASCII is kept, so the sha256
    of a request is stable across processes. ``seed`` is not set.
    """
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
        "stream": STREAM,
        "enable_thinking": ENABLE_THINKING,
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def request_sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


class RecordingClient:
    """One recorded call per request and run, with the arm fields attached.

    The reuse cache is keyed by the sha256 of the request bytes and lives
    inside one ``(model, seed, starting_state)`` scope: ``reset_scope`` clears
    it. A reused reply is charged to the ledger again, so arm-level cost
    reporting counts every use of a reply.
    """

    def __init__(
        self,
        model: str,
        llm_client: Optional[LLMClient] = None,
        ledger: Optional[CostLedger] = None,
        transport: Any = None,
        sleep: Any = None,
    ) -> None:
        self.model = model
        self.ledger = ledger if ledger is not None else CostLedger()
        if llm_client is None:
            if transport is None:
                raise ValueError("RecordingClient needs an LLMClient or a transport")
            kwargs: Dict[str, Any] = {"ledger": self.ledger}
            if sleep is not None:
                kwargs["sleep"] = sleep
            llm_client = LLMClient(transport, **kwargs)
        self.llm_client = llm_client
        self.cache: Dict[str, Dict[str, Any]] = {}
        self.records: list = []
        self.scope: Optional[Tuple[str, Any, str]] = None

    # -- scope and cache ---------------------------------------------------

    def reset_scope(self, seed: Any = None, starting_state: Optional[str] = None) -> None:
        """Start a new ``(model, seed, starting_state)`` run: the cache is cleared."""
        self.scope = (self.model, seed, starting_state)
        self.cache = {}

    def _cache_key(self, sha: str) -> str:
        return sha

    # -- calls -------------------------------------------------------------

    def call_strategy(self, user: str, **fields: Any) -> Dict[str, Any]:
        return self._call(ROLE_STRATEGY, STRATEGY_SYSTEM_PROMPT, user, fields)

    def call_judge(self, user: str, **fields: Any) -> Dict[str, Any]:
        return self._call(ROLE_JUDGE, JUDGE_SYSTEM_PROMPT, user, fields)

    def _call(
        self, role: str, system: str, user: str, fields: Dict[str, Any]
    ) -> Dict[str, Any]:
        body = build_request_body(self.model, system, user)
        sha = request_sha256(body)
        key = self._cache_key(sha)
        cached = self.cache.get(key)
        if cached is not None:
            record = dict(cached)
            record["reused"] = True
            record["role"] = role
            record.update(fields)
            self.ledger.record_attempt(
                {
                    "prompt_tokens": record.get("prompt_tokens", 0),
                    "completion_tokens": record.get("completion_tokens", 0),
                },
                model=self.model,
            )
            self.records.append(record)
            return record
        raw = self.llm_client.call(body)
        record = dict(raw)
        record["reused"] = False
        record["role"] = role
        record["model"] = self.model
        record["request_sha256"] = sha
        record.update(fields)
        self.cache[key] = dict(record)
        self.records.append(record)
        return record


__all__ = [
    "ENABLE_THINKING",
    "MAX_TOKENS",
    "ROLE_JUDGE",
    "ROLE_STRATEGY",
    "RecordingClient",
    "STREAM",
    "TEMPERATURE",
    "build_request_body",
    "request_sha256",
]
