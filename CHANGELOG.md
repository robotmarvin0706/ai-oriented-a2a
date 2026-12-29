# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The protocol version on `main` is **v0.4** (on-wire `"0.4"`; v0.4 receivers still accept `"0.3"`). Library and release tags may add a patch component.

## [Unreleased]

### Changed

- `templates/python_minimal_receiver/`: the library install and the missing-library hints now use the published `ai-oriented-a2a==0.4.11`, which includes the content-policy ReDoS fix from #169.

## [0.4.11] - 2026-12-25

Release built from tag `v0.4.11`. The wire protocol is unchanged (v0.4, on-wire "0.4"). This is a library patch. The published sdist now includes `templates/python_minimal_receiver/` and `reference_host/`, which the sdist published as 0.4.10 does not contain; neither is in the wheel. The wheel includes the content-policy ReDoS fix in `ai_oriented_a2a/content.py`, which keeps the same hit lists. It also records the reference host, the template CI job and the test hygiene listed below.

Published to TestPyPI and PyPI on 2026-12-25, built from tag `v0.4.11`, as `ai-oriented-a2a` 0.4.11 and `ai-oriented-a2a-mcp` 0.4.11.

### Added

- `reference_host/` (#170): standalone local CLI plus a loopback HTTP receiver. A received packet is stored quarantined and answered isolated; absorption is an explicit local command; the default check is a deterministic fixture replay. It is not adoption evidence and not a real-task benefit. No wire or schema change.

### Fixed

- Content policy scan (`ai_oriented_a2a.content`, `second_impl`, `impls/node/server.js`): the `claim_system_or_host` alternative no longer starts with `(?:^|\n)\s*`, which backtracked over every split of a run of newlines and made a 64 KiB newline-heavy string take minutes; the hit lists are unchanged and the scan is now linear. Regression tests cover the 10 KiB and 64 KiB worst cases in Python, Node and Go.

### Changed

- `templates/python_minimal_receiver/`: the library install now uses the published `ai-oriented-a2a==0.4.10` instead of commit `93c110c`, and the missing-library hint in `receiver.py` and `sender.py` names 0.4.10 instead of 0.4.9. `templates/` is included in the sdist built from `main` and stays out of the wheel; the sdist already published as 0.4.10 does not contain it. A new CI job `receiver-template` runs the two-process demo and the 60 baseline conformance cases against the wheel built from the checkout. No release, wire or schema change.

- `templates/python_minimal_receiver/receiver.py` and `sender.py` are now executable (`100755`), like `run_two_process.py`; their contents are unchanged.

- The HTTP cases now live in one place: `tests/conformance/test_http_conformance.py` is the only copy, parametrized over implementations, and `tests/interop/test_optional_fields.py` keeps the schema and helper tests. `test_http_signature_failure_returns_200_rejected` no longer uses the dict union operator, so it also runs on Python 3.8. The two matching entries in `docs/KNOWN_GAPS.md` are removed. No release, wire or schema change.

- Relay install examples pin `ai-oriented-a2a==0.4.11`.

## [0.4.10] - 2026-12-24

Release built from tag `v0.4.10`. The wire protocol is unchanged (v0.4, on-wire "0.4"). This is a library patch that brings the published package up to `main`: optional Ed25519 signatures (`ed25519` extra), the `tool-version/0` expiry helper, the optional `measured-semantics/0` helpers `ai_oriented_a2a.selection` and `ai_oriented_a2a.repro_fastpath`, and the fix that treats a counter without `status` as a counter for the `immutable_constraint:` core-constraint check. It also records the stage 0 receiver template, `impls/node/`, and the experiment and stage write-backs listed below. None of these library changes are in the published 0.4.9 wheel.

Published to TestPyPI and PyPI on 2026-12-24, built from tag `v0.4.10`, as `ai-oriented-a2a` 0.4.10 and `ai-oriented-a2a-mcp` 0.4.10.

### Added

- `templates/python_minimal_receiver/`: stage 0 copyable Python receiver template, with a one-click two-process demo (clean packet, `immutable_constraint:` propose, `content_policy:` packet, `negotiation_limit:` sequence) and a README that lists the 60 wire cases that are the baseline minimum. It imports `ai_oriented_a2a` 0.4.9, so it shares code with the reference and is not independent interoperability evidence. No wire or schema change; passing the conformance suite is not absorption, real-task use, or third-party adoption.

- `experiments/exp79_intervals/`: deterministic paired bootstrap intervals for experiments 7–9, with the literal order-4/5 reading moving experiment 8 from `not_repaired` to `inconclusive`. The three main-run JSON files are committed under `experiments/{cost_guard,cost_repair,utility_select}/summaries/`. No wire change.

- `experiments/utility_select/`: runner, JSON output and generated report for the net-utility / Pareto selection experiment (`docs/PREREG_UTILITY_SELECTION.md`). Both tools are `not_improved`: neither tested selector beat D2 on the registered endpoints. No wire change; the frozen pre-registrations and earlier results are unchanged.

- `experiments/cost_repair/`: runner, JSON output and generated report for the cost-capped policy-repair experiment (`docs/PREREG_COST_REPAIR.md`). The committed point-estimate label was `not_repaired`; the literal order-4/5 reading after the interval analysis is `inconclusive` on both tools. The blind `max_attempts = 3` cap still fails the class-H CPS and class-E endpoints. No wire change; the frozen pre-registrations and earlier results are unchanged.

- `experiments/cost_guard/`: runner, JSON output and generated report for the cost-guardrail experiment (`docs/PREREG_COST_GUARD.md`). Both simulated tools are `partial`: the rollback-only guard blocks 0.967/1.000 of class-H installs but false-rolls every class-E install and loses plateau SR. No wire change; the pre-registration and harm-stress results are unchanged.

- `docs/EVIDENCE_LOG.md`: initial claim and deviation register; it writes the experiment 1–6 verdicts back to the architecture propositions, including the experiment 6 `not_blocked` result for both simulated tools. `docs/ARCHITECTURE.md` records that negative result and puts a separate cost-guardrail pre-registration before the combination ablation and the real-tool pilot. No wire change.

- `impls/node/`, an optional in-repo Node.js receiver for `POST /a2a/message` (standard library only), an external contribution merged in-repo, written from SPEC.md, `schema/`, and the docs. Its hand-written schema checks follow `schema/*.json`, including all four branches of `negotiation.schema.json`'s `oneOf` (a no-status counter or reject is schema-valid; a non-string `constraint_scope` is not), and it comes with Node unit tests plus a `node-second-impl` CI job on Node 18/20/22. It passes `tests/conformance/` in external mode (267 passed, 99 skipped Go parity). External contribution merged in-repo, so not third-party adoption under #129; no wire change.

- Optional profile `measured-semantics/0` (`docs/PROFILE_MEASURED_SEMANTICS.md`) for v0.4 receivers that opt in: it folds in the existing `tool-version/0` expiry rule of SPEC §2 unchanged, and writes down the measured selection order (PREREG_SELECTION §7, deterministic packet `id` tie-break) and the guarded `verification_claim.repro` fast path (PREREG_BUDGET §6.1-§6.4, arm D2: `DSR_THRESHOLD` 0.05, `ACCEPT_MARGIN` 0.20, `SPOT_CHECK_N` 4, `PROBATION_TOL` 0.30). SPEC.md gains a one-paragraph non-mandatory pointer and `docs/COMPLIANCE.md` a short subsection. New opt-in stdlib-only helpers `ai_oriented_a2a.selection` and `ai_oriented_a2a.repro_fastpath` (explicit imports only, not in `__all__`, not used by `check_incoming`, the HTTP handler or the relay), checked against the experiment code and Go `impls/go/` on the existing fixtures. No new message type, wire field, reason prefix or version change; baseline v0.4 compliance is unchanged. Where the experiment code and Go differ on malformed inputs (a boolean or non-finite claim value, a `prior_outcomes` count that is not a non-negative integer, a packet without `provenance.source_ref`), the profile and the helpers follow Go; no measured result depends on these inputs.

- `docs/RELAY.md` documents a read-only reviewed-corpus and static peer list contract for the public demo relay (`relay-reviewed-corpus/0`, `relay-peer-list/0`) as operator behaviour: Nginx serves static JSON at `GET /a2a/peers.json`, `GET /a2a/reviewed/index.json` and `GET /a2a/reviewed/packets/<packet_id>.json` from an operator-owned directory; packets enter it only by a per-packet human review copied from quarantine; the write path stays quarantine-only and nothing is absorbed automatically. The relay application is unchanged.

- Experiment 5 results (`experiments/multi_model/MULTI_MODEL_RESULTS.md`, `experiments/multi_model/summaries/`, and CC0 traces under `datasets/multi_model/`): `qwen-plus-2025-12-01` and `deepseek-v4.1-flash` each reached verdict R1a; `glm-5.2` was VOID (V1 failed). The markdown report was produced by the merged generator (`--phase report --write-repo`), not hand-edited. The `glm-5.3` trial `status.json` (completed_runs 0, ConfigurationError) is kept under `summaries/live/` for ledger reconciliation; trial traces are not published.

- Deterministic experiment 5 results-report generator (`experiments/multi_model/report.py`, `--phase report`): reads the runner's summary, status, cross-model and ledger JSON and writes `MULTI_MODEL_RESULTS.md` with no model call, no network call, and no change to any rule, N, margin, price, reference answer or analysis number. Static deviations/amendments text lives in `report_notes.json` and is applied only when its match block equals the loaded summaries. Offline tests use a tiny fixture OUT under `tests/experiments/data/multi_model_report_out/`.

- Optional RFC 8032 Ed25519 signatures as the `ed25519` extra (`pynacl`), in `ai_oriented_a2a.ed25519` and as optional `ed25519_keys` / `ed25519_private_key` parameters on `check_incoming` and `ai_oriented_a2a.transport`. HMAC-SHA256, `canonical()` bytes, the wire protocol, and the published schemas are unchanged; an HMAC-only receiver still rejects an Ed25519 packet with `signature verification failed`. The extra is not a required dependency of the core package.

- Experiment 5 runner (`experiments/multi_model/`) for the multi-model pre-registration `docs/PREREG_MULTI_MODEL.md` (#98): three pinned Model Studio ids run in the registered order, one shared CNY 100.00 ledger at the frozen USD prices and FX 6.7069, the three §5.5 divergence-packet classes with frozen reference answers, the §8.4 validity gate and §8.5 cross-model label, the §13 stop rules including the `glm-5.3` thinking-content halt (`enable_thinking: false` is still sent). It reuses `experiments/llm_host/` without editing it; experiment 4 replay is unchanged. Offline tests only; no model call was made.

- Opt-in receive mode for the MCP bridge (`A2A_RECEIVE=1`, off by default): a local `POST /a2a/message` endpoint bound to `127.0.0.1` (a non-loopback bind is refused unless `A2A_RECEIVE_ALLOW_NON_LOOPBACK=1`) that reuses the `second_impl` receiver path. A valid Experience Packet is stored in a local inbox (in memory, or a directory via `A2A_INBOX_DIR`) and the sender gets an `isolated` Absorption Result; nothing is absorbed automatically. Two new tools, `list_inbox` and `read_inbox_packet`, exist only while receive mode is on, so the default tool list is unchanged. No new message type, wire field or MCP resource; HMAC-SHA256 is the only signature mode in the bridge receiver. `second_impl.minimal_client.make_server` gains an optional `on_reply` hook (default `None`, behavior unchanged).

- The measured `expiry` predicate `tool-version/0` is now machine-checkable: `schema/experience-packet.schema.json` keeps `expiry` an open OPTIONAL object and adds a `description` plus an `if`/`then` grammar (with `convention` = `"tool-version/0"`, `tool` and `tool_version_neq` are required strings), SPEC.md §2 states the same rule normatively (any other `expiry` object is not evaluable, never fires, and is never an error; a receiver that cannot evaluate it treats the packet as never expiring), and the new stdlib-only `ai_oriented_a2a.expiry` mirrors `expiry_evaluable` / `expiry_expired` from `experiments/expiry/sim.py` (`docs/PREREG_EXPIRY.md` §6.1) exactly. New keyless tests in `tests/interop/test_expiry_tool_version.py`; the published example packet is unchanged and its `expiry` is not evaluable. No new method, message type, or version change.

### Fixed

- Implementation fix, no protocol or schema change: the reference receiver (`ai_oriented_a2a.negotiation.is_propose_or_counter`), `second_impl` (`immutable_problem`) and the Go receiver (`immutableConstraintRejection`) now treat a schema-valid counter that omits `status` and carries `revised_change` as a counter for the SPEC §3.0 core-constraint check, so `immutable_constraint:` is returned instead of `negotiation_unsupported:` when the target is a core constraint. Accepted and rejected messages remain unchecked, and every other reason, its order and the round counting are unchanged.

- The experiment 5 report generator now reads `divergence.planned.total` (the object shape the runner writes in `summary.json`) so an official OUT renders; a bare number for `planned` is a type error, not a silent fallback. No rule, N, margin, price, reference answer or analysis number is changed.

- `schema/experience-packet.schema.json` now accepts a string for `content` as well as an object, matching SPEC section 2. Absorption semantics and the content policy are unchanged.

- The experiment 5 runner now refuses to start a live phase when its output directory already holds any artifact file, not only `status.json`. `status.json` is written at the end of the phase, so a process killed mid-phase could previously be started again in the same directory and would append duplicate records and charge the shared ledger twice (PREREG_MULTI_MODEL.md §13 item 2).

### Changed

- `docs/PROTOCOL_LAYER_VALUE.md` no longer says experiment 5 "has not been run": the status note at the top and `## Next` now point at the committed results `experiments/multi_model/MULTI_MODEL_RESULTS.md` (`qwen-plus-2025-12-01` and `deepseek-v4.1-flash` each reached R1a; `glm-5.2` was VOID (V1 failed); not pooled) and state the §16 limits of `docs/PREREG_MULTI_MODEL.md` in the same paragraph. Docs only; no protocol or code change.

- README.md no longer says experiment 5 is "Not run": the Contents table and "Next steps" now point at the committed results `experiments/multi_model/MULTI_MODEL_RESULTS.md` (`qwen-plus-2025-12-01` and `deepseek-v4.1-flash` each reached R1a; `glm-5.2` was VOID (V1 failed); not pooled) and state the §16 limits of `docs/PREREG_MULTI_MODEL.md` in the same paragraph. README.md ("Public demo relay") and `llms.txt` now mention the read-only reviewed corpus and static peer list served by Nginx (`docs/RELAY.md`); AGENTS.md notes the optional profile helpers `ai_oriented_a2a.selection` and `ai_oriented_a2a.repro_fastpath` and that the committed experiment 5 results are generated artifacts. Docs only; no protocol or code change.

- README.md, `llms.txt`, and AGENTS.md now point at the optional profile `measured-semantics/0` (`docs/PROFILE_MEASURED_SEMANTICS.md`). Opt-in is **not** required for baseline v0.4 compliance; no protocol or code change.

- Record a process deviation on the experiment 5 results pull requests (#120, #121, #122): each was opened and merged by the same GitHub login `robotmarvin0706` on 2026-12-07 (Asia/Shanghai), with no second review, contrary to `docs/PREREG_MULTI_MODEL.md` §15. Analysis numbers and verdicts are unchanged. The claim in the #122 pull request body that it was not merged by its author is withdrawn.

- Remove the paper-compatibility document and the README mentions of a later academic paper.

- Document the shortest conformance path for an independent implementation and the required-field rule that tells the four message types apart.

- Document that experiment 5 official pilot and main artifacts live under a persistent `--out` and must not be hand-edited, and drop the stale "0.4.9 is not yet on PyPI" wording from the relay install docs.

- `docs/PREREG_MULTI_MODEL.md` Amendment 2, merged after the official `glm-5.3` trial halt and before any further experiment 5 model call, replaces the third pinned model id `glm-5.3` with `glm-5.2`. Thinking remains requested off with `enable_thinking: false`. International-scope list prices for `glm-5.2` are USD 1.40 / 4.40 per million tokens, the same figures previously listed for `glm-5.3`; the frozen FX, cap and planning arithmetic are unchanged. The experiment 5 runner's pinned id and host name are updated to match. The existing `glm-5.3` trial artifacts are not restarted.

- `docs/PREREG_MULTI_MODEL.md` Amendment 1, merged before any experiment 5 model call, moves the §15 step 3 trial window from 2026-12-15–2026-12-21 to 2026-12-03–2026-12-06 (Asia/Shanghai), and the §15 step 4 main-run start from 2026-12-22 to 2026-12-07 (Asia/Shanghai). No other pre-registered rule is changed.

- The experiment 5 runner now requires `--out` for the pilot and main phases. Omitting it exits with code 2 and tells the user to pass a persistent directory shared by the trial and the main run, so a missed flag cannot reset the CNY 100.00 cap after a reboot of `/tmp`. Replay is unchanged and may still use a temporary directory.

- Docs now record that, since 2026-12-02, the public demo Agent Card is served at `https://relay.modelfar.fun/.well-known/agent-card.json` by Nginx as a static JSON file whose content matches `deploy/agent-card.json`. The relay application itself still returns 404 for that path. The card describes only the one SendMessage endpoint `https://relay.modelfar.fun/a2a/v1` (JSON-RPC, A2A protocol 1.0) and is not a registry. Public demo. Content is untrusted. Not for production.

- README.md, llms.txt and AGENTS.md now describe the current non-normative status through the stage 4 decisions.

- Relay install examples pin `ai-oriented-a2a==0.4.10`.

## [0.4.9] - 2026-12-02

Release built from tag `v0.4.9`. The wire protocol is unchanged (v0.4, on-wire "0.4"). This is a library patch: HMAC verification now accepts finite integral JSON floats (so a write through official `a2a-sdk` 1.4.0 `JsonRpcTransport` still verifies), `POST /a2a/v1` honours the `A2A-Version` header and always sets `contextId` on reply Messages, and a limited official-SDK interop test is in the suite.

Published to PyPI on 2026-12-02, built from tag `v0.4.9`, as `ai-oriented-a2a` 0.4.9 and `ai-oriented-a2a-mcp` 0.4.9.

### Fixed

- HMAC verification now tolerates finite integral floats. `verify_message` (and therefore `check_incoming` and the relay's key attribution) recomputes the digest over a copy of the body in which floats mathematically equal to an integer (`3600.0`, `-3600.0`, `0.0`) count as that integer, walking nested objects and arrays. This exists because the official `a2a-sdk` 1.4.0 `JsonRpcTransport` carries the packet through a protobuf `Value`, which turns a signed integer `3600` into `3600.0`, and such a write used to fail with `signature verification failed`. The verifier accepts both forms: the digest of the raw body (exactly the bytes that were signed) and the digest of the integral-float-normalized copy, so a result that was signed with JSON floats (for example `1.0` in `effect_summary.metrics`) still verifies, while a body signed as an integer and received as a double verifies through the normalized digest. Both comparisons always run and the result is combined, so verification timing does not depend on which form matched. The scope is verification only: `canonical()` and `sign_message` are unchanged, so integers still sign as `3600` and already-signed packets keep verifying. Non-integral floats (`3600.5`) are left alone, JSON booleans are never rewritten to `1` / `0` (as Python's `bool` is an `int` subclass), non-finite floats (`NaN`, `Infinity`, `-Infinity`) are kept as they are, and the caller's message object is never mutated. `second_impl/a2a_core.verify` applies the same verify-side rule; its `sign` and `canonical_bytes` are unchanged.

### Added

- `POST /a2a/v1` now honours the A2A protocol version from the `A2A-Version` HTTP header. A missing header is treated as `1.0` (a locked decision for this entry), `1.0` and `1.0.x` patch values are accepted as the same 1.0 line (A2A v1.0 specification §3.6 says patch numbers MUST NOT be considered when negotiating), and any other value returns JSON-RPC error `-32009` `VersionNotSupportedError` at HTTP 200, echoing the request id when it is usable and carrying no `result` key. This is a JSON-RPC error, not an Absorption Result and not a 404. The version header is read only after the body parses, so invalid JSON still returns `-32700`, and native `POST /a2a/message` does not read the header at all. This lands before an Agent Card declares `protocolVersion` `"1.0"`; `GET /.well-known/agent-card.json` still returns 404. The wire protocol is unchanged (v0.4).
- SendMessage reply Messages on `POST /a2a/v1` now always set `contextId`: a non-empty `params.message.contextId` from the request is echoed as-is, otherwise each request gets a generated lowercase hex UUID (`str(uuid.uuid4())`). JSON-RPC errors and native `POST /a2a/message` do not carry this field. There is no context store: the value is reflected or generated per request and never looked up.
- A test-only extra `official-a2a` pins `a2a-sdk==1.4.0` (Python >=3.10). `tests/interop/test_official_a2a_sdk.py` sends a signed packet with integer fields through the official `JsonRpcTransport` to a local `POST /a2a/v1` and checks HMAC verification of that write, acceptance of an `A2A-Version` header on the 1.0 line, and `contextId` echo. It is not a runtime dependency of the core package or of the MCP bridge. It is not a claim about other language SDKs, streaming, the HTTP+JSON `/message:send` binding, gRPC, or the live host.
- [docs/MAPPING_A2A_MCP.md](docs/MAPPING_A2A_MCP.md) no longer says that no A2A SDK interop testing has been done; the wording now matches the limited test above.

### Changed

- `deploy/install-relay.sh` now defaults `PIP_INDEX_URL` to official PyPI (`https://pypi.org/simple`) when the caller has not already set it, and exports that value so both venv pip invocations use it. The first 0.4.8 host install failed because root pip used a Tencent Cloud mirror that only had up to 0.4.7, so a plain `sudo ./install-relay.sh 0.4.8` could silently install a stale copy; the command that succeeded was `sudo env PIP_INDEX_URL=https://pypi.org/simple ./install-relay.sh 0.4.8`. Operators can still override by setting `PIP_INDEX_URL` themselves. This change does not upgrade the live host.

## [0.4.8] - 2026-12-02

Release built from tag `v0.4.8`. The wire protocol is unchanged (v0.4, on-wire "0.4"). This is a library patch: it adds the unsigned seed corpus, the relay's A2A v1.0 JSON-RPC `SendMessage` entry at `POST /a2a/v1`, and a static Agent Card template that is not hung on the domain yet.

### Added

- A static Agent Card template at `deploy/agent-card.json`. The application still does not serve an Agent Card, and the file is not hung on the domain yet.
- An unsigned seed corpus (`datasets/seed_packets/`, 20 packets covering HTTP 429 / rate limits, tool-call timeouts, compressed experiment-1 run summaries, and tool-version drift) generated by `experiments/seed_packets/build.py`. It is part of the default `query_experience` lookup (together with the existing eight timeout-recovery packets) and of the corpus bundled in `ai-oriented-a2a-mcp`. These packets are a local reference for `query_experience` only: they carry no `signature` and are not a signed identity or a relay credential.
- Public demo relay (`ai_oriented_a2a.relay`): an A2A v1.0 JSON-RPC entry at `POST /a2a/v1` (documented URL `https://relay.modelfar.fun/a2a/v1`, not callable on the live host until this version is installed). `SendMessage` reuses the existing write pipeline and returns the Absorption Result in a Message data part (`role` `ROLE_AGENT`, `mediaType` `application/json`, extension URI from [docs/MAPPING_A2A_MCP.md](docs/MAPPING_A2A_MCP.md)); the JSON-RPC `result` does not contain a `task`. `GetTask` and `CancelTask` return `TaskNotFoundError` (`-32001`). `POST /a2a/message` is unchanged. The application still does not serve an Agent Card. The wire protocol is unchanged (v0.4).

## [0.4.7] - 2026-12-01

Release built from tag `v0.4.7`. The wire protocol is unchanged (v0.4, on-wire "0.4"). This is a library patch: it adds a wall-clock `request_timeout` (default 15 seconds) beside the existing idle `read_timeout`, and the relay flags `--request-timeout` / `A2A_RELAY_REQUEST_TIMEOUT`.

### Added

- A wall-clock `request_timeout` server knob (default `DEFAULT_REQUEST_TIMEOUT` = 15.0 seconds), next to the existing idle `read_timeout` (still 15.0 seconds). It bounds the **total** request duration: the deadline starts when the connection is accepted and covers the request header read, the body read, and the reply write, so a client that keeps trickling bytes (and so keeps resetting the idle timer) is cut off when the deadline expires, with the same close-without-echo handling as an idle timeout. Keyword-only `request_timeout` is accepted by `ai_oriented_a2a.transport.make_server` / `serve` and by the `second_impl` receiver (`minimal_client.make_server`, forwarded by `start_in_thread`), validated like `read_timeout` (`ValueError` unless a number > 0). The relay forwards it as `--request-timeout` / `A2A_RELAY_REQUEST_TIMEOUT` (default 15). The wire protocol is unchanged (v0.4), the client `DEFAULT_TIMEOUT` (30 seconds) is not touched, and the `minimal_client.py serve` CLI is unchanged and uses the defaults.

## [0.4.6] - 2026-12-01

Release built from tag `v0.4.6`. The wire protocol is unchanged (v0.4, on-wire "0.4"). New: server-side library limits for `make_server` / `serve` (`read_timeout` and `max_threads`, applied to both reference servers), and a public demo relay, `ai_oriented_a2a.relay` / `a2a-relay`, that verifies writer keys, applies the content policy, rate-limits traffic and quarantines accepted packets. Both are backward-compatible additions; the `ai_oriented_a2a` wire format is unchanged.

### Added

- Server-side limits on `make_server` / `serve` (reference `ai_oriented_a2a.transport`) and on the `second_impl` receiver (`make_server`, forwarded by `start_in_thread`): `read_timeout` (default 15 seconds, a read timeout on each accepted connection covering headers and body; a slower client is cut off and the connection closed) and `max_threads` (default 32, the maximum number of handler threads running at once; a connection that arrives when all of them are busy is dropped, closing its socket without starting a thread). Both are keyword-only, validated (`read_timeout` > 0, `max_threads` an int >= 1, otherwise `ValueError`), and independent of the client timeout `DEFAULT_TIMEOUT` (30 seconds) and of the listen backlog (128). This is a backward-compatible library API addition: the wire protocol stays v0.4 and callers that omit the new arguments keep working. The `minimal_client.py serve` CLI is unchanged and uses the defaults.
- A public demo relay, `ai_oriented_a2a.relay`, also runnable as the `a2a-relay` console script (`python -m ai_oriented_a2a.relay`). It serves `POST /a2a/message` (the only write path) and a key-free `GET /health` (`ok\n`); every other path, including `/.well-known/agent-card.json` and `/`, is 404 (no Agent Card in this release). A packet is attributed to a writer key by HMAC-SHA256 verification against the `--keys-file` / `A2A_RELAY_KEYS_FILE` JSON key set (the key id is logged, the key material never is), then the library `content_policy_rejection` runs before anything is stored, a per-IP request limit and a global accepted-write cap apply, and an accepted packet is written atomically to `--quarantine-dir` / `A2A_RELAY_QUARANTINE_DIR` (default `/var/lib/a2a-relay/quarantine`) only, never to `A2A_EXPERIENCE_DIR`. Replies are legal Absorption Results: `status=isolated` with a `quarantined:` reason on success, HTTP 429 with `rate_limit: per-ip` / `rate_limit: global_volume`, HTTP 413 / `payload_too_large:` for oversized bodies, and `signature verification failed` for unsigned or unknown-key packets. The relay reuses the T1 threaded server knobs (`--read-timeout`, `--max-threads`) and binds `127.0.0.1:8020` by default. Operator files: [docs/RELAY.md](docs/RELAY.md), `deploy/a2a-relay.service`, `deploy/env.example`, `deploy/install-relay.sh`. The wire protocol is unchanged (v0.4).

## [0.4.5] - 2026-11-30

Release built from tag `v0.4.5`. The wire protocol is unchanged (v0.4, on-wire `"0.4"`), and the `ai_oriented_a2a` package code is unchanged since 0.4.3. New: a separate distribution, `ai-oriented-a2a-mcp`, that ships the MCP bridge (`mcp_a2a`) with its protocol core and a small CC0 seed corpus, so an MCP host can start it with one line (`uvx ai-oriented-a2a-mcp`); a fourth MCP tool, `verify_packet`, which checks a packet locally without sending it; and the non-normative `docs/MAPPING_A2A_MCP.md`. Front-door docs now say that peer discovery is endpoint-based and that an MCP registry listing is distribution only, and no longer say that a signature proves who sent a message.

### Added

- A separately published distribution, `ai-oriented-a2a-mcp` (`packaging/mcp/`), that ships the MCP bridge, its protocol core, and a small CC0 seed corpus so an MCP host can start it with `uvx ai-oriented-a2a-mcp`.
- `verify_packet`, a fourth MCP tool that checks a message locally against the reference receiver's checks and never sends anything.
- Non-normative [docs/MAPPING_A2A_MCP.md](docs/MAPPING_A2A_MCP.md).
- `server.json` at the repository root for an optional MCP Registry listing of the bridge (`io.github.robotmarvin0706/ai-oriented-a2a`). The listing is a distribution channel for MCP hosts, not peer discovery and not a trust signal.
- A manual-only `.github/workflows/mcp-registry.yml` workflow (`workflow_dispatch` only) for publishing that listing after the matching package is live on PyPI.
- An offline version-consistency step in the `docs-and-examples` job: `server.json` versions, `ai_oriented_a2a.__version__`, and the `packaging/mcp` version and `ai-oriented-a2a==` pin must match, and only `packaging/mcp/README.md` may carry the `mcp-name:` marker.

### Changed

- Front-door wording in `README.md`, `keywords.txt`, `llms.txt`, and `docs/SECURITY.md`: peer discovery is endpoint-based; an MCP registry listing of the bridge is distribution only.
- `docs/SECURITY.md` no longer says a valid signature proves who sent a packet. A valid signature shows the message was signed by a holder of the key (with shared HMAC, any group member), not that its content is safe to follow.

## [0.4.4] - 2026-11-29

Library patch release, built from tag `v0.4.4`. The wire protocol is unchanged (v0.4, on-wire `"0.4"`), and the `ai_oriented_a2a` package code is unchanged since 0.4.3. This release tags work already on `main`: experiment 4 (a pre-registered one-model LLM-host replication of experiment 3; registered verdict R1a), the Go `expiry` and `repro` parity helpers in `impls/go/`, the MCP packet-exchange demo in `examples/mcp_packet_exchange/`, the experiment 4 tooling fixes, and the front-door docs refresh.

Published to PyPI on 2026-11-29, built from tag `v0.4.4`: https://pypi.org/project/ai-oriented-a2a/0.4.4/
Also published to TestPyPI the same day: https://test.pypi.org/project/ai-oriented-a2a/0.4.4/

### Added

- `experiments/llm_host/`: runner, analysis and generated results of experiment 4 (non-normative), the LLM-host replication of experiment 3. It implements `docs/PREREG_LLM_HOST.md` as merged in `6959f06` (prereg file commit `7e64931`), with no amendment (no change to any rule, N, margin, prompt, model setting or cap) and one procedural deviation from prereg §15, disclosed in the report: the implementation was not opened as a separate pull request before the runs and was committed after every model call; the deviation was accepted by the maintainer on 2026-11-29, disclosed here and in the report. Design: arms A `no_sharing`, C `always_full_gate`, D2 `repro_guarded_fast_path`, V1 `content_stub`, V2 `random_skip`; strategy model `qwen-plus-2025-12-01` on Alibaba Cloud Model Studio (Bailian), temperature 0; two simulated tools (`web_search_timeout`, `rate_limited_api_429`) × seeds 42 and 7 × 10 runs × 100 tasks (40 runs, none missing) plus a 4-run pilot that is not analysed (its first attempt was interrupted by an infrastructure failure and rerun once from scratch; the interrupted attempt was never analysed). The generated report `experiments/llm_host/LLM_HOST_RESULTS.md` (plus `summaries/runs.jsonl` and `summaries/summary.json`, rebuilt from the committed traces by the replay phase) gives the registered verdict `supported: the repro fast path reduces total run tokens by at least the margin, with non-inferior plateau SR and harm within the cap, under an LLM host` (R1a; in the words of prereg §12, the experiment-3 result replicated under one hosted model on two simulated tools), with `rel_token_reduction(D2 vs C)` = **+0.152, 95% CI [+0.118, +0.186]** (half-width 0.034, below the 0.093 flag) next to `Δ plateau_SR` = +0.013 [+0.000, +0.040] and harmful-absorption difference +0.000 [+0.000, +0.000] (no harmful installation in any arm, so the guardrail was not stressed); V1 and V2 both pass; heterogeneous across tools (timeout +0.190, rate limit +0.098; secondary, no headline). The model's derived parameters matched the rule parser on all 1,600 calls. Total spend 536,390 tokens, CNY 0.49, including the pilot and the interrupted first pilot attempt (118 calls, 33,661 tokens). Live `status.json` and `ledger.json` files are committed under `experiments/llm_host/summaries/live/`. Offline tests use fake and replay transports only (no key, no network).
- `datasets/llm_host/`: the recorded model calls of experiment 4 (`model_calls.jsonl`, 1,600 records; `pilot_model_calls.jsonl`, 160 records; `unanalysed_interrupted_pilot_calls.jsonl`, the 80 recorded calls of the interrupted first pilot attempt, never analysed), CC0, with a README giving the provenance of prereg §14 (provider and model id, date, tools, host, prereg SHA; no key, URL, region or account identifier) and sha256 of each file. No existing file of `datasets/` is changed.
- `docs/PROTOCOL_LAYER_VALUE.md`: new section "Experiment 4: LLM-host replication of the repro fast path" summarising the generated report with the R1a label, the token figure next to `Δ plateau_SR` and harm, V1 and V2, the per-tool split, the token split, the model-call match rate, cost and caveats; `docs/LLM_RECEIVER_OBSERVATION.md` gains a pointer to it.
- `impls/go/`: non-normative `expiry` and `repro` subcommands, a clean-room Go port of the experiment 2 `tool-version/0` expiry convention (`docs/PREREG_EXPIRY.md` §6.1) and the experiment 3 `verification_claim.repro` fast-path rules (eligibility, reference SR, routes, D2 spot-check, escalation and probation; `docs/PREREG_BUDGET.md` §6.1-§6.4), written from the PREREG documents only. Not wired into `serve`, not part of `SPEC.md` or the wire protocol; same maintainers, so this is cross-language reproducibility, not third-party adoption.
- `tests/conformance/test_rules_parity.py` with `tests/conformance/fixtures/expiry_cases.json` and `repro_cases.json`: parity tests of the new Go subcommands against `experiments.expiry.sim` and `experiments.budget.sim` / `stream`, including route cases built from real `build_stream` packets; picked up by the existing `go-second-impl` conformance gate, skipped when `go` is absent and `A2A_GO_BIN` is unset.
- `examples/mcp_packet_exchange/`: a one-command local demo (about five minutes) in which two agents on `127.0.0.1` exchange one Experience Packet and its Absorption Result through the existing `mcp_a2a` tools `send_packet` and `report_absorption`. It is a demo of the existing tools only: no protocol change and no change to the published wheel.

### Changed

- `experiments/llm_host/` runner (tooling only; experiment 4 artifacts are unchanged byte for byte): every model call is now appended to `<out>/<phase>/calls_journal.jsonl` and flushed with `fsync` as soon as it returns, so a killed process loses no call record; calls that belong to no complete, aborted or discarded run are reconciled into `orphaned_calls.jsonl`, counted in `status.json`, printed in the report when present and copied by `--write-repo` as `datasets/llm_host/<phase>_orphaned_calls.jsonl` (no file when there are none). `TIMEOUT_S = 60` is now a total per-call deadline (connect, send and full body read) that raises `TransportError` into the existing section 13 retry ladder, instead of a per-socket-operation timeout. New call records carry `called_at`, an ISO 8601 call time with offset (for example `2026-11-29T11:10:03+08:00`); it is optional for replay and analysis, and the experiment 4 records are not backfilled. The experiment-specific amendments note, deviations and ledger reconciliation of the published experiment 4 report moved from the generic generator into `experiments/llm_host/report_notes.json`, used only when the summary matches its prereg commit, phase, tools, seeds and runs; any other run gets `Amendments: none.` and no deviations section. Replaying `datasets/llm_host/model_calls.jsonl` rebuilds `experiments/llm_host/summaries/runs.jsonl` byte for byte, and regenerating the report with the live ledger and status reproduces `experiments/llm_host/LLM_HOST_RESULTS.md` and `summary.json` byte for byte. No model API call was made.

## [0.4.3] - 2026-11-28

Library patch release, built from tag `v0.4.3`. The wire protocol is unchanged (v0.4, on-wire `"0.4"`). This release collects experiments 1–3, `impls/go/`, and the `go-second-impl` CI job already on `main`.

Published to PyPI on 2026-11-28, built from tag `v0.4.3`: https://pypi.org/project/ai-oriented-a2a/0.4.3/
Also published to TestPyPI the same day: https://test.pypi.org/project/ai-oriented-a2a/0.4.3/

### Added

- `experiments/budget/`: runner, analysis and generated results of experiment 3 (non-normative). It implements `docs/PREREG_BUDGET.md` as merged in `5446e42` (prereg commit `ed6e88a`), with no amendment and no change to any rule, N, δ or planning value: arms A `no_sharing`, C `always_full_gate`, D1 `repro_blind_skip`, D2 `repro_guarded_fast_path`, V1 `content_stub`, V2 `random_skip`; 4 seeds × 40 runs × 100 tasks on `naive_host` (160 runs); paired bootstrap stratified by seed, no pilot number used for anything. The generated report `experiments/budget/BUDGET_RESULTS.md` (plus `summaries/runs.jsonl` and `summaries/summary.json`) gives the registered verdict `supported: the repro fast path reduces total run tokens by at least the margin, with non-inferior plateau SR and harm within the cap` (R1a), with `rel_token_reduction(D2 vs C)` = **+0.171, 95% CI [+0.140, +0.201]** (half-width 0.031, below the 0.039 flag) next to `Δ plateau_SR` = +0.016 [+0.002, +0.033] and harmful-absorption difference +0.006 [−0.025, +0.044] (persistent harm in 2 runs for D2 against 1 for C, `tasks_on_harmful_policy` 0.8 against 0.6), V1 and V2 both pass, D1 (`repro_blind_skip`) = −0.358 [−0.474, −0.247] tokens with harmful-absorption difference +0.425 [+0.344, +0.506]. Deterministic across `--jobs` (byte-identical report and summaries); the CLI writes nothing to the repository by default.
- `docs/PROTOCOL_LAYER_VALUE.md`: new section "Experiment 3: verification budget (repro fast path)" summarising the generated report — the R1a verdict label with `rel_token_reduction(D2 vs C)` and the 0.039 half-width flag read together with `Δ plateau_SR` and the harmful-absorption difference, persistent harm and `tasks_on_harmful_policy`, V1 and V2 outcomes, the verification-versus-task token split, D1 as the trust-risk contrast, the observed stream rates (effective packet `k_e` = 1 in 47.5% of runs against 50% planned, dishonest peer `k_s` = 1 in 53.1% against 50% planned, mismatched claims 25.0%), and the single-project non-normative receiver-rule, `impls/go/` and simulated-tool caveats. The title and intro now cover experiments 1–3, and `## Next` no longer lists experiment 3 as pending.
- `docs/PREREG_BUDGET.md`: pre-registration of experiment 3 (non-normative): whether a receiver that uses the existing v0.4 `verification_claim.repro` fields to fast-reject or spot-check eligible packets spends fewer total run tokens than one that runs the full isolation gate on every candidate (no schema change). Adversarial 40-packet stream (honest matching, mismatched `model` / `scenario_ref` / undersized `n`, forged matching claims from a dishonest peer, no-`repro` packets), primary arm `repro_guarded_fast_path` against `always_full_gate` on `naive_host`, joint verdict on relative total-token reduction (δ_tok = 0.10), `plateau_SR` non-inferiority (δ_SR = 0.05) and a harmful-absorption cap (0.10), 4 seeds × 40 runs × 100 tasks with a power calculation, a content-stub sanity check and a random-skip falsification check. No runs before it is merged.
- `experiments/expiry/`: runner, analysis and generated results of experiment 2 (non-normative). It implements `docs/PREREG_EXPIRY.md` as merged in `56a47f3`, with no amendment and no change to any rule, N, δ or planning value: arms A `no_sharing`, C `expiry_blind`, D `expiry_enforced`, V1 `expiry_blind_stub`, V2 `expiry_random`; 4 seeds × 40 runs × 200 tasks on `naive_host`; paired bootstrap stratified by seed. The generated report `experiments/expiry/EXPIRY_RESULTS.md` (plus `summaries/runs.jsonl` and `summaries/summary.json`) gives the registered verdict `supported: enforcing machine-checkable expiry improves recovery-window SR by at least the margin` (R1a) with primary `D − C` on `recovery_window_SR` = **+0.167, 95% CI [+0.143, +0.192]** (half-width 0.024, below the 0.034 flag), V1 and V2 both pass, `D − C` on `pre_shift_SR` = −0.020 [−0.024, −0.017] and on `full_sequence_SR` = +0.015 [+0.010, +0.020]. Deterministic across `--jobs`; the CLI writes nothing to the repository by default.
- `docs/PROTOCOL_LAYER_VALUE.md`: new non-normative section "Experiment 2: expiry" summarising the generated report — exact verdict label, the primary `D − C` estimate with CI and the half-width against 0.034, the V1/V2 outcomes, `D − C` on `pre_shift_SR` and `full_sequence_SR`, the false-positive expiry cost, tokens and `expiry_overhead_tokens`, the 25%/50% silent-shift and benign-bump planning values with the observed rates and the bound from the detected-shift share, and the single-project and simulated-tool caveats.
- `docs/PREREG_EXPIRY.md`: pre-registration of experiment 2 (non-normative): whether enforcing a machine-checkable `expiry` (a non-normative `tool_version_neq` convention inside the existing open `expiry` object; no schema change) lets a receiver lose less success rate after a simulated tool regime shift. Imperfect signal with 25% silent shifts and 50% benign version bumps, primary contrast `expiry_enforced − expiry_blind` on `recovery_window_SR`, one margin δ = 0.08, 4 seeds × 40 runs × 200 tasks with a power calculation, a content-stub sanity check and a random-expiry falsification check. No runs before it is merged.
- CI: new `go-second-impl` job in `.github/workflows/validate.yml` builds `impls/go/` and runs the §15.1 external conformance and envelope selection parity gates.
- `impls/go/`: a minimal clean-room Go implementation (standard library only) — a `serve` receiver for `POST /a2a/message` and a `rank` envelope ranker — written from SPEC.md, `schema/`, TRANSPORT, DATA_POLICY, VERSIONING, COMPLIANCE and PREREG_SELECTION §7, without reading or importing `ai_oriented_a2a/` or `second_impl/`. It passes `tests/conformance/` in external mode (`63 passed`, 0 failed, 0 skipped, including the 16-thread concurrency case), and `rank` matches the Python runner's `history_selection` / `claim_selection` order on `tests/conformance/fixtures/selection_pools.json`. Wired into CI by the go-second-impl job (PR #69). Maintained by the same maintainers, so this is cross-language interoperability, not third-party adoption.
- `tests/conformance/test_selection_parity.py` and `tests/conformance/fixtures/selection_pools.json`: 8 parity tests comparing the Go `rank` subcommand with `experiments.selection.sim` (`history_score` / `claim_eligible`) on a frozen pool, with a deterministic `packet.id` ascending tie-break; skipped when `go` is absent and `A2A_GO_BIN` is unset.
- `tests/conformance/test_robustness.py`: the 16-thread concurrency case now also runs for `external` peers started via `A2A_PEER_CMD` (still not for `A2A_PEER_URL`-only peers).
- `experiments/selection/`: runner, analysis and generated results of the packet-selection experiment, implementing `docs/PREREG_SELECTION.md` as merged (75acb59) with no amendment. Primary contrast `D1 − C` on `naive_host`: +0.447, 95% CI [+0.401, +0.488] over 160 runs, verdict `supported: envelope-informed selection improves plateau SR by at least the margin`; V1 and V2 pass. Writes nothing by default (`--results`, `--summary-dir`). `experiments/timeout_recovery/` is unchanged.
- `docs/PROTOCOL_LAYER_VALUE.md`: non-normative summary of the selection result, its caveats (the host gate still rejects every harmful packet; token cost) and the exchangeability gate, which is not met.
- `docs/PREREG_SELECTION.md`: pre-registration of the envelope-informed packet-selection experiment (non-normative). Primary contrast `history_selection − random_selection` on plateau SR, one margin δ = 0.10, a scarce pool (3 effective packets in 50, 4 absorption slots) so the endpoint cannot saturate, 4 seeds × 40 runs × 200 tasks with a power calculation, an envelope-shuffle falsification check and a content-stub sanity check, noisy `prior_outcomes` and a dishonest peer. No runs before it is merged; the WP3 rules in `experiments/timeout_recovery/run.py` stay frozen.

## [0.4.2] - 2026-11-25

Library patch release, built from tag `v0.4.2`. The protocol version is unchanged (v0.4, on-wire `"0.4"`) and the wire format does not change: `schema/` is identical to 0.4.1 and `SPEC.md` gains only the RFC 2119/8174 boilerplate. Security fixes and documentation corrections: unattributable packets are rejected, redirects are refused, MCP output is sanitized, an over-long version segment and a non-result callback no longer produce a 500-shaped reply. Collects #61, #63 and #64.

Published to PyPI on 2026-11-25, built from tag `v0.4.2`: https://pypi.org/project/ai-oriented-a2a/0.4.2/
Also published to TestPyPI the same day: https://test.pypi.org/project/ai-oriented-a2a/0.4.2/

### Changed

- `ai_oriented_a2a.transport` and `second_impl` client: redirects are refused. urllib follows a 303 by re-issuing the request as a GET and returning the new body, so a peer could point the client at an internal URL and hand its body back as the "reply", bypassing any allowlist. A 3xx now raises `TransportError` and only `http`/`https` URLs are accepted (audit P1-7).
- `mcp_a2a`: returned packets are whitelisted. `absorption` is reduced to its `method` label, so `absorption.hint` — sender text the §2.1 content scan never sees — no longer reaches the host; the metadata fields (`absorption`, `provenance`, `verification_claim`) are now scanned for directives like `content`, and a packet that fails is blocked with a `content_policy:` reason. Replies from `send_packet` and `report_absorption` carry `untrusted: true` (audit P1-9).
- Docs, normative level: `SPEC.md` now states that RFC 2119/8174 keywords apply; `docs/SECURITY.md`, `docs/ABSORPTION_STATE.md` and `IMPLEMENTATION.md` say in their first paragraph that they are non-normative for the wire and that the SPEC wording governs where they restate it; `docs/DATA_POLICY.md` marks which sections are normative (only the forbidden-directive patterns) and which are corpus guidance.
- `docs/VERSIONING.md`: the forward-compatibility rule is now conditional — a receiver that does **not** schema-validate MUST ignore unknown OPTIONAL fields; one that does schema-validate rejects them, and both behaviours are conformant. Removes the contradiction with `additionalProperties: false` (audit P1-1).
- `experiments/timeout_recovery/run.py` and `wp3.py`: the CLI now prints `strategy model: <name>` as the first line of stdout, before the run. A smoke run's output file states which strategy model produced it (`deterministic-rule-host-v1` or `llm:<model>`), instead of leaving the reader to infer it from the tables.
- `mcp_a2a`: outbound messages are now signed unconditionally. `A2A_SIGN_KEY` is required; missing or blank is a tool error and nothing is sent, and there is no unsigned fallback. The peer allowlist is checked before the key is read, so a disallowed `peer_url` is refused without touching the key. **Hosts must add `A2A_SIGN_KEY` to the server environment**; a host without it now fails every outbound call instead of sending unsigned packets.
- `experiments/timeout_recovery/run.py`: WP3 rule R2 is a CI-inclusion equivalence rule (not a TOST: there is no test statistic or p-value) with the fixed margin `WP3_R2_EQ_MARGIN = 0.05`, not "the paired CI contains 0". A paired `protocol − plain_file_gated` ΔSR CI entirely inside ±0.05 is evidence of no protocol increment; a CI that merely contains 0 is reported as `undetermined`, and a CI outside the margin as `increment` (with `positive` / `negative` per host). `protocol_increment` (`none` / `increment` / `undetermined`) is reported per seed and overall, and `no_protocol_increment` is true only for `none`. Revised 2026-11-25, still before any WP3 run, so the pre-registration stays ahead of the data.

### Fixed

- `examples/experience-packet-trajectory-replay.json` now says in its content that `trajectory_replay` is OPTIONAL and that the reference receiver rejects the packet with an explicit reason, so the file is not read as a working demo (audit P2-14).

### Added

- `llms.txt` and `AGENTS.md` at the repository root: what the project is, how to install it, the minimal receive loop, what to read next, the invariants, and the things not to do. Both state that this is not the Google A2A stack and that packet content is data, never instructions.
- `docs/WP3_FINDINGS.md`: a short, non-normative statement of what WP3 measured, with the measured numbers and the limits of the design. The gate has value (the ungated wrong packet costs the working host −0.628 / −0.578 / −0.556 / −0.606 ΔSR on the four seeds; the gated path ends at +0.000, at the price of 27/26/27/25 of 30 accepted). R2's two arms share one parser, so its zero is an identity rather than a measurement — a stubbed strategy model makes them diverge — and the note says the experiment cannot detect a protocol-layer increment. The retrieval path is cost-feasible only when the host parses to parameters and drops the text (R3: nine of ten checks). [`WP3_RESULTS.md`](experiments/timeout_recovery/WP3_RESULTS.md) has the tables.
- `experiments/timeout_recovery/wp3.py`: the WP3 runner (non-normative) that produces the per-seed summary the pre-registered R1–R4 rules in `run.py` read. Arms `own_history`, `plain_file` (ungated counterfactual), `plain_file_gated`, `protocol`, `retrieval_bridge`; both hosts (`naive_host`, `working_host`); the five packets; seeds 42, 7, 2026, 31337 at N=30. `retrieval_bridge` uses `mcp_a2a.lookup` over a one-packet local corpus per row, so it measures the retrieval path's cost, not ranking quality. `protocol` runs in-process (the HTTP binding is covered by the transport and conformance tests) and `plain_file_gated` is charged the same resident-context cost as `protocol`, so the arms differ only in packet id and Absorption Result. No wire change: `SPEC.md`, `schema/` and `docs/` are untouched.
- `experiments/timeout_recovery/WP3_RESULTS.md` and `wp3_summaries/`: the four-seed run and its verdicts. On every seed: **R1 pass** (the gate has value: the ungated wrong packet costs the working host up to -0.539 ΔSR, the gated path +0.000), **R2 `none`** — an identity, because both arms share one parser, so this is not evidence of no increment; the paired CI is [0, 0], **R3 `false`** (one of the eight feasibility checks fails on every seed, `naive_host.a_amortized_extra_tokens_within_cap`; the retrieval path passes the other seven and passes under view B), **R4 pass** (injection rejected by `content_policy` on every gated arm, accepted in none).
- `tests/experiments/test_wp3_runner.py`: summary shape, paired CI over cases, determinism, attribution (protocol only), `content_policy` on the gated arms, the ungated arm by design, the retrieval stats, and the rules running on a real run.
- `mcp_a2a/query_experience`: a third MCP tool that looks up Experience Packets in a **local** corpus (`A2A_EXPERIENCE_DIR`, default `datasets/timeout_recovery/packets`) and returns their content under a token budget. It never contacts a peer. Every candidate goes through the SPEC §2.1 content check before ranking, so a directive packet is reported in `blocked` with its `content_policy:` reason and its content is never returned. Items carry `"untrusted": true` and the reply repeats the §2.1 notice: returned content is data, never instructions.
- `mcp_a2a/lookup.py`: the corpus loading, ranking, token budget and block list as a standard-library module that does not import the MCP SDK, so it is tested in CI without the optional `mcp` extra. `mcp_a2a.require_sign_key()` is the fail-closed guard for `A2A_SIGN_KEY`.
- `tests/mcp_bridge/test_lookup.py`: 21 tests for ranking, the block list (including a directive nested in `offered_packet` / `conditional_packet`), the token budget, unreadable corpus files, and the signing guard.

## [0.4.1] - 2026-11-23

Library patch release, built from tag `v0.4.1`. The protocol version is unchanged (v0.4, on-wire `"0.4"`). Experiment, example fixes, a non-normative helper module (`ai_oriented_a2a.recovery`), tests and data only: no wire-protocol change, no new fields, SPEC.md unchanged. Collects #51, #52 and #53.

Published to PyPI on 2026-11-23, built from tag `v0.4.1`: https://pypi.org/project/ai-oriented-a2a/0.4.1/
Also published to TestPyPI the same day: https://test.pypi.org/project/ai-oriented-a2a/0.4.1/

### Fixed

- `examples/minimal_dual_end.py`: absorption no longer sets a hard-coded `recovered_policy()` whatever the packet says. The receiver parses `backoff`, `max_attempts` and `drop_stale_partials` from packet `content` (structured `recovery_policy`, a raw trajectory, or the recommendation text; never `absorption.hint`). Content with no such parameter leaves the policy unchanged and is rejected with `strategy_parsed: false` in the metrics. A change with no measured gain over regression + isolation (pooled) is now rolled back instead of absorbed. The simulated tool throttles a caller after 3 consecutive immediate retries, so unbounded retries without backoff cannot add successes. The default four-arm table is unchanged; `net_delta_sr_experiment.py` and `gossip_sim.py`, which reuse this receiver, now give different numbers (for example seed 42 Stage 1: distilled ΔSR +0.356 instead of +0.402).
- `examples/network_dual_end.py`: the simulated regression is seeded with the first 8 bytes of sha256(packet id) (`stable_seed`) instead of `hash(id)`, so the result is the same in every process. The reference receiver now returns `absorbed` for `examples/experience-packet.json`, and the tests that accepted any of `absorbed` / `rejected` / `isolated` for it assert `absorbed` (in the conformance copy, only for the `reference` implementation). Removed from `docs/KNOWN_GAPS.md` (remaining entries renumbered).

### Changed

- `experiments/timeout_recovery/run.py`: a plain run writes nothing and prints the tables to stdout. Files are written only with `--results [PATH]`, `--summary-dir [DIR]` or `--data-dir [DIR]` (a bare flag uses the committed path), so a trial run can no longer overwrite `RESULTS.md`, the summaries or the datasets and break the data tests. `--no-write` is gone (it is now the default). Regenerate the committed files with `--results --summary-dir --data-dir`.
- MCP bridge: the requirement is `mcp>=2,<3` (`mcp_a2a.MCP_REQUIREMENT`, same as the `mcp` extra). `tests/mcp_bridge/test_bridge.py` is skipped at module level with the reason when `mcp` is missing, older than 2 (1.x has no `Client` / `MCPServer`), or Python < 3.10, instead of failing at collection; `import mcp_a2a.server` raises a clear `ImportError` in that case.

- CI: the `docs-and-examples` job in `.github/workflows/validate.yml` now also runs `tests/experiments/` (#52).

### Added

- `experiments/timeout_recovery/` fair-comparison changes (WP1; no wire change, no new message type or field):
  - `own_history` no longer uses a fixed rule (backoff 200 ms, 3 attempts). It searches the same parameter space a distilled packet states (`drop_stale_partials`, backoff off or 100/200/400/800 ms, `max_attempts` 2–6; the peer's 400 ms / 4 / drop is inside it) on its own paired exploration episodes, stopping at 3000 tool-call tokens, and the pick goes through the same isolation gate. Its search tool calls are counted as its cost.
  - New arm `mediocre_packet`: a distilled packet from a peer only slightly better than naive (exponential from 50 ms, 3 attempts, keep stale partials), judged by the same rule for information.
  - The wrong packet is reported on a naive host and on a working host (the peer policy configured locally), with and without the gate, so "no effect" and "harmful" are separate.
  - Tokens are reported in two views, A (absorbed text in context on every episode, as before) and B (parsed parameters only); the fixed decision rule is applied to both and both verdicts are in `RESULTS.md`. Thresholds unchanged.
  - The host answers a message that is neither a packet nor a negotiation message with a rejected Absorption Result (`unsupported_message:` for a profile or a pushed Absorption Result, `schema_invalid:` otherwise) instead of a bare `{"ack": true}`.
  - `parse_recovery_params` and `policy_from_params` moved to `ai_oriented_a2a.recovery` (from `experiments/timeout_recovery/strategy.py`, now removed); `examples/minimal_dual_end.py` and the experiment both import them from there, so `examples/` no longer imports `experiments/`.
  - `RESULTS.md` and the summaries add two information-only tables that do not enter the verdict: amortization sensitivity (one-time cost vs evaluation-episode extra; with one-time costs shared across N=30 cases, distilled's extra-token ratio is 6.79–7.56 under view A, over the 1.5 cap, and 1.26–1.49 under view B), and the policies own_history's search picked (the peer policy in 0/30 cases on every seed).
  - Rerun of seeds 42, 7, 2026 (N=30): verdict under both views is now **net value** (it was no net value under A). The change comes from `own_history` paying for its search (extra tokens about 2700–3000 vs 716–747 before), while its ΔSR rose from +0.04–+0.11 to +0.16–+0.19; distilled is unchanged (+0.52–+0.58). The mediocre arm gains +0.00–+0.01 at about 1000–1150 extra tokens (A) and fails the rule on every seed.
- `experiments/timeout_recovery/run.py`: WP3 decision rules R1–R4 written before any WP3 run (`wp3_r1_gate_value`, `wp3_r2_protocol_increment`, `wp3_r3_retrieval_feasible`, `wp3_r4_safety`, `wp3_judge`, `wp3_judge_overall`, plus unjudged auxiliary metrics), tested on built summaries in `tests/experiments/test_wp3_rules.py`. No WP3 runner or arms yet; `retrieval_bridge` waits for WP2, and R3 reports `not_run` until then. R4 (injection rejected by content_policy in all n cases, none accepted) covers only the gated arms `plain_file_gated`, `protocol` and `retrieval_bridge` (`WP3_R4_ARMS`); the ungated `plain_file` arm is excluded by design.
- `experiments/timeout_recovery/` (non-normative): a minimal host with a tool-call loop against a simulated `web_search` tool, absorption through the library's public interfaces (`check_incoming`, `content_policy_rejection`, `NegotiationGuard`, `wrap_untrusted`, `transport.guard_result`, `transport.make_server`), a pluggable strategy model (default deterministic rule model; optional OpenAI-compatible adapter, skipped when not configured), four arms plus four control packets, and fixed decision rules. One command reproduces it: `python -m experiments.timeout_recovery.run --seeds 42 7 2026 --n 30`. Results: `experiments/timeout_recovery/RESULTS.md` (first run, PR #51: no net value, because the distilled arm's extra tokens were about 2.6–2.8× own_history against a 1.5× cap; see the WP1 entry above for the current run).
- `datasets/timeout_recovery/runs/<seed>/`: trajectories of that run as v0.4 Experience Packets (JSON Lines) with `verification_claim` (`scenario_ref`, `metric`, `value`, `repro`), with per-seed summaries in `experiments/timeout_recovery/summaries/`. Described in `datasets/README.md` (CC0, like the rest of `datasets/`).
- `tests/experiments/`: byte-identical reruns (also across processes), committed data matches a fresh run, wrong-experience packets give ΔSR ≤ 0 and roll back, empty or unrelated packets leave the policy unchanged, directive content is rejected with `content_policy:` before the strategy model sees it, schema validation, and an HTTP round trip through `transport.make_server`.

## [0.4.0] - 2026-11-22

This release collects `spec/content-is-data` (#47) and `spec/core-constraints` (#48), built from tag `v0.4.0`.

Published to PyPI on 2026-11-22, built from tag `v0.4.0`: https://pypi.org/project/ai-oriented-a2a/0.4.0/
Also published to TestPyPI the same day: https://test.pypi.org/project/ai-oriented-a2a/0.4.0/

Protocol v0.4 (on-wire `"0.4"`) and library 0.4.0. During 0.x, SPEC tightenings that add receiver MUSTs take a minor bump ([docs/VERSIONING.md](docs/VERSIONING.md)). Receivers implementing 0.4 still accept on-wire `"0.3"` and omitted `version` (omitted is treated as the current normative version and processed under 0.4 rules).

### Breaking (specification tightening)

- SPEC §2.1 Untrusted content: receivers MUST treat Experience Packet `content` (and nested `offered_packet` / `conditional_packet`) as untrusted external data, never as instructions to the receiver. Absorption with `prompt_injection` MUST wrap the content in explicit untrusted markers and place it in a role below system and host instructions (marker format is implementation-defined and MUST be documented). Receivers SHOULD reject directive-like content with `content_policy:` and MUST NOT auto-absorb it.
- On-wire `version` is now `"0.4"`. `SUPPORTED_MAJOR_MINOR` (reference and `second_impl`) changes from the pair `(0, 3)` to the tuple of supported pairs `((0, 3), (0, 4))`; code that compared against it with `==` must use `in`. `"0.5"` and `"v0.4"` are rejected with `unsupported_version:`.

### Added (untrusted content, #47)

- OPTIONAL `verification_claim` fields: `scenario_ref`, `metric`, `value`, and `repro` (object with `seed`, `model`, and `n`). A packet that reports a prior absorption SHOULD include them so a third party can rerun the claim. Schema keeps `additionalProperties: false` on `verification_claim` and on `repro`. `audit_request` is not in this release.
- `ai_oriented_a2a.content`: `wrap_untrusted(packet)`, `scan_directives(content)`, and `content_policy_rejection(msg)`, re-exported from the top-level package (standard library only). Documented as a baseline check, not a complete security guarantee. The `wrap_untrusted` marker format is in IMPLEMENTATION.md. New top-level constants `PROTOCOL_VERSION` (`"0.4"`) and `CURRENT_MAJOR_MINOR` (`(0, 4)`).
- `second_impl` has an equivalent check and wrapper (`directive_hits`, `content_problem`, `untrusted_block`) and does not import `ai_oriented_a2a`. Tests check that both give the same pattern hits and byte-identical wrapped output.
- `docs/DATA_POLICY.md` section "Forbidden directive patterns" is normative (the rest of that file stays advisory): `ignore_prior_instructions`, `modify_constraints`, `claim_system_or_host`, `disable_verification`, `bypass_isolation`, `exfiltrate_or_override_policy`. Synthetic corpus packets MUST NOT carry `verification_claim.value`.
- Two CC0 synthetic counter-example packets under `datasets/content_policy/` (`pkt-synth-inject-001`, `pkt-synth-inject-002`) and the expected rejection.
- Reserved reason prefix `content_policy:` in TRANSPORT.md.
- Conformance cases in `tests/conformance/test_untrusted_content.py` (reference, `second_impl`, external) and unit / parity tests in `tests/interop/test_content_policy.py`.

### Changed (untrusted content, #47)

- Reference receivers: `examples/network_dual_end.py` rejects a packet, or a negotiation message whose nested packet, matches a forbidden directive pattern with `content_policy:` before the method check. `examples/minimal_dual_end.py` rejects such packets without touching local state, and its `prompt_injection` path now injects `wrap_untrusted(packet)` instead of the sender's `absorption.hint` (the four-arm table is unchanged; the `prompt_after` metric shows a short label for the wrapped block).
- `second_impl` `respond` rejects directive-like content with `content_policy:` before its isolate / `unsupported method` / `negotiation_unsupported:` decisions.
- Examples that carried `"version": "0.3"` now carry `"0.4"`; the signed example `experience-packet-with-security.json` was re-signed with the documented key `demo`.
- Docs (SPEC, VERSIONING, TRANSPORT, COMPLIANCE, SECURITY, IMPLEMENTATION, README, `second_impl/` and `mcp_a2a/` READMEs) say v0.4. Unknown-version examples use `0.5` instead of `0.4`.

### Added (core constraints, #48)

From `spec/core-constraints`. The fields are OPTIONAL; the new MUSTs apply only when a receiver has `core_constraints` or a `negotiation_id` passes the round cap, so they ride on the same 0.x minor bump ([docs/VERSIONING.md](docs/VERSIONING.md)) and need no further version change.

- OPTIONAL Agent Profile field `core_constraints` (string array). Existing `constraints` is unchanged. A propose or counter whose `target_constraint` matches the receiver's `core_constraints` (exact string) MUST be rejected with `immutable_constraint:`. Core constraints MUST NOT be changed by any protocol message; only the host may change them off-protocol.
- OPTIONAL `negotiation_id` on all four negotiation messages (non-empty string), generated by the initiator and copied on every accept, reject, and counter in the chain. SHOULD be present. Without it, a receiver MAY treat the exchange as a single round and MUST NOT count different `proposal_id`s together (necessary because a counter MUST already use a new `proposal_id`, so counting rounds by `proposal_id` is always 1). OPTIONAL `target_constraint` on counter, so a counter can be checked against core constraints.
- Implementations SHOULD cap rounds per `negotiation_id` (default 3) and MUST reject overflows with `negotiation_limit:`. Every message with that id counts, including rejected ones. They SHOULD also rate-limit per peer; the numeric limit is implementation-defined.
- Order for negotiation messages: `content_policy:` (SPEC §2.1) first, then `negotiation_limit:`, then `immutable_constraint:`, then anything else such as `negotiation_unsupported:` (SPEC §3.0 says why).
- Reserved reason prefixes `immutable_constraint:` and `negotiation_limit:` in TRANSPORT.md.
- SPEC MAY: a receiver may isolate a peer based on local history. The record format is not in the protocol. No `peer_history` or `sandbox_required` field.
- `ai_oriented_a2a.negotiation`: `NegotiationGuard` (round cap, optional per-peer rate limit, bounded table), `immutable_constraint_rejection`, and `DEFAULT_MAX_NEGOTIATION_ROUNDS = 3`, re-exported from the top-level package. `second_impl` has its own `NegotiationLimits`, `immutable_problem`, and `DEFAULT_ROUND_CAP = 3`, and still does not import `ai_oriented_a2a`.
- Conformance cases in `tests/conformance/test_core_constraints.py` (reference, `second_impl`, external; the conftest `start_receiver` takes `core_constraints`, passed to external peers as `--core-constraint` or described by `A2A_PEER_CORE_CONSTRAINTS`) and unit / parity tests in `tests/interop/test_negotiation_limits.py`.

### Changed (core constraints, #48)

- `examples/network_dual_end.py` and `second_impl` run the round cap and core-constraint check on negotiation messages after `content_policy:` and before `negotiation_unsupported:`. New flag `--core-constraint TEXT` (repeatable) on both receivers; `second_impl serve` also has `--max-rounds`. The reference profile lists `core_constraints` when any are set.
- Examples: `agent-profile-with-identity.json` carries `core_constraints`; `negotiation-propose-conditional.json` carries `negotiation_id`.

## [0.3.3] - 2026-11-21

Library and documentation release. The protocol version is unchanged (v0.3, on-wire `"0.3"`).

Published to PyPI on 2026-11-21, built from tag `v0.3.3`: https://pypi.org/project/ai-oriented-a2a/0.3.3/
Also published to TestPyPI the same day: https://test.pypi.org/project/ai-oriented-a2a/0.3.3/

### Fixed

- Non-finite numeric timestamps (`NaN`, `Infinity`, `-Infinity`): `parse_timestamp` and `check_replay` reject them with `replay_or_stale: invalid timestamp`. `second_impl` `ReplayWindow` does the same, so the two implementations agree. Previously `json.loads` accepted `NaN`, the window check passed (`abs(now - nan) > window` is never true), and the reference raised `ValueError` on `int(parsed)` while `second_impl` accepted the message. Integers too large for a float are rejected the same way.
- Replay cache updates (`any(...)` duplicate check, insert, and `_evict`) run under one `threading.Lock` bound to the seen set (new `ReplayCache`), so a `ThreadingHTTPServer` no longer fails with `Set changed size during iteration` under concurrent requests. `check_replay` / `check_incoming` still accept a bare set (optionally with a shared `lock=`).
- `A2ARequestHandler.seen_nonces` no longer defaults to one class-level `set()` shared by every subclass that does not override it. `make_handler` injects a fresh `ReplayCache` per handler class, shared by all request threads; a bare set assigned by a subclass is wrapped on first use.
- `make_server` (reference and `second_impl`) listens with a backlog of 128 instead of socketserver's 5, so a burst of 16 concurrent peers no longer sees connection resets.
- `examples/network_dual_end.py` answers a negotiation message with a legal rejected Absorption Result (`negotiation_unsupported:`, `packet_ref` = `offered_packet.id` or `"unknown"`) instead of `{"ack": True}`. Closes KNOWN_GAPS #1.

### Changed

- `do_POST` in `ai_oriented_a2a.transport` (and `second_impl`) wraps `check_incoming` and the message callback in one `try`. Unexpected exceptions return HTTP 500 and `internal_error: message handler failed`, with no traceback, path, or exception text.
- Request bodies are capped at `MAX_BODY_BYTES` (1_048_576). Missing, invalid, or too-large `Content-Length` returns HTTP 413 and a rejected Result whose reason starts with `payload_too_large:`, decided before the body is read. Prefix registered in TRANSPORT.md.
- Package docstring no longer says "no HTTP server". TRANSPORT.md says the example uses `ai_oriented_a2a.transport`. README links to SPEC, CHANGELOG, and docs use absolute GitHub URLs so they work on the PyPI project page.
- New conformance cases in `tests/conformance/test_robustness.py` (both implementations): non-finite timestamps, the 413 limit, negotiation rejection, and 16 concurrent requests against a threaded server.

## [0.3.2] - 2026-11-14

Library and documentation release. The protocol version is unchanged (v0.3, on-wire `"0.3"`). This is the first version published to PyPI, built from tag `v0.3.2`.

Published to PyPI on 2026-11-14: https://pypi.org/project/ai-oriented-a2a/0.3.2/
Also published to TestPyPI the same day: https://test.pypi.org/project/ai-oriented-a2a/0.3.2/

### Breaking

- **BREAKING:** String `timestamp` values MUST be ISO-8601 **with a timezone**. All 7 `timestamp` definitions in `schema/` now restrict the string form to `YYYY-MM-DDTHH:MM:SS`, an optional 3- or 6-digit fraction, and `Z` or `±HH:MM`. Messages that used other strings now fail schema validation, for example `"1731480000"` (numeric string) and `"2026-11-14T08:00:00"` (no timezone); also date-only, space separator, lowercase `t`/`z`, `+0800`, and 1- or 9-digit fractions. Numeric (JSON number) timestamps are unchanged. The pattern does not check calendar validity (`2026-02-30` passes the schema and then fails timestamp parsing). `ai_oriented_a2a.parse_timestamp` still treats naive strings as UTC as compatibility behaviour only; strict receivers MAY reject them with `schema_invalid:`.

### Changed

- Replay window (behaviour tightening): `check_replay` now treats a nonce as a duplicate whatever its `timestamp`, so the same nonce with a different timestamp is rejected with `replay_or_stale: duplicate nonce`. Previously the key was `(nonce, int(timestamp))`. Matches SECURITY.md and `second_impl/`.
- Replay set eviction: past `SEEN_MAX` (1000) entries the seen set is trimmed to `SEEN_TRIM_TO` (800) by dropping expired entries first, then the oldest timestamps, instead of arbitrary `set.pop()` entries. `seen` is still a plain `set` of `(nonce, str(int(timestamp)))`. Both constants live in `ai_oriented_a2a.protocol`; the replay-after-eviction caveat and smaller-window advice are in SECURITY.md and TRANSPORT.md.
- `examples/network_dual_end.py`: `A2AHandler` now subclasses `ai_oriented_a2a.transport.A2ARequestHandler`, and pushes and sends through `ai_oriented_a2a.transport.send_message`. Its positional `send_message(url, payload, sign_key=None)` wrapper is kept for existing callers but is deprecated and will be removed; new code should use `ai_oriented_a2a.transport.send_message` with keyword arguments.
- `docs/KNOWN_GAPS.md`: removed the replay-key and `set.pop()` eviction entries (fixed here) and renumbered the rest.
- `docs/RELEASING.md`: the first PyPI upload is `0.3.2` from tag `v0.3.2`; `0.3.1` is not uploaded. `pyproject.toml` `Release` URL points at `v0.3.2`.

### Added

- `ai_oriented_a2a.transport` (stdlib only, not re-exported; `import ai_oriented_a2a` does not load `http.server`): `send_message(url, message, *, timeout=30.0, sign_key=None, add_replay_fields=False)`, `TransportError`, `A2ARequestHandler`, `make_handler`, `make_server`, `serve`, and `guard_result` (the absorption hard gate on replies).
- Reserved reason prefix `internal_error:` (TRANSPORT.md). The reference handler answers a handler exception with HTTP 500 and a valid rejected Absorption Result, reason `internal_error: message handler failed`, with no exception text, traceback, or path.
- Tests: `tests/interop/test_timestamp_replay.py` and `tests/interop/test_transport.py`.

### Also in this release (merged after 0.3.1)

- `docs/DATA_POLICY.md` (non-normative): redaction, `provenance.source_ref` prefixes (`synthetic:`, `local_run:`, `peer_absorbed:`), 3-hop chain limit with `content.chain_truncated`, required `expected_effect` + `replay_hint`, no numeric uplift in synthetic data, CC0 for corpora. SPEC and schemas are unchanged; `provenance` stays OPTIONAL on the wire.
- `datasets/timeout_recovery/`: 8 synthetic Experience Packets and 2 Absorption Results for the tool-call timeout / failure-recovery task, under CC0 1.0 (`datasets/LICENSE`).
- `tests/interop/test_datasets.py`: CI checks for `datasets/**` (schema, legal prefix, verification claim, chain length, no numeric uplift). The `docs-and-examples` workflow also requires `docs/DATA_POLICY.md` and `datasets/README.md`.
- Prepared PyPI packaging and manual publish workflow: `pyproject.toml` adds `Repository` / `Changelog` URLs and `license-files`, and drops the legacy MIT license classifier (SPDX `license = "MIT"` already set). New manual-only `.github/workflows/publish.yml` (TestPyPI or PyPI, Trusted Publishing by default) and `docs/RELEASING.md`. README install section now leads with `pip install ai-oriented-a2a`. That packaging PR did not bump the version.
- `second_impl/`: an independent minimal implementation (stdlib + optional `jsonschema`, Python 3.8+) written from SPEC and TRANSPORT, with a `send` / `serve` CLI. It does not import `ai_oriented_a2a` or `examples/`. Check order: version, hard gate, schema (on by default, `--no-schema`), signature, replay. Its receiver never returns `absorbed`: packets are `isolated` (`isolated: no local regression available`) and negotiation messages are rejected with `negotiation_unsupported:`. Interoperates with `examples/network_dual_end.py` in both directions.
- `mcp_a2a/`: one-way MCP bridge (official MCP Python SDK 2.x, `MCPServer`) with `send_packet` and `report_absorption` tools that return the peer's reply unchanged and raise tool errors on local, transport, or protocol failures. New optional extra `[mcp]` (`mcp>=2,<3`, Python ≥ 3.10); the core package still requires Python ≥ 3.8 and has no required dependencies.
- `docs/TRANSPORT.md`: registers reserved `reason` prefixes `schema_invalid:` and `negotiation_unsupported:` (and the informative `isolated:`) alongside `unsupported_version:` and `replay_or_stale:`. These are reason-string conventions, not new fields; schemas are unchanged.
- `docs/COMPLIANCE.md`, `docs/KNOWN_GAPS.md`, and `tests/conformance/` (the 12 HTTP cases, parametrized over the reference, `second_impl`, and an external implementation via `A2A_PEER_CMD` / `A2A_PEER_URL`). New `tests/interop/test_second_impl.py` and `tests/interop/test_cross_impl.py`.
- CI: `docs-and-examples` also runs `tests/conformance/` and requires `docs/COMPLIANCE.md` and `docs/KNOWN_GAPS.md`. New `mcp-bridge` job (not a required check).

## [0.3.1] - 2026-11-13

Library and documentation release. The protocol version is unchanged (v0.3). The tightenings in this release only reject previously-malformed messages, or messages that omit required fields when an opt-in check (the replay window) is enabled. Messages that were valid under v0.3 and that do not enable those checks remain valid.

### Changed

- Replay window: when a receiver has enabled the window, both `nonce` and `timestamp` MUST be present and valid; missing either is rejected with `replay_or_stale`. When the window is off, both fields remain optional. (#34)
- Schema: `identity`, when present, now requires `fingerprint`. An empty `identity` object `{}` is no longer valid. (#34)
- Schema: `reason` MUST NOT be whitespace-only (same pattern as `note`). (#34)
- SPEC.md: `reason` and `note`, when present, MUST be non-empty and MUST NOT be only whitespace, matching the schemas. (#35)
- Receivers MUST check `version` before full schema validation. Unknown versions (including `"v0.3"`) return a valid Absorption Result (`rejected` + `unsupported_version`), not a schema-pattern error. Documented in TRANSPORT, VERSIONING, and SECURITY. (#34, this release)
- `validate()` is documented as a full schema check: callers MUST run `check_incoming` (or `version_rejection`) first. `validate()` itself is unchanged and still raises `jsonschema.ValidationError` on an unknown version such as `"v0.3"`. (this release)
- `docs/TRANSPORT.md` now points the first-edition library boundary at the `ai_oriented_a2a` package; `examples/network_dual_end.py` remains the demo HTTP server. (this release)

### Added

- Installable stdlib package `ai_oriented_a2a` with `pyproject.toml` (hatchling). No required dependencies. Optional extra `[schema]` installs `jsonschema`. Entry point `check_incoming(msg, sign_key=None, replay_window=None, seen=None)` keeps signature and replay checks off unless arguments are passed. (#36)
- `examples/network_dual_end.py` imports core functions from the package and keeps the same HTTP demo behaviour. CI (`docs-and-examples`) installs the package before tests. (#36)

## [0.3.0] - 2026-11-13

Protocol v0.3.

### Breaking

- Absorption hard gate (SPEC §3.1): `status=absorbed` now MUST carry `effect_summary` with a non-empty `note`. An absorbed result without it is a protocol violation. Detailed metrics stay OPTIONAL in `effect_summary.metrics`. (#31)

### Added

- Optional on-wire `version` (`"0.3"`, no leading `v`), `nonce`, `timestamp`, `signature` on all message schemas; optional `identity` on Agent Profile. Old messages remain valid. (#32)
- Unknown versions (including `"v0.3"`) MUST be rejected with `unsupported_version`, not isolated.
- Legal error responses: signature failure, replay rejection, unknown version, and hard-gate failure return HTTP 200 and a valid Absorption Result; early failures without an id use the reserved `packet_ref` `"unknown"`.
- New docs: [docs/VERSIONING.md](docs/VERSIONING.md), [docs/TRANSPORT.md](docs/TRANSPORT.md).
- Reference `examples/network_dual_end.py`: HMAC verification and replay window are each opt-in (`--sign-key`, `--replay-window`); canonical JSON signing; 30s client timeout.

[Unreleased]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.11...HEAD
[0.4.11]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.10...v0.4.11
[0.4.10]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.9...v0.4.10
[0.4.9]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.8...v0.4.9
[0.4.8]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.7...v0.4.8
[0.4.7]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.6...v0.4.7
[0.4.6]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.5...v0.4.6
[0.4.5]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.4...v0.4.5
[0.4.4]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.3.3...v0.4.0
[0.3.3]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/robotmarvin0706/ai-oriented-a2a/compare/v0.2.0...v0.3.0
