# Security Policy

## Threat model

This project runs two local components:

1. **MCP server** (Python) — called by an AI client over stdio or loopback HTTP.
2. **PTBuilder / Builder-MCP.pts** (JavaScript inside Packet Tracer) — polls the
   Python bridge and executes JavaScript in Packet Tracer's Script Engine.

The bridge can create devices, change links, send IOS commands, and read the
topology. Treat every connected client and every `.pts` extension as code with
the same privileges as Packet Tracer itself.

This project assumes a **single-user, local workstation**. Do not expose the
bridge or MCP HTTP transports to a LAN, VPN, container network, or the public
internet.

## `.pts` binary risk

`Builder-MCP.pts` is a compiled/packed Packet Tracer script module. It cannot be
fully audited from the binary alone, and PTBuilder currently has **no LICENSE
file**. The extension runs with Packet Tracer privileges, including:

- File Operations (used by the topology query)
- IPC and network information
- Changing network devices and CLI configuration
- UI operations

Mitigations:

- Use the caixax release only:
  <https://github.com/caixax/PTBuilder/releases/tag/release>
- Verify the SHA256 before installing:
  `4cf44c678ba17bc1d9a201f9c092855b2a5f5dd02a2c334d713315c7873b792a`
  (82,984 bytes)
- Review the public source and commit history:
  <https://github.com/caixax/PTBuilder> and
  <https://github.com/kimmknight/PTBuilder>
- Prefer a disposable VM or a lab machine for untrusted `.pkt` files.
- Do not redistribute the `.pts` file from this repository; it is not included
  and no license grants redistribution.

The upstream `Builder.pts` binary predates the auto-polling bridge (last repo
build 2026-03-29; polling source added 2026-05-20). Using that binary is not
enough for live automation. See `README.md`.

## Bridge hardening

The HTTP bridge binds only to `127.0.0.1` (`BRIDGE_HOST`) and defaults to port
`54321`.

| Endpoint | Default | Protection |
| --- | --- | --- |
| `GET /next` | enabled | Loopback only; used by the PT extension. |
| `GET /ping` | enabled | Loopback only. |
| `GET /status` | enabled | Loopback only; no secrets. |
| `GET /shutdown` | enabled | Loopback + per-process `X-Bridge-Token`. |
| `POST /queue` | **disabled** | 404 by default; token required if enabled. |
| `POST /result` | removed | No longer exposed. |

### Non-IOS device guard

Tools that send IOS CLI commands (`pt_ping`, `pt_traceroute`,
`pt_show_interfaces`, `pt_send_commands`, `pt_get_running_config`,
`pt_save_config`, and `pt_configure_ip`) read the live topology once and refuse
a device whose category is known to be non-IOS, such as a PC, laptop, server,
or printer. Sending a PC-PT to PTBuilder's `configureIosDevice` calls
`device.skipBoot()` on an object without that method, raises a TypeError, and
can stop bridge polling until the Packet Tracer dialog is closed. Known IOS
devices work unchanged; if the category cannot be read, the tool keeps the old
path and adds a warning. Use `pt_configure_pc` for PC addressing.

### `/queue`

The MCP server enqueues commands internally (`CommandQueue`), so `/queue` is
not needed for normal operation. If you must use it manually:

```bash
# Windows PowerShell
$env:PT_MCP_ALLOW_QUEUE="1"
$env:PT_MCP_QUEUE_TOKEN="replace-with-a-long-random-secret"
packet-tracer-mcp-enhanced
```

Then send the token in `X-Bridge-Token`:

```bash
curl -X POST http://127.0.0.1:54321/queue \
  -H "X-Bridge-Token: replace-with-a-long-random-secret" \
  -H "Content-Type: text/plain" \
  --data 'ipc.appWindow().setWindowTitle("test");'
```

If `PT_MCP_QUEUE_TOKEN` is not set, a random token is generated and written to
`%TEMP%\pt-mcp-bridge-<port>.queue.token` with mode `0600`. The token file is
removed on clean shutdown.

### `/shutdown`

`PTCommandBridge.start()` writes a random per-process token to
`%TEMP%\pt-mcp-bridge-<port>.shutdown.token` (mode `0600`). `GET /shutdown`
requires `X-Bridge-Token` (or `Authorization: Bearer ...`) and a loopback
client. `_kill_stale_server()` uses the same file to clean up a previous bridge
from this project. An old bridge that still has the open `/shutdown` endpoint
can be shut down for compatibility, but this version never exposes that open
endpoint itself.

### Origin and CORS

Requests with no `Origin` header (normal non-browser clients) are allowed.
Allowed browser origins are:

- `null` (file/custom-scheme webviews)
- `this-sm:`, `file:`, `qrc:`
- the exact Builder-MCP webview origin `pt-sm:` (case-sensitive exact match
  only; scheme only, no host)
- `http://127.0.0.1:<bridge-port>` and `http://localhost:<bridge-port>`

Any other `Origin` receives `403`. The bridge never emits
`Access-Control-Allow-Origin: *`; it echoes the exact allowed origin and sends
`Vary: Origin`.

The `pt-sm:` entry is based on live request capture: the Builder-MCP webview
sent `Origin: pt-sm:` on **5 of 5** observed `GET /next` requests. It is a
**single exact equality check**, not a prefix rule. Because the value contains
only the scheme, it does **not** distinguish one Packet Tracer extension from
another. Ordinary browser pages should not be able to load the `pt-sm:`
scheme, but this has not been tested. Values such as
`pt-sm://net.kimknight.ptbuilder`, `pt-sm://evil`, `pt-sm:/`, `pt-sm:x`,
uppercase `PT-SM:`, `pt-sm: ` (trailing space), and `pt-sm:.evil` are
rejected.

### Host header and DNS rebinding

Every request must carry a `Host` header naming the bridge itself:
`127.0.0.1:<port>`, `localhost:<port>`, or `[::1]:<port>`. A foreign Host, a
mismatched port, or a missing Host (for example a raw HTTP/1.0 request)
receives `403 host not allowed` before the Origin check and without CORS
headers. Missing Host is rejected rather than trusted because HTTP/1.1
clients, including Packet Tracer's webview, send it. Rejections are logged at
most once per 30 seconds per Host value and never include tokens.

### Rejected-origin logging

When an origin is rejected, the bridge logs at `INFO`:

- the rejected `Origin` value, truncated to at most 100 characters;
- the cumulative rejection count for that origin;
- no other headers and no token values.

Logging is rate-limited to at most **one line per 30 seconds per origin** so a
500 ms polling loop cannot flood the log. Counts still increase while logging
is suppressed.

### Forged Origin caveat

`Origin` is not authentication. A non-browser client can forge any header,
including `pt-sm:`. The origin allow-list only protects against browser pages,
CSRF, and DNS-rebinding style attacks. It does not replace:

- loopback-only binding;
- the queue token when `/queue` is enabled;
- the per-process `/shutdown` token;
- the local UI token.

### Residual risk: `Origin: null`

`Origin: null` remains allowed for compatibility with Packet Tracer
custom-scheme webviews that may send it; the observed Builder-MCP bridge
webview sent `pt-sm:`, not `null`. The same `null` value is sent by sandboxed
iframes and `data:` pages, so a malicious page can still reach the loopback
bridge while Packet Tracer and the MCP server are running.

What it can and cannot do:

- `/queue` is disabled by default; if enabled, it requires a token.
- `/shutdown` requires the per-process token.
- `/next` and `/status` are read-only, but they have no token. A sandboxed
  page could read queued commands or drain `/next`, causing lost commands.
  This is a low-to-medium local risk, not remote code execution.

Mitigations:

- Keep `/queue` disabled unless you actively need it.
- Close Packet Tracer/the MCP server when not in use.
- Do not browse untrusted pages while the bridge is active.
- Do not remove `null` from the allow-list without confirming that every
  Packet Tracer integration you use still polls. The observed Builder-MCP
  webview uses `pt-sm:`, but other custom-scheme webviews may send `null`;
  removal requires explicit approval and a live test.

### Request limits

`POST /queue` reads at most **64 KiB** and rejects larger bodies with `413`.
Bodies above **1 MB** are not read and the connection is closed. This prevents
local memory exhaustion from a broken or hostile client.

## MCP HTTP transports

- `stdio` is the default and recommended local transport.
- `sse`/`http` and `streamable-http` bind to `127.0.0.1` by default.
- If you change `--host` to a non-loopback address, add your own authentication
  and network firewall. The MCP protocol itself does not authenticate local
  clients.

## Export path safety

`pt_export_topology` writes only inside `PT_MCP_EXPORT_DIR` (default
`./exports`). Absolute paths or `..` paths outside that root are rejected.
Filenames are sanitized to `[A-Za-z0-9._-]`.

## Local startup-config files and logs

`pt_push_startup_config` / `pt_push_startup_config_all` read local
`<config_dir>/<Device>.txt` files. The default root is `./configs-test` or
`PT_MCP_CONFIG_DIR`. Guards:

- Device names are validated; path separators, `..`, NUL, and reserved Windows
  names are rejected.
- The resolved file must stay inside the resolved `config_dir`. Symlinks that
  point outside the root are rejected, as are symlinks that resolve to a
  non-`.txt` file.
- Only regular `.txt` files up to 256 KiB are accepted; decoding is UTF-8.
- The tool sends config lines to the Packet Tracer CLI. It does not execute
  file content as Python or JavaScript.
- Dry-run is the default and does not call the bridge. Live mode checks the
  bridge watchdog before each device and each line.
- `write memory` runs only in live mode, only when every sent line returned
  `first == 0`, and only after the device returns to `enable`.
- Per-device logs go to `dev-test/logs` or `PT_MCP_LOG_DIR`. Logs are
  best-effort redacted for common secret keywords, but may still contain
  sensitive configuration. Restrict access to the log directory.
- The push tool does not call `getIpcTerminalLine()` or `webview.show()`.
  Slow/throttled polling stops the batch with a manual remediation hint.

The optional local UI (below) follows the same loopback, token, origin,
dry-run, and masking rules. It is disabled by default.

## Read-only show tool (`pt_run_show`)

`pt_run_show` is an allowlisted read-only command surface, not a general CLI
or JavaScript runner.

- Only commands beginning with `show ` (case-insensitive) are accepted.
  `|`, `;`, newline/CR, other control characters, commands longer than 200
  characters, and `show tech`/`show tech-support` are rejected before any
  bridge call. This limits CLI chaining and unbounded output.
- The target must exist and be an IOS category. PC/server devices are refused
  with `gunakan pt_configure_pc`.
- It uses the same bounded precondition as startup-config push and a 15 s
  per-command timeout, then calls `enter_command(..., "enable")`.
- It shares the push lock with `pt_push_startup_config`. A concurrent
  operation receives a clear `[409]` busy status.
- Output is capped at 256 KiB. A `--More--` marker or truncation is reported
  as `output_tidak_lengkap`, not success.
- `mask_secrets=True` is the default and uses the existing line-based
  password/secret/key/community masking. `mask_secrets=False` returns raw
  output and can expose credentials in the MCP client, session transcript, or
  logs. Use it only when required.
- The tool does not write output to a repo file and does not call
  `getIpcTerminalLine()` or `webview.show()`.
- `ping` and `traceroute` are not part of this allowlist.

## Local web UI (optional)

The UI is off by default. It starts only through `pt_ui_start` or the `--ui`
flag. It is a separate HTTP listener on `127.0.0.1` (default `8765`), not the
bridge on `54321`, and it runs in the MCP process so it can share the existing
`CommandQueue` and push lock. The browser is a separate process.

Controls:

- Bind only `127.0.0.1`. If the port is already in use, startup fails with a
  clear error. There is no fallback to another interface or random port.
- A random token is generated per start. It is printed to **stderr** (never
  stdout) and returned by `pt_ui_start`; it is not written to a repo file or
  log. Every `/api/*` request must send `X-UI-Token`; a query-string token is
  ignored. Missing/wrong token = 401.
- `GET /` and `/static/*` serve only the static shell/assets, which contain no
  device data. They still require a valid `Host`. All API responses require a
  token.
- Host is allow-listed to `127.0.0.1:<port>` and `localhost:<port>`. Origin, if
  present, must be exactly `http://127.0.0.1:<port>` or
  `http://localhost:<port>`. No `Access-Control-Allow-Origin` header is sent;
  foreign origins are rejected. This mitigates DNS rebinding and CSRF.
- State-changing endpoints are POST only; GET push returns 405. Live push
  additionally requires `confirm=true`; without it the request is rejected
  with 400. JSON bodies are limited to 16 KiB, and unknown fields such as
  `config_dir`/`path` are rejected with 400.
- `config_dir` is server-side (`PT_MCP_CONFIG_DIR` or default). The UI never
  supplies a path. Device names come from the live topology and pass the
  existing name/path validation.
- One `asyncio.Lock` is shared by the UI and the MCP `pt_push_startup_config`
  tools. UI handlers schedule push coroutines onto the MCP event loop with
  `run_coroutine_threadsafe`; the lock is only acquired on that loop. A second
  push gets 409.
- Results are masked for `password`, `secret`, `key`, and `community` before
  reaching the UI; absolute server paths are replaced with `[server path]`.
  Per-device logs use the same masking.
- CSP (`default-src 'self'`), `X-Frame-Options: DENY`, `nosniff`, and
  `Referrer-Policy: no-referrer` are set. There are no CDN/external assets.
- `first=0` in the UI means only that the command was accepted; verify effects
  with show commands.

Known issue after Packet Tracer restart:

- The extension recreates the MCP Bridge webview hidden. QtWebEngine throttles
  it to about one poll per minute, so the UI can show 503/slow.
- The tool and UI never call `webview.show()`. Operator recovery is a one-time
  `mcpBridge.webview.show()` through the existing bridge queue, followed by
  waiting for `last_poll_ago < 2s` stable for at least 30 seconds. Do not call
  `hide()` afterward, and do not repeat blindly if it fails.
- A future extension change to keep the webview active is a separate
  follow-up and requires approval; it is not part of this change.

Limitations:

- The UI server stops when the MCP process stops. A separate OS process would
  require additional local IPC and is not part of this design.
- The token is lost on restart; copy it from stderr/`pt_ui_start`.
- The UI is single-user, local-only, and must never be exposed to a LAN, VPN,
  container network, or the internet.

## Dependency and supply-chain notes

- `mcp>=1.0,<3` is required; mcp 2.x support is verified.
- Install from a pinned/committed lock file or a wheel you built yourself.
- Do not run `pip install` from untrusted indexes.
- The project does not execute arbitrary HTTP URLs, fetch remote scripts, or
  download `.pts` binaries at runtime.

## Reporting a vulnerability

Do not open a public issue with an exploit payload against a live classroom
network. Report privately to the repository maintainer with:

- affected version/commit
- steps to reproduce
- whether the issue affects the Python bridge, the `.pts` extension, or both
- any proposed mitigation

## Secure deployment checklist

- [ ] Packet Tracer and the MCP server run on a trusted local machine.
- [ ] Only loopback addresses are exposed.
- [ ] `/queue` remains disabled unless actively needed.
- [ ] `Builder-MCP.pts` SHA256 is verified.
- [ ] The PT file is a scratch/lab file, not a graded production file.
- [ ] MCP client config points to the intended virtualenv and repository.
- [ ] `PT_MCP_CONFIG_DIR` points to a trusted directory with reviewed configs.
- [ ] Startup-config push was dry-run first; live `write memory` was intentional.
- [ ] Push logs are protected; they may contain config lines or secrets.
- [ ] Logs do not contain tokens or `.pts` binary data.
- [ ] The UI is used only on loopback with its per-start token.
- [ ] UI port conflicts fail closed; no alternate bind/port is used.
- [ ] UI result/log secrets and absolute paths are masked.
