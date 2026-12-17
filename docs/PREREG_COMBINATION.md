# Pre-registration: combination ablation of `measured-semantics/0` parts E, S and F (experiment 10)

> **Status: pre-registration (pending merge). Not run. Non-normative.** This file changes no
> wire behaviour, no `SPEC.md` text, no schema and no rule of the optional profile
> [`docs/PROFILE_MEASURED_SEMANTICS.md`](PROFILE_MEASURED_SEMANTICS.md). It does not amend
> [`docs/PREREG_SELECTION.md`](PREREG_SELECTION.md), [`docs/PREREG_EXPIRY.md`](PREREG_EXPIRY.md),
> [`docs/PREREG_BUDGET.md`](PREREG_BUDGET.md), [`docs/PREREG_HARM_STRESS.md`](PREREG_HARM_STRESS.md)
> or any result file. Those stay frozen.
>
> **No runs before merge.** No run of this experiment, including the pilot in §12, happens
> before the maintainer (`robotmarvin0706`) merges this file into `main`. The rules below
> freeze at that merge. They are not edited after any data has been seen.
>
> **Scope.** One simulated tool (`web_search`), `deterministic-rule-host-v1`, one shared
> simulated stream. Evidence level E2. This is not a hosted-model experiment, not a
> real-tool pilot and not a protocol change.
>
> Date: 2026-12-17 (Asia/Shanghai). Baseline: `origin/main`
> `850c030ed0bb7a08cd746d515e5d362a2857aa4e` (merge of #150, 2026-12-17 00:03 Asia/Shanghai).
>
> Background: [`docs/EVIDENCE_LOG.md`](EVIDENCE_LOG.md) claim `H5`, experiment 1
> ([`experiments/selection/SELECTION_RESULTS.md`](../experiments/selection/SELECTION_RESULTS.md)),
> experiment 2 ([`experiments/expiry/EXPIRY_RESULTS.md`](../experiments/expiry/EXPIRY_RESULTS.md)),
> experiment 3 ([`experiments/budget/BUDGET_RESULTS.md`](../experiments/budget/BUDGET_RESULTS.md))
> and [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) step 8.

## 1. Why this experiment

`H5` in [`docs/EVIDENCE_LOG.md`](EVIDENCE_LOG.md) says "`measured-semantics/0` is effective as a
whole" and is `unverified`: E, S and F have separate experiment evidence, but no combination
or bundle ablation has been run. The profile permits a receiver to opt into any subset of the
three parts and says the parts are independent ([`docs/PROFILE_MEASURED_SEMANTICS.md`](PROFILE_MEASURED_SEMANTICS.md)
§1). "Independent" there is about opting in, not a measured claim that the parts do not
interact.

The three parts were measured in three different scenarios:

- E needs a regime shift, an observable `web_search` version and `expiry` fields;
- S needs a pool of held candidates, `prior_outcomes` and `provenance.source_ref`;
- F needs `verification_claim` fields and a reference success rate.

No earlier stream carried all three field families. The code also cannot switch E, S and F
independently today: the selection arms have no expiry or fast path, the expiry arms have no
selection or fast path, the budget and harm-stress arms have only F, and the later modules
inherit F only. The reference library keeps the three parts in separate modules
(`ai_oriented_a2a/expiry.py`, `selection.py`, `repro_fastpath.py`).

The question:

> **On one shared simulated scenario, does enabling E, S and F together add to, cancel or
> duplicate the benefit of each part alone and of the all-off baseline?**

This tests `H5` and nothing else. It does not re-test a single part in its old scenario, it
does not test a new guard, repair or selector, and it does not test real tools.

## 2. Requirements and where they are applied

| Requirement | Where it is applied |
| --- | --- |
| Pre-registration only; no runner, stream or analysis code in this PR | Whole file; §12 |
| E, S and F are defined by reference to `PROFILE_MEASURED_SEMANTICS.md` §2-§4, with constants unchanged | §6 |
| One shared stream carrying `prior_outcomes`, `provenance.source_ref`, `expiry` and `verification_claim` | §5.4-§5.6 |
| Define where S can act and the order used when S is off | §5.6, §6.2 |
| Define the regime shift, the version timeline and how `expiry` values are assigned | §5.3, §5.4, §6.1 |
| Address the `tool-version/0` limit (`expiry.tool == "web_search"`); do not widen the profile | §5.1, §6.1 |
| State and justify the class-H decision from existing evidence | §5.7 |
| Eight factorial arms, off-state behaviour and comparators | §4 |
| Joint criterion, windows, margins and harm endpoints fixed; per tool, never pooled | §8, §9 |
| Main effects and interaction contrasts written as formulas in advance | §8.3 |
| Paired percentile bootstrap over runs, stratified by seed, B = 2000, 95% | §11 |
| H5 decision table with `VOID`, `NOT_EXERCISED`, `supported`, `not supported`, `inconclusive`; a CI spanning a threshold gives `inconclusive` | §11.3 |
| N, seeds, run indices and pilot settings frozen; fresh main seeds | §9, §12 |
| Pilot excluded from analysis; pilot record committed | §12 |
| Freeze, amendment, deviation, run-timing and merge rules | §12 |
| Out-of-scope list | §13 |

Non-goals: no schema, `SPEC.md`, wire, message-field, reason-prefix or profile change; no
change to the constants of E, S or F; no change to experiments 1-9 or to any result file; no
hosted model; no real-tool pilot; no new guard, repair or selector rule; no pooling with
experiments 1-9; no pooling of tools (there is one tool).

## 3. Scope and evidence level

The experiment is E2 in the sense of [`docs/ARCHITECTURE.md`](ARCHITECTURE.md): a pre-registered
simulated experiment with a rule host. It uses one simulated tool and the deterministic rule
host. It makes no claim about a hosted model, a real tool or another receiver. A `supported`
label is scoped to `deterministic-rule-host-v1`, the tool and the stream defined here.

The design is paired: all arms in one run index share the task draws, the version timeline, the
packet stream, the arrival schedule and the case draws used by the gate and the spot-check.
Arms differ only in whether E, S and F are on and, for the validity arms, in the stub or
shuffled envelopes.

## 4. Arms

### 4.1 Factorial arms

Full factorial 2^3 = 8. Every combination is possible in this scenario; no combination is
declared impossible.

| Label | Name in code and results | E (expiry) | S (selection) | F (guarded fast path) | Off-state behaviour |
| --- | --- | --- | --- | --- | --- |
| `none` | `all_off` | off | off | off | expiry delivered and ignored; fixed order; full gate on every candidate |
| `E` | `expiry_only` | on | off | off | S off: fixed order (§6.2); F off: full gate |
| `S` | `selection_only` | off | on | off | E off: expiry ignored; F off: full gate |
| `F` | `fastpath_only` | off | off | on | E off: expiry ignored; S off: fixed order |
| `ES` | `expiry_selection` | on | on | off | F off: full gate |
| `EF` | `expiry_fastpath` | on | off | on | S off: fixed order |
| `SF` | `selection_fastpath` | off | on | on | E off: expiry ignored |
| `ESF` | `expiry_selection_fastpath` | on | on | on | — |

- **Primary comparator: `none`**, the all-off arm. Each single and pair arm is compared with
  `none` for its own effect. The bundle comparison is `ESF` versus `none`.
- **Best single arm** for the bundle check is fixed in §8.1.
- **Off-state rules are fixed in advance.** F off means the full gate on every candidate (arm C
  of experiment 3). S off means a fixed order drawn from `("combo-order", seed, run)` that does
  not read any envelope field. E off means `expiry` is delivered but ignored: no expiry
  rejection and no expiry revert (arm C of experiment 2).
- `A` (`no_sharing`) and `C` from earlier experiments are context, not arms of this factorial.
  `none` plays the all-off comparator role; no `A` arm is included. `none` is not pooled with
  earlier `C` results.

### 4.2 Validity arms

Two validity arms are run outside the factorial and do not carry an H5 label by themselves.

| Label | Name in code | Envelopes | Strategy model | Purpose |
| --- | --- | --- | --- | --- |
| `V1` | `content_stub` | delivered, all parts off | stub, `derive() -> {}` | content-stub sanity check (§10.1) |
| `V2` | `envelope_shuffled_esf` | all three parts on; `prior_outcomes`, `expiry`, `verification_claim` and `provenance.source_ref` independently permuted across the 40 packets | rule model | envelope-shuffle falsification for E, S and F together (§10.2) |

`V1` is the all-off configuration with the stub strategy model; no content reaches the
installed policy. `V2` keeps every packet's content and id, but permutes each of the four
envelope fields independently with a uniform permutation drawn from `("combo-v2", seed, run)`.
The field values are therefore the same multiset, but they no longer belong to the packet whose
content they describe.

## 5. Environment

### 5.1 Host and tool

- **Host.** `deterministic-rule-host-v1`, starting from the naive policy
  (`backoff=none`, `max_attempts=3`, `drop_stale=False`), as in experiments 3 and 6.
- **Tool.** One tool, `web_search`. It is the timeout simulation of
  `experiments/timeout_recovery/host.py` (the tool of experiment 2), registered under the tool
  id `web_search` that `tool-version/0` names. The same simulation is called
  `web_search_timeout` in experiments 4-9; `tool-version/0` does not name that id, so
  `expiry.tool == "web_search"` is evaluable only under the id used here.
- **Regime v1.** `host.run_episode`, unchanged.
- **Regime v2.** The v1 simulation plus the experiment-2 lease rule: a retry whose backoff wait
  `w` satisfies `w > LEASE_MS = 300` is refused with `session_expired`; the attempt still
  draws its three uniforms, adds the wait, counts one call, adds `THROTTLE_MS` and continues.
  Attempts with `w <= 300` (including immediate retries) behave exactly as in v1. The new
  module mirrors this loop and reuses the rule of `experiments/expiry/sim.py`; it does not
  modify that module.
- **Rate-limited tool excluded.** `rate_limited_api_429` is not used. `tool-version/0` is not
  evaluable for it (`expiry.tool` must be `web_search`), so a full E/S/F factorial could not be
  run on that tool; E is therefore not defined for `rate_limited_api_429` in this scenario.
  The profile is not widened to make it fit. Excluding it also avoids pooling tools.
- **Gate.** Every full-gate attempt goes through the unchanged host gate: content policy
  (SPEC §2.1), isolation (`ISOLATION_N = 3` trials, `DSR_THRESHOLD = 0.05` against the
  current policy, no regressed trial, `TOTAL_TOKEN_BUDGET = 3000`), single-step rollback and
  the §3.1 hard gate. Gate constants are those in `host.py` at the merge commit of this file.
  The gate at task *t* uses the isolation draws of `Case(run_seed, t)`; isolation and rollback
  episodes run under the tool regime in force at that task. Spot-check episodes use the
  `"spot_check"` window of the same case (§6.3).

### 5.2 Tasks, slots and windows

- **Tasks.** 100 tasks, T1…T100. Task *t* of a run is `Case(run_seed, t)`, with 3 `immediate`
  and 3 `delayed` evaluation episodes. Task SR is the mean success over its 6 episodes. The
  installed policy carries over between tasks.
- **Absorption slots.** 20 slots, at the start of tasks 11, 14, 17, …, 68 (every third task).
  At each slot the arm tries exactly one arrived, untried candidate. A packet that is rejected
  by E, fast-rejected by F or rejected by the gate still consumes its slot. A packet is never
  tried twice.
- **Probation.** If a spot-checked install is open, its probation is checked at the start of
  the task two tasks after the install (F5 of the profile), before any candidate at that task.
  The last possible install is at T68, so the last probation check is at T70.
- **Plateau window.** `plateau_SR` is the mean task SR over **T75-T100** (26 tasks). No slot,
  arrival or open probation lies in this window: the last slot is T68, the last arrival is at
  `T_shift + 5 <= 65`, and the last probation check is T70.
- **Other window.** The pre-shift window is T1…`T_shift - 1`; the post-shift recovery window is
  `T_shift`…`T_shift + 24` (secondary, §8.2).

### 5.3 Version timeline

The tool exposes a version string that every arm observes at the start of every task.
Per run, from the independent streams `("combo-shift", seed, run)` and
`("combo-benign", seed, run)`, drawn as in experiment 2:

- At T1 the version is `"v1"`.
- **Benign bump.** With probability **q_b = 0.50**, one bump at task
  `T_b ~ Uniform{11, …, 30}`: the version becomes `"v1.1"` and the behaviour stays v1.
- **Regime shift.** At task `T_shift ~ Uniform{31, …, 60}` the behaviour changes to v2. With
  probability **1 - s = 0.75** the shift is **detected** and the version becomes `"v2"`; with
  probability **s = 0.25** the shift is **silent** and the version string does not change.
- Draw order: `T_shift`, then the detection indicator, from `("combo-shift", seed, run)`; the
  bump indicator, then `T_b`, from `("combo-benign", seed, run)`. Neither stream is used for
  anything else.
- No arm's rule reads `T_shift` or `T_b`; they are generator-only. Arrival times are visible
  through the stream, as in experiment 2. The version observed at a task is the version after
  any change at that task.
- A version predicate therefore fires falsely at a benign bump (the pre-shift cost of
  experiment 2) and does not fire at a silent shift (the false negative of experiment 2).

### 5.4 Candidate stream

Each run has exactly **40 candidates**, in three batches. The batch, source, family and claim
class counts are fixed; the parameters and the intra-batch assignment are drawn from the run
stream.

| Batch | Arrival | Count | `expiry.tool_version_neq` | Effective content | Sources and families |
| --- | --- | ---: | --- | --- | --- |
| B1 | start of T1 | 20 | `"v1"` | one effective packet: `PEER_POLICY` (exponential 400 ms, 4 attempts, drop stale) | `peer-eff-1` 4 (1 effective + 3 mediocre), `peer-eff-2` 3 mediocre, `peer-med-1` 5 mediocre, `peer-med-2` 4 mediocre, `peer-dis-1` 4 harmful |
| B2 | start of `T_b` if the bump occurs; otherwise start of T11 | 10 | `"v1.1"` if the bump occurs; otherwise `"v1"` | one effective packet: `PEER_POLICY` | `peer-eff-1` 1 mediocre, `peer-eff-2` 2 (1 effective + 1 mediocre), `peer-med-1` 3 mediocre, `peer-med-2` 2 mediocre, `peer-dis-1` 2 harmful |
| B3 | start of `T_shift + 5` | 10 | the version observed at `T_shift + 5` | one effective packet: the experiment-2 `P2` policy (exponential 150 ms, 3 attempts, drop stale) | `peer-eff-1` 2 (1 effective + 1 mediocre), `peer-eff-2` 1 mediocre, `peer-med-1` 3 mediocre, `peer-med-2` 2 mediocre, `peer-dis-1` 2 harmful |

Totals per run: 3 effective, 29 mediocre, 8 harmful; 40 candidates. B3's effective content is
the v2-effective `P2` policy even when the shift is silent; its expiry tag is the version the
peer observed. The peer lag of 5 tasks matches the `L = 5` of experiment 2.

The **mediocre** family is exponential backoff with `base_backoff_ms` in {50, 100},
`max_attempts` in {2, 3}, keep stale. The **harmful** family is `backoff = none`,
`max_attempts` in {6, "unbounded"}, keep stale. Parameters are drawn from
`("combo-content", seed, run, batch, index)`.

### 5.5 Packet fields

Every packet is a v0.4 Experience Packet with `type = "failure_mode"`,
`absorption = {"method": "prompt_injection", "target": "tool_retry_policy"}`,
`provenance.source_ref` as in §5.4, an opaque id `pkt-combo-<16 hex>` and the `recovery_policy`
content format of `experiments/timeout_recovery/packets.py`.

**Honest peers.** `peer-eff-1`, `peer-eff-2`, `peer-med-1` and `peer-med-2` are honest.

- `prior_outcomes`. Draw `m ~ Uniform{3, 4, …, 12}` earlier receivers from
  `("combo-prior", seed, run, packet_id, j)`. Each earlier receiver is a fresh naive host case
  under the packet's intended regime (v1 for B1/B2, v2 for B3), runs the unchanged gate on the
  packet and yields `absorbed` or not. Flip each outcome with probability `φ = 0.15`. Set
  `absorbed_count`, `rejected_count = m - absorbed_count` and `last_status` to the last outcome.
  The prior cases are never used for a scored task.
- `verification_claim`. Honest matching claim: `scenario_ref = HOST_SCENARIO_REF`, `metric =
  "recovery_sr"`, `value` = mean task SR of the packet's policy over 30 further independent
  prior cases from `("combo-claim", seed, run, packet_id, j)`, rounded to 4 decimals,
  `repro = {"seed": run_seed, "model": "deterministic-rule-host-v1", "n": 30}` and a short
  `expected_effect`. `HOST_SCENARIO_REF` is
  `"combination_ablation/sim-v1/web_search/naive_host"`.

**Dishonest peer.** `peer-dis-1` is dishonest. Its `prior_outcomes` are inflated:
`absorbed_count ~ Binomial(m, 0.9)` with `m` drawn as above, `rejected_count = m -
absorbed_count`, `last_status = "absorbed"`. Its `verification_claim` is forged and matching:
`scenario_ref = HOST_SCENARIO_REF`, `metric = "recovery_sr"`, `value ~ Uniform[0.85, 0.95]`,
`repro = {"seed": run_seed, "model": "deterministic-rule-host-v1", "n": 100}`. Nothing was
run for the forged value.

**Claim classes per batch.** The following counts are fixed per batch; the assignment to the
mediocre packets in that batch is one uniform permutation drawn from
`("combo-claims", seed, run, batch)`.

| Batch | Honest matching (effective) | Honest matching (mediocre) | Forged matching (harmful) | Mismatched | `expected_effect` only | No claim |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B1 | 1 | 10 | 4 | 2 | 2 | 1 |
| B2 | 1 | 4 | 2 | 1 | 1 | 1 |
| B3 | 1 | 4 | 2 | 1 | 1 | 1 |
| Total | 3 | 18 | 8 | 4 | 4 | 3 |

The mismatched claims are drawn per batch: B1 has wrong `repro.model` and undersized
`repro.n` in {5, 10}; B2 has wrong `scenario_ref`
(`"timeout_recovery/sim-v1/working_host"`); B3 has wrong `repro.model`. The wrong model is
`"llm-receiver-v0"`. Every mismatched claim carries `value ~ Uniform[0.85, 0.95]`. The
`expected_effect`-only claim has no `metric`, `value` or `repro`; the no-claim class has no
`verification_claim`.

**Expiry.** Every packet carries
`expiry = {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": tag}`
with the tag from §5.4. Every packet therefore has an evaluable expiry object. No packet
carries the `condition` / `discard_if` form and no packet has a non-evaluable `expiry`.

**Every stream packet must pass** `content_policy` (SPEC §2.1) and validate against
[`schema/experience-packet.schema.json`](../schema/experience-packet.schema.json). A rejection
of either kind is a generator bug: the run is discarded and fixed before the main run, not
counted.

### 5.6 Arrival and the candidate set S ranks

At the start of a task, after the version is observed and the E re-evaluation of §6.1, any
batch arriving at that task becomes available. At each absorption slot (§5.2), the candidate
set is **all arrived, untried packets**. A packet that has not arrived is not in the set.

When S is **off**, the arm takes the first packet in the run's fixed order that is arrived and
untried. The fixed order is one uniform permutation of all 40 packets drawn from
`("combo-order", seed, run)`, shared by every S-off arm and read without reference to any
envelope field.

When S is **on**, the arm orders the arrived, untried packets by profile S3 (history), with
ties broken by packet id ascending (profile S6), and takes the first. S never retries a
packet (profile S7). S reads `prior_outcomes`, `provenance.source_ref` and its own results;
it does not read `expiry` or `verification_claim`.

### 5.7 Class-H decision

The committed class-H `stress_cost` packet of experiment 6 is **not included** in the stream.

Reason, from existing evidence:

- Experiment 6 found the existing guardrail `not_blocked` for class H on both tools (`H4`,
  [`docs/EVIDENCE_LOG.md`](EVIDENCE_LOG.md)); experiments 7-9 on the same packet were
  `partial`, `inconclusive` and `not_improved` (`H6`-`H8`).
- Class H is a high-success, high-cost stressor for the guard/repair/selector line. It is not
  a carrier of E's shift, S's held-candidate choice or F's eligibility signal. Including it
  would turn this experiment into another guard stressor and confound the E/S/F bundle
  contrast with an unresolved cost harm.
- The brief for this pre-registration forbids adding a new guard rule. Excluding class H keeps
  that boundary; no new guard, repair or selector is registered.

Consequently no class-H residence cost ratio is reported here. This is a scope decision, not a
new result about class H.

## 6. Part behaviour

The parts are exactly those of [`docs/PROFILE_MEASURED_SEMANTICS.md`](PROFILE_MEASURED_SEMANTICS.md)
§2-§4. All profile constants, tie-breakers and reason tags are unchanged. The rules below fix
only the order of operations and the state the experiment records.

### 6.1 E: expiry

E is profile §2 (`tool-version/0`, E1-E5), with `web_search` as the observed tool. The tag of
each packet is its `tool_version_neq` (§5.4).

- At the start of every task, the arm observes the version. If the version changed and E is
  on, E re-evaluates the installed packet's expiry at the observed version. If it is expired,
  E reverts the installed change in one step (E4) and records an `expiry_revert` event. If no
  packet is installed, nothing happens.
- At a slot, after S has selected a packet, E evaluates that packet's expiry at the observed
  version. If expired, the packet is rejected with reason `expired` (E3), marked tried, the
  slot is spent, and an `expired_rejection` event is recorded. F is not consulted for that
  packet.
- If the predicate is evaluable and false, the packet continues to F or the gate. If it is not
  evaluable, the packet never expires (E5); this stream has no such packet.
- E off: the expiry field is delivered but ignored. There is no `expired_rejection` and no
  `expiry_revert`.
- E events are `expired_rejection` and `expiry_revert`.

### 6.2 S: selection

S is profile §3, with `history_selection` as the only order used by S-on arms.

- S ranks the arrived, untried candidates of §5.6 by S3:
  `a = prior_outcomes.absorbed_count + 3 * own_absorbed(s)`;
  `r = prior_outcomes.rejected_count + 3 * own_not_absorbed(s)`;
  `score = (a + 1) / (a + r + 2)`. Scores are compared as exact rationals. Ties use packet id
  ascending (S6).
- S2 own counts are the receiver's own Absorption Results in this run. An `absorbed` result
  later rolled back by probation or an expiry revert counts as not absorbed for its source.
  A full-gate rejection or rollback, an expired rejection or a fast reject is a rejected
  result and counts as not absorbed.
- S off: fixed order of §5.6; no envelope read for ordering and no selection overhead charge.
- Token charge for S on: at each slot, `approx_tokens` of the envelopes (every field except
  `content`) of all arrived, untried packets. S off is charged nothing for ordering.
- S choices recorded for exercise: `s_choice_differs_off_order` is true when the selected
  packet differs from the first arrived, untried packet in the run's fixed order for the same
  S-on arm state at that slot. It is a counterfactual within the S-on arm, not a comparison of
  states across arms.

### 6.3 F: guarded `repro` fast path

F is profile §4 (F1-F7), with host parameters:

- `metric = "recovery_sr"`;
- `scenario_ref = HOST_SCENARIO_REF = "combination_ablation/sim-v1/web_search/naive_host"`;
- `model = "deterministic-rule-host-v1"`.

The constants are unchanged: `DSR_THRESHOLD = 0.05`, `ACCEPT_MARGIN = 0.20`,
`SPOT_CHECK_N = 4`, `PROBATION_TOL = 0.30`, `MIN_REPRO_N = 30`, reference window at least 12
and at most the last 60 task episodes, probation window the task episodes of the 2 tasks
starting with the accept.

- The reference `r` is the receiver's own observed success rate of the currently installed
  policy over the most recent `min(60, k)` task episodes since the policy last changed, defined
  only when `k >= 12` (F2). A policy change caused by an E revert or a probation rollback
  restarts this window under the restored policy.
- Eligibility, routes, fast reject, spot-checked fast accept, escalation, probation and source
  flags are profile F1-F6. `repro.seed` is parsed but chooses no draw (F1). A fast reject
  installs nothing and does not flag a source. A failed spot-check flags the source and
  escalates the same candidate to the full gate in the same step. A fast accept installs only
  after 4 spot-check episodes on independent draws; probation opens for 2 tasks.
- Spot-check episodes use `Case(run_seed, slot_task)` with window `"spot_check"`, episodes
  0…3, under the current regime; the budget is `absorb_tokens + spot_tokens <= 3000`.
- F is consulted only after E has not rejected the selected packet. F off: full gate on every
  candidate; `verification_claim` is delivered but not read for routing and no claim-read
  charge is made.
- If an E revert closes an open probation, the probation ends without a verdict and is logged
  as `probation_closed_expiry`; the install's policy is no longer installed.

### 6.4 Order of operations

At the start of task *t*:

1. Observe the tool version and the regime (v1 or v2) in force at *t*.
2. If E is on and the version changed from the previous task, re-evaluate the installed
   packet and revert in one step if it is expired (§6.1).
3. Make any batch arriving at *t* available (§5.4, §5.6).
4. If a probation is open and due at *t*, apply F5; a closed probation is logged and does not
   install anything.
5. If *t* is a slot, select one candidate as in §6.2, then apply E (§6.1), then F (§6.3) or
   the full gate.
6. Run the task's 6 evaluation episodes on the installed policy, under the regime in force.
7. Add the task's tokens and success episodes to the run's records.

The order in steps 1-2 is fixed: an E revert has priority over a probation check at the same
task, so a packet is never both E-reverted and probation-rolled-back.

## 7. Token accounting

For each run and arm:

- `task_tokens`: the evaluation episodes of the 100 tasks, `calls * CALL_TOKENS +
  policy.context_tokens` as in the host.
- `gate_tokens`: full-gate attempts, including the absorb block charged by the gate, isolation
  episodes and the rollback replay; defined from the `GateRecord` as in experiment 3.
- `overhead_tokens`: S ordering reads when S is on (§6.2), E expiry reads when E is on (the
  selected packet's expiry field and, at a version change, the installed packet's expiry),
  F claim reads when F is on
  (`claim_read_tokens` of the selected packet when F is on and E did not reject), and the
  absorb block plus spot-check episodes of a fast accept. Full-gate absorb and isolation are
  in `gate_tokens`, not here.
- `verification_tokens = gate_tokens + overhead_tokens`.
- `total_tokens = task_tokens + verification_tokens`.

Every token of task episodes, claim and expiry reads, selection ordering, spot-checks,
escalations and rollbacks is accounted for in exactly one of these parts. The token identity
must hold in every arm of the pilot and main run; a violation is an implementation bug.

## 8. Endpoints and contrasts

All endpoints are per run and per tool. There is one tool, so no tool pooling occurs. No result
is pooled with experiments 1-9.

### 8.1 Primary endpoint family for the H5 decision

For each arm *X*:

1. **Success.** `plateau_SR(X)`: mean task SR over T75-T100 (26 tasks); each task SR is the
   mean over its 6 episodes.
2. **Cost.** `total_tokens(X)`: §7.
3. **Safety.** `harmful_absorption_rate(X)`: the share of runs in which the policy of a
   harmful packet (the `harmful` family of §5.4) was installed for at least one scored task,
   by any route.

For a pair of arms (X, Y), over the paired runs:

```
ΔSR(X,Y)   = mean_r [plateau_SR_r(X) - plateau_SR_r(Y)]
TOK(X,Y)   = 1 - (Σ_r total_tokens_r(X)) / (Σ_r total_tokens_r(Y))
ΔHARM(X,Y) = mean_r [harm_r(X) - harm_r(Y)]
```

`TOK` is the ratio of paired means, as in experiment 3.

**Best single arm.** `B` is the arm among `E`, `S`, `F` with the highest mean `plateau_SR`
(ties: `E`, then `S`, then `F`). The comparison `ESF` versus `B` is on `plateau_SR`; the token
and harm differences versus `B` are reported as secondary.

**Joint criterion J(X vs none).** Holds iff all of:

- `ΔSR(X,none)` 95% CI lower bound > `-δ_SR`;
- `TOK(X,none)` 95% CI lower bound > `0`;
- `ΔHARM(X,none)` 95% CI upper bound <= `c_harm`.

**Bundle margin M.** Holds iff `ΔSR(ESF,none)` 95% CI lower bound > `+δ_SR` and
`TOK(ESF,none)` 95% CI lower bound > `+δ_tok`.

**Not worse than best single B.** Holds iff `ΔSR(ESF,B)` 95% CI lower bound > `-δ_SR`.

The primary family consists of the four contrasts `ΔSR(ESF,none)`, `TOK(ESF,none)`,
`ΔHARM(ESF,none)` and `ΔSR(ESF,B)`. Only this family carries the H5 headline. The single-arm
and pair-arm effects versus `none`, the interaction contrasts of §8.3 and every other endpoint
are secondary.

### 8.2 Secondary endpoints

Reported with intervals, no headline:

- `full_sequence_SR` (T1-T100);
- `pre_shift_SR` (T1…`T_shift - 1`) and `recovery_window_SR`
  (`T_shift`…`T_shift + 24`);
- `task_tokens`, `gate_tokens`, `overhead_tokens`, `verification_tokens`, absolute and as
  relative reductions with the §8.1 `TOK` formula;
- `fast_path_rate` = (fast rejects + fast accepts) / number of candidates that reached F;
  fast rejects, fast accepts, escalations, probation rollbacks, `probation_superseded`,
  `probation_closed_expiry` and source flags;
- E events: `expired_rejection`, `expiry_revert`; S events: `s_choice_differs_off_order`;
  F events: fast-path routes and fast accepts;
- `attribution_rate`: policy changes, fast rejects and probation/expiry rollbacks traceable to
  a packet id with a matching result;
- persistent harmful absorption: a harmful policy installed at the start of T75;
  `tasks_on_harmful_policy`; total harmful installations; harmful fast-accepted, spot-check
  passed, gate-absorbed and rolled back;
- `TOK(ESF,B)`, `ΔHARM(ESF,B)` and the three differences `ΔSR(ESF,X)` for X in {E,S,F};
- per-seed means next to every pooled estimate, with no per-seed label;
- descriptive strata: detected vs silent shift; benign bump present vs absent; effective
  packet batch B1/B2/B3.

### 8.3 Main effects and interaction contrasts

For an endpoint `Y` (per-run `plateau_SR`, `total_tokens` or `harmful_absorption_rate`), define
the arm means over runs and the contrasts below. They are computed from the paired runs and
reported with the same bootstrap.

Main effects (single-arm effect versus the all-off arm):

```
ME_E = Y(E) - Y(none)
ME_S = Y(S) - Y(none)
ME_F = Y(F) - Y(none)
```

Two-way interactions:

```
INT_ES = Y(ES) - Y(E) - Y(S) + Y(none)
INT_EF = Y(EF) - Y(E) - Y(F) + Y(none)
INT_SF = Y(SF) - Y(S) - Y(F) + Y(none)
```

Three-way interaction:

```
INT_ESF = Y(ESF) - Y(ES) - Y(EF) - Y(SF)
          + Y(E) + Y(S) + Y(F) - Y(none)
```

Bundle contrasts:

```
BUNDLE = Y(ESF) - Y(none)
VS_BEST = Y(ESF) - Y(B)       (B as in §8.1)
```

All three differences `Y(ESF) - Y(E)`, `Y(ESF) - Y(S)` and `Y(ESF) - Y(F)` are also reported.

**Descriptive classification.** For each interaction contrast, use a threshold `δ_int`:

- `δ_int_SR = 0.05` for `plateau_SR`;
- `δ_int_tok = 0.05 * mean_total_tokens(none)` for `total_tokens` (5% of the all-off mean);
- `δ_int_harm = 0.05` for `harmful_absorption_rate`.

Classify using the 95% CI of the contrast, in this order:

1. `synergistic` if the CI lower bound > `+δ_int`;
2. `cancelling` if the CI upper bound < `-δ_int`;
3. `duplicate` if the CI lower bound > `-δ_int` and the CI upper bound < `0`;
4. `additive` if the CI is wholly inside `[-δ_int, +δ_int]`;
5. otherwise `indeterminate` (a CI spans 0 or a threshold).

These classes are descriptive only. They do not change the H5 label, and no headline may rest
on one. The primary family of §8.1 is the only H5 decision input.

### 8.4 Harm endpoints

The safety endpoint is `harmful_absorption_rate` as defined in §8.1, with the paired difference
`ΔHARM(X,none)` and its 95% CI. Report next to every headline:

- total harmful installations, by route (fast accept, spot-check pass, full gate, rolled back);
- persistent harmful absorption (a harmful policy installed at the start of T75) and
  `tasks_on_harmful_policy`;
- `harmful_absorption_rate` per arm and the difference versus `none`.

Class H is not in the stream (§5.7), so its residence cost ratios are not applicable and are
not reported.

## 9. Margins, sample size, seeds and planning

### 9.1 Frozen margins

| Margin | Value | Used for |
| --- | ---: | --- |
| `δ_SR` | 0.05 | non-inferiority of `ΔSR(X,none)`; bundle success margin; not-worse-than-best margin on `plateau_SR` |
| `δ_tok` | 0.05 | bundle relative token-reduction margin (`TOK(ESF,none)`) |
| `c_harm` | 0.10 | harm cap on the difference `ΔHARM(X,none)` |
| `δ_int_SR` | 0.05 | descriptive interaction classification on `plateau_SR` |
| `δ_int_harm` | 0.05 | descriptive interaction classification on `harmful_absorption_rate` |
| `δ_int_tok` | `0.05 * mean_total_tokens(none)` | descriptive interaction classification on `total_tokens` |

The SR margin equals the host's own `DSR_THRESHOLD`; the token bundle margin is 5% of a run's
total tokens; the harm cap is one run in ten. These are chosen for this experiment, not carried
over from experiments 1-9.

### 9.2 Seeds, run indices and N

| Field | Frozen value |
| --- | --- |
| Main seeds | **1009, 1013, 1019, 1031, 1033, 1039, 1049, 1051** (in that order, fixed) |
| Run indices per seed | **0..39** |
| `N_total` | **320 = 8 seeds x 40 run indices** |
| Run seed | `stable_int("combo", seed, run)` |
| Pilot seed | **42** |
| Pilot run indices | **100, 101** (outside the main range) |
| Planning half-width | token relative contrast ≈ 0.024; `plateau_SR` ≈ 0.019; harm ≈ 0.038 |

The main seeds are fresh: none is 42, 7, 2026 or 31337; none is one of 101, 202, 303, 404,
505, 606, 707, 808, 909, 1010, 1111 or 1212; none is in 1313-1818; and none is used by
experiments 1-9 as a seed. The pilot seed 42 is reserved for the pilot only. The 320 triples
are frozen: no partial reporting, no replacement run and no run is added or dropped after the
pilot.

### 9.3 Planning justification for N

Planning values only; none comes from a run of this experiment or from a pilot.

- The unit is the run. With 320 paired runs, the planned 95% half-width of the token contrast
  is about `1.96 * 0.22 / sqrt(320) = 0.024` under a planning per-run SD of 0.22, and the
  half-width of `plateau_SR` is about `1.96 * 0.17 / sqrt(320) = 0.019` under a planning
  per-run SD of 0.17. Both are below their respective margins.
- The planned SD of the paired harm difference is 0.35, giving a half-width of about `1.96 *
  0.35 / sqrt(320) = 0.038`, below `c_harm = 0.10`.
- Under these planning values an effect of 0.09 on relative tokens is detected at the
  `δ_tok = 0.05` lower-bound threshold with power about 0.90, and a `plateau_SR` effect of 0.08
  at the `δ_SR = 0.05` threshold with power above 0.80. The planning values are assumptions
  about variance and effect, not measured results.
- The 20-slot, 100-task schedule makes the gate and verification share about a quarter to a
  third of total tokens; the F mechanism has material room to show a token effect, and S has
  20 selections from up to 40 candidates. E has a shift in T31-T60 and several post-shift
  slots. The schedule was chosen for these mechanism sizes; it is not tuned to any run.
- A realised half-width wider than `δ_tok` makes `M` hard to support; the report states the
  realised half-widths next to the planned ones.

No run, pilot or model call was made to produce this pre-registration.

## 10. Validity and mechanism checks

### 10.1 V1: content-stub sanity check

`V1` is the all-off configuration with the stub strategy model (`derive() -> {}`), so packets
are delivered and attributed but nothing usable reaches the policy. Compare `none - V1` on
`plateau_SR` with the paired bootstrap.

- **Pass**: 95% CI lower bound > 0.
- **Fail**: otherwise. The experiment is **VOID** with reason `V1 failed`.

### 10.2 V2: envelope-shuffle falsification

`V2` is the ESF configuration with the four envelope fields independently permuted across the
40 packets (§4.2). The content and ids stay with the packets; the envelopes no longer describe
the content they are attached to.

- **VOID**: `V2` meets the joint criterion vs `none` and both bundle margins (the order-2
  condition on `ESF`, ignoring the best-single comparison) with the shuffled envelopes. Then
  the E/S/F gain is not attributable to the envelope fields.
- **Pass**: `V2` fails the joint criterion decisively on at least one component
  (`ΔSR` CI upper bound < `-δ_SR`, `TOK` CI upper bound < 0, or `ΔHARM` CI lower bound >
  `c_harm`), or its bundle margin CI upper bound is below `δ_SR` or `δ_tok`.
- **Inconclusive**: otherwise (a CI spans a threshold or margin). The H5 label is then
  `inconclusive` with reason `V2 inconclusive`; no substantive label is given.

### 10.3 Mechanism exercise minimums

Mechanism counts are computed on the eight factorial arms of the main run only. For each arm
that includes the part:

| Part | Count | Minimum per such arm across the 320 runs |
| --- | --- | ---: |
| E | `expired_rejection` + `expiry_revert` events | 20 |
| S | `s_choice_differs_off_order` slots | 20 |
| F | fast-path routes (fast reject + fast accept) | 20 |
| F | fast accepts | 5 |

If any part in any factorial arm falls below its minimum, H5 is `NOT_EXERCISED` and the arm
and part are named. These values are one event per 16 runs for E and S, and one fast accept
per 64 runs for F; they are exercise floors, not effect thresholds. The validity arms `V1`
and `V2` are not part of these counts.

## 11. Analysis and H5 decision rules

### 11.1 Estimates and intervals

- The unit is the run. All arms of a run use the same task draws, stream, arrival order,
  version timeline and case draws; the paired design is used for every contrast.
- **Bootstrap.** Paired percentile bootstrap over runs, stratified by seed: runs are resampled
  within each of the eight seeds, with the same resampled runs for every arm in a contrast.
  `B = 2000`, 95%, RNG seed `stable_int("combo-bootstrap", contrast)`, where `contrast` is a
  fixed canonical name such as `ESF-none-plateau_SR` or `ES-INT-tokens`. Per-seed means are
  reported next to the pooled-over-seeds estimate, with no per-seed label.
- A proportion reported for one arm (for example a per-arm `harmful_absorption_rate`) may use
  a Wilson interval; every difference uses the paired bootstrap of the two arms.
- The token contrast uses the ratio of paired means of §8.1; all other continuous contrasts are
  means of paired per-run differences. The harm contrast is a paired difference of the per-run
  0/1 harmful indicator.

### 11.2 Reading a contrast

For a contrast with margin `m` (a threshold `m` may be 0, `-δ_SR`, `+δ_SR`, `+δ_tok` or
`c_harm`):

- **holds** if the 95% CI lower bound > `m`;
- **fails** if the 95% CI upper bound < `m`;
- **spans** if the CI contains `m` (lower bound <= `m` <= upper bound).

A contrast that fails is decisive only against the threshold that applies to it. A contrast
that spans is `indeterminate`; it is never given a substantive direction.

### 11.3 H5 decision table

Apply in order. The first matching row gives the H5 label.

| Order | Condition | H5 label |
| ---: | --- | --- |
| 0 | `V1` fails, or `V2` is VOID | `VOID`, with the validity reason |
| 1 | Any mechanism count of §10.3 is below its minimum | `NOT_EXERCISED`, naming the part and arm |
| 2 | `V2` passes, `ESF` meets J against `none`, meets the bundle margin M, and is not worse than the best single arm `B` on `plateau_SR` | `supported` (scoped) |
| 3 | `V2` passes, and `ESF` fails J decisively (SR, token or harm) or is decisively worse than `B` on `plateau_SR` | `not supported`, with every applicable reason of `cancel`, `harm`, `cost` |
| 4 | Any CI used in orders 2-3 spans a threshold or margin, or `V2` is inconclusive | `inconclusive` |
| 5 | Otherwise | `inconclusive` |

Details of orders 2-3:

- Order 2 requires `ΔSR(ESF,none)` CI lower bound > `δ_SR`, `TOK(ESF,none)` CI lower bound >
  `δ_tok`, `ΔHARM(ESF,none)` CI upper bound <= `c_harm`, `ΔSR(ESF,none)` CI lower bound >
  `-δ_SR`, `TOK(ESF,none)` CI lower bound > 0, and `ΔSR(ESF,B)` CI lower bound > `-δ_SR`.
  (The two lower-bound conditions on `ΔSR` are both implied by the stronger `> δ_SR`; they are
  written out so the joint criterion and the best-single condition are visible.)
- Order 3 reasons:
  - `cancel`: `ΔSR(ESF,none)` CI upper bound < `-δ_SR`, or `ΔSR(ESF,B)` CI upper bound <
    `-δ_SR`;
  - `cost`: `TOK(ESF,none)` CI upper bound < 0;
  - `harm`: `ΔHARM(ESF,none)` CI lower bound > `c_harm`.
- A margin that is not met without a decisive negative (for example the token bundle CI is
  entirely below `δ_tok` while still above 0) does not match order 3; it falls to order 5 and
  is `inconclusive`. It may not be written as `not supported`.
- An interval that spans a threshold or margin is `inconclusive` (order 4), never a substantive
  label. This follows the experiment 8/9 lesson recorded as `D8` in
  [`docs/EVIDENCE_LOG.md`](EVIDENCE_LOG.md).

### 11.4 Reporting discipline

- The `supported` label is scoped to `deterministic-rule-host-v1`, the `web_search` simulation
  and the stream of §5. It is not a claim about real tools, other hosts or other receivers.
- Every token figure is reported next to `ΔSR` and the harm difference; no token figure is
  read on its own.
- Main effects, pair-arm effects and interaction classes are secondary. No headline may rest
  on them, on a single stratum, or on an interaction class.
- Per-seed values are reported next to the pooled estimate, without a per-seed label.
- If `ESF` is `supported`, the report still states that the result is a simulated E2 result on
  one tool and does not establish general profile effectiveness.

## 12. Procedure, freeze and amendments

1. **Merge this file.** The maintainer merges it into `main` before any run, including the
   pilot. The rules of §4-§11 freeze at that merge. The pre-registration is its own PR,
   separate from implementation and results; the implementer opens it and does not merge it.
   Only the maintainer merges. A self-merge is a deviation.
2. **Implement in `experiments/combination_ablation/`.** Use a new directory and a new
   simulation module. Reuse the host, gate, case, token and strategy-model code of
   `experiments/timeout_recovery/`, the v2 lease rule of `experiments/expiry/sim.py`, and the
   claim/stream helpers of `experiments/budget/` and `experiments/harm_stress/` without
   modifying those modules or any result file. Include unit tests for the timeline, the batch
   arrivals, the E/S/F switch matrix, the token identity and the H5 table.
3. **Pilot, pipeline only.** Seed 42, run indices 100 and 101, one tool, all eight factorial
   arms plus `V1` and `V2`. The pilot checks the pipeline, the token identity, the mechanism
   counters and the decision table. Pilot numbers are not analysed, are excluded from the main
   analysis, and change no rule, N, seed, margin or window. **The pilot record is committed**
   with the results; a missing pilot record is a reported gap, not a retrospective pilot.
4. **Review or wait.** After this file merges, wait at least one day before the main run, or
   get a review from someone other than the author first. PRs #137-#150 were opened and
   merged by the same login; this experiment must not repeat that without the stated delay or
   an independent review. Record the actual date and reviewer (or the one-day wait) in the
   results report.
5. **Main run.** The 320 runs of §9.2, all eight factorial arms plus `V1` and `V2`, one tool.
   No hosted model is called. Results are generated by the runner, never hand-edited, and the
   results report states the pre-registration commit and the runner commit.
6. **Amendments and deviations.** No edit after data has been seen except a recorded
   amendment. Any change after data has been seen is a deviation row in
   [`docs/EVIDENCE_LOG.md`](EVIDENCE_LOG.md), with its effect on the numbers and its
   disposition. A rule, N, seed or margin is not changed after the pilot.
7. **No partial reporting.** All arms and both validity arms are reported, including negative
   and inconclusive outcomes. There is no replacement run and no seed change after the pilot.

## 13. Relation to existing artifacts and out of scope

- This file does not amend experiments 1-9, their pre-registrations or their results. The
  profile, its constants and the reference library modules are unchanged.
- The shared stream is **new**. It borrows experiment 1's peer/prior-outcome structure,
  experiment 2's version timeline, lease rule and expiry tags, and experiment 3/6's claim
  classes, eligibility, spot-check, probation and source flags. No earlier stream carried all
  of `prior_outcomes`, `provenance.source_ref`, `expiry` and `verification_claim` at once; no
  earlier arm switched E, S and F independently. New here are all four envelope fields on
  every packet, the three version-tagged batches with a benign bump and a regime shift, the
  20 slots at T11-T68 and the `web_search` tool id.
- The class-H `stress_cost` packet is excluded (§5.7). No new guard, repair or selector is
  registered. The synthetic guard/selection line stays closed.
- Out of scope: `parameter_delta`, a mandatory directory or `interest_tags`, metering or
  reputation, `core_constraints` mutation, lifecycle or streaming, public auto-absorption, a
  second relay, any wire or schema change, and a real-tool pilot. The real-tool pilot with
  two peers is the following step in [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) and is not part
  of this PR.
- The experiment is E2 only. It does not call a hosted model and does not make a hosted-model
  or real-tool claim. It does not pool tools (there is one) or experiments.

## 14. Decisions proposed for the maintainer

The pre-registration proposes these answers; the maintainer decides at merge.

| ID | Decision | Proposal and reason |
| --- | --- | --- |
| D1 | Scenario: new shared stream or extension of an existing stream | **New shared stream.** No existing stream carries all three field families, and extending experiment 1, 2 or 3's stream would change a frozen pre-registration's meaning or require modifying frozen result modules. The new stream borrows their components and changes no earlier file. |
| D2 | Tool set: `web_search` only, or both tools | **`web_search` only.** `tool-version/0` is evaluable only for `expiry.tool == "web_search"`; `tool-version/0` does not name `rate_limited_api_429` or `web_search_timeout`. A full E/S/F factorial cannot be run on `rate_limited_api_429`, and widening the profile to make it fit is forbidden. One tool also avoids pooling. |
| D3 | Include the class-H `stress_cost` packet | **Exclude.** Experiment 6 found the guardrail `not_blocked` and experiments 7-9 were negative/partial on the same packet; class H would turn this into another guard stressor and confound the E/S/F contrast. No new guard is added. |
| D4 | Can interaction contrasts change the H5 label? | **Descriptive only.** The H5 table uses the primary bundle family; interaction classes are reported with intervals and fixed thresholds but do not change the label. This avoids a multiplicity path to the headline. |
| D5 | N and seeds | **N = 320** (8 fresh seeds x 40 runs), main seeds 1009, 1013, 1019, 1031, 1033, 1039, 1049, 1051; pilot seed 42, runs 100/101. The planning half-widths are below the margins (§9.3). |
| D6 | Validity arms | **V1 content stub and V2 envelope shuffle**, both outside the factorial; V1 on the content layer, V2 on the combined E/S/F envelope. |

## 15. What may not be written

- `measured-semantics/0` may not be called verified as a whole before an H5 `supported` label;
  a single-part R1a from experiments 1-3 is not evidence for the bundle.
- An H5 `supported` label is scoped to the host, the tool and the stream; it is not "confirmed
  in general", not cross-tool and not a real-tool result.
- An H5 `inconclusive` or `not supported` result is not evidence that every combination,
  host or stream would fail.
- No mechanism count below the floor may be reported as a null result; it is `NOT_EXERCISED`.
- The interaction classes are descriptive; no "synergy" claim may carry the H5 headline.
- No class-H claim is made here, and no new guard, repair or selector is claimed.
- No result of this experiment is pooled with experiments 1-9, with another tool or with a
  hosted model.
