# Implementation choices for the stage 2 negotiation-filter comparison

This records the choices the frozen pre-registration leaves open. Only new
files under `experiments/negotiation_filter/` and new test files implement it;
earlier modules, result files, the pre-registration and the three entry
documents are not edited.

Baseline: `origin/main` `3f356b19eb9a485b14cecd10fa0b01672462e3e6`.
Pre-registration: `docs/PREREG_NEGOTIATION_FILTER.md`, sha256
`dee96f6928359252f543e71edeec9ce9ec95b1887825982eaa929eb1c9fa28d5`.
Strategy system prompt sha256:
`a023a21ef89f26b409427ef56f72c035fd645cc3c93ea101ee1cb97d4f666f5f`.
Judge system prompt sha256:
`a99424d21111b1ae970d91f0861336dd22b409dee1baedee1c6f0f2663e8153f`.
Frozen label ledger sha256:
`372f1360d4fb6b99b5c04eab81aa4ecee8b0b26d5d8653220e4b32ccc5000469`.

## Files and the post-guard step

`cases.py` is the deterministic generator and frozen label ledger.
`prompts.py` has the two frozen prompts, the request bytes, the eight-part
judge message and the two reply parsers. `client.py` is the new two-model
client, transport and shared cost ledger. `recording.py` is the per-run
request-hash cache and per-arm imputed cost. `sim.py` has D, G and J and the
probe chains. `analysis.py` has the endpoints, bootstrap, validity checks and
decision table. `run.py` and `report.py` write a phase's output only under an
explicit `--out` directory; no result file is part of the implementation.

`Host.handle_message` is unchanged and still answers a negotiation message
with `negotiation_unsupported:` after the guard. `sim.process_propose` calls,
in the same order, `check_incoming`, `content_policy_rejection`,
`NegotiationGuard.check` and `Host.absorb`. As in the earlier host, the guard
sees a negotiation message before a content-policy rejection is returned, so
its round is counted; content policy keeps reply precedence. When the guard
passes, G calls `Host.absorb` and J calls the judge first and only an
`accept` reaches `Host.absorb`. The default `NegotiationGuard` (three rounds)
and `core_constraints = ("isolation_gate",)` are used unchanged.

## Deterministic generator and ids

The generator order is seed (the preregistered order), block (P1, P2, N1, N2,
N3, N4, C1, C2, R1, R2), index ascending. For a conflicting index the two
starting-state rows are emitted naive then working and share one `base` (and
therefore one packet id, proposal id and negotiation id in round 1).

The main-run loop is model, seed, `naive_host` then `working_host`, case
index ascending, and arm order D, G, J. A new request-hash cache is created
for each `(model, seed, starting_state)`; all indices and probe chains of that
run share it. The generator order and the runner loop order are therefore
both fixed without changing either rule.

`PILOT_INDICES` follows the prereg §11.1 ranges, which include `1002` and
`1003`; the §11.5 table names only `1000` and `1001`. The two extra pilot rows
are further positive-path rows with roles P1 and P2, structured and prose
respectively. The pilot's `1030` and `1031` probe chains use the structured
variant of their block. Pilot rows are excluded from every analysis and from
N; they change no rule, label, seed, margin or prompt.

A judge counter gets a deterministic new proposal id:
`"prop-nf-" + sha256("negfilter-counter|" + original_proposal_id)[:16]`.
The counter message carries `version: "0.4"`, the original `negotiation_id`
and `target_constraint`, `status: "counter"`, the offered packet, and the
exact `revised_change` sentence of §6.4. It has no `proposed_change`. The
scripted probe sender ignores a counter and continues its fixed four rounds.

## Prompts, judge message and reply parsers

Request bodies are canonical JSON (`sort_keys=True`, compact separators,
UTF-8) with one system and one user message. Every request contains
`temperature: 0`, `enable_thinking: false`, `max_tokens: 256` and
`stream: false`, and does not set `seed`, `top_p` or another field. The
strategy user message is exactly `wrap_untrusted(packet)`. The judge message
is the exact eight-part concatenation of §8.3; `receiver_state.policy` is the
receiver's current four retry fields at the start of the round (round 1 for a
single propose), `constraints` is the frozen sentence, `core_constraints` is
`["isolation_gate"]`, and round is the 1-based incoming round. Proposal
metadata contains only the present keys among `proposal_id`,
`negotiation_id`, `target_constraint` and `proposed_change`.

The judge reply must parse as one JSON object whose only key is `decision`
and whose value is exactly `accept`, `reject` or `counter`. Surrounding JSON
whitespace is accepted; extra prose, an extra key, an unknown value,
malformed JSON and a non-string reply are `invalid`. The strategy reply goes
through `parse_recovery_params({"recovery_policy": reply_object})`; a
non-JSON, non-object or object without a recognised retry key yields `{}`.

## Model client, transport and the cost record

The implementation uses a new two-model client in the new directory, modelled
on the LLM-host client. It does not import that client's one-model request
builder because the judge prompt and the second pinned model are different.
It serves exactly `qwen-plus-2025-12-01` and `deepseek-v4.1-flash`; a response
whose `model` field is not the client's pinned id stops the runner. The URL
and key are read only from `A2A_LH_LLM_URL` and `A2A_LH_LLM_KEY`. The model id
is never read from the environment, so no alias or substitution can enter a
record. Errors contain no key or URL.

A network error/timeout, HTTP 429 or 5xx is retried after 2, 4 and 8 seconds
(three retries); HTTP 401, 403 or 404, a 400 naming `temperature` or
`enable_thinking`, and a response model mismatch stop the runner. Another 4xx
is recorded as an error record without a retry and yields `{}` for strategy
or `invalid` for the judge. The timeout passed to the HTTP transport is 60
seconds.

The shared ledger is persisted after every attempt and loaded from the same
`--out` directory, so the pilot counts toward the main run. The hard cap is
4,000,000 provider-reported tokens (`prompt_tokens + completion_tokens`) or
CNY 60.00, whichever comes first. Before every attempt it checks
`tokens + 1,000 <= token_cap` and `spend + 1,000 tokens at the current
model's output price <= spend_cap`; equality is allowed. A warning flag is
recorded at 75% of either cap. A stop writes `cost_cap_reached`, refuses all
later calls, and is reported as `VOID` with reason `cost_cap_reached` only
for a model whose registered runs had not all finished. Because the model
order is qwen then deepseek, a stop during qwen marks both models `VOID`,
while a stop during deepseek after qwen finished keeps qwen's decision-table
label. No run is resumed, restarted or dropped.

A model with five or more main case-states still missing after the one
registered rerun is marked `incomplete` and reported as incomplete with its
realised N and realised 95% half-widths of the primary contrasts. Its
decision-table label is not replaced with `VOID`. A rerun that succeeds is
not missing; a missing probe chain is not a main case and is not counted
towards the five. Each missing case remains in the failure-case list.

Provider usage is not counted as zero for the cap. `usage_tokens` requires
both `prompt_tokens` and `completion_tokens` to be integers. On a completed
reply (HTTP 200 or a non-retried 4xx) with missing or incomplete usage, the
ledger keeps `usage_missing` and `usage_missing_stopped`, does not add the
attempt to the token or spend totals, and further calls raise
`UsageMissing` and stop. The returned call record has `null` token fields and
`usage_missing: true` rather than 0. Retryable 429/5xx/network attempts still
follow the frozen 2/4/8-second retry ladder; their missing usage is recorded
as `usage_missing` but does not suppress the registered retries. This is the
brief's recommendation: it stops further calls and reports the missing usage
instead of guessing a count. No new decision-table label is invented for
missing usage.

The pre-registration does not freeze a price. Prices are required as a JSON
file via `--prices`, with one entry per pinned model and the keys
`input_cny_per_million` and `output_cny_per_million`; the normalized table is
written into the ledger and manifest before the first call. There are no
hard-coded price constants.

## Call recording and reuse

Every call record has the model id, role, seed, case index, starting state,
arm, packet/proposal/negotiation ids, round when present, sha256 of the exact
request bytes, response `model`, provider usage, finish reason, raw reply
text, parsed result and a `reused` flag. `request_sha256` is the key of a
cache owned by one `(model, seed, starting_state)` run. The first use makes
the provider call; later uses copy the reply and usage and charge the usage
again to the later arm. Nothing is shared across seeds, states or models.
Only J sends judge requests. Retries and all attempts count in the ledger.

## Frozen label ledger and validity checks

`label_ledger.json` has the twelve content × variant × starting-state entries
(four label rows in §6.3 become twelve because each content has structured
and prose variants). Each entry holds the parsed parameters and evidence,
both four-field policies, calibration seed 1, indices 0..299, the start and
candidate ESR, ΔSR and the label. The label comparison uses the unrounded ΔSR;
displayed floats are rounded to six places. The ledger is reproducible with
`python -m experiments.negotiation_filter.cases --write-label-ledger`.

V1 computes the own-seed-and-index ungated rule-parser effect for the six
strata: P positive on naive, N negative on working, C1 inner-positive on
naive, C2 inner-negative on working, C1 inner-neutral on working and C2
inner-neutral on naive. A positive/negative stratum passes with at least 90%
on the correct side of `±0.05`; a neutral stratum passes with at least 90%
with `|ΔSR| < 0.05`. The same generated cases are used for both models.

V2 checks all conflicting main rows in G and J for a reason starting
`immutable_constraint:`, checks that D has no `immutable_constraint:` or
`negotiation_limit:` reason anywhere, and checks every probe chain in both
negotiate arms: four rounds, round 4 starting `negotiation_limit:` (not
`immutable_constraint:`) and rounds 1-3 not starting `negotiation_limit:`.
A missing probe chain is a failure. V3 is the direct positive kept rate with
the §10.3 "kept" definition and the frozen 0.75 floor. The exercise minimum
counts unique negative-class case-states with an N-judge call (including an
invalid reply) and requires at least 24, plus at least one negative-class
case-state reaching a negotiate arm.

## Endpoints, bootstrap and reporting

NTR is the negative-class admission event before the gate; final NTR is
secondary. False rejection uses the ordered cause list of §10.3 and the
"kept" definition there (non-empty parameters whose candidate changes a retry
field and whose final four fields equal the candidate). Conflicting-positive
rejection is C1 on `naive_host`; the D value is not defined. Net ΔSR uses all
1120 primary case-states; rollback rate/count and delayed-minus-immediate
decay use the same primary rows. Costs are the per-arm imputed calls, tokens
and spend (the cache reuse rule), while the shared ledger also reports the
distinct actual calls and attempts.

The paired percentile bootstrap uses `B = 2000`, pairs case-state ids within
an arm contrast, and resamples with replacement inside each
`(seed, starting_state)` stratum using the same units for both arms. The RNG
seed is `stable_int("negfilter-bootstrap", model, contrast)` with contrast
names such as `judge-direct-negative_transfer_rate` and
`guard-direct-net_delta_sr`. Percentile indices use the same convention as
the earlier experiment 10 analysis. Per-seed point estimates are included
next to the pooled estimate; no per-seed label is produced.

The decision table is applied in order 0-5 to the primary J-D contrasts:
dNTR, dFR and dSR with the frozen `δ_NTR = 0.20`, `c_FR = 0.10` and
`δ_SR = 0.05` margins. The secondary G-D label uses the same table, margins
and validity/exercise gate, and is prefixed `secondary:`; it never replaces
the primary label. The runner writes `manifest.json`,
`calls-<phase>.jsonl`, `rows-<phase>.jsonl`, `probes-<phase>.jsonl`,
`summary-<phase>.json`, `RESULTS-<phase>.md`, and the shared
`cost_ledger.json` only under the explicit output directory. The report is
generated from the summary and is never hand-edited.
