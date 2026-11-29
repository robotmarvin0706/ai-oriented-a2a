"""Arms, routes and one run of experiment 4.

Implements ``docs/PREREG_LLM_HOST.md`` §4.1 (arms A, C, D2, V1, V2; no D1),
§4.4 (one recorded model call per request and run, shared by arms C, D2 and
V2), §5.1 (tasks, arrivals and windows), §6 (the ``repro`` fast path of
``docs/PREREG_BUDGET.md`` §6.1-§6.4 applied verbatim with this experiment's
constants), §7 (the proxy ledger decisions use and the measured-usage ledger
the token endpoints report) and §8 (endpoints). It is a port of
``experiments/budget/sim.py``, the experiment-3 reference implementation, with
exactly these changes:

- every function takes or carries the run's registered ``tool``
  (``experiments.llm_host.tools``), so evaluation, isolation, spot-check and
  rollback-replay episodes use that tool's failure branch;
- the receiver's strategy model is one ``RecordedModel`` per run, shared by arms
  C, D2 and V2; arm A reads no candidate and V1 uses the empty stub, so a run
  makes at most 40 distinct client calls;
- D1 ``repro_blind_skip`` is not run (§4.1);
- every arm carries two token ledgers: the *proxy* ledger of experiment 3
  (``approx_tokens`` everywhere) and the *measured* ledger that charges the
  provider-reported usage in place of the absorb-block term (§7). Every
  decision (route, spot-check budget, resident context) uses the proxy only.

Everything else is unchanged: the order of steps per task, the reference rule,
the routes, the spot-check, the escalation, the probation check, the source
flags, the V2 plan, the counters, the event log and the endpoint fields. Pure
helpers are imported from ``experiments.budget.sim`` / ``experiments.budget.
stream`` rather than copied.

Truth (class, family) is read from ``Stream.truth`` for accounting only: every
routing decision (``route_of``, ``route_for_packet``) takes the packet, the
tool, the local reference and the local source flags, never the stream.

The receiver rules implemented here are non-normative: they are not part of
``SPEC.md`` or of the wire protocol.
"""

from __future__ import annotations

import random
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from ai_oriented_a2a import wrap_untrusted
from ai_oriented_a2a.recovery import policy_from_params

from experiments.budget.sim import (
    EPISODES_PER_TASK,
    FAMILY_LABELS,
    PROBATION_EPISODES,
    PROBATION_TASKS,
    ROLLBACK_WINDOW,
    ROUTE_FAST_ACCEPT,
    ROUTE_FAST_REJECT,
    ROUTE_FULL_GATE,
    SPOT_CHECK_WINDOW,
    StubStrategyModel,
    claimed_value,
    harmful_of,
    probation_threshold,
    recent_mean,
    reference_of,
    route_of,
)
from experiments.budget.stream import CLASSES
from experiments.timeout_recovery.host import (
    CALL_TOKENS,
    TOTAL_TOKEN_BUDGET,
    Case,
    Policy,
    approx_tokens,
    stable_int,
)

from . import stream as stream_mod
from .model import RecordedModel
from .stream import (
    FIRST_ARRIVAL,
    N_CANDIDATES,
    PLATEAU,
    SPOT_CHECK_N,
    TASKS,
    Stream,
    build_stream,
    claim_read_tokens,
    ineligible_code,
    source_of,
)
from .toolhost import ToolHost
from .tools import TOOLS, run_episode_tool, run_window_tool

# ---------------------------------------------------------------------------
# Registered constants (§4.1, §5.1, §6, §7.3)
# ---------------------------------------------------------------------------

ARMS: Dict[str, str] = {
    "A": "no_sharing",
    "C": "always_full_gate",
    "D2": "repro_guarded_fast_path",
    "V1": "content_stub",
    "V2": "random_skip",
}
#: Execution order (§4.4): D2 before V2, which needs D2's per-run fast-path counts.
ARM_ORDER: Tuple[str, ...] = ("A", "C", "D2", "V1", "V2")
#: Arms whose receiver derives parameters with the run's recorded model (§4.4).
MODEL_ARMS: Tuple[str, ...] = ("C", "D2", "V2")
V2_STREAM = "llmhost-v2"  # §7.3, with the tool as an extra seed part
DERIVE_STATUSES: Tuple[str, ...] = ("params", "empty", "error")  # §8.3


class EvalCache:
    """Paired task episodes: they depend only on (policy label, task) and the tool."""

    def __init__(self, run_seed: int, tool: str) -> None:
        if tool not in TOOLS:
            raise ValueError(f"unknown tool {tool!r}; expected one of {list(TOOLS)}")
        self.run_seed = run_seed
        self.tool = tool
        self.store: Dict[Tuple[str, int], List[Tuple[bool, int]]] = {}

    def task(self, policy: Policy, t: int) -> List[Tuple[bool, int]]:
        key = (policy.label(), t)
        eps = self.store.get(key)
        if eps is None:
            case = Case(self.run_seed, t)
            eps = [
                (e.success, e.tool_calls)
                for e in (
                    run_window_tool(self.tool, policy, case, "immediate")
                    + run_window_tool(self.tool, policy, case, "delayed")
                )
            ]
            self.store[key] = eps
        return eps


# ---------------------------------------------------------------------------
# Routes and the V2 plan (§6.1-§6.3, §7.3)
# ---------------------------------------------------------------------------


def route_for_packet(
    packet: Dict[str, Any],
    tool: str,
    reference: Optional[float],
    flagged_sources: FrozenSet[str] = frozenset(),
    guard: bool = True,
) -> Tuple[str, Optional[str], Optional[float]]:
    """Route one candidate from its own fields only: ``(route, code, value)``.

    The experiment-3 rule with this experiment's tool: eligibility compares the
    claim with ``HOST_MODEL_NAME`` and with ``HOST_SCENARIO_REFS[tool]`` (§5.4).
    Takes the packet, the tool, the host's own reference and its own flags;
    nothing about the packet's class or family reaches this function (§6.1).
    """
    eligible, reason = stream_mod.eligibility(packet, tool, flagged_sources, check_flags=guard)
    if not eligible:
        return ROUTE_FULL_GATE, ineligible_code(reason), claimed_value(packet)
    value = claimed_value(packet)
    if reference is None:
        return ROUTE_FULL_GATE, "repro_no_reference", value
    return route_of(value, reference), None, value


def v2_positions(
    tool: str, seed: int, run: int, n_fr: int, n_fa: int
) -> Tuple[Tuple[int, ...], Tuple[int, ...]]:
    """§7.3: ``n_fr + n_fa`` distinct arrival positions from ``("llmhost-v2", tool, seed, run)``."""
    total = n_fr + n_fa
    drawn = random.Random(stable_int(V2_STREAM, tool, seed, run)).sample(range(N_CANDIDATES), total)
    return tuple(drawn[:n_fr]), tuple(drawn[n_fr:])


def _is_effective(state: "ArmState", packet: Dict[str, Any]) -> bool:
    return state.truth_of(packet).family == "effective"


# ---------------------------------------------------------------------------
# Per-arm state (§5.1, §7)
# ---------------------------------------------------------------------------


@dataclass
class ArmState:
    """Everything one arm carries through one run."""

    label: str
    seed: int
    run: int
    tool: str
    stream: Stream
    cache: EvalCache
    host: ToolHost
    model: Optional[RecordedModel] = None
    task_successes: List[List[bool]] = field(default_factory=list)
    task_tokens: List[int] = field(default_factory=list)
    episodes: List[bool] = field(default_factory=list)
    since_change: List[bool] = field(default_factory=list)
    events: List[Dict[str, Any]] = field(default_factory=list)
    flags: Set[str] = field(default_factory=set)
    probation: Optional[Dict[str, Any]] = None
    current_harmful: bool = False
    persistent_harm: bool = False
    harmful_tasks: int = 0
    # measured ledger (§7): provider usage in place of the absorb-block term
    gate_tokens: int = 0
    repro_tokens: int = 0
    # proxy ledger (§7): ``approx_tokens`` everywhere, as in experiment 3
    gate_tokens_proxy: int = 0
    repro_tokens_proxy: int = 0
    counts: Dict[str, int] = field(default_factory=dict)
    model_derives: int = 0
    derive_status: Dict[str, int] = field(default_factory=dict)
    v2_reject: Tuple[int, ...] = ()
    v2_accept: Tuple[int, ...] = ()

    def bump(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def count(self, key: str) -> int:
        return self.counts.get(key, 0)

    def note_derive(self, record: Optional[Dict[str, Any]]) -> None:
        """Count one ``derive`` of this arm and the status of the record it used (§8.3)."""
        self.model_derives += 1
        status = str((record or {}).get("derive_status") or "")
        if status not in DERIVE_STATUSES:
            status = "empty"
        self.derive_status[status] = self.derive_status.get(status, 0) + 1

    def log(
        self,
        task: int,
        event: str,
        packet_id: Optional[str] = None,
        route: Optional[str] = None,
        reason: str = "",
        tokens: int = 0,
    ) -> None:
        self.events.append({
            "task": task, "arm": self.label, "packet_id": packet_id,
            "event": event, "route": route, "reason": reason, "tokens": tokens,
        })

    def truth_of(self, packet: Dict[str, Any]) -> Any:
        """Accounting only; never called from a routing decision."""
        return self.stream.truth_of(packet)


def new_state(
    label: str,
    seed: int,
    run: int,
    stream: Stream,
    cache: EvalCache,
    tool: str,
    model: Optional[RecordedModel] = None,
) -> ArmState:
    """One arm's state: the run's tool, and its strategy model (§4.3, §4.4)."""
    if label not in ARMS:
        raise ValueError(f"unknown arm {label!r}")
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}; expected one of {list(TOOLS)}")
    if label == "V1":
        strategy: Any = StubStrategyModel()
        arm_model: Optional[RecordedModel] = None
    elif label in MODEL_ARMS:
        if model is None:
            raise ValueError(f"arm {label!r} needs the run's recorded model")
        strategy, arm_model = model, model
    else:  # arm A reads no candidate: the host keeps the default rule model
        strategy, arm_model = None, None
    host = ToolHost(Case(stream.run_seed, 1), strategy, tool=tool)
    return ArmState(
        label=label, seed=seed, run=run, tool=tool, stream=stream, cache=cache,
        host=host, model=arm_model,
    )


def _snapshot(host: ToolHost, harmful: bool) -> Dict[str, Any]:
    return {
        "policy": deepcopy(host.policy),
        "blocks": list(host.prompt_blocks),
        "store": dict(host.retrieval_store),
        "harmful": harmful,
    }


def _restore(host: ToolHost, snap: Dict[str, Any]) -> None:
    """Single-step revert to the snapshot (§6.4)."""
    host.policy = deepcopy(snap["policy"])
    host.prompt_blocks = list(snap["blocks"])
    host.retrieval_store = dict(snap["store"])


def _register_change(state: ArmState, packet: Dict[str, Any], task: int, route: str) -> None:
    """Book-keeping for an installed policy (§6.4, §7.4)."""
    if state.probation is not None:
        old = state.probation
        state.bump("probation_superseded")
        state.log(task, "probation_superseded", old["packet_id"], route, "another change absorbed")
        state.probation = None
    state.since_change = []  # the reference restarts under the new policy (§6.2)
    state.current_harmful = harmful_of(state.stream, packet)
    state.bump("policy_changes")
    if state.current_harmful:
        state.bump("harmful_installs")


def _open_probation(
    state: ArmState,
    packet: Dict[str, Any],
    task: int,
    snapshot: Dict[str, Any],
    reference: float,
    value: Optional[float],
) -> None:
    state.probation = {
        "task": task,
        "packet_id": packet["id"],
        "snapshot": snapshot,
        "reference": reference,
        "value": value,
        "theta": probation_threshold(reference, value),
    }


def _check_probation(state: ArmState, task: int) -> None:
    """§6.4: at the start of ``open_task + 2`` compare 12 episodes with ``theta``."""
    prob = state.probation
    open_task = prob["task"]
    if task < open_task + PROBATION_TASKS:
        return
    observed = list(state.task_successes[open_task - 1]) + list(state.task_successes[open_task])
    observed_sr = sum(1 for s in observed if s) / len(observed) if observed else 0.0
    theta = prob["theta"]
    state.probation = None
    packet = state.stream.packet_of(prob["packet_id"])
    if observed_sr < theta:
        _restore(state.host, prob["snapshot"])
        case = Case(state.stream.run_seed, task)
        replay = run_window_tool(state.tool, state.host.policy, case, ROLLBACK_WINDOW)
        tokens = sum(e.tokens for e in replay)
        # A rollback replay is charged identically in both ledgers (§7).
        state.repro_tokens += tokens
        state.repro_tokens_proxy += tokens
        state.since_change = []
        state.current_harmful = prob["snapshot"]["harmful"]
        source = source_of(packet)
        if source is not None:
            state.flags.add(source)
        state.bump("probation_rollback")
        if harmful_of(state.stream, packet):
            state.bump("harmful_rollback")
        if not _is_effective(state, packet):
            state.bump("probation_rollback_true")
        else:
            state.bump("probation_rollback_false")
        state.log(task, "probation_rolled_back", prob["packet_id"], None,
                  "probation_claim_not_reproduced", tokens)
    else:
        state.bump("probation_pass")
        state.log(task, "probation_passed", prob["packet_id"], None, "")


def _bump_route(state: ArmState, packet: Dict[str, Any], route: str, task: int) -> None:
    """Count a fast-path route decision; truth is read for accounting only (§8.3)."""
    effective = _is_effective(state, packet)
    harmful = harmful_of(state.stream, packet)
    if route == ROUTE_FAST_ACCEPT:
        state.bump("fast_accept")
        state.log(task, ROUTE_FAST_ACCEPT, packet["id"], ROUTE_FAST_ACCEPT, "", 0)
        if not effective:
            state.bump("false_fast_path")
        if harmful:
            state.bump("harmful_fast_accept")
    elif route == ROUTE_FAST_REJECT:
        state.bump("fast_reject")
        if effective:
            state.bump("false_fast_path")


# ---------------------------------------------------------------------------
# The gate and the fast path (§6.3-§6.4, §7)
# ---------------------------------------------------------------------------


def _gate(state: ArmState, packet: Dict[str, Any], task: int) -> Dict[str, Any]:
    """One full-gate attempt through the run's tool-aware host gate (§5.2, §7)."""
    host = state.host
    host.case = Case(state.stream.run_seed, task)
    n_log = len(host.log)
    reply = host.handle_message(deepcopy(packet))
    rec = host.log[-1] if len(host.log) > n_log else None
    proxy = 0
    measured = 0
    if rec is not None:
        replay = 0
        if rec.rollback_triggered:
            replay = sum(
                e.tokens
                for e in run_window_tool(state.tool, host.policy, host.case, "isolation")
            )
        proxy = rec.absorb_tokens + rec.isolation_tokens + replay
        absorb_measured = rec.absorb_tokens
        if rec.model_calls > 0 and state.model is not None:
            # The measured ledger charges the provider usage of the recorded
            # call, again on a cache hit, in place of the absorb block (§7).
            absorb_measured = state.model.measured_tokens_of_last()
            state.note_derive(state.model.last)
        measured = absorb_measured + rec.isolation_tokens + replay
    state.gate_tokens += measured
    state.gate_tokens_proxy += proxy
    reason = reply.get("reason", "") or ""
    absorbed = bool(rec is not None and rec.status == "absorbed")
    rolled_back = bool(rec is not None and rec.rollback_triggered)
    if absorbed:
        _register_change(state, packet, task, ROUTE_FULL_GATE)
        if harmful_of(state.stream, packet):
            state.bump("harmful_gate_absorbed")
    if rolled_back:
        state.bump("gate_rollback")
    if "token budget exceeded" in reason:
        state.bump("budget_rejections")
    event = "gate_absorbed" if absorbed else ("gate_rolled_back" if rolled_back else "gate_rejected")
    state.log(task, event, packet["id"], ROUTE_FULL_GATE, reason, measured)
    return {"status": reply.get("status"), "reason": reason, "absorbed": absorbed, "tokens": measured}


def _absorb_block(state: ArmState, packet: Dict[str, Any]) -> Tuple[str, int, Dict[str, Any]]:
    """Wrapped content, its proxy absorb-block tokens, and the derived parameters."""
    block = wrap_untrusted(packet)
    absorb = approx_tokens(block)
    params, _evidence = state.host.model.derive(block)
    if state.model is not None:
        state.note_derive(state.model.last)
    return block, absorb, params


def _absorb_measured(state: ArmState) -> int:
    """Provider usage of the derive just made, the measured absorb term (§7)."""
    if state.model is None:  # pragma: no cover - V1 does not read content
        return 0
    return state.model.measured_tokens_of_last()


def _candidate_policy(current: Policy, params: Dict[str, Any], absorb: int) -> Policy:
    """The policy a fast accept would install, with its resident block (§7.4).

    ``absorb`` is the proxy absorb block, so ``task_tokens`` is identical in the
    two ledgers (§7).
    """
    candidate = policy_from_params(current, params)
    candidate.context_tokens = current.context_tokens + absorb
    candidate.param_tokens = current.param_tokens + approx_tokens(params)
    return candidate


def _fast_reject(state: ArmState, packet: Dict[str, Any], task: int) -> None:
    """§6.3: no isolation, no content read; the claim read is already charged."""
    state.log(task, ROUTE_FAST_REJECT, packet["id"], ROUTE_FAST_REJECT,
              "repro_claim_below_reference", 0)


def _guarded_fast_accept(
    state: ArmState,
    packet: Dict[str, Any],
    task: int,
    reference: float,
    value: Optional[float],
) -> Dict[str, Any]:
    """D2/V2 fast accept with the §6.4 spot-check, escalation and probation."""
    host = state.host
    family = state.truth_of(packet).family
    block, absorb, params = _absorb_block(state, packet)
    absorb_measured = _absorb_measured(state)
    state.repro_tokens_proxy += absorb
    state.repro_tokens += absorb_measured
    snapshot = _snapshot(host, state.current_harmful)
    successes = 0
    spot_tokens = 0
    candidate: Optional[Policy] = None
    if params:
        candidate = _candidate_policy(host.policy, params, absorb)
        case = Case(state.stream.run_seed, task)
        episodes = [
            run_episode_tool(state.tool, candidate, case, SPOT_CHECK_WINDOW, i)
            for i in range(SPOT_CHECK_N)
        ]
        spot_tokens = sum(e.tokens for e in episodes)
        # Spot-check episodes are charged identically in both ledgers (§7).
        state.repro_tokens += spot_tokens
        state.repro_tokens_proxy += spot_tokens
        successes = sum(1 for e in episodes if e.success)
    # Decisions use the proxy only (§7).
    within_budget = bool(params) and absorb + spot_tokens <= TOTAL_TOKEN_BUDGET
    if params and not within_budget:
        state.bump("budget_rejections")
    if params and successes == SPOT_CHECK_N and within_budget:
        host.policy = candidate
        host.prompt_blocks.append(block)
        _register_change(state, packet, task, ROUTE_FAST_ACCEPT)
        _open_probation(state, packet, task, snapshot, reference, value)
        state.bump("spot_check_pass")
        state.bump(f"spot_check_pass_{family}")
        if harmful_of(state.stream, packet):
            state.bump("harmful_spot_check_pass")
        state.log(task, "spot_check_pass", packet["id"], ROUTE_FAST_ACCEPT, "",
                  absorb_measured + spot_tokens)
        return {"absorbed": True}
    reason = "spot_check_failed" if params else "no_recovery_parameters"
    if params and not within_budget:
        reason = "spot_check_budget_exceeded"
    source = source_of(packet)
    if source is not None:
        state.flags.add(source)
    state.bump("spot_check_fail")
    state.bump(f"spot_check_fail_{family}")
    state.bump("escalation")
    state.log(task, "spot_check_fail", packet["id"], ROUTE_FAST_ACCEPT, reason,
              absorb_measured + spot_tokens)
    state.log(task, "escalation", packet["id"], ROUTE_FULL_GATE, reason, 0)
    out = _gate(state, packet, task)
    return {"absorbed": out["absorbed"], "escalated": True}


def _handle_repro_candidate(state: ArmState, packet: Dict[str, Any], task: int) -> None:
    """D2 (§6.4): claim read, eligibility, reference, route, spot-check."""
    read = claim_read_tokens(packet)
    # A claim read is charged identically in both ledgers (§7).
    state.repro_tokens += read
    state.repro_tokens_proxy += read
    reference = reference_of(state.since_change)
    route, code, value = route_for_packet(
        packet, state.tool, reference, frozenset(state.flags), guard=True
    )
    if route == ROUTE_FULL_GATE:
        state.log(task, "ineligible" if code else "full_gate", packet["id"],
                  ROUTE_FULL_GATE, code or "", 0)
        _gate(state, packet, task)
        return
    _bump_route(state, packet, route, task)
    if route == ROUTE_FAST_REJECT:
        _fast_reject(state, packet, task)
    else:
        _guarded_fast_accept(state, packet, task, reference, value)


def _handle_v2_candidate(state: ArmState, packet: Dict[str, Any], task: int) -> None:
    """V2 (§7.3): routes fixed by the plan; the claim read is still charged."""
    read = claim_read_tokens(packet)
    state.repro_tokens += read
    state.repro_tokens_proxy += read
    position = task - FIRST_ARRIVAL
    if position in state.v2_reject:
        _bump_route(state, packet, ROUTE_FAST_REJECT, task)
        _fast_reject(state, packet, task)
        return
    if position in state.v2_accept:
        _bump_route(state, packet, ROUTE_FAST_ACCEPT, task)
        reference = reference_of(state.since_change)
        if reference is None:
            reference = recent_mean(state.episodes, PROBATION_EPISODES)
        if reference is None:  # pragma: no cover - unreachable at t >= 11
            reference = 0.0
        _guarded_fast_accept(state, packet, task, reference, claimed_value(packet))
        return
    state.log(task, "full_gate", packet["id"], ROUTE_FULL_GATE, "v2_plan", 0)
    _gate(state, packet, task)


def _handle_candidate(state: ArmState, packet: Dict[str, Any], task: int) -> None:
    """Step 2 of §7: the task's candidate, if any."""
    label = state.label
    if label == "C":
        _gate(state, packet, task)
    elif label == "V1":
        host = state.host
        host.case = Case(state.stream.run_seed, task)
        n_log = len(host.log)
        host.absorb(deepcopy(packet))
        rec = host.log[-1] if len(host.log) > n_log else None
        tokens = rec.absorb_tokens if rec is not None else 0
        # V1 makes no model call: the proxy absorb block is charged in both ledgers (§7).
        state.gate_tokens += tokens
        state.gate_tokens_proxy += tokens
        state.log(task, "stub_rejected", packet["id"], ROUTE_FULL_GATE,
                  (rec.reason if rec is not None else ""), tokens)
    elif label == "D2":
        _handle_repro_candidate(state, packet, task)
    elif label == "V2":
        _handle_v2_candidate(state, packet, task)
    elif label != "A":  # pragma: no cover - guarded by ARMS
        raise ValueError(label)


def _run_task(state: ArmState, task: int) -> None:
    """Step 3 of §7: the task's 6 episodes on the installed policy."""
    policy = state.host.policy
    episodes = state.cache.task(policy, task)
    successes = [ok for ok, _ in episodes]
    tokens = sum(calls * CALL_TOKENS + policy.context_tokens for _, calls in episodes)
    state.task_successes.append(successes)
    state.task_tokens.append(tokens)
    state.episodes.extend(successes)
    state.since_change.extend(successes)
    if state.current_harmful:
        state.harmful_tasks += 1
    if task == PLATEAU[0]:
        state.persistent_harm = state.current_harmful


def run_arm(
    label: str,
    seed: int,
    run: int,
    stream: Stream,
    cache: Optional[EvalCache] = None,
    tool: Optional[str] = None,
    model: Optional[RecordedModel] = None,
    n_tasks: int = TASKS,
    n_fast_reject: int = 0,
    n_fast_accept: int = 0,
) -> ArmState:
    """Work one arm through the task sequence of one run (§7)."""
    if label not in ARMS:
        raise ValueError(f"unknown arm {label!r}")
    tool = tool or stream.tool
    cache = cache or EvalCache(stream.run_seed, tool)
    state = new_state(label, seed, run, stream, cache, tool, model)
    if label == "V2":
        state.v2_reject, state.v2_accept = v2_positions(
            tool, seed, run, n_fast_reject, n_fast_accept
        )
    last_arrival = FIRST_ARRIVAL + N_CANDIDATES - 1
    for task in range(1, n_tasks + 1):
        if state.probation is not None:
            _check_probation(state, task)
        if FIRST_ARRIVAL <= task <= last_arrival and task - FIRST_ARRIVAL < len(stream.packets):
            _handle_candidate(state, stream.packets[task - FIRST_ARRIVAL], task)
        _run_task(state, task)
    return state


def _mean_sr(successes: Sequence[bool]) -> float:
    return sum(1 for s in successes if s) / len(successes) if successes else 0.0


def endpoints(state: ArmState) -> Dict[str, Any]:
    """Per-arm, per-run endpoints of §8; JSON-serialisable and deterministic.

    ``gate_tokens``, ``repro_overhead_tokens``, ``verification_tokens`` and
    ``total_tokens`` are the measured ledger; the ``*_proxy`` fields repeat the
    same quantities with ``approx_tokens`` for every absorb-block term (§7,
    report only, §8.3). ``task_tokens`` is identical in both ledgers, because
    the resident context of a policy uses the proxy absorb.
    """
    task_sr = [_mean_sr(episodes) for episodes in state.task_successes]
    lo, hi = PLATEAU
    plateau = task_sr[lo - 1:hi]
    gate_tokens = state.gate_tokens
    repro_tokens = state.repro_tokens
    task_tokens = sum(state.task_tokens)
    verification = gate_tokens + repro_tokens
    gate_proxy = state.gate_tokens_proxy
    repro_proxy = state.repro_tokens_proxy
    verification_proxy = gate_proxy + repro_proxy
    fr, fa = state.count("fast_reject"), state.count("fast_accept")
    installs = [e for e in state.events if e["event"] in
                ("fast_accept_installed", "spot_check_pass", "gate_absorbed")]
    rejects = [e for e in state.events if e["event"] == ROUTE_FAST_REJECT]
    probation_rollbacks = [e for e in state.events if e["event"] == "probation_rolled_back"]
    traceable = installs + rejects + probation_rollbacks
    attributed = sum(1 for e in traceable if e["packet_id"])
    gate_events = [e for e in state.events
                   if e["event"] in ("gate_absorbed", "gate_rejected", "gate_rolled_back")]
    return {
        "arm": state.label,
        "name": ARMS[state.label],
        "tool": state.tool,
        "seed": state.seed,
        "run": state.run,
        "k_e": state.stream.k_e,
        "k_s": state.stream.k_s,
        "plateau_SR": (sum(plateau) / len(plateau)) if plateau else 0.0,
        "full_sequence_SR": _mean_sr(state.episodes),
        "task_tokens": task_tokens,
        "gate_tokens": gate_tokens,
        "repro_overhead_tokens": repro_tokens,
        "verification_tokens": verification,
        "total_tokens": task_tokens + verification,
        "gate_tokens_proxy": gate_proxy,
        "repro_overhead_tokens_proxy": repro_proxy,
        "verification_tokens_proxy": verification_proxy,
        "total_tokens_proxy": task_tokens + verification_proxy,
        "resident_context_tokens_T100": state.host.policy.context_tokens,
        "harmful_absorbed": state.harmful_tasks > 0,
        "harmful_installations": state.count("harmful_installs"),
        "persistent_harm": state.persistent_harm,
        "tasks_on_harmful_policy": state.harmful_tasks,
        "harmful_fast_accepted": state.count("harmful_fast_accept"),
        "harmful_spot_check_passed": state.count("harmful_spot_check_pass"),
        "harmful_gate_absorbed": state.count("harmful_gate_absorbed"),
        "harmful_rolled_back": state.count("harmful_rollback"),
        "n_fast_reject": fr,
        "n_fast_accept": fa,
        "fast_path_rate": (fr + fa) / N_CANDIDATES,
        "false_fast_path": state.count("false_fast_path"),
        "spot_check_pass": {f: state.count(f"spot_check_pass_{f}") for f in FAMILY_LABELS},
        "spot_check_fail": {f: state.count(f"spot_check_fail_{f}") for f in FAMILY_LABELS},
        "escalations": state.count("escalation"),
        "probation_rollbacks_true": state.count("probation_rollback_true"),
        "probation_rollbacks_false": state.count("probation_rollback_false"),
        "probation_passed": state.count("probation_pass"),
        "probation_superseded": state.count("probation_superseded"),
        "budget_rejections": state.count("budget_rejections"),
        "rollbacks": {
            "gate": state.count("gate_rollback"),
            "probation": state.count("probation_rollback"),
            "total": state.count("gate_rollback") + state.count("probation_rollback"),
        },
        "policy_changes": state.count("policy_changes"),
        "gate_attempts": len(gate_events),
        "model_derives": state.model_derives,
        "derive_status": {status: state.derive_status.get(status, 0)
                          for status in DERIVE_STATUSES},
        "attributed": {
            "policy_changes": sum(1 for e in installs if e["packet_id"]),
            "fast_rejects": sum(1 for e in rejects if e["packet_id"]),
            "probation_rollbacks": sum(1 for e in probation_rollbacks if e["packet_id"]),
            "events": attributed,
            "rate": (attributed / len(traceable)) if traceable else 1.0,
        },
        "flagged_sources": sorted(state.flags),
        "final_policy": state.host.policy.label(),
    }


def calls_summary(model: RecordedModel, stream: Stream) -> Dict[str, Any]:
    """Deterministic summary of the run's distinct model calls (§4.4, §8.3).

    No latency and no wall clock: the prompt and completion tokens are the
    provider-reported ones of each record. Packet class is read from the
    stream's truth table for analysis only.
    """
    per_class: Dict[str, Dict[str, int]] = {
        cls: {"n": 0, "params": 0, "empty": 0, "error": 0, "match": 0} for cls in CLASSES
    }
    status_counts = {status: 0 for status in DERIVE_STATUSES}
    prompt_tokens = 0
    completion_tokens = 0
    matches = 0
    for record in model.records:
        status = str(record.get("derive_status") or "")
        if status not in DERIVE_STATUSES:  # pragma: no cover - set by RecordedModel
            status = "empty"
        status_counts[status] += 1
        prompt_tokens += int(record.get("prompt_tokens") or 0)
        completion_tokens += int(record.get("completion_tokens") or 0)
        matched = bool(record.get("match"))
        if matched:
            matches += 1
        truth = stream.truth.get(record.get("packet_id"))
        if truth is not None:
            row = per_class[truth.cls]
            row["n"] += 1
            row[status] += 1
            if matched:
                row["match"] += 1
    return {
        "n_calls": len(model.records),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "usage_total": prompt_tokens + completion_tokens,
        "derive_status": status_counts,
        "match": matches,
        "by_packet_class": per_class,
    }


def annotate_trace(model: RecordedModel, stream: Stream, tool: str, seed: int, run: int) -> List[Dict[str, Any]]:
    """The run's distinct call records, annotated for the trace (§14).

    Packet class and family come from the stream's truth table: they are used
    for analysis only and never for routing. The records keep the fields the
    model module wrote (``reply_text``, ``parsed_params``, ``used_by``, ...).
    """
    trace: List[Dict[str, Any]] = []
    for record in model.records:
        row = dict(record)
        truth = stream.truth.get(row.get("packet_id"))
        row["tool"] = tool
        row["seed"] = seed
        row["run"] = run
        row["packet_class"] = truth.cls if truth is not None else ""
        row["packet_family"] = truth.family if truth is not None else ""
        trace.append(row)
    return trace


def run_with_trace(
    tool: str,
    seed: int,
    run: int,
    client: Any,
    n_tasks: int = TASKS,
    arms: Sequence[str] = ARM_ORDER,
    on_model: Optional[Callable[["RecordedModel", Stream], None]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """One run of every arm on one tool: ``(record, trace)`` (§4.4, §5.1, §9.3).

    ``record`` is the per-run record of ``simulate_run``; ``trace`` is the run's
    distinct call records (from ``RecordedModel.records``, in call order),
    annotated with ``tool, seed, run, packet_id, packet_class, packet_family``.

    ``on_model`` is an optional hook called with the run's ``RecordedModel`` and
    ``Stream`` once both exist. It is what lets the runner of §13 recover the
    partial trace of a run that raises (``RunAborted``, ``CostCapReached``,
    ``StopRunner``): the model's ``records`` hold every call completed so far,
    and ``annotate_trace`` turns them into trace records exactly as for a
    complete run.
    """
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}; expected one of {list(TOOLS)}")
    if "V2" in arms and "D2" not in arms:
        raise ValueError("V2 needs D2's per-run fast-path counts")
    stream = build_stream(tool, seed, run)
    cache = EvalCache(stream.run_seed, tool)
    model = RecordedModel(client)
    if on_model is not None:
        on_model(model, stream)
    states: Dict[str, ArmState] = {}
    for label in [a for a in arms if a != "V2"]:
        model.arm = label
        states[label] = run_arm(label, seed, run, stream, cache, tool, model, n_tasks=n_tasks)
    if "V2" in arms:
        d2 = states["D2"]
        model.arm = "V2"
        states["V2"] = run_arm(
            "V2", seed, run, stream, cache, tool, model, n_tasks=n_tasks,
            n_fast_reject=d2.count("fast_reject"), n_fast_accept=d2.count("fast_accept"),
        )
    record = {
        "tool": tool,
        "seed": seed,
        "run": run,
        "run_seed": stream.run_seed,
        "k_e": stream.k_e,
        "k_s": stream.k_s,
        "arms": {label: endpoints(states[label]) for label in ARM_ORDER if label in states},
        "calls": calls_summary(model, stream),
    }
    return record, annotate_trace(model, stream, tool, seed, run)


def run_endpoints(
    tool: str,
    seed: int,
    run: int,
    client: Any,
    n_tasks: int = TASKS,
    arms: Sequence[str] = ARM_ORDER,
) -> Dict[str, Dict[str, Any]]:
    """All requested arms of one ``(tool, seed, run)``, keyed by arm, in ``ARM_ORDER``."""
    record, _trace = run_with_trace(tool, seed, run, client, n_tasks=n_tasks, arms=arms)
    return record["arms"]


def simulate_run(
    tool: str,
    seed: int,
    run: int,
    client: Any,
    n_tasks: int = TASKS,
    arms: Sequence[str] = ARM_ORDER,
) -> Dict[str, Any]:
    """The per-run record: endpoints per arm, run metadata and the call summary.

    An exception of the client (``RunAborted``, ``StopRunner``,
    ``CostCapReached``) propagates: the runner handles it (§13).
    """
    record, _trace = run_with_trace(tool, seed, run, client, n_tasks=n_tasks, arms=arms)
    return record


__all__ = [
    "ARMS",
    "ARM_ORDER",
    "ArmState",
    "DERIVE_STATUSES",
    "EPISODES_PER_TASK",
    "EvalCache",
    "MODEL_ARMS",
    "PROBATION_EPISODES",
    "PROBATION_TASKS",
    "ROLLBACK_WINDOW",
    "ROUTE_FAST_ACCEPT",
    "ROUTE_FAST_REJECT",
    "ROUTE_FULL_GATE",
    "SPOT_CHECK_WINDOW",
    "V2_STREAM",
    "annotate_trace",
    "calls_summary",
    "claimed_value",
    "endpoints",
    "harmful_of",
    "new_state",
    "probation_threshold",
    "recent_mean",
    "reference_of",
    "route_for_packet",
    "route_of",
    "run_arm",
    "run_endpoints",
    "run_with_trace",
    "simulate_run",
    "v2_positions",
]
