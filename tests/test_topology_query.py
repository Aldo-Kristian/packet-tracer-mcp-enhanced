from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from packet_tracer_mcp.bridge.pt_connection import PTConnection

DEVICES = {
    "devices": [
        {
            "name": "R1",
            "model": "2911",
            "type": 0,
            "x": 100,
            "y": 100,
            "ports": [{"name": "GigabitEthernet0/0", "up": False, "protocol_up": False}],
        },
        {
            "name": "SW1",
            "model": "2960-24TT",
            "type": 1,
            "x": 200,
            "y": 100,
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


def _fake_sender(payload_devices: dict, payload_links: dict):
    async def fake_send(js_code: str):
        match = re.search(r'writePlainTextToFile\("((?:[^"\\]|\\.)*)"', js_code)
        assert match, js_code
        path = Path(json.loads(f'"{match.group(1)}"'))
        payload = payload_devices if "getDeviceCount" in js_code else payload_links
        path.write_text(json.dumps(payload), encoding="utf-8")
        return {"status": "ok", "output": ""}

    return fake_send


def test_topology_query_success(monkeypatch):
    connection = PTConnection()
    connection._connected = True
    monkeypatch.setattr(connection, "send_script", _fake_sender(DEVICES, LINKS))

    topology = asyncio.run(connection.get_topology_state(timeout=2.0))
    assert topology["state"] == "connected"
    assert [device["name"] for device in topology["devices"]] == ["R1", "SW1"]
    assert topology["links"][0]["cable"] == "straight"
    r1 = topology["devices"][0]
    assert r1["ports"][0]["connected"] is True
    assert r1["ports"][0]["remote_device"] == "SW1"


def test_topology_query_timeout_is_error(monkeypatch):
    connection = PTConnection()
    connection._connected = True

    async def fake_send(js_code: str):
        return {"status": "ok", "output": ""}

    monkeypatch.setattr(connection, "send_script", fake_send)
    topology = asyncio.run(connection.get_topology_state(timeout=0.2))
    assert topology["state"] == "error"
    assert topology["devices"] == []
    assert "Timed out" in topology["error"]


def test_topology_query_disconnected_is_explicit(monkeypatch):
    connection = PTConnection()
    connection._connected = False

    async def fake_reconnect():
        return False

    monkeypatch.setattr(connection, "reconnect", fake_reconnect)
    topology = asyncio.run(connection.get_topology_state(timeout=0.2))
    assert topology["state"] == "disconnected"
    assert "not polling" in topology["error"]
    assert topology["devices"] == []
