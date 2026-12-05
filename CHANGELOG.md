# Changelog

All notable changes to **packet-tracer-mcp-enhanced** are documented here.

## [1.0.1] - 2026-12-05

### Fixed

- Bridge Origin allow-list now matches the exact observed Builder-MCP
  webview origin `pt-sm:`; lookalike origins remain rejected.
- Rejected-origin logging is rate-limited and does not include tokens.

### Added

- `pt_run_show` read-only allowlisted show command with IOS device check,
  shared push lock, 15 s timeout, 256 KiB cap, `--More--`/truncation status,
  and secret masking enabled by default.

### Changed

- Documented the origin allow-list plus `pt_run_show` usage and limitations.
- Ignore local `dev-test/` and `configs-test/` directories.

### Not included

- ping/traceroute via `pt_run_show`; the probe branch produced empty/partial
  output and remains unmerged.

## [1.0.0] â€” 2026-12-05

### Added

- Real live topology query via Packet Tracer IPC:
  devices, models, categories, positions, ports, remote endpoints, links,
  cable types, and link/up state.
- `pt_bridge_status` and `pt_bridge_bootstrap`.
- `pt_query_topology` and `pt_plan_template`.
- `pt_move_device`, `pt_rename_device` with live verification.
- `pt_validate` rewrite (duplicates, unknown ports, orphan devices, down links).
- `pt_fix_topology` dry-run and confirm-gated safe `no shutdown` fixes.
- `pt_export_topology` JSON/Markdown/Mermaid output with path-safe file export.
- MCP prompts: `plan_topology`, `review_topology`.
- OpenCode V1/V2 config generator.
- `stdio`, `sse`/`http`, and `streamable-http` transports.
- MCP 1.x/2.x compatibility shim.
- 49 pytest tests covering parser, query, security, validation, exporters,
  config generation, and tool catalog.
- `SECURITY.md`, `GAP-REPORT.md`, `RELEASE.md`, `CONTRIBUTING.md`,
  `THIRD_PARTY_NOTICES.md`.
- Bulk startup-config push: `pt_push_startup_config` and
  `pt_push_startup_config_all` with dry-run default, explicit-mode CLI,
  running-config verification, watchdog, and per-device logs.
- Optional local UI: `pt_ui_start` and `--ui`, with per-start token,
  host/origin allow-lists, secret/path masking, shared push lock, and body
  limits.
- GitHub Actions CI matrix for Python 3.11-3.13 and mcp 1.30/2.3.
- README Limitations and Roadmap sections; Origin `null` residual-risk note.

### Changed

- Package moved to standard `src/packet_tracer_mcp/` layout.
- Package metadata renamed to `packet-tracer-mcp-enhanced` 1.0.0.
- Default HTTP port is `3000` (avoids Packet Tracer's `39001`).
- JSON export keeps the original `devices` / `connections` shape.
- Bridge HTTP server now exposes only loopback and explicit policy headers.

### Fixed

- `get_topology_state()` no longer returns fabricated empty devices/links.
- Removed mcp 2.x import/runtime crashes.
- Fixed HTTP transport host/port handling for mcp 1.x/2.x.
- Replaced undefined PTBuilder `removeDevice()` with
  `LogicalWorkspace.removeDevice()`.
- Replaced undefined PTBuilder `removeLink()` with
  `LogicalWorkspace.deleteLink()`.
- Made `pt_clear_topology` actually remove devices.
- Added live verification to add/remove/connect/disconnect operations.
- Removed broken `FastMCP.run(host=..., port=...)` usage on mcp 1.x.
- UI oversized-body responses now drain a bounded request body before `413`,
  avoiding Windows client connection resets.

### Security

- `/queue` disabled by default; token required when enabled.
- `/shutdown` requires a per-process random token.
- Removed wildcard CORS; added Origin allow-list.
- Added request body limits.
- Removed unused `/result` endpoint.
- Tokens written to mode-0600 temp files and removed on clean shutdown.
- Documented unauditable `.pts` binary risk and supply-chain mitigations.
