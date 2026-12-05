from __future__ import annotations

import asyncio
import http.client
import json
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
