# Negotiation filter: implementation choices

This directory is the stage-2 negotiation-filter comparison implementation:
case generator, frozen label ledger, arms D/G/J with a post-guard path outside
`host.py`, a pinned-model client, cost ledger, analysis (endpoints, decision
table, V0-V3), and an offline-capable smoke/pilot/main runner. Offline tests use
a fake transport only. No result file is committed here.

## Post-guard without editing `host.py`

After `content_policy` and `NegotiationGuard`, `Host.handle_message` still
answers every negotiation message with `negotiation_unsupported:`. The
negotiate arms need the step after the guard passes. That step lives in
`sim.handle_propose` (not in `experiments/timeout_recovery/host.py`):

1. `check_incoming`
2. `content_policy_rejection`
3. `NegotiationGuard.check` (same order as `Host.handle_message`)
4. If the guard passes: **G** absorbs `offered_packet` via `Host.absorb`;
   **J** calls the judge, then accept->absorb / reject / counter / invalid.

Arm **D** uses the standalone packet path and never produces
`immutable_constraint:` or `negotiation_limit:`.

## Pinned-model client (both models)

`experiments.llm_host.model.LLMClient._ok_record` accepts only the llm_host
`MODEL_ID` (`qwen-plus-2025-12-01`). `HttpTransport` likewise requires
`A2A_LH_LLM_MODEL` to equal that id. Those modules are not edited.

This package provides:

- `NegFilterModelClient`: retries and recording reused from llm_host helpers
  (`RETRY_WAITS_S`, `TIMEOUT_S`, `StopRunner`, `TransportReply`, …); the
  response `model` must equal the **expected pinned id for that run**
  (qwen or deepseek). A mismatch raises `StopRunner`.
- `NegFilterHttpTransport`: live path for either pinned model using env names
  `A2A_LH_LLM_URL` / `A2A_LH_LLM_KEY`; if `A2A_LH_LLM_MODEL` is set it must
  equal the expected model. Offline tests never call it.
- `RecordingClient` builds `NegFilterModelClient` (not `LLMClient`) and
  attaches every §8.4 field, including `parsed_result`.

## Published prices (spend cap)

Silent zero prices are refused. `CostLedger` raises `PricesNotConfigured`
until `set_prices` or `configure_published_prices` runs. Cited rates:

- qwen: `experiments/llm_host/model.py` CNY 0.8 / 2.0 per million tokens
- deepseek: `experiments/multi_model/config.py` peak USD 0.30 / 1.20 per
  million times `FX_CNY_PER_USD` 6.7069 (peak used as the conservative
  precheck rate)

The spend precheck reserves 1,000 tokens priced at the output rate, matching
the llm_host reserve pattern and prereg §15.6.

## Runner

`run_phase("smoke"|"pilot"|"main", model, out=..., offline=True)` is
implemented. Offline mode uses a fake transport and may write JSON/JSONL only
under `out/`, never under this package. `offline_limit_cases` truncates for
fast tests. Pilot indices follow prereg §11.5 (including conflicting rows on
both starting states). Main order within one model: seeds of §11.1, then
`naive_host` then `working_host`, case index ascending, arms D, G, J.

## Analysis

Endpoints and paired bootstrap live in `analysis.py`. The §12.3 decision
table is `decision_label`; V0–V3 helpers are `validity_v0` … `validity_v3`
and `run_validity_checks`, exercised on synthetic aggregates in tests.

## Runner live vs offline, shared ledger, strategy meta, analysis

- Offline fake transport lives in `experiments/negotiation_filter/offline_transport.py` (not under tests/).
- Without `--offline` (and without an injected transport), the runner uses `NegFilterHttpTransport`; missing URL/key raises `ConfigError` and exits non-zero with no output files.
- Offline summaries set `mode: offline`.
- Pilot/main reuse resets only when `(seed, starting_state)` changes (`last_scope`).
- Optional `--ledger-path` / `ledger_path` persists one CostLedger across pilot and both models.
- `RecordingStrategyModel.set_meta` / `bind_strategy_meta` attach §8.4 case fields to every strategy call.
- `analyze_run_rows` builds endpoints, intervals and `decision_label` from recorded rows without writing result files into the package.
