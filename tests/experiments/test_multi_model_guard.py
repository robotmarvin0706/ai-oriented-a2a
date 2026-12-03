"""Tests for the experiment-5 thinking halt, guard and per-model client.

Covers ``docs/PREREG_MULTI_MODEL.md`` §4.3 (every request sends
``enable_thinking: false``; a rejected request or a reply containing thinking
content is a configuration error and a halt; no model is substituted), §13 (the
statuses that stop the runner, the infrastructure retries after 2, 4 and 8
seconds, the pinned response model) and §14 (no key and no URL in any message or
log line) for ``experiments/multi_model/guard.py``. Offline and fast: every
transport is a fake or a local ``http.server`` on ``127.0.0.1``; the key and the
URL are obviously fake values.
"""

from __future__ import annotations

import http.server
import json
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.llm_host import model as host_model  # noqa: E402
from experiments.multi_model import config  # noqa: E402
from experiments.multi_model.binding import bind_model  # noqa: E402
from experiments.multi_model.guard import (  # noqa: E402
    ConfigurationError,
    MultiModelClient,
    RejectionGuard,
    ThinkingContentHalt,
    environment_problem,
    thinking_evidence,
)
from experiments.multi_model.ledger import SharedLedger  # noqa: E402

UTC8 = timezone(timedelta(hours=8))
#: The fixed moment of the ledger clock: 2026-12-15 10:00 UTC+8, an off-peak hour.
FIXED_MOMENT = datetime(2026, 12, 15, 10, 0, tzinfo=UTC8)
#: Obviously fake values: never a real key, and a base URL no test contacts.
FAKE_KEY = "sk-test-not-a-real-key"
FAKE_URL = "http://127.0.0.1:9/v1"
#: Usage of one short answer: 1,000 prompt and 100 completion tokens.
USAGE = {"prompt_tokens": 1000, "completion_tokens": 100}
#: The three pinned ids, never all allowed in one message.
OTHER_IDS = (config.QWEN, config.DEEPSEEK)


def fixed_clock() -> datetime:
    """An injected clock that always reports the same moment (§14)."""
    return FIXED_MOMENT


# ---------------------------------------------------------------------------
# Fakes: transports returning ``TransportReply``, no network anywhere
# ---------------------------------------------------------------------------


class FakeTransport:
    """Answer from a list of replies; an exception item is raised, not returned.

    The last item is reused once the list runs out, so a test that expects one
    call cannot accidentally starve. ``calls`` holds every request body.
    """

    def __init__(self, answers: List[Any]) -> None:
        self.answers = list(answers)
        self.calls: List[bytes] = []
        self.model = ""
        self.url = ""
        self.key = ""

    def __call__(self, body: bytes) -> host_model.TransportReply:
        self.calls.append(body)
        item = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(item, BaseException):
            raise item
        return item


class PlainTransport:
    """A transport without ``model`` / ``url`` / ``key``, to check the passthrough."""

    def __init__(self, answers: List[Any]) -> None:
        self.inner = FakeTransport(answers)
        self.calls = self.inner.calls

    def __call__(self, body: bytes) -> host_model.TransportReply:
        return self.inner(body)


def reply(payload: Optional[Dict[str, Any]] = None, status: int = 200,
          error_text: str = "") -> host_model.TransportReply:
    return host_model.TransportReply(status=status, payload=payload, error_text=error_text)


def payload_for(model_id: str, content: str = "{}",
                usage: Optional[Dict[str, Any]] = None,
                message: Optional[Dict[str, Any]] = None,
                choice_extra: Optional[Dict[str, Any]] = None,
                top_extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A chat-completions reply body without thinking content unless asked for."""
    block: Dict[str, Any] = {"role": "assistant", "content": content}
    if message:
        block.update(message)
    choice: Dict[str, Any] = {
        "index": 0,
        "message": block,
        "finish_reason": "stop",
    }
    if choice_extra:
        choice.update(choice_extra)
    payload: Dict[str, Any] = {
        "model": model_id,
        "choices": [choice],
        "usage": dict(USAGE) if usage is None else usage,
    }
    if top_extra:
        payload.update(top_extra)
    return payload


def make_client(model_id: str, answers: List[Any],
                ledger: Optional[SharedLedger] = None,
                sleep: Optional[Callable[[float], None]] = None,
                transport: Any = None) -> Tuple[MultiModelClient, Any, List[float]]:
    """A client over a fake transport, with a ledger and a recording ``sleep``."""
    shared = ledger if ledger is not None else SharedLedger(clock=fixed_clock)
    waits: List[float] = []
    fake = transport if transport is not None else FakeTransport(answers)
    client = MultiModelClient(
        model_id,
        fake,
        ledger=shared,
        sleep=waits.append if sleep is None else sleep,
        clock=lambda: FIXED_MOMENT,
    )
    return client, fake, waits


def body_of(model_id: str) -> bytes:
    """The request bytes built while the experiment-4 constants are bound (§4.3)."""
    with bind_model(model_id):
        return host_model.request_body("block A")


# ---------------------------------------------------------------------------
# §4.3: glm-5.3 also sends enable_thinking: false
# ---------------------------------------------------------------------------


def test_glm_request_bytes_disable_thinking_and_name_the_pinned_model():
    client, fake, _ = make_client(config.GLM, [reply(payload_for(config.GLM))])
    with bind_model(config.GLM):
        record = client.call(host_model.request_body("block A"))
    assert record["kind"] == "ok"
    assert len(fake.calls) == 1
    body = fake.calls[0]
    assert b'"enable_thinking":false' in body
    assert b'"model":"glm-5.3"' in body
    assert json.loads(body.decode("utf-8"))["enable_thinking"] is False


# ---------------------------------------------------------------------------
# §4.3, §13: a reply with thinking content is a configuration error and a halt
# ---------------------------------------------------------------------------

#: (label, payload builder) pairs: each reply carries thinking content once.
HALTING_PAYLOADS: List[Tuple[str, Callable[[], Dict[str, Any]]]] = [
    (
        "reasoning_content",
        lambda: payload_for(config.GLM, message={"reasoning_content": "I think so"}),
    ),
    (
        "reasoning",
        lambda: payload_for(config.GLM, message={"reasoning": "a chain"}),
    ),
    (
        "choice_thinking",
        lambda: payload_for(config.GLM, choice_extra={"thinking": True}),
    ),
    (
        "completion_tokens_details",
        lambda: payload_for(config.GLM, usage={
            "prompt_tokens": 1000,
            "completion_tokens": 100,
            "completion_tokens_details": {"reasoning_tokens": 5},
        }),
    ),
    (
        "flat_reasoning_tokens",
        lambda: payload_for(config.GLM, usage={
            "prompt_tokens": 1000,
            "completion_tokens": 100,
            "reasoning_tokens": 3,
        }),
    ),
    (
        "think_tag",
        lambda: payload_for(config.GLM, content="<think>x</think>{}"),
    ),
]


@pytest.mark.parametrize("label,builder", HALTING_PAYLOADS, ids=[p[0] for p in HALTING_PAYLOADS])
def test_thinking_content_halts_after_one_attempt(label: str, builder: Callable[[], Any]):
    ledger = SharedLedger(clock=fixed_clock)
    client, fake, waits = make_client(config.GLM, [reply(builder())], ledger=ledger)
    with bind_model(config.GLM):
        with pytest.raises(ThinkingContentHalt) as caught:
            client.call(host_model.request_body("block A"))
    assert isinstance(caught.value, host_model.StopRunner)
    assert isinstance(caught.value, ConfigurationError)
    # No retry: a configuration error is not infrastructure (§13).
    assert len(fake.calls) == 1
    assert waits == []
    # The attempt was billed to the shared cap before the halt (§13).
    assert ledger.per_model[config.GLM]["http_attempts"] == 1
    assert ledger.per_model[config.GLM]["prompt_tokens"] == 1000
    assert ledger.spend_cny > 0
    message = str(caught.value)
    assert config.GLM in message
    for other in OTHER_IDS:
        assert other not in message
    # The evidence is a field path, never the content itself (§14).
    assert "I think so" not in message
    assert "a chain" not in message
    assert "<think>" not in message


@pytest.mark.parametrize(
    "message,usage",
    [
        ({"reasoning_content": ""}, None),
        ({"reasoning_content": None}, None),
        ({"reasoning_content": "   "}, None),
        ({}, {"prompt_tokens": 1000, "completion_tokens": 100, "reasoning_tokens": 0}),
    ],
)
def test_empty_thinking_fields_do_not_halt(message: Dict[str, Any],
                                          usage: Optional[Dict[str, Any]]):
    payload = payload_for(config.GLM, message=message, usage=usage)
    client, fake, _ = make_client(config.GLM, [reply(payload)])
    with bind_model(config.GLM):
        record = client.call(host_model.request_body("block A"))
    assert record["kind"] == "ok"
    assert record["response_model"] == config.GLM
    assert len(fake.calls) == 1


def test_thinking_evidence_names_the_field_only():
    assert thinking_evidence(payload_for(config.GLM)) is None
    assert thinking_evidence({"model": config.GLM, "choices": []}) is None
    assert thinking_evidence(None) is None
    assert thinking_evidence({"choices": [
        {"message": {"reasoning_content": "hidden"}}
    ]}) == "choices[0].message.reasoning_content"
    assert thinking_evidence({"choices": [
        {"delta": {"reasoning_content": "hidden"}}
    ]}) == "choices[0].delta.reasoning_content"
    assert thinking_evidence({"usage": {
        "completion_tokens_details": {"reasoning_tokens": 7}
    }}) == "usage.completion_tokens_details.reasoning_tokens"
    assert thinking_evidence({"usage": {"reasoning_tokens": 0}}) is None
    assert thinking_evidence({"reasoning": {"note": "text"}}) == "reasoning"
    assert thinking_evidence({"choices": [
        {"message": {"content": "a <think>b"}}
    ]}) == "choices[0].message.content"


# ---------------------------------------------------------------------------
# §4.3, §13: a rejected fixed request field is a configuration error
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status,error_text",
    [
        (400, "enable_thinking must be true"),
        (422, "thinking mode cannot be disabled"),
        (400, "temperature 0 not supported"),
    ],
)
def test_a_rejected_fixed_field_stops_the_runner(status: int, error_text: str):
    client, fake, waits = make_client(config.GLM, [reply(None, status, error_text)])
    with bind_model(config.GLM):
        with pytest.raises(ConfigurationError) as caught:
            client.call(host_model.request_body("block A"))
    assert isinstance(caught.value, host_model.StopRunner)
    assert len(fake.calls) == 1
    assert waits == []
    message = str(caught.value)
    # The message names the model and the rule, never the endpoint's own text.
    assert config.GLM in message
    assert error_text not in message
    assert "4.3" in message and "13" in message
    for other in OTHER_IDS:
        assert other not in message


def test_a_non_fatal_4xx_stays_an_error_record():
    client, fake, waits = make_client(config.GLM, [reply(None, 400, "malformed block")])
    with bind_model(config.GLM):
        record = client.call(host_model.request_body("block A"))
    assert record["kind"] == "derive_error"
    assert record["error_code"] == 400
    assert record["attempts"] == 1
    assert len(fake.calls) == 1
    assert waits == []


@pytest.mark.parametrize("status", [401, 403, 404])
def test_auth_and_missing_route_stop_the_runner(status: int):
    client, fake, waits = make_client(config.GLM, [reply(None, status, "unauthorized")])
    with bind_model(config.GLM):
        with pytest.raises(host_model.StopRunner) as caught:
            client.call(host_model.request_body("block A"))
    assert not isinstance(caught.value, ThinkingContentHalt)
    assert len(fake.calls) == 1
    assert waits == []


# ---------------------------------------------------------------------------
# §4.3, §13: the response model must be the pinned id, never an alias
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model_id,alias",
    [(config.QWEN, "qwen-plus"), (config.GLM, "glm-5"), (config.DEEPSEEK, "deepseek-chat")],
)
def test_a_response_model_alias_stops_the_runner(model_id: str, alias: str):
    client, fake, waits = make_client(model_id, [reply(payload_for(alias))])
    with bind_model(model_id):
        with pytest.raises(ConfigurationError) as caught:
            client.call(host_model.request_body("block A"))
    assert isinstance(caught.value, host_model.StopRunner)
    assert len(fake.calls) == 1
    assert waits == []
    message = str(caught.value)
    assert model_id in message
    assert "pinned" in message


# ---------------------------------------------------------------------------
# §13: infrastructure is retried after 2, 4 and 8 seconds, then RunAborted
# ---------------------------------------------------------------------------


def test_the_retry_ladder_is_the_experiment4_one():
    answers = [
        reply(None, 429, "slow down"),
        reply(None, 500, "server error"),
        host_model.TransportError("network error or timeout"),
        reply(payload_for(config.GLM)),
    ]
    client, fake, waits = make_client(config.GLM, answers)
    with bind_model(config.GLM):
        record = client.call(host_model.request_body("block A"))
    assert record["kind"] == "ok"
    assert record["attempts"] == 4
    assert waits == [2, 4, 8]
    assert len(fake.calls) == 4


def test_four_failures_abort_the_run():
    answers = [host_model.TransportError("network error or timeout")] * 4
    client, fake, waits = make_client(config.GLM, answers)
    with bind_model(config.GLM):
        with pytest.raises(host_model.RunAborted):
            client.call(host_model.request_body("block A"))
    assert waits == [2, 4, 8]
    assert len(fake.calls) == 4


# ---------------------------------------------------------------------------
# §4.3: the client refuses to run unbound from its own model
# ---------------------------------------------------------------------------


def test_calling_outside_the_binding_raises_before_the_transport():
    client, fake, _ = make_client(config.DEEPSEEK, [reply(payload_for(config.DEEPSEEK))])
    with pytest.raises(RuntimeError):
        client.call(body_of(config.DEEPSEEK))
    assert fake.calls == []


def test_calling_under_another_binding_raises_before_the_transport():
    client, fake, _ = make_client(config.DEEPSEEK, [reply(payload_for(config.DEEPSEEK))])
    with bind_model(config.QWEN):
        with pytest.raises(RuntimeError):
            client.call(body_of(config.QWEN))
    assert fake.calls == []


def test_an_unknown_model_is_refused_at_construction():
    with pytest.raises(ValueError):
        MultiModelClient("qwen-plus", FakeTransport([reply(payload_for(config.QWEN))]))


def test_the_guard_passes_the_inner_attributes_through_only_when_present():
    inner = FakeTransport([reply(payload_for(config.GLM))])
    inner.model, inner.url, inner.key = config.GLM, FAKE_URL, FAKE_KEY
    guard = RejectionGuard(inner, config.GLM)
    assert guard.model == config.GLM
    assert guard.url == FAKE_URL
    assert guard.key == FAKE_KEY
    plain = RejectionGuard(PlainTransport([reply(payload_for(config.GLM))]), config.GLM)
    assert not hasattr(plain, "key")
    assert not hasattr(plain, "url")


def test_the_client_tells_the_ledger_which_model_runs():
    ledger = SharedLedger(clock=fixed_clock)
    make_client(config.GLM, [reply(payload_for(config.GLM))], ledger=ledger)
    assert ledger.current_model == config.GLM


# ---------------------------------------------------------------------------
# The real HttpTransport against a local server (§4.3, §13, §14)
# ---------------------------------------------------------------------------


class _Handler(http.server.BaseHTTPRequestHandler):
    """Answer from ``server.queue`` of ``(status, body_text)`` and record requests."""

    protocol_version = "HTTP/1.0"

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        self.server.seen.append(  # type: ignore[attr-defined]
            {
                "path": self.path,
                "body": body,
                "authorization": self.headers.get("Authorization"),
            }
        )
        queue = self.server.queue  # type: ignore[attr-defined]
        status, text = queue.pop(0) if len(queue) > 1 else queue[0]
        data = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:  # keep the test output quiet
        return None


@pytest.fixture
def local_server():
    """Start one local server per call of the factory; stop them all afterwards."""
    started: List[Tuple[http.server.HTTPServer, threading.Thread]] = []

    def start(answers: List[Tuple[int, str]]) -> http.server.HTTPServer:
        server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        server.queue = list(answers)  # type: ignore[attr-defined]
        server.seen = []  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        started.append((server, thread))
        return server

    yield start

    for server, thread in started:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def base_url_of(server: http.server.HTTPServer) -> str:
    return "http://127.0.0.1:" + str(server.server_address[1]) + "/v1"


def env_for(url: str, model_id: str, key: str = FAKE_KEY) -> Dict[str, str]:
    return {host_model.ENV_URL: url, host_model.ENV_MODEL: model_id, host_model.ENV_KEY: key}


def assert_no_secret(message: str, url: str) -> None:
    """§14: a message leaving the runner names neither the key nor the URL."""
    assert FAKE_KEY not in message
    assert url not in message
    assert "127.0.0.1" not in message


def test_http_transport_refuses_a_foreign_model_before_contacting_the_server(local_server):
    server = local_server([(200, json.dumps(payload_for(config.DEEPSEEK)))])
    url = base_url_of(server)
    transport = host_model.HttpTransport(env=env_for(url, config.QWEN))
    client, _, waits = make_client(config.DEEPSEEK, [], transport=transport)
    with bind_model(config.DEEPSEEK):
        with pytest.raises(host_model.StopRunner) as caught:
            client.call(host_model.request_body("block A"))
    assert not isinstance(caught.value, ThinkingContentHalt)
    assert server.seen == []
    assert waits == []
    assert_no_secret(str(caught.value), url)


def test_http_403_echoing_the_key_stops_the_runner_without_the_key(local_server):
    echoed = json.dumps({"error": {"message": "invalid api key " + FAKE_KEY}})
    server = local_server([(403, echoed)])
    url = base_url_of(server)
    transport = host_model.HttpTransport(env=env_for(url, config.GLM))
    client, _, waits = make_client(config.GLM, [], transport=transport)
    with bind_model(config.GLM):
        with pytest.raises(host_model.StopRunner) as caught:
            client.call(host_model.request_body("block A"))
    assert not isinstance(caught.value, ThinkingContentHalt)
    assert len(server.seen) == 1
    assert waits == []
    assert_no_secret(str(caught.value), url)


def test_http_reasoning_content_halts_without_the_key_or_the_url(local_server):
    body = json.dumps(payload_for(config.GLM, message={"reasoning_content": "hidden chain"}))
    server = local_server([(200, body)])
    url = base_url_of(server)
    transport = host_model.HttpTransport(env=env_for(url, config.GLM))
    client, _, waits = make_client(config.GLM, [], transport=transport)
    with bind_model(config.GLM):
        with pytest.raises(ThinkingContentHalt) as caught:
            client.call(host_model.request_body("block A"))
    assert len(server.seen) == 1
    assert waits == []
    message = str(caught.value)
    assert config.GLM in message
    assert "hidden chain" not in message
    assert_no_secret(message, url)


# ---------------------------------------------------------------------------
# §4.3, §14: the environment must run the pinned model
# ---------------------------------------------------------------------------


def test_environment_problem_is_empty_when_everything_matches():
    env = env_for(FAKE_URL, config.GLM)
    assert environment_problem(config.GLM, env=env) == ""
    # A surrounding space in the model variable is stripped before comparing.
    env[host_model.ENV_MODEL] = "  " + config.GLM + " "
    assert environment_problem(config.GLM, env=env) == ""


def test_environment_problem_names_a_missing_key_without_any_value():
    env = {host_model.ENV_MODEL: config.GLM, host_model.ENV_URL: FAKE_URL}
    message = environment_problem(config.GLM, env=env)
    assert message
    assert host_model.ENV_KEY in message
    assert config.GLM in message
    assert FAKE_URL not in message


def test_environment_problem_names_an_empty_url_without_any_value():
    env = {host_model.ENV_MODEL: config.GLM, host_model.ENV_URL: "   ",
           host_model.ENV_KEY: FAKE_KEY}
    message = environment_problem(config.GLM, env=env)
    assert message
    assert host_model.ENV_URL in message
    assert FAKE_KEY not in message


def test_environment_problem_names_a_mismatched_model_without_any_value():
    env = env_for(FAKE_URL, "qwen-plus")
    message = environment_problem(config.GLM, env=env)
    assert message
    assert host_model.ENV_MODEL in message
    assert config.GLM in message
    assert "qwen-plus" not in message
    assert FAKE_URL not in message
    assert FAKE_KEY not in message
