"""Tests for the single shared CNY 100.00 ledger of experiment 5.

Covers ``docs/PREREG_MULTI_MODEL.md`` §7 (failed attempts with usage are charged
to the cap only) and §13 (one ledger and one CNY 100.00 total cap for all three
models, the 1,000-token reserve at the current model's output price, the 75%
warning, the peak/off-peak price of deepseek, no resume after a stop and no
per-model caps), plus the duck-typed use of the ledger by the unchanged
experiment-4 client ``experiments.llm_host.model.LLMClient``. Offline and fast:
no network, no API key.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.llm_host import model as host_model  # noqa: E402
from experiments.multi_model import config  # noqa: E402
from experiments.multi_model.binding import bind_model  # noqa: E402
from experiments.multi_model.ledger import NullSharedLedger, SharedLedger  # noqa: E402

UTC8 = timezone(timedelta(hours=8))

#: The logger every message of the package goes through.
LOGGER_NAME = "experiments.multi_model"

#: Usage of one short answer: 1,000 prompt and 100 completion tokens.
USAGE = {"prompt_tokens": 1000, "completion_tokens": 100}


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 15, hour, minute, tzinfo=UTC8)


class _Clock:
    """An injectable clock: an aware datetime the test can move."""

    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _ledger(tmp_path: Path, name: str, moment: datetime) -> SharedLedger:
    return SharedLedger(tmp_path / name, clock=_Clock(moment))


# ---------------------------------------------------------------------------
# §13: charging per attempt, per model and per call time
# ---------------------------------------------------------------------------


def test_qwen_usage_is_charged_and_counted_for_the_total_and_the_model(tmp_path):
    when = _at(10)
    ledger = _ledger(tmp_path, "shared.json", when)
    ledger.set_model(config.QWEN)
    ledger.check_before_call()
    ledger.record_attempt(USAGE)
    ledger.record_call_ok()
    expected = config.spend_cny(config.QWEN, 1000, 100, when)
    assert ledger.spend_cny == pytest.approx(expected, abs=1e-6)
    assert ledger.prompt_tokens == 1000
    assert ledger.completion_tokens == 100
    assert ledger.tokens_total == 1100
    assert ledger.http_attempts == 1
    assert ledger.calls_ok == 1
    assert ledger.usage_missing == 0
    qwen = ledger.per_model[config.QWEN]
    assert qwen["prompt_tokens"] == 1000
    assert qwen["completion_tokens"] == 100
    assert qwen["http_attempts"] == 1
    assert qwen["calls_ok"] == 1
    assert qwen["usage_missing"] == 0
    assert qwen["spend_cny"] == pytest.approx(expected, abs=1e-6)
    # Every other model is still at zero.
    for model_id in (config.DEEPSEEK, config.GLM):
        assert ledger.per_model[model_id]["spend_cny"] == 0.0
        assert ledger.per_model[model_id]["http_attempts"] == 0


def test_deepseek_is_charged_at_the_rate_of_the_call_time(tmp_path):
    peak = _ledger(tmp_path, "peak.json", _at(10))
    peak.set_model(config.DEEPSEEK)
    peak.record_attempt(USAGE)
    off_peak = _ledger(tmp_path, "off.json", _at(23))
    off_peak.set_model(config.DEEPSEEK)
    off_peak.record_attempt(USAGE)
    assert peak.spend_cny == pytest.approx(
        config.spend_cny(config.DEEPSEEK, 1000, 100, _at(10)), abs=1e-6
    )
    assert off_peak.spend_cny == pytest.approx(
        config.spend_cny(config.DEEPSEEK, 1000, 100, _at(23)), abs=1e-6
    )
    # The peak pair of §13 is twice the off-peak output price.
    assert peak.spend_cny > off_peak.spend_cny
    assert peak.per_model[config.DEEPSEEK]["spend_cny"] == pytest.approx(
        2 * off_peak.per_model[config.DEEPSEEK]["spend_cny"], rel=1e-9
    )


def test_missing_usage_counts_an_attempt_without_spend(tmp_path):
    ledger = _ledger(tmp_path, "shared.json", _at(10))
    ledger.set_model(config.QWEN)
    ledger.record_attempt(None)
    assert ledger.http_attempts == 1
    assert ledger.usage_missing == 1
    assert ledger.spend_cny == 0.0
    assert ledger.per_model[config.QWEN]["usage_missing"] == 1
    assert ledger.per_model[config.QWEN]["spend_cny"] == 0.0


def test_counting_without_a_current_model_raises(tmp_path):
    ledger = _ledger(tmp_path, "shared.json", _at(10))
    assert ledger.current_model is None
    with pytest.raises(RuntimeError):
        ledger.check_before_call()
    with pytest.raises(RuntimeError):
        ledger.record_attempt(USAGE)
    with pytest.raises(ValueError):
        ledger.set_model("qwen-plus")


# ---------------------------------------------------------------------------
# §13 item 1: the reserve, priced at the current model's output rate
# ---------------------------------------------------------------------------


def test_the_reserve_uses_the_current_models_output_price(tmp_path):
    path = tmp_path / "shared.json"
    when = _at(10)
    ledger = _ledger(tmp_path, "shared.json", when)
    ledger.set_model(config.QWEN)
    # Spend plus the qwen reserve is exactly the cap: equality is allowed.
    ledger.unrounded_spend = config.CAP_CNY - config.reserve_cny(config.QWEN, when)
    ledger.check_before_call()
    assert ledger.stopped is None
    # The glm reserve is dearer, so the very same spend is now too much.
    ledger.set_model(config.GLM)
    with pytest.raises(host_model.CostCapReached) as caught:
        ledger.check_before_call()
    assert "section 13" in str(caught.value)
    assert ledger.stopped == "cost_cap_reached"
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["stopped"] == "cost_cap_reached"


# ---------------------------------------------------------------------------
# §13 items 2 and 4: no resume after a stop, and one total for all models
# ---------------------------------------------------------------------------


def test_a_reloaded_ledger_refuses_every_model_and_keeps_its_figures(tmp_path):
    path = tmp_path / "shared.json"
    when = _at(10)
    ledger = _ledger(tmp_path, "shared.json", when)
    ledger.set_model(config.QWEN)
    ledger.record_attempt(USAGE)
    ledger.record_call_ok()
    ledger.set_model(config.DEEPSEEK)
    ledger.record_attempt({"prompt_tokens": 500, "completion_tokens": 50})
    ledger.unrounded_spend = config.CAP_CNY
    with pytest.raises(host_model.CostCapReached):
        ledger.check_before_call()
    qwen_spend = ledger.per_model[config.QWEN]["spend_cny"]

    reloaded = SharedLedger(path, clock=_Clock(when))
    assert reloaded.stopped == "cost_cap_reached"
    assert reloaded.prompt_tokens == ledger.prompt_tokens == 1500
    assert reloaded.completion_tokens == ledger.completion_tokens == 150
    assert reloaded.http_attempts == 2
    assert reloaded.calls_ok == 1
    assert reloaded.spend_cny == pytest.approx(ledger.spend_cny, abs=1e-6)
    assert reloaded.per_model[config.QWEN]["spend_cny"] == pytest.approx(qwen_spend, abs=1e-6)
    assert reloaded.per_model[config.QWEN]["prompt_tokens"] == 1000
    assert reloaded.per_model[config.DEEPSEEK]["prompt_tokens"] == 500
    for model_id in config.MODELS:
        reloaded.set_model(model_id)
        with pytest.raises(host_model.CostCapReached):
            reloaded.check_before_call()
    assert reloaded.stopped == "cost_cap_reached"


def test_one_ledger_accumulates_one_total_without_per_model_caps(tmp_path):
    when = _at(12)
    ledger = _ledger(tmp_path, "shared.json", when)
    ledger.set_model(config.QWEN)
    # A single model may spend more than a third of the shared cap (§13: there
    # are no per-model caps).
    ledger.record_attempt({"prompt_tokens": 10_000_000, "completion_tokens": 1_000_000})
    qwen_spend = ledger.per_model[config.QWEN]["spend_cny"]
    assert qwen_spend > config.CAP_CNY / 3
    ledger.set_model(config.GLM)
    ledger.record_attempt({"prompt_tokens": 100, "completion_tokens": 10})
    glm_spend = config.spend_cny(config.GLM, 100, 10, when)
    assert ledger.spend_cny == pytest.approx(qwen_spend + glm_spend, abs=1e-6)
    assert ledger.spend_cny > config.CAP_CNY / 3
    assert ledger.per_model[config.GLM]["spend_cny"] == pytest.approx(glm_spend, abs=1e-6)
    assert ledger.http_attempts == 2


# ---------------------------------------------------------------------------
# §13 item 1: one warning at 75% of the cap
# ---------------------------------------------------------------------------


def test_the_75_percent_warning_is_logged_exactly_once(tmp_path, caplog):
    path = tmp_path / "shared.json"
    ledger = _ledger(tmp_path, "shared.json", _at(10))
    ledger.set_model(config.QWEN)
    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        # 22M prompt and 2M completion qwen tokens are about CNY 75.12, above the
        # 75% share of the cap.
        ledger.record_attempt({"prompt_tokens": 22_000_000, "completion_tokens": 2_000_000})
        assert ledger.spend_cny >= config.WARN_SHARE * config.CAP_CNY
        ledger.record_attempt(USAGE)
    messages = [record.getMessage() for record in caplog.records if record.name == LOGGER_NAME]
    assert len(messages) == 1
    assert ledger.warned is True
    text = messages[0]
    assert "100.00" in text
    assert "75%" in text
    assert "sk-" not in text
    assert "http" not in text.lower()


def test_the_warning_flag_survives_a_reload(tmp_path):
    path = tmp_path / "shared.json"
    ledger = _ledger(tmp_path, "shared.json", _at(10))
    ledger.set_model(config.QWEN)
    ledger.record_attempt({"prompt_tokens": 22_000_000, "completion_tokens": 2_000_000})
    assert ledger.warned is True
    reloaded = SharedLedger(path, clock=_Clock(_at(10)))
    assert reloaded.warned is True
    assert reloaded.prompt_tokens == 22_000_000


# ---------------------------------------------------------------------------
# The persisted view carries no token cap (§13: one money cap only)
# ---------------------------------------------------------------------------


def test_as_dict_reports_the_money_cap_and_no_token_cap(tmp_path):
    ledger = _ledger(tmp_path, "shared.json", _at(10))
    ledger.set_model(config.QWEN)
    ledger.record_attempt(USAGE)
    data = ledger.as_dict()
    assert "tokens" not in data
    assert "token_cap" not in data
    assert data["cap_cny"] == 100.0
    assert data["fx_cny_per_usd"] == 6.7069
    assert data["reserve_tokens"] == 1000
    assert data["warn_share"] == 0.75
    assert data["prereg"] == config.PREREG_PATH
    assert data["price_table_usd_per_million"] == config.PRICE_TABLE_USD_PER_M
    assert data["price_table_usd_per_million"] is not config.PRICE_TABLE_USD_PER_M
    assert data["price_basis"] == config.PRICE_BASIS
    assert data["stopped"] is None
    assert data["warned"] is False
    expected = config.spend_cny(config.QWEN, 1000, 100, _at(10))
    assert data["spend_cny"] == pytest.approx(expected, abs=1e-6)
    assert set(data["per_model"]) == set(config.MODELS)
    stored = json.loads((tmp_path / "shared.json").read_text(encoding="utf-8"))
    assert stored["spend_cny"] == data["spend_cny"]
    assert "tokens" not in stored


# ---------------------------------------------------------------------------
# Duck-typed use by the unchanged experiment-4 client (§4.3, §13)
# ---------------------------------------------------------------------------


def _transport(model_id: str, seen: List[bytes]) -> Any:
    """A fake transport: one 200 with usage for ``model_id``; it never uses a network."""

    def transport(body: bytes) -> host_model.TransportReply:
        seen.append(body)
        return host_model.TransportReply(
            status=200,
            payload={
                "model": model_id,
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 300, "completion_tokens": 20},
            },
            error_text="",
        )

    return transport


@pytest.mark.parametrize("model_id", list(config.MODELS))
def test_the_client_charges_the_shared_ledger_per_model(tmp_path, model_id):
    when = _at(10)
    ledger = _ledger(tmp_path, "shared.json", when)
    seen: List[bytes] = []
    with bind_model(model_id):
        ledger.set_model(model_id)
        client = host_model.LLMClient(
            _transport(model_id, seen),
            ledger,
            sleep=lambda seconds: None,
            clock=_Clock(when),
        )
        record = client.call(b'{"model": "pinned"}')
    assert record["kind"] == "ok"
    assert record["prompt_tokens"] == 300
    assert len(seen) == 1
    assert ledger.http_attempts == 1
    assert ledger.calls_ok == 1
    assert ledger.usage_missing == 0
    assert ledger.spend_cny == pytest.approx(config.spend_cny(model_id, 300, 20, when), abs=1e-6)
    assert ledger.per_model[model_id]["spend_cny"] == pytest.approx(
        config.spend_cny(model_id, 300, 20, when)
    )
    assert ledger.per_model[model_id]["calls_ok"] == 1


@pytest.mark.parametrize("model_id", list(config.MODELS))
def test_the_client_calls_nothing_when_the_cap_is_reached(tmp_path, model_id):
    when = _at(10)
    ledger = _ledger(tmp_path, "shared.json", when)
    seen: List[bytes] = []
    ledger.unrounded_spend = config.CAP_CNY
    with bind_model(model_id):
        ledger.set_model(model_id)
        client = host_model.LLMClient(
            _transport(model_id, seen),
            ledger,
            sleep=lambda seconds: None,
            clock=_Clock(when),
        )
        with pytest.raises(host_model.CostCapReached):
            client.call(b'{"model": "pinned"}')
    assert seen == []
    assert ledger.http_attempts == 0
    assert ledger.spend_cny == config.CAP_CNY
    assert ledger.stopped == "cost_cap_reached"


# ---------------------------------------------------------------------------
# Replay: no file, no cap, but still counting (§4.4)
# ---------------------------------------------------------------------------


def test_the_null_ledger_never_raises_and_writes_no_file(tmp_path):
    ledger = NullSharedLedger(clock=_Clock(_at(10)))
    assert ledger.path is None
    ledger.set_model(config.GLM)
    ledger.unrounded_spend = config.CAP_CNY * 3
    ledger.check_before_call()
    ledger.record_attempt({"prompt_tokens": 1_000_000, "completion_tokens": 100_000})
    ledger.record_call_ok()
    assert ledger.stopped is None
    assert ledger.http_attempts == 1
    assert ledger.calls_ok == 1
    assert ledger.prompt_tokens == 1_000_000
    assert ledger.spend_cny > config.CAP_CNY
    data = ledger.as_dict()
    assert data["stopped"] is None
    assert data["cap_cny"] == config.CAP_CNY
    assert list(tmp_path.iterdir()) == []
