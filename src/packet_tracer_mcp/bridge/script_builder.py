"""
Generates JavaScript code for execution via the PTBuilder extension.

PTBuilder (https://github.com/kimmknight/PTBuilder) provides a JS API
inside Packet Tracer for programmatic topology control.

All user-supplied strings are JSON-encoded before interpolation to prevent
JS injection.
"""

import json
import re
from typing import ClassVar

# Port name abbreviation → full name prefix
_PORT_PREFIXES = [
    (re.compile(r"^Gi(?=\d)"), "GigabitEthernet"),
    (re.compile(r"^Fa(?=\d)"), "FastEthernet"),
    (re.compile(r"^Se(?=\d)"), "Serial"),
    (re.compile(r"^Et(?=\d)"), "Ethernet"),
    (re.compile(r"^Te(?=\d)"), "TenGigabitEthernet"),
]


def _js(value: str) -> str:
    """Safely encode a Python string as a JS string literal."""
    return json.dumps(value)


def expand_port_name(name: str) -> str:
    """Expand abbreviated port names: Gi0/0 → GigabitEthernet0/0, Fa0 → FastEthernet0."""
    for pattern, full in _PORT_PREFIXES:
        if pattern.match(name):
            return pattern.sub(full, name)
    return name


def _expand_port(name: str) -> str:
    """Backward-compatible alias for expand_port_name()."""
    return expand_port_name(name)


class ScriptBuilder:
    """
    Translates MCP tool arguments into PTBuilder JavaScript snippets.

    Each method returns a self-contained JS statement or block that
    can be sent to PT via PTConnection.send_script().
    """

    # ------------------------------------------------------------------ #
    # Devices                                                               #
    # ------------------------------------------------------------------ #

    def add_device(self, name: str, device_type: str, x: int, y: int) -> str:
        """
        Add a device to the PT canvas.

        PTBuilder API: addDevice(name, type, x, y)
        """
        return f"addDevice({_js(name)}, {_js(device_type)}, {int(x)}, {int(y)});"

    def remove_device(self, name: str) -> str:
        """
        Remove a device from the canvas.

        PTBuilder does not define removeDevice(), so use Packet Tracer's
        LogicalWorkspace API directly.
        """
        return (
            f"ipc.appWindow().getActiveWorkspace().getLogicalWorkspace().removeDevice({_js(name)});"
        )

    def move_device(self, name: str, x: int, y: int) -> str:
        """Move a device to a new canvas position."""
        return (
            f"var d=ipc.network().getDevice({_js(name)});"
            f"if(d){{d.moveToLocation({int(x)},{int(y)});}}"
        )

    def rename_device(self, name: str, new_name: str) -> str:
        """Rename a device via Packet Tracer's native Device API."""
        return f"var d=ipc.network().getDevice({_js(name)});if(d){{d.setName({_js(new_name)});}}"

    # ------------------------------------------------------------------ #
    # Connections                                                           #
    # ------------------------------------------------------------------ #

    def add_link(
        self,
        device1: str,
        port1: str,
        device2: str,
        port2: str,
        cable_type: str,
    ) -> str:
        """
        Connect two devices with a cable.

        PTBuilder API: addLink(dev1, port1, dev2, port2, cableType)
        """
        port1 = _expand_port(port1)
        port2 = _expand_port(port2)
        return (
            f"addLink({_js(device1)}, {_js(port1)}, "
            f"{_js(device2)}, {_js(port2)}, {_js(cable_type)});"
        )

    def remove_link(self, device: str, port: str) -> str:
        """
        Disconnect a cable from a port.

        PTBuilder does not define removeLink(), so use Packet Tracer's
        LogicalWorkspace.deleteLink(device, port) directly.
        """
        port = _expand_port(port)
        return (
            "ipc.appWindow().getActiveWorkspace().getLogicalWorkspace()"
            f".deleteLink({_js(device)}, {_js(port)});"
        )

    # ------------------------------------------------------------------ #
    # Configuration (CLI)                                                  #
    # ------------------------------------------------------------------ #

    def configure_pc_ip(
        self, name: str, ip: str, mask: str, gateway: str, dns: str = "", dhcp: bool = False
    ) -> str:
        """PTBuilder: configurePcIp(deviceName, dhcpEnabled, ipaddress, mask, gateway, dns)."""
        return (
            f"configurePcIp({_js(name)}, {str(dhcp).lower()}, "
            f"{_js(ip)}, {_js(mask)}, {_js(gateway)}, {_js(dns)});"
        )

    def configure_device(self, name: str, commands: list[str]) -> str:
        """PTBuilder API: configureIosDevice(name, commands) — newline-separated CLI."""
        skip = {"enable", "conf t", "configure terminal", "end", "exit", "write memory", "wr"}
        filtered = [c.strip() for c in commands if c.strip().lower() not in skip]
        return f"configureIosDevice({_js(name)}, {_js(chr(10).join(filtered))});"

    def save_device_config(self, name: str) -> str:
        """Issue 'copy run start' to persist config."""
        return self.configure_device(name, ["copy running-config startup-config"])

    # ------------------------------------------------------------------ #
    # Explicit-mode startup-config push (new, additive)                   #
    # ------------------------------------------------------------------ #

    def device_state_script(self, name: str, result_path: str) -> str:
        """Read login/enable state from the console line and write it as JSON."""
        return (
            "var o={};try{"
            f"var d=ipc.network().getDevice({_js(name)});"
            "if(!d){o.error='device not found'}else{"
            "var c=d.getCommandLine();"
            "o.mode=c.getMode();o.prompt=c.getPrompt();"
            "o.booting=(typeof d.isBooting==='function')?d.isBooting():null;"
            "o.startup=(typeof d.getStartupFile==='function')?d.getStartupFile():null;"
            "o.file=ipc.appWindow().getActiveFile().getSavedFilename()"
            "}}catch(e){o.error=String(e)}"
            f"ipc.systemFileManager().writePlainTextToFile("
            f"{_js(str(result_path))},JSON.stringify(o));"
        )

    def terminal_enter_script(self, name: str, command: str, result_path: str) -> str:
        """Send input through TerminalLine.enterCommand (login prompts only)."""
        return (
            "var o={};try{"
            f"var d=ipc.network().getDevice({_js(name)});"
            "if(!d){o.error='device not found'}else{"
            "var c=d.getCommandLine();"
            "o.beforeMode=c.getMode();o.beforePrompt=c.getPrompt();"
            f"c.enterCommand({_js(command)});"
            "o.afterMode=c.getMode();o.afterPrompt=c.getPrompt()"
            "}}catch(e){o.error=String(e)}"
            f"ipc.systemFileManager().writePlainTextToFile("
            f"{_js(str(result_path))},JSON.stringify(o));"
        )

    def enter_command_script(
        self, name: str, command: str, mode: str, result_path: str
    ) -> str:
        """Send one CLI line with an explicit PT mode and write first/second JSON."""
        return (
            "var o={};try{"
            f"var d=ipc.network().getDevice({_js(name)});"
            "if(!d){o.error='device not found'}else{"
            f"var r=d.enterCommand({_js(command)},{_js(mode)});"
            "o.first=r.first;o.second=String(r.second)"
            "}}catch(e){o.error=String(e)}"
            f"ipc.systemFileManager().writePlainTextToFile("
            f"{_js(str(result_path))},JSON.stringify(o));"
        )

    # ------------------------------------------------------------------ #
    # Topology                                                             #
    # ------------------------------------------------------------------ #

    def clear_topology(self) -> str:
        """Remove every user device, keeping PT physical-workspace furniture."""
        return (
            "var ws=ipc.appWindow().getActiveWorkspace().getLogicalWorkspace();"
            "var n=ipc.network().getDeviceCount();"
            "for(var i=n-1;i>=0;i--){"
            "var d=ipc.network().getDeviceAt(i);"
            "var m=d.getModel();var t=d.getType();"
            "if(t==45||m=='Power Distribution Device')continue;"
            "ws.removeDevice(d.getName());"
            "}"
        )

    def topology_devices_script(self, result_path: str) -> str:
        """
        Dump devices and ports to a JSON file from inside Packet Tracer.

        PTBuilder's MCP bridge does not return values from ``runCode``, so the
        script writes its result to a file and the Python side polls for it.
        """
        return (
            "var o={devices:[]};"
            "var n=ipc.network().getDeviceCount();"
            "for(var i=0;i<n;i++){"
            "var d=ipc.network().getDeviceAt(i);"
            "var v={name:d.getName(),model:d.getModel(),type:d.getType(),"
            "x:d.getXCoordinate(),y:d.getYCoordinate(),ports:[]};"
            "var pn=d.getPorts();"
            "for(var j=0;j<pn.length;j++){"
            "var p=d.getPort(pn[j]);"
            "if(!p)continue;"
            "v.ports.push({name:p.getName(),up:p.isPortUp(),protocol_up:p.isProtocolUp()});"
            "}"
            "o.devices.push(v);"
            "}"
            f"ipc.systemFileManager().writePlainTextToFile({_js(str(result_path))},JSON.stringify(o));"
        )

    def topology_links_script(self, result_path: str) -> str:
        """Dump cables and their endpoints to a JSON file from inside PT.

        PT counts a lightweight AP's radio signal as a link (Link class
        ``Antenna``): it has ``getPort()`` but no ``getPort1``/``getPort2``, so
        an unguarded dump throws and kills Bridge polling (ISSUE-002). Skip only
        objects that are not cable links; a cabled AP-to-switch link has both
        port getters and is still reported.
        """
        return (
            "var o={links:[]};"
            "var n=ipc.network().getLinkCount();"
            "for(var i=0;i<n;i++){"
            "var l=ipc.network().getLinkAt(i);"
            "if(!l)continue;"
            "var cls='';try{cls=String(l.getClassName());}catch(e){}"
            "if(cls==='Antenna')continue;"
            "if(typeof l.getPort1!=='function'||typeof l.getPort2!=='function')continue;"
            "try{"
            "var p1=l.getPort1();"
            "var p2=l.getPort2();"
            "o.links.push({type:l.getConnectionType(),"
            "device1:p1.getOwnerDevice().getName(),port1:p1.getName(),"
            "device2:p2.getOwnerDevice().getName(),port2:p2.getName()});"
            "}catch(e){}"
            "}"
            f"ipc.systemFileManager().writePlainTextToFile({_js(str(result_path))},JSON.stringify(o));"
        )

    # ------------------------------------------------------------------ #
    # Composite builders                                                   #
    # ------------------------------------------------------------------ #

    def build_topology(
        self,
        devices: list[dict],
        connections: list[dict],
    ) -> str:
        """
        Generate a full topology script from device and connection lists.

        devices: [{"name": str, "type": str, "x": int, "y": int}, ...]
        connections: [
            {
              "from_device": str, "from_port": str,
              "to_device": str,   "to_port": str,
              "cable": str
            }, ...
        ]
        """
        statements: list[str] = []

        for dev in devices:
            statements.append(
                self.add_device(dev["name"], dev["type"], dev.get("x", 100), dev.get("y", 100))
            )

        for conn in connections:
            cable_key = conn.get("cable", "straight")
            cable = self.resolve_cable_type(cable_key)
            statements.append(
                self.add_link(
                    conn["from_device"],
                    conn["from_port"],
                    conn["to_device"],
                    conn["to_port"],
                    cable,
                )
            )

        return "\n".join(statements)

    # ------------------------------------------------------------------ #
    # Cable type helpers                                                   #
    # ------------------------------------------------------------------ #

    # Maps our internal cable keys to the PTBuilder string PT expects
    # PTBuilder allLinkTypes keys (from links.js)
    CABLE_TYPE_MAP: ClassVar[dict[str, str]] = {
        "auto": "straight",
        "straight": "straight",
        "crossover": "cross",
        "cross": "cross",
        "serial_dce": "serial",
        "serial_dte": "serial",
        "serial": "serial",
        "console": "console",
        "fiber": "fiber",
        "usb": "usb",
        "wireless": "wireless",
        "coaxial": "coaxial",
    }

    # Auto cable rules by device category pair
    _CABLE_RULES: ClassVar[dict[tuple[str, str], str]] = {
        ("router", "switch"): "straight",
        ("switch", "router"): "straight",
        ("switch", "pc"): "straight",
        ("pc", "switch"): "straight",
        ("switch", "server"): "straight",
        ("server", "switch"): "straight",
        ("switch", "laptop"): "straight",
        ("laptop", "switch"): "straight",
        ("switch", "accesspoint"): "straight",
        ("accesspoint", "switch"): "straight",
        ("switch", "phone"): "straight",
        ("phone", "switch"): "straight",
        ("router", "router"): "cross",
        ("switch", "switch"): "cross",
        ("router", "pc"): "cross",
        ("pc", "router"): "cross",
        ("router", "server"): "cross",
        ("server", "router"): "cross",
        ("router", "cloud"): "straight",
        ("cloud", "router"): "straight",
    }

    @classmethod
    def resolve_cable_type(
        cls,
        cable_key: str,
        src_category: str = "",
        dst_category: str = "",
    ) -> str:
        if cable_key != "auto":
            return cls.CABLE_TYPE_MAP.get(cable_key, "straight")
        return cls._CABLE_RULES.get((src_category, dst_category), "straight")
