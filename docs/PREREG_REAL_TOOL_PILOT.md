# Draft pre-registration: stage 3 real-tool pilot — one real tool, two peers, no negotiation arm

> **Status: DRAFT — not a frozen pre-registration. Non-normative.** This file adds no wire
> behaviour, no schema text, no `SPEC.md` change, no change to an earlier experiment, and
> no new guard, repair, selector or negotiation rule.
>
> **Not frozen; decisions are open.** The choices of real tool (O1), two peers (O2),
> exchange path (O3) and cost caps (O10) are reserved to the maintainer and are open. The
> choices currently written in this file are implementer proposals only. Nothing here
> freezes until the maintainer decides those items and the resulting file is merged. No
> implementation, pilot or formal run may start from this draft.
>
> **No run before merge.** After those decisions are made, no implementation, pilot or
> formal run of this pilot is made before the maintainer merges this file into `main`.
> The rules then freeze at that merge. Do not edit a merged pre-registration after any
> data has been seen; use an amendment or a deviation row in
> [`docs/EVIDENCE_LOG.md`](EVIDENCE_LOG.md).
>
> Baseline: `main` `b6467958aa85a0a8e426585c1328af05f5ca3104` (merge of #160, the stage 2
> verdict write-back). This file adds only itself.
>
> Background: the stage 3 item of the 2026-12-17 implementation plan, the stage 2
> pre-registration [`docs/PREREG_NEGOTIATION_FILTER.md`](PREREG_NEGOTIATION_FILTER.md)
> §14 and §16, and the stage 2 results
> [`experiments/negotiation_filter/summaries/RESULTS-main.md`](../experiments/negotiation_filter/summaries/RESULTS-main.md).

## 1. Why this pilot

Stage 2 tested whether putting negotiation before absorption reduces negative transfer on
the simulated timeout-recovery tool. Both hosted models, separately, have primary decision
`not supported` (`false_rejection; sr_loss`) and secondary decision
`secondary:not supported (no_filter)`. The condition in the 2026-12-17 plan for adding a
negotiation arm in stage 3 is therefore not met.

This pre-registration is the next, minimal real-tool step. It registers **no negotiation
arm**: no negotiate message, no `negotiation_id`, no `NegotiationGuard` call, no judge.
It also does not register a new guard, repair or selector.

Stage 2 deferred expiry-cleanup overhead to stage 3
(`PREREG_NEGOTIATION_FILTER.md` §14, decision O9). §11 below registers that control on its
own stream, with its own endpoints and analysis. Rollback count and cross-window ΔSR decay
were already reported by stage 2; this pilot does not repeat that experiment.

## 2. Scope and evidence level

This is a small, pre-registered pilot with **one real tool and two in-repo peer
instances**, a deterministic rule host, and no hosted-model call. The tool is really
executed: the failures are real SQLite lock errors, not a simulated probability profile.
No hosted model is called, so this is not a hosted-model replication.

A completed run may support an E4-scoped statement about this SQLite task stream, these
two peers, this host and these seeds only. It is not evidence about other tools, other
receivers, hosted models or real deployments. The result report must state that scope and
must not call the pilot an E4 result if any validity gate fails.

The pilot is not a protocol change. It adds no message type, no schema field, no registry
and no automatic public absorption. It uses the already-defined Absorption Result and
`tool-version/0` expiry convention.

## 3. Proposed decisions awaiting the maintainer (O1–O11) — draft

This table is not frozen. The four items marked **OPEN** are for the maintainer to
decide and the choices shown for them are proposals. The other rows are draft proposals
too, until the open decisions are made and this file is merged.

| ID | Decision | Proposal (not frozen) |
| --- | --- | --- |
| O1 | Real tool — **OPEN, maintainer decision required** | Proposed: SQLite 3 through Python's standard-library `sqlite3`, operating on real on-disk database files. A separate real OS process holds a real `BEGIN IMMEDIATE` write transaction while the receiver attempts a write. This is not `web_search_timeout` or `rate_limited_api_429`. |
| O2 | Two peers — **OPEN, maintainer decision required** | Proposed: two separate in-repo Python reference-receiver instances on loopback: a source peer and a receiver peer. The external `tanjuexin1-oss/a2a-node-receiver` is **not** one of the two pilot peers and is not in any endpoint (see §5.3). |
| O3 | Exchange path — **OPEN, maintainer decision required** | Proposed: direct HTTP `POST /a2a/message` between the two peers on `127.0.0.1`. No relay. The relay only isolates and does not absorb; using it would add a second mechanism. |
| O4 | Control | Paired **no-exchange** (N) versus **exchange** (X) runs of the same receiver with the same task ids, seeds, lock schedule, starting policy and deadline. X receives one Experience Packet over direct HTTP before its task block; N receives none. |
| O5 | Endpoints | Task success rate (non-inferiority), host accounting-token cost, and a harm cap. Exact definitions and margins are in §7 and §9. |
| O6 | Absorption | Record every Absorption Result and distinguish received, absorbed, and measured stronger (§6). Do not count received as absorbed, or absorbed as improvement. |
| O7 | Expiry control | A separate expiry stream with a real `PRAGMA user_version` migration and cleanup-on versus cleanup-off arms (§11). |
| O8 | Host and models | The existing deterministic rule host, extended for this real tool. No hosted model is called. A hosted-model replication is a later, separate pre-registration and requires a positive pilot signal here. |
| O9 | No negotiation arm | No negotiation message, no `negotiation_id`, no guard round, no judge. This pilot has only the N and X arms of §5.1. |
| O10 | Cost caps — **OPEN, maintainer decision required** | Proposed: reuse the stage 2 accounting-token cap of 4,000,000; CNY 0 paid spend because no paid call is made; 2,000 SQLite attempts per arm and a 2-hour wall-clock cap for the formal run. A cap stop is reported, not restarted (§12). |
| O11 | Data retention | Raw requests, responses, attempt logs, task outcomes, Absorption Results, manifests and hashes are committed with the results under `experiments/real_tool_pilot/`; nothing is secret or personal (§13). |

No choice in this table is frozen while this is a draft. The maintainer must decide the
four **OPEN** items before the file is merged as a pre-registration. After that merge a
later change is an amendment or a deviation, not a silent edit; before that merge the
implementation must not choose an unsettled value after a run.

## 4. Real tool and task stream

### 4.1 Tool and environment

The tool id is `sqlite_write_lock`. The implementation uses `sqlite3` from the Python
standard library against real files in a task-local temporary directory. The manifest
records the Python version, the `sqlite3.sqlite_version` string, the host OS and the
runner commit. The tool mode used by every task is the SQLite default rollback journal on
a local disk file, not an in-memory database. It is chosen because success is objectively
checkable from the stored rows and `PRAGMA integrity_check`, and cost is measurable in
attempts, wall time and host accounting tokens.

One task is one row to insert:

- The task database is a fresh copy for every task. It has a target table
  `jobs(id TEXT PRIMARY KEY, payload TEXT NOT NULL)` and a pre-registered initial row.
- A separate contender process opens a real connection, executes
  `BEGIN IMMEDIATE`, writes a contender row, and holds the write transaction for a
  scheduled `hold_ms` before committing.
- After the contender has acquired the lock and signalled the receiver, the receiver runs
  the task. The receiver's attempt is `BEGIN IMMEDIATE` followed by an `INSERT` of the
  declared job row and `COMMIT`. With `busy_timeout = 0`, SQLite's actual
  `database is locked` error is the only failure branch. The host waits according to its
  policy and tries again within the task deadline.
- The task deadline is 4,000 ms from the receiver's start signal. The task seed fixes
  `hold_ms` by a pre-registered finite schedule, the row id and the row payload.

`hold_ms` is a registered list, not a draw after seeing an outcome: `0, 40, 80, 160, 320,
640, 1280` ms, assigned deterministically by `hold_ms = H[(seed, index) mod len(H)]`.
`H[0] = 0` is a task where the lock is released before or at the first attempt. No task is
removed or replaced after a failure.

### 4.2 Host policy and mapping

The host starts from the existing naive policy:
`backoff=false, base_backoff_ms=0, max_attempts=1, drop_stale_partials=false`.
The policy is a mapping of the same four retry-policy fields used by the earlier hosts,
not a change to `SPEC.md`:

- `max_attempts` is the number of `BEGIN IMMEDIATE` attempts; `null` is unbounded.
- when `backoff=true`, the wait after attempt `k` is
  `base_backoff_ms * 2**(k-1)` milliseconds, as in `experiments/timeout_recovery/host.py`;
  when false, there is no wait.
- `drop_stale_partials=true` closes and reopens the SQLite connection after a failed
  attempt; false reuses it. Every failed attempt is rolled back before the next attempt.
- the deadline in §4.1 is always enforced; a policy cannot extend it.

The packet in §6 carries the candidate policy
`backoff=true, base_backoff_ms=100, max_attempts=8, drop_stale_partials=true`.
The exact policy dictionaries in both arms are frozen in the manifest before the first
task. Changing them after a task outcome is a deviation.

### 4.3 Success, state and harm

For task `i`:

- `success_i = 1` only when the reader observes, before the deadline, exactly one inserted
  row with the declared `(id, payload)`, all initial rows unchanged, and
  `PRAGMA integrity_check` equal to `ok`. A timeout, a lock error after the attempt limit,
  a wrong row, a duplicate or any other state is `success_i = 0`.
- `harm_i = 1` only when the final database state is neither the exact pre-task state nor
  the exact one-row success state (for example, an unexpected row, a changed initial row
  or a failed integrity check). A rolled-back failed attempt leaves the pre-task state and
  is not a harm event.
- The observer reads the final state after the deadline with a fresh connection and records
  the exact row set and the integrity result in the row record.

The task is not retried or replaced. A failed task stays a failure in the score.

### 4.4 Main task stream

The formal run has four fresh seeds, `8001, 8003, 8009, 8011`, and 20 task indices
`1..20` per seed. Every seed/arm/task cell is one task. The same task ids and the same
`hold_ms` schedule are used by N and X. The main stream is on tool version
`v1` (`PRAGMA user_version = 1`) for every task; expiry is not active in the main
contrast. There are 80 tasks per arm (4 seeds x 20).

The pipeline pilot uses seed `9001`, four tasks per arm, and the same task definitions.
It is not included in N, in any endpoint or in any interval. Its records are committed
with the results, as in the earlier experiments.

## 5. Peers, exchange and arms

### 5.1 The two registered arms

| Label | Arm name in the results | Packets | Exchange | Host |
| --- | --- | --- | --- | --- |
| N | `no_exchange` | none | none | deterministic rule host; naive starting policy |
| X | `exchange` | one packet, over the protocol | direct HTTP once before task 1 | same host; after absorption, the packet's policy |

The unit is the paired task `(seed, index)`. N and X run the same task ids, the same
starting policy, the same deadline and the same `hold_ms` schedule. No other condition
differs. Seed order and arm order are alternating (N then X for one seed, X then N for the
next) and are recorded per run. The packet is sent only in X, before any task. An
Absorption Result is recorded for every packet delivery.

The sender peer is the second of the two in-repo reference-receiver instances. It is a
source of the frozen packet, not a third evaluated arm. The receiver peer is the object of
both arms. There is no pooled model or tool.

### 5.2 Direct HTTP

Each peer is a local reference-receiver HTTP endpoint on `127.0.0.1`, using the existing
`POST /a2a/message` binding. The packet is sent once by the sender peer in X before the
first task; N sends nothing. No relay is involved. The loopback URL, port and packet bytes
are recorded by hash, not by any secret. The existing message validation order applies:
`check_incoming` → `content_policy_rejection` → the receiver's gate. The pilot adds no new
policy or gate.

### 5.3 Why the external receiver is not one of the two peers

`tanjuexin1-oss/a2a-node-receiver` at `1a569d69341d7df9ccdaecbad162976a52f1f698` passed
the conformance suite, which is E1 interoperability evidence. Its own README says that
accepted packets are kept in memory for local evaluation rather than applied to a model,
and a sample response is `isolated`. It therefore cannot supply an absorption outcome or
a measured stronger result. Making it one of the two peers would add a receiver that is
non-absorbing by construction, not a test of absorption. Its E1 result is unchanged; it is
not used in this pilot's endpoints. Any later inclusion needs a new pre-registration.

## 6. Packet, absorption and what is measured

The packet is an ordinary v0.4 Experience Packet with id `pkt-rt-s3-v1`. It contains no
`proposed_change`, no `negotiation_id` and no negotiation fields. Its `content` carries the
`recovery_policy` dictionary from §4.2 and a short `compressed_signal`; its `expiry`
object uses the stage 2 non-normative convention
`{"convention":"tool-version/0","tool":"sqlite_write_lock","tool_version_neq":"v1"}`.
The exact canonical bytes are frozen in the implementation PR and their sha256 is in the
manifest. Candidates are parsed with `parse_recovery_params` and
`policy_from_params`, not with a rule parser.

The receiver's `absorbed` status means that the candidate policy parsed and the host
installed it; this pilot adds no new validation gate. It does not mean that the task
outcome improved. The effect on the task is the separate `measured_stronger` check below.

For every delivery, record:

- `delivered`: the sender's HTTP request returned HTTP 200 and a schema-valid JSON body;
- `received`: the receiver accepted the message after `check_incoming` and
  `content_policy_rejection` (the packet was not rejected before the gate);
- `absorbed`: the returned Absorption Result has `status == "absorbed"` and a non-empty
  `effect_summary.note`. `isolated`, `rejected`, missing or malformed responses are not
  absorbed;
- `measured_stronger`: a positive pre-registered task effect on the same task stream,
  i.e. the positive signal in §9. A protocol `absorbed` status is never by itself a claim
  that the receiver became stronger.

Counts and the raw Absorption Result (including `status`, `reason`, `packet_ref` and
`effect_summary`) are reported. Received-but-not-absorbed and absorbed-but-not-measured-
stronger are separate counts. The `received` path is a necessary condition only; the
primary outcome is the task difference, not the status string.

## 7. Endpoints

All endpoints are computed on the same paired task cells. The point estimate and a 95%
paired percentile bootstrap interval are reported, by seed and pooled over seeds, with
the seed as a stratum. Intervals use B = 2000 resamples; the same resample draws are used
for every arm and contrast. A rate has its N next to it. No p-values and no pooled model or
tool estimates are used.

### 7.1 Primary success endpoint

`ΔS = mean_i (success_i(X) - success_i(N))` over all 80 main task cells per arm. This is
the primary endpoint. The non-inferiority condition is that the lower 95% bound of `ΔS`
is at least `-0.05`. A **positive pilot signal** additionally requires the lower 95%
bound be greater than 0 (see §9 for the full gate).

### 7.2 Cost endpoint

`T_i` is the host accounting tokens for task i: the same `approx_tokens` convention used
by the earlier pre-registered hosts for the exact messages charged to the host, including
the task state, any packet context the host carries, the policy check and the gate. It is
not a provider-reported number: no hosted-model call is made in this pilot. The manifest
records the accounting convention and the zero provider-token total. The primary cost
statistic is the ratio `R_T = mean(T_i of X) / mean(T_i of N)` over the paired cells.
`attempts_per_task`, `wall_ms_per_task` and `attempts_per_success` are reported next to it.
A cost gate is passed when the upper 95% bound of `R_T` is at most 1.10.

### 7.3 Harm cap

`H_X` is the mean `harm_i` in X and `H_N` the mean in N. The harm gate is passed when the
upper 95% bound of `H_X` is at most 0.05 and the upper bound of `H_X - H_N` is at most
0.05. Harm is reported per arm and per seed, with each harm case listed with its task id
and state.

### 7.4 Secondary descriptive endpoints

The report also gives, per arm and per seed, `attempts_per_task`, `attempts_per_success`,
`wall_ms_per_task`, `time_to_success_ms`, the count of tasks in each `hold_ms` bucket, the
count of task errors by SQLite error message, and the absorption counts of §6. These are
descriptive and are not used to change the primary success gate.

## 8. Seeds and sample size

- Main seeds: `8001, 8003, 8009, 8011`; indices `1..20`; N = 80 paired tasks per arm.
- Pilot: seed `9001`; four tasks per arm; excluded from all endpoints and intervals.
- Expiry stream: separate seeds `8101, 8103, 8109, 8111`; indices `1001..1020`, with the
  migration after index `1010`; §11. It is not part of §7.
- Seed values, task counts and the `hold_ms` schedule are fixed here before any run. No
  seed or task is added or replaced after a failure.

This is a pilot, not a powered confirmatory trial. The sample size is chosen for
feasibility and is not claimed to have 80% power for any effect size. The report gives the
realised N, intervals and the number of observed lock errors; a wide interval is a result,
not a reason to add samples.

## 9. Analysis and pilot decision rule

The pilot reports the estimates and intervals for N and X. For a **positive pilot signal**
all of the following must hold:

1. V0/V1/V2 validity gates in §10 pass and the realised N is 80 per arm;
2. the lower 95% bound of `ΔS` is greater than 0 and the non-inferiority condition of §7.1
   also holds;
3. the cost gate of §7.2 passes;
4. the harm gate of §7.3 passes;
5. the packet was delivered and the received/absorbed counts of §6 are recorded, with no
   missing delivery.

If the lower bound of `ΔS` is greater than 0 but another gate fails, the pilot is reported
as `signal with gate failure`, not as a positive signal. A result that does not meet the
positive-signal rule is `no positive signal`; it is not evidence that all real tools or
all receivers fail. There is no `supported` label from this pilot. A positive signal only
permits a later, separately pre-registered hosted-model replication.

No result is labelled `not supported` on a statistical test in this pilot. The only
inferences are the registered intervals and the gate list above. After seeing data, no
endpoint, seed, task, packet or margin may be changed.

## 10. Validity and mechanism checks

- **V0 (tool and messages).** Every task uses the real SQLite files and the frozen
  `hold_ms` schedule. Every packet schema-validates and passes `content_policy`; its
  canonical sha256 matches the manifest. Every Absorption Result has the required fields
  and the right `packet_ref`. A failed JSON-parse or schema check is a run failure, not a
  silent retry.
- **V1 (mechanism exercised).** At least 16 of the 80 N-arm tasks (20%) record at least one
  actual SQLite `database is locked` error, including at least one in every seed. At least
  one packet is delivered and at least one valid Absorption Result is recorded in X. If
  these do not hold, the run is `VOID` rather than a weak success result.
- **V2 (paired-control integrity).** N and X use the same task ids, seeds and `hold_ms`
  schedule, the same deadline and the same starting policy; there are 80 paired cells per
  arm; the packet is the only difference in X. A mismatch is a manifest failure and the
  run is `VOID`.
- **State check.** Every recorded task row gives the final row set, `integrity_check`,
  success, harm and error strings. A DB that leaves the pre-task or success state is
  retained and reported; it is not deleted.
- **Exercise gate.** The success measure is the task result, not a self-reported status.
  No count of `absorbed` replaces the success endpoint.

A validity failure makes the run `VOID`; no endpoint is reported as a verdict. The report
lists the failures and the realised N. There is no replacement run.

## 11. Expiry-cleanup control (required by stage 2)

Stage 2 deferred expiry-cleanup overhead to stage 3. This section registers that control
on its own stream, not in the main N/X contrast.

The stream uses seeds `8101, 8103, 8109, 8111`, indices `1001..1020`. Tasks `1001..1010`
are on tool version `v1` (`PRAGMA user_version=1`). After index 1010 the implementation
performs a real schema migration and checks `PRAGMA user_version=2`; `v2` is a real
schema version of the same SQLite tool. It then runs indices `1011..1020` on v2. Before the
migration, the receiver holds the v1 packet from §6; after it, the same sender delivers a
v2 packet with `tool_version_neq:"v2"`. The host uses the newest received packet in both
arms, so expiry handling does not change the active policy in this control.

| Arm | Name | Expiry behaviour |
| --- | --- | --- |
| C | `expiry_cleanup_off` | same packet feed and version timeline; never reads or evaluates `expiry`, never deletes a stored packet |
| E | `expiry_cleanup_on` | before every task reads `PRAGMA user_version`, evaluates the `tool-version/0` predicate on every stored packet, deletes expired entries, and logs the work |

The two arms are paired on the same task ids, seeds, version timeline and packet feed.
The endpoints are `expiry_cleanup_tokens` (the extra host accounting tokens for the
version read and the evaluation/sweep), `expiry_cleanup_wall_ms`, `expiry_checks`,
`expired_entries_removed`, `stale_packet_uses` and `success_rate` (descriptive). The
analysis is the paired difference `E - C` on the cleanup-cost endpoints with the same
bootstrap as §7; it is reported only as the cost of the control. It is not a headline
endpoint and does not change the §7 primary outcome. A zero difference or a failed
cleanup check is reported as observed; it is not repaired.

The expiry stream is run after the main stream and is not pooled with it. Its seeds and
index range are disjoint from the main stream. The exact migration SQL and its schema
after v2 are frozen in the implementation PR and recorded in the manifest before the
first task.

## 12. Procedure, freeze, cost caps and deviations

1. This PR adds only this file. Implementation (new `experiments/real_tool_pilot/` code
   and offline tests) is a separate PR; the pilot record and the formal run are a later
   results PR. No result is committed in the implementation PR.
2. After this file merges, the implementation and pilot may run. The formal run waits at
   least one day after the merge, or an explicit non-author review, and the report records
   which condition applied. No run happens before this file merges.
3. The pipeline pilot is seed `9001`, four tasks per arm; it is excluded from N and from
   every endpoint. The main run uses the §8 seeds and tasks. Do not rerun for more samples
   and do not replace a failed task, seed or packet.
4. Cost cap: **4,000,000 host accounting tokens** for the pilot plus formal run. There is
   **CNY 0 paid spend** because this pilot makes no paid API or hosted-model call. The run
   also stops at 2,000 SQLite attempts per arm or 2 hours wall clock. Before each task the
   runner checks these limits; on a stop no further task is run, no run is restarted and
   nothing is dropped from the reported N. A cap stop is reported.
5. The result report is generated by the runner from the raw records, not hand-edited; it
   records the pre-registration commit and sha256, the runner commit, the start/end time,
   the seeds, the exact SQLite and Python versions, the package hashes and the gate
   outcomes. Raw pilot records are committed with the results.
6. Any change after any data has been seen is an amendment or a deviation row in
   `docs/EVIDENCE_LOG.md`. Do not edit this file after merge. No new arm, seed, task or
   endpoint is added after data. Do not pool this pilot with experiments 1–10 or stage 2.
7. No hosted-model call is made in this pre-registration PR or in the pilot. No secret is
   written to the repository, logs, results or PR.

## 13. Data retention and publication

The implementation PR will create `experiments/real_tool_pilot/` with the runner and the
result paths. The results PR commits all of the following under
`experiments/real_tool_pilot/summaries/`:

- `manifest.json` and `manifest-pilot.json`: pre-registration/runner commits, exact
  SQLite/Python/OS versions, seeds, schedule, task count, packet sha256 and cost caps;
- `rows-<phase>.jsonl`: one row per task with seed, index, arm, task id, `hold_ms`,
  success, harm, final row set, `integrity_check`, error strings and timings;
- `calls-<phase>.jsonl`: every host/tool call and its attempt log, including the actual
  locked/busy error text, wait, timestamp and duration;
- `absorptions-<phase>.jsonl`: the exact request/response bytes (or a hash and the parsed
  fields), packet refs, `received`/`absorbed` flags, Absorption Result `status`, `reason`
  and `effect_summary`;
- `summary-<phase>.json` and `RESULTS-<phase>.md`: the runner-generated numbers, intervals,
  gate results and failure cases;
- the expiry stream records under its own phase names, plus a `README` stating how the
  files were generated.

Raw records are public in the repository. They contain no provider key, URL, account or
personal data (the pilot uses loopback and local files only). The pre-registration and
result files remain in git. A runner that cannot write the full set of records stops and
is reported as a missing-record deviation; a summary alone is not a substitute for the raw
records.

## 14. Out of scope and wording limits

- No negotiation arm, no negotiation message, no judge, no new guard, repair or selector.
- No change to `core_constraints`, round limit, model ids, prompts, case labels, N, seeds,
  margins of stage 2 or experiments 1–10; no rerun of stage 2 or experiment 10.
- No hosted-model call, no public auto-absorption, no second relay, no `parameter_delta`,
  no forced directory, no contribution accounting or reputation, no lifecycle or streaming.
- Do not write this pilot as E4 for real tools in general, as a hosted-model result, as a
  result on another tool, or as evidence that negotiation is ineffective in general.
- Do not report an `absorbed` status as improvement without the measured task effect. Do
  not report the pilot as a `supported` stage 3 result; it can only produce the §9 pilot
  signal.
- Do not pool seeds, arms, models, tools or streams (`N`, `X`, the expiry stream and the
  pilot are separate). Do not treat a null or wide interval as proof of no effect.

## 15. Open decisions required before freeze

This is a **draft**, not a frozen pre-registration. The following decisions are reserved to
the maintainer and remain open:

1. **O1 — real tool.** The proposal is SQLite 3 real write-lock tasks (§4). The maintainer
   must choose the real tool; the current text is only a proposal.
2. **O2 — two peers and the external receiver.** The proposal is two in-repo Python
   reference-receiver instances and excludes
   `tanjuexin1-oss/a2a-node-receiver` from the pilots and endpoints (§5). The maintainer
   must decide whether the two peers include that external receiver and what its
   non-absorbing result would mean.
3. **O3 — exchange path.** The proposal is direct loopback HTTP, with no relay (§5.2).
   The maintainer must decide direct HTTP versus the relay.
4. **O10 — cost caps.** The proposal is 4,000,000 host accounting tokens, CNY 0 paid
   spend, 2,000 SQLite attempts per arm and a 2-hour wall-clock cap (§12). The maintainer
   must set the cost and call limits.

No part of this file is frozen, and no implementation, pilot or formal run may start,
until the maintainer settles those four items and the resulting file is merged. If the
maintainer chooses differently, this draft is edited before merge. After that merge the
choices freeze; any later change must be an amendment before the first run, not a silent
edit.
