"""Frozen request fields and per-scope reply reuse."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "experiments"))

from experiments.negotiation_filter.client import build_request_body  # noqa: E402
from negotiation_filter_fakes import (  # noqa: E402
    DISTILLED_PARAMS,
    FakeTransport,
    MODEL_ID,
    client_of,
    params_reply,
)


def test_build_request_body_frozen_fields() -> None:
    body = build_request_body(MODEL_ID, "sys", "usr")
    payload = json.loads(body.decode("utf-8"))
    assert payload["temperature"] == 0
    assert payload["enable_thinking"] is False
    assert payload["max_tokens"] == 256
    assert payload["stream"] is False
    assert "seed" not in payload


def test_reuse_within_scope_only() -> None:
    transport = FakeTransport(queue=[params_reply(DISTILLED_PARAMS), params_reply(DISTILLED_PARAMS)])
    client = client_of(transport)
    client.reset_scope(seed=2003, starting_state="naive_host")
    first = client.call_strategy("block-a", arm="D", case_index=0)
    second = client.call_strategy("block-a", arm="G", case_index=0)
    assert first["reused"] is False
    assert second["reused"] is True
    assert len(transport.bodies) == 1
    client.reset_scope(seed=2003, starting_state="working_host")
    third = client.call_strategy("block-a", arm="D", case_index=0)
    assert third["reused"] is False
    assert len(transport.bodies) == 2
