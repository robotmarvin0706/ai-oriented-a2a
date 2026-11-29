"""Shared fakes for the experiment-4 tests: transports that never touch a network.

Used by ``tests/experiments/test_llm_host_sim.py`` (the simulator and the client,
``experiments/llm_host/sim.py``, ``model.py``) and by
``tests/experiments/test_llm_host_run.py`` (the runner, ``experiments/llm_host/run.py``).
Every transport here answers like the rule parser: it parses the request body,
derives the parameters from the wrapped block with ``RuleStrategyModel``, maps
them back to the four keys of the fixed system prompt and replies with a fixed
``usage``. No network, no API key, no real model call.

The variants cover the §13 stop rules: a call that still fails after the retries
(``AbortingTransport``, ``FailWindowTransport``), a configuration error that stops
the runner (``UnauthorizedTransport``), an ordinary 4xx that is not retried
(``OneErrorTransport``) and a killed process (``KilledTransport``, which raises
``KeyboardInterrupt`` or ``SystemExit`` in the middle of a run).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.llm_host import model as lm  # noqa: E402
from experiments.timeout_recovery.host import (  # noqa: E402
    RuleStrategyModel,
    approx_tokens,
    unwrap_block,
)

#: The four keys the fixed system prompt names (prereg section 4.3).
LLM_KEYS = ("backoff", "base_backoff_ms", "max_attempts", "drop_stale_partials")

#: The call time (``called_at``) every fake client reports: one fixed moment in UTC+8.
#: The default clock of ``lm.LLMClient`` reads the wall clock, which would make two
#: otherwise identical runs differ whenever a second boundary is crossed (§14).
CALLED_AT = "2026-11-29T11:10:03+08:00"
#: The fixed moment behind ``CALLED_AT``: UTC+8, the zone of the runner's dates.
FIXED_MOMENT = datetime(2026, 11, 29, 11, 10, 3, tzinfo=timezone(timedelta(hours=8)))


def fixed_clock() -> Optional[datetime]:
    """An injected call clock that always reports the same moment (§14)."""
    return FIXED_MOMENT


def noop_sleep(_seconds: float) -> None:
    """A sleep that does nothing: the retry waits of section 13 are not waited out."""
    return None


def block_and_params(body: bytes) -> Tuple[str, Dict[str, Any]]:
    """The user message (the wrapped block) and the rule parser's parameters."""
    payload = json.loads(body.decode("utf-8"))
    block = payload["messages"][1]["content"]
    params = RuleStrategyModel().derive(block)[0]
    return block, params


def reply_object(params: Dict[str, Any]) -> str:
    """The four LLM keys of ``params``, as the model's JSON reply (section 4.3)."""
    return json.dumps({key: params[key] for key in LLM_KEYS if key in params})


def ok_reply(text: str, prompt: int, completion: int) -> lm.TransportReply:
    """A 200 with the pinned model id, one choice and a provider-reported usage."""
    return lm.TransportReply(
        status=200,
        payload={
            "model": lm.MODEL_ID,
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
        },
        error_text="",
    )


class RuleTransport:
    """Answers with the rule parser's parameters and a chosen ``usage``.

    ``extra`` is added to the prompt side, so ``prompt + completion`` is
    ``approx_tokens(block) + extra``: ``extra=0`` makes the measured usage equal
    to the proxy absorb block, a larger value makes it larger.
    """

    def __init__(self, extra: int = 0) -> None:
        self.extra = extra
        self.bodies: List[bytes] = []

    def usage_for(self, block: str) -> Tuple[int, int]:
        prompt = approx_tokens(block) - 1 + self.extra
        return prompt, 1

    def answer(self, body: bytes) -> lm.TransportReply:
        block, params = block_and_params(body)
        text = reply_object(params)
        assert lm.parse_reply(text) == params
        prompt, completion = self.usage_for(block)
        return ok_reply(text, prompt, completion)

    def __call__(self, body: bytes) -> lm.TransportReply:
        self.bodies.append(body)
        return self.answer(body)


class EmptyTransport(RuleTransport):
    """Answers ``{}`` to everything: no parameters anywhere (section 6)."""

    def answer(self, body: bytes) -> lm.TransportReply:
        block, _params = block_and_params(body)
        prompt, completion = self.usage_for(block)
        return ok_reply("{}", prompt, completion)


class OneErrorTransport(RuleTransport):
    """Answers HTTP 400 (no fixed-field text) for one packet, the rule otherwise."""

    def __init__(self, packet_id: str, extra: int = 0) -> None:
        super().__init__(extra)
        self.packet_id = packet_id

    def answer(self, body: bytes) -> lm.TransportReply:
        block, _params = block_and_params(body)
        if unwrap_block(block).get("id") == self.packet_id:
            return lm.TransportReply(
                status=400, payload=None, error_text="content inspection refused"
            )
        return super().answer(body)


class AbortingTransport:
    """Fails every call with a transport error: the client aborts the run (section 13)."""

    def __init__(self) -> None:
        self.bodies: List[bytes] = []

    def __call__(self, body: bytes) -> lm.TransportReply:
        self.bodies.append(body)
        raise lm.TransportError("network error or timeout")


class UnauthorizedTransport(RuleTransport):
    """Answers HTTP 401 on every call: the runner stops without analysis (section 13)."""

    def __init__(self, message: str = "unauthorized") -> None:
        super().__init__()
        self.message = message

    def answer(self, body: bytes) -> lm.TransportReply:
        return lm.TransportReply(status=401, payload=None, error_text=self.message)


class FailWindowTransport(RuleTransport):
    """The rule parser's answers, but HTTP 500 for a window of call indices (§13).

    ``start`` successful answers come first, then ``length`` failures: with
    ``start=1`` and ``length=4`` the first model call of a run succeeds, the
    second fails all four attempts (one call and three retries), and every later
    call succeeds again -- so a rerun of the same triple completes. ``length=None``
    fails every call after ``start``, which makes the rerun abort too.
    """

    def __init__(self, start: int = 1, length: Optional[int] = 4, extra: int = 0) -> None:
        super().__init__(extra)
        self.start = start
        self.length = length
        self.count = 0

    def answer(self, body: bytes) -> lm.TransportReply:
        index = self.count
        self.count += 1
        failing = index >= self.start and (self.length is None or index < self.start + self.length)
        if failing:
            return lm.TransportReply(status=500, payload=None, error_text="server error")
        return super().answer(body)


class KilledTransport(RuleTransport):
    """The rule parser's answers, then a killed process on the next call (§13).

    ``kills_at`` calls answer normally; the call after them raises ``error``
    (``KeyboardInterrupt`` by default, ``SystemExit`` for the variant), which the
    runner does not catch, so the process dies with the calls of the running run
    left in the call journal.
    """

    def __init__(self, kills_at: int = 3, error: Any = None) -> None:
        super().__init__()
        self.kills_at = kills_at
        self.error = KeyboardInterrupt if error is None else error
        self.count = 0

    def answer(self, body: bytes) -> lm.TransportReply:
        index = self.count
        self.count += 1
        if index >= self.kills_at:
            raise self.error("killed process")
        return super().answer(body)


def client_of(transport: Any, ledger: Optional[Any] = None,
              clock: Optional[lm.Clock] = fixed_clock) -> lm.LLMClient:
    """A client with the given ledger (no cap by default), clock and no sleeping (§4.4, §13).

    ``clock`` is the fixed call clock of the fakes by default, so the ``called_at`` of
    a record is a constant and two runs of the same triples compare equal. An explicit
    ``clock=None`` keeps the default wall clock of ``lm.LLMClient``.
    """
    return lm.LLMClient(transport, ledger if ledger is not None else lm.NullLedger(),
                        sleep=noop_sleep, clock=clock)


__all__ = [
    "AbortingTransport",
    "CALLED_AT",
    "EmptyTransport",
    "FailWindowTransport",
    "FIXED_MOMENT",
    "KilledTransport",
    "LLM_KEYS",
    "OneErrorTransport",
    "REPO",
    "RuleTransport",
    "UnauthorizedTransport",
    "block_and_params",
    "client_of",
    "fixed_clock",
    "noop_sleep",
    "ok_reply",
    "reply_object",
]
