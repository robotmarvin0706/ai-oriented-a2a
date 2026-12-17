# Pilot record: E/S/F combination ablation (experiment 10)

> Generated from the pipeline run by `experiments/combination_ablation/run.py`.
> This is a pipeline/check record, not an endpoint analysis and not an H5 label.

## Pre-registered settings

| Item | Value |
| --- | --- |
| Pre-registration | `docs/PREREG_COMBINATION.md` at merge commit `99e36ba` |
| Pre-registration sha256 | `b2ae528e39f4a4f8f3149b553a857eb93993ea771a1bac3cc12924d893b62e10` |
| Pilot seed | `42` |
| Pilot run indices | `100, 101` |
| Tasks per run | `100` |
| Tool / host | `web_search` / `deterministic-rule-host-v1` |
| Arms | eight factorial arms `none, E, S, F, ES, EF, SF, ESF` plus `V1` and `V2` |
| Runner command | `python -m experiments.combination_ablation.run --phase pilot --pilot-record experiments/combination_ablation/PILOT_RECORD.md` |
| Pilot started (Asia/Shanghai) | `2026-12-17T10:37:11+08:00` |
| Pilot finished (Asia/Shanghai) | `2026-12-17T10:37:11+08:00` |
| Commit of code that ran the pilot | `4955646321c31e55a2fb9737c454865eb14f9064` |

## Checks

**PASS** — all five pipeline checks passed.

| Check | Result | What was checked |
| --- | --- | --- |
| Pipeline | PASS | both pilot runs completed with all ten arms |
| Token identity | PASS | `total_tokens = task_tokens + gate_tokens + overhead_tokens` and `verification_tokens = gate_tokens + overhead_tokens` in every arm |
| Mechanism counters | PASS | `expired_rejection`, `expiry_revert`, `s_choice_differs_off_order`, fast-path routes and fast accepts are recorded |
| Decision table | PASS | decision code ran end to end on pilot inputs in code-check mode; no H5 label is reported |
| Generator validation | PASS | every base and V2 packet passed `content_policy` and the v0.4 schema (`80` base, `80` V2 packets validated) |


The mechanism counts in the pilot are pipeline observations only and are not
compared with the main-run exercise floors. No pilot endpoint values and no H5
label are reported.

## Bugs found and fixes made

- No bugs were found during the pilot; no post-pilot rule change was made.

No rule, N, seed, margin or window was changed. Pilot numbers are not analysed and
are excluded from the main analysis. The main run was not executed; no hosted model
was called.

Implementation choices for the points the pre-registration leaves open are recorded
in [`IMPLEMENTATION_CHOICES.md`](IMPLEMENTATION_CHOICES.md).
