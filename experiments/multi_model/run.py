"""Run loop and CLI of experiment 5 (``docs/PREREG_MULTI_MODEL.md`` §4.4, §5.5, §5.6, §7, §9.3, §13, §14, §15).

Experiment 5 measures ``derive_match_rate`` of the three pinned models of §4.3 on
the experiment-4 registered sample (§9.3), one model per process, and adds three
divergence-packet classes outside the structured 40-packet stream (§5.5). This
module is the run loop that drives the unchanged experiment-4 runner
(``experiments/llm_host/run.py``) once per model:

- one model is bound into the experiment-4 modules for the whole phase
  (``experiments.multi_model.binding.bind_model``, §4.3), so the request bytes,
  the recorded calls and the bootstrap seed all belong to that model (§12);
- every model call of the phases goes through ``MultiModelClient``
  (``experiments.multi_model.guard``): the pinned model id, the thinking-content
  halt and the rejected-fixed-field halt of §4.3 and §13;
- a run's divergence calls (§5.5) are recorded calls that are **not** inserted in
  the 40-packet stream, so they change no arm's ``total_tokens`` (§7) while their
  provider-reported usage is charged to the shared ledger (§13);
- all three models, the trial and the main run share **one** ledger
  (``<out>/ledger.json``, §13): there are no per-model caps.

Output layout (§13, §14)::

    <out>/ledger.json                        one ledger for every model
    <out>/<model_id>/<phase>/runs.jsonl      the per-run records (complete runs)
    <out>/<model_id>/<phase>/calls.jsonl     structured calls of complete runs
    <out>/<model_id>/<phase>/divergence_calls.jsonl
    <out>/<model_id>/<phase>/aborted_calls.jsonl
    <out>/<model_id>/<phase>/calls_journal.jsonl
    <out>/<model_id>/<phase>/orphaned_calls.jsonl
    <out>/<model_id>/<phase>/status.json
    <out>/<model_id>/<phase>/summary.json
    <out>/cross_model.json                   the §8.5 cross-model label

No run is resumed (§13 item 2: "no run is resumed or restarted"), so a phase
directory that already holds **any artifact file** is refused with
``ValueError``; ``status.json`` is written only at the end of a phase, so a
process killed mid-phase may leave the other files (``runs.jsonl``,
``calls_journal.jsonl``, ``divergence_calls.jsonl``, ...) without a status. A
``stop_runner`` event writes the status only and returns without analysis (§13).
Nothing here is normative: it is not part of ``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from experiments.llm_host import model as host_model
from experiments.llm_host import run as lr
from experiments.llm_host.model import (
    CostCapReached,
    HttpTransport,
    ReplayTransport,
    RunAborted,
    StopRunner,
    replay_clock,
)
from experiments.llm_host.tools import TOOL_RATE_LIMIT, TOOL_TIMEOUT, TOOLS

from . import config
from .binding import bind_model, current_model
from .divergence import (
    DIVERGENCE_CLASSES,
    SECONDARY_PER_TOOL,
    divergence_packets,
    user_message,
    writer_packet,
)
from .gate import (
    CROSS_UNDETERMINED,
    REASON_COST_CAP,
    STOP_COST_CAP,
    STOP_RUNNER,
    cross_model_label,
    divergence_match_rates,
    gate_mark,
    gate_status,
    model_slot,
)
from .guard import MultiModelClient, environment_problem
from .ledger import NullSharedLedger, SharedLedger
from .report import REPORT_FILE, write_report, write_repo_artifacts

__all__ = [
    "DEFAULT_OUT",
    "DIVERGENCE_FILE",
    "PHASE_ARTIFACTS",
    "PHASE_CROSS",
    "PHASE_PILOT",
    "PHASE_MAIN",
    "PHASE_REPLAY",
    "PHASE_REPORT",
    "artifact_refusal",
    "cross_model",
    "existing_phase_artifacts",
    "journal_end",
    "main",
    "replay_model",
    "run_model_phase",
    "run_order_problem",
    "secondary_plan",
    "secondary_status",
]

#: Live phases reuse experiment 4's phase names (§15: the trial and the main run).
PHASE_PILOT = lr.PHASE_PILOT
PHASE_MAIN = lr.PHASE_MAIN
PHASE_REPLAY = lr.PHASE_REPLAY
#: The subcommand that only reads the phase directories and writes one label (§8.5).
PHASE_CROSS = "cross-model"
#: The subcommand that only reads OUT and writes the results report (§15 step 5).
PHASE_REPORT = "report"
PHASES = (PHASE_PILOT, PHASE_MAIN, PHASE_REPLAY, PHASE_CROSS, PHASE_REPORT)
LIVE_PHASES = (PHASE_PILOT, PHASE_MAIN)

DEFAULT_OUT = Path("/tmp/multi_model")

#: Artifact names inside ``<out>/<model_id>/<phase>``; the other names (``runs.jsonl``,
#: ``calls.jsonl``, ``aborted_calls.jsonl``, ``calls_journal.jsonl``,
#: ``orphaned_calls.jsonl``, ``status.json``) are the experiment-4 constants (``lr``).
DIVERGENCE_FILE = "divergence_calls.jsonl"
SUMMARY_FILE = lr.SUMMARY_FILE
STATUS_FILE = lr.STATUS_FILE
CROSS_FILE = "cross_model.json"
LEDGER_FILE = "ledger.json"

#: The registered artifact names of a live phase directory (§13, §14). The guard of
#: §13 item 2 refuses a restart on **any** regular file of the directory, so this
#: tuple documents the names a complete phase writes; it is not a whitelist.
PHASE_ARTIFACTS = (
    lr.RUNS_FILE,
    lr.CALLS_FILE,
    DIVERGENCE_FILE,
    lr.ABORTED_FILE,
    lr.JOURNAL_FILE,
    lr.ORPHANED_FILE,
    STATUS_FILE,
    SUMMARY_FILE,
)

#: §14 provenance: the host of every model slot is the experiment-4 naive host.
HOST_DESCRIPTION = ("naive_host with the strategy model of PREREG_MULTI_MODEL.md section 4.3")
#: The trial of §15 step 3 is not part of the analysis and changes no rule.
PILOT_NOTE = (
    "PILOT - not part of the analysis; the trial numbers are not used to change any rule, "
    "N, margin, prompt, model, price, FX rate, reference answer or planning value "
    "(PREREG_MULTI_MODEL.md section 15)."
)
#: The text of the analysis bootstrap seed that is rewritten per model (§12).
BOOTSTRAP_SEED_TEXT = "stable_int('llmhost-bootstrap', "


# ---------------------------------------------------------------------------
# Small helpers (§13, §14)
# ---------------------------------------------------------------------------


def _counts_by_tool(triples: Iterable[Tuple[str, int, int]]) -> Dict[str, int]:
    """How many triples of a phase belong to each tool (the status block of §13)."""
    counts: Dict[str, int] = {tool: 0 for tool in TOOLS}
    for tool, _seed, _run in triples:
        counts[tool] = counts.get(tool, 0) + 1
    return counts


def _labelled(records: Iterable[Dict[str, Any]], phase: str, group: str, date_str: str,
              model_id: str) -> List[Dict[str, Any]]:
    """Experiment-4 provenance plus ``model_id`` and the divergence flag (§13, §14).

    The divergence flag is kept when the record already carries it (a divergence
    call row) and is ``False`` for a structured call of the 40-packet stream.
    """
    rows = lr.annotate(records, phase, group, date_str)
    for row in rows:
        row["model_id"] = model_id
        row.setdefault("divergence", False)
    return rows


def journal_end(journal_path: Any, session: int, phase: str, tool: str, seed: int, run: int,
                attempt: int, group: str, model_id: str) -> None:
    """``lr.journal_end`` plus the model id and the divergence flag of this run (§13).

    The experiment-4 end marker carries no model id, but every line of a
    multi-model journal has to name the model it belongs to, because the runs of
    the three models share the layout of the phase directories (§9.3, §13, §14).
    The marker is therefore appended here, with the fields of
    ``experiments.llm_host.run.journal_end`` and the two extra ones.
    """
    lr.append_journal(Path(journal_path), {
        "event": lr.EVENT_RUN_END,
        "session": int(session),
        "phase": phase,
        "tool": tool,
        "seed": int(seed),
        "run": int(run),
        "attempt": int(attempt),
        "group": group,
        "model_id": model_id,
        "divergence": False,
    })


def _derive_status(record: Dict[str, Any], params: Dict[str, Any]) -> str:
    """``error``, ``params`` or ``empty``: the experiment-4 per-call status (§14)."""
    if record.get("kind") == "derive_error":
        return "error"
    return "params" if params else "empty"


def divergence_row(record: Dict[str, Any], packet: Any, model_id: str) -> Dict[str, Any]:
    """One recorded divergence call with the fields of §5.5 and §14.

    The row is the call record plus the model id, the divergence flag, the packet
    class and index (for analysis only, never seen by an arm), the packet id, the
    triple, the frozen reference answer and the derived parameters. ``match`` is
    the exact equality of ``parsed_params`` with the reference, the comparison of
    experiment 4 §8.3 that §5.5 reuses.
    """
    params = host_model.parse_reply(record["reply_text"]) if record.get("kind") == "ok" else {}
    row = dict(record)
    row["model_id"] = model_id
    row["divergence"] = True
    row["divergence_class"] = packet.cls
    row["k"] = int(packet.k)
    row["packet_id"] = packet.packet["id"]
    row["tool"] = packet.tool
    row["seed"] = int(packet.seed)
    row["run"] = int(packet.run)
    row["reference"] = dict(packet.reference)
    row["parsed_params"] = params
    row["match"] = params == packet.reference
    row["derive_status"] = _derive_status(record, params)
    return row


# ---------------------------------------------------------------------------
# One model's phase (§5.5, §7, §13, §15)
# ---------------------------------------------------------------------------


def phase_dir_of(out_dir: Any, model_id: str, phase: str) -> Path:
    """``<out>/<model_id>/<phase>``: one directory per model and phase (§13)."""
    return Path(out_dir) / config.check_model(model_id) / phase


def existing_phase_artifacts(target: Any) -> List[str]:
    """The sorted names of every regular file already inside a phase directory (§13).

    The guard of §13 item 2 ("no run is resumed or restarted") must not look for
    ``status.json`` alone: that file is written only at the end of a phase, so a
    process killed mid-phase leaves ``runs.jsonl``, ``calls_journal.jsonl``,
    ``divergence_calls.jsonl`` and the other files of :data:`PHASE_ARTIFACTS`
    behind without a status. Every regular file of the directory therefore counts
    as an artifact, including a leftover ``*.tmp`` write; subdirectories are not
    artifacts. A path that is not a directory returns ``[]``.

    The shared ledger ``<out>/ledger.json`` lives in the *output* directory, not
    in the phase directory: the pilot and the main run of several models share one
    ledger by design (§13), so it is never inspected here.
    """
    path = Path(target)
    if not path.is_dir():
        return []
    return sorted(entry.name for entry in path.iterdir() if entry.is_file())


def artifact_refusal(model_id: str, phase: str, target: Any,
                     artifacts: Sequence[str]) -> str:
    """The refusal message of §13 item 2 for a phase directory that holds files.

    It names the model, the phase, the directory and the existing file names, and
    cites the prereg. It never carries a key, a URL or a header (§14).
    """
    return (
        "refusing to start "
        + model_id
        + " "
        + phase
        + ": "
        + str(target)
        + " already holds "
        + ", ".join(artifacts)
        + "; PREREG_MULTI_MODEL.md section 13 resumes no run and restarts no phase, so "
        "a phase directory holding any artifact file is never restarted"
    )


def _refuse_existing_artifacts(model_id: str, phase: str, target: Path) -> None:
    """Raise ``ValueError`` when the phase directory already holds any file (§13)."""
    artifacts = existing_phase_artifacts(target)
    if artifacts:
        raise ValueError(artifact_refusal(model_id, phase, target, artifacts))


def run_model_phase(
    model_id: str,
    phase: str,
    out_dir: Any,
    transport: Any,
    ledger: Any,
    order: Optional[Sequence[Tuple[str, int, int]]] = None,
    sleep: Callable[[float], None] = time.sleep,
    date_str: Optional[str] = None,
    clock: Optional[Any] = None,
    progress: bool = True,
    journal_phase: Optional[str] = None,
) -> Dict[str, Any]:
    """Run one phase of one model and write its artifacts; returns the status (§13).

    The whole phase runs inside ``bind_model(model_id)``, so the experiment-4
    modules build this model's request bytes, record this model's calls and seed
    this model's bootstrap (§4.3, §12).

    No run is resumed: a phase directory that already holds **any artifact file**
    is refused with ``ValueError``, because §13 item 2 says that after a stop "no
    run is resumed or restarted". ``status.json`` is written only at the end of a
    phase, so a killed process may leave ``runs.jsonl``, ``calls_journal.jsonl``,
    ``divergence_calls.jsonl`` and the other files without a status
    (:func:`existing_phase_artifacts`); refusing on those too keeps a later start
    from appending a second copy of every completed run and charging the ledger
    twice. A triple is rerun at most once (§13, the experiment-4 infrastructure
    rule), and no model is ever substituted for another: a configuration halt
    stops the phase (§4.3, §13).

    ``journal_phase`` is the phase recorded on the rows when it differs from the
    directory phase; a replay uses it. Progress lines name the model, the triple
    and the token total, never a key or a URL (§14).
    """
    model = config.check_model(model_id)
    target = phase_dir_of(out_dir, model, phase)
    # The guard runs before any write or mkdir that would itself create an artifact
    # (creating an empty directory is fine); §13 item 2.
    _refuse_existing_artifacts(model, phase, target)
    target.mkdir(parents=True, exist_ok=True)
    stamp = date_str or lr.today_str()
    recorded_phase = journal_phase or phase
    triples = list(order) if order is not None else lr.order_of(phase)
    total = len(triples)
    runs_path = target / lr.RUNS_FILE
    calls_path = target / lr.CALLS_FILE
    divergence_path = target / DIVERGENCE_FILE
    aborted_path = target / lr.ABORTED_FILE
    journal_path = target / lr.JOURNAL_FILE

    runs: List[Dict[str, Any]] = []
    divergence_rows: List[Dict[str, Any]] = []
    missing: List[Tuple[str, int, int]] = []
    incomplete: List[Tuple[str, int, int]] = []
    attempted: List[Tuple[str, int, int]] = []
    stop_reason: Optional[str] = None
    stop_detail: Optional[Dict[str, Any]] = None
    seen_dates: List[str] = []

    with bind_model(model):
        session = lr.journal_session(journal_path)
        # The calls of a process killed before its run attempt ended are orphans (§13).
        lr.reconcile_journal(target)

        for index, (tool, seed, run) in enumerate(triples, start=1):
            attempted.append((tool, seed, run))
            attempt = 0
            while True:
                attempt += 1
                inner = lr._journal_sink(journal_path, recorded_phase, tool, seed, run, attempt,
                                         session, stamp)

                def sink(record: Dict[str, Any], inner: Any = inner) -> None:
                    """Every journal line of this model carries its id and the flag (§13)."""
                    row = dict(record)
                    row["model_id"] = model
                    row.setdefault("divergence", False)
                    inner(row)

                client = MultiModelClient(model, transport, ledger, sleep, clock, on_record=sink)
                record, trace, error, partial = lr._run_once(tool, seed, run, client)
                div_rows: List[Dict[str, Any]] = []
                if error is None:
                    # §5.5, §7: the run's six divergence calls are recorded calls that
                    # are not inserted in the 40-packet stream, so no arm's total_tokens
                    # changes; their usage reaches the shared ledger through client.call.
                    for packet in divergence_packets(tool, seed, run):
                        body = host_model.request_body(user_message(packet))
                        try:
                            call = client.call(body)
                        except (RunAborted, CostCapReached, StopRunner) as failure:
                            error = failure
                            break
                        row = divergence_row(call, packet, model)
                        sink(row)  # written to the journal at once (§13)
                        div_rows.append(row)
                if error is None:
                    record["model_id"] = model
                    lr.append_jsonl(runs_path, [record])
                    rows = _labelled(trace, recorded_phase, lr.GROUP_COMPLETE, stamp, model)
                    lr.append_jsonl(calls_path, rows)
                    seen_dates.extend(str(row["date"]) for row in rows)
                    div_complete = lr.annotate(div_rows, recorded_phase, lr.GROUP_COMPLETE, stamp)
                    lr.append_jsonl(divergence_path, div_complete)
                    runs.append(record)
                    divergence_rows.extend(div_complete)
                    journal_end(journal_path, session, recorded_phase, tool, seed, run, attempt,
                                lr.GROUP_COMPLETE, model)
                    if progress:
                        calls = (record.get("calls") or {}).get("n_calls", 0)
                        print(
                            "model "
                            + model
                            + f" run {index}/{total} {tool} seed={seed} run={run} "
                            + f"calls={calls} divergence={len(div_rows)} "
                            + f"tokens_total={ledger.tokens_total}",
                            flush=True,
                        )
                    break
                discarded = list(partial) + list(trace) + div_rows
                if isinstance(error, (StopRunner, CostCapReached)):
                    # §13 item 3: the run in progress is discarded; nothing is retried
                    # and no model is substituted.
                    lr.append_jsonl(aborted_path,
                                    _labelled(discarded, recorded_phase, lr.GROUP_DISCARDED,
                                              stamp, model))
                    journal_end(journal_path, session, recorded_phase, tool, seed, run, attempt,
                                lr.GROUP_DISCARDED, model)
                    stop_reason = lr.STOP_RUNNER if isinstance(error, StopRunner) else \
                        lr.REASON_COST_CAP
                    stop_detail = {
                        "class": type(error).__name__,
                        "message": lr._scrubbed(error, transport),
                    }
                    incomplete.append((tool, seed, run))
                    break
                lr.append_jsonl(aborted_path,
                                _labelled(discarded, recorded_phase, lr.GROUP_ABORTED, stamp,
                                          model))
                journal_end(journal_path, session, recorded_phase, tool, seed, run, attempt,
                            lr.GROUP_ABORTED, model)
                if attempt == 1:
                    continue  # §13: the triple is rerun once from scratch
                missing.append((tool, seed, run))
                break
            if stop_reason is not None:
                break

        not_run = [triple for triple in triples
                   if triple not in attempted]

        calls_rows = lr.read_jsonl(calls_path)
        distinct = len({row.get("request_sha256") for row in calls_rows})
        reconciled = lr.reconcile_journal(target)
        status: Dict[str, Any] = {
            "phase": phase,
            "model_id": model,
            "host_model_name": config.host_model_name(model),
            "date": stamp,
            "completed_runs": len(runs),
            "completed_by_tool": _counts_by_tool(
                (str(row.get("tool")), int(row.get("seed") or 0), int(row.get("run") or 0))
                for row in runs
            ),
            "total_triples": total,
            "skipped_complete_triples": 0,
            "missing_triples": lr._triples(missing),
            "missing_runs": len(missing),
            "incomplete_triples": lr._triples(incomplete),
            "not_run_triples": lr._triples(not_run),
            "stop_reason": stop_reason,
            "stop_detail": stop_detail,
            "resumed": False,
            "divergence_calls": len(divergence_rows),
            "ledger": ledger.as_dict(),
            "distinct_calls": distinct,
            "trace_records": len(calls_rows),
            "orphaned_calls": reconciled["orphaned_calls"],
            "orphaned_tokens": reconciled["orphaned_tokens"],
        }
        if stop_reason == lr.STOP_RUNNER:
            # §13: a configuration halt stops the runner without analysis.
            lr.write_json(target / STATUS_FILE, status)
            return status

        # §12: the analysis runs inside the binding, so the bootstrap seed is this model's.
        result = lr._analyse_runs(runs, len(missing), stop_reason, phase)
        dates = {"min": min(seen_dates) if seen_dates else None,
                 "max": max(seen_dates) if seen_dates else None}
        # §8.4: the gate reads the divergence rows of this phase only.
        rates = divergence_match_rates(divergence_rows, phase=recorded_phase)
        summary: Dict[str, Any] = {
            "experiment": "multi_model",
            "prereg": config.PREREG_PATH,
            "prereg_merge_sha": config.PREREG_MERGE_SHA,
            "provider": config.PROVIDER,
            "model_id": model,
            "host_model_name": config.host_model_name(model),
            "phase": phase,
            "date": stamp,
            "dates": dates,
            "commit": lr.git_commit(),
            "host": HOST_DESCRIPTION,
            "analysis": result,
            "headline_rule": result["decision"]["headline_rule"],
            # The experiment-4 per-class call figures are a control, never a gate input.
            "structured_derive_match": result["calls"],
            "divergence": rates,
            "gate_mark": gate_mark(rates) if phase == PHASE_MAIN else None,
            "gate_status": gate_status(rates),
            "status": status,
        }
        if phase == PHASE_PILOT:
            summary["pilot_note"] = PILOT_NOTE
        write_summary(target / SUMMARY_FILE, summary, model)
        lr.write_json(target / STATUS_FILE, status)
    return status


def write_summary(path: Path, summary: Dict[str, Any], model_id: str) -> None:
    """Write ``summary.json``, stating the per-model bootstrap seed actually used (§12).

    ``analyse`` describes its bootstrap seed as ``stable_int('llmhost-bootstrap',
    contrast)``, the experiment-4 seed. Inside ``bind_model`` the seed of model
    ``M`` is ``stable_int('llmhost-bootstrap', M, contrast)``, so the description in
    the summary text is rewritten to the seed that was used. The document never
    carries a URL, a key, a header, a region or an account field (§14).
    """
    text = json.dumps(summary, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    text = text.replace(BOOTSTRAP_SEED_TEXT, BOOTSTRAP_SEED_TEXT + "'" + model_id + "', ")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Replay from recorded calls (§4.4, §14)
# ---------------------------------------------------------------------------


def _recorded_phase(rows: Sequence[Dict[str, Any]]) -> str:
    """The phase recorded on the rows of a calls file, or ``main`` (§13)."""
    for row in rows:
        phase = row.get("phase")
        if isinstance(phase, str) and phase:
            return phase
    return PHASE_MAIN


def _complete_rows(path: Path) -> List[Dict[str, Any]]:
    """The ``complete`` group of a calls file, as experiment 4's replay reads it (§13)."""
    return [row for row in lr.read_jsonl(path) if row.get("group") == lr.GROUP_COMPLETE]


def replay_model(model_id: str, calls_dir: Any, out_dir: Any) -> Dict[str, Any]:
    """Re-simulate one model's recorded calls; writes ``<out>/<model>/<phase>``.

    Only recorded calls are used: ``ReplayTransport`` answers from the
    ``calls.jsonl`` and ``divergence_calls.jsonl`` of ``calls_dir`` (the phase
    directory of the live run), the ledger is a ``NullSharedLedger`` and the clock
    is ``replay_clock``, which records no call time (§14), so the replay makes no
    model call, has no cap and invents no ``called_at``. It rebuilds
    ``runs.jsonl`` and the divergence match rates from the recorded calls alone.
    """
    source = Path(calls_dir)
    structured = _complete_rows(source / lr.CALLS_FILE)
    divergence = _complete_rows(source / DIVERGENCE_FILE)
    if not structured:
        raise ValueError(
            "refusing to replay: " + str(source / lr.CALLS_FILE)
            + " carries no record of the complete group"
        )
    triples = lr.replay_order(
        (str(row.get("tool")), int(row.get("seed") or 0), int(row.get("run") or 0))
        for row in lr.read_jsonl(source / lr.RUNS_FILE)
    )
    phase = _recorded_phase(structured)
    return run_model_phase(
        model_id,
        phase,
        out_dir,
        ReplayTransport(list(structured) + list(divergence)),
        NullSharedLedger(),
        order=triples,
        sleep=lambda _seconds: None,
        clock=replay_clock,
        progress=False,
        journal_phase=phase,
    )


# ---------------------------------------------------------------------------
# The run order of §9.3 and §13
# ---------------------------------------------------------------------------


def run_order_problem(out_dir: Any, model_id: str, phase: str) -> str:
    """``""`` when this model may start its phase, else the reason it may not (§9.3, §13).

    §9.3 fixes the run order (``qwen-plus-2025-12-01``, then
    ``deepseek-v4.1-flash``, then ``glm-5.2``) and §13 says that after a stop no
    run is resumed and no cap is raised. A model may therefore start when the
    shared ledger has not stopped, its own phase directory holds **no artifact
    file** at all (``status.json`` is written only at phase end, so a killed
    process may leave the other files: :func:`existing_phase_artifacts`), and
    every earlier model has a ``status.json`` for the same phase without a
    ``stop_reason``. The message names variables, models and paths of the
    workspace, never a key or a URL (§14).
    """
    model = config.check_model(model_id)
    out = Path(out_dir)
    ledger_doc = lr.read_json(out / LEDGER_FILE)
    if isinstance(ledger_doc, dict) and ledger_doc.get("stopped"):
        return (
            "refusing to start "
            + model
            + " "
            + phase
            + ": the shared ledger has stopped ("
            + str(ledger_doc.get("stopped"))
            + "); PREREG_MULTI_MODEL.md section 13 resumes no run and raises no cap"
        )
    target = phase_dir_of(out, model, phase)
    artifacts = existing_phase_artifacts(target)
    if artifacts:
        return artifact_refusal(model, phase, target, artifacts)
    for earlier in config.MODELS[:config.MODELS.index(model)]:
        previous = lr.read_json(phase_dir_of(out, earlier, phase) / STATUS_FILE)
        if not isinstance(previous, dict):
            return (
                "refusing to start "
                + model
                + " "
                + phase
                + ": the earlier model "
                + earlier
                + " has no status.json for this phase; the run order of section 9.3 is "
                + ", ".join(config.MODELS)
            )
        if previous.get("stop_reason"):
            return (
                "refusing to start "
                + model
                + " "
                + phase
                + ": the earlier model "
                + earlier
                + " stopped with "
                + str(previous.get("stop_reason"))
                + "; section 13 resumes no run after a stop"
            )
    return ""


# ---------------------------------------------------------------------------
# The §8.5 cross-model label
# ---------------------------------------------------------------------------


def _main_attempted_all(status: Dict[str, Any]) -> bool:
    """Whether a main phase attempted every triple of its order without a stop (§8.5).

    The realised count is compared with the ``total_triples`` the status records,
    so a short order (a test order, or a phase run with ``order``) is handled the
    same way as the 40 registered triples of §9.3.
    """
    total = int(status.get("total_triples") or 0)
    attempted = (int(status.get("completed_runs") or 0)
                 + int(status.get("missing_runs") or 0)
                 + int(status.get("skipped_complete_triples") or 0))
    return bool(
        total
        and attempted >= total
        and not status.get("incomplete_triples")
        and not status.get("not_run_triples")
        and status.get("stop_reason") is None
    )


def cross_model(out_dir: Any) -> Dict[str, Any]:
    """Build and write ``<out>/cross_model.json``, the §8.5 label of the three models.

    Each model slot reads ``<out>/<model>/main/status.json`` and ``summary.json``
    of the main run; a model without a status is *not run* (§8.5). The label
    needs one slot per model, so a model that never started takes the reason of
    the stop that closed the experiment.
    """
    out = Path(out_dir)
    slots: List[Dict[str, Any]] = []
    for model in config.MODELS:
        target = phase_dir_of(out, model, PHASE_MAIN)
        status = lr.read_json(target / STATUS_FILE)
        summary = lr.read_json(target / SUMMARY_FILE)
        if not isinstance(status, dict):
            slots.append(model_slot(model, main_attempted_all=False, stop_reason=None,
                                    headline_rule=None, rates=None))
            continue
        if not isinstance(summary, dict):
            summary = {}
        stop = status.get("stop_reason")
        slots.append(model_slot(
            model,
            main_attempted_all=_main_attempted_all(status),
            stop_reason=stop if stop in (None, STOP_COST_CAP, STOP_RUNNER) else None,
            headline_rule=summary.get("headline_rule"),
            rates=summary.get("divergence"),
        ))
    label = cross_model_label(slots)
    lr.write_json(out / CROSS_FILE, label)
    return label


# ---------------------------------------------------------------------------
# The §5.6 hook: the optional secondary analysis, never run by this code
# ---------------------------------------------------------------------------


def secondary_plan() -> List[Dict[str, Any]]:
    """The 20 planned secondary packets of §5.6, no call made.

    ``qwen-plus-2025-12-01`` writes the packet, the reader alternates between
    ``deepseek-v4.1-flash`` (even ``j``) and ``glm-5.2`` (odd ``j``), ten packets
    per tool. The packet itself comes from ``divergence.writer_packet`` on the
    disjoint writer stream, so nothing here touches a model.
    """
    plan: List[Dict[str, Any]] = []
    for tool in (TOOL_TIMEOUT, TOOL_RATE_LIMIT):
        for j in range(SECONDARY_PER_TOOL):
            packet = writer_packet(tool, j)
            plan.append({
                "tool": tool,
                "j": j,
                "writer": config.QWEN,
                "reader": config.DEEPSEEK if j % 2 == 0 else config.GLM,
                "packet_id": packet["id"],
                "packet_class": DIVERGENCE_CLASSES[0],
            })
    return plan


def secondary_status(out_dir: Any, ledger: Any, planned_calls: int = 40) -> Dict[str, Any]:
    """Whether the optional §5.6 analysis may be started, and why not.

    It is skipped when any model's main run is not a complete main run without a
    stop, when the shared ledger has stopped, or when the planned calls would
    break the §13 cap check (priced at the dearest output rate). Being eligible is
    all this code reports: §5.6 is optional and carries no verdict.
    """
    out = Path(out_dir)
    for model in config.MODELS:
        status = lr.read_json(phase_dir_of(out, model, PHASE_MAIN) / STATUS_FILE)
        if not isinstance(status, dict):
            return {"status": "skipped",
                    "reason": "the main run of " + model + " is missing (section 9.3)"}
        if status.get("stop_reason"):
            return {"status": "skipped",
                    "reason": "the main run of " + model + " stopped with "
                              + str(status.get("stop_reason")) + " (section 13)"}
        if not _main_attempted_all(status):
            return {"status": "skipped",
                    "reason": "the main run of " + model + " is not a complete main run "
                              "without a stop (section 13)"}
    as_dict = ledger.as_dict() if hasattr(ledger, "as_dict") else {}
    if as_dict.get("stopped"):
        return {"status": "skipped",
                "reason": "the shared ledger has stopped (" + str(as_dict.get("stopped"))
                          + "); section 13 raises no cap"}
    spend = float(as_dict.get("spend_cny") or 0.0)
    reserve = config.reserve_cny(config.GLM, None)
    if spend + planned_calls * reserve > config.CAP_CNY:
        return {"status": "skipped",
                "reason": "the planned " + str(planned_calls) + " calls at the dearest output "
                          "price would exceed the shared cap of section 13"}
    return {"status": "eligible",
            "note": "not run by this code; optional, no verdict "
                    "(PREREG_MULTI_MODEL.md section 5.6)"}


# ---------------------------------------------------------------------------
# The CLI (§9.3, §14, §15)
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """The argument parser of ``python3 -m experiments.multi_model.run`` (§9.3, §15).

    ``--out`` has no parser-time default: ``main`` refuses a live phase (``pilot``,
    ``main``) that omits it and applies ``DEFAULT_OUT`` only to replay and
    ``cross-model``, which may still write to a temporary directory.
    """
    parser = argparse.ArgumentParser(
        prog="python3 -m experiments.multi_model.run",
        description="Run loop, replay and cross-model label of experiment 5: one pinned "
                    "model per invocation (PREREG_MULTI_MODEL.md sections 4.3, 9.3 and 13).",
    )
    parser.add_argument("--phase", choices=list(PHASES), required=True,
                        help="pilot, main, replay, cross-model or report")
    parser.add_argument("--model", default=None,
                        help="the pinned id to run; required for pilot, main and replay")
    parser.add_argument("--out", type=Path, default=None,
                        help="output directory; required for pilot, main and report (a "
                             "persistent directory shared by the trial and the main run), "
                             "optional for replay (default " + str(DEFAULT_OUT) + ")")
    parser.add_argument("--calls-dir", type=Path, default=None,
                        help="replay input: the phase directory of a live run")
    parser.add_argument("--report-out", type=Path, default=None,
                        help="report only: the directory that receives "
                             + REPORT_FILE + "; it may not lie inside --out")
    parser.add_argument("--write-repo", action="store_true",
                        help="report only: also copy the results file set into --repo-root")
    parser.add_argument("--repo-root", type=Path, default=None,
                        help="report only: the repository root of --write-repo "
                             "(default: this checkout)")
    return parser


def _model_argument(args: argparse.Namespace) -> Optional[str]:
    """The pinned model of a one-model command, or ``None`` after printing why not."""
    if args.model is None:
        print(
            "refusing to start: --model is required for --phase " + args.phase
            + "; every live phase runs exactly one pinned model of section 4.3",
            file=sys.stderr,
        )
        return None
    try:
        return config.check_model(args.model)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return None


def _live_command(args: argparse.Namespace) -> int:
    """One live phase of one model; 2 when it may not start, else 0 or 3 on a stop."""
    model = _model_argument(args)
    if model is None:
        return 2
    problem = environment_problem(model)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    problem = run_order_problem(args.out, model, args.phase)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    transport = HttpTransport()
    ledger = SharedLedger(Path(args.out) / LEDGER_FILE)
    try:
        status = run_model_phase(model, args.phase, args.out, transport, ledger)
    except ValueError as error:
        print(lr._scrubbed(error, transport), file=sys.stderr)
        return 2
    stop = status.get("stop_reason")
    return 3 if stop in (STOP_RUNNER, STOP_COST_CAP) else 0


def _replay_command(args: argparse.Namespace) -> int:
    """Rebuild one model's phase from its recorded calls; no model call (§4.4, §14)."""
    model = _model_argument(args)
    if model is None:
        return 2
    if args.calls_dir is None:
        print("refusing to replay: --phase replay needs --calls-dir PATH", file=sys.stderr)
        return 2
    try:
        status = replay_model(model, args.calls_dir, args.out)
    except ValueError as error:
        print(lr._scrubbed(error), file=sys.stderr)
        return 2
    stop = status.get("stop_reason")
    return 3 if stop in (STOP_RUNNER, STOP_COST_CAP) else 0


def _report_command(args: argparse.Namespace) -> int:
    """Render the results report from OUT; no model call and no recomputation (§15)."""
    if args.report_out is None:
        print("refusing to render: --phase report needs --report-out DIR", file=sys.stderr)
        return 2
    try:
        path = write_report(args.out, args.report_out)
        if args.write_repo:
            write_repo_artifacts(args.out, path, args.repo_root)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point: live phases refuse to start without ``--out`` or the pinned environment.

    A live phase (``pilot``, ``main``) must name ``--out``: the directory has to be
    persistent, because after a reboot a temporary directory would be gone and the
    shared cap of section 13 would be recomputed from zero. The trial and the main
    run share the same directory, so every call is charged to one ledger. Replay and
    ``cross-model`` may omit ``--out`` and keep the ``DEFAULT_OUT`` default.

    No key, URL or header is ever printed: the messages name variables, models and
    paths only. The return code is 0 for a clean phase, 2 for a refusal and 3 for a
    phase that stopped (§13).
    """
    args = build_parser().parse_args(argv)
    if args.phase == PHASE_REPORT:
        if args.out is None:
            print(
                "refusing to render: --out is required for --phase report; it names the "
                "OUT directory of the run and is opened read-only",
                file=sys.stderr,
            )
            return 2
        return _report_command(args)
    if args.phase in LIVE_PHASES and args.out is None:
        print(
            "refusing to start: --out is required for --phase " + args.phase
            + "; it must be a persistent directory that a reboot does not clear, "
            "because the trial and the main run share the same directory so that "
            "every call is charged to one ledger (PREREG_MULTI_MODEL.md section 13)",
            file=sys.stderr,
        )
        return 2
    if args.out is None:
        args.out = DEFAULT_OUT
    if args.phase == PHASE_CROSS:
        print(json.dumps(cross_model(args.out), ensure_ascii=False, indent=1, sort_keys=True))
        return 0
    if args.phase == PHASE_REPLAY:
        return _replay_command(args)
    return _live_command(args)


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
