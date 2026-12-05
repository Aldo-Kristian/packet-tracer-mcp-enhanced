from __future__ import annotations

from packet_tracer_mcp.bridge.topology import build_topology
from packet_tracer_mcp.validation import (
    analyze_topology,
    format_validation_report,
    plan_link_fixes,
)

DEVICES = {
    "devices": [
        {
            "name": "R1",
            "model": "2911",
            "type": 0,
            "x": 100,
            "y": 100,
            "ports": [
                {"name": "GigabitEthernet0/0", "up": False, "protocol_up": False},
                {"name": "GigabitEthernet0/1", "up": True, "protocol_up": True},
            ],
        },
        {
            "name": "SW1",
            "model": "2960-24TT",
            "type": 1,
            "x": 200,
            "y": 100,
            "ports": [
                {"name": "GigabitEthernet0/1", "up": False, "protocol_up": False},
                {"name": "FastEthernet0/1", "up": True, "protocol_up": True},
            ],
        },
        {
            "name": "PC1",
            "model": "PC-PT",
            "type": 8,
            "x": 200,
            "y": 200,
            "ports": [{"name": "FastEthernet0", "up": True, "protocol_up": True}],
        },
        {
            "name": "ORPHAN",
            "model": "PC-PT",
            "type": 8,
            "x": 300,
            "y": 200,
            "ports": [{"name": "FastEthernet0", "up": False, "protocol_up": False}],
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
        },
        {
            "type": 8100,
            "device1": "SW1",
            "port1": "FastEthernet0/1",
            "device2": "PC1",
            "port2": "FastEthernet0",
        },
    ]
}


def topology():
    return build_topology(DEVICES, LINKS)


def test_detects_down_link_and_isolated_device():
    result = analyze_topology(topology())
    codes = {item["code"] for item in result["warnings"]}
    assert "link_down" in codes
    assert "isolated_device" in codes
    assert result["summary"]["device_count"] == 4
    assert result["summary"]["link_count"] == 2
    assert result["valid"] is True


def test_detects_duplicate_names():
    data = topology()
    data["devices"].append(dict(data["devices"][0]))
    result = analyze_topology(data)
    assert any(item["code"] == "duplicate_name" for item in result["errors"])
    assert result["valid"] is False


def test_reports_unknown_link_endpoint():
    data = topology()
    data["links"].append(
        {
            "device1": "R1",
            "port1": "DoesNotExist",
            "device2": "PC1",
            "port2": "FastEthernet0",
            "cable": "straight",
        }
    )
    result = analyze_topology(data)
    assert any(item["code"] == "unknown_link_endpoint" for item in result["errors"])


def test_plan_link_fixes_is_safe_and_deduplicated():
    fixes = plan_link_fixes(topology())
    keys = {(fix["device"], fix["port"]) for fix in fixes}
    assert ("R1", "GigabitEthernet0/0") in keys
    assert ("SW1", "GigabitEthernet0/1") in keys
    assert all(fix["commands"] == ["interface " + fix["port"], "no shutdown"] for fix in fixes)
    # No PC fixes and no duplicate endpoint entries.
    assert all(fix["device"] != "PC1" for fix in fixes)
    assert len(keys) == len(fixes)


def test_plan_link_fixes_empty_when_all_up():
    data = topology()
    for device in data["devices"]:
        for port in device["ports"]:
            port["up"] = True
    assert plan_link_fixes(data) == []


def test_format_validation_report_includes_sections():
    text = format_validation_report(analyze_topology(topology()))
    assert "Topology Validation" in text
    assert "WARNINGS" in text
    assert "link_down" not in text
