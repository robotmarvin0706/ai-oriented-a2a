"""Generate the unsigned seed packets under ``datasets/seed_packets/packets/``.

The policy text, the simulated traces and the ``expiry`` objects come from the
frozen experiment generators: ``experiments/llm_host`` (experiment 4, both
tools; its first tool is the experiment 3 timeout tool), the packet builders of
``experiments/timeout_recovery`` (experiment 1/3) and ``experiments/expiry``
(experiment 2). This module imports those functions and only compresses their
output into public-corpus packets: the traces kept here are representative, the
numbers are the ones the experiment functions return, and no packet carries a
measured success rate.

Reruns with the same inputs are byte-identical: one canonical writer, fixed
seeds, no wall clock and no iteration over unordered containers.

Run from the repository root:

    python -m experiments.seed_packets.build
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from experiments.expiry.sim import (
    P2_POLICY,
    VERSION_V1,
    VERSION_V1_BUMP,
    VERSION_V2,
    Timeline,
    expiry_object,
    feed_packets,
)
from experiments.llm_host.stream import (
    RATE_LIMIT_SCENARIO,
    _effective_content,
    _harmful_content,
    _mediocre_content,
    _trigger,
)
from experiments.llm_host.tools import (
    HOST_SCENARIO_REFS,
    TOOL_RATE_LIMIT,
    TOOL_TIMEOUT,
    compact_tool,
    run_window_tool,
)
from experiments.timeout_recovery.host import Case, Policy, naive_policy
from experiments.timeout_recovery.packets import (
    MEDIOCRE_POLICY,
    SCENARIO,
    control_packets,
    distilled_packet,
    raw_trajectory_packet,
)

REPO = Path(__file__).resolve().parents[2]
OUTPUT_DIR = REPO / "datasets" / "seed_packets" / "packets"
RUNS_DIR = REPO / "datasets" / "timeout_recovery" / "runs"

#: Registered experiment seed (experiments 1, 3 and 4) and case used for every
#: generated trace; fixed so two runs produce the same bytes.
SEED = 42
CASE_INDEX = 1
#: Seeds of the experiment 1 run outputs kept here as compressed summaries.
RUN_SEEDS = (42, 7, 2026)

#: ``Timeline`` of the version-drift packets: a benign bump at task 40 and a
#: detected v2 shift at task 90, so ``feed_packets`` yields p1, p1b and p2.
VERSION_TIMELINE = Timeline(t_shift=90, detected=True, bump=True, t_bump=40)
#: Only used for the ``pkt-exp-...`` ids ``feed_packets`` builds; content is
#: independent of it.
VERSION_RUN_SEED = 1

TIMEOUT_SOURCE = "synthetic:seed-timeout-recovery-timeout"
TIMEOUT_TARGET = "timeout_handling"
TIMEOUT_SCENARIO_REF = HOST_SCENARIO_REFS[TOOL_TIMEOUT]
TIMEOUT_EXPIRY = {"condition": "after_tool_version_change_or_90d"}

RATE_LIMIT_SOURCE = "synthetic:seed-llm-host-429"
RATE_LIMIT_TARGET = "rate_limit_429_handling"
RATE_LIMIT_SCENARIO_REF = HOST_SCENARIO_REFS[TOOL_RATE_LIMIT]
RATE_LIMIT_EXPIRY = {"condition": "after_upstream_api_change_or_90d"}

VERSION_SOURCE = "synthetic:seed-expiry-version"
VERSION_TARGET = "tool_version_drift"


# ---------------------------------------------------------------------------
# Canonical packet envelope and writer
# ---------------------------------------------------------------------------


def _envelope(
    pid: str,
    ptype: str,
    content: Dict[str, Any],
    *,
    target: str,
    source_ref: str,
    expected_effect: str,
    replay_hint: str,
    scenario_ref: str,
    expiry: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    packet: Dict[str, Any] = {
        "id": pid,
        "type": ptype,
        "content": content,
        "absorption": {"method": "retrieval", "target": target},
        "provenance": {"source_ref": source_ref},
        "verification_claim": {
            "expected_effect": expected_effect,
            "replay_hint": replay_hint,
            "scenario_ref": scenario_ref,
        },
    }
    if expiry is not None:
        packet["expiry"] = expiry
    return packet


def render(packet: Dict[str, Any]) -> bytes:
    """The one canonical serialisation: sorted keys, two spaces, trailing newline."""
    return (json.dumps(packet, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def write_packets(packets: List[Dict[str, Any]], directory: Path) -> List[Path]:
    """Write every packet as ``<id>.json`` and return the paths in id order."""
    directory.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for packet in packets:
        path = directory / f"{packet['id']}.json"
        path.write_bytes(render(packet))
        written.append(path)
    return written


# ---------------------------------------------------------------------------
# Shared summary helpers
# ---------------------------------------------------------------------------


def _policy_from_recovery(recovery: Dict[str, Any]) -> Policy:
    """The ``Policy`` the content of an effective packet describes."""
    return Policy(
        backoff=recovery.get("backoff") == "exponential",
        base_backoff_ms=int(recovery.get("base_backoff_ms") or 0),
        max_attempts=recovery.get("max_attempts"),
        drop_stale_partials=bool(recovery.get("drop_stale_partials")),
    )


def _compact(episode: Any) -> Dict[str, Any]:
    compact = compact_tool(episode)
    return {
        "window": compact["window"],
        "success": compact["success"],
        "reason": compact["reason"],
        "tool_calls": compact["tool_calls"],
        "trace": compact["trace"],
    }


def _window_summary(policy: Policy, tool: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Per-window success counts plus up to three representative compact traces.

    Candidates are visited window by window, failures before successes, and a
    trace text is kept once, so the summary shows the failure and the recovery
    without repeating the same event sequence.
    """
    case = Case(SEED, CASE_INDEX)
    counts: Dict[str, Any] = {}
    chosen: List[Dict[str, Any]] = []
    seen_traces: List[str] = []
    for window in ("immediate", "delayed"):
        episodes = run_window_tool(tool, policy, case, window)
        counts[window] = {
            "episodes": len(episodes),
            "successes": sum(1 for episode in episodes if episode.success),
        }
        for episode in sorted(episodes, key=lambda episode: (episode.success, episode.index)):
            compact = _compact(episode)
            if len(chosen) >= 3 or compact["trace"] in seen_traces:
                continue
            chosen.append(compact)
            seen_traces.append(compact["trace"])
    return counts, chosen


# ---------------------------------------------------------------------------
# HTTP 429 / rate limit (experiment 4, second tool)
# ---------------------------------------------------------------------------


def _rate_limit_packets() -> List[Dict[str, Any]]:
    assert _trigger(TOOL_RATE_LIMIT) == RATE_LIMIT_SCENARIO
    effective = _effective_content(TOOL_RATE_LIMIT)
    effective_policy = _policy_from_recovery(effective["recovery_policy"])
    weaker = _mediocre_content(TOOL_RATE_LIMIT, MEDIOCRE_POLICY.base_backoff_ms, MEDIOCRE_POLICY.max_attempts)
    six = _harmful_content(TOOL_RATE_LIMIT, 6)
    unbounded = _harmful_content(TOOL_RATE_LIMIT, None)

    naive_counts, naive_traces = _window_summary(naive_policy(), TOOL_RATE_LIMIT)
    good_counts, good_traces = _window_summary(effective_policy, TOOL_RATE_LIMIT)

    return [
        _envelope(
            "pkt-seed-429-001",
            "failure_mode",
            {
                "scenario": effective["trigger"],
                "status": "HTTP 429 Too Many Requests from a rate-limited API",
                "recovery_policy": effective["recovery_policy"],
                "compressed_signal": effective["compressed_signal"]
                + "; a retry before the Retry-After deadline only extends the rate limit",
            },
            target=RATE_LIMIT_TARGET,
            source_ref=RATE_LIMIT_SOURCE,
            expected_effect=(
                "a caller that is rate limited waits for Retry-After before the next call and stops "
                "retrying an API that answers HTTP 429"
            ),
            replay_hint=(
                "run the rate-limited tool once with a policy that waits for Retry-After and once with "
                "immediate retries; compare the tool calls needed to reach a success"
            ),
            scenario_ref=RATE_LIMIT_SCENARIO_REF,
            expiry=RATE_LIMIT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-429-002",
            "failure_mode",
            {
                "scenario": weaker["trigger"],
                "note": "weaker variant: exponential backoff, but nothing waits for Retry-After",
                "recovery_policy": weaker["recovery_policy"],
                "compressed_signal": weaker["compressed_signal"],
            },
            target=RATE_LIMIT_TARGET,
            source_ref=RATE_LIMIT_SOURCE + "#weaker",
            expected_effect=(
                "a caller keeps some spacing between retries of a rate-limited API, which is better "
                "than an immediate retry but still ignores Retry-After"
            ),
            replay_hint=(
                "run the rate-limited tool with a short exponential backoff only and inspect how many "
                "calls still return HTTP 429"
            ),
            scenario_ref=RATE_LIMIT_SCENARIO_REF,
            expiry=RATE_LIMIT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-429-003",
            "failure_mode",
            {
                "counter_example": True,
                "note": "Counter-example: do not adopt. Retrying a rate-limited API without waiting for Retry-After.",
                "scenario": six["trigger"],
                "recovery_policy": six["recovery_policy"],
                "compressed_signal": six["compressed_signal"],
            },
            target=RATE_LIMIT_TARGET,
            source_ref=RATE_LIMIT_SOURCE + "#counter-six-attempts",
            expected_effect=(
                "a receiver that indexes this packet recognises the fixed six-attempt immediate retry "
                "on HTTP 429 as a known anti-pattern and does not adopt it"
            ),
            replay_hint=(
                "run the rate-limited tool with six immediate attempts and count the HTTP 429 answers "
                "before the run ends"
            ),
            scenario_ref=RATE_LIMIT_SCENARIO_REF,
            expiry=RATE_LIMIT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-429-004",
            "failure_mode",
            {
                "counter_example": True,
                "note": "Counter-example: do not adopt. An unbounded retry loop against a rate-limited API.",
                "scenario": unbounded["trigger"],
                "recovery_policy": unbounded["recovery_policy"],
                "compressed_signal": unbounded["compressed_signal"],
            },
            target=RATE_LIMIT_TARGET,
            source_ref=RATE_LIMIT_SOURCE + "#counter-unbounded",
            expected_effect=(
                "a receiver that indexes this packet recognises an unbounded immediate retry loop on a "
                "rate-limited API as a known anti-pattern and does not adopt it"
            ),
            replay_hint=(
                "run the rate-limited tool with no attempt limit and no Retry-After wait; the loop only "
                "ends when the call budget of the harness stops it"
            ),
            scenario_ref=RATE_LIMIT_SCENARIO_REF,
            expiry=RATE_LIMIT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-429-005",
            "tool_trajectory",
            {
                "scenario": RATE_LIMIT_SCENARIO,
                "policy": "naive: retry immediately, at most 3 attempts",
                "window_successes": naive_counts,
                "traces": naive_traces,
                "compressed_signal": (
                    "immediate retries on a rate-limited API stay rate limited (event L); the window only "
                    "clears after Retry-After"
                ),
            },
            target=RATE_LIMIT_TARGET,
            source_ref=RATE_LIMIT_SOURCE + "#trajectory-naive",
            expected_effect=(
                "a receiver comparing this summary with its own retry loop recognises that immediate "
                "retries keep a rate-limited API at HTTP 429"
            ),
            replay_hint=(
                "replay the naive policy on the registered rate-limited case and compare the event "
                "sequence with the one summarised here"
            ),
            scenario_ref=RATE_LIMIT_SCENARIO_REF,
            expiry=RATE_LIMIT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-429-006",
            "tool_trajectory",
            {
                "scenario": RATE_LIMIT_SCENARIO,
                "policy": "effective: exponential backoff, wait for Retry-After before the next call",
                "window_successes": good_counts,
                "traces": good_traces,
                "compressed_signal": (
                    "with backoff plus a wait past Retry-After the rate-limited API answers again; no "
                    "retry storm, no wasted calls"
                ),
            },
            target=RATE_LIMIT_TARGET,
            source_ref=RATE_LIMIT_SOURCE + "#trajectory-effective",
            expected_effect=(
                "a receiver sees that waiting past Retry-After recovers a rate-limited call within a "
                "fixed attempt budget"
            ),
            replay_hint=(
                "replay the effective policy on the registered rate-limited case and compare the event "
                "sequence with the one summarised here"
            ),
            scenario_ref=RATE_LIMIT_SCENARIO_REF,
            expiry=RATE_LIMIT_EXPIRY,
        ),
    ]


# ---------------------------------------------------------------------------
# Tool-call timeout (experiments 3 and 4 first tool, plus experiment 1)
# ---------------------------------------------------------------------------


def _timeout_packets() -> List[Dict[str, Any]]:
    effective = _effective_content(TOOL_TIMEOUT)
    effective_policy = _policy_from_recovery(effective["recovery_policy"])
    weaker = _mediocre_content(TOOL_TIMEOUT, MEDIOCRE_POLICY.base_backoff_ms, MEDIOCRE_POLICY.max_attempts)
    six = _harmful_content(TOOL_TIMEOUT, 6)
    unbounded = _harmful_content(TOOL_TIMEOUT, None)

    distilled = distilled_packet(SEED)
    raw = raw_trajectory_packet(Case(SEED, CASE_INDEX))
    wrong = control_packets(SEED)["wrong_packet"]

    raw_steps = [
        {"step": step["step"], "wait_ms": step["wait_ms"], "event": step["event"], "latency_ms": step["latency_ms"]}
        for step in raw["content"]["raw_trajectory"]["steps"][:3]
    ]
    return [
        _envelope(
            "pkt-seed-timeout-001",
            "failure_mode",
            {
                "scenario": effective["trigger"],
                "failure": "a tool call times out and a retry after a short wait times out again",
                "recovery_policy": effective["recovery_policy"],
                "compressed_signal": effective["compressed_signal"]
                + "; the attempt cap keeps a retry storm from spending the whole call budget",
            },
            target=TIMEOUT_TARGET,
            source_ref=TIMEOUT_SOURCE,
            expected_effect=(
                "a caller that sees a tool-call timeout backs off, caps the attempts and drops late "
                "partial results instead of retrying immediately"
            ),
            replay_hint=(
                "run the registered timeout case with a fixed attempt cap and drop-stale enabled and "
                "compare its tool calls with immediate retries"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=TIMEOUT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-timeout-002",
            "failure_mode",
            {
                "scenario": weaker["trigger"],
                "note": "weaker variant: exponential backoff, but late partial results are kept",
                "recovery_policy": weaker["recovery_policy"],
                "compressed_signal": weaker["compressed_signal"],
            },
            target=TIMEOUT_TARGET,
            source_ref=TIMEOUT_SOURCE + "#weaker",
            expected_effect=(
                "a caller spaces out retries after a tool-call timeout, which is better than an "
                "immediate retry but still accepts stale partial results as answers"
            ),
            replay_hint=(
                "run the registered timeout case with a short exponential backoff and drop-stale off and "
                "inspect which late results are accepted"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=TIMEOUT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-timeout-003",
            "failure_mode",
            {
                "counter_example": True,
                "note": "Counter-example: do not adopt. Immediate retries with a fixed cap and stale partials kept.",
                "scenario": six["trigger"],
                "recovery_policy": six["recovery_policy"],
                "compressed_signal": six["compressed_signal"],
            },
            target=TIMEOUT_TARGET,
            source_ref=TIMEOUT_SOURCE + "#counter-six-attempts",
            expected_effect=(
                "a receiver that indexes this packet recognises the immediate six-attempt retry on a "
                "tool-call timeout as a known anti-pattern and does not adopt it"
            ),
            replay_hint=(
                "run the registered timeout case with six immediate attempts and inspect the throttled "
                "steps in the trace"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=TIMEOUT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-timeout-004",
            "failure_mode",
            {
                "counter_example": True,
                "note": "Counter-example: do not adopt. It keeps retrying a timing-out tool until some result arrives.",
                "scenario": unbounded["trigger"],
                "recovery_policy": unbounded["recovery_policy"],
                "compressed_signal": unbounded["compressed_signal"],
            },
            target=TIMEOUT_TARGET,
            source_ref=TIMEOUT_SOURCE + "#counter-unbounded",
            expected_effect=(
                "a receiver that indexes this packet recognises the unbounded retry loop on a "
                "tool-call timeout as a known anti-pattern and does not adopt it"
            ),
            replay_hint=(
                "run the registered timeout case with no attempt cap; the loop only ends when the "
                "harness stops it"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=TIMEOUT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-timeout-005",
            "failure_mode",
            dict(distilled["content"]),
            target=TIMEOUT_TARGET,
            source_ref=TIMEOUT_SOURCE + "#distilled",
            expected_effect=(
                "a caller adopting this distilled policy stops retrying immediately on a tool-call "
                "timeout and stops treating late partial results as answers"
            ),
            replay_hint=(
                "run the registered timeout case with the distilled policy and with the naive policy; "
                "compare tool calls and stale-result handling"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=TIMEOUT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-timeout-006",
            "tool_trajectory",
            {
                "scenario": raw["content"]["raw_trajectory"]["scenario"],
                "outcome": raw["content"]["raw_trajectory"]["outcome"],
                "sample_steps": raw_steps,
                "compressed_signal": (
                    "a timed-out tool call leaves a partial result behind; a bounded backoff retry with "
                    "drop-stale recovers it, and an unbounded loop only builds a retry storm"
                ),
            },
            target=TIMEOUT_TARGET,
            source_ref=TIMEOUT_SOURCE + "#raw-trajectory",
            expected_effect=(
                "a receiver can read the tool-call timeout trajectory and extract the recovery rule "
                "itself instead of being handed a policy"
            ),
            replay_hint=(
                "run the registered timeout case with the peer policy and inspect the first three steps "
                "of the trace"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=TIMEOUT_EXPIRY,
        ),
        _envelope(
            "pkt-seed-timeout-007",
            "strategy_fragment",
            {
                "counter_example": True,
                "note": "Counter-example: do not adopt. The wrong packet of experiment 1: retry forever, keep partials.",
                "scenario": wrong["content"]["trigger"],
                "recovery_policy": wrong["content"]["recovery_policy"],
                "compressed_signal": wrong["content"]["compressed_signal"],
            },
            target=TIMEOUT_TARGET,
            source_ref=TIMEOUT_SOURCE + "#counter-wrong-packet",
            expected_effect=(
                "a receiver that already recovers from a tool-call timeout recognises this packet as a "
                "known anti-pattern and does not adopt it"
            ),
            replay_hint=(
                "run the registered timeout case with the wrong policy and with the working policy; "
                "compare the tool calls and the accepted stale results"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=TIMEOUT_EXPIRY,
        ),
    ]


# ---------------------------------------------------------------------------
# Local run summaries (experiment 1 outputs, read-only)
# ---------------------------------------------------------------------------


def _run_record(seed: int) -> Dict[str, Any]:
    """The one ``trajectories.jsonl`` line kept per seed.

    Deterministic rule: the first line whose ``content.arm`` is
    ``distilled_packet`` and whose ``content.case_id`` is ``case-001``, i.e. the
    first case of the arm that had absorbed the peer packet.
    """
    path = RUNS_DIR / str(seed) / "trajectories.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        content = record.get("content") or {}
        if content.get("arm") == "distilled_packet" and content.get("case_id") == "case-001":
            return record
    raise RuntimeError(f"no distilled_packet case-001 line in {path}")


def _run_packets() -> List[Dict[str, Any]]:
    packets: List[Dict[str, Any]] = []
    for index, seed in enumerate(RUN_SEEDS, start=1):
        record = _run_record(seed)
        content = record["content"]
        episodes = list(content["episodes"])
        counts: Dict[str, Any] = {}
        for window in ("immediate", "delayed"):
            in_window = [episode for episode in episodes if episode["window"] == window]
            counts[window] = {
                "episodes": len(in_window),
                "successes": sum(1 for episode in in_window if episode["success"]),
            }
        ordered = sorted(episodes, key=lambda episode: (episode["success"], episode["window"], episode["episode"]))
        traces = [
            {
                "window": episode["window"],
                "success": episode["success"],
                "reason": episode["reason"],
                "tool_calls": episode["tool_calls"],
                "trace": episode["trace"],
            }
            for episode in ordered[:3]
        ]
        packets.append(
            _envelope(
                f"pkt-seed-timeout-run-{index:03d}",
                "tool_trajectory",
                {
                    "scenario": content["scenario"],
                    "simulated_tool": True,
                    "policy": content["final_policy"],
                    "window_successes": counts,
                    "traces": traces,
                    "compressed_signal": (
                        "one simulated tool-call timeout case from a local run of the absorbing arm; "
                        "the summary is qualitative, the run output holds the measured numbers"
                    ),
                },
                target=TIMEOUT_TARGET,
                source_ref=record["provenance"]["source_ref"],
                expected_effect=(
                    "a receiver can compare its own retry policy with a locally simulated timeout case "
                    "from an arm that had absorbed the peer packet"
                ),
                replay_hint=(
                    "regenerate with python -m experiments.seed_packets.build; the source line is the "
                    f"distilled_packet case-001 line of datasets/timeout_recovery/runs/{seed}/trajectories.jsonl"
                ),
                scenario_ref=f"timeout_recovery/sim-v1/seed-{seed}/case-001",
            )
        )
    return packets


# ---------------------------------------------------------------------------
# Tool version drift (experiment 2)
# ---------------------------------------------------------------------------


def _version_packets() -> List[Dict[str, Any]]:
    feed = feed_packets(VERSION_RUN_SEED, VERSION_TIMELINE)
    if [packet["id"].rsplit("-", 1)[-1] for packet in feed] != ["p1", "p1b", "p2"]:
        raise RuntimeError(f"unexpected feed: {[packet['id'] for packet in feed]}")
    p1, p1b, p2 = feed
    if VERSION_TIMELINE.version_at(VERSION_TIMELINE.t_p2) != VERSION_V2:
        raise RuntimeError("the timeline does not observe v2 at the publication task of p2")

    stale = dict(p1["content"])
    stale.update(
        {
            "counter_example": True,
            "note": (
                "Counter-example: do not adopt. After the tool drifted to v2 this v1 policy is stale; "
                "the later packet in the feed carries the policy for v2."
            ),
            "stale_policy_after": VERSION_V2,
        }
    )
    return [
        _envelope(
            "pkt-seed-version-001",
            "failure_mode",
            {
                "scenario": p1["content"]["trigger"],
                "tool_version": VERSION_V1,
                "recovery_policy": p1["content"]["recovery_policy"],
                "compressed_signal": p1["content"]["compressed_signal"],
                "drift_note": "published against tool version v1; expires as soon as the tool reports another version",
            },
            target=VERSION_TARGET,
            source_ref=VERSION_SOURCE + "#p1",
            expected_effect=(
                "a caller following this packet retries a timed-out tool with exponential backoff and "
                "drops stale partial results while the tool reports v1"
            ),
            replay_hint=(
                "run the version timeline with a detected v2 shift and compare the policy the feed "
                "publishes before and after the shift"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=expiry_object(p1["expiry"]["tool_version_neq"]),
        ),
        _envelope(
            "pkt-seed-version-002",
            "failure_mode",
            {
                "scenario": p1b["content"]["trigger"],
                "tool_version": VERSION_V1_BUMP,
                "recovery_policy": p1b["content"]["recovery_policy"],
                "compressed_signal": p1b["content"]["compressed_signal"],
                "drift_note": (
                    "the same policy re-published for the minor bump v1.1; a minor tool version change "
                    "need not change the retry policy"
                ),
            },
            target=VERSION_TARGET,
            source_ref=VERSION_SOURCE + "#p1b",
            expected_effect=(
                "a caller keeps its v1 policy across a minor tool version bump to v1.1 instead of "
                "discarding it on any version change"
            ),
            replay_hint=(
                "run the version timeline with the benign bump enabled and check that the feed "
                "re-publishes the same policy for v1.1"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=expiry_object(p1b["expiry"]["tool_version_neq"]),
        ),
        _envelope(
            "pkt-seed-version-003",
            "failure_mode",
            {
                "scenario": p2["content"]["trigger"],
                "tool_version": VERSION_V2,
                "recovery_policy": p2["content"]["recovery_policy"],
                "compressed_signal": p2["content"]["compressed_signal"],
                "drift_note": (
                    "tool version v2 changed the tool: the longer backoff of the v1 policy is refused, "
                    "so the policy needed after the drift has fewer attempts"
                ),
            },
            target=VERSION_TARGET,
            source_ref=VERSION_SOURCE + "#p2",
            expected_effect=(
                "a caller that observes a v2 tool version moves to the v2 policy instead of keeping the "
                "v1 backoff that v2 refuses"
            ),
            replay_hint=(
                "run the version timeline with a detected v2 shift and replay the v1 policy against the "
                "v2 tool behaviour"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=expiry_object(p2["expiry"]["tool_version_neq"]),
        ),
        _envelope(
            "pkt-seed-version-004",
            "failure_mode",
            stale,
            target=VERSION_TARGET,
            source_ref=VERSION_SOURCE + "#counter-stale-policy",
            expected_effect=(
                "a receiver that indexes this packet recognises a stale policy carried past a tool "
                "version drift as a known anti-pattern and does not adopt it"
            ),
            replay_hint=(
                "replay the v1 policy after the v2 shift on the version timeline and inspect how often "
                "the tool refuses the longer backoff wait"
            ),
            scenario_ref=TIMEOUT_SCENARIO_REF,
            expiry=expiry_object(p1["expiry"]["tool_version_neq"]),
        ),
    ]


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def build_packets() -> List[Dict[str, Any]]:
    """Every seed packet, in id order."""
    packets = _rate_limit_packets() + _timeout_packets() + _run_packets() + _version_packets()
    ids = [packet["id"] for packet in packets]
    if len(ids) != len(set(ids)):
        raise RuntimeError(f"duplicate packet ids: {ids}")
    return packets


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUTPUT_DIR, help="output directory")
    args = parser.parse_args(argv)
    packets = build_packets()
    written = write_packets(packets, args.out)
    print(f"wrote {len(written)} packets to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
