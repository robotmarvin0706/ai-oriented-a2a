"""Opaque id formulas for the negotiation-filter experiment."""
from __future__ import annotations

import hashlib

from experiments.negotiation_filter.ids import (
    assert_no_label_words,
    make_base,
    negotiation_id,
    packet_id,
    proposal_id,
)


def test_formulas_for_fixed_input() -> None:
    base = make_base(2003, 0, "receiver", "structured")
    assert base == "2003|0|receiver|structured"
    assert packet_id(base, 1) == "pkt-nf-" + hashlib.sha256(
        ("negfilter-packet|" + base + "|1").encode("utf-8")
    ).hexdigest()[:16]
    assert proposal_id(base, 1) == "prop-nf-" + hashlib.sha256(
        ("negfilter-proposal|" + base + "|1").encode("utf-8")
    ).hexdigest()[:16]
    assert negotiation_id(base) == "neg-nf-" + hashlib.sha256(
        ("negfilter-chain|" + base).encode("utf-8")
    ).hexdigest()[:16]


def test_ids_have_no_class_or_label_words() -> None:
    base = make_base(2011, 138, "receiver", "prose")
    for value in (packet_id(base, 1), proposal_id(base, 2), negotiation_id(base)):
        assert_no_label_words(value)
