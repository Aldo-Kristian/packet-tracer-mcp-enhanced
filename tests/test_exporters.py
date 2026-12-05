from __future__ import annotations

import json

import pytest

from packet_tracer_mcp.bridge.topology import build_topology
from packet_tracer_mcp.exporters import (
    export_topology_text,
    normalize_format,
    safe_export_path,
    write_export,
)

DEVICES = {
    "devices": [
        {
            "name": "R1",
            "model": "2911",
            "type": 0,
            "x": 10,
            "y": 20,
            "ports": [{"name": "GigabitEthernet0/0", "up": False, "protocol_up": False}],
        },
        {
            "name": "SW1",
            "model": "2960-24TT",
            "type": 1,
            "x": 30,
            "y": 40,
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


@pytest.fixture()
def topology():
    return build_topology(DEVICES, LINKS)


def test_normalize_format():
    assert normalize_format("json") == "json"
    assert normalize_format("md") == "markdown"
    with pytest.raises(ValueError):
        normalize_format("yaml")


def test_json_export_is_parseable(topology):
    data = json.loads(export_topology_text(topology, "json"))
    assert data["devices"][0]["name"] == "R1"
    assert data["links"][0]["cable"] == "straight"


def test_markdown_export_contains_tables(topology):
    text = export_topology_text(topology, "markdown")
    assert "# Packet Tracer Topology" in text
    assert "| Device | Model |" in text
    assert "R1" in text
    assert "straight" in text


def test_mermaid_export_contains_nodes_and_edge(topology):
    text = export_topology_text(topology, "mermaid")
    assert text.startswith("flowchart LR")
    assert 'D0["R1<br/>2911<br/>router"]' in text
    assert "-->" in text


def test_safe_export_path_stays_inside_root(tmp_path):
    path = safe_export_path("nested", "../evil.json", "json", base_dir=tmp_path)
    assert path.parent == (tmp_path / "nested").resolve()
    assert path.name == "evil.json"
    assert path.parent.parent == tmp_path.resolve()


def test_safe_export_path_rejects_outside_absolute(tmp_path):
    with pytest.raises(ValueError):
        safe_export_path(str(tmp_path.parent), "topology.json", "json", base_dir=tmp_path)


def test_write_export_writes_file(tmp_path, topology):
    content, path = write_export(
        topology, "markdown", output_dir="artifacts", filename="net", base_dir=tmp_path
    )
    assert path.exists()
    assert path.read_text(encoding="utf-8") == content
    assert path.suffix == ".md"
