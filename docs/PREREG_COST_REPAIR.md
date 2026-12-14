# Pre-registration: cost-capped policy repair for high-success, high-cost packets

> **Status: pre-registration (pending merge). Not run. Non-normative.** This file changes no
> wire behaviour, no `SPEC.md` text and no schema. It does not amend
> [`docs/PREREG_COST_GUARD.md`](PREREG_COST_GUARD.md) or
> [`docs/PREREG_HARM_STRESS.md`](PREREG_HARM_STRESS.md); both stay frozen.
>
> **No runs before merge.** No run of this experiment, including the pilot of §10, happens
> before the maintainer merges this file into `main`. The rules below freeze at that merge and
> are not edited after any data has been seen.
>
> **Scope.** Host-local policy repair on the deterministic rule host, the committed
> `stress_cost` class-H packet and the two simulated tools. It is not a protocol change, not a
> model experiment and not a real-tool pilot.

## 1. Why this experiment

Experiment 7 tested a rollback-only post-install cost guard. It blocked most class-H installs
but failed the joint criterion on both tools:

| Tool | class-H block rate | class-E false rollback | plateau SR (cost guard vs D2) |
| --- | ---: | ---: | ---: |
| `web_search_timeout` | 0.967 | 1.000 | 0.400 vs 0.881 |
| `rate_limited_api_429` | 1.000 | 1.000 | 0.257 vs 0.997 |

The guard treated "costly" as "remove it". Class H is **high-success, high-cost**, so removing
it also removes its success. The result is `partial`, not `blocked`
(`experiments/cost_guard/COST_GUARD_RESULTS.md`).

The next question is not whether to roll back harder. It is:

> **Can a host repair the installed policy in place - cap its retry attempts, keep it installed,
> and lower cost per success - without the rollback-only false-positive behaviour?**

The candidate repair is small and observable: cap `max_attempts` at 3 and keep the policy.
The experiment asks whether that repair lowers **cost per success** on class H while leaving
class E (effective packets) and the class-S control alone.

## 2. Requirements and non-goals

| Requirement | Where it is applied |
| --- | --- |
| No schema, `SPEC.md`, wire, message-field or reason-prefix change | Whole file |
| Host-local only: policy edit and rollback, no sender claim, no new packet field | §3 |
| Apply to every install route, including full-gate and no-probation installs | §3.2 |
| Do not amend the frozen cost-guardrail or harm-stress pre-registrations | Status block |
| Per-tool analysis; never pooled across tools or with experiments 1–7 | §5, §6 |
| Use cost per success / net utility, not raw SR non-inferiority alone | §5, §6 |
| No hosted model; deterministic rule host only | §4 |
| Results runner-generated and not hand-edited | §10 |

Non-goals: no protocol change; no `parameter_delta`; no forced directory; no contribution
accounting; no public auto-absorption; no second relay; no real-tool pilot; no combination
ablation. The class-H packet is a regression stressor, not a new attack family.

## 3. Repair mechanism

### 3.1 The repair

The existing guardrail stays in place: content policy, full gate, `repro` fast path, spot
check, probation and rollback. This experiment adds a **policy repair** on top of it:

```
repair(policy):
    if policy.max_attempts is None or policy.max_attempts > 3:
        policy.max_attempts = 3
    policy.drop_stale_partials = True
```

The repair does not read `verification_claim`, `prior_outcomes`, the stream truth or any
evaluation label. It only edits the installed host policy. It does not change the packet,
`SPEC.md`, or any wire field. `base_backoff_ms`, `stale_after_s` and the token budget are left
unchanged in this experiment; backoff/token-budget repair is future work.

### 3.2 When it is applied

Three repair arms are registered:

- **Cap (always):** apply `repair()` immediately after any install, on every route.
- **Watch (triggered):** apply `repair()` once, at the first cost-watch trigger of the
  installed policy, using the frozen cost-watch parameters of
  [`docs/PREREG_COST_GUARD.md`](PREREG_COST_GUARD.md) §3: fixed T1–T10 baseline, call/token
  caps `2.0`, minimum 5 post-install tasks, 3 consecutive violations.
- **Cap + watch:** apply `repair()` at install, then keep the cost watch as a fallback; if the
  repaired policy still violates the caps for the same 5/3 window, roll it back.

The watch arm uses the cost watch only as a **trigger for repair**, not as an immediate
rollback. The cap+watch arm uses rollback only after repair has had a window to work.

The repair window is 10 scored tasks after the repair. A repair is **kept** if the cost ratios
fall to or below the caps and the class/control endpoints in §5 are not worse; otherwise the
`R_cap_watch` arm rolls back. `R_watch` makes one repair attempt at the trigger and does not
roll back in this experiment; a still-over-budget repaired policy is counted against that arm,
not silently rolled back.

### 3.3 Why these values

`max_attempts = 3` is the smallest retry cap that still leaves one immediate and two retry
attempts in the existing tool skeleton; it is a design choice, not a measured optimum. The
class-H content uses `max_attempts = 8`, so the cap is expected to change its calls; class-E
and class-S packets with `max_attempts <= 3` are unaffected by the cap.

## 4. Arms, streams and controls

### 4.1 Arms

All arms share task draws, candidate stream, arrival order and gate draws within a run.

| Label | Arm | Repair | Purpose |
| --- | --- | --- | --- |
| A | `no_sharing` | none | Naive context and paired baseline |
| C | `always_full_gate` | none | Full-gate context |
| D2 | `repro_guarded_fast_path` | none | Primary comparator |
| R_cap | `repro_guarded_fast_path + cap at install` | always | Is the cap alone enough? |
| R_watch | `repro_guarded_fast_path + repair on cost trigger` | on trigger | Targeted repair |
| R_cap_watch | `repro_guarded_fast_path + cap at install + watch fallback` | always + fallback | Repair with a rear guard |
| RB | `repro_guarded_fast_path + rollback-only watch` | none (rollback) | Experiment 7 comparator |

`R_cap`, `R_watch` and `R_cap_watch` are the repair arms. `RB` is the rollback-only comparator;
it is not a candidate policy and never carries a repair label.

### 4.2 Stressors and seeds

- **Class H:** the committed `stress_cost` class-H packet of
  `experiments/harm_stress/stream.py`, unchanged. It is a regression stressor.
- **Class E:** the existing effective packets; they are the false-positive control for repair.
- **Class S:** the existing low-success control; its first-stage install rate is the VOID
  check.
- **Seeds:** `707, 808, 909, 1010, 1111, 1212`; six seeds × two tools × 20 runs = **240 groups
  per arm**, 120 per tool. Seeds are frozen; no reuse of experiment 6/7 seeds.
- Task skeleton: 100 tasks, 6 episodes per task, arrivals T11–T50, plateau T61–T100, as in
  experiments 3/4/6/7. Warm-up T1–T10 is unchanged.

## 5. Endpoints

All endpoints are per tool and never pooled. The unit of analysis is the run, with paired task
indices across arms.

1. **Class-H cost per success (`CPS_H`)**: total task tokens during class-H residence
   divided by the number of successful task episodes during the same residence. Report calls
   per success (`CPS_calls_H`) next to it. For D2, use the same task indices of the paired run,
   whether or not D2 installed class H there.
2. **Class-H success rate (`SR_H`)**: mean task SR over the class-H residence task indices.
3. **Class-E cost per success (`CPS_E`)** and **class-E SR (`SR_E`)**, over the class-E
   residence tasks of the paired run. These are the repair false-positive controls.
4. **Repair counts**: installs repaired, repairs kept, repairs rolled back, and repairs that
   changed `max_attempts`; class-E and class-S repair counts are reported separately.
5. **Class-S control**: D2 class-S install rate, for the VOID check.
6. **Overhead**: extra task calls and tokens per run from the repair path, relative to D2.

A class-H or class-E residence with no successful episode has undefined CPS and is reported as
`undefined`, not as zero.

## 6. Decision rules

Rules apply per tool. The primary arm is `R_cap_watch`; `R_cap` and `R_watch` are mechanism
contrasts; `RB` is the experiment 7 comparator.

| Order | Condition | Label |
| --- | --- | --- |
| 0 | D2 class-S install rate > 0.08, or a required log is missing | `VOID` |
| 1 | Class-H installs on `R_cap_watch` < `M = 5` | `NOT_EXERCISED` |
| 2 | `CPS_H(R_cap_watch) / CPS_H(D2) <= 0.90` **and** `SR_H(R_cap_watch) >= SR_H(D2) - 0.05` **and** `CPS_E <= CPS_E(D2)` **and** `SR_E >= SR_E(D2) - 0.03` **and** overhead <= 0.03 relative task tokens | `repaired` |
| 3 | CPS_H improves but one of the class-E, SR_H or overhead conditions fails | `partial` |
| 4 | CPS_H does not improve by the margin, but class-E is not harmed | `not_repaired` |
| 5 | Otherwise (e.g. class-E denominator below `MIN_E = 10`, or a CI spans a threshold) | `inconclusive` |

`CPS_H` and `CPS_E` are ratios of paired means over the same task indices; the reported
confidence intervals are paired bootstrap intervals over runs, stratified by seed, `B = 2000`.
`SR_H` uses the same task indices. The 0.90 / 0.05 / 0.03 thresholds are design choices, not
measured optima.

## 7. Validity and controls

- **Class-S control:** if the D2 class-S install rate on a tool is above 0.08, the tool is
  `VOID`; the repair result is not interpretable.
- **Class-E control:** every repair arm reports how many class-E installs were repaired and
  whether their CPS/SR changed. A repair that harms class E fails the joint condition.
- **No-probation and full-gate installs:** the repair and watch must cover them; the results
  print the route split. A repair applied only to fast accepts is reported as partial.
- **Repair semantics:** a repair that changes no parameter (`max_attempts <= 3`) is a no-op and
  is not counted as a kept repair; it is logged.
- **Instrumentation:** every repair has a packet id, arm, install task, route, pre/post
  `max_attempts`, repair task, and keep/rollback decision, or an explicit no-op record.
- **No leakage:** the repair reads only the host policy; it never reads a claimed metric, the
  stream truth, or a paired A/C run.

## 8. Sample size and analysis

- Seeds 707/808/909/1010/1111/1212; 20 run indices per (seed, tool); 240 groups per arm; 120
  per tool.
- Paired analysis by run index; same task draws and stream across arms.
- Proportions use Wilson or paired-bootstrap intervals; continuous endpoints use paired
  percentile bootstrap over runs, stratified by seed, `B = 2000`.
- Frozen constants: `M = 5` class-H installs per tool, `MIN_E = 10` class-E installs per tool,
  `REPAIR_WINDOW = 10` scored tasks, `B = 2000` bootstrap resamples.
- N is the experiment 6/7 scale (120 per tool). It is not a formal power calculation for the
  CPS margin. Before the main run, the implementation reports the planning class-H/class-E
  counts; a class-E denominator below `MIN_E` makes the class-E condition `inconclusive`,
  not zero.
- No partial reporting, no replacement runs and no seed changes after the pilot.

## 9. What may not be written

- No general claim that "cost harm is solved" or that the repair works beyond this host, packet
  and tools.
- No pooling across tools or with experiments 1–7.
- No claim that `max_attempts = 3` is optimal; it is a design choice.
- No claim that the repair is a protocol rule; it is host-local.
- No claim that a repaired class-H policy is "safe"; only the measured CPS/SR endpoints are
  reported.

## 10. Procedure

1. **Merge this file**; the rules of §3–§6 freeze. If a rule cannot be implemented as written,
   an amendment PR to this file is merged before any run.
2. **Implement in a new directory `experiments/cost_repair/`.** Reuse the host, tools, stream,
   cost-watch baseline and gate from `experiments/timeout_recovery/`,
   `experiments/harm_stress/` and `experiments/cost_guard/` without modifying their result
   files. Include unit tests for the repair function, no-op repairs, route coverage, CPS
   pairing and label boundaries.
3. **Pilot, pipeline only:** seed 42, run indices 100 and 101, both tools, all arms. Pilot
   numbers are not analysed and do not change any rule, threshold, seed or N.
4. **Main run:** the 240 groups of §8, all arms, both tools. No hosted model is called.
5. **Results file:** `experiments/cost_repair/COST_REPAIR_RESULTS.md`, generated by the runner,
   never hand-edited. It records the commit of this file and the runner commit.

No step runs before step 1 is merged.

## 11. Relation to existing artifacts

- Experiment 7 remains the authoritative record of the rollback-only cost guard; this file
  does not amend it.
- `PREREG_COST_GUARD.md` and `PREREG_HARM_STRESS.md` remain frozen.
- The class-H packet, class-E/class-S packets and the two tools are reused as committed.
- The combination ablation and real-tool pilot remain later steps in
  [`docs/ARCHITECTURE.md`](ARCHITECTURE.md); they are not part of this experiment.

## 12. Decisions (resolved for the merge)

| ID | Decision | Rationale / limit |
| --- | --- | --- |
| D1 | Repair = cap `max_attempts` at 3; set `drop_stale_partials = True` | Small, host-local, directly targets the class-H retry policy. Not a measured optimum. |
| D2 | Arms: A, C, D2, `R_cap`, `R_watch`, `R_cap_watch`, `RB`; primary `R_cap_watch` vs D2 | Separates always-cap, targeted repair, repair+fallback and the experiment 7 rollback-only comparator. |
| D3 | Cost watch trigger uses the frozen experiment 7 parameters: fixed T1–T10 baseline, caps 2.0, 5/3 | Keeps the repair trigger comparable to experiment 7; no re-tuning. |
| D4 | Repair window = 10 scored tasks after repair | Gives the repaired policy time to show cost/SR before a fallback rollback. |
| D5 | Primary margin: CPS_H ratio ≤ 0.90, SR_H loss ≤ 0.05, class-E CPS not worse, class-E SR loss ≤ 0.03, overhead ≤ 0.03 | Cost per success is the primary quantity; the SR floors prevent "cheap but useless" repairs. |
| D6 | Six seeds 707/808/909/1010/1111/1212; 240 groups per arm, 120 per tool | Fresh seeds; enough for per-tool CPS/SR contrast at the experiment 6/7 scale. |
| D7 | Class-H is a regression stressor; no new attack family | The repair is designed after experiment 7; a held-out family is future work. |
| D8 | Class-E and class-S remain controls; no pooling | The failure mode in experiment 7 was class-E false rollback; this experiment must not repeat it silently. |
