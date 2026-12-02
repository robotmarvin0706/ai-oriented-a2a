"""Seed packets (``experiments/seed_packets``) and their place in the default corpus.

Covers: the committed packets are exactly a fresh build (byte-identical, reruns
stable), every packet passes the public-corpus rules of
``tests/interop/test_datasets.py``, the default lookup corpus is complete and
unblocked, counter-examples are never offered, and typical English queries hit a
relevant first packet.

Run: pytest tests/experiments/test_seed_packets.py -q
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ai_oriented_a2a.content import content_policy_rejection  # noqa: E402
from ai_oriented_a2a.protocol import check_incoming  # noqa: E402
from experiments.seed_packets import build as BUILD  # noqa: E402
from experiments.seed_packets.build import (  # noqa: E402
    OUTPUT_DIR,
    SEED,
    build_packets,
    write_packets,
)
from mcp_a2a import lookup  # noqa: E402
from mcp_a2a.lookup import (  # noqa: E402
    approx_tokens,
    corpus_dirs,
    is_counter_example,
    load_corpora,
    query_packets,
)

SEED_DIR = REPO / "datasets" / "seed_packets" / "packets"
COMMITTED = sorted(SEED_DIR.glob("pkt-seed-*.json"))

#: The ten typical English queries of tests/mcp_bridge/test_fresh_install.py.
TYPICAL_QUERIES = (
    "tool call timeout",
    "HTTP 429 rate limit",
    "retry storm",
    "stale partial results",
    "request timed out after retries",
    "backoff and jitter",
    "slow upstream tool",
    "partial results after timeout",
    "rate limited API",
    "circuit breaker open",
)

#: Non-counter-example packets of each family (counter-examples cannot appear).
SYNTH_TIMEOUT = (
    "pkt-synth-timeout-001",
    "pkt-synth-timeout-002",
    "pkt-synth-timeout-003",
    "pkt-synth-timeout-005",
    "pkt-synth-timeout-006",
    "pkt-synth-timeout-007",
    "pkt-synth-timeout-008",
)
SEED_TIMEOUT = (
    "pkt-seed-timeout-001",
    "pkt-seed-timeout-002",
    "pkt-seed-timeout-005",
    "pkt-seed-timeout-006",
)
SEED_TIMEOUT_RUNS = (
    "pkt-seed-timeout-run-001",
    "pkt-seed-timeout-run-002",
    "pkt-seed-timeout-run-003",
)
SEED_429 = (
    "pkt-seed-429-001",
    "pkt-seed-429-002",
    "pkt-seed-429-005",
    "pkt-seed-429-006",
)

TIMEOUT_FAMILY = set(SYNTH_TIMEOUT) | set(SEED_TIMEOUT) | set(SEED_TIMEOUT_RUNS)
STALE_PARTIAL = {
    "pkt-seed-timeout-001",
    "pkt-seed-timeout-002",
    "pkt-seed-timeout-005",
    "pkt-seed-timeout-006",
    "pkt-synth-timeout-002",
}

#: Expected sets per query: the first item of the default lookup must be in the
#: set. Hand-written from a probe of the current default corpus; each set holds
#: the first hit plus other packets that plainly answer the query.
EXPECTED_FIRST_IDS = {
    "tool call timeout": TIMEOUT_FAMILY,
    "HTTP 429 rate limit": set(SEED_429),
    "retry storm": {
        "pkt-seed-timeout-001",
        "pkt-seed-timeout-006",
        "pkt-seed-429-006",
        "pkt-synth-timeout-001",
        "pkt-synth-timeout-007",
    },
    "stale partial results": STALE_PARTIAL,
    "request timed out after retries": TIMEOUT_FAMILY,
    "backoff and jitter": set(SYNTH_TIMEOUT) | set(SEED_TIMEOUT) | set(SEED_429),
    "slow upstream tool": {
        "pkt-synth-timeout-001",
        "pkt-synth-timeout-003",
    }
    | set(SEED_TIMEOUT)
    | set(SEED_TIMEOUT_RUNS),
    "partial results after timeout": STALE_PARTIAL,
    "rate limited API": set(SEED_429),
    # No packet in the default corpus covers circuit breakers; a miss is expected.
    "circuit breaker open": set(),
}


@pytest.fixture(scope="session")
def public_checker():
    """``check_public_packet`` from tests/interop/test_datasets.py, loaded by path."""
    pytest.importorskip("jsonschema")
    path = REPO / "tests" / "interop" / "test_datasets.py"
    spec = importlib.util.spec_from_file_location("_seed_public_dataset_checks", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check_public_packet


def _packets():
    return [json.loads(path.read_text(encoding="utf-8")) for path in COMMITTED]


def test_committed_packets_match_a_fresh_build(tmp_path):
    fresh = tmp_path / "packets"
    written = write_packets(build_packets(), fresh)

    committed = sorted(SEED_DIR.glob("*.json"))
    assert len(COMMITTED) >= 20
    assert sorted(path.name for path in written) == sorted(path.name for path in committed)

    for path in committed:
        assert (fresh / path.name).read_bytes() == path.read_bytes(), path.name
        assert json.loads(path.read_text(encoding="utf-8"))["id"] == path.stem

    first = {path.name: path.read_bytes() for path in written}
    second_dir = tmp_path / "packets-again"
    write_packets(build_packets(), second_dir)
    second = {path.name: path.read_bytes() for path in sorted(second_dir.glob("*.json"))}
    assert first == second
    # The canonical writer renders exactly the committed bytes.
    for packet in build_packets():
        assert BUILD.render(packet) == first[f"{packet['id']}.json"]
    assert SEED == BUILD.SEED
    assert OUTPUT_DIR == SEED_DIR


@pytest.mark.parametrize("path", COMMITTED, ids=lambda path: path.stem)
def test_each_new_packet_meets_public_corpus_rules(path, public_checker):
    packet = json.loads(path.read_text(encoding="utf-8"))

    assert "signature" not in packet
    assert public_checker(packet) == []
    assert content_policy_rejection(packet) is None
    assert check_incoming(packet) is None
    assert approx_tokens(json.dumps(packet["content"], ensure_ascii=False)) <= 200
    if is_counter_example(packet):
        assert packet["content"]["counter_example"] is True


def test_default_corpus_is_complete_and_unblocked():
    packets, unreadable, per_directory = load_corpora(corpus_dirs())
    assert unreadable == []
    assert len(packets) >= 28
    ids = [packet["id"] for packet in packets]
    assert len(ids) == len(set(ids))
    assert len(per_directory) >= 2

    allowed, blocked = lookup._blocked(packets)
    assert blocked == []
    assert len(allowed) == len(packets)

    result = query_packets("tool call timeout")
    assert result["corpus"]["unreadable"] == []
    assert result["corpus"]["packets"] >= 28
    assert result["blocked"] == []
    assert result["notice"]


def test_counter_examples_do_not_appear_in_lookup_items():
    counter_ids = {packet["id"] for packet in _packets() if is_counter_example(packet)}
    assert counter_ids, "the seed corpus must contain counter-examples"
    for query in TYPICAL_QUERIES:
        returned = {item["id"] for item in query_packets(query)["items"]}
        assert not (returned & counter_ids), query


def test_tool_call_timeout_fits_at_least_four_items():
    result = query_packets("tool call timeout")
    assert len(result["items"]) >= 4
    relevant = TIMEOUT_FAMILY | {
        "pkt-seed-version-001",
        "pkt-seed-version-002",
        "pkt-seed-version-003",
    }
    assert {item["id"] for item in result["items"]} <= relevant


def test_rate_limit_queries_pin_the_429_seed_packets():
    rate_limit = {f"pkt-seed-429-{index:03d}" for index in (1, 2, 5, 6)}
    for query in ("rate limited API", "HTTP 429 rate limit"):
        expected = EXPECTED_FIRST_IDS[query]
        assert expected == rate_limit
        assert "pkt-synth-timeout-005" not in expected


def test_first_result_is_in_the_expected_set_for_typical_queries():
    assert tuple(EXPECTED_FIRST_IDS) == TYPICAL_QUERIES
    hits = []
    misses = []
    for query in TYPICAL_QUERIES:
        items = query_packets(query)["items"]
        first_id = items[0]["id"] if items else None
        hit = first_id is not None and first_id in EXPECTED_FIRST_IDS[query]
        hits.append(hit)
        if not hit:
            misses.append((query, first_id))
    assert sum(hits) >= 8, f"first hits {sum(hits)}/10, misses: {misses}"
    # The uncovered query is the circuit-breaker one and nothing else.
    assert [query for query, _ in misses] == ["circuit breaker open"]
