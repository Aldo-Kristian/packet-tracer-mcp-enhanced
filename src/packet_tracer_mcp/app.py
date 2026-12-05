"""
Central MCP server instance and lifespan context.

All tool/resource modules import `mcp` from here to register against
the same server instance. server.py imports mcp and triggers tool
registration by importing the tool modules.
"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from .bridge.command_queue import CommandQueue
from .bridge.pt_connection import PTConnection
from .compat import FastMCP

logger = logging.getLogger(__name__)


@dataclass
class AppContext:
    """Shared state injected into every tool via ctx.request_context.lifespan_context."""

    queue: CommandQueue
    connection: PTConnection
    push_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    ui_server: Any | None = None


@asynccontextmanager
async def lifespan(server: FastMCP) -> AsyncIterator[AppContext]:
    """
    Server lifespan: connect to PT on startup, disconnect on shutdown.
    Connection failure does NOT crash the server — tools will report
    the error gracefully when invoked.
    """
    pt = PTConnection()
    connected = await pt.connect()
    if not connected:
        logger.warning(
            "Packet Tracer is not reachable at startup. "
            "Tools will attempt reconnection on first use."
        )

    queue = CommandQueue(pt)
    app = AppContext(queue=queue, connection=pt)
    if os.environ.get("PT_MCP_UI_START") == "1":
        from .ui.server import UIPortInUseError, UIServer

        try:
            port = int(os.environ.get("PT_MCP_UI_PORT", "8765"))
            app.ui_server = UIServer(
                app,
                asyncio.get_running_loop(),
                host="127.0.0.1",
                port=port,
            )
            app.ui_server.start()
        except (UIPortInUseError, ValueError) as exc:
            logger.error("Local UI failed to start: %s", exc)
            raise RuntimeError(str(exc)) from exc

    try:
        yield app
    finally:
        if app.ui_server is not None:
            app.ui_server.stop()
        await pt.disconnect()


SERVER_INSTRUCTIONS = """
MCP server for Cisco Packet Tracer.

Preferred workflow:
1. pt_bridge_status — confirm the local bridge and PT polling state.
2. pt_query_topology / pt_list_devices — inspect live state before changing it.
3. pt_plan_template or pt_list_templates — plan with a template first.
4. Apply changes only after the user confirms destructive actions.
5. pt_validate, then pt_fix_topology(confirm=False) for a safe dry-run.
6. pt_export_topology for JSON, Markdown, or Mermaid artifacts.

Never fabricate topology data. If the bridge is disconnected, return the
tool error and ask the user to restart Packet Tracer with Builder-MCP.pts.
"""

mcp = FastMCP(
    "packet-tracer-mcp-enhanced",
    instructions=SERVER_INSTRUCTIONS,
    lifespan=lifespan,
)
