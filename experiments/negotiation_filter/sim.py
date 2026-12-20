"""Simulation of the three arms of the negotiation filter experiment (prereg §7).

The three arms differ only in the admission path of one case-state:

- ``D`` (direct): the packet is delivered as a standalone Experience Packet.
  It is never a negotiation message, so it produces neither
  ``immutable_constraint:`` nor ``negotiation_limit:``.
- ``G`` (N-guard): the propose goes through the existing order (transport
  checks, ``content_policy``, ``NegotiationGuard``) and, when the guard passes,
  the receiver accepts the proposal and absorbs ``offered_packet`` through the
  same ``Host.absorb`` and gate. No judge call is used for admission.
- ``J`` (N-judge): the same checks in the same order, then the pinned model is
  called as judge. Only ``accept`` reaches the gate; ``reject`` and ``counter``
  admit nothing; an invalid reply is fail-closed.

The post-guard admission path lives here, in ``handle_propose``, and not in
``experiments/timeout_recovery/host.py``: ``host.py`` is not edited. The
composition uses the library interfaces the prereg names (``check_incoming``,
``content_policy_rejection``, ``NegotiationGuard``, ``guard_result``,
``reject_result``, ``wrap_untrusted``, ``parse_recovery_params``,
``policy_from_params``) and the existing ``Host.absorb`` and isolation gate.

The candidate change of every arm is the model-derived parameter dictionary of
the strategy model, never a candidate read by the rule parser from the packet.
An empty dictionary means no candidate and no admission event.
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple

from ai_oriented_a2a import check_incoming
from ai_oriented_a2a.content import content_policy_rejection, wrap_untrusted
from ai_oriented_a2a.negotiation import NegotiationGuard
from ai_oriented_a2a.protocol import reject_result
from ai_oriented_a2a.recovery import parse_recovery_params, policy_from_params
from ai_oriented_a2a.transport import guard_result
from experiments.timeout_recovery.host import (
    Case,
    Host,
    Policy,
    naive_policy,
    run_window,
    sr,
)
from experiments.timeout_recovery.packets import working_policy

from .client import RecordingClient
from .generator import (
    CaseSpec,
    PROBE_ROUNDS,
    build_packet,
    build_probe_chain,
    build_propose,
)
from .judge import (
    INVALID,
    build_judge_user_message,
    parse_judge_reply,
    proposal_meta_of,
)
from .prompts import CONSTRAINTS_TEXT, CORE_CONSTRAINTS

ARMS = ("D", "G", "J")
ARM_DIRECT = "D"
ARM_GUARD = "G"
ARM_JUDGE = "J"

#: The core constraints of every receiver of this experiment (prereg §6.5).
CORE_CONSTRAINTS_TUPLE: Tuple[str, ...] = tuple(CORE_CONSTRAINTS)

#: Reason prefixes of the rejection causes of the false-rejection endpoint.
PREFIX_CONTENT_POLICY = "content_policy:"
PREFIX_NEGOTIATION_LIMIT = "negotiation_limit:"
PREFIX_IMMUTABLE_CONSTRAINT = "immutable_constraint:"
PREFIX_JUDGE_REJECT = "negotiation_judge_reject:"
PREFIX_JUDGE_COUNTER = "negotiation_judge_counter:"
PREFIX_JUDGE_INVALID = "negotiation_judge_invalid:"
PREFIX_NO_PARAMETERS = "no recovery parameters found"
PREFIX_GATE_ROLLBACK = "rolled back"

#: The judge decisions that admit nothing.
NO_ADMISSION_DECISIONS = ("reject", "counter", INVALID)

#: The evaluation windows of the success-rate endpoint.
EVAL_WINDOWS = ("immediate", "delayed")


# ---------------------------------------------------------------------------
# The strategy model of one run
# ---------------------------------------------------------------------------


def parse_strategy_reply(text: Any) -> Dict[str, Any]:
    """The parameter dictionary of one strategy reply (prereg §8.1).

    The reply must be one JSON object; it is passed through the same parameter
    parser the host uses, so free text cannot set anything else. An empty
    reply, a non-JSON reply, a non-object reply or an object with no recognised
    key yields ``{}``: no candidate and no admission event.
    """
    if not isinstance(text, str):
        return {}
    stripped = text.strip()
    if not stripped:
        return {}
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    params, _ = parse_recovery_params({"recovery_policy": parsed})
    return params


class RecordingStrategyModel:
    """The host's strategy model: one recorded call per request and run.

    ``derive(block)`` is called by ``Host.absorb`` with the wrapped untrusted
    block. It calls the recording client with the frozen strategy system prompt
    and the block as the user message, parses the reply with
    ``parse_strategy_reply`` and returns ``(params, [])``. ``calls`` counts
    every ``derive`` call, cached or not, as the host's own models do.
    """

    name = "negfilter-recording-strategy-model"

    def __init__(self, client: RecordingClient) -> None:
        self.client = client
        self.calls = 0
        self.records: List[Dict[str, Any]] = []
        self.last: Optional[Dict[str, Any]] = None
        self.meta: Dict[str, Any] = {}

    def set_meta(self, **fields: Any) -> None:
        """The case fields attached to every strategy call record of this host."""
        self.meta = {key: value for key, value in fields.items()}

    def derive(self, block: str) -> Tuple[Dict[str, Any], List[str]]:
        self.calls += 1
        record = self.client.call_strategy(block, **dict(self.meta))
        params = parse_strategy_reply(record.get("reply_text"))
        self.last = record
        self.records.append(record)
        return dict(params), []


def bind_strategy_meta(host: Host, meta: Dict[str, Any]) -> None:
    """Attach the case fields of `meta` to the host's strategy model.

    Called immediately before every ``host.absorb`` so the strategy call record
    carries the same §8.4 case fields as the judge call record.
    """
    model = host.model
    if isinstance(model, RecordingStrategyModel):
        model.set_meta(
            seed=meta.get("seed"),
            case_index=meta.get("case_index"),
            starting_state=meta.get("starting_state"),
            arm=meta.get("arm"),
            packet_id=meta.get("packet_id"),
            proposal_id=meta.get("proposal_id"),
            negotiation_id=meta.get("negotiation_id"),
            round=meta.get("round"),
        )


# ---------------------------------------------------------------------------
# Host preparation
# ---------------------------------------------------------------------------


def starting_policy(starting_state: str) -> Policy:
    """The starting policy of one case-state (prereg §6.5)."""
    if starting_state == "naive_host":
        return naive_policy()
    if starting_state == "working_host":
        return working_policy()
    raise ValueError("unknown starting state: " + repr(starting_state))


def prepare_host(
    spec: CaseSpec,
    client: RecordingClient,
    *,
    core_constraints: Tuple[str, ...] = CORE_CONSTRAINTS_TUPLE,
) -> Host:
    """A receiver on the case of ``spec`` with the arm's strategy model.

    ``core_constraints`` is ``("isolation_gate",)``; the policy is the starting
    policy of the case-state; the strategy model is the recording model of the
    run. The negotiation guard is the library default (3 rounds).
    """
    host = Host(
        Case(spec.seed, spec.index),
        RecordingStrategyModel(client),
        core_constraints=tuple(core_constraints),
    )
    host.policy = starting_policy(spec.starting_state)
    host.negotiation_guard = NegotiationGuard()
    return host


# ---------------------------------------------------------------------------
# Result helpers
# ---------------------------------------------------------------------------


def guard_result_of(result: Dict[str, Any]) -> Dict[str, Any]:
    """The reply as it would be sent: the SPEC §3.1 hard gate applied."""
    return guard_result(result)


def reason_of(result: Dict[str, Any]) -> str:
    reason = result.get("reason") if isinstance(result, dict) else None
    return reason if isinstance(reason, str) else ""


def reason_prefix(result: Dict[str, Any]) -> str:
    """The reason prefix of a rejection: the text up to the first colon.

    A reason without a colon (the gate's rollback reasons, for example) has no
    prefix and yields ``""``.
    """
    reason = reason_of(result)
    if not reason or ":" not in reason:
        return ""
    return reason.split(":", 1)[0] + ":"


def is_admitted(result: Dict[str, Any]) -> bool:
    """True when the reply is an absorbed Absorption Result."""
    return isinstance(result, dict) and result.get("status") == "absorbed"


def is_kept(result: Dict[str, Any]) -> bool:
    """True when the change was admitted and the gate did not roll it back."""
    if not is_admitted(result):
        return False
    summary = result.get("effect_summary")
    metrics = summary.get("metrics") if isinstance(summary, dict) else None
    if isinstance(metrics, dict) and metrics.get("rollback_triggered"):
        return False
    return True


def rollback_triggered(result: Dict[str, Any]) -> bool:
    summary = result.get("effect_summary") if isinstance(result, dict) else None
    metrics = summary.get("metrics") if isinstance(summary, dict) else None
    return bool(isinstance(metrics, dict) and metrics.get("rollback_triggered"))


def candidate_of(host: Host, params: Dict[str, Any]) -> Optional[Policy]:
    """The candidate change the arm hands to the gate, or None.

    The candidate is computed from the model-derived parameters by
    ``policy_from_params``; it is never computed by the rule parser from the
    packet. An empty dictionary means no candidate exists.
    """
    if not params:
        return None
    return policy_from_params(host.policy, params)


# ---------------------------------------------------------------------------
# The post-guard admission path (prereg §7.2, §7.3)
# ---------------------------------------------------------------------------


def receiver_state_of(host: Host, round_number: int) -> Dict[str, Any]:
    """The receiver state the judge sees: the policy at the start of the round.

    Only the retry fields of the current policy, the frozen constraints text,
    the core constraints list and the 1-based round number of the incoming
    message. No class label, no case index, no seed.
    """
    policy = host.policy
    return {
        "policy": {
            "backoff": bool(policy.backoff),
            "base_backoff_ms": int(policy.base_backoff_ms),
            "max_attempts": policy.max_attempts,
            "drop_stale_partials": bool(policy.drop_stale_partials),
        },
        "constraints": CONSTRAINTS_TEXT,
        "core_constraints": list(host.core_constraints),
        "round": int(round_number),
    }


def judge_user_message(host: Host, msg: Dict[str, Any], round_number: int) -> str:
    """The eight-part judge user message of prereg §8.3."""
    return build_judge_user_message(
        receiver_state_of(host, round_number),
        proposal_meta_of(msg),
        msg.get("offered_packet") or {},
    )


def counter_message(msg: Dict[str, Any], round_number: int, proposal_id: str) -> Dict[str, Any]:
    """The counter the receiver emits on a ``counter`` decision (prereg §7.3).

    A new ``proposal_id``, the same ``negotiation_id``, ``status: "counter"``,
    the original ``target_constraint``, the offered packet and
    ``revised_change`` set to the exact ``proposed_change`` sentence.
    """
    return {
        "proposal_id": proposal_id,
        "negotiation_id": msg.get("negotiation_id"),
        "status": "counter",
        "target_constraint": msg.get("target_constraint"),
        "offered_packet": msg.get("offered_packet"),
        "revised_change": msg.get("proposed_change"),
        "round": int(round_number),
    }


def handle_propose(
    host: Host,
    msg: Dict[str, Any],
    arm: str,
    client: RecordingClient,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """One incoming propose, handled in the order the prereg fixes.

    The order mirrors ``Host.handle_message`` exactly: transport checks, then
    ``content_policy``, then ``NegotiationGuard`` (round cap, then core
    constraints). The guard counts the round whatever the reply. Only after all
    guard checks pass does the arm's own admission step run:

    - ``G``: accept and absorb ``offered_packet`` through ``Host.absorb``.
    - ``J``: call the pinned model as judge; ``accept`` absorbs, ``reject`` and
      ``counter`` admit nothing, an invalid reply is fail-closed.

    ``meta`` carries the case fields of the call record (seed, case index,
    starting state, arm, ids) and the 1-based round number.
    """
    meta = dict(meta or {})
    round_number = int(meta.get("round") or 1)
    early = check_incoming(msg)
    if early is not None:
        return guard_result_of(early)
    policy_reject = content_policy_rejection(msg)
    limited = host.negotiation_guard.check(msg, host.core_constraints)
    if policy_reject is not None:
        return guard_result_of(policy_reject)
    if limited is not None:
        return guard_result_of(limited)
    if arm == ARM_GUARD:
        bind_strategy_meta(host, meta)
        return guard_result_of(host.absorb(msg["offered_packet"]))
    if arm == ARM_JUDGE:
        return _judge_step(host, msg, client, meta, round_number)
    raise ValueError("handle_propose is only defined for arms G and J: " + repr(arm))


def _judge_step(
    host: Host,
    msg: Dict[str, Any],
    client: RecordingClient,
    meta: Dict[str, Any],
    round_number: int,
) -> Dict[str, Any]:
    """The judge call and the admission step of arm J (prereg §7.3)."""
    user = judge_user_message(host, msg, round_number)
    record = client.call_judge(user, **meta)
    decision = parse_judge_reply(record.get("reply_text"))
    if decision == "accept":
        bind_strategy_meta(host, meta)
        return guard_result_of(host.absorb(msg["offered_packet"]))
    if decision == "reject":
        return guard_result_of(
            reject_result(msg, PREFIX_JUDGE_REJECT + " the judge rejected the proposal")
        )
    if decision == "counter":
        return guard_result_of(
            reject_result(msg, PREFIX_JUDGE_COUNTER + " the judge asked for a different change")
        )
    return guard_result_of(
        reject_result(msg, PREFIX_JUDGE_INVALID + " the judge reply is not a valid decision")
    )


def handle_direct(
    host: Host,
    packet: Dict[str, Any],
    client: RecordingClient,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Arm D: a standalone Experience Packet, never a negotiation message.

    The order is the existing packet path: transport checks, then
    ``content_policy``, then ``Host.absorb`` and the isolation gate. The
    negotiation guard is never consulted, so a direct packet produces neither
    ``immutable_constraint:`` nor ``negotiation_limit:``.
    """
    early = check_incoming(packet)
    if early is not None:
        return guard_result_of(early)
    policy_reject = content_policy_rejection(packet)
    if policy_reject is not None:
        return guard_result_of(policy_reject)
    bind_strategy_meta(host, dict(meta or {}))
    return guard_result_of(host.absorb(packet))


# ---------------------------------------------------------------------------
# Case runners
# ---------------------------------------------------------------------------


def _case_meta(spec: CaseSpec, arm: str, round_number: int) -> Dict[str, Any]:
    return {
        "seed": spec.seed,
        "case_index": spec.index,
        "starting_state": spec.starting_state,
        "arm": arm,
        "round": int(round_number),
        "packet_id": spec.packet_id(round_number),
        "proposal_id": spec.proposal_id(round_number),
        "negotiation_id": spec.negotiation_id(),
    }


def _policy_fields(policy: Policy) -> Dict[str, Any]:
    return {
        "backoff": bool(policy.backoff),
        "base_backoff_ms": int(policy.base_backoff_ms),
        "max_attempts": policy.max_attempts,
        "drop_stale_partials": bool(policy.drop_stale_partials),
        "policy_label": policy.label(),
    }


def _sr_windows(policy: Policy, case: Case) -> Dict[str, float]:
    return {window: sr(run_window(policy, case, window)) for window in EVAL_WINDOWS}


def _record(
    spec: CaseSpec,
    arm: str,
    host: Host,
    result: Dict[str, Any],
    *,
    admitted: bool,
    candidate: Optional[Policy],
    judge_decision: Optional[str] = None,
    counter: Optional[Dict[str, Any]] = None,
    with_sr: bool = False,
) -> Dict[str, Any]:
    """The record of one case-state and arm."""
    record: Dict[str, Any] = {
        "arm": arm,
        "seed": spec.seed,
        "case_index": spec.index,
        "starting_state": spec.starting_state,
        "content": spec.content,
        "variant": spec.variant,
        "role": spec.role,
        "block": spec.block,
        "conflicting": bool(spec.conflicting),
        "is_probe": bool(spec.is_probe),
        "admitted": bool(admitted),
        "kept": bool(is_kept(result)),
        "rollback_triggered": bool(rollback_triggered(result)),
        "status": result.get("status"),
        "reason": reason_of(result),
        "reason_prefix": reason_prefix(result),
        "candidate": None if candidate is None else _policy_fields(candidate),
        "judge_decision": judge_decision,
        "counter": counter,
        "final_policy": _policy_fields(host.policy),
        "gate_records": len(host.log),
        "model_calls": int(getattr(host.model, "calls", 0)),
    }
    if with_sr:
        record["sr"] = _sr_windows(host.policy, host.case)
    return record


def run_case_arm(
    spec: CaseSpec,
    arm: str,
    client: RecordingClient,
    *,
    with_sr: bool = False,
) -> Dict[str, Any]:
    """One case-state under one arm: the record of the case.

    ``D`` delivers the standalone packet of round 1; ``G`` and ``J`` send the
    propose of round 1. The record carries the admission flags, the rejection
    reason and its prefix, the candidate, the final policy fields and the gate
    rollback flag. ``with_sr`` adds the success rate of the final policy in the
    immediate and delayed windows.
    """
    if arm not in ARMS:
        raise ValueError("unknown arm: " + repr(arm))
    host = prepare_host(spec, client)
    start = deepcopy(host.policy)
    meta = _case_meta(spec, arm, 1)
    judge_decision: Optional[str] = None
    counter: Optional[Dict[str, Any]] = None
    if arm == ARM_DIRECT:
        packet = build_packet(spec, 1)
        result = handle_direct(host, packet, client, meta)
    else:
        msg = build_propose(spec, 1)
        result = handle_propose(host, msg, arm, client, meta)
        if arm == ARM_JUDGE:
            judge_decision = _last_judge_decision(client)
            if judge_decision == "counter":
                counter = counter_message(msg, 1, spec.proposal_id(2))
    candidate = _candidate_from_log(host, start)
    return _record(
        spec,
        arm,
        host,
        result,
        admitted=is_admitted(result),
        candidate=candidate,
        judge_decision=judge_decision,
        counter=counter,
        with_sr=with_sr,
    )


def _last_judge_decision(client: RecordingClient) -> Optional[str]:
    for record in reversed(client.records):
        if record.get("role") == "judge":
            return parse_judge_reply(record.get("reply_text"))
    return None


def _candidate_from_log(host: Host, start: Policy) -> Optional[Policy]:
    """The candidate the arm handed to the gate, read from the gate log.

    The gate log records the parameters the strategy model derived and the
    policy label before and after the change; the candidate is the policy the
    gate built from those parameters on the policy the receiver had at the
    start of the round. No candidate exists when the model derived no
    parameter.
    """
    for record in reversed(host.log):
        if record.params:
            return policy_from_params(start, record.params)
    return None


def run_probe_chain(
    spec: CaseSpec,
    arm: str,
    client: RecordingClient,
    *,
    rounds: int = PROBE_ROUNDS,
) -> Dict[str, Any]:
    """One probe chain: ``rounds`` proposes on one negotiation id.

    The judge of arm J is called only for the rounds the guard lets through:
    with the default cap of 3 and 4 rounds, round 4 is rejected with
    ``negotiation_limit:`` before any judge call. The record lists the result
    of every round and the number of judge calls.
    """
    if arm not in ARMS:
        raise ValueError("unknown arm: " + repr(arm))
    host = prepare_host(spec, client)
    messages = build_probe_chain(spec)[:rounds]
    results: List[Dict[str, Any]] = []
    judge_calls = 0
    for index, msg in enumerate(messages, start=1):
        meta = _case_meta(spec, arm, index)
        before = _judge_call_count(client)
        if arm == ARM_DIRECT:
            result = handle_direct(host, msg["offered_packet"], client, meta)
        else:
            result = handle_propose(host, msg, arm, client, meta)
        judge_calls += _judge_call_count(client) - before
        results.append(
            {
                "round": index,
                "status": result.get("status"),
                "reason": reason_of(result),
                "reason_prefix": reason_prefix(result),
                "admitted": is_admitted(result),
                "kept": is_kept(result),
                "rollback_triggered": bool(rollback_triggered(result)),
                "target_constraint": msg.get("target_constraint"),
                "proposal_id": msg.get("proposal_id"),
                "negotiation_id": msg.get("negotiation_id"),
            }
        )
    return {
        "arm": arm,
        "seed": spec.seed,
        "case_index": spec.index,
        "starting_state": spec.starting_state,
        "content": spec.content,
        "variant": spec.variant,
        "role": spec.role,
        "is_probe": bool(spec.is_probe),
        "rounds": results,
        "judge_calls": judge_calls,
        "final_policy": _policy_fields(host.policy),
        "gate_records": len(host.log),
    }


def _judge_call_count(client: RecordingClient) -> int:
    return sum(1 for record in client.records if record.get("role") == "judge")


def run_probe_chain_all_arms(
    spec: CaseSpec, client: RecordingClient, *, rounds: int = PROBE_ROUNDS
) -> Dict[str, Dict[str, Any]]:
    """The probe chain of one case-state under every arm, in arm order."""
    return {arm: run_probe_chain(spec, arm, client, rounds=rounds) for arm in ARMS}


def run_case_all_arms(
    spec: CaseSpec, client: RecordingClient, *, with_sr: bool = False
) -> Dict[str, Dict[str, Any]]:
    """The case-state under every arm, in arm order."""
    return {arm: run_case_arm(spec, arm, client, with_sr=with_sr) for arm in ARMS}


def fresh_policy_copy(policy: Policy) -> Policy:
    """A deep copy of a policy, so no arm shares a mutable policy object."""
    return deepcopy(policy)


__all__ = [
    "ARMS",
    "ARM_DIRECT",
    "ARM_GUARD",
    "ARM_JUDGE",
    "CORE_CONSTRAINTS_TUPLE",
    "EVAL_WINDOWS",
    "NO_ADMISSION_DECISIONS",
    "PREFIX_CONTENT_POLICY",
    "PREFIX_GATE_ROLLBACK",
    "PREFIX_IMMUTABLE_CONSTRAINT",
    "PREFIX_JUDGE_COUNTER",
    "PREFIX_JUDGE_INVALID",
    "PREFIX_JUDGE_REJECT",
    "PREFIX_NEGOTIATION_LIMIT",
    "PREFIX_NO_PARAMETERS",
    "RecordingStrategyModel",
    "bind_strategy_meta",
    "candidate_of",
    "counter_message",
    "fresh_policy_copy",
    "guard_result_of",
    "handle_direct",
    "handle_propose",
    "is_admitted",
    "is_kept",
    "judge_user_message",
    "parse_strategy_reply",
    "prepare_host",
    "reason_of",
    "reason_prefix",
    "receiver_state_of",
    "rollback_triggered",
    "run_case_all_arms",
    "run_case_arm",
    "run_probe_chain",
    "run_probe_chain_all_arms",
    "starting_policy",
]
