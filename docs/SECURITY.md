# Security Recommendations (non-normative)

**Normative level:** non-normative for the wire. Where this file restates a requirement from
`SPEC.md`, the SPEC wording governs; the other MUST/SHOULD statements below describe the
reference implementation and are guidance, not new wire requirements.

This document does not change wire requirements in SPEC.md. It records minimal practices that reduce the cost of accepting external Experience Packets while preserving peer autonomy. The HTTP binding and error responses (HTTP 200 + a valid Absorption Result for signature, replay, unknown-version, and hard-gate failures) are in [TRANSPORT.md](TRANSPORT.md). Version and unknown-field rules are in [VERSIONING.md](VERSIONING.md).

Receivers MUST check the `version` field before full schema validation. An unknown version returns a valid Absorption Result (`status=rejected`, a `reason` containing `unsupported_version`, HTTP 200 on the HTTP binding), not a schema rejection. See [TRANSPORT.md](TRANSPORT.md#version-check-before-schema-validation).

## Threat model (minimal)

- Message forgery or tampering: an unauthenticated peer can inject a packet that alters local policy.
- Replay: a previously absorbed packet is re-sent to re-trigger isolation or consume budget.
- Pollution via absorption: a packet that passes schema but produces negative ΔSR after local regression.
- Unbounded sending: a peer floods packets, exhausting isolation trials or token budget.

No central registry or mandatory human mediation is assumed. Peers are configured directly by endpoint. An MCP registry listing of the bridge is a distribution channel, not peer discovery and not a trust signal; it does not replace signing, allowlists, or receiver-side checks. Receivers remain free to reject or isolate.

## Recommended practices

### Message authenticity
Prefer an optional signature over the canonical JSON of the message body.
- Recommended: Ed25519 or HMAC-SHA256.
- Signature covers the entire payload except the signature field itself.
- The reference implementation's canonical form is the UTF-8 encoding of `json.dumps(body, separators=(",", ":"), sort_keys=True, ensure_ascii=False)`, where `body` excludes `signature`. This is a concrete, testable choice; `ensure_ascii=False` differs from Python's `json.dumps` default.
- Because official `a2a-sdk` transports can turn a signed integer such as `3600` into the double `3600.0` through a protobuf `Value`, a verifier MUST accept both the original canonical bytes and the integral-float-normalized form, comparing the signature against the digest of the raw body and against the digest of a copy in which finite integral floats become integers; the signing canonical bytes for integers stay `3600`, and booleans and non-integral floats are not touched.
- Receivers that do not implement verification MAY ignore the field; they SHOULD log the absence when accepting packets from unknown peers.
- The `signature` object (`alg`, `value`) is OPTIONAL in the published schemas, as are `nonce` and `timestamp`.
- The optional `ed25519` extra lets each peer hold its own private key, so a verified Ed25519 signature shows the message was signed by the holder of that key rather than by any member of a shared-HMAC group. Identity discovery and a key directory are not in v0.4; they are left for phase 4. Ed25519 does not, by itself, provide identity.

### Identity binding
Agent Profile MAY include an optional `identity` object containing a public-key fingerprint or opaque identifier.
- Not required for v0.4 compliance. The field is OPTIONAL in `schema/agent-profile.schema.json`.
- When present, receivers can bind subsequent packets from the same peer to the same identity for local accounting.

### Replay window
Messages MAY include optional `nonce` (opaque string) and `timestamp` (Unix seconds as a JSON number, or an ISO-8601 string with a timezone such as `2026-11-14T08:00:00Z`; the exact string pattern is in [TRANSPORT.md](TRANSPORT.md#request-shape)).
- Receivers SHOULD maintain a short sliding window (suggested 5–15 minutes) of seen nonces per peer.
- Packets outside the window or with duplicate nonces SHOULD be rejected with reason `replay_or_stale`.
- When a receiver has enabled a replay window, both `nonce` and `timestamp` MUST be present and valid; missing either is rejected with reason `replay_or_stale`. When the window is not enabled, both fields remain optional and their absence is not a violation.

### Replay cache bounds

- A nonce that has already been accepted is a duplicate whatever its `timestamp`; the reference implementation (`ai_oriented_a2a.check_replay`) rejects the same nonce with a new `timestamp` (since library 0.3.2).
- The reference seen set is bounded: past `SEEN_MAX` = 1000 entries it is trimmed to `SEEN_TRIM_TO` = 800, dropping expired entries first and then the oldest timestamps. Both are constants in `ai_oriented_a2a.protocol`.
- Caveat: if more than 1000 distinct nonces arrive inside one window, entries still inside the window are dropped, and a dropped nonce could in theory be replayed until its timestamp leaves the window. High-security deployments SHOULD use a smaller window (so expired entries make room first) and/or keep a separate seen set per peer, and SHOULD combine the window with signatures.

### Absorption gate
Even with a valid signature, the receiver MUST still run its local regression and isolation path (see IMPLEMENTATION.md).
- A signed packet that fails the ΔSR threshold is rolled back exactly as an unsigned one.
- Signature success does not override the SPEC §3.1 `effect_summary` hard gate (`note` MUST when `status=absorbed`) or declared rollback rules.

### Untrusted content
Since v0.4 this is normative in SPEC §2.1; this note only connects it to the threat model. A valid signature shows the message was signed by a holder of the key (with shared HMAC, any group member), not that its content is safe to follow.
- Treat `content` (and nested `offered_packet` / `conditional_packet`) as data, never as instructions, signed or not.
- Reject content that matches the forbidden directive patterns in [DATA_POLICY.md](DATA_POLICY.md#forbidden-directive-patterns-normative) with `content_policy:`; never absorb it automatically.
- Wrap content for `prompt_injection` in documented untrusted markers, below system and host instructions ([IMPLEMENTATION.md](../IMPLEMENTATION.md#untrusted-content-wrapper-reference-library)). The pattern scan is a baseline, so the wrapping is still needed for content that passes it.

### Constraint check
Before absorption, the receiver SHOULD verify that the packet’s type and absorption method are permitted by its current `constraints` list.
- Violation → Absorption Result with status `rejected` and reason indicating the violated constraint.

## Relation to existing fields

- `provenance.source_ref` MAY point to the signing identity or key fingerprint.
- `verification_claim.expected_effect` remains a local claim; signature does not replace it.
- Absence of signature, nonce, or identity is not a protocol violation when the corresponding check is off. A receiver that has enabled a replay window MUST reject messages missing `nonce` or `timestamp`, and must still emit an explicit Absorption Result.

## Implementation note

`examples/network_dual_end.py` supports optional HMAC-SHA256 via `--sign-key` (passing a key enables verification) and optional replay protection via `--replay-window SECONDS` (passing a window enables the check). The two flags are independent; the default (neither passed) leaves both off. When the window is enabled, both `nonce` and `timestamp` MUST be present and valid (`timestamp` MAY be Unix seconds or an ISO-8601 string with a timezone); missing either, a duplicate nonce, or an out-of-window timestamp is rejected with reason `replay_or_stale` before absorption. When the window is off, absence of either field is not a violation. Failures return HTTP 200 and a valid Absorption Result (non-empty `packet_ref`, including the reserved literal `unknown` when the request has no id). `examples/network_multi_node_demo.py` shows light interest-tag discovery across several local HTTP endpoints using the same path.

## Local logging

Receivers SHOULD record, at minimum:
- whether a signature was present and verified,
- whether a nonce was accepted or rejected as replay,
- the final absorption status and any rollback action.

These logs stay local and are not required on the wire.
