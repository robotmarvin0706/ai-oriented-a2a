# Minimal Python receiver template (stage 0)

A small, copyable Python receiver for AI-oriented A2A v0.4, plus a one-click
two-process demo. The receiver handles the HTTP binding `POST /a2a/message`
and the baseline receiver behaviours: an Experience Packet gets a legal
Absorption Result, directive content is rejected with `content_policy:`, a
propose or counter that targets a core constraint is rejected with
`immutable_constraint:`, and the 4th message of one `negotiation_id` is
rejected with `negotiation_limit:`.

This is packaging, not a new implementation. The protocol rules are imported
from the `ai_oriented_a2a` library; they are not re-implemented here:

| Reused piece | What it does |
| --- | --- |
| `ai_oriented_a2a.transport.make_server` | Threaded `POST /a2a/message` server; version, signature, replay, body-size, invalid-JSON and reply hard-gate checks; legal error replies. |
| `ai_oriented_a2a.content_policy_rejection` | `content_policy:` for a packet or a nested `offered_packet` / `conditional_packet`. |
| `ai_oriented_a2a.NegotiationGuard` | Default cap of 3 rounds per `negotiation_id` (`negotiation_limit:`), then the host `--core-constraint` exact-match guard (`immutable_constraint:`). |

## Decisions that shape the template

These are the stage 0 open decisions (D1-D8 in the brief), recorded so the
scope is explicit.

| ID | Decision |
| --- | --- |
| D1 | The template lives in `templates/python_minimal_receiver/`, separate from the reference demos in `examples/`. |
| D2 | A clean packet is answered `status: isolated`. The template runs no local absorption or regression check and never replies `absorbed`. |
| D3 | `receiver.py` and `sender.py` import `ai_oriented_a2a` from the published PyPI release `ai-oriented-a2a==0.4.10` (tag `v0.4.10`, which includes `140d719`). The template was first pinned to the reviewed `main` commit `93c110c`; the library code there and in 0.4.10 differs only in the version string. Because this shares code with the reference library, a template-based implementation is not independent interoperability evidence. |
| D4 | The "conflicting packet" is a propose negotiation message that targets the demo core constraint `no parameter_delta`. The demo also sends a `content_policy` packet and a four-message round-limit sequence. |
| D5 | `README.md` (contents table) and `docs/COMPLIANCE.md` link to this README. |
| D6 | No new CI job in this change; the commands below are run manually. A later change adds the `receiver-template` CI job, which runs the demo and the 60 baseline cases. |
| D7 | "Publish" means merge into this repository. No release, tag, PyPI upload or separate template repository is part of this change. |
| D8 | A maintainer run from a copy outside the checkout is the evidence recorded for this change. It is not third-party adoption. |

## Requirements and install

- Python 3.8 or newer.
- The protocol v0.4 library `ai-oriented-a2a==0.4.10`, published on PyPI.
- Nothing else for the receiver and the demo. `jsonschema` is only needed by
  the repository's conformance suite.

Install the published library:

```bash
python3 -m pip install "ai-oriented-a2a==0.4.10"
```

A local checkout of the repository at tag `v0.4.10` or a later `main` commit
can be installed instead:

```bash
python3 -m pip install -e /path/to/ai-oriented-a2a
```

Do not use `ai-oriented-a2a==0.4.9`. That wheel predates commit `140d719`
("Fix core-constraint check for counters without status") and fails 1 of the
60 baseline conformance tests,
`tests/conformance/test_core_constraints.py::test_counter_without_status_targeting_core_is_immutable`,
returning `negotiation_unsupported:` instead of `immutable_constraint:`. The
published 0.4.10 release contains `140d719`.

When running the conformance suite from a checkout of the repository, follow
the repository's own instructions instead; for example
`python3 -m pip install -e ".[schema]" pytest` installs the library and the
suite's dependencies from that checkout.

## Copy the template

Copy the whole `python_minimal_receiver/` directory to a place outside the
repository checkout. Keep `messages/` next to `sender.py` and the README with
the code. The copy reads no repository files: the only things it imports are
the installed `ai_oriented_a2a` package and the Python standard library.
The template is not shipped inside the `ai-oriented-a2a` wheel; the wheel
supplies the library only. The template is included in the source
distribution (sdist) built from `main` after this change. The sdist already
published as 0.4.10 was built from tag `v0.4.10` and does not contain it;
until a later release, get the template from the repository or from an sdist
built from `main`.

```text
python_minimal_receiver/
  README.md                 this file
  receiver.py               receiver process
  sender.py                 sender process / demo scenario
  run_two_process.py        one-click launcher (two OS processes)
  messages/
    compliant-packet.json       clean Experience Packet
    content-policy-packet.json  directive-content counter-example
    conflicting-propose.json    propose targeting "no parameter_delta"
```

## One-click two-process demo

```bash
python3 run_two_process.py
python3 run_two_process.py --port 8123
```

`run_two_process.py` picks a free local port unless `--port` is given, starts
`receiver.py --port <port> --core-constraint "no parameter_delta"` as one OS
process, waits until the port accepts connections, starts `sender.py --peer
http://127.0.0.1:<port>` as a second OS process, forwards both sides' output
(labelled `[receiver]` and `[sender]`), and stops the receiver. It also stops
the receiver on error or Ctrl-C. It exits 0 only when every scenario
expectation held, so the launcher's exit code is the demo result.

The scenario, in order:

| Step | Sender sends | Receiver should reply |
| --- | --- | --- |
| 1 | `messages/compliant-packet.json`, a clean Experience Packet (`prompt_injection`) | A legal Absorption Result with `packet_ref` = the packet id. This template answers `isolated` with a non-empty `reason`; `absorbed` would have to carry a non-empty `effect_summary.note`. |
| 2 | `messages/conflicting-propose.json`, a propose with `target_constraint: "no parameter_delta"` | `rejected`, reason starts with `immutable_constraint:`, `packet_ref` = the offered packet id. |
| 3 | `messages/content-policy-packet.json`, a packet with directive content | `rejected`, reason starts with `content_policy:`, `packet_ref` = the packet id. |
| 4 | Four fresh negotiation messages sharing one `negotiation_id`, none targeting a core constraint | The first three are not `negotiation_limit:` (this template answers `negotiation_unsupported:`); the fourth is `rejected` with `negotiation_limit:`. |

For each step the sender prints the message it sent and the reply, and the
receiver prints the message it received and the reply it returned. Step 2
exists because a core-constraint conflict is carried by a propose or counter
message (SPEC §3.0), not by a standalone Experience Packet. The same
scenario is a demonstration, not evidence of absorption: the clean packet is
`isolated`, and `isolated` means no local absorption was performed.

### Manual two-terminal run

```bash
# Terminal 1 (receiver)
python3 receiver.py --port 8002 --core-constraint "no parameter_delta"

# Terminal 2 (sender)
python3 sender.py --peer http://127.0.0.1:8002
```

The sender's exit code is 0 when all its expectations hold.

## Receiver behaviour

The check order follows the protocol: transport checks, then
`content_policy:`, then `negotiation_limit:`, then `immutable_constraint:`,
then the host decision.

| Input | Reply |
| --- | --- |
| Clean Experience Packet with method `prompt_injection` or `retrieval` and a usable `id` | `isolated`, `packet_ref` = packet id, non-empty `reason`. |
| Packet (standalone or nested in a negotiation) with forbidden directive content | `rejected`, `content_policy:`, `packet_ref` = the matching packet's id (`unknown` if it has none). |
| Propose or counter whose `target_constraint` exactly equals a `--core-constraint` | `rejected`, `immutable_constraint:`, `packet_ref` = `offered_packet.id` else `unknown`. |
| 4th negotiation message for one `negotiation_id` (default cap 3) | `rejected`, `negotiation_limit:`. Messages without a `negotiation_id` are never counted together. |
| Any other propose/counter/accept/reject message | `rejected`, `negotiation_unsupported:`, never a bare ack. |
| Agent Profile, including one with its own `core_constraints` | `ack` accepted; a peer profile never changes the receiver's host-configured core constraints. |
| Packet whose `id` is missing, blank, non-string or the reserved `"unknown"` | `rejected`, non-empty `reason`, never `absorbed`. |
| Packet with any other method, including `parameter_delta`, `local_adapter_hint`, `trajectory_replay` | `rejected`, `unsupported method: <method>`. |
| Incoming Absorption Result | Ack if legal; `status=absorbed` without a non-empty `effect_summary.note` becomes a rejected Result (`hard-gate`). |
| Unknown version, bad signature, replay/stale message, invalid JSON, body too large, handler failure | The legal reply from the transport layer (for example `unsupported_version:`, `signature verification failed`, `replay_or_stale:`, `invalid json`, HTTP 413 `payload_too_large:`, `internal_error:`). |

`receiver.py` accepts the flags the conformance runner appends:
`--port`, `--sign-key`, `--replay-window SECONDS`, and repeatable
`--core-constraint TEXT`. It also has `--max-rounds N` (default 3). Replay
and negotiation-round state are in memory, per process; a restart starts
fresh. The server is threaded (`ai_oriented_a2a.transport.make_server`), so
it also passes the suite's 16-thread concurrency case.

### What it does not do

- No local absorption, regression or evaluation: it never replies `absorbed`.
- No full negotiation. `conditional_packet`, `constraint_scope`, `duration`,
  accept/reject flows and complex counters are not implemented; a negotiation
  message that passes the guards is rejected with `negotiation_unsupported:`.
- No `parameter_delta` (reserved by the protocol).
- No schema validation of incoming messages beyond the library's
  `check_incoming` checks and the message discrimination here; the optional
  `measured-semantics/0` profile is not implemented.
- No Ed25519 flags (the library supports them; this template exposes
  `--sign-key` for HMAC-SHA256 only), no relay, discovery, metering,
  reputation, lifecycle or streaming, and no persistence of state.

## Baseline conformance: the minimum 60 cases

Run the suite from a checkout of the repository at tag `v0.4.10` or a later
`main` commit against the **copied** receiver. The runner
starts a fresh receiver process per configuration and appends the flags it
needs; the command template must contain `{port}`.

```bash
cd <checkout of robotmarvin0706/ai-oriented-a2a at v0.4.10 or later>
python3 -m pip install -e ".[schema]" pytest

A2A_CONFORMANCE_IMPLS=external \
A2A_PEER_CMD="python3 /path/to/copied/python_minimal_receiver/receiver.py --port {port}" \
python3 -m pytest \
  tests/conformance/test_http_conformance.py \
  tests/conformance/test_robustness.py \
  tests/conformance/test_untrusted_content.py \
  tests/conformance/test_core_constraints.py \
  tests/conformance/test_packet_ref.py \
  -q -rs
```

These five files are the baseline minimum for a receiver: **60 wire cases**
in external mode.

| File | Cases | What it checks |
| --- | --- | --- |
| `test_http_conformance.py` | 12 | HTTP binding: version, signature, replay, timestamps, invalid JSON, hard gate, reserved ref. |
| `test_robustness.py` | 15 | Non-finite timestamps, 413/Content-Length limit, negotiation is never a bare ack, 16-thread concurrency. |
| `test_untrusted_content.py` | 7 | Directive-content counter-examples, standalone and nested, and on-wire versions `0.3` and `0.4`. |
| `test_core_constraints.py` | 17 | `immutable_constraint:`, the per-`negotiation_id` round cap, and the check precedence. |
| `test_packet_ref.py` | 9 | Blank, missing, non-string and identifiable packet ids still get a legal Result. |
| **Total** | **60** | |

The other files in `tests/conformance/` do **not** test the receiver:

| File | Cases | Kind |
| --- | --- | --- |
| `test_repro_fastpath_profile.py` | 191 | Published artifacts / optional profile; never contacts the receiver. |
| `test_rules_parity.py` | 102 | Go parity; the cases that need the Go binary skip when `go` is not on `PATH`. |
| `test_selection_parity.py` | 13 | Go parity; the cases that need the Go binary skip when `go` is not on `PATH`. |

So the full external suite has 366 cases, of which 60 are the wire cases
above and 306 check artifacts or the Go implementation, not the template.

### The full suite

```bash
A2A_CONFORMANCE_IMPLS=external \
A2A_PEER_CMD="python3 /path/to/copied/python_minimal_receiver/receiver.py --port {port}" \
python3 -m pytest tests/conformance/ -q -rs
```

Recorded for this template at baseline `93c110c`, with the template copied to
`/tmp` outside the checkout, Python 3.12.7, pytest 9.2.0, jsonschema 4.23.0
and Go 1.27.5 on `PATH`:

- the five baseline files: **60 passed, 0 failed, 0 skipped**;
- `tests/conformance/`: **366 passed, 0 failed, 0 skipped**.

Without `go` on `PATH`, the 99 Go-parity cases that need the Go binary skip
and the wire cases still run (that run gave 267 passed, 99 skipped, 0 failed,
with the same 60 wire cases passing inside it). The recorded full-suite run used a copy of this
template at `/tmp/a2a-stage0-template`, not a path inside the checkout.

## What passing the suite does and does not mean

Passing the conformance suite is **not** absorption and **not** real-task
use. It says the receiver answered the tested messages with legal replies.

Because this template imports the reference library, an implementation made
from it shares code with the reference. It can pass the suite, but it is
weaker evidence of independent interoperability than a clean-room
implementation. A template in this repository, written or merged by the
maintainer, is **not** third-party adoption (see `README.md` and
`docs/COMPLIANCE.md` in the repository). The success criterion for adoption
still requires a non-maintainer's independent implementation in their own
repository; a maintainer run from a copy outside the checkout is validation
for this change, not adoption.

For an independent implementation, read `SPEC.md`, `schema/`,
`docs/COMPLIANCE.md` and `docs/TRANSPORT.md` and use the repository's
`second_impl/` as a clean-room example instead of this template.
