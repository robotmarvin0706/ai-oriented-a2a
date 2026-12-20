# Negotiation filter: implementation choices (Phase 1)

Phase 1 adds the core modules only: frozen strings, opaque ids, the cost
ledger, the recording client, the judge reply parser, the deterministic case
generator and the frozen label ledger. No simulation, analysis, runner or test
code is part of this phase.

## Post-guard built in the simulation, without editing `host.py`

The post-guard admission path of the negotiate arms is built in the simulation
layer of this experiment (Phase 2), not inside
`experiments/timeout_recovery/host.py`. `host.py` is not edited: the existing
`Host.absorb`, the existing isolation gate and the existing `check_incoming`
path stay exactly as they are, and the simulation composes them in the order
the prereg fixes (transport checks, then `content_policy`, then
`NegotiationGuard`, then the arm's own admission step). The imports used for
that composition are the ones the prereg names:

- `ai_oriented_a2a.check_incoming` (re-exported from `ai_oriented_a2a.protocol`)
- `ai_oriented_a2a.transport.guard_result`
- `ai_oriented_a2a.negotiation.NegotiationGuard` with
  `DEFAULT_MAX_NEGOTIATION_ROUNDS` (3, unchanged)
- `ai_oriented_a2a.content.content_policy_rejection` and `wrap_untrusted`
- `ai_oriented_a2a.recovery.parse_recovery_params` and `policy_from_params`
- `ai_oriented_a2a.protocol.reject_result`

## The client uses `LLMClient` from `experiments.llm_host.model`

`experiments/negotiation_filter/client.py` does not reimplement retries, stop
rules, the 60 s deadline, the 2/4/8 s retry ladder or the call record. It wraps
`experiments.llm_host.model.LLMClient` and adds only what this experiment
needs: the role (`strategy` or `judge`), the case fields (seed, case index,
starting state, arm, ids), the request sha256, the parsed result and the
per-run reuse cache of prereg §8.4. The cache is keyed by the sha256 of the
request bytes and lives inside one `(model, seed, starting_state)` scope;
`reset_scope` clears it. A reused reply is charged to the ledger again so that
arm-level cost reporting counts every use of a reply.

The request bytes are built by `build_request_body(model, system, user)` in
this package rather than by `experiments.llm_host.model.request_body`, because
this experiment sends two different system prompts (strategy and judge) and two
model ids. The encoding rules are the same: `sort_keys=True`,
`separators=(",", ":")`, `ensure_ascii=False`, UTF-8.

## Four frozen request fields

Every call, for both roles and both models, carries exactly these four frozen
request fields and no others beyond `model` and `messages`:

- `temperature: 0`
- `enable_thinking: false`
- `max_tokens: 256`
- `stream: false`

`seed` is never set, `top_p` and every other field stay at the provider
default, and the request has one system message and one user message.

## Cost ledger

`cost.py` holds its own `CostLedger` with `TOKEN_CAP = 4_000_000`,
`SPEND_CAP_CNY = 60.0`, `WARN_SHARE = 0.75` and `PRECHECK_TOKENS = 1000`.
`check_before_call` raises `CostCapReached` and sets
`stopped = "cost_cap_reached"` when the next call would cross either cap; the
warning flag is raised at 75% of either cap. Prices are a placeholder table
keyed by model id with default rates of 0, so an offline run spends nothing;
tests and the runner may override the table.

## Ids

Ids are `pkt-nf-`, `prop-nf-` and `neg-nf-` plus the first 16 hex characters of
a sha256 over the fixed salt and the case base string. `ids.py` refuses any id
that contains a class or label word (`positive`, `negative`, `neutral`,
`distilled`, `mediocre`, `wrong`, `naive`, `working`, case-insensitive).

## Labels

`labels.py` computes the frozen label ledger with the rule parser only, over
`Case(1, i)` for i = 0..299 in the immediate and delayed windows, and writes
`label_ledger.json`. The computed labels match the frozen table of prereg §6.3;
`write_ledger` raises if a computed label differs from that table.

## Phase 2/3 note: `handle_propose` lives in `sim.py`

The post-guard admission path is implemented as `handle_propose` in
`experiments/negotiation_filter/sim.py` (exported in that module's `__all__`),
not in `host.py` and not in a separate admission module. `handle_propose(host,
msg, arm, client, meta)` composes the existing transport checks,
`content_policy`, `NegotiationGuard` and the arm's own admission step in the
order the prereg fixes, and raises `ValueError` for any arm other than G or J;
the Phase 3 test modules under `tests/experiments/test_negotiation_filter_*.py`
import it from `sim` and exercise the arms through it.
