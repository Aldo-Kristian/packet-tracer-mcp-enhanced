import asyncio
from types import SimpleNamespace

import pytest

from packet_tracer_mcp.bridge.command_queue import CommandResult
from packet_tracer_mcp.tools.run_show import (
    MAX_SHOW_BYTES,
    pt_run_show,
    validate_show_command,
)


class FakeQueue:
    def __init__(
        self,
        *,
        devices=None,
        output: str = "",
        first: int = 0,
        command_error: str = "",
    ) -> None:
        self.topology = {
            "state": "connected",
            "devices": devices
            if devices is not None
            else [{"name": "R1", "category": "router"}],
            "links": [],
        }
        self.output = output
        self.first = first
        self.command_error = command_error
        self.calls: list[tuple[str, str, str]] = []
        self._readiness_done = False

    async def get_topology(self):
        return self.topology

    async def get_device_state(self, device: str, timeout: float = 15.0):
        return CommandResult(True, data={"mode": "enable", "prompt": "Router#"})

    async def terminal_command(
        self, device: str, command: str, timeout: float = 15.0
    ):
        return CommandResult(True, data={"afterMode": "enable"})

    async def enter_command(
        self,
        device: str,
        command: str,
        mode: str,
        timeout: float = 15.0,
    ):
        self.calls.append((device, command, mode))
        if command == "show version" and not self._readiness_done:
            self._readiness_done = True
            return CommandResult(True, data={"first": 0, "second": ""})
        if self.command_error:
            return CommandResult(False, error=self.command_error)
        return CommandResult(
            True,
            data={"first": self.first, "second": self.output},
            output=self.output,
        )


class FakeConnection:
    def status(self):
        return {
            "connected": True,
            "last_poll_ago": 0.1,
            "pt_connected": True,
        }


class FakeLifespan:
    def __init__(self, queue: FakeQueue, lock=None) -> None:
        self.queue = queue
        self.connection = FakeConnection()
        self.push_lock = lock or asyncio.Lock()


class FakeContext:
    def __init__(self, queue: FakeQueue, lock=None) -> None:
        self.request_context = SimpleNamespace(
            lifespan_context=FakeLifespan(queue, lock)
        )


def run_show(
    queue: FakeQueue,
    *,
    device: str = "R1",
    command: str = "show version",
    mask_secrets: bool = True,
    lock=None,
) -> str:
    return asyncio.run(
        pt_run_show(
            device=device,
            command=command,
            mask_secrets=mask_secrets,
            ctx=FakeContext(queue, lock),
        )
    )


def test_show_prefix_is_case_insensitive_and_returns_full_output():
    queue = FakeQueue(output="Cisco IOS Software")
    text = run_show(queue, command="SHOW VERSION")
    assert "Status: ok" in text
    assert "First: 0" in text
    assert f"Length: {len('Cisco IOS Software')} karakter" in text
    assert "Cisco IOS Software" in text
    assert queue.calls[-1] == ("R1", "SHOW VERSION", "enable")


@pytest.mark.parametrize(
    "command",
    [
        "configure terminal",
        "ping 10.0.0.1",
        "traceroute 10.0.0.1",
        "show x | include y",
        "show x; reload",
        "show x\nreload",
        "show x\rreload",
        "show x\x01",
        "show tech",
        "show tech-support",
        "SHOW TECH-SUPPORT",
        " show version",
        "show " + "x" * 200,
    ],
)
def test_unsafe_commands_are_rejected_without_bridge_calls(command):
    queue = FakeQueue()
    text = run_show(queue, command=command)
    assert "Status: ditolak" in text
    assert queue.calls == []


def test_validate_show_command_accepts_lower_and_upper():
    assert validate_show_command("show version") == ""
    assert validate_show_command("SHOW RUNNING-CONFIG") == ""
    assert validate_show_command("show ") == ""


def test_missing_device_is_reported():
    queue = FakeQueue(devices=[])
    text = run_show(queue)
    assert "Status: device_tidak_ada" in text
    assert "tidak ditemukan" in text
    assert queue.calls == []


def test_pc_is_skipped_with_configure_pc_message():
    queue = FakeQueue(devices=[{"name": "PC1", "category": "pc"}])
    text = run_show(queue, device="PC1")
    assert "Status: bukan_ios" in text
    assert "gunakan pt_configure_pc" in text
    assert queue.calls == []


def test_masking_enabled_redacts_secret_lines():
    queue = FakeQueue(
        output=(
            "hostname R1\n"
            "enable secret 5 $1$abc\n"
            "snmp-server community public RO\n"
            "crypto key generate rsa\n"
        )
    )
    text = run_show(queue, command="show running-config", mask_secrets=True)
    assert "Status: ok" in text
    assert "Masked: true" in text
    assert "secret [REDACTED]" in text
    assert "$1$abc" not in text
    assert "community [REDACTED]" in text
    assert "public RO" not in text
    assert "crypto key [REDACTED]" in text


def test_masking_disabled_shows_raw_secrets():
    queue = FakeQueue(
        output=(
            "enable secret 5 $1$abc\n"
            "snmp-server community public RO\n"
            "crypto key generate rsa\n"
        )
    )
    text = run_show(queue, command="show running-config", mask_secrets=False)
    assert "Status: ok" in text
    assert "Masked: false" in text
    assert "$1$abc" in text
    assert "public RO" in text
    assert "crypto key generate rsa" in text
    assert "mask_secrets=False" in text


def test_more_marker_is_output_tidak_lengkap_not_success():
    queue = FakeQueue(output="line1\n--More--\nline2")
    text = run_show(queue, command="show running-config")
    assert "Status: output_tidak_lengkap" in text
    assert "--More--" in text
    assert "Status: ok" not in text


def test_output_over_limit_is_truncated_with_marker():
    queue = FakeQueue(output="A" * (MAX_SHOW_BYTES + 50))
    text = run_show(queue, command="show running-config")
    assert "Status: output_tidak_lengkap" in text
    assert "OUTPUT DIPOTONG" in text
    assert "Original bytes" in text


def test_timeout_status_is_reported():
    queue = FakeQueue(
        command_error="Timed out waiting for Packet Tracer result file"
    )
    text = run_show(queue)
    assert "Status: timeout" in text
    assert "Timed out" in text
    assert "First: -" in text


def test_first_nonzero_is_failure_but_output_is_returned():
    queue = FakeQueue(first=3, output="% Invalid input detected")
    text = run_show(queue)
    assert "Status: gagal" in text
    assert "First: 3" in text
    assert "% Invalid input detected" in text


def test_push_lock_returns_busy_without_bridge_calls():
    async def call_locked():
        queue = FakeQueue()
        lock = asyncio.Lock()
        await lock.acquire()
        ctx = FakeContext(queue, lock)
        try:
            return await pt_run_show(
                device="R1",
                command="show version",
                mask_secrets=True,
                ctx=ctx,
            ), queue
        finally:
            lock.release()

    text, queue = asyncio.run(call_locked())
    assert "Status: sibuk" in text
    assert "[409]" in text
    assert queue.calls == []
