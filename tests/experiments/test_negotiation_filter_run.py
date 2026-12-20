"""Offline pilot/main runner (no network, no package result files)."""
from __future__ import annotations

import inspect
import tempfile
from pathlib import Path

from experiments.negotiation_filter import run as nf_run


def test_run_phase_has_no_notimplemented() -> None:
    src = inspect.getsource(nf_run.run_phase)
    assert "NotImplementedError" not in src


def test_pilot_offline() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="nf_pilot_"))
    out = nf_run.run_phase(
        "pilot",
        "qwen-plus-2025-12-01",
        out=tmp,
        offline=True,
        offline_limit_cases=1,
    )
    assert out["phase"] == "pilot"
    assert not list(Path("experiments/negotiation_filter").glob("*RESULT*"))
    assert not list(Path("experiments/negotiation_filter").glob("*PILOT_RECORD*"))


def test_main_offline_limit() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="nf_main_"))
    out = nf_run.run_phase(
        "main",
        "deepseek-v4.1-flash",
        out=tmp,
        offline=True,
        offline_limit_cases=2,
    )
    assert out["phase"] == "main"
