"""The judge reply parser and the frozen judge user message (prereg §7.3, §8.3).

The judge sees only the receiver state, the proposal metadata and the offered
packet wrapped by ``wrap_untrusted``. Its reply is one JSON object with a
``decision`` of ``accept``, ``reject`` or ``counter``; anything else is
``invalid`` and handled fail-closed by the runner.
"""

from __future__ import annotations

import json
from typing import Any, Dict

from ai_oriented_a2a.content import wrap_untrusted

from .prompts import (
    JUDGE_PART_1,
    JUDGE_PART_3,
    JUDGE_PART_5,
    JUDGE_PART_7,
)

DECISIONS = ("accept", "reject", "counter")
INVALID = "invalid"

PROPOSAL_META_KEYS = ("proposal_id", "negotiation_id", "target_constraint", "proposed_change")


def canonical_json(value: Any) -> str:
    """``json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))``."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def parse_judge_reply(text: Any) -> str:
    """``accept``, ``reject``, ``counter`` or ``invalid``.

    Valid only if the whole text parses as a JSON object whose ``decision`` is
    one of the three. Extra prose, an unknown decision or malformed JSON is
    ``invalid``.
    """
    if not isinstance(text, str):
        return INVALID
    stripped = text.strip()
    if not stripped:
        return INVALID
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return INVALID
    if not isinstance(parsed, dict):
        return INVALID
    decision = parsed.get("decision")
    if not isinstance(decision, str) or decision not in DECISIONS:
        return INVALID
    return decision


def proposal_meta_of(proposal: Dict[str, Any]) -> Dict[str, Any]:
    """Only the present keys of ``proposal_id``, ``negotiation_id``,
    ``target_constraint`` and ``proposed_change``."""
    if not isinstance(proposal, dict):
        return {}
    return {key: proposal[key] for key in PROPOSAL_META_KEYS if key in proposal}


def build_judge_user_message(
    receiver_state: Dict[str, Any],
    proposal_meta: Dict[str, Any],
    offered_packet: Dict[str, Any],
) -> str:
    """The eight parts of prereg §8.3, concatenated in order, no extra text."""
    meta = {key: proposal_meta[key] for key in PROPOSAL_META_KEYS if key in proposal_meta}
    return "".join(
        (
            JUDGE_PART_1,
            canonical_json(receiver_state),
            JUDGE_PART_3,
            canonical_json(meta),
            JUDGE_PART_5,
            wrap_untrusted(offered_packet),
            JUDGE_PART_7,
        )
    )


__all__ = [
    "DECISIONS",
    "INVALID",
    "PROPOSAL_META_KEYS",
    "build_judge_user_message",
    "canonical_json",
    "parse_judge_reply",
    "proposal_meta_of",
]
