# Packet Tracer MCP Enhanced

An enhanced MCP server for **Cisco Packet Tracer 8.x/9.x** with real live
topology queries, validation, safe link fixes, export artifacts, and hardened
loopback bridge defaults.

> **Provenance:** this project is derived from and inspired by
> [`caixax/packet-tracer-mcp`](https://github.com/caixax/packet-tracer-mcp)
> and [`Deiviidsito/MCP_Packet_Tracer`](https://github.com/Deiviidsito/MCP_Packet_Tracer).
> It is not affiliated with Cisco, NetAcad, or either upstream project.
> The original caixax code is MIT-licensed; see `LICENSE` and
> `THIRD_PARTY_NOTICES.md`.

## What is this project?

This is an **MCP server for AI agents**, not a Packet Tracer replacement. It
lets an agent create and inspect a live topology, validate it, export it, and
push `<Device>.txt` startup-config files through a local loopback bridge.
Packet Tracer must be open; the in-PT automation layer is a separate
third-party extension called **PTBuilder**.

Typical use: ask your MCP client to build a lab, verify the links, push a saved
startup config to a set of IOS devices, and export a diagram/table for review.
The server does not modify the Packet Tracer application or bypass its UI.

## What is different from the original clone?

- Works with **MCP Python SDK 1.x and 2.x** (`mcp>=1,<3`) through a small
  compatibility shim.
- **Real topology query** through Packet Tracer's IPC API: devices, models,
  positions, ports, link status, remote endpoints, and cable types.
- **No fake empty topology**: a disconnected bridge returns a clear error.
- **Bridge status tool** and hardened HTTP bridge:
  - binds only to `127.0.0.1`
  - `/queue` is disabled by default and token-gated when enabled
  - `/shutdown` requires a per-process secret token
  - browser Origin allow-list, no wildcard CORS
- **Validation and safe auto-fix**: detects isolated devices, duplicate names,
  connected-but-down links, and can dry-run/apply `no shutdown` only.
- **Export artifacts**: JSON, Markdown, and Mermaid, optionally written inside a
  restricted export directory.
- **Safe bulk startup-config push**: dry-run by default, one explicit-mode CLI
  line at a time, per-line `first` status, watchdog, and full running-config
  verification.
- **Planning prompts** and template preview without touching Packet Tracer.
- **Pytest regression tests** for parsing, topology query errors, validation,
  exporters, config generation, and bridge security.
- **Stdio and HTTP transports**: `stdio`, `sse`/`http`, and `streamable-http`.
- **Optional local UI** for bulk startup-config push, on `127.0.0.1` with a
  per-start token.

> **Warning:** Do not run `pt_clear_topology` or
> `pt_fix_topology(confirm=True)` on an important or graded `.pkt` file.
> Always work on a copy or scratch file. These tools can change the topology
> and send `no shutdown` to ports that are down.

## Requirements

- Python 3.11+
- Cisco Packet Tracer 8.x or 9.x
- **Builder-MCP.pts** installed in Packet Tracer (auto-polling build) with the
  Builder webview shown via `mcpBridge.webview.show()` after each PT restart
  (see [Packet Tracer extension](#packet-tracer-extension))
- Any MCP client: OpenCode, Claude Code/Desktop, Cursor, Cline, etc.

### Packet Tracer extension

The bridge requires a PTBuilder build with the auto-polling HTTP bridge.

- Preferred: download `Builder-MCP.pts` from the caixax fork release:
  <https://github.com/caixax/PTBuilder/releases/tag/release>
- SHA256 of the audited asset:
  `4cf44c678ba17bc1d9a201f9c092855b2a5f5dd02a2c334d713315c7873b792a`
  (file size 82,984 bytes)
- The upstream `kimmknight/PTBuilder` source gained auto-polling on
  **2026-05-20**, but the upstream `Builder.pts` binary in the repository was
  last rebuilt on **2026-03-29** and therefore predates polling. Do not assume
  an old upstream binary will connect.
- This repository does **not** redistribute any `.pts` binary. PTBuilder has no
  license file at the time of audit; use the release link and verify the hash
  yourself. See `SECURITY.md` before installing any binary extension.
- `Builder-MCP.pts` is **third-party work by the PTBuilder authors, not my
  work**. It is not included in this repository, wheel, sdist, or GitHub release
  assets. Both upstream repositories report `license: null`, so this project
  does not redistribute the binary.

Install steps:

1. Packet Tracer → **Extensions → Scripting → Configure PT Script Modules**
2. **Add** the downloaded `Builder-MCP.pts`
3. Set it to **On Startup** and click **OK**
4. Restart Packet Tracer
5. Open **Extensions → Builder Code Editor**, paste
   `mcpBridge.webview.show()`, and click **Run**. Leave the Builder window
   open. This makes the bridge webview active instead of hidden and throttled.
6. Verify the bridge with
   `curl http://127.0.0.1:54321/status`; wait until `connected` is `true` and
   `last_poll_ago` stays below 2 seconds.

> Step 5 is needed once after every Packet Tracer restart, not every time you
> start OpenCode. If the Builder window is already open and `/status` is
> healthy, do not run `show()` again.

### What is Packet Tracer Builder? (third-party)

> Adapted from the upstream PTBuilder README:
> <https://github.com/kimmknight/PTBuilder>. PTBuilder is a separate
> third-party project by Kim Knight; it is not part of this repository.

> **NEW:** Check out the cisco-pt-mcp extension: Have AI create your Packet
> Tracer networks! Open source! <https://muhammadbalawal.github.io/cisco-pt-mcp/>

Packet Tracer Builder is an extension that allows you to use JavaScript code to
create networks. It provides a code editor window and a set of simple functions
that can be called to create, configure, and link devices.

For example:

```js
addDevice("R1","2911",100,100);
addDevice("S1","2960-24TT",200,100);
addDevice("PC1","PC-PT",300,100);
addLink("R1","GigabitEthernet0/1","S1","GigabitEthernet0/1", "straight");
addLink("S1","FastEthernet0/1","PC1","FastEthernet0", "straight");
```

Produces: ![PTBuilder screenshot 1](https://raw.githubusercontent.com/kimmknight/PTBuilder/main/screenshot1.jpg)

You can also use loops and other JavaScript features to automate it. For
example, to create 10 switches:

```js
for (let n=1; n <= 10; n++) {
    addDevice("S" + n,"2960-24TT",n * 100,100);
}
```

Produces: ![PTBuilder screenshot 2](https://raw.githubusercontent.com/kimmknight/PTBuilder/main/screenshot2.jpg)

Screenshots are hotlinked from the upstream PTBuilder repository.

**But why???** This was dreamt up as a method to allow AI to automate the
creation of Packet Tracer networks.

**Upstream installation (original `Builder.pts`):**

1. Download [Builder.pts](https://github.com/kimmknight/PTBuilder/blob/main/Builder.pts).
2. In Packet Tracer, click **Extensions → Scripting → Configure PT Script Modules**.
3. Click the **Add...** button and locate `Builder.pts`.
4. Click **Start** to make PTBuilder available immediately.

**Use:** once installed, open the code editor at
**Extensions → Builder Code Editor**.

**Documentation:** [PTBuilder Wiki](https://github.com/kimmknight/PTBuilder/wiki).

> **For this project:** the original upstream `Builder.pts` binary does **not**
> contain the auto-polling MCP bridge. Use `Builder-MCP.pts` from the caixax
> fork release for live MCP automation. The upstream instructions above explain
> what PTBuilder is; they are not the recommended MCP setup.

## Install

```bash
git clone https://github.com/Aldo-kristian/packet-tracer-mcp-enhanced
cd packet-tracer-mcp-enhanced
python -m venv .venv
# Windows:
.venv\Scripts\python.exe -m pip install -e ".[dev]"
# macOS/Linux:
# .venv/bin/python -m pip install -e ".[dev]"
```

Run the diagnostic (it starts the bridge and waits for Packet Tracer):

```bash
.venv\Scripts\python.exe scripts/check_live_topology.py
```

If the OpenCode MCP server already owns port `54321`, use the MCP tools instead
of the diagnostic, or pass `--force` to replace the bridge.

## OpenCode configuration

### V2 (recommended)

Generate a config with the correct absolute Python and working directory:

```bash
.venv\Scripts\python.exe -m packet_tracer_mcp.config_gen --version v2 --output opencode.mcp.json
```

Or copy this shape into your project `opencode.json` (replace paths and merge
with existing settings):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "timeout": {
      "startup": 45000
    },
    "servers": {
      "packet-tracer": {
        "type": "local",
        "command": [
          "C:/path/to/packet-tracer-mcp-enhanced/.venv/Scripts/python.exe",
          "-m",
          "packet_tracer_mcp.server"
        ],
        "cwd": "C:/path/to/packet-tracer-mcp-enhanced",
        "environment": {
          "PYTHONUTF8": "1",
          "PYTHONUNBUFFERED": "1"
        },
        "protocol": "legacy",
        "codemode": true
      }
    }
  }
}
```

`protocol: "legacy"` avoids waiting for the 2026-07-28 discovery probe on
servers that only speak the classic MCP handshake.

### V1 (compatibility)

```json
{
  "mcp": {
    "packet-tracer": {
      "type": "local",
      "command": [
        "C:/path/to/packet-tracer-mcp-enhanced/.venv/Scripts/python.exe",
        "-m",
        "packet_tracer_mcp.server"
      ],
      "cwd": "C:/path/to/packet-tracer-mcp-enhanced"
    }
  }
}
```

OpenCode V1 ignores the newer `mcp.servers`/`protocol` fields. Configuration
changes in OpenCode V2 apply live; use `/reload` if the MCP server does not
reconnect.

### Claude Desktop / Claude Code

Claude Desktop `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "packet-tracer": {
      "command": "C:/path/to/.venv/Scripts/python.exe",
      "args": ["-m", "packet_tracer_mcp.server"],
      "cwd": "C:/path/to/packet-tracer-mcp-enhanced"
    }
  }
}
```

Claude Code:

```bash
claude mcp add packet-tracer -- /path/to/.venv/bin/python -m packet_tracer_mcp.server
```

## Run manually

```bash
# Default: stdio (for MCP clients)
packet-tracer-mcp-enhanced

# Legacy HTTP+SSE on http://127.0.0.1:3000/sse
packet-tracer-mcp-enhanced --transport sse --host 127.0.0.1 --port 3000

# Modern Streamable HTTP on http://127.0.0.1:3000/mcp
packet-tracer-mcp-enhanced --transport streamable-http --port 3000
```

The HTTP transports bind to `127.0.0.1` by default. Do not expose them or the
PT bridge to untrusted networks.

Environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `PT_MCP_BRIDGE_PORT` | `54321` | Packet Tracer bridge port. |
| `PT_MCP_ALLOW_QUEUE` | `0` | Enables the manual `/queue` endpoint. |
| `PT_MCP_QUEUE_TOKEN` | generated | Token required for `/queue` when enabled. |
| `PT_MCP_EXPORT_DIR` | `./exports` | Root for `pt_export_topology` file output. |
| `PT_MCP_CONFIG_DIR` | `./configs-test` | Root for `<Device>.txt` startup-config files. |
| `PT_MCP_LOG_DIR` | `dev-test/logs` | Per-device push logs. |
| `PT_MCP_UI_PORT` | `8765` | Local UI port when `--ui` or `pt_ui_start` is used. |
| `PT_MCP_POLL_THRESHOLD_SECONDS` | `5` | Watchdog threshold for bridge polling. |
| `PT_MCP_COMMAND_TIMEOUT_SECONDS` | `15` | Per-command result timeout. |
| `PT_MCP_PRECONDITION_ATTEMPTS` | `5` | Max login precondition attempts. |

## Startup-config import note (experimental)

`CiscoDevice.setStartupFile()` was tested on Packet Tracer 9.0.1 with a local
Windows config path. It stored a file pointer (`getStartupFile()` returned the
path), did not change `show running-config`, and after reload left the router
at the `logout` prompt instead of applying the config. It is therefore marked
**tried, does not work** as an import mechanism in the current testing notes.
Bulk push uses per-line CLI delivery (`enterCommand` with an explicit mode) and
full running-config verification instead. The full experiment notes were kept
in the development workspace and are not shipped in this repository.

## Tools

### Devices and links

| Tool | Description |
| --- | --- |
| `pt_add_device` | Add a device and verify it appears. |
| `pt_remove_device` | Remove a device and verify it is gone. |
| `pt_move_device` | Move a device and verify coordinates. |
| `pt_rename_device` | Rename a device and verify uniqueness. |
| `pt_list_devices` | List live devices with model/category/position. |
| `pt_get_device_info` | Details and per-port link status. |
| `pt_connect` | Create and verify a cable. |
| `pt_disconnect` | Delete and verify a cable. |
| `pt_list_connections` | List live cables and cable types. |

### Topology and validation

| Tool | Description |
| --- | --- |
| `pt_query_topology` | Full live topology JSON. |
| `pt_export_topology` | JSON/Markdown/Mermaid, optionally write to `exports/`. |
| `pt_validate` | Errors/warnings for duplicates, orphans, down links. |
| `pt_fix_topology` | Dry-run or apply safe `no shutdown` fixes. |
| `pt_list_templates` | List topology templates. |
| `pt_plan_template` | Preview a template plan + PTBuilder script, no changes. |
| `pt_apply_template` | Apply a template (optional clear-first). |
| `pt_clear_topology` | Destructive clear, requires `confirm=True`. |

### Configuration

| Tool | Description |
| --- | --- |
| `pt_send_commands` | Send IOS CLI commands. |
| `pt_configure_ip` | Interface IP + `no shutdown` shortcut. |
| `pt_configure_pc` | PC/laptop/server IP, gateway, DNS, DHCP. |
| `pt_save_config` | `copy running-config startup-config`. |
| `pt_get_running_config` | Request `show running-config`. |
| `pt_run_show` | Read-only allowlisted `show` command with masking and output cap. |
| `pt_show_interfaces` | Request `show ip interface brief`. |
| `pt_ping` | Request a ping. |
| `pt_traceroute` | Request a traceroute. |
| `pt_push_startup_config` | Bulk push one `<Device>.txt`; dry-run by default. |
| `pt_push_startup_config_all` | Push all matching IOS devices or an `only` subset. |

### Bulk startup-config push

- Input: `<config_dir>/<Device>.txt`, UTF-8, maximum 256 KiB. `config_dir`
  defaults to `./configs-test` or `PT_MCP_CONFIG_DIR`. Device names are
  validated; path traversal and symlinks escaping `config_dir` are rejected.
- `dry_run=True` is the default. Offline dry-run makes **no bridge/Packet
  Tracer calls** and prints every line with its line number, mode, action,
  flag, and command. It works without Packet Tracer.
- `live_topology=True` (dry-run only) reads the live topology read-only to
  detect PC/server devices and missing/extra config files. It never sends
  config commands.
- Dry-run checks structure and classification, **not value validity**. For
  example, `ip address 10.198.198.999 255.255.255.255` is classified as a
  sub-mode `ip address` line, but only the device rejects it with
  `first != 0` during live push. Use live push + `first` status for semantic
  validation.
- Live mode sends one line at a time with an explicit mode:
  - global config commands -> `"global"` (PT auto-exits sub-modes)
  - sub-mode commands -> `""` (current mode)
  - `exit`/`end` -> `""`
- `first == 0` means accepted; any other `first` is a failure. One failed line
  does not stop later lines or later devices.
- `first=0` only means the command was accepted. In PT 9.0.1 testing,
  `erase startup-config` and `write erase` both returned `first=0` without
  deleting the startup config (verified with `show startup-config`). The
  startup config only disappeared when Packet Tracer restarted without
  saving. A device reload can therefore show the old startup config again;
  do not rely on erase commands in this environment. Always verify the
  intended effect with a follow-up show command.
- Global/sub-mode classification uses two extensible tables. Unknown lines in
  a sub-mode are **not sent** and reported as `mode tidak pasti`; unknown lines
  in global config are sent with the `dugaan` flag.
- Interactive commands such as `banner`, `crypto key generate rsa`, `copy`,
  `erase`, `reload`, and `setup` are skipped and reported. They are a known
  limitation; enter them manually.
- After the lines, the tool runs `show running-config` (full output, filtered
  in Python). Missing lines are **warnings**, not failures, because defaults,
  encrypted values, and abbreviations may not match textually.
- `write_memory=True` is the default, but `write memory` only runs in live
  mode when every line returned `first == 0` and the device returned to
  `enable`.
- The watchdog stops a batch when polling disappears or slows down. It
  reports completed, current, and remaining devices and suggests checking the
  hidden Builder-MCP webview. The tool never calls `webview.show()` itself.
- Logs are written to `<log_dir>/<Device>.log` (`dev-test/logs` by default).
  Logs can contain config lines and secrets; protect them accordingly.
- Live push throughput in PT 9.0.1 is roughly **0.5 s per line** (401 lines
  took about 208 s in the large-output test). Prefer one device per call, not
  an entire campus in one call; long calls risk MCP client timeouts.

### Read-only show commands (`pt_run_show`)

`pt_run_show(device, command, mask_secrets=True)` runs one allowlisted
read-only command on an IOS device (router/switch/L3).

- The command must start with `show ` (case-insensitive). The tool rejects
  `|`, `;`, newline/CR, other control characters, commands longer than 200
  characters, and `show tech`/`show tech-support`.
- The device must exist and be IOS; PC/server is skipped with
  `gunakan pt_configure_pc`.
- It uses the same precondition as startup-config push (logout, `[yes/no]`,
  `user -> enable`, bounded attempts, and `end` for stale config mode) and
  sends through `enter_command(..., "enable")` with a 15 s timeout.
- It shares the push lock. A concurrent push/show returns a clear `[409]`
  busy status instead of interleaving.
- Possible statuses: `ok`, `timeout`, `output_tidak_lengkap`, `gagal`,
  `gagal_precondition`, `device_tidak_ada`, `bukan_ios`, `ditolak`, `sibuk`.
- A `--More--` marker or truncation is reported as `output_tidak_lengkap`,
  never as `ok`.
- Output is capped at 256 KiB with an explicit marker. Live testing proved
  **38,533 characters** complete with no `--More--` (ZZ-SW 3560-24PS with a
  ~38 KB config). The 256 KiB cap itself has not been reached in live tests.
- `mask_secrets=True` (default) redacts lines containing password, secret,
  key, or community using the existing masking function. `mask_secrets=False`
  returns raw output and can expose credentials; use it only when required.
- `ping` and `traceroute` are not supported by this tool. Use the existing
  `pt_ping`/`pt_traceroute` tools, which do not capture command output.

### Local UI (optional)

The UI is **off by default**. Start it with the `pt_ui_start` tool or with
`--ui --ui-port 8765`. It runs a second local HTTP listener on
`127.0.0.1:8765` (separate from bridge `54321`) inside the MCP process,
sharing the same `CommandQueue` and push lock. The browser is a separate
process. The bridge `/queue` policy is unchanged.

- The random token is printed to **stderr** and returned by `pt_ui_start`.
  It is never printed to stdout and is not written to a repo file/log.
- Open `http://127.0.0.1:8765/`, paste the token, then Refresh.
- The static shell and `/static/*` require a valid Host but no token; every
  `/api/*` request requires `X-UI-Token` (not a query string).
- Dry-run is **on** by default. `write_memory` is **off** by default and is a
  separate toggle. Live push requires explicit UI confirmation and an API
  `confirm=true` parameter; live requests without it get 400.
- Device list comes from the live topology; config files are matched
  server-side. The UI never sends a path. PC/server rows show
  `gunakan pt_configure_pc`.
- Host and Origin are allow-listed; there is **no CORS**. State-changing
  endpoints are POST only. A second concurrent push returns 409.
- The result panel uses the same push tool output, with secrets
  (`password`, `secret`, `key`, `community`) and absolute server paths
  masked.
- If the bridge is disconnected/slow, the UI shows it and the batch stops.
  The UI never calls `webview.show()`.
- Port in use fails with a clear error; there is no fallback to another port
  or interface.

### Known issue: hidden bridge webview after PT restart

After Packet Tracer restarts, `Builder-MCP.pts` creates its MCP Bridge webview
hidden again. QtWebEngine throttles that hidden webview to roughly one poll per
minute, so `/status` shows disconnected/slow and the UI returns 503.

- The tool and UI **never** call `webview.show()`.
- Operator recovery (one time per PT restart, not from the tool/UI):
  1. Check `/status`.
  2. In Packet Tracer, open **Extensions → Builder Code Editor**, paste
     `mcpBridge.webview.show()`, and click **Run** (or send it once through the
     existing bridge queue, as in Stage 3).
  3. Leave the Builder window open. Do **not** call `hide()` afterward.
  4. Wait until `last_poll_ago < 2s` stays stable for at least 30 seconds.
  5. If it does not recover, stop and report; do not repeat blindly.
- A future `Builder-MCP.pts` change could keep the webview active so this
  manual recovery is not needed. That changes the core extension and requires
  separate approval; it is not implemented here.
- The bridge accepts the **exact** observed Builder-MCP webview origin
  `pt-sm:` (case-sensitive, scheme only, no host; measured on 5 of 5
  `GET /next` requests). This value does not distinguish one Packet Tracer
  extension from another. Ordinary browser pages should not be able to load
  the `pt-sm:` scheme, but this is untested. Lookalike values such as
  `pt-sm://net.kimknight.ptbuilder`, `pt-sm://evil`, `pt-sm:/`, `pt-sm:x`,
  `PT-SM:`, `pt-sm: ` (trailing space), and `pt-sm:.evil` are rejected with
  403 before `/next` updates `last_poll_ago`. Rejections are logged at `INFO`
  at most once per 30 seconds per origin. A non-browser client can forge
  `Origin`; the allow-list only protects against browser pages. If `/status`
  shows `last_poll_ago:null`, check the bridge log for
  `Bridge rejected Origin ...`; do not broaden the allow-list. For this
  origin-only fix, the MCP server/OpenCode must be restarted so it loads the
  new rule; Packet Tracer does not need a restart for the origin rule itself.

### Bridge

| Tool | Description |
| --- | --- |
| `pt_bridge_status` | Bridge/PT polling state, queue policy, hint. |
| `pt_bridge_bootstrap` | Manual bootstrap snippet for old PTBuilder binaries only. |
| `pt_ui_start` | Start the optional local UI listener on `127.0.0.1`; prints token to stderr and returns URL + token. |

> CLI output capture is limited by the PTBuilder bridge. Inspect Packet Tracer
> for exact `show`/ping output when the tool reports that no output was
> returned.

## Prompts

MCP prompts are available as client commands (for example
`/packet-tracer:plan_topology` in OpenCode):

- `plan_topology` — turn requirements into a device/link/addressing/config plan.
- `review_topology` — inspect live devices, validate, dry-run fixes, and export.

## Example prompts

```text
Use pt_bridge_status, then plan a small LAN with one router, one switch,
and three PCs on 192.168.10.0/24. Preview it with pt_plan_template first.
Do not apply anything until I confirm.
```

```text
Query the live topology, validate it, and export a Markdown table and a
Mermaid diagram. Investigate any connected-but-down links.
```

## Troubleshooting

**Bridge disconnected after Packet Tracer restart**
- Open **Extensions → Builder Code Editor**, run `mcpBridge.webview.show()`,
  and leave the window open.
- Wait until `/status` shows `connected: true` and `last_poll_ago < 2`.
- Run it once per PT restart. Do not call `hide()` and do not repeat `show()`
  in a loop.

**`PTBuilder is not polling`**
- Check `Extensions → Scripting → Configure PT Script Modules`; the module must
  be **On Startup**.
- Restart Packet Tracer. QtWebEngine can suspend the hidden bridge webview.
- Verify the extension is the caixax auto-polling build, not the older upstream
  binary.

**`Topology query timed out`**
- Confirm the module's **File Operations** security privilege is enabled.
- Restart Packet Tracer, then call `pt_bridge_status`.
- Run `scripts/check_live_topology.py` when the OpenCode MCP server is stopped.

**`Port 54321 already in use`**
- Another MCP server or an old bridge process is running.
- Stop the other process, or let this server replace a stale bridge on startup.
- Use `PT_MCP_BRIDGE_PORT` for isolated tests.

**`ModuleNotFoundError: mcp.server.fastmcp`**
- You are running an old copy against mcp 2.x. This project supports both via
  `packet_tracer_mcp.compat`.

**Tools appear but return no devices**
- Verify the bridge is connected with `pt_bridge_status`.
- Do not trust empty results: a disconnected bridge returns an explicit error.

## Limitations

- **No full parity with upstream.** This is not a complete replacement for
  `Deiviidsito/MCP_Packet_Tracer`. Missing features are listed in the Roadmap.
- `CiscoDevice.setStartupFile()` is **rejected/has no effect** for config
  import on PT 9.0.1. Bulk push uses line-by-line CLI, not the startup-file API.
- `first == 0` only means the command was **accepted**. Semantic errors can
  still return 0; verify the effect with `show`/running-config.
- **Ping/traceroute through `pt_run_show` was tested live (ZZ-TEST/ZZ-R2):**
  ping returned empty output and traceroute was only partial even with
  `first=0`, so neither is supported; the probe results are on the unmerged
  `feat/pt-run-show-ping` branch.
- `erase startup-config` and `write erase` return `first=0` but **do not
  remove** the startup config on PT 9.0.1. Do not rely on erase commands in
  this environment.
- **Dry-run only checks structure/classification**, not value validity.
  Semantic validation happens during live push (see the `first` status).
- The verifier may warn about harmless PT quirks: `vlan 10` on SW1 does not
  appear in running-config, `interface range` is expanded into individual
  interfaces, and default `no shutdown` is not always shown. These warnings
  are **not** automatically suppressed yet.
- **Known issue: webview throttling:** after a PT restart, the bridge webview
  can be hidden and throttled by QtWebEngine. The tool/UI does not call
  `webview.show()`; manual recovery is described in the Known issue section.
- The local UI is single-user on `127.0.0.1`; the token is lost when MCP
  restarts and the UI stops when the MCP process stops.
- Push logs can contain config/sensitive data; redaction is best-effort.

## Roadmap

Not implemented; do not claim these as existing features:

- Natural-language prompt parser/planner (equivalent to `pt_prompt_plan`).
- Preset library for CCNA/CCNP scenarios.
- OSPF/VLAN/NAT/ACL config templates.
- Project persistence/undo and push history.
- Verifier rules to suppress PT quirks (SW1 VLAN 10, interface range, default
  `no shutdown`) after verification.
- Release publishing to TestPyPI/PyPI after review and stable CI (see
  `RELEASE.md`).

## Development

```bash
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m build
.venv\Scripts\python.exe -m ruff check .
```

Live read-only check on a Packet Tracer scratch topology:

```bash
.venv\Scripts\python.exe scripts/check_live_topology.py
```

Do not run live mutation tests against a production `.pkt` file.

## Architecture

```
src/packet_tracer_mcp/
├── app.py              # MCP server + lifespan
├── compat.py           # mcp 1.x / 2.x shim
├── config_gen.py       # OpenCode V1/V2 config generator
├── exporters.py        # JSON/Markdown/Mermaid + safe paths
├── prompts.py          # planning/review prompts
├── validation.py       # pure validation/fix planning
├── bridge/
│   ├── pt_connection.py  # loopback HTTP bridge + topology query
│   ├── command_queue.py  # serialized operations
│   ├── script_builder.py # PTBuilder/PT IPC JavaScript
│   └── topology.py       # raw JSON -> normalised topology
├── catalog/            # devices, cables, templates
└── tools/              # MCP tool registrations
```

The bridge is intentionally small and flat; Deiviidsito's layered
domain/application architecture was reviewed but not copied. The current
service boundary (MCP tools → CommandQueue → PTConnection → PT) is sufficient
for this scope and keeps compatibility with the working PTBuilder extension.

## Credits and license

- Original `caixax/packet-tracer-mcp` — MIT, Copyright (c) 2024
  packet-tracer-mcp contributors.
- Feature inspiration: `Deiviidsito/MCP_Packet_Tracer` by David Alvarez Barraza.
  No source code from that repository was copied during this enhancement; it
  had no LICENSE file at audit time.
- PTBuilder by Kim Knight and fork by caixax; `Builder-MCP.pts` is third-party
  work by those authors, not by this project, and `.pts` binaries are not
  included or redistributed.

This project is MIT-licensed. See `LICENSE`, `THIRD_PARTY_NOTICES.md`, and
`SECURITY.md`.
