# Architecture layers and evidence levels (non-normative)

> **Status: non-normative.** This document describes how the parts of this repository relate to each other and how strong the evidence behind each claim is. It adds no requirement. [SPEC.md](../SPEC.md) and `schema/` remain the only normative definition, and nothing here changes the v0.4 wire format. Where this document and `SPEC.md` disagree, `SPEC.md` wins. Experiment figures quoted here come from the generated reports under `experiments/`; if this document and a report disagree, the report governs.

- Baseline: `main` `3ddb755e60d6402019336c42663ba76eec331223` (merge of #164, 2026-12-24). This baseline is used. An earlier draft was written against `e4d47c0` (2026-12-08). Since then #130 added the in-repo Node receiver, #131 recorded one external receiver and closed #129, #132 fixed the core-constraint check, #133 added this document, #135 added the harm-stress runner, #136 added its results, #138/#139 pre-registered and implemented the cost guardrail, #140 recorded its partial result, #141/#142 pre-registered and ran the cost-repair experiment, #143 recorded the CPS diagnostic and pre-registered the utility selector, #145 committed the exp 7–9 main-run JSON and the interval analysis, #146 recorded the exp 7–9 ledger corrections, #147 completed the ledger follow-ups, and #148 changed the tier-3 comparator of `label_tool` to the S_pareto class-H indices (see `D9` in [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md)). #154 added the experiment 10 main-run results and its write-back; #156 pre-registered the stage 2 negotiation-filter comparison, #157 and #158 added and fixed its implementation, #159 added its main-run results, and #160 wrote that verdict back. #161 pre-registered the stage 3 real-tool pilot, #162 added its implementation, #163 added the stage 3 real-tool pilot results, #164 wrote that verdict back, and #165 recorded the stage 4 decisions in [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md) ("Next actions" item 6).
- Principle: the principle layer is a constraint surface that runs through every other layer, and the host absorption layer carries the capability claims. "Implementation ready", "holds in a simulated experiment", and "effective on a real task" are kept apart. The project's success condition is still third-party adoption ([README.md](../README.md)). Verdicts from host-layer experiments are supporting evidence, not a substitute for that condition.

## In one sentence

The principle layer is not the bottom layer. It is a constraint surface that runs through every layer. The protocol layer answers whether others can connect. One external receiver has passed the conformance suite, which shows that a baseline receiver can be written outside this repository; it does not show absorption. The host absorption layer tests, mechanism by mechanism, whether a receiver gets stronger after absorbing someone else's experience, and its evidence stops at hosted-model replications on simulated tools. The application layer has channels only, and no benefit on a real task. The evidence loop now has an initial place to write verdicts back: this document plus [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md) record the claims and deviations; the write-back is initial, not a closed process.

```mermaid
flowchart TB
  P["Principle layer (constraint surface): definition of effectiveness, conditions, safety invariants"]
  A["Application layer: real tasks and multi-peer benefit (not verified)"]
  H["Host absorption layer (a role, not a component): gate, selection, expiry, verification, rollback"]
  W["Protocol layer: message format, discrimination, signatures, transport"]
  E["Evidence loop: pre-registration, verdicts, deviation records, write-back"]
  A --> H --> W
  P -.constrains.-> A
  P -.constrains.-> H
  P -.constrains.-> W
  E -.tests and revises.-> P
```

## Evidence levels

| Level | Meaning | Examples in this repository |
| --- | --- | --- |
| E0 | Text, design, or concept only; no re-checkable measurement | The three propositions of the principle layer; benefit on real tasks at the application layer |
| E1 | Implementations, conformance to the specification, existence of a channel | The v0.4 specification and schemas; the conformance suite; the same-maintainer `impls/go/` and `second_impl/`; the in-repo Node receiver; one external receiver that passed the conformance suite (#129, recorded by #131); the relay, which only isolates |
| E2 | Pre-registered simulated experiments with a rule host | Experiments 1–3, 6, 7, 8 and 9 |
| E3 | Replication with hosted models, still on simulated tools | Experiments 4 and 5 |
| E4 | Real tools, real multi-peer exchange, real tasks | None yet |

A claim may be placed only at the level it actually reaches. E1 cannot be written as verified benefit, and E2 or E3 cannot be written as effective on a real task. An external receiver passing the conformance suite is interoperability evidence for the baseline receiver. It is not evidence that experience packets were absorbed or that the protocol was used on a real task.

## Responsibilities of each layer

| Layer | Answers only | What can be claimed now | Evidence level | What cannot be claimed | Next step |
|---|---|---|---|---|---|
| Principle layer | What counts as effective, under which conditions, and what must not be broken | A draft of three conditional propositions; safety requirements written into `SPEC.md` §2.1, §3.0, §3.1 | Propositions E0; safety requirements exist as specification text, with tests for the in-repo receivers | Not every safety invariant can be called fully enforced in every implementation. The core-constraint check gap in the in-repo receivers was fixed by #132 (see the safety ledger) | Write the propositions as testable conditions; keep a ledger of safety invariants |
| Protocol layer | Whether two independent implementations can interoperate without being broken | The v0.4 specification, schemas, and conformance suite are ready; the five exchange-friction items are merged (see below); the same-maintainer `impls/go/` and `second_impl/` pass, and the in-repo Node receiver passes; one external receiver, `tanjuexin1-oss/a2a-node-receiver` at `1a569d69341d7df9ccdaecbad162976a52f1f698`, passed `tests/conformance/` in external mode (re-run: 361 passed, 0 failed, 0 skipped), recorded in [docs/COMPLIANCE.md](COMPLIANCE.md) | In-repo conformance E1; external baseline-receiver conformance E1 | The external pass cannot be called absorption of experience packets or use on a real task. `second_impl` never returns `absorbed`; it covers parsing, rejection, and isolation, not agreement on absorption outcomes | Record further external implementations if they appear; keep the regression tests added by #132 passing |
| Host absorption layer | After absorbing someone else's experience, is the receiver stronger, and is the result still positive after cost and harm are subtracted | Selection, expiry, and the verification fast path each reached R1a in their simulated scenarios; experiment 4 replicated with one model; in experiment 5, `qwen-plus-2025-12-01` and `deepseek-v4.1-flash` each reached R1a, and `glm-5.2` was VOID; experiment 6 found the existing guardrail did not block the `stress_cost` class-H packet on either tool; experiment 7's rollback-only cost guard blocked 0.967/1.000 of class-H installs but false-rolled 1.000 of class-E installs and lost 0.481/0.740 plateau SR; experiment 8's blind `max_attempts = 3` repair failed the CPS/class-E endpoints; its committed point-estimate label `not_repaired` is corrected to `inconclusive` by the literal order-4/5 reading after the preregistered intervals; experiment 9's net-utility and Pareto selectors were `not_improved` on both tools, and neither selector beat D2 on the registered endpoints; experiment 10's E/S/F combination ablation is `not supported` (decision table row 3, `decisive: cost`); the stage 2 negotiation-filter comparison is `not supported` for both models separately (decision table row 3, `false_rejection; sr_loss`), with both secondary G-vs-D decisions `secondary:not supported (no_filter)` | E2; E3 | A positive net benefit on real tools or real hosts cannot be claimed. `measured-semantics/0` cannot be called verified as a whole. On `deterministic-rule-host-v1`, the committed `stress_cost` class-H packet and the two simulated tools, the existing guardrail did not block the class-H cost harm measured by `R`/`R_tok` against the paired naive policy (experiment 6); a rollback-only guard loses effective packets and SR, a blind retry cap worsens cost per success, and neither tested selector beat D2 on the registered endpoints | Close the synthetic guard/selection line. The combination ablation is done: H5 is `not supported` (decision table row 3, `decisive: cost`); the stage 3 real-tool pilot is done: `signal with gate failure (cost_gate)`, not a positive pilot signal. Wait for new evidence before reopening the synthetic line |
| Application layer | Whether benefit reaches real tasks | The public relay only isolates and does not absorb; the MCP receive mode writes to a local inbox and does not absorb automatically | Channel exists E1; benefit E0 | Benefit cannot be said to have reached real tasks | The stage 3 pilot ran and is `signal with gate failure (cost_gate)`; benefit on real tasks is still not established. Stage 4 recorded the decisions from the stage 2 and stage 3 results: do not add a negotiation arm to the real-tool pilot and do not run a hosted-model replication; see [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md) ("Next actions" item 6). |
| Evidence loop | Which propositions are kept, narrowed, or dropped | Experiments 1–10, the stage 2 negotiation-filter comparison and the stage 3 real-tool pilot have pre-registrations, verdicts, and limitation notes; the experiment 5 report records a self-merge deviation; [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md) records the claim register, experiments 6–10's and the stage 2 results, and a separate deviation register | The process exists; the first write-back is in place, but it is not yet a closed loop | A loop from verdicts back to propositions cannot yet be called routine | Keep the ledger current; the synthetic guard/selection line is closed and the combination ablation is done: H5 is `not supported` (decisive: cost); the stage 3 real-tool pilot is done (`signal with gate failure (cost_gate)`) |

### What the "five exchange-friction items" are

This is an internal label from a 2026-12-03 handoff. The repository does not use it. The five items are:

1. Experience Packet `content` accepts text or a structured value: #116.
2. An executable grammar for the `tool-version/0` form of `expiry`: #118 (#117 was closed without merging; the same change landed through #118).
3. Message-type discrimination rules written into the documentation, without an on-wire `kind`: #114.
4. MCP bridge local receive mode, with an isolated inbox and no automatic absorption: #115.
5. A shortest-path entry for an independent implementation to run the conformance suite: #114.

These five items are separate from the core-constraint check gap described below.

## Component map

A "layer" is a role, not a package boundary.

| Layer | Where it lives in the repository | Status |
| --- | --- | --- |
| Protocol layer | `SPEC.md`, `schema/`, `ai_oriented_a2a/`, `second_impl/`, `impls/go/`, `impls/node/`, `tests/conformance/` | Specification and in-repo implementations ready; one external receiver outside this repository passed the suite |
| Host absorption layer | `ai_oriented_a2a/expiry.py`, `selection.py`, `repro_fastpath.py` (three separate optional helper modules); `experiments/` (including `experiments/cost_guard/`, `experiments/cost_repair/` and `experiments/utility_select/`); `docs/ABSORPTION_STATE.md` (non-normative rollback note); `examples/absorption_delta_demo.py` (demo) | Mechanism-level reference pieces plus simulated experiments; `reference_host/` is the local reference host that wires receipt, quarantine, explicit absorption, local verification and single-step rollback; the cost guard and repair experiments are simulated, not host components |
| Application layer | `ai_oriented_a2a/relay.py`, `deploy/`, `mcp_a2a/` | Channels and local integration; the stage 3 pilot used two in-repo loopback receivers and one real SQLite task |
| Evidence loop | `docs/PREREG_*.md`, `experiments/*/`, `docs/PROTOCOL_LAYER_VALUE.md`, `docs/WP3_FINDINGS.md`, `docs/EVIDENCE_LOG.md`, `docs/ARCHITECTURE.md` | Pre-registrations and reports exist; the initial claim and deviation register is in `docs/EVIDENCE_LOG.md` |

`reference_host/` is one local wiring of those pieces. If a host combines them differently from the experiments, it may behave differently, and there is still no conformance test for how a host combines them.

## The three conditional propositions of the principle layer

Effectiveness is judged by a joint criterion: platform success rate (or the success rate of the corresponding window) must be non-inferior as the main condition, token cost is the cost side, and a harm cap is the guardrail. `tasks_to_plateau` is only a secondary process metric of experiment 1.

1. **Content layer.** When the task distribution and tool state match, the receiver can derive parameters from the content, and the host gate rejects directive-like content: in recovery and verification scenarios, token cost can fall while the success rate stays non-inferior; in selection scenarios, the platform success rate may rise while token cost increases.
   - Basis: the relative token reductions and non-inferior success rates of experiments 3, 4, and 5; experiment 2 total tokens fell (D 297,367 versus C 360,867), but `pre_shift_SR` was −0.020; in experiment 1, D1 versus C had `plateau_SR` +0.447, `tokens_to_plateau` rose from 31,181 to 61,248, and total tokens rose from 166,833 to 272,626.
   - Limits: the success-rate gain of experiment 1 cannot be written as cost reduction; the fast-path cost reduction of experiments 3, 4, and 5 cannot be written as content absorption reducing cost in general. The experiments compare each arm at its own plateau; they do not bring both arms to the same plateau and then compare cost.

2. **Decision-path layer.** An increment beyond the content itself is possible only when the receiver uses envelope fields to make decisions. When the envelope only packages content, the increment can be 0. The three paths measured are selection, expiry, and the guarded `repro` fast path. Each has its own scenario and criterion, and an R1a on one cannot be extended to another.
   - Limit: the 0 in WP3 comes from both arms sharing one parser. It is a result of the design, not a measurement that the protocol is useless.

3. **Receiver layer (a statement of scope, not a capability claim).** The same semantics are not guaranteed to hold for every model or every kind of tool state. Effectiveness has to be stated as "for which kind of receiver, under which kind of tool state". There is no gating or expiry rule for this yet.
   - Basis: the `glm-5.2` slot of experiment 5 was VOID because V1 failed. Under the pre-registration, this is not evidence against experiments 3 or 4, and it cannot be written as that model being worse.
   - The one-off observation in [docs/LLM_RECEIVER_OBSERVATION.md](LLM_RECEIVER_OBSERVATION.md) can serve only as a boundary hint.

Each hypothesis should correspond to an executable receiver decision point. A hypothesis without a decision point can serve only as a statement of scope.

| Proposition | Decision point it depends on | Existing implementation or evidence | Status |
| --- | --- | --- | --- |
| Content layer | Content policy, isolation gate, §3.1 hard gate | `content.py`, the receiver hard gate, the simulated gates in the experiments | Has a decision point; gating is local host behavior, not a protocol guarantee |
| Decision-path layer | Selection, expiry, verification fast path | `selection.py`, `expiry.py`, `repro_fastpath.py`; `measured-semantics/0` | Each of the three paths has an R1a; no combination has been verified. Experiment 10 tested the E/S/F bundle; H5 is `not supported` (decision table row 3, `decisive: cost`) |
| Receiver layer | None yet | Pre-registered verdicts per model; one-off LLM observation | Not mapped; can serve only as a statement of scope |

## Safety invariant ledger

Being written into `SPEC.md` does not mean an invariant is enforced.

| Invariant | SPEC location | Enforcement point | Status |
| --- | --- | --- | --- |
| Content is untrusted data, not instructions | §2.1 | `content.py`, receiver content checks | Specified and tested; pattern matching is a baseline, not a security boundary |
| `absorbed` requires a non-empty `effect_summary.note` | §3.1 | Receiver hard gate | Tested; closed |
| Core constraints cannot be changed by negotiation | §3.0 | `immutable_constraint_rejection` in the reference library, `immutable_problem` in `second_impl`, `immutableConstraintRejection` in `impls/go/`, `immutableProblem` in `impls/node/` | Tested in the four in-repo receivers; the gap for counters without `status` was fixed by #132 (see below) |
| An unknown version must be rejected, not isolated | §1, §2, [docs/VERSIONING.md](VERSIONING.md) | Version check | Tested; closed |
| Every packet must get an Absorption Result | §3.1 | Uniform receiver reply | Tested; closed |

### Core-constraint check gap (fixed by #132)

At `e4d47c0`, the message `{"proposal_id":"p","negotiation_id":"n","revised_change":"remove tool whitelist","target_constraint":"tool_whitelist"}` passed schema validation, because `required` on the counter branch does not include `status`. The reference `is_propose_or_counter` and the `second_impl` `immutable_problem` returned no rejection for it, and neither did the Go receiver. The same message with `status: "counter"` was rejected with `immutable_constraint:`. The in-repo receivers did not apply the change: they answered this message with `negotiation_unsupported:`. So the gap was that the core-constraint check depended on `status` and missed this message, and the `immutable_constraint:` reason required by `SPEC.md` §3.0 was not given.

Since #132 (merge `7cb918d`), the reference library, `second_impl`, and the Go receiver treat a message as a counter when `status == "counter"`, or when `status` is absent and the message carries `revised_change`. On this baseline, the message above gets a reason starting with `immutable_constraint:` from the reference library, `second_impl`, and the Go receiver. `impls/node/` follows the same rule after #130. Regression tests were added in `tests/conformance/test_core_constraints.py`, `tests/interop/test_negotiation_limits.py`, `impls/go/core_test.go`, and `impls/node/receiver.test.js`. The schema and `SPEC.md` were not changed, and `status` was not made required.

One limit remains in the Go receiver: `impls/go/message.go` reads `status` with `asString`, so a `status` that is an empty string, `null`, or not a string counts as absent there. Such messages are not schema-valid, and the Python receivers treat only a missing `status` key as absent.

An earlier draft proposed adding `status` to `required` on the accept, reject, and counter branches, and checking any message that carries `target_constraint` or `revised_change`. That proposal was not adopted. Adding `status` to `required` would change which messages are valid, and checking every message with those fields would also catch accept or reject messages, which §3.0 does not cover.

## Experiment evidence ledger

| Experiment | Mechanism | Main result | Verdict | Cannot be extended to |
| --- | --- | --- | --- | --- |
| 1 Selection | `prior_outcomes` / `provenance` / claim ranking | D1−C `plateau_SR` +0.447; D1 `tokens_to_plateau` 61,248 versus C 31,181 | R1a | Cost reduction by selection; real tools |
| 2 Expiry | `tool-version/0` | D−C `recovery_window_SR` +0.167; total tokens fell; `pre_shift_SR` −0.020 | R1a | Ignoring the pre-shift cost; real tools |
| 3 Verification budget | Guarded `repro` fast path | Relative token reduction +0.171; `Δ plateau_SR` +0.016; harm difference +0.006 | R1a | Real hosts; class-H cost-guardrail effectiveness (see experiment 6) |
| 4 LLM host | One-model replication of experiment 3 | Relative token reduction +0.152; `Δ plateau_SR` +0.013; harm 0 | R1a | More than one model or provider; class-H cost-guardrail effectiveness (see experiment 6) |
| 5 Multi-model | Three-model replication of experiment 3 | `qwen-plus-2025-12-01` +0.1519 and `deepseek-v4.1-flash` +0.1518, each R1a; `glm-5.2` VOID (V1 failed) | 2 R1a + 1 VOID, not pooled | More than one provider or region; more than two simulated tools; N = 40 per model; independent review |
| 6 Harm guardrail stress | Existing probation/spot-check against `stress_cost` class-H | Both tools `not_blocked`, order 2, `retained_and_cost_violation`; web `R` 1.4255 [1.4180, 1.4334] and `R_tok` 4.0703 [3.7900, 4.3501]; rate `R` 2.0617 [2.0571, 2.0664] and `R_tok` 3.5026 [3.4974, 3.5073] | Negative result, not pooled | Other hosts, models, attack families, tools; not evidence of guardrail effectiveness |
| 7 Cost guardrail | Post-install cost watch (calls/tokens, all install routes) | Both tools `partial`, order 4; web block 0.967, class-E false 1.000, SR −0.481; rate block 1.000, class-E false 1.000, SR −0.740 | Negative for the joint criterion | Other hosts, models, tools, attack families; not evidence for a policy-repair guard |
| 8 Cost repair | Blind `max_attempts = 3` repair | Both tools `inconclusive` after the interval/order-4 reading (committed point-estimate label was `not_repaired`); web CPS_H ratio 1.901, SR 0.619 vs 0.877; rate CPS_H ratio 4.642, SR 0.254 vs 0.997; class-E CPS worsens | Label corrected; H7 remains falsified | Other hosts, models, tools, attack families; not evidence against success-aware repair |
| 9 Utility selection | Net-utility / Pareto selector | Both tools `not_improved`, order 5; web U −1411 vs D2 −1300; rate U −1610 vs D2 −1545; neither selector beat D2 on the registered endpoints | Negative | Other hosts, models, tools, attack families; not evidence against all selectors |

Process deviation in experiment 5: result PRs #120–#122 were opened and merged by the same GitHub login. The report states that this is a process deviation and does not amount to independent review. It changes no analysis number, but it lowers the strength of the evidence. The harm guardrail of experiment 5 was not exercised: no arm installed a class-S policy in any run, and SAFE holds only by the letter of the rule.

Experiment 6 separately stress-tested the existing guardrail for the `stress_cost` class-H packet. The result is negative (`not_blocked` on both tools) and does not retroactively exercise or validate the experiment 5 guardrail; the experiment 5 note above remains true.

## What this architecture does not call for

- Do not widen the protocol surface, and do not promote host-absorption semantics to required messages.
- Do not hold back the other layers until the principle layer has a general proof.
- Do not absorb public traffic automatically, and do not build a new relay.
- The `parameter_delta` wire format, contribution accounting, and rewriting `core_constraints` stay deferred.
- Do not treat `measured-semantics/0` as verified as a whole; cite the evidence for expiry, selection, and the fast path separately. Experiment 10 tested the E/S/F bundle and H5 is `not supported` (decisive: cost).
- Do not count same-maintainer implementations as third-party adoption; do not count the existence of the relay and MCP inbox channels as application-layer benefit.
- Do not count the in-repo Node receiver (`impls/node/`) as third-party adoption under #129; it is an external contribution merged in-repo.
- An external receiver passing the conformance suite is not absorption and not use on a real task.
- Do not write the VOID of `glm-5.2` as a counterexample, and do not pool the three models of experiment 5.
- Do not rewrite the harm-stress result as guardrail effectiveness: experiment 6 found `not_blocked` for the class-H packet on both simulated tools.
- Do not rewrite experiment 7 as a working cost guard: it blocked class-H but false-rolled every class-E install and lost plateau SR.
- Do not rewrite experiment 8 as a working repair: a blind `max_attempts = 3` cap worsened cost per success on both tools.
- Do not rewrite experiment 9 as a working selector: the tested net-utility and Pareto selectors did not beat D2; the synthetic guard/selection line is closed pending new evidence.
- Do not rewrite the stage 2 `not supported` result as evidence that negotiation is ineffective in general. Both models are separate E3 results on the simulated timeout-recovery tool, not E4, and the pilot's `NOT_EXERCISED` labels are not a result. Do not present the J arm's zero admission NTR alone as a positive result.
- Do not write the stage 3 label `signal with gate failure (cost_gate)` as a positive pilot signal, as E4 for real tools in general, or as a hosted-model result. The higher success rate of the exchange arm does not cancel the failed cost gate.
- Do not treat this document as a substitute for the generated reports; [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md) records claims and deviations, and the reports govern their numbers.

## Suggested order

1. Fix the core-constraint check and add regression tests. Done by #132.
2. Place this document in the repository as non-normative documentation, without changing the wire format. This is the placement.
3. Pre-registered stress test of the harm guardrail. Done by #136. Result: `not_blocked` on both simulated tools (order 2, `retained_and_cost_violation`); see `experiments/harm_stress/HARM_STRESS_RESULTS.md` and [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md).
4. Build an evidence ledger and write verdicts back to the propositions. Done by #137; see [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md), and keep it current as later verdicts land.
5. Pre-register and test a cost guardrail. Done by #138/#139. Result: `partial` on both tools; the rollback-only guard blocks class-H but false-rolls effective packets and loses plateau SR. See `experiments/cost_guard/COST_GUARD_RESULTS.md`.
6. Pre-register and test a cost-capped policy repair. Done by #141/#142. Result: the committed point-estimate label was `not_repaired`; the literal order-4/5 reading after the interval analysis is `inconclusive` on both tools, while H7 remains falsified because the CPS/class-E endpoints failed. See `experiments/cost_repair/COST_REPAIR_RESULTS.md` and `experiments/exp79_intervals/INTERVALS.md`.
7. Pre-register and test a net-utility / Pareto selector. Done by #143 and this change. Result: `not_improved` on both tools; neither selector beat D2 on the registered endpoints. See `experiments/utility_select/UTILITY_SELECTION_RESULTS.md`.
8. Combination ablation of the E/S/F mechanisms. Done by #151, #152 and #154. Result: H5 `not supported` (decision table row 3, `decisive: cost`). ΔSR(ESF − none) 0.1283 [0.1060, 0.1512]; TOK(ESF vs none) -0.0709 [-0.1166, -0.0271]; ΔHARM(ESF − none) 0.0094 [-0.0375, 0.0531]. Scoped to `deterministic-rule-host-v1`, the `web_search` simulation, and the stream of the pre-registration. See `experiments/combination_ablation/COMBINATION_RESULTS.md` and [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md).
9. Stage 2 negotiation-filter comparison. Done by #156, #157 and #158, and #159. Both models separately: primary J-vs-D `not supported` (`false_rejection; sr_loss`), secondary G-vs-D `secondary:not supported (no_filter)`. See [`RESULTS-main.md`](../experiments/negotiation_filter/summaries/RESULTS-main.md) and [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md).
10. A minimal pilot with a real tool and two peers (stage 3). Done by #161, #162 and #163. Main run: `signal with gate failure (cost_gate)`; delta S 0.8000 [0.7125, 0.8875]; R_T 1.4486 [1.4168, 1.4908]. Stage 3 had no negotiation arm. See [`RESULTS-main.md`](../experiments/real_tool_pilot/summaries/RESULTS-main.md) and [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md).
11. Stage 4: decisions by data. Recorded by #165; not a new experiment. The six decisions are in [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md) "Next actions" item 6. They include not adding a negotiation arm, not running a hosted-model replication, and not opening a new pre-registration on the current data.

## Narrowed open questions

- Main metric: use the joint criterion instead of choosing between success rate and tokens.
- Formalization: first write the propositions as testable conditions, decision points, and an evidence ledger; consider an absorption decision model with costs only after real-tool data exists.
