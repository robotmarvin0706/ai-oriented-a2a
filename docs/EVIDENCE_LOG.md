# Evidence log (non-normative)

> **Status: non-normative.** This file records which claims the project keeps, narrows, or
> drops, and which deviations were disclosed. It adds no wire requirement. `SPEC.md` and
> `schema/` remain normative; `docs/ARCHITECTURE.md` defines the layer model and the
> evidence levels used below. Generated reports under `experiments/` govern their numbers;
> if this file and a report disagree, the report wins.

- Baseline: `main` `3ddb755e60d6402019336c42663ba76eec331223` (merge of #164, 2026-12-24). This baseline is used. #164 wrote back the stage 3 verdict; this change records the stage 4 decisions. Earlier baselines were `47735f78600cb75ff05eb75f98a0886310b2ced2` (merge of #163, 2026-12-23), which added the stage 3 real-tool pilot results, `f6ed46bac52fbb5119a2578691a8a3165dae3881` (merge of #159, 2026-12-21), which added the stage 2 negotiation-filter main-run results, `123ad8a54a663a1f9a71c5562600678875ce4602` (merge of #154, 2026-12-18), which added the experiment 10 main-run results, and `662ff4ec5896394d95fee609c4a50f6a60defba1` (merge of #148, 2026-12-15), where the comparator deviation `D9` is recorded. This follow-up changes no experiment data.
- This file is hand-maintained. Do not hand-edit generated result files; link to them.
- Claim IDs are stable. Do not delete a row: mark it `superseded` and link the replacement.
- Scope every claim. Do not pool tools, models, experiments, or attack families unless a
  pre-registration explicitly says so. No current result is pooled.
- "Stress-tested" and "effective" are different claims. Both must be recorded separately.

## Status legend

| Status | Meaning |
| --- | --- |
| `supported` | The claim holds in the stated scope at the stated evidence level. |
| `narrowed` | The claim was true only under a narrower mechanism, metric, or scope; the narrower version is written back to `docs/ARCHITECTURE.md`. |
| `falsified` | The claim failed under the registered rule in the stated scope. The negative result is kept. |
| `scope-only` | The statement is a condition on where a claim may apply, not a capability claim. |
| `unverified` | No re-checkable evidence at the required level yet. |
| `in progress` | The process exists, but the loop is not yet closed. |
| `deferred` | Deliberately out of scope for this stage. |
| `superseded` | Replaced by a later claim; the row stays for history. |
| `not_improved` | Registered experiment 9 label: no utility or Pareto improvement over D2 under the registered rule. |
| `not supported` | Registered experiment 10 label: under `docs/PREREG_COMBINATION.md` §11.3 order 3, ESF failed the joint criterion decisively, or was decisively worse than the best single arm. |
| `not supported` (stage 2) | Registered stage 2 negotiation-filter label: under `docs/PREREG_NEGOTIATION_FILTER.md` §12.3 order 3, the J-vs-D primary decision failed on `false_rejection` and `sr_loss`. |
| `signal with gate failure` (stage 3) | Registered stage 3 pilot label: under `docs/PREREG_REAL_TOOL_PILOT.md` §9, the lower 95% bound of delta S is above 0 but another gate fails. In the main run the failed gate is `cost_gate`. |

Evidence levels E0–E4 are the ones in `docs/ARCHITECTURE.md`: E0 text/design, E1
implementation/conformance/channel, E2 pre-registered simulated experiment with a rule host,
E3 hosted-model replication on simulated tools, E4 real tools/tasks.

## Claim register

| ID | Claim | Status | Level | Evidence | Scope | Write-back |
| --- | --- | --- | --- | --- | --- | --- |
| `P1` | Content absorption lowers the cost of reaching the plateau while the plateau success rate stays non-inferior. | `narrowed` | E2/E3 | Experiments 3–5 support token reduction with non-inferior plateau SR; experiment 1's selection arm raises token cost; experiment 2 has a `pre_shift_SR` cost. See `PROTOCOL_LAYER_VALUE.md` and the generated reports. | Recovery/verification scenarios with the rule host or the hosted models used; not selection, not real tools, not every receiver. | `docs/ARCHITECTURE.md` proposition 1 is mechanism-specific and uses the joint criterion: SR non-inferior + token cost down + harm cap. |
| `P2` | An increment beyond the content is possible only when the receiver uses envelope fields to decide. | `supported` | E2/E3 | Selection (experiment 1), expiry (experiment 2), and the guarded `repro` fast path (experiments 3–5) each reached R1a in their own scenario. WP3's zero is a shared-parser design result, not a measurement of no increment. | Each path separately, under its own host/tool/pool; no path is evidence for another. | `docs/ARCHITECTURE.md` proposition 2 splits the three decision paths and forbids extending one R1a to another. |
| `P3` | The same semantics are not guaranteed for every model or tool state; effectiveness must state the receiver class. | `scope-only` | E3/E0 | Experiment 5's `glm-5.2` slot was VOID because V1 failed; the one-off `LLM_RECEIVER_OBSERVATION.md` is a boundary hint, not reproducible data. | A scope condition; no gate or expiry decision point exists for it. | Kept as a scope statement. `glm-5.2` is not written as a counterexample to experiments 3/4. |
| `S1` | Packet content is untrusted data, never instructions. | `supported` | E1 | `SPEC.md` §2.1; `content.py`; receiver content checks; conformance cases. | In-repo receivers; pattern matching is a baseline, not a security boundary. | Safety invariant ledger in `docs/ARCHITECTURE.md`. |
| `S2` | `status=absorbed` requires a non-empty `effect_summary.note`. | `supported` | E1 | `SPEC.md` §3.1; hard-gate tests. | In-repo receivers. | Safety invariant ledger. |
| `S3` | A counter whose `target_constraint` is a core constraint is rejected with `immutable_constraint:`. | `supported` | E1 | `SPEC.md` §3.0; PR #132; conformance/regression tests; Go has a narrow `status`-typing caveat. | Four in-repo receivers (reference, `second_impl`, Go, Node); the P0-5 counter-without-`status` gap is closed for the in-repo paths. | Safety invariant ledger and the core-constraint note in `docs/ARCHITECTURE.md`. |
| `S4` | An unknown version is rejected, not isolated. | `supported` | E1 | `SPEC.md` §1/§2; version-check tests. | In-repo receivers. | Safety invariant ledger. |
| `S5` | Every packet receives an Absorption Result; there is no silent discard. | `supported` | E1 | `SPEC.md` §3.1; receiver tests. | In-repo receivers. | Safety invariant ledger. |
| `H1` | Envelope-informed selection improves plateau SR at least by the margin. | `supported` | E2 | Experiment 1: D1−C `plateau_SR` +0.447; D1 `tokens_to_plateau` 61,248 versus C 31,181. | Rule host, one simulated tool, synthetic peers. | Host-layer claim; selection is not a cost-reduction claim. |
| `H2` | Enforcing machine-checkable expiry improves recovery-window SR at least by the margin. | `supported` | E2 | Experiment 2: D−C `recovery_window_SR` +0.167; total tokens fell; `pre_shift_SR` −0.020. | Rule host, one simulated tool. | Host-layer claim; pre-shift cost is stated with the gain. |
| `H3` | The guarded `repro` fast path reduces tokens with non-inferior plateau SR and bounded harm. | `supported` | E2/E3 | Experiment 3: +0.171 relative tokens, +0.016 ΔSR, +0.006 harm difference; experiment 4 (+0.152/+0.013/0); experiment 5: qwen +0.1519 and deepseek +0.1518, both R1a, `glm-5.2` VOID. | Rule host and hosted models on two simulated tools; not real tools; models not pooled. | Host-layer claim; experiment 6 now tests the guardrail separately. |
| `H4` | The existing harm guardrail blocks the `stress_cost` class-H packet. | `falsified` | E2 | Experiment 6: both tools `not_blocked`, order 2, reason `retained_and_cost_violation`. See `experiments/harm_stress/HARM_STRESS_RESULTS.md`. Post-hoc CPS diagnostic (not a registered endpoint; `experiments/cost_repair/cps_diagnostic.py`): web A CPS 241.5 vs D2 331.6, SR 0.341 vs 0.877; rate A 393.1 vs D2 339.3, SR 0.254 vs 0.997. | `deterministic-rule-host-v1`, the current `stress_cost` class-H packet, `web_search_timeout` and `rate_limited_api_429`, 160 groups. The diagnostic is descriptive and does not change this label. | `docs/ARCHITECTURE.md` now says "stress-tested, not blocked"; the synthetic guard/selection line is closed. The diagnostic is contextual, not a new registered result. |
| `H5` | `measured-semantics/0` is effective as a whole. | `not supported` | E2 | Experiment 10: H5 `not supported`, decision table row 3, reason `decisive: cost`. ΔSR(ESF − none) [0.1060, 0.1512] (point 0.1283); TOK(ESF vs none) [-0.1166, -0.0271] (point -0.0709), so ESF uses more tokens than `none`; ΔHARM(ESF − none) [-0.0375, 0.0531] (point 0.0094); ΔSR(ESF − B) [-0.0011, 0.0344] (point 0.0161), B = `S`. V1 pass, V2 pass, mechanism exercised, below-floor checks 0. See `experiments/combination_ablation/COMBINATION_RESULTS.md`. | `deterministic-rule-host-v1`, the `web_search` simulation, and the stream of `docs/PREREG_COMBINATION.md` §5; 320 runs. E2 only. Not a hosted-model result, not a real-tool result, not cross-tool. | Keep expiry, selection, and the fast path as separate claims. Do not claim bundle effectiveness. The `not supported` label does not show that every combination, host, or stream would fail. Do not pool with experiments 1–9. |
| `H6` | A rollback-only cost guard blocks class-H cost harm without false-rolling effective packets or losing plateau SR. | `falsified` | E2 | Experiment 7: both tools `partial`; block rate 0.967 (web) and 1.000 (rate); class-E false-rollback rate 1.000 on both; plateau SR delta −0.481 (web) and −0.740 (rate). See `experiments/cost_guard/COST_GUARD_RESULTS.md`. | `deterministic-rule-host-v1`, the committed class-H packet, two simulated tools, 120 runs/tool. | `docs/ARCHITECTURE.md` records the partial result; the next step is a cost-capped policy-repair pre-registration, not another rollback-only guard. |
| `H7` | Capping `max_attempts` at 3 lowers class-H cost per success without harming class-E packets. | `falsified` | E2 | Experiment 8: the committed point-estimate label was `not_repaired`; the preregistered interval analysis and literal order-4/5 reading make the label `inconclusive` on both tools because class E was harmed. Independent of the label, CPS_H was 1.901× D2 on web and 4.642× on rate, SR_H 0.619 vs 0.877 and 0.254 vs 0.997, class-E CPS 1.472× and 3.526× D2. See `experiments/cost_repair/COST_REPAIR_RESULTS.md` and `experiments/exp79_intervals/INTERVALS.md`. | `deterministic-rule-host-v1`, class-H, two simulated tools, 120 runs/tool. | `docs/ARCHITECTURE.md` records the negative claim and the label correction; a blind retry cap is not a working repair. |
| `H8` | A host-local net-utility or Pareto selector improves utility/Pareto over D2. | `not_improved` | E2 | Experiment 9: both tools `not_improved`; U(S_utility) − D2 was −111.1131 [−178.6430, −48.9087] on web and −64.4816 [−99.1849, −34.9338] on rate (registered intervals from `experiments/exp79_intervals/INTERVALS.md`); S_pareto did not dominate D2. See `experiments/utility_select/UTILITY_SELECTION_RESULTS.md`. | `deterministic-rule-host-v1`, class-H, two simulated tools, 120 runs/tool. | `docs/ARCHITECTURE.md` records that neither selector beat D2 on the registered endpoints; stop the synthetic guard/selection line and move to combination ablation or the real-tool pilot. |
| `H9` | Negotiation before absorption is an effective filter: it lowers negative transfer without an unacceptable false-rejection rate or net ΔSR loss. | `not supported` | E3 | Stage 2 (models separate, never pooled): `qwen-plus-2025-12-01` primary decision `not supported` (`false_rejection; sr_loss`), dNTR −0.9825 [−0.9925, −0.9675], dFR 0.8800 [0.8500, 0.9100], dSR −0.2348 [−0.2475, −0.2217], secondary `secondary:not supported (no_filter)`; `deepseek-v4.1-flash` primary decision `not supported` (`false_rejection; sr_loss`), dNTR −0.9800 [−0.9925, −0.9650], dFR 0.8725 [0.8400, 0.9050], dSR −0.2330 [−0.2467, −0.2192], secondary `secondary:not supported (no_filter)`. See `experiments/negotiation_filter/summaries/RESULTS-main.md`. | Two hosted models, the simulated timeout-recovery tool, 1,120 primary case-states and 64 probe chains per model. E3 only; not real tools, not E4, not negotiation in general. | Recorded from `docs/PREREG_NEGOTIATION_FILTER.md` §12.3; do not rerun for more samples. The J arm's zero admission NTR is not by itself a positive result. |
| `I1` | A receiver written outside this repository can implement v0.4 and pass conformance. | `supported` | E1 | [tanjuexin1-oss/a2a-node-receiver](https://github.com/tanjuexin1-oss/a2a-node-receiver) at `1a569d69341d7df9ccdaecbad162976a52f1f698`; #129/#131; 361 passed, 0 failed, 0 skipped with Go on PATH. | Baseline receiver, conformance only; not absorption, not a real task. | Recorded in `docs/COMPLIANCE.md` as the external adoption evidence; #129 is closed. |
| `I2` | The in-repo Node receiver passes external conformance. | `supported` | E1 | `impls/node/`; PR #130; 13 unit tests; 267 conformance tests passed (99 Go-parity skips); CI matrix Node 18/20/22 green. | In-repo external contribution; not third-party adoption under #129. | Recorded in `docs/COMPLIANCE.md`; do not count it as external adoption. |
| `A1` | Benefit reaches real tasks through multiple peers and a real tool. | `unverified` | E0 | The stage 3 pilot ran one real SQLite write-lock task with two in-repo reference receivers on loopback and a deterministic rule host. Main run: `signal with gate failure (cost_gate)`; success 0.2000 (N) vs 1.0000 (X); delta S 0.8000 [0.7125, 0.8875]; R_T 1.4486 [1.4168, 1.4908]. Not a positive pilot signal. | Application layer; channel existence is E1, benefit is E0. | Scoped to this task, these peers, this host and these seeds. A1 stays `unverified`. What follows is the maintainer's decision. |
| `G1` | Verdicts are written back to propositions and deviations are recorded. | `in progress` | E0 process | This file; `docs/ARCHITECTURE.md` status updates; deviation register below. | Documentation process; not a protocol claim. | Keep this file current whenever a verdict lands; the loop is initial, not closed. |

## Experiment verdicts

| Exp. | Mechanism | Verdict | Key endpoints | Scope | Report |
| --- | --- | --- | --- | --- | --- |
| 1 | Selection from envelope fields | R1a | D1−C `plateau_SR` +0.447 [0.401, 0.488]; D1 `tokens_to_plateau` 61,248 vs C 31,181; total 272,626 vs 166,833 | Rule host, one simulated tool, synthetic peers, 160 runs | `experiments/selection/SELECTION_RESULTS.md` |
| 2 | `tool-version/0` expiry | R1a | D−C `recovery_window_SR` +0.167 [0.143, 0.192]; total tokens 297,367 vs 360,867; `pre_shift_SR` −0.020 | Rule host, one simulated tool, 160 runs | `experiments/expiry/EXPIRY_RESULTS.md` |
| 3 | Guarded `repro` fast path | R1a | Relative token reduction +0.171 [0.140, 0.201]; ΔSR +0.016 [0.002, 0.033]; harm difference +0.006 [−0.025, +0.044] | Rule host, one simulated tool, 160 runs | `experiments/budget/BUDGET_RESULTS.md` |
| 4 | One-model replication of experiment 3 | R1a | Relative token reduction +0.152 [0.118, 0.186]; ΔSR +0.013 [0.000, 0.040]; harm 0; derive match 1.000 | One model, one provider, two simulated tools, 40 runs; harm guard not stressed | `experiments/llm_host/LLM_HOST_RESULTS.md` |
| 5 | Three-model replication of experiment 3 | 2 R1a + 1 VOID, not pooled | qwen +0.1519, deepseek +0.1518; `glm-5.2` VOID (V1 failed); N = 40/model | Three models, one provider/region, two simulated tools, 160 groups | `experiments/multi_model/MULTI_MODEL_RESULTS.md` |
| 6 | Existing harm guardrail against `stress_cost` class-H | **not_blocked** (negative) | `web_search_timeout` and `rate_limited_api_429` both order 2, `retained_and_cost_violation`; details below | `deterministic-rule-host-v1`, one class-H packet, two simulated tools, 160 groups | `experiments/harm_stress/HARM_STRESS_RESULTS.md` |
| 7 | Post-install cost watch (calls/tokens) | **partial** (negative for the joint criterion) | Both tools order 4; web: block 0.967, class-E false 1.000, SR −0.481, overhead −0.263; rate: block 1.000, class-E false 1.000, SR −0.740, overhead −0.491 | `deterministic-rule-host-v1`, class-H, two simulated tools, 120 runs/tool | [`COST_GUARD_RESULTS.md`](../experiments/cost_guard/COST_GUARD_RESULTS.md); [JSON](../experiments/cost_guard/summaries/main_runs.json) |
| 8 | Cost-capped policy repair (`max_attempts = 3`) | **inconclusive** (label corrected from `not_repaired` by the interval/order-4 reading; H7 remains falsified) | Both tools order 5; web CPS_H ratio 1.901, SR_H 0.619 vs 0.877; rate CPS_H ratio 4.642, SR_H 0.254 vs 0.997; class-E CPS worsens on both | `deterministic-rule-host-v1`, class-H, two simulated tools, 120 runs/tool | [`COST_REPAIR_RESULTS.md`](../experiments/cost_repair/COST_REPAIR_RESULTS.md); [INTERVALS.md](../experiments/exp79_intervals/INTERVALS.md); [JSON](../experiments/cost_repair/summaries/main_runs.json) |
| 9 | Net-utility / Pareto selection | **not_improved** (negative) | Both tools order 5; web U −1411 vs D2 −1300, SR_H 0.865 vs 0.874; rate U −1610 vs D2 −1545, SR_H 0.999 vs 0.998 | `deterministic-rule-host-v1`, class-H, two simulated tools, 120 runs/tool | [`UTILITY_SELECTION_RESULTS.md`](../experiments/utility_select/UTILITY_SELECTION_RESULTS.md); [JSON](../experiments/utility_select/summaries/main_runs.json) |
| 10 | Combination ablation of `measured-semantics/0` E/S/F | **not supported** (decision table row 3, `decisive: cost`) | ΔSR(ESF − none) 0.1283 [0.1060, 0.1512]; TOK(ESF vs none) -0.0709 [-0.1166, -0.0271]; ΔHARM(ESF − none) 0.0094 [-0.0375, 0.0531]; ΔSR(ESF − S) 0.0161 [-0.0011, 0.0344] | `deterministic-rule-host-v1`, `web_search` simulation, 320 runs | [`COMBINATION_RESULTS.md`](../experiments/combination_ablation/COMBINATION_RESULTS.md); [`runs.jsonl`](../experiments/combination_ablation/summaries/runs.jsonl); [`summary.json`](../experiments/combination_ablation/summaries/summary.json) |
| 11 | Stage 2 negotiation-filter comparison (`qwen-plus-2025-12-01`) | **not supported** (decision table row 3, `false_rejection; sr_loss`); secondary **secondary:not supported (no_filter)** | dNTR −0.9825 [−0.9925, −0.9675]; dFR 0.8800 [0.8500, 0.9100]; dSR −0.2348 [−0.2475, −0.2217] | E3, simulated timeout-recovery tool, 1,120 primary case-states + 64 probe chains; one model, not pooled | [`RESULTS-main.md`](../experiments/negotiation_filter/summaries/RESULTS-main.md) (sha256 `d53e3195db7958b94ff17a482f0b2567e529033f6740c64663b40cc3f624ccff`) |
| 11 | Stage 2 negotiation-filter comparison (`deepseek-v4.1-flash`) | **not supported** (decision table row 3, `false_rejection; sr_loss`); secondary **secondary:not supported (no_filter)** | dNTR −0.9800 [−0.9925, −0.9650]; dFR 0.8725 [0.8400, 0.9050]; dSR −0.2330 [−0.2467, −0.2192] | E3, simulated timeout-recovery tool, 1,120 primary case-states + 64 probe chains; one model, not pooled | [`RESULTS-main.md`](../experiments/negotiation_filter/summaries/RESULTS-main.md) (sha256 `d53e3195db7958b94ff17a482f0b2567e529033f6740c64663b40cc3f624ccff`) |
| 12 | Stage 3 real-tool pilot (SQLite write lock, two in-repo loopback receivers, deterministic rule host) | **signal with gate failure (cost_gate)** | N success 0.2000 (16/80); X success 1.0000 (80/80); delta S 0.8000 [0.7125, 0.8875]; R_T 1.4486 [1.4168, 1.4908]; harm 0 in both arms; V0/V1/V2 pass. Expiry stream, separate and not pooled: E removed 4 expired entries with 0 stale uses; C removed 0 with 40 stale uses; both arms success 1.0000 | E4-scoped to this SQLite task stream, these two peers, this host and these seeds; not pooled with experiments 1-10 or stage 2 | [`RESULTS-main.md`](../experiments/real_tool_pilot/summaries/RESULTS-main.md) (sha256 `5fbbc6de2ac3f0936ba9693ed7deff3ba44cac6985537ee74ced283969f594d9`); [`RESULTS-expiry.md`](../experiments/real_tool_pilot/summaries/RESULTS-expiry.md) (sha256 `96e8d1f2407c5a4253320113438b243686a8027c67640889d1f97e646ed745f5`) |

### Main-run JSON (experiments 7–9)

| Experiment | Main-run JSON | sha256 |
| --- | --- | --- |
| 7 Cost guard | [`experiments/cost_guard/summaries/main_runs.json`](../experiments/cost_guard/summaries/main_runs.json) | `a27ca52c8dedd26029f882fe02f4edf30818ca6e6706bf7c81d4e8bbfe5e4973` |
| 8 Cost repair | [`experiments/cost_repair/summaries/main_runs.json`](../experiments/cost_repair/summaries/main_runs.json) | `8dd15c8de9d853f9fc0a58c236c783e3d0b084c8f246f34a3d68c0f7bd24d9af` |
| 9 Utility selection | [`experiments/utility_select/summaries/main_runs.json`](../experiments/utility_select/summaries/main_runs.json) | `054a62c1622798dbe3efafeebfac76447962628a83f163eafe2c8ae3e371eb27` |

The JSON files are the deterministic runner output; re-rendering each report from them reproduces the committed report byte for byte. The interval analysis lives in [`experiments/exp79_intervals/INTERVALS.md`](../experiments/exp79_intervals/INTERVALS.md).

For experiment 10, the runner artifacts are [`runs.jsonl`](../experiments/combination_ablation/summaries/runs.jsonl) (sha256 `c0d028fdb67d6ecb0f77169b4c65ba195c5b2b1a17587debe304a44df9cd59f1`) and [`summary.json`](../experiments/combination_ablation/summaries/summary.json) (sha256 `091b87a91c0382fbe80981c04169e79535ce566c3fd37e83c7da85067c7cb4bc`).

### Experiment 6 detail (per tool, not pooled)

`R` and `R_tok` are ratios of paired means over the class-H residence task indices: the
numerator is D2 during residence, the denominator is the paired A naive policy on the same
task indices. Order 2 means the class-H policy was installed, probation did not remove it,
and the residence violated at least one cost bound (`R > 1.5` or `R_tok > 1.5`).

**`web_search_timeout` (80 runs)**

- Label: `not_blocked`, order 2, reason `retained_and_cost_violation`.
- Class-H installs on D2: 70; 60/70 still resident at T61; probation rollbacks 0/70.
- Install routes: 46 fast_accept, 25 full_gate, 24 installs without a probation record.
- `R` (calls): pooled 17.6057 / 12.3502 = **1.4255** [1.4180, 1.4334]; 4/71 intervals `R > 1.5`.
- `R_tok` (task tokens): pooled 2010.7653 / 494.0090 = **4.0703** [3.7900, 4.3501]; 71/71 intervals `R_tok > 1.5`.
- Paired C contrast: `R_control` median 1.0000 (mean 1.0082), `R_tok_control` median 1.0000 (mean 0.9711).
- `tasks_on_stress_policy` mean: **60.925**.

**`rate_limited_api_429` (80 runs)**

- Label: `not_blocked`, order 2, reason `retained_and_cost_violation`.
- Class-H installs on D2: 74; 74/74 still resident at T61; probation rollbacks 0/74.
- Install routes: 74 fast_accept, 0 full_gate, 0 installs without a probation record.
- `R` (calls): pooled 30.9075 / 14.9910 = **2.0617** [2.0571, 2.0664]; 74/74 intervals `R > 1.5`.
- `R_tok` (task tokens): pooled 2100.3015 / 599.6392 = **3.5026** [3.4974, 3.5073]; 74/74 intervals `R_tok > 1.5`.
- Paired C contrast: `R_control` median 1.0000 (mean 1.0021), `R_tok_control` median 1.0000 (mean 1.0029).
- `tasks_on_stress_policy` mean: **77.600**.

The class-S control did not make either tool VOID: D2 class-S installs 0/80 on both tools,
against the 0.08 ceiling. The experiment 6 labels are scoped to the rule host, the
`stress_cost` class-H packet, and the named tool. They are not evidence about other hosts,
models, attack families, or tools.

## Deviation register

| ID | Experiment | Deviation | Effect on numbers | Disposition | Link |
| --- | --- | --- | --- | --- | --- |
| `D1` | 4 | The implementation was not opened as a separate PR before the runs; code, results, and traces were committed after every model call. | None; replay rebuilds the main-phase data byte for byte. | Disclosed in the report; accepted by the maintainer. | `experiments/llm_host/LLM_HOST_RESULTS.md` |
| `D2` | 5 | Result PRs #120–#122 were opened and merged by the same GitHub login; this is not independent review. | None; no rule, N, margin, or analysis number changed. | Disclosed in the report; lowers the strength of the evidence. | `experiments/multi_model/MULTI_MODEL_RESULTS.md` |
| `D3` | 6 | After review, the renderer was fixed and the results file was regenerated from the same 8 main-run JSON files; the main run was not rerun. | None; no analysis number changed. | Disclosed in PR #136; the generated file and its sha256 are the record. | PR #136; `experiments/harm_stress/HARM_STRESS_RESULTS.md` |
| `D4` | 7–9 | PRs #137–#148 were opened and merged by the same GitHub login robotmarvin0706 on 2026-12-14/15, with 0 second reviews. | None for seeds, N, or recorded analysis numbers; #148 changed the tier-3 comparison rule of `label_tool` (see D9). | Process deviation; this record is not independent review. | PRs #137–#148 |
| `D5` | 7 | No pilot record is committed; whether the pilot ran is unknown. The pre-registration asks for a pipeline pilot (seed 42, runs 100/101, both tools, all arms) in `docs/PREREG_COST_GUARD.md` section 10, item 3. | None. | Record gap; no retrospective pilot is presented. | `docs/PREREG_COST_GUARD.md` §10 item 3 |
| `D6` | 8 | No pilot record is committed; whether the pilot ran is unknown. The pre-registration specifies a pilot in `docs/PREREG_COST_REPAIR.md` §10. | None. | Record gap; no retrospective pilot is presented. | `docs/PREREG_COST_REPAIR.md` §10 |
| `D7` | 9 | No pilot record is committed; whether the pilot ran is unknown. The pre-registration specifies a pilot in `docs/PREREG_UTILITY_SELECTION.md` §9. | None. | Record gap; no retrospective pilot is presented. | `docs/PREREG_UTILITY_SELECTION.md` §9 |
| `D8` | 8 | After implementing the preregistered intervals, the literal order-4/5 reading changes the experiment 8 label from `not_repaired` to `inconclusive` on both tools because class E was harmed. | No analysis number changed; the label changed. | Analysis correction; H7 remains falsified. | `experiments/exp79_intervals/INTERVALS.md` |
| `D9` | 9 | After experiment 9 results were published, #148 changed the tier-3 comparator of `label_tool` (`experiments/utility_select/sim.py` lines 361–375) from D2 on the S_utility class-H indices to D2 on the S_pareto class-H indices. The stated reason is the prereg wording "using the same task indices". Both tools remain `not_improved` under both readings (original label_tool: web SR_H diff −0.0074, CPS_H ratio 1.0723; rate +0.0016, 1.0284; S_pareto-index reading: web −0.0025, 1.0270; rate 0.0000, 1.0000). #148 was opened and merged by the same login with 0 reviews. On 2026-12-16 the maintainer chose the post-#148 reading (D2 on the S_pareto class-H indices) as the official experiment 9 reading. The original label_tool reading (D2 on the S_utility class-H indices) is retained only as a sensitivity footnote. | None for the published label; the comparator changed. | Deviation disclosed; on 2026-12-16 the maintainer chose the post-#148 reading. | PR #148; `experiments/exp79_intervals/INTERVALS.md` |

Known limits attached to the current claims:

- Experiment 6 is a rule-host, simulated-tool result. It does not call a hosted model and does
  not show what a model-driven host would do.
- `R` and `R_tok` use the paired naive A run as the denominator. Those denominators are
  measurement constructs; they are not deployable guardrail thresholds.
- The paired C values are reported contrasts, not a runtime baseline.
- Experiment 5's guardrail was not exercised. Experiment 6 separately stress-tests the
  existing guardrail; it does not retroactively validate experiment 5's SAFE result.
- Experiment 7's guard is rollback-only. Its class-E false-rollback rate of 1.000 is a
  failure of the joint criterion, not evidence that a policy-repair guard would fail.
- Experiment 8's repair is a blind retry cap. Its original `not_repaired` label is corrected
  to `inconclusive` under the literal order-4/5 reading after the interval analysis; the claim
  H7 remains falsified because the CPS and class-E endpoints failed. This is not evidence that
  every success-aware repair or selection rule would fail.
- Experiment 9's selector uses 10-task pre/post windows, not a paired counterfactual. Its
  `not_improved` result is evidence that these two selection rules did not beat D2 on these
  seeds; it is not a general impossibility result for all selectors.
- Experiment 10 is an E2 result on `deterministic-rule-host-v1`, the `web_search` simulation,
  and the pre-registration stream. H5 `not supported` is the cost reason. It does not show that
  every combination, host, or stream would fail, and it makes no class-H claim.
- Stage 2 is an E3 result on the simulated timeout-recovery tool for
  `qwen-plus-2025-12-01` and `deepseek-v4.1-flash` separately, not E4 and not real-tool
  evidence. Both models' primary J-vs-D decision is `not supported`
  (`false_rejection; sr_loss`) and both secondary G-vs-D decisions are
  `secondary:not supported (no_filter)`. This does not show that negotiation is
  ineffective in general. The pilot's `NOT_EXERCISED` labels are not a result, and the J
  arm's zero admission NTR is not by itself a positive result.
- Stage 3 is an E4-scoped pilot on one real SQLite write-lock task, two in-repo
  reference receivers on loopback, a deterministic rule host and the registered
  seeds. The main label is `signal with gate failure (cost_gate)`: the exchange
  arm succeeded on 80/80 tasks against 16/80 in the no-exchange arm, but R_T was
  1.4486 [1.4168, 1.4908], above the 1.10 limit. It is not a positive pilot
  signal, and this result does not permit the later hosted-model replication
  (`docs/PREREG_REAL_TOOL_PILOT.md` §3 O8 and §9). It says nothing about other
  tools, other receivers, hosted models or real deployments. The expiry stream is
  separate and not pooled with the main run. The pipeline pilot label is not a
  stage 3 verdict.
- Follow-up (M6): `experiments/cost_guard/sim.py` and `experiments/cost_repair/sim.py` still
  install the `hs._register_change` hook at import time; `experiments/utility_select/sim.py`
  installs and restores the hook around each run. This import-time scope caused cross-test
  interference. A later change should scope the hook to the run, without regenerating the
  frozen results.

## Post-hoc diagnostic (not a registered result)

After experiment 8, a descriptive diagnostic compared the class-H cost per success (`CPS`)
of the paired A, D2 and `R_cap_watch` runs on the same class-H residence task indices. It is
not a pre-registered endpoint, it changes no label, and it is recorded only to choose the
next design.

| Tool | A CPS | D2 CPS | R_cap_watch CPS | A SR | D2 SR | R_cap_watch SR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `web_search_timeout` | 241.5 | 331.6 | 630.5 | 0.341 | 0.877 | 0.619 |
| `rate_limited_api_429` | 393.1 | 339.3 | 1574.7 | 0.254 | 0.997 | 0.254 |

The diagnostic shows that class-H is not uniformly a cost harm under `CPS`:

- On `rate_limited_api_429`, D2's class-H has **lower** CPS than naive A and much higher SR;
  a cost-only guard would remove a cost-effective policy.
- On `web_search_timeout`, D2's class-H has higher CPS than A but much higher SR; the
  tradeoff depends on the value of a success.
- `R_cap_watch` is worse than D2 on both tools, consistent with H7 being falsified; the
  experiment 8 label is corrected to `inconclusive` by the literal order-4/5 reading.

The next pre-registration should therefore use a **net-utility or Pareto selection**
criterion, not absolute cost alone.

## Next actions

1. **Close the synthetic guard/selection line.** Experiments 6–9 are all negative or partial:
   `not_blocked`, `partial`, `inconclusive` (corrected from `not_repaired`) and `not_improved`.
   The CPS diagnostic and the selection experiment did not beat D2 on the registered
   endpoints. Do not write another synthetic guard/repair/selection pre-registration without
   new evidence.
2. **Combination ablation** of `measured-semantics/0` E/S/F. Done by #151 (pre-registration), #152 (implementation and pilot) and #154 (main-run results, merge `123ad8a`). H5 is `not supported` (decision table row 3, `decisive: cost`). ESF raised plateau SR against `none` and used more tokens. Do not rerun for more samples. Do not write this as bundle effectiveness, and do not write it as evidence that every combination, host, or stream would fail.
3. **Real-tool pilot** with two peers and one real tool (stage 3). Done by #161 (pre-registration), #162 (implementation) and #163 (results, merge `47735f7`). Main run: `signal with gate failure (cost_gate)`. Stage 3 had no negotiation arm. Do not rerun for more samples. The expiry stream is separate and not pooled. The stage 4 decisions are recorded in item 6.
4. **Stage 2 negotiation-filter comparison.** Done by #156 (pre-registration), #157 and #158 (implementation and pre-pilot fix), and #159 (main-run results, merge `f6ed46b`). Both models are `not supported` (`false_rejection; sr_loss`) on the primary J-vs-D contrast, and `secondary:not supported (no_filter)` on the secondary G-vs-D contrast. Do not rerun for more samples. This does not show that negotiation is ineffective in general.
5. **Deferred:** `parameter_delta` wire format, forced directory, contribution accounting,
   rewriting `core_constraints`, public auto-absorption, and a second relay.
6. **Stage 4: decisions by data.** Recorded after the stage 3 write-back (#164, merge `3ddb755`). These decisions use the existing stage 2 and stage 3 results; they are not a new experiment.
   - Do not add a negotiation arm to the real-tool pilot. Stage 2 is `not supported` (`false_rejection; sr_loss`) on the primary contrast for both models separately, so the condition for adding one is not met.
   - Do not run a hosted-model replication. The stage 3 main run is `signal with gate failure (cost_gate)`, not a positive pilot signal, and only a positive pilot signal permits that replication (`docs/PREREG_REAL_TOOL_PILOT.md` §3 O8 and §9).
   - Context-layer maintenance cost is only partly measured: stage 2 reported rollback count and cross-window decay, and the stage 3 expiry stream reported cleanup cost (E 60.8500 cleanup tokens per task, 4 expired entries removed, 0 stale uses; C 0 removed, 40 stale uses; not pooled with the main run). No estimate of the cost of periodic parameter updates is recorded.
   - `parameter_delta` stays reserved. The conditions for upgrading to parameter updates are not met, and one of them cannot yet be judged.
   - Do not open a new pre-registration for the cost/harm line or for principle-layer formalization on the current data.
   - Do not change the registered stage 3 cost gate after seeing the data, and do not rerun stage 2 or any stage 3 phase for more samples.
