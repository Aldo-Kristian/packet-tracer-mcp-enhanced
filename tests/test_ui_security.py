from __future__ import annotations

import asyncio
import http.client
import json
import socket
import threading

import pytest

from packet_tracer_mcp.ui.server import UIPortInUseError, UIServer


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LoopRunner:
    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3)
        self.loop.close()


class FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.busy = False
        self.health_data = {
            "ok": True,
            "connected": True,
            "last_poll_ago": 0.2,
            "kind": "ok",
            "message": "",
            "queue_enabled": False,
        }
        self.devices_data = {
            "ok": True,
            "config_dir_label": "configs-test",
            "devices": [
                {
                    "name": "R1",
                    "model": "2911",
                    "category": "router",
                    "config_file": "R1.txt",
                    "config_present": True,
                    "status": "belum",
                    "skip_reason": "",
                }
            ],
        }

    async def health(self):
        return dict(self.health_data)

    async def list_devices(self):
        return dict(self.devices_data)

    async def push_one(self, device, dry_run=True, write_memory=False):
        self.calls.append(("one", device, dry_run, write_memory))
        return {
            "device": device,
            "dry_run": dry_run,
            "write_memory": write_memory,
            "status": "dry-run-ok",
            "text": "Device: R1\npassword [REDACTED]",
        }

    async def push_all(self, dry_run=True, write_memory=False):
        self.calls.append(("all", dry_run, write_memory))
        return {
            "dry_run": dry_run,
            "write_memory": write_memory,
            "statuses": {},
            "text": "Device: R1\nStatus: pushed",
        }

    def is_busy(self):
        return self.busy


@pytest.fixture()
def ui():
    loop = LoopRunner()
    service = FakeService()
    server = UIServer(object(), loop.loop, port=free_port(), service=service)
    server.start()
    try:
        yield server, service, loop
    finally:
        server.stop()
        loop.stop()


def request(server, method, path, *, token=None, host=None, origin=None, body=None,
            content_type="application/json"):
    headers = {"Host": host or f"127.0.0.1:{server.port}"}
    if token is not None:
        headers["X-UI-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    if body is not None:
        headers["Content-Type"] = content_type
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = response.read()
    response_headers = {key.lower(): value for key, value in response.getheaders()}
    status = response.status
    connection.close()
    return status, response_headers, data


def test_static_shell_and_assets_require_valid_host_without_token(ui):
    server, _service, _loop = ui
    status, headers, body = request(server, "GET", "/")
    assert status == 200
    assert "text/html" in headers["content-type"]
    assert b"first=0" in body
    assert "access-control-allow-origin" not in headers

    status, _, _ = request(server, "GET", "/", host="evil.example")
    assert status == 403

    status, headers, _ = request(server, "GET", "/static/app.js")
    assert status == 200
    assert "javascript" in headers["content-type"]
    status, _, _ = request(server, "GET", "/static/app.js", host="evil.example")
    assert status == 403


def test_api_requires_token(ui):
    server, _service, _loop = ui
    status, _, _ = request(server, "GET", "/api/health")
    assert status == 401
    status, _, _ = request(server, "GET", "/api/health", token="wrong")
    assert status == 401
    status, headers, body = request(server, "GET", "/api/health", token=server.token)
    assert status == 200
    assert json.loads(body)["ok"] is True
    assert "access-control-allow-origin" not in headers


def test_foreign_origin_rejected(ui):
    server, _service, _loop = ui
    status, _, _ = request(
        server,
        "GET",
        "/api/health",
        token=server.token,
        origin="http://evil.example",
    )
    assert status == 403
    status, _, _ = request(
        server,
        "GET",
        "/api/health",
        token=server.token,
        origin=f"http://127.0.0.1:{server.port}",
    )
    assert status == 200


def test_origin_absent_allowed_with_token(ui):
    server, _service, _loop = ui
    status, _, _ = request(server, "GET", "/api/health", token=server.token)
    assert status == 200


def test_host_wrong_port_rejected(ui):
    server, _service, _loop = ui
    status, _, _ = request(
        server,
        "GET",
        "/",
        host=f"127.0.0.1:{server.port + 1}",
    )
    assert status == 403


def test_get_push_is_405_and_does_not_call_service(ui):
    server, service, _loop = ui
    status, headers, _ = request(server, "GET", "/api/push", token=server.token)
    assert status == 405
    assert headers.get("allow") == "POST"
    assert service.calls == []
    status, _, _ = request(server, "GET", "/api/push-all", token=server.token)
    assert status == 405
    assert service.calls == []


def test_post_push_defaults_dry_run_and_write_memory_off(ui):
    server, service, _loop = ui
    status, _, body = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=json.dumps({"device": "R1"}).encode(),
    )
    assert status == 200
    assert service.calls == [("one", "R1", True, False)]
    assert json.loads(body)["dry_run"] is True


def test_write_memory_requires_explicit_true(ui):
    server, service, _loop = ui
    request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=json.dumps(
            {"device": "R1", "dry_run": False, "confirm": True}
        ).encode(),
    )
    assert service.calls[-1] == ("one", "R1", False, False)
    request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=json.dumps(
            {
                "device": "R1",
                "dry_run": False,
                "write_memory": True,
                "confirm": True,
            }
        ).encode(),
    )
    assert service.calls[-1] == ("one", "R1", False, True)


def test_live_push_requires_explicit_confirm(ui):
    server, service, _loop = ui
    status, _, _ = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=json.dumps({"device": "R1", "dry_run": False}).encode(),
    )
    assert status == 400
    assert service.calls == []
    status, _, _ = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=json.dumps(
            {"device": "R1", "dry_run": False, "confirm": True}
        ).encode(),
    )
    assert status == 200
    assert service.calls == [("one", "R1", False, False)]


def test_live_push_all_requires_explicit_confirm(ui):
    server, service, _loop = ui
    status, _, _ = request(
        server,
        "POST",
        "/api/push-all",
        token=server.token,
        body=json.dumps({"dry_run": False}).encode(),
    )
    assert status == 400
    assert service.calls == []
    status, _, _ = request(
        server,
        "POST",
        "/api/push-all",
        token=server.token,
        body=json.dumps({"dry_run": False, "confirm": True}).encode(),
    )
    assert status == 200
    assert service.calls == [("all", False, False)]


def test_push_all_defaults(ui):
    server, service, _loop = ui
    status, _, _ = request(
        server,
        "POST",
        "/api/push-all",
        token=server.token,
        body=json.dumps({}).encode(),
    )
    assert status == 200
    assert service.calls == [("all", True, False)]


def test_path_field_is_rejected(ui):
    server, service, _loop = ui
    status, _, body = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=json.dumps({"device": "R1", "config_dir": "C:\\evil"}).encode(),
    )
    assert status == 400
    assert service.calls == []
    assert "config_dir" not in json.loads(body).get("error", "")


def test_busy_returns_409_and_does_not_call_service(ui):
    server, service, _loop = ui
    service.busy = True
    status, _, body = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=json.dumps({"device": "R1"}).encode(),
    )
    assert status == 409
    assert json.loads(body)["busy"] is True
    assert service.calls == []


def test_body_too_large_is_413(ui):
    server, _service, _loop = ui
    status, _, _ = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=b"x" * 17000,
    )
    assert status == 413


def test_wrong_content_type_is_415(ui):
    server, _service, _loop = ui
    status, _, _ = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=b"{}",
        content_type="text/plain",
    )
    assert status == 415


def test_invalid_json_is_400(ui):
    server, _service, _loop = ui
    status, _, _ = request(
        server,
        "POST",
        "/api/push",
        token=server.token,
        body=b"{",
    )
    assert status == 400


def test_token_in_query_is_not_accepted(ui):
    server, _service, _loop = ui
    status, _, _ = request(server, "GET", f"/api/health?token={server.token}")
    assert status == 401


def test_port_in_use_fails_clearly_without_fallback():
    loop = asyncio.new_event_loop()
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = int(blocker.getsockname()[1])
    server = UIServer(object(), loop, port=port, service=FakeService())
    try:
        with pytest.raises(UIPortInUseError, match="Port kemungkinan dipakai"):
            server.start()
        assert not server.running
    finally:
        blocker.close()
        loop.close()


def test_token_is_not_written_to_stdout(capsys):
    loop = asyncio.new_event_loop()
    server = UIServer(object(), loop, port=free_port(), service=FakeService())
    try:
        server.start()
        captured = capsys.readouterr()
        assert server.token
        assert server.token not in captured.out
        assert server.token in captured.err
    finally:
        server.stop()
        loop.close()


def test_ui_tool_is_registered():
    import packet_tracer_mcp.server  # noqa: F401
    from packet_tracer_mcp.app import mcp

    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert "pt_ui_start" in tools
    assert "local" in (tools["pt_ui_start"].description or "").lower()
