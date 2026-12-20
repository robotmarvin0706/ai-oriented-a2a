"""Offline fakes for the negotiation-filter tests: no network, no API key.

The strategy answer is the rule parser's own parameter object, mapped to the
four keys of the frozen strategy prompt.  The judge answer is a selected
decision.  Every fake records the exact request bodies it received.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a.recovery import parse_recovery_params  # noqa: E402
from experiments.negotiation_filter import client as client_module  # noqa: E402
from experiments.negotiation_filter import prompts  # noqa: E402
from experiments.negotiation_filter.client import (  # noqa: E402
    CostLedger,
    ModelClient,
    TransportReply,
)
from experiments.negotiation_filter.recording import RunRecorder  # noqa: E402
from experiments.timeout_recovery.host import unwrap_block  # noqa: E402

LLM_KEYS = ("backoff", "base_backoff_ms", "max_attempts", "drop_stale_partials")


def prices() -> Dict[str, Dict[str, float]]:
    return {
        model: {"input_cny_per_million": 1.0, "output_cny_per_million": 1.0}
        for model in client_module.MODELS
    }


def payload_of(body: bytes) -> Dict[str, Any]:
    return json.loads(body.decode("utf-8"))


def request_role(payload: Dict[str, Any]) -> str:
    return "judge" if payload["messages"][0]["content"] == prompts.JUDGE_SYSTEM_PROMPT else "strategy"


def strategy_params_of(body: bytes) -> Dict[str, Any]:
    payload = payload_of(body)
    block = payload["messages"][1]["content"]
    packet = unwrap_block(block)
    params, _ = parse_recovery_params(packet.get("content"))
    return params


def reply_text_for_params(params: Dict[str, Any]) -> str:
    return json.dumps({key: params[key] for key in LLM_KEYS if key in params})


def ok_reply(
    model_id: str,
    text: str,
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    *,
    finish_reason: str = "stop",
    usage: Optional[Dict[str, int]] = None,
) -> TransportReply:
    return TransportReply(
        status=200,
        payload={
            "model": model_id,
            "choices": [
                {"message": {"content": text}, "finish_reason": finish_reason}
            ],
            "usage": usage
            if usage is not None
            else {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        },
        error_text="",
    )


class FakeTransport:
    """Answers strategy calls from the packet and judge calls with ``decision``."""

    def __init__(
        self,
        decision: Any = "accept",
        *,
        strategy_text: Optional[Callable[[bytes], str]] = None,
        prompt_tokens: int = 10,
        completion_tokens: int = 5,
        model_override: Optional[str] = None,
    ) -> None:
        self.decision = decision
        self.strategy_text = strategy_text
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.model_override = model_override
        self.bodies: List[bytes] = []

    def _judge_text(self) -> str:
        value = self.decision
        if isinstance(value, list):
            value = value.pop(0)
        if callable(value):
            value = value()
        if isinstance(value, str) and value in prompts.JUDGE_DECISIONS:
            return json.dumps({"decision": value})
        if isinstance(value, str):
            return value
        return json.dumps({"decision": value})

    def answer_body(self, body: bytes) -> TransportReply:
        payload = payload_of(body)
        model = self.model_override or payload["model"]
        if request_role(payload) == "judge":
            text = self._judge_text()
        else:
            if self.strategy_text is not None:
                text = self.strategy_text(body)
            else:
                text = reply_text_for_params(strategy_params_of(body))
        return ok_reply(
            model,
            text,
            self.prompt_tokens,
            self.completion_tokens,
        )

    def __call__(self, body: bytes) -> TransportReply:
        self.bodies.append(body)
        return self.answer_body(body)


class SequenceTransport:
    """Return the next reply or raise the next exception from a fixed list."""

    def __init__(self, steps: Iterable[Any]) -> None:
        self.steps = list(steps)
        self.bodies: List[bytes] = []

    def __call__(self, body: bytes) -> TransportReply:
        self.bodies.append(body)
        if not self.steps:
            raise AssertionError("SequenceTransport is empty")
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def http_error_reply(status: int, error_text: str = "") -> TransportReply:
    return TransportReply(status=status, payload=None, error_text=error_text)


def make_ledger(
    *,
    token_cap: int = client_module.TOKEN_CAP,
    spend_cap_cny: float = client_module.SPEND_CAP_CNY,
    reserve_tokens: int = client_module.RESERVE_TOKENS,
    warn_share: float = client_module.WARN_SHARE,
    path: Optional[Path] = None,
) -> CostLedger:
    return CostLedger(
        prices(),
        token_cap=token_cap,
        spend_cap_cny=spend_cap_cny,
        reserve_tokens=reserve_tokens,
        warn_share=warn_share,
        path=path,
    )


def make_recorder(
    transport: Optional[FakeTransport] = None,
    *,
    model_id: str = client_module.MODELS[0],
    seed: int = 2003,
    starting_state: str = "naive_host",
    ledger: Optional[CostLedger] = None,
    sleep: Optional[Callable[[float], None]] = None,
) -> RunRecorder:
    transport = transport or FakeTransport()
    ledger = ledger or make_ledger()
    client = ModelClient(model_id, transport, ledger, sleep=sleep or (lambda _s: None))
    return RunRecorder(model_id, seed, starting_state, client, ledger)
