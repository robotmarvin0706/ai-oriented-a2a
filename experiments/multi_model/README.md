# Experiment 5 runner: three hosted models (non-normative)

Run code for [`docs/PREREG_MULTI_MODEL.md`](../../docs/PREREG_MULTI_MODEL.md)
(merged in #98, merge commit `e51d3b29eb8a5c7b822d2f527f4126b0593383c0`).
This is procedure step 2 of that file (§15): the code is committed before any
model call, including the 2026-12-15 trial. Nothing here has been run against a
model endpoint.

## What it reuses

`experiments/llm_host/` (experiment 4) is imported, never edited. Its model
constants are read at call time, so `binding.bind_model(M)` binds them to one
pinned id for the duration of a run and restores them afterwards: request body,
`A2A_LH_LLM_MODEL` check, response `model` check, `HOST_MODEL_NAME = "llm:" + M`,
eligibility and the per-model bootstrap seed (§4.3, §5.3, §12). Experiment 4
replay and its published artifacts are unchanged.

## Modules

| Module | Prereg |
| --- | --- |
| `config.py`: pinned ids and run order, USD price table, FX 6.7069, CNY 100.00 cap, reserve | §4.3, §9.3, §13 |
| `ledger.py`: one shared ledger for all models, trial and main run | §7, §13 |
| `guard.py`: thinking-content halt, rejected-field halt, per-model client, env check | §4.3, §13, §14 |
| `divergence.py`: the three divergence classes, frozen references, §5.6 writer hook | §5.5, §5.6 |
| `gate.py`: validity gate and cross-model label | §8.4, §8.5 |
| `run.py`: run loop, journal, replay, run-order guard, CLI | §4.4, §13, §14, §15 |

## Running (maintainer only)

Keys stay in the maintainer's environment (§14). One model per invocation, in
the order `qwen-plus-2025-12-01`, `deepseek-v4.1-flash`, `glm-5.3`:

    export A2A_LH_LLM_URL=...      # not published
    export A2A_LH_LLM_MODEL=<pinned id of the model being run>
    export A2A_LH_LLM_KEY=...      # never written anywhere
    python3 -m experiments.multi_model.run --phase pilot --model <id> --out /tmp/multi_model
    python3 -m experiments.multi_model.run --phase main  --model <id> --out /tmp/multi_model
    python3 -m experiments.multi_model.run --phase cross-model --out /tmp/multi_model

Replay from recorded calls (no network):

    python3 -m experiments.multi_model.run --phase replay --model <id> \
        --calls-dir /tmp/multi_model/<id>/main --out /tmp/multi_model_replay

The tests under `tests/experiments/test_multi_model_*.py` use fake transports
only and need no key.
