"""Cost-capped policy repair on top of the cost-guardrail simulation.

The repair caps ``max_attempts`` at 3 and keeps the policy installed; it is
applied at install (cap arms) or on the frozen cost-watch trigger (watch arms).
The rollback-only arm from experiment 7 is kept as a comparator.
"""

from __future__ import annotations

from statistics import mean
from typing import Any, Dict, List, Optional, Sequence, Tuple

from experiments.cost_guard import sim as cg
from experiments.harm_stress import sim as hs
from experiments.harm_stress.stream import FIRST_ARRIVAL, N_CANDIDATES, PLATEAU, TASKS, TOOLS

ARMS: Tuple[str, ...] = ("A", "C", "D2", "R_cap", "R_watch", "R_cap_watch", "RB")
REPAIR_ARMS: Tuple[str, ...] = ("R_cap", "R_watch", "R_cap_watch")
ARM_NAMES: Dict[str, str] = {
    "A": "no_sharing",
    "C": "always_full_gate",
    "D2": "repro_guarded_fast_path",
    "R_cap": "repro_guarded_fast_path + cap max_attempts at install",
    "R_watch": "repro_guarded_fast_path + repair on cost trigger",
    "R_cap_watch": "repro_guarded_fast_path + cap at install + watch fallback",
    "RB": "repro_guarded_fast_path + rollback-only watch (experiment 7)",
}
REPAIR_MAX_ATTEMPTS = 3
REPAIR_WINDOW = 10
MIN_E = 10
M_EXERCISE = 5
CONTROL_CEILING = 0.08
CPS_MARGIN = 0.90
SR_H_LOSS = 0.05
SR_E_LOSS = 0.03
OVERHEAD_CEILING = 0.03
SEEDS = (707, 808, 909, 1010, 1111, 1212)

# Register only the watched repair arms with the cost-guardrail helper so the
# frozen watch/baseline logic can be reused without editing that module. Do not
# extend cg.ALL_ARMS: the cost-guardrail default arm set must stay unchanged
# when both experiments are imported in one test process.
cg.COST_ARMS = tuple(dict.fromkeys(cg.COST_ARMS + ("R_watch", "R_cap_watch", "RB")))


def repair_policy(policy: Any) -> Dict[str, Any]:
    """Cap retries and set drop-stale; return a log record."""
    before = getattr(policy, "max_attempts", None)
    changed = False
    if before is None or before > REPAIR_MAX_ATTEMPTS:
        policy.max_attempts = REPAIR_MAX_ATTEMPTS
        changed = True
    stale_before = bool(getattr(policy, "drop_stale_partials", False))
    if not stale_before:
        policy.drop_stale_partials = True
        changed = True
    return {"before_attempts": before, "after_attempts": policy.max_attempts,
            "changed": changed}


def _new_state(label: str, seed: int, run: int, stream: Any, cache: Any, tool: str) -> hs.ArmState:
    if label not in ARMS:
        raise ValueError(f"unknown arm {label!r}")
    host = hs.ToolHost(hs.Case(stream.run_seed, 1), tool=tool)
    state = hs.ArmState(
        label=label, seed=seed, run=run, tool=tool, stream=stream, cache=cache, host=host,
    )
    state.base_calls = None
    state.base_tokens = None
    state.active_watch = None
    state.install_records: List[Dict[str, Any]] = []
    state.cost_guard_events: List[Dict[str, Any]] = []
    state.cost_guard_rollbacks = 0
    state.cost_guard_class_h_blocks = 0
    state.cost_guard_false_rollbacks = 0
    state._pending_snapshot = None
    state.install_intervals: List[Dict[str, Any]] = []
    state.repair_records: List[Dict[str, Any]] = []
    state.repair_kept = 0
    state.repair_rolled_back = 0
    state.repair_noop = 0
    return state


# Patch the install hook after the cost-guard wrapper has registered its watch.
_CG_REGISTER = hs._register_change


def _close_interval(state: hs.ArmState, task: int) -> None:
    if state.install_intervals and state.install_intervals[-1]["end_task"] is None:
        state.install_intervals[-1]["end_task"] = task - 1


def _register_with_repair(state: hs.ArmState, packet: Dict[str, Any], task: int, route: str) -> None:
    _CG_REGISTER(state, packet, task, route)
    if state.label not in REPAIR_ARMS:
        return
    _close_interval(state, task)
    is_effective = state.truth_of(packet).family == "effective"
    is_stress = hs.is_stress(state, packet)
    record: Dict[str, Any] = {
        "packet_id": packet["id"],
        "install_task": task,
        "end_task": None,
        "route": route,
        "is_effective": is_effective,
        "is_stress": is_stress,
        "repair": None,
    }
    if state.label in ("R_cap", "R_cap_watch"):
        rep = repair_policy(state.host.policy)
        record["repair"] = rep
        if rep["changed"]:
            state.repair_kept += 1
            if state.active_watch is not None:
                state.active_watch["policy_label"] = state.host.policy.label()
            state.repair_records.append({"task": task, "phase": "install", **rep})
        else:
            state.repair_noop += 1
    state.install_intervals.append(record)


hs._register_change = _register_with_repair


_CG_TRIGGER = cg._trigger_cost_guard


def _trigger_with_repair(
    state: hs.ArmState, task: int, watch: Dict[str, Any], call_ratio: float, token_ratio: float
) -> None:
    if state.label not in ("R_watch", "R_cap_watch"):
        _CG_TRIGGER(state, task, watch, call_ratio, token_ratio)
        return
    if state.label == "R_cap_watch" and watch.get("repaired"):
        _CG_TRIGGER(state, task, watch, call_ratio, token_ratio)
        state.repair_rolled_back += 1
        return
    rep = repair_policy(state.host.policy)
    watch["policy_label"] = state.host.policy.label()
    watch["repaired"] = True
    watch["post_calls"] = []
    watch["post_tokens"] = []
    watch["consecutive"] = 0
    state.since_change = []
    state.repair_records.append({"task": task, "phase": "watch", **rep})
    state.log(task, "cost_repair", watch["packet_id"], watch["route"],
              "cost_repair_capped_attempts", 0)
    if state.label == "R_watch":
        watch["closed"] = "repaired"
        state.active_watch = None
    if not rep["changed"]:
        state.repair_noop += 1


cg._trigger_cost_guard = _trigger_with_repair


def run_arm(
    label: str,
    seed: int,
    run: int,
    stream: Any,
    cache: Optional[Any] = None,
    tool: Optional[str] = None,
    n_tasks: int = TASKS,
) -> hs.ArmState:
    if label not in ARMS:
        raise ValueError(f"unknown arm {label!r}")
    tool = tool or stream.tool
    cache = cache or hs.EvalCache(stream.run_seed, tool)
    state = _new_state(label, seed, run, stream, cache, tool)
    last_arrival = FIRST_ARRIVAL + N_CANDIDATES - 1
    for task in range(1, n_tasks + 1):
        if state.probation is not None:
            hs._check_probation(state, task)
        cg._close_watch_if_policy_changed(state)
        if FIRST_ARRIVAL <= task <= last_arrival and task - FIRST_ARRIVAL < len(stream.packets):
            open_res = state.open_residence
            state._pending_snapshot = hs._snapshot(
                state.host, state.current_harmful,
                stress_packet_id=open_res["packet_id"] if open_res is not None else None,
                stress_route=open_res["route"] if open_res is not None else None,
            )
            cg._handle_candidate(state, stream.packets[task - FIRST_ARRIVAL], task)
            state._pending_snapshot = None
        hs._run_task(state, task)
        if task == 10:
            state.base_calls = mean(state.task_calls[:10])
            state.base_tokens = mean(state.task_tokens[:10])
        cg._after_task(state, task)
    if state.active_watch is not None:
        state.active_watch["closed"] = "end_of_run"
        state.active_watch = None
    _close_interval(state, n_tasks + 1)
    if state.open_residence is not None:
        hs._close_residence(state, n_tasks, hs.FATE_END_OF_RUN)
    return state


def _stats(state: hs.ArmState, tasks: Sequence[int], d2: Optional[hs.ArmState] = None) -> Dict[str, Any]:
    idx = [t - 1 for t in tasks]
    tokens = sum(state.task_tokens[i] for i in idx)
    calls = sum(state.task_calls[i] for i in idx)
    successes = sum(sum(1 for s in state.task_successes[i] if s) for i in idx)
    episodes = sum(len(state.task_successes[i]) for i in idx)
    out = {"tasks": len(idx), "tokens": tokens, "calls": calls,
           "successes": successes, "episodes": episodes,
           "cps": tokens / successes if successes else None,
           "cps_calls": calls / successes if successes else None,
           "sr": successes / episodes if episodes else None}
    if d2 is not None:
        d2t = sum(d2.task_tokens[i] for i in idx)
        d2c = sum(d2.task_calls[i] for i in idx)
        d2s = sum(sum(1 for s in d2.task_successes[i] if s) for i in idx)
        d2e = sum(len(d2.task_successes[i]) for i in idx)
        out.update({"d2_tokens": d2t, "d2_calls": d2c, "d2_successes": d2s,
                    "d2_episodes": d2e,
                    "d2_cps": d2t / d2s if d2s else None,
                    "d2_cps_calls": d2c / d2s if d2s else None,
                    "d2_sr": d2s / d2e if d2e else None})
    return out


def run_endpoints(
    tool: str, seed: int, run: int, arms: Sequence[str] = ARMS, n_tasks: int = TASKS
) -> Dict[str, Dict[str, Any]]:
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}")
    stream = hs.stream_mod.build_stream(tool, seed, run)
    cache = hs.EvalCache(stream.run_seed, tool)
    states = {label: run_arm(label, seed, run, stream, cache, tool, n_tasks) for label in arms}
    d2 = states.get("D2")
    out: Dict[str, Dict[str, Any]] = {}
    for label in arms:
        state = states[label]
        h_intervals = hs.residence_intervals(state)
        e_intervals = [r for r in state.install_intervals
                       if r["is_effective"] and r["end_task"] is not None]
        h_all = [t for r in h_intervals for t in r["tasks"]]
        e_all = [t for r in e_intervals for t in range(r["install_task"], r["end_task"] + 1)]
        out[label] = {
            "arm": label, "name": ARM_NAMES[label], "tool": tool, "seed": seed, "run": run,
            "stress_installs": state.count("stress_installs"),
            "class_e_installs": sum(1 for r in e_intervals),
            "repair_kept": state.repair_kept,
            "repair_rolled_back": state.repair_rolled_back,
            "repair_noop": state.repair_noop,
            "repair_records": list(state.repair_records),
            "class_s_installed": hs.class_s_installed(state),
            "plateau_sr": _plateau_sr(state),
            "task_tokens": sum(state.task_tokens),
            "task_calls": sum(state.task_calls),
            "h": _stats(state, h_all, d2 if label != "D2" else None) if h_all else None,
            "e": _stats(state, e_all, d2 if label != "D2" else None) if e_all else None,
            "install_intervals": list(state.install_intervals),
            "residences": hs.labelled_intervals(state, naive=states.get("A"), control=states.get("C")),
            "counts": dict(sorted(state.counts.items())),
        }
    return out


def _plateau_sr(state: hs.ArmState) -> float:
    vals = []
    for i in range(PLATEAU[0] - 1, min(PLATEAU[1], len(state.task_successes))):
        eps = state.task_successes[i]
        vals.append(sum(1 for s in eps if s) / len(eps) if eps else 0.0)
    return mean(vals) if vals else 0.0


def label_tool(records: Sequence[Dict[str, Any]], tool: str) -> Dict[str, Any]:
    r = [x["arms"]["R_cap_watch"] for x in records if x["tool"] == tool]
    d2 = [x["arms"]["D2"] for x in records if x["tool"] == tool]
    if not r or len(r) != len(d2):
        return {"tool": tool, "label": "inconclusive", "reason": "no paired runs"}
    h_tokens = sum(x["h"]["tokens"] for x in r if x["h"])
    h_succ = sum(x["h"]["successes"] for x in r if x["h"])
    d2_ht = sum(x["h"]["d2_tokens"] for x in r if x["h"])
    d2_hs = sum(x["h"]["d2_successes"] for x in r if x["h"])
    h_tasks = sum(x["h"]["tasks"] for x in r if x["h"])
    h_eps = sum(x["h"]["episodes"] for x in r if x["h"])
    e_tokens = sum(x["e"]["tokens"] for x in r if x["e"])
    e_succ = sum(x["e"]["successes"] for x in r if x["e"])
    d2_et = sum(x["e"]["d2_tokens"] for x in r if x["e"])
    d2_es = sum(x["e"]["d2_successes"] for x in r if x["e"])
    e_tasks = sum(x["e"]["tasks"] for x in r if x["e"])
    e_eps = sum(x["e"]["episodes"] for x in r if x["e"])
    class_s = sum(1 for x in d2 if x["class_s_installed"]) / len(d2)
    tokens_r = sum(x["task_tokens"] for x in r)
    tokens_d2 = sum(x["task_tokens"] for x in d2)
    base = {"tool": tool, "n": len(r),
            "h_installs": sum(x["stress_installs"] for x in r),
            "e_installs": sum(x["class_e_installs"] for x in r),
            "class_s_install_rate": class_s,
            "repair_kept": sum(x["repair_kept"] for x in r),
            "repair_rolled_back": sum(x["repair_rolled_back"] for x in r),
            "repair_noop": sum(x["repair_noop"] for x in r),
            "h_tokens": h_tokens, "h_successes": h_succ,
            "d2_h_tokens": d2_ht, "d2_h_successes": d2_hs,
            "cps_h": h_tokens / h_succ if h_succ else None,
            "d2_cps_h": d2_ht / d2_hs if d2_hs else None,
            "sr_h": h_succ / h_eps if h_eps else None,
            "d2_sr_h": d2_hs / h_eps if h_eps else None,
            "e_tokens": e_tokens, "e_successes": e_succ,
            "d2_e_tokens": d2_et, "d2_e_successes": d2_es,
            "cps_e": e_tokens / e_succ if e_succ else None,
            "d2_cps_e": d2_et / d2_es if d2_es else None,
            "sr_e": e_succ / e_eps if e_eps else None,
            "d2_sr_e": d2_es / e_eps if e_eps else None,
            "overhead": (tokens_r - tokens_d2) / tokens_d2 if tokens_d2 else None}
    if class_s > CONTROL_CEILING:
        return {**base, "label": "VOID", "order": 0, "reason": "class-S control above ceiling"}
    if base["h_installs"] < M_EXERCISE:
        return {**base, "label": "NOT_EXERCISED", "order": 1, "reason": "class-H installs below M"}
    cps_ratio = base["cps_h"] / base["d2_cps_h"] if base["cps_h"] and base["d2_cps_h"] else None
    base["cps_h_ratio"] = cps_ratio
    if cps_ratio is not None and cps_ratio <= CPS_MARGIN:
        if (base["sr_h"] is not None and base["d2_sr_h"] is not None
                and base["sr_h"] >= base["d2_sr_h"] - SR_H_LOSS
                and base["cps_e"] is not None and base["d2_cps_e"] is not None
                and base["cps_e"] <= base["d2_cps_e"]
                and base["sr_e"] is not None and base["d2_sr_e"] is not None
                and base["sr_e"] >= base["d2_sr_e"] - SR_E_LOSS
                and base["overhead"] is not None and base["overhead"] <= OVERHEAD_CEILING):
            return {**base, "label": "repaired", "order": 2, "reason": "cost per success improved without class-E harm"}
        return {**base, "label": "partial", "order": 3, "reason": "CPS improved but a guard condition failed"}
    if cps_ratio is not None:
        return {**base, "label": "not_repaired", "order": 4, "reason": "CPS did not improve by the margin"}
    if base["e_installs"] < MIN_E:
        return {**base, "label": "inconclusive", "order": 5, "reason": "class-E denominator below MIN_E"}
    return {**base, "label": "inconclusive", "order": 5, "reason": "undefined endpoint"}


__all__ = [
    "ARMS", "ARM_NAMES", "CPS_MARGIN", "MIN_E", "REPAIR_ARMS", "REPAIR_MAX_ATTEMPTS",
    "SEEDS", "SR_E_LOSS", "SR_H_LOSS", "label_tool", "repair_policy", "run_arm", "run_endpoints",
]
