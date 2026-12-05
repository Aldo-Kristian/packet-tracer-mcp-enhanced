"""Local-only HTTP UI server for the enhanced Packet Tracer MCP server."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, ValidationError

from .security import SECURITY_HEADERS, TOKEN_HEADER, UISecurity
from .service import UIService

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 16 * 1024
HARD_MAX_BODY_BYTES = 1_000_000
PUSH_TIMEOUT_SECONDS = 300.0
_READ_TIMEOUT_SECONDS = 30.0
_STATIC_DIR = Path(__file__).parent / "static"
_STATIC_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
}


class UIPortInUseError(RuntimeError):
    """Raised when the local UI cannot bind the requested port."""


class PushRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device: str
    dry_run: bool = True
    write_memory: bool = False
    confirm: bool = False


class PushAllRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool = True
    write_memory: bool = False
    confirm: bool = False


class _ThreadingUIServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


class UIServer:
    """Threaded local UI server; binds 127.0.0.1 and requires a header token."""

    def __init__(
        self,
        app_context: Any,
        loop: asyncio.AbstractEventLoop,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        service: UIService | None = None,
    ) -> None:
        if host != "127.0.0.1":
            raise ValueError("UI hanya boleh bind ke 127.0.0.1")
        self.app = app_context
        self.loop = loop
        self.host = host
        self.port = int(port)
        self.service = service or UIService(app_context)
        self.security: UISecurity | None = None
        self._httpd: _ThreadingUIServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def token(self) -> str:
        return self.security.token if self.security is not None else ""

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        ui = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "pt-mcp-ui/1.0"
            protocol_version = "HTTP/1.1"

            def _path(self) -> str:
                return urlsplit(self.path).path

            def _security(self) -> UISecurity | None:
                return ui.security

            def _guard(self) -> bool:
                security = self._security()
                if security is None:
                    self._json(503, {"error": "UI belum siap"})
                    return False
                if not security.host_allowed(self.headers.get("Host")):
                    self._json(403, {"error": "host not allowed"})
                    return False
                if not security.origin_allowed(self.headers.get("Origin")):
                    self._json(403, {"error": "origin not allowed"})
                    return False
                return True

            def _token_ok(self) -> bool:
                security = self._security()
                if security is None:
                    self._json(503, {"error": "UI belum siap"})
                    return False
                if not security.token_matches(self.headers.get(TOKEN_HEADER)):
                    self._json(
                        401,
                        {
                            "error": "unauthorized",
                            "hint": "Isi X-UI-Token dari output pt_ui_start/stderr.",
                        },
                    )
                    return False
                return True

            def _send(
                self,
                code: int,
                body: bytes,
                content_type: str,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                for key, value in SECURITY_HEADERS.items():
                    self.send_header(key, value)
                if extra_headers:
                    for key, value in extra_headers.items():
                        self.send_header(key, value)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _json(
                self,
                code: int,
                payload: dict[str, Any],
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send(
                    code,
                    body,
                    "application/json; charset=utf-8",
                    extra_headers,
                )

            def _serve_static(self, name: str) -> None:
                content_type = _STATIC_TYPES.get(name)
                if content_type is None:
                    self._json(404, {"error": "not found"})
                    return
                try:
                    body = (_STATIC_DIR / name).read_bytes()
                except OSError:
                    self._json(404, {"error": "not found"})
                    return
                self._send(200, body, content_type)

            def _run(self, coro: Any, timeout: float) -> dict[str, Any]:
                loop = ui.loop
                if loop is None or loop.is_closed():
                    return {"error": "MCP event loop tidak tersedia"}
                try:
                    future = asyncio.run_coroutine_threadsafe(coro, loop)
                    return future.result(timeout=timeout)
                except concurrent.futures.TimeoutError:
                    return {
                        "error": "timeout menunggu operasi",
                        "timeout": True,
                    }
                except Exception as exc:
                    logger.exception("UI operation failed")
                    return {"error": str(exc)}

            def _read_json(self) -> dict[str, Any] | None:
                content_type = self.headers.get("Content-Type", "")
                if not content_type.lower().startswith("application/json"):
                    self._json(415, {"error": "Content-Type harus application/json"})
                    return None
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                except ValueError:
                    self._json(400, {"error": "Content-Length tidak valid"})
                    return None
                if length < 0:
                    self._json(400, {"error": "Content-Length tidak valid"})
                    return None
                if length > MAX_BODY_BYTES:
                    # Drain a bounded request body before replying. Closing the
                    # socket while the client is still writing makes Windows
                    # clients see a connection reset instead of the 413.
                    if length <= HARD_MAX_BODY_BYTES:
                        self.rfile.read(length)
                    else:
                        self.close_connection = True
                    self._json(413, {"error": "body terlalu besar"})
                    return None
                if length == 0:
                    self._json(400, {"error": "body kosong"})
                    return None
                raw = self.rfile.read(length)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._json(400, {"error": "JSON tidak valid"})
                    return None
                if not isinstance(payload, dict):
                    self._json(400, {"error": "body harus objek JSON"})
                    return None
                return payload

            def _push_result(self, result: dict[str, Any]) -> None:
                if result.get("busy"):
                    self._json(409, result)
                    return
                if result.get("bridge_error"):
                    self._json(503, result)
                    return
                if result.get("error"):
                    self._json(400, result)
                    return
                self._json(200, result)

            def do_GET(self) -> None:
                if not self._guard():
                    return
                path = self._path()
                if path in {"/", "/index.html"}:
                    self._serve_static("index.html")
                    return
                if path.startswith("/static/"):
                    self._serve_static(path[len("/static/") :])
                    return
                if path == "/api/health":
                    if not self._token_ok():
                        return
                    self._json(
                        200,
                        self._run(ui.service.health(), _READ_TIMEOUT_SECONDS),
                    )
                    return
                if path == "/api/devices":
                    if not self._token_ok():
                        return
                    result = self._run(
                        ui.service.list_devices(), _READ_TIMEOUT_SECONDS
                    )
                    self._json(200 if result.get("ok") else 503, result)
                    return
                if path in {"/api/push", "/api/push-all"}:
                    if not self._token_ok():
                        return
                    self._json(
                        405,
                        {"error": "method not allowed"},
                        {"Allow": "POST"},
                    )
                    return
                self._json(404, {"error": "not found"})

            def do_POST(self) -> None:
                if not self._guard():
                    return
                path = self._path()
                if path not in {"/api/push", "/api/push-all"}:
                    self._json(404, {"error": "not found"})
                    return
                if not self._token_ok():
                    return
                payload = self._read_json()
                if payload is None:
                    return
                if ui.service.is_busy():
                    self._json(
                        409,
                        {"busy": True, "error": "push sedang berjalan"},
                    )
                    return
                try:
                    if path == "/api/push":
                        request = PushRequest.model_validate(payload)
                        if not request.dry_run and not request.confirm:
                            self._json(
                                400,
                                {
                                    "error": (
                                        "konfirmasi eksplisit diperlukan untuk "
                                        "push nyata (confirm=true)"
                                    )
                                },
                            )
                            return
                        result = self._run(
                            ui.service.push_one(
                                request.device,
                                dry_run=request.dry_run,
                                write_memory=request.write_memory,
                            ),
                            PUSH_TIMEOUT_SECONDS,
                        )
                    else:
                        request = PushAllRequest.model_validate(payload)
                        if not request.dry_run and not request.confirm:
                            self._json(
                                400,
                                {
                                    "error": (
                                        "konfirmasi eksplisit diperlukan untuk "
                                        "Push All nyata (confirm=true)"
                                    )
                                },
                            )
                            return
                        result = self._run(
                            ui.service.push_all(
                                dry_run=request.dry_run,
                                write_memory=request.write_memory,
                            ),
                            PUSH_TIMEOUT_SECONDS,
                        )
                except ValidationError as exc:
                    self._json(
                        400,
                        {"error": "request tidak valid", "detail": exc.errors()},
                    )
                    return
                self._push_result(result)

            def do_OPTIONS(self) -> None:
                if not self._guard():
                    return
                self._json(405, {"error": "CORS disabled"})

            def log_message(self, fmt: str, *args: Any) -> None:
                logger.info("UI %s %s", self.command, self._path())

        try:
            self._httpd = _ThreadingUIServer((self.host, self.port), Handler)
        except OSError as exc:
            raise UIPortInUseError(
                f"UI tidak bisa bind ke {self.host}:{self.port}. "
                f"Port kemungkinan dipakai. Pilih PT_MCP_UI_PORT lain. ({exc})"
            ) from exc

        self.port = int(self._httpd.server_address[1])
        self.security = UISecurity(
            host=self.host,
            port=self.port,
            token=secrets.token_urlsafe(32),
        )
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="pt-mcp-ui",
            daemon=True,
        )
        self._thread.start()
        print(f"[pt-ui] Local UI: {self.url}", file=sys.stderr, flush=True)
        print(
            f"[pt-ui] Token ({TOKEN_HEADER}): {self.token}",
            file=sys.stderr,
            flush=True,
        )

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
