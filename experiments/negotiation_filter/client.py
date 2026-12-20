"""Request bytes, pinned-model client, and recording client (prereg §8.1, §8.4).

This module does **not** use `experiments.llm_host.model.LLMClient` for live or
offline calls: that client's `_ok_record` accepts only the llm_host MODEL_ID
(`qwen-plus-2025-12-01`). `NegFilterModelClient` checks the response `model`
against the pinned id of the current run (qwen or deepseek).

`NegFilterHttpTransport` is the live HTTP path for either pinned model. It
reuses the same env names as llm_host (`A2A_LH_LLM_URL`, `A2A_LH_LLM_KEY`) and,
when `A2A_LH_LLM_MODEL` is set, requires it to equal the expected model for
this client. It does not hard-code qwen. Offline tests never call it.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional

from experiments.llm_host.model import (
    RETRY_WAITS_S,
    TIMEOUT_S,
    RunAborted,
    StopRunner,
    TransportError,
    TransportReply,
    called_at_text,
    default_clock,
    usage_tokens,
)

from ai_oriented_a2a.recovery import parse_recovery_params

from .cost import CostLedger
from .judge import parse_judge_reply
from .prompts import JUDGE_SYSTEM_PROMPT, STRATEGY_SYSTEM_PROMPT


def parse_strategy_reply(text):
    """Parameter dictionary of one strategy reply (prereg section 8.1)."""
    if not isinstance(text, str):
        return {}
    stripped = text.strip()
    if not stripped:
        return {}
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    params, _ = parse_recovery_params({"recovery_policy": parsed})
    return params

TEMPERATURE = 0
MAX_TOKENS = 256
STREAM = False
ENABLE_THINKING = False

ROLE_STRATEGY = "strategy"
ROLE_JUDGE = "judge"

ENV_URL = "A2A_LH_LLM_URL"
ENV_KEY = "A2A_LH_LLM_KEY"
ENV_MODEL = "A2A_LH_LLM_MODEL"


def build_request_body(model: str, system: str, user: str) -> bytes:
    """Exact request bytes: frozen fields, sorted keys, no seed (prereg §8.1)."""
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


def _reply_text(payload: Optional[Dict[str, Any]]) -> str:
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


def _finish_reason(payload: Optional[Dict[str, Any]]) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    reason = choices[0].get("finish_reason")
    return reason if isinstance(reason, str) else ""


class NegFilterHttpTransport:
    """Live OpenAI-compatible transport for one pinned model id."""

    def __init__(self, expected_model: str, env: Optional[Dict[str, str]] = None) -> None:
        env_map = dict(os.environ if env is None else env)
        self.expected_model = str(expected_model)
        self.url = str(env_map.get(ENV_URL, "")).rstrip("/")
        self.key = str(env_map.get(ENV_KEY, ""))
        configured = str(env_map.get(ENV_MODEL, "")).strip()
        if configured and configured != self.expected_model:
            raise StopRunner(
                ENV_MODEL
                + " is "
                + configured
                + " but this client expects "
                + self.expected_model
            )
        if self.url and not self.url.endswith("/chat/completions"):
            self.url = self.url + "/chat/completions"

    def available(self) -> bool:
        return bool(self.url and self.key)

    def __call__(self, body: bytes) -> TransportReply:
        if not self.available():
            raise TransportError(ENV_URL + "/" + ENV_KEY + " not configured")
        request = urllib.request.Request(
            self.url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as resp:
                raw = resp.read().decode("utf-8")
                status = int(resp.status)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            return TransportReply(status=int(exc.code), payload=None, error_text=err_body[:500])
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError(str(exc)) from exc
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = None
        return TransportReply(
            status=status,
            payload=payload if isinstance(payload, dict) else None,
            error_text="",
        )


class NegFilterModelClient:
    """Retries and records one call; response model must equal expected_model."""

    def __init__(
        self,
        expected_model: str,
        transport: Any,
        ledger: Optional[CostLedger] = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Any = None,
    ) -> None:
        self.expected_model = str(expected_model)
        self.transport = transport
        self.ledger = ledger if ledger is not None else CostLedger()
        self.sleep = sleep
        self.clock = clock if clock is not None else default_clock

    def call(self, body: bytes) -> Dict[str, Any]:
        sha = request_sha256(body)
        attempts = 0
        failure = ""
        for index in range(1 + len(RETRY_WAITS_S)):
            attempts = index + 1
            failure = ""
            self.ledger.check_before_call(model=self.expected_model)
            started = time.monotonic()
            reply: Optional[TransportReply] = None
            try:
                reply = self.transport(body)
            except TransportError:
                failure = "network error or timeout"
            latency_ms = int(round((time.monotonic() - started) * 1000))
            called_at = called_at_text(self.clock)
            payload = reply.payload if (reply is not None and isinstance(reply.payload, dict)) else None
            usage = payload.get("usage") if payload is not None else None
            self.ledger.record_attempt(usage if isinstance(usage, dict) else None, model=self.expected_model)
            status = int(reply.status) if reply is not None else 0
            error_text = reply.error_text if reply is not None else ""
            if failure:
                pass
            elif status == 200:
                if payload is None:
                    failure = "the response body is not a JSON object"
                else:
                    record = self._ok_record(sha, payload, latency_ms, attempts, called_at)
                    self.ledger.record_call_ok()
                    return record
            elif status in (401, 403, 404):
                raise StopRunner(
                    "HTTP " + str(status) + " from the model endpoint: the runner stops"
                )
            elif status == 400 and (
                "temperature" in error_text.lower() or "enable_thinking" in error_text.lower()
            ):
                raise StopRunner(
                    "HTTP 400 names a fixed request field (temperature or enable_thinking)"
                )
            elif 400 <= status < 500 and status != 429:
                return self._error_record(sha, status, payload, usage, latency_ms, attempts, called_at)
            else:
                failure = "HTTP " + str(status)
            if index < len(RETRY_WAITS_S):
                self.sleep(RETRY_WAITS_S[index])
                continue
            raise RunAborted(
                "the model call still fails after " + str(attempts) + " attempts: " + failure
            )
        raise RunAborted("unreachable")

    def _ok_record(
        self,
        sha: str,
        payload: Dict[str, Any],
        latency_ms: int,
        attempts: int,
        called_at: Optional[str],
    ) -> Dict[str, Any]:
        model = payload.get("model")
        if not isinstance(model, str) or model != self.expected_model:
            raise StopRunner(
                "response model "
                + repr(model)
                + " is not the pinned id "
                + self.expected_model
            )
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        tokens = usage_tokens(usage)
        prompt_tokens, completion_tokens = tokens if tokens is not None else (0, 0)
        record: Dict[str, Any] = {
            "request_sha256": sha,
            "status": 200,
            "kind": "ok",
            "response_model": model,
            "finish_reason": _finish_reason(payload),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "usage_total": prompt_tokens + completion_tokens,
            "usage_missing": tokens is None,
            "reply_text": _reply_text(payload),
            "latency_ms": latency_ms,
            "attempts": attempts,
        }
        if called_at is not None:
            record["called_at"] = called_at
        return record

    def _error_record(
        self,
        sha: str,
        status: int,
        payload: Optional[Dict[str, Any]],
        usage: Any,
        latency_ms: int,
        attempts: int,
        called_at: Optional[str],
    ) -> Dict[str, Any]:
        tokens = usage_tokens(usage if isinstance(usage, dict) else None)
        prompt_tokens, completion_tokens = tokens if tokens is not None else (0, 0)
        model = payload.get("model") if isinstance(payload, dict) else None
        record = {
            "request_sha256": sha,
            "status": status,
            "kind": "derive_error",
            "response_model": model if isinstance(model, str) else "",
            "finish_reason": "",
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "usage_total": prompt_tokens + completion_tokens,
            "usage_missing": tokens is None,
            "reply_text": "",
            "latency_ms": latency_ms,
            "attempts": attempts,
        }
        if called_at is not None:
            record["called_at"] = called_at
        return record


class RecordingClient:
    """Per-run reuse cache and §8.4 case fields on top of NegFilterModelClient."""

    def __init__(
        self,
        model: str,
        llm_client: Optional[NegFilterModelClient] = None,
        ledger: Optional[CostLedger] = None,
        transport: Any = None,
        sleep: Any = None,
    ) -> None:
        self.model = model
        self.ledger = ledger if ledger is not None else CostLedger()
        if llm_client is None:
            if transport is None:
                raise ValueError("RecordingClient needs a NegFilterModelClient or a transport")
            kwargs: Dict[str, Any] = {"ledger": self.ledger}
            if sleep is not None:
                kwargs["sleep"] = sleep
            llm_client = NegFilterModelClient(model, transport, **kwargs)
        self.llm_client = llm_client
        self.cache: Dict[str, Dict[str, Any]] = {}
        self.records: list = []
        self.scope: Optional[tuple] = None

    def reset_scope(self, seed: Any = None, starting_state: Optional[str] = None) -> None:
        self.scope = (self.model, seed, starting_state)
        self.cache = {}

    def call_strategy(self, user: str, **fields: Any) -> Dict[str, Any]:
        return self._call(ROLE_STRATEGY, STRATEGY_SYSTEM_PROMPT, user, fields)

    def call_judge(self, user: str, **fields: Any) -> Dict[str, Any]:
        return self._call(ROLE_JUDGE, JUDGE_SYSTEM_PROMPT, user, fields)

    def _call(
        self, role: str, system: str, user: str, fields: Dict[str, Any]
    ) -> Dict[str, Any]:
        body = build_request_body(self.model, system, user)
        sha = request_sha256(body)
        cached = self.cache.get(sha)
        if cached is not None:
            record = dict(cached)
            record["reused"] = True
            record["role"] = role
            record.update(fields)
            self._ensure_section84(record, role, fields)
            self.ledger.record_attempt(
                {
                    "prompt_tokens": int(record.get("prompt_tokens") or 0),
                    "completion_tokens": int(record.get("completion_tokens") or 0),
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
        self._ensure_section84(record, role, fields)
        self.cache[sha] = dict(record)
        self.records.append(record)
        return record

    def _ensure_section84(self, record: Dict[str, Any], role: str, fields: Dict[str, Any]) -> None:
        record.setdefault("model", self.model)
        record["role"] = role
        for key in ("seed", "case_index", "starting_state", "arm", "packet_id", "proposal_id"):
            if key in fields:
                record[key] = fields[key]
            else:
                record.setdefault(key, None)
        record.setdefault("request_sha256", record.get("request_sha256"))
        record.setdefault("response_model", record.get("response_model", ""))
        record.setdefault("prompt_tokens", record.get("prompt_tokens", 0))
        record.setdefault("completion_tokens", record.get("completion_tokens", 0))
        record.setdefault("finish_reason", record.get("finish_reason", ""))
        record.setdefault("reply_text", record.get("reply_text", ""))
        if "parsed_result" not in record or record.get("parsed_result") is None:
            text = record.get("reply_text") or ""
            if role == ROLE_STRATEGY:
                record["parsed_result"] = parse_strategy_reply(text)
            else:
                record["parsed_result"] = parse_judge_reply(text)


__all__ = [
    "ENABLE_THINKING",
    "ENV_KEY",
    "ENV_MODEL",
    "ENV_URL",
    "MAX_TOKENS",
    "NegFilterHttpTransport",
    "NegFilterModelClient",
    "ROLE_JUDGE",
    "ROLE_STRATEGY",
    "RecordingClient",
    "STREAM",
    "TEMPERATURE",
    "build_request_body",
    "request_sha256",
]
