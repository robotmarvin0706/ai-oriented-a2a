"""Frozen pre-registration hashes stay untouched.

Only the two pre-registration files are checked by sha256.  No whole-diff
comparison against a baseline commit is made and no entry document is frozen
here: the implementation PR adds only new files under
``experiments/real_tool_pilot/`` and new test files.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.real_tool_pilot import run as RUN  # noqa: E402

PREREG_SHA256 = "ae3ce93400ec0db28665504d3edb335984e5af5ccbe76d087d3610b8e77d55c2"
PREREG_STAGE2_SHA256 = "dee96f6928359252f543e71edeec9ce9ec95b1887825982eaa929eb1c9fa28d5"


def test_prereg_file_sha256_is_the_frozen_hash():
    text = (REPO / "docs" / "PREREG_REAL_TOOL_PILOT.md").read_bytes()
    assert hashlib.sha256(text).hexdigest() == PREREG_SHA256
    assert RUN.PREREG_SHA256 == PREREG_SHA256


def test_stage2_prereg_file_sha256_is_unchanged():
    text = (REPO / "docs" / "PREREG_NEGOTIATION_FILTER.md").read_bytes()
    assert hashlib.sha256(text).hexdigest() == PREREG_STAGE2_SHA256
    assert RUN.PREREG_STAGE2_SHA256 == PREREG_STAGE2_SHA256


def test_the_implementation_adds_only_new_files_in_its_own_directories():
    added = sorted(
        p.relative_to(REPO).as_posix()
        for p in (REPO / "experiments" / "real_tool_pilot").rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    )
    assert added
    for path in added:
        assert path.startswith("experiments/real_tool_pilot/")
        assert "summaries/" not in path
        assert not path.endswith((".sqlite", ".db"))
        assert "RESULTS" not in path
        assert not path.startswith("experiments/real_tool_pilot/rows-")
        assert not path.startswith("experiments/real_tool_pilot/calls-")
        assert not path.startswith("experiments/real_tool_pilot/absorptions-")
        assert not path.startswith("experiments/real_tool_pilot/summary-")
        assert not path.startswith("experiments/real_tool_pilot/manifest")
    assert "experiments/real_tool_pilot/IMPLEMENTATION_CHOICES.md" in added
    assert "experiments/real_tool_pilot/run.py" in added
    assert "experiments/real_tool_pilot/report.py" in added


def test_no_result_file_is_committed_by_the_implementation():
    for path in (REPO / "experiments" / "real_tool_pilot").rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        name = path.name
        assert not name.endswith((".sqlite", ".db", ".jsonl"))
        assert not name.startswith(("RESULTS", "manifest", "summary-"))
