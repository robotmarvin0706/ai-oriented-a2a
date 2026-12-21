# Implementation choices for the stage 3 real-tool pilot

This records the choices the frozen pre-registration leaves open. Only new
files under `experiments/real_tool_pilot/` and new test files implement it;
`SPEC.md`, `schema/`, `ai_oriented_a2a/`, `docs/`, the earlier experiment
directories and their results, `README.md`, `templates/` and `examples/` are
not edited.

Baseline: `origin/main` `2e0efb5e09a8b0b0fc2f3423a6fc20c402510338`.
Pre-registration: `docs/PREREG_REAL_TOOL_PILOT.md`, sha256
`ae3ce93400ec0db28665504d3edb335984e5af5ccbe76d087d3610b8e77d55c2`.
Stage 2 pre-registration (unchanged): `docs/PREREG_NEGOTIATION_FILTER.md`,
sha256 `dee96f6928359252f543e71edeec9ce9ec95b1887825982eaa929eb1c9fa28d5`.

## Files

- `tool.py`: the real SQLite write-lock tool, the contender process, the
  attempt loop, the deadline, the observer and the success/harm rules.
- `packets.py`: the frozen v1 and v2 Experience Packets, their canonical bytes
  and sha256 values, and the policy mapping.
- `peers.py`: the two loopback HTTP peers, the delivery record and the pilot
  gate.
- `host.py`: the deterministic rule host, the explicitly constructed starting
  policy and the host accounting-token convention.
- `expiry_stream.py`: the expiry-cleanup control stream, the real schema
  migration and the C and E arms.
- `analysis.py`: endpoints, the paired seed-stratified bootstrap, the V0/V1/V2
  validity checks and the section 9 decision labels.
- `run.py` / `report.py`: the runner, the cost caps, the record files and the
  runner-generated report.

## 1. `hold_ms` mapping

`hold_ms = H[stable_int(seed, index) % len(H)]` with
`H = (0, 40, 80, 160, 320, 640, 1280)` and `stable_int` from
`experiments.timeout_recovery.host` (first 8 bytes of sha256 over the parts,
stable across processes). The mapping is frozen in `tool.hold_ms_for` and the
whole schedule is written into the manifest before the first task.

## 2. Initial row and per-task row generation

- Initial row of the task database: `("job-initial", "initial-row-v1")`.
- Per-task declared job row: `("job-<seed>-<index:04d>", "payload-<seed>-<index:04d>")`.
- Per-task contender row: `("contender-<seed>-<index:04d>", "contender-payload-<seed>-<index:04d>")`.
- Task id: `rtp-<seed>-<index:04d>`.

All four are pure functions of `(seed, index)` and are frozen in `tool.py`.

## 3. Contender process and its table

The contender is a separate real OS process (`multiprocessing` with the
`spawn` start method). It opens a real connection, runs `BEGIN IMMEDIATE`,
writes its row into the separate table `contender_log` and holds the write
transaction for `hold_ms` before committing. It never writes into `jobs`, so
it cannot pollute the success or harm checks.

Exact SQL:

```sql
CREATE TABLE IF NOT EXISTS contender_log(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
INSERT INTO contender_log(id, payload) VALUES (?, ?);
```

The target table of the task database is
`CREATE TABLE jobs(id TEXT PRIMARY KEY, payload TEXT NOT NULL)` and the
receiver's attempt is `BEGIN IMMEDIATE`, `INSERT INTO jobs(id, payload) VALUES (?, ?)`,
`COMMIT` with `busy_timeout = 0`.

With `hold_ms = 0` the contender commits and closes its connection before it
signals the receiver, so the lock is released before the receiver's first
attempt (pre-registration 4.1: `H[0] = 0` is a task where the lock is released
before or at the first attempt). With `hold_ms > 0` it signals while it holds
the lock and commits after `hold_ms`.

## 4. Bootstrap RNG seed derivation

`B = 2000`. The resample draws of a phase are derived once from
`stable_int("rtp-bootstrap", phase, "shared-resamples")` and are stratified by
seed: within each seed stratum the same number of paired `(seed, index)` cells
is drawn with replacement. The draws depend only on the phase and the paired
cells, never on the arm or the contrast, so every arm and every contrast of a
phase uses the same resample draws (pre-registration 7). The 2.5/97.5
percentile convention is the one used by the earlier analysis modules.

`B` is frozen: the runner has no CLI override for it (`--bootstrap` was
removed), `run_phase` takes no `b` argument, and the manifest records
`bootstrap.b = 2000` with `frozen = true` and `cli_override = false`.

### 4.1 Per-seed intervals

Pre-registration 7 reports every endpoint by seed and pooled over seeds, with
the seed as a stratum. Each `per_seed` entry of `delta_s`, `ratio_t`, `harm_x`,
`harm_diff` and of every expiry contrast therefore carries `n`, `estimate`,
`lo` and `hi`. The per-seed interval is computed from the same shared resample
draws of the phase restricted to that seed's cells: because the draws are
stratified by seed, the cells of one seed inside a draw are that seed's own
resample, so no second set of draws is generated. `report.py` renders a
per-seed endpoint table (endpoint, seed, n, estimate, lo, hi) for the main
phase and the per-seed intervals of the expiry contrasts.

### 4.2 `H_X` and `H_X - H_N` are two different endpoints

Pre-registration 7.3 defines `H_X` as the mean `harm_i` in X and `H_N` as the
mean in N, and the harm gate as the upper 95% bound of `H_X` at most 0.05
**and** the upper bound of `H_X - H_N` at most 0.05. `analysis.arm_mean`
computes `H_X` as the mean of the X arm alone with a 95% stratified percentile
bootstrap interval from the shared draws restricted to the X cells (contrast
`X`); `analysis.paired_difference` computes the paired `H_X - H_N` (contrast
`X-N`). `decide()` checks the two upper bounds independently, and the report
renders the two rows from the two different results. When both arms have harm
at the same rate, `H_X - H_N` is 0 while `H_X` is the common rate, so the harm
gate fails on `H_X` alone.

## 5. Frozen packets, migration SQL and the v2 schema

Both packets are ordinary v0.4 Experience Packets with no `proposed_change`,
no `negotiation_id` and no negotiation field. Both schema-validate and pass
`content_policy_rejection`.

- v1 packet id `pkt-rt-s3-v1`, canonical bytes sha256
  `cf5b885134b07524706b5ce6ab7d2c69b0768754c09fe75cb4c509eeb78865d2`,
  `expiry` `{"convention":"tool-version/0","tool":"sqlite_write_lock","tool_version_neq":"v1"}`.
- v2 packet id `pkt-rt-s3-v2`, canonical bytes sha256
  `f027e5794ca37e767c8496937c253aafdac76f754f533e0e2023719b9f2d4b6c`,
  `expiry` `{"convention":"tool-version/0","tool":"sqlite_write_lock","tool_version_neq":"v2"}`.

Both carry `content.recovery_policy = {"backoff": true, "base_backoff_ms": 100,
"max_attempts": 8, "drop_stale_partials": true}` and a short
`compressed_signal`. The canonical bytes are
`ai_oriented_a2a.protocol.canonical(packet)`.

The main stream runs on `PRAGMA user_version = 1`. The expiry stream performs
the real migration after index 1010 and checks `PRAGMA user_version = 2`:

```sql
ALTER TABLE jobs ADD COLUMN note TEXT NOT NULL DEFAULT '';
PRAGMA user_version = 2;
```

Post-migration schema:

```sql
CREATE TABLE jobs(id TEXT PRIMARY KEY, payload TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE contender_log(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
```

## 6. Host accounting tokens

`approx_tokens` of `experiments.timeout_recovery.host` (UTF-8 bytes / 4) is
applied to the exact messages charged to the host:

- `task_state`: the task state the host carries (tool id, task id, seed, index,
  `hold_ms`, deadline, declared row);
- `packet_context`: the packet context the host carries (the active packet id
  and its `recovery_policy`); zero when the host holds no packet;
- `policy_check`: the policy check the host runs before the task (the four
  policy fields and their label);
- `gate`: the gate work of the delivery (the parsed parameters and their
  evidence).

The gate work of a delivery is charged to the host accounting `T_i` of the
task, once, on the first task of the arm block that follows the delivery: the
X arm of the main contrast and both arms of the expiry stream (the v1 delivery
before index 1001 and the v2 delivery after the migration). An arm that
received no delivery (the N arm) is charged zero gate tokens. A block that runs
no task charges nothing, so the gate work is never moved into another arm.

The expiry-cleanup work of the expiry stream is **not** part of the gate
charge: it is kept separate in the row field `expiry_cleanup_tokens` (and
`expiry_cleanup_wall_ms`, `expiry_checks`, `expired_entries_removed`), so the
cleanup cost of the E arm is reported as its own endpoint and never inflates
the host accounting `T_i` of the main contrast.

`provider_tokens = 0` and `spend_cny = 0` because no hosted-model call is made.

## 7. Expiry predicate: Option B (maintainer decision)

**Option B.** Only inside `experiments/real_tool_pilot/` the evaluation of the
`tool-version/0` predicate is extended to `expiry.tool == "sqlite_write_lock"`:
a packet is expired when the observed `PRAGMA user_version` label differs from
`tool_version_neq`; the object grammar is otherwise the same as
`ai_oriented_a2a.expiry` (`convention` exactly `tool-version/0`, `tool` exactly
`sqlite_write_lock`, `tool_version_neq` a string; anything else is not
evaluable and never fires).

This is an **experiment-internal extension** and does not change the
specification: `SPEC.md` defines `tool-version/0` only for `web_search`, and
`SPEC.md`, `schema/` and `ai_oriented_a2a/expiry.py` are not modified. The
choice and its rationale are stated in the text generated by `report.py`.

Rationale: the pre-registration section 11 registers a cleanup-on versus
cleanup-off control whose point is to measure the cleanup work. Under the
specification as written the predicate is evaluable only for `web_search`, so
the `sqlite_write_lock` packet would never expire and the cleanup arm would
remove nothing. Option B keeps the specification unchanged and extends the
predicate only inside this experiment directory, so the cleanup work is
actually exercised and reported as observed.

## Starting policy and the pilot gate

The starting policy is constructed explicitly as
`Policy(backoff=False, base_backoff_ms=0, max_attempts=1, drop_stale_partials=False)`
(`host.STARTING_POLICY`). `naive_policy()` of the earlier host is not called:
it returns 200 ms / 3 attempts, which is not the registered starting policy.

The pilot gate (`peers.ReceiverPeer.gate`) parses `content` with
`parse_recovery_params`; when the parsed parameters are non-empty it builds the
policy with `policy_from_params`, installs it on the host, stores the packet
and returns an Absorption Result with `status == "absorbed"` and a non-empty
`effect_summary.note`; otherwise it returns `rejected` with a reason. The gate
does not isolate and does not run a regression check: `Host.absorb`,
`Receiver.absorb` and the minimal template receiver gate are not called. The
message order is the existing one: `check_incoming` (done by the server),
`content_policy_rejection`, then the gate.

## Manifest names and the record files of a phase

Pre-registration 13 lists `manifest.json` and `manifest-pilot.json` under the
result directory. The expiry stream has its own phase name, its own seeds and
its own index range, so it gets its own manifest file name; the three phases
of one `--out` therefore never overwrite each other's manifest:

| phase | manifest file |
| --- | --- |
| `pilot` | `manifest-pilot.json` |
| `main` | `manifest.json` |
| `expiry` | `manifest-expiry.json` |

The mapping is frozen in `run.MANIFEST_NAMES` and exposed as
`run.manifest_name(phase)`; `run.phase_output_names(phase)` lists the six
record files of a phase (`manifest`, `rows-<phase>.jsonl`,
`calls-<phase>.jsonl`, `absorptions-<phase>.jsonl`, `summary-<phase>.json`,
`RESULTS-<phase>.md`).

The record files of a phase are written fresh (`mode="w"`), never appended, so
a second run of the same phase into the same `--out` would replace the earlier
records. The runner therefore refuses such a run: before the manifest is
written and before the first task runs, `run.check_phase_outputs_are_fresh`
checks whether any of the six output files of **this** phase already exists in
`--out` and is non-empty, and raises `FileExistsError` if so. The CLI prints
the refusal and exits non-zero, and no existing file is modified. The outputs
of another phase in the same `--out` and the shared `cost_ledger.json` never
block a phase, so the pilot, main and expiry phases can share one `--out` and
the ledger still carries the pilot total into a later phase.

## Other frozen details

- The task deadline is 4,000 ms from the receiver's start signal; no policy
  can extend it. The wait after failed attempt `k` is
  `base_backoff_ms * 2**(k-1)` when `backoff` is true and 0 otherwise.
  `drop_stale_partials` closes and reopens the connection after a failed
  attempt; every failed attempt is rolled back.
- The observer reads the final state only after the deadline has passed
  (pre-registration 4.3): `tool.run_one_task` waits until the 4,000 ms deadline
  even when the task finished early (`tool.wait_until_deadline`), then reads
  the state with a fresh connection and records the exact row set and
  `PRAGMA integrity_check`. A database that leaves the pre-task or success
  state is retained under `--out/retained/` and reported, never deleted.
- The loopback URL and its port are recorded by hash only (pre-registration
  5.2): the delivery record carries `url_sha256`, the sha256 of the loopback
  URL, which contains the port. No raw port field is written to
  `absorptions-<phase>.jsonl`; the N arm, which contacts no peer, records
  `url_sha256 = null`.
- The main contrast alternates the arm order per seed (N then X for the first
  seed, X then N for the next) and records it in the manifest. The expiry
  stream alternates C and E the same way.
- The expiry stream has its own phase name `expiry`, its own seeds and its own
  index range; it is not pooled with the main contrast.
- The pipeline pilot (seed 9001, four tasks per arm) is excluded from every
  endpoint and interval of the formal run. Its own report scales the V1
  thresholds to its own task count; the formal run always uses the registered
  16 of 80 and one per seed.
- Cost caps are checked before every task: 4,000,000 host accounting tokens
  for the pilot plus the formal run (the ledger lives in `--out`), CNY 0 paid
  spend, 2,000 SQLite attempts per arm and 2 hours wall clock for the formal
  run. On a stop no further task is run, nothing is restarted and nothing is
  dropped from the reported N.
