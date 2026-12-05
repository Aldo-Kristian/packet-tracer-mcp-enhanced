from __future__ import annotations

import asyncio

import packet_tracer_mcp.server  # noqa: F401 - registers tools/prompts
from packet_tracer_mcp.app import mcp
from packet_tracer_mcp.tools.bridge import pt_bridge_bootstrap
from packet_tracer_mcp.tools.topology import _resolve_template


class _FakeConnection:
    @staticmethod
    def status():
        return {"port": 54321}


class _FakeContext:
    class _RequestContext:
        class _Lifespan:
            connection = _FakeConnection()

        lifespan_context = _Lifespan()

    request_context = _RequestContext()


def test_tool_and_prompt_catalog():
    tools = {tool.name for tool in asyncio.run(mcp.list_tools())}
    assert {
        "pt_bridge_status",
        "pt_bridge_bootstrap",
        "pt_query_topology",
        "pt_validate",
        "pt_fix_topology",
        "pt_export_topology",
        "pt_plan_template",
        "pt_move_device",
        "pt_rename_device",
        "pt_run_show",
    } <= tools
    assert len(tools) >= 26

    prompts = {prompt.name for prompt in asyncio.run(mcp.list_prompts())}
    assert {"plan_topology", "review_topology"} <= prompts


def test_bridge_bootstrap_contains_loopback_poll():
    text = asyncio.run(pt_bridge_bootstrap(_FakeContext()))
    assert "http://127.0.0.1:54321/next" in text
    assert "Builder-MCP.pts" in text


def test_simple_lan_template_resolution():
    template, params, devices, connections = _resolve_template("simple_lan", {"num_pcs": 2})
    assert template["name"]
    assert params["num_pcs"] == 2
    assert len(devices) == 4  # router + switch + 2 PCs
    assert len(connections) == 3
    assert connections[-1]["to_port"] == "FastEthernet0/2"
