"""Bridge diagnostics tools."""

from __future__ import annotations

import json

from mcp.server.session import ServerSession

from ..app import AppContext, mcp
from ..compat import Context


@mcp.tool()
async def pt_bridge_status(
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Show the live Packet Tracer bridge status.

    Reports whether the loopback bridge is listening, whether Packet Tracer is
    polling it, the last poll age, queue-endpoint policy, and a remediation hint.
    """
    connection = ctx.request_context.lifespan_context.connection
    status = connection.status()
    status["extension"] = (
        "Builder-MCP.pts (caixax/PTBuilder fork) with auto-polling, "
        "or upstream PTBuilder source built after 2026-05-20"
    )
    status["queue_policy"] = (
        "enabled with token" if status.get("queue_enabled") else "disabled (default)"
    )
    if not status.get("pt_connected"):
        status["hint"] = (
            "Open Packet Tracer with Builder-MCP.pts installed and set to "
            "On Startup. If it was already open, restart Packet Tracer after "
            "starting the MCP server."
        )
    else:
        status["hint"] = "Bridge and Packet Tracer are ready."
    return json.dumps(status, indent=2)


@mcp.tool()
async def pt_bridge_bootstrap(
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Return a manual bootstrap snippet for older PTBuilder binaries.

    The caixax Builder-MCP.pts release auto-polls and does NOT need this.
    Only use this with an upstream Builder.pts that lacks the polling bridge:
    paste the snippet into Extensions > Builder Code Editor and click Run.
    """
    connection = ctx.request_context.lifespan_context.connection
    port = connection.status().get("port", 54321)
    snippet = (
        'window.webview.evaluateJavaScriptAsync("'
        "setInterval(function(){var x=new XMLHttpRequest();"
        f"x.open('GET','http://127.0.0.1:{port}/next',true);"
        "x.onload=function(){if(x.status===200&&x.responseText)"
        "{$se('runCode',x.responseText)}};"
        "x.onerror=function(){};x.send()},500)"
        '");'
    )
    return (
        "Manual bootstrap for older Builder.pts binaries only.\n"
        "Preferred: install Builder-MCP.pts (caixax release) and restart PT.\n\n"
        "Paste this into Extensions > Builder Code Editor and click Run:\n\n"
        f"{snippet}\n\n"
        "If your PTBuilder build has no `window.webview` API, this snippet "
        "cannot work; use the auto-polling Builder-MCP.pts release instead."
    )
