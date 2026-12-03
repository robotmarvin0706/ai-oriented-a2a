"""Stop, refusal and secondary-hook tests of the experiment-5 run loop (``run.py``).

The companion file ``test_multi_model_run.py`` covers the clean paths (the main
phase of each model, the arms, the replay, the restored constants); this file
covers the paths that end a phase or a command early, as specified by
``docs/PREREG_MULTI_MODEL.md``:

- §4.3 and §13: the glm-5.3 thinking-content halt stops the phase without
  analysis, with discarded rows and no model substitution;
- §13 item 1: the shared cap stops the phase, the summary reports the §12 row R4
  with the reason code ``cost_cap_reached``, and the model slot stays unscored;
- §13: an infrastructure failure (HTTP 500) is retried on the ladder of 2, 4 and
  8 seconds, the triple is rerun once, then it is counted as missing while the
  phase continues;
- §9.3, §14: the CLI refuses to start without the pinned environment and out of
  run order, and never prints a key or a URL; no artifact of a phase carries a
  key, a URL or a header;
- §5.6: the optional secondary analysis is planned (20 packets) and skipped when
  it may not run.

Offline and fast: every transport is a fake of ``multi_model_fakes.py`` or a thin
subclass defined here, so no network is touched and no key is read. Orders are
one triple, except the infrastructure test, whose point is that the phase
continues with the *next* triple (``t6-run.md`` test 6), which needs two.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiments.llm_host import model as host_model  # noqa: E402
from experiments.llm_host import run as lr  # noqa: E402
from experiments.multi_model import config  # noqa: E402
from experiments.multi_model import run as mmr  # noqa: E402
from experiments.multi_model.divergence import SECONDARY_PER_TOOL  # noqa: E402
from experiments.multi_model.gate import (  # noqa: E402
    CROSS_UNDETERMINED,
    REASON_CONFIGURATION,
    REASON_COST_CAP,
    REASON_NOT_RUN,
    STOP_COST_CAP,
    STOP_RUNNER,
)
from experiments.multi_model.ledger import SharedLedger  # noqa: E402
from llm_host_fakes import fixed_clock, noop_sleep  # noqa: E402
from multi_model_fakes import (  # noqa: E402
    USAGE,
    ModelTransport,
    SecretTransport,
    ok_payload,
    payload_of,
)

UTC8 = timezone(timedelta(hours=8))
#: The fixed ledger clock: 2026-12-15 10:00 UTC+8, a peak hour of §13.
LEDGER_MOMENT = datetime(2026, 12, 15, 10, 0, tzinfo=UTC8)
#: The provenance date of every row (the runner's UTC+8 date, §14).
DATE = "2026-12-15"
#: The obviously fake credentials of ``multi_model_fakes.SecretTransport`` (§14).
FAKE_KEY = "sk-test-not-a-real-key"
FAKE_URL = "http://127.0.0.1:9/v1"
#: One triple: the shortest registered order that exercises a whole run (§9.3).
ONE_TRIPLE: List[Tuple[str, int, int]] = [("web_search_timeout", 42, 0)]
#: One triple per tool, for the infrastructure test that must go on after a loss.
TWO_TRIPLES: List[Tuple[str, int, int]] = [
    ("web_search_timeout", 42, 0),
    ("rate_limited_api_429", 42, 0),
]
#: 40 structured calls and 6 divergence calls of one complete run (§5.5).
CALLS_PER_TRIPLE = 46
#: The 0-based index of the fifth call of a run (§4.3, the halt of glm-5.3).
FIFTH_CALL = 4
#: The retry ladder of experiment 4 §13, reused unchanged by experiment 5.
RETRY_WAITS_S = [2, 4, 8]


def read_rows(path: Any) -> List[Dict[str, Any]]:
    """The JSON lines of an artifact file."""
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def read_rows_or_empty(path: Any) -> List[Dict[str, Any]]:
    """The JSON lines of a file a phase may not have written (an empty group)."""
    return read_rows(path) if Path(path).exists() else []


def read_json(path: Any) -> Any:
    """The JSON document of an artifact file."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def fixed_ledger_moment() -> datetime:
    """An injected ledger clock that always reports the same moment (§13)."""
    return LEDGER_MOMENT


def ledger_of(out: Any) -> SharedLedger:
    """The one shared ledger at ``<out>/ledger.json`` (§13)."""
    return SharedLedger(Path(out) / mmr.LEDGER_FILE, clock=fixed_ledger_moment)


def run_phase(model_id: str, out: Any, transport: Any = None,
              order: Optional[Any] = None, sleep: Any = noop_sleep,
              progress: bool = False) -> SimpleNamespace:
    """One main phase of one model: fake transport, fixed clock, short order (§9.3)."""
    transport = ModelTransport() if transport is None else transport
    ledger = ledger_of(out)
    status = mmr.run_model_phase(
        model_id, mmr.PHASE_MAIN, out, transport, ledger,
        order=list(ONE_TRIPLE if order is None else order),
        sleep=sleep, date_str=DATE, clock=fixed_clock, progress=progress,
    )
    return SimpleNamespace(out=Path(out), transport=transport, ledger=ledger, status=status)


def phase_path(out: Any, model_id: str) -> Path:
    """The main phase directory of one model (§13)."""
    return mmr.phase_dir_of(out, model_id, mmr.PHASE_MAIN)


class FailFirstCalls(ModelTransport):
    """Answers HTTP 500 to the first ``fail_calls`` calls, then like ``ModelTransport``.

    One run attempt of a triple costs four HTTP attempts on the retry ladder
    (2, 4 and 8 seconds) before ``RunAborted`` (§13), so a triple whose first
    eight calls fail is aborted on both of its two attempts.
    """

    def __init__(self, fail_calls: int) -> None:
        super().__init__()
        self.fail_calls = int(fail_calls)

    def reply_for(self, body: bytes, index: int) -> Any:
        if index < self.fail_calls:
            return host_model.TransportReply(status=500, payload=None,
                                             error_text="server error")
        return super().reply_for(body, index)


class SecretThinkingTransport(SecretTransport):
    """The rule transport with a key and a URL, halting on the fifth call (§4.3, §14)."""

    def __init__(self) -> None:
        super().__init__(thinking_at=FIFTH_CALL)


def recording_sleep(sleeps: List[float]) -> Any:
    """A sleep that records the waits of the retry ladder instead of waiting (§13)."""
    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
    return sleep


# ---------------------------------------------------------------------------
# Fixtures: complete phases and the two stopping phases (§9.3, §13)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def three_complete(tmp_path_factory: Any) -> Path:
    """The main phase of all three models, one triple each, in one output dir (§9.3)."""
    out = tmp_path_factory.mktemp("three-complete")
    for model_id in config.MODELS:
        status = run_phase(model_id, out).status
        assert status["completed_runs"] == len(ONE_TRIPLE)
    return Path(out)


@pytest.fixture(scope="module")
def glm_halted(tmp_path_factory: Any) -> SimpleNamespace:
    """qwen and deepseek complete, then glm-5.3 halts on the fifth call of the run.

    §4.3: a reply with thinking content is a configuration error, so the phase of
    glm-5.3 stops without analysis and no model is substituted. The two earlier
    models of the §9.3 order have complete main runs.
    """
    out = tmp_path_factory.mktemp("glm-halted")
    for model_id in (config.QWEN, config.DEEPSEEK):
        run_phase(model_id, out)
    halted = run_phase(config.GLM, out, transport=ModelTransport(thinking_at=FIFTH_CALL))
    return SimpleNamespace(out=Path(out), transport=halted.transport, status=halted.status)


@pytest.fixture(scope="module")
def cost_capped(tmp_path_factory: Any) -> SimpleNamespace:
    """qwen's main phase of one triple, cut by the shared cap of §13 after one call.

    The ledger is pre-filled to just below the cap: spend plus the reserve of the
    next call stays within CNY 100.00 for the first call and breaks it for the
    second, so one structured call is recorded and then the cap stops the phase.
    """
    out = tmp_path_factory.mktemp("cost-capped")
    ledger_path = Path(out) / mmr.LEDGER_FILE
    spend = config.CAP_CNY - config.reserve_cny(config.QWEN, LEDGER_MOMENT) - 0.001
    ledger_path.write_text(json.dumps({"spend_cny": spend}), encoding="utf-8")
    ledger = SharedLedger(ledger_path, clock=fixed_ledger_moment)
    status = mmr.run_model_phase(
        config.QWEN, mmr.PHASE_MAIN, out, ModelTransport(), ledger,
        order=list(ONE_TRIPLE), sleep=noop_sleep, date_str=DATE, clock=fixed_clock,
        progress=False,
    )
    return SimpleNamespace(out=Path(out), ledger=ledger, status=status)


# ---------------------------------------------------------------------------
# 4. The glm-5.3 thinking halt: stop without analysis, no substitution (§4.3, §13)
# ---------------------------------------------------------------------------


def test_glm_thinking_halt_stops_the_phase_without_analysis(glm_halted: SimpleNamespace):
    status = glm_halted.status
    target = phase_path(glm_halted.out, config.GLM)
    assert status["model_id"] == config.GLM
    assert status["stop_reason"] == STOP_RUNNER
    assert status["stop_detail"]["class"] == "ThinkingContentHalt"
    assert status["completed_runs"] == 0
    assert status["incomplete_triples"] == [
        {"tool": ONE_TRIPLE[0][0], "seed": ONE_TRIPLE[0][1], "run": ONE_TRIPLE[0][2]}
    ]
    # §13: a stop without analysis leaves the status only, no summary.
    assert (target / mmr.STATUS_FILE).exists()
    assert not (target / mmr.SUMMARY_FILE).exists()
    # The run in progress is discarded, not completed and not aborted (§13 item 3).
    discarded = read_rows(target / lr.ABORTED_FILE)
    assert discarded
    assert all(row["group"] == lr.GROUP_DISCARDED for row in discarded)
    assert all(row["model_id"] == config.GLM for row in discarded)
    assert not (target / lr.RUNS_FILE).exists()
    assert not read_rows_or_empty(target / lr.CALLS_FILE)
    assert not read_rows_or_empty(target / mmr.DIVERGENCE_FILE)
    # The journal names the discarded attempt of the model.
    journal = read_rows(target / lr.JOURNAL_FILE)
    ends = [row for row in journal if row.get("event") == lr.EVENT_RUN_END]
    assert [row["group"] for row in ends] == [lr.GROUP_DISCARDED]
    assert all(row.get("model_id") == config.GLM for row in journal)


def test_no_request_of_the_halted_phase_names_another_model(glm_halted: SimpleNamespace):
    """§4.3: no substitution; every body sent is glm-5.3's, and the halt is the 5th."""
    bodies = glm_halted.transport.bodies
    assert len(bodies) == FIFTH_CALL + 1
    assert [payload_of(body)["model"] for body in bodies] == [config.GLM] * len(bodies)
    assert all(payload_of(body)["enable_thinking"] is False for body in bodies)


def test_a_halted_phase_refuses_a_rerun(glm_halted: SimpleNamespace):
    """§13 item 2: after a stop no run is resumed and no phase is restarted."""
    problem = mmr.run_order_problem(glm_halted.out, config.GLM, mmr.PHASE_MAIN)
    assert config.GLM in problem
    assert "no run is resumed" in problem or "resumes no run" in problem
    with pytest.raises(ValueError):
        run_phase(config.GLM, glm_halted.out)


def test_the_cross_model_label_is_undetermined_for_the_halted_model(glm_halted: SimpleNamespace):
    """§8.5: a configuration halt makes the cross-model label undetermined."""
    label = mmr.cross_model(glm_halted.out)
    assert label["label"] == CROSS_UNDETERMINED
    assert label["reason"] == REASON_CONFIGURATION
    scored = {slot["model"]: slot for slot in label["slots"]}
    assert scored[config.QWEN]["scored"] is True
    assert scored[config.DEEPSEEK]["scored"] is True
    assert scored[config.GLM]["scored"] is False
    assert scored[config.GLM]["unscored_reason"] == REASON_CONFIGURATION
    assert read_json(glm_halted.out / mmr.CROSS_FILE)["reason"] == REASON_CONFIGURATION


# ---------------------------------------------------------------------------
# 5. The shared cap stops the phase and the verdict is R4 (§12, §13)
# ---------------------------------------------------------------------------


def test_the_cost_cap_stops_the_phase(cost_capped: SimpleNamespace):
    status = cost_capped.status
    target = phase_path(cost_capped.out, config.QWEN)
    assert status["stop_reason"] == STOP_COST_CAP
    assert status["stop_detail"]["class"] == "CostCapReached"
    assert status["completed_runs"] == 0
    assert status["incomplete_triples"] == [
        {"tool": ONE_TRIPLE[0][0], "seed": ONE_TRIPLE[0][1], "run": ONE_TRIPLE[0][2]}
    ]
    assert cost_capped.ledger.as_dict()["stopped"] == STOP_COST_CAP
    assert read_json(target / lr.STATUS_FILE)["stop_reason"] == STOP_COST_CAP
    # The one call that was made before the cap is discarded, not counted (§13 item 3).
    discarded = read_rows(target / lr.ABORTED_FILE)
    assert discarded and all(row["group"] == lr.GROUP_DISCARDED for row in discarded)


def test_the_capped_phase_reports_the_r4_headline_with_its_reason(cost_capped: SimpleNamespace):
    summary = read_json(phase_path(cost_capped.out, config.QWEN) / mmr.SUMMARY_FILE)
    assert summary["headline_rule"] == "R4"
    decision = summary["analysis"]["decision"]
    assert decision["headline_rule"] == "R4"
    assert REASON_COST_CAP in decision["reasons"]
    assert summary["status"]["stop_reason"] == STOP_COST_CAP


def test_the_capped_model_slot_is_unscored(cost_capped: SimpleNamespace):
    """§8.5: a main run cut by the cap is not scored; the label is undetermined."""
    label = mmr.cross_model(cost_capped.out)
    assert label["label"] == CROSS_UNDETERMINED
    assert label["reason"] == REASON_COST_CAP
    slots = {slot["model"]: slot for slot in label["slots"]}
    assert slots[config.QWEN]["scored"] is False
    assert slots[config.QWEN]["unscored_reason"] == REASON_COST_CAP
    assert slots[config.DEEPSEEK]["unscored_reason"] == REASON_NOT_RUN
    assert label["n_scored"] == 0


# ---------------------------------------------------------------------------
# 6. An always-500 triple: retry ladder, one rerun, then missing (§13)
# ---------------------------------------------------------------------------


def test_an_always_failing_triple_is_missing_after_one_rerun(tmp_path: Path):
    """One triple fails every call with HTTP 500; the phase continues afterwards.

    §13: the retry ladder waits 2, 4 and 8 seconds per call, then ``RunAborted``;
    the triple is rerun once from scratch, then it is counted as missing and the
    next triple of the phase still runs.
    """
    sleeps: List[float] = []
    # Four HTTP attempts per call and two attempts of the triple: eight failing calls.
    transport = FailFirstCalls(fail_calls=2 * (1 + len(RETRY_WAITS_S)))
    phase = run_phase(config.QWEN, tmp_path, transport=transport, order=TWO_TRIPLES,
                      sleep=recording_sleep(sleeps))
    status = phase.status
    target = phase_path(tmp_path, config.QWEN)
    assert sleeps == RETRY_WAITS_S + RETRY_WAITS_S
    assert status["stop_reason"] is None
    assert status["missing_triples"] == [
        {"tool": TWO_TRIPLES[0][0], "seed": TWO_TRIPLES[0][1], "run": TWO_TRIPLES[0][2]}
    ]
    assert status["missing_runs"] == 1
    assert status["incomplete_triples"] == []
    # The second triple of the phase ran and completed (§13: the phase goes on).
    assert status["completed_runs"] == 1
    runs = read_rows(target / lr.RUNS_FILE)
    assert [(row["tool"], row["seed"], row["run"]) for row in runs] == [TWO_TRIPLES[1]]
    # The two failed attempts are recorded in the journal, once per attempt, and the
    # aborted group of a triple whose first call failed carries no call row.
    journal = read_rows(target / lr.JOURNAL_FILE)
    ends = [row for row in journal if row.get("event") == lr.EVENT_RUN_END]
    assert [(row["tool"], row["attempt"], row["group"]) for row in ends] == [
        (TWO_TRIPLES[0][0], 1, lr.GROUP_ABORTED),
        (TWO_TRIPLES[0][0], 2, lr.GROUP_ABORTED),
        (TWO_TRIPLES[1][0], 1, lr.GROUP_COMPLETE),
    ]
    aborted = read_rows_or_empty(target / lr.ABORTED_FILE)
    assert all(row["group"] == lr.GROUP_ABORTED for row in aborted)
    # An infrastructure loss is not a stop of the runner or of the cap.
    assert status["ledger"]["stopped"] is None
    assert (target / mmr.SUMMARY_FILE).exists()


# ---------------------------------------------------------------------------
# 7. The CLI refuses to start without the pinned environment or in the wrong order
# ---------------------------------------------------------------------------


def no_transport(*_args: Any, **_kwargs: Any) -> Any:
    """A ``HttpTransport`` replacement that fails the test if a refusal builds one."""
    raise AssertionError("a refused command must not create a transport")


def test_the_cli_refuses_a_missing_key_without_printing_a_value(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any):
    """§4.3, §14: the key is required; the message names the variable, not a value."""
    monkeypatch.setenv(host_model.ENV_MODEL, config.QWEN)
    monkeypatch.setenv(host_model.ENV_URL, FAKE_URL)
    # No key at all: the value never exists, so the message may only name the variable.
    monkeypatch.delenv(host_model.ENV_KEY, raising=False)
    monkeypatch.setattr(mmr, "HttpTransport", no_transport)
    code = mmr.main(["--phase", mmr.PHASE_MAIN, "--model", config.QWEN,
                     "--out", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert host_model.ENV_KEY in captured.err
    assert FAKE_KEY not in captured.err
    assert FAKE_KEY not in captured.out
    assert FAKE_URL not in captured.err
    assert not (tmp_path / config.QWEN).exists()


def test_the_cli_refuses_a_model_that_is_not_the_pinned_one(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any):
    """§4.3: ``A2A_LH_LLM_MODEL`` must be exactly the pinned id of the model run."""
    monkeypatch.setenv(host_model.ENV_MODEL, config.DEEPSEEK)
    monkeypatch.setenv(host_model.ENV_URL, FAKE_URL)
    monkeypatch.setenv(host_model.ENV_KEY, FAKE_KEY)
    monkeypatch.setattr(mmr, "HttpTransport", no_transport)
    code = mmr.main(["--phase", mmr.PHASE_MAIN, "--model", config.QWEN,
                     "--out", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert host_model.ENV_MODEL in captured.err
    assert "must be exactly " + config.QWEN in captured.err
    assert FAKE_KEY not in captured.err


def test_the_cli_refuses_a_model_whose_turn_has_not_come(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any):
    """§9.3: the run order is qwen, deepseek, glm; a later model may not start first."""
    monkeypatch.setenv(host_model.ENV_MODEL, config.DEEPSEEK)
    monkeypatch.setenv(host_model.ENV_URL, FAKE_URL)
    monkeypatch.setenv(host_model.ENV_KEY, FAKE_KEY)
    monkeypatch.setattr(mmr, "HttpTransport", no_transport)
    code = mmr.main(["--phase", mmr.PHASE_MAIN, "--model", config.DEEPSEEK,
                     "--out", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert config.QWEN in captured.err
    assert "section 9.3" in captured.err
    assert FAKE_KEY not in captured.err
    assert FAKE_URL not in captured.err
    assert not (tmp_path / config.DEEPSEEK).exists()


#: The live phases of §15: the trial and the main run must both name ``--out``.
LIVE_CLI_PHASES = (mmr.PHASE_PILOT, mmr.PHASE_MAIN)


@pytest.mark.parametrize("phase", LIVE_CLI_PHASES)
def test_a_live_phase_refuses_a_missing_out_directory(
        phase: str, monkeypatch: pytest.MonkeyPatch, capsys: Any):
    """§13: a live phase without ``--out`` would write to a directory a reboot clears.

    The refusal comes before the environment check and before any transport, ledger
    or output file: the patch raises if ``HttpTransport`` is constructed at all.
    """
    monkeypatch.setenv(host_model.ENV_MODEL, config.QWEN)
    monkeypatch.setenv(host_model.ENV_URL, FAKE_URL)
    monkeypatch.setenv(host_model.ENV_KEY, FAKE_KEY)
    monkeypatch.setattr(mmr, "HttpTransport", no_transport)
    code = mmr.main(["--phase", phase, "--model", config.QWEN])
    captured = capsys.readouterr()
    assert code == 2
    assert "--out" in captured.err
    assert "persistent" in captured.err
    assert "share" in captured.err
    assert "ledger" in captured.err
    assert phase in captured.err
    assert FAKE_KEY not in captured.err
    assert FAKE_KEY not in captured.out
    assert FAKE_URL not in captured.err
    assert FAKE_URL not in captured.out


def test_a_live_phase_accepts_an_explicit_out_directory(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any):
    """§13: with ``--out`` the command passes the new check and fails later, on the key.

    The key is deleted, so the pinned-environment refusal of §4.3 is the message;
    nothing in it may read as the ``--out`` refusal, which proves the check passed.
    """
    monkeypatch.setenv(host_model.ENV_MODEL, config.QWEN)
    monkeypatch.setenv(host_model.ENV_URL, FAKE_URL)
    monkeypatch.delenv(host_model.ENV_KEY, raising=False)
    code = mmr.main(["--phase", mmr.PHASE_MAIN, "--model", config.QWEN,
                     "--out", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert host_model.ENV_KEY in captured.err
    assert "--out" not in captured.err
    assert "persistent" not in captured.err
    assert FAKE_KEY not in captured.err
    assert FAKE_URL not in captured.err
    assert not (tmp_path / config.QWEN).exists()


def test_replay_still_accepts_a_missing_out_directory(
        monkeypatch: pytest.MonkeyPatch, capsys: Any):
    """§14: replay keeps its old default; it may write to a temporary directory."""
    monkeypatch.setenv(host_model.ENV_MODEL, config.QWEN)
    monkeypatch.setenv(host_model.ENV_URL, FAKE_URL)
    monkeypatch.setenv(host_model.ENV_KEY, FAKE_KEY)
    monkeypatch.setattr(mmr, "HttpTransport", no_transport)
    code = mmr.main(["--phase", mmr.PHASE_REPLAY, "--model", config.QWEN])
    captured = capsys.readouterr()
    assert code == 2
    assert "--calls-dir" in captured.err
    assert "persistent" not in captured.err
    assert FAKE_KEY not in captured.err
    assert FAKE_URL not in captured.err


def test_the_parser_does_not_bake_in_an_out_default():
    """§13: ``--out`` has no parser-time default, so ``main`` can refuse a live phase."""
    args = mmr.build_parser().parse_args(["--phase", "replay", "--model", config.QWEN])
    assert args.out is None
    assert mmr.build_parser().parse_args(
        ["--phase", "main", "--model", config.QWEN, "--out", "/tmp/x"]).out == Path("/tmp/x")


# ---------------------------------------------------------------------------
# 8. No key, URL or header in any artifact or in the output (§14)
# ---------------------------------------------------------------------------

#: Field names that no status or summary document may carry (§14).
FORBIDDEN_FIELDS = ("url", "key", "headers", "api_key", "authorization", "region", "account")


def field_names(value: Any) -> List[str]:
    """Every field name of a nested JSON document."""
    names: List[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            names.append(str(key))
            names.extend(field_names(item))
    elif isinstance(value, list):
        for item in value:
            names.extend(field_names(item))
    return names


def test_no_file_and_no_output_carries_the_key_or_the_url(
        tmp_path: Path, capsys: Any):
    """§14: a failing phase of a transport with credentials leaks neither one."""
    transport = SecretTransport(failing=True)
    phase = run_phase(config.QWEN, tmp_path, transport=transport, progress=True)
    captured = capsys.readouterr()
    for text in (captured.out, captured.err):
        assert FAKE_KEY not in text
        assert FAKE_URL not in text
    for path in tmp_path.rglob("*"):
        if not path.is_file():
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        assert FAKE_KEY not in body, str(path)
        assert FAKE_URL not in body, str(path)
    target = phase_path(tmp_path, config.QWEN)
    status = read_json(target / mmr.STATUS_FILE)
    summary = read_json(target / mmr.SUMMARY_FILE)
    for document in (status, summary):
        assert not [name for name in field_names(document) if name in FORBIDDEN_FIELDS]
    assert phase.status["missing_triples"] == [
        {"tool": ONE_TRIPLE[0][0], "seed": ONE_TRIPLE[0][1], "run": ONE_TRIPLE[0][2]}
    ]


def test_a_halt_message_carries_no_key_and_no_url(tmp_path: Path):
    """§14: ``_scrubbed`` removes the credentials of the transport from a stop detail."""
    phase = run_phase(config.QWEN, tmp_path, transport=SecretThinkingTransport())
    target = phase_path(tmp_path, config.QWEN)
    status = read_json(target / mmr.STATUS_FILE)
    message = status["stop_detail"]["message"]
    assert status["stop_detail"]["class"] == "ThinkingContentHalt"
    assert message and FAKE_KEY not in message and FAKE_URL not in message
    for path in tmp_path.rglob("*"):
        if not path.is_file():
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        assert FAKE_KEY not in body, str(path)
        assert FAKE_URL not in body, str(path)


# ---------------------------------------------------------------------------
# 9. §13 item 2: any artifact file of a phase refuses a restart, not only status.json
# ---------------------------------------------------------------------------


def test_a_killed_phase_without_status_refuses_a_rerun(tmp_path: Path):
    """§13: a process killed mid-phase leaves artifacts, so a rerun must not append.

    The reviewer's reproduction: deleting nothing but ``status.json`` (which a
    killed process never wrote) made a second start append a second ``runs.jsonl``
    row and charge the shared ledger a second time.
    """
    out = tmp_path / "killed"
    run_phase(config.QWEN, out)
    target = phase_path(out, config.QWEN)
    assert len(read_rows(target / lr.RUNS_FILE)) == 1
    assert len(read_rows(target / mmr.DIVERGENCE_FILE)) == 6
    spend_before = read_json(Path(out) / mmr.LEDGER_FILE)["spend_cny"]
    # A killed process never wrote the end-of-phase status; the other files remain.
    (target / mmr.STATUS_FILE).unlink()
    problem = mmr.run_order_problem(out, config.QWEN, mmr.PHASE_MAIN)
    assert problem
    assert config.QWEN in problem and mmr.PHASE_MAIN in problem and str(target) in problem
    assert lr.RUNS_FILE in problem or lr.JOURNAL_FILE in problem
    assert "resumes no run" in problem or "restarts no phase" in problem
    with pytest.raises(ValueError) as raised:
        run_phase(config.QWEN, out)
    message = str(raised.value)
    assert config.QWEN in message and str(target) in message
    assert lr.RUNS_FILE in message or lr.JOURNAL_FILE in message
    assert "resumes no run" in message or "restarts no phase" in message
    # Nothing was appended and nothing was charged again (§13).
    assert len(read_rows(target / lr.RUNS_FILE)) == 1
    assert len(read_rows(target / mmr.DIVERGENCE_FILE)) == 6
    assert read_json(Path(out) / mmr.LEDGER_FILE)["spend_cny"] == spend_before


def test_a_lone_journal_refuses_a_start(tmp_path: Path):
    """§13: the journal alone already marks a phase directory as started."""
    out = tmp_path / "journal-only"
    target = phase_path(out, config.QWEN)
    target.mkdir(parents=True)
    (target / lr.JOURNAL_FILE).write_text(
        json.dumps({"event": "call", "model_id": config.QWEN}) + "\n",
        encoding="utf-8",
    )
    assert mmr.existing_phase_artifacts(target) == [lr.JOURNAL_FILE]
    problem = mmr.run_order_problem(out, config.QWEN, mmr.PHASE_MAIN)
    assert problem and lr.JOURNAL_FILE in problem
    transport = ModelTransport()
    with pytest.raises(ValueError):
        run_phase(config.QWEN, out, transport=transport)
    # The transport was never called and the ledger gained nothing (§13, §14).
    assert transport.bodies == []
    assert not (Path(out) / mmr.LEDGER_FILE).exists()
    assert read_rows(target / lr.JOURNAL_FILE)


def test_a_missing_or_empty_phase_directory_is_not_a_refusal(tmp_path: Path):
    """§13: only an artifact file refuses; a missing or empty directory may start."""
    out = tmp_path / "empty-ok"
    target = phase_path(out, config.QWEN)
    assert mmr.run_order_problem(out, config.QWEN, mmr.PHASE_MAIN) == ""
    target.mkdir(parents=True)
    assert mmr.existing_phase_artifacts(target) == []
    assert mmr.run_order_problem(out, config.QWEN, mmr.PHASE_MAIN) == ""
    status = run_phase(config.QWEN, out).status
    assert status["completed_runs"] == len(ONE_TRIPLE)
    assert len(read_rows(target / lr.RUNS_FILE)) == 1


# ---------------------------------------------------------------------------
# 10. The §5.6 hook: the secondary plan and its skip rule
# ---------------------------------------------------------------------------


def test_the_secondary_plan_has_twenty_packets_with_a_fixed_writer_and_alternating_reader():
    """§5.6: ten packets per tool, qwen writes, the reader alternates."""
    plan = mmr.secondary_plan()
    assert len(plan) == 2 * SECONDARY_PER_TOOL
    assert [entry["tool"] for entry in plan] == (
        ["web_search_timeout"] * SECONDARY_PER_TOOL
        + ["rate_limited_api_429"] * SECONDARY_PER_TOOL
    )
    assert [entry["j"] for entry in plan] == list(range(SECONDARY_PER_TOOL)) * 2
    assert all(entry["writer"] == config.QWEN for entry in plan)
    assert [entry["reader"] for entry in plan] == (
        [config.DEEPSEEK, config.GLM] * (SECONDARY_PER_TOOL // 2)
    ) * 2
    assert len({entry["packet_id"] for entry in plan}) == len(plan)


def test_the_secondary_analysis_is_eligible_after_three_complete_main_runs(
        three_complete: Path):
    """§5.6: nothing in the way of the optional analysis, which still carries no verdict."""
    ledger = ledger_of(three_complete)
    status = mmr.secondary_status(three_complete, ledger)
    assert status["status"] == "eligible"
    assert "section 5.6" in status["note"]


def test_the_secondary_analysis_is_skipped_when_a_main_run_is_missing(tmp_path: Path):
    """§5.6: the optional analysis needs the main run of every model."""
    out = tmp_path / "partial"
    run_phase(config.QWEN, out)
    run_phase(config.DEEPSEEK, out)
    status = mmr.secondary_status(out, ledger_of(out))
    assert status["status"] == "skipped"
    assert config.GLM in status["reason"]


def test_the_secondary_analysis_is_skipped_when_the_ledger_has_stopped(
        three_complete: Path, tmp_path: Path):
    """§13: after a stop no cap is raised, so no additional call is planned."""
    stopped = tmp_path / "stopped-ledger.json"
    stopped.write_text(json.dumps({"stopped": STOP_COST_CAP}), encoding="utf-8")
    ledger = SharedLedger(stopped, clock=fixed_ledger_moment)
    status = mmr.secondary_status(three_complete, ledger)
    assert status["status"] == "skipped"
    assert STOP_COST_CAP in status["reason"]
