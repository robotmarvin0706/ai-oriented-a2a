"""Offline tests for the endpoints, the bootstrap, the gates and the decision.

Synthetic rows exercise every branch; no run is made and no result is stored.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.real_tool_pilot import analysis as A  # noqa: E402
from experiments.real_tool_pilot import packets as P  # noqa: E402

PACKET_HASHES = {P.PACKET_V1_ID: P.PACKET_V1_SHA256, P.PACKET_V2_ID: P.PACKET_V2_SHA256}


def _row(
    seed: int,
    index: int,
    arm: str,
    *,
    success: int = 0,
    harm: int = 0,
    tokens: int = 100,
    attempts: int = 1,
    lock_errors: int = 1,
    hold_ms: int = 0,
    wall_ms: float = 10.0,
    state: str = "pre_task",
    expiry_cleanup_tokens: int = 0,
    expiry_cleanup_wall_ms: float = 0.0,
    expiry_checks: int = 0,
    expired_entries_removed: int = 0,
    stale_packet_uses: int = 0,
) -> dict:
    return {
        "phase": "main",
        "arm": arm,
        "seed": seed,
        "index": index,
        "task_id": f"rtp-{seed}-{index:04d}",
        "tool": "sqlite_write_lock",
        "hold_ms": hold_ms,
        "deadline_ms": 4000,
        "row_id": f"job-{seed}-{index:04d}",
        "row_payload": f"payload-{seed}-{index:04d}",
        "start_policy": {
            "backoff": False,
            "base_backoff_ms": 0,
            "max_attempts": 1,
            "drop_stale_partials": False,
        },
        "success": success,
        "harm": harm,
        "state": state,
        "jobs_rows": [],
        "contender_rows": [],
        "integrity_check": "ok",
        "user_version": 1,
        "attempts": attempts,
        "lock_errors": lock_errors,
        "error_messages": ["database is locked"] * lock_errors,
        "reason": "ok" if success else "max_attempts",
        "wall_ms": wall_ms,
        "time_to_success_ms": 5.0 if success else None,
        "tokens": tokens,
        "expiry_cleanup_tokens": expiry_cleanup_tokens,
        "expiry_cleanup_wall_ms": expiry_cleanup_wall_ms,
        "expiry_checks": expiry_checks,
        "expired_entries_removed": expired_entries_removed,
        "stale_packet_uses": stale_packet_uses,
    }


def _absorption(arm: str, *, delivered=True, received=True, absorbed=True) -> dict:
    return {
        "phase": "main",
        "arm": arm,
        "packet_id": P.PACKET_V1_ID if arm == "X" else None,
        "packet_sha256": P.PACKET_V1_SHA256 if arm == "X" else None,
        "delivered": delivered,
        "received": received,
        "absorbed": absorbed,
        "response_schema_valid": delivered,
        "response": (
            {
                "packet_ref": P.PACKET_V1_ID,
                "status": "absorbed",
                "effect_summary": {"note": "installed"},
            }
            if absorbed
            else None
        ),
    }


def _main_rows(
    seeds=(8001, 8003),
    indices=range(1, 5),
    *,
    x_success=1,
    n_success=0,
    x_tokens=100,
    n_tokens=100,
    x_harm=0,
    n_harm=0,
    n_lock_errors=1,
):
    rows = []
    for seed in seeds:
        for index in indices:
            rows.append(
                _row(
                    seed,
                    index,
                    "N",
                    success=n_success,
                    harm=n_harm,
                    tokens=n_tokens,
                    lock_errors=n_lock_errors,
                )
            )
            rows.append(
                _row(
                    seed,
                    index,
                    "X",
                    success=x_success,
                    harm=x_harm,
                    tokens=x_tokens,
                    attempts=3,
                )
            )
    return rows


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------


def test_bootstrap_b_is_2000_and_reproducible():
    assert A.BOOTSTRAP_B == 2000
    rows = _main_rows()
    cells = A.paired_cells(rows, "N", "X")
    draws_a = A.resample_draws(cells, phase="main")
    draws_b = A.resample_draws(cells, phase="main")
    assert len(draws_a) == 2000
    assert draws_a == draws_b
    assert all(len(d) == len(cells) for d in draws_a)


def test_shared_resamples_are_used_for_every_arm_and_contrast():
    rows = _main_rows()
    cells = A.paired_cells(rows, "N", "X")
    draws = A.resample_draws(cells, phase="main")
    first = A.paired_difference(rows, "X", "N", "success", phase="main", draws=draws)
    second = A.paired_difference(rows, "X", "N", "success", phase="main", draws=draws)
    assert first == second
    # The draws do not depend on the contrast name or the arm order.
    assert A.resample_draws(cells, phase="main") == draws
    # A different phase gets different draws.
    assert A.resample_draws(cells, phase="expiry") != draws


def test_bootstrap_is_stratified_by_seed():
    rows = _main_rows(seeds=(8001, 8003), indices=range(1, 5))
    cells = A.paired_cells(rows, "N", "X")
    draws = A.resample_draws(cells, phase="main", b=50)
    for draw in draws:
        seeds = [seed for seed, _index in draw]
        assert seeds.count(8001) == 4
        assert seeds.count(8003) == 4


def test_paired_difference_and_ratio_estimates():
    rows = _main_rows(x_success=1, n_success=0, x_tokens=200, n_tokens=100)
    diff = A.paired_difference(rows, "X", "N", "success", phase="main")
    assert diff["n"] == 8
    assert diff["estimate"] == 1.0
    assert diff["lo"] == 1.0 and diff["hi"] == 1.0
    ratio = A.paired_ratio(rows, "X", "N", "tokens", phase="main")
    assert ratio["estimate"] == 2.0
    assert ratio["lo"] == 2.0 and ratio["hi"] == 2.0
    assert set(diff["per_seed"]) == {"8001", "8003"}


def test_per_seed_entries_carry_a_95_interval_around_the_estimate():
    """Pre-registration 7: every endpoint is reported by seed with an interval."""
    rows = _main_rows(x_success=1, n_success=0, x_tokens=200, n_tokens=100)
    cells = A.paired_cells(rows, "N", "X")
    draws = A.resample_draws(cells, phase="main", b=200)
    endpoints = {
        "delta_s": A.paired_difference(rows, "X", "N", "success", phase="main", draws=draws, b=200),
        "ratio_t": A.paired_ratio(rows, "X", "N", "tokens", phase="main", draws=draws, b=200),
        "harm_x": A.arm_mean(rows, "X", "harm", phase="main", draws=draws, b=200, contrast="X"),
        "harm_diff": A.paired_difference(rows, "X", "N", "harm", phase="main", draws=draws, b=200),
    }
    for name, endpoint in endpoints.items():
        per_seed = endpoint["per_seed"]
        assert set(per_seed) == {"8001", "8003"}, name
        for seed, data in per_seed.items():
            assert data["n"] == 4, (name, seed)
            assert data["lo"] is not None and data["hi"] is not None, (name, seed)
            assert data["lo"] <= data["estimate"] + 1e-9, (name, seed)
            assert data["estimate"] <= data["hi"] + 1e-9, (name, seed)
            assert data["lo"] <= data["hi"] + 1e-9, (name, seed)


def test_per_seed_intervals_use_the_shared_draws_restricted_to_the_seed():
    """The per-seed interval is the shared draw restricted to that seed's cells."""
    rows = _main_rows(x_success=1, n_success=0)
    cells = A.paired_cells(rows, "N", "X")
    draws = A.resample_draws(cells, phase="main", b=200)
    endpoint = A.paired_difference(rows, "X", "N", "success", phase="main", draws=draws, b=200)
    # Every cell of a seed has the same difference (1.0), so the per-seed
    # interval collapses onto the estimate.
    for data in endpoint["per_seed"].values():
        assert data["lo"] == data["estimate"] == data["hi"] == 1.0
    # A seed with a mixed difference gets a real interval.
    mixed = _main_rows(x_success=1, n_success=0)
    for row in mixed:
        if row["arm"] == "X" and row["seed"] == 8001 and row["index"] in (1, 2):
            row["success"] = 0
    mixed_cells = A.paired_cells(mixed, "N", "X")
    mixed_draws = A.resample_draws(mixed_cells, phase="main", b=200)
    mixed_endpoint = A.paired_difference(
        mixed, "X", "N", "success", phase="main", draws=mixed_draws, b=200
    )
    seed_8001 = mixed_endpoint["per_seed"]["8001"]
    assert seed_8001["estimate"] == 0.5
    assert seed_8001["lo"] < seed_8001["estimate"] < seed_8001["hi"]
    # The other seed is unchanged and still collapses onto its estimate.
    assert mixed_endpoint["per_seed"]["8003"]["lo"] == 1.0


def test_arm_mean_is_the_mean_of_one_arm_alone():
    rows = _main_rows(x_harm=1, n_harm=0)
    cells = A.paired_cells(rows, "N", "X")
    draws = A.resample_draws(cells, phase="main", b=100)
    hx = A.arm_mean(rows, "X", "harm", phase="main", draws=draws, b=100, contrast="X")
    assert hx["contrast"] == "X"
    assert hx["n"] == 8
    assert hx["estimate"] == 1.0
    assert hx["lo"] == 1.0 and hx["hi"] == 1.0
    assert set(hx["per_seed"]) == {"8001", "8003"}
    hn = A.arm_mean(rows, "N", "harm", phase="main", draws=draws, b=100, contrast="N")
    assert hn["estimate"] == 0.0


def test_harm_gate_fails_when_both_arms_have_harm():
    """H_X and H_X - H_N are separate: equal harm rates still fail the gate."""
    rows = []
    for seed in (8001, 8003):
        for index in range(1, 11):
            harmed = 1 if index % 5 == 0 else 0
            rows.append(_row(seed, index, "N", success=0, harm=harmed, lock_errors=1))
            rows.append(_row(seed, index, "X", success=1, harm=harmed, attempts=3))
    absorptions = [_absorption("N"), _absorption("X")]
    out = A.analyse_main(
        rows,
        absorptions,
        phase="main",
        packet_hashes=PACKET_HASHES,
        expected_cells=[(s, i) for s in (8001, 8003) for i in range(1, 11)],
        expected_n_per_arm=20,
        b=200,
        min_lock_error_tasks=1,
        min_lock_error_tasks_per_seed=1,
    )
    harm_x = out["harm_x"]
    harm_diff = out["harm_diff"]
    assert harm_x["estimate"] == 0.2
    assert harm_diff["estimate"] == 0.0
    assert harm_x["hi"] > 0.05
    assert harm_x["contrast"] != harm_diff["contrast"]
    assert harm_x["contrast"] == "X"
    assert harm_diff["contrast"] == "X-N"
    decision = out["decision"]
    assert decision["gates"]["harm_gate"]["pass"] is False
    assert "harm_gate" in decision["reasons"]
    assert decision["label"] != A.LABEL_POSITIVE
    assert decision["label"] == A.LABEL_GATE_FAILURE


def test_arm_summary_reports_rates_with_n_and_descriptive_endpoints():
    rows = _main_rows(x_success=1, n_success=0)
    summary = A.arm_summary(rows, "N")
    assert summary["n"] == 8
    assert summary["success_rate"] == 0.0
    assert summary["attempts_per_task"] == 1.0
    assert summary["attempts_per_success"] is None
    assert summary["hold_ms_buckets"] == {"0": 8}
    assert summary["error_counts"] == {"database is locked": 8}
    assert summary["lock_error_tasks"] == 8
    x_summary = A.arm_summary(rows, "X")
    assert x_summary["success_rate"] == 1.0
    assert x_summary["attempts_per_success"] == 3.0
    assert x_summary["time_to_success_ms"] == 5.0


# ---------------------------------------------------------------------------
# Validity gates
# ---------------------------------------------------------------------------


def test_v0_passes_on_clean_rows_and_fails_on_a_bad_packet_hash():
    rows = _main_rows()
    absorptions = [_absorption("N"), _absorption("X")]
    ok = A.v0_check(rows, absorptions, packet_hashes=PACKET_HASHES)
    assert ok["pass"] is True
    bad = [dict(absorptions[1], packet_sha256="0" * 64)]
    failed = A.v0_check(rows, bad, packet_hashes=PACKET_HASHES)
    assert failed["pass"] is False
    assert any("sha256" in f for f in failed["failures"])


def test_v0_fails_when_a_registered_cell_is_missing():
    rows = _main_rows()
    absorptions = [_absorption("N"), _absorption("X")]
    cells = [(8001, 1), (8001, 2), (8001, 3), (8001, 4), (8003, 1), (8003, 2), (8003, 3), (8003, 4)]
    assert A.v0_check(rows, absorptions, packet_hashes=PACKET_HASHES, expected_cells=cells)["pass"]
    missing = A.v0_check(
        [r for r in rows if not (r["arm"] == "X" and r["index"] == 4)],
        absorptions,
        packet_hashes=PACKET_HASHES,
        expected_cells=cells,
    )
    assert missing["pass"] is False


def test_v1_requires_lock_errors_and_a_delivered_packet():
    rows = _main_rows(n_lock_errors=1)
    absorptions = [_absorption("N"), _absorption("X")]
    ok = A.v1_check(rows, absorptions, min_lock_error_tasks=1, min_lock_error_tasks_per_seed=1)
    assert ok["pass"] is True
    assert ok["n_arm_lock_error_tasks"] == 8

    no_locks = _main_rows(n_lock_errors=0)
    failed = A.v1_check(no_locks, absorptions, min_lock_error_tasks=1, min_lock_error_tasks_per_seed=1)
    assert failed["pass"] is False
    assert any("database is locked" in f for f in failed["failures"])

    no_delivery = [_absorption("N"), _absorption("X", delivered=False, received=False, absorbed=False)]
    failed2 = A.v1_check(rows, no_delivery, min_lock_error_tasks=1, min_lock_error_tasks_per_seed=1)
    assert failed2["pass"] is False
    assert any("delivered" in f for f in failed2["failures"])

    # The registered thresholds are 16 of 80 and one per seed.
    assert A.V1_MIN_LOCK_ERROR_TASKS == 16
    assert A.V1_MIN_LOCK_ERROR_TASKS_PER_SEED == 1
    small = A.v1_check(rows, absorptions)
    assert small["pass"] is False


def test_v2_requires_paired_cells_with_the_same_schedule():
    rows = _main_rows()
    ok = A.v2_check(rows)
    assert ok["pass"] is True
    assert ok["n_paired"] == 8

    broken = [dict(r) for r in rows]
    broken[0]["hold_ms"] = 999
    failed = A.v2_check(broken)
    assert failed["pass"] is False
    assert any("hold_ms" in f for f in failed["failures"])

    unpaired = [r for r in rows if not (r["arm"] == "X" and r["index"] == 1)]
    failed2 = A.v2_check(unpaired)
    assert failed2["pass"] is False


# ---------------------------------------------------------------------------
# The decision rule
# ---------------------------------------------------------------------------


def _validity(pass_all=True):
    return {
        "V0": {"pass": pass_all, "failures": [] if pass_all else ["v0 failed"]},
        "V1": {"pass": True, "failures": []},
        "V2": {"pass": True, "failures": []},
    }


def _decide(**overrides):
    kwargs = dict(
        validity=_validity(),
        delta_s={"lo": 0.2, "estimate": 0.5, "hi": 0.8, "n": 80},
        ratio_t={"lo": 1.0, "estimate": 1.05, "hi": 1.08, "n": 80},
        harm_x={"lo": 0.0, "estimate": 0.0, "hi": 0.01, "n": 80},
        harm_diff={"lo": 0.0, "estimate": 0.0, "hi": 0.01, "n": 80},
        n_per_arm=80,
        expected_n_per_arm=80,
        delivery={"delivered": 1, "received": 1, "absorbed": 1, "missing": 0},
    )
    kwargs.update(overrides)
    return A.decide(**kwargs)


def test_decision_positive_pilot_signal():
    decision = _decide()
    assert decision["label"] == A.LABEL_POSITIVE == "positive pilot signal"
    assert decision["reasons"] == []


def test_decision_signal_with_gate_failure():
    decision = _decide(ratio_t={"lo": 1.2, "estimate": 1.4, "hi": 1.5, "n": 80})
    assert decision["label"] == A.LABEL_GATE_FAILURE == "signal with gate failure"
    assert "cost_gate" in decision["reasons"]

    harm = _decide(harm_x={"lo": 0.0, "estimate": 0.1, "hi": 0.2, "n": 80})
    assert harm["label"] == A.LABEL_GATE_FAILURE
    assert "harm_gate" in harm["reasons"]

    harm_diff = _decide(harm_diff={"lo": 0.0, "estimate": 0.1, "hi": 0.2, "n": 80})
    assert harm_diff["label"] == A.LABEL_GATE_FAILURE

    delivery = _decide(delivery={"delivered": 0, "received": 0, "absorbed": 0, "missing": 1})
    assert delivery["label"] == A.LABEL_GATE_FAILURE
    assert "delivery" in delivery["reasons"]

    n_short = _decide(n_per_arm=79)
    assert n_short["label"] == A.LABEL_GATE_FAILURE
    assert "realised_n" in n_short["reasons"]


def test_decision_no_positive_signal():
    decision = _decide(delta_s={"lo": -0.1, "estimate": 0.0, "hi": 0.1, "n": 80})
    assert decision["label"] == A.LABEL_NO_SIGNAL == "no positive signal"
    assert "delta_s_lower_gt_zero" in decision["reasons"]

    zero = _decide(delta_s={"lo": 0.0, "estimate": 0.0, "hi": 0.0, "n": 80})
    assert zero["label"] == A.LABEL_NO_SIGNAL


def test_decision_void_on_a_validity_failure():
    decision = _decide(validity=_validity(pass_all=False))
    assert decision["label"] == A.LABEL_VOID == "VOID"
    assert decision["void"] is True
    assert any("V0" in r for r in decision["reasons"])


def test_decision_labels_are_only_the_four_frozen_ones():
    assert A.DECISION_LABELS == (
        "positive pilot signal",
        "signal with gate failure",
        "no positive signal",
        "VOID",
    )
    for label in A.DECISION_LABELS:
        assert label.lower() not in ("supported", "not supported")


def test_analyse_main_end_to_end_on_synthetic_rows():
    rows = _main_rows(x_success=1, n_success=0, x_tokens=100, n_tokens=100)
    absorptions = [_absorption("N"), _absorption("X")]
    out = A.analyse_main(
        rows,
        absorptions,
        phase="main",
        packet_hashes=PACKET_HASHES,
        expected_cells=[(s, i) for s in (8001, 8003) for i in range(1, 5)],
        expected_n_per_arm=8,
        b=200,
        min_lock_error_tasks=1,
        min_lock_error_tasks_per_seed=1,
    )
    assert out["n_paired"] == 8
    assert out["delta_s"]["estimate"] == 1.0
    assert out["ratio_t"]["estimate"] == 1.0
    assert out["decision"]["label"] == A.LABEL_POSITIVE
    assert out["validity"]["V0"]["pass"] is True
    assert out["validity"]["V1"]["pass"] is True
    assert out["validity"]["V2"]["pass"] is True
    assert out["harm_cases"] == []


def test_analyse_main_reports_harm_cases():
    rows = _main_rows(x_success=1, n_success=0, x_harm=1)
    absorptions = [_absorption("N"), _absorption("X")]
    out = A.analyse_main(
        rows,
        absorptions,
        phase="main",
        packet_hashes=PACKET_HASHES,
        expected_cells=[(s, i) for s in (8001, 8003) for i in range(1, 5)],
        expected_n_per_arm=8,
        b=100,
        min_lock_error_tasks=1,
        min_lock_error_tasks_per_seed=1,
    )
    assert len(out["harm_cases"]) == 8
    assert out["decision"]["label"] == A.LABEL_GATE_FAILURE
    assert "harm_gate" in out["decision"]["reasons"]


# ---------------------------------------------------------------------------
# The expiry stream analysis
# ---------------------------------------------------------------------------


def test_analyse_expiry_pairs_e_and_c():
    rows = []
    for seed in (8101, 8103):
        for index in range(1001, 1005):
            rows.append(
                _row(seed, index, "C", success=1, tokens=100, expiry_cleanup_tokens=0)
            )
            rows.append(
                _row(
                    seed,
                    index,
                    "E",
                    success=1,
                    tokens=100,
                    expiry_cleanup_tokens=50,
                    expiry_checks=1,
                    expired_entries_removed=1 if index > 1002 else 0,
                    stale_packet_uses=0,
                )
            )
    out = A.analyse_expiry(rows, phase="expiry", b=100)
    assert out["n_paired"] == 8
    assert out["contrasts"]["expiry_cleanup_tokens"]["estimate"] == 50.0
    assert out["contrasts"]["expiry_checks"]["estimate"] == 1.0
    assert out["contrasts"]["expired_entries_removed"]["estimate"] == 0.5
    assert out["cleanup"]["expired_entries_removed_E"] == 4
    assert out["cleanup"]["expired_entries_removed_C"] == 0
    assert out["arms"]["E"]["expiry_cleanup_tokens_per_task"] == 50.0
    assert out["arms"]["C"]["expiry_cleanup_tokens_per_task"] == 0.0
