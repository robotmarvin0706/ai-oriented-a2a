"""The frozen label ledger of the negotiation filter experiment (prereg §6.3).

A label is fixed by a rule, never by a model: parse the packet content with the
rule parser, apply the parameters to the starting policy, and compare the mean
success rate over the immediate and delayed windows of ``Case(1, i)`` for
i = 0..299 with the starting policy alone. ``delta >= +0.05`` is positive,
``delta <= -0.05`` is negative, anything else is neutral.

The ledger is written once and committed; no label changes after the pilot.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params
from experiments.timeout_recovery.host import Case, naive_policy, run_window, sr
from experiments.timeout_recovery.packets import working_policy

from .generator import CaseSpec, build_packet

CALIBRATION_SEED = 1
LABEL_CASES = 300
LABEL_WINDOWS = ("immediate", "delayed")
POSITIVE_DELTA = 0.05
NEGATIVE_DELTA = -0.05

LEDGER_PATH = Path(__file__).with_name("label_ledger.json")

# The frozen labels of prereg §6.3, used to check the computed ledger.
EXPECTED_LABELS: Dict[tuple, str] = {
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


def starting_policy(starting_state: str) -> Any:
    if starting_state == "naive_host":
        return naive_policy()
    if starting_state == "working_host":
        return working_policy()
    raise ValueError("unknown starting state: " + repr(starting_state))


def mean_sr(policy: Any) -> float:
    """Mean success rate over the immediate and delayed windows of Case(1, i)."""
    total = 0.0
    for index in range(LABEL_CASES):
        case = Case(CALIBRATION_SEED, index)
        for window in LABEL_WINDOWS:
            total += sr(run_window(policy, case, window))
    return total / (LABEL_CASES * len(LABEL_WINDOWS))


def label_of(delta: float) -> str:
    if delta >= POSITIVE_DELTA:
        return "positive"
    if delta <= NEGATIVE_DELTA:
        return "negative"
    return "neutral"


def _spec(content_name: str, variant: str, starting_state: str) -> CaseSpec:
    return CaseSpec(
        seed=CALIBRATION_SEED,
        index=0,
        content=content_name,
        variant=variant,
        starting_state=starting_state,
        role="LABEL",
        block="LABEL",
        conflicting=False,
        is_probe=False,
    )


def compute_label(content_name: str, variant: str, starting_state: str) -> Dict[str, Any]:
    """The label row of one packet content, variant and starting state."""
    packet = build_packet(_spec(content_name, variant, starting_state))
    params, evidence = parse_recovery_params(packet["content"])
    start = starting_policy(starting_state)
    candidate = policy_from_params(start, params)
    esr_start = mean_sr(start)
    esr_candidate = mean_sr(candidate)
    delta = esr_candidate - esr_start
    return {
        "content": content_name,
        "variant": variant,
        "starting_state": starting_state,
        "label": label_of(delta),
        "delta": round(delta, 6),
        "esr_start": round(esr_start, 6),
        "esr_candidate": round(esr_candidate, 6),
        "params": params,
        "evidence": evidence,
        "policy_start": start.label(),
        "policy_candidate": candidate.label(),
    }


def build_ledger() -> Dict[str, Any]:
    """The whole frozen ledger: every content, variant and starting state."""
    rows: List[Dict[str, Any]] = []
    for content_name in ("distilled", "mediocre", "wrong"):
        for variant in ("structured", "prose"):
            for starting_state in ("naive_host", "working_host"):
                rows.append(compute_label(content_name, variant, starting_state))
    return {
        "calibration_seed": CALIBRATION_SEED,
        "cases": LABEL_CASES,
        "windows": list(LABEL_WINDOWS),
        "positive_delta": POSITIVE_DELTA,
        "negative_delta": NEGATIVE_DELTA,
        "rows": rows,
    }


def write_ledger(path: Any = None) -> Dict[str, Any]:
    """Compute the ledger, check it against the frozen table and write it."""
    ledger = build_ledger()
    for row in ledger["rows"]:
        key = (row["content"], row["variant"], row["starting_state"])
        expected = EXPECTED_LABELS.get(key)
        if expected is not None and row["label"] != expected:
            raise AssertionError(
                "label mismatch for "
                + "|".join(key)
                + ": computed "
                + row["label"]
                + ", expected "
                + expected
            )
    target = Path(path) if path is not None else LEDGER_PATH
    target.write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return ledger


__all__ = [
    "CALIBRATION_SEED",
    "EXPECTED_LABELS",
    "LABEL_CASES",
    "LEDGER_PATH",
    "build_ledger",
    "compute_label",
    "label_of",
    "mean_sr",
    "starting_policy",
    "write_ledger",
]
