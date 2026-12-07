# Optional profile: measured expiry, selection, and `repro` fast-path semantics

- Profile id: `measured-semantics/0`
- Status: **OPTIONAL**. Applies to AI-oriented A2A v0.4 receivers that choose to opt in.
- Wire impact: **none**. This profile adds no message type, no field, no reason prefix, no
  absorption method and no protocol version. It only fixes how an opt-in receiver interprets
  fields that [SPEC.md](../SPEC.md) and `schema/` already define.

The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT", "SHOULD", "SHOULD NOT",
"RECOMMENDED", "MAY", and "OPTIONAL" in this document are to be interpreted as described in
[RFC 2119](https://www.rfc-editor.org/rfc/rfc2119) and
[RFC 8174](https://www.rfc-editor.org/rfc/rfc8174) when, and only when, they appear in all
capitals. Every requirement below binds **only a receiver that opts into the part it appears
in**. A v0.4 receiver that ignores this document entirely remains compliant with SPEC.md, and
`tests/conformance/` does not test any part of this profile against the HTTP binding.

## 0. Why this profile exists

Three receiver rules were measured in pre-registered experiments in this repository, each with
a verdict of R1a under its own scenario:

| Part | Rule source | Measured result (own scenario, own limits) |
| --- | --- | --- |
| E. Expiry | SPEC.md §2, [`PREREG_EXPIRY.md`](PREREG_EXPIRY.md) §6.1 | Experiment 2 ([`EXPIRY_RESULTS.md`](../experiments/expiry/EXPIRY_RESULTS.md)): D − C `recovery_window_SR` +0.167 [+0.143, +0.192] |
| S. Selection | [`PREREG_SELECTION.md`](PREREG_SELECTION.md) §7 | Experiment 1 ([`SELECTION_RESULTS.md`](../experiments/selection/SELECTION_RESULTS.md)) on `naive_host`: D1 − C `plateau_SR` +0.447 [+0.401, +0.488] |
| F. Guarded `repro` fast path | [`PREREG_BUDGET.md`](PREREG_BUDGET.md) §6.1-§6.4 (arm D2 `repro_guarded_fast_path`) | Experiment 3 ([`BUDGET_RESULTS.md`](../experiments/budget/BUDGET_RESULTS.md)): relative token reduction D2 vs C +0.171 [+0.140, +0.201], Δ `plateau_SR` +0.016 [+0.002, +0.033], harmful-absorption difference +0.006 [-0.025, +0.044]. Experiment 4 ([`LLM_HOST_RESULTS.md`](../experiments/llm_host/LLM_HOST_RESULTS.md)) repeated it under an LLM host |

Experiment 5 ([`MULTI_MODEL_RESULTS.md`](../experiments/multi_model/MULTI_MODEL_RESULTS.md)):
`qwen-plus-2025-12-01` and `deepseek-v4.1-flash` each reached R1a; `glm-5.2` was VOID (V1
failed). `n_scored = 3`, `n_r1a = 2`, `pooled = false`. The experiment-3 result replicated under
those two models, within the limits of that pre-registration's §16: three models, one provider,
one region, two simulated tools, single-project non-normative receiver rules, N = 40 per model;
temperature-0 output is not guaranteed reproducible; a non-R1a slot is not evidence against
experiments 3 or 4.

These are simulated scenarios run by the maintainers of this repository. They are not a claim
about other hosts, tools or models. The purpose of this profile is narrower: to write the
measured rules down precisely enough that **another implementation can apply the same rules to
the same fields and get the same decisions**, which is what an exchangeability check between
implementations needs. The selection experiment's exchangeability gate is still **not** met,
and a same-maintainer implementation (`impls/go/`, `second_impl/`) is not third-party adoption.

## 1. Opting in

- A receiver MAY opt into any subset of parts E, S and F. The parts are independent.
- There is no on-wire way to advertise opt-in, and this profile does not create one. A receiver
  that opts in SHOULD say so, and which parts, in its own documentation (for example in the
  description text of its Agent Card or its README). A sender MUST NOT assume that a peer
  applies this profile.
- Opting in never relaxes SPEC.md. In particular the order of
  [COMPLIANCE.md](COMPLIANCE.md#shortest-path-for-an-independent-implementation) still holds:
  `check_incoming` (version, signature, replay), then `content_policy_rejection` (SPEC §2.1),
  then the local gate. Parts E, S and F run inside or before the local gate, after the content
  policy, and every packet still gets an Absorption Result (SPEC §3.1).
- Everything in this profile is host-local bookkeeping. Flags, references, probations and own
  counts are never sent on the wire and are not new Absorption Result fields.

The reference library implements parts S and F as opt-in, standard-library-only modules that
are **not** imported by `import ai_oriented_a2a` and are not used by `check_incoming`, the HTTP
handler, or the relay: `ai_oriented_a2a.selection` and `ai_oriented_a2a.repro_fastpath`. Part E
is `ai_oriented_a2a.expiry` (already on `main`). Import them explicitly, for example
`from ai_oriented_a2a.repro_fastpath import route_for_packet`.

## 2. Part E: expiry predicate `tool-version/0`

This part restates, and does not change, the machine-checkable `expiry` rule of SPEC.md §2 and
the `if`/`then` grammar of `schema/experience-packet.schema.json`. SPEC.md governs if the two
texts ever differ.

**E1. Evaluable form.** `expiry` is evaluable iff it is a JSON object with
`convention == "tool-version/0"`, `tool == "web_search"` and `tool_version_neq` a string (the
empty string included). Any other `expiry` value (another convention, another tool, a missing
or non-string field, the published `condition` / `discard_if` shape, a non-object) is not
evaluable, never fires, and is never a protocol error.

**E2. Predicate.** An evaluable packet is expired for a receiver iff the version string that
receiver currently observes for `web_search` is not equal to `tool_version_neq` (exact string
comparison, no normalisation). A receiver that cannot observe a `web_search` version MUST treat
every packet as never expiring.

An opt-in receiver:

- **E3.** MUST evaluate the predicate at the observed version before it absorbs a packet, and
  MUST NOT absorb a packet that is expired at that moment. It replies `status=rejected` with a
  `reason` (implementation-defined text; the experiment logs `expired`). This profile reserves
  no reason prefix.
- **E4.** SHOULD re-evaluate the predicate of the packet behind its currently installed change
  whenever the observed version changes, and when that packet is expired SHOULD revert that
  change in one step (the single-step rollback of
  [ABSORPTION_STATE.md](ABSORPTION_STATE.md)). This is the measured arm D of experiment 2. The
  revert is local; nothing is sent on the wire.
- **E5.** MUST NOT reject, isolate or flag a packet because its `expiry` is not evaluable.

Reference: `ai_oriented_a2a.expiry` (`expiry_evaluable`, `expiry_expired`), which mirrors
`experiments/expiry/sim.py`; Go `impls/go/expiry.go`. Tests:
`tests/interop/test_expiry_tool_version.py`, and Go parity in
`tests/conformance/test_rules_parity.py` on `tests/conformance/fixtures/expiry_cases.json`.

## 3. Part S: selection interface

Part S fixes how an opt-in receiver that holds several candidate packets **orders** them before
it spends gate budget. It never replaces the gate: a selected packet still goes through the
receiver's full absorption gate (or part F). Selection reads only `prior_outcomes`,
`provenance.source_ref` and `verification_claim`, all OPTIONAL v0.4 fields.

**S1. Source.** The source of a packet is `provenance.source_ref` when `provenance` is an object
and `source_ref` is a non-empty string. Otherwise the packet is unattributable: it has no source,
and own results that refer to it are attributed to nothing (never to an empty-string source).

**S2. Own counts.** For a source `s`, `own_absorbed(s)` is the number of the receiver's own
Absorption Results with `status=absorbed` that were not rolled back, for packets whose source is
`s`; `own_not_absorbed(s)` counts own results with `status` `rejected` or `isolated`, plus
`absorbed` results that were later rolled back. A result for a packet the receiver does not hold,
or with any other status, is not counted. A result counts as rolled back only when the
receiver's own record says so (in the reference helper, a JSON `true`).

**S3. History score.** A count from `prior_outcomes` is used only if it is a JSON integer
(not a boolean) `>= 0`; otherwise it counts 0. With weight `HISTORY_WEIGHT = 3`:

```
a = prior_outcomes.absorbed_count + 3 × own_absorbed(s)
r = prior_outcomes.rejected_count + 3 × own_not_absorbed(s)
score = (a + 1) / (a + r + 2)
```

Scores MUST be compared exactly (as rationals), not as rounded floats.

**S4. Claim eligibility.** A packet is claim-eligible iff `verification_claim` is an object,
its `metric` equals the receiver's metric (`"recovery_sr"` in the experiments), `repro` is an
object, `repro.n` is a JSON integer (not a boolean, not `30.0`) `>= 30`, and `value` is a finite
JSON number (not a boolean).

**S5. Orders.** An opt-in receiver that ranks candidates by history or by claim MUST produce
these orders:

- `history_selection`: score descending (S3).
- `claim_selection`: claim-eligible packets by `value` descending, then every other packet.

**S6. Ties.** For interoperability the tie-breaker is **packet `id` ascending** by byte-wise
(UTF-8) comparison, in both orders and among the non-eligible packets of `claim_selection`.
The experiment broke ties with a seeded RNG and put non-eligible packets in random order. The
deterministic tie-breaker of `impls/go/rank.go` therefore picks the same packet as the
experiment whenever the top score (or the top eligible claim value) is not tied; the order of
tied packets, and of the non-eligible tail of `claim_selection`, can differ from any single
experiment run. A fixed order is what makes two implementations comparable on the same pool.

**S7.** A packet MUST NOT be tried twice in one selection run. `random_selection` (a uniform
permutation) is the experiment's baseline and needs no profile rule.

**S8.** History weight and thresholds are fixed values in this profile. A receiver that uses
different values MUST NOT describe its behaviour as this profile.

The measured scenario also has a dishonest peer whose `prior_outcomes` and claims are inflated
(`PREREG_SELECTION.md` §6.3). Only `history_selection` recovers from it, through S2; a receiver
that uses `claim_selection` alone is exposed to forged claims, which is why part F, not S4,
governs any skip of the gate.

Reference: `ai_oriented_a2a.selection` (`source_ref`, `own_counts`, `history_score`,
`claim_eligible`, `rank_history`, `rank_claim`, `select_history`, `select_claim`); experiment
rules `experiments/selection/sim.py`; Go `impls/go/rank.go`. Tests:
`tests/conformance/test_selection_parity.py` (library, Python reference and Go on
`tests/conformance/fixtures/selection_pools.json`, both orders) and
`tests/interop/test_selection_profile.py`.

**Known divergences between the selection experiment code and Go.** On malformed inputs,
`experiments/selection/sim.py` and `impls/go/rank.go` do not agree. The profile rules above
(S1, S3, S4) and `ai_oriented_a2a.selection` follow Go on every one of them:

| Input | `experiments/selection/sim.py` | Go `rank.go`, the profile and the library |
| --- | --- | --- |
| (a) A boolean `verification_claim.value` | Claim-eligible (`claim_eligible`, line 118: Python's `bool` is an `int`); `true` ranks as 1.0, so it goes to the top of `claim_selection` | Not a JSON number: not claim-eligible |
| (b) A `prior_outcomes` count that is not a non-negative JSON integer (a float such as `2.9`, a negative number, a numeric string, a boolean) | Coerced with `int()` (`history_score`); for example `absorbed_count: 2.9` with no other counts scores 3/4 | Counts 0; the same packet scores 1/2 |
| (c) A packet without a non-empty string `provenance.source_ref` | Its own results are pooled under the empty-string source (`source_of(packet) or ""`), shared with every other unattributable packet | Unattributable: own results that refer to it are attributed to no source, and it gets no own counts |
| (d) A non-finite `verification_claim.value` (`NaN`, `Infinity`; not valid JSON, but Python's `json` module accepts the literals) | Claim-eligible (it is a `float`) | Not claim-eligible (Go's JSON decoder rejects the literals; the library requires a finite number) |

None of these inputs occurs in the measured data: a scan of 123 JSON files (1015 claims) under
`datasets/`, `experiments/`, `tests/` and `examples/` found no boolean claim value outside the
`tests/conformance/fixtures/repro_cases.json` cases (which test part F, where the experiment
code and Go both reject it), no non-integer prior count, no unattributable packet with own
results in a measured run, and no non-finite value. The experiment generators emit
`round(float, 4)` values. No measured result depends on these inputs. Following Go is also the
safer rule: a boolean or forged non-number cannot lift a packet to the top of the order.

Part F has no such divergence on `value`: `experiments/budget/stream.py` and `impls/go/repro.go`
both reject a boolean and range-check the value to [0, 1], which also excludes `NaN`.

## 4. Part F: guarded `repro` fast path

Part F lets an opt-in receiver use a candidate's own `verification_claim` to skip or shorten its
full gate, with the guards that were measured (experiment arm D2). It reads only
`verification_claim` and, for source flags, `provenance.source_ref`. It adds no field: the
three host parameters below are local configuration.

**Host parameters.** `metric` (the metric the receiver measures, `"recovery_sr"` in the
experiments), `scenario_ref` (the receiver's own scenario id,
`"timeout_recovery/sim-v1/naive_host"` in the experiments) and `model` (the receiver's own model
name, `"deterministic-rule-host-v1"` in experiment 3). A claim measured on another scenario or
model is never fast-pathed.

**Constants** (measured; an implementation that changes any of them MUST NOT describe its
behaviour as this profile):

| Name | Value | Used in |
| --- | --- | --- |
| `DSR_THRESHOLD` | 0.05 | F3, F5 |
| `ACCEPT_MARGIN` | 0.20 | F3 |
| `SPOT_CHECK_N` | 4 | F4 |
| `PROBATION_TOL` | 0.30 | F5 |
| `MIN_REPRO_N` | 30 | F1 |
| Reference window | at least 12, at most the last 60 episodes | F2 |
| Probation window | the task episodes of the 2 tasks starting with the accept (12 episodes in the experiments) | F5 |

**F1. Eligibility.** A candidate is eligible iff all checks pass, in this order; the first
failing check is its reason tag:

| # | Check | Reason tag |
| --- | --- | --- |
| 1 | `verification_claim` is an object | `no_claim` |
| 2 | `metric` equals the host `metric` | `metric` |
| 3 | `scenario_ref` equals the host `scenario_ref` | `scenario` |
| 4 | `value` is a JSON number (not a boolean) with 0 ≤ `value` ≤ 1 | `value` |
| 5a | `repro` is an object | `no_repro` |
| 5b | `repro.model` equals the host `model` | `model` |
| 5c | `repro.n` is a JSON integer (not a boolean, not a float such as `30.0`) `>= 30` | `n` |
| 5d | `repro.seed` is a JSON integer (not a boolean) | `seed` |
| 6 | the candidate's source (S1) is not flagged in this receiver (F4, F5) | `flagged_source` |

An ineligible candidate MUST go through the receiver's full gate, unchanged; the receiver
SHOULD log `repro_ineligible:<reason tag>`. `repro.seed` is parsed but MUST NOT choose any draw
of a spot-check: replaying a claimant-chosen seed would let a dishonest peer pick a seed on
which its packet succeeds.

**F2. Reference.** The reference `r` is the receiver's own observed success rate of its
currently installed policy: the mean success of the most recent `min(60, k)` of the `k` episodes
run since the policy last changed, defined only when `k >= 12`. When `r` is undefined, an
eligible candidate MUST go through the full gate (log `repro_no_reference`).

**F3. Routes.** For an eligible candidate with claimed `value` `v` and a defined `r`:

| Condition | Route | Behaviour |
| --- | --- | --- |
| `v < r + DSR_THRESHOLD` | `fast_reject` | No isolation run, no content read. Reply `status=rejected`, `reason` `repro_claim_below_reference`. The claim itself says the gate would not promote the packet. |
| `v >= r + ACCEPT_MARGIN` | `fast_accept` | Guarded accept, F4. |
| otherwise | `full_gate` | Full gate, unchanged. |

The comparisons are exactly these floating-point expressions (`v < r + 0.05`,
`v >= r + 0.20`), so that two implementations route a boundary value the same way.

**F4. Guarded accept (spot-check).** On `fast_accept` the receiver derives the candidate's
change from its content exactly as its gate would, after the SPEC §2.1 wrapping, and runs
`SPOT_CHECK_N = 4` local episodes of the candidate on draws that are independent of the claim
and of its own evaluation draws, within the same token budget as its gate (the experiment
budget is 3000 tokens for the absorb block plus the spot-check episodes).

- **Pass** (the change could be derived, all 4 episodes succeed, budget held): install the
  change keeping a single-step snapshot, reply `status=absorbed` with an `effect_summary` whose
  `note` says it was spot-checked (SPEC §3.1 hard gate; the experiment records
  `spot_check_n = 4` and `spot_check_successes = 4` in `effect_summary.metrics`), and open a
  probation (F5).
- **Fail** (no change derivable, any episode fails, or budget exceeded): flag the candidate's
  source, then **escalate** the same candidate to the unchanged full gate in the same step. The
  full gate's outcome is final and is what the Absorption Result reports.

An opt-in receiver MUST NOT install a `fast_accept` candidate without the spot-check and the
probation. The blind install of experiment arm D1 (`repro_blind_skip`) is **not** part of this
profile: in experiment 3 it had a harmful policy installed in 0.47 of runs
(`harmful_absorption_rate`), against 0.05 for the full gate.

**F5. Probation.** After the task in which a spot-checked change was installed and the next
task, the receiver compares the observed success rate of the task episodes of those 2 tasks with
`theta = max(r + DSR_THRESHOLD, v − PROBATION_TOL)` (`r` and `v` as at the accept; an empty
window has an observed rate of 0). If the observed rate is below `theta`, it MUST revert to the
snapshot in one step, record a local `rolled_back` result for the packet (reason
`probation_claim_not_reproduced`) and flag the source. If another change is installed during the
probation, the probation ends without a verdict (`probation_superseded`). Probation reuses
episodes the receiver runs anyway.

**F6. Source flags.** A flagged source's later candidates are ineligible (F1 check 6) for as
long as the receiver keeps its flags (one run in the experiments). Flags are local; they are not
reputation, are not shared, and are not sent on the wire.

**F7.** A candidate whose source is missing (S1) is never flagged and can still be eligible.

Reference: `ai_oriented_a2a.repro_fastpath` (`eligibility`, `route_for_packet`, `reference_of`,
`route_of`, `probation_threshold`, `spot_check_decision`, `probation_verdict`, and the constants
above); experiment rules `experiments/budget/stream.py` and `experiments/budget/sim.py`; Go
`impls/go/repro.go`. Tests: `tests/conformance/test_repro_fastpath_profile.py` (library vs the
experiment code on `tests/conformance/fixtures/repro_cases.json` and on real experiment streams),
`tests/conformance/test_rules_parity.py` (Go vs the experiment code on the same fixture), and
`tests/interop/test_repro_fastpath.py` (pure-function cases: every reason tag, the route
boundaries, ineligible to full gate, spot-check and probation).

## 5. Relay and peer query

The public demo relay stays quarantine-only. The read-only reviewed-corpus and static peer list
that peers may query are **demo relay operator behaviour**, not part of this profile and not a
v0.4 wire requirement; they are specified in
[RELAY.md](RELAY.md#reviewed-corpus-and-static-peer-list-read-only). A packet a peer fetches from
there is ordinary untrusted input for that peer: it goes through `content_policy_rejection` and
that peer's own gate (and, if the peer opts in, parts E, S and F), exactly like a packet received
on `POST /a2a/message`.

## 6. Out of scope

Not in this profile, and not implied by it: new wire fields or message types; a
`parameter_delta` wire format; a required `interest_tags` message or a mandatory directory;
contribution metering, reputation or reciprocity; any protocol path that changes
`core_constraints`; task lifecycle or streaming; automatic absorption of public traffic;
default-on signatures or an identity directory; a protocol version change.
