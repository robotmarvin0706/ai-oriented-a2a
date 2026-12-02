"""Thinking halt, configuration errors and the per-model client of experiment 5.

The frozen rules implemented here are quoted from
``docs/PREREG_MULTI_MODEL.md``:

- §4.3: "every request, including ``glm-5.3``, sends ``enable_thinking:
  false``"; "a request the endpoint rejects, or a response containing thinking
  content ('a non-empty ``reasoning_content`` field, any other thinking or
  reasoning field, or provider-reported reasoning tokens') is a configuration
  error and a halt"; "no model is substituted; thinking is never left on
  silently".
- §13: the errors that stop the runner without analysis are "HTTP 401/403/404;
  response ``model`` not the pinned id of the model being run; a request the
  endpoint rejects for ``temperature: 0`` or ``enable_thinking: false``; a
  response containing thinking content". Infrastructure failures (429, 5xx, a
  network error, the 60 s timeout) are not configuration errors: they are
  retried after 2, 4 and 8 seconds, which the unchanged experiment-4
  ``LLMClient.call`` already does, so this module reuses it instead of
  reimplementing the ladder.
- §4.3 and §14: "the runner refuses to start a model whose
  ``A2A_LH_LLM_MODEL`` is not its pinned id"; no message and no log line of
  this module ever contains the key or the URL.

The two error classes subclass ``experiments.llm_host.model.StopRunner``, so the
experiment-4 run loop treats both as ``stop_runner`` and starts no analysis.
``MultiModelClient`` is that same experiment-4 client with one pinned model id:
it refuses to run unless the experiment-4 constants are bound to that model,
it wraps the transport in ``RejectionGuard`` and it checks the reply for
thinking content before the model id is accepted.

Non-normative: this module is not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, Optional

from experiments.llm_host.model import (
    ENV_KEY,
    ENV_MODEL,
    ENV_URL,
    LLMClient,
    StopRunner,
    Transport,
    TransportReply,
)

from . import config
from .binding import current_model

__all__ = [
    "ConfigurationError",
    "MultiModelClient",
    "PASSTHROUGH_STATUSES",
    "RejectionGuard",
    "THINK_KEY_PARTS",
    "THINK_OPEN_TAG",
    "ThinkingContentHalt",
    "environment_problem",
    "thinking_evidence",
]

#: A key name is a thinking key when its lower-cased name contains one of these.
THINK_KEY_PARTS = ("reasoning", "thinking")

#: An opening tag of thinking content inside ``message.content`` (§4.3, §13).
THINK_OPEN_TAG = "<think>"

#: The 4xx statuses this guard does not treat as a rejected fixed field (§13): it
#: passes them through to ``LLMClient`` unchanged. 401/403/404 are the
#: configuration/auth stops of §13 (experiment 4's ``LLMClient.call`` stops on
#: them), 429 is the infrastructure retry of §13.
PASSTHROUGH_STATUSES = (401, 403, 404, 429)


class ConfigurationError(StopRunner):
    """A configuration error of §4.3 and §13: the runner stops, no analysis runs."""


class ThinkingContentHalt(ConfigurationError):
    """The model answered with thinking content: configuration error and halt (§4.3)."""


# ---------------------------------------------------------------------------
# Where was thinking content found? (§4.3, §13)
# ---------------------------------------------------------------------------


def _names_thinking(key: Any) -> bool:
    """Whether a key name is a thinking key: it contains ``reasoning`` or ``thinking``."""
    text = str(key).lower()
    return any(part in text for part in THINK_KEY_PARTS)


def _non_empty(value: Any) -> bool:
    """Whether a field value counts as present: not ``None``, ``False``, empty, 0."""
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return len(value) > 0
    if isinstance(value, (int, float)):
        return value != 0
    return True


def _choice_evidence(choice: Dict[str, Any], index: int) -> Optional[str]:
    """The path of thinking content inside one choice, or ``None`` (§4.3)."""
    prefix = "choices[" + str(index) + "]"
    for key, value in choice.items():
        if key in ("message", "delta"):
            continue
        if _names_thinking(key) and _non_empty(value):
            return prefix + "." + str(key)
    for name in ("message", "delta"):
        block = choice.get(name)
        if not isinstance(block, dict):
            continue
        for key, value in block.items():
            if _names_thinking(key) and _non_empty(value):
                return prefix + "." + name + "." + str(key)
        content = block.get("content")
        if isinstance(content, str) and THINK_OPEN_TAG in content:
            return prefix + "." + name + ".content"
    return None


def _numbered_thinking_path(node: Any, path: str) -> Optional[str]:
    """The path of a reported reasoning/thinking token count ``> 0``, or ``None``."""
    if isinstance(node, dict):
        for key, value in node.items():
            child = path + "." + str(key)
            if _names_thinking(key) and isinstance(value, (int, float)) \
                    and not isinstance(value, bool) and value > 0:
                return child
            found = _numbered_thinking_path(value, child)
            if found is not None:
                return found
    elif isinstance(node, list):
        for index, item in enumerate(node):
            found = _numbered_thinking_path(item, path + "[" + str(index) + "]")
            if found is not None:
                return found
    return None


def thinking_evidence(payload: Any) -> Optional[str]:
    """Where thinking content sits in ``payload``, or ``None`` when there is none.

    The return value is a short path such as
    ``"choices[0].message.reasoning_content"`` or
    ``"usage.completion_tokens_details.reasoning_tokens"``: it names the field,
    never its content, so it may be printed and recorded (§14).

    Checked are (``PREREG_MULTI_MODEL.md`` §4.3: "a non-empty
    ``reasoning_content`` field, any other thinking or reasoning field, or
    provider-reported reasoning tokens"):

    (a) any key whose lower-cased name contains ``reasoning`` or ``thinking`` --
        at the top level of the payload (except ``usage``), in each choice, and
        in each choice's ``message`` / ``delta`` -- whose value is non-empty
        (not ``None``, not ``False``, not an empty or whitespace-only string,
        not an empty list or dict, not the number 0);
    (b) inside ``usage``, recursively, any reasoning/thinking key with a number
        ``> 0``, which covers ``completion_tokens_details.reasoning_tokens``
        and a flat ``reasoning_tokens``;
    (c) the opening tag ``<think>`` in a choice's ``message.content`` string.

    Interpretation: item (c) reads "thinking content" as thinking text the
    model emitted, because a fixed request sends ``enable_thinking: false``. It
    is an implementation reading of §4.3, and it can only ever halt the run: a
    reply that is halted here is never counted as continuing, so a false
    positive costs coverage, never validity.
    """
    if not isinstance(payload, dict):
        return None
    for key, value in payload.items():
        if key == "usage":
            continue
        if _names_thinking(key) and _non_empty(value):
            return str(key)
    choices = payload.get("choices")
    if isinstance(choices, list):
        for index, choice in enumerate(choices):
            if not isinstance(choice, dict):
                continue
            where = _choice_evidence(choice, index)
            if where is not None:
                return where
    usage = payload.get("usage")
    if isinstance(usage, dict):
        where = _numbered_thinking_path(usage, "usage")
        if where is not None:
            return where
    return None


# ---------------------------------------------------------------------------
# Rejected fixed request fields (§4.3, §13)
# ---------------------------------------------------------------------------


class RejectionGuard:
    """A transport wrapper that turns a rejected fixed field into a halt.

    ``PREREG_MULTI_MODEL.md`` §4.3 and §13: a request the endpoint rejects for
    ``temperature: 0`` or ``enable_thinking: false`` is a configuration error,
    and the runner stops without analysis; no model is substituted. A 4xx other
    than 401/403/404/429 whose error text names ``thinking`` or ``temperature``
    is such a rejection; every other reply -- a 4xx like a malformed block, a
    401/403/404, a 429, a 5xx and a 200 -- is returned unchanged, so the
    experiment-4 stop and retry rules of ``LLMClient.call`` still apply.

    The error text itself is never put into the message (§14): only the pinned
    model id of the wrapped transport is named. ``.model``, ``.url`` and
    ``.key`` are passed through from the inner transport when it has them, so a
    ``_scrub``/``_scrubbed`` caller keeps working; they are never logged.
    """

    def __init__(self, inner: Transport, model_id: str) -> None:
        self.inner = inner
        self.model_id = model_id
        for name in ("model", "url", "key"):
            if hasattr(inner, name):
                setattr(self, name, getattr(inner, name))

    def __call__(self, body: bytes) -> TransportReply:
        reply = self.inner(body)
        status = int(reply.status)
        if 400 <= status < 500 and status not in PASSTHROUGH_STATUSES:
            text = str(reply.error_text or "").lower()
            if "thinking" in text or "temperature" in text:
                raise ConfigurationError(
                    "the model endpoint rejected a fixed request field (temperature or "
                    "enable_thinking) for model " + self.model_id + ": configuration error, "
                    "the runner stops without analysis; no model is substituted "
                    "(PREREG_MULTI_MODEL.md sections 4.3 and 13)"
                )
        return reply


# ---------------------------------------------------------------------------
# The per-model client (§4.3, §13)
# ---------------------------------------------------------------------------


class MultiModelClient(LLMClient):
    """The experiment-4 client pinned to one model, with the halts of §4.3 and §13.

    ``model_id`` must be one of the three pinned ids (``config.check_model``);
    there is no alias. The transport is wrapped in ``RejectionGuard`` and the
    shared ledger is told which model the next attempts belong to, so the
    attempt of a halted reply is already charged to the shared cap before the
    halt is raised (§13: billed tokens count toward the cap).

    The retry ladder stays the experiment-4 one -- 3 retries after 2, 4 and 8
    seconds, then ``RunAborted`` -- because §13 makes 429, 5xx, a network error
    and the 60 s timeout infrastructure, not configuration.
    """

    def __init__(
        self,
        model_id: str,
        transport: Transport,
        ledger: Optional[Any] = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Optional[Any] = None,
        on_record: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.model_id = config.check_model(model_id)
        inner = RejectionGuard(transport, self.model_id)
        set_model = getattr(ledger, "set_model", None)
        if callable(set_model):
            set_model(self.model_id)
        super().__init__(inner, ledger=ledger, sleep=sleep, clock=clock, on_record=on_record)

    def call(self, body: bytes) -> Dict[str, Any]:
        """Call the model; the experiment-4 constants must be bound to it (§4.3).

        The unchanged experiment-4 modules build the request from module
        globals, so a body made outside ``bind_model(self.model_id)`` would
        carry another model id. That is refused before the transport is called.
        """
        bound = current_model()
        if bound != self.model_id:
            raise RuntimeError(
                "the experiment-4 constants are bound to "
                + repr(bound)
                + ", not to "
                + self.model_id
                + ": wrap the calls in experiments.multi_model.binding.bind_model("
                + self.model_id
                + ")"
            )
        return super().call(body)

    def _ok_record(
        self,
        sha: str,
        payload: Dict[str, Any],
        latency_ms: int,
        attempts: int,
        called_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """The record of a 200 without thinking content and with the pinned id (§4.3).

        Thinking content is checked first, because a reply that contains it is a
        configuration error whichever model id it claims. Then the response
        ``model`` must be exactly the pinned id of the model being run; an alias
        is a stop, never a substitution. The ledger has already charged the
        usage of this attempt, so the billed tokens count toward the cap (§13).
        """
        where = thinking_evidence(payload)
        if where is not None:
            raise ThinkingContentHalt(
                "model " + self.model_id + " returned thinking content at " + where
                + ": configuration error, the runner stops without analysis; no model is "
                "substituted and thinking is not left on "
                "(PREREG_MULTI_MODEL.md sections 4.3 and 13)"
            )
        model = payload.get("model")
        if not isinstance(model, str) or model != self.model_id:
            raise ConfigurationError(
                "the model endpoint answered with model "
                + repr(model)
                + " instead of the pinned id "
                + self.model_id
                + ": configuration error, the runner stops without analysis; no model is "
                "substituted (PREREG_MULTI_MODEL.md sections 4.3 and 13)"
            )
        return super()._ok_record(sha, payload, latency_ms, attempts, called_at)


# ---------------------------------------------------------------------------
# The environment of the model being run (§4.3, §14)
# ---------------------------------------------------------------------------


def environment_problem(model_id: str, env: Optional[Dict[str, str]] = None) -> str:
    """``""`` when the environment runs exactly the pinned model, else the problem.

    ``PREREG_MULTI_MODEL.md`` §4.3: "the runner refuses to start a model whose
    ``A2A_LH_LLM_MODEL`` is not its pinned id"; §14: the key stays in the
    environment. The returned message names the variable and the pinned id and
    never contains any value read from the environment.
    """
    pinned = config.check_model(model_id)
    source = dict(os.environ if env is None else env)
    problems = []
    if str(source.get(ENV_MODEL, "") or "").strip() != pinned:
        problems.append(
            ENV_MODEL + " must be exactly " + pinned + ", the pinned id of the model being run"
        )
    if not str(source.get(ENV_URL, "") or "").strip():
        problems.append(ENV_URL + " must be a non-empty endpoint URL")
    if not str(source.get(ENV_KEY, "") or "").strip():
        problems.append(ENV_KEY + " must be a non-empty key")
    if not problems:
        return ""
    return (
        "the environment does not run the pinned model "
        + pinned
        + ": "
        + "; ".join(problems)
        + " (PREREG_MULTI_MODEL.md sections 4.3 and 14)"
    )
