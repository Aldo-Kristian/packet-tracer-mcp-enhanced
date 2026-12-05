"""MCP tool to start the optional local UI listener."""

from __future__ import annotations

import asyncio
from typing import Annotated

from mcp.server.session import ServerSession
from pydantic import Field

from ..app import AppContext, mcp
from ..compat import Context
from ..ui.server import UIPortInUseError, UIServer


@mcp.tool()
async def pt_ui_start(
    port: Annotated[
        int,
        Field(
            default=8765,
            ge=1024,
            le=65535,
            description=(
                "Local UI port. The listener binds 127.0.0.1 only; there is no "
                "fallback to another interface or random port."
            ),
        ),
    ] = 8765,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Start the optional local web UI listener on 127.0.0.1.

    The UI is off by default. This tool opens a local HTTP listener on a
    separate port from the Packet Tracer bridge, prints the random token to
    stderr, and returns the URL plus token. Every /api/* request requires the
    X-UI-Token header. The bridge port 54321 and /queue policy are unchanged.
    """
    app = ctx.request_context.lifespan_context
    existing = app.ui_server
    if existing is not None and existing.running:
        return (
            f"UI sudah aktif: {existing.url}\n"
            f"Token (X-UI-Token): {existing.token}\n"
            "Listener hanya 127.0.0.1. UI default dry-run; write_memory default off."
        )

    loop = asyncio.get_running_loop()
    try:
        server = UIServer(
            app,
            loop,
            host="127.0.0.1",
            port=port,
        )
        server.start()
    except UIPortInUseError as exc:
        return f"GAGAL: {exc}"
    except ValueError as exc:
        return f"GAGAL: {exc}"
    app.ui_server = server
    return (
        f"UI lokal aktif: {server.url}\n"
        f"Token (X-UI-Token): {server.token}\n"
        "Token juga dicetak ke stderr. Listener hanya 127.0.0.1. "
        "UI default dry-run; write_memory default off."
    )
