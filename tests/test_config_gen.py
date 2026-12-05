from __future__ import annotations

import json

import pytest

from packet_tracer_mcp.config_gen import generate_opencode_config


def test_v2_config_shape(tmp_path):
    config = generate_opencode_config(
        2,
        server_name="packet-tracer",
        python_executable=tmp_path / "python.exe",
        cwd=tmp_path,
    )
    assert config["$schema"] == "https://opencode.ai/config.json"
    server = config["mcp"]["servers"]["packet-tracer"]
    assert server["type"] == "local"
    assert server["command"][-2:] == ["-m", "packet_tracer_mcp.server"]
    assert server["protocol"] == "legacy"
    assert server["codemode"] is True
    assert config["mcp"]["timeout"]["startup"] == 45000
    assert server["cwd"] == str(tmp_path.resolve())
    json.dumps(config)


def test_v1_config_shape(tmp_path):
    config = generate_opencode_config(
        1,
        server_name="pt",
        python_executable=tmp_path / "python.exe",
        cwd=tmp_path,
    )
    assert set(config) == {"mcp"}
    server = config["mcp"]["pt"]
    assert server["type"] == "local"
    assert "protocol" not in server
    assert "codemode" not in server


def test_invalid_version_and_server_name(tmp_path):
    with pytest.raises(ValueError):
        generate_opencode_config(3, cwd=tmp_path)
    with pytest.raises(ValueError):
        generate_opencode_config(2, server_name="bad name", cwd=tmp_path)


def test_config_can_be_written(tmp_path):
    config = generate_opencode_config(2, cwd=tmp_path, python_executable=tmp_path / "python.exe")
    path = tmp_path / "opencode.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8"))["mcp"]["servers"]
