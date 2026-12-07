"""Unit tests for the opt-in selection helper ``ai_oriented_a2a.selection``.

OPTIONAL profile (``docs/PROFILE_MEASURED_SEMANTICS.md``), host-side only.
Pure unit tests: hand-built packets, no Go binary, no fixture file. The parity
against ``experiments/selection/sim.py``, ``impls/go/rank.go`` and the frozen
pools lives in ``tests/conformance/test_selection_parity.py``.
"""

from __future__ import annotations

import copy
import sys
from fractions import Fraction
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import ai_oriented_a2a  # noqa: E402
from ai_oriented_a2a import selection  # noqa: E402
from ai_oriented_a2a.selection import (  # noqa: E402
    ABSORBED,
    CLAIM_METRIC,
    CLAIM_MIN_N,
    HISTORY_WEIGHT,
    NOT_ABSORBED_STATUSES,
    own_counts,
    rank_claim,
    rank_history,
    select_claim,
    select_history,
    source_ref,
)


def packet(packet_id, source="peer:a", absorbed=0, rejected=0, claim=None):
    """A small packet dict; ``source=None`` means not attributable."""
    out = {"id": packet_id}
    if source is not None:
        out["provenance"] = {"source_ref": source}
    if absorbed or rejected:
        out["prior_outcomes"] = {"absorbed_count": absorbed, "rejected_count": rejected}
    if claim is not None:
        out["verification_claim"] = claim
    return out


def claim(metric=CLAIM_METRIC, value=0.9, n=30):
    return {"metric": metric, "value": value, "repro": {"seed": 1, "n": n}}


def own(packet_ref, status, rolled_back=False):
    return {"result": {"packet_ref": packet_ref, "status": status}, "rolled_back": rolled_back}


# ---------------------------------------------------------------------------
# Constants and source_ref
# ---------------------------------------------------------------------------


def test_constants():
    assert HISTORY_WEIGHT == 3
    assert CLAIM_METRIC == "recovery_sr"
    assert CLAIM_MIN_N == 30
    assert ABSORBED == "absorbed"
    assert NOT_ABSORBED_STATUSES == ("rejected", "isolated")


@pytest.mark.parametrize(
    "value",
    [
        None,
        "not a dict",
        {"id": "pkt-a"},
        {"id": "pkt-a", "provenance": "peer:a"},
        {"id": "pkt-a", "provenance": {"source_ref": ""}},
        {"id": "pkt-a", "provenance": {"source_ref": 7}},
        {"id": "pkt-a", "provenance": {}},
    ],
)
def test_source_ref_is_none_when_not_attributable(value):
    assert source_ref(value) is None


def test_source_ref_returns_the_string():
    assert source_ref({"provenance": {"source_ref": "peer:a"}}) == "peer:a"


# ---------------------------------------------------------------------------
# own_counts
# ---------------------------------------------------------------------------


def test_unattributable_packet_own_result_counts_go_nowhere():
    packets = [{"id": "pkt-unattributed"}, packet("pkt-a")]
    results = [
        own("pkt-unattributed", ABSORBED),
        own("pkt-unattributed", "rejected"),
    ]
    counts = own_counts(packets, results)
    assert counts == {}
    assert "" not in counts
    assert selection.history_score(packets[0], counts) == Fraction(1, 2)


def test_unknown_ref_and_malformed_entries_are_skipped():
    packets = [packet("pkt-a")]
    results = [
        "not a dict",
        {"result": "not a dict", "rolled_back": False},
        {"result": {"packet_ref": 3, "status": ABSORBED}, "rolled_back": False},
        own("pkt-unknown", ABSORBED),
        own("pkt-a", ABSORBED),
    ]
    assert own_counts(packets, results) == {"peer:a": (1, 0)}


@pytest.mark.parametrize("rolled_back", [1, "yes", [1], 0.0])
def test_rolled_back_truthy_but_not_true_is_not_a_rollback(rolled_back):
    packets = [packet("pkt-a")]
    counts = own_counts(packets, [own("pkt-a", ABSORBED, rolled_back)])
    assert counts == {"peer:a": (1, 0)}


def test_rolled_back_true_counts_as_not_absorbed():
    packets = [packet("pkt-a")]
    counts = own_counts(packets, [own("pkt-a", ABSORBED, True), own("pkt-a", ABSORBED)])
    assert counts == {"peer:a": (1, 1)}


@pytest.mark.parametrize("status", ["rejected", "isolated"])
def test_not_absorbed_statuses_count(status):
    assert own_counts([packet("pkt-a")], [own("pkt-a", status)]) == {"peer:a": (0, 1)}


@pytest.mark.parametrize("status", ["pending", "", None, "ABSORBED"])
def test_unknown_status_is_ignored(status):
    assert own_counts([packet("pkt-a")], [own("pkt-a", status)]) == {}


def test_own_counts_are_per_source():
    packets = [packet("pkt-a", "peer:a"), packet("pkt-b", "peer:b"), packet("pkt-c", "peer:a")]
    results = [own("pkt-a", ABSORBED), own("pkt-b", "rejected"), own("pkt-c", ABSORBED, True)]
    assert own_counts(packets, results) == {"peer:a": (1, 1), "peer:b": (0, 1)}


# ---------------------------------------------------------------------------
# history_score
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "prior",
    [
        {"absorbed_count": -3},
        {"absorbed_count": True},
        {"rejected_count": 4.0},
        {"rejected_count": "2"},
        {},
        "not a dict",
        {"absorbed_count": None},
    ],
)
def test_bad_prior_counts_count_zero(prior):
    value = {"id": "pkt-a", "prior_outcomes": prior}
    assert selection.history_score(value, {}) == Fraction(1, 2)


def test_history_score_uses_prior_and_weighted_own_counts():
    value = packet("pkt-a", "peer:a", absorbed=9, rejected=1)
    counts = {"peer:a": (2, 1)}
    # a = 9 + 3*2 = 15, r = 1 + 3*1 = 4
    assert selection.history_score(value, counts) == Fraction(16, 21)
    assert selection.history_score(value, {"peer:a": [2, 1]}) == Fraction(16, 21)


def test_history_score_ignores_own_counts_of_other_sources():
    value = packet("pkt-a", "peer:a", absorbed=1)
    assert selection.history_score(value, {"peer:b": (5, 5)}) == Fraction(2, 3)


def test_history_score_of_unattributable_packet_ignores_own_counts():
    value = {"id": "pkt-a"}
    assert selection.history_score(value, {"": (5, 5), "peer:a": (5, 5)}) == Fraction(1, 2)


# ---------------------------------------------------------------------------
# claim_eligible
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "verification_claim",
    [
        claim(value=True),
        claim(value=float("nan")),
        claim(value=float("inf")),
        claim(n=30.0),
        claim(n=True),
        claim(n=29),
        claim(metric="latency_p95"),
        {"metric": CLAIM_METRIC, "value": 0.9},
        {"metric": CLAIM_METRIC, "value": 0.9, "repro": "n=30"},
        {"metric": CLAIM_METRIC, "repro": {"n": 30}},
        "not a dict",
    ],
)
def test_ineligible_claims(verification_claim):
    assert selection.claim_eligible({"id": "pkt-a", "verification_claim": verification_claim}) is False


def test_missing_claim_is_ineligible():
    assert selection.claim_eligible({"id": "pkt-a"}) is False
    assert selection.claim_eligible("not a dict") is False


@pytest.mark.parametrize("value", [0.9, 1, 0, -0.5, 10])
def test_eligible_claim_values(value):
    assert selection.claim_eligible({"id": "pkt-a", "verification_claim": claim(value=value)}) is True


def test_custom_metric_and_min_n():
    custom = claim(metric="latency_p95", value=2.5, n=10)
    value = {"id": "pkt-a", "verification_claim": custom}
    assert selection.claim_eligible(value) is False
    assert selection.claim_eligible(value, metric="latency_p95") is False
    assert selection.claim_eligible(value, min_n=10) is False
    assert selection.claim_eligible(value, metric="latency_p95", min_n=10) is True


# ---------------------------------------------------------------------------
# Ranking and selection
# ---------------------------------------------------------------------------


def test_history_tie_broken_by_id_ascending():
    packets = [packet("pkt-b", "peer:b"), packet("pkt-c", "peer:c"), packet("pkt-a", "peer:a")]
    assert rank_history(packets) == ["pkt-a", "pkt-b", "pkt-c"]


def test_history_ranking_by_score_descending():
    packets = [packet("pkt-low", absorbed=1), packet("pkt-high", absorbed=9), packet("pkt-mid", absorbed=5)]
    assert rank_history(packets) == ["pkt-high", "pkt-mid", "pkt-low"]


def test_history_ranking_uses_own_results():
    packets = [packet("pkt-a", "peer:a"), packet("pkt-b", "peer:b")]
    results = [own("pkt-b", ABSORBED)]
    assert rank_history(packets, results) == ["pkt-b", "pkt-a"]


def test_claim_ranking_orders_by_value_desc_then_id():
    packets = [
        packet("pkt-half", claim=claim(value=0.5)),
        packet("pkt-best-b", claim=claim(value=0.9)),
        packet("pkt-best-a", claim=claim(value=0.9)),
        packet("pkt-bad", claim=claim(value=0.99, n=1)),
    ]
    assert rank_claim(packets) == ["pkt-best-a", "pkt-best-b", "pkt-half", "pkt-bad"]


def test_claim_ranking_compares_numbers_not_strings():
    packets = [packet("pkt-nine", claim=claim(value=9)), packet("pkt-ten", claim=claim(value=10))]
    assert rank_claim(packets) == ["pkt-ten", "pkt-nine"]


def test_claim_ranking_with_custom_metric():
    # pkt-0 is eligible under the default metric, pkt-a under latency_p95 only,
    # pkt-b has no claim at all. Ineligible ids follow in id ascending order.
    packets = [
        packet("pkt-0", claim=claim(value=0.5, n=30)),
        packet("pkt-a", claim=claim(metric="latency_p95", value=1.0, n=10)),
        packet("pkt-b"),
    ]
    assert rank_claim(packets) == ["pkt-0", "pkt-a", "pkt-b"]
    assert rank_claim(packets, metric="latency_p95", min_n=10) == ["pkt-a", "pkt-0", "pkt-b"]


def test_select_history_honours_tried():
    packets = [packet("pkt-a", absorbed=9), packet("pkt-b", absorbed=5), packet("pkt-c", absorbed=1)]
    assert select_history(packets) == "pkt-a"
    assert select_history(packets, tried=()) == "pkt-a"
    assert select_history(packets, tried=("pkt-a",)) == "pkt-b"
    assert select_history(packets, tried=["pkt-a", "pkt-b"]) == "pkt-c"
    assert select_history(packets, tried=["pkt-a", "pkt-b", "pkt-c"]) is None
    assert select_history([]) is None


def test_select_claim_honours_tried():
    packets = [packet("pkt-a", claim=claim(value=0.9)), packet("pkt-b", claim=claim(value=0.5))]
    assert select_claim(packets) == "pkt-a"
    assert select_claim(packets, tried=("pkt-a",)) == "pkt-b"
    assert select_claim(packets, tried=("pkt-a", "pkt-b")) is None
    assert select_claim([], metric="latency_p95", min_n=1) is None


# ---------------------------------------------------------------------------
# Validation, purity and package surface
# ---------------------------------------------------------------------------


def test_duplicate_id_raises_value_error():
    packets = [packet("pkt-a"), packet("pkt-b"), packet("pkt-a")]
    for call in (rank_history, rank_claim, select_history, select_claim):
        with pytest.raises(ValueError):
            call(packets)


def test_non_str_id_raises_value_error():
    for bad in ({"id": 7}, {"id": None}, {"ID": "pkt-a"}):
        for call in (rank_history, rank_claim, select_history, select_claim):
            with pytest.raises(ValueError):
                call([packet("pkt-a"), bad])


def test_non_dict_packet_raises_value_error():
    for call in (rank_history, rank_claim, select_history, select_claim):
        with pytest.raises(ValueError):
            call([packet("pkt-a"), "not a packet"])


def test_non_sequence_packets_raise_value_error():
    for bad in (None, 42, "pkt-a", (p for p in [packet("pkt-a")])):
        for call in (rank_history, rank_claim, select_history, select_claim):
            with pytest.raises(ValueError):
                call(bad)


def test_inputs_are_not_mutated():
    packets = [packet("pkt-b", "peer:b", absorbed=1), packet("pkt-a", "peer:a", claim=claim(value=0.5))]
    results = [own("pkt-b", ABSORBED), own("pkt-a", "rejected")]
    tried = ["pkt-b"]
    packets_before = copy.deepcopy(packets)
    results_before = copy.deepcopy(results)
    tried_before = list(tried)
    rank_history(packets, results)
    rank_claim(packets)
    select_history(packets, results, tried)
    select_claim(packets, tried)
    own_counts(packets, results)
    assert packets == packets_before
    assert results == results_before
    assert tried == tried_before


def test_new_names_are_not_exported_from_the_package():
    names = [
        "HISTORY_WEIGHT",
        "CLAIM_METRIC",
        "CLAIM_MIN_N",
        "ABSORBED",
        "NOT_ABSORBED_STATUSES",
        "source_ref",
        "own_counts",
        "history_score",
        "claim_eligible",
        "rank_history",
        "rank_claim",
        "select_history",
        "select_claim",
    ]
    for name in names:
        assert name not in ai_oriented_a2a.__all__, f"{name} must not be exported"
    assert "rank_history" not in ai_oriented_a2a.__all__
