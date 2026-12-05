"""MCP prompts for planning and reviewing Packet Tracer topologies."""

from __future__ import annotations

from .compat import FastMCP


def register_prompts(mcp: FastMCP) -> None:
    """Register reusable planning/review prompts."""

    @mcp.prompt(
        "plan_topology",
        description="Turn a network requirement into a safe Packet Tracer build plan.",
    )
    def plan_topology(requirements: str, constraints: str = "") -> str:
        return f"""You are planning a Cisco Packet Tracer topology.

Requirements:
{requirements}

Constraints:
{constraints or "None provided."}

Work in this order:
1. Call pt_bridge_status and report whether Packet Tracer is connected.
2. Call pt_list_templates. If a catalog template fits, call pt_plan_template
   to preview its resolved devices, links, and PTBuilder script. Otherwise
   propose a minimal device/link plan yourself.
3. Produce a plan containing:
   - device list (name, model, role, position)
   - cable list (device:port <-> device:port, cable type)
   - IPv4/IPv6 addressing and VLAN plan
   - per-device IOS configuration outline
   - verification steps (ping/traceroute/show commands)
4. Call pt_validate only when the plan has been applied to Packet Tracer.
5. Do not run pt_clear_topology, pt_fix_topology(confirm=True), or destructive
   changes until the user explicitly confirms.

Return the plan as structured Markdown before doing any live deployment."""

    @mcp.prompt(
        "review_topology",
        description="Review the live topology for connectivity, addressing, and security gaps.",
    )
    def review_topology(
        focus: str = "connectivity, addressing, redundancy, security",
    ) -> str:
        return f"""Review the live Cisco Packet Tracer topology.

Focus areas: {focus}

Work in this order:
1. Call pt_bridge_status.
2. Call pt_query_topology to inspect devices, ports, and links.
3. Call pt_validate and summarize errors/warnings.
4. Call pt_export_topology(format="markdown") to produce a readable table.
5. For connected-but-down IOS links, call pt_fix_topology(confirm=False) and
   present the dry-run plan. Only apply it after user confirmation.
6. Recommend concrete next steps; do not invent device state that the tools
   did not return. If the bridge is disconnected, say so and stop."""
