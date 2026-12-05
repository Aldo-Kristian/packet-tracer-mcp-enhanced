"""Pure topology validation and safe link-state fix planning."""

from __future__ import annotations

from typing import Any

_IOS_CATEGORIES = {"router", "switch", "multilayer_switch", "firewall", "wlc"}
_NON_FIXABLE_PORTS = {"vlan1", "bluetooth"}


def _port(device: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
    if not device:
        return None
    for port in device.get("ports", []):
        if port.get("name") == name:
            return port
    return None


def analyze_topology(topology: dict[str, Any]) -> dict[str, Any]:
    """Return structured errors/warnings for a normalised topology."""
    if topology.get("error"):
        return {
            "valid": False,
            "error": topology["error"],
            "errors": [],
            "warnings": [],
            "summary": {},
        }

    devices = topology.get("devices", [])
    links = topology.get("links", [])
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    by_name: dict[str, dict[str, Any]] = {}
    for device in devices:
        name = device.get("name", "")
        if name in by_name:
            errors.append(
                {
                    "code": "duplicate_name",
                    "message": f"Duplicate device name: '{name}'",
                    "device": name,
                }
            )
        by_name[name] = device

    connected: set[str] = set()
    for link in links:
        dev1 = link.get("device1", "")
        dev2 = link.get("device2", "")
        connected.update({dev1, dev2})
        port1 = _port(by_name.get(dev1), link.get("port1", ""))
        port2 = _port(by_name.get(dev2), link.get("port2", ""))
        if port1 is None or port2 is None:
            errors.append(
                {
                    "code": "unknown_link_endpoint",
                    "message": (
                        f"Link {dev1}:{link.get('port1')} <-> "
                        f"{dev2}:{link.get('port2')} references an unknown port."
                    ),
                }
            )
            continue
        if not port1.get("up", False) or not port2.get("up", False):
            down = []
            if not port1.get("up", False):
                down.append(f"{dev1}:{link.get('port1')}")
            if not port2.get("up", False):
                down.append(f"{dev2}:{link.get('port2')}")
            warnings.append(
                {
                    "code": "link_down",
                    "message": (
                        f"Link {dev1}:{link.get('port1')} <-> "
                        f"{dev2}:{link.get('port2')} is connected but down "
                        f"({', '.join(down)})."
                    ),
                    "devices": [dev1, dev2],
                    "ports": [link.get("port1"), link.get("port2")],
                }
            )

    for name, device in by_name.items():
        if name and name not in connected:
            warnings.append(
                {
                    "code": "isolated_device",
                    "message": f"Device '{name}' has no connections.",
                    "device": name,
                }
            )
        if device.get("ports") and not any(p.get("up") for p in device["ports"]):
            warnings.append(
                {
                    "code": "no_up_ports",
                    "message": f"Device '{name}' has no ports in the up state.",
                    "device": name,
                }
            )

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "device_count": len(devices),
            "link_count": len(links),
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
    }


def plan_link_fixes(topology: dict[str, Any], limit: int = 10) -> list[dict[str, Any]]:
    """Plan safe ``no shutdown`` fixes for connected-but-down IOS ports."""
    if topology.get("error"):
        return []

    by_name = {d.get("name"): d for d in topology.get("devices", [])}
    fixes: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for link in topology.get("links", []):
        for device_name, port_name in (
            (link.get("device1"), link.get("port1")),
            (link.get("device2"), link.get("port2")),
        ):
            device = by_name.get(device_name)
            port = _port(device, port_name or "")
            if not device or not port:
                continue
            if device.get("category") not in _IOS_CATEGORIES:
                continue
            if (port_name or "").lower() in _NON_FIXABLE_PORTS:
                continue
            if port.get("up", False):
                continue
            key = (device_name, port_name)
            if key in seen:
                continue
            seen.add(key)
            fixes.append(
                {
                    "device": device_name,
                    "port": port_name,
                    "reason": "connected link is administratively down",
                    "commands": [f"interface {port_name}", "no shutdown"],
                }
            )
            if len(fixes) >= limit:
                return fixes
    return fixes


def format_validation_report(result: dict[str, Any]) -> str:
    """Render analysis as a compact human-readable report."""
    if result.get("error"):
        return f"✗ Cannot validate topology: {result['error']}"

    summary = result.get("summary", {})
    lines = [
        "Topology Validation: "
        f"{summary.get('device_count', 0)} devices, "
        f"{summary.get('link_count', 0)} connections",
        "",
    ]
    errors = result.get("errors", [])
    warnings = result.get("warnings", [])
    if errors:
        lines.append(f"ERRORS ({len(errors)}):")
        lines.extend(f"  ✗ {item['message']}" for item in errors)
    else:
        lines.append("✓ No errors found")
    if warnings:
        lines.append(f"\nWARNINGS ({len(warnings)}):")
        lines.extend(f"  ⚠ {item['message']}" for item in warnings)
    else:
        lines.append("✓ No warnings")
    return "\n".join(lines)
