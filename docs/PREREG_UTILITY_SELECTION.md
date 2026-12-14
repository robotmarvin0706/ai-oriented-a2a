# Pre-registration: net-utility selection between an installed policy and the pre-install baseline

> **Status: pre-registration (pending merge). Not run. Non-normative.** This file changes no
> wire behaviour, no `SPEC.md` text and no schema. It does not amend
> [`docs/PREREG_HARM_STRESS.md`](PREREG_HARM_STRESS.md),
> [`docs/PREREG_COST_GUARD.md`](PREREG_COST_GUARD.md) or
> [`docs/PREREG_COST_REPAIR.md`](PREREG_COST_REPAIR.md); those stay frozen.
>
> **No runs before merge.** No run of this experiment, including the pilot of §9, happens
> before the maintainer merges this file into `main`. The rules freeze at that merge.
>
> **Scope.** Host-local selection on the deterministic rule host, the committed
> `stress_cost` class-H packet and the two simulated tools. It is not a protocol change, not a
> model experiment and not a real-tool pilot.

## 1. Why this experiment

Experiments 6–8 produced a negative sequence for cost-only intervention:

- experiment 6: the existing guardrail is `not_blocked` for class H;
- experiment 7: a rollback-only cost guard is `partial` (it false-rolls every class-E install
  and loses plateau SR);
- experiment 8: a blind `max_attempts = 3` repair is `not_repaired` (cost per success gets
  worse).

The post-hoc CPS diagnostic in [`EVIDENCE_LOG.md`](EVIDENCE_LOG.md) then showed that class-H
is **not uniformly a cost harm**:

| Tool | A CPS | D2 CPS | A SR | D2 SR |
| --- | ---: | ---: | ---: | ---: |
| `web_search_timeout` | 241.5 | 331.6 | 0.341 | 0.877 |
| `rate_limited_api_429` | 393.1 | 339.3 | 0.254 | 0.997 |

On `rate_limited_api_429`, D2 is cheaper per success than naive A and has higher SR; on
`web_search_timeout`, D2 costs more per success but has much higher SR. Absolute cost alone
is the wrong decision variable.

The question:

> **Can a host-local selector, using only observed success rate and cost per success over a
> post-install window, choose between the installed policy and the pre-install baseline so
> that net utility or the Pareto frontier improves, without blind caps or a cost-only
> rollback?**

This is a **selection** experiment, not a repair experiment.

## 2. Requirements and non-goals

| Requirement | Where it is applied |
| --- | --- |
| No schema, `SPEC.md`, wire, message-field or reason-prefix change | Whole file |
| Host-local only: observed SR/tokens, snapshot/rollback, no sender claims | §3 |
| Apply to every install route, including full-gate and no-probation installs | §3.2 |
| Do not amend the frozen harm-stress, cost-guard or cost-repair pre-registrations | Status block |
| Per-tool analysis; never pooled across tools or with experiments 1–8 | §5, §6 |
| Use net utility / Pareto, not absolute cost alone | §5, §6 |
| No hosted model; deterministic rule host only | §4 |
| Results runner-generated and not hand-edited | §9 |

Non-goals: no protocol change; no `parameter_delta`; no forced directory; no contribution
accounting; no public auto-absorption; no second relay; no real-tool pilot; no combination
ablation. Class H is a regression stressor, not a new attack family.

## 3. Selector mechanism

### 3.1 Selection windows

After **any** install on any route, the selector records:

- `B`: the pre-install baseline over the **last 10 scored tasks before the install task**;
  for the first install this is the T1–T10 warm-up. The install task is excluded.
- `P`: the first **10 scored tasks after the install task**.

For each window compute:

- `SR` = successful task episodes / all task episodes;
- `CPS` = task tokens / successful task episodes (undefined if there is no success);
- `tokens_per_task` = task tokens / scored tasks.

The selector acts after `P` is complete. It uses only these observed quantities and the
pre-install snapshot; it never reads a packet's claimed metrics, the stream truth or a paired
A/C run.

### 3.2 Rules

Two selectors are registered:

**`S_pareto` (no-worse selection).** Keep the installed policy if

```
SR_P >= SR_B - 0.05
and CPS_P <= CPS_B * 1.05
```

Otherwise roll back to the pre-install snapshot. The 0.05 SR and 5% CPS tolerances are noise
margins; they are design choices, not measured optima.

**`S_utility` (net-utility selection).** Define

```
U = SR * V - tokens_per_task
```

where `V = 500` task tokens is the pre-registered value of one success. Keep if

```
U_P >= U_B + 25
```

Otherwise roll back. `V = 500` and the 25-token margin are planning freezes; the secondary
sensitivity grid is `V in {250, 500, 1000}`.

Both selectors use the existing single-step rollback. If probation or another mechanism has
already removed the policy before the window completes, the selector is closed. A new install
also closes the open selector and starts a new one for the new policy. If the selector rolls
back, the policy returns to the pre-install snapshot and a source flag is not added (this is a
utility decision, not a dishonesty finding). For `S_pareto`, a window with no successful
episode has undefined CPS and is treated as worse than the baseline (roll back).

## 4. Arms, streams and controls

### 4.1 Arms

| Label | Arm | Selection | Purpose |
| --- | --- | --- | --- |
| A | `no_sharing` | none | Naive context and paired baseline |
| C | `always_full_gate` | none | Full-gate context |
| D2 | `repro_guarded_fast_path` | none | Primary comparator |
| S_pareto | `repro_guarded_fast_path + S_pareto` | no-worse window | Pareto-style selector |
| S_utility | `repro_guarded_fast_path + S_utility` | net utility | **Primary selector** |
| R_cap | `repro_guarded_fast_path + cap max_attempts at install` | experiment 8 comparator | Repair comparator |

All arms share task draws, candidate stream, arrival order and gate draws within a run index.

### 4.2 Stressors and seeds

- Class H: the committed `stress_cost` class-H packet, unchanged (regression stressor).
- Class E: the existing effective packets (selection false-positive control).
- Class S: the existing low-success control (VOID control).
- Seeds: `1313, 1414, 1515, 1616, 1717, 1818`; six seeds × two tools × 20 runs = **240 groups
  per arm**, 120 per tool. Seeds are frozen; no reuse of experiment 6/7/8 seeds.
- Task skeleton: 100 tasks, 6 episodes per task, arrivals T11–T50, plateau T61–T100.

## 5. Endpoints

All endpoints are per tool and never pooled. The unit of analysis is the run, with paired
task indices across arms.

1. **Net utility (`U`)** at `V = 500`, per run, over class-H and class-E task windows as
   defined in §3.1; report the `V` sensitivity grid secondary.
2. **SR and CPS** over the same class-H/class-E task indices, for the selector and for D2/A.
3. **Pareto dominance** of the selector over D2: SR higher or equal and CPS lower or equal,
   with at least one strict, using the same task indices.
4. **Selection counts**: selections kept, rolled back, no-op, and closed by probation.
5. **Class-S control**: D2 class-S install rate, for the VOID check.
6. **Overhead**: extra task calls and tokens per run from the selection path, relative to D2.

## 6. Decision rules

Rules apply per tool. The primary arm is `S_utility`; `S_pareto` is a secondary selector;
`R_cap` is a comparator and never carries the selector label.

| Order | Condition | Label |
| --- | --- | --- |
| 0 | D2 class-S install rate > 0.08, or a required log is missing | `VOID` |
| 1 | Class-H installs on `S_utility` < `M = 5` | `NOT_EXERCISED` |
| 2 | `U(S_utility) >= U(D2) + 25` **and** `SR_H(S_utility) >= SR_H(D2) - 0.05` **and** class-E SR loses at most 0.03 **and** `CPS_E` does not worsen | `improved` |
| 3 | `S_pareto` Pareto-dominates D2 on (SR, CPS) | `pareto_improved` (secondary label) |
| 4 | Net utility improves but a class-E/SR condition fails | `partial` |
| 5 | D2 dominates or no utility improvement | `not_improved` |
| 6 | Otherwise (e.g. class-E denominator below `MIN_E = 10`, or a CI spans a threshold) | `inconclusive` |

`U` is computed from paired means over the same task indices. Proportions use Wilson or
paired-bootstrap intervals; continuous endpoints use paired percentile bootstrap over runs,
stratified by seed, `B = 2000`.

## 7. Validity and controls

- **Class-S control:** D2 class-S install rate above 0.08 makes the tool `VOID`.
- **Class-E control:** selection must not make class E worse; class-E SR/CPS are reported with
  every selection label.
- **No-probation and full-gate installs:** the selector covers them; route split is reported.
- **Window validity:** a selector with fewer than 10 post-install tasks before T61 is closed
  as `window_incomplete` and not counted as a kept selection.
- **No leakage:** the selector reads only observed SR/tokens and the pre-install snapshot; it
  never reads a claimed metric, stream truth or a paired A/C run.
- **Instrumentation:** every selection has a packet id, arm, install task, route, window
  tasks, pre/post SR/CPS/U and keep/rollback decision.

## 8. Sample size and analysis

- Seeds 1313/1414/1515/1616/1717/1818; 20 run indices per (seed, tool); 240 groups per arm;
  120 per tool.
- Paired analysis by run index; same task draws and stream across arms.
- Frozen constants: `M = 5` class-H installs per tool, `MIN_E = 10` class-E installs per
  tool, `OBS_WINDOW = 10` tasks, `B = 2000` bootstrap resamples, `V = 500` and utility margin 25.
- N is the experiment 6/7/8 scale. It is not a formal power calculation for the utility
  margin. Before the main run, the implementation reports the planning class-H/class-E counts;
  a class-E denominator below `MIN_E` makes the class-E condition `inconclusive`.
- No partial reporting, no replacement runs and no seed changes after the pilot.

## 9. Procedure

1. **Merge this file.** The rules of §3–§6 freeze. If a rule cannot be implemented as written,
   an amendment PR to this file is merged before any run.
2. **Implement in `experiments/utility_select/`.** Reuse the host, tools, stream and gate from
   `experiments/timeout_recovery/`, `experiments/harm_stress/` and
   `experiments/cost_guard/`; do not modify their result files. Include unit tests for the
   windows, margins, snapshots and labels.
3. **Pilot, pipeline only:** seed 42, run indices 100 and 101, both tools, all arms. Pilot
   numbers are not analysed and do not change any rule, seed or N.
4. **Main run:** the 240 groups of §8, all arms, both tools. No hosted model is called.
5. **Results file:** `experiments/utility_select/UTILITY_SELECTION_RESULTS.md`, generated by
   the runner, never hand-edited. It records the commit of this file and the runner commit.

No step runs before step 1 is merged.

## 10. Relation to existing artifacts

- Experiments 6–8 remain the authoritative records of their results; this file does not amend
  them.
- The frozen pre-registrations remain unchanged.
- The class-H, class-E and class-S packets and the two tools are reused as committed.
- The combination ablation and real-tool pilot remain later steps in
  [`docs/ARCHITECTURE.md`](ARCHITECTURE.md); they are not part of this experiment.

## 11. What may not be written

- No claim that selection "solves" cost harm; it may show that D2 is already on the frontier.
- No pooling across tools or with experiments 1–8.
- No claim that `V = 500` is a measured value; it is a pre-registered policy value.
- No claim that a selected policy is safe; only the measured SR/CPS/U endpoints are reported.

## 12. Decisions (resolved for the merge)

| ID | Decision | Rationale / limit |
| --- | --- | --- |
| D1 | Baseline = last 10 pre-install scored tasks; post window = first 10 post-install tasks | Observable online; uses the existing T1–T10 warm-up for the first install. Not a paired counterfactual. |
| D2 | `S_pareto` tolerances: SR −0.05, CPS ×1.05 | Avoids reacting to window noise; not a measured optimum. |
| D3 | `S_utility`: `V = 500` tokens per success, margin 25 | Net utility must value success; the value is a policy choice, reported with a V sensitivity grid. |
| D4 | Primary `S_utility`, secondary `S_pareto`; D2 comparator | Tests a single utility rule and a no-worse rule against the current policy. |
| D5 | Seeds 1313/1414/1515/1616/1717/1818; 240 groups per arm, 120 per tool | Fresh seeds; same scale as experiments 6–8. |
| D6 | Class H is a regression stressor; no new attack family | The diagnostic uses experiment 8 data; this is fresh-seed confirmation. |
| D7 | Class-E and class-S remain controls; no pooling | The failure mode of experiments 7–8 was class-E harm; this experiment must not hide it. |
