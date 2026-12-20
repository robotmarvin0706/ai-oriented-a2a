"""Pinned-model client, reuse, and section 8.4 fields."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "experiments"))

from experiments.llm_host import model as lm  # noqa: E402
from experiments.llm_host.model import StopRunner  # noqa: E402
from experiments.negotiation_filter.client import (  # noqa: E402
    NegFilterModelClient,
    RecordingClient,
    build_request_body,
)
from experiments.negotiation_filter.cost import (  # noqa: E402
    CostLedger,
    configure_published_prices,
)
from negotiation_filter_fakes import (  # noqa: E402
    DISTILLED_PARAMS,
    FakeTransport,
    MODEL_ID,
    client_of,
    params_reply,
)

DEEPSEEK = "deepseek-v4.1-flash"
QWEN = "qwen-plus-2025-12-01"

REQUIRED = {
    "model",
    "role",
    "seed",
    "case_index",
    "starting_state",
    "arm",
    "request_sha256",
    "response_model",
    "prompt_tokens",
    "completion_tokens",
    "finish_reason",
    "reply_text",
    "parsed_result",
}


class _ModelTransport:
    def __init__(self, response_model: str) -> None:
        self.response_model = response_model
        self.bodies = []

    def __call__(self, body: bytes) -> lm.TransportReply:
        self.bodies.append(body)
        return lm.TransportReply(
            status=200,
            payload={
                "model": self.response_model,
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
            error_text="",
        )


def test_build_request_body_frozen_fields() -> None:
    body = build_request_body(QWEN, "sys", "usr")
    payload = json.loads(body.decode("utf-8"))
    assert payload["temperature"] == 0
    assert payload["enable_thinking"] is False
    assert payload["max_tokens"] == 256
    assert payload["stream"] is False
    assert "seed" not in payload


def test_deepseek_matching_response_accepted() -> None:
    ledger = CostLedger()
    configure_published_prices(ledger)
    client = NegFilterModelClient(DEEPSEEK, _ModelTransport(DEEPSEEK), ledger=ledger)
    rec = client.call(build_request_body(DEEPSEEK, "sys", "usr"))
    assert rec["response_model"] == DEEPSEEK


def test_model_mismatch_stops() -> None:
    ledger = CostLedger()
    configure_published_prices(ledger)
    client = NegFilterModelClient(DEEPSEEK, _ModelTransport(QWEN), ledger=ledger)
    with pytest.raises(StopRunner):
        client.call(build_request_body(DEEPSEEK, "sys", "usr"))


def test_section84_fields_on_strategy_record() -> None:
    ledger = CostLedger()
    configure_published_prices(ledger)
    tr = FakeTransport(queue=[params_reply(DISTILLED_PARAMS), params_reply(DISTILLED_PARAMS)])
    client = RecordingClient(QWEN, transport=tr, ledger=ledger, sleep=lambda _s: None)
    client.reset_scope(seed=2003, starting_state="naive_host")
    rec = client.call_strategy(
        "block-a",
        seed=2003,
        case_index=0,
        starting_state="naive_host",
        arm="D",
        packet_id="pkt-nf-aaaaaaaaaaaaaaaa",
        proposal_id=None,
    )
    missing = [k for k in REQUIRED if k not in rec]
    assert not missing, (missing, sorted(rec.keys()))
    second = client.call_strategy(
        "block-a",
        seed=2003,
        case_index=0,
        starting_state="naive_host",
        arm="G",
        packet_id="pkt-nf-aaaaaaaaaaaaaaaa",
        proposal_id=None,
    )
    assert second["reused"] is True
