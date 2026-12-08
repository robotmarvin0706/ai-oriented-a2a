"""OPTIONAL profile helpers (docs/PROFILE_MEASURED_SEMANTICS.md): the packet
selection rules of ``docs/PREREG_SELECTION.md`` §7.2 (history) and §7.3
(verification claim) as a host-side, opt-in helper.

This module is host-side only and opt-in: nothing imports it from the core
package, it changes no wire format, adds no field to any message and is not
part of ``ai_oriented_a2a.__all__``. Callers use
``from ai_oriented_a2a.selection import rank_history``. Standard library only.

It mirrors two references bit for bit:

- ``experiments/selection/sim.py`` (``history_score``, ``claim_eligible``),
- ``impls/go/rank.go`` (``ownCountsBySource``, ``historyScore``,
  ``compareScores``, ``rankHistory``, ``claimEligible``, ``rankClaim``).

The experiment breaks history ties with a seeded RNG; this helper uses the
deterministic tie-breaker of ``rank.go`` instead: packet id ascending (Python
``str`` order, which equals UTF-8 byte order), and the ineligible claims of
§7.3 by packet id ascending as well.

Pure functions only: no I/O, no global state, inputs are never mutated.
"""

from __future__ import annotations

import math
from collections.abc import Sequence as _SequenceABC
from fractions import Fraction
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: Weight of one own result against one prior outcome (§7.2).
HISTORY_WEIGHT = 3
#: The only metric a verification claim may report to be selectable (§7.3).
CLAIM_METRIC = "recovery_sr"
#: Minimum reproduction count of an eligible claim (§7.3).
CLAIM_MIN_N = 30
#: Absorption Result status that counts as the packet having worked.
ABSORBED = "absorbed"
#: Absorption Result statuses that count as the packet not having worked.
NOT_ABSORBED_STATUSES = ("rejected", "isolated")


def source_ref(packet: Any) -> Optional[str]:
    """Return ``packet["provenance"]["source_ref"]`` or ``None``.

    Only a dict packet with a dict ``provenance`` and a non-empty string
    ``source_ref`` is attributable to a source; everything else (missing key,
    empty string, other types) yields ``None``, never ``""``. Mirrors Go
    ``sourceRef``.
    """
    if not isinstance(packet, dict):
        return None
    provenance = packet.get("provenance")
    if not isinstance(provenance, dict):
        return None
    ref = provenance.get("source_ref")
    if isinstance(ref, str) and ref:
        return ref
    return None


def own_counts(packets: Sequence[Any], own_results: Iterable[Any]) -> Dict[str, Tuple[int, int]]:
    """Count own Absorption Results per source: ``{source: (absorbed, not)}``.

    Every entry of ``own_results`` is ``{"result": <Absorption Result dict>,
    "rolled_back": <bool>}``. Entries that are not dicts, have no dict
    ``result``, have no string ``result["packet_ref"]``, or refer to a packet
    that is not in ``packets`` or not attributable to a source are skipped:
    such results are attributed to nothing, not to an empty-string source.
    ``rolled_back`` counts only when it is exactly ``True`` (JSON true).

    ``absorbed`` counts when the status is :data:`ABSORBED` and the result was
    not rolled back; :data:`NOT_ABSORBED_STATUSES` (and an absorbed result that
    was rolled back) count as not absorbed; any other status is ignored.
    Sources with no counted result are absent from the dict. Mirrors Go
    ``ownCountsBySource``.
    """
    source_by_id: Dict[str, str] = {}
    for packet in packets:
        if not isinstance(packet, dict):
            continue
        source = source_ref(packet)
        if source is None:
            continue
        packet_id = packet.get("id")
        if isinstance(packet_id, str):
            source_by_id[packet_id] = source
    counts: Dict[str, Tuple[int, int]] = {}
    for entry in own_results or ():
        if not isinstance(entry, dict):
            continue
        result = entry.get("result")
        if not isinstance(result, dict):
            continue
        ref = result.get("packet_ref")
        if not isinstance(ref, str):
            continue
        source = source_by_id.get(ref)
        if source is None:
            continue
        status = result.get("status")
        rolled_back = entry.get("rolled_back") is True
        absorbed, not_absorbed = counts.get(source, (0, 0))
        if status == ABSORBED and not rolled_back:
            counts[source] = (absorbed + 1, not_absorbed)
        elif status in NOT_ABSORBED_STATUSES or (status == ABSORBED and rolled_back):
            counts[source] = (absorbed, not_absorbed + 1)
    return counts


def _prior_count(packet: Any, field: str) -> int:
    """A non-negative integer ``prior_outcomes[field]``, else 0 (Go ``priorCount``)."""
    if not isinstance(packet, dict):
        return 0
    prior = packet.get("prior_outcomes")
    if not isinstance(prior, dict):
        return 0
    value = prior.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def history_score(packet: Any, own: Optional[Dict[str, Sequence[int]]]) -> Fraction:
    """§7.2 score: Beta(1, 1) mean of prior outcomes plus 3 x own results.

    ``own`` maps source -> a 2-item sequence ``(absorbed, not_absorbed)``, so
    both the tuples of :func:`own_counts` and the ``[a, r]`` lists of
    ``experiments/selection/sim.py`` work. A packet that is not attributable to
    a source gets no own counts, only its prior outcomes. Mirrors Go
    ``historyScore`` and ``compareScores`` (the returned ``Fraction`` compares
    exactly).
    """
    own_absorbed = 0
    own_not_absorbed = 0
    source = source_ref(packet)
    if source is not None and own:
        pair = own.get(source)
        if pair:
            own_absorbed = int(pair[0])
            own_not_absorbed = int(pair[1])
    a = _prior_count(packet, "absorbed_count") + HISTORY_WEIGHT * own_absorbed
    r = _prior_count(packet, "rejected_count") + HISTORY_WEIGHT * own_not_absorbed
    return Fraction(a + 1, a + r + 2)


def claim_eligible(packet: Any, metric: str = CLAIM_METRIC, min_n: int = CLAIM_MIN_N) -> bool:
    """§7.3: is the packet's verification claim good enough to be selected?

    Requires a dict ``verification_claim`` with ``metric`` equal to ``metric``,
    a dict ``repro`` whose ``n`` is an ``int`` (not a ``bool``) and ``>= min_n``,
    and a ``value`` that is an ``int`` or ``float`` (not a ``bool``) and finite.

    One documented edge on purpose: a ``bool`` value is ineligible here, as in
    Go ``claimEligible`` (a JSON ``true``/``false`` is not a number), while
    ``experiments/selection/sim.py`` would accept it because ``bool`` is an
    ``int`` subclass in Python. The helper follows Go.
    """
    if not isinstance(packet, dict):
        return False
    claim = packet.get("verification_claim")
    if not isinstance(claim, dict):
        return False
    if claim.get("metric") != metric:
        return False
    repro = claim.get("repro")
    if not isinstance(repro, dict):
        return False
    n = repro.get("n")
    if isinstance(n, bool) or not isinstance(n, int) or n < min_n:
        return False
    value = claim.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def _claim_value(packet: Dict[str, Any]) -> Fraction:
    """Exact numeric value of an eligible claim (never ``str`` sorted)."""
    value = packet["verification_claim"]["value"]
    if isinstance(value, int):
        return Fraction(value)
    return Fraction(str(value))


def _validated_packets(packets: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Return ``(packets, ids)`` or raise ``ValueError`` on a malformed pool."""
    if isinstance(packets, (str, bytes)) or not isinstance(packets, _SequenceABC):
        raise ValueError("packets must be a sequence of packet dicts")
    items: List[Dict[str, Any]] = []
    ids: List[str] = []
    seen = set()
    for packet in packets:
        if not isinstance(packet, dict):
            raise ValueError("each packet must be a dict")
        packet_id = packet.get("id")
        if not isinstance(packet_id, str):
            raise ValueError("each packet must have a string id")
        if packet_id in seen:
            raise ValueError("duplicate packet id: %r" % (packet_id,))
        seen.add(packet_id)
        items.append(packet)
        ids.append(packet_id)
    return items, ids


def rank_history(packets: Sequence[Any], own_results: Iterable[Any] = ()) -> List[str]:
    """All packet ids by §7.2 score descending, ties by packet id ascending.

    Scores are exact ``Fraction`` values, so the comparison is exact. Raises
    ``ValueError`` for a malformed packet sequence (see
    ``select_history``). Mirrors Go ``rankHistory``.
    """
    items, ids = _validated_packets(packets)
    counts = own_counts(items, own_results)
    scored = [(history_score(packet, counts), packet_id) for packet, packet_id in zip(items, ids)]
    scored.sort(key=lambda item: item[1])
    scored.sort(key=lambda item: item[0], reverse=True)
    return [packet_id for _, packet_id in scored]


def rank_claim(
    packets: Sequence[Any],
    metric: str = CLAIM_METRIC,
    min_n: int = CLAIM_MIN_N,
) -> List[str]:
    """All packet ids by §7.3: eligible first by value descending (ties by id
    ascending), then every ineligible packet by id ascending.

    Claim values are compared as exact numbers, never as strings. Raises
    ``ValueError`` for a malformed packet sequence. Mirrors Go ``rankClaim``.
    """
    items, ids = _validated_packets(packets)
    eligible: List[Tuple[Fraction, str]] = []
    ineligible: List[str] = []
    for packet, packet_id in zip(items, ids):
        if claim_eligible(packet, metric, min_n):
            eligible.append((_claim_value(packet), packet_id))
        else:
            ineligible.append(packet_id)
    eligible.sort(key=lambda item: item[1])
    eligible.sort(key=lambda item: item[0], reverse=True)
    return [packet_id for _, packet_id in eligible] + sorted(ineligible)


def select_history(
    packets: Sequence[Any],
    own_results: Iterable[Any] = (),
    tried: Iterable[str] = (),
) -> Optional[str]:
    """First untried id of :func:`rank_history`, or ``None`` when nothing is left.

    A packet is never tried twice (§7): ids in ``tried`` are skipped. Raises
    ``ValueError`` for a malformed packet sequence.
    """
    skip = set(tried or ())
    for packet_id in rank_history(packets, own_results):
        if packet_id not in skip:
            return packet_id
    return None


def select_claim(
    packets: Sequence[Any],
    tried: Iterable[str] = (),
    metric: str = CLAIM_METRIC,
    min_n: int = CLAIM_MIN_N,
) -> Optional[str]:
    """First untried id of :func:`rank_claim`, or ``None`` when nothing is left.

    Raises ``ValueError`` for a malformed packet sequence.
    """
    skip = set(tried or ())
    for packet_id in rank_claim(packets, metric, min_n):
        if packet_id not in skip:
            return packet_id
    return None
