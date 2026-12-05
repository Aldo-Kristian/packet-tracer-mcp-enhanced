"""Regression tests for the live topology query layer."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from packet_tracer_mcp.bridge.script_builder import ScriptBuilder, expand_port_name  # noqa: E402
from packet_tracer_mcp.bridge.topology import build_topology  # noqa: E402

DEVICES = {
    "devices": [
        {
            "name": "R1",
            "model": "2911",
            "type": 0,
            "x": 277,
            "y": 185,
            "ports": [
                {"name": "Vlan1", "up": False, "protocol_up": False},
                {"name": "GigabitEthernet0/0", "up": False, "protocol_up": False},
            ],
        },
        {
            "name": "SW1",
            "model": "2960-24TT",
            "type": 1,
            "x": 489,
            "y": 188,
            "ports": [
                {"name": "FastEthernet0/1", "up": True, "protocol_up": True},
                {"name": "GigabitEthernet0/1", "up": False, "protocol_up": False},
            ],
        },
        {
            "name": "PC1",
            "model": "PC-PT",
            "type": 8,
            "x": 397,
            "y": 342,
            "ports": [{"name": "FastEthernet0", "up": True, "protocol_up": True}],
        },
        {
            "name": "Power Distribution Device0",
            "model": "Power Distribution Device",
            "type": 45,
            "x": 3898,
            "y": 3885,
            "ports": [],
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


class TopologyQueryTests(unittest.TestCase):
    def test_filters_infrastructure_and_maps_categories(self) -> None:
        topology = build_topology(DEVICES, LINKS)
        names = [device["name"] for device in topology["devices"]]
        self.assertEqual(names, ["R1", "SW1", "PC1"])

        categories = {device["name"]: device["category"] for device in topology["devices"]}
        self.assertEqual(categories, {"R1": "router", "SW1": "switch", "PC1": "pc"})

    def test_marks_connected_ports_and_remote_endpoints(self) -> None:
        topology = build_topology(DEVICES, LINKS)
        r1 = next(device for device in topology["devices"] if device["name"] == "R1")
        port = next(port for port in r1["ports"] if port["name"] == "GigabitEthernet0/0")
        self.assertTrue(port["connected"])
        self.assertEqual(port["remote_device"], "SW1")
        self.assertEqual(port["remote_port"], "GigabitEthernet0/1")

        pc1 = next(device for device in topology["devices"] if device["name"] == "PC1")
        self.assertTrue(pc1["ports"][0]["connected"])

    def test_links_are_normalised(self) -> None:
        topology = build_topology(DEVICES, LINKS)
        self.assertEqual(len(topology["links"]), 2)
        self.assertEqual(topology["links"][0]["cable"], "straight")
        self.assertEqual(topology["summary"], {"device_count": 3, "link_count": 2})

    def test_empty_topology(self) -> None:
        topology = build_topology({"devices": []}, {"links": []})
        self.assertEqual(topology["devices"], [])
        self.assertEqual(topology["links"], [])
        self.assertEqual(topology["state"], "connected")


class ScriptBuilderTests(unittest.TestCase):
    def test_port_expansion(self) -> None:
        self.assertEqual(expand_port_name("Gi0/1"), "GigabitEthernet0/1")
        self.assertEqual(expand_port_name("Fa0/2"), "FastEthernet0/2")
        self.assertEqual(expand_port_name("Se0/0/0"), "Serial0/0/0")
        self.assertEqual(expand_port_name("FastEthernet0"), "FastEthernet0")

    def test_device_script_contains_api_calls_and_path(self) -> None:
        script = ScriptBuilder().topology_devices_script(r"C:\Temp\pt devices.json")
        self.assertIn("ipc.network().getDeviceCount()", script)
        self.assertIn("ipc.systemFileManager().writePlainTextToFile", script)
        self.assertIn(r"C:\\Temp\\pt devices.json", script)

    def test_link_script_contains_api_calls_and_path(self) -> None:
        script = ScriptBuilder().topology_links_script(r"C:\Temp\pt links.json")
        self.assertIn("ipc.network().getLinkCount()", script)
        self.assertIn("getOwnerDevice().getName()", script)
        self.assertIn(r"C:\\Temp\\pt links.json", script)

    def test_link_script_guards_non_link_objects(self) -> None:
        script = ScriptBuilder().topology_links_script("ignored.json")
        self.assertIn("cls==='Antenna'", script)
        self.assertIn("typeof l.getPort1!=='function'", script)

    def test_link_script_skips_antenna_and_keeps_cables(self) -> None:
        """ISSUE-002: a 3702i adds an 'Antenna' link without getPort1.

        Execute the generated script under Node with a fake PT: the antenna and
        an object that is not a link must be skipped, while real cable links
        (including an AP-to-switch cable) must still be reported.
        """
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required to execute the generated script")

        script = ScriptBuilder().topology_links_script("ignored.json")
        harness = r"""
const ap = {getOwnerDevice: () => ({getName: () => "AP1"}), getName: () => "GigabitEthernet0"};
const sw = {getOwnerDevice: () => ({getName: () => "SW1"}), getName: () => "FastEthernet0/1"};
const pc = {getOwnerDevice: () => ({getName: () => "PC1"}), getName: () => "FastEthernet0"};
const cable = {getClassName: () => "Cable", getConnectionType: () => 8100,
  getPort1: () => ap, getPort2: () => sw};
const antenna = {getClassName: () => "Antenna", getConnectionType: () => 8109,
  getPort: () => ap};
const junk = {};
const cableWithoutClass = {getConnectionType: () => 8101,
  getPort1: () => sw, getPort2: () => pc};
const links = [cable, antenna, junk, cableWithoutClass];
globalThis.__written = null;
globalThis.ipc = {
  network: () => ({getLinkCount: () => links.length, getLinkAt: (i) => links[i]}),
  systemFileManager: () => ({writePlainTextToFile: (p, t) => { globalThis.__written = t; }})
};
""" + script + "\nconsole.log(globalThis.__written);\n"

        with tempfile.TemporaryDirectory() as tmp:
            harness_path = Path(tmp) / "harness.js"
            harness_path.write_text(harness, encoding="utf-8")
            proc = subprocess.run(
                [node, str(harness_path)], capture_output=True, text=True, timeout=30
            )

        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(
            payload["links"],
            [
                {
                    "type": 8100,
                    "device1": "AP1",
                    "port1": "GigabitEthernet0",
                    "device2": "SW1",
                    "port2": "FastEthernet0/1",
                },
                {
                    "type": 8101,
                    "device1": "SW1",
                    "port1": "FastEthernet0/1",
                    "device2": "PC1",
                    "port2": "FastEthernet0",
                },
            ],
        )

    def test_remove_device_uses_logical_workspace(self) -> None:
        script = ScriptBuilder().remove_device("PC1")
        self.assertIn("getLogicalWorkspace().removeDevice", script)
        self.assertIn('"PC1"', script)

    def test_remove_link_uses_logical_workspace(self) -> None:
        script = ScriptBuilder().remove_link("SW1", "Fa0/1")
        self.assertIn("getLogicalWorkspace().deleteLink", script)
        self.assertIn('"SW1"', script)
        self.assertIn('"FastEthernet0/1"', script)

    def test_rename_and_move_use_native_device_api(self) -> None:
        builder = ScriptBuilder()
        rename = builder.rename_device("R1", "CORE")
        move = builder.move_device("R1", 10, 20)
        self.assertIn("setName", rename)
        self.assertIn('"CORE"', rename)
        self.assertIn("moveToLocation(10,20)", move)

    def test_clear_topology_keeps_physical_furniture(self) -> None:
        script = ScriptBuilder().clear_topology()
        self.assertIn("removeDevice", script)
        self.assertIn("t==45", script)


if __name__ == "__main__":
    unittest.main()
