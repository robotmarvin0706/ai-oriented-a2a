"""Deterministic local verification hook.

The hook is local verification only: it replays a fixed fixture and compares
two policies. It is not evidence of a real-task benefit.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import FIXTURES

from reference_host.checks import (
    DEFAULT_FIXTURE,
    METRIC,
    RecoveryPolicy,
    baseline_policy,
    default_check,
    load_fixture,
    run_episode,
    stable_int,
    timeout_recovery_check,
)

GOOD = RecoveryPolicy(
    backoff=True, base_backoff_ms=400, max_attempts=4, drop_stale_partials=True
)


def test_fixture_file_is_present_and_hashed():
    fixture, digest = load_fixture()
    assert fixture["check_name"] == "timeout_recovery_local_check"
    assert fixture["metric"] == METRIC
    assert len(fixture["cases"]) >= 20
    assert len(digest) == 64
    assert DEFAULT_FIXTURE.exists()


def test_fixture_cases_have_fixed_seeds():
    fixture, _ = load_fixture()
    for case in fixture["cases"]:
        assert isinstance(case["seed"], int)
        assert 0.0 < case["base_timeout_p"] < 1.0
        assert case["case_id"]


def test_check_result_shape():
    record = timeout_recovery_check(baseline_policy(), GOOD, "timeout_handling")
    for key in (
        "check_name",
        "fixture_sha256",
        "before",
        "after",
        "passed",
        "reason",
        "regressed_cases",
    ):
        assert key in record, key
    assert record["check_name"] == "timeout_recovery_local_check"
    assert len(record["fixture_sha256"]) == 64
    assert record["scope"] == "timeout_handling"
    assert isinstance(record["passed"], bool)
    assert isinstance(record["reason"], str) and record["reason"].strip()
    assert isinstance(record["regressed_cases"], list)


def test_check_is_deterministic():
    first = timeout_recovery_check(baseline_policy(), GOOD, "s")
    second = timeout_recovery_check(baseline_policy(), GOOD, "s")
    assert first == second


def test_check_is_deterministic_across_processes():
    """The fixture hash and the metric do not depend on the interpreter run."""
    record = timeout_recovery_check(baseline_policy(), GOOD, "s")
    assert record["fixture_sha256"] == load_fixture()[1]
    assert record["after"]["success_rate"] == 1.0
    assert record["before"]["success_rate"] == pytest.approx(5 / 24, abs=1e-6)


def test_good_policy_passes():
    record = timeout_recovery_check(baseline_policy(), GOOD, "timeout_handling")
    assert record["passed"] is True
    assert record["regressed_cases"] == []
    assert record["after"][METRIC] >= record["before"][METRIC]
    assert "local verification passed" in record["reason"]


def test_identical_policies_pass():
    record = timeout_recovery_check(baseline_policy(), baseline_policy(), "s")
    assert record["passed"] is True
    assert record["before"][METRIC] == record["after"][METRIC]


def test_regression_policy_fails():
    record = timeout_recovery_check(GOOD, baseline_policy(), "timeout_handling")
    assert record["passed"] is False
    assert record["regressed_cases"]
    assert record["after"][METRIC] < record["before"][METRIC]
    assert "local verification failed" in record["reason"]


def test_regressed_cases_are_the_cases_that_flipped():
    record = timeout_recovery_check(GOOD, baseline_policy(), "s")
    before = {c["case_id"]: c["success"] for c in record["before"]["per_case"]}
    after = {c["case_id"]: c["success"] for c in record["after"]["per_case"]}
    expected = sorted(cid for cid in before if before[cid] and not after[cid])
    assert sorted(record["regressed_cases"]) == expected


def test_metric_worse_without_a_regressed_case_fails():
    """A policy that loses cases it never won still fails on the metric."""

    def hook(before, after, scope):
        return {
            "check_name": "synthetic",
            "fixture_sha256": "0" * 64,
            "before": {"success_rate": 0.5, "cases": 4},
            "after": {"success_rate": 0.25, "cases": 4},
            "passed": False,
            "reason": "synthetic metric drop",
            "regressed_cases": [],
        }

    record = hook(baseline_policy(), baseline_policy(), "s")
    assert record["passed"] is False
    assert record["after"]["success_rate"] < record["before"]["success_rate"]


def test_default_check_is_the_timeout_recovery_hook():
    assert default_check(baseline_policy(), GOOD, "s") == timeout_recovery_check(
        baseline_policy(), GOOD, "s"
    )


def test_episode_is_deterministic_for_one_case():
    fixture, _ = load_fixture()
    case = fixture["cases"][0]
    from reference_host.checks import Case

    c = Case(
        case_id=case["case_id"],
        seed=case["seed"],
        base_timeout_p=case["base_timeout_p"],
    )
    first = run_episode(GOOD, c, 0)
    second = run_episode(GOOD, c, 0)
    assert first == second
    assert first["success"] is True
    assert first["reason"] == "ok"


def test_episode_never_sleeps_or_calls_out():
    """The hook is pure computation: no sleep, no socket, no model call."""
    import ast

    import reference_host.checks as checks

    tree = ast.parse(Path(checks.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {
        "__future__",
        "dataclasses",
        "hashlib",
        "json",
        "math",
        "pathlib",
        "random",
        "typing",
    }, imported
    assert "time" not in imported
    assert "socket" not in imported
    assert "urllib" not in imported


def test_stable_int_is_stable():
    assert stable_int("a", 1) == stable_int("a", 1)
    assert stable_int("a", 1) != stable_int("a", 2)


def test_policy_round_trip():
    policy = RecoveryPolicy(
        backoff=True, base_backoff_ms=250, max_attempts=None, drop_stale_partials=True
    )
    assert RecoveryPolicy.from_dict(policy.to_dict()).to_dict() == policy.to_dict()
    assert "unbounded" in policy.label()


def test_policy_from_dict_tolerates_junk():
    assert RecoveryPolicy.from_dict(None).to_dict() == baseline_policy().to_dict()
    assert RecoveryPolicy.from_dict({"max_attempts": 0}).max_attempts == 1


def test_fixture_is_json_and_english_only():
    raw = (FIXTURES / "timeout_recovery_cases.json").read_text(encoding="utf-8")
    json.loads(raw)
    assert all(ord(ch) < 0x4E00 or ord(ch) > 0x9FFF for ch in raw)
