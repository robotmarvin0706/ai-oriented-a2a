"""Tests for the experiment-5 run loop and CLI (``experiments/multi_model/run.py``).

Covers ``docs/PREREG_MULTI_MODEL.md`` §4.3 (one pinned model per phase, the fixed
request, no substitution), §5.5 (the six divergence calls of a run are recorded
calls outside the 40-packet stream), §7 (the divergence calls add nothing to an
arm's ``total_tokens``), §8.4 (the divergence match rates of a phase), §12 (the
per-model bootstrap seed), §13 (one shared ledger, no resume, stop without
analysis) and §14 (no key, no URL, no call time in the replay) for the parts that
can be verified offline: the main phase of each model, the arms, the replay and
the restoration of the experiment-4 constants.

Offline and fast: every transport is the fake of ``multi_model_fakes.py``, which
answers with the rule parser's parameters and never touches a network, and every
order is one or two triples instead of the 40 registered triples of §9.3.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiments.llm_host import model as host_model  # noqa: E402
from experiments.llm_host import run as lr  # noqa: E402
from experiments.llm_host import sim  # noqa: E402
from experiments.llm_host import stream as host_stream  # noqa: E402
from experiments.multi_model import config  # noqa: E402
from experiments.multi_model import run as mmr  # noqa: E402
from experiments.multi_model.binding import bind_model  # noqa: E402
from experiments.multi_model.divergence import DIVERGENCE_CLASSES  # noqa: E402
from experiments.multi_model.guard import MultiModelClient  # noqa: E402
from experiments.multi_model.ledger import SharedLedger  # noqa: E402
from llm_host_fakes import fixed_clock, noop_sleep  # noqa: E402
from multi_model_fakes import ModelTransport, payload_of  # noqa: E402

UTC8 = timezone(timedelta(hours=8))
#: The fixed ledger clock: 2026-12-15 10:00 UTC+8, an off-peak hour of §13.
LEDGER_MOMENT = datetime(2026, 12, 15, 10, 0, tzinfo=UTC8)
#: The provenance date of every row (the runner's UTC+8 date, §14).
DATE = "2026-12-15"
#: Two triples, one per tool: the shortest order that covers both tools (§9.3).
ORDER: List[Tuple[str, int, int]] = [
    ("web_search_timeout", 42, 0),
    ("rate_limited_api_429", 42, 0),
]
#: The experiment-4 pinned id, the constant the binding has to restore (§4.3).
HOST_MODEL_ID = "qwen-plus-2025-12-01"
#: One run of two triples: 40 structured calls and 6 divergence calls each (§5.5).
CALLS_PER_TRIPLE = 46
#: The three divergence packets of one run and their two variants (§5.5).
DIVERGENCE_PER_RUN = 6


def read_rows(path: Any) -> List[Dict[str, Any]]:
    """The JSON lines of an artifact file."""
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def read_json(path: Any) -> Any:
    """The JSON document of an artifact file."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def fixed_ledger_moment() -> datetime:
    """An injected ledger clock that always reports the same, off-peak moment (§13)."""
    return LEDGER_MOMENT


def ledger_of(out: Any, clock: Any = fixed_ledger_moment) -> SharedLedger:
    """One shared ledger at ``<out>/ledger.json`` (§13)."""
    return SharedLedger(Path(out) / mmr.LEDGER_FILE, clock=clock)


def run_phase(model_id: str, out: Any, transport: Any = None, order: Any = None,
              phase: str = mmr.PHASE_MAIN) -> SimpleNamespace:
    """One phase of one model with a fake transport, a fixed clock and no sleeping."""
    transport = ModelTransport() if transport is None else transport
    ledger = ledger_of(out)
    status = mmr.run_model_phase(
        model_id, phase, out, transport, ledger,
        order=list(ORDER if order is None else order),
        sleep=noop_sleep, date_str=DATE, clock=fixed_clock, progress=False,
    )
    return SimpleNamespace(out=Path(out), transport=transport, ledger=ledger, status=status)


@pytest.fixture(scope="module", params=list(config.MODELS))
def main_phase(request: pytest.FixtureRequest, tmp_path_factory: Any) -> SimpleNamespace:
    """The main phase of each of the three models on the two-triple order (§9.3)."""
    out = tmp_path_factory.mktemp("main-" + request.param)
    phase = run_phase(request.param, out)
    phase.model_id = request.param
    return phase


# ---------------------------------------------------------------------------
# 1. The main phase of each model (§4.3, §5.5, §7, §13, §14)
# ---------------------------------------------------------------------------


def test_main_phase_writes_every_artifact_of_the_model(main_phase: SimpleNamespace):
    model_id = main_phase.model_id
    status = main_phase.status
    target = mmr.phase_dir_of(main_phase.out, model_id, mmr.PHASE_MAIN)
    assert status["model_id"] == model_id
    assert status["host_model_name"] == "llm:" + model_id
    assert status["completed_runs"] == len(ORDER)
    assert status["missing_runs"] == 0 and status["incomplete_triples"] == []
    assert status["stop_reason"] is None
    assert status["divergence_calls"] == DIVERGENCE_PER_RUN * len(ORDER)
    for name in (lr.RUNS_FILE, lr.CALLS_FILE, mmr.DIVERGENCE_FILE, lr.JOURNAL_FILE,
                 lr.STATUS_FILE, lr.SUMMARY_FILE):
        assert (target / name).exists(), name


def test_the_runs_and_the_structured_calls_carry_the_model(main_phase: SimpleNamespace):
    model_id = main_phase.model_id
    target = mmr.phase_dir_of(main_phase.out, model_id, mmr.PHASE_MAIN)
    runs = read_rows(target / lr.RUNS_FILE)
    assert len(runs) == len(ORDER)
    assert all(row["model_id"] == model_id for row in runs)
    assert sorted(row["tool"] for row in runs) == sorted(ORDER[i][0] for i in range(len(ORDER)))
    calls = read_rows(target / lr.CALLS_FILE)
    assert calls
    assert all(row["model_id"] == model_id for row in calls)
    assert all(row["divergence"] is False for row in calls)
    assert all(row["group"] == lr.GROUP_COMPLETE for row in calls)


def test_the_divergence_calls_are_recorded_outside_the_stream(main_phase: SimpleNamespace):
    model_id = main_phase.model_id
    target = mmr.phase_dir_of(main_phase.out, model_id, mmr.PHASE_MAIN)
    rows = read_rows(target / mmr.DIVERGENCE_FILE)
    assert len(rows) == DIVERGENCE_PER_RUN * len(ORDER)
    for row in rows:
        assert row["model_id"] == model_id
        assert row["divergence"] is True
        assert row["group"] == lr.GROUP_COMPLETE
        assert row["divergence_class"] in DIVERGENCE_CLASSES
        assert row["k"] in (0, 1)
        assert row["tool"] in [triple[0] for triple in ORDER]
        # The rule-parser fake answers exactly the frozen reference of the packet,
        # so every row of this run matches (§5.5, experiment 4 §8.3).
        assert isinstance(row["reference"], dict)
        assert row["parsed_params"] == row["reference"]
        assert row["match"] is True
        assert row["derive_status"] == ("params" if row["parsed_params"] else "empty")
    # §7: the divergence rows are not part of the structured trace of any arm.
    assert not any(row["divergence"] for row in
                   read_rows(target / lr.CALLS_FILE))


def test_every_journal_line_names_the_model(main_phase: SimpleNamespace):
    model_id = main_phase.model_id
    target = mmr.phase_dir_of(main_phase.out, model_id, mmr.PHASE_MAIN)
    journal = read_rows(target / lr.JOURNAL_FILE)
    assert journal
    assert all(row.get("model_id") == model_id for row in journal)
    assert all("divergence" in row for row in journal)
    ends = [row for row in journal if row.get("event") == lr.EVENT_RUN_END]
    assert len(ends) == len(ORDER)
    assert all(row.get("group") == lr.GROUP_COMPLETE for row in ends)


def test_the_summary_reports_the_divergence_rates_of_the_phase(main_phase: SimpleNamespace):
    model_id = main_phase.model_id
    target = mmr.phase_dir_of(main_phase.out, model_id, mmr.PHASE_MAIN)
    summary = read_json(target / mmr.SUMMARY_FILE)
    assert summary["experiment"] == "multi_model"
    assert summary["model_id"] == model_id
    assert summary["host_model_name"] == "llm:" + model_id
    assert summary["phase"] == mmr.PHASE_MAIN
    assert summary["status"] == main_phase.status
    rates = summary["divergence"]
    assert rates["pooled"]["n"] == DIVERGENCE_PER_RUN * len(ORDER)
    assert rates["pooled"]["rate"] == 1.0
    assert {cls: rates["per_class"][cls]["n"] for cls in DIVERGENCE_CLASSES} == {
        cls: 4 for cls in DIVERGENCE_CLASSES
    }
    assert summary["gate_mark"] is not None
    assert summary["structured_derive_match"] == summary["analysis"]["calls"]


def test_the_shared_ledger_charges_only_the_model_that_ran(main_phase: SimpleNamespace):
    model_id = main_phase.model_id
    block = main_phase.status["ledger"]
    # The ledger keeps one counter per pinned model (§13): only the model that ran
    # has usage, the other two stay at zero.
    assert set(block["per_model"]) == set(config.MODELS)
    entry = block["per_model"][model_id]
    assert entry["prompt_tokens"] > 0 and entry["completion_tokens"] > 0
    assert entry["calls_ok"] == CALLS_PER_TRIPLE * len(ORDER)
    for other in set(config.MODELS) - {model_id}:
        assert block["per_model"][other]["prompt_tokens"] == 0
        assert block["per_model"][other]["completion_tokens"] == 0
        assert block["per_model"][other]["calls_ok"] == 0
        assert block["per_model"][other]["spend_cny"] == 0.0
    assert block["prompt_tokens"] == entry["prompt_tokens"]
    assert block["spend_cny"] == pytest.approx(entry["spend_cny"])
    assert block["stopped"] is None
    assert block["cap_cny"] == config.CAP_CNY


def test_every_request_body_names_the_model_and_disables_thinking(main_phase: SimpleNamespace):
    model_id = main_phase.model_id
    bodies = main_phase.transport.bodies
    assert len(bodies) == CALLS_PER_TRIPLE * len(ORDER)
    for body in bodies:
        payload = payload_of(body)
        assert payload["model"] == model_id
        assert payload["enable_thinking"] is False
        assert payload["temperature"] == 0


# ---------------------------------------------------------------------------
# 2. The divergence calls change no arm (§7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("index", [0, 1])
def test_a_recorded_run_equals_the_simulation_without_divergence(
        main_phase: SimpleNamespace, index: int):
    model_id = main_phase.model_id
    target = mmr.phase_dir_of(main_phase.out, model_id, mmr.PHASE_MAIN)
    runs = read_rows(target / lr.RUNS_FILE)
    recorded = next(row for row in runs if (row["tool"], row["seed"], row["run"]) == ORDER[index])
    transport = ModelTransport()
    with bind_model(model_id) as bound:
        assert bound == model_id
        client = MultiModelClient(model_id, transport, None, sleep=noop_sleep,
                                  clock=fixed_clock)
        record, _trace = sim.run_with_trace(ORDER[index][0], ORDER[index][1], ORDER[index][2],
                                            client)
    assert {key: value for key, value in recorded.items() if key != "model_id"} == record
