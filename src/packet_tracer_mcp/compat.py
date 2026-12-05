"""
Compatibility shim for MCP Python SDK v1 and v2.

mcp 1.x exposes FastMCP in ``mcp.server.fastmcp``.
mcp 2.x renamed it to MCPServer in ``mcp.server.mcpserver``.
"""

from __future__ import annotations

try:  # mcp >= 2
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as FastMCP

    MCP_V2 = True
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import Context, FastMCP  # type: ignore[no-redef]

    MCP_V2 = False

__all__ = ["MCP_V2", "Context", "FastMCP"]
