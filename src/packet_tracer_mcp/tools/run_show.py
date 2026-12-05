"""Read-only ``show`` command tool with a strict allowlist."""

from __future__ import annotations

import re
from typing import Annotated

from mcp.server.session import ServerSession
from pydantic import Field

from ..app import AppContext, mcp
from ..compat import Context
from ..push_config import (
    DEFAULT_COMMAND_TIMEOUT,
    DEFAULT_POLL_THRESHOLD,
    DEFAULT_PRECONDITION_ATTEMPTS,
    ensure_enable,
    is_ios_category,
    skip_reason,
)
from ..push_config import mask_secrets as mask_secret_text

MAX_COMMAND_CHARS = 200
MAX_SHOW_BYTES = 256 * 1024
BUSY_MESSAGE = (
    "GAGAL: [409] operasi show/push lain sedang berjalan. Tunggu hingga selesai."
)

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SHOW_TECH_RE = re.compile(
    r"^show\s+tech(?:-support)?(?:\s|$)",
    re.IGNORECASE,
)


def validate_show_command(command: str) -> str:
    """Return an error message for an unsafe command, or an empty string."""
    if command[:5].lower() != "show ":
        return "perintah harus diawali 'show '"
    if len(command) > MAX_COMMAND_CHARS:
        return (
            f"perintah terlalu panjang ({len(command)} karakter; "
            f"maksimum {MAX_COMMAND_CHARS})"
        )
    if _CONTROL_RE.search(command):
        return "perintah mengandung karakter kontrol"
    if "|" in command or ";" in command:
        return "perintah mengandung '|' atau ';'"
    if _SHOW_TECH_RE.match(command):
        return (
            "perintah show tech/show tech-support tidak diizinkan "
            "(output tidak terbatas)"
        )
    return ""


def _is_timeout(message: str) -> bool:
    lowered = message.lower()
    return "timed out" in lowered or "timeout" in lowered


def _format_result(
    *,
    device: str,
    command: str,
    status: str,
    first: int | None,
    output: str,
    masked: bool,
    note: str = "",
    original_bytes: int | None = None,
) -> str:
    lines = [
        f"Device: {device}",
        f"Command: {command}",
        f"Status: {status}",
        f"First: {first if first is not None else '-'}",
        f"Length: {len(output)} karakter",
        f"Masked: {'true' if masked else 'false'}",
    ]
    if original_bytes is not None and original_bytes != len(output.encode("utf-8")):
        lines.append(f"Original bytes: {original_bytes}")
    if note:
        lines.append(f"Note: {note}")
    lines.append("Output:")
    lines.append(output if output else "(kosong)")
    return "\n".join(lines)


def _error(
    *,
    device: str,
    command: str,
    status: str,
    message: str,
) -> str:
    return _format_result(
        device=device,
        command=command,
        status=status,
        first=None,
        output="",
        masked=True,
        note=message,
    )


def _cap_output(output: str) -> tuple[str, bool, int]:
    """Return (capped output, truncated, original byte count)."""
    original_bytes = len(output.encode("utf-8"))
    if original_bytes <= MAX_SHOW_BYTES:
        return output, False, original_bytes
    capped = output.encode("utf-8")[:MAX_SHOW_BYTES].decode(
        "utf-8", errors="ignore"
    )
    marker = (
        f"\n\n[OUTPUT DIPOTONG: {original_bytes} byte > "
        f"{MAX_SHOW_BYTES} byte]"
    )
    return capped + marker, True, original_bytes


async def _run_show(
    device: str,
    command: str,
    mask: bool,
    ctx: Context[ServerSession, AppContext],
) -> str:
    lifespan = ctx.request_context.lifespan_context
    queue = lifespan.queue
    topology = await queue.get_topology()
    if topology.get("state") != "connected":
        detail = topology.get("error", topology.get("state", "unknown"))
        return _error(
            device=device,
            command=command,
            status="gagal",
            message=f"topologi tidak tersedia: {detail}",
        )

    devices = topology.get("devices", [])
    target = next(
        (item for item in devices if item.get("name") == device),
        None,
    )
    if target is None:
        names = ", ".join(str(item.get("name")) for item in devices) or "(kosong)"
        return _error(
            device=device,
            command=command,
            status="device_tidak_ada",
            message=f"device '{device}' tidak ditemukan. Device tersedia: {names}",
        )

    category = str(target.get("category", ""))
    if not is_ios_category(category):
        return _error(
            device=device,
            command=command,
            status="bukan_ios",
            message=f"Device '{device}' dilewati: {skip_reason(category)}",
        )

    connection = getattr(lifespan, "connection", None)
    status_provider = connection.status if connection is not None else None

    precondition = await ensure_enable(
        queue,
        device,
        attempts=DEFAULT_PRECONDITION_ATTEMPTS,
        timeout=DEFAULT_COMMAND_TIMEOUT,
        status_provider=status_provider,
        poll_threshold=DEFAULT_POLL_THRESHOLD,
    )
    if not precondition.ok:
        status = "timeout" if _is_timeout(precondition.reason) else "gagal_precondition"
        return _error(
            device=device,
            command=command,
            status=status,
            message=precondition.reason,
        )

    result = await queue.enter_command(
        device,
        command,
        "enable",
        DEFAULT_COMMAND_TIMEOUT,
    )
    if not result.success:
        status = "timeout" if _is_timeout(result.error) else "gagal"
        return _error(
            device=device,
            command=command,
            status=status,
            message=result.error or "perintah gagal dijalankan",
        )

    raw_first = result.data.get("first")
    try:
        first = int(raw_first) if raw_first is not None else None
    except (TypeError, ValueError):
        first = None

    raw_output = result.data.get("second", result.output or "")
    raw_output = "" if raw_output is None else str(raw_output)
    more = "--more--" in raw_output.lower()
    output = mask_secret_text(raw_output) if mask else raw_output
    output, truncated, original_bytes = _cap_output(output)

    notes: list[str] = []
    if more:
        notes.append("output mengandung penanda --More--")
    if truncated:
        notes.append(
            f"output dipotong pada {MAX_SHOW_BYTES} byte "
            f"(asli {original_bytes} byte)"
        )
    if truncated or more:
        status = "output_tidak_lengkap"
    elif first is None:
        status = "gagal"
        notes.append("first tidak tersedia di hasil bridge")
    elif first != 0:
        status = "gagal"
        notes.append("device mengembalikan first != 0")
    else:
        status = "ok"
    if not mask:
        notes.append(
            "mask_secrets=False: output mentah dapat memuat rahasia"
        )

    return _format_result(
        device=device,
        command=command,
        status=status,
        first=first,
        output=output,
        masked=mask,
        note="; ".join(notes),
        original_bytes=original_bytes if truncated else None,
    )


@mcp.tool()
async def pt_run_show(
    device: Annotated[
        str,
        Field(description="Nama device IOS di topologi (router/switch/L3)"),
    ],
    command: Annotated[
        str,
        Field(
            description=(
                "Perintah read-only yang diawali 'show ' (case-insensitive). "
                "Maksimum 200 karakter; '|', ';', newline, karakter kontrol, "
                "dan 'show tech' ditolak."
            )
        ),
    ],
    mask_secrets: Annotated[
        bool,
        Field(
            default=True,
            description=(
                "Samarkan baris password/secret/key/community. "
                "False menampilkan rahasia mentah."
            ),
        ),
    ] = True,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Run one allowlisted read-only ``show`` command on an IOS device.

    Uses the same push lock as startup-config push so a show cannot interleave
    with a live push on the same bridge. Output is capped at 256 KiB; a
    ``--More--`` marker or truncation is reported as ``output_tidak_lengkap``,
    never as success.
    """
    validation_error = validate_show_command(command)
    if validation_error:
        return _error(
            device=device,
            command=command,
            status="ditolak",
            message=validation_error,
        )

    if ctx is None:
        return _error(
            device=device,
            command=command,
            status="gagal",
            message="ctx tidak tersedia untuk mode live",
        )

    lifespan = ctx.request_context.lifespan_context
    lock = getattr(lifespan, "push_lock", None)
    if lock is not None:
        if lock.locked():
            return _error(
                device=device,
                command=command,
                status="sibuk",
                message=BUSY_MESSAGE,
            )
        await lock.acquire()
    try:
        return await _run_show(device, command, mask_secrets, ctx)
    finally:
        if lock is not None:
            lock.release()
