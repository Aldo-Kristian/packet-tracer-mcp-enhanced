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
    def __init__(
        self,
        *,
        success=True,
        output="",
        error="",
        topology=None,
        topology_error=None,
    ):
        self.result = SimpleNamespace(success=success, output=output, error=error)
        self.topology = (
            topology
            if topology is not None
            else {"state": "connected", "devices": []}
        )
        self.topology_error = topology_error
        self.configure_calls = []

    async def get_topology(self):
        if self.topology_error is not None:
            raise self.topology_error
        return self.topology

    async def configure_device(self, name, commands):
        self.configure_calls.append((name, list(commands)))
        return self.result


class _Context:
    def __init__(self, queue):
        class _Request:
            class _Lifespan:
                pass

            lifespan_context = _Lifespan()

        self.request_context = _Request()
        self.request_context.lifespan_context.queue = queue


def _topology(*devices):
    return {"state": "connected", "devices": list(devices)}


def _device(name, category):
    return {"name": name, "category": category}


def test_pt_ping_keeps_old_prefix_and_adds_verdict():
    queue = _Queue(output=HOST_OK, topology=_topology(_device("R1", "router")))
    text = asyncio.run(pt_ping("R1", "192.168.1.10", ctx=_Context(queue)))
    assert text.startswith("Ping from R1 to 192.168.1.10:\n")
    assert text.endswith("VERDICT: ok (sent=4, received=4, loss=0, 0% loss)")
    assert "WARNING:" not in text
    assert queue.configure_calls == [("R1", ["enable", "ping 192.168.1.10"])]


@pytest.mark.parametrize("category", ["router", "switch", "multilayer_switch"])
def test_pt_ping_sends_for_ios_categories(category):
    queue = _Queue(output=HOST_OK, topology=_topology(_device("R1", category)))
    text = asyncio.run(pt_ping("R1", "192.168.1.10", ctx=_Context(queue)))
    assert text.endswith("VERDICT: ok (sent=4, received=4, loss=0, 0% loss)")
    assert queue.configure_calls


@pytest.mark.parametrize("category", ["pc", "laptop", "server", "printer"])
def test_pt_ping_refuses_known_non_ios_source(category):
    queue = _Queue(output=HOST_OK, topology=_topology(_device("HOST1", category)))
    text = asyncio.run(pt_ping("HOST1", "192.168.1.1", ctx=_Context(queue)))
    assert queue.configure_calls == []
    assert "skipBoot" in text
    assert "router atau switch" in text
    assert text.endswith(
        "VERDICT: unknown (source is not an IOS device; ping not sent)"
    )


def test_pt_ping_unknown_category_keeps_old_path_with_warning():
    queue = _Queue(output=HOST_OK, topology=_topology(_device("X1", "unknown")))
    text = asyncio.run(pt_ping("X1", "192.168.1.1", ctx=_Context(queue)))
    assert len(queue.configure_calls) == 1
    assert "WARNING: category for 'X1' is unknown" in text
    assert text.endswith("VERDICT: ok (sent=4, received=4, loss=0, 0% loss)")


def test_pt_ping_topology_error_keeps_old_path_with_warning():
    queue = _Queue(
        output=HOST_OK,
        topology_error=RuntimeError("bridge unavailable"),
    )
    text = asyncio.run(pt_ping("R1", "192.168.1.10", ctx=_Context(queue)))
    assert len(queue.configure_calls) == 1
    assert "WARNING: live topology lookup failed" in text
    assert text.endswith("VERDICT: ok (sent=4, received=4, loss=0, 0% loss)")


def test_pt_ping_empty_output_is_not_success():
    queue = _Queue(output="", topology=_topology(_device("R1", "router")))
    text = asyncio.run(pt_ping("R1", "192.168.1.10", ctx=_Context(queue)))
    assert "(waiting for ping response...)" not in text
    assert "(no ping output captured; connectivity not confirmed)" in text
    assert text.endswith("VERDICT: unknown (no output; ping not confirmed)")


def test_pt_ping_failure_is_unknown():
    queue = _Queue(
        success=False,
        error="bridge down",
        topology=_topology(_device("R1", "router")),
    )
    text = asyncio.run(pt_ping("R1", "192.168.1.10", ctx=_Context(queue)))
    assert text == (
        "✗ Ping failed: bridge down\n"
        "VERDICT: unknown (ping command failed; connectivity not confirmed)"
    )
