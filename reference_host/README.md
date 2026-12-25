# Reference host (standalone, local)

A minimal local host for AI-oriented A2A v0.4 that closes the loop the shipped
library, template and MCP bridge leave open: a received Experience Packet is
stored in a local SQLite quarantine and answered `status: isolated`; a local
command can then absorb it into a scope, run a deterministic local
verification hook, and roll the change back in one step if the check fails or
a human asks for it.

This is a reference host, not a product. It is **not adoption evidence**: it
shows that the protocol pieces can be wired together locally, nothing more.

## Scope

In scope:

- Receive an Experience Packet over the HTTP binding `POST /a2a/message` on
  `127.0.0.1` only, and answer a legal Absorption Result.
- Store a clean packet in a local SQLite quarantine (`<state_dir>/host.db`).
- Absorb a quarantined packet into a named scope by explicit local command,
  with a snapshot, a local verification hook and an append-only audit log.
- Roll one delta back in one step, leaving other active deltas untouched.
- Report an Absorption Result to a peer when the caller explicitly asks for it.

Out of scope, deliberately:

- No automatic absorption. Receiving never absorbs, never applies a policy,
  never runs the verification hook, and there is no auto-absorb flag.
- No negotiation beyond the library guards: any negotiation message that the
  content policy, the round cap and the core-constraint guard do not reject is
  answered `negotiation_unsupported:`.
- No network listener other than the loopback HTTP binding. `absorb` and
  `rollback` are local commands; no wire message can reach them.
- No distribution, no central component, no cross-host consistency.

## What is reused, not re-implemented

| Reused piece | What it does here |
| --- | --- |
| `ai_oriented_a2a.transport.make_server` | Threaded `POST /a2a/message` server; version, signature, replay, body-size, invalid-JSON and reply hard-gate checks; legal error replies. |
| `ai_oriented_a2a.content_policy_rejection` | `content_policy:` for a packet or a nested `offered_packet` / `conditional_packet`. |
| `ai_oriented_a2a.NegotiationGuard` | Round cap per `negotiation_id` (`negotiation_limit:`), then the host `--core-constraint` exact-match guard (`immutable_constraint:`). |
| `ai_oriented_a2a.packet_ref_of` / `reject_result` | Usable `packet_ref` and the reserved `unknown` literal. |
| `ai_oriented_a2a.validate.validate` | Optional `experience-packet` schema check when the `schema` extra is installed. |
| `ai_oriented_a2a.recovery.parse_recovery_params` / `policy_from_params` | The recovery parameters a packet states, and the candidate policy built from them. |
| `ai_oriented_a2a.transport.send_message` | The optional Absorption Result report. |

The host does not re-implement the version check, the signature check, the
replay window, the content policy or the schema rules.

## Untrusted-marker handling

Packet `content` is untrusted data (SPEC §2.1). The host never treats it as an
instruction and never injects it into a prompt:

- `content_policy_rejection` runs first, for packets and for the nested
  `offered_packet` / `conditional_packet` of a negotiation message, and rejects
  directive-like content with `content_policy:` before any local decision.
- The host applies **parsed parameters only**. `parse_recovery_params` reads
  data out of `content` and returns policy keys; the host applies those keys to
  a `RecoveryPolicy` dataclass. It never reads `absorption.hint` (sender text
  that SPEC §2.1 keeps out of the injected block) and never executes, renders
  or forwards the packet text.
- When a host does need to hand packet content to a model, the library's
  `wrap_untrusted` (SPEC §2.1 (b)) wraps it in the documented untrusted
  markers, and the caller MUST place the result in a role below system and
  host instructions. This host does not call a model at all, so it does not
  build such a block; the marker helper is the library's, not a copy here.

## State machine

Packet states (`packets.state`):

| State | Meaning |
| --- | --- |
| `quarantined` | Received and stored; answered `isolated`. The default state after receipt, and the state a packet returns to when its last active delta is rolled back. A re-delivery of a packet that is already `absorbed` (or that has an `active` delta) leaves the stored row untouched and is noted in the audit log. |
| `absorbed` | A delta for this packet is `active` and its local check passed. |
| `rejected_local` | A local decision refused the packet: no recovery parameter to absorb, or the local check failed and the snapshot was restored. |

Delta states (`deltas.status`):

| State | Meaning |
| --- | --- |
| `applied_pending_check` | The candidate policy was applied and the local check is running. |
| `active` | The check passed; the policy is in force for the scope. |
| `check_failed_rolled_back` | The check failed, or the hook raised or returned something that is not a `CheckResult`; the snapshot was restored in one step and verified. Never re-activated automatically. |
| `rolled_back` | A local `rollback` command undid this delta. |

`rolled_back` is a **local delta state only**. It is never a wire status: the
Absorption Result statuses on the wire are `absorbed`, `rejected` and
`isolated`, and nothing else.

Audit events (`audit_log.event`, append-only, `actor` is always `local`):
`quarantined`, `applied_pending_check`, `absorbed`, `check_failed_rolled_back`,
`rolled_back`, `rejected_local`.

Invariants:

- One `packet_id` cannot have two `active` deltas (a partial unique index plus
  an explicit check).
- A delta that failed its check is never re-activated automatically.
- `rollback(delta_id)` undoes only that delta: other scopes are untouched, and
  on the same scope the policy is recomputed from the scope baseline plus the
  remaining active deltas in `applied_at` order (insertion order breaks a
  tie). The scope baseline is the `policy_before` of the earliest delta ever
  created for that scope, so a rollback never resurrects a parameter that an
  earlier, already rolled back delta introduced; when no active delta remains
  the scope goes back to that baseline. Each remaining delta is replayed with
  its **own** parsed parameters (`deltas.parsed_params_json`, the parameters
  its packet stated), not with its saved `policy_after`, so a delta that
  declares a single field cannot carry a field another delta introduced. The
  restored policy is compared with the expected snapshot and
  `restored_verified` is recorded.
- Rolling back an unknown or non-active delta is an error and changes nothing.

## The verification hook is local verification only

`reference_host/checks.py` replays a fixed fixture
(`reference_host/fixtures/timeout_recovery_cases.json`) of timeout-recovery
cases against a simulated tool. Every case has a fixed seed, the simulated
tool draws from a per-case random stream, and there is no network call, no
model call and no `time.sleep`. The check passes only when no case that
succeeded under the before-policy fails under the after-policy **and** the
declared metric `success_rate` does not get worse.

A passing check is **local verification only**. It says the candidate policy
did not regress on this fixture. It is **not evidence of a real-task benefit**,
it is not a measurement of anything outside this fixture, and it is not
adoption evidence. The hook is pluggable: `absorb(..., check_fn=...)` takes any
callable `(before_policy, after_policy, scope) -> CheckResult dict`. A hook that
raises, or that returns something other than a dict, is treated as a failed
check: the pre-change snapshot is restored in one step, the delta is marked
`check_failed_rolled_back` with the exception class and message in its check
record, the packet is not absorbed, and `absorb` returns a `rejected` result
instead of propagating the exception.

## The 60-case conformance run does not test absorption

Running the baseline conformance suite against `reference_host serve` verifies
only that the host receiver replies **legally** on the wire: legal Absorption
Results, the right rejection reasons, the right precedence. It does **not**
test absorption, verification or rollback, and it must not be read as evidence
that the host absorbs anything. Absorption is reachable only through the local
`absorb` command.

## This host is not adoption evidence

The reference host is a local demonstration that the protocol pieces compose.
It is not adoption evidence, not a benefit measurement, and not a claim that
any peer should absorb anything. The local check is a fixture replay; the
audit log records what this host did locally and nothing about the world.

## CLI

Every subcommand prints JSON to stdout.

```bash
# run the loopback receiver (127.0.0.1 only)
python -m reference_host serve --port 8010 --state-dir /tmp/refhost-state

# send the demo packet; expects status isolated
python -m reference_host demo-send --url http://127.0.0.1:8010

# inspect the quarantine
python -m reference_host list --state-dir /tmp/refhost-state
python -m reference_host show <packet_id> --state-dir /tmp/refhost-state

# absorb explicitly, with the local check
python -m reference_host absorb <packet_id> --scope timeout_handling \
    --state-dir /tmp/refhost-state

# inspect and undo
python -m reference_host status --state-dir /tmp/refhost-state
python -m reference_host rollback <delta_id> --reason "manual check" \
    --state-dir /tmp/refhost-state
python -m reference_host audit --state-dir /tmp/refhost-state
```

| Subcommand | Flags |
| --- | --- |
| `serve` | `--port N` `--state-dir DIR` `[--sign-key K]` `[--replay-window S]` `[--core-constraint TEXT ...]` `[--max-rounds N]` |
| `demo-send` | `--url URL` `[--packet PATH]` `[--sign-key K]` |
| `list` | `--state-dir DIR` |
| `show` | `PACKET_ID --state-dir DIR` |
| `absorb` | `PACKET_ID --scope SCOPE --state-dir DIR [--report-url URL] [--sign-key K]` |
| `rollback` | `DELTA_ID --reason TEXT --state-dir DIR` |
| `status` | `--state-dir DIR` |
| `audit` | `--state-dir DIR` |

`absorb` exits 0 only when the delta became `active`; a refused or failed
absorb exits 1 and still prints the JSON result. `rollback` exits 1 on an
unknown or non-active delta and changes nothing.

Reporting is explicit and off by default: an Absorption Result is sent to a
peer only when `--report-url` is passed, and only when the check passed.

## Fixtures

| File | Purpose |
| --- | --- |
| `fixtures/timeout_recovery_cases.json` | The deterministic check fixture: fixed seeds, fixed per-case timeout probability. |
| `fixtures/demo_packet_timeout_recovery.json` | A clean packet whose parsed policy passes the check. |
| `fixtures/demo_packet_regression.json` | A packet whose parsed policy regresses the fixture against a passing baseline. |
| `fixtures/demo_packet_no_params.json` | A packet that states no recovery parameter; `absorb` rejects it locally. |

## Tests

`tests/reference_host/` covers the receive path, the rejections, the store
invariants, the check hook, explicit absorption, rollback, persistence across
a restart, the CLI and schema validation of every Absorption Result the host
emits.

```bash
python -m pytest tests/reference_host/ -q -rs
```
