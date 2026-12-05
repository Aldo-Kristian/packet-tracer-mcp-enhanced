"""
Packet Tracer MCP Server — entry point.

Transports:
  stdio              — default, used by OpenCode/Claude/Cursor local configs
  sse / http         — legacy HTTP+SSE (``http`` is a compatibility alias)
  streamable-http    — modern MCP Streamable HTTP
"""

import argparse
import json
import logging
import os
from pathlib import Path

from mcp.server.session import ServerSession

from . import __version__
from .app import AppContext, mcp
from .compat import MCP_V2, Context
from .prompts import register_prompts

# Register tools by importing their modules (decorators fire at import time)
from .tools import (
    bridge,  # noqa: F401
    configuration,  # noqa: F401
    connections,  # noqa: F401
    devices,  # noqa: F401
    push_config,  # noqa: F401
    run_show,  # noqa: F401
    topology,  # noqa: F401
    ui,  # noqa: F401
)

register_prompts(mcp)

logger = logging.getLogger(__name__)

_CATALOG_DIR = Path(__file__).parent / "catalog"

# ------------------------------------------------------------------ #
# Resources                                                            #
# ------------------------------------------------------------------ #


@mcp.resource("pt://catalog/devices")
def catalog_devices() -> str:
    """
    Full catalog of devices available in Packet Tracer.
    Includes routers, switches, PCs, servers, and wireless devices with their port lists.
    """
    return (_CATALOG_DIR / "devices.json").read_text(encoding="utf-8")


@mcp.resource("pt://catalog/cables")
def catalog_cables() -> str:
    """
    Cable types supported by Packet Tracer with auto-selection rules.
    """
    return (_CATALOG_DIR / "cables.json").read_text(encoding="utf-8")


@mcp.resource("pt://catalog/templates")
def catalog_templates() -> str:
    """
    Predefined network topology templates.
    Use pt_apply_template to instantly deploy them.
    """
    return (_CATALOG_DIR / "templates.json").read_text(encoding="utf-8")


if MCP_V2:
    # mcp 2.x does not inject Context into static resources.  Register the
    # same data as a resource template so the handler can still reach the
    # lifespan queue.
    @mcp.resource("pt://topology/{kind}")
    async def topology_current(
        kind: str,
        ctx: Context[ServerSession, AppContext],
    ) -> str:
        """
        Current live topology state from Packet Tracer.
        Returns devices, connections, and connection status.
        """
        queue = ctx.request_context.lifespan_context.queue
        topology = await queue.get_topology()
        return json.dumps(topology, indent=2)
else:

    @mcp.resource("pt://topology/current")
    async def topology_current(ctx: Context[ServerSession, AppContext]) -> str:
        """
        Current live topology state from Packet Tracer.
        Returns devices, connections, and connection status.
        """
        queue = ctx.request_context.lifespan_context.queue
        topology = await queue.get_topology()
        return json.dumps(topology, indent=2)


# ------------------------------------------------------------------ #
# Entry point                                                          #
# ------------------------------------------------------------------ #


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Packet Tracer MCP Enhanced",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http", "http"],
        default="stdio",
        help=(
            "Transport mode. 'http' is a compatibility alias for 'sse'. "
            "Use stdio for local MCP clients."
        ),
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind when using an HTTP transport.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=3000,
        help="Port to listen on when using an HTTP transport.",
    )
    parser.add_argument(
        "--ui",
        action="store_true",
        help=(
            "Start the optional local UI listener on 127.0.0.1. "
            "Off by default. The token is printed to stderr."
        ),
    )
    parser.add_argument(
        "--ui-port",
        type=int,
        default=int(os.environ.get("PT_MCP_UI_PORT", "8765")),
        help="Local UI port when --ui is used (default: 8765).",
    )
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    if args.ui and not (1024 <= args.ui_port <= 65535):
        parser.error("--ui-port harus 1024..65535")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    transport = "sse" if args.transport == "http" else args.transport
    if args.transport == "http":
        logger.warning("--transport http is deprecated; use --transport sse")

    if args.ui:
        os.environ["PT_MCP_UI_START"] = "1"
        os.environ["PT_MCP_UI_PORT"] = str(args.ui_port)

    if transport == "stdio":
        logger.info("Starting Packet Tracer MCP Enhanced — stdio")
        mcp.run(transport="stdio")
        return

    logger.info(
        "Starting Packet Tracer MCP Enhanced — %s on %s:%d",
        transport,
        args.host,
        args.port,
    )
    if MCP_V2:
        # mcp >= 2: transport-specific options belong to run().
        mcp.run(transport=transport, host=args.host, port=args.port)
    else:
        # mcp 1.x: host/port live on the server settings.
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport=transport)


if __name__ == "__main__":
    main()
