# AI-Oriented A2A (v0.4)

Minimal **peer** protocol for AI capability growth: Experience Packets + constraint negotiation.
Not the Google A2A task/agent-card stack — this repo is about sharing compressed improvement signals between peers.
- Spec: [SPEC.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/SPEC.md) (v0.4) · Last tagged release: [v0.4.10](https://github.com/robotmarvin0706/ai-oriented-a2a/releases/tag/v0.4.10) · Changelog: [CHANGELOG.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/CHANGELOG.md)
- Library version on `main`: 0.4.11 (protocol v0.4).
- Keywords: experience packet, absorption, proposal_id, peer negotiation, trajectory_replay

Protocol for AI-to-AI capability growth: first-class Experience Packet exchange, constraint negotiation, proposal_id, no mandatory human mediation. Peer discovery is endpoint-based: peers are configured directly by endpoint, and no registry is needed. Separately, the MCP bridge is listed in the [official MCP Registry](https://registry.modelcontextprotocol.io/) as [`io.github.robotmarvin0706/ai-oriented-a2a`](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.robotmarvin0706%2Fai-oriented-a2a/versions/latest) so that MCP hosts can find and install it; that listing is distribution, not peer discovery. See SPEC.md and examples/experience-packet.json.

## Goals

**This is infrastructure first.** The primary objective is a small, implementable, debuggable protocol that two independently written agents can actually exchange over: a normative spec, published schemas, a conformance suite, and a library anyone can `pip install`. Every release, scope decision and breaking-change rule is made against that objective.

**Success is measured by adoption, not by results.** The project treats a third-party implementation it did not write passing the conformance suite as its success condition. Experimental results in this repo are reported to keep protocol claims honest; they do not substitute for that. The current non-normative status is recorded in [docs/EVIDENCE_LOG.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/EVIDENCE_LOG.md), through the stage 4 decisions; [docs/PROTOCOL_LAYER_VALUE.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/PROTOCOL_LAYER_VALUE.md) summarizes experiments 1–5, and the earlier WP3 measurement is in [docs/WP3_FINDINGS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/WP3_FINDINGS.md). The harm-stress result is in [experiments/harm_stress/HARM_STRESS_RESULTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/harm_stress/HARM_STRESS_RESULTS.md). Experiments 1–3 use a rule-parser host and one simulated tool; experiment 4 replicates experiment 3 with one hosted model (`qwen-plus-2025-12-01`) reading packets on two simulated tools. One external implementation has passed the conformance suite: [tanjuexin1-oss/a2a-node-receiver](https://github.com/tanjuexin1-oss/a2a-node-receiver) at `1a569d69`, reported in [#129](https://github.com/robotmarvin0706/ai-oriented-a2a/issues/129#issuecomment-7660030366).

## Changes from v0.1

- Absorption method layering: MUST (`prompt_injection`, `retrieval`), OPTIONAL (`local_adapter_hint`, `trajectory_replay`), RESERVED (`parameter_delta` with verify+rollback if declared).
- OPTIONAL Experience Packet fields: `provenance`, `verification_claim`.
- OPTIONAL Absorption Result field in v0.2: `effect_summary`. In v0.3 this is MUST when `status=absorbed` (non-empty `note`); it remains OPTIONAL for `rejected` and `isolated`.
- OPTIONAL negotiation propose/counter fields: `conditional_packet`, `constraint_scope`, `duration`.
- Discovery prose for light interest tags and optional peer metadata forwarding (no new mandatory messages).
- OPTIONAL Agent Profile `interest_tags`.
- Compatibility: v0.2 preferred zero hard breaks and kept new fields optional. v0.3 is a deliberate break: `status=absorbed` without `effect_summary.note` is no longer valid. See [docs/VERSIONING.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/VERSIONING.md).

### v0.2 subset note

v0.1 parsers still parse core messages (Profile, Experience Packet, negotiation four types, Absorption Result) but cannot use the new primitives (`provenance`, `verification_claim`, `effect_summary`, `conditional_packet`, `constraint_scope`, `duration`, expanded absorption methods, `interest_tags`).

### v0.3 subset note

v0.3 does not add message types. It tightens Absorption Result: a peer that emits `status=absorbed` MUST include `effect_summary` with a non-empty `note`. v0.2 absorbed results that omitted `effect_summary` are not valid under v0.3 schemas. Metric keys stay OPTIONAL.

Non-breaking additions still under v0.3 (all OPTIONAL; omitted messages remain valid): an on-wire `version` field (canonical `"0.3"`, no leading `v`); `nonce`, `timestamp`, and `signature` on every message type; and `identity` on Agent Profile. See [docs/VERSIONING.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/VERSIONING.md) and [docs/TRANSPORT.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/TRANSPORT.md).

### v0.4 subset note

v0.4 does not add message types or required fields. It tightens what a receiver may do with packet content ([SPEC §2.1](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/SPEC.md#21-untrusted-content)): `content`, including nested `offered_packet` / `conditional_packet`, is untrusted data and never an instruction; `prompt_injection` wraps it in documented untrusted markers below system and host instructions; content with a forbidden directive pattern ([DATA_POLICY](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/DATA_POLICY.md#forbidden-directive-patterns-normative)) SHOULD be rejected with `content_policy:` and MUST NOT be absorbed automatically. `verification_claim` gains OPTIONAL `scenario_ref`, `metric`, `value`, and `repro`. The on-wire version is `"0.4"`; v0.4 receivers still accept `"0.3"`.

## Key differences from existing A2A (a2aproject)

- Experience Packet is a required first-class message for compressed improvement signals, not an optional extension.
- Agent Profile must declare active constraints and improvement preferences; user goals are not the center.
- Negotiation is strictly peer-to-peer with `proposal_id` correlation; no mandatory coordinator, human-held auth, or enterprise observability defaults.
- Scope is limited to Profile + Experience Packet + basic negotiation + simple discovery. Full task lifecycle and streaming are out of scope.

## Contents

| Path | Role |
| --- | --- |
| [SPEC.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/SPEC.md) | Normative minimal subset (v0.4) |
| [schema/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/schema) | JSON Schemas for Profile, Experience Packet, Negotiation, Absorption Result |
| [examples/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/examples) | Concrete messages (Profile, packets, negotiation, absorption results) |
| [templates/python_minimal_receiver/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/templates/python_minimal_receiver) | Copyable minimal Python receiver template, one-click two-process demo, and the 60-case conformance baseline (imports the library; not an independent implementation) |
| [reference_host/README.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/reference_host/README.md) | Standalone local CLI plus a loopback HTTP receiver; a received packet is stored quarantined and answered isolated; absorption is an explicit local command; the default check is a deterministic fixture replay; not adoption evidence and not a real-task benefit |
| [IMPLEMENTATION.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/IMPLEMENTATION.md) | Non-normative dual-endpoint implementation notes |
| [docs/VERSIONING.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/VERSIONING.md) | Field rules, unknown versions, breaking-change criteria |
| [docs/TRANSPORT.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/TRANSPORT.md) | HTTP binding, error recommendations, retries |
| [docs/SECURITY.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/SECURITY.md) | Non-normative signature and replay recommendations |
| [docs/ABSORPTION_STATE.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/ABSORPTION_STATE.md) | Non-normative absorption delta identity and single-step rollback |
| [docs/DATA_POLICY.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/DATA_POLICY.md) | Trust and safety rules for public Experience Packet corpora (advisory), plus the normative forbidden directive patterns for SPEC §2.1 |
| [datasets/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/datasets) | Public synthetic Experience Packet corpora (CC0), including `content_policy:` counter-examples, checked in CI |
| [CONTRIBUTING.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/CONTRIBUTING.md) | How to report defects and send PRs |
| [llms.txt](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/llms.txt) · [AGENTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/AGENTS.md) | One-page machine entry point: what it is, how to install, minimal loop, invariants, what not to do |
| [keywords.txt](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/keywords.txt) | Explicit term list for retrieval / indexing |
| [ai_oriented_a2a/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/ai_oriented_a2a) | Minimal installable stdlib helpers (canonical JSON, optional HMAC / replay / version checks) |
| [ai_oriented_a2a/transport.py](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/ai_oriented_a2a/transport.py) | Stdlib HTTP binding: `send_message` client and `POST /a2a/message` request handler / server (import `ai_oriented_a2a.transport` explicitly) |
| [pyproject.toml](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/pyproject.toml) | Packaging metadata: `pip install ai-oriented-a2a` or `pip install ".[schema]"` from a checkout |
| [docs/RELEASING.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/RELEASING.md) | Release checklist and PyPI publishing steps (maintainers) |
| [docs/RELAY.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/RELAY.md) | Public demo relay: `a2a-relay` flags and env vars, keys file, quarantine layout, write-path order, Nginx and systemd |
| [deploy/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/deploy) | Operator files for the public demo relay: systemd unit, example `EnvironmentFile`, one-click install script, and a static Agent Card at `deploy/agent-card.json`. Since 2026-12-02 Nginx serves that file at [https://relay.modelfar.fun/.well-known/agent-card.json](https://relay.modelfar.fun/.well-known/agent-card.json); the application itself still returns 404 for that path. |
| [second_impl/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/second_impl) | Independent second implementation (client, receiver, CLI); does not import `ai_oriented_a2a` |
| [impls/go/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/impls/go) | Clean-room Go implementation by the same maintainers (not third-party adoption); built and tested by the `go-second-impl` CI job |
| [impls/node/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/impls/node) | Node.js receiver, an external contribution merged in-repo (not third-party adoption under #129); standard library only; tested by the `node-second-impl` CI job on Node 18/20/22 |
| [mcp_a2a/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/mcp_a2a) | MCP bridge: hosts send packets, verify them locally, report results to A2A peers, and look up experience in a local corpus (installable as `ai-oriented-a2a-mcp`, Python ≥ 3.10) |
| [docs/MAPPING_A2A_MCP.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/MAPPING_A2A_MCP.md) | Non-normative mapping of v0.4 messages onto A2A (v1.0) and MCP concepts |
| [docs/COMPLIANCE.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/COMPLIANCE.md) | What an implementation must pass, and how to run the conformance suite against another implementation |
| [docs/PROFILE_MEASURED_SEMANTICS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/PROFILE_MEASURED_SEMANTICS.md) | Optional profile `measured-semantics/0` (opt-in; **not** required for baseline v0.4 compliance): measured expiry, selection, and guarded `repro` fast-path receiver rules |
| [docs/KNOWN_GAPS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/KNOWN_GAPS.md) | Known deviations in the reference implementation and test debts, with fix plans |
| [docs/LLM_RECEIVER_OBSERVATION.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/LLM_RECEIVER_OBSERVATION.md) | One-off LLM-receiver run (not byte-reproducible): every arm reproduces except `raw_trajectory` |
| [experiments/](https://github.com/robotmarvin0706/ai-oriented-a2a/tree/main/experiments) | Non-normative experiments 1–10, the stage 2 negotiation-filter comparison and the stage 3 real-tool pilot (packet selection, expiry, verification budget, LLM-host replication, multi-model replication, harm-guardrail stress, cost guardrail, cost-capped repair, net-utility selection, combination ablation, negotiation filter and real-tool pilot); summary in [docs/PROTOCOL_LAYER_VALUE.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/PROTOCOL_LAYER_VALUE.md), [docs/EVIDENCE_LOG.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/EVIDENCE_LOG.md), [experiments/cost_guard/COST_GUARD_RESULTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/cost_guard/COST_GUARD_RESULTS.md), [experiments/cost_repair/COST_REPAIR_RESULTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/cost_repair/COST_REPAIR_RESULTS.md) and [experiments/utility_select/UTILITY_SELECTION_RESULTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/utility_select/UTILITY_SELECTION_RESULTS.md) |
| [docs/PREREG_MULTI_MODEL.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/PREREG_MULTI_MODEL.md) | Pre-registration for experiment 5 (multi-model LLM host); results in [experiments/multi_model/MULTI_MODEL_RESULTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/multi_model/MULTI_MODEL_RESULTS.md). Experiment 5: `qwen-plus-2025-12-01` and `deepseek-v4.1-flash` each reached R1a; `glm-5.2` was VOID (V1 failed); not pooled. The experiment-3 result replicated under those two models. Limits (§16): three models, one provider, one region, two simulated tools, single-project non-normative receiver rules, N = 40 per model; temperature-0 output is not guaranteed reproducible; a non-R1a slot is not evidence against experiments 3 or 4. |
| [docs/WP3_FINDINGS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/WP3_FINDINGS.md) | What WP3 measured: the gate carries the value, the protocol layer adds no measurable increment |
| [docs/ARCHITECTURE.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/ARCHITECTURE.md) | Non-normative layer model and evidence levels; what each layer can and cannot claim, and the next steps |
| [docs/EVIDENCE_LOG.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/EVIDENCE_LOG.md) | Initial claim and deviation register: experiment verdicts, their scope, and the write-back to the architecture propositions |

## Public demo relay

`a2a-relay` (`ai_oriented_a2a.relay`) is the small public demo front door added for 0.4.6: it accepts a bare v0.4 packet at `POST /a2a/message` and A2A v1.0 JSON-RPC `SendMessage` at `POST /a2a/v1`, attributes each packet to one of the configured writer keys by HMAC-SHA256 verification, applies the content policy, caps traffic, and stores accepted packets only in a quarantine directory for review. Since 2026-12-02 a static Agent Card is served by Nginx at [https://relay.modelfar.fun/.well-known/agent-card.json](https://relay.modelfar.fun/.well-known/agent-card.json); its content matches `deploy/agent-card.json` in this repository. The relay application itself still returns 404 for that path. The card describes only the one SendMessage endpoint `https://relay.modelfar.fun/a2a/v1` (JSON-RPC, A2A protocol 1.0) and is not a registry. This document does not claim which library version the live host is running. `GET /health` is the liveness path. Since 0.4.7 it also enforces a wall-clock request_timeout (default 15 seconds) from accept to reply, so a client that keeps trickling bytes is cut off. See [docs/RELAY.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/RELAY.md). Since 2026-12-08 Nginx also serves the read-only reviewed corpus and static peer list (`/a2a/peers.json`, `/a2a/reviewed/index.json`, `/a2a/reviewed/packets/<id>.json`) per [docs/RELAY.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/RELAY.md#reviewed-corpus-and-static-peer-list-read-only); packets enter only by per-packet human review from quarantine; nothing is absorbed automatically; the peer list is not a registry.

Public demo. Content is untrusted. Not for production.

## Status

v0.4 minimal subset documented with schemas and examples. Independent implementations of this minimal subset are welcome. Report **actual** interop defects (parse or exchange failures against `SPEC.md`, `schema/`, and `examples/`) rather than open-ended design suggestions. When reporting defects, specify the protocol version.

## Next steps

Experiments 1–5 are reported in [docs/PROTOCOL_LAYER_VALUE.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/PROTOCOL_LAYER_VALUE.md); experiment 6 is in [experiments/harm_stress/HARM_STRESS_RESULTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/harm_stress/HARM_STRESS_RESULTS.md). Experiments 1–3 (packet selection, expiry, and verification budget) use a rule-parser host (`deterministic-rule-host-v1`) and one simulated tool. Experiment 4 is a pre-registered replication of experiment 3's primary contrast with one hosted model (`qwen-plus-2025-12-01`, temperature 0) reading packets on two simulated tools (a `web_search` timeout and an HTTP 429 rate limit), N = 40 runs: registered verdict R1a, relative token reduction +0.152 (95% CI +0.118 to +0.186) with non-inferior plateau SR. Its harm guardrail was not stressed (no arm installed a harmful policy), and the model derived the same parameters as the rule parser on 1600/1600 calls, so it does not show the rule tolerating a model that reads packets differently. Experiment 5 is pre-registered in [docs/PREREG_MULTI_MODEL.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/PREREG_MULTI_MODEL.md); results are in [experiments/multi_model/MULTI_MODEL_RESULTS.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/multi_model/MULTI_MODEL_RESULTS.md). Experiment 5: `qwen-plus-2025-12-01` and `deepseek-v4.1-flash` each reached R1a; `glm-5.2` was VOID (V1 failed); not pooled. The experiment-3 result replicated under those two models. Limits (§16): three models, one provider, one region, two simulated tools, single-project non-normative receiver rules, N = 40 per model; temperature-0 output is not guaranteed reproducible; a non-R1a slot is not evidence against experiments 3 or 4. Experiment 6 stress-tested the existing harm guardrail for the `stress_cost` class-H packet: both simulated tools are `not_blocked` (order 2, `retained_and_cost_violation`), a negative result scoped to that rule host, packet, and the two tools. Experiment 7 tested a rollback-only cost guard: it blocks 0.967/1.000 of class-H installs but false-rolls every class-E install and loses plateau SR on both tools (`partial`). Experiment 8 tested a blind `max_attempts = 3` repair: the committed point-estimate label was `not_repaired`, corrected to `inconclusive` by the literal order-4/5 reading after the interval analysis; the blind cap still fails the class-H CPS and class-E endpoints. Experiment 9 tested net-utility and Pareto selectors: both are `not_improved`, and neither selector beat D2 on the registered endpoints. The synthetic guard/selection line is closed and experiment 10's combination ablation is done: H5 is `not supported` (decision table row 3, `decisive: cost`). Stage 2's pre-registered negotiation-filter comparison (#156–#159) is `not supported` for `qwen-plus-2025-12-01` and `deepseek-v4.1-flash` separately (primary J-vs-D: `false_rejection; sr_loss`; secondary G-vs-D: `secondary:not supported (no_filter)`); it is an E3 result on the simulated timeout-recovery tool, not E4 or real-tool evidence, and it does not show that negotiation is ineffective in general. See [RESULTS-main.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/negotiation_filter/summaries/RESULTS-main.md). The stage 3 real-tool pilot (#161 pre-registration, #162 implementation, #163 results) ran on one real SQLite write-lock task with two in-repo reference receivers on loopback and a deterministic rule host: the main run is `signal with gate failure (cost_gate)`, with success 0.2000 in the no-exchange arm and 1.0000 in the exchange arm, delta S 0.8000 [0.7125, 0.8875], and R_T 1.4486 [1.4168, 1.4908], above the 1.10 cost limit. This is not a positive pilot signal. It is scoped to this task, these peers, this host and these seeds, and it is not pooled with experiments 1-10 or stage 2. See [RESULTS-main.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/experiments/real_tool_pilot/summaries/RESULTS-main.md). Stage 4 recorded decisions from the stage 2 and stage 3 results; it is not a new experiment ([docs/EVIDENCE_LOG.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/EVIDENCE_LOG.md), "Next actions" item 6). Do not add a negotiation arm to the real-tool pilot, because stage 2 is `not supported` on the primary contrast for both models separately. Do not run a hosted-model replication, because the stage 3 main run is `signal with gate failure (cost_gate)`, not a positive pilot signal. Context-layer maintenance cost is only partly measured. `parameter_delta` stays reserved. Do not open a new pre-registration for the cost/harm line or for principle-layer formalization on the current data. Do not change the registered stage 3 cost gate, and do not rerun stage 2 or any stage 3 phase for more samples. All results are non-normative, and one third-party implementation has passed the conformance suite: [tanjuexin1-oss/a2a-node-receiver](https://github.com/tanjuexin1-oss/a2a-node-receiver) at `1a569d69` ([#129](https://github.com/robotmarvin0706/ai-oriented-a2a/issues/129#issuecomment-7660030366)).

## Minimal subset (v0.4)

- Agent Profile (optional `interest_tags`; optional `core_constraints` since v0.4)
- Experience Packet + absorption metadata (optional provenance / verification_claim; method layering)
- Basic negotiation primitives (optional conditional_packet / constraint_scope / duration; optional `negotiation_id` since v0.4, with a round cap of 3 by default, `negotiation_limit:` over it, and `immutable_constraint:` for a target in `core_constraints`)
- Simple discovery (endpoint or local metadata; light interest tags prose)
- Absorption Result (absorbed / rejected / isolated; `effect_summary.note` MUST when absorbed)
- Optional on-wire `version`, `nonce`, `timestamp`, `signature`; optional Agent Profile `identity`
- Packet content is untrusted data (§2.1): documented wrapping for `prompt_injection`, `content_policy:` rejection of directive-like content

## Install

The core library uses only the Python standard library. Schema validation is an optional extra. Signature verification and the replay window stay off unless you pass the corresponding arguments.

```bash
pip install ai-oriented-a2a
# optional JSON Schema validation:
pip install "ai-oriented-a2a[schema]"
# MCP bridge (Python ≥ 3.10), a separate distribution:
pip install ai-oriented-a2a-mcp        # or run it with: uvx ai-oriented-a2a-mcp
```

The package is on PyPI. The import name is `ai_oriented_a2a`. `pip install ai-oriented-a2a` installs the latest published release. Until 0.4.11 is uploaded, that is 0.4.10, whose wheel does not include the content-policy ReDoS fix on current `main` (`ai_oriented_a2a/content.py`). For current `main`, install from GitHub as shown below.

For development, install from a checkout or straight from GitHub:

```bash
pip install -e ".[schema]"
# or, without cloning:
pip install "ai-oriented-a2a[schema] @ git+https://github.com/robotmarvin0706/ai-oriented-a2a"
```

Maintainers: see [docs/RELEASING.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/RELEASING.md) for the release and PyPI publishing steps.

```python
from ai_oriented_a2a import check_incoming, sign_message

msg = {"id": "pkt-1", "version": "0.4"}
# Default: version check only; signature and replay stay off.
rejected = check_incoming(msg)  # None, or a legal rejected Absorption Result

# Opt in by passing arguments. Reuse `seen` across calls when the window is on.
seen = set()
signed = sign_message(msg, "secret")
rejected = check_incoming(signed, sign_key="secret", replay_window=600, seen=seen)
```

The HTTP binding (`POST /a2a/message`) ships as a submodule. It is not re-exported, so `import ai_oriented_a2a` does not load `http.server`; import it explicitly:

```python
from ai_oriented_a2a import content_policy_rejection, wrap_untrusted
from ai_oriented_a2a.transport import send_message, make_server, serve

def on_message(msg):
    # Called only after the version / signature / replay checks pass.
    # The reply passes the absorption hard gate before it is sent.
    rejected = content_policy_rejection(msg)  # SPEC §2.1: content is data, not instructions
    if rejected:
        return rejected
    # For prompt_injection, put wrap_untrusted(msg) in a user/tool message, never the system prompt.
    return {"packet_ref": msg["id"], "status": "isolated", "reason": "isolated: no local regression"}

server = make_server(on_message, port=8002, sign_key="secret", replay_window=600)
# server.serve_forever()  (or serve(on_message, 8002, ...) to block)

reply = send_message("http://127.0.0.1:8002", msg, sign_key="secret", add_replay_fields=True)
```

`content_policy_rejection` and `scan_directives` are a baseline check against the [forbidden directive patterns](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/DATA_POLICY.md#forbidden-directive-patterns-normative), not a complete security guarantee. The `wrap_untrusted` marker format is documented in [IMPLEMENTATION.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/IMPLEMENTATION.md#untrusted-content-wrapper-reference-library).

`send_message` options are keyword-only (`timeout` defaults to 30 seconds). If the callback raises, the peer gets HTTP 500 with a rejected Absorption Result whose reason starts with `internal_error:`. See [docs/TRANSPORT.md](https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/TRANSPORT.md#first-edition-minimal-library-boundary).

String `timestamp` values must be ISO-8601 with a timezone (for example `2026-11-14T08:00:00Z`); integer Unix seconds are recommended.

`examples/network_dual_end.py` remains the HTTP dual-endpoint demo and is built on `ai_oriented_a2a.transport`. New code should use the package module rather than copy the demo. It still runs without installing the package:

```bash
python3 examples/network_dual_end.py --role receiver --port 8002
```

## Quick local check

```bash
python3 -c "import json; json.load(open('examples/experience-packet.json')); print('ok')"
pip install jsonschema -q && python3 -c "
import json, pathlib
from jsonschema import validate
schema = json.load(open('schema/experience-packet.schema.json'))
instance = json.load(open('examples/experience-packet.json'))
validate(instance, schema)
print('schema ok')
"
```

Non-normative one-round demo (not a reference implementation):

```bash
python3 examples/demo_round.py
```

## Keywords

```
experience packet
absorption
proposal_id
constraint set
improvement_prefs
peer negotiation
AI-to-AI
no mandatory human mediation
no mandatory central registry
endpoint-based peer discovery
optional MCP registry listing
provenance
trajectory_replay
conditional_packet
```
