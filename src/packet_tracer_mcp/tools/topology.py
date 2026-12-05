"""
MCP tools for topology-level operations: templates, clear, validate, diagnostics.
"""

import json
import logging
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.session import ServerSession
from pydantic import Field

from ..app import AppContext, mcp
from ..bridge.script_builder import ScriptBuilder
from ..compat import Context
from ..exporters import export_topology_text, write_export
from ..ping_verdict import format_ping_verdict
from ..push_config import is_ios_category
from ..validation import analyze_topology, format_validation_report, plan_link_fixes
from .devices import _resolve_device_type

logger = logging.getLogger(__name__)

_TEMPLATES_PATH = Path(__file__).parent.parent / "catalog" / "templates.json"


def _load_templates() -> dict:
    return json.loads(_TEMPLATES_PATH.read_text(encoding="utf-8")).get("templates", {})


def _resolve_template(
    template_name: str, params: dict | None
) -> tuple[dict, dict, list[dict], list[dict]]:
    """Resolve a catalog template into concrete devices/connections."""
    templates = _load_templates()
    if template_name not in templates:
        available = ", ".join(templates.keys())
        raise ValueError(f"Template '{template_name}' not found. Available: {available}")

    template = templates[template_name]
    merged_params: dict = {}
    for key, spec in template.get("params", {}).items():
        if isinstance(spec, dict) and "default" in spec:
            merged_params[key] = spec["default"]
    merged_params.update(params or {})

    resolved_devices = []
    for dev in template.get("devices", []):
        pt_type, _ = _resolve_device_type(dev["type"])
        resolved_devices.append(
            {
                "name": _resolve_param(dev["name"], merged_params),
                "type": pt_type,
                "x": dev.get("x", 100),
                "y": dev.get("y", 100),
            }
        )

    resolved_connections = []
    for conn in template.get("connections", []):
        resolved_connections.append(
            {
                "from_device": _resolve_param(conn["from_device"], merged_params),
                "from_port": conn["from_port"],
                "to_device": _resolve_param(conn["to_device"], merged_params),
                "to_port": conn["to_port"],
                "cable": conn.get("cable", "straight"),
            }
        )

    if template_name == "simple_lan":
        num_pcs = int(merged_params.get("num_pcs", 3))
        switch_name = merged_params.get("switch_name", "S1")
        for index in range(1, num_pcs + 1):
            pc_name = f"PC{index}"
            resolved_devices.append(
                {
                    "name": pc_name,
                    "type": "PC-PT",
                    "x": 100 + (index - 1) * 150,
                    "y": 400,
                }
            )
            resolved_connections.append(
                {
                    "from_device": pc_name,
                    "from_port": "FastEthernet0",
                    "to_device": switch_name,
                    "to_port": f"FastEthernet0/{index}",
                    "cable": "straight",
                }
            )

    return template, merged_params, resolved_devices, resolved_connections


@mcp.tool()
async def pt_clear_topology(
    confirm: Annotated[
        bool, Field(description="Must be True to confirm clearing all devices and links")
    ] = False,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Remove all devices and connections from the Packet Tracer canvas.

    DESTRUCTIVE — set confirm=True to proceed.
    """
    if not confirm:
        return (
            "⚠ This will delete ALL devices and connections. "
            "Call again with confirm=True to proceed."
        )

    queue = ctx.request_context.lifespan_context.queue
    result = await queue.clear_topology()
    if not result.success:
        return f"✗ Failed to clear topology: {result.error}"

    topology = await queue.get_topology()
    if topology.get("error"):
        return f"⚠ Clear command sent, but verification was unavailable: {topology['error']}"
    remaining = [d.get("name") for d in topology.get("devices", [])]
    if remaining:
        return "✗ Some devices are still present: " + ", ".join(remaining)
    return "✓ Topology cleared — verified"


@mcp.tool()
async def pt_list_templates(
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """List all available topology templates that can be applied with pt_apply_template."""
    templates = _load_templates()
    if not templates:
        return "No templates found."

    lines = [f"Available templates ({len(templates)}):"]
    for key, tpl in templates.items():
        lines.append(f"\n  {key}")
        lines.append(f"    Name: {tpl.get('name', key)}")
        lines.append(f"    Desc: {tpl.get('description', '')}")
        params = tpl.get("params", {})
        if params:
            lines.append(f"    Params: {', '.join(params.keys())}")
    return "\n".join(lines)


@mcp.tool()
async def pt_plan_template(
    template_name: Annotated[
        str,
        Field(description="Template key to preview (e.g. 'simple_lan', 'wan_two_sites')"),
    ],
    params: Annotated[
        dict | None,
        Field(default=None, description="Template parameter overrides."),
    ] = None,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Preview a template as a concrete plan without touching Packet Tracer.

    Returns resolved devices, links, and the PTBuilder script that would be
    used by pt_apply_template.  Use this for planning/review first.
    """
    try:
        template, merged, devices, connections = _resolve_template(template_name, params)
    except ValueError as exc:
        return f"✗ {exc}"

    script = ScriptBuilder().build_topology(devices, connections)
    plan = {
        "template": template_name,
        "name": template.get("name", template_name),
        "description": template.get("description", ""),
        "params": merged,
        "devices": devices,
        "connections": connections,
        "ptbuilder_script": script,
        "note": "Preview only; nothing was sent to Packet Tracer.",
    }
    return json.dumps(plan, indent=2, ensure_ascii=False)


@mcp.tool()
async def pt_apply_template(
    template_name: Annotated[
        str,
        Field(
            description=(
                "Template key to apply (e.g. 'simple_lan', 'wan_two_sites', "
                "'triangle_routers', 'dmz_network')"
            )
        ),
    ],
    params: Annotated[
        dict | None,
        Field(
            description=(
                "Template parameters as JSON object. "
                "Use pt_list_templates to see available params per template. "
                'Example: {"num_pcs": 4, "network": "10.0.0.0/24"}'
            ),
        ),
    ] = None,
    clear_first: Annotated[
        bool, Field(default=False, description="Clear existing topology before applying")
    ] = False,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Apply a predefined network topology template to Packet Tracer.

    Templates instantly create a complete topology with devices and cables.
    Available templates: simple_lan, wan_two_sites, triangle_routers, dmz_network.
    """
    queue = ctx.request_context.lifespan_context.queue
    try:
        _, _, resolved_devices, resolved_connections = _resolve_template(template_name, params)
    except ValueError as exc:
        return f"✗ {exc}"

    if clear_first:
        await queue.clear_topology()

    result = await queue.apply_topology(resolved_devices, resolved_connections)

    if result.success:
        device_names = [d["name"] for d in resolved_devices]
        return (
            f"✓ Applied template '{template_name}' — "
            f"{len(resolved_devices)} devices, {len(resolved_connections)} connections\n"
            f"Devices: {', '.join(device_names)}"
        )
    return f"✗ Failed to apply template '{template_name}': {result.error}"


@mcp.tool()
async def pt_query_topology(
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Return the complete live topology as JSON (devices, ports, links, summary).

    Returns a clear error object when Packet Tracer is not connected; it never
    fabricates an empty topology.
    """
    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()
    return json.dumps(topology, indent=2, ensure_ascii=False)


@mcp.tool()
async def pt_export_topology(
    format: Annotated[
        Literal["json", "markdown", "mermaid"],
        Field(
            default="json",
            description="Artifact format: json, markdown, or mermaid.",
        ),
    ] = "json",
    output_dir: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Optional directory inside PT_MCP_EXPORT_DIR (default ./exports). "
                "If set, the artifact is written to disk."
            ),
        ),
    ] = None,
    filename: Annotated[
        str | None,
        Field(default=None, description="Optional safe filename for the artifact."),
    ] = None,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Export the current topology as JSON, Markdown, or Mermaid.

    With no output_dir, returns the artifact text only (backward compatible).
    With output_dir/filename, writes to a path inside the configured export root.
    """
    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()

    if topology.get("error"):
        return f"Cannot export: {topology['error']}"
    if topology.get("state") == "disconnected":
        return "Cannot export: Packet Tracer is not connected."

    # Preserve the original JSON shape for existing callers.  Use
    # pt_query_topology for the full state object.
    export_data = topology
    if format == "json":
        export_data = {
            "devices": topology.get("devices", []),
            "connections": topology.get("links", []),
            "summary": {
                "device_count": len(topology.get("devices", [])),
                "connection_count": len(topology.get("links", [])),
            },
        }

    try:
        if output_dir is None and filename is None:
            return export_topology_text(export_data, format)
        content, path = write_export(export_data, format, output_dir=output_dir, filename=filename)
        return f"{content}\n\nSaved to: {path}"
    except (ValueError, OSError) as exc:
        return f"✗ Export failed: {exc}"


@mcp.tool()
async def pt_validate(
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Validate the current topology configuration.

    Checks for common issues:
    - Devices with no connections
    - Duplicate device names
    - Disconnected network segments
    """
    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()
    if not topology.get("devices") and not topology.get("error"):
        return "⚠ Topology is empty — no devices found."
    return format_validation_report(analyze_topology(topology))


@mcp.tool()
async def pt_fix_topology(
    confirm: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "Apply safe fixes. The default only returns a dry-run plan; "
                "set True to send 'no shutdown' to connected-but-down IOS ports."
            ),
        ),
    ] = False,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Plan or apply safe link-state fixes.

    Only connected ports on IOS-like devices (router/switch/L3 switch/firewall/
    WLC) are considered.  It never changes addressing, VLANs, or ACLs.
    """
    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()
    if topology.get("error"):
        return json.dumps({"ok": False, "error": topology["error"]}, indent=2)

    fixes = plan_link_fixes(topology)
    if not fixes:
        return json.dumps(
            {"ok": True, "dry_run": True, "fixes": [], "message": "No safe fixes found."},
            indent=2,
        )
    if not confirm:
        return json.dumps(
            {
                "ok": True,
                "dry_run": True,
                "fixes": fixes,
                "message": (
                    "Nothing changed. Call again with confirm=True to apply "
                    "these safe link-state fixes."
                ),
            },
            indent=2,
        )

    applied: list[dict] = []
    failed: list[dict] = []
    for fix in fixes:
        result = await queue.configure_device(fix["device"], fix["commands"])
        if result.success:
            applied.append(fix)
        else:
            failed.append({**fix, "error": result.error})

    after = await queue.get_topology()
    analysis = analyze_topology(after)
    return json.dumps(
        {
            "ok": not failed,
            "dry_run": False,
            "applied": applied,
            "failed": failed,
            "remaining_analysis": analysis,
        },
        indent=2,
    )


def _non_ios_ping_result(source: str, destination: str, category: str) -> str:
    """Explain why a non-IOS source is refused instead of sending IOS CLI."""
    return (
        f"Ping from {source} to {destination}:\n"
        f"Sumber '{source}' bukan perangkat IOS (kategori '{category}').\n"
        "Ping dari perangkat ini belum didukung oleh jalur ini karena mengirimnya "
        "ke CLI IOS dapat memicu error ekstensi (skipBoot) dan menghentikan polling "
        "bridge sampai dialog ditutup; gunakan router atau switch sebagai sumber.\n"
        "VERDICT: unknown (source is not an IOS device; ping not sent)"
    )


async def _ping_source_category(queue, source: str) -> tuple[str | None, str]:
    """Read the existing topology and return (category, warning).

    No command is sent to Packet Tracer here.  A missing or unreadable category
    keeps the old IOS-CLI behavior, with a warning, because refusing a real
    router would be worse than the pre-existing risk.
    """
    try:
        topology = await queue.get_topology()
    except Exception as exc:
        logger.warning("pt_ping could not read the live topology: %s", exc)
        return None, "live topology lookup failed; using the IOS CLI path"
    if not isinstance(topology, dict):
        return None, "live topology is unavailable; using the IOS CLI path"
    if topology.get("error"):
        return None, f"live topology unavailable ({topology['error']}); using the IOS CLI path"

    for device in topology.get("devices", []):
        if str(device.get("name", "")) != source:
            continue
        category = str(device.get("category") or "").strip().lower()
        if category and category != "unknown":
            return category, ""
        return None, f"category for '{source}' is unknown; using the IOS CLI path"
    return None, f"source '{source}' was not found in the live topology; using the IOS CLI path"


@mcp.tool()
async def pt_ping(
    source: Annotated[str, Field(description="Source device name")],
    destination: Annotated[
        str,
        Field(description="Destination IP address or device name (if using hostname resolution)"),
    ],
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Execute a ping from a device to a destination IP address.

    Sends 'ping <destination>' via the device's CLI.
    The device must be configured with an IP address on the relevant interface.
    The reply ends with a VERDICT line; empty, timeout, truncated, or unparsed
    output is never reported as a successful ping.
    """
    queue = ctx.request_context.lifespan_context.queue
    category, warning = await _ping_source_category(queue, source)
    if category is not None and not is_ios_category(category):
        return _non_ios_ping_result(source, destination, category)

    commands = ["enable", f"ping {destination}"]
    result = await queue.configure_device(source, commands)
    warning_line = f"WARNING: {warning}.\n" if warning else ""

    if result.success:
        output = result.output or ""
        display = output or "(no ping output captured; connectivity not confirmed)"
        return (
            f"Ping from {source} to {destination}:\n{warning_line}{display}\n"
            f"{format_ping_verdict(output)}"
        )
    return (
        f"✗ Ping failed: {result.error}\n"
        "VERDICT: unknown (ping command failed; connectivity not confirmed)"
    )


@mcp.tool()
async def pt_traceroute(
    source: Annotated[str, Field(description="Source device name")],
    destination: Annotated[str, Field(description="Destination IP address")],
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Execute a traceroute from a device to a destination IP address.

    Sends 'traceroute <destination>' via the device's CLI.
    """
    queue = ctx.request_context.lifespan_context.queue
    commands = ["enable", f"traceroute {destination}"]
    result = await queue.configure_device(source, commands)

    if result.success:
        output = result.output or "(waiting for traceroute...)"
        return f"Traceroute from {source} to {destination}:\n{output}"
    return f"✗ Traceroute failed: {result.error}"


@mcp.tool()
async def pt_show_interfaces(
    device_name: Annotated[str, Field(description="Device name to query")],
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Show interface status and IP configuration for a device.

    Executes 'show ip interface brief' to display a summary of all interfaces.
    """
    queue = ctx.request_context.lifespan_context.queue
    result = await queue.configure_device(device_name, ["enable", "show ip interface brief"])

    if result.success:
        output = result.output or "(no output — ensure device is configured)"
        return f"Interfaces on {device_name}:\n{output}"
    return f"✗ Failed to get interfaces for {device_name}: {result.error}"


# ------------------------------------------------------------------ #
# Helpers                                                              #
# ------------------------------------------------------------------ #


def _resolve_param(value: str, params: dict) -> str:
    """Replace {key} placeholders in a string with params values."""
    for key, val in params.items():
        value = value.replace(f"{{{key}}}", str(val))
    return value
