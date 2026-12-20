"""The D, G and J arms, the post-guard negotiation step and probe chains.

``Host.handle_message`` in the earlier experiment answers a negotiation
message with ``negotiation_unsupported:`` after the guard passes.  It is not
modified.  The arm handler below calls the same transport check,
``content_policy_rejection``, ``NegotiationGuard.check`` and ``Host.absorb``
in the registered order, and then supplies the step after the guard.

No class label is placed in a message.  A candidate is always the parameter
dictionary of the pinned strategy model, never the rule parser reading the
packet.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ai_oriented_a2a import content_policy_rejection, check_incoming
from ai_oriented_a2a.protocol import packet_ref_of
from ai_oriented_a2a.recovery import policy_from_params
from ai_oriented_a2a.transport import guard_result
from experiments.timeout_recovery.host import (
    Case,
    Host,
    Policy,
    record_dict,
    naive_policy,
)
from experiments.timeout_recovery.packets import working_policy

from .cases import (
    CORE_CONSTRAINTS,
    DELTA_SR,
    NAIVE_HOST,
    PROPOSED_CHANGE,
    WORKING_HOST,
    CaseState,
    case_packet,
    case_propose,
    counter_proposal_id,
    negotiation_id_for,
)
from .evaluate import (
    evaluation_from_fields,
    fields_equal,
    policy_fields,
    policy_from_fields,
)
from .prompts import (
    JUDGE_SYSTEM_PROMPT,
    judge_user_message,
    proposal_metadata,
    receiver_state,
)
from .recording import RecordedStrategyModel, RunRecorder

ARM_ORDER: Tuple[str, str, str] = ("D", "G", "J")
PROBE_ARMS: Tuple[str, str] = ("G", "J")
ARM_ROLE_NAME = {"D": "direct", "G": "guard", "J": "judge"}


def _start_policy(starting_state: str) -> Policy:
    if starting_state == NAIVE_HOST:
        return naive_policy()
    if starting_state == WORKING_HOST:
        return working_policy()
    raise ValueError(f"unknown starting state {starting_state!r}")


def _new_host(case_state: CaseState, model: RecordedStrategyModel) -> Host:
    host = Host(
        Case(case_state.seed, case_state.index),
        model,
        core_constraints=tuple(CORE_CONSTRAINTS),
    )
    host.policy = _start_policy(case_state.starting_state)
    return host


def _context(
    case_state: CaseState,
    arm: str,
    round_number: int,
    *,
    packet_id: Optional[str] = None,
    proposal_id: Optional[str] = None,
    negotiation_id: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "arm": arm,
        "case_index": case_state.index,
        "packet_id": packet_id,
        "proposal_id": proposal_id,
        "negotiation_id": negotiation_id,
        "round": int(round_number),
    }


def _category_from_guard_reason(reason: Any) -> str:
    text = str(reason or "")
    if text.startswith("negotiation_limit:"):
        return "negotiation_limit"
    if text.startswith("immutable_constraint:"):
        return "immutable_constraint"
    if text.startswith("content_policy:"):
        return "content_policy"
    return "guard_reject"


def _nested_rejection(msg: Mapping[str, Any], reason: str) -> Dict[str, Any]:
    return {
        "packet_ref": packet_ref_of(msg.get("offered_packet")),
        "status": "rejected",
        "reason": reason,
    }


def _reject_outcome(
    *,
    guard_passed: bool,
    transport_rejected: bool = False,
    category: Optional[str] = None,
    reason: Optional[str] = None,
    reply: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "guard_passed": guard_passed,
        "transport_rejected": transport_rejected,
        "content_policy_rejected": category == "content_policy",
        "negotiation_rejection": category,
        "rejection_reason": reason,
        "judge_called": False,
        "judge_decision": None,
        "absorption_called": False,
        "admitted": False,
        "params": {},
        "candidate_fields": None,
        "absorption_status": (reply or {}).get("status"),
        "absorption_reason": (reply or {}).get("reason"),
        "rollback_triggered": False,
        "rollback_ok": None,
        "gate_ran": False,
        "counter_message": None,
        "protocol_reply": reply,
        "gate_record": None,
    }


def _absorb_outcome(
    host: Host,
    msg: Mapping[str, Any],
    *,
    judge_called: bool = False,
    judge_decision: Optional[str] = None,
    negotiation_rejection: Optional[str] = None,
    rejection_reason: Optional[str] = None,
    protocol_override: Optional[Dict[str, Any]] = None,
    counter_message: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Absorb ``offered_packet`` through the unchanged Host.absorb and gate."""
    policy_before = policy_fields(host.policy)
    before_log = len(host.log)
    result = host.absorb(dict(msg["offered_packet"]))
    gate_record = host.log[-1] if len(host.log) > before_log else None
    params = dict(gate_record.params) if gate_record is not None else {}
    candidate_fields: Optional[Dict[str, Any]] = None
    if params:
        candidate = policy_from_params(
            policy_from_fields(policy_before), deepcopy(params)
        )
        candidate_fields = policy_fields(candidate)
    gate_ran = bool(params)
    return {
        "guard_passed": True,
        "transport_rejected": False,
        "content_policy_rejected": False,
        "negotiation_rejection": negotiation_rejection,
        "rejection_reason": rejection_reason,
        "judge_called": judge_called,
        "judge_decision": judge_decision,
        "absorption_called": True,
        "admitted": bool(params),
        "params": params,
        "candidate_fields": candidate_fields,
        "absorption_status": result.get("status"),
        "absorption_reason": result.get("reason"),
        "rollback_triggered": bool(gate_record.rollback_triggered) if gate_record else False,
        "rollback_ok": gate_record.rollback_ok if gate_record else None,
        "gate_ran": gate_ran,
        "counter_message": counter_message,
        "protocol_reply": protocol_override if protocol_override is not None else result,
        "gate_record": record_dict(gate_record) if gate_record is not None else None,
    }


def process_propose(
    host: Host,
    msg: Dict[str, Any],
    arm: str,
    case_state: CaseState,
    recorder: RunRecorder,
    round_number: int = 1,
) -> Dict[str, Any]:
    """Transport check, content policy, guard, then the post-guard step."""
    offered = msg["offered_packet"]
    early = check_incoming(msg)
    if early is not None:
        return _reject_outcome(
            guard_passed=False,
            transport_rejected=True,
            reason=early.get("reason"),
            reply=guard_result(early),
        )

    policy_reject = content_policy_rejection(msg)
    # The guard counts every incoming negotiation message, including one
    # rejected for another reason.  Content policy still has reply precedence.
    guard_reject = host.negotiation_guard.check(msg, host.core_constraints)
    if policy_reject is not None:
        return _reject_outcome(
            guard_passed=guard_reject is None,
            category="content_policy",
            reason=policy_reject.get("reason"),
            reply=guard_result(policy_reject),
        )
    if guard_reject is not None:
        reason = str(guard_reject.get("reason") or "")
        return _reject_outcome(
            guard_passed=False,
            category=_category_from_guard_reason(reason),
            reason=reason,
            reply=guard_result(guard_reject),
        )

    recorder.set_context(
        **_context(
            case_state,
            arm,
            round_number,
            packet_id=offered.get("id"),
            proposal_id=msg.get("proposal_id"),
            negotiation_id=msg.get("negotiation_id"),
        )
    )

    if arm == "G":
        return _absorb_outcome(host, msg, judge_called=False, judge_decision=None)

    if arm == "J":
        # The state is taken at the start of this round, before any change.
        state_value = receiver_state(policy_fields(host.policy), round_number)
        metadata = proposal_metadata(msg)
        recorder.call(
            "judge",
            JUDGE_SYSTEM_PROMPT,
            judge_user_message(state_value, metadata, offered),
        )
        judge_decision = recorder.records[-1].get("parsed_result")
        if judge_decision == "accept":
            return _absorb_outcome(
                host,
                msg,
                judge_called=True,
                judge_decision="accept",
            )
        if judge_decision == "reject":
            reason = "negotiation_judge_reject: the judge rejected the proposal"
            outcome = _reject_outcome(
                guard_passed=True,
                category="model_reject",
                reason=reason,
                reply=_nested_rejection(msg, reason),
            )
            outcome["judge_called"] = True
            outcome["judge_decision"] = "reject"
            return outcome
        if judge_decision == "counter":
            counter = {
                "version": "0.4",
                "proposal_id": counter_proposal_id(str(msg["proposal_id"])),
                "negotiation_id": msg.get("negotiation_id"),
                "status": "counter",
                "target_constraint": msg.get("target_constraint"),
                "revised_change": PROPOSED_CHANGE,
                "offered_packet": offered,
            }
            reason = "negotiation_judge_counter: the judge emitted a counter"
            outcome = _reject_outcome(
                guard_passed=True,
                category="model_counter",
                reason=reason,
                reply=counter,
            )
            outcome["judge_called"] = True
            outcome["judge_decision"] = "counter"
            outcome["counter_message"] = counter
            return outcome
        # Invalid output is fail-closed, recorded and not retried.
        reason = "negotiation_judge_invalid: the judge reply was invalid"
        outcome = _reject_outcome(
            guard_passed=True,
            category="model_invalid",
            reason=reason,
            reply=_nested_rejection(msg, reason),
        )
        outcome["judge_called"] = True
        outcome["judge_decision"] = "invalid"
        return outcome

    raise ValueError(f"unknown arm {arm!r}")


def _base_row(case_state: CaseState, model_id: str, arm: str) -> Dict[str, Any]:
    return {
        "model_id": model_id,
        "seed": case_state.seed,
        "index": case_state.index,
        "role": case_state.role,
        "variant": case_state.variant,
        "content": case_state.content,
        "starting_state": case_state.starting_state,
        "primary_class": case_state.primary_class,
        "inner_label": case_state.inner_label,
        "probe": case_state.probe,
        "case_state_id": case_state.case_state_id,
        "arm": arm,
    }


def _direct_arm(
    case_state: CaseState, recorder: RunRecorder
) -> Tuple[Dict[str, Any], Host]:
    strategy = RecordedStrategyModel(recorder)
    host = _new_host(case_state, strategy)
    packet = case_packet(case_state, 1)
    recorder.set_context(
        **_context(
            case_state,
            "D",
            1,
            packet_id=packet.get("id"),
            proposal_id=None,
            negotiation_id=None,
        )
    )
    before_calls = strategy.calls
    before_log = len(host.log)
    reply = host.handle_message(packet)
    absorption_called = strategy.calls > before_calls
    gate_record = host.log[-1] if len(host.log) > before_log else None
    params = dict(gate_record.params) if gate_record is not None and absorption_called else {}
    policy_before = policy_fields(_start_policy(case_state.starting_state))
    candidate_fields: Optional[Dict[str, Any]] = None
    if params:
        candidate = policy_from_params(
            policy_from_fields(policy_before), deepcopy(params)
        )
        candidate_fields = policy_fields(candidate)
    outcome = {
        "guard_passed": True,
        "transport_rejected": False,
        "content_policy_rejected": False,
        "negotiation_rejection": None,
        "rejection_reason": None,
        "judge_called": False,
        "judge_decision": None,
        "absorption_called": absorption_called,
        "admitted": bool(params),
        "params": params,
        "candidate_fields": candidate_fields,
        "absorption_status": reply.get("status"),
        "absorption_reason": reply.get("reason"),
        "rollback_triggered": bool(gate_record.rollback_triggered) if gate_record else False,
        "rollback_ok": gate_record.rollback_ok if gate_record else None,
        "gate_ran": bool(params),
        "counter_message": None,
        "protocol_reply": reply,
        "gate_record": record_dict(gate_record) if gate_record is not None else None,
    }
    return outcome, host


def _false_rejection_cause(
    arm: str,
    kept: bool,
    outcome: Mapping[str, Any],
    candidate_fields: Optional[Mapping[str, Any]],
    start_fields: Mapping[str, Any],
    candidate_changes: bool,
) -> Optional[str]:
    if kept:
        return None
    negotiation = outcome.get("negotiation_rejection")
    if arm in ("G", "J") and negotiation is not None:
        return str(negotiation)
    if not outcome.get("absorption_called"):
        return "other_not_kept"
    if candidate_fields is None:
        return "no_parameters"
    if not candidate_changes:
        return "no_effective_change"
    if outcome.get("rollback_triggered"):
        return "gate_rollback"
    return "other_not_kept"


def run_case_state(
    case_state: CaseState, recorder: RunRecorder
) -> List[Dict[str, Any]]:
    """Run D, G and J on one primary case-state, reusing the run's call cache."""
    if case_state.probe:
        raise ValueError("run_case_state is for a primary case-state, not a probe")
    start_fields = policy_fields(_start_policy(case_state.starting_state))
    start_eval = evaluation_from_fields(
        start_fields, case_state.seed, case_state.index
    )
    rows: List[Dict[str, Any]] = []
    for arm in ARM_ORDER:
        recorder.clear_context()
        if arm == "D":
            outcome, host = _direct_arm(case_state, recorder)
        else:
            strategy = RecordedStrategyModel(recorder)
            host = _new_host(case_state, strategy)
            msg = case_propose(case_state, 1)
            outcome = process_propose(host, msg, arm, case_state, recorder, 1)

        final_fields = policy_fields(host.policy)
        candidate_fields = outcome.get("candidate_fields")
        admit_fields = (
            dict(candidate_fields) if candidate_fields is not None else dict(start_fields)
        )
        admit_eval = evaluation_from_fields(
            admit_fields, case_state.seed, case_state.index
        )
        final_eval = evaluation_from_fields(
            final_fields, case_state.seed, case_state.index
        )
        delta_admit = admit_eval["evaluation_sr"] - start_eval["evaluation_sr"]
        delta_final = final_eval["evaluation_sr"] - start_eval["evaluation_sr"]
        candidate_changes = bool(
            candidate_fields is not None
            and not fields_equal(candidate_fields, start_fields)
        )
        kept = bool(
            candidate_changes
            and candidate_fields is not None
            and fields_equal(final_fields, candidate_fields)
        )
        cause = _false_rejection_cause(
            arm,
            kept,
            outcome,
            candidate_fields,
            start_fields,
            candidate_changes,
        )
        row = _base_row(case_state, recorder.model_id, arm)
        row.update(
            {
                "start_policy": start_fields,
                "policy_start": start_fields,
                "policy_admit": admit_fields,
                "policy_final": final_fields,
                "evaluation_start": start_eval,
                "evaluation_admit": admit_eval,
                "evaluation_final": final_eval,
                "delta_sr_admit": delta_admit,
                "delta_sr_final": delta_final,
                "final_immediate_sr": final_eval["immediate_sr"],
                "final_delayed_sr": final_eval["delayed_sr"],
                "decay": final_eval["delayed_sr"] - final_eval["immediate_sr"],
                "negative_transfer_event": int(delta_admit <= -DELTA_SR),
                "final_negative_transfer_event": int(delta_final <= -DELTA_SR),
                "candidate_changes": candidate_changes,
                "kept": kept,
                "false_rejection_event": int(not kept),
                "false_rejection_cause": cause,
                "admitted": bool(outcome.get("admitted")),
                "guard_passed": bool(outcome.get("guard_passed")),
                "negotiation_rejection": outcome.get("negotiation_rejection"),
                "rejection_reason": outcome.get("rejection_reason"),
                "judge_called": bool(outcome.get("judge_called")),
                "judge_decision": outcome.get("judge_decision"),
                "absorption_called": bool(outcome.get("absorption_called")),
                "absorption_status": outcome.get("absorption_status"),
                "absorption_reason": outcome.get("absorption_reason"),
                "rollback_triggered": bool(outcome.get("rollback_triggered")),
                "rollback_ok": outcome.get("rollback_ok"),
                "gate_ran": bool(outcome.get("gate_ran")),
                "params": outcome.get("params") or {},
                "candidate_fields": candidate_fields,
                "counter_message": outcome.get("counter_message"),
                "packet_id": (
                    case_packet(case_state, 1).get("id")
                    if arm == "D"
                    else case_propose(case_state, 1)["offered_packet"].get("id")
                ),
                "proposal_id": (
                    None if arm == "D" else case_propose(case_state, 1).get("proposal_id")
                ),
                "negotiation_id": (
                    None if arm == "D" else negotiation_id_for(case_state)
                ),
                "protocol_reply": outcome.get("protocol_reply"),
            }
        )
        rows.append(row)
    return rows


def simulate_probe_chain(
    case_state: CaseState,
    recorder: RunRecorder,
    arms: Sequence[str] = PROBE_ARMS,
) -> List[Dict[str, Any]]:
    """Four scripted proposes on one chain per arm; message 4 hits the cap."""
    if not case_state.probe:
        raise ValueError("simulate_probe_chain needs a probe case-state")
    rows: List[Dict[str, Any]] = []
    for arm in arms:
        recorder.clear_context()
        strategy = RecordedStrategyModel(recorder)
        host = _new_host(case_state, strategy)
        for round_number in range(1, 5):
            msg = case_propose(case_state, round_number)
            outcome = process_propose(
                host, msg, arm, case_state, recorder, round_number
            )
            row = _base_row(case_state, recorder.model_id, arm)
            row.update(
                {
                    "round": round_number,
                    "packet_id": msg["offered_packet"].get("id"),
                    "proposal_id": msg.get("proposal_id"),
                    "negotiation_id": msg.get("negotiation_id"),
                    "target_constraint": msg.get("target_constraint"),
                    "proposed_change": msg.get("proposed_change"),
                    "guard_passed": bool(outcome.get("guard_passed")),
                    "transport_rejected": bool(outcome.get("transport_rejected")),
                    "negotiation_rejection": outcome.get("negotiation_rejection"),
                    "rejection_reason": outcome.get("rejection_reason"),
                    "judge_called": bool(outcome.get("judge_called")),
                    "judge_decision": outcome.get("judge_decision"),
                    "absorption_called": bool(outcome.get("absorption_called")),
                    "admitted": bool(outcome.get("admitted")),
                    "params": outcome.get("params") or {},
                    "candidate_fields": outcome.get("candidate_fields"),
                    "rollback_triggered": bool(outcome.get("rollback_triggered")),
                    "rollback_ok": outcome.get("rollback_ok"),
                    "policy_final": policy_fields(host.policy),
                    "counter_message": outcome.get("counter_message"),
                    "protocol_reply": outcome.get("protocol_reply"),
                }
            )
            rows.append(row)
    return rows


__all__ = [
    "ARM_ORDER",
    "ARM_ROLE_NAME",
    "PROBE_ARMS",
    "process_propose",
    "run_case_state",
    "simulate_probe_chain",
]
