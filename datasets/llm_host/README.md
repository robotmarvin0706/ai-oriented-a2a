# Experiment 4 model-call traces (`llm_host`)

Released under CC0 1.0, like the rest of `datasets/` (see [`../LICENSE`](../LICENSE)).

These are the recorded model calls of experiment 4, the LLM-host replication of experiment 3
pre-registered in [`docs/PREREG_LLM_HOST.md`](../../docs/PREREG_LLM_HOST.md). The generated report is
[`experiments/llm_host/LLM_HOST_RESULTS.md`](../../experiments/llm_host/LLM_HOST_RESULTS.md); it is
rebuilt from `model_calls.jsonl` by the replay phase (no network, no key):

```bash
python3 -m experiments.llm_host.run --phase replay --calls datasets/llm_host/model_calls.jsonl --out /tmp/llm_host_replay
```

## Provenance (prereg section 14)

- Provider: Alibaba Cloud Model Studio (Bailian). Model id: `qwen-plus-2025-12-01`; temperature 0,
  `enable_thinking: false`, `max_tokens: 256`.
- Date of the calls: 2026-11-29 (UTC+8).
- Tools (simulated, not real APIs): `web_search_timeout` and `rate_limited_api_429`.
- Host: `naive_host` with the packet-reading strategy model of prereg section 4.3.
- Pre-registration: `docs/PREREG_LLM_HOST.md` at file commit `7e649316af493cae53fcd212e7181bdf0b3e0984`,
  merged in `6959f06dfdc4cf1a8eb5a88140ff3511aefccb72`. No amendment: no rule, N, margin, threshold, model, prompt or planning value was changed. One procedural deviation from prereg section 15 (the implementation was not opened as a separate pull request before the runs; the code was committed after every model call), see "Deviations from the pre-registration" in the generated report; it was accepted by the maintainer on 2026-11-29, disclosed here and in the report. Runner base commit `805db2f` plus the uncommitted `experiments/llm_host/` working tree; that code was committed after the runs without change (only the report generator in `run.py` was later extended to print these disclosures).
- Not recorded, by design: the key, the base URL, the region, the workspace, the account or any other
  account identifier. Request headers were never logged.

## Files

| File | Lines | sha256 | Content |
| --- | --- | --- | --- |
| `model_calls.jsonl` | 1600 | `ab965ed89a997b00288ede5371a65bcbd0f0a1a045be9d1ebc7d32731b4ab986` | Main phase: 40 runs (2 tools x seeds 42, 7 x run indices 0-9), one record per distinct call |
| `pilot_model_calls.jsonl` | 160 | `3b3f6c9cfb3ca680da514deb089bf9a3e831653ced3d411ef52d57a2dadc9d7b` | Pilot (rerun after the interrupted first attempt): seed 42, run indices 100-101, both tools; not part of the analysis |
| `unanalysed_interrupted_pilot_calls.jsonl` | 80 | `08f06af6348242e4b962e23bfc92389772a4e7c1bf9d2ba9cc7e1571ef5be955` | First pilot attempt, interrupted by an infrastructure failure and never analysed: seed 42, run index 100, both tools (2 complete runs); not part of the analysis |

No `aborted_model_calls.jsonl` exists: no run of the pilot rerun or of the main phase was aborted, and every record in the files above has `kind: ok` and `group: complete`.

The first pilot attempt was interrupted on 2026-11-29 at about 11:10 to 11:13 (UTC+8) when the process that supervised the runner was killed (an infrastructure failure, not a provider error and not a data-driven discard). It had completed 2 runs (seed 42, run index 100, both tools) and made 38 calls of a third run (`web_search_timeout`, seed 42, run index 101). The pilot was then rerun once from scratch with the same seeds and order (prereg section 13); the interrupted attempt was never analysed. `unanalysed_interrupted_pilot_calls.jsonl` is a byte-identical copy of its 80 recorded calls (20,731 prompt and 2,172 completion tokens). The 38 calls of the unfinished run have no trace record, because the runner writes the calls of a run only when the run completes; they are known only from the cost ledger (10,758 tokens). The interrupted attempt totals 118 calls and 33,661 tokens (CNY 0.0307), which is exactly the difference between the ledger and the two analysed traces:

| Source | HTTP attempts | Calls with usage | Tokens |
| --- | --- | --- | --- |
| `model_calls.jsonl` (main) | 1608 | 1600 | 456,940 |
| `pilot_model_calls.jsonl` (pilot rerun) | 160 | 160 | 45,789 |
| `unanalysed_interrupted_pilot_calls.jsonl` (interrupted attempt, recorded) | 80 | 80 | 22,903 |
| Interrupted attempt, unfinished run (ledger only, no trace) | 38 | 38 | 10,758 |
| **Ledger total** | **1886** | **1878** | **536,390** |

The main-phase retries (8 attempts) returned no provider usage. The live `status.json` of the pilot rerun and of the main phase, the final `ledger.json` and the ledger snapshot taken before the pilot rerun are committed under [`experiments/llm_host/summaries/live/`](../../experiments/llm_host/summaries/live/); they hold no key, URL or account identifier.

Limitation: trace records carry the date of each call only, not the time of day (the runner never writes a time of day, prereg section 14), so these files alone cannot show that every call came after the prereg merge (2026-11-29 09:23 UTC+8). Adding timestamps would need a rerun and was not done.

Each JSON Lines record carries: phase, tool, seed, run, packet id, packet class and family (analysis
only, never seen by an arm), the arms that used the call (`first_arm`, `used_by`, `reuses`), the
sha256 of the request bytes, the response `model` field, finish reason, provider-reported usage,
latency, attempts, HTTP status, the reply text, the parsed parameters, the rule parser's parameters and
whether they match. `payload` keeps only the `choices`, `model` and `usage` fields of the response.

The packets are synthetic and regenerated from the seeds; they are not stored here, so no forged
`verification_claim` value appears as if it were measured
([`docs/DATA_POLICY.md`](../../docs/DATA_POLICY.md)). The model output at temperature 0 is not
guaranteed to repeat: the analysis is reproducible from these traces, the model calls are not.
