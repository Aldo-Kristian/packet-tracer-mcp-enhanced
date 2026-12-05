"""Topology artifact exporters and safe output-path handling."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

_FORMATS = {
    "json": ".json",
    "markdown": ".md",
    "md": ".md",
    "mermaid": ".mmd",
}


def normalize_format(value: str) -> str:
    value = (value or "json").strip().lower()
    if value == "md":
        return "markdown"
    if value not in {"json", "markdown", "mermaid"}:
        raise ValueError("format must be one of: json, markdown, mermaid")
    return value


def export_topology_text(topology: dict[str, Any], fmt: str = "json") -> str:
    fmt = normalize_format(fmt)
    if fmt == "json":
        return json.dumps(topology, indent=2, ensure_ascii=False)
    if fmt == "markdown":
        return _to_markdown(topology)
    return _to_mermaid(topology)


def safe_export_path(
    output_dir: str | None,
    filename: str | None,
    fmt: str,
    *,
    base_dir: Path | None = None,
) -> Path:
    """
    Resolve an export path inside the configured export root.

    ``PT_MCP_EXPORT_DIR`` sets the root (default: ./exports).  Absolute or
    ``..`` paths outside the root are rejected.
    """
    fmt = normalize_format(fmt)
    extension = _FORMATS[fmt]
    root = Path(base_dir or os.environ.get("PT_MCP_EXPORT_DIR", "exports")).resolve()
    target = Path(output_dir) if output_dir else root
    target = target.resolve() if target.is_absolute() else (root / target).resolve()
    if target != root and root not in target.parents:
        raise ValueError(f"output_dir must stay inside {root}")

    raw_name = Path(filename).name if filename else f"topology{extension}"
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name).strip("._")
    if not safe_name:
        safe_name = f"topology{extension}"
    if not safe_name.lower().endswith(extension):
        safe_name = f"{Path(safe_name).stem}{extension}"

    target.mkdir(parents=True, exist_ok=True)
    return target / safe_name


def write_export(
    topology: dict[str, Any],
    fmt: str = "json",
    output_dir: str | None = None,
    filename: str | None = None,
    *,
    base_dir: Path | None = None,
) -> tuple[str, Path]:
    fmt = normalize_format(fmt)
    content = export_topology_text(topology, fmt)
    path = safe_export_path(output_dir, filename, fmt, base_dir=base_dir)
    path.write_text(content, encoding="utf-8")
    return content, path


def _port_map(device: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {port.get("name", ""): port for port in device.get("ports", [])}


def _to_markdown(topology: dict[str, Any]) -> str:
    devices = topology.get("devices", [])
    links = topology.get("links", [])
    lines = [
        "# Packet Tracer Topology",
        "",
        f"- Devices: **{len(devices)}**",
        f"- Links: **{len(links)}**",
        "",
        "## Devices",
        "",
        "| Device | Model | Category | Position | Connected ports |",
        "| --- | --- | --- | --- | --- |",
    ]
    for device in devices:
        ports = [p.get("name", "") for p in device.get("ports", []) if p.get("connected")]
        lines.append(
            f"| {device.get('name', '')} | {device.get('model', '')} | "
            f"{device.get('category', '')} | "
            f"({device.get('x', 0)}, {device.get('y', 0)}) | "
            f"{', '.join(ports) or '-'} |"
        )

    lines.extend(
        [
            "",
            "## Links",
            "",
            "| From | To | Cable | State |",
            "| --- | --- | --- | --- |",
        ]
    )
    by_name = {d.get("name"): d for d in devices}
    for link in links:
        dev1 = by_name.get(link.get("device1"))
        dev2 = by_name.get(link.get("device2"))
        p1 = _port_map(dev1 or {}).get(link.get("port1", ""))
        p2 = _port_map(dev2 or {}).get(link.get("port2", ""))
        up = bool(p1 and p1.get("up")) and bool(p2 and p2.get("up"))
        lines.append(
            f"| {link.get('device1')}:{link.get('port1')} | "
            f"{link.get('device2')}:{link.get('port2')} | "
            f"{link.get('cable', 'unknown')} | {'up' if up else 'down'} |"
        )
    return "\n".join(lines) + "\n"


def _mermaid_label(value: str) -> str:
    return str(value).replace('"', "'").replace("\n", " ")


def _to_mermaid(topology: dict[str, Any]) -> str:
    devices = topology.get("devices", [])
    lines = ["flowchart LR"]
    ids: dict[str, str] = {}
    for index, device in enumerate(devices):
        node_id = f"D{index}"
        ids[device.get("name", "")] = node_id
        label = "<br/>".join(
            [
                _mermaid_label(device.get("name", "")),
                _mermaid_label(device.get("model", "")),
                _mermaid_label(device.get("category", "")),
            ]
        )
        lines.append(f'  {node_id}["{label}"]')

    for link in topology.get("links", []):
        source = ids.get(link.get("device1", ""))
        target = ids.get(link.get("device2", ""))
        if not source or not target:
            continue
        label = _mermaid_label(f"{link.get('port1')} <-> {link.get('port2')} ({link.get('cable')})")
        lines.append(f'  {source} -- "{label}" --> {target}')
    return "\n".join(lines) + "\n"
