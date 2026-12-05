# GAP Report â€” Packet Tracer MCP Enhanced

Audit date: **2026-12-05**

Working tree audited:
`C:\path\to\packet-tracer-mcp-enhanced`

Sources audited in a temp folder (never inside this repo):

| Project | Commit audited | Created | Notes |
| --- | --- | --- | --- |
| `caixax/packet-tracer-mcp` | `676e96e` | 2026-03-20 | MIT, 7 commits, Git remote origin set, **not** a GitHub fork. |
| `Deiviidsito/MCP_Packet_Tracer` | `3a2d30b` | 2026-03-16 | Pyproject says MIT/0.6.0, but **no LICENSE file** was present. |
| `kimmknight/PTBuilder` | `e40f520` | 2024-03-21 | No LICENSE file; upstream source polling added 2026-05-20. |
| `caixax/PTBuilder` | `c748ced` | 2026-03-21 | GitHub fork of kimmknight/PTBuilder; publishes `Builder-MCP.pts`. |

The user-supplied claim that Deiviidsito has 36 tools is **incorrect**: source
registration contains **38** `@mcp.tool()` handlers. The claim that caixax is
not a GitHub fork is correct (`fork=false` in the GitHub API).

## Provenance findings

### caixax/packet-tracer-mcp

- Repository metadata: `fork=false`, license MIT, default branch `master`.
- Seven commits, all from 2026-03-20/21 by `anthropic`/`caixax`.
- Flat `src/` layout, 20 MCP tools, no tests, no `tests/` directory.
- `src/bridge/pt_connection.py` explicitly says:
  â€œBased on the approach from https://github.com/deiviidsito/mcp_packet_tracerâ€.
- This is consistent with an independent/reimplemented bridge, not a fork.
  No direct code-copy evidence was established; the bridge architecture is
  similar but files differ substantially.
- MIT `LICENSE` copyright: â€œCopyright (c) 2024 packet-tracer-mcp contributorsâ€.

### Deiviidsito/MCP_Packet_Tracer

- Repository metadata: `fork=false`, license metadata **empty**.
- `pyproject.toml` says `version = "0.6.0"`, `license = "MIT"`,
  `authors = [{ name = "David" }]`.
- **No LICENSE/COPYING/NOTICE file exists in the repository.**
- 99 Python files, 17 test files, layered architecture:
  `domain/`, `application/`, `infrastructure/`, `adapters/mcp/`.
- 38 tools across catalog, planning, validation, generation, deployment,
  bridge, templates, presets, topology, prompts.
- It ships `V1-MCP-BUILDER.pts` in the repository (SHA256
  `f2c1f1640aee4d9fe3fbb20c9bff32bcb31faa69f611dce7ac851497f1c42411`).
  PTBuilder has no license file, so redistributing that binary is a legal and
  supply-chain risk.
- Its bridge (`live_bridge.py` / `_bridge_helpers.py`) has:
  - `/queue` with no authentication
  - `Access-Control-Allow-Origin: *`
  - long-poll `/result`
  - no `/shutdown` endpoint
  - bind to `127.0.0.1` (good)
- Its server defaults to Streamable HTTP on port 39000, with `--stdio`
  fallback; it uses `FastMCP` + `stateless_http=True`, which is mcp 1.x-only.
- Its live topology tool documents devices only; links/ports are not the main
  live query shape.

### PTBuilder / Builder-MCP.pts

- `kimmknight/PTBuilder` has no LICENSE file.
- Upstream source polling bridge was added on **2026-05-20** (`29b68d5`,
  `source/interface/interface.js`).
- The upstream `Builder.pts` binary was last rebuilt on **2026-03-29**
  (`095d691`), before that source change. An old upstream binary therefore
  does **not** auto-poll.
- `caixax/PTBuilder` fork adds an MCP bridge (commit `255329a`, 2026-03-21)
  and publishes `Builder-MCP.pts` release asset:
  - size: 82,984 bytes
  - SHA256: `4cf44c678ba17bc1d9a201f9c092855b2a5f5dd02a2c334d713315c7873b792a`
  - verified against GitHub release digest and the downloaded file.
- No `.pts` binary is redistributed by this enhanced repo. The README links to
  the release and records the hash.

## Current clone: bugs found

The current enhanced baseline already fixed some caixax HEAD bugs, but the
audit confirms these were real in the upstream checkout:

| Bug | caixax HEAD | Enhanced status |
| --- | --- | --- |
| `get_topology_state()` returns empty fake data | Yes (stub) | Fixed: real IPC query, explicit errors. |
| `removeDevice()` JS is undefined in official PTBuilder | Yes | Fixed: `LogicalWorkspace.removeDevice()`. |
| `removeLink()` JS is undefined in official PTBuilder | Yes | Fixed: `LogicalWorkspace.deleteLink()`. |
| `pt_clear_topology` is a no-op comment | Yes | Fixed: native device removal loop + verification. |
| `mcp>=1.0.0` pulls mcp 2.x and crashes | Yes | Fixed: compat shim + `<3` pin. |
| HTTP mode passes host/port to `FastMCP.run()` | Crashes on mcp 1.30 | Fixed for 1.x and 2.x. |
| `/queue` unauthenticated | Yes | Disabled by default; token required when enabled. |
| CORS wildcard `*` | Yes | Origin allow-list; no wildcard. |
| `/shutdown` open to any local process | Yes | Per-process token required. |
| No tests | Yes | 49 pytest tests. |
| No bridge status tool | Yes | `pt_bridge_status`, `pt_bridge_bootstrap`. |

## Feature matrix

Legend: **Y** = present, **P** = partial, **N** = absent.

| Feature | caixax HEAD | Deiviidsito | Enhanced target | Priority | Action |
| --- | --- | --- | --- | --- | --- |
| MCP SDK 1.x + 2.x | N (1.x only) | N (1.x FastMCP) | **Y** | P0 | Compat shim + tests under 1.30 and 2.3. |
| Real device topology query | N (fake) | P (devices via `reportResult`) | **Y** (devices + ports + links) | P0 | PT IPC JSON file bridge. |
| Link/cable query | N | P | **Y** | P0 | `getLinkAt/getPort1/getPort2`; remote endpoints. |
| Clear disconnect errors | N | P | **Y** | P0 | `state=disconnected/error`, no fake data. |
| Bridge status | N | **Y** (`pt_bridge_status`) | **Y** | P1 | Added. |
| Bootstrap for old PTBuilder | N | **Y** (`get_bootstrap`) | **Y** | P1 | `pt_bridge_bootstrap`; auto-poll release preferred. |
| Device add/remove | P (remove broken) | **Y** | **Y** | P0 | Native delete + verification. |
| Device move/rename | N | **Y** | **Y** | P1 | Native `moveToLocation`/`setName` + verification. |
| Link add/remove | P (remove broken) | **Y** | **Y** | P0 | Native `deleteLink`. |
| Topology validation | P (duplicates/orphans) | **Y** (plan-level + deep) | **Y** (live) | P1 | Isolated, down links, unknown endpoints; report. |
| Auto-fix | N | **Y** (plan-level) | **Y** (safe link-state only) | P1 | Dry-run + explicit confirm. |
| Export JSON | **Y** | **Y** | **Y** (backward-compatible shape) | P1 | Preserved. |
| Export Markdown/Mermaid | N | **Y** (docs/artifacts) | **Y** | P1 | Added + safe output paths. |
| Template apply | **Y** (4) | **Y** (presets/templates) | **Y** | P2 | Kept. |
| Template plan preview | N | **Y** (plan/preset) | **Y** (`pt_plan_template`) | P1 | Added. |
| Prompt planning | N | **Y** (2 prompt tools) | **Y** (2 MCP prompts) | P1 | Added. |
| Preset library / natural-language parser | N | **Y** | N | P2 | Deferred: would require a larger plan model. |
| IOS config templates (OSPF/VLAN/NAT/ACL) | N | **Y** (Jinja2) | N | P2 | Deferred; no code copied. |
| Project persistence/undo | N | **Y** | N | P2 | Deferred. |
| Tests | N | **Y** (17 files) | **Y** (49 tests) | P0 | Added. |
| stdio | **Y** | **Y** | **Y** | P0 | Kept. |
| SSE / HTTP | P (broken) | **Y** (streamable) | **Y** (SSE + streamable) | P1 | Added `streamable-http`, fixed SSE. |
| OpenCode V2 config | N | N | **Y** | P1 | Generator + docs; V1 documented. |
| Hardened bridge | N | N | **Y** | P0 | Queue/shutdown/origin/body limits. |
| Publishable package name/layout | N (`src`) | **Y** (`packet_tracer_mcp`) | **Y** | P1 | Standard src layout. |
| License/third-party notices | **Y** (MIT) | N (no LICENSE) | **Y** | P0 | MIT + notices; no Deiviidsito code copied. |
| README/SECURITY/RELEASE/CHANGELOG | P/N | P | **Y** | P1 | Added. |

## Security findings

1. **`/queue` was an unauthenticated command injection surface.** Any local
   process could enqueue `runCode` JavaScript, which executes inside PT. The
   enhanced bridge disables it by default; when enabled it requires a random
   token and reads at most 64 KiB.
2. **`CORS: *`** allowed a browser page to talk to the bridge. The enhanced
   bridge allow-lists `null`, `this-sm:`, `file:`, `qrc:`, and its own loopback
   origin; it never emits `*`.
3. **`/shutdown` was open.** The enhanced bridge requires a per-process token
   stored in a 0600 temp file and only accepts loopback clients.
4. **The `.pts` extension is unauditable binary code** with PT File Operations
   and network-change privileges. There is no upstream license file. Mitigate
   by using only the verified caixax release/hash, reviewing the source repo,
   and running PT in a disposable/isolated environment when possible.
5. **Deiviidsito distributes a custom `.pts` binary** (`V1-MCP-BUILDER.pts`)
   with no license. This audit did not copy it; the enhanced bridge uses the
   caixax auto-polling extension and a file-based result channel instead.

## Architecture recommendation

**Option A â€” keep the current flat service design and port features.**

The existing boundary
`MCP tools â†’ CommandQueue â†’ PTConnection â†’ PTBuilder/PT IPC` is working and
small. A wholesale adoption of Deiviidsito's domain/application/
infrastructure layers would add many files, a new plan schema, and a new
serialization format for little compatibility benefit. It would also risk
copying unlicensed code.

Implemented choice:

- Keep the service boundary and JavaScript bridge.
- Move the code into a standard publishable package layout:
  `src/packet_tracer_mcp/`.
- Add independently implemented modules for validation, exporters, prompt
  planning, config generation, and security.
- Do **not** copy Deiviidsito source; use it only as a feature checklist.

This is not a rewrite; it is a packaging and feature hardening pass.

## Implemented in this enhanced baseline

- **27 MCP tools**, 2 prompts, and 4 resources.
- Real live topology query with devices, ports, remote endpoints, links,
  cable types, and explicit disconnected/timeout errors.
- `pt_bridge_status` + `pt_bridge_bootstrap` (manual fallback only).
- `pt_move_device`, `pt_rename_device` with verification.
- `pt_query_topology`, `pt_plan_template`.
- `pt_validate` rewrite and `pt_fix_topology` dry-run/confirm.
- `pt_export_topology` JSON/Markdown/Mermaid with restricted output paths.
- Two MCP prompts: `plan_topology`, `review_topology`.
- MCP 1.x/2.x compatibility and dual-SDK tests.
- Loopback bridge hardening: queue off/token, shutdown token, origin policy,
  body limits, no wildcard CORS.
- Pipe `stdio`, `sse`/`http`, and `streamable-http` transports.
- OpenCode V1/V2 config generator.
- 49 pytest tests, package build, wheel install check.

## Deliberately deferred

- Full natural-language plan parser and typed plan model.
- Preset/scenario library (beyond catalog templates).
- IOS config template engine (OSPF/VLAN/NAT/ACL/DHCP/STP).
- Project persistence and undo.
- Deiviidsito-compatible plan JSON schemas.
- Copying any code or `.pts` binary from Deiviidsito/PTBuilder.

## Decisions still needed

1. Whether to switch the live `C:\path\to\opencode.json` from
   `tools/packet-tracer-mcp` to the new repo. Not changed during this audit.
2. Final copyright holder name for `LICENSE` (currently â€œpacket-tracer-mcp-
   enhanced contributorsâ€ plus the original caixax notice).
3. Chosen public repository name/URL and whether to publish to PyPI.
4. Whether to add the deferred planning/config-template engine in a later
   release.
