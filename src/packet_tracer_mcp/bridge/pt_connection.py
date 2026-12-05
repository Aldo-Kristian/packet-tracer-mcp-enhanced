"""
HTTP bridge between Python and Packet Tracer via PTBuilder.

Architecture:
  1. This module runs a local HTTP server on port 54321.
  2. PTBuilder (with MCP bridge) auto-polls GET /next every 500 ms on startup.
  3. When a JS command is queued, /next returns it and PTBuilder executes
     it via $se('runCode', cmd) in PT's Script Engine.
  4. Results come back via POST /result.

Based on the approach from https://github.com/deiviidsito/mcp_packet_tracer
"""

import asyncio
import contextlib
import hmac
import http.server
import json
import logging
import os
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from typing import Any
from urllib.parse import urlsplit

from .script_builder import ScriptBuilder
from .topology import build_topology

logger = logging.getLogger(__name__)


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


try:
    BRIDGE_PORT = int(os.environ.get("PT_MCP_BRIDGE_PORT", "54321"))
except ValueError:
    BRIDGE_PORT = 54321

BRIDGE_HOST = "127.0.0.1"
MAX_QUEUE_BODY = 64 * 1024
HARD_MAX_BODY = 1_000_000
_TOKEN_FILE_PREFIX = "pt-mcp-bridge"


def _token_file(port: int, suffix: str = "shutdown") -> Path:
    return Path(tempfile.gettempdir()) / f"{_TOKEN_FILE_PREFIX}-{port}.{suffix}.token"


def _read_token(port: int, suffix: str = "shutdown") -> str | None:
    try:
        token = _token_file(port, suffix).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return token or None


def _write_token(port: int, token: str, suffix: str = "shutdown") -> None:
    path = _token_file(port, suffix)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token)
    except OSError as exc:
        logger.warning("Could not write bridge token file %s: %s", path, exc)


def _remove_token(port: int, suffix: str = "shutdown") -> None:
    with contextlib.suppress(OSError):
        _token_file(port, suffix).unlink()


class PTConnectionError(Exception):
    """Raised when communication with Packet Tracer fails."""


class PTCommandBridge:
    """
    Loopback-only HTTP bridge that Builder-MCP.pts polls for JS commands.

    Security defaults:
      * binds to 127.0.0.1 only
      * /queue is disabled unless PT_MCP_ALLOW_QUEUE=1 and a token is supplied
      * /shutdown requires a per-process token stored in a 0600 temp file
      * browser origins are allow-listed; CORS is never wildcard
    """

    def __init__(
        self,
        port: int = BRIDGE_PORT,
        *,
        allow_queue: bool | None = None,
        queue_token: str | None = None,
    ):
        self.port = port
        self._queue: Queue[str] = Queue()
        self._server = None
        self._thread = None
        self._last_poll: float = 0.0
        self._started_at = time.time()
        self._origin_lock = threading.Lock()
        self._origin_rejection_counts: dict[str, int] = {}
        self._origin_last_log: dict[str, float] = {}
        self._host_rejection_counts: dict[str, int] = {}
        self._host_last_log: dict[str, float] = {}
        self._shutdown_token: str | None = None
        self._allow_queue = _env_flag("PT_MCP_ALLOW_QUEUE") if allow_queue is None else allow_queue
        self._queue_token = queue_token or os.environ.get("PT_MCP_QUEUE_TOKEN")

    # -- lifecycle ------------------------------------------------------

    def _kill_stale_server(self) -> None:
        """Shut down a leftover bridge server from a previous MCP process."""
        token = _read_token(self.port)
        headers = {"X-Bridge-Token": token} if token else {}
        try:
            request = urllib.request.Request(
                f"http://{BRIDGE_HOST}:{self.port}/shutdown", headers=headers
            )
            with urllib.request.urlopen(request, timeout=1.5) as response:
                response.read()
        except (OSError, urllib.error.URLError):
            pass
        finally:
            _remove_token(self.port)
            time.sleep(0.2)

    def start(self) -> None:
        self._kill_stale_server()
        bridge = self

        class Handler(http.server.BaseHTTPRequestHandler):
            server_version = "pt-mcp-bridge/1.0"

            def do_GET(self):
                if not self._guard_host():
                    return
                if not self._guard_origin():
                    return
                path = urlsplit(self.path).path
                if path == "/next":
                    bridge._last_poll = time.time()
                    try:
                        cmd = bridge._queue.get_nowait()
                    except Empty:
                        cmd = ""
                    self._respond(200, cmd)
                elif path == "/ping":
                    self._respond(200, "pong")
                elif path == "/status":
                    self._respond(200, json.dumps(bridge.status()))
                elif path == "/shutdown":
                    if not (
                        bridge._client_is_loopback(self.client_address[0])
                        and bridge._check_shutdown_token(self.headers)
                    ):
                        self._respond(403, "forbidden")
                        return
                    self._respond(200, "bye")
                    threading.Thread(target=bridge._server.shutdown, daemon=True).start()
                else:
                    self._respond(404, "")

            def do_POST(self):
                if not self._guard_host():
                    return
                if not self._guard_origin():
                    return
                path = urlsplit(self.path).path
                if path != "/queue":
                    self._respond(404, "")
                    return
                # Drain the body before an error response; otherwise Windows
                # clients see a connection reset instead of the status code.
                body = self._read_body()
                if body is None:
                    return
                if not bridge._allow_queue:
                    # Hide the endpoint entirely in the default configuration.
                    self._respond(404, "")
                    return
                if not bridge._check_queue_token(self.headers):
                    self._respond(403, "forbidden")
                    return
                if not body.strip():
                    self._respond(400, "empty body")
                    return
                bridge.enqueue(body)
                self._respond(200, "queued")

            def do_OPTIONS(self):
                if not self._guard_host():
                    return
                if not self._guard_origin():
                    return
                self._respond(204, "")

            def _path(self) -> str:
                return urlsplit(self.path).path

            def _origin(self) -> str | None:
                return self.headers.get("Origin")

            def _guard_host(self) -> bool:
                host = self.headers.get("Host")
                if bridge._host_allowed(host):
                    return True
                bridge._record_host_rejection(host)
                self._respond(403, "host not allowed", cors=False)
                return False

            def _guard_origin(self) -> bool:
                origin = self._origin()
                if bridge._origin_allowed(origin):
                    return True
                bridge._record_origin_rejection(origin)
                self._respond(403, "origin not allowed")
                return False

            def _read_body(self) -> str | None:
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                except ValueError:
                    self._respond(400, "invalid content-length")
                    return None
                if length < 0 or length > HARD_MAX_BODY:
                    self.close_connection = True
                    self._respond(413, "payload too large")
                    return None
                if length == 0:
                    return ""
                raw = self.rfile.read(length)
                if length > MAX_QUEUE_BODY:
                    self._respond(413, "payload too large")
                    return None
                try:
                    return raw.decode("utf-8")
                except UnicodeDecodeError:
                    self._respond(400, "invalid utf-8")
                    return None

            def _respond(self, code: int, body: str, *, cors: bool = True) -> None:
                payload = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if cors:
                    self._cors()
                self.end_headers()
                if payload:
                    self.wfile.write(payload)

            def _cors(self) -> None:
                origin = self._origin()
                if origin and bridge._origin_allowed(origin):
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header(
                    "Access-Control-Allow-Headers",
                    "Content-Type, X-Bridge-Token, Authorization",
                )
                self.send_header("Access-Control-Max-Age", "600")

            def log_message(self, fmt: str, *args: Any) -> None:
                logger.debug("bridge %s %s", self.command, self._path())

        ThreadingHTTPServer.allow_reuse_address = False
        self._server = ThreadingHTTPServer((BRIDGE_HOST, self.port), Handler)
        self.port = int(self._server.server_address[1])
        self._shutdown_token = secrets.token_urlsafe(32)
        _write_token(self.port, self._shutdown_token)

        if self._allow_queue:
            if not self._queue_token:
                self._queue_token = secrets.token_urlsafe(24)
                _write_token(self.port, self._queue_token, suffix="queue")
            logger.warning(
                "Bridge /queue endpoint is enabled; token required. "
                "Prefer the MCP tools instead of /queue."
            )

        self._started_at = time.time()
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        logger.info(
            "PT bridge listening on http://%s:%d (queue enabled=%s)",
            BRIDGE_HOST,
            self.port,
            self._allow_queue,
        )

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        _remove_token(self.port)
        _remove_token(self.port, suffix="queue")

    # -- request policy -------------------------------------------------

    def _host_allowed(self, host: str | None) -> bool:
        """Accept only a loopback host name with the bridge's actual port."""
        if not host:
            return False
        normalized = host.strip().lower()
        return normalized in (
            f"127.0.0.1:{self.port}",
            f"localhost:{self.port}",
            f"[::1]:{self.port}",
        )

    def _origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return True
        if origin == "pt-sm:":
            return True
        origin = origin.strip()
        if origin == "null":
            return True
        if origin.startswith(("this-sm:", "file:", "qrc:")):
            return True
        return origin in (
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
        )

    def _record_origin_rejection(
        self, origin: str | None, *, now: float | None = None
    ) -> tuple[int, bool]:
        """Count a rejected Origin and log it at INFO at most once per 30s."""
        display = (origin or "<missing>").strip()[:100]
        moment = time.time() if now is None else now
        with self._origin_lock:
            count = self._origin_rejection_counts.get(display, 0) + 1
            self._origin_rejection_counts[display] = count
            last_logged = self._origin_last_log.get(display)
            should_log = last_logged is None or (moment - last_logged) >= 30.0
            if should_log:
                self._origin_last_log[display] = moment
        if should_log:
            logger.info(
                "Bridge rejected Origin %r (%d rejection(s) for this origin; "
                "max 1 log/30s)",
                display,
                count,
            )
        return count, should_log

    def _record_host_rejection(
        self, host: str | None, *, now: float | None = None
    ) -> tuple[int, bool]:
        """Count a rejected Host and log it at INFO at most once per 30s."""
        display = (host or "<missing>").strip()[:100]
        moment = time.time() if now is None else now
        with self._origin_lock:
            count = self._host_rejection_counts.get(display, 0) + 1
            self._host_rejection_counts[display] = count
            last_logged = self._host_last_log.get(display)
            should_log = last_logged is None or (moment - last_logged) >= 30.0
            if should_log:
                self._host_last_log[display] = moment
        if should_log:
            logger.info(
                "Bridge rejected Host %r (%d rejection(s) for this host; "
                "max 1 log/30s)",
                display,
                count,
            )
        return count, should_log

    def _client_is_loopback(self, address: str) -> bool:
        return address in {"127.0.0.1", "::1"}

    def _token_matches(self, headers: Any, expected: str | None) -> bool:
        if not expected:
            return False
        provided = headers.get("X-Bridge-Token", "")
        if not provided:
            auth = headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                provided = auth[7:]
        return bool(provided) and hmac.compare_digest(provided, expected)

    def _check_shutdown_token(self, headers: Any) -> bool:
        return self._token_matches(headers, self._shutdown_token)

    def _check_queue_token(self, headers: Any) -> bool:
        return self._token_matches(headers, self._queue_token)

    # -- state ----------------------------------------------------------

    @property
    def last_poll_ago(self) -> float | None:
        if self._last_poll <= 0:
            return None
        return round(time.time() - self._last_poll, 1)

    @property
    def is_connected(self) -> bool:
        return self._last_poll > 0 and (time.time() - self._last_poll) < 5.0

    @property
    def queue_enabled(self) -> bool:
        return self._allow_queue

    def status(self) -> dict[str, Any]:
        return {
            "host": BRIDGE_HOST,
            "port": self.port,
            "connected": self.is_connected,
            "last_poll_ago": self.last_poll_ago,
            "queue_enabled": self._allow_queue,
            "uptime_seconds": round(time.time() - self._started_at, 1),
        }

    def enqueue(self, js: str) -> None:
        self._queue.put(js)


class PTConnection:
    """
    Async wrapper around PTCommandBridge used by the MCP tools.
    """

    def __init__(self, port: int = BRIDGE_PORT) -> None:
        self._bridge = PTCommandBridge(port)
        self._connected = False
        self._bridge_error = ""
        self._builder = ScriptBuilder()
        self._topology_lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def bridge_url(self) -> str:
        return f"http://{BRIDGE_HOST}:{self._bridge.port}"

    def status(self) -> dict[str, Any]:
        """Live bridge/PT status for diagnostics and the bridge tool."""
        state = self._bridge.status()
        state["pt_connected"] = self._bridge.is_connected
        state["bridge_url"] = self.bridge_url
        if self._bridge_error:
            state["bridge_error"] = self._bridge_error
        return state

    async def connect(self) -> bool:
        """Start the bridge server and check if PT is already polling."""
        if self._bridge._server is None:
            try:
                self._bridge.start()
            except OSError as exc:
                self._bridge_error = f"Could not start bridge on port {self._bridge.port}: {exc}"
                logger.error(self._bridge_error)
                self._connected = False
                return False
        self._connected = self._bridge.is_connected
        if not self._connected:
            logger.warning(
                "PTBuilder is not polling yet. "
                "Make sure Packet Tracer is open with the MCP bridge PTBuilder module installed."
            )
        return self._connected

    async def disconnect(self) -> None:
        self._connected = False
        self._bridge.stop()

    async def reconnect(self) -> bool:
        self._connected = self._bridge.is_connected
        return self._connected

    async def send_script(self, js_code: str) -> dict[str, Any]:
        """
        Queue a JS snippet for execution in PT.
        Fire-and-forget: no result returned (PTBuilder doesn't send responses
        unless the script explicitly calls reportResult()).
        """
        if not self._connected:
            # Auto-reconnect: PT may have started polling after MCP server started
            await self.reconnect()
        if not self._connected:
            raise PTConnectionError(
                "PTBuilder is not connected. "
                "Make sure Packet Tracer is open with the MCP bridge PTBuilder module installed."
            )
        self._bridge.enqueue(js_code)
        # Give PT time to pick it up
        await asyncio.sleep(0.6)
        # Confirm bridge is still alive
        if not self._bridge.is_connected:
            self._connected = False
            raise PTConnectionError("PT stopped polling — is Packet Tracer still open?")
        return {"status": "ok", "output": ""}

    async def send_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self.send_script(payload.get("script", ""))

    async def send_script_wait_file(
        self, js_code: str, result_path: str | Path, timeout: float = 15.0
    ) -> dict[str, Any]:
        """
        Queue a JS snippet and wait until it writes a JSON result file.

        This is additive to send_script(): tools that need a return value ask
        the JS snippet to write one small JSON file, then read it here.
        """
        if not self._connected:
            await self.reconnect()
        if not self._connected:
            raise PTConnectionError(
                "PTBuilder is not connected. "
                "Make sure Packet Tracer is open with the MCP bridge PTBuilder module installed."
            )
        path = Path(result_path)
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        self._bridge.enqueue(js_code)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = _read_json_file(path)
            if data is not None:
                return data
            await asyncio.sleep(0.1)
        raise PTConnectionError(
            f"Timed out waiting for Packet Tracer result file ({path.name})."
        )

    async def get_topology_state(self, timeout: float = 15.0) -> dict[str, Any]:
        """
        Query devices and links from Packet Tracer.

        The PTBuilder bridge has no return channel for ``runCode``, so two
        small scripts write device/link JSON to temporary files.  The Python
        side waits for both files, then merges and normalises them.
        """
        async with self._topology_lock:
            if not self._connected:
                await self.reconnect()
            if not self._connected:
                return {
                    "state": "disconnected",
                    "devices": [],
                    "links": [],
                    "error": (
                        "PTBuilder is not polling. Make sure Packet Tracer is open "
                        "with the MCP bridge PTBuilder module installed."
                    ),
                }

            token = uuid.uuid4().hex
            temp_dir = Path(tempfile.gettempdir())
            devices_path = temp_dir / f"pt-mcp-{token}-devices.json"
            links_path = temp_dir / f"pt-mcp-{token}-links.json"

            for path in (devices_path, links_path):
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()

            try:
                await self.send_script(self._builder.topology_devices_script(str(devices_path)))
                await self.send_script(self._builder.topology_links_script(str(links_path)))

                deadline = time.monotonic() + timeout
                devices_raw: dict[str, Any] | None = None
                links_raw: dict[str, Any] | None = None

                while time.monotonic() < deadline:
                    if devices_raw is None:
                        devices_raw = _read_json_file(devices_path)
                    if links_raw is None:
                        links_raw = _read_json_file(links_path)
                    if devices_raw is not None and links_raw is not None:
                        return build_topology(devices_raw, links_raw)
                    await asyncio.sleep(0.1)

                missing = []
                if devices_raw is None:
                    missing.append("devices")
                if links_raw is None:
                    missing.append("links")
                return {
                    "state": "error",
                    "devices": [],
                    "links": [],
                    "error": (
                        "Timed out waiting for Packet Tracer topology data "
                        f"({', '.join(missing)}). The bridge is connected, but "
                        "the PTBuilder script did not write its result file."
                    ),
                }
            except PTConnectionError as exc:
                return {
                    "state": "disconnected",
                    "devices": [],
                    "links": [],
                    "error": str(exc),
                }
            finally:
                for path in (devices_path, links_path):
                    with contextlib.suppress(FileNotFoundError):
                        path.unlink()

    def __repr__(self) -> str:
        status = "connected" if self.connected else "disconnected"
        return f"PTConnection(http-bridge:{self._bridge.port}, {status})"


def _read_json_file(path: Path) -> dict[str, Any] | None:
    """Read JSON if the file exists and is complete; otherwise return None."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
