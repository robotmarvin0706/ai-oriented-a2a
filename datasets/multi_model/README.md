# Experiment 5 model traces and summaries

Released under CC0 1.0 like the rest of `datasets/` (see `datasets/LICENSE`).

Traces of the main run of experiment 5 (`docs/PREREG_MULTI_MODEL.md`), the experiment-3 result repeated under three hosted models.

- Provider: Alibaba Cloud Model Studio (Bailian).
- Models: `qwen-plus-2025-12-01` (`llm:qwen-plus-2025-12-01`), `deepseek-v4.1-flash` (`llm:deepseek-v4.1-flash`), `glm-5.2` (`llm:glm-5.2`), run in that order.
- Prereg merge commit: `e51d3b29eb8a5c7b822d2f527f4126b0593383c0`; runner commit: `a2a8fa0bd17a9ce7ee04b39058f58241c826a00a`.
- Date: `2026-12-07` (Asia/Shanghai). Host: naive_host with the strategy model of PREREG_MULTI_MODEL.md section 4.3.
- Each `.jsonl` file is one line per record; the runs use two simulated tools, synthetic peers and forged claims, and no real API is called.
- The trial traces are not published: only one trial status file per model, `experiments/multi_model/summaries/live/<model>_pilot_status.json`, sits in the repository, so the shared ledger reconciles.
- Not recorded by design: key, base URL, region, workspace, account.
