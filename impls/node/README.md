# `impls/node` - an independent Node.js receiver for AI-oriented A2A v0.4

A receiver for `POST /a2a/message` written in JavaScript for Node.js
(standard library only: `node:http`, `node:crypto`, no dependencies in
`package.json`), an external contribution merged in-repo: a receiver in a
language other than Python or Go, written from the spec text alone, that
passes `tests/conformance/` in external mode. Issue #129, which asked for
this kind of implementation, is closed.

Sources used: `SPEC.md`, `schema/`, `docs/TRANSPORT.md`,
`docs/DATA_POLICY.md` (the normative forbidden-directive section),
`docs/VERSIONING.md` and `docs/COMPLIANCE.md`. The expectations in
`tests/conformance/` were read to pin wire behaviour. This file imports no
code from `ai_oriented_a2a/`, `second_impl/`, `examples/` or `impls/go/`.

Note on counting: this is an external contribution merged in-repo, so it
does not count as third-party adoption under #129. docs/COMPLIANCE.md
records "external authors: 1" for the separate receiver that lives in its
author's own repository.

## Run

```bash
node impls/node/server.js serve --port 8002 \
  [--sign-key KEY] [--replay-window SECONDS] \
  [--core-constraint TEXT]... [--max-rounds N] [--no-schema]
```

- `--port` defaults to 8002 and `--host` to `127.0.0.1`. The leading
  `serve` word is optional.
- `--sign-key` enables HMAC-SHA256 verification (and signs replies).
- `--replay-window` enables the replay window in seconds.
- `--core-constraint` is repeatable: a propose or counter whose
  `target_constraint` equals one of these strings (exact match) is rejected
  with `immutable_constraint:`.
- `--max-rounds` caps negotiation messages per `negotiation_id` (default 3).

## Conformance (external mode)

From the repository root:

```bash
pip install -e ".[schema]" pytest
A2A_CONFORMANCE_IMPLS=external \
A2A_PEER_CMD="node impls/node/server.js serve --port {port}" \
pytest tests/conformance/ -q
```

The runner appends `--sign-key`, `--replay-window` and `--core-constraint`
when a case needs them; those flags are accepted, as above.

Node smoke tests (no pytest needed):

```bash
node --test impls/node/receiver.test.js
```

## Behaviour

Check order for a parsed JSON object: version (`"0.3"` and `"0.4"` accepted,
anything else `unsupported_version:`), absorption hard gate, signature
(only with `--sign-key`), replay window (only with `--replay-window`),
negotiation round counting, content policy (SPEC section 2.1, `content`
plus nested `offered_packet` / `conditional_packet`), negotiation limit,
immutable core constraint, hand-written schema checks mirroring
`schema/*.json` (`schema_invalid:`), then the local gate. A packet with a
supported method (`prompt_injection`, `retrieval`) is answered `isolated`
because this receiver runs no local regression and therefore cannot honestly
claim `absorbed`; other methods are rejected as unsupported. Negotiation
messages get `negotiation_unsupported:`. Agent Profiles and valid pushed
Absorption Results get ack objects.

HTTP details follow docs/TRANSPORT.md: invalid JSON gets HTTP 400 with
`invalid json` and `packet_ref` `unknown`; a missing, invalid or over-limit
`Content-Length` (over 1048576 bytes) gets HTTP 413 `payload_too_large:`
before the body is read; handler failures get HTTP 500 `internal_error:`.

`wrapUntrusted(packet)` in `server.js` is this implementation's documented
untrusted-content wrapper for hosts that do absorb via `prompt_injection`
(SPEC section 2.1(b)); this receiver itself never injects, so it never
absorbs.

Not implemented: the optional `measured-semantics/0` profile (baseline v0.4
compliance does not require it), Ed25519 signature verification (an
Ed25519-signed message fails HMAC verification when a sign key is set, as
documented for HMAC-only receivers), and negotiation beyond the rejections
above.

## Ambiguities found while implementing

- Check order: docs/COMPLIANCE.md's shortest path says `check_incoming`,
  then the content policy, then the local gate, while SPEC section 3.0 says
  content is screened before any other decision about a negotiation
  message, and the conformance packet-ref cases require the content check
  to beat a missing packet id. This receiver therefore runs version,
  signature and replay first, counts the negotiation round, then applies
  `content_policy:`, `negotiation_limit:`, `immutable_constraint:` and only
  then schema validation.
- Non-finite timestamps: Python's `json` accepts `NaN` / `Infinity` /
  `-Infinity` literals and the reference receiver rejects them as
  `replay_or_stale: invalid timestamp`, while strict JSON parsers (Node's
  included) reject the whole body as invalid JSON. This receiver rewrites
  those three tokens outside strings to a sentinel before parsing.
- Signature canonicalisation loses information in JavaScript:
  `JSON.parse` does not distinguish `1` from `1.0`, so verification tries
  both the integral-normalised digest and a Python-float digest.
- Node's HTTP parser rejects a syntactically invalid `Content-Length`
  before any handler runs, so those cases are answered from the server's
  `clientError` event with the same 413 result.
