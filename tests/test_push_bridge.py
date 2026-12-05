from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from packet_tracer_mcp.bridge.command_queue import CommandQueue
from packet_tracer_mcp.bridge.pt_connection import PTConnection, PTConnectionError
from packet_tracer_mcp.bridge.script_builder import ScriptBuilder


class FakeConnection:
    connected = True

    def __init__(self) -> None:
        self.last_js = ""
        self.last_path: Path | None = None

    async def reconnect(self) -> bool:
        return True

    async def send_script_wait_file(
        self, js: str, path: str | Path, timeout: float
    ) -> dict:
        self.last_js = js
        self.last_path = Path(path)
        if "beforeMode" in js:
            data = {"beforeMode": "logout", "afterMode": "user"}
        elif "getMode" in js:
            data = {"mode": "enable", "prompt": "Router#"}
        else:
            data = {"first": 0, "second": "ok"}
        self.last_path.write_text(json.dumps(data), encoding="utf-8")
        return data


def test_new_scripts_never_use_ipc_terminal_line():
    builder = ScriptBuilder()
    state_script = builder.device_state_script("R1", "state.json")
    terminal_script = builder.terminal_enter_script("R1", "enable", "terminal.json")
    command_script = builder.enter_command_script(
        "R1", "hostname R1", "global", "command.json"
    )
    for script in (state_script, terminal_script, command_script):
        assert "getIpcTerminalLine" not in script
    assert "getCommandLine" in state_script
    assert "getCommandLine" in terminal_script
    assert "enterCommand" in terminal_script
    assert "enterCommand" in command_script
    assert '"global"' in command_script


def test_command_queue_get_device_state_uses_result_file():
    connection = FakeConnection()
    queue = CommandQueue(connection)  # type: ignore[arg-type]
    result = asyncio.run(queue.get_device_state("R1", timeout=1.0))
    assert result.success
    assert result.data["mode"] == "enable"
    assert connection.last_path is not None
    assert not connection.last_path.exists()


def test_command_queue_terminal_command_uses_terminal_line():
    connection = FakeConnection()
    queue = CommandQueue(connection)  # type: ignore[arg-type]
    result = asyncio.run(queue.terminal_command("R1", "enable", timeout=1.0))
    assert result.success
    assert result.data["afterMode"] == "user"
    assert "getIpcTerminalLine" not in connection.last_js


def test_command_queue_enter_command_passes_mode_and_reads_result():
    connection = FakeConnection()
    queue = CommandQueue(connection)  # type: ignore[arg-type]
    result = asyncio.run(
        queue.enter_command("R1", "hostname R1", "global", timeout=1.0)
    )
    assert result.success
    assert result.data["first"] == 0
    assert result.output == "ok"
    assert "hostname R1" in connection.last_js
    assert '"global"' in connection.last_js


def test_command_queue_surfaces_js_error():
    class ErrorConnection(FakeConnection):
        async def send_script_wait_file(
            self, js: str, path: str | Path, timeout: float
        ) -> dict:
            return {"error": "device not found"}

    queue = CommandQueue(ErrorConnection())  # type: ignore[arg-type]
    result = asyncio.run(queue.get_device_state("NOPE", timeout=1.0))
    assert result.success is False
    assert "device not found" in result.error


def test_send_script_wait_file_success(monkeypatch, tmp_path):
    connection = PTConnection()
    connection._connected = True
    result_path = tmp_path / "result.json"

    def fake_enqueue(js: str) -> None:
        result_path.write_text(
            json.dumps({"first": 0, "second": "ok"}), encoding="utf-8"
        )

    monkeypatch.setattr(connection._bridge, "enqueue", fake_enqueue)
    data = asyncio.run(
        connection.send_script_wait_file("test();", result_path, timeout=1.0)
    )
    assert data == {"first": 0, "second": "ok"}


def test_send_script_wait_file_timeout(monkeypatch, tmp_path):
    connection = PTConnection()
    connection._connected = True
    monkeypatch.setattr(connection._bridge, "enqueue", lambda js: None)
    with pytest.raises(PTConnectionError, match="Timed out"):
        asyncio.run(
            connection.send_script_wait_file("test();", tmp_path / "r.json", timeout=0.2)
        )


def test_send_script_wait_file_disconnected(monkeypatch, tmp_path):
    connection = PTConnection()
    connection._connected = False

    async def fake_reconnect() -> bool:
        return False

    monkeypatch.setattr(connection, "reconnect", fake_reconnect)
    with pytest.raises(PTConnectionError, match="not connected"):
        asyncio.run(
            connection.send_script_wait_file("test();", tmp_path / "r.json", timeout=0.2)
        )
