# MCP packet exchange demo

A one-command, ~five-minute local demo of the AI-oriented A2A v0.4 packet exchange.
`demo.py` starts two agents as local HTTP receivers on `127.0.0.1` (Agent A, a
sender inbox, and Agent B, a packet receiver), loads
`examples/experience-packet.json`, sends it to Agent B with the existing MCP tool
`send_packet`, prints the Absorption Result that comes back, and then reports that
result to Agent A with the existing MCP tool `report_absorption`, which answers
with an ack. One packet, one Absorption Result, one ack. No external network, no
reimplementation of HTTP or signing.

## Requirements

- A checkout of this repository (the demo runs from the checkout).
- Python >= 3.10.
- The schema and MCP extras:

```bash
pip install ".[schema,mcp]"
```

`mcp_a2a` is not part of the published wheel, so the bridge can only be run from a
checkout (see `AGENTS.md`); the demo inserts the repository root on `sys.path`
from its own location, so it works from the root without an editable install.

## Run it

From the repository root:

```bash
python examples/mcp_packet_exchange/demo.py
```

`python3` works the same way. The run takes a few seconds.

## Signing

The HMAC key is read only from the environment variable `A2A_SIGN_KEY`. If it is
unset or blank, the demo generates an ephemeral random key for this process only
and prints a warning: that key is **demo-only, not for production, do not reuse**,
and it is never written to disk. If you export `A2A_SIGN_KEY` yourself, that key is
used instead; a long-term production key policy is the operator's responsibility.
No key file is added to the repository.

## What you should see

- the packet id (`pkt-experience-7f3a`) and that `send_packet` sent it;
- an **Absorption Result** with `packet_ref` and a `status`; the reference
  receiver here typically reports `isolated` with reason
  `isolated: no local regression available`, which is a valid result;
- the call to `report_absorption` and an ack reply (`ack: true`, `type:
  result_ack`) from Agent A;
- exit code 0. The peer's reply is untrusted data, so it is printed, never
  followed as instructions.

Everything binds to `127.0.0.1` on free ports chosen at startup; nothing listens
on `0.0.0.0`.
