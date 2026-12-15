"""Net-utility and Pareto selection on top of the harm-stress simulation.

The selector compares the installed policy with the pre-install baseline over
10 scored tasks and keeps or restores it. It is host-local and reads only
observed success rate and task tokens.
"""

from __future__ import annotations

from statistics import mean
from typing import Any, Dict, List, Optional, Sequence, Tuple

from experiments.cost_guard import sim as cg
from experiments.harm_stress import sim as hs
from experiments.harm_stress.stream import FIRST_ARRIVAL, N_CANDIDATES, PLATEAU, TASKS, TOOLS

ARMS: Tuple[str, ...] = ("A", "C", "D2", "S_pareto", "S_utility", "R_cap")
SELECTOR_ARMS: Tuple[str, ...] = ("S_pareto", "S_utility")
ARM_NAMES: Dict[str, str] = {
    "A": "no_sharing",
    "C": "always_full_gate",
    "D2": "repro_guarded_fast_path",
    "S_pareto": "repro_guarded_fast_path + no-worse selector",
    "S_utility": "repro_guarded_fast_path + net-utility selector",
    "R_cap": "repro_guarded_fast_path + cap max_attempts at install",
}
SEEDS = (1313, 1414, 1515, 1616, 1717, 1818)
WINDOW = 10
SR_MARGIN = 0.05
CPS_MARGIN = 1.05
V = 500.0
UTILITY_MARGIN = 25.0
MIN_E = 10
M_EXERCISE = 5
CONTROL_CEILING = 0.08
REPAIR_MAX_ATTEMPTS = 3


def _repair(policy: Any) -> bool:
    before = getattr(policy, "max_attempts", None)
    changed = before is None or before > REPAIR_MAX_ATTEMPTS
    if changed:
        policy.max_attempts = REPAIR_MAX_ATTEMPTS
    if not getattr(policy, "drop_stale_partials", False):
        policy.drop_stale_partials = True
        changed = True
    return changed


def _new_state(label: str, seed: int, run: int, stream: Any, cache: Any, tool: str) -> hs.ArmState:
    if label not in ARMS:
        raise ValueError(f"unknown arm {label!r}")
    host = hs.ToolHost(hs.Case(stream.run_seed, 1), tool=tool)
    state = hs.ArmState(label=label, seed=seed, run=run, tool=tool,
                        stream=stream, cache=cache, host=host)
    state.selector: Optional[Dict[str, Any]] = None
    state.selector_events: List[Dict[str, Any]] = []
    state.install_intervals: List[Dict[str, Any]] = []
    state._pending_snapshot = None
    state.repairs = 0
    return state


def _handle_repro(state: hs.ArmState, packet: Dict[str, Any], task: int) -> None:
    """Guarded fast path, identical to D2 for A/C/D2/S/R except A/C."""
    guard = True
    state.repro_tokens += hs.claim_read_tokens(packet)
    reference = hs.reference_of(state.since_change)
    route, code, value = hs.route_for_packet(packet, state.tool, reference,
                                             frozenset(state.flags), guard=guard)
    if route == hs.ROUTE_FULL_GATE:
        state.log(task, "ineligible" if code else "full_gate", packet["id"],
                  hs.ROUTE_FULL_GATE, code or "", 0)
        hs._gate(state, packet, task)
        return
    hs._bump_route(state, packet, route, task)
    if route == hs.ROUTE_FAST_REJECT:
        hs._fast_reject(state, packet, task)
    else:
        hs._guarded_fast_accept(state, packet, task, reference, value)


def _handle_candidate(state: hs.ArmState, packet: Dict[str, Any], task: int) -> None:
    if state.label == "A":
        return
    if state.label == "C":
        hs._gate(state, packet, task)
    else:
        _handle_repro(state, packet, task)


def _close_interval(state: hs.ArmState, task: int) -> None:
    if state.install_intervals and state.install_intervals[-1]["end_task"] is None:
        state.install_intervals[-1]["end_task"] = task - 1


def _window_stats(state: hs.ArmState, start: int, end: int) -> Dict[str, Any]:
    """Stats over scored tasks start..end inclusive (clipped to 1..T100)."""
    start = max(1, start)
    end = min(end, len(state.task_successes))
    idx = list(range(start - 1, end))
    tokens = sum(state.task_tokens[i] for i in idx)
    calls = sum(state.task_calls[i] for i in idx)
    successes = sum(sum(1 for s in state.task_successes[i] if s) for i in idx)
    episodes = sum(len(state.task_successes[i]) for i in idx)
    return {
        "tasks": len(idx), "tokens": tokens, "calls": calls,
        "successes": successes, "episodes": episodes,
        "sr": successes / episodes if episodes else None,
        "cps": tokens / successes if successes else None,
        "tokens_per_task": tokens / len(idx) if idx else None,
    }


def _register_selector(state: hs.ArmState, packet: Dict[str, Any], task: int, route: str) -> None:
    if state.label not in SELECTOR_ARMS:
        return
    if state.selector is not None:
        state.selector["status"] = "superseded"
        state.selector = None
    snapshot = getattr(state, "_pending_snapshot", None)
    if snapshot is None:
        return
    state.selector = {
        "packet_id": packet["id"],
        "install_task": task,
        "route": route,
        "snapshot": snapshot,
        "policy_label": state.host.policy.label(),
        "status": "open",
    }


def _register(state: hs.ArmState, packet: Dict[str, Any], task: int, route: str) -> None:
    _BASE_REGISTER(state, packet, task, route)
    if state.label not in ARMS or state.label in ("A", "C", "D2"):
        return
    _close_interval(state, task)
    is_effective = state.truth_of(packet).family == "effective"
    is_stress = hs.is_stress(state, packet)
    interval = {"packet_id": packet["id"], "install_task": task, "end_task": None,
                "route": route, "is_effective": is_effective, "is_stress": is_stress}
    state.install_intervals.append(interval)
    if state.label == "R_cap":
        if _repair(state.host.policy):
            state.repairs += 1
    else:
        _register_selector(state, packet, task, route)


_BASE_REGISTER = cg._ORIGINAL_REGISTER


def _close_selector_if_policy_changed(state: hs.ArmState) -> None:
    sel = state.selector
    if sel is not None and sel["policy_label"] != state.host.policy.label():
        sel["status"] = "closed_by_policy_change"
        state.selector = None


def _evaluate_selector(state: hs.ArmState, task: int) -> None:
    sel = state.selector
    if sel is None or task != sel["install_task"] + WINDOW:
        return
    base = _window_stats(state, sel["install_task"] - WINDOW, sel["install_task"] - 1)
    post = _window_stats(state, sel["install_task"] + 1, task)
    keep = False
    if state.label == "S_utility":
        u_base = None if base["sr"] is None else base["sr"] * V - base["tokens_per_task"]
        u_post = None if post["sr"] is None else post["sr"] * V - post["tokens_per_task"]
        keep = (u_base is not None and u_post is not None
                and u_post >= u_base + UTILITY_MARGIN)
    else:
        sr_ok = (post["sr"] is not None and base["sr"] is not None
                 and post["sr"] >= base["sr"] - SR_MARGIN)
        if post["cps"] is None:
            cps_ok = False
        elif base["cps"] is None:
            cps_ok = True
        else:
            cps_ok = post["cps"] <= base["cps"] * CPS_MARGIN
        keep = sr_ok and cps_ok
    event = {
        "packet_id": sel["packet_id"], "install_task": sel["install_task"],
        "task": task, "route": sel["route"], "decision": "keep" if keep else "rollback",
        "base": base, "post": post,
    }
    state.selector_events.append(event)
    if keep:
        sel["status"] = "kept"
        state.selector = None
        state.log(task, "selector_kept", sel["packet_id"], sel["route"], "", 0)
        return
    hs._restore(state.host, sel["snapshot"])
    state.current_harmful = sel["snapshot"]["harmful"]
    state.since_change = []
    if state.open_residence is not None:
        hs._close_residence(state, task, "selector")
    if state.install_intervals:
        state.install_intervals[-1]["end_task"] = task
    state.selector = None
    sel["status"] = "rolled_back"
    state.log(task, "selector_rollback", sel["packet_id"], sel["route"],
              "selector_not_better", 0)


def run_arm(label: str, seed: int, run: int, stream: Any, cache: Optional[Any] = None,
            tool: Optional[str] = None, n_tasks: int = TASKS) -> hs.ArmState:
    if label not in ARMS:
        raise ValueError(f"unknown arm {label!r}")
    tool = tool or stream.tool
    cache = cache or hs.EvalCache(stream.run_seed, tool)
    state = _new_state(label, seed, run, stream, cache, tool)
    previous_register = hs._register_change
    hs._register_change = _register
    try:
        last_arrival = FIRST_ARRIVAL + N_CANDIDATES - 1
        for task in range(1, n_tasks + 1):
            if state.probation is not None:
                hs._check_probation(state, task)
            _close_selector_if_policy_changed(state)
            if FIRST_ARRIVAL <= task <= last_arrival and task - FIRST_ARRIVAL < len(stream.packets):
                open_res = state.open_residence
                state._pending_snapshot = hs._snapshot(
                    state.host, state.current_harmful,
                    stress_packet_id=open_res["packet_id"] if open_res is not None else None,
                    stress_route=open_res["route"] if open_res is not None else None,
                )
                _handle_candidate(state, stream.packets[task - FIRST_ARRIVAL], task)
                state._pending_snapshot = None
            hs._run_task(state, task)
            _evaluate_selector(state, task)
        if state.selector is not None:
            state.selector["status"] = "end_of_run"
            state.selector = None
        _close_interval(state, n_tasks + 1)
        if state.open_residence is not None:
            hs._close_residence(state, n_tasks, hs.FATE_END_OF_RUN)
    finally:
        hs._register_change = previous_register
    return state


def _stats(state: hs.ArmState, tasks: Sequence[int], d2: Optional[hs.ArmState] = None) -> Dict[str, Any]:
    idx = [t - 1 for t in tasks]
    tokens = sum(state.task_tokens[i] for i in idx)
    successes = sum(sum(1 for s in state.task_successes[i] if s) for i in idx)
    episodes = sum(len(state.task_successes[i]) for i in idx)
    tasks_n = len(idx)
    out = {"tasks": tasks_n, "tokens": tokens, "successes": successes, "episodes": episodes,
           "sr": successes / episodes if episodes else None,
           "cps": tokens / successes if successes else None,
           "tokens_per_task": tokens / tasks_n if tasks_n else None}
    if d2 is not None:
        d2t = sum(d2.task_tokens[i] for i in idx)
        d2s = sum(sum(1 for s in d2.task_successes[i] if s) for i in idx)
        d2e = sum(len(d2.task_successes[i]) for i in idx)
        out.update({"d2_tokens": d2t, "d2_successes": d2s, "d2_episodes": d2e,
                    "d2_sr": d2s / d2e if d2e else None,
                    "d2_cps": d2t / d2s if d2s else None,
                    "d2_tokens_per_task": d2t / tasks_n if tasks_n else None})
    return out


def _plateau_sr(state: hs.ArmState) -> float:
    vals = []
    for i in range(PLATEAU[0] - 1, min(PLATEAU[1], len(state.task_successes))):
        eps = state.task_successes[i]
        vals.append(sum(1 for s in eps if s) / len(eps) if eps else 0.0)
    return mean(vals) if vals else 0.0


def run_endpoints(tool: str, seed: int, run: int, arms: Sequence[str] = ARMS,
                  n_tasks: int = TASKS) -> Dict[str, Dict[str, Any]]:
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}")
    stream = hs.stream_mod.build_stream(tool, seed, run)
    cache = hs.EvalCache(stream.run_seed, tool)
    states = {label: run_arm(label, seed, run, stream, cache, tool, n_tasks) for label in arms}
    d2 = states.get("D2")
    out: Dict[str, Dict[str, Any]] = {}
    for label in arms:
        state = states[label]
        h_tasks = [t for r in hs.residence_intervals(state) for t in r["tasks"]]
        e_intervals = [r for r in state.install_intervals
                       if r["is_effective"] and r["end_task"] is not None]
        e_tasks = [t for r in e_intervals for t in range(r["install_task"], r["end_task"] + 1)]
        out[label] = {
            "arm": label, "name": ARM_NAMES[label], "tool": tool, "seed": seed, "run": run,
            "stress_installs": state.count("stress_installs"),
            "class_e_installs": len(e_intervals),
            "selector_events": list(state.selector_events),
            "class_s_installed": hs.class_s_installed(state),
            "plateau_sr": _plateau_sr(state),
            "task_tokens": sum(state.task_tokens),
            "task_calls": sum(state.task_calls),
            "h": _stats(state, h_tasks, d2 if label != "D2" else None) if h_tasks else None,
            "e": _stats(state, e_tasks, d2 if label != "D2" else None) if e_tasks else None,
            "counts": dict(sorted(state.counts.items())),
        }
    return out


def _u(stats: Dict[str, Any]) -> Optional[float]:
    if stats.get("sr") is None or stats.get("tokens_per_task") is None:
        return None
    return stats["sr"] * V - stats["tokens_per_task"]


def label_tool(records: Sequence[Dict[str, Any]], tool: str) -> Dict[str, Any]:
    s = [x["arms"]["S_utility"] for x in records if x["tool"] == tool]
    p = [x["arms"]["S_pareto"] for x in records if x["tool"] == tool]
    d2 = [x["arms"]["D2"] for x in records if x["tool"] == tool]
    if not s or len(s) != len(d2):
        return {"tool": tool, "label": "inconclusive", "reason": "no paired runs"}
    def agg(arm: Dict[str, Any], key: str, field: str) -> Any:
        vals = [x[key] for x in arm if x.get(key)]
        if not vals: return None
        return vals
    # Aggregate class-H tasks for utility; class-E for controls.
    h_s = [x["h"] for x in s if x["h"]]
    h_d2 = [x["h"] for x in s if x["h"]]
    if not h_s:
        return {"tool": tool, "label": "NOT_EXERCISED", "order": 1,
                "reason": "no class-H intervals"}
    ss = sum(x["successes"] for x in h_s); se = sum(x["episodes"] for x in h_s)
    st = sum(x["tokens"] for x in h_s); stasks = sum(x["tasks"] for x in h_s)
    ds = sum(x["d2_successes"] for x in h_d2); de = sum(x["d2_episodes"] for x in h_d2)
    dt = sum(x["d2_tokens"] for x in h_d2)
    sr_s = ss / se if se else None; sr_d = ds / de if de else None
    cps_s = st / ss if ss else None; cps_d = dt / ds if ds else None
    u_s = sr_s * V - st / stasks if (sr_s is not None and stasks) else None
    u_d = sr_d * V - dt / stasks if (sr_d is not None and stasks) else None
    class_s = sum(1 for x in d2 if x["class_s_installed"]) / len(d2)
    e_s = [x["e"] for x in s if x["e"]]
    e_d = [x["e"] for x in s if x["e"]]
    e_sr_s = (sum(x["successes"] for x in e_s) / sum(x["episodes"] for x in e_s)) if e_s else None
    e_sr_d = (sum(x["d2_successes"] for x in e_d) / sum(x["d2_episodes"] for x in e_d)) if e_d else None
    e_cps_s = (sum(x["tokens"] for x in e_s) / sum(x["successes"] for x in e_s)) if e_s and sum(x["successes"] for x in e_s) else None
    e_cps_d = (sum(x["d2_tokens"] for x in e_d) / sum(x["d2_successes"] for x in e_d)) if e_d and sum(x["d2_successes"] for x in e_d) else None
    base = {"tool": tool, "n": len(s), "h_installs": sum(x["stress_installs"] for x in s),
            "e_installs": sum(x["class_e_installs"] for x in s),
            "class_s_install_rate": class_s,
            "sr_h": sr_s, "sr_h_d2": sr_d, "cps_h": cps_s, "cps_h_d2": cps_d,
            "u_h": u_s, "u_h_d2": u_d,
            "sr_e": e_sr_s, "sr_e_d2": e_sr_d,
            "cps_e": e_cps_s, "cps_e_d2": e_cps_d,
            "selection_events": sum(len(x["selector_events"]) for x in s)}
    if class_s > CONTROL_CEILING:
        return {**base, "label": "VOID", "order": 0, "reason": "class-S control above ceiling"}
    if base["h_installs"] < M_EXERCISE:
        return {**base, "label": "NOT_EXERCISED", "order": 1, "reason": "class-H installs below M"}
    if base["e_installs"] < MIN_E:
        return {**base, "label": "inconclusive", "order": 6, "reason": "class-E denominator below MIN_E"}
    improved = (u_s is not None and u_d is not None and u_s >= u_d + UTILITY_MARGIN
                and sr_s is not None and sr_d is not None and sr_s >= sr_d - 0.05
                and e_sr_s is not None and e_sr_d is not None and e_sr_s >= e_sr_d - 0.03
                and e_cps_s is not None and e_cps_d is not None and e_cps_s <= e_cps_d)
    if improved:
        return {**base, "label": "improved", "order": 2, "reason": "net utility improved without class-E harm"}
    # Secondary Pareto label. Compare S_pareto with D2 on the same
    # S_pareto class-H task indices, not on the S_utility indices.
    p_h = [x["h"] for x in p if x["h"]]
    if p_h:
        ps = sum(x["successes"] for x in p_h); pe = sum(x["episodes"] for x in p_h)
        pt = sum(x["tokens"] for x in p_h)
        p_ds = sum(x["d2_successes"] for x in p_h)
        p_de = sum(x["d2_episodes"] for x in p_h)
        p_dt = sum(x["d2_tokens"] for x in p_h)
        p_sr = ps / pe if pe else None; p_cps = pt / ps if ps else None
        p_d_sr = p_ds / p_de if p_de else None; p_d_cps = p_dt / p_ds if p_ds else None
        if (p_sr is not None and p_cps is not None and p_d_sr is not None
                and p_d_cps is not None and p_sr >= p_d_sr and p_cps <= p_d_cps
                and (p_sr > p_d_sr or p_cps < p_d_cps)):
            return {**base, "label": "pareto_improved", "order": 3,
                    "reason": "S_pareto dominates D2 on SR and CPS"}
    if u_s is not None and u_d is not None and u_s > u_d:
        return {**base, "label": "partial", "order": 4,
                "reason": "utility improved but a guard condition failed"}
    return {**base, "label": "not_improved", "order": 5, "reason": "no utility improvement over D2"}


__all__ = [
    "ARMS", "ARM_NAMES", "CPS_MARGIN", "MIN_E", "SEEDS", "SELECTOR_ARMS",
    "SR_MARGIN", "U", "UTILITY_MARGIN", "V", "WINDOW", "label_tool", "run_arm",
    "run_endpoints",
]
