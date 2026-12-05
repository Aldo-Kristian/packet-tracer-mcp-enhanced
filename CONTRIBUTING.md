# Contributing

Thanks for improving Packet Tracer MCP Enhanced.

## Development setup

```bash
python -m venv .venv
# Windows:
.venv\Scripts\python.exe -m pip install -e ".[dev]"
# macOS/Linux:
# .venv/bin/python -m pip install -e ".[dev]"
```

Run:

```bash
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m build
```

## Guidelines

- Keep the MCP tool interface backward compatible where possible; add optional
  parameters instead of changing required ones.
- Test under both `mcp` 1.x and 2.x when touching imports, tools, or transport
  code. The compatibility shim is in `src/packet_tracer_mcp/compat.py`.
- Do not add `.pts`, `.pkt`, `.pkz`, or other binary Packet Tracer assets.
- Do not copy code from projects without a clear license. See
  `THIRD_PARTY_NOTICES.md`; Deiviidsito had no LICENSE file at audit time.
- Keep the bridge loopback-only and preserve the security tests.
- Never commit `.venv/`, `__pycache__/`, `dist/`, `build/`, token files, or
  exported topology artifacts.
- For live testing, use a **scratch** `.pkt` file. Do not mutate production or
  graded topology files.
- Add a test for every behavior change and update `CHANGELOG.md`.

## Pull request checklist

- [ ] `pytest -q` passes.
- [ ] `ruff check .` passes.
- [ ] `python -m build` succeeds.
- [ ] No binary `.pts`/`.pkt` or secrets committed.
- [ ] Security implications considered (queue, shutdown, origin, exports).
- [ ] Docs/CHANGELOG updated.

## Reporting bugs

Include the OS, Python version, `mcp` version, Packet Tracer version, whether
the live bridge is connected, and the exact tool input/output. Do not include
tokens or private `.pkt` contents.
