"""
MCP tools for device management in Packet Tracer.
"""

import json
import logging
from pathlib import Path
from typing import Annotated

from mcp.server.session import ServerSession
from pydantic import Field

from ..app import AppContext, mcp
from ..compat import Context

logger = logging.getLogger(__name__)

_CATALOG_PATH = Path(__file__).parent.parent / "catalog" / "devices.json"
_catalog: dict | None = None


def _load_catalog() -> dict:
    global _catalog
    if _catalog is None:
        _catalog = json.loads(_catalog_path().read_text(encoding="utf-8"))
    return _catalog


def _catalog_path() -> Path:
    return _CATALOG_PATH


def _resolve_device_type(device_type: str) -> tuple[str, str]:
    """
    Resolve an alias (e.g. 'router') or category name to a PT type string
    and category.  Returns (pt_type, category).
    """
    catalog = _load_catalog()
    dt = device_type.lower()

    # Direct alias lookup — resolve once, no recursion to avoid alias→alias loops
    if dt in catalog.get("aliases", {}):
        resolved = catalog["aliases"][dt]
        dt = resolved.lower()  # use resolved value for catalog search below

    # Search all categories
    for category, devices in catalog.items():
        if category in ("aliases",):
            continue
        if isinstance(devices, dict):
            # Check by key (e.g. "2911")
            if dt in devices:
                return devices[dt]["pt_type"], devices[dt]["category"]
            # Check by pt_type value
            for _key, info in devices.items():
                if isinstance(info, dict) and info.get("pt_type", "").lower() == dt:
                    return info["pt_type"], info["category"]

    # Fallback: return as-is and guess category
    category = "end_device"
    if any(r in device_type.lower() for r in ("router", "29", "18", "19", "43")):
        category = "router"
    elif any(s in device_type.lower() for s in ("switch", "29", "35", "37")):
        category = "switch"
    return device_type, category


def _get_default_ports(device_type: str) -> list[str]:
    catalog = _load_catalog()
    for _category, devices in catalog.items():
        if not isinstance(devices, dict):
            continue
        for key, info in devices.items():
            if not isinstance(info, dict):
                continue
            if (
                info.get("pt_type", "").lower() == device_type.lower()
                or key.lower() == device_type.lower()
            ):
                return info.get("ports", [])
    return []


@mcp.tool()
async def pt_add_device(
    name: Annotated[
        str,
        Field(description="Unique device name in the topology (e.g. 'R1', 'Switch1', 'PC-Sales')"),
    ],
    device_type: Annotated[
        str,
        Field(
            description=(
                "Device type: use aliases like 'router', 'switch', 'pc', "
                "'server', or specific models like '2911', '2960', '1941'"
            )
        ),
    ],
    x: Annotated[int, Field(default=100, description="Canvas X position (pixels)")] = 100,
    y: Annotated[int, Field(default=100, description="Canvas Y position (pixels)")] = 100,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Add a networking device to the Packet Tracer canvas.

    Supports device aliases: 'router' → Cisco 2911, 'switch' → Cisco 2960-24TT,
    'pc' → PC-PT, 'server' → Server-PT, 'laptop' → Laptop-PT.
    You can also specify exact PT models: '2811', '1941', '4331', '3560', etc.
    """
    queue = ctx.request_context.lifespan_context.queue
    pt_type, _category = _resolve_device_type(device_type)

    before = await queue.get_topology()
    if not before.get("error") and any(
        dev.get("name") == name for dev in before.get("devices", [])
    ):
        return f"✗ Device '{name}' already exists. Remove it before adding a new one."

    result = await queue.add_device(name, pt_type, x, y)
    if not result.success:
        return f"✗ Failed to add {name}: {result.error}"

    # Verify against the live topology instead of trusting the queued script.
    topology = await queue.get_topology()
    if topology.get("error"):
        return (
            f"⚠ Add command sent for {name} ({pt_type}) at ({x}, {y}), "
            f"but verification was unavailable: {topology['error']}"
        )
    if any(dev.get("name") == name for dev in topology.get("devices", [])):
        return f"✓ Added {name} ({pt_type}) at position ({x}, {y}) — verified"
    return (
        f"✗ Add command was sent for {name}, but the device was not found in "
        "the live topology. Check the Packet Tracer canvas for an error."
    )


@mcp.tool()
async def pt_remove_device(
    name: Annotated[str, Field(description="Name of the device to remove")],
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """Remove a device and all its connections from the Packet Tracer topology."""
    queue = ctx.request_context.lifespan_context.queue

    before = await queue.get_topology()
    if not before.get("error") and not any(
        dev.get("name") == name for dev in before.get("devices", [])
    ):
        known = ", ".join(dev.get("name", "?") for dev in before.get("devices", []))
        return f"✗ Device '{name}' not found. Known devices: {known or 'none'}"

    result = await queue.remove_device(name)
    if not result.success:
        return f"✗ Failed to remove '{name}': {result.error}"

    topology = await queue.get_topology()
    if topology.get("error"):
        return (
            f"⚠ Remove command sent for '{name}', but verification was "
            f"unavailable: {topology['error']}"
        )
    if any(dev.get("name") == name for dev in topology.get("devices", [])):
        return f"✗ Remove command was sent, but '{name}' is still in the topology."
    return f"✓ Removed device '{name}' — verified"


@mcp.tool()
async def pt_move_device(
    name: Annotated[str, Field(description="Device name to move")],
    x: Annotated[int, Field(description="New canvas X position")],
    y: Annotated[int, Field(description="New canvas Y position")],
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """Move a device to new logical-workspace coordinates."""
    queue = ctx.request_context.lifespan_context.queue

    before = await queue.get_topology()
    if before.get("error"):
        return f"✗ Cannot move '{name}': {before['error']}"
    if not any(dev.get("name") == name for dev in before.get("devices", [])):
        return f"✗ Device '{name}' not found."

    result = await queue.move_device(name, x, y)
    if not result.success:
        return f"✗ Failed to move '{name}': {result.error}"

    after = await queue.get_topology()
    if after.get("error"):
        return (
            f"⚠ Move command sent for '{name}', but verification was unavailable: {after['error']}"
        )
    moved = next((d for d in after.get("devices", []) if d.get("name") == name), None)
    if (
        moved
        and abs(int(moved.get("x", -9999)) - x) <= 2
        and abs(int(moved.get("y", -9999)) - y) <= 2
    ):
        return f"✓ Moved '{name}' to ({x}, {y}) — verified"
    return f"✗ Move command was sent, but '{name}' did not reach ({x}, {y})."


@mcp.tool()
async def pt_rename_device(
    name: Annotated[str, Field(description="Current device name")],
    new_name: Annotated[str, Field(description="New unique device name")],
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """Rename a device and verify the change against the live topology."""
    if not new_name.strip():
        return "✗ New name must not be empty."
    queue = ctx.request_context.lifespan_context.queue

    before = await queue.get_topology()
    if before.get("error"):
        return f"✗ Cannot rename '{name}': {before['error']}"
    names = {dev.get("name") for dev in before.get("devices", [])}
    if name not in names:
        return f"✗ Device '{name}' not found."
    if new_name in names:
        return f"✗ Device '{new_name}' already exists."

    result = await queue.rename_device(name, new_name)
    if not result.success:
        return f"✗ Failed to rename '{name}': {result.error}"

    after = await queue.get_topology()
    if after.get("error"):
        return (
            f"⚠ Rename command sent for '{name}', but verification was "
            f"unavailable: {after['error']}"
        )
    names_after = {dev.get("name") for dev in after.get("devices", [])}
    if new_name in names_after and name not in names_after:
        return f"✓ Renamed '{name}' to '{new_name}' — verified"
    return f"✗ Rename command was sent, but '{new_name}' was not found."


@mcp.tool()
async def pt_list_devices(
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """List all devices currently placed in the Packet Tracer topology."""
    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()

    if topology.get("error"):
        return f"✗ Cannot list devices: {topology['error']}"

    devices = topology.get("devices", [])
    if not devices:
        return "No devices found in the current Packet Tracer topology."

    lines = [f"Devices in topology ({len(devices)} total):"]
    for dev in devices:
        name = dev.get("name", "?")
        dtype = dev.get("model") or dev.get("type", "?")
        category = dev.get("category", "?")
        x = dev.get("x", 0)
        y = dev.get("y", 0)
        lines.append(f"  • {name} [{dtype} / {category}] @ ({x}, {y})")

    return "\n".join(lines)


@mcp.tool()
async def pt_get_device_info(
    name: Annotated[str, Field(description="Device name to query")],
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """Get detailed information about a specific device in the topology."""
    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()

    if topology.get("error"):
        return f"✗ Cannot query device '{name}': {topology['error']}"

    devices = topology.get("devices", [])
    device = next((d for d in devices if d.get("name") == name), None)

    if device is None:
        known = [d.get("name", "?") for d in devices]
        known_str = ", ".join(known) if known else "none"
        return f"Device '{name}' not found. Known devices: {known_str}"

    lines = [
        f"Device: {device.get('name')}",
        f"  Model:    {device.get('model', device.get('type', 'unknown'))}",
        f"  Category: {device.get('category', 'unknown')}",
        f"  Position: ({device.get('x', 0)}, {device.get('y', 0)})",
    ]

    ports = device.get("ports", [])
    if ports:
        lines.append(f"  Ports ({len(ports)}):")
        for port in ports:
            connected = port.get("connected", False)
            up = port.get("up", False)
            if connected:
                status = "connected"
                if not up:
                    status += ", link down"
                remote_dev = port.get("remote_device")
                remote_port = port.get("remote_port")
                if remote_dev:
                    status += f" -> {remote_dev}:{remote_port}"
            else:
                status = "free"
            lines.append(f"    - {port.get('name', port)}: {status}")

    return "\n".join(lines)
