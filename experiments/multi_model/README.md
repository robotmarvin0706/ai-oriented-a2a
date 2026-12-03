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
the order `qwen-plus-2025-12-01`, `deepseek-v4.1-flash`, `glm-5.2`.

`--out` must be a **persistent directory**. Do not use `/tmp`: a reboot drops
the shared ledger, and the CNY 100.00 cap would be recomputed from zero (§13).
The trial (pilot) and the main run **must share the same `--out`**, so every
call of the experiment is charged to one ledger. Choose a path that will still
be there after a reboot, and pass it on every invocation.
`--out` is required for `--phase pilot` and `--phase main`: omitting it
exits with code 2 and tells you to pass a persistent directory that the
trial and the main run share. Replay may still omit `--out` or write to a
temporary directory (the default is `/tmp/multi_model`):

    export A2A_LH_LLM_URL=...      # not published
    export A2A_LH_LLM_MODEL=<pinned id of the model being run>
    export A2A_LH_LLM_KEY=...      # never written anywhere
    OUT=/var/lib/exp5-multi-model  # example only; any persistent path
    python3 -m experiments.multi_model.run --phase pilot --model <id> --out "$OUT"
    python3 -m experiments.multi_model.run --phase main  --model <id> --out "$OUT"
    python3 -m experiments.multi_model.run --phase cross-model --out "$OUT"

Replay from recorded calls (no network):

    python3 -m experiments.multi_model.run --phase replay --model <id> \
        --calls-dir "$OUT/<id>/main" --out /tmp/multi_model_replay

A live phase refuses to start if its directory (`$OUT/<id>/<phase>/`) already
holds any artifact file (`runs.jsonl`, the journal, `status.json`, and the
others). `status.json` is written only at the end of the phase, so a process
killed mid-phase still leaves artifacts; a later start in the same directory
is refused, and no run is resumed or restarted (§13 item 2).

The tests under `tests/experiments/test_multi_model_*.py` use fake transports
only and need no key.

## How to read the outputs

- **Pilot numbers are not part of the analysis** (§15). `summary.json` of a
  pilot phase still contains `analysis` and `headline_rule` because the same
  writer is reused; do not read a pilot `headline_rule` as a verdict, and do
  not use pilot figures to change any rule, N, margin, prompt, model, price,
  FX, reference answer or the gate.
- **`usage_missing`.** An HTTP attempt that carries no provider-reported usage
  is counted in `usage_missing` and is not charged (the ledger follows
  provider-reported usage, §13). If a timed-out or dropped call was billed by
  the provider anyway, spend would be understated. During the trial, check
  that `usage_missing` is 0.
- **Cross-model label** (`cross_model.json`, §8.5), including the review
  rulings kept in this implementation:
  - A model whose main run is cut by the shared cap, or halted as a
    configuration error (for example `glm-5.2` thinking content), is
    *unscored*. The cross-model label is then `undetermined`. The report must
    also note that the model's §12 label is R4 with reason `cost_cap_reached`
    (or `configuration_error` for a configuration halt).
  - A model that is missing five or more runs is given R4 `infrastructure`
    (§13) and is *still scored* (the literal reading of §8.5: "a complete
    main run, a gate mark, or a §12 label including R4"). It stays in the
    denominator of 3. This is the opposite of the cost-cap case above, and
    is the behaviour this runner keeps. The other reading would need a
    pre-registration amendment before any run.
  - The string `replicated under at least two models` is a **machine label
    only**, used in `cross_model.json`. Report prose must use the wording of
    §8.5 (the experiment-3 result replicated under each of those models, in
    the words of `docs/PREREG_LLM_HOST.md` §12) and must in the same
    paragraph state the limits of §16. It must not say "confirmed in
    general", "cross-vendor", or any pooled figure.
