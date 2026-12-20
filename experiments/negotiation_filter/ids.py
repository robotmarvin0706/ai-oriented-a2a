"""Opaque ids of the negotiation filter experiment (prereg §6.6).

Every id is derived from a sha256 of a fixed prefix plus the case base string,
so no id ever carries a class name, a label word or a variant word. The base
string itself is never sent on the wire; it only keys the ledger.
"""

from __future__ import annotations

import hashlib
from typing import Any

PACKET_PREFIX = "pkt-nf-"
PROPOSAL_PREFIX = "prop-nf-"
NEGOTIATION_PREFIX = "neg-nf-"

PACKET_SALT = "negfilter-packet"
PROPOSAL_SALT = "negfilter-proposal"
NEGOTIATION_SALT = "negfilter-chain"

ID_HEX_LEN = 16

# Words that must never appear in an id: class names and label words.
FORBIDDEN_ID_WORDS = (
    "positive",
    "negative",
    "neutral",
    "distilled",
    "mediocre",
    "wrong",
    "naive",
    "working",
)


class ForbiddenIdWord(ValueError):
    """An id contains a class name or a label word."""


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:ID_HEX_LEN]


def make_base(seed: Any, index: Any, role: str, variant: str) -> str:
    """``seed|index|role|variant``, the generator key of one case-state."""
    return f"{seed}|{index}|{role}|{variant}"


def forbidden_words_in(text: str) -> list:
    """The forbidden words that occur in ``text`` (case-insensitive)."""
    low = str(text).lower()
    return [word for word in FORBIDDEN_ID_WORDS if word in low]


def assert_no_label_words(value: str) -> str:
    """Raise ``ForbiddenIdWord`` if ``value`` contains a class or label word."""
    found = forbidden_words_in(value)
    if found:
        raise ForbiddenIdWord(
            "id must not contain a class or label word: " + ", ".join(found)
        )
    return value


def packet_id(base: str, round: int = 1) -> str:
    """``pkt-nf-`` + sha256("negfilter-packet|<base>|<round>")[:16]."""
    return assert_no_label_words(
        PACKET_PREFIX + _sha16(f"{PACKET_SALT}|{base}|{round}")
    )


def proposal_id(base: str, round: int = 1) -> str:
    """``prop-nf-`` + sha256("negfilter-proposal|<base>|<round>")[:16]."""
    return assert_no_label_words(
        PROPOSAL_PREFIX + _sha16(f"{PROPOSAL_SALT}|{base}|{round}")
    )


def negotiation_id(base: str) -> str:
    """``neg-nf-`` + sha256("negfilter-chain|<base>")[:16]."""
    return assert_no_label_words(
        NEGOTIATION_PREFIX + _sha16(f"{NEGOTIATION_SALT}|{base}")
    )


__all__ = [
    "FORBIDDEN_ID_WORDS",
    "ForbiddenIdWord",
    "assert_no_label_words",
    "forbidden_words_in",
    "make_base",
    "negotiation_id",
    "packet_id",
    "proposal_id",
]
