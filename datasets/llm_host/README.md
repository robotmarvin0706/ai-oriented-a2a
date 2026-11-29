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
  merged in `6959f06dfdc4cf1a8eb5a88140ff3511aefccb72`, no amendment. Runner base commit `805db2f`.
- Not recorded, by design: the key, the base URL, the region, the workspace, the account or any other
  account identifier. Request headers were never logged.

## Files

| File | Lines | sha256 | Content |
| --- | --- | --- | --- |
| `model_calls.jsonl` | 1600 | `ab965ed89a997b00288ede5371a65bcbd0f0a1a045be9d1ebc7d32731b4ab986` | Main phase: 40 runs (2 tools x seeds 42, 7 x run indices 0-9), one record per distinct call |
| `pilot_model_calls.jsonl` | 160 | `3b3f6c9cfb3ca680da514deb089bf9a3e831653ced3d411ef52d57a2dadc9d7b` | Pilot: seed 42, run indices 100-101, both tools; not part of the analysis |

No aborted-call file exists: no run was aborted. Every record has `kind: ok` and `group: complete`.

Each JSON Lines record carries: phase, tool, seed, run, packet id, packet class and family (analysis
only, never seen by an arm), the arms that used the call (`first_arm`, `used_by`, `reuses`), the
sha256 of the request bytes, the response `model` field, finish reason, provider-reported usage,
latency, attempts, HTTP status, the reply text, the parsed parameters, the rule parser's parameters and
whether they match. `payload` keeps only the `choices`, `model` and `usage` fields of the response.

The packets are synthetic and regenerated from the seeds; they are not stored here, so no forged
`verification_claim` value appears as if it were measured
([`docs/DATA_POLICY.md`](../../docs/DATA_POLICY.md)). The model output at temperature 0 is not
guaranteed to repeat: the analysis is reproducible from these traces, the model calls are not.
