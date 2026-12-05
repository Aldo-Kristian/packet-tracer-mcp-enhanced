# Release Guide — Packet Tracer MCP Enhanced 1.0.0

This guide is for a friend installing the enhanced repository on Windows.

> Nothing in this repository has been pushed to GitHub or PyPI. The commands
> below are preparation only.

## 1. Prerequisites

- Windows 10/11
- Python 3.11+ (3.14 tested)
- Cisco Packet Tracer 8.x/9.x
- OpenCode V2 (recommended) or another MCP client

## 2. Get the repository

Recommended location:

```text
C:\path\to\packet-tracer-mcp-enhanced
```

If the folder was shared as a ZIP, extract it there. If it is a Git repo, clone
the default branch (`main`); do not check out a feature branch:

```bash
git clone https://github.com/Aldo-kristian/packet-tracer-mcp-enhanced C:\path\to\packet-tracer-mcp-enhanced
cd C:\path\to\packet-tracer-mcp-enhanced
git branch --show-current
```

## 3. Install the Python environment

```powershell
cd C:\path\to\packet-tracer-mcp-enhanced
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Verify:

```powershell
.venv\Scripts\python.exe -m packet_tracer_mcp --version
.venv\Scripts\python.exe -m pytest -q
```

## 4. Install Builder-MCP.pts

1. Download from:
   <https://github.com/caixax/PTBuilder/releases/tag/release>
2. Verify SHA256:

   ```powershell
   Get-FileHash .\Builder-MCP.pts -Algorithm SHA256
   ```

   Expected:
   `4CF44C678BA17BC1D9A201F9C092855B2A5F5DD02A2C334D713315C7873B792A`
   (82,984 bytes)
3. Packet Tracer → **Extensions → Scripting → Configure PT Script Modules**
4. **Add** the file; set **On Startup**; click **OK**.
5. Restart Packet Tracer.

The `.pts` binary is not included in this repo and has no upstream license file.
Do not redistribute it.

> The old upstream `Builder.pts` binary is not enough: upstream source gained
> auto-polling on 2026-05-20, but the repo binary was last built on 2026-03-29.
> Use the caixax release above.

## 5. Point OpenCode at the new repo

OpenCode V2 uses `mcp.servers`. Generate a config with the exact paths:

```powershell
cd C:\path\to\packet-tracer-mcp-enhanced
.venv\Scripts\python.exe -m packet_tracer_mcp.config_gen `
  --version v2 `
  --output opencode.mcp.json
```

Inspect `opencode.mcp.json`, then merge its `mcp.servers.packet-tracer` entry
into:

```text
C:\path\to\opencode.json
```

Do not blindly replace unrelated OpenCode settings. A minimal V2 block:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "timeout": { "startup": 45000 },
    "servers": {
      "packet-tracer": {
        "type": "local",
        "command": [
          "C:/path/to/packet-tracer-mcp-enhanced/.venv/Scripts/python.exe",
          "-m",
          "packet_tracer_mcp.server"
        ],
        "cwd": "C:/path/to/packet-tracer-mcp-enhanced",
        "environment": {
          "PYTHONUTF8": "1",
          "PYTHONUNBUFFERED": "1"
        },
        "protocol": "legacy",
        "codemode": true
      }
    }
  }
}
```

V1 fallback is documented in `README.md` under “OpenCode configuration”.
After saving, check:

```powershell
opencode mcp list
```

Expected:

```text
✓ packet-tracer  connected
```

If OpenCode was already running, use `/reload` or reconnect the server. A
Packet Tracer restart is needed if the extension stops polling after the MCP
server process is replaced.

## 6. Smoke test

In OpenCode/Code Mode:

```text
Use pt_bridge_status, then pt_query_topology and pt_validate.
Do not modify anything yet.
```

Or:

```powershell
cd C:\path\to\packet-tracer-mcp-enhanced
.venv\Scripts\python.exe scripts/check_live_topology.py
```

If the live OpenCode MCP server already owns port 54321, use the tools or run
the diagnostic with `--force` only when you intend to replace the bridge.

## 7. Build a release wheel

```powershell
.venv\Scripts\python.exe -m build
```

Artifacts:

```text
dist/packet_tracer_mcp_enhanced-1.0.0-py3-none-any.whl
dist/packet_tracer_mcp_enhanced-1.0.0.tar.gz
```

Install the wheel in a clean venv to verify:

```powershell
python -m venv C:\Temp\pt-mcp-clean
C:\Temp\pt-mcp-clean\Scripts\python.exe -m pip install dist\packet_tracer_mcp_enhanced-1.0.0-py3-none-any.whl
C:\Temp\pt-mcp-clean\Scripts\python.exe -m packet_tracer_mcp --version
C:\Temp\pt-mcp-clean\Scripts\python.exe -m packet_tracer_mcp --help
```

On systems where Application Control blocks console `.exe` wrappers, use the
`python -m` form shown above.

## 8. Optional release commands (not run)

Only after the owner approves. Release from `main`, never from a feature branch.

```bash
# 1. Merge the feature work into main (PR or local merge).
git switch main
git merge --no-ff feat/push-startup-config

# 2. Tag the release.
git tag -a v1.0.0 -m "packet-tracer-mcp-enhanced 1.0.0"

# 3. Create the GitHub repo and push main + tag.
gh repo create Aldo-kristian/packet-tracer-mcp-enhanced --public --source . --remote origin
git push -u origin main
git push origin v1.0.0

# 4. Build and attach artifacts to the GitHub release.
python -m build
gh release create v1.0.0 dist/*.whl dist/*.tar.gz \
  --title "packet-tracer-mcp-enhanced 1.0.0" \
  --notes-file CHANGELOG.md
```

PyPI (optional, only after a final review and token/2FA setup). Test on
TestPyPI first, then production:

```bash
python -m twine upload --repository testpypi dist/*
python -m twine upload dist/*
```

Do not publish the `.pts` file, the `dist/` folder, `.venv/`, or any `.pkt`
test file. The release artifacts must not include `.pts`, `.pkt`, `.venv`, or
local `opencode.mcp.json` files.

## 9. Rollback

The previous working copy remains at:

```text
C:\path\to\packet-tracer-mcp
```

The previous live OpenCode config is untouched by this release preparation.
If the new server fails, point `opencode.json` back to the old command/cwd and
reload OpenCode.

## 10. Troubleshooting

- **`PTBuilder is not polling`** — restart Packet Tracer; confirm the module is
  On Startup; confirm hash/source.
- **`Topology query timed out`** — check File Operations privilege; restart PT;
  run the diagnostic with the MCP server stopped.
- **Port 54321 in use** — another bridge is running. Stop it, use the existing
  server, or set `PT_MCP_BRIDGE_PORT` for tests.
- **Port 3000 in use** — choose another `--port` for HTTP transports.
- **MCP tools missing** — `opencode mcp list`; check the command path, cwd, and
  `python -m packet_tracer_mcp.server` manually.
