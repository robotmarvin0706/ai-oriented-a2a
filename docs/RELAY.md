# A2A Public Demo Relay

`ai_oriented_a2a.relay` is the public demo relay added for 0.4.6. It is a small,
standard-library-only front door for external writers: it accepts one write
path, attributes each packet to a configured writer key by HMAC-SHA256
verification, applies the library content policy, caps traffic, and then only
**quarantines** the packet on disk. It never absorbs a packet into a live
corpus. Since 0.4.7 it also enforces a wall-clock request_timeout (default 15
seconds) from accept to reply, so a client that keeps trickling bytes is cut
off.

> **Public demo. Content is untrusted. Not for production.**

This is a public demo: packets come from anyone, their content is untrusted
data and never instructions, and nothing here is a production ingestion path.
A matching HMAC-SHA256 signature only shows that the sender holds a configured
shared key; it is not identity authentication and it does not make a peer
trustworthy.

## What this release does not have

- No Agent Card: `GET /.well-known/agent-card.json` returns **404**. There is no
  stub card behind it.
- No A2A v1.0 `SendMessage`: the only write path is `POST /a2a/message`.
- No homepage: `GET /` returns **404**.
- `examples/network_dual_end.py` is **not** the public relay. It is a local
  demo that prints packet contents and uses a non-threaded `HTTPServer`. Do not
  expose it. The public relay is `a2a-relay` (this document).

## Entry points

| How | Command |
| --- | --- |
| Console script | `a2a-relay --keys-file /etc/a2a-relay/writer-keys.json` |
| Module | `python -m ai_oriented_a2a.relay --keys-file ...` |

`main(argv=None)` parses the flags below, starts the server, and blocks until
interrupted. Usage and configuration errors (missing keys file, unusable path,
bind failure) exit with status **2** and a message on stderr.

The relay is a normal package module: `import ai_oriented_a2a` does not load
`http.server`. Import `ai_oriented_a2a.relay` (or `ai_oriented_a2a.transport`)
explicitly.

## HTTP paths

| Path | Method | Behaviour |
| --- | --- | --- |
| `/a2a/message` | POST | The only write path. Same wire contract as the library. |
| `/health` | GET | Key-free, no-write liveness: HTTP 200, `Content-Type: text/plain; charset=utf-8`, body `ok\n`. No key required, quarantine untouched, no body parsed. |
| anything else | any | **404**. Includes `GET /` and `GET /.well-known/agent-card.json`. |

`GET /health` never counts against the per-IP write budget, because that budget
only counts `POST /a2a/message` requests.

## Bind address

The default bind is `127.0.0.1:8020`. The relay never defaults to `0.0.0.0`.
Exposure is the reverse proxy's job (see the Nginx section); tests and local
runs use `127.0.0.1` with `--port 0` to pick a free port.

## Flags and environment variables

Every flag has one environment variable; a flag overrides its variable when
both are set.

| CLI flag | Env var | Default | Meaning |
| --- | --- | --- | --- |
| `--host` | `A2A_RELAY_HOST` | `127.0.0.1` | Bind address |
| `--port` | `A2A_RELAY_PORT` | `8020` | Bind port |
| `--keys-file` | `A2A_RELAY_KEYS_FILE` | (required) | Path to the writer-keys JSON file |
| `--quarantine-dir` | `A2A_RELAY_QUARANTINE_DIR` | `/var/lib/a2a-relay/quarantine` | Directory for accepted external writes |
| `--read-timeout` | `A2A_RELAY_READ_TIMEOUT` | `15` | Forwarded to the library server idle read timeout (seconds) |
| `--request-timeout` | `A2A_RELAY_REQUEST_TIMEOUT` | `15` | Forwarded to the library wall-clock request timeout (seconds): total request duration from accept to reply |
| `--max-threads` | `A2A_RELAY_MAX_THREADS` | `32` | Forwarded to the library thread cap |
| `--per-ip-rate` | `A2A_RELAY_PER_IP_RATE` | `30` | Max `POST /a2a/message` requests per IP per window |
| `--per-ip-window` | `A2A_RELAY_PER_IP_WINDOW` | `60` | Per-IP window in seconds |
| `--global-volume` | `A2A_RELAY_GLOBAL_VOLUME` | `10000` | Max **accepted** (quarantined) writes per window |
| `--global-window` | `A2A_RELAY_GLOBAL_WINDOW` | `86400` | Global volume window in seconds |

`--read-timeout`, `--request-timeout`, and `--max-threads` are the hardened
server knobs of `ai_oriented_a2a.transport` (T1): the relay builds its server
with `_ThreadingA2AServer`, so a client that goes silent is cut off after
`read_timeout` seconds of no progress, a slow client that keeps sending bytes
is still cut off when the wall-clock `request_timeout` deadline expires (the
deadline starts at accept and covers the request headers, the body, and the
reply write), and a connection that arrives when `max_threads` handlers are
running is dropped instead of queued. There is no uncapped `HTTPServer`
anywhere in the relay.

The relay refuses to start when the keys file is missing, is not a file, or
contains no keys: a relay that would accept unsigned writes must not run.

## Keys file

A JSON object mapping **key id** (non-empty string) to **key material**
(non-empty string):

```json
{"writer-1": "dummy-key-1", "writer-2": "dummy-key-2"}
```

- Path from `--keys-file` / `A2A_RELAY_KEYS_FILE`, mode `0600`, owner
  `a2a-relay`.
- The wire protocol has no key-id field on the packet. Attribution is by
  verification: the relay tries `verify_message` against each configured key in
  file order and the first match wins; that key id is what gets logged and
  journalled.
- A packet that matches no key (an unknown key, or no signature at all) is not
  written: HTTP 200 with a legal rejected Absorption Result whose reason is
  exactly `signature verification failed`.
- Key material is never logged, never echoed in a reply, and never placed on a
  command line. Only the key id is logged.

### Why the keys are not in the EnvironmentFile

The systemd `EnvironmentFile` stores **paths and numeric settings**, including
`A2A_RELAY_KEYS_FILE`. It does not store HMAC secrets. Keeping the secrets in a
`0600` file avoids leaking them through `systemctl show` and through journald
expansion of `EnvironmentFile`, and it keeps `ExecStart` free of key
arguments (a command line is world-readable in `/proc`). Do not pass keys with
a flag: there is deliberately no such flag.

## Write-path order

`POST /a2a/message` runs the following order; nothing later happens if an
earlier step refuses.

1. **Library body cap** - the request must carry a valid `Content-Length` of at
   most 1 MiB. A missing, invalid, or too-large length gets HTTP **413** and a
   rejected Absorption Result whose reason starts with `payload_too_large:`
   (the library's own check and reason; the relay does not add a second cap).
   The body is not read.
2. **Per-IP rate limit** (application layer, in-process; a reverse proxy is not
   a substitute). Over budget: HTTP **429**, reason starting with
   `rate_limit: per-ip`, the request is **dropped** - not queued, not stored,
   body not read.
3. Parse JSON. Invalid JSON is HTTP **400** with reason `invalid json`, exactly
   as the library does it. Then the library version check.
4. **Signature attribution** with the configured key set (see above). No match:
   HTTP 200, reason `signature verification failed`, nothing stored.
5. **Content policy** - `content_policy_rejection(msg)` from
   `ai_oriented_a2a.content`, called **before any absorb or store**. Its result
   is returned unchanged (HTTP 200, reason starting with `content_policy:`) and
   **nothing** is written under the quarantine directory.
6. **Global volume cap** on accepted writes. Over budget: HTTP **429**, reason
   starting with `rate_limit: global_volume`, dropped and not stored. Only an
   accepted (soon to be quarantined) write consumes this budget.
7. **Store in the quarantine directory only**, atomically: a temp file in the
   same directory, then `os.replace`. The file name is `<packet id>.json` (a
   random id when the packet id is missing or not a plain safe token), holding
   the packet JSON only.
8. **Reply** with a legal Absorption Result: HTTP 200, `status=isolated`, reason
   starting with `quarantined:`. The packet is held for review and is **not** in
   the default corpus, which is why the status is `isolated` and not
   `absorbed`. When a writer key matched, the reply is signed with that same
   key.

## Quarantine layout

```
/var/lib/a2a-relay/quarantine/
  pkt-experience-7f3a.json     # one accepted packet, packet JSON only
  index.jsonl                  # optional journal, one line per stored packet
```

An `index.jsonl` line holds only time, source IP, key id, file name and packet
id - never key material and never the packet body:

```json
{"time": "2026-12-01T15:11:19+00:00", "source_ip": "203.0.113.9", "key_id": "writer-1", "file": "pkt-experience-7f3a.json", "packet_id": "pkt-experience-7f3a"}
```

The relay never writes into `A2A_EXPERIENCE_DIR` and never touches the default
`query_experience` corpus. **Operators must not point `A2A_EXPERIENCE_DIR` at
the quarantine directory**: quarantined packets are unreviewed external
content, and the relay is not a corpus loader.

## Effective client IP

The relay binds loopback and expects a reverse proxy in front of it. For the
per-IP limiter and for the access log:

- If the immediate peer address is `127.0.0.1` or `::1`, the relay trusts
  `X-Real-IP` when present, otherwise the first hop of `X-Forwarded-For`.
- Otherwise the relay uses the immediate peer address and ignores both headers,
  so a remote client cannot spoof them.
- A header value is used only when it parses as an IP literal; anything else
  falls back to the immediate peer address (this also keeps the log free of
  injected text).

## Logging

One access log line per request, at INFO, on the logger
`ai_oriented_a2a.relay`:

```
2026-12-01T15:11:19+00:00 a2a-relay ip=203.0.113.9 method=POST path=/a2a/message status=200 size=678 key=writer-1
```

Fields: ISO 8601 time with a numeric UTC offset, effective source IP, method,
path, HTTP status (`0` when the connection was cut before a reply), request size
(`Content-Length`, or `0` when absent), and the key id or `-`. The relay never
logs key material and never logs the packet JSON, at any level. The
`http.server` default `log_message` is overridden so no request is dumped to
stderr. A handler exception logs a short static message plus the exception
**type** only - not its text and no traceback.

`main()` configures INFO logging on the root logger for the console script. An
embedder that calls `make_relay_server` / `run` configures logging itself.

## Systemd

`deploy/a2a-relay.service` is the unit: `Type=simple`, `User=a2a-relay`,
`Group=a2a-relay`, `EnvironmentFile=/etc/a2a-relay/env`,
`ExecStart=/opt/a2a-relay/venv/bin/a2a-relay` (no key arguments),
`Restart=always`, `RestartSec=5`, plus hardening (`NoNewPrivileges`,
`ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`,
`ProtectKernelTunables`, `ProtectControlGroups`, `RestrictSUIDSGID`, empty
`CapabilityBoundingSet`, `LockPersonality`) and
`ReadWritePaths=/var/lib/a2a-relay`.

`deploy/env.example` is the example `EnvironmentFile`: variable names,
`A2A_RELAY_KEYS_FILE` as a **path**, numeric settings, no secrets. Copy it to
`/etc/a2a-relay/env`, keep it `0600` and owned by `a2a-relay`, and put the key
material only in the keys file (`0600`, owner `a2a-relay`).

## One-click install

`deploy/install-relay.sh` is meant to run **on the server**:

```sh
sudo ./install-relay.sh                      # installs ai-oriented-a2a==0.4.7 (once released)
sudo ./install-relay.sh 0.4.7
sudo ./install-relay.sh /tmp/ai_oriented_a2a-0.4.7-py3-none-any.whl
```

It creates the `a2a-relay` system user, creates `/opt/a2a-relay/venv` and
installs the package there, creates `/var/lib/a2a-relay/quarantine` and
`/etc/a2a-relay/`, installs the unit, and copies `env.example` to
`/etc/a2a-relay/env` **only if no env file exists yet** (an existing file is
never overwritten). It sets owners and modes, runs `systemctl daemon-reload`,
and enables the service. It does **not** force-start the service when the keys
file is missing: without keys the relay refuses to start anyway.

It does **not** configure Nginx, certbot, DNS or the firewall - another operator
owns the edge - and it never SSHes anywhere.

## Nginx in front

Proxy both paths to the relay, and nothing else:

```nginx
location = /a2a/message {
    proxy_pass http://127.0.0.1:8020;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    client_max_body_size 1m;
}

location = /health {
    proxy_pass http://127.0.0.1:8020;
    access_log off;
}
```

Keep the per-IP limiter in the relay as well: Nginx is not a substitute for the
application-layer budget, and the relay is the component that decides what gets
stored. Set `client_max_body_size 1m` so the proxy does not accept bodies the
relay will only reject with HTTP 413.

## Tests

`tests/interop/test_relay.py` covers the two paths, the 404s, attribution,
content policy, the per-IP and global limits, the 413, the quarantine-only
write, the log line and the server knobs. It binds `127.0.0.1` with `--port 0`
and uses temporary directories; nothing is written to `/var/lib/...`.

Run it with:

```sh
python -m pytest -q tests/interop/test_relay.py
```

## Checklist for operators

- [ ] Keys file exists, mode `0600`, owner `a2a-relay`, at least one key.
- [ ] `/etc/a2a-relay/env` holds paths and numbers only, mode `0600`.
- [ ] `ExecStart` has no key arguments.
- [ ] Bind stays `127.0.0.1:8020`; the proxy terminates TLS.
- [ ] `location = /health` and `location = /a2a/message` proxy to
      `http://127.0.0.1:8020`.
- [ ] `A2A_EXPERIENCE_DIR` does not point at the quarantine directory.
- [ ] Quarantine is reviewed by a human before anything else reads it.
