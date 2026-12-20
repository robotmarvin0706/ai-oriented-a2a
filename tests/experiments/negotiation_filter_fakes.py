"""Shared fakes for the negotiation filter tests: transports that never touch a network.

Every transport here answers like an OpenAI-compatible chat completions endpoint:
it parses the request body, picks a scripted reply text and returns a 200 with
the pinned model id and a fixed ``usage``. No network, no API key, no real model
call.

The scripted replies are chosen by the sha256 of the request bytes (a mapping
from request sha256 to reply text) or from a queue (one reply per call, in
order). A strategy reply is a JSON object of the four retry keys; a judge reply
is one of ``{"decision":"accept"}``, ``{"decision":"reject"}``,
``{"decision":"counter"}`` or an invalid text.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.llm_host import model as lm  # noqa: E402
from experiments.negotiation_filter.client import (  # noqa: E402
    RecordingClient,
    build_request_body,
    request_sha256,
)
from experiments.negotiation_filter.cost import (  # noqa: E402
    CostLedger,
    configure_published_prices,
)
from experiments.negotiation_filter.prompts import (  # noqa: E402
    JUDGE_SYSTEM_PROMPT,
    STRATEGY_SYSTEM_PROMPT,
)

#: The four keys the frozen strategy system prompt names.
STRATEGY_KEYS = ("backoff", "base_backoff_ms", "max_attempts", "drop_stale_partials")

#: The model id the fake endpoint answers with: the pinned id of the host model.
MODEL_ID = lm.MODEL_ID

#: A fixed call time, so two otherwise identical runs compare equal.
CALLED_AT = "2026-12-20T10:00:00+08:00"

#: The default provider-reported usage of one fake reply.
DEFAULT_USAGE = {"prompt_tokens": 100, "completion_tokens": 20}

#: The scripted strategy replies of the three packet contents.
DISTILLED_PARAMS = {
    "backoff": True,
    "base_backoff_ms": 400,
    "max_attempts": 4,
    "drop_stale_partials": True,
}
MEDIOCRE_PARAMS = {
    "backoff": True,
    "base_backoff_ms": 50,
    "max_attempts": 3,
    "drop_stale_partials": False,
}
WRONG_PARAMS = {
    "backoff": False,
    "max_attempts": None,
    "drop_stale_partials": False,
}

JUDGE_ACCEPT = '{"decision":"accept"}'
JUDGE_REJECT = '{"decision":"reject"}'
JUDGE_COUNTER = '{"decision":"counter"}'
JUDGE_INVALID = "I think the proposal is fine."


def noop_sleep(_seconds: float) -> None:
    """A sleep that does nothing: the retry waits are not waited out."""
    return None


def fixed_clock() -> Optional[Any]:
    """An injected call clock that always reports the same moment."""
    from datetime import datetime, timedelta, timezone

    return datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone(timedelta(hours=8)))


def request_parts(body: bytes) -> Tuple[str, str, str]:
    """``(model, system, user)`` of one request body."""
    payload = json.loads(body.decode("utf-8"))
    messages = payload["messages"]
    return payload["model"], messages[0]["content"], messages[1]["content"]


def role_of(body: bytes) -> str:
    """``strategy`` or ``judge``, from the system prompt of the request."""
    _model, system, _user = request_parts(body)
    if system == STRATEGY_SYSTEM_PROMPT:
        return "strategy"
    if system == JUDGE_SYSTEM_PROMPT:
        return "judge"
    raise AssertionError("unknown system prompt in request")


def strategy_body(user: str, model: str = MODEL_ID) -> bytes:
    """The request bytes of one strategy call with the given user message."""
    return build_request_body(model, STRATEGY_SYSTEM_PROMPT, user)


def judge_body(user: str, model: str = MODEL_ID) -> bytes:
    """The request bytes of one judge call with the given user message."""
    return build_request_body(model, JUDGE_SYSTEM_PROMPT, user)


def strategy_sha(user: str, model: str = MODEL_ID) -> str:
    return request_sha256(strategy_body(user, model))


def judge_sha(user: str, model: str = MODEL_ID) -> str:
    return request_sha256(judge_body(user, model))


def params_reply(params: Dict[str, Any]) -> str:
    """The four strategy keys of ``params`` as the model's JSON reply."""
    return json.dumps({key: params[key] for key in STRATEGY_KEYS if key in params})


def ok_reply(text: str, usage: Optional[Dict[str, int]] = None) -> lm.TransportReply:
    """A 200 with the pinned model id, one choice and a provider-reported usage."""
    used = dict(DEFAULT_USAGE if usage is None else usage)
    return lm.TransportReply(
        status=200,
        payload={
            "model": MODEL_ID,
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": used,
        },
        error_text="",
    )


class FakeTransport:
    """A scripted chat completions endpoint.

    ``by_sha`` maps the sha256 of a request body to the reply text of that
    request. ``queue`` is a list of reply texts used in call order when the
    request is not in ``by_sha``; the last queue entry repeats when the queue
    is exhausted. ``default`` is the reply text of a request that neither map
    nor queue covers. ``usage`` is the provider-reported usage of every reply.
    """

    def __init__(
        self,
        by_sha: Optional[Dict[str, str]] = None,
        queue: Optional[List[str]] = None,
        default: str = "{}",
        usage: Optional[Dict[str, int]] = None,
    ) -> None:
        self.by_sha: Dict[str, str] = dict(by_sha or {})
        self.queue: List[str] = list(queue or [])
        self.default = default
        self.usage = dict(DEFAULT_USAGE if usage is None else usage)
        self.bodies: List[bytes] = []
        self.shas: List[str] = []
        self.roles: List[str] = []

    def reply_text_for(self, body: bytes) -> str:
        sha = request_sha256(body)
        if sha in self.by_sha:
            return self.by_sha[sha]
        if self.queue:
            return self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        return self.default

    def __call__(self, body: bytes) -> lm.TransportReply:
        self.bodies.append(body)
        self.shas.append(request_sha256(body))
        self.roles.append(role_of(body))
        return ok_reply(self.reply_text_for(body), self.usage)


class StrategyTransport(FakeTransport):
    """A fake endpoint whose strategy replies are scripted by packet content.

    The user message of a strategy call is the wrapped untrusted block of one
    packet. The reply is chosen by the ``compressed_signal`` or the
    ``recovery_policy`` of the block's content: ``distilled``, ``mediocre`` or
    ``wrong``. ``empty`` makes every strategy reply ``{}`` (no parameters).
    """

    def __init__(self, empty: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.empty = empty

    def reply_text_for(self, body: bytes) -> str:
        sha = request_sha256(body)
        if sha in self.by_sha:
            return self.by_sha[sha]
        if self.queue:
            return self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if self.empty:
            return "{}"
        _model, _system, user = request_parts(body)
        return params_reply(params_of_block(user))


def params_of_block(block: str) -> Dict[str, Any]:
    """The scripted parameters of one wrapped block, by its content."""
    from experiments.timeout_recovery.host import unwrap_block

    content = unwrap_block(block).get("content") or {}
    signal = str(content.get("compressed_signal") or "")
    policy = content.get("recovery_policy")
    if isinstance(policy, dict):
        if policy.get("backoff") == "none" or policy.get("max_attempts") == "unbounded":
            return dict(WRONG_PARAMS)
        if policy.get("base_backoff_ms") == 400:
            return dict(DISTILLED_PARAMS)
        if policy.get("base_backoff_ms") == 50:
            return dict(MEDIOCRE_PARAMS)
    if "400 ms" in signal:
        return dict(DISTILLED_PARAMS)
    if "50 ms" in signal:
        return dict(MEDIOCRE_PARAMS)
    if "without backoff" in signal:
        return dict(WRONG_PARAMS)
    return {}


def client_of(
    transport: Any,
    ledger: Optional[CostLedger] = None,
    model: str = MODEL_ID,
) -> RecordingClient:
    """A recording client over the fake transport, with no sleeping.

    The ledger carries the cited published prices, so the spend precheck of
    `NegFilterModelClient` passes instead of raising `PricesNotConfigured`.
    """
    if ledger is None:
        ledger = configure_published_prices(CostLedger())
    return RecordingClient(
        model,
        ledger=ledger,
        transport=transport,
        sleep=noop_sleep,
    )


def llm_client_of(transport: Any, ledger: Optional[Any] = None) -> lm.LLMClient:
    """A bare ``LLMClient`` over the fake transport, with a fixed clock."""
    return lm.LLMClient(
        transport,
        ledger if ledger is not None else lm.NullLedger(),
        sleep=noop_sleep,
        clock=fixed_clock,
    )


__all__ = [
    "CALLED_AT",
    "DEFAULT_USAGE",
    "DISTILLED_PARAMS",
    "FakeTransport",
    "JUDGE_ACCEPT",
    "JUDGE_COUNTER",
    "JUDGE_INVALID",
    "JUDGE_REJECT",
    "MEDIOCRE_PARAMS",
    "MODEL_ID",
    "STRATEGY_KEYS",
    "StrategyTransport",
    "WRONG_PARAMS",
    "client_of",
    "fixed_clock",
    "judge_body",
    "judge_sha",
    "llm_client_of",
    "noop_sleep",
    "ok_reply",
    "params_of_block",
    "params_reply",
    "request_parts",
    "role_of",
    "strategy_body",
    "strategy_sha",
]
