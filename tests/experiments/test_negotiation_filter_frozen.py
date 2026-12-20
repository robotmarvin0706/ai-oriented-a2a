"""Frozen pre-registration and earlier modules/results stay untouched."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.negotiation_filter.cases import (  # noqa: E402
    PREREG_COMMIT,
    PREREG_SHA256,
)


def test_prereg_file_sha256_is_the_frozen_hash():
    text = (REPO / "docs" / "PREREG_NEGOTIATION_FILTER.md").read_bytes()
    assert hashlib.sha256(text).hexdigest() == PREREG_SHA256


def test_only_new_implementation_and_test_files_differ_from_the_baseline():
    try:
        exists = subprocess.run(
            ["git", "cat-file", "-e", PREREG_COMMIT + "^{commit}"],
            cwd=REPO,
            check=False,
            capture_output=True,
        )
    except FileNotFoundError:
        pytest.skip("git is not available")
    if exists.returncode != 0:
        pytest.skip("baseline commit is not present in this checkout")
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", PREREG_COMMIT, "--"],
        cwd=REPO,
        text=True,
    ).splitlines()
    allowed = {
        path
        for path in changed
        if path.startswith("experiments/negotiation_filter/")
        or path == "tests/experiments/negotiation_filter_fakes.py"
        or path.startswith("tests/experiments/test_negotiation_filter")
    }
    assert set(changed) <= allowed, sorted(set(changed) - allowed)


def test_frozen_docs_and_earlier_result_directories_are_not_in_the_diff():
    frozen = [
        "README.md",
        "docs/ARCHITECTURE.md",
        "docs/EVIDENCE_LOG.md",
        "docs/PREREG_NEGOTIATION_FILTER.md",
        "SPEC.md",
        "schema",
        "experiments/timeout_recovery",
        "experiments/llm_host",
        "experiments/combination_ablation",
    ]
    try:
        exists = subprocess.run(
            ["git", "cat-file", "-e", PREREG_COMMIT + "^{commit}"],
            cwd=REPO,
            check=False,
            capture_output=True,
        )
    except FileNotFoundError:
        pytest.skip("git is not available")
    if exists.returncode != 0:
        pytest.skip("baseline commit is not present in this checkout")
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", PREREG_COMMIT, "--", *frozen],
        cwd=REPO,
        text=True,
    ).strip()
    assert changed == ""
