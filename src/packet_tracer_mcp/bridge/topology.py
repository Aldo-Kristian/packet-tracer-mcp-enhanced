"""
Convert raw Packet Tracer device/link dumps into the topology shape used by
the MCP tools.

The JavaScript bridge writes two JSON files:
  * devices: {"devices": [{name, model, type, x, y, ports: [...]}, ...]}
  * links:   {"links":   [{device1, port1, device2, port2, type}, ...]}

This module merges them, filters Packet Tracer infrastructure devices, maps
cable/device types to readable names, and marks which ports are connected.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_CATALOG_PATH = Path(__file__).parent.parent / "catalog" / "devices.json"

# CONNECT_TYPES values from the Packet Tracer Extensions API.
CABLE_TYPES: dict[int, str] = {
    8100: "straight",
    8101: "crossover",
    8102: "roll",
    8103: "fiber",
    8104: "phone",
    8105: "cable",
    8106: "serial",
    8107: "auto",
    8108: "console",
    8109: "wireless",
    8110: "coaxial",
    8111: "octal",
    8112: "cellular",
    8113: "usb",
    8114: "custom_io",
}

# Fallback categories for DeviceType values, used when the model is not in
# the catalog.  Values follow Packet Tracer's DeviceType enum.
DEVICE_TYPE_CATEGORIES: dict[int, str] = {
    0: "router",
    1: "switch",
    2: "cloud",
    3: "bridge",
    4: "hub",
    5: "repeater",
    6: "coaxial_splitter",
    7: "accesspoint",
    8: "pc",
    9: "server",
    10: "printer",
    11: "wireless_router",
    12: "phone",
    13: "dsl_modem",
    14: "cable_modem",
    15: "remote_network",
    16: "multilayer_switch",
    17: "laptop",
    18: "laptop",
    19: "tablet",
    20: "smartphone",
    21: "wireless_end_device",
    22: "wired_end_device",
    23: "tv",
    24: "home_voip",
    25: "analog_phone",
    26: "multiuser",
    27: "firewall",
    28: "ioe",
    29: "home_gateway",
    30: "cell_tower",
    31: "cisco_access_point",
    32: "central_office_server",
    33: "embedded_cisco_access_point",
    34: "sniffer",
    35: "mcu",
    36: "sbc",
    37: "thing",
    38: "mcu_component",
    39: "thing",
    40: "embedded_server",
    41: "wlc",
    44: "access_point",
    45: "power_distribution",
    46: "patch_panel",
    47: "wall_mount",
    48: "meraki",
    49: "meraki_server",
    50: "network_controller",
}

# Physical-workspace furniture that should never appear in the logical
# topology returned to the AI agent.
_INFRASTRUCTURE_CATEGORIES = {"power_distribution", "patch_panel", "wall_mount"}
_INFRASTRUCTURE_MODELS = {"power distribution device", "power distribution device0"}


@lru_cache(maxsize=1)
def _catalog_model_map() -> dict[str, str]:
    """Map model names (e.g. '2911', 'PC-PT') to catalog categories."""
    try:
        data = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    mapping: dict[str, str] = {}
    for category, devices in data.items():
        if category == "aliases" or not isinstance(devices, dict):
            continue
        for key, info in devices.items():
            if not isinstance(info, dict):
                continue
            model = str(info.get("pt_type", key))
            category_name = str(info.get("category") or category)
            mapping[key.lower()] = category_name
            mapping[model.lower()] = category_name
    return mapping


def device_category(model: str, device_type: int | str | None) -> str:
    """Resolve a readable category for a device."""
    catalog = _catalog_model_map()
    if model and model.lower() in catalog:
        return catalog[model.lower()]

    try:
        type_num = int(device_type)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        type_num = -1
    return DEVICE_TYPE_CATEGORIES.get(type_num, "unknown")


def _is_infrastructure(model: str, category: str) -> bool:
    if category in _INFRASTRUCTURE_CATEGORIES:
        return True
    return model.strip().lower() in _INFRASTRUCTURE_MODELS


def build_topology(
    devices_payload: dict[str, Any], links_payload: dict[str, Any]
) -> dict[str, Any]:
    """Merge raw device/link JSON into the MCP topology shape."""
    raw_devices = devices_payload.get("devices", [])
    raw_links = links_payload.get("links", [])

    devices: list[dict[str, Any]] = []
    by_name: dict[str, dict[str, Any]] = {}

    for raw in raw_devices:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name", "")).strip()
        if not name:
            continue
        model = str(raw.get("model", "")).strip()
        category = device_category(model, raw.get("type"))
        if _is_infrastructure(model, category):
            continue

        ports: list[dict[str, Any]] = []
        for raw_port in raw.get("ports", []) or []:
            if not isinstance(raw_port, dict):
                continue
            port_name = str(raw_port.get("name", "")).strip()
            if not port_name:
                continue
            ports.append(
                {
                    "name": port_name,
                    "connected": False,
                    "up": bool(raw_port.get("up", False)),
                    "protocol_up": bool(raw_port.get("protocol_up", False)),
                }
            )

        device = {
            "name": name,
            "type": model or category,
            "model": model,
            "category": category,
            "device_type": raw.get("type"),
            "x": raw.get("x", 0),
            "y": raw.get("y", 0),
            "ports": ports,
        }
        devices.append(device)
        by_name[name] = device

    links: list[dict[str, Any]] = []
    for raw in raw_links:
        if not isinstance(raw, dict):
            continue
        dev1 = str(raw.get("device1", "")).strip()
        dev2 = str(raw.get("device2", "")).strip()
        port1 = str(raw.get("port1", "")).strip()
        port2 = str(raw.get("port2", "")).strip()
        if dev1 not in by_name or dev2 not in by_name:
            continue

        type_num = raw.get("type")
        try:
            type_num = int(type_num)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            type_num = -1
        cable = CABLE_TYPES.get(type_num, "unknown")

        links.append(
            {
                "device1": dev1,
                "port1": port1,
                "device2": dev2,
                "port2": port2,
                "cable": cable,
                "cable_type": type_num,
            }
        )

        _mark_port(by_name[dev1], port1, dev2, port2)
        _mark_port(by_name[dev2], port2, dev1, port1)

    return {
        "state": "connected",
        "devices": devices,
        "links": links,
        "summary": {"device_count": len(devices), "link_count": len(links)},
    }


def _mark_port(
    device: dict[str, Any], port_name: str, remote_device: str, remote_port: str
) -> None:
    for port in device.get("ports", []):
        if port.get("name") == port_name:
            port["connected"] = True
            port["remote_device"] = remote_device
            port["remote_port"] = remote_port
            return
