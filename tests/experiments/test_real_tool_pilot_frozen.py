"""Frozen pre-registration hashes stay untouched.

Only the two pre-registration files are checked by sha256.  No whole-diff
comparison against a baseline commit is made and no entry document is frozen
here.  The result files of the pilot are committed by the results PR under the
result directory of pre-registration 13, so this test does not forbid them.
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


def test_the_implementation_files_live_in_the_experiment_directory():
    """The implementation modules are all under the experiment directory."""
    modules = sorted(
        p.relative_to(REPO).as_posix()
        for p in (REPO / "experiments" / "real_tool_pilot").rglob("*.py")
        if "__pycache__" not in p.parts
    )
    assert modules
    for path in modules:
        assert path.startswith("experiments/real_tool_pilot/")
    assert "experiments/real_tool_pilot/IMPLEMENTATION_CHOICES.md" in {
        p.relative_to(REPO).as_posix()
        for p in (REPO / "experiments" / "real_tool_pilot").rglob("*")
        if p.is_file()
    }
    assert "experiments/real_tool_pilot/run.py" in modules
    assert "experiments/real_tool_pilot/report.py" in modules
