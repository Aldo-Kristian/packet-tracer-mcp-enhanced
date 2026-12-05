"""Offline tests for the honest ping verdict contract."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from packet_tracer_mcp.ping_verdict import classify_ping, format_ping_verdict
from packet_tracer_mcp.tools.topology import pt_ping

HOST_OK = "Packets: Sent = 4, Received = 4, Lost = 0 (0% loss)"
HOST_PARTIAL = "Packets: Sent = 4, Received = 1, Lost = 3 (75% loss)"
HOST_NONE = "Packets: Sent = 4, Received = 0, Lost = 4 (100% loss)"
IOS_OK = "Success rate is 100 percent (5/5), round-trip min/avg/max = 1/1/1 ms"
IOS_PARTIAL = "Success rate is 80 percent (4/5)"
IOS_NONE = "Success rate is 0 percent (0/5)"
IOS_ECHO_PARTIAL = "Type escape sequence to abort.\n!!!!.\nSuccess rate is 80 percent (4/5)"


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (HOST_OK, "ok"),
        (IOS_OK, "ok"),
        (HOST_PARTIAL, "partial"),
        (IOS_PARTIAL, "partial"),
        (HOST_NONE, "none"),
        (IOS_NONE, "none"),
        ("", "unknown"),
        ("(waiting for ping response...)", "unknown"),
        (HOST_OK + "\n--More--", "unknown"),
        ("completely unrelated text", "unknown"),
        ("Success rate is 100 percent (5/5)\n[OUTPUT DIPOTONG: 999 byte]", "unknown"),
    ],
)
def test_classify_ping(output, expected):
    assert classify_ping(output) == expected


def test_partial_loss_is_not_reported_as_ok():
    assert classify_ping(HOST_PARTIAL) != "ok"
    assert classify_ping(IOS_PARTIAL) != "ok"


def test_empty_waiting_and_truncated_are_never_ok():
    for output in ("", "   ", "(waiting for ping response...)", HOST_OK + "\n--More--"):
        assert classify_ping(output) != "ok"


def test_echo_characters_are_understood():
    assert classify_ping("!!!!.") == "partial"
    assert classify_ping("!!!!!") == "ok"
    assert classify_ping(".....") == "none"


def test_partial_verdict_names_sent_received_and_loss():
    line = format_ping_verdict(HOST_PARTIAL)
    assert line.startswith("VERDICT: partial (")
    assert "sent=4" in line
    assert "received=1" in line
    assert "loss=3" in line


def test_unknown_verdict_explains_why():
    assert format_ping_verdict("") == "VERDICT: unknown (no output; ping not confirmed)"
    assert "waiting message only" in format_ping_verdict("(waiting for ping response...)")
    assert "truncated output" in format_ping_verdict(HOST_OK + "\n--More--")


class _Queue:
    def __init__(self, *, success=True, output="", error=""):
        self.result = SimpleNamespace(success=success, output=output, error=error)
        self.commands = []

    async def configure_device(self, name, commands):
        self.commands = list(commands)
        return self.result


class _Context:
    def __init__(self, queue):
        class _Request:
            class _Lifespan:
                pass

            lifespan_context = _Lifespan()

        self.request_context = _Request()
        self.request_context.lifespan_context.queue = queue


def test_pt_ping_keeps_old_prefix_and_adds_verdict():
    text = asyncio.run(pt_ping("PC1", "192.168.1.10", ctx=_Context(_Queue(output=HOST_OK))))
    assert text.startswith("Ping from PC1 to 192.168.1.10:\n")
    assert text.endswith("VERDICT: ok (sent=4, received=4, loss=0, 0% loss)")


def test_pt_ping_empty_output_is_not_success():
    text = asyncio.run(pt_ping("PC1", "192.168.1.10", ctx=_Context(_Queue(output=""))))
    assert "(waiting for ping response...)" not in text
    assert "(no ping output captured; connectivity not confirmed)" in text
    assert text.endswith("VERDICT: unknown (no output; ping not confirmed)")


def test_pt_ping_failure_is_unknown():
    text = asyncio.run(
        pt_ping("PC1", "192.168.1.10", ctx=_Context(_Queue(success=False, error="bridge down")))
    )
    assert text == (
        "✗ Ping failed: bridge down\n"
        "VERDICT: unknown (ping command failed; connectivity not confirmed)"
    )
