# Third-Party Notices and Credits

This project is an independent enhancement derived from
[`caixax/packet-tracer-mcp`](https://github.com/caixax/packet-tracer-mcp)
(MIT). The original MIT copyright notice is preserved in `LICENSE`.

## caixax/packet-tracer-mcp

- Source: <https://github.com/caixax/packet-tracer-mcp>
- License: MIT
- Copyright: Copyright (c) 2024 packet-tracer-mcp contributors
- Usage: base architecture, tool surface, catalog data, and bridge concept.
- The MIT license text is included in this repository's `LICENSE`.

## Deiviidsito/MCP_Packet_Tracer

- Source: <https://github.com/Deiviidsito/MCP_Packet_Tracer>
- Author credit: **David Alvarez Barraza / Deiviidsito**
- Audit result: the repository had **no LICENSE/COPYING/NOTICE file** at audit
  time, although its `pyproject.toml` declared `license = "MIT"` and version
  0.6.0.
- Usage: **feature inspiration only. No source code from this repository was
  copied into packet-tracer-mcp-enhanced.** Features such as bridge status,
  topology validation, auto-fix ideas, exports, and prompt planning were
  reimplemented independently after reviewing public tool descriptions and
  behavior.
- If the Deiviidsito maintainers publish a clear license file and this project
  later incorporates any of their code, the MIT notice and copyright line will
  be added here before release.

## PTBuilder / Builder-MCP.pts

- Upstream: <https://github.com/kimmknight/PTBuilder>
- Fork with MCP bridge: <https://github.com/caixax/PTBuilder>
- Audit result: neither repository had a LICENSE file at audit time.
- Usage: Packet Tracer extension, **not redistributed** in this repository.
- Preferred binary (caixax release):
  <https://github.com/caixax/PTBuilder/releases/tag/release>
- SHA256 of the audited `Builder-MCP.pts`:
  `4cf44c678ba17bc1d9a201f9c092855b2a5f5dd02a2c334d713315c7873b792a`
  (82,984 bytes).
- The upstream `Builder.pts` binary was last rebuilt on 2026-03-29, before the
  2026-05-20 source change that added auto-polling. Verify the binary/source
  version before relying on it.

## Cisco Packet Tracer

Cisco, Packet Tracer, and related marks are trademarks of Cisco Systems, Inc.
This project is not affiliated with or endorsed by Cisco or Cisco Networking
Academy. No Cisco software or `.pkt` files are included.
