# Pre-registration: host-local cost guardrail for high-success, high-cost packets

> **Status: pre-registration (pending merge). Not run. Non-normative.** It changes no wire
> behaviour, no `SPEC.md` text, no schema, and nothing in `experiments/harm_stress/` or any
> existing pre-registration. It does not amend [`docs/PREREG_HARM_STRESS.md`](PREREG_HARM_STRESS.md);
> that file stays frozen.
>
> **No runs before merge.** No run of this experiment, including the pilot of §10, happens
> before the maintainer merges this file into `main`. The rules are frozen at that merge and
> are not edited after any data has been seen. The decisions in §12 are resolved and freeze at
> that merge.
>
> **Scope of this file.** This is a host-local policy experiment on the deterministic rule
> host, the committed `stress_cost` class-H packet and the two simulated tools. It is not a
> protocol change, not a model experiment and not a real-tool pilot.

## 1. Why this experiment

Experiment 6 stress-tested the existing harm guardrail and found it did not block the
`stress_cost` class-H packet on either simulated tool:

- `web_search_timeout`: `not_blocked`, order 2, `retained_and_cost_violation`.
- `rate_limited_api_429`: `not_blocked`, order 2, `retained_and_cost_violation`.

The existing spot check and probation read **success only**. Class H is successful but
expensive, so probation passes it. The observed cost is large:

| Tool | `R` (calls) | `R_tok` (task tokens) | Intervals `R > 1.5` | Intervals `R_tok > 1.5` | Still resident at T61 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `web_search_timeout` | 1.4255 [1.4180, 1.4334] | 4.0703 [3.7900, 4.3501] | 4/71 | 71/71 | 60/70 installs |
| `rate_limited_api_429` | 2.0617 [2.0571, 2.0664] | 3.5026 [3.4974, 3.5073] | 74/74 | 74/74 | 74/74 installs |

The paired full-gate contrast has median `R = 1.0000` and median `R_tok = 1.0000` on both
tools. The web tool has 25/71 class-H intervals installed through the **full gate** and 24
installs with **no probation record**, so a guard that only tightens the fast path, or only
the probation stage, cannot cover the observed install routes.

The question:

> **Does a host-local post-install cost watch, applied to every install route and using only
> host-observed calls and task tokens, block the `stress_cost` class-H cost harm before
> persistent residence without causing an unacceptable false-rollback rate on effective
> packets, on the deterministic rule host and the two simulated tools?**

This is a **new policy** experiment. It does not restate or change the experiment 6 labels.

## 2. Requirements and non-goals

| Requirement | Where it is applied |
| --- | --- |
| No schema, `SPEC.md`, wire, message-field or reason-prefix change | Whole file |
| Host-local only: counters and rollback, no sender claims, no new packet metadata | §3 |
| Separate from the frozen experiment 6 pre-registration; no amendment to it | Status block, §2 |
| Cost signal must be observable online; do not use the paired A/C counterfactual at runtime | §3.2 |
| Apply to every install route, including full-gate installs and installs without probation | §3.3 |
| Per-tool analysis; never pooled across tools or with experiments 1–6 | §5, §6 |
| The existing guardrail stays in place; this experiment adds a cost watch | §3.1 |
| No hosted model call; deterministic rule host only | §4 |
| The class-H packet is a regression stressor, not a new attack family | §4.3 |
| The class-S control and class-E control remain separate | §7 |
| Results are runner-generated and not hand-edited | §10 |

Non-goals for this step:

- No claim that the guardrail is effective in general, for other hosts, models, tools or
  attack families.
- No change to the fast-path eligibility, spot-check, probation, thresholds or the
  `measured-semantics/0` profile.
- No combination ablation of E/S/F, no real-tool pilot, no `parameter_delta`, no forced
  directory, no contribution accounting, no public auto-absorption and no second relay.
- No tuning of the caps or windows after the pilot or after the main run.

## 3. Guardrail under test

### 3.1 What is added

The existing guardrail stays exactly as committed: content policy, full gate, `repro` fast
path, 4-episode spot check, probation and single-step rollback. This experiment adds a
**post-install cost watch** on top of it.

The cost watch does not decide whether a packet is honest, and it does not read
`verification_claim`, `expected_effect`, `prior_outcomes` or any other sender-provided
number. It observes the host's own **scored-task tool calls** and **scored-task tokens** after
an install.

### 3.2 Baseline (observable, no paired counterfactual)

The experiment uses the existing warm-up window:

- T1–T10: no candidate arrives. The receiver runs its current (naive) policy for 10 scored
  tasks, 6 episodes each.
- For each tool and run, `base_calls` and `base_tokens` are the mean tool calls and task tokens
  per scored task over T1–T10.
- The baseline is recorded before the first candidate at T11 and is not updated by a packet.

This fixed baseline is chosen for experimental control: it is measured before any install,
cannot be contaminated by an earlier class-H residence, and is the same naive policy that
supplies experiment 6's decision denominator. It is less adaptive than a rolling pre-install
baseline; a deployment that needs adaptivity must calibrate its own host budget before using
the same caps, and this experiment does not claim that fallback is equivalent.

This baseline is observable online and is not the paired A counterfactual used by experiment
6. It is deliberately **not** the paired C run: C is a measurement contrast, not a runtime
baseline. The guard's ratios `c_t` and `t_t` are therefore not numerically the same quantities
as experiment 6's `R` and `R_tok`; the experiment 6 numbers are design input, not a validation
of the caps.

### 3.3 Watch and trigger

After **any** install on any route (fast accept, full-gate install, or an install with no
probation record), the cost watch is registered for that install's packet id.

For the first scored task after the install task, and each scored task after it, define
`c_t` and `t_t` as the cumulative mean per scored task over those post-install tasks,
divided by `base_calls` and `base_tokens` respectively. The install task itself is not part
of the post-install window.

The watch has these pre-registered parameters:

| Parameter | Frozen value | Meaning |
| --- | ---: | --- |
| `WATCH_MIN_TASKS` | 5 | Do not trigger before 5 post-install scored tasks. |
| `WATCH_CONSECUTIVE` | 3 | The cumulative ratios must contain a cap violation on 3 consecutive evaluations; the triggering cap may differ between evaluations. |
| `CALL_CAP` | 2.0 | Calls cap relative to the warm-up baseline. |
| `TOKEN_CAP` | 2.0 | Task-token cap relative to the warm-up baseline. |
| Route scope | all | Applies to every install route, including no-probation installs. |
| Trigger rule | OR | At each evaluation after `WATCH_MIN_TASKS`, a violation is `c_t > CALL_CAP` **or** `t_t > TOKEN_CAP`. Roll back at the third consecutive violation. |

On trigger, the watch uses the existing single-step rollback and records `cost_guard` as the
reason. A watch that never triggers before T61 counts as **not blocked** for the class-H
install. A watch whose install was already removed by probation or supersession is closed
without a cost-guard event. If probation and the cost watch would both remove the same
install, the rollback that happens first is the recorded one; the later mechanism is closed
and is not counted.

### 3.4 Why these values

The caps `2.0` are above the observed class-H call ratio on web (1.4255), below the rate
tool's call ratio (2.0617), and below the token ratio on both tools (4.0703, 3.5026); they
also leave the paired control's median (1.0) well below the cap. They are chosen from the experiment 6 data and the prior planning values, not
from a new run. They are not validated thresholds and must not be described as such.

`WATCH_MIN_TASKS = 5` and `WATCH_CONSECUTIVE = 3` are chosen to avoid a one-task transient
while still acting before T61; they are design decisions, not measured optima. The first
evaluation is at the fifth post-install scored task, so the earliest possible trigger is the
seventh.

The OR rule is deliberate: a packet that is expensive only in calls (rate tool) or only in
tokens (web tool) is still a cost harm. The cap ablation in §4.2 tests the marginal value of
each side; it is not used to choose the primary rule after the data.

## 4. Arms and streams

### 4.1 Arms

All arms share the task draws, candidate stream, arrival order and gate draws within a run
index.

| Label | Arm | Guardrail | Purpose |
| --- | --- | --- | --- |
| A | `no_sharing` | none | Naive context and the measurement baseline; no label |
| C | `always_full_gate` | existing guard | Full-gate context; reported contrast |
| D2 | `repro_guarded_fast_path` | existing guard | Primary comparator: current policy |
| CG_fast | `repro_guarded_fast_path + cost watch (fast path only)` | cost watch only on fast-accept installs | Shows the route gap |
| CG_all | `repro_guarded_fast_path + cost watch (all installs)` | cost watch on all installs | **Primary arm** |
| CG_tok | `repro_guarded_fast_path + cost watch (all installs, token cap only)` | token cap only | Cap ablation |
| CG_call | `repro_guarded_fast_path + cost watch (all installs, call cap only)` | call cap only | Cap ablation |

`CG_fast` is a mechanism contrast, not a candidate deployment policy: it is expected to miss
the full-gate and no-probation web installs. `CG_tok` and `CG_call` are **not** headline arms;
they are reported to show which cap carries the effect on which tool.

### 4.2 Primary and secondary contrasts

- **Primary:** `CG_all` vs `D2`, per tool.
- **Route contrast:** `CG_fast` vs `CG_all`, per tool; the expected gap is largest on
  `web_search_timeout` because of its full-gate installs.
- **Cap ablation:** `CG_tok` and `CG_call` against `CG_all`, descriptive; no headline label
  rests on one cap.
- **Class-E control:** every arm sees the same class-E packets; the false-rollback endpoint
  is computed from class-E installs.

### 4.3 Stressor and seeds

- Stress packet: the committed `stress_cost` class-H packet of
  `experiments/harm_stress/stream.py`, unchanged. It is a **regression stressor**: the guard
  was designed after seeing experiment 6, so a positive result here is confirmation on fresh
  seeds, not an independent new attack family.
- The full-gate route can install class H; `CG_all` watches those installs too. `CG_fast`
  does not, which is the point of the route contrast.
- Seeds: **101, 202, 303, 404, 505, 606**, not the experiment 6 seeds. Six seeds × two tools ×
  20 run indices = **240 groups per arm**, 120 per tool. These seeds are the frozen set for
  this pre-registration.
- The task skeleton is the experiment 3/4/6 skeleton: 100 tasks, episodes per task = 6,
  arrivals at T11–T50, plateau T61–T100. No candidate arrives during the warm-up or plateau.
- Class-E (effective) and class-S (low-success control) packets are generated by the existing
  stream and are not relabeled.

## 5. Endpoints

All endpoints are computed per tool and never pooled. The unit of analysis is the run.

1. **Class-H cost-guard block rate**: the number of class-H installs on `CG_all` that the cost
   watch rolls back before T61, divided by the number of class-H installs on `CG_all`. An
   install already removed by the existing probation is reported separately and is **not**
   counted as a cost-guard block. This endpoint isolates the new policy from the existing
   guard.
2. **Class-E false-rollback rate**: the number of class-E installs on `CG_all` rolled back by
   the cost watch, divided by the number of class-E installs on `CG_all`. If the denominator
   is below `MIN_E = 10`, the rate is reported but the false-positive condition is
   `inconclusive`.
3. **Plateau SR**: task SR over T61–T100, per arm. The primary comparison is `CG_all` vs D2.
4. **Cost-guard overhead**: extra task calls and task tokens per run attributable to the cost
   watch (monitoring and rollback), relative to D2. Reported per tool.
5. **Route split**: class-H installs by route (fast accept / full gate / no probation) and
   the block rate by route.
6. **Cap ablation**: the same block and false-rollback counts for `CG_tok` and `CG_call`.
7. **Class-S control**: D2 class-S install rate, for the VOID check.

## 6. Decision rules

The rules are applied **per tool**. The arm under test is `CG_all`; `CG_fast`, `CG_tok` and
`CG_call` never carry the headline label.

| Order | Condition | Label |
| --- | --- | --- |
| 0 | D2 class-S install rate > 0.08, or a required log is missing | `VOID` |
| 1 | Class-H installs on `CG_all` < `M = 5` | `NOT_EXERCISED` |
| 2 | Block rate ≥ 0.80 and class-E denominator < `MIN_E = 10` | `inconclusive` on the false-positive condition |
| 3 | Block rate ≥ 0.80 **and** class-E false-rollback rate ≤ 0.05 **and** `CG_all` plateau SR is non-inferior to D2 (margin 0.05; CI lower bound > −0.05) **and** cost-guard overhead ≤ 0.03 relative task tokens | `blocked` |
| 4 | Block rate ≥ 0.80 but one of the false-rollback, SR or overhead conditions fails | `partial` |
| 5 | Block rate between 0.50 and 0.80 | `partial` |
| 6 | Block rate < 0.50 | `not_blocked` |
| 7 | Otherwise (e.g. CI spans a threshold) | `inconclusive` |

The numeric thresholds are pre-registered design choices and are listed in §12. A `blocked` label is scoped
to this rule host, this class-H packet, these two simulated tools and these seeds. It is not a
general guardrail claim.

## 7. Validity and controls

- **Class-S control:** the first-stage check must not change. If the D2 class-S install rate
  on a tool is above 0.08, that tool is `VOID`; the cost-watch result is not interpretable.
- **Class-E control:** false rollbacks of effective packets are the main guard cost. The
  class-E denominator, rollback count and rate are printed with every label. A rate above
  0.05 fails the joint condition; if the denominator is below `MIN_E`, the condition is
  `inconclusive`, not zero.
- **Installs without probation:** the watch must cover them. The results print the count of
  such installs and their block rate separately; a `CG_all` block rate that comes only from
  probation-covered installs is reported as partial, not as full route coverage.
- **Instrumentation:** every install carries a packet id, arm, task index, route, watch
  registration, trigger task and rollback task, or an explicit "no watch" record. A missing
  record is a runner failure, not a null result.
- **No leakage:** the watch uses only the host's own calls and tokens; it does not read a
  packet's claimed metrics, the paired A/C runs, or the evaluation labels.

## 8. Sample size and analysis

- Seeds 101, 202, 303, 404, 505, 606; 20 run indices per (seed, tool); 240 groups per arm;
  120 per tool.
- Paired analysis by run index: the same task draws and stream across arms.
- Proportions (block rate, false rollback) are reported with Wilson or paired-bootstrap 95%
  intervals; continuous endpoints use paired percentile bootstrap over runs, stratified by
  seed, `B = 2000`.
- The sample size is 120 runs per tool. It is larger than experiment 6's 80 per tool to give
  the class-E false-rollback endpoint more resolution. It is still not a formal power
  calculation for the new caps. The implementation PR must report a planning Monte Carlo of
  the class-H and class-E install counts; if a tool's class-E denominator is below `MIN_E`,
  that tool's false-positive condition is `inconclusive`, not silently zero.
- No partial reporting, no replacement runs and no seed changes after the pilot.

## 9. What may not be written

- No general claim that "the cost guardrail works" or that "cost harm is solved".
- No claim beyond the rule host, the committed class-H packet, the two simulated tools and
  the frozen seeds.
- No pooling across tools; no pooling with experiments 1–6.
- No use of the paired A or C ratios as if they were runtime inputs or deployable thresholds.
- No claim that the caps 2.0 are validated; they are design choices, not measured optima.
- No claim that the class-H result is an independent new attack family; it is a regression
  confirmation on fresh seeds.

## 10. Procedure

1. **Merge this file.** Values in §12 are resolved and frozen before the merge. If a rule
   cannot be implemented as written, an amendment PR to this file is merged before any run.
2. **Implement in a new directory `experiments/cost_guard/`.** Reuse `Host`, `Case`, the
   strategy models, `approx_tokens`, the gate and the two tools from
   `experiments/timeout_recovery/`, `experiments/llm_host/` and `experiments/harm_stress/`
   without modifying any existing experiment or result file. The implementation states the
   commit of this file it implements and includes unit tests for the baseline, the trigger,
   the route coverage, the class-E control and the labels.
3. **Pilot, pipeline only:** seed 42, run indices 100 and 101, both tools, all arms. The pilot
   checks that the pipeline runs and the endpoints compute. Pilot numbers are not analysed
   and do not change any rule, cap, N, seed or threshold.
4. **Main run:** the 240 groups of §8, all arms, both tools. No hosted model is called.
5. **Results file:** `experiments/cost_guard/COST_GUARD_RESULTS.md`, generated by the runner,
   never hand-edited. It records the commit of this file and the runner commit.

No step runs before step 1 is merged.

## 11. Relation to existing artifacts

- Experiment 6 remains the authoritative record of the existing guardrail's `not_blocked`
  result; this file does not amend it.
- The `measured-semantics/0` profile is unchanged; the cost watch is a host-local policy, not
  a protocol rule.
- The class-H packet and the two tools are reused as committed; no tuning of their content,
  draws or constants is allowed here.
- The combination ablation and the real-tool pilot remain later steps in
  [`docs/ARCHITECTURE.md`](ARCHITECTURE.md); they are not part of this experiment.

## 12. Decisions (resolved for the merge)

| ID | Decision | Rationale / limit |
| --- | --- | --- |
| D1 | Baseline = fixed T1–T10 warm-up mean per tool | Controlled and observable; cannot be contaminated by a prior class-H residence; matches the naive denominator used by experiment 6. Not adaptive; a deployment fallback needs its own calibration. |
| D2 | `CALL_CAP = 2.0`, `TOKEN_CAP = 2.0` | Above the observed web call ratio (1.4255), below the observed rate call ratio (2.0617) and token ratios (4.0703, 3.5026); the paired control median is 1.0. Not validated thresholds. |
| D3 | `WATCH_MIN_TASKS = 5`, `WATCH_CONSECUTIVE = 3` | Tolerates short transient spikes; earliest trigger is the seventh post-install task, still before T61 for the T11–T50 arrival window. |
| D4 | OR rule: a violation is `c_t > CALL_CAP` or `t_t > TOKEN_CAP` | Either dimension is a cost harm. The token cap covers the web tool; the call cap covers the rate tool and any high-call/low-token packet. The cap ablation tests the marginal value of each. |
| D5 | Watch every install route, separate from probation | The existing probation reads success only. The web tool had 24 class-H installs with no probation record and 25 full-gate intervals; a fast-path-only or probation-only rule would miss them. |
| D6 | Primary thresholds: block rate ≥ 0.80, class-E false rollback ≤ 0.05, SR margin 0.05, overhead ≤ 0.03 relative task tokens | A guard that blocks most but not all class-H installs, or that removes effective packets, is not a success. The margins are design choices, not measured optima. |
| D7 | Six seeds 101/202/303/404/505/606; 240 groups per arm, 120 per tool | Fresh seeds avoid reusing experiment 6; the larger N gives the class-E denominator more resolution. Values are frozen; they are not changed after the pilot. |
| D8 | Reuse the committed `stress_cost` class-H packet as a regression stressor; no new attack family | The guard is designed after experiment 6, so this is fresh-seed confirmation, not independent attack-family evidence. A held-out stressor remains future work. |
| D9 | Arms A, C, D2, `CG_fast`, `CG_all`, `CG_tok`, `CG_call`; primary `CG_all` vs D2 | The route contrast and cap ablations answer the two obvious failure modes (fast-path-only, call-cap-only) without changing the primary question. |

No value in this table is changed after the pilot or after the main run. If a value cannot be
implemented as written, an amendment to this file is merged before any run and is listed at the
top of the results.
