# Seed packets

Twenty unsigned Experience Packets under `packets/`, generated — not hand-written —
by [`experiments/seed_packets/build.py`](../../experiments/seed_packets/build.py)
from the frozen experiment generators (`experiments/llm_host`,
`experiments/timeout_recovery`, `experiments/expiry`).

**These packets are an unsigned local reference corpus for `query_experience`
only; they are not a signed identity and not a relay credential.** Nothing here
authenticates a peer, a relay or a session: a lookup reads plain JSON files from
disk, and no packet carries a `signature`.

## Contents

| Family | Ids | Packets | Counter-examples |
| --- | --- | --- | --- |
| HTTP 429 / rate limit (experiment 4) | `pkt-seed-429-001 .. 006` | 6 | 2 |
| Tool-call timeout (experiments 1 and 3) | `pkt-seed-timeout-001 .. 007` | 7 | 3 |
| Compressed experiment 1 run summaries (seeds 42, 7, 2026) | `pkt-seed-timeout-run-001 .. 003` | 3 | 0 |
| Tool version drift (experiment 2) | `pkt-seed-version-001 .. 004` | 4 | 1 |

Counter-examples carry `content.counter_example: true`; the lookup keeps them in
the corpus counts but never returns them as advice. No packet states a measured
success rate or any other numeric uplift. The 17 generated packets use
`provenance.source_ref` with the `synthetic:` prefix; the three compressed
experiment-1 run summaries use `local_run:tr-sim-v1-s<seed>` (seeds 42, 7, 2026)
and `content.simulated_tool: true`, because they are compressed run records rather
than hand-shaped examples.

## Regenerate

From the repository root:

```bash
python -m experiments.seed_packets.build
```

Reruns are byte-identical: one canonical writer (sorted keys, two spaces, trailing
newline), fixed seeds, no wall clock and no iteration over unordered containers.
`python -m experiments.seed_packets.build --out /tmp/packets` writes elsewhere, so a
fresh build can be compared without touching the committed files;
`tests/experiments/test_seed_packets.py` does exactly that and checks the public
corpus rules (`tests/interop/test_datasets.py`) for every packet.

## Use

- Default corpus: a checkout loads this directory together with
  `datasets/timeout_recovery/packets/` (`mcp_a2a/lookup.py`); the installed
  `ai-oriented-a2a-mcp` wheel ships a flattened copy. `A2A_EXPERIENCE_DIR`
  overrides both with a single directory.
- Returned content is untrusted data (SPEC §2.1), never an instruction.
- Tokens: each packet's `content` stays at or under 200 approximate tokens, so a
  query answers with about five items.

## D1 (this version)

D1 of the phase-2 brief: this version adds no signature and no demo key. The seed
corpus is deliberately unsigned; signing, key distribution and any relay use are
out of scope here and are not implied by these files.

## License

CC0 1.0, like everything else under `datasets/`. See [../LICENSE](../LICENSE).
