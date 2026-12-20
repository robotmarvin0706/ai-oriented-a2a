"""The frozen two-model client, transport rules and the shared cost ledger.

This is a new client in the experiment directory, modelled on the
LLM-host client.  It is not the frozen one-model ``experiments.llm_host``
client: it serves exactly the two pinned model ids of this experiment and
sends the four frozen request fields for both the strategy and judge roles.
No account, key, URL, region or workspace is written to a record or an error.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

MODELS: Tuple[str, ...] = ("qwen-plus-2025-12-01", "deepseek-v4.1-flash")
MODEL_ORDER: Tuple[str, ...] = MODELS
ENV_URL = "A2A_LH_LLM_URL"
ENV_KEY = "A2A_LH_LLM_KEY"

TIMEOUT_S = 60
RETRY_WAITS_S: Tuple[int, ...] = (2, 4, 8)
TOKEN_CAP = 4_000_000
SPEND_CAP_CNY = 60.0
RESERVE_TOKENS = 1000
WARN_SHARE = 0.75

#: Required per-model price record, CNY per million tokens.  These values are
#: supplied from the account's published prices before the first call; the
#: runner writes them into the ledger.  No price is frozen by the prereg.
PRICE_KEYS = ("input_cny_per_million", "output_cny_per_million")


def check_model(model_id: str) -> str:
    if model_id not in MODELS:
        raise ValueError(f"unknown model {model_id!r}; pinned models are {list(MODELS)}")
    return model_id


# ---------------------------------------------------------------------------
# Errors and transport reply
# ---------------------------------------------------------------------------


class TransportError(Exception):
    """A network error or a 60-second timeout (retried)."""


class StopRunner(Exception):
    """A configuration error: stop without analysis."""


class RunAborted(Exception):
    """A call still failing after the retries; the case is missing."""


class CostCapReached(Exception):
    """The shared hard cap was reached; no further model call is made."""


class UsageMissing(Exception):
    """A reply had no usable provider usage; further calls are stopped."""


@dataclass
class TransportReply:
    status: int
    payload: Optional[Dict[str, Any]] = None
    error_text: str = ""


#: A transport turns exact request bytes into a reply.
Transport = Callable[[bytes], TransportReply]


def _scrub(text: str, key: str = "", url: str = "") -> str:
    out = str(text)
    if key:
        out = out.replace(key, "***")
    if url:
        out = out.replace(url, "<url>")
        out = out.replace(url.rstrip("/") + "/chat/completions", "<url>")
    return out


def endpoint_url(base: str) -> str:
    text = str(base).rstrip("/")
    if text.endswith("/chat/completions"):
        return text
    return text + "/chat/completions"


class HttpTransport:
    """OpenAI-compatible chat completions over ``urllib.request``.

    The URL and key are read from ``A2A_LH_LLM_URL`` and ``A2A_LH_LLM_KEY``;
    the model id is the fixed argument and is never read from the
    environment.  Error text is scrubbed of the key and URL.
    """

    def __init__(
        self,
        model_id: str,
        env: Optional[Mapping[str, str]] = None,
        timeout_s: Optional[float] = None,
    ) -> None:
        self.model_id = check_model(model_id)
        source = dict(os.environ if env is None else env)
        self.url = str(source.get(ENV_URL, "") or "")
        self.key = str(source.get(ENV_KEY, "") or "")
        self.timeout_s = TIMEOUT_S if timeout_s is None else float(timeout_s)

    def available(self) -> bool:
        return bool(self.url.strip() and self.key.strip())

    def __call__(self, body: bytes) -> TransportReply:
        if not self.available():
            raise StopRunner(
                "the model endpoint is not configured: set "
                + ENV_URL
                + " and "
                + ENV_KEY
                + " with a non-empty value"
            )
        request = urllib.request.Request(
            endpoint_url(self.url),
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                raw = response.read()
                status = int(getattr(response, "status", 200) or 200)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            text = _scrub(raw.decode("utf-8", "replace")[:300], self.key, self.url)
            return TransportReply(status=int(exc.code), payload=None, error_text=text)
        except (urllib.error.URLError, OSError, ValueError):
            raise TransportError("network error or timeout on the model call") from None
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            raise TransportError("the model endpoint returned a body that is not a JSON object") from None
        if not isinstance(payload, dict):
            raise TransportError("the model endpoint returned a body that is not a JSON object")
        return TransportReply(status=status, payload=payload, error_text="")


# ---------------------------------------------------------------------------
# Cost ledger
# ---------------------------------------------------------------------------


def usage_tokens(usage: Optional[Mapping[str, Any]]) -> Optional[Tuple[int, int]]:
    """``(prompt_tokens, completion_tokens)`` of a provider usage object."""
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    if (
        not isinstance(prompt, int)
        or isinstance(prompt, bool)
        or not isinstance(completion, int)
        or isinstance(completion, bool)
    ):
        return None
    return max(0, prompt), max(0, completion)


def validate_price_table(prices: Mapping[str, Mapping[str, Any]]) -> Dict[str, Dict[str, float]]:
    """Validate and normalize the two-model CNY price record."""
    out: Dict[str, Dict[str, float]] = {}
    for model_id in MODELS:
        entry = prices.get(model_id)
        if not isinstance(entry, Mapping):
            raise ValueError(f"missing price record for {model_id}")
        values: Dict[str, float] = {}
        for key in PRICE_KEYS:
            value = entry.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"invalid {model_id} {key}: {value!r}")
            values[key] = float(value)
        out[model_id] = values
    return out


class CostLedger:
    """Shared token and spend accounting for both models, persisted on update.

    The cap applies to the sum over both models, the pilot and retries:
    4,000,000 provider-reported tokens or CNY 60.00, whichever is reached
    first.  Before every attempt the check reserves 1,000 tokens (and 1,000
    tokens at the current model's output rate for spend).  A warning is
    recorded at 75% of either cap.
    """

    def __init__(
        self,
        prices: Mapping[str, Mapping[str, Any]],
        *,
        token_cap: int = TOKEN_CAP,
        spend_cap_cny: float = SPEND_CAP_CNY,
        reserve_tokens: int = RESERVE_TOKENS,
        warn_share: float = WARN_SHARE,
        path: Optional[Path] = None,
    ) -> None:
        self.prices = validate_price_table(prices)
        self.token_cap = int(token_cap)
        self.spend_cap_cny = float(spend_cap_cny)
        self.reserve_tokens = int(reserve_tokens)
        self.warn_share = float(warn_share)
        self.path = Path(path) if path is not None else None
        self.per_model: Dict[str, Dict[str, int]] = {
            model_id: {"prompt_tokens": 0, "completion_tokens": 0}
            for model_id in MODELS
        }
        self.calls_by_model: Dict[str, int] = {model_id: 0 for model_id in MODELS}
        self.http_attempts = 0
        self.calls_ok = 0
        self.usage_missing = 0
        self.usage_missing_stopped = False
        self.warned = False
        self.stopped: Optional[str] = None
        if self.path is not None and self.path.exists():
            self._load()

    # -- derived values ----------------------------------------------------
    @property
    def prompt_tokens(self) -> int:
        return sum(value["prompt_tokens"] for value in self.per_model.values())

    @property
    def completion_tokens(self) -> int:
        return sum(value["completion_tokens"] for value in self.per_model.values())

    @property
    def tokens_total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def model_tokens(self, model_id: str) -> int:
        value = self.per_model[model_id]
        return value["prompt_tokens"] + value["completion_tokens"]

    def model_spend_cny(self, model_id: str) -> float:
        value = self.per_model[model_id]
        price = self.prices[model_id]
        raw = (
            value["prompt_tokens"] * price["input_cny_per_million"] / 1e6
            + value["completion_tokens"] * price["output_cny_per_million"] / 1e6
        )
        return round(raw, 6)

    @property
    def spend_cny(self) -> float:
        return round(sum(self.model_spend_cny(model) for model in MODELS), 6)

    def reserve_cny(self, model_id: str) -> float:
        return self.reserve_tokens * self.prices[model_id]["output_cny_per_million"] / 1e6

    # -- persistence -------------------------------------------------------
    def as_dict(self) -> Dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "tokens_total": self.tokens_total,
            "spend_cny": self.spend_cny,
            "per_model": {
                model: {
                    **self.per_model[model],
                    "tokens": self.model_tokens(model),
                    "spend_cny": self.model_spend_cny(model),
                }
                for model in MODELS
            },
            "calls_by_model": dict(self.calls_by_model),
            "http_attempts": self.http_attempts,
            "calls_ok": self.calls_ok,
            "usage_missing": self.usage_missing,
            "usage_missing_stopped": self.usage_missing_stopped,
            "warned": self.warned,
            "stopped": self.stopped,
            "prices": self.prices,
            "caps": {
                "tokens": self.token_cap,
                "spend_cny": self.spend_cap_cny,
                "reserve_tokens": self.reserve_tokens,
                "warn_share": self.warn_share,
            },
        }

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        per_model = data.get("per_model")
        if isinstance(per_model, dict):
            for model in MODELS:
                value = per_model.get(model)
                if not isinstance(value, dict):
                    continue
                for key in ("prompt_tokens", "completion_tokens"):
                    number = value.get(key)
                    if isinstance(number, int) and not isinstance(number, bool) and number >= 0:
                        self.per_model[model][key] = number
        for name in ("http_attempts", "calls_ok", "usage_missing"):
            value = data.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                setattr(self, name, value)
        calls_by_model = data.get("calls_by_model")
        if isinstance(calls_by_model, dict):
            for model in MODELS:
                value = calls_by_model.get(model)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    self.calls_by_model[model] = value
        self.warned = bool(data.get("warned"))
        self.usage_missing_stopped = bool(data.get("usage_missing_stopped"))
        stopped = data.get("stopped")
        self.stopped = str(stopped) if isinstance(stopped, str) else None

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.as_dict(), sort_keys=True) + "\n", encoding="utf-8")
        os.replace(str(tmp), str(self.path))

    # -- updates -----------------------------------------------------------
    def _update_warned(self) -> None:
        if (
            self.tokens_total >= self.warn_share * self.token_cap
            or self.spend_cny >= self.warn_share * self.spend_cap_cny
        ):
            self.warned = True

    def check_before_call(self, model_id: str) -> None:
        check_model(model_id)
        if self.stopped is not None:
            raise CostCapReached(
                "cost cap already reached; no further model call is made"
            )
        if self.usage_missing_stopped:
            raise UsageMissing(
                "provider usage is missing: further model calls are stopped"
            )
        over_tokens = self.tokens_total + self.reserve_tokens > self.token_cap
        over_spend = self.spend_cny + self.reserve_cny(model_id) > self.spend_cap_cny
        if over_tokens or over_spend:
            self.stopped = "cost_cap_reached"
            self._persist()
            raise CostCapReached(
                "cost cap reached: no further model call is made and the run stops"
            )

    def record_attempt(
        self, model_id: str, usage: Optional[Mapping[str, Any]] = None
    ) -> None:
        check_model(model_id)
        self.http_attempts += 1
        tokens = usage_tokens(usage)
        if tokens is None:
            self.usage_missing += 1
        else:
            self.per_model[model_id]["prompt_tokens"] += tokens[0]
            self.per_model[model_id]["completion_tokens"] += tokens[1]
        self._update_warned()
        self._persist()

    def mark_usage_missing_stop(self) -> None:
        """Stop further calls after a non-retried reply with missing usage."""
        if not self.usage_missing_stopped:
            self.usage_missing_stopped = True
            self._persist()

    def record_call_ok(self, model_id: Optional[str] = None) -> None:
        self.calls_ok += 1
        if model_id is not None:
            check_model(model_id)
            self.calls_by_model[model_id] += 1
        self._persist()


# ---------------------------------------------------------------------------
# One client for a pinned model
# ---------------------------------------------------------------------------


def _choice_bound(payload: Optional[Mapping[str, Any]], key: str) -> Any:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    value = choices[0].get(key)
    return value if isinstance(value, str) else ""


def _reply_text(payload: Optional[Mapping[str, Any]]) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    return content if isinstance(content, str) else ""


class ModelClient:
    """Make the recorded calls of one pinned model with retries and stop rules."""

    def __init__(
        self,
        model_id: str,
        transport: Transport,
        ledger: CostLedger,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model_id = check_model(model_id)
        self.transport = transport
        self.ledger = ledger
        self.sleep = sleep

    def call(self, body: bytes) -> Dict[str, Any]:
        import hashlib

        sha = hashlib.sha256(body).hexdigest()
        attempts = 0
        failure = ""
        for index in range(1 + len(RETRY_WAITS_S)):
            attempts = index + 1
            failure = ""
            self.ledger.check_before_call(self.model_id)
            started = time.monotonic()
            reply: Optional[TransportReply] = None
            try:
                reply = self.transport(body)
            except TransportError:
                failure = "network error or timeout"
            latency_ms = int(round((time.monotonic() - started) * 1000))
            payload = (
                reply.payload
                if (reply is not None and isinstance(reply.payload, dict))
                else None
            )
            usage = payload.get("usage") if payload is not None else None
            self.ledger.record_attempt(self.model_id, usage)
            status = int(reply.status) if reply is not None else 0
            error_text = reply.error_text if reply is not None else ""
            if failure:
                pass
            elif status == 200:
                if payload is None:
                    failure = "the response body is not a JSON object"
                else:
                    record = self._ok_record(sha, payload, latency_ms, attempts)
                    self.ledger.record_call_ok(self.model_id)
                    return record
            elif status in (401, 403, 404):
                raise StopRunner(
                    "HTTP "
                    + str(status)
                    + " from the model endpoint: the runner stops without analysis"
                )
            elif status == 400 and (
                "temperature" in error_text.lower()
                or "enable_thinking" in error_text.lower()
            ):
                raise StopRunner(
                    "HTTP 400 names a fixed request field (temperature or enable_thinking): "
                    "the runner stops without analysis"
                )
            elif 400 <= status < 500 and status != 429:
                return self._error_record(sha, status, payload, latency_ms, attempts)
            else:
                failure = "HTTP " + str(status)
            if index < len(RETRY_WAITS_S):
                self.sleep(RETRY_WAITS_S[index])
                continue
            raise RunAborted(
                "the model call still fails after "
                + str(attempts)
                + " attempts: "
                + failure
            )
        raise RunAborted("the model call still fails after " + str(attempts) + " attempts")

    def _ok_record(
        self,
        sha: str,
        payload: Mapping[str, Any],
        latency_ms: int,
        attempts: int,
    ) -> Dict[str, Any]:
        model = payload.get("model")
        if not isinstance(model, str) or model != self.model_id:
            raise StopRunner(
                "the model endpoint answered with model "
                + repr(model)
                + " instead of "
                + self.model_id
                + ": the runner stops without analysis"
            )
        tokens = usage_tokens(payload.get("usage"))
        if tokens is None:
            self.ledger.mark_usage_missing_stop()
        prompt_tokens = tokens[0] if tokens is not None else None
        completion_tokens = tokens[1] if tokens is not None else None
        return {
            "request_sha256": sha,
            "status": 200,
            "kind": "ok",
            "error_code": None,
            "response_model": model,
            "finish_reason": _choice_bound(payload, "finish_reason"),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "usage_total": (
                prompt_tokens + completion_tokens if tokens is not None else None
            ),
            "usage_missing": tokens is None,
            "reply_text": _reply_text(payload),
            "latency_ms": latency_ms,
            "attempts": attempts,
        }

    def _error_record(
        self,
        sha: str,
        status: int,
        payload: Optional[Mapping[str, Any]],
        latency_ms: int,
        attempts: int,
    ) -> Dict[str, Any]:
        tokens = usage_tokens(
            payload.get("usage") if isinstance(payload, dict) else None
        )
        if tokens is None:
            self.ledger.mark_usage_missing_stop()
        prompt_tokens = tokens[0] if tokens is not None else None
        completion_tokens = tokens[1] if tokens is not None else None
        model = payload.get("model") if isinstance(payload, dict) else None
        return {
            "request_sha256": sha,
            "status": status,
            "kind": "error",
            "error_code": status,
            "response_model": model if isinstance(model, str) else "",
            "finish_reason": "",
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "usage_total": (
                prompt_tokens + completion_tokens if tokens is not None else None
            ),
            "usage_missing": tokens is None,
            "reply_text": "",
            "latency_ms": latency_ms,
            "attempts": attempts,
        }


__all__ = [
    "CostCapReached",
    "CostLedger",
    "ENV_KEY",
    "ENV_URL",
    "HttpTransport",
    "MODELS",
    "MODEL_ORDER",
    "ModelClient",
    "PRICE_KEYS",
    "RESERVE_TOKENS",
    "RETRY_WAITS_S",
    "RunAborted",
    "SPEND_CAP_CNY",
    "StopRunner",
    "TIMEOUT_S",
    "TOKEN_CAP",
    "Transport",
    "TransportError",
    "TransportReply",
    "UsageMissing",
    "WARN_SHARE",
    "check_model",
    "endpoint_url",
    "usage_tokens",
    "validate_price_table",
]
