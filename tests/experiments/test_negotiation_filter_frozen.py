"""Frozen pre-registration bytes are unchanged."""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_prereg_sha256() -> None:
    data = (ROOT / "docs/PREREG_NEGOTIATION_FILTER.md").read_bytes()
    assert (
        hashlib.sha256(data).hexdigest()
        == "dee96f6928359252f543e71edeec9ce9ec95b1887825982eaa929eb1c9fa28d5"
    )
