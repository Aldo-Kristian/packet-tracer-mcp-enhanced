"""Live Packet Tracer topology diagnostic.

Starts the HTTP bridge, waits for Builder-MCP.pts to poll it, then prints the
same topology JSON consumed by the MCP tools.

Usage (from the packet-tracer-mcp directory):
    python scripts/check_live_topology.py
    python scripts/check_live_topology.py --wait 60
    python scripts/check_live_topology.py --force   # replace existing bridge
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import socket
import sys
from pathlib import Path

# Windows consoles often default to cp1252.  The tool output uses UTF-8.
for stream in (sys.stdout, sys.stderr):
    with contextlib.suppress(AttributeError, OSError):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from packet_tracer_mcp.bridge.pt_connection import BRIDGE_PORT, PTConnection  # noqa: E402


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


async def main(wait_seconds: float, force: bool) -> int:
    if port_in_use(BRIDGE_PORT) and not force:
        print(
            f"Port {BRIDGE_PORT} is already in use (likely the OpenCode MCP server).\n"
            "Use the packet-tracer_* MCP tools instead, or pass --force to "
            "replace the existing bridge.",
            file=sys.stderr,
        )
        return 3

    pt = PTConnection()
    try:
        await pt.connect()
        print(f"Bridge listening on 127.0.0.1:{BRIDGE_PORT}")
        print("Waiting for Packet Tracer (Builder-MCP.pts) to poll...")

        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_seconds
        while not pt.connected and loop.time() < deadline:
            await asyncio.sleep(0.5)
            await pt.reconnect()

        if not pt.connected:
            print(
                "✗ Packet Tracer is not polling. Open Packet Tracer with "
                "Builder-MCP.pts installed and set to On Startup.",
                file=sys.stderr,
            )
            return 1

        print("✓ Packet Tracer connected")
        topology = await pt.get_topology_state()
        print(json.dumps(topology, indent=2, ensure_ascii=False))
        return 0 if not topology.get("error") else 2
    finally:
        await pt.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wait",
        type=float,
        default=45.0,
        help="Seconds to wait for Packet Tracer to start polling (default: 45)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing bridge on port 54321",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.wait, args.force)))
