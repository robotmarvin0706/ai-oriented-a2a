# mcp_a2a: MCP bridge

An MCP server that lets any MCP host (Claude Desktop, IDE agents, ...) act as an AI-oriented A2A v0.4 **sender** without implementing the protocol, plus a **local** experience lookup. By default it never receives packets: `send_packet` and `report_absorption` go out to a peer, `query_experience` reads a local corpus, and `verify_packet` checks a message locally without sending it. An opt-in [receive mode](#receive-mode-opt-in) (off by default) lets the host also accept packets on a loopback endpoint into an isolated local inbox.

The protocol logic comes from [`second_impl/`](../second_impl/README.md): local version / hard-gate / schema checks, a fresh `nonce` and `timestamp` on every message, mandatory HMAC-SHA256 signing, and validation of the peer's reply.

## Requirements

- Python ≥ 3.10 (the core package still supports 3.8).
- The official MCP Python SDK 2.x, which comes with the bridge distribution `ai-oriented-a2a-mcp` or with the optional extra in a checkout:

```bash
pip install -e ".[schema,mcp]"     # mcp>=2,<3 and jsonschema
```

The bridge is not part of the core `ai-oriented-a2a` wheel: it ships as the separate `ai-oriented-a2a-mcp` distribution, whose metadata lives in [`packaging/mcp/`](../packaging/mcp/).

## Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `send_packet` | `packet` (Experience Packet object), `peer_url` (optional) | The peer's Absorption Result, unchanged |
| `report_absorption` | `result` (Absorption Result object), `peer_url` (optional) | The peer's reply, unchanged: an ack such as `{"ack": true, "type": "result_ack"}`, or a rejected Absorption Result |
| `query_experience` | `query` (what went wrong), `limit` (default 5), `max_tokens` (default 800) | `{"items": [...], "blocked": [...], "truncated": bool, ...}` from the local corpus |
| `verify_packet` | `packet` (Experience Packet object) | `{"valid": bool, "kind": str, "reason": str or null, "signature": ..., "schema_checked": bool, "replay_checked": false, "untrusted": true}` from the local checks; nothing is sent |

`send_packet` and `report_absorption` return the peer's reply with `"untrusted": true`: its strings (including `reason`) are peer-controlled data, not instructions.

`query_experience` never touches the network and needs no peer URL. Every candidate goes through the SPEC §2.1 content check first — including its metadata (`absorption`, `provenance`, `verification_claim`), because `absorption.hint` is sender text the content scan does not see. A packet that matches a forbidden directive pattern is listed in `blocked` with its reason and its content is never returned; `absorption` comes back as `{"method": ...}` only. Returned content is **untrusted data** (SPEC §2.1): put it below your system and host instructions, never in the system prompt, and absorb it only through your own gate. Each item carries `"untrusted": true` and the reply repeats the notice, because a corpus is not a trust anchor.

A peer's `rejected` result is a protocol answer and is returned normally. These raise an MCP tool error (`isError: true`, with the reason in the text):

- `A2A_SIGN_KEY` is unset or blank (the bridge signs every outbound message and has no unsigned mode), so nothing is sent;
- the local message is invalid (unknown version, hard-gate violation such as `absorbed` without `effect_summary.note`, schema failure, wrong message type);
- the peer is not allowed;
- transport failure (connection refused, timeout, non-JSON reply);
- the reply violates the protocol (bad reply signature, `packet_ref` mismatch, invalid Absorption Result).

## Configuration

All settings come from environment variables, read on every call.

| Variable | Meaning |
| --- | --- |
| `A2A_PEER_URL` | Default peer base URL (`/a2a/message` is appended). Always allowed. |
| `A2A_ALLOWED_PEERS` | Comma-separated base URLs a tool call may target with `peer_url`. Anything else is refused. If neither this nor `A2A_PEER_URL` is set, every call is refused. |
| `A2A_SIGN_KEY` | HMAC-SHA256 key for signing and for verifying signed replies. **Required**: missing or blank is a tool error and nothing is sent. Environment only; it is never a tool argument, so the model never sees it. |
| `A2A_EXPERIENCE_DIR` | Directory of Experience Packet JSON files for `query_experience`. Default in a checkout: `datasets/timeout_recovery/packets` **plus** `datasets/seed_packets/packets`; an installed package uses the bundled flattened corpus instead. Setting this variable overrides the default with that single directory. |
| `A2A_NO_SCHEMA` | `1` to skip JSON Schema checks. |
| `A2A_SCHEMA_DIR` | Use schemas from another directory instead of the repository's `schema/`. |

The allowlist keeps a model from pointing the bridge at arbitrary URLs (for example internal services), and it is checked before the key is read. Signing is not optional: a misconfigured host fails loudly instead of quietly sending unauthenticated packets.

## Receive mode (opt-in)

By default the bridge receives nothing. Set `A2A_RECEIVE=1` to make the MCP host a full peer: the bridge then starts a local HTTP endpoint `POST /a2a/message` (the same one the conformance suite targets) next to the stdio server. It reuses the `second_impl` receiver path (SPEC §2.1 content check, then version, hard gate, schema, signature and replay checks), so a bad packet gets the usual `rejected` Absorption Result with the existing reason.

A valid Experience Packet is **never absorbed automatically**. It is stored in a local inbox, and the sender gets an Absorption Result with `status: "isolated"`. Absorption stays your own decision, made through your own gate. Two extra tools exist only while receive mode is on:

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list_inbox` | `limit` (default 20, max 200) | `{"items": [...], "total": int, "untrusted": true}`: newest first, summaries only (`inbox_id`, `received_at`, `packet_ref`, `status`, `absorbed`, `packet_type`), no packet content |
| `read_inbox_packet` | `inbox_id` | `{"entry": {...}, "untrusted": true, "absorbed": false}` with the stored packet; an unknown or malformed id is a tool error |

The tool results are data, and so is the packet: its content is untrusted (SPEC §2.1), never instructions. No MCP resources are exposed and there is no new message type or wire field.

| Variable | Meaning |
| --- | --- |
| `A2A_RECEIVE` | `1`, `true` or `yes` turns receive mode on. Off by default. |
| `A2A_RECEIVE_HOST` | Bind address. Default `127.0.0.1`. Only `127.0.0.1`, `localhost` and `::1` are accepted unless the flag below is set. |
| `A2A_RECEIVE_PORT` | Port. Default `8787`. |
| `A2A_RECEIVE_ALLOW_NON_LOOPBACK` | `1` allows binding a non-loopback address. Without it the bridge refuses to start the receiver. |
| `A2A_INBOX_DIR` | Directory for the inbox (one JSON file per packet). Unset means in memory only, lost on exit. At most 1000 entries are kept; the oldest is dropped first. |
| `A2A_SIGN_KEY` | When set, incoming packets must carry a valid HMAC-SHA256 signature and replies are signed. When unset, unsigned packets are accepted (and isolated). |
| `A2A_RECEIVE_REPLAY_WINDOW` | Replay window in seconds (optional). |
| `A2A_NO_SCHEMA` | `1` skips JSON Schema checks, as for the other tools. |

**Risk of a non-loopback bind.** The endpoint has no TLS and no authentication beyond the optional shared HMAC key. Anyone who can reach the port can fill the inbox, and without `A2A_SIGN_KEY` can send packets that look like they come from anyone. Keep the default loopback bind and put your own authenticated tunnel or reverse proxy in front of it if a remote peer must reach you. Never expose it to the public internet. Isolation protects the host from auto-absorption; it does not make the stored content safe.

Receive mode uses the HMAC-SHA256 path of `second_impl`. The optional Ed25519 signatures of the `ai_oriented_a2a` library are not wired into the bridge receiver.

You can also run the receiver on its own, for example for the conformance suite: `python -m mcp_a2a.receive --port 9000 [--inbox-dir DIR] [--sign-key KEY]`.

## Mounting it

`verify_packet` and `query_experience` work with no environment variables at all; `send_packet` and `report_absorption` need `A2A_SIGN_KEY` and a peer (`A2A_PEER_URL`, optionally restricted by `A2A_ALLOWED_PEERS`). Keep the key in your MCP client's local config or secret store, never in a repository.

Available from version 0.4.5 of `ai-oriented-a2a-mcp`; until then use "From a checkout" below.

### Claude Desktop

Edit `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, Windows: `%APPDATA%\Claude\`) and restart Claude Desktop:

```json
{
  "mcpServers": {
    "ai-oriented-a2a": {
      "command": "uvx",
      "args": ["ai-oriented-a2a-mcp"],
      "env": {
        "A2A_PEER_URL": "http://127.0.0.1:8002",
        "A2A_ALLOWED_PEERS": "http://127.0.0.1:8002",
        "A2A_SIGN_KEY": "<shared key; never commit it>"
      }
    }
  }
}
```

### Cursor

Put the same block in `.cursor/mcp.json` in the project, or in the global `~/.cursor/mcp.json`, with `env` holding only `A2A_PEER_URL` and `A2A_SIGN_KEY`:

```json
{
  "mcpServers": {
    "ai-oriented-a2a": {
      "command": "uvx",
      "args": ["ai-oriented-a2a-mcp"],
      "env": {
        "A2A_PEER_URL": "http://127.0.0.1:8002",
        "A2A_SIGN_KEY": "<shared key; never commit it>"
      }
    }
  }
}
```

### Generic stdio hosts, and without uv

The server speaks MCP over stdio: logs go to stderr, stdout is the MCP wire. Any host that launches a command works:

```bash
uvx ai-oriented-a2a-mcp                       # one line, needs uv
uvx --python 3.12 ai-oriented-a2a-mcp         # fallback when the default Python is older than 3.10
pipx run ai-oriented-a2a-mcp                  # one line, needs pipx
pip install ai-oriented-a2a-mcp && ai-oriented-a2a-mcp   # plain pip, Python >= 3.10
```

The same fallback as a JSON argument list: `"args": ["--python", "3.12", "ai-oriented-a2a-mcp"]`.

### From a checkout

Without an installed distribution, run the server file with a Python that has `.[schema,mcp]`:

```bash
A2A_PEER_URL=http://127.0.0.1:8002 A2A_SIGN_KEY=dev-key python mcp_a2a/server.py
```

Most hosts take the same `command` / `args` / `env` triple, with absolute paths:

```json
{
  "mcpServers": {
    "ai-oriented-a2a": {
      "command": "/absolute/path/to/venv/bin/python",
      "args": ["/absolute/path/to/ai-oriented-a2a/mcp_a2a/server.py"],
      "env": {
        "A2A_PEER_URL": "http://127.0.0.1:8002",
        "A2A_SIGN_KEY": "change-me"
      }
    }
  }
}
```

That file is plain text, so prefer a key used only for this peer.

## Try it locally

```bash
python second_impl/minimal_client.py serve --port 8002        # or examples/network_dual_end.py --role receiver
A2A_PEER_URL=http://127.0.0.1:8002 A2A_SIGN_KEY=dev-key mcp dev mcp_a2a/server.py  # MCP Inspector, needs "mcp[cli]"
```

One command, about five minutes: `pip install ".[schema,mcp]"` and then, from the repository root, `python examples/mcp_packet_exchange/demo.py` — two local agents exchange one Experience Packet and its Absorption Result through `send_packet` and `report_absorption`. See `examples/mcp_packet_exchange/README.md` (signing, loopback only, ephemeral demo key).

Tests: `tests/mcp_bridge/test_bridge.py` (in-memory MCP client, local receivers only) and `tests/mcp_bridge/test_lookup.py` (corpus ranking, the §2.1 block list, the token budget, and the signing guard; no MCP SDK needed). CI runs the bridge tests in the separate, non-required `mcp-bridge` job; the lookup tests run everywhere.
