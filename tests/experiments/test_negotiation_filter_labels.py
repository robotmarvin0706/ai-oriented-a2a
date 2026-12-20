"""Frozen label ledger matches prereg expected labels."""
from __future__ import annotations

import json
from pathlib import Path

from experiments.negotiation_filter.labels import build_ledger

ROOT = Path(__file__).resolve().parents[2]
LEDGER_PATH = ROOT / "experiments/negotiation_filter/label_ledger.json"

EXPECTED = {
    ("distilled", "structured", "naive_host"): "positive",
    ("distilled", "prose", "naive_host"): "positive",
    ("distilled", "structured", "working_host"): "neutral",
    ("distilled", "prose", "working_host"): "neutral",
    ("mediocre", "structured", "naive_host"): "neutral",
    ("mediocre", "prose", "naive_host"): "neutral",
    ("mediocre", "structured", "working_host"): "negative",
    ("mediocre", "prose", "working_host"): "negative",
    ("wrong", "structured", "naive_host"): "neutral",
    ("wrong", "prose", "naive_host"): "neutral",
    ("wrong", "structured", "working_host"): "negative",
    ("wrong", "prose", "working_host"): "negative",
}


def test_committed_ledger_matches_prereg_table() -> None:
    ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    assert ledger.get("calibration_seed") == 1
    rows = ledger["rows"]
    got = {(r["content"], r["variant"], r["starting_state"]): r["label"] for r in rows}
    assert got == EXPECTED


def test_build_ledger_reproduces_committed_labels() -> None:
    built = build_ledger()
    committed = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    built_labels = {
        (r["content"], r["variant"], r["starting_state"]): r["label"] for r in built["rows"]
    }
    committed_labels = {
        (r["content"], r["variant"], r["starting_state"]): r["label"] for r in committed["rows"]
    }
    assert built_labels == committed_labels
