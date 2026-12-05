from __future__ import annotations

import asyncio
import http.client
import json
import logging
import socket
import tempfile
from pathlib import Path

import pytest

from packet_tracer_mcp.bridge.pt_connection import PTCommandBridge, PTConnection


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    payload = response.read()
    response_headers = {key.lower(): value for key, value in response.getheaders()}
    status = response.status
    connection.close()
    return status, response_headers, payload


@pytest.fixture()
def closed_bridge():
    bridge = PTCommandBridge(free_port(), allow_queue=False)
    bridge.start()
    try:
        yield bridge
    finally:
        bridge.stop()


@pytest.fixture()
def queue_bridge():
    bridge = PTCommandBridge(free_port(), allow_queue=True, queue_token="test-queue-token")
    bridge.start()
    try:
        yield bridge
    finally:
        bridge.stop()


def test_bridge_binds_loopback_only(closed_bridge):
    assert closed_bridge._server.server_address[0] == "127.0.0.1"


def test_status_without_origin(closed_bridge):
    status, headers, body = request(closed_bridge.port, "GET", "/status")
    assert status == 200
    assert "access-control-allow-origin" not in headers
    data = json.loads(body)
    assert data["host"] == "127.0.0.1"
    assert data["queue_enabled"] is False
    assert data["connected"] is False


def test_evil_origin_is_rejected(closed_bridge):
    status, _, _ = request(
        closed_bridge.port, "GET", "/status", headers={"Origin": "https://evil.example"}
    )
    assert status == 403


def test_null_origin_is_allowed_without_wildcard(closed_bridge):
    status, headers, _ = request(closed_bridge.port, "GET", "/status", headers={"Origin": "null"})
    assert status == 200
    assert headers["access-control-allow-origin"] == "null"
    assert headers["access-control-allow-origin"] != "*"


def test_preflight_origin_policy(closed_bridge):
    status, headers, _ = request(
        closed_bridge.port,
        "OPTIONS",
        "/status",
        headers={"Origin": "this-sm://bridge", "Access-Control-Request-Method": "GET"},
    )
    assert status == 204
    assert headers["access-control-allow-origin"] == "this-sm://bridge"
    status, _, _ = request(
        closed_bridge.port,
        "OPTIONS",
        "/status",
        headers={"Origin": "https://evil.example"},
    )
    assert status == 403


def test_queue_disabled_by_default(closed_bridge):
    status, _, _ = request(
        closed_bridge.port,
        "POST",
        "/queue",
        body=b'addDevice("X","PC-PT",1,1)',
        headers={"Origin": "null"},
    )
    assert status == 404


def test_shutdown_requires_token(closed_bridge):
    status, _, _ = request(closed_bridge.port, "GET", "/shutdown")
    assert status == 403


def test_queue_requires_token_and_delivers(queue_bridge):
    status, _, _ = request(
        queue_bridge.port,
        "POST",
        "/queue",
        body=b"hello",
        headers={"Origin": "null"},
    )
    assert status == 403

    status, _, _ = request(
        queue_bridge.port,
        "POST",
        "/queue",
        body=b"hello",
        headers={"Origin": "null", "X-Bridge-Token": "test-queue-token"},
    )
    assert status == 200

    status, _, body = request(queue_bridge.port, "GET", "/next")
    assert status == 200
    assert body == b"hello"


def test_queue_body_limit(queue_bridge):
    status, _, _ = request(
        queue_bridge.port,
        "POST",
        "/queue",
        body=b"x" * 70_000,
        headers={"X-Bridge-Token": "test-queue-token"},
    )
    assert status == 413


def test_shutdown_with_token_stops_server():
    bridge = PTCommandBridge(free_port(), allow_queue=False)
    bridge.start()
    token_path = Path(tempfile.gettempdir()) / f"pt-mcp-bridge-{bridge.port}.shutdown.token"
    assert token_path.exists()
    token = token_path.read_text(encoding="utf-8").strip()
    try:
        status, _, _ = request(bridge.port, "GET", "/shutdown", headers={"X-Bridge-Token": token})
        assert status == 200
        bridge._thread.join(timeout=3)
        assert not bridge._thread.is_alive()
    finally:
        bridge.stop()
    assert not token_path.exists()


def test_builder_webview_origin_exact_match(closed_bridge):
    assert closed_bridge._origin_allowed("pt-sm://net.kimknight.ptbuilder")
    assert closed_bridge._origin_allowed("null")
    assert closed_bridge._origin_allowed("this-sm://bridge")
    assert not closed_bridge._origin_allowed(
        "pt-sm://net.kimknight.ptbuilder.evil"
    )
    assert not closed_bridge._origin_allowed("pt-sm://evil")
    assert not closed_bridge._origin_allowed(
        "pt-sm://net.kimknight.ptbuilder/x"
    )
    assert not closed_bridge._origin_allowed(
        "PT-SM://NET.KIMKNIGHT.PTBUILDER"
    )
    assert not closed_bridge._origin_allowed(
        "pt-sm://net.kimknight.ptbuilder:443"
    )


def test_builder_origin_403_happens_before_last_poll(closed_bridge):
    assert closed_bridge.last_poll_ago is None
    status, _, body = request(
        closed_bridge.port,
        "GET",
        "/next",
        headers={"Origin": "pt-sm://net.kimknight.ptbuilder.evil"},
    )
    assert status == 403
    assert body == b"origin not allowed"
    assert closed_bridge.last_poll_ago is None

    status, _, _ = request(
        closed_bridge.port,
        "GET",
        "/next",
        headers={"Origin": "pt-sm://net.kimknight.ptbuilder"},
    )
    assert status == 200
    assert closed_bridge.last_poll_ago is not None


def test_null_origin_still_allowed_for_next(closed_bridge):
    assert closed_bridge._origin_allowed("null")
    status, _, _ = request(
        closed_bridge.port,
        "GET",
        "/next",
        headers={"Origin": "null"},
    )
    assert status == 200
    assert closed_bridge.last_poll_ago is not None


def test_origin_rejection_log_is_rate_limited(closed_bridge, caplog):
    caplog.set_level(
        logging.INFO, logger="packet_tracer_mcp.bridge.pt_connection"
    )
    assert closed_bridge._record_origin_rejection(
        "pt-sm://evil", now=1000.0
    ) == (1, True)
    assert closed_bridge._record_origin_rejection(
        "pt-sm://evil", now=1005.0
    ) == (2, False)
    assert closed_bridge._record_origin_rejection(
        "pt-sm://evil", now=1030.0
    ) == (3, True)
    assert closed_bridge._record_origin_rejection(
        "pt-sm://other", now=1031.0
    ) == (1, True)

    messages = [
        record.getMessage()
        for record in caplog.records
        if "rejected Origin" in record.getMessage()
    ]
    assert len(messages) == 3
    assert "pt-sm://evil" in messages[0]
    assert "3 rejection(s)" in messages[1]
    assert "pt-sm://other" in messages[2]
    assert "X-Bridge-Token" not in caplog.text


def test_port_conflict_is_reported_not_fatal():
    port = free_port()
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", port))
    blocker.listen(1)
    try:
        connection = PTConnection(port)
        assert asyncio.run(connection.connect()) is False
        status = connection.status()
        assert "Could not start bridge" in status["bridge_error"]
        assert status["pt_connected"] is False
    finally:
        blocker.close()
