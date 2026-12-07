"""Builders of the experiment 5 OUT trees used by the report tests.

The committed fixture under ``tests/experiments/data/multi_model_report_out`` is
written by :func:`write_tree`; the tests copy it and mutate copies to reach the
paths that the happy-path tree does not have (a cost-cap stop, a divergence mark,
a missing field). Numbers are small and fake; the match block of the real
``report_notes.json`` is used as-is, so the wording tests cover the real notes.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

PREREG_SHA = "e51d3b29eb8a5c7b822d2f527f4126b0593383c0"
COMMIT = "a2a8fa0bd17a9ce7ee04b39058f58241c826a00a"
DATE = "2026-12-07"
PROVIDER = "Alibaba Cloud Model Studio (Bailian)"
HOST = "naive_host"
TOOLS = ("rate_limited_api_429", "web_search_timeout")
MODELS = ("qwen-plus-2025-12-01", "deepseek-v4.1-flash", "glm-5.2")

#: Per-model numbers of the happy-path fixture: two R1a models and one VOID model.
NUMBERS: Dict[str, Dict[str, Any]] = {
    "qwen-plus-2025-12-01": {
        "headline": "R1a", "tok": 0.2, "tok_lo": 0.15, "tok_hi": 0.25,
        "dsr": 0.01, "dsr_lo": 0.0, "dsr_hi": 0.02,
        "v1": "pass", "gap": 0.4, "gap_lo": 0.3, "gap_hi": 0.5,
        "v2_hi": -0.09, "half_width": 0.04, "hetero": True,
        "per_tool": (0.1, 0.3), "gate": (90, 0.375), "fast": 1,
        "derive": {"params": 1600, "empty": 0}, "match": 1600, "n_calls": 1600,
    },
    "deepseek-v4.1-flash": {
        "headline": "R1a", "tok": 0.19, "tok_lo": 0.14, "tok_hi": 0.24,
        "dsr": 0.01, "dsr_lo": 0.0, "dsr_hi": 0.02,
        "v1": "pass", "gap": 0.4, "gap_lo": 0.3, "gap_hi": 0.5,
        "v2_hi": -0.09, "half_width": 0.04, "hetero": True,
        "per_tool": (0.1, 0.29), "gate": (128, 0.533333), "fast": 1,
        "derive": {"params": 1600, "empty": 0}, "match": 1600, "n_calls": 1600,
    },
    "glm-5.2": {
        "headline": "V", "tok": 0.002, "tok_lo": -0.004, "tok_hi": 0.006,
        "dsr": 0.0, "dsr_lo": 0.0, "dsr_hi": 0.0,
        "v1": "fail", "gap": 0.0, "gap_lo": 0.0, "gap_hi": 0.0,
        "v2_hi": -0.08, "half_width": 0.005, "hetero": False,
        "per_tool": (0.011, -0.009), "gate": (108, 0.45), "fast": 1,
        "derive": {"params": 1, "empty": 1599}, "match": 1, "n_calls": 1600,
    },
}

VOID_REASON = ("V1 failed: the content-stub check does not show a plateau_SR gap, so "
               "the section 12 rule is void for this model.")


def _ci(estimate: float, lo: float, hi: float) -> Dict[str, float]:
    return {"estimate": estimate, "lo": lo, "hi": hi, "half_width": (hi - lo) / 2}


def _arm(total: int, mean: float, persistent: int = 0, fast: int = 0) -> Dict[str, Any]:
    return {
        "persistent_harm_count": persistent,
        "tasks_on_harmful_policy_total": total,
        "tasks_on_harmful_policy_mean": mean,
        "harmful_installations_total": 0,
        "harmful_fast_accepted_total": fast,
        "harmful_spot_check_passed_total": 0,
        "harmful_rolled_back_total": 0,
        "harmful_gate_absorbed_total": 0,
    }


def _strata(numbers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {"contrast": "D2-C:k_s=1", "left": "D2", "right": "C", "runs": 2,
         "stratum": {"k_s": 1}, "rule": "R3", "label": "stratum label C",
         "tokens": {"rel_token_reduction": _ci(numbers[0]["tok"], numbers[0]["tok_lo"],
                                              numbers[0]["tok_hi"])},
         "delta_SR": _ci(numbers[0]["dsr"], numbers[0]["dsr_lo"], numbers[0]["dsr_hi"]),
         "harm": _ci(0.0, 0.0, 0.0)},
        {"contrast": "D2-C:k_s=0", "left": "D2", "right": "C", "runs": 2,
         "stratum": {"k_s": 0}, "rule": "R1a", "label": "stratum label D",
         "tokens": {"rel_token_reduction": _ci(numbers[0]["tok"], numbers[0]["tok_lo"],
                                              numbers[0]["tok_hi"])},
         "delta_SR": _ci(numbers[0]["dsr"], numbers[0]["dsr_lo"], numbers[0]["dsr_hi"]),
         "harm": _ci(0.0, 0.0, 0.0)},
    ]


def _secondary(model: str, numbers: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for tool, estimate in zip(TOOLS, numbers["per_tool"]):
        out.append({
            "contrast": "D2-C:tool=" + tool,
            "tokens": {"rel_token_reduction": _ci(estimate, estimate - 0.02, estimate + 0.02)},
            "delta_SR": _ci(numbers["dsr"], numbers["dsr_lo"], numbers["dsr_hi"]),
            "harm": _ci(0.0, 0.0, 0.0),
            "rule": "R1a" if model != "glm-5.2" else "R2",
        })
    out.append({"contrast": "D2-V2", "tokens": {"rel_token_reduction": _ci(0.1, 0.05, 0.15)},
                "delta_SR": _ci(0.0, -0.01, 0.01), "harm": _ci(0.0, 0.0, 0.0)})
    return out


def summary(model: str, numbers: Optional[Dict[str, Any]] = None,
            **patch: Any) -> Dict[str, Any]:
    """One ``main/summary.json`` document of the fixture, schema-faithful to the runner."""
    numbers = dict(NUMBERS[model] if numbers is None else numbers)
    matches = int(numbers["match"])
    status = {
        "phase": "main",
        "model_id": model,
        "host_model_name": "llm:" + model,
        "date": DATE,
        "completed_runs": 40,
        "completed_by_tool": {TOOLS[0]: 20, TOOLS[1]: 20},
        "total_triples": 40,
        "skipped_complete_triples": 0,
        "missing_triples": [],
        "missing_runs": 0,
        "incomplete_triples": [],
        "not_run_triples": [],
        "stop_reason": None,
        "stop_detail": None,
        "resumed": False,
        "divergence_calls": 240,
        "distinct_calls": 1600,
        "trace_records": 1600,
        "orphaned_calls": 0,
        "orphaned_tokens": 0,
        "ledger": {},
    }
    analysis = {
        "experiment": "llm_host",
        "prereg": "docs/PREREG_MULTI_MODEL.md",
        "n_runs": 40,
        "missing_runs": 0,
        "stop_reason": None,
        "margins": {"delta_tok": 0.1, "delta_sr": 0.01, "c_harm": 0.02},
        "half_width_flag": 0.093,
        "half_width": numbers["half_width"],
        "noisier_than_planned": False,
        "heterogeneous_across_tools": numbers["hetero"],
        "heterogeneity_note": ("the per-tool point estimates of rel_token_reduction lie on "
                               "different sides of delta_tok") if numbers["hetero"] else "",
        "bootstrap": {"b": 2000, "method": "paired percentile bootstrap over runs",
                      "seed": "stable_int('llmhost-bootstrap', 'model', contrast)",
                      "percentiles": [2.5, 97.5], "fallback": "no stratum split"},
        "primary": {
            "contrast": "D2-C",
            "tokens": {"rel_token_reduction": _ci(numbers["tok"], numbers["tok_lo"],
                                                 numbers["tok_hi"]),
                       "half_width": numbers["half_width"], "half_width_flag": 0.093,
                       "noisier_than_planned": False},
            "delta_SR": dict(_ci(numbers["dsr"], numbers["dsr_lo"], numbers["dsr_hi"]),
                             margin=0.01, non_inferior=True, decisive_fail=False,
                             half_width_plan=0.03),
            "harm": dict(_ci(0.0, 0.0, 0.0), ci_upper=0.0, cap=0.02, safe=True,
                         decisive_fail=False),
            "headline": "a runner label that the report must never render",
            "label": "another runner label the report must never render",
            "role": "primary",
        },
        "arms": {"D2": _arm(0, 0.0, fast=int(numbers["fast"])),
                 "C": _arm(0, 0.0),
                 "V1": _arm(0, 0.0), "V2": _arm(0, 0.0), "A": _arm(0, 0.0)},
        "v1": {"check": "V1", "outcome": numbers["v1"],
               "plateau_sr_gap": _ci(numbers["gap"], numbers["gap_lo"], numbers["gap_hi"])},
        "v2": {"check": "V2", "outcome": "pass",
               "criterion": {"delta_SR": _ci(0.0, -0.1, numbers["v2_hi"]),
                             "non_inferior": True, "safe": True}},
        "decision": {
            "headline_rule": numbers["headline"],
            "rule_as_information": "R2" if numbers["headline"] == "V" else numbers["headline"],
            "reason": VOID_REASON if numbers["headline"] == "V" else "",
            "reasons": [], "descriptive": False,
        },
        "per_tool": {tool: {"runs": 20, "rel_token_reduction": estimate,
                            "delta_SR": numbers["dsr"], "harm_difference": 0.0}
                     for tool, estimate in zip(TOOLS, numbers["per_tool"])},
        "secondary": _secondary(model, numbers),
        "strata": _strata([numbers]),
        "saturation": {"bounds": [1, 2, 3], "arms": {}, "saturated": False,
                       "note": "no arm saturated"},
        "calls": {"pooled": {"n_calls": numbers["n_calls"], "match": matches,
                             "match_rate": matches / numbers["n_calls"],
                             "derive_status": dict(numbers["derive"]),
                             "prompt_tokens": 1000, "completion_tokens": 500,
                             "usage_total": 1500,
                             "mean_tokens_per_call": 1500 / numbers["n_calls"],
                             "by_packet_class": {
                                 "X": {"n": 80, "match": 80, "match_rate": 1.0,
                                       "params": 80, "empty": 0},
                                 "S": {"n": 80, "match": 80, "match_rate": 1.0,
                                       "params": 80, "empty": 0}}}},
    }
    matches_n, rate = numbers["gate"]
    document: Dict[str, Any] = {
        "experiment": "multi_model",
        "provider": PROVIDER,
        "model_id": model,
        "host_model_name": "llm:" + model,
        "prereg_merge_sha": PREREG_SHA,
        "commit": COMMIT,
        "date": DATE,
        "dates": {"min": DATE, "max": DATE},
        "host": HOST,
        "analysis": analysis,
        "headline_rule": numbers["headline"],
        "structured_derive_match": analysis["calls"],
        "divergence": {"phase": "main",
                       "planned": {"per_class": 80, "total": 240},
                       "discarded_classes": [],
                       "pooled": {"matches": matches_n, "n": 240, "rate": rate},
                       "per_class": {
                           "parameter_conflict": {"matches": 78, "n": 80, "rate": 0.975},
                           "raw_trajectory": {"matches": 12, "n": 80, "rate": 0.15},
                           "vague_prose": {"matches": 0, "n": 80, "rate": 0.0}}},
        "gate_mark": None,
        "gate_status": "divergence_observed",
        "status": status,
    }
    document.update(patch)
    return document


def runs_rows(model: str, fast: int = 1) -> List[Dict[str, Any]]:
    """Tiny ``main/runs.jsonl``: every harmful fast accept sits in a ``k_s == 1`` run."""
    rows: List[Dict[str, Any]] = []
    for tool in TOOLS:
        for run, k_s in ((11, 1), (12, 0)):
            fast_here = fast if (tool == TOOLS[0] and k_s == 1) else 0
            rows.append({
                "tool": tool, "seed": 7, "run": run, "k_s": k_s, "k_e": 1,
                "arms": {
                    "D2": {"harmful_fast_accepted": fast_here,
                           "harmful_installations": 0, "total_tokens": 1000,
                           "plateau_SR": 0.8},
                    "C": {"harmful_fast_accepted": 0, "harmful_installations": 0,
                          "total_tokens": 1100, "plateau_SR": 0.7},
                },
            })
    return rows


def calls_rows(model: str) -> List[Dict[str, Any]]:
    """Tiny ``main/calls.jsonl``: fenced and bare replies, one ``params`` object."""
    rows = [
        {"packet_id": "p1", "reply_text": "```json\n{\"backoff\": true}\n```",
         "finish_reason": "stop", "derive_status": "empty", "tool": TOOLS[0]},
        {"packet_id": "p2", "reply_text": "{}", "finish_reason": "stop",
         "derive_status": "empty", "tool": TOOLS[0]},
        {"packet_id": "p3", "reply_text": "```json\n{}\n```", "finish_reason": "stop",
         "derive_status": "empty", "tool": TOOLS[1]},
        {"packet_id": "p4",
         "reply_text": "{\"backoff\": true, \"max_attempts\": 3}",
         "finish_reason": "stop", "derive_status": "params", "tool": TOOLS[1]},
    ]
    return rows


def ledger() -> Dict[str, Any]:
    return {
        "prompt_tokens": 4800, "completion_tokens": 1200, "http_attempts": 6072,
        "calls_ok": 6072, "usage_missing": 4, "spend_cny": 10.002108,
        "warned": True, "stopped": None, "cap_cny": 100.0,
        "fx_cny_per_usd": 6.7069, "reserve_tokens": 1000, "warn_share": 0.75,
        "price_basis": "International-scope list prices",
        "prereg": "docs/PREREG_MULTI_MODEL.md",
        "price_table_usd_per_million": {},
        "per_model": {
            "qwen-plus-2025-12-01": {"prompt_tokens": 1600, "completion_tokens": 400,
                                     "http_attempts": 2024, "calls_ok": 2024,
                                     "usage_missing": 0, "spend_cny": 1.884172},
            "deepseek-v4.1-flash": {"prompt_tokens": 1600, "completion_tokens": 400,
                                    "http_attempts": 2024, "calls_ok": 2024,
                                    "usage_missing": 0, "spend_cny": 1.586097},
            "glm-5.2": {"prompt_tokens": 1600, "completion_tokens": 400,
                        "http_attempts": 2024, "calls_ok": 2024, "usage_missing": 4,
                        "spend_cny": 6.531839},
        },
    }


def pilot_status(model: str) -> Dict[str, Any]:
    """The small trial ``pilot/status.json``: spend of the trial, no verdict."""
    return {
        "phase": "pilot",
        "model_id": model,
        "host_model_name": "llm:" + model,
        "date": "2026-12-03",
        "completed_runs": 2,
        "missing_runs": 0,
        "stop_reason": None,
        "resumed": False,
        "divergence_calls": 0,
        "distinct_calls": 184,
        "trace_records": 184,
        "ledger": {"calls_ok": 184, "usage_missing": 4 if model == "glm-5.2" else 0,
                   "spend_cny": 0.0, "http_attempts": 184},
    }


def cross_model() -> Dict[str, Any]:
    slots = [
        {"model": "qwen-plus-2025-12-01", "scored": True, "unscored_reason": None,
         "headline_rule": "R1a", "gate_mark": None, "gate_status": "divergence_observed",
         "reached_r1a": True},
        {"model": "deepseek-v4.1-flash", "scored": True, "unscored_reason": None,
         "headline_rule": "R1a", "gate_mark": None, "gate_status": "divergence_observed",
         "reached_r1a": True},
        {"model": "glm-5.2", "scored": True, "unscored_reason": None,
         "headline_rule": "V", "gate_mark": None, "gate_status": "divergence_observed",
         "reached_r1a": False},
    ]
    return {"label": "replicated under at least two models", "models_r1a":
            ["qwen-plus-2025-12-01", "deepseek-v4.1-flash"], "limits_required": True,
            "n_scored": 3, "n_r1a": 2, "pooled": False, "slots": slots}


def tree_documents() -> Dict[str, Any]:
    """The whole committed fixture tree as ``{relative path: document or rows}``."""
    docs: Dict[str, Any] = {"ledger.json": ledger(), "cross_model.json": cross_model()}
    for model in MODELS:
        base = model + "/main/"
        docs[base + "summary.json"] = summary(model)
        docs[base + "runs.jsonl"] = runs_rows(model)
        docs[base + "calls.jsonl"] = calls_rows(model)
        docs[model + "/pilot/status.json"] = pilot_status(model)
    return docs


def _dump(document: Any) -> str:
    if isinstance(document, list):
        return "".join(json.dumps(row, ensure_ascii=True, sort_keys=True) + "\n"
                       for row in document)
    return json.dumps(document, ensure_ascii=True, indent=1, sort_keys=True) + "\n"


def write_tree(root: Any) -> Path:
    """Write the committed fixture tree under ``root`` and return the path."""
    root = Path(root)
    for relative, document in tree_documents().items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_dump(document), encoding="utf-8", newline="\n")
    return root


def copy_tree(source: Any, target: Any) -> Path:
    """copy the committed fixture into ``target`` so a test can mutate a copy."""
    root = Path(target) / "out"
    shutil.copytree(Path(source), root)
    return root
