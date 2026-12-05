from __future__ import annotations

import asyncio

import pytest

from packet_tracer_mcp.push_config import mask_secrets
from packet_tracer_mcp.ui.service import UIService, sanitize_ui_text


class FakeQueue:
    async def get_topology(self):
        return {
            "state": "connected",
            "devices": [
                {"name": "R1", "model": "2911", "category": "router"},
                {"name": "SW1", "model": "2960-24TT", "category": "switch"},
                {"name": "PC1", "model": "PC-PT", "category": "pc"},
            ],
            "links": [],
        }


class FakeConnection:
    def status(self):
        return {"connected": True, "last_poll_ago": 0.2}


class FakeApp:
    def __init__(self):
        self.queue = FakeQueue()
        self.connection = FakeConnection()
        self.push_lock = asyncio.Lock()


@pytest.mark.parametrize(
    ("line", "expected", "hidden"),
    [
        ("username admin password cisco", "password [REDACTED]", "cisco"),
        ("enable secret 5 abc", "secret [REDACTED]", "abc"),
        ("snmp-server community public RO", "community [REDACTED]", "public"),
        ("key-string 7 abc", "key-string [REDACTED]", "abc"),
    ],
)
def test_mask_secrets(line, expected, hidden):
    masked = mask_secrets(line)
    assert expected in masked
    assert hidden not in masked


def test_mask_secrets_leaves_normal_line():
    assert mask_secrets("hostname R1") == "hostname R1"


def test_sanitize_ui_text_hides_secret_and_absolute_path():
    text = (
        "Config: C:\\PT-Lab\\configs\\R1.txt\n"
        " password cisco\n"
    )
    safe = sanitize_ui_text(text)
    assert "[server path]" in safe
    assert "[REDACTED]" in safe
    assert "C:\\" not in safe
    assert "cisco" not in safe


def test_status_mapping_single():
    service = UIService(FakeApp())
    pushed_ok = "Status: pushed\nVerifikasi running-config: OK (0 peringatan)"
    pushed_warn = "Status: pushed\nVerifikasi running-config: OK (2 peringatan)"
    assert service._status_for_single(pushed_ok, False) == "sukses"
    assert service._status_for_single(pushed_warn, False) == "sukses-peringatan"
    assert service._status_for_single("Status: pushed_with_errors", False) == "error"
    assert service._status_for_single("Status: skipped", False) == "dilewati"
    assert service._status_for_single("Device: R1\n...", True) == "dry-run-ok"


def test_statuses_for_all():
    text = (
        "Device: R1\nStatus: pushed\n"
        "Verifikasi running-config: OK (0 peringatan)\n"
        "Device: SW1\nStatus: pushed\n"
        "Verifikasi running-config: OK (2 peringatan)\n"
    )
    statuses = UIService._statuses_for_all(text, False)
    assert statuses == {"R1": "sukses", "SW1": "sukses-peringatan"}


def test_list_devices_marks_pc_skip_and_missing_file(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    service = UIService(FakeApp(), config_dir=str(tmp_path))
    result = asyncio.run(service.list_devices())
    assert result["ok"] is True
    devices = {device["name"]: device for device in result["devices"]}
    assert devices["R1"]["config_present"] is True
    assert devices["R1"]["config_file"] == "R1.txt"
    assert devices["SW1"]["config_present"] is False
    assert "file config tidak ditemukan" in devices["SW1"]["skip_reason"]
    assert devices["PC1"]["status"] == "dilewati"
    assert "pt_configure_pc" in devices["PC1"]["skip_reason"]


def test_push_one_masks_text(monkeypatch, tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")

    async def fake_push(**kwargs):
        return (
            "Device: R1\n"
            "Status: pushed\n"
            "Verifikasi running-config: OK (1 peringatan)\n"
            " password cisco\n"
            "Config: C:\\PT-Lab\\configs\\R1.txt\n"
        )

    monkeypatch.setattr(
        "packet_tracer_mcp.ui.service.pt_push_startup_config", fake_push
    )
    service = UIService(FakeApp(), config_dir=str(tmp_path))
    result = asyncio.run(service.push_one("R1", dry_run=False, write_memory=False))
    assert result["status"] == "sukses-peringatan"
    assert "[REDACTED]" in result["text"]
    assert "[server path]" in result["text"]
    assert "cisco" not in result["text"]
    assert "C:\\" not in result["text"]
    assert service.statuses["R1"] == "sukses-peringatan"


def test_push_all_statuses(monkeypatch, tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")

    async def fake_all(**kwargs):
        return (
            "Device: R1\nStatus: pushed\n"
            "Verifikasi running-config: OK (0 peringatan)\n"
            "Device: SW1\nStatus: pushed\n"
            "Verifikasi running-config: OK (1 peringatan)\n"
        )

    monkeypatch.setattr(
        "packet_tracer_mcp.ui.service.pt_push_startup_config_all", fake_all
    )
    service = UIService(FakeApp(), config_dir=str(tmp_path))
    result = asyncio.run(service.push_all(dry_run=False, write_memory=False))
    assert result["statuses"] == {"R1": "sukses", "SW1": "sukses-peringatan"}
    assert service.statuses == {"R1": "sukses", "SW1": "sukses-peringatan"}


def test_is_busy_uses_shared_lock():
    async def check():
        app = FakeApp()
        service = UIService(app)
        await app.push_lock.acquire()
        try:
            return service.is_busy()
        finally:
            app.push_lock.release()

    assert asyncio.run(check()) is True


def test_health_ok():
    service = UIService(FakeApp())
    health = asyncio.run(service.health())
    assert health["ok"] is True
    assert health["connected"] is True
