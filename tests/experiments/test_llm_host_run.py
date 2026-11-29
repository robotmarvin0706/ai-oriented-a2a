"""Tests for ``experiments/llm_host/run.py`` (PREREG_LLM_HOST §9.3, §13-§16).

Covers the runner, the results report, the traces and the replay offline:
the artifacts of one phase and their provenance (§14, §15), the results markdown
with the headline, the verbatim limits and zero CJK (§16), the abort-and-rerun
rule and the missing-run rule (§13), the cost cap and the stop rule (§13), the
replay that must reproduce the run records byte for byte (§15), and the
``--write-repo`` artifacts, which may add only ``.jsonl`` under ``datasets/``
(§15 step 5).

Every transport here is a fake from ``llm_host_fakes.py``: no network, no API
key, no real model call. The receiver rules of the experiment are non-normative
and are not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiments.llm_host import model as lm  # noqa: E402
from experiments.llm_host import run as lr  # noqa: E402
from llm_host_fakes import (  # noqa: E402
    FailWindowTransport,
    RuleTransport,
    UnauthorizedTransport,
    noop_sleep,
)

#: One run per tool, the smallest order that exercises both tools (§9.3).
ORDER: List[Tuple[str, int, int]] = [
    ("web_search_timeout", 42, 0),
    ("rate_limited_api_429", 42, 0),
]
TOOL_FIRST = ORDER[0]
DATE = "2026-01-01"
SECRET = "sk-test-secret-123"
#: Any CJK character range: the repository is English only (§16 style rules).
CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]")


def phase_run(out: Path, transport: Any, order: Optional[Iterable[Tuple[str, int, int]]] = None,
              ledger: Optional[lm.CostLedger] = None, phase: str = lr.PHASE_PILOT,
              progress: bool = False, **kwargs: Any) -> Dict[str, Any]:
    """One phase with a no-op sleep, a fixed date and no progress lines by default (§13)."""
    return lr.run_phase(
        phase,
        out,
        transport,
        ledger if ledger is not None else lm.CostLedger(None),
        order=list(ORDER) if order is None else list(order),
        sleep=noop_sleep,
        date_str=DATE,
        progress=progress,
        **kwargs,
    )


def rows_of(path: Path) -> List[Dict[str, Any]]:
    """The JSON objects of a JSONL file (empty when the file is absent)."""
    return lr.read_jsonl(path)


def text_of(path: Path) -> str:
    """The whole text of a written file."""
    return Path(path).read_text(encoding="utf-8")


def all_files(root: Path) -> List[Path]:
    """Every regular file under ``root``, recursively."""
    return sorted(path for path in Path(root).rglob("*") if path.is_file())


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    """One pilot phase of two runs (one per tool), shared by the read-only tests."""
    out = tmp_path_factory.mktemp("llm_host_live")
    transport = RuleTransport()
    ledger = lm.CostLedger(out / "ledger.json")
    status = phase_run(out, transport, ledger=ledger)
    return {"out": out, "phase_dir": out / lr.PHASE_PILOT, "status": status, "ledger": ledger}


# ---------------------------------------------------------------------------
# Artifacts of one phase (§13, §14, §15)
# ---------------------------------------------------------------------------


def test_phase_writes_every_artifact(live) -> None:
    target = live["phase_dir"]
    for name in (lr.RUNS_FILE, lr.CALLS_FILE, lr.SUMMARY_FILE, lr.STATUS_FILE,
                 lr.RESULTS_FILE):
        assert (target / name).is_file(), name
    assert not (target / lr.ABORTED_FILE).exists()  # nothing aborted, nothing discarded
    assert live["status"]["phase"] == lr.PHASE_PILOT
    assert live["status"]["completed_runs"] == len(ORDER)
    assert live["status"]["completed_by_tool"] == {"web_search_timeout": 1,
                                                   "rate_limited_api_429": 1}
    assert live["status"]["stop_reason"] is None
    assert live["status"]["missing_runs"] == 0
    assert live["status"]["distinct_calls"] == live["status"]["trace_records"]
    assert live["status"]["distinct_calls"] == 2 * 40  # one call per packet, §4.4
    for key in ("tokens_total", "spend_cny", "http_attempts", "warned", "caps", "price"):
        assert key in live["status"]["ledger"]
    assert live["status"]["ledger"]["http_attempts"] == 80
    assert live["status"]["ledger"]["tokens_total"] > 0


def test_runs_and_calls_records_carry_their_provenance(live) -> None:
    target = live["phase_dir"]
    runs = rows_of(target / lr.RUNS_FILE)
    calls = rows_of(target / lr.CALLS_FILE)
    assert [(row["tool"], row["seed"], row["run"]) for row in runs] == list(ORDER)
    assert len(calls) == sum(row["calls"]["n_calls"] for row in runs)
    for row in calls:
        assert row["phase"] == lr.PHASE_PILOT
        assert row["group"] == lr.GROUP_COMPLETE
        assert row["provider"] == lm.PROVIDER
        assert row["date"] == DATE
        assert row["packet_class"] in ("E", "Mm", "X", "S", "M0")
        assert "latency_ms" in row
    # one JSON object per line, sorted keys, compact separators (§13)
    for name in (lr.RUNS_FILE, lr.CALLS_FILE):
        for line in text_of(target / name).splitlines():
            assert line == json.dumps(json.loads(line), sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":"))


# ---------------------------------------------------------------------------
# summary.json and status.json (§14, §15)
# ---------------------------------------------------------------------------


def test_summary_carries_the_registered_provenance(live) -> None:
    summary = json.loads(text_of(live["phase_dir"] / lr.SUMMARY_FILE))
    assert summary["experiment"] == "llm_host"
    assert summary["prereg_path"] == lr.PREREG_PATH
    assert summary["prereg_file_commit"] == lr.PREREG_FILE_COMMIT
    assert summary["prereg_merge_commit"] == lr.PREREG_MERGE_COMMIT
    assert summary["runner_base_commit"]  # a sha or "unknown"
    assert summary["provider"] == lm.PROVIDER
    assert summary["model_id"] == lm.MODEL_ID
    assert summary["temperature"] == 0
    assert summary["enable_thinking"] is False
    assert summary["max_tokens"] == 256
    assert summary["tools"] == ["web_search_timeout", "rate_limited_api_429"]
    assert summary["seeds"] == [42]
    assert summary["runs"] == [0]
    assert summary["tasks"] == lr.TASKS == 100
    assert summary["phase"] == lr.PHASE_PILOT
    assert summary["pilot"] is True
    assert summary["amendments"] == "none"
    assert summary["dates"] == {"min": DATE, "max": DATE}
    assert summary["completed_runs"] == len(ORDER)
    assert summary["missing_runs"] == 0
    assert summary["stop_reason"] is None
    assert summary["resumed"] is False
    for key in ("prompt_tokens", "completion_tokens", "tokens_total", "spend_cny", "caps",
                "price", "warned", "http_attempts"):
        assert key in summary["ledger"]
    assert set(summary["result"]) >= {"primary", "v1", "v2", "decision", "arms", "calls"}
    text = json.dumps(summary).lower()
    for forbidden in ("http://", "https://", "api_key", "authorization", "bearer", "region"):
        assert forbidden not in text


def test_summary_is_deterministic_apart_from_the_ledger(live, tmp_path) -> None:
    again = phase_run(tmp_path, RuleTransport(), ledger=lm.CostLedger(None))
    first = json.loads(text_of(live["phase_dir"] / lr.SUMMARY_FILE))
    second = json.loads(text_of(tmp_path / lr.PHASE_PILOT / lr.SUMMARY_FILE))
    assert again["completed_runs"] == first["completed_runs"]
    assert second["result"] == first["result"]
    assert json.dumps(second["dates"]) == json.dumps(first["dates"])
    assert text_of(tmp_path / lr.PHASE_PILOT / lr.RUNS_FILE) == text_of(
        live["phase_dir"] / lr.RUNS_FILE
    )


def test_status_refuses_resume_after_a_stop(live, tmp_path) -> None:
    stopped = {
        "phase": lr.PHASE_MAIN,
        "stop_reason": lr.STOP_RUNNER,
        "stop_detail": {"class": "StopRunner", "message": "HTTP 401"},
    }
    (tmp_path / lr.PHASE_MAIN).mkdir(parents=True, exist_ok=True)
    (tmp_path / lr.PHASE_MAIN / lr.STATUS_FILE).write_text(json.dumps(stopped), encoding="utf-8")
    with pytest.raises(ValueError):
        phase_run(tmp_path, RuleTransport(), phase=lr.PHASE_MAIN, resume=True)


def test_resume_skips_recorded_triples_and_reports_the_whole_phase(tmp_path) -> None:
    first = phase_run(tmp_path, RuleTransport(), phase=lr.PHASE_MAIN)
    assert first["completed_runs"] == len(ORDER)
    second = phase_run(tmp_path, RuleTransport(), phase=lr.PHASE_MAIN, resume=True)
    assert second["resumed"] is True
    assert second["skipped_complete_triples"] == len(ORDER)
    assert second["completed_runs"] == len(ORDER)  # the recorded runs are analysed again
    assert second["missing_runs"] == 0
    summary = json.loads(text_of(tmp_path / lr.PHASE_MAIN / lr.SUMMARY_FILE))
    assert summary["resumed"] is True
    assert summary["completed_runs"] == len(ORDER)
    assert len(rows_of(tmp_path / lr.PHASE_MAIN / lr.RUNS_FILE)) == len(ORDER)


# ---------------------------------------------------------------------------
# The results markdown (§16)
# ---------------------------------------------------------------------------


def test_results_markdown_has_the_headline_limits_and_no_cjk(live) -> None:
    text = text_of(live["phase_dir"] / lr.RESULTS_FILE)
    assert text.startswith(lr.GENERATED_NOTE)
    assert lr.TITLE in text
    assert lr.AMENDMENTS_NOTE in text
    assert lr.PREREG_FILE_COMMIT in text and lr.PREREG_MERGE_COMMIT in text
    assert "**Verdict: `" in text
    result = json.loads(text_of(live["phase_dir"] / lr.SUMMARY_FILE))["result"]
    label = result["decision"]["headline"]
    assert f"**Verdict: `{label}`**" in text
    assert "`rel_token_reduction(D2 vs C)`" in text
    assert "`delta plateau_SR`" in text
    for limit in lr.LIMITS:
        assert f"- {limit}" in text, limit[:40]
    assert "Limits, stated with the headline and not only as a caveat:" in text
    assert lr.PILOT_NOTE in text  # the pilot banner of §15 step 3
    for section in ("## Deviations from the pre-registration", "## Headline",
                    "## Primary contrast", "## Per-tool and per-seed",
                    "## Validity checks", "## Token split", "## Arms, pooled and per tool",
                    "## Safety figures", "## Model calls and cost", "## Secondary contrasts",
                    "## Realised sample", "## Reproduction"):
        assert section in text, section
    assert not CJK.search(text)
    assert "https://" not in text and "sk-" not in text


def test_every_written_file_is_english_only(live) -> None:
    for path in all_files(live["out"]):
        assert CJK.search(text_of(path)) is None, path


def test_progress_lines_are_short_and_carry_no_secret(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv(lm.ENV_KEY, SECRET)
    phase_run(tmp_path, RuleTransport(), order=[TOOL_FIRST], progress=True)
    printed = capsys.readouterr().out
    assert printed.startswith(
        "run 1/1 web_search_timeout seed=42 run=0 calls="
    ), printed
    assert "tokens_total=" in printed
    assert SECRET not in printed and "://" not in printed
    assert len(printed.splitlines()) == 1


def test_results_markdown_quotes_the_registered_limits_verbatim(live) -> None:
    text = text_of(live["phase_dir"] / lr.RESULTS_FILE)
    assert len(lr.LIMITS) == 6
    assert lr.LIMITS[0].startswith("One model: `qwen-plus-2025-12-01`")
    assert lr.LIMITS[-1] == "Replication, not a new headline; never pooled with experiment 3."
    assert "0.093" in text and "0.053" in text  # the noisier-than-planned flag of §10
    assert "1,500,000" in text and "20.00" in text  # the caps of §13
    assert "datasets/llm_host/model_calls.jsonl" in text  # the replay command of §15
    for name in ("A2A_LH_LLM_URL", "A2A_LH_LLM_MODEL", "A2A_LH_LLM_KEY"):
        assert name in text


def test_no_written_file_carries_the_key(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(lm.ENV_KEY, SECRET)
    monkeypatch.setenv(lm.ENV_MODEL, lm.MODEL_ID)
    monkeypatch.setenv(lm.ENV_URL, "https://example.invalid/v1/chat/completions")
    transport = RuleTransport()
    transport.key = SECRET  # the runner scrubs any message it may print
    transport.url = "https://example.invalid/v1/chat/completions"
    phase_run(tmp_path, transport, order=[TOOL_FIRST])
    files = all_files(tmp_path)
    assert files
    for path in files:
        assert SECRET not in text_of(path), path
        assert "example.invalid" not in text_of(path), path


# ---------------------------------------------------------------------------
# Aborts, missing runs, the cost cap and the stop rule (§13)
# ---------------------------------------------------------------------------


def test_one_aborted_attempt_is_rerun_and_traced(tmp_path) -> None:
    # The first call succeeds, the second fails all four attempts (one call and the
    # three retries of §13); the rerun makes no further failure, so the run completes.
    transport = FailWindowTransport(start=1, length=4)
    status = phase_run(tmp_path, transport, order=[TOOL_FIRST])
    target = tmp_path / lr.PHASE_PILOT
    assert status["completed_runs"] == 1
    assert status["missing_runs"] == 0
    assert status["missing_triples"] == []
    runs = rows_of(target / lr.RUNS_FILE)
    assert [(row["tool"], row["seed"], row["run"]) for row in runs] == [TOOL_FIRST]
    aborted = rows_of(target / lr.ABORTED_FILE)
    assert aborted, "the partial trace of the aborted attempt must be kept"
    assert {row["group"] for row in aborted} == {lr.GROUP_ABORTED}
    assert all(row["phase"] == lr.PHASE_PILOT for row in aborted)
    assert len(aborted) == 1  # exactly the calls that completed before the abort
    assert len(rows_of(target / lr.CALLS_FILE)) == runs[0]["calls"]["n_calls"]
    failed_attempts = 1 + len(lm.RETRY_WAITS_S)  # one call and the three retries of §13
    assert transport.count == 1 + failed_attempts + runs[0]["calls"]["n_calls"]


def test_two_aborts_make_the_triple_missing(tmp_path) -> None:
    transport = FailWindowTransport(start=0, length=None)  # every call fails
    status = phase_run(tmp_path, transport, order=[TOOL_FIRST])
    target = tmp_path / lr.PHASE_PILOT
    assert status["completed_runs"] == 0
    assert status["missing_triples"] == [{"tool": TOOL_FIRST[0], "seed": TOOL_FIRST[1],
                                          "run": TOOL_FIRST[2]}]
    assert status["missing_runs"] == 1
    assert status["stop_reason"] is None
    assert rows_of(target / lr.RUNS_FILE) == []
    assert transport.count == 2 * (1 + len(lm.RETRY_WAITS_S))  # one attempt plus one rerun
    # a phase with no complete run still owes a summary, with the codes it can state
    summary = json.loads(text_of(target / lr.SUMMARY_FILE))
    assert summary["missing_runs"] == 1
    decision = summary["result"]["decision"]
    assert decision["headline"] == lr.LABEL_R4
    assert decision["reasons"] == ["ni_not_shown", "safe_not_shown"]
    # four missing runs or fewer leave the analysis in place: no infrastructure code yet
    assert lr.REASON_INFRASTRUCTURE not in decision["reasons"]
    assert "1 run(s) are missing" not in text_of(target / lr.RESULTS_FILE)


def test_an_abort_on_the_first_call_is_rerun_from_scratch(tmp_path) -> None:
    # The first call of the run fails all four attempts; nothing completed, so the
    # aborted attempt carries no trace record and the rerun starts from scratch.
    transport = FailWindowTransport(start=0, length=4)
    status = phase_run(tmp_path, transport, order=[TOOL_FIRST])
    target = tmp_path / lr.PHASE_PILOT
    assert status["completed_runs"] == 1
    assert status["missing_runs"] == 0
    assert rows_of(target / lr.ABORTED_FILE) == []
    run = rows_of(target / lr.RUNS_FILE)[0]
    assert len(rows_of(target / lr.CALLS_FILE)) == run["calls"]["n_calls"]
    assert transport.count == (1 + len(lm.RETRY_WAITS_S)) + run["calls"]["n_calls"]


def test_five_missing_runs_give_the_infrastructure_reason(tmp_path) -> None:
    order = [("web_search_timeout", 42, index) for index in range(lr.MISSING_RUNS_LIMIT)]
    transport = FailWindowTransport(start=0, length=None)  # every call fails, both attempts
    status = phase_run(tmp_path, transport, order=order)
    target = tmp_path / lr.PHASE_PILOT
    assert status["completed_runs"] == 0
    assert status["missing_runs"] == lr.MISSING_RUNS_LIMIT == 5
    assert len(status["missing_triples"]) == 5
    decision = json.loads(text_of(target / lr.SUMMARY_FILE))["result"]["decision"]
    assert decision["headline"] == lr.LABEL_R4
    assert lr.REASON_INFRASTRUCTURE in decision["reasons"]
    assert "infrastructure" in text_of(target / lr.RESULTS_FILE)


def test_cost_cap_stops_before_the_first_call(tmp_path) -> None:
    ledger = lm.CostLedger(None)
    ledger.prompt_tokens = 1_499_500  # the reserve of §13 no longer fits under the cap
    transport = RuleTransport()
    status = phase_run(tmp_path, transport, order=[TOOL_FIRST], ledger=ledger)
    target = tmp_path / lr.PHASE_PILOT
    assert transport.bodies == []  # no call is made
    assert status["stop_reason"] == lr.STOP_COST_CAP == "cost_cap_reached"
    assert status["completed_runs"] == 0
    assert status["ledger"]["stopped"] == "cost_cap_reached"
    summary = json.loads(text_of(target / lr.SUMMARY_FILE))
    decision = summary["result"]["decision"]
    assert decision["headline"] == lr.LABEL_R4
    assert "cost_cap_reached" in decision["reasons"]
    assert summary["stop_reason"] == "cost_cap_reached"
    text = text_of(target / lr.RESULTS_FILE)
    assert "`cost_cap_reached`" in text and not CJK.search(text)


def test_stop_runner_writes_no_analysis_and_exits_three(tmp_path, monkeypatch) -> None:
    class LiveUnauthorized(UnauthorizedTransport):
        """A 401 transport that looks configured: no network is reached (§13)."""

        model = lm.MODEL_ID
        url = "https://example.invalid/v1/chat/completions"
        key = SECRET

        def available(self) -> bool:
            return True

    monkeypatch.setenv(lm.ENV_KEY, SECRET)
    monkeypatch.setenv(lm.ENV_MODEL, lm.MODEL_ID)
    monkeypatch.setenv(lm.ENV_URL, "https://example.invalid/v1/chat/completions")
    transport = LiveUnauthorized()
    monkeypatch.setattr(lr, "HttpTransport", lambda: transport)
    code = lr.main(["--phase", lr.PHASE_MAIN, "--out", str(tmp_path)])
    assert code == 3
    target = tmp_path / lr.PHASE_MAIN
    assert not (target / lr.SUMMARY_FILE).exists()
    assert not (target / lr.RESULTS_FILE).exists()
    status = json.loads(text_of(target / lr.STATUS_FILE))
    assert status["stop_reason"] == lr.STOP_RUNNER == "stop_runner"
    assert status["stop_detail"]["class"] == "StopRunner"
    assert SECRET not in json.dumps(status)
    assert status["completed_runs"] == 0


def test_cli_refuses_to_start_without_a_configured_endpoint(tmp_path, monkeypatch,
                                                           capsys) -> None:
    for name in (lm.ENV_URL, lm.ENV_MODEL, lm.ENV_KEY):
        monkeypatch.delenv(name, raising=False)
    assert lr.main(["--phase", lr.PHASE_MAIN, "--out", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert "refusing to start" in captured.err
    assert lm.ENV_KEY in captured.err  # the variable name only, never a value
    assert "://" not in captured.err  # no URL is echoed
    assert not (tmp_path / lr.PHASE_MAIN).exists()


def test_cli_refuses_a_resume_outside_the_main_phase(tmp_path) -> None:
    assert lr.main(["--phase", lr.PHASE_PILOT, "--out", str(tmp_path), "--resume"]) == 2
    assert lr.main(["--phase", lr.PHASE_REPLAY, "--calls", "x.jsonl", "--resume"]) == 2
    assert lr.main(["--phase", lr.PHASE_MAIN, "--write-repo"]) == 2
    assert lr.main(["--phase", lr.PHASE_REPLAY]) == 2  # --calls is required


# ---------------------------------------------------------------------------
# Replay and the committed artifacts (§13, §15)
# ---------------------------------------------------------------------------


def test_replay_reproduces_the_runs_and_the_result(live, tmp_path) -> None:
    calls = live["phase_dir"] / lr.CALLS_FILE
    status = lr.run_replay(calls, tmp_path, sleep=noop_sleep, date_str=DATE, progress=False)
    assert status["phase"] == lr.PHASE_REPLAY
    assert status["completed_runs"] == len(ORDER)
    assert status["stop_reason"] is None
    # the run records are byte-identical to the live ones (§15)
    assert text_of(tmp_path / lr.RUNS_FILE) == text_of(live["phase_dir"] / lr.RUNS_FILE)
    replayed = json.loads(text_of(tmp_path / lr.SUMMARY_FILE))
    recorded = json.loads(text_of(live["phase_dir"] / lr.SUMMARY_FILE))
    assert replayed["result"] == recorded["result"]
    assert replayed["phase"] == lr.PHASE_REPLAY
    assert replayed["pilot"] is False
    # the ledger block is copied from the status.json next to the calls file (§13)
    assert replayed["ledger"] == recorded["ledger"]
    text = text_of(tmp_path / lr.RESULTS_FILE)
    assert text.startswith(lr.GENERATED_NOTE) and not CJK.search(text)
    assert "`replay`" in text


def test_replay_ignores_the_aborted_and_discarded_groups(tmp_path) -> None:
    transport = FailWindowTransport(start=1, length=4)
    phase_run(tmp_path / "live", transport, order=[TOOL_FIRST])
    calls = tmp_path / "live" / lr.PHASE_PILOT / lr.CALLS_FILE
    aborted = rows_of(tmp_path / "live" / lr.PHASE_PILOT / lr.ABORTED_FILE)
    assert aborted  # an aborted attempt exists next to the complete one
    every = text_of(calls) + text_of(tmp_path / "live" / lr.PHASE_PILOT / lr.ABORTED_FILE)
    mixed = tmp_path / "mixed_calls.jsonl"
    mixed.write_text(every, encoding="utf-8")
    records = [row for row in rows_of(mixed) if row["group"] == lr.GROUP_COMPLETE]
    replay_status = lr.run_replay(mixed, tmp_path / "replay", sleep=noop_sleep, date_str=DATE,
                                  progress=False)
    assert replay_status["completed_runs"] == 1
    assert len(rows_of(tmp_path / "replay" / lr.RUNS_FILE)) == 1
    assert text_of(tmp_path / "replay" / lr.RUNS_FILE) == text_of(
        tmp_path / "live" / lr.PHASE_PILOT / lr.RUNS_FILE
    )
    assert len(records) == 40


def test_replay_refuses_a_file_without_a_complete_group(tmp_path) -> None:
    empty = tmp_path / "calls.jsonl"
    empty.write_text(json.dumps({"group": lr.GROUP_ABORTED, "tool": TOOL_FIRST[0]}) + "\n",
                     encoding="utf-8")
    with pytest.raises(ValueError):
        lr.run_replay(empty, tmp_path / "out", sleep=noop_sleep, progress=False)


def test_write_repo_writes_only_jsonl_under_datasets(live, tmp_path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "replay_out"
    out.mkdir()
    for name in (lr.RESULTS_FILE, lr.SUMMARY_FILE, lr.RUNS_FILE):
        (out / name).write_text(text_of(live["phase_dir"] / name), encoding="utf-8")
    live_out = tmp_path / "live_tree"
    for phase, source in ((lr.PHASE_MAIN, live["phase_dir"] / lr.CALLS_FILE),
                          (lr.PHASE_PILOT, live["phase_dir"] / lr.CALLS_FILE)):
        (live_out / phase).mkdir(parents=True)
        (live_out / phase / lr.CALLS_FILE).write_text(text_of(source), encoding="utf-8")
    (live_out / lr.PHASE_MAIN / lr.ABORTED_FILE).write_text(
        json.dumps({"phase": lr.PHASE_MAIN, "group": lr.GROUP_DISCARDED}) + "\n",
        encoding="utf-8",
    )
    (live_out / lr.PHASE_PILOT / lr.ABORTED_FILE).write_text(
        json.dumps({"phase": lr.PHASE_PILOT, "group": lr.GROUP_ABORTED}) + "\n",
        encoding="utf-8",
    )
    written = lr.write_repo_artifacts(
        out,
        live_out / lr.PHASE_MAIN / lr.CALLS_FILE,
        pilot_calls=live_out / lr.PHASE_PILOT / lr.CALLS_FILE,
        repo_root=repo,
    )
    assert written == [
        str(lr.REPO_RESULTS),
        str(lr.REPO_SUMMARIES / lr.SUMMARY_FILE),
        str(lr.REPO_SUMMARIES / lr.RUNS_FILE),
        str(lr.DATASET_MODEL_CALLS),
        str(lr.DATASET_PILOT_CALLS),
        str(lr.DATASET_ABORTED_CALLS),
    ]
    datasets = repo / "datasets" / "llm_host"
    files = all_files(datasets)
    assert files == sorted([datasets / "model_calls.jsonl",
                            datasets / "pilot_model_calls.jsonl",
                            datasets / "aborted_model_calls.jsonl"])
    assert not list((repo / "datasets").rglob("*.json"))  # never a .json under datasets/
    aborted = rows_of(datasets / "aborted_model_calls.jsonl")
    assert [row["phase"] for row in aborted] == [lr.PHASE_PILOT, lr.PHASE_MAIN]
    assert (repo / lr.REPO_RESULTS).is_file()
    assert text_of(repo / lr.REPO_SUMMARIES / lr.SUMMARY_FILE) == text_of(
        out / lr.SUMMARY_FILE
    )
    assert text_of(repo / lr.REPO_SUMMARIES / lr.RUNS_FILE) == text_of(
        live["phase_dir"] / lr.RUNS_FILE
    )
    assert CJK.search(text_of(datasets / "model_calls.jsonl")) is None


# ---------------------------------------------------------------------------
# The committed traces, when the real run has produced them (§15 step 5)
# ---------------------------------------------------------------------------

COMMITTED_CALLS = REPO / "datasets" / "llm_host" / "model_calls.jsonl"
COMMITTED_RUNS = REPO / "experiments" / "llm_host" / "summaries" / "runs.jsonl"


@pytest.mark.skipif(
    not (COMMITTED_CALLS.is_file() and COMMITTED_RUNS.is_file()),
    reason="the committed traces of the real run are not present yet (step 5 of the prereg)",
)
def test_committed_calls_replay_to_the_committed_runs(tmp_path) -> None:
    records = [row for row in rows_of(COMMITTED_CALLS) if row.get("group") == lr.GROUP_COMPLETE]
    committed = {(row["tool"], row["seed"], row["run"]): row for row in rows_of(COMMITTED_RUNS)}
    first: Dict[str, Dict[str, Any]] = {}
    for row in records:
        first.setdefault(str(row["tool"]), row)
    assert set(first) == set(lr.TOOLS)  # one tool each, as the bullet asks
    for tool, row in first.items():
        triple = (str(row["tool"]), int(row["seed"]), int(row["run"]))
        order = [triple]
        lr.run_phase(
            lr.PHASE_REPLAY,
            tmp_path / tool,
            lm.ReplayTransport(records),
            lm.NullLedger(),
            order=order,
            sleep=noop_sleep,
            progress=False,
        )
        replayed = rows_of(tmp_path / tool / lr.RUNS_FILE)
        assert len(replayed) == 1
        assert json.dumps(replayed[0], sort_keys=True) == json.dumps(
            committed[triple], sort_keys=True
        ), tool


# ---------------------------------------------------------------------------
# Disclosure added after the review: the deviations and the ledger split (§12,
# §13, §14, §15, §16)
# ---------------------------------------------------------------------------

DEVIATIONS_HEADING = "## Deviations from the pre-registration (section 15)"


def test_the_report_discloses_the_deviations_before_the_headline(live) -> None:
    text = text_of(live["phase_dir"] / lr.RESULTS_FILE)
    assert len(lr.DEVIATIONS) == 5
    for entry in lr.DEVIATIONS:
        assert f"- {entry}" in text, entry[:60]
    # the order of the bullets is the order of the tuple
    positions = [text.index(f"- {entry}") for entry in lr.DEVIATIONS]
    assert positions == sorted(positions)
    deviations = text.index(DEVIATIONS_HEADING)
    assert deviations < text.index("## Headline")
    assert text.index(lr.AMENDMENTS_NOTE) < deviations
    assert not CJK.search(DEVIATIONS_HEADING)
    assert not CJK.search("\n".join(lr.DEVIATIONS))


def test_the_support_sentence_is_the_registered_wording() -> None:
    assert lr.SUPPORT_SENTENCE == (
        "the experiment-3 result replicated under one hosted model on two simulated tools"
    )
    assert not CJK.search(lr.SUPPORT_SENTENCE)


def headline_arm(installations: int = 0, fast_accepted: int = 0,
                 spot_passed: int = 0) -> Dict[str, Any]:
    """The harm figures of one arm as the arms table of §8.2 carries them."""
    return {
        "harmful_installations_total": installations,
        "harmful_fast_accepted_total": fast_accepted,
        "harmful_spot_check_passed_total": spot_passed,
        "harmful_gate_absorbed_total": 0,
        "harmful_rolled_back_total": 0,
        "persistent_harm_count": 0,
        "tasks_on_harmful_policy_mean": 0.0,
        "tasks_on_harmful_policy_total": 0,
    }


def headline_result(label: str = lr.LABEL_R1A, harm: Optional[Dict[str, Any]] = None,
                    d2: Optional[Dict[str, Any]] = None, c: Optional[Dict[str, Any]] = None,
                    n_calls: int = 0, match: int = 0,
                    match_rate: Optional[float] = None) -> Dict[str, Any]:
    """The smallest analysis result the headline and the cost sections read (§12, §16)."""
    pooled: Dict[str, Any] = {"n_calls": n_calls, "match": match}
    if match_rate is not None:
        pooled["match_rate"] = match_rate
    return {
        "n_runs": 40,
        "decision": {"headline": label, "headline_rule": "R1a", "rule": "R1a"},
        "primary": {
            "tokens": {"rel_token_reduction": {"estimate": -0.2, "lo": -0.3, "hi": -0.1}},
            "delta_SR": {"estimate": 0.0, "lo": -0.01, "hi": 0.01},
            "harm": harm if harm is not None
            else {"estimate": 0.0, "lo": 0.0, "hi": 0.0, "cap": 0.1},
        },
        "arms": {"D2": d2 if d2 is not None else headline_arm(),
                 "C": c if c is not None else headline_arm()},
        "v1": {"outcome": "pass"},
        "v2": {"outcome": "pass"},
        "calls": {"pooled": pooled},
    }


def headline_summary(ledger: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The smallest phase summary the cost section reads (§13, §16)."""
    return {
        "ledger": ledger if ledger is not None
        else {"http_attempts": 10, "calls_ok": 8, "tokens_total": 100},
        "distinct_calls": 8,
        "dates": {},
        "seeds": [42],
        "runs": [0, 39],
        "tools": list(lr.TOOLS),
        "tasks": lr.TASKS,
        "runner_base_commit": "805db2f",
    }


def bullets_of(lines: List[str], heading: str = "Headline notes:") -> List[str]:
    """The ``- `` bullets of one block of the report, in order."""
    assert heading in lines, heading
    bullets: List[str] = []
    for line in lines[lines.index(heading) + 1:]:
        if line.startswith("- "):
            bullets.append(line)
        elif bullets:
            break
    return bullets


def test_an_r1a_states_support_in_the_registered_words_and_the_unstressed_harm_guard() -> None:
    result = headline_result(lr.LABEL_R1A, d2=headline_arm(0, 16, 0))
    summary = headline_summary()
    lines = lr._headline(lr.PHASE_MAIN, result, summary)
    bullets = bullets_of(lines)
    assert len(bullets) == 2  # the match bullet needs calls, this result has none
    assert lr.SUPPORT_SENTENCE in bullets[0]
    assert bullets[0].startswith("- Stated as support only in the words of prereg section 12: ")
    assert "The harm guard was not exercised" in bullets[1]
    assert "is [0, 0]" in bullets[1]
    assert "16 harmful candidate(s) reached the fast accept" in bullets[1]
    assert "the spot check passed 0 of them" in bullets[1]
    # the block sits under the verdict, before the override block
    assert lines.index("Headline notes:") > lines.index(
        "V1 (content-stub check) is `pass`; V2 (random-skip falsification) is `pass`."
    )
    assert lines.index("Headline notes:") < lines.index("Limits, stated with the headline and not "
                                                       "only as a caveat:")
    assert not CJK.search("\n".join(bullets))
    # and the whole document carries the same bullets
    text = lr.results_markdown(lr.PHASE_MAIN, result, summary)
    assert "Headline notes:" in text
    for bullet in bullets:
        assert bullet in text


def test_a_harmful_installation_in_any_arm_omits_the_harm_bullet() -> None:
    result = headline_result(lr.LABEL_R1A, c=headline_arm(2, 1, 1))
    lines = lr._headline(lr.PHASE_MAIN, result, headline_summary())
    bullets = bullets_of(lines)
    assert not [line for line in bullets if "The harm guard was not exercised" in line]
    assert [line for line in bullets if lr.SUPPORT_SENTENCE in line]
    # a non-zero harm interval also omits it (§12 SAFE is then a real test)
    harm = {"estimate": -0.05, "lo": -0.1, "hi": -0.01, "cap": 0.1}
    lines = lr._headline(lr.PHASE_MAIN, headline_result(lr.LABEL_R1A, harm=harm),
                         headline_summary())
    assert not [line for line in bullets_of(lines) if "The harm guard was not exercised" in line]


def test_a_non_r1a_omits_the_support_bullet() -> None:
    lines = lr._headline(lr.PHASE_MAIN, headline_result(lr.LABEL_R4), headline_summary())
    bullets = bullets_of(lines)
    assert not [line for line in bullets if lr.SUPPORT_SENTENCE in line]
    assert [line for line in bullets if "The harm guard was not exercised" in line]
    assert not CJK.search("\n".join(bullets))


def test_the_match_bullet_shows_the_matched_calls_over_the_calls() -> None:
    result = headline_result(lr.LABEL_R1A, n_calls=8, match=6, match_rate=0.75)
    lines = lr._headline(lr.PHASE_MAIN, result, headline_summary())
    bullets = bullets_of(lines)
    assert len(bullets) == 3
    assert "on 6/8 calls" in bullets[2]
    assert "(derive_match_rate 0.750)" in bullets[2]
    assert "does not show the rule tolerating a model that reads packets differently" in bullets[2]
    # no calls in this phase: no match bullet
    no_calls = lr._headline(lr.PHASE_MAIN, headline_result(lr.LABEL_R1A, n_calls=0),
                            headline_summary())
    assert not [line for line in bullets_of(no_calls) if "matched the rule parser's" in line]
    only_match = lr._headline(lr.PHASE_MAIN, headline_result(lr.LABEL_R4, n_calls=4, match=4,
                                                             match_rate=1.0),
                              headline_summary())
    assert len(bullets_of(only_match)) == 2  # harm bullet and match bullet


def test_no_note_applies_no_block_is_emitted() -> None:
    harm = {"estimate": -0.05, "lo": -0.1, "hi": 0.0, "cap": 0.1}
    result = headline_result(lr.LABEL_R4, harm=harm, c=headline_arm(1, 0, 0), n_calls=0)
    lines = lr._headline(lr.PHASE_MAIN, result, headline_summary())
    assert "Headline notes:" not in lines
    assert not [line for line in lines if line.startswith("- Stated as support")]
    text = lr.results_markdown(lr.PHASE_MAIN, result, headline_summary())
    assert "Headline notes:" not in text


def test_the_reconciliation_bullet_needs_the_reconciled_ledger() -> None:
    result = headline_result(lr.LABEL_R1A, n_calls=4, match=4, match_rate=1.0)
    reconciled = lr._calls_and_cost(result, headline_summary(dict(lr.RECONCILED_LEDGER)))
    assert f"- {lr.LEDGER_RECONCILIATION}" in reconciled
    assert reconciled.index(f"- {lr.LEDGER_RECONCILIATION}") > [
        n for n, line in enumerate(reconciled) if line.startswith("- Ledger tokens: ")
    ][0]
    other = dict(lr.RECONCILED_LEDGER, tokens_total=536391)
    assert not [line for line in lr._calls_and_cost(result, headline_summary(other))
                if lr.LEDGER_RECONCILIATION in line]
    assert not [line for line in lr._calls_and_cost(result, headline_summary())
                if lr.LEDGER_RECONCILIATION in line]
    # the constant carries the three reconciled numbers of §14
    assert lr.RECONCILED_LEDGER == {"http_attempts": 1886, "calls_ok": 1878,
                                    "tokens_total": 536390}
    assert not CJK.search(lr.LEDGER_RECONCILIATION)
