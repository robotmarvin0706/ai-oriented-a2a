"""OPTIONAL profile helpers (docs/PROFILE_MEASURED_SEMANTICS.md): the guarded
``repro`` fast path of ``docs/PREREG_BUDGET.md`` §6.1-§6.4 (experiment arm D2
``repro_guarded_fast_path``) as a host-side, opt-in helper.

This module is host-side only and opt-in: nothing in the core package imports
it, it changes no wire format, adds no field to any message and is not part of
``ai_oriented_a2a.__all__``. Callers use
``from ai_oriented_a2a.repro_fastpath import route_for_packet``. Standard
library only.

The rules are a receiver convention of the budget experiment, not part of
SPEC.md: the helpers only read ``verification_claim`` and, for the source flag
check, ``provenance.source_ref``, both of which
``schema/experience-packet.schema.json`` already declares.

It mirrors three references bit for bit:

- ``experiments/budget/stream.py`` (``source_of``, ``ineligible_code``,
  ``eligibility``, ``ELIGIBILITY_REASONS``),
- ``experiments/budget/sim.py`` (``claimed_value``, ``reference_of``,
  ``route_of``, ``route_for_packet``, ``probation_threshold`` and the inline
  decisions of ``_guarded_fast_accept`` / ``_check_probation``),
- ``impls/go/repro.go`` (``reproEligibility``, ``routeForPacket``,
  ``probationThreshold``, ``spotCheckDecision``, ``probationVerdict``).

The experiment hard-codes the host's scenario id, model name and metric. Here
they are required keyword-only parameters with no defaults, so no caller can
inherit another host's values by accident; the experiment's values are exposed
as ``EXPERIMENT_*`` constants for tests and documentation only.

Pure functions only: no I/O, no global state, inputs are never mutated, and a
malformed packet is never an error, only an ineligible candidate.
"""

from __future__ import annotations

from typing import Any, Iterable, NamedTuple, Optional, Tuple

# ---------------------------------------------------------------------------
# Registered constants (§6.1-§6.4, §9.4, §16)
# ---------------------------------------------------------------------------

#: Isolation ΔSR a policy change needs to be promoted (§6.3 margin, host §11).
DSR_THRESHOLD = 0.05
#: Claimed value above the reference SR that earns a fast accept (§6.3).
ACCEPT_MARGIN = 0.20
#: Spot-check episodes one fast accept runs before it is installed (§6.4).
SPOT_CHECK_N = 4
#: Slack below the claimed value that a probation window may fall (§6.4).
PROBATION_TOL = 0.30
#: Fewest episodes that define a reference SR (§6.2).
REFERENCE_MIN = 12
#: Most recent episodes the reference SR averages (§6.2).
REFERENCE_MAX = 60
#: Smallest ``repro.n`` that makes a claim eligible (§6.1 check 7).
MIN_REPRO_N = 30
#: Tokens one fast accept may spend (absorb block + spot-check episodes, §6.4).
TOTAL_TOKEN_BUDGET = 3000
#: Tasks a probation window covers before it is judged (§6.4).
PROBATION_TASKS = 2

#: §6.3 route names.
ROUTE_FAST_REJECT = "fast_reject"
ROUTE_FAST_ACCEPT = "fast_accept"
ROUTE_FULL_GATE = "full_gate"

#: §6.1 ineligibility reasons, in check order (first failed check wins).
ELIGIBILITY_REASONS = (
    "no_claim",
    "metric",
    "scenario",
    "value",
    "no_repro",
    "model",
    "n",
    "seed",
    "flagged_source",
)

#: Prefix of the logged form of an ineligibility reason (§6.1).
INELIGIBLE_PREFIX = "repro_ineligible:"
#: Code of a candidate that is eligible but whose host has no reference yet (§6.2).
NO_REFERENCE = "repro_no_reference"
#: Reason of a §6.3 fast reject (logging only; the route carries no code).
FAST_REJECT_REASON = "repro_claim_below_reference"
#: Reason of a failed spot check with usable recovery parameters (§6.4).
SPOT_CHECK_FAILED = "spot_check_failed"
#: Reason of a spot check that would exceed the token budget (§6.4).
SPOT_CHECK_BUDGET_EXCEEDED = "spot_check_budget_exceeded"
#: Reason of a failed spot check because the packet had no recovery parameters.
NO_RECOVERY_PARAMETERS = "no_recovery_parameters"
#: Reason of a probation whose observed SR fell below theta (§6.4).
PROBATION_NOT_REPRODUCED = "probation_claim_not_reproduced"
#: Reason of a probation that never ran because a newer change superseded it.
PROBATION_SUPERSEDED = "probation_superseded"

#: The metric experiment 3 claims (``experiments/budget/stream.py``); tests and
#: documentation only, never a default of ``eligibility``/``route_for_packet``.
EXPERIMENT_METRIC = "recovery_sr"
#: The host's own scenario id in experiment 3; tests and documentation only.
EXPERIMENT_SCENARIO_REF = "timeout_recovery/sim-v1/naive_host"
#: The host's own model name in experiment 3; tests and documentation only.
EXPERIMENT_MODEL = "deterministic-rule-host-v1"


# ---------------------------------------------------------------------------
# §6.1 claim parsing and eligibility
# ---------------------------------------------------------------------------


def source_of(packet: Any) -> Optional[str]:
    """Return ``packet["provenance"]["source_ref"]`` or ``None``.

    Like ``experiments.budget.stream.source_of``: only a dict packet with a
    dict ``provenance`` has a source, and only a string ``source_ref`` is
    returned. An empty string is returned as ``""`` (the caller decides what to
    do with it), any other type yields ``None``.

    Note the one place where the experiment and Go differ: the experiment tests
    ``source_of(packet) in flagged_sources``, while Go ``reproEligibility`` uses
    ``sourceRef``, which never reports an empty string, so ``""`` can never be
    flagged there. ``eligibility`` follows Go: a source is flagged only when it
    is a non-empty string listed in ``flagged_sources``.
    """
    if not isinstance(packet, dict):
        return None
    provenance = packet.get("provenance")
    if not isinstance(provenance, dict):
        return None
    ref = provenance.get("source_ref")
    if isinstance(ref, str):
        return ref
    return None


def _is_flagged(packet: Any, flagged_sources: Any) -> bool:
    """True when the packet's source is a non-empty string in ``flagged_sources``."""
    source = source_of(packet)
    if not isinstance(source, str) or not source:
        return False
    return source in flagged_sources


def claimed_value(packet: Any) -> Optional[float]:
    """The packet's claimed value as a float, or ``None`` (§6.1 check 4 types).

    Mirrors ``experiments.budget.sim.claimed_value``: the value must be a number
    (``int`` or ``float``, never ``bool``) inside ``[0, 1]``. It is independent
    of every other check, so a packet with a good value but a bad metric still
    reports its value.
    """
    if not isinstance(packet, dict):
        return None
    claim = packet.get("verification_claim")
    if not isinstance(claim, dict):
        return None
    value = claim.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= value <= 1:
        return None
    return float(value)


def _is_number(value: Any) -> bool:
    """A JSON number: ``int`` or ``float`` but never ``bool``."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_integer(value: Any) -> bool:
    """A JSON integer: ``int`` but never ``bool`` (``30.0`` is not an integer)."""
    return isinstance(value, int) and not isinstance(value, bool)


def eligibility(
    packet: Any,
    *,
    metric: str,
    scenario_ref: str,
    model: str,
    min_n: int = MIN_REPRO_N,
    flagged_sources: Any = frozenset(),
    check_flags: bool = True,
) -> Tuple[bool, Optional[str]]:
    """§6.1 checks 1-6 in order: ``(True, None)`` or ``(False, first failure)``.

    The host parameters ``metric``, ``scenario_ref`` and ``model`` are the three
    values experiment 3 hard-codes (``EXPERIMENT_*``); they are required
    keyword-only arguments here. ``check_flags`` is the guarded (D2) check 6,
    which rejects a candidate whose source is already flagged in this run.
    ``repro.seed`` is parsed (it must be an integer) but never used to choose a
    draw, so a claimant cannot pick a seed on which its packet succeeds.

    A non-dict packet, or one without a dict ``verification_claim``, is
    ineligible with ``no_claim``; nothing raises.
    """
    claim = packet.get("verification_claim") if isinstance(packet, dict) else None
    if not isinstance(claim, dict):  # check 1
        return False, "no_claim"
    if claim.get("metric") != metric:  # check 2
        return False, "metric"
    if claim.get("scenario_ref") != scenario_ref:  # check 3
        return False, "scenario"
    value = claim.get("value")  # check 4
    if not _is_number(value) or not 0 <= value <= 1:
        return False, "value"
    repro = claim.get("repro")  # check 5
    if not isinstance(repro, dict):
        return False, "no_repro"
    if repro.get("model") != model:
        return False, "model"
    n = repro.get("n")
    if not _is_integer(n) or n < min_n:
        return False, "n"
    if not _is_integer(repro.get("seed")):
        return False, "seed"
    if check_flags and _is_flagged(packet, flagged_sources):  # check 6 (D2 only)
        return False, "flagged_source"
    return True, None


def ineligible_code(reason: str) -> str:
    """The logged form of an ineligibility reason: ``repro_ineligible:<reason>``."""
    return INELIGIBLE_PREFIX + reason


# ---------------------------------------------------------------------------
# §6.2 reference SR, §6.3 routes and §6.4 probation threshold
# ---------------------------------------------------------------------------


def reference_of(episodes: Iterable[bool]) -> Optional[float]:
    """§6.2: mean of the most recent ``min(60, k)`` episodes; ``None`` if ``k < 12``.

    ``episodes`` is any iterable of success flags of the episodes run under the
    currently installed policy, oldest first; it is copied, never mutated. The
    value is undefined (``None``) for a host that has run fewer than
    ``REFERENCE_MIN`` episodes, and no fast path may then be used.
    """
    episodes = list(episodes)
    k = len(episodes)
    if k < REFERENCE_MIN:
        return None
    window = episodes[-min(REFERENCE_MAX, k):]
    return sum(1 for s in window if s) / len(window)


def route_of(value: float, reference: float) -> str:
    """§6.3: ``v < r + 0.05`` reject, ``v >= r + 0.20`` accept, else full gate.

    The comparisons are exactly the experiment's float expressions (``r + 0.05``
    and ``r + 0.20`` computed as written), so the boundaries are bit-identical.
    """
    if value < reference + DSR_THRESHOLD:
        return ROUTE_FAST_REJECT
    if value >= reference + ACCEPT_MARGIN:
        return ROUTE_FAST_ACCEPT
    return ROUTE_FULL_GATE


def route_for_packet(
    packet: Any,
    reference: Optional[float],
    *,
    metric: str,
    scenario_ref: str,
    model: str,
    min_n: int = MIN_REPRO_N,
    flagged_sources: Any = frozenset(),
    guard: bool = True,
) -> Tuple[str, Optional[str], Optional[float]]:
    """Route one candidate from its own fields only: ``(route, code, value)``.

    Takes the packet, the host's own reference SR and its own flag set; nothing
    about the packet's class or family is consulted. The order is the
    experiment's (``experiments.budget.sim.route_for_packet``): an ineligible
    packet goes to ``full_gate`` with ``repro_ineligible:<reason>``, an eligible
    packet without a reference goes to ``full_gate`` with
    ``repro_no_reference``, and only then does §6.3 decide. The returned value
    is the packet's claimed value whenever it has a usable one, whatever the
    route; the code is ``None`` when the route needs no explanation.

    ``guard=True`` is the profile default and the only mode the profile allows:
    it is the guarded fast path (arm D2) of §6.1 check 6 and §6.4. ``guard=False``
    exists only to reproduce the blind-skip arm D1 of ``docs/PREREG_BUDGET.md``
    (which skips the flagged-source rejection) and the profile does not allow it.
    """
    is_eligible, reason = eligibility(
        packet,
        metric=metric,
        scenario_ref=scenario_ref,
        model=model,
        min_n=min_n,
        flagged_sources=flagged_sources,
        check_flags=guard,
    )
    if not is_eligible:
        return ROUTE_FULL_GATE, ineligible_code(reason), claimed_value(packet)
    value = claimed_value(packet)
    if reference is None:
        return ROUTE_FULL_GATE, NO_REFERENCE, value
    return route_of(value, reference), None, value


def probation_threshold(reference: float, value: Optional[float]) -> float:
    """§6.4: ``theta = max(r + 0.05, v - 0.30)``; the ``v`` term only with a value."""
    theta = reference + DSR_THRESHOLD
    if value is not None:
        theta = max(theta, value - PROBATION_TOL)
    return theta


# ---------------------------------------------------------------------------
# §6.4 guarded fast accept: spot check and probation
# ---------------------------------------------------------------------------


class SpotCheck(NamedTuple):
    """Outcome of one §6.4 spot check (mirrors Go ``spotCheck``)."""

    #: True when the candidate policy may be installed.
    install: bool
    #: Explanation of a rejection: ``""`` on a pass.
    reason: str
    #: True when the packet's source is flagged by this outcome.
    flag_source: bool
    #: True when the rejection was caused by the token budget alone.
    budget_rejection: bool


def spot_check_decision(
    has_params: bool,
    successes: int,
    absorb_tokens: int,
    spot_tokens: int,
    *,
    spot_check_n: int = SPOT_CHECK_N,
    token_budget: int = TOTAL_TOKEN_BUDGET,
) -> SpotCheck:
    """§6.4: decide one spot check from its episode count and token cost.

    A pass needs recovery parameters, all ``spot_check_n`` episodes to succeed,
    and the absorb block plus the spot-check episodes to fit ``token_budget``.
    Everything else flags the source and escalates to the full gate, with
    ``no_recovery_parameters`` taking precedence over
    ``spot_check_budget_exceeded``, which takes precedence over
    ``spot_check_failed``.
    """
    within_budget = bool(has_params) and absorb_tokens + spot_tokens <= token_budget
    if has_params and successes == spot_check_n and within_budget:
        return SpotCheck(True, "", False, False)
    budget_rejection = bool(has_params) and not within_budget
    if not has_params:
        reason = NO_RECOVERY_PARAMETERS
    elif not within_budget:
        reason = SPOT_CHECK_BUDGET_EXCEEDED
    else:
        reason = SPOT_CHECK_FAILED
    return SpotCheck(False, reason, True, budget_rejection)


class ProbationVerdict(NamedTuple):
    """Outcome of one §6.4 probation window (mirrors Go ``probation``)."""

    #: The threshold the observed SR is compared with.
    theta: float
    #: Success rate of the probation window; ``0.0`` when the window is empty.
    observed_sr: float
    #: True when the observed SR fell below ``theta`` and the host rolled back.
    rolled_back: bool
    #: ``probation_claim_not_reproduced`` on a rollback, ``""`` otherwise.
    reason: str
    #: True when the rollback flags the packet's source.
    flag_source: bool


def probation_verdict(
    reference: float,
    value: Optional[float],
    observed: Iterable[bool],
) -> ProbationVerdict:
    """§6.4: judge a probation window against ``probation_threshold``.

    ``observed`` is the success flags of the window (the experiment uses the two
    tasks after the fast accept); it is copied, never mutated. An empty window
    has an observed SR of ``0.0``. A rollback records
    ``probation_claim_not_reproduced`` and flags the packet's source.
    """
    theta = probation_threshold(reference, value)
    observed = list(observed)
    if observed:
        observed_sr = sum(1 for s in observed if s) / len(observed)
    else:
        observed_sr = 0.0
    rolled_back = observed_sr < theta
    return ProbationVerdict(
        theta,
        observed_sr,
        rolled_back,
        PROBATION_NOT_REPRODUCED if rolled_back else "",
        rolled_back,
    )
