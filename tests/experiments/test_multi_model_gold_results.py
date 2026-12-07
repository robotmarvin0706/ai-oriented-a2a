"""Gold CI tests for the committed experiment 5 results (PR B).

The results PR publishes the report, the per-model summaries, the cross-model and
ledger JSON, the trial status files and the model traces. These tests are the
offline regression net over those artifacts: they rebuild a temporary OUT tree
from the **committed** files only, re-render ``MULTI_MODEL_RESULTS.md`` with
``experiments/multi_model/report.py`` and compare it byte for byte with the
committed report, then replay every model from the committed traces and compare
the rebuilt ``runs.jsonl`` with the committed one.

Nothing here calls a model, opens a socket, reads a key or a URL, or reads the
official live OUT directory: the only inputs are files under this checkout, and
every write goes to a temporary directory.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.multi_model import config  # noqa: E402
from experiments.multi_model import report  # noqa: E402
from experiments.multi_model import run as mm_run  # noqa: E402

EXPERIMENT = REPO / "experiments" / "multi_model"
SUMMARIES = EXPERIMENT / "summaries"
DATASETS = REPO / "datasets" / "multi_model"
COMMITTED_REPORT = EXPERIMENT / report.REPORT_FILE

#: The run count of the main phase of every model (section 7 of the preregistration).
RUNS_PER_MODEL = 40
#: The per-model files of the published summaries directory.
SUMMARY_FILES = ("summary.json", "status.json", "runs.jsonl")
#: The per-model trace files of the published datasets directory.
TRACE_FILES = ("calls.jsonl", "divergence_calls.jsonl")


def copy_published(source: Path, target: Path) -> None:
    """Copy one committed file, failing loudly when it is missing."""
    assert source.is_file(), "missing committed results file " + str(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def build_gold_out(root: Path) -> Path:
    """Rebuild the OUT tree of experiment 5 from the committed files only.

    Layout of the run (``report.load_out``): ``<out>/<model>/main/`` holds
    ``summary.json``, ``status.json``, ``runs.jsonl``, ``calls.jsonl`` and
    ``divergence_calls.jsonl``; ``<out>/<model>/pilot/status.json`` is the
    published trial status; ``cross_model.json`` and ``ledger.json`` sit at the
    root of OUT. No other file is written, so nothing is regenerated.
    """
    out = Path(root) / "out"
    for model in config.MODELS:
        main = out / model / report.PHASE_MAIN
        for name in SUMMARY_FILES:
            copy_published(SUMMARIES / model / name, main / name)
        for name in TRACE_FILES:
            copy_published(DATASETS / model / name, main / name)
        copy_published(SUMMARIES / "live" / (model + "_pilot_status.json"),
                       out / model / report.PHASE_PILOT / "status.json")
    for name in (report.CROSS_FILE, report.LEDGER_FILE):
        copy_published(SUMMARIES / name, out / name)
    return out


@pytest.fixture(scope="module")
def gold_out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The OUT tree rebuilt from the committed files, built once per module."""
    return build_gold_out(tmp_path_factory.mktemp("gold"))


def test_gold_out_tree_is_built_from_the_published_files(gold_out: Path) -> None:
    """Every published input lands in the temporary OUT tree, and nothing else."""
    written = sorted(str(path.relative_to(gold_out)) for path in gold_out.rglob("*")
                     if path.is_file())
    expected = sorted(
        [str(Path(model) / report.PHASE_MAIN / name)
         for model in config.MODELS for name in SUMMARY_FILES + TRACE_FILES]
        + [str(Path(model) / report.PHASE_PILOT / "status.json") for model in config.MODELS]
        + [report.CROSS_FILE, report.LEDGER_FILE]
    )
    assert written == expected
    assert report.load_out(gold_out)["summaries"].keys() == set(config.MODELS)


def test_gold_report_regeneration_is_byte_identical(gold_out: Path, tmp_path: Path) -> None:
    """The committed report is exactly what the generator renders from these files."""
    if not COMMITTED_REPORT.is_file():
        pytest.skip("committed " + report.REPORT_FILE + " is absent on this branch")
    report_out = tmp_path / "report"
    path = report.write_report(gold_out, report_out)
    assert path == report_out / report.REPORT_FILE
    rendered = path.read_bytes()
    committed = COMMITTED_REPORT.read_bytes()
    assert hashlib.sha256(rendered).hexdigest() == hashlib.sha256(committed).hexdigest()
    assert rendered == committed
    assert rendered.decode("utf-8").splitlines()[0] == report.GENERATED_NOTE


def test_gold_report_regeneration_through_the_report_cli(gold_out: Path,
                                                         tmp_path: Path) -> None:
    """``--phase report`` renders the same bytes and exits 0."""
    if not COMMITTED_REPORT.is_file():
        pytest.skip("committed " + report.REPORT_FILE + " is absent on this branch")
    report_out = tmp_path / "cli-report"
    code = report.main(["--out", str(gold_out), "--report-out", str(report_out)])
    assert code == 0
    produced = (report_out / report.REPORT_FILE).read_bytes()
    assert produced == COMMITTED_REPORT.read_bytes()


def test_replay_of_each_model_rebuilds_the_committed_runs(gold_out: Path,
                                                          tmp_path: Path) -> None:
    """Each model replays from its committed traces and yields the same run records."""
    replay_out = tmp_path / "replay"
    for model in config.MODELS:
        status = mm_run.replay_model(model, gold_out / model / report.PHASE_MAIN,
                                     replay_out)
        assert status["model_id"] == model
        assert status["phase"] == report.PHASE_MAIN
        assert status["stop_reason"] is None
        assert status["completed_runs"] == RUNS_PER_MODEL
        rebuilt = replay_out / model / report.PHASE_MAIN / report.RUNS_FILE
        produced = rebuilt.read_text(encoding="utf-8").splitlines()
        committed = (SUMMARIES / model / "runs.jsonl").read_text(
            encoding="utf-8").splitlines()
        assert len(produced) == len(committed) == RUNS_PER_MODEL
        assert produced == committed


def test_replay_through_the_run_cli_matches_the_committed_runs(gold_out: Path,
                                                               tmp_path: Path) -> None:
    """``--phase replay --calls-dir ... --out ...`` exits clean on a committed trace."""
    model = config.MODELS[0]
    replay_out = tmp_path / "cli-replay"
    code = mm_run.main([
        "--phase", "replay", "--model", model,
        "--calls-dir", str(gold_out / model / report.PHASE_MAIN),
        "--out", str(replay_out),
    ])
    assert code == 0
    phase = replay_out / model / report.PHASE_MAIN
    produced = (phase / report.RUNS_FILE).read_text(encoding="utf-8").splitlines()
    assert len(produced) == RUNS_PER_MODEL
    status = json.loads((phase / "status.json").read_text(encoding="utf-8"))
    assert status["stop_reason"] is None
    assert status["completed_runs"] == RUNS_PER_MODEL
