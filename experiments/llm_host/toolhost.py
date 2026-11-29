"""A tool-aware host for experiment 4 (prereg ``docs/PREREG_LLM_HOST.md`` §4.2, §5.2).

``ToolHost`` is ``experiments.timeout_recovery.host.Host`` with one change: the
episodes the gate runs (isolation window, rollback replay) use the tool the run
was registered with (``experiments.llm_host.tools``) instead of the fixed
``web_search`` simulation. ``gate`` is ``Host.gate`` copied line by line, with
``run_window`` / ``run_episode`` replaced by ``run_window_tool`` /
``run_episode_tool``; the budget checks, the regression check, the thresholds,
the record fields and the one-step rollback are unchanged. ``absorb`` and
``handle_message`` are inherited: they call ``self.gate``, so they pick the tool
up without a copy. For ``TOOL_TIMEOUT`` the behaviour is identical to ``Host``.

The receiver rules here are non-normative: they are not part of ``SPEC.md`` or of
the wire protocol.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional

from ai_oriented_a2a.recovery import policy_from_params

from experiments.timeout_recovery.host import (
    DSR_THRESHOLD,
    ISOLATION_N,
    TOTAL_TOKEN_BUDGET,
    Case,
    GateRecord,
    Host,
    StrategyModel,
    approx_tokens,
    sr,
)

from .tools import TOOLS, run_episode_tool, run_window_tool


class ToolHost(Host):
    """One receiver on one case and one tool; ``policy`` is what its loop uses."""

    def __init__(self, case: Case, model: Optional[StrategyModel] = None, *, tool: str) -> None:
        if tool not in TOOLS:
            raise ValueError(f"unknown tool {tool!r}; expected one of {list(TOOLS)}")
        self.tool = tool
        super().__init__(case, model)

    def gate(
        self,
        source: str,
        params: Dict[str, Any],
        evidence: List[str],
        absorb_tokens: int,
        *,
        context_tokens: int,
        install=None,
        uninstall=None,
    ) -> GateRecord:
        """Snapshot, apply, isolation N, promote or roll back (IMPLEMENTATION.md).

        Promotion needs all of: absorb + isolation tokens within
        TOTAL_TOKEN_BUDGET, isolation ΔSR >= DSR_THRESHOLD on the same draws as
        the pre-change run, and no isolation episode that succeeded before and
        fails after. Anything else rolls back in one step.
        """
        snapshot = deepcopy(self.policy)
        pristine = (deepcopy(self.policy), list(self.prompt_blocks), dict(self.retrieval_store))
        before = run_window_tool(self.tool, snapshot, self.case, "isolation")
        candidate = policy_from_params(snapshot, params)
        candidate.context_tokens = snapshot.context_tokens + context_tokens
        candidate.param_tokens = snapshot.param_tokens + approx_tokens(params)
        self.policy = candidate
        if install:
            install()
        after = run_window_tool(self.tool, candidate, self.case, "isolation")
        iso_tokens = sum(e.tokens for e in before) + sum(e.tokens for e in after)
        iso_tokens_b = sum(e.tokens_b for e in before) + sum(e.tokens_b for e in after)
        iso_calls = sum(e.tool_calls for e in before) + sum(e.tool_calls for e in after)
        sr_before, sr_after = sr(before), sr(after)
        dsr = round(sr_after - sr_before, 4)
        regressed = any(b.success and not a.success for b, a in zip(before, after))
        spent = absorb_tokens + sum(e.tokens for e in after)
        if spent > TOTAL_TOKEN_BUDGET:
            status, reason = "rejected", (
                f"token budget exceeded: absorption + isolation used {spent} > {TOTAL_TOKEN_BUDGET}; rolled back"
            )
        elif regressed:
            status, reason = "rejected", "an isolation trial that passed before failed after the change; rolled back"
        elif dsr < DSR_THRESHOLD:
            status, reason = "rejected", (
                f"isolation gain {dsr:.3f} below threshold {DSR_THRESHOLD} over {ISOLATION_N} trials; rolled back"
            )
        else:
            status, reason = "absorbed", ""
        rollback_ok: Optional[bool] = None
        if status != "absorbed":
            self.policy = snapshot
            if uninstall:
                uninstall()
            replay = [run_episode_tool(self.tool, snapshot, self.case, "isolation", e.index) for e in before]
            restored = (self.policy, self.prompt_blocks, self.retrieval_store) == pristine
            rollback_ok = restored and [e.success for e in replay] == [e.success for e in before]
        record = GateRecord(
            source=source, status=status, reason=reason, params=dict(params), evidence=list(evidence),
            policy_before=snapshot.label(), policy_after=candidate.label(), absorb_tokens=absorb_tokens,
            isolation_tokens=iso_tokens, isolation_tool_calls=iso_calls,
            isolation_sr_before=round(sr_before, 4), isolation_sr_after=round(sr_after, 4), isolation_dsr=dsr,
            rollback_triggered=status != "absorbed", rollback_ok=rollback_ok, model_calls=0,
            isolation_tokens_b=iso_tokens_b,
        )
        self.log.append(record)
        return record


__all__ = ["ToolHost"]
