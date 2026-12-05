"""UI service: call the same push tools used by MCP, then mask results."""

from __future__ import annotations

import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..push_config import (
    DEFAULT_CONFIG_DIR,
    DEFAULT_LOG_DIR,
    DEFAULT_POLL_THRESHOLD,
    PushConfigError,
    evaluate_watchdog,
    is_ios_category,
    iter_config_file_names,
    mask_secrets,
    skip_reason,
    validate_device_name,
)
from ..tools.push_config import (
    PUSH_BUSY_MESSAGE,
    pt_push_startup_config,
    pt_push_startup_config_all,
)

_WARNING_RE = re.compile(r"Verifikasi running-config: OK \((\d+) peringatan\)")
_STATUS_RE = re.compile(r"(?m)^Status:\s*(\S+)")
_PATH_RE = re.compile(r"(?i)\b[A-Z]:[\\/][^\s]*")


def sanitize_ui_text(text: str) -> str:
    """Mask secrets and server-local absolute paths before returning to UI."""
    return _PATH_RE.sub("[server path]", mask_secrets(text))


class UIService:
    """Thin, testable adapter around the public push tool functions."""

    def __init__(
        self,
        app_context: Any,
        *,
        config_dir: str | None = None,
        log_dir: str | None = None,
        poll_threshold: float | None = None,
        line_delay: float = 0.2,
    ) -> None:
        self.app = app_context
        self.config_dir = config_dir or os.environ.get(
            "PT_MCP_CONFIG_DIR", DEFAULT_CONFIG_DIR
        )
        self.log_dir = log_dir or os.environ.get("PT_MCP_LOG_DIR", DEFAULT_LOG_DIR)
        self.poll_threshold = float(
            poll_threshold
            if poll_threshold is not None
            else os.environ.get("PT_MCP_POLL_THRESHOLD_SECONDS", DEFAULT_POLL_THRESHOLD)
        )
        self.line_delay = line_delay
        self.statuses: dict[str, str] = {}

    def _ctx(self) -> Any:
        return SimpleNamespace(
            request_context=SimpleNamespace(lifespan_context=self.app)
        )

    def is_busy(self) -> bool:
        lock = getattr(self.app, "push_lock", None)
        return bool(lock is not None and lock.locked())

    async def health(self) -> dict[str, Any]:
        status = self.app.connection.status()
        check = evaluate_watchdog(status, self.poll_threshold)
        return {
            "ok": check.ok,
            "kind": check.kind,
            "message": check.message,
            "connected": bool(status.get("connected")),
            "last_poll_ago": status.get("last_poll_ago"),
            "queue_enabled": status.get("queue_enabled"),
        }

    async def list_devices(self) -> dict[str, Any]:
        topology = await self.app.queue.get_topology()
        if topology.get("state") != "connected":
            return {
                "ok": False,
                "error": str(topology.get("error", "topologi tidak tersedia")),
                "devices": [],
            }
        try:
            config_names = set(iter_config_file_names(self.config_dir))
        except PushConfigError as exc:
            return {"ok": False, "error": str(exc), "devices": []}

        devices: list[dict[str, Any]] = []
        for device in topology.get("devices", []):
            name = str(device.get("name", ""))
            category = str(device.get("category", ""))
            ios = is_ios_category(category)
            config_file = f"{name}.txt" if name in config_names else None
            if not ios:
                status = "dilewati"
                reason = skip_reason(category)
            elif config_file is None:
                status = self.statuses.get(name, "belum")
                reason = "file config tidak ditemukan"
            else:
                status = self.statuses.get(name, "belum")
                reason = ""
            devices.append(
                {
                    "name": name,
                    "model": str(device.get("model", "")),
                    "category": category,
                    "config_file": config_file,
                    "config_present": config_file is not None,
                    "status": status,
                    "skip_reason": reason,
                }
            )
        return {
            "ok": True,
            "config_dir_label": Path(self.config_dir).name,
            "devices": devices,
        }

    async def push_one(
        self,
        device: str,
        *,
        dry_run: bool = True,
        write_memory: bool = False,
    ) -> dict[str, Any]:
        if self.is_busy():
            return {"busy": True, "error": "push sedang berjalan"}
        try:
            validate_device_name(device)
        except PushConfigError as exc:
            return {"error": str(exc)}

        health = await self.health()
        if not health["ok"]:
            return {"bridge_error": health, "error": health["message"]}

        text = await pt_push_startup_config(
            device=device,
            config_dir=self.config_dir,
            dry_run=dry_run,
            live_topology=dry_run,
            write_memory=write_memory,
            delay_seconds=self.line_delay,
            ctx=self._ctx(),
            log_dir=self.log_dir,
        )
        if text.startswith(PUSH_BUSY_MESSAGE):
            return {"busy": True, "error": text}
        masked = sanitize_ui_text(text)
        status = self._status_for_single(masked, dry_run)
        self.statuses[device] = status
        return {
            "device": device,
            "dry_run": dry_run,
            "write_memory": write_memory,
            "status": status,
            "text": masked,
        }

    async def push_all(
        self,
        *,
        dry_run: bool = True,
        write_memory: bool = False,
    ) -> dict[str, Any]:
        if self.is_busy():
            return {"busy": True, "error": "push sedang berjalan"}

        health = await self.health()
        if not health["ok"]:
            return {"bridge_error": health, "error": health["message"]}

        text = await pt_push_startup_config_all(
            config_dir=self.config_dir,
            dry_run=dry_run,
            live_topology=dry_run,
            write_memory=write_memory,
            delay_seconds=self.line_delay,
            ctx=self._ctx(),
            log_dir=self.log_dir,
        )
        if text.startswith(PUSH_BUSY_MESSAGE):
            return {"busy": True, "error": text}
        masked = sanitize_ui_text(text)
        statuses = self._statuses_for_all(masked, dry_run)
        self.statuses.update(statuses)
        return {
            "dry_run": dry_run,
            "write_memory": write_memory,
            "statuses": statuses,
            "text": masked,
        }

    @staticmethod
    def _status_for_single(text: str, dry_run: bool) -> str:
        if dry_run:
            return "error" if text.startswith("GAGAL") else "dry-run-ok"
        match = _STATUS_RE.search(text)
        if not match:
            return "error"
        status = match.group(1)
        warnings = _WARNING_RE.search(text)
        warning_count = int(warnings.group(1)) if warnings else 0
        if status == "pushed":
            return "sukses-peringatan" if warning_count else "sukses"
        if status in {"skipped", "stopped"}:
            return "dilewati" if status == "skipped" else "error"
        return "error"

    @staticmethod
    def _statuses_for_all(text: str, dry_run: bool) -> dict[str, str]:
        statuses: dict[str, str] = {}
        sections = re.split(r"(?m)^Device:\s*", text)
        for section in sections[1:]:
            name = section.splitlines()[0].strip() if section.splitlines() else ""
            if not name:
                continue
            if dry_run:
                statuses[name] = "dry-run-ok"
                continue
            match = _STATUS_RE.search(section)
            if not match:
                statuses[name] = "error"
                continue
            status = match.group(1)
            warnings = _WARNING_RE.search(section)
            warning_count = int(warnings.group(1)) if warnings else 0
            if status == "pushed":
                statuses[name] = "sukses-peringatan" if warning_count else "sukses"
            elif status == "skipped":
                statuses[name] = "dilewati"
            else:
                statuses[name] = "error"
        return statuses
