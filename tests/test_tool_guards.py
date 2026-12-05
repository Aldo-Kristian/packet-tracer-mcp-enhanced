"""Offline tests for the shared non-IOS guard on IOS CLI tools."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from packet_tracer_mcp.tools.configuration import (
    pt_configure_ip,
    pt_get_running_config,
    pt_save_config,
    pt_send_commands,
)
from packet_tracer_mcp.tools.topology import pt_show_interfaces, pt_traceroute

TOOL_CASES = [
    (
        "pt_traceroute",
        "Traceroute not sent",
        lambda queue: pt_traceroute("PC1", "192.168.1.1", ctx=_context(queue)),
    ),
    (
        "pt_show_interfaces",
        "Interfaces not read",
        lambda queue: pt_show_interfaces("PC1", ctx=_context(queue)),
    ),
    (
        "pt_send_commands",
        "Commands not sent",
        lambda queue: pt_send_commands("PC1", ["show version"], ctx=_context(queue)),
    ),
    (
        "pt_get_running_config",
        "Running config not read",
        lambda queue: pt_get_running_config("PC1", ctx=_context(queue)),
    ),
    (
        "pt_save_config",
        "Configuration not saved",
        lambda queue: pt_save_config("PC1", ctx=_context(queue)),
    ),
    (
        "pt_configure_ip",
        "Configuration not sent",
        lambda queue: pt_configure_ip(
            "PC1",
            "GigabitEthernet0/0",
            "192.168.1.1",
            "255.255.255.0",
            ctx=_context(queue),
        ),
    ),
]

OLD_PREFIX = {
    "pt_traceroute": "Traceroute from PC1 to 192.168.1.1:\n",
    "pt_show_interfaces": "Interfaces on PC1:\n",
    "pt_send_commands": "✓ Commands sent to PC1:",
    "pt_get_running_config": "Running config for PC1:\n\n",
    "pt_save_config": "✓ Configuration saved on PC1",
    "pt_configure_ip": "✓ Configured PC1 GigabitEthernet0/0: 192.168.1.1/255.255.255.0 (up)",
}


def _context(queue):
    class _Lifespan:
        pass

    class _Request:
        lifespan_context = _Lifespan()

    class _Context:
        request_context = _Request()

    ctx = _Context()
    ctx.request_context.lifespan_context.queue = queue
    return ctx


class _Queue:
    def __init__(
        self,
        *,
        category="pc",
        name="PC1",
        success=True,
        output="ok",
        error="",
        topology=None,
        topology_error=None,
    ):
        self.result = SimpleNamespace(success=success, output=output, error=error)
        self.topology = (
            topology
            if topology is not None
            else {"state": "connected", "devices": [{"name": name, "category": category}]}
        )
        self.topology_error = topology_error
        self.topology_calls = 0
        self.configure_calls = []
        self.save_calls = []

    async def get_topology(self):
        self.topology_calls += 1
        if self.topology_error is not None:
            raise self.topology_error
        return self.topology

    async def configure_device(self, name, commands):
        self.configure_calls.append((name, list(commands)))
        return self.result

    async def save_config(self, name):
        self.save_calls.append(name)
        return self.result


@pytest.mark.parametrize("category", ["pc", "laptop", "server"])
@pytest.mark.parametrize(("tool_name", "action", "run"), TOOL_CASES)
def test_non_ios_target_is_refused_without_a_command(tool_name, action, run, category):
    queue = _Queue(category=category)
    text = asyncio.run(run(queue))

    assert queue.configure_calls == []
    assert queue.save_calls == []
    assert queue.topology_calls == 1
    assert f"✗ {action}:" in text
    assert "is not an IOS device" in text
    assert f"category '{category}'" in text
    assert "skipBoot" in text
    assert "router or switch" in text
    assert "VERDICT" not in text
    if tool_name == "pt_configure_ip":
        assert "pt_configure_pc" in text


@pytest.mark.parametrize("category", ["router", "switch"])
@pytest.mark.parametrize(("tool_name", "action", "run"), TOOL_CASES)
def test_ios_target_keeps_the_old_path_and_text(tool_name, action, run, category):
    queue = _Queue(category=category)
    text = asyncio.run(run(queue))

    assert queue.topology_calls == 1
    assert queue.configure_calls or queue.save_calls
    assert text.startswith(OLD_PREFIX[tool_name])
    assert "WARNING:" not in text
    assert "is not an IOS device" not in text


@pytest.mark.parametrize(("tool_name", "action", "run"), TOOL_CASES)
def test_unknown_category_still_sends_with_warning(tool_name, action, run):
    queue = _Queue(
        topology={
            "state": "connected",
            "devices": [{"name": "PC1", "category": "unknown"}],
        }
    )
    text = asyncio.run(run(queue))

    assert queue.topology_calls == 1
    assert queue.configure_calls or queue.save_calls
    assert "WARNING: category for 'PC1' is unknown; using the IOS CLI path." in text


@pytest.mark.parametrize(("tool_name", "action", "run"), TOOL_CASES)
def test_topology_error_still_sends_with_warning(tool_name, action, run):
    queue = _Queue(topology_error=RuntimeError("bridge unavailable"))
    text = asyncio.run(run(queue))

    assert queue.topology_calls == 1
    assert queue.configure_calls or queue.save_calls
    assert "WARNING: live topology lookup failed; using the IOS CLI path." in text


GUARDED_TOOLS = {
    "pt_ping",
    "pt_traceroute",
    "pt_show_interfaces",
    "pt_send_commands",
    "pt_get_running_config",
    "pt_save_config",
    "pt_configure_ip",
}
SAFE_CALLERS = {"pt_fix_topology"}


def _tool_calls(tools_dir: Path) -> tuple[set[str], set[str]]:
    """Return (tools calling configure/save, tools calling check_source)."""
    callers: set[str] = set()
    guarded: set[str] = set()
    for path in tools_dir.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.name.startswith("pt_"):
                continue
            attrs: set[str] = set()
            names: set[str] = set()
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                if isinstance(child.func, ast.Attribute):
                    attrs.add(child.func.attr)
                elif isinstance(child.func, ast.Name):
                    names.add(child.func.id)
            if attrs & {"configure_device", "save_config"}:
                callers.add(node.name)
            if "check_source" in names:
                guarded.add(node.name)
    return callers, guarded


def test_every_configure_device_tool_uses_the_shared_guard():
    tools_dir = Path(__file__).resolve().parents[1] / "src" / "packet_tracer_mcp" / "tools"
    callers, guarded = _tool_calls(tools_dir)

    assert callers == GUARDED_TOOLS | SAFE_CALLERS, (
        "A tool calling configure_device/save_config was added or removed. "
        "Add it to the guarded set with check_source, or to SAFE_CALLERS with a documented reason."
    )
    assert guarded >= GUARDED_TOOLS
    assert SAFE_CALLERS.isdisjoint(guarded)
