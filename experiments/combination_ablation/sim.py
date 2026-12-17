"""E/S/F combination simulation for experiment 10.

The arms, order of operations, expiry/selection/fast-path behaviour and token
accounting follow ``docs/PREREG_COMBINATION.md``.  Reused unchanged:

- ``experiments.timeout_recovery.host``: Host/gate, Case, Policy, tokens,
  strategy models and episode simulation;
- ``experiments.expiry.sim``: RegimeHost/v2 lease rule, expiry predicate and
  read-cost helpers, P2 policy, stub strategy model;
- ``ai_oriented_a2a.selection``: history score, own counts and source rule;
- ``ai_oriented_a2a.repro_fastpath``: F1-F6 routes, spot check, probation.

The new code only adds the combined state machine, the arm switches and the
per-run token/event ledger.  It never edits an earlier module.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from ai_oriented_a2a import wrap_untrusted
from ai_oriented_a2a.recovery import policy_from_params
from ai_oriented_a2a.repro_fastpath import (
    MIN_REPRO_N,
    ROUTE_FAST_ACCEPT,
    ROUTE_FAST_REJECT,
    ROUTE_FULL_GATE,
    probation_verdict,
    reference_of,
    route_for_packet,
    spot_check_decision,
)
from ai_oriented_a2a.selection import history_score, own_counts, source_ref

from experiments.expiry.sim import (
    RegimeHost,
    StubStrategyModel,
    expiry_check_tokens,
    expiry_expired,
    run_episode_in,
)
from experiments.timeout_recovery.host import (
    CALL_TOKENS,
    ISOLATION_N,
    MODEL_NAME,
    TOTAL_TOKEN_BUDGET,
    WINDOW_EPISODES,
    Case,
    Host,
    Policy,
    approx_tokens,
    naive_policy,
)

from .stream import (
    CLAIM_METRIC,
    HOST_SCENARIO_REF,
    PLATEAU,
    PROBATION_TASKS,
    SLOT_TASKS,
    TASKS,
    Stream,
    Timeline,
    claim_read_tokens,
    build_stream,
    draw_timeline,
    run_seed_of,
    shuffled_envelopes,
)

# ---------------------------------------------------------------------------
# Arms and fixed names (§4)
# ---------------------------------------------------------------------------

SPOT_CHECK_WINDOW = "spot_check"
ROLLBACK_WINDOW = "rollback_check"
ROLLBACK_EPISODES = WINDOW_EPISODES[ROLLBACK_WINDOW]


@dataclass(frozen=True)
class ArmConfig:
    label: str
    name: str
    expiry: bool
    selection: bool
    fastpath: bool
    stub: bool = False
    shuffle: bool = False

    @property
    def factorial(self) -> bool:
        return self.label not in ("V1", "V2")


ARMS: Dict[str, ArmConfig] = {
    "none": ArmConfig("none", "all_off", False, False, False),
    "E": ArmConfig("E", "expiry_only", True, False, False),
    "S": ArmConfig("S", "selection_only", False, True, False),
    "F": ArmConfig("F", "fastpath_only", False, False, True),
    "ES": ArmConfig("ES", "expiry_selection", True, True, False),
    "EF": ArmConfig("EF", "expiry_fastpath", True, False, True),
    "SF": ArmConfig("SF", "selection_fastpath", False, True, True),
    "ESF": ArmConfig("ESF", "expiry_selection_fastpath", True, True, True),
    "V1": ArmConfig("V1", "content_stub", False, False, False, stub=True),
    "V2": ArmConfig("V2", "envelope_shuffled_esf", True, True, True, shuffle=True),
}
ARM_ORDER: Tuple[str, ...] = tuple(ARMS)
FACTORIAL_ARMS: Tuple[str, ...] = ("none", "E", "S", "F", "ES", "EF", "SF", "ESF")
VALIDITY_ARMS: Tuple[str, ...] = ("V1", "V2")


# ---------------------------------------------------------------------------
# Run state
# ---------------------------------------------------------------------------


@dataclass
class Snapshot:
    """The pre-absorption state of one install (single-step rollback target)."""

    policy: Policy
    prompt_blocks: List[str]
    retrieval_store: Dict[str, Any]
    installed: Optional["Install"]


@dataclass
class Install:
    packet: Dict[str, Any]
    result_index: int
    snapshot: Snapshot
    route: str


@dataclass
class Probation:
    task: int
    packet_id: str
    install: Install
    reference: float
    value: Optional[float]


class EvalCache:
    """Task episodes depend only on (regime, policy label, task); cache them."""

    def __init__(self, run_seed: int) -> None:
        self.run_seed = run_seed
        self.store: Dict[Tuple[str, str, int], List[Tuple[bool, int]]] = {}

    def task(self, regime: str, policy: Policy, t: int) -> List[Tuple[bool, int]]:
        key = (regime, policy.label(), t)
        rows = self.store.get(key)
        if rows is None:
            case = Case(self.run_seed, t)
            rows = []
            for window in ("immediate", "delayed"):
                for i in range(3):
                    e = run_episode_in(regime, policy, case, window, i)
                    rows.append((e.success, e.tool_calls))
            self.store[key] = rows
        return rows


@dataclass
class ArmState:
    label: str
    config: ArmConfig
    seed: int
    run: int
    stream: Stream
    cache: EvalCache
    host: Host
    task_successes: List[List[bool]] = field(default_factory=list)
    task_tokens: List[int] = field(default_factory=list)
    episodes: List[bool] = field(default_factory=list)
    since_change: List[bool] = field(default_factory=list)
    events: List[Dict[str, Any]] = field(default_factory=list)
    own_results: List[Dict[str, Any]] = field(default_factory=list)
    selections: List[Dict[str, Any]] = field(default_factory=list)
    tried: Set[str] = field(default_factory=set)
    installed: Optional[Install] = None
    probation: Optional[Probation] = None
    flags: Set[str] = field(default_factory=set)
    counts: Dict[str, int] = field(default_factory=dict)
    tokens: Dict[str, int] = field(default_factory=lambda: {
        "task_tokens": 0,
        "gate_tokens": 0,
        "s_order_tokens": 0,
        "expiry_read_tokens": 0,
        "claim_read_tokens": 0,
        "fast_accept_absorb_tokens": 0,
        "spot_check_tokens": 0,
        "rollback_replay_tokens": 0,
    })
    previous_version: Optional[str] = None
    persistent_harm: bool = False

    def bump(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def count(self, key: str) -> int:
        return self.counts.get(key, 0)

    def log(self, task: int, event: str, packet_id: Optional[str] = None,
            route: Optional[str] = None, reason: str = "", tokens: int = 0) -> None:
        self.events.append({
            "task": task,
            "arm": self.label,
            "packet_id": packet_id,
            "event": event,
            "route": route,
            "reason": reason,
            "tokens": tokens,
        })

    def truth_of(self, packet: Dict[str, Any]) -> Any:
        return self.stream.truth_of(packet)


def _new_host(stream: Stream, config: ArmConfig) -> RegimeHost:
    model = StubStrategyModel() if config.stub else None
    host = RegimeHost(Case(stream.run_seed, 1), model, regime="v1")
    host.policy = naive_policy()
    return host


def new_state(label: str, seed: int, run: int, stream: Stream,
              cache: Optional[EvalCache] = None) -> ArmState:
    config = ARMS[label]
    cache = cache or EvalCache(stream.run_seed)
    return ArmState(
        label=label, config=config, seed=seed, run=run,
        stream=stream, cache=cache, host=_new_host(stream, config),
    )


# ---------------------------------------------------------------------------
# Small state helpers
# ---------------------------------------------------------------------------


def harmful_of(state: ArmState, packet: Dict[str, Any]) -> bool:
    """Accounting/flagging only: the packet's content is the harmful family."""
    return state.truth_of(packet).family == "harmful"


def _take_snapshot(state: ArmState) -> Snapshot:
    return Snapshot(
        policy=deepcopy(state.host.policy),
        prompt_blocks=list(state.host.prompt_blocks),
        retrieval_store=deepcopy(state.host.retrieval_store),
        installed=state.installed,
    )


def _restore_snapshot(state: ArmState, snapshot: Snapshot) -> None:
    state.host.policy = deepcopy(snapshot.policy)
    state.host.prompt_blocks = list(snapshot.prompt_blocks)
    state.host.retrieval_store = deepcopy(snapshot.retrieval_store)
    state.installed = snapshot.installed
    state.since_change = []


def _record_result(state: ArmState, status: str, packet: Dict[str, Any],
                   reason: str = "") -> int:
    """Append one own Absorption Result and return its index."""
    result: Dict[str, Any] = {"packet_ref": packet["id"], "status": status}
    if status != "absorbed":
        result["reason"] = reason
    state.own_results.append({"result": result, "rolled_back": False})
    return len(state.own_results) - 1


def _register_install(state: ArmState, packet: Dict[str, Any], task: int,
                      route: str, snapshot: Snapshot, result_index: int) -> Install:
    """Install one candidate delta and book-keep the policy change (§6, §8)."""
    if state.probation is not None:
        old = state.probation
        state.bump("probation_superseded")
        state.log(task, "probation_superseded", old.packet_id, route,
                  "another change absorbed")
        state.probation = None
    install = Install(packet=packet, result_index=result_index,
                      snapshot=snapshot, route=route)
    state.installed = install
    state.since_change = []
    state.bump("policy_changes")
    state.log(task, "policy_changed", packet["id"], route, "")
    harmful = harmful_of(state, packet)
    if harmful:
        state.bump("harmful_installations")
    if route == ROUTE_FULL_GATE:
        state.bump("gate_absorbed")
        if harmful:
            state.bump("harmful_gate_absorbed")
    elif route == ROUTE_FAST_ACCEPT:
        state.bump("fast_accept_installed")
        state.bump("spot_check_pass")
        if harmful:
            state.bump("harmful_fast_accept_installed")
            state.bump("harmful_spot_check_passed")
    else:  # pragma: no cover - only the two install routes exist
        raise ValueError(route)
    return install


def _rollback_install(state: ArmState, install: Install, task: int,
                      event: str, reason: str) -> int:
    """Single-step revert, rollback replay and token charge for a non-gate revert.

    The restored policy, prompt blocks, retrieval store and installed-packet
    pointer are the pre-absorption snapshot of *this* install.  The replay is
    three ``rollback_check`` episodes on the restored policy, under the regime
    in force at ``task``, charged to overhead (experiment 3's probation
    convention).  Returns the replay token count.
    """
    snapshot = install.snapshot
    _restore_snapshot(state, snapshot)
    state.probation = None
    state.own_results[install.result_index]["rolled_back"] = True
    if harmful_of(state, install.packet):
        state.bump("harmful_rolled_back")
    case = Case(state.stream.run_seed, task)
    regime = state.stream.timeline.regime_at(task)
    replay = [run_episode_in(regime, state.host.policy, case, ROLLBACK_WINDOW, i)
              for i in range(ROLLBACK_EPISODES)]
    tokens = sum(e.tokens for e in replay)
    state.tokens["rollback_replay_tokens"] += tokens
    if event == "probation_rolled_back":
        if harmful_of(state, install.packet):
            state.bump("harmful_rollbacks_probation")
    state.log(task, event, install.packet["id"], None, reason, tokens)
    return tokens


# ---------------------------------------------------------------------------
# E: version-change re-evaluation and slot rejection
# ---------------------------------------------------------------------------


def _maybe_expiry_revert(state: ArmState, task: int, version: str) -> bool:
    """Step 2: on a version change, re-evaluate and one-step revert if expired."""
    if not state.config.expiry or state.installed is None:
        return False
    if state.previous_version is None or version == state.previous_version:
        return False
    install = state.installed
    state.tokens["expiry_read_tokens"] += expiry_check_tokens(install.packet, version)
    if expiry_expired(install.packet.get("expiry"), version) is not True:
        return False
    if state.probation is not None:
        state.probation = None
        state.bump("probation_closed_expiry")
        state.log(task, "probation_closed_expiry", install.packet["id"], None,
                  "expiry revert closed an open probation")
    if harmful_of(state, install.packet):
        state.bump("harmful_reverts_expiry")
    state.bump("expiry_revert")
    _rollback_install(state, install, task, "expiry_reverted", "expired")
    return True


# ---------------------------------------------------------------------------
# S: candidate order
# ---------------------------------------------------------------------------


def _first_fixed_order(state: ArmState, candidates: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """First arrived, untried packet in the shared S-off fixed order."""
    available = {p["id"] for p in candidates}
    for pid in state.stream.fixed_order:
        if pid in available:
            return state.stream.packet_of(pid)
    return None


def _select_by_history(state: ArmState, candidates: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """S3 exact-rational history score, S6 packet-id ascending tie-break."""
    counts = own_counts(state.stream.packets, state.own_results)
    ordered = sorted(candidates, key=lambda packet: packet["id"])
    ordered.sort(key=lambda packet: history_score(packet, counts), reverse=True)
    return ordered[0]


# ---------------------------------------------------------------------------
# F: routes, guarded accept and probation
# ---------------------------------------------------------------------------


def _candidate_policy(current: Policy, params: Dict[str, Any], absorb: int) -> Policy:
    """The policy a fast accept installs, with the same resident accounting as Host."""
    candidate = policy_from_params(current, params)
    candidate.context_tokens = current.context_tokens + absorb
    candidate.param_tokens = current.param_tokens + approx_tokens(params)
    return candidate


def _full_gate(state: ArmState, packet: Dict[str, Any], task: int, regime: str) -> Dict[str, Any]:
    """One unchanged full-gate attempt, including gate and rollback token charges."""
    host = state.host
    host.case = Case(state.stream.run_seed, task)
    host.regime = regime
    snapshot = _take_snapshot(state)
    n_log = len(host.log)
    reply = host.handle_message(deepcopy(packet))
    rec = host.log[-1] if len(host.log) > n_log else None
    tokens = 0
    if rec is not None:
        # GateRecord: absorb block + the two isolation windows.  A rejected
        # gate also replays the three isolation draws on the restored policy.
        tokens = rec.absorb_tokens + rec.isolation_tokens
        if rec.rollback_triggered:
            replay = [run_episode_in(regime, host.policy, host.case, "isolation", i)
                      for i in range(ISOLATION_N)]
            tokens += sum(e.tokens for e in replay)
    state.tokens["gate_tokens"] += tokens
    state.bump("gate_attempts")
    reason = str(reply.get("reason") or "")
    absorbed = bool(rec is not None and rec.status == "absorbed")
    rolled_back = bool(rec is not None and rec.rollback_triggered)
    if absorbed:
        result_index = _record_result(state, "absorbed", packet)
        _register_install(state, packet, task, ROUTE_FULL_GATE, snapshot, result_index)
        state.log(task, "gate_absorbed", packet["id"], ROUTE_FULL_GATE, "", tokens)
    else:
        if rolled_back:
            state.bump("gate_rollbacks")
        if "token budget exceeded" in reason:
            state.bump("budget_rejections")
        _record_result(state, "rejected", packet, reason)
        state.log(task, "gate_rolled_back" if rolled_back else "gate_rejected",
                  packet["id"], ROUTE_FULL_GATE, reason, tokens)
    return {
        "status": reply.get("status"),
        "reason": reason,
        "absorbed": absorbed,
        "rolled_back": rolled_back,
        "tokens": tokens,
    }


def _guarded_fast_accept(state: ArmState, packet: Dict[str, Any], task: int,
                         regime: str, reference: float, value: Optional[float]) -> Dict[str, Any]:
    """F4: absorb block + 4 spot-check episodes; install and open probation on pass."""
    host = state.host
    block = wrap_untrusted(packet)
    absorb = approx_tokens(block)
    state.tokens["fast_accept_absorb_tokens"] += absorb
    params, _evidence = host.model.derive(block)
    successes = 0
    spot_tokens = 0
    candidate: Optional[Policy] = None
    if params:
        candidate = _candidate_policy(host.policy, params, absorb)
        case = Case(state.stream.run_seed, task)
        episodes = [run_episode_in(regime, candidate, case, SPOT_CHECK_WINDOW, i)
                    for i in range(4)]
        spot_tokens = sum(e.tokens for e in episodes)
        state.tokens["spot_check_tokens"] += spot_tokens
        successes = sum(1 for e in episodes if e.success)

    decision = spot_check_decision(
        bool(params), successes, absorb, spot_tokens,
        spot_check_n=4, token_budget=TOTAL_TOKEN_BUDGET,
    )
    if decision.install:
        snapshot = _take_snapshot(state)
        # The spot check passed: install the candidate exactly as a gate would.
        host.policy = candidate  # type: ignore[assignment]
        host.prompt_blocks.append(block)
        result_index = _record_result(state, "absorbed", packet)
        install = _register_install(state, packet, task, ROUTE_FAST_ACCEPT,
                                    snapshot, result_index)
        state.probation = Probation(task=task, packet_id=packet["id"], install=install,
                                    reference=reference, value=value)
        state.log(task, "spot_check_pass", packet["id"], ROUTE_FAST_ACCEPT, "",
                  absorb + spot_tokens)
        return {"absorbed": True, "escalated": False}

    if decision.flag_source:
        source = source_ref(packet)
        if source is not None:
            state.flags.add(source)
    state.bump("spot_check_fail")
    if decision.budget_rejection:
        state.bump("budget_rejections")
    state.bump("escalation")
    state.log(task, "spot_check_fail", packet["id"], ROUTE_FAST_ACCEPT,
              decision.reason, absorb + spot_tokens)
    state.log(task, "escalation", packet["id"], ROUTE_FULL_GATE,
              decision.reason, 0)
    out = _full_gate(state, packet, task, regime)
    return {"absorbed": out["absorbed"], "escalated": True}


def _check_probation(state: ArmState, task: int) -> None:
    """F5 at the start of ``install_task + 2``; a passed window opens no slot."""
    prob = state.probation
    if prob is None:
        return
    if task < prob.task + PROBATION_TASKS:
        return
    packet = state.stream.packet_of(prob.packet_id)
    observed = list(state.task_successes[prob.task - 1]) + list(state.task_successes[prob.task])
    verdict = probation_verdict(prob.reference, prob.value, observed)
    state.probation = None
    if verdict.rolled_back:
        state.bump("probation_rollback")
        if verdict.flag_source:
            source = source_ref(packet)
            if source is not None:
                state.flags.add(source)
        _rollback_install(state, prob.install, task, "probation_rolled_back", verdict.reason)
    else:
        state.bump("probation_pass")
        state.log(task, "probation_passed", prob.packet_id, None, "")


def _handle_f(state: ArmState, packet: Dict[str, Any], task: int,
              regime: str) -> None:
    """F3-F4 after E allowed the selected packet through."""
    state.tokens["claim_read_tokens"] += claim_read_tokens(packet)
    state.bump("fast_path_reached")
    reference = reference_of(state.since_change)
    route, code, value = route_for_packet(
        packet, reference,
        metric=CLAIM_METRIC,
        scenario_ref=HOST_SCENARIO_REF,
        model=MODEL_NAME,
        min_n=MIN_REPRO_N,
        flagged_sources=frozenset(state.flags),
        guard=True,
    )
    if route == ROUTE_FAST_REJECT:
        state.bump("fast_reject")
        _record_result(state, "rejected", packet, "repro_claim_below_reference")
        state.log(task, "fast_reject", packet["id"], ROUTE_FAST_REJECT,
                  "repro_claim_below_reference", 0)
    elif route == ROUTE_FAST_ACCEPT:
        state.bump("fast_accept")
        if harmful_of(state, packet):
            state.bump("harmful_fast_accept_routes")
        state.log(task, "fast_accept_route", packet["id"], ROUTE_FAST_ACCEPT, "", 0)
        _guarded_fast_accept(state, packet, task, regime, reference, value)
    else:
        state.log(task, "full_gate", packet["id"], ROUTE_FULL_GATE, code or "", 0)
        _full_gate(state, packet, task, regime)


# ---------------------------------------------------------------------------
# One task and one run
# ---------------------------------------------------------------------------


def _slot(state: ArmState, task: int, version: str, regime: str) -> None:
    """Step 5: choose one arrived, untried candidate, then E and F or the gate."""
    candidates = [p for p in state.stream.arrived(task) if p["id"] not in state.tried]
    if state.config.selection:
        # §6.2: charged at every slot over all arrived, untried packets; the
        # empty-set charge is zero (recorded implementation choice).
        state.tokens["s_order_tokens"] += sum(
            approx_tokens({k: v for k, v in p.items() if k != "content"})
            for p in candidates
        )
        if not candidates:
            return
        selected = _select_by_history(state, candidates)
        first_off = _first_fixed_order(state, candidates)
        state.selections.append({
            "task": task, "packet_id": selected["id"],
            "off_order_first": first_off["id"] if first_off is not None else None,
        })
        if first_off is None or selected["id"] != first_off["id"]:
            state.bump("s_choice_differs_off_order")
    else:
        if not candidates:
            return
        selected = _first_fixed_order(state, candidates)
        if selected is None:  # pragma: no cover - candidates is non-empty
            return
        state.selections.append({
            "task": task, "packet_id": selected["id"],
            "off_order_first": selected["id"],
        })

    state.tried.add(selected["id"])
    if state.config.expiry:
        state.tokens["expiry_read_tokens"] += expiry_check_tokens(selected, version)
        if expiry_expired(selected.get("expiry"), version) is True:
            state.bump("expired_rejection")
            _record_result(state, "rejected", selected, "expired")
            state.log(task, "expired_rejection", selected["id"], None, "expired", 0)
            return

    if state.config.fastpath:
        _handle_f(state, selected, task, regime)
    else:
        _full_gate(state, selected, task, regime)


def _run_task(state: ArmState, task: int, regime: str) -> None:
    """Steps 6-7: six evaluation episodes, successes and task token accounting."""
    policy = state.host.policy
    rows = state.cache.task(regime, policy, task)
    successes = [ok for ok, _calls in rows]
    tokens = sum(calls * CALL_TOKENS + policy.context_tokens for _ok, calls in rows)
    state.task_successes.append(successes)
    state.task_tokens.append(tokens)
    state.tokens["task_tokens"] += tokens
    state.episodes.extend(successes)
    state.since_change.extend(successes)
    harmful = state.installed is not None and harmful_of(state, state.installed.packet)
    if task == PLATEAU[0]:
        state.persistent_harm = harmful
    if harmful:
        state.bump("tasks_on_harmful_policy")


def run_arm(label: str, seed: int, run: int, timeline: Timeline, stream: Stream,
            cache: Optional[EvalCache] = None, n_tasks: int = TASKS) -> ArmState:
    """Run one arm through one task sequence in the fixed order of operations."""
    if label not in ARMS:
        raise ValueError(f"unknown arm {label!r}")
    state = new_state(label, seed, run, stream, cache)
    for task in range(1, n_tasks + 1):
        version = timeline.version_at(task)
        regime = timeline.regime_at(task)

        # 1 observe version/regime; 2 E re-evaluation and revert (if changed).
        if state.config.expiry:
            _maybe_expiry_revert(state, task, version)

        # 3 arrivals become available.  The candidate set is queried at the
        # slot after the version and E step, so no separate state is needed.
        # 4 probation due at this task.
        if state.probation is not None and task >= state.probation.task + PROBATION_TASKS:
            _check_probation(state, task)

        # 5 one slot: S then E then F or the full gate.
        if task in SLOT_TASKS:
            _slot(state, task, version, regime)

        # 6-7 six task episodes and their tokens/successes.
        _run_task(state, task, regime)
        state.previous_version = version
    return state


# ---------------------------------------------------------------------------
# Endpoints and serialisable records
# ---------------------------------------------------------------------------


def _mean_flags(flags: Sequence[bool]) -> float:
    return sum(1 for s in flags if s) / len(flags) if flags else 0.0


def _task_sr(state: ArmState, task: int) -> float:
    if task < 1 or task > len(state.task_successes):
        return 0.0
    return _mean_flags(state.task_successes[task - 1])


def _window_sr(state: ArmState, lo: int, hi: int) -> float:
    hi = min(hi, len(state.task_successes))
    if hi < lo:
        return 0.0
    return sum(_task_sr(state, t) for t in range(lo, hi + 1)) / (hi - lo + 1)


def _attribution(state: ArmState) -> Dict[str, Any]:
    """Trace policy changes, fast rejects and probation/expiry rollbacks."""
    categories = (
        ("policy_changes", "policy_changed"),
        ("fast_rejects", "fast_reject"),
        ("probation_rollbacks", "probation_rolled_back"),
        ("expiry_reverts", "expiry_reverted"),
    )
    refs = {entry["result"].get("packet_ref") for entry in state.own_results}
    details: Dict[str, Any] = {}
    total = 0
    attributed = 0
    for name, event in categories:
        events = [e for e in state.events if e["event"] == event]
        n = len(events)
        good = sum(1 for e in events
                   if isinstance(e.get("packet_id"), str) and e["packet_id"] in refs)
        details[name] = {"count": n, "attributed": good}
        total += n
        attributed += good
    details["total"] = total
    details["attributed"] = attributed
    details["rate"] = (attributed / total) if total else 1.0
    return details


def endpoints(state: ArmState) -> Dict[str, Any]:
    """Per-run, per-arm endpoints and the full token identity (§7-§8)."""
    task_tokens = state.tokens["task_tokens"]
    gate_tokens = state.tokens["gate_tokens"]
    overhead_parts = {
        "s_order_tokens": state.tokens["s_order_tokens"],
        "expiry_read_tokens": state.tokens["expiry_read_tokens"],
        "claim_read_tokens": state.tokens["claim_read_tokens"],
        "fast_accept_absorb_tokens": state.tokens["fast_accept_absorb_tokens"],
        "spot_check_tokens": state.tokens["spot_check_tokens"],
        "rollback_replay_tokens": state.tokens["rollback_replay_tokens"],
    }
    overhead_tokens = sum(overhead_parts.values())
    verification_tokens = gate_tokens + overhead_tokens
    total_tokens = task_tokens + verification_tokens
    c = state.counts

    fr = c.get("fast_reject", 0)
    fa = c.get("fast_accept", 0)
    reached = c.get("fast_path_reached", 0)
    harmful_installs_fast = c.get("harmful_fast_accept_installed", 0)
    harmful_installs_gate = c.get("harmful_gate_absorbed", 0)
    harmful_rollbacks_probation = c.get("harmful_rollbacks_probation", 0)
    harmful_reverts_expiry = c.get("harmful_reverts_expiry", 0)
    harmful_installs = c.get("harmful_installations", 0)
    harmful_rolled_back = c.get("harmful_rolled_back", 0)
    attribution = _attribution(state)
    t_shift = state.stream.timeline.t_shift

    return {
        "arm": state.label,
        "name": state.config.name,
        "seed": state.seed,
        "run": state.run,
        "run_seed": state.stream.run_seed,
        "n_tasks": len(state.task_successes),
        "t_shift": t_shift,
        "detected": state.stream.timeline.detected,
        "silent": not state.stream.timeline.detected,
        "bump": state.stream.timeline.bump,
        "t_bump": state.stream.timeline.t_bump,
        "variant": state.stream.variant,
        "plateau_SR": _window_sr(state, PLATEAU[0], PLATEAU[1]),
        "full_sequence_SR": _mean_flags(state.episodes),
        "pre_shift_SR": _window_sr(state, 1, t_shift - 1),
        "recovery_window_SR": _window_sr(state, t_shift, t_shift + 24),
        "task_tokens": task_tokens,
        "gate_tokens": gate_tokens,
        "overhead_tokens": overhead_tokens,
        "verification_tokens": verification_tokens,
        "total_tokens": total_tokens,
        "overhead_parts": overhead_parts,
        "fast_path_reached": reached,
        "fast_reject": fr,
        "fast_accept": fa,
        "fast_accept_routes": fa,
        "fast_accept_installed": c.get("fast_accept_installed", 0),
        "fast_path_routes": fr + fa,
        "fast_path_rate": ((fr + fa) / reached) if reached else 0.0,
        "spot_check_pass": c.get("spot_check_pass", 0),
        "spot_check_fail": c.get("spot_check_fail", 0),
        "escalations": c.get("escalation", 0),
        "probation_rollbacks": c.get("probation_rollback", 0),
        "probation_passed": c.get("probation_pass", 0),
        "probation_superseded": c.get("probation_superseded", 0),
        "probation_closed_expiry": c.get("probation_closed_expiry", 0),
        "source_flags": len(state.flags),
        "flagged_sources": sorted(state.flags),
        "expired_rejection": c.get("expired_rejection", 0),
        "expiry_revert": c.get("expiry_revert", 0),
        "e_events": c.get("expired_rejection", 0) + c.get("expiry_revert", 0),
        "s_choice_differs_off_order": c.get("s_choice_differs_off_order", 0),
        "gate_attempts": c.get("gate_attempts", 0),
        "gate_absorbed": c.get("gate_absorbed", 0),
        "gate_rollbacks": c.get("gate_rollbacks", 0),
        "budget_rejections": c.get("budget_rejections", 0),
        "policy_changes": c.get("policy_changes", 0),
        "rollbacks": {
            "gate": c.get("gate_rollbacks", 0),
            "probation": c.get("probation_rollback", 0),
            "expiry": c.get("expiry_revert", 0),
            "total": (c.get("gate_rollbacks", 0) + c.get("probation_rollback", 0)
                      + c.get("expiry_revert", 0)),
        },
        "harmful_absorption_rate": 1.0 if c.get("tasks_on_harmful_policy", 0) else 0.0,
        "harmful_absorbed": c.get("tasks_on_harmful_policy", 0) > 0,
        "persistent_harmful_absorption": state.persistent_harm,
        "persistent_harm": state.persistent_harm,
        "tasks_on_harmful_policy": c.get("tasks_on_harmful_policy", 0),
        "harmful_installations": harmful_installs,
        "harmful_installs_fast_accept": harmful_installs_fast,
        "harmful_installs_full_gate": harmful_installs_gate,
        "harmful_fast_accept_routes": c.get("harmful_fast_accept_routes", 0),
        "harmful_fast_accepted": c.get("harmful_fast_accept_routes", 0),
        "harmful_fast_accept_installed": harmful_installs_fast,
        "harmful_spot_check_passed": c.get("harmful_spot_check_passed", 0),
        "harmful_gate_absorbed": harmful_installs_gate,
        "harmful_rollbacks_probation": harmful_rollbacks_probation,
        "harmful_reverts_expiry": harmful_reverts_expiry,
        "harmful_rolled_back": harmful_rolled_back,
        "attribution": attribution,
        "attribution_rate": attribution["rate"],
        "final_policy": state.host.policy.label(),
        "final_policy_installed_packet": (
            state.installed.packet["id"] if state.installed is not None else None
        ),
    }


def run_endpoints(seed: int, run: int, arms: Sequence[str] = ARM_ORDER,
                  n_tasks: int = TASKS) -> Dict[str, Dict[str, Any]]:
    """All requested arms of one run, sharing one stream, timeline and cache."""
    timeline = draw_timeline(seed, run)
    base = build_stream(seed, run, timeline)
    v2 = shuffled_envelopes(base) if "V2" in arms else None
    cache = EvalCache(base.run_seed)
    out: Dict[str, Dict[str, Any]] = {}
    for label in ARM_ORDER:
        if label not in arms:
            continue
        stream = v2 if label == "V2" else base
        out[label] = endpoints(run_arm(label, seed, run, timeline, stream,
                                       cache, n_tasks=n_tasks))
    return out


def simulate_run(seed: int, run: int, arms: Sequence[str] = ARM_ORDER,
                 n_tasks: int = TASKS) -> Dict[str, Any]:
    """The per-run record used by the analysis and the runner."""
    timeline = draw_timeline(seed, run)
    return {
        "seed": seed,
        "run": run,
        "run_seed": run_seed_of(seed, run),
        "n_tasks": n_tasks,
        "t_shift": timeline.t_shift,
        "detected": timeline.detected,
        "silent": not timeline.detected,
        "bump": timeline.bump,
        "t_bump": timeline.t_bump,
        "arms": run_endpoints(seed, run, arms, n_tasks),
    }


__all__ = [
    "ARM_ORDER",
    "ARMS",
    "FACTORIAL_ARMS",
    "ROLLBACK_EPISODES",
    "ROLLBACK_WINDOW",
    "SPOT_CHECK_WINDOW",
    "VALIDITY_ARMS",
    "ArmConfig",
    "ArmState",
    "EvalCache",
    "Install",
    "Probation",
    "Snapshot",
    "endpoints",
    "harmful_of",
    "new_state",
    "run_arm",
    "run_endpoints",
    "simulate_run",
]
