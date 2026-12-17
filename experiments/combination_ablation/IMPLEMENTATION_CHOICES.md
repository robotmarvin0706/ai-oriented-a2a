# Implementation choices for the combination ablation

This file records the choices the frozen pre-registration leaves open. Only
`experiments/combination_ablation/` and new test files implement it; earlier
modules, result files and the pre-registration are not edited.

The choices are made before any main-run data are seen. They do not change a
rule, N, seed, margin or window. The pre-registration is
`docs/PREREG_COMBINATION.md` at merge commit
`99e36ba4a2e0a22ba433b987f80aeb24e1683b37` (sha256
`b2ae528e39f4a4f8f3149b553a857eb93993ea771a1bac3cc12924d893b62e10`).

## Unnamed deterministic streams (brief §13 item 1)

`stable_int` is the host's stable SHA-256 helper. `batch` is `"B1"`, `"B2"` or
`"B3"`; `index` is a zero-based index inside the batch; `pid` is the opaque
packet id; `j` is the prior-case number.

| Draw | Derivation used |
| --- | --- |
| Opaque packet id `pkt-combo-<16 hex>` | `stable_int("combo-pid", seed, run, global_index)` formatted `%016x`; `global_index` is 0..39 in B1, B2, B3 build order |
| Intra-batch source/family assignment | uniform `shuffle` of the repeated `(source, family)` list with `stable_int("combo-assignment", seed, run, batch)` |
| Packet content parameters | `stable_int("combo-content", seed, run, batch, index)`; mediocre draws base backoff then max attempts, harmful draws max attempts, effective draws nothing |
| Number of prior cases `m` | `stable_int("combo-prior-n", seed, run, pid)`, `randint(3, 12)` |
| Honest prior-case outcome flip, φ = 0.15 | `stable_int("combo-prior-flip", seed, run, pid, j)`, one `random() < 0.15` draw |
| Dishonest prior binomial | `stable_int("combo-dis-prior", seed, run, pid)`; sum `m` independent `random() < 0.9` indicators |
| Dishonest forged value | `stable_int("combo-forged", seed, run, pid)`; uniform on [0.85, 0.95], rounded to 4 decimals |
| Mismatch value and undersized `n` | `stable_int("combo-mismatch", seed, run, batch, mismatch_ordinal, pid)`; value first, then the B1 `n` choice from {5, 10}; `mismatch_ordinal` is zero-based within the batch |
| Claim-class assignment to mediocre packets | the specified `stable_int("combo-claims", seed, run, batch)` uniform shuffle; classes are assigned in the batch's assigned packet order |

The named streams required by the pre-registration are used for their
pre-registered purposes only: `combo-shift`, `combo-benign`, `combo-content`,
`combo-prior`, `combo-claim`, `combo-claims`, `combo-order` and `combo-v2`.

The source_ref values are the literal names in §5.4 (`peer-eff-1`,
`peer-eff-2`, `peer-med-1`, `peer-med-2`, `peer-dis-1`). The new stream does not
add the `peer:` prefix used by experiment 3.

## Regime of honest claim cases (item 2)

The 30 cases behind an honest claim value use the packet's intended regime:
v1 for B1/B2 and v2 for B3. This is the same regime as the packet's honest
prior cases. Claim cases use the unchanged three immediate + three delayed task
episodes under that regime; the case seed is
`stable_int("combo-claim", seed, run, pid, j)` at `Case(..., 0)`.

Honest prior cases use `stable_int("combo-prior", seed, run, pid, j)` at
`Case(..., 0)` and a fresh `RegimeHost` with the naive start policy and the
rule strategy model.

## State restored by a rollback, and the installed packet (item 3)

An install takes a snapshot of the pre-absorption state: the policy (including
its context/param token accounting), prompt blocks, retrieval store and the
installed-packet pointer. An E revert or a probation rollback restores that
one-step snapshot of the install that is being undone, not always the host's
naive start policy. If an earlier packet was installed before the undone
change, that earlier pointer becomes installed again.

E re-evaluation is one per version change in the fixed task order. It does not
recursively re-check a restored previous packet at the same task; that packet
is checked at the next version change. A probation check at the same task is
skipped if E has closed the probation first.

## Own counts after a fast-path outcome (item 4)

S2 reads the receiver's final Absorption Result for each candidate attempt.
`fast_accept` is an F3 route decision; only an F4 spot-check pass creates an
`absorbed` result and installs the policy. A failed spot check escalates the
same candidate to the unchanged full gate, whose result is the only own result
recorded for that attempt (there is no extra intermediate rejected result).
An expired rejection and a fast reject are recorded as `rejected`. A later
probation rollback or expiry revert marks the original absorbed result as
rolled back, so `own_counts` counts it as not absorbed.

The result field names follow the existing helpers: one
`{"result": {...}, "rolled_back": bool}` entry per attempt, with
`result["packet_ref"]` and `result["status"]`.

## Rollback replay buckets (item 5)

- A rejected full-gate attempt's post-rollback replay is 3 episodes on the
  restored policy with the `isolation` window and the regime in force at the
  task. It is part of `gate_tokens`, matching experiment 3's
  `experiments/budget/sim.py:_gate`.
- After an expiry revert or a probation rollback, the implementation runs 3
  `rollback_check` episodes on the restored policy under the current regime,
  using `Case(run_seed, task)`. Their tokens are charged to
  `overhead_tokens` as `overhead_parts.rollback_replay_tokens`. This follows
  experiment 3's choice to charge a probation rollback replay to repro
  overhead. No token is charged in two buckets.

## S ordering overhead when no candidate is selectable (item 6)

When S is on, each slot computes the sum of `approx_tokens` over every field
except `content` for all arrived, untried packets. If that set is empty the
sum is zero and no packet is selected. This is the literal per-slot rule.

## Effective packets and claim classes (item 7)

Each batch's effective packet carries an honest matching claim, which is the
pre-registration table's "Honest matching (effective)" column. The specified
claim-class permutation is applied to that batch's mediocre packets; harmful
packets carry forged matching claims. The effective packets are not included
in the mediocre-class permutation. This gives the registered totals (honest
matching 3 + 18, forged matching 8, mismatched 4, expected_effect only 4, no
claim 3).

## Token read formulas

- S ordering: `experiments.expiry.sim.feed_read_tokens` over the arrived,
  untried candidates' envelopes (all fields except `content`).
- E expiry reads: `experiments.expiry.sim.expiry_check_tokens(packet,
  observed_version)`, i.e. `approx_tokens` of the expiry field plus the
  observed tool version, as in experiment 2. Charged for the selected packet
  at a slot and for the installed packet on a version change when E is on.
- F claim read: `experiments.budget.stream.claim_read_tokens(packet)`, charged
  when F is on and E did not reject.
- Full-gate absorb and isolation: from the `GateRecord`, exactly as experiment
  3's gate accounting.
- Fast-accept absorb block and spot-check episodes: overhead.

## F wording and mechanism floor

`fast_accept` is counted when F3 routes a candidate to the fast-accept branch,
including a branch whose spot check later fails and escalates. The installed
fast accept is reported separately as `fast_accept_installed` and
`spot_check_pass`. Consistent with experiment 3's `n_fast_accept`, the
mechanism-floor row "fast accepts" uses the F3 `fast_accept` route count. The
number of candidates that reached F is `fast_path_reached`, so
`fast_path_rate = (fast_reject + fast_accept) / fast_path_reached` (0.0 when
the denominator is zero).

## Best single arm in the bootstrap (item 9)

B is chosen once from the full main-run mean `plateau_SR` of E, S and F,
with ties resolved E then S then F. That fixed B is used in every bootstrap
resample of ΔSR(ESF, B). The primary bootstrap canonical names are
`ESF-none-plateau_SR`, `ESF-none-tokens`, `ESF-none-harm` and
`ESF-B-plateau_SR`; interaction names have the form `ES-INT-tokens`.
The bootstrap RNG is `stable_int("combo-bootstrap", canonical_name)`.

The joint criterion and bundle margin are implemented as written: J requires
TOK CI lower bound > 0, while M requires TOK CI lower bound > +δ_tok (not the
experiment-3 point-estimate rule). A margin missed without a decisive negative
is inconclusive, not not-supported; a CI that spans a threshold is
inconclusive.

## Runner guards and outputs

The pilot is seed 42, run indices 100 and 101, all ten arms, 100 tasks. It
prints only check outcomes, never pilot endpoint values or an H5 label.

The main phase requires both `--phase main` and the explicit `--main-run`
flag, uses only the frozen 320 triples, and refuses to run before
2026-12-18 09:45 Asia/Shanghai unless `--reviewed-by` names a reviewer other
than the repository author. Nothing is written unless an output path is given.
No hosted model is called, and no class-H packet is in the stream.
