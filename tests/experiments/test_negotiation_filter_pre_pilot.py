"""Pre-pilot fixes: incomplete runs, partial cost-cap VOID and missing usage."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import negotiation_filter_fakes as fakes  # noqa: E402
from experiments.negotiation_filter import analysis, cases, prompts, run as runner  # noqa: E402
from experiments.negotiation_filter import report as report_module  # noqa: E402
from experiments.negotiation_filter.client import (  # noqa: E402
    UsageMissing,
    ModelClient,
)

MODEL = "qwen-plus-2025-12-01"


class NoUsageTransport(fakes.FakeTransport):
    def answer_body(self, body):
        reply = super().answer_body(body)
        reply.payload.pop("usage", None)
        return reply


class PromptOnlyUsageTransport(fakes.FakeTransport):
    def answer_body(self, body):
        reply = super().answer_body(body)
        reply.payload["usage"] = {"prompt_tokens": self.prompt_tokens}
        return reply


def _strategy_body() -> bytes:
    state = cases.main_case_states([2003])[0]
    return prompts.strategy_request(MODEL, cases.case_packet(state))


def test_reply_without_usage_is_recorded_as_missing_and_stops_later_calls():
    transport = NoUsageTransport()
    ledger = fakes.make_ledger()
    client = ModelClient(MODEL, transport, ledger)
    record = client.call(_strategy_body())
    assert record["usage_missing"] is True
    assert record["prompt_tokens"] is None
    assert record["completion_tokens"] is None
    assert record["usage_total"] is None
    assert ledger.usage_missing == 1
    assert ledger.tokens_total == 0
    assert ledger.usage_missing_stopped is True
    assert ledger.stopped is None
    with pytest.raises(UsageMissing):
        client.call(_strategy_body())
    assert len(transport.bodies) == 1


def test_prompt_tokens_without_completion_tokens_is_not_counted_as_zero_completion():
    transport = PromptOnlyUsageTransport()
    ledger = fakes.make_ledger()
    client = ModelClient(MODEL, transport, ledger)
    record = client.call(_strategy_body())
    assert record["usage_missing"] is True
    assert record["prompt_tokens"] is None
    assert ledger.usage_missing == 1
    assert ledger.tokens_total == 0
    assert ledger.usage_missing_stopped is True
    with pytest.raises(UsageMissing):
        client.call(_strategy_body())
    assert len(transport.bodies) == 1


def test_provider_usage_still_adds_prompt_and_completion():
    transport = fakes.FakeTransport(prompt_tokens=12, completion_tokens=7)
    ledger = fakes.make_ledger()
    client = ModelClient(MODEL, transport, ledger)
    record = client.call(_strategy_body())
    assert record["usage_missing"] is False
    assert record["prompt_tokens"] == 12
    assert record["completion_tokens"] == 7
    assert ledger.prompt_tokens == 12
    assert ledger.completion_tokens == 7
    assert ledger.tokens_total == 19
    assert ledger.usage_missing == 0
    assert ledger.usage_missing_stopped is False


def _row(model: str, index: int, arm: str, cls: str, **extra):
    row = {
        "model_id": model,
        "seed": 1,
        "index": index,
        "starting_state": "naive_host",
        "arm": arm,
        "primary_class": cls,
        "role": "P1" if cls == "positive" else "N1",
        "inner_label": "positive" if cls == "positive" else "negative",
        "case_state_id": f"{model}|{index}",
        "negative_transfer_event": 0,
        "final_negative_transfer_event": 0,
        "false_rejection_event": 0,
        "false_rejection_cause": None,
        "negotiation_rejection": None,
        "rejection_reason": None,
        "delta_sr_final": 0.0,
        "rollback_triggered": False,
        "rollback_ok": None,
        "decay": 0.0,
        "kept": False,
        "judge_called": False,
        "judge_decision": None,
    }
    row.update(extra)
    return row


def _rows_for(model: str):
    rows = []
    for i in range(8):
        rows.append(
            _row(
                model,
                i,
                "D",
                "negative",
                starting_state="working_host",
                negative_transfer_event=1,
                delta_sr_final=0.0,
            )
        )
        rows.append(
            _row(
                model,
                i,
                "J",
                "negative",
                starting_state="working_host",
                negative_transfer_event=0,
                delta_sr_final=0.1,
                judge_called=True,
            )
        )
    for i in range(8, 12):
        for arm in ("D", "J"):
            rows.append(
                _row(
                    model,
                    i,
                    arm,
                    "positive",
                    kept=arm == "D",
                    delta_sr_final=0.0 if arm == "D" else 0.1,
                    judge_called=arm == "J",
                )
            )
    return rows


def _missing(extra_count: int, *, probe: bool = False):
    return [
        {
            "kind": "missing_case_after_rerun",
            "model_id": MODEL,
            "case_state_id": f"missing-{i}",
            "probe": probe,
            "reason": "provider_run_aborted_after_rerun: test",
        }
        for i in range(extra_count)
    ]


def _summary(model: str, missing_main: int, *, missing_probe: int = 0):
    extra = _missing(missing_main) + _missing(missing_probe, probe=True)
    return analysis.summarise_model(
        _rows_for(model),
        [],
        model,
        v0_passed=True,
        v1={"passed": True},
        probe_states=[],
        extra_failures=extra,
        b=10,
    )


def test_four_missing_main_cases_do_not_mark_the_run_incomplete():
    summary = _summary(MODEL, 4)
    assert summary["missing_main_case_states"] == 4
    assert summary["incomplete"] is False
    assert "missing_main_case_states" not in summary["incomplete_reasons"]
    assert len(
        [f for f in summary["failure_cases"] if f["kind"] == "missing_case_after_rerun"]
    ) == 4


def test_five_missing_main_cases_mark_only_that_model_incomplete_and_report_n_and_half_width():
    qwen = _summary("qwen-plus-2025-12-01", 5)
    deepseek = _summary("deepseek-v4.1-flash", 4)
    assert qwen["missing_main_case_states"] == 5
    assert qwen["incomplete"] is True
    assert qwen["incomplete_reasons"] == ["missing_main_case_states"]
    assert qwen["primary_decision"]["label"] != "VOID"
    assert deepseek["incomplete"] is False
    text = report_module.report_markdown(
        {"phase": "main", "manifest": {}, "models": {"qwen-plus-2025-12-01": qwen, "deepseek-v4.1-flash": deepseek}, "ledger": {}}
    )
    assert "Incomplete: yes (missing_main_case_states)." in text
    assert f"Realised N = {qwen['realised_N']} primary case-states." in text
    assert "Realised 95% half-widths of the primary decision contrasts:" in text
    assert f"dNTR {qwen['realised_half_widths']['dNTR']:.4f}" in text


def test_missing_probe_chain_is_not_counted_as_a_missing_main_case():
    summary = _summary(MODEL, 0, missing_probe=5)
    assert summary["missing_main_case_states"] == 0
    assert summary["incomplete"] is False
    assert (
        analysis.missing_main_case_state_count(
            [{"kind": "missing_case_after_rerun", "probe": True}]
        )
        == 0
    )


def _patch_checks(monkeypatch):
    monkeypatch.setattr(runner, "v0_check", lambda _states: {"passed": True, "failures": []})
    monkeypatch.setattr(
        runner,
        "v1_check",
        lambda _states: {"passed": True, "strata": {}, "failures": []},
    )


def _pilot_state():
    return cases.generate_pilot_case_states()[0]


def _patch_ledger_cap(monkeypatch, token_cap: int):
    real = runner.CostLedger

    def make_ledger(prices, *, path=None, **kwargs):
        return real(prices, token_cap=token_cap, path=path, **kwargs)

    monkeypatch.setattr(runner, "CostLedger", make_ledger)


def _run_tiny(monkeypatch, out: Path, token_cap: int | None = None):
    _patch_checks(monkeypatch)
    monkeypatch.setattr(runner, "_case_states", lambda _phase: [_pilot_state()])
    if token_cap is not None:
        _patch_ledger_cap(monkeypatch, token_cap)
    return runner.run_phase(
        "pilot",
        out,
        fakes.prices(),
        transport_factory=lambda _model: fakes.FakeTransport("accept"),
        runner_commit="test",
        b=10,
    )


def test_cost_cap_during_first_model_marks_both_models_void(monkeypatch, tmp_path):
    summary = _run_tiny(monkeypatch, tmp_path / "first", token_cap=1005)
    assert summary["stopped"] == "cost_cap_reached"
    for model in runner.MODELS:
        model_summary = summary["models"][model]
        assert model_summary["primary_decision"]["label"] == "VOID"
        assert "cost_cap_reached" in model_summary["primary_decision"]["reasons"]


def test_cost_cap_during_second_model_keeps_the_finished_first_model_label(
    monkeypatch, tmp_path
):
    baseline = _run_tiny(monkeypatch, tmp_path / "baseline")
    first_label = baseline["models"]["qwen-plus-2025-12-01"]["primary_decision"]["label"]
    assert first_label != "VOID"
    summary = _run_tiny(monkeypatch, tmp_path / "second", token_cap=1040)
    assert summary["stopped"] == "cost_cap_reached"
    first = summary["models"]["qwen-plus-2025-12-01"]["primary_decision"]
    second = summary["models"]["deepseek-v4.1-flash"]["primary_decision"]
    assert first["label"] == first_label
    assert "cost_cap_reached" not in (first.get("reasons") or [])
    assert second["label"] == "VOID"
    assert "cost_cap_reached" in second["reasons"]


def test_aborted_probe_is_rerun_once_and_not_counted_as_a_missing_main_case(
    monkeypatch, tmp_path
):
    _patch_checks(monkeypatch)
    probe = next(s for s in cases.generate_pilot_case_states() if s.probe)
    monkeypatch.setattr(runner, "_case_states", lambda _phase: [probe])

    def abort(_state, _recorder):
        raise runner.RunAborted("probe provider failure")

    monkeypatch.setattr(runner, "simulate_probe_chain", abort)
    summary = runner.run_phase(
        "pilot",
        tmp_path / "probe",
        fakes.prices(),
        transport_factory=lambda _model: fakes.FakeTransport("accept"),
        runner_commit="test",
        b=10,
    )
    for model in runner.MODELS:
        model_summary = summary["models"][model]
        assert model_summary["missing_main_case_states"] == 0
        assert "missing_main_case_states" not in model_summary["incomplete_reasons"]
        assert any(
            f.get("kind") == "missing_case_after_rerun" and f.get("probe") is True
            for f in model_summary["failure_cases"]
        )


def test_case_that_succeeds_on_the_one_rerun_is_not_missing(monkeypatch, tmp_path):
    _patch_checks(monkeypatch)
    state = _pilot_state()
    monkeypatch.setattr(runner, "_case_states", lambda _phase: [state])
    real_run = runner.run_case_state
    attempts = {"count": 0}

    def flaky(case_state, recorder):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise runner.RunAborted("first attempt aborted")
        return real_run(case_state, recorder)

    monkeypatch.setattr(runner, "run_case_state", flaky)
    summary = runner.run_phase(
        "pilot",
        tmp_path / "rerun",
        fakes.prices(),
        transport_factory=lambda _model: fakes.FakeTransport("accept"),
        runner_commit="test",
        b=10,
    )
    assert attempts["count"] == 3  # one abort + rerun for qwen, one run for deepseek
    for model in runner.MODELS:
        model_summary = summary["models"][model]
        assert model_summary["missing_main_case_states"] == 0
        assert model_summary["incomplete"] is False
