"""Shared fakes for the experiment-5 run tests: transports that never touch a network.

Used by ``tests/experiments/test_multi_model_run.py`` (the run loop and the CLI of
``experiments/multi_model/run.py``). Every transport here answers like the rule
parser of ``tests/experiments/llm_host_fakes.py`` ``RuleTransport``: it parses the
request body, derives the parameters of the wrapped block with
``RuleStrategyModel`` and replies with the four keys of the fixed system prompt and
a fixed ``usage`` (``PREREG_MULTI_MODEL.md`` §4.3, §5.5).

The difference to the experiment-4 fake is the response ``model`` field: it is
read from ``experiments.llm_host.model.MODEL_ID`` **at call time**, so it is the
model the phase is bound to (``experiments.multi_model.binding.bind_model``), and
the per-model halt of §4.3 is exercised instead of a hard-coded id.

The options cover the halts and failures of §4.3 and §13 that the run loop has to
survive: thinking content on the n-th call (``thinking_at``) and an endpoint that
always answers HTTP 500 (``failing=True``). Every body sent is recorded in
``bodies``, so a test can read the request bytes that reached the wire. No
network, no API key, no real model call.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiments.llm_host import model as lm  # noqa: E402
from llm_host_fakes import block_and_params, reply_object  # noqa: E402

#: The provider-reported usage of every fake answer: a fixed, small usage (§7).
USAGE = {"prompt_tokens": 1000, "completion_tokens": 100}
#: The thinking content a halted reply carries (§4.3: a non-empty field is a halt).
THINKING_TEXT = "let me think about the backoff"


def payload_of(body: bytes) -> Dict[str, Any]:
    """The JSON request body a transport received (§4.3)."""
    return json.loads(body.decode("utf-8"))


def ok_payload(text: str) -> Dict[str, Any]:
    """The 200 payload of one answer, naming the bound model (read at call time).

    ``experiments.llm_host.model.MODEL_ID`` is patched by ``bind_model`` for the
    whole phase (§4.3), so reading it here yields the pinned id of that phase.
    """
    return {
        "model": lm.MODEL_ID,
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": dict(USAGE),
    }


def ok_reply(text: str) -> lm.TransportReply:
    """A 200 reply with the bound model id, one choice and the fixed usage (§4.3)."""
    return lm.TransportReply(status=200, payload=ok_payload(text), error_text="")


class ModelTransport:
    """Answers with the rule parser's parameters, the fixed usage and the bound model.

    ``thinking_at`` is the 0-based index of one call whose answer carries
    ``message.reasoning_content``, which the per-model client halts on (§4.3);
    ``failing`` answers every call with HTTP 500, the infrastructure failure that
    the retry ladder of §13 turns into an aborted run. ``bodies`` keeps every
    request body that reached the transport, in call order.
    """

    def __init__(self, thinking_at: Optional[int] = None, failing: bool = False) -> None:
        self.thinking_at = thinking_at
        self.failing = failing
        self.count = 0
        self.bodies: List[bytes] = []

    def reply_for(self, body: bytes, index: int) -> lm.TransportReply:
        """The reply of the call at 0-based ``index`` (§4.3, §13)."""
        if self.failing:
            return lm.TransportReply(status=500, payload=None, error_text="server error")
        _block, params = block_and_params(body)
        text = reply_object(params)
        if self.thinking_at is not None and index == self.thinking_at:
            payload = ok_payload(text)
            payload["choices"][0]["message"]["reasoning_content"] = THINKING_TEXT
            return lm.TransportReply(status=200, payload=payload, error_text="")
        return ok_reply(text)

    def __call__(self, body: bytes) -> lm.TransportReply:
        index = self.count
        self.count += 1
        self.bodies.append(body)
        return self.reply_for(body, index)


class SecretTransport(ModelTransport):
    """The rule transport plus the two attributes ``_scrubbed`` removes (§14).

    The key and the URL are obviously fake values, and the URL points at a port
    no test contacts, so a message that leaks either one is caught (§14).
    """

    key = "sk-test-not-a-real-key"
    url = "http://127.0.0.1:9/v1"


def request_models(bodies: List[bytes]) -> List[str]:
    """The ``model`` field of every request body, in call order (§4.3)."""
    return [str(payload_of(body).get("model")) for body in bodies]


__all__ = [
    "ModelTransport",
    "SecretTransport",
    "THINKING_TEXT",
    "USAGE",
    "ok_payload",
    "ok_reply",
    "payload_of",
    "request_models",
]
