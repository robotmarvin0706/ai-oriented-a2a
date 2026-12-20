"""Offline fake transport for the negotiation-filter runner (no network).

Lives in the experiment package so `run.py` does not import from `tests/`.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from experiments.llm_host import model as lm

from .client import build_request_body, request_sha256
from .prompts import JUDGE_SYSTEM_PROMPT, STRATEGY_SYSTEM_PROMPT

JUDGE_ACCEPT = '{"decision":"accept"}'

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

DEFAULT_USAGE = {"prompt_tokens": 100, "completion_tokens": 20}


def role_of(body: bytes) -> str:
    payload = json.loads(body.decode("utf-8"))
    system = payload["messages"][0]["content"]
    if system == STRATEGY_SYSTEM_PROMPT:
        return "strategy"
    if system == JUDGE_SYSTEM_PROMPT:
        return "judge"
    raise AssertionError("unknown system prompt in offline transport")


def request_model(body: bytes) -> str:
    return str(json.loads(body.decode("utf-8"))["model"])


def params_of_user(user: str) -> Dict[str, Any]:
    from experiments.timeout_recovery.host import unwrap_block

    content = unwrap_block(user).get("content") or {}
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


def params_reply(params: Dict[str, Any]) -> str:
    keys = ("backoff", "base_backoff_ms", "max_attempts", "drop_stale_partials")
    return json.dumps({key: params[key] for key in keys if key in params})


class OfflineTransport:
    """Strategy replies from packet content; judge always accepts; model echoes request."""

    def __init__(self, usage: Optional[Dict[str, int]] = None) -> None:
        self.usage = dict(DEFAULT_USAGE if usage is None else usage)
        self.bodies = []
        self.roles = []

    def reply_text_for(self, body: bytes) -> str:
        if role_of(body) == "judge":
            return JUDGE_ACCEPT
        payload = json.loads(body.decode("utf-8"))
        user = payload["messages"][1]["content"]
        return params_reply(params_of_user(user)) or "{}"

    def __call__(self, body: bytes) -> lm.TransportReply:
        self.bodies.append(body)
        self.roles.append(role_of(body))
        text = self.reply_text_for(body)
        return lm.TransportReply(
            status=200,
            payload={
                "model": request_model(body),
                "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                "usage": dict(self.usage),
            },
            error_text="",
        )


def offline_transport() -> OfflineTransport:
    return OfflineTransport()


__all__ = ["OfflineTransport", "offline_transport", "JUDGE_ACCEPT"]
