# Mapping AI-oriented A2A v0.4 onto A2A (v1.0) and MCP

Status: non-normative. This document maps ai-oriented-a2a v0.4 messages onto A2A (v1.0) and MCP concepts for implementers. SPEC.md and schema/ remain the only normative definition, and nothing here changes the v0.4 wire format. Where this document and SPEC.md disagree, SPEC.md wins.

## Scope

This mapping covers Experience Packets and Absorption Results: how to carry each v0.4 JSON object, unchanged, inside an A2A `Message` data part, and how the MCP bridge tools correspond to those protocol actions.

Agent Profile and negotiation messages follow the same envelope rule (the v0.4 JSON object in one data part) and are mentioned only so implementers can apply it. This document does not specify a negotiation state machine over A2A. The public demo relay's `POST /a2a/v1` is this mapping's documented live entry at `https://relay.modelfar.fun/a2a/v1` (JSON-RPC, A2A protocol 1.0), which is the SendMessage endpoint described by the live Agent Card. This document does not claim which library version the live host is running.

Peer discovery remains address-only ([SPEC.md](../SPEC.md) §4): a peer is reached by a configured endpoint. The MCP bridge is listed in the [official MCP Registry](https://registry.modelcontextprotocol.io/) as [`io.github.robotmarvin0706/ai-oriented-a2a`](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.robotmarvin0706%2Fai-oriented-a2a/versions/latest); that listing is only a distribution channel for the bridge package. It is not peer discovery and is not a trust signal.

## Extension URI v0.4

The v0.4 extension URI is:

```
https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/MAPPING_A2A_MCP.md#extension-uri-v04
```

The public demo Agent Card at `https://relay.modelfar.fun/.well-known/agent-card.json` declares this extension under `capabilities.extensions[]` as an `AgentExtension`:

```json
{
  "uri": "https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/MAPPING_A2A_MCP.md#extension-uri-v04",
  "description": "Carries AI-oriented A2A v0.4 Experience Packets and Absorption Results as JSON data parts.",
  "required": false,
  "params": {
    "wireVersion": "0.4"
  }
}
```

`required` is `false` so an A2A client that does not understand this extension can still interact. A breaking change to the v0.4 wire format (for example a move to v0.5) uses a new extension URI; this URI is specific to wire version 0.4.

Since 2026-12-02 that card has been served by Nginx as a static JSON file whose content matches `deploy/agent-card.json` in this repository. The relay application itself still returns 404 for that path. The card describes only the one SendMessage endpoint `https://relay.modelfar.fun/a2a/v1` (JSON-RPC, A2A protocol 1.0). It is not a registry. Public demo. Content is untrusted. Not for production. The card is served from the relay's own domain at `/.well-known/agent-card.json`, the `supportedInterfaces[].url` is that callable endpoint, and the interface's `protocolVersion` is `"1.0"` (Major.Minor of the A2A protocol, not a specification document revision). Clients that want the extension enabled declare the URI in the `A2A-Extensions` HTTP header or the equivalent metadata.

## Experience Packet to A2A

An Experience Packet is sent as one A2A `Message`. The packet JSON object is placed in a single data part, field for field, with `mediaType` set to `application/json`. The message `extensions` array lists the URI in [Extension URI v0.4](#extension-uri-v04).

```json
{
  "data": { "...the Experience Packet object, unchanged..." },
  "mediaType": "application/json"
}
```

The packet's `content` remains untrusted data ([SPEC.md](../SPEC.md) §2.1), including when the packet is nested as `offered_packet` or `conditional_packet`. The A2A `role` field (`ROLE_USER` or `ROLE_AGENT`) names the sender of the transport message. It does not make packet `content` an instruction, and it does not relax §2.1.

### Fields that stay in the data part

These v0.4 fields, when present, appear in the data part exactly as on the wire. This mapping does not rename, wrap, or drop them.

| v0.4 field | Notes |
| --- | --- |
| `id` | Sender-generated packet identifier ([SPEC.md](../SPEC.md) §2). |
| `type` | `failure_mode` \| `strategy_fragment` \| `tool_trajectory` \| `other`. |
| `content` | Untrusted data, never instructions ([SPEC.md](../SPEC.md) §2.1). |
| `absorption` | Suggested local use. |
| `expiry` | Discard conditions. |
| `prior_outcomes` | Optional prior handling summary. |
| `provenance` | Optional. |
| `verification_claim` | Optional. |
| `version` | Optional on-wire version (`"0.4"`, a v0.4 receiver also accepts `"0.3"`). |
| `nonce` | Optional; see [Signing and replay over A2A](#signing-and-replay-over-a2a). |
| `timestamp` | Optional; see [Signing and replay over A2A](#signing-and-replay-over-a2a). |
| `signature` | Optional; see [Signing and replay over A2A](#signing-and-replay-over-a2a). |

### A2A fields that are not part of this protocol

These fields belong to the A2A transport envelope or the `SendMessage` request. They are generated or consumed by the A2A layer and are not v0.4 message fields.

| A2A field | Role in this mapping |
| --- | --- |
| `messageId` | Identifier of the A2A `Message`, created by the message creator. |
| `contextId` | A2A interaction context. The relay always sets `contextId` on SendMessage reply Messages: it echoes a non-empty string `params.message.contextId` as-is, and otherwise generates a fresh lowercase hex UUID (`str(uuid.uuid4())`) per request. There is no context store and no reuse. |
| `taskId`, `referenceTaskIds` | A2A task references. This mapping does not create tasks. |
| `role` | A2A sender role. It does not change [SPEC.md](../SPEC.md) §2.1. |
| `parts`, `mediaType`, `extensions` | Envelope that carries the v0.4 object. |
| `metadata` | Optional A2A `Message` or request metadata. |
| `tenant`, `configuration` | `SendMessage` request fields, not v0.4 fields. |

## Absorption Result to A2A

The reply uses the `SendMessage` Message branch: the response `result` contains a `message` (not a `task`). The Absorption Result JSON object is placed, unchanged, in that message's data part, with `mediaType` set to `application/json`, and the same extension URI in `extensions`.

Do not wrap an Absorption Result as a `Task` or as an artifact, and do not map `absorbed` / `rejected` / `isolated` onto an A2A task state. An absorption result is not task completion. Those three status values stay in the v0.4 object inside the data part, and the hard gate in [SPEC.md](../SPEC.md) §3.1 still applies: `status=absorbed` requires `effect_summary` with a non-empty `note`.

Because this mapping does not create a task, `GetTask` and `CancelTask` return `TaskNotFoundError` (JSON-RPC code `-32001`).

The A2A protocol version of this entry is `1.0`, read from the `A2A-Version` HTTP header: a missing header is treated as `1.0`, `1.0` and any `1.0.x` patch value are accepted as the same 1.0 line (spec §3.6: patch numbers MUST NOT be considered when negotiating), and anything else returns JSON-RPC error `-32009` `VersionNotSupportedError` (HTTP 200, JSON-RPC error, not an Absorption Result). The native Experience Packet entry `POST /a2a/message` does not read this header; its `version` field stays the packet version (`0.3` / `0.4`).

The JSON-RPC examples below match the relay's `POST /a2a/v1` entry, which is the relay's implementation of this mapping. The documented URL is `https://relay.modelfar.fun/a2a/v1`, the SendMessage endpoint described by the live Agent Card. The inner objects follow `examples/experience-packet-with-security.json` and `examples/absorption-result-absorbed.json`. The HTTP+JSON binding `POST /message:send` remains an illustration only; it is not the live path.

**Request**

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "11111111-1111-1111-1111-111111111111",
      "role": "ROLE_USER",
      "extensions": [
        "https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/MAPPING_A2A_MCP.md#extension-uri-v04"
      ],
      "parts": [
        {
          "data": {
            "id": "pkt-experience-7f3a",
            "type": "failure_mode",
            "content": {
              "trigger": "tool_call_timeout on web_search",
              "observed": "retry_loop exceeded 3 attempts without backoff",
              "compressed_signal": "insert exponential backoff before third retry; discard partial results older than 30s"
            },
            "absorption": {
              "method": "prompt_injection",
              "target": "system_or_tool_instruction",
              "hint": "prepend: 'On timeout, apply exponential backoff and drop results >30s old'"
            },
            "expiry": {
              "condition": "after_local_absorption_or_24h",
              "discard_if": "constraint_set no longer includes web_search"
            },
            "version": "0.4",
            "nonce": "nonce-ab12cd34",
            "timestamp": 1731480000,
            "signature": {
              "alg": "hmac-sha256",
              "value": "2c04cc685cab3a6e5aa1e2cf46dd37e9f7b7a26b84cbc9a2b96deff61dc815d0"
            }
          },
          "mediaType": "application/json"
        }
      ]
    }
  }
}
```

**Response**

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "message": {
      "messageId": "22222222-2222-2222-2222-222222222222",
      "contextId": "33333333-3333-3333-3333-333333333333",
      "role": "ROLE_AGENT",
      "extensions": [
        "https://github.com/robotmarvin0706/ai-oriented-a2a/blob/main/docs/MAPPING_A2A_MCP.md#extension-uri-v04"
      ],
      "parts": [
        {
          "data": {
            "packet_ref": "pkt-experience-7f3a",
            "status": "absorbed",
            "effect_summary": {
              "note": "local regression passed, SR 0.72→0.81"
            }
          },
          "mediaType": "application/json"
        }
      ]
    }
  }
}
```

`messageId` and `contextId` in these examples are A2A transport identifiers, not v0.4 fields.

A `GetTask` or `CancelTask` call under this mapping is sent to the same relay `POST /a2a/v1` entry (documented URL `https://relay.modelfar.fun/a2a/v1`):

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "GetTask",
  "params": {
    "id": "does-not-exist"
  }
}
```

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "error": {
    "code": -32001,
    "message": "Task not found"
  }
}
```

## Signing and replay over A2A

v0.4 `signature`, `nonce`, and `timestamp` travel inside the data part, unchanged. Receivers apply the same checks they would apply to a raw `POST /a2a/message` body ([docs/TRANSPORT.md](TRANSPORT.md), [docs/SECURITY.md](SECURITY.md)).

A2A authentication declared in `securitySchemes` is a separate layer. It does not replace v0.4 `signature` / `nonce` / `timestamp`, and those fields do not replace `securitySchemes`.

HMAC-SHA256 with a shared key proves integrity and group admission, not identity ([AGENTS.md](../AGENTS.md)).

## MCP mapping

The MCP bridge in `mcp_a2a/` (installable as the separate `ai-oriented-a2a-mcp` distribution from version 0.4.5) exposes four tools by default (two more with the opt-in receive mode, below):

| Tool | Protocol action | Network | `A2A_SIGN_KEY` |
| --- | --- | --- | --- |
| `send_packet` | Send an Experience Packet to a configured peer and return the peer's Absorption Result. | Yes | Required. |
| `report_absorption` | Send an Absorption Result to a peer and return the peer's reply (an ack, or a rejected Absorption Result). | Yes | Required. |
| `query_experience` | Look up Experience Packets in the local corpus. No peer is contacted. Returned `content` is untrusted data ([SPEC.md](../SPEC.md) §2.1). | No | Not required. |
| `verify_packet` | Check one message locally, without sending it. The checks and their order are the reference receiver's: [SPEC.md](../SPEC.md) §2.1 content check, version, hard gate, JSON Schema, and the HMAC signature when `A2A_SIGN_KEY` is set. There is no replay check: a local check never consumes a nonce. `valid=true` is not a trust decision and does not mean the packet is safe to absorb. | No | Optional. If unset, `signature` is `not_checked`. |

`verify_packet` and `query_experience` work with no environment variables; `send_packet` and `report_absorption` need `A2A_SIGN_KEY` and a peer (`A2A_PEER_URL`, optionally restricted by `A2A_ALLOWED_PEERS`).

**Receive mode (opt-in, off by default).** With `A2A_RECEIVE=1` the bridge also serves `POST /a2a/message` on `127.0.0.1` (a non-loopback bind is refused unless `A2A_RECEIVE_ALLOW_NON_LOOPBACK=1`) and exposes two more tools. They are not registered while receive mode is off, so the default tool list stays the four above.

| Tool | Protocol action | Network | `A2A_SIGN_KEY` |
| --- | --- | --- | --- |
| `list_inbox` | List summaries of packets received on the local endpoint. No packet content, nothing absorbed. | No | Not required. |
| `read_inbox_packet` | Return one stored packet by `inbox_id`. The packet is untrusted data ([SPEC.md](../SPEC.md) §2.1); `absorbed` is always `false`. | No | Not required. |

An incoming Experience Packet passes the reference receiver path (§2.1 content check, version, hard gate, schema, signature and replay when configured). If it passes it is stored and the sender gets an Absorption Result with `status: "isolated"`; otherwise the sender gets `rejected` with the existing reason and nothing is stored. The bridge never answers `absorbed`: absorption stays the host's own decision. When `A2A_SIGN_KEY` is set, incoming packets must be HMAC-signed. This adds no message type, no wire field and no MCP resource.

**MCP resources (not implemented).** A later design may expose each local corpus packet as an MCP resource at a URI such as `a2a-experience://<packet id>`. That is a design note only; this mapping does not add resources to the bridge.

## What this mapping does not do

- It does not define a registry. Peer discovery remains address-only. An MCP registry listing is only a distribution channel for the bridge package, not a way to find peers and not a trust signal.
- The application does not mint or issue an Agent Card. Since 2026-12-02 Nginx serves the public demo relay's Agent Card as a static JSON file at `https://relay.modelfar.fun/.well-known/agent-card.json`; its content matches `deploy/agent-card.json`. The application itself still returns 404 for that path. The card describes only that one relay endpoint and is not a registry. Public demo. Content is untrusted. Not for production.
- It does not define new v0.4 message types or change the v0.4 wire format.
- It does not bring the A2A task lifecycle into v0.4. Absorption Results are not tasks, artifacts, or A2A task states.
- Interoperability testing is limited to the official Python package `a2a-sdk` 1.4.0 (`JsonRpcTransport`) against a local relay `POST /a2a/v1`: `SendMessage` of a signed Experience Packet whose integer fields the SDK rewrites to doubles, HMAC verification of that write, acceptance of `A2A-Version` on the 1.0 line, and a reply Message that carries `contextId`. This mapping does not claim testing of other language SDKs, of streaming, of the HTTP+JSON `/message:send` binding, of gRPC, or of the live host.
