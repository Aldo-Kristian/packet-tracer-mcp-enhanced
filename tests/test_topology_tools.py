from __future__ import annotations

import asyncio
import json

from packet_tracer_mcp.bridge.topology import build_topology
from packet_tracer_mcp.tools.topology import (
    pt_export_topology,
    pt_fix_topology,
    pt_validate,
)

DEVICES = {
    "devices": [
        {
            "name": "R1",
            "model": "2911",
            "type": 0,
            "x": 1,
            "y": 2,
            "ports": [{"name": "GigabitEthernet0/0", "up": False, "protocol_up": False}],
        },
        {
            "name": "SW1",
            "model": "2960-24TT",
            "type": 1,
            "x": 3,
            "y": 4,
            "ports": [{"name": "GigabitEthernet0/1", "up": False, "protocol_up": False}],
        },
    ]
}
LINKS = {
    "links": [
        {
            "type": 8100,
            "device1": "R1",
            "port1": "GigabitEthernet0/0",
            "device2": "SW1",
            "port2": "GigabitEthernet0/1",
        }
    ]
}


class _Queue:
    async def get_topology(self):
        return build_topology(DEVICES, LINKS)


class _Context:
    class _Request:
        class _Lifespan:
            queue = _Queue()

        lifespan_context = _Lifespan()

    request_context = _Request()


def test_validate_tool_reports_down_link():
    text = asyncio.run(pt_validate(_Context()))
    assert "connected but down" in text


def test_fix_tool_defaults_to_dry_run():
    payload = json.loads(asyncio.run(pt_fix_topology(ctx=_Context())))
    assert payload["dry_run"] is True
    assert len(payload["fixes"]) == 2


def test_export_tool_keeps_legacy_json_shape():
    payload = json.loads(asyncio.run(pt_export_topology(ctx=_Context())))
    assert set(payload) == {"devices", "connections", "summary"}
    assert payload["summary"]["connection_count"] == 1


def test_export_tool_supports_markdown():
    text = asyncio.run(pt_export_topology(format="markdown", ctx=_Context()))
    assert "# Packet Tracer Topology" in text
    assert "R1" in text
