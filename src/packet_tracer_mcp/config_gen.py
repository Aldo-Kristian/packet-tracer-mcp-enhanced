"""Generate OpenCode MCP configuration (V1 and V2 formats)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


def generate_opencode_config(
    version: int = 2,
    *,
    server_name: str = "packet-tracer",
    python_executable: str | None = None,
    cwd: str | None = None,
    protocol: str = "legacy",
    codemode: bool = True,
    startup_timeout_ms: int = 45000,
) -> dict[str, Any]:
    """Build an OpenCode config object without touching the user's live file."""
    if version not in (1, 2):
        raise ValueError("version must be 1 or 2")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", server_name):
        raise ValueError("server_name may contain letters, numbers, _ and - only")

    python = str(Path(python_executable or sys.executable).resolve())
    working_dir = str(Path(cwd or Path.cwd()).resolve())
    command = [python, "-m", "packet_tracer_mcp.server"]
    server: dict[str, Any] = {
        "type": "local",
        "command": command,
        "cwd": working_dir,
        "environment": {
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
        },
    }

    if version == 1:
        return {"mcp": {server_name: server}}

    server["protocol"] = protocol
    server["codemode"] = codemode
    return {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {
            "timeout": {"startup": startup_timeout_ms},
            "servers": {server_name: server},
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate OpenCode MCP config for packet-tracer-mcp-enhanced."
    )
    parser.add_argument("--version", choices=["v1", "v2"], default="v2")
    parser.add_argument("--output", type=Path, help="Write JSON to this file.")
    parser.add_argument("--server-name", default="packet-tracer")
    parser.add_argument("--python", dest="python_executable", default=None)
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--protocol", default="legacy", choices=["legacy", "auto"])
    parser.add_argument("--no-codemode", action="store_true")
    parser.add_argument("--startup-timeout", type=int, default=45000)
    args = parser.parse_args(argv)

    config = generate_opencode_config(
        2 if args.version == "v2" else 1,
        server_name=args.server_name,
        python_executable=args.python_executable,
        cwd=args.cwd,
        protocol=args.protocol,
        codemode=not args.no_codemode,
        startup_timeout_ms=args.startup_timeout,
    )
    text = json.dumps(config, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
