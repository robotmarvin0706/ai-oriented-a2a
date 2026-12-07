"""Tests for the deterministic experiment 5 results-report generator (PR A).

The generator is ``experiments/multi_model/report.py``: a pure renderer of an
already-written OUT tree (``PREREG_MULTI_MODEL.md`` §15 step 5). These tests are
offline: no model call, no network, no environment read, and the fixture OUT under
``tests/experiments/data/multi_model_report_out`` carries small fake numbers.

Covered here: byte-identical determinism across copies and absolute paths, the
fixed first line and file shape, the required and forbidden wordings, the §16
limits paragraph, the absence of a per-tool or per-stratum verdict, the VOID
heading, the "every number comes from JSON" rule, a loud failure on a missing
field, the note match, the CLI (including the refusal of a report path inside
OUT), the repository copy of the results file set, the offline secret scanner and
the §5.4 harm sentence.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Set, Tuple

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiments.multi_model import report  # noqa: E402
from experiments.multi_model import run as mm_run  # noqa: E402
from experiments.multi_model import scan_secrets  # noqa: E402
from multi_model_report_fakes import (  # noqa: E402
    COMMIT,
    DATE,
    MODELS,
    PREREG_SHA,
    copy_tree,
    summary,
)

FIXTURE = REPO / "tests" / "experiments" / "data" / "multi_model_report_out"

#: The runner label of §8.5 that must never be printed in prose.
RUNNER_LABEL = "replicated under at least two models"
#: Phrasings that §8.5 and §16 forbid in the published report.
FORBIDDEN = (
    "confirmed in general",
    "cross-vendor",
    "holds for LLMs",
    "failed to replicate",
    "no effect",
    "host-specific",
    RUNNER_LABEL,
)
#: The mandatory §5.4 sentence, verbatim.
HARM_SENTENCE = (
    "The harm guard was not exercised: no arm installed a class-S policy in any run. "
    "SAFE holds by the letter of \u00a712 but was not stressed, and must not be "
    "described as stressed."
)


def render(out: Any = FIXTURE, notes_path: Any = None) -> str:
    """The report text of an OUT tree, through the public loader."""
    inputs = report.load_out(out)
    return report.results_markdown(inputs, notes_path)


def fixture_copy(tmp_path: Path) -> Path:
    return copy_tree(FIXTURE, tmp_path)


def load_summary(root: Path, model: str) -> Dict[str, Any]:
    return json.loads((root / model / "main" / "summary.json").read_text(encoding="utf-8"))


def save_summary(root: Path, model: str, document: Dict[str, Any]) -> None:
    path = root / model / "main" / "summary.json"
    path.write_text(json.dumps(document, ensure_ascii=True, indent=1, sort_keys=True) + "\n",
                    encoding="utf-8")


def renderings(value: float) -> Set[str]:
    """Every rendering of one JSON number that ``report.py`` can print.

    ``report.py`` formats numbers in three ways only: :func:`_f` at 3 dp (prose) or
    6 dp (tables), signed or not, and :func:`_int` with grouped thousands. The digit
    regex drops the sign, so the unsigned form covers the signed one; the grouped
    form is covered because :func:`stripped` removes thousands separators first.
    """
    found: Set[str] = set()
    for digits in (3, 6):
        for signed in (False, True):
            found.add(f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}")
    found.add(f"{value:,.0f}")
    found.add(f"{value:.0f}")
    if float(value).is_integer():
        found.add(str(int(value)))
    return found


def numbers_of(document: Any) -> Set[str]:
    """Every number of a JSON document, as the strings a fixed-decimal helper can print."""
    found: Set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, bool) or node is None:
            return
        elif isinstance(node, int):
            found.update(renderings(float(node)))
            found.add(str(node))
        elif isinstance(node, float):
            found.update(renderings(node))
            found.add(repr(node))
        elif isinstance(node, str):
            found.update(token for token in re.findall(r"[0-9]+(?:\.[0-9]+)?", node))

    walk(document)
    return found


def json_numbers(root: Path) -> Set[str]:
    """The number set of every JSON and JSONL file of an OUT tree."""
    found: Set[str] = set()
    for path in sorted(root.rglob("*")):
        if path.suffix not in (".json", ".jsonl"):
            continue
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".jsonl":
            for line in text.splitlines():
                if line.strip():
                    found |= numbers_of(json.loads(line))
        else:
            found |= numbers_of(json.loads(text))
    return found


def _load(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def derived_numbers(root: Path) -> Set[str]:
    """Counts the report derives by arithmetic from two JSON fields (§8.3, §13.2).

    The call reconciliation prints ``distinct_calls + divergence_calls`` as the main
    calls of a model, and ``ledger.per_model.calls_ok - pilot.ledger.calls_ok`` as the
    trial part. Both are sums of JSON numbers, not new analysis numbers.
    """
    found: Set[str] = set()
    for model in MODELS:
        status = _load(root / model / "main" / "summary.json").get("status") or {}
        if not status:
            continue
        main_calls = int(status.get("distinct_calls") or 0) + int(
            status.get("divergence_calls") or 0)
        found.update(renderings(float(main_calls)))
        ledger = _load(root / "ledger.json").get("per_model") or {}
        book = (ledger.get(model) or {}).get("calls_ok")
        pilot = (_load(root / model / "pilot" / "status.json").get("ledger") or {}).get(
            "calls_ok")
        if isinstance(book, int) and isinstance(pilot, int):
            found.update(renderings(float(book - pilot)))
    return found


#: Tokens that are structural rather than reported: section refs, dates, shas,
#: model ids, the small levels of a stratum name, clock times and GitHub
#: logins in the static notes are stripped before the check.
STRIP_PATTERNS = (
    r"\u00a7[0-9]+(?:\.[0-9]+)*",
    r"section [0-9]+(?:\.[0-9]+)*",
    r"#[0-9]+",
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
    r"\b[0-9]{1,2}:[0-9]{2}:[0-9]{2}\b",
    r"\bGitHub login [A-Za-z0-9-]+\b",
    r"\b[0-9a-f]{40}\b",
    r"`[^`]*`",
    r"\"[^\"]*\"",
    r"[A-Za-z_]+(?:-[A-Za-z_]+)*=[0-9]+",
    r"\b[A-Za-z]+-[0-9]+(?:\.[0-9]+)*\b",
    r"\b(?:qwen|deepseek|glm)[-A-Za-z0-9.]*",
    r"N = [0-9]+",
    r"[0-9]+ %",
)

#: Numbers of the fixed structure of the report that are not fields of the OUT tree:
#: the run count of §7, the bootstrap resample count and the CI level if printed,
#: the three models of ``config.MODELS`` and the section-12 harm cap percentage.
STRUCTURAL = frozenset({
    "40", "2000", "95", "3", "%",
})


def stripped(text: str) -> str:
    """The report text with structural numbers and identifiers removed."""
    text = re.sub(r"(?<=[0-9]),(?=[0-9]{3}\b)", "", text)
    for pattern in STRIP_PATTERNS:
        text = re.sub(pattern, " ", text)
    for model in MODELS:
        text = text.replace(model, " ")
    return text


def test_first_line_and_file_shape() -> None:
    """The first line is fixed, the file is LF-only and ends with one newline."""
    text = render()
    assert text.split("\n")[0] == report.GENERATED_NOTE
    assert "\r" not in text
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert text == text.encode("utf-8").decode("utf-8")
    assert not re.search(r"[\u4e00-\u9fff]", text)
    assert not re.search(r"[\u4e00-\u9fff]", report.REPORT_NOTES_PATH.read_text(
        encoding="utf-8"))


def test_determinism_across_copies(tmp_path: Path) -> None:
    """Same tree, two absolute paths: byte-identical text, no path in the text."""
    first = fixture_copy(tmp_path / "one")
    second = fixture_copy(tmp_path / "a" / "deeper" / "two")
    one = render(first)
    two = render(second)
    assert one == two
    assert str(tmp_path) not in one
    assert str(REPO) not in one
    inputs = report.load_out(first)
    assert report.results_markdown(inputs) == one


def test_required_sections_in_order() -> None:
    """Deviations come before the first result; every required block is present."""
    text = render()
    assert text.index("## Deviations and amendments") < text.index("## Model `")
    assert text.index("## Deviations and amendments") < text.index("R1a")
    for model in MODELS:
        assert text.count("## Model `" + model + "`") == 1
    positions = [text.index("## Model `" + model + "`") for model in MODELS]
    assert positions == sorted(positions), "model blocks must be in config.MODELS order"
    for heading in ("## Cross-model label", "## Shared ledger", "## Optional secondary"):
        assert heading in text
    assert "not run" in text
    assert "as a formula" not in text


def test_forbidden_phrasings_absent() -> None:
    """No forbidden phrasing, no pooled all-model average, no runner label in prose."""
    text = render()
    for phrase in FORBIDDEN:
        assert phrase not in text, phrase
    assert "average" not in text.lower() or "all-model average" in text
    assert not re.search(r"\ball[- ]model\b", text.lower().replace(
        "there is no all-model average", ""))


def test_void_model_and_information_only_line() -> None:
    """glm-5.2 is VOID, its R2 estimates sit on one information-only line."""
    text = render()
    block = text.split("## Model `glm-5.2`", 1)[1].split("## Cross-model label", 1)[0]
    assert "VOID" in block.split("\n", 2)[1] or "VOID" in block[:400]
    assert "`R2` (information only; not a verdict and not support)" in block
    assert block.index("VOID") < block.index("`R2`")
    assert "supported" not in block
    assert "section 12 rule is void" in block
    for model in MODELS[:2]:
        head = text.split("## Model `" + model + "`", 1)[1][:300]
        assert "VOID" not in head
        assert "`R1a`" in head


def test_no_per_tool_or_stratum_verdict() -> None:
    """A stratum rule or label of the runner is never rendered, and no tool gets a verdict."""
    text = render()
    assert "R3" not in text
    assert "stratum label" not in text
    for line in text.splitlines():
        if line.startswith("| `rate_limited_api_429`") or line.startswith(
                "| `web_search_timeout`"):
            assert not re.search(r"\bR[0-9]", line)
            assert "verdict" not in line.lower()
        if line.startswith("| `D2-C:k_s="):
            assert not re.search(r"\bR[0-9]", line)
            assert "verdict" not in line.lower()
    assert "no tool carries a verdict" in text
    assert "no rule and no label is printed for a stratum" in text


def test_limits_share_the_replication_paragraph() -> None:
    """The §16 limits are in the same paragraph as the replication sentence."""
    text = render()
    start = text.index("The experiment-3 result replicated under one hosted model on "
                       "two simulated tools, separately under each of")
    end = text.index("\n\n", start)
    paragraph = text[start:end]
    for fragment in ("three models from one provider in one region over one period",
                     "temperature 0 output is not guaranteed to repeat",
                     "the analysis is reproducible from the traces",
                     "the model only reads packets",
                     "two simulated tools, synthetic peers and forged claims",
                     "a single-project, non-normative receiver rule",
                     "N = 40 runs per model",
                     "not evidence beyond that model, provider and region",
                     "not evidence against experiment 3 or experiment 4",
                     "not pooled, and this experiment is not pooled or merged"):
        assert fragment in paragraph, fragment
    assert RUNNER_LABEL not in paragraph


def test_harm_guard_sentence_is_verbatim() -> None:
    """The §5.4 sentence appears once per model when no arm installed anything."""
    text = render()
    assert text.count(HARM_SENTENCE) == len(MODELS)
    assert "must not be described as stressed" in text


def test_every_number_comes_from_json() -> None:
    """Every reported number is a JSON number of the OUT tree (or structural text)."""
    text = render()
    allowed = json_numbers(FIXTURE) | derived_numbers(FIXTURE) | STRUCTURAL
    tokens = re.findall(r"[-+]?[0-9]+(?:\.[0-9]+)?", stripped(text))
    unknown = sorted(token for token in set(tokens) if token not in allowed)
    assert unknown == [], unknown


def test_gate_planned_divergence_total_is_an_object() -> None:
    """``divergence.planned`` is the runner's object (``per_class``/``total``), not an int.

    The §8.4 gate line reports ``divergence.planned.total``; the fixture must keep the
    shape the runner writes, and the rendered prose must carry that total.
    """
    for model in MODELS:
        document = load_summary(FIXTURE, model)
        planned = document["divergence"]["planned"]
        assert isinstance(planned, dict), (model, type(planned).__name__)
        assert planned["total"] == 240, (model, planned["total"])
        assert planned["per_class"] == 80, (model, planned["per_class"])
    text = render()
    assert "planned divergence calls 240" in text
    assert "planned divergence calls" in text.split("Validity gate", 1)[1]


def test_planned_bare_int_is_a_type_error(tmp_path: Path) -> None:
    """A ``planned`` written as a bare int is a type error naming the type, not a miss."""
    out = fixture_copy(tmp_path)
    document = load_summary(out, MODELS[0])
    document["divergence"]["planned"] = 240
    save_summary(out, MODELS[0], document)
    with pytest.raises(ValueError) as wrong:
        render(out)
    message = str(wrong.value)
    assert "planned" in message
    assert "type" in message and "int" in message
    assert "missing required field" not in message


def tree_hashes(root: Path) -> Dict[str, str]:
    """``{relative path: sha256}`` of every file of a tree, for a read-only check."""
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(Path(root).rglob("*"))
        if path.is_file()
    }


def test_missing_required_field_fails_loudly(tmp_path: Path) -> None:
    """A missing field is an error that names the field, never a silent default."""
    out = fixture_copy(tmp_path)
    document = load_summary(out, MODELS[0])
    del document["status"]["completed_runs"]
    save_summary(out, MODELS[0], document)
    with pytest.raises(ValueError) as missing:
        render(out)
    assert "status.completed_runs" in str(missing.value)
    assert MODELS[0] in str(missing.value) or "missing required field" in str(
        missing.value)

    second = fixture_copy(tmp_path / "second")
    document = load_summary(second, MODELS[1])
    document["structured_derive_match"]["pooled"]["n_calls"] = None
    save_summary(second, MODELS[1], document)
    with pytest.raises(ValueError) as nulled:
        render(second)
    assert "n_calls" in str(nulled.value)

    third = fixture_copy(tmp_path / "third")
    (third / MODELS[2] / "main" / "summary.json").unlink()
    with pytest.raises(ValueError) as absent:
        report.load_out(third)
    assert MODELS[2] in str(absent.value)
    assert "summary.json" in str(absent.value)


def test_notes_mismatch_gives_generic_report(tmp_path: Path) -> None:
    """The static notes are used only on a match; a broken match gives no deviation."""
    out = fixture_copy(tmp_path)
    inputs = report.load_out(out)
    notes = report.load_report_notes(inputs)
    assert isinstance(notes, dict)
    matched = report.results_markdown(inputs)
    assert "## Deviations and amendments" in matched
    for entry in notes["deviations"]:
        assert entry in matched
    assert notes["amendments_note"] in matched

    for model in MODELS:
        document = load_summary(out, model)
        document["prereg_merge_sha"] = "0" * 40
        save_summary(out, model, document)
    broken = report.load_out(out)
    assert report.load_report_notes(broken) is None
    generic = report.results_markdown(broken)
    assert "## Deviations and amendments" not in generic
    assert "Deviations from the pre-registration as run" not in generic
    for entry in notes["deviations"]:
        assert entry not in generic
    assert notes["amendments_note"] not in generic


def test_cli_report_writes_without_touching_out(tmp_path: Path,
                                                capsys: Any) -> None:
    """Both CLIs render the report and leave every file of OUT byte-identical."""
    out = fixture_copy(tmp_path)
    before = tree_hashes(out)
    first = tmp_path / "report-one"
    assert report.main(["--out", str(out), "--report-out", str(first)]) == 0
    path = first / report.REPORT_FILE
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert text == render(out)
    assert tree_hashes(out) == before

    second = tmp_path / "report-two"
    assert mm_run.main(["--phase", "report", "--out", str(out),
                        "--report-out", str(second)]) == 0
    assert (second / report.REPORT_FILE).read_text(encoding="utf-8") == text
    assert tree_hashes(out) == before

    captured = capsys.readouterr()
    assert "A2A_LH_LLM" not in captured.out + captured.err
    assert str(REPO) not in text


def test_report_out_inside_out_is_refused(tmp_path: Path, capsys: Any) -> None:
    """A report path inside OUT is refused, by the function and by both CLIs."""
    out = fixture_copy(tmp_path)
    before = tree_hashes(out)
    with pytest.raises(ValueError) as refused:
        report.write_report(out, out / "report")
    assert "inside the OUT directory" in str(refused.value)
    assert not (out / "report").exists()

    assert report.main(["--out", str(out), "--report-out", str(out / "report")]) == 2
    assert mm_run.main(["--phase", "report", "--out", str(out),
                        "--report-out", str(out / "nested")]) == 2
    assert tree_hashes(out) == before
    captured = capsys.readouterr()
    assert "inside the OUT directory" in captured.err


def test_write_repo_layout_and_no_trial_traces(tmp_path: Path) -> None:
    """The §1 layout of the results PR is copied, and no trial trace is published."""
    out = fixture_copy(tmp_path)
    marked = load_summary(out, MODELS[0])["status"]
    marked = dict(marked, marker="from-main-status")
    (out / MODELS[0] / "main" / "status.json").write_text(
        json.dumps(marked, ensure_ascii=True, indent=1, sort_keys=True) + "\n",
        encoding="utf-8")
    report_path = report.write_report(out, tmp_path / "report")
    repo = tmp_path / "repo"
    written = report.write_repo_artifacts(out, report_path, repo)

    stem = repo / "experiments" / "multi_model"
    assert (stem / report.REPORT_FILE).read_text(
        encoding="utf-8") == report_path.read_text(encoding="utf-8")
    summaries = stem / "summaries"
    for model in MODELS:
        assert (summaries / model / "summary.json").exists()
        assert (summaries / model / "runs.jsonl").exists()
        status = json.loads((summaries / model / "status.json").read_text(encoding="utf-8"))
        assert status["model_id"] == model
        assert (summaries / "live" / (model + "_pilot_status.json")).exists()
        assert (repo / "datasets" / "multi_model" / model / "calls.jsonl").exists()
    assert json.loads((summaries / MODELS[0] / "status.json").read_text(
        encoding="utf-8"))["marker"] == "from-main-status"
    for name in (report.CROSS_FILE, report.LEDGER_FILE):
        source = out / name
        assert (summaries / name).read_text(encoding="utf-8") == source.read_text(
            encoding="utf-8")

    datasets = repo / "datasets"
    files = sorted(path for path in datasets.rglob("*") if path.is_file())
    assert files
    for path in files:
        assert path.suffix == ".jsonl" or path.name == "README.md", path
        assert "pilot" not in path.relative_to(datasets).parts, path
        assert path.name not in ("runs.jsonl", "summary.json", "status.json"), path
    published = {str(path.relative_to(repo)) for path in files}
    assert published == {
        "datasets/multi_model/README.md",
        "datasets/multi_model/" + MODELS[0] + "/calls.jsonl",
        "datasets/multi_model/" + MODELS[1] + "/calls.jsonl",
        "datasets/multi_model/" + MODELS[2] + "/calls.jsonl",
    }
    assert sorted(written)[0].startswith("datasets/")
    assert (repo / "datasets" / "multi_model" / "README.md").read_text(
        encoding="utf-8") == report._dataset_readme(out)


def test_secrets_scan_clean_and_dirty(tmp_path: Path, monkeypatch: Any,
                                     capsys: Any) -> None:
    """The published tree is clean; every injected marker is caught and never echoed."""
    out = fixture_copy(tmp_path)
    report_path = report.write_report(out, tmp_path / "report")
    repo = tmp_path / "repo"
    report.write_repo_artifacts(out, report_path, repo)
    assert scan_secrets.scan_paths([repo]) == []
    assert scan_secrets.scan_paths([report_path]) == []
    assert scan_secrets.blocked_hits(report_path.read_text(encoding="utf-8")) == []

    markers = ("aliyuncs", "sk-test", "/Users/x", "fannoMacBook")
    dirty = tmp_path / "dirty"
    dirty.mkdir()
    for index, marker in enumerate(markers):
        (dirty / ("leak-" + str(index) + ".md")).write_text(
            "prefix " + marker + " suffix\n", encoding="utf-8")
        assert scan_secrets.blocked_hits("prefix " + marker) != []
    labels = set(scan_secrets.blocked_hits(" ".join(markers)))
    assert {"provider-host", "api-key-body", "local-user-path",
            "machine-label"} <= labels
    found = scan_secrets.scan_paths([dirty])
    assert len(found) == len(markers)

    monkeypatch.setenv(scan_secrets.ENV_URL, "http://127.0.0.1:9/secret-host")
    silent = tmp_path / "silent"
    silent.mkdir()
    (silent / "endpoint.md").write_text("host 127.0.0.1 used\n", encoding="utf-8")
    assert scan_secrets.main([str(silent)]) == 1
    captured = capsys.readouterr()
    assert "endpoint-host" in captured.err
    for forbidden in ("secret-host", "127.0.0.1", "9/"):
        assert forbidden not in captured.out + captured.err
