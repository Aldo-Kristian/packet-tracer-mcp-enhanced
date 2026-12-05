"""MCP tools for bulk startup-config push (additive, safe by default)."""

from __future__ import annotations

import functools
import inspect
import logging
import os
from typing import Annotated, Any

from mcp.server.session import ServerSession
from pydantic import Field

from ..app import AppContext, mcp
from ..compat import Context
from ..push_config import (
    DEFAULT_COMMAND_TIMEOUT,
    DEFAULT_CONFIG_DIR,
    DEFAULT_LOG_DIR,
    DEFAULT_POLL_THRESHOLD,
    DEFAULT_PRECONDITION_ATTEMPTS,
    DeviceResult,
    PushConfigError,
    dry_run_device,
    evaluate_watchdog,
    format_device_result,
    format_plan,
    is_ios_category,
    iter_config_file_names,
    load_config_source,
    push_device,
    resolve_config_dir,
    select_targets,
    skip_reason,
)

logger = logging.getLogger(__name__)

PUSH_BUSY_MESSAGE = (
    "GAGAL: [409] push lain sedang berjalan. Tunggu hingga selesai."
)


def with_push_lock(func):
    """Share one asyncio push lock between MCP tools and the local UI."""

    signature = inspect.signature(func)

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            bound = signature.bind_partial(*args, **kwargs)
        except TypeError:
            bound = None
        dry_run = True
        live_topology = False
        ctx = None
        if bound is not None:
            dry_run = bool(bound.arguments.get("dry_run", True))
            live_topology = bool(bound.arguments.get("live_topology", False))
            ctx = bound.arguments.get("ctx")
        # Offline dry-run never touches the bridge and needs no push lock.
        if dry_run and not live_topology:
            return await func(*args, **kwargs)
        if ctx is None:
            return await func(*args, **kwargs)
        lock = getattr(ctx.request_context.lifespan_context, "push_lock", None)
        if lock is None:
            return await func(*args, **kwargs)
        if lock.locked():
            return PUSH_BUSY_MESSAGE
        await lock.acquire()
        try:
            return await func(*args, **kwargs)
        finally:
            lock.release()

    return wrapper


def _resolve_log_dir(log_dir: str | None) -> str:
    return log_dir if log_dir is not None else os.environ.get("PT_MCP_LOG_DIR", DEFAULT_LOG_DIR)


def _resolve_float(value: float | None, env_name: str, default: float) -> float:
    if value is not None:
        return float(value)
    raw = os.environ.get(env_name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _resolve_int(value: int | None, env_name: str, default: int) -> int:
    if value is not None:
        return int(value)
    raw = os.environ.get(env_name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _config_dir_arg(config_dir: str | None) -> str:
    return config_dir if config_dir is not None else os.environ.get(
        "PT_MCP_CONFIG_DIR", DEFAULT_CONFIG_DIR
    )


def _validate_runtime(
    delay_seconds: float,
    command_timeout: float,
    poll_threshold: float,
    precondition_attempts: int,
) -> str:
    if delay_seconds < 0 or delay_seconds > 10:
        return "delay_seconds harus 0..10"
    if command_timeout <= 0 or command_timeout > 120:
        return "command_timeout_seconds harus > 0 dan <= 120"
    if poll_threshold <= 0 or poll_threshold > 120:
        return "poll_threshold_seconds harus > 0 dan <= 120"
    if precondition_attempts < 1 or precondition_attempts > 20:
        return "precondition_attempts harus 1..20"
    return ""


def _status_provider(ctx: Context[ServerSession, AppContext] | None):
    if ctx is None:
        return None
    connection = ctx.request_context.lifespan_context.connection
    return lambda: connection.status()


def _watchdog_error(status: dict[str, Any], threshold: float) -> str:
    check = evaluate_watchdog(status, threshold)
    if check.ok:
        return ""
    hint = ""
    if check.kind == "slow":
        hint = (
            "\nPetunjuk: polling melambat, webview bridge mungkin disembunyikan. "
            "Tampilkan webview Builder-MCP di PT lalu ulangi."
        )
    else:
        hint = (
            "\nPetunjuk: pastikan Packet Tracer terbuka dengan file .pkt scratch aktif "
            "dan Builder-MCP berjalan."
        )
    return f"Batch dihentikan: {check.message}{hint}"


def _dry_run_text(source, log_dir: str) -> str:
    result = dry_run_device(source, log_dir)
    text = format_plan(result.plan)
    if result.log_path is not None:
        text += f"\nLog: {result.log_path}"
    return text


async def _dry_run_all_live(
    ctx: Context[ServerSession, AppContext] | None,
    config_dir: str,
    log_dir: str,
    only: list[str] | None,
    threshold: float,
) -> str:
    if ctx is None:
        return "GAGAL: live_topology=True membutuhkan ctx."
    provider = _status_provider(ctx)
    if provider is not None:
        watchdog_error = _watchdog_error(provider(), threshold)
        if watchdog_error:
            return watchdog_error

    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()
    if topology.get("state") != "connected":
        return (
            "GAGAL: topologi tidak tersedia. "
            f"{topology.get('error', topology.get('state', 'unknown'))}"
        )

    try:
        config_names = set(iter_config_file_names(config_dir))
    except PushConfigError as exc:
        return f"GAGAL: {exc}"

    selection = select_targets(topology.get("devices", []), config_names, only)
    output = [
        "BULK STARTUP-CONFIG PUSH - DRY RUN LIVE (TOPOLOGY READ-ONLY)",
        f"Config dir: {config_dir}",
        "Topologi dibaca read-only; tidak ada perintah config yang dikirim.",
    ]
    for target in selection.targets:
        name = str(target.get("name"))
        output.append("")
        if name in selection.missing_files:
            output.append(f"[{name}] GAGAL: file config tidak ditemukan")
            continue
        try:
            source = load_config_source(config_dir, name)
        except PushConfigError as exc:
            output.append(f"[{name}] GAGAL: {exc}")
            continue
        output.append(_dry_run_text(source, log_dir))

    if selection.skipped:
        output.extend(["", "Device dilewati:"])
        output.extend(f"- {name}: {reason}" for name, reason in selection.skipped)
    if selection.unknown:
        output.append("")
        output.append("Nama di `only` tidak ditemukan di topologi:")
        output.extend(f"- {name}" for name in selection.unknown)
    if selection.extra_files:
        output.append("")
        output.append("File config tanpa device di topologi (extra):")
        output.extend(f"- {name}.txt" for name in selection.extra_files)
    if selection.ignored_files:
        output.append("")
        output.append("File config untuk device non-IOS (diabaikan):")
        output.extend(f"- {name}.txt" for name in selection.ignored_files)
    return "\n".join(output)


async def _dry_run_single_live(
    ctx: Context[ServerSession, AppContext] | None,
    device: str,
    config_dir: str,
    log_dir: str,
    threshold: float,
) -> str:
    if ctx is None:
        return "GAGAL: live_topology=True membutuhkan ctx."
    provider = _status_provider(ctx)
    if provider is not None:
        watchdog_error = _watchdog_error(provider(), threshold)
        if watchdog_error:
            return watchdog_error

    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()
    if topology.get("state") != "connected":
        return (
            "GAGAL: topologi tidak tersedia. "
            f"{topology.get('error', topology.get('state', 'unknown'))}"
        )

    target = next(
        (item for item in topology.get("devices", []) if item.get("name") == device),
        None,
    )
    if target is None:
        return f"GAGAL: device '{device}' tidak ditemukan di topologi."
    category = str(target.get("category", ""))
    if not is_ios_category(category):
        return f"Device '{device}' dilewati: {skip_reason(category)}"
    try:
        source = load_config_source(config_dir, device)
    except PushConfigError as exc:
        return f"GAGAL: {exc}"
    return (
        _dry_run_text(source, log_dir)
        + "\n\nCatatan: topologi dibaca read-only; tidak ada perintah config yang dikirim."
    )


@mcp.tool()
@with_push_lock
async def pt_push_startup_config(
    device: Annotated[
        str,
        Field(description="Target IOS device name, e.g. 'R1'. Matches <config_dir>/<device>.txt"),
    ],
    config_dir: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Directory containing <Device>.txt files. Defaults to PT_MCP_CONFIG_DIR "
                "or ./configs-test."
            ),
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(default=True, description="Plan only; never call the Packet Tracer bridge."),
    ] = True,
    live_topology: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "Dry-run only: read live topology read-only to detect PC/server. "
                "Requires ctx. Offline dry-run remains the default."
            ),
        ),
    ] = False,
    write_memory: Annotated[
        bool,
        Field(
            default=True,
            description=(
                "After a successful live push, run 'write memory'. Ignored in dry-run and "
                "skipped if any line returned first != 0."
            ),
        ),
    ] = True,
    delay_seconds: Annotated[
        float,
        Field(default=0.0, ge=0.0, le=10.0, description="Delay between config lines."),
    ] = 0.0,
    poll_threshold_seconds: Annotated[
        float | None,
        Field(
            default=None,
            gt=0.0,
            le=120.0,
            description=(
                "Watchdog threshold for last_poll_ago. Defaults to "
                "PT_MCP_POLL_THRESHOLD_SECONDS or 5."
            ),
        ),
    ] = None,
    command_timeout_seconds: Annotated[
        float | None,
        Field(
            default=None,
            gt=0.0,
            le=120.0,
            description=(
                "Per-command result timeout. Defaults to "
                "PT_MCP_COMMAND_TIMEOUT_SECONDS or 15."
            ),
        ),
    ] = None,
    precondition_attempts: Annotated[
        int | None,
        Field(
            default=None,
            ge=1,
            le=20,
            description=(
                "Maximum attempts to handle [yes/no]/logout/user. Defaults to "
                "PT_MCP_PRECONDITION_ATTEMPTS or 5."
            ),
        ),
    ] = None,
    log_dir: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Per-device log directory. Defaults to PT_MCP_LOG_DIR or dev-test/logs."
            ),
        ),
    ] = None,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Push one <Device>.txt startup config to a Packet Tracer IOS device.

    Dry-run is the default and makes no bridge calls. Live mode uses one
    explicit-mode enterCommand per line, captures first/second, verifies the
    full running-config in Python, and only runs write memory when every line
    was accepted and the device returned to enable.
    """
    timeout = _resolve_float(
        command_timeout_seconds, "PT_MCP_COMMAND_TIMEOUT_SECONDS", DEFAULT_COMMAND_TIMEOUT
    )
    threshold = _resolve_float(
        poll_threshold_seconds, "PT_MCP_POLL_THRESHOLD_SECONDS", DEFAULT_POLL_THRESHOLD
    )
    attempts = _resolve_int(
        precondition_attempts, "PT_MCP_PRECONDITION_ATTEMPTS", DEFAULT_PRECONDITION_ATTEMPTS
    )
    error = _validate_runtime(delay_seconds, timeout, threshold, attempts)
    if error:
        return f"GAGAL: {error}"

    resolved_config_dir = _config_dir_arg(config_dir)
    resolved_log_dir = _resolve_log_dir(log_dir)

    if dry_run:
        if live_topology:
            return await _dry_run_single_live(
                ctx, device, resolved_config_dir, resolved_log_dir, threshold
            )
        try:
            source = load_config_source(resolved_config_dir, device)
        except PushConfigError as exc:
            return f"GAGAL: {exc}"
        return (
            _dry_run_text(source, resolved_log_dir)
            + "\n\nCatatan: dry-run tidak memverifikasi tipe device. "
            "Saat live, PC/server akan dilewati dengan pesan pt_configure_pc."
        )

    if ctx is None:
        return "GAGAL: ctx tidak tersedia untuk mode live."

    provider = _status_provider(ctx)
    if provider is not None:
        watchdog_error = _watchdog_error(provider(), threshold)
        if watchdog_error:
            return watchdog_error

    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()
    if topology.get("state") != "connected":
        return (
            "GAGAL: topologi tidak tersedia. "
            f"{topology.get('error', topology.get('state', 'unknown'))}"
        )

    devices = topology.get("devices", [])
    target = next((item for item in devices if item.get("name") == device), None)
    if target is None:
        names = ", ".join(str(item.get("name")) for item in devices) or "(kosong)"
        return f"GAGAL: device '{device}' tidak ditemukan. Device tersedia: {names}"

    category = str(target.get("category", ""))
    if not is_ios_category(category):
        return f"Device '{device}' dilewati: {skip_reason(category)}"

    try:
        source = load_config_source(resolved_config_dir, device)
    except PushConfigError as exc:
        return f"GAGAL: {exc}"

    result = await push_device(
        queue,
        source,
        dry_run=False,
        write_memory=write_memory,
        delay_seconds=delay_seconds,
        command_timeout=timeout,
        precondition_attempts=attempts,
        poll_threshold=threshold,
        status_provider=provider,
        log_dir=resolved_log_dir,
    )
    return format_device_result(result)


@mcp.tool()
@with_push_lock
async def pt_push_startup_config_all(
    config_dir: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Directory containing <Device>.txt files. Defaults to PT_MCP_CONFIG_DIR "
                "or ./configs-test."
            ),
        ),
    ] = None,
    only: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Optional subset of device names. None means all IOS devices in the "
                "topology (live) or all .txt files (dry-run)."
            ),
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(default=True, description="Plan only; never call the Packet Tracer bridge."),
    ] = True,
    live_topology: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "Dry-run only: read live topology read-only to detect PC/server and "
                "missing/extra files. Requires ctx."
            ),
        ),
    ] = False,
    write_memory: Annotated[
        bool,
        Field(
            default=True,
            description="Run write memory after each successful live device push.",
        ),
    ] = True,
    delay_seconds: Annotated[
        float,
        Field(default=0.0, ge=0.0, le=10.0, description="Delay between config lines."),
    ] = 0.0,
    poll_threshold_seconds: Annotated[
        float | None,
        Field(
            default=None,
            gt=0.0,
            le=120.0,
            description="Watchdog threshold; defaults to env or 5 seconds.",
        ),
    ] = None,
    command_timeout_seconds: Annotated[
        float | None,
        Field(
            default=None,
            gt=0.0,
            le=120.0,
            description="Per-command result timeout; defaults to env or 15 seconds.",
        ),
    ] = None,
    precondition_attempts: Annotated[
        int | None,
        Field(
            default=None,
            ge=1,
            le=20,
            description="Maximum login precondition attempts; defaults to env or 5.",
        ),
    ] = None,
    log_dir: Annotated[
        str | None,
        Field(
            default=None,
            description="Per-device log directory; defaults to env or dev-test/logs.",
        ),
    ] = None,
    ctx: Context[ServerSession, AppContext] = None,
) -> str:
    """
    Push <Device>.txt configs to all matching IOS devices, or to the `only` list.

    Dry-run is the default and makes no bridge calls. In dry-run, targets come
    from `only` or from config files; PC/server detection needs live topology
    and is therefore only performed in live mode.
    """
    timeout = _resolve_float(
        command_timeout_seconds, "PT_MCP_COMMAND_TIMEOUT_SECONDS", DEFAULT_COMMAND_TIMEOUT
    )
    threshold = _resolve_float(
        poll_threshold_seconds, "PT_MCP_POLL_THRESHOLD_SECONDS", DEFAULT_POLL_THRESHOLD
    )
    attempts = _resolve_int(
        precondition_attempts, "PT_MCP_PRECONDITION_ATTEMPTS", DEFAULT_PRECONDITION_ATTEMPTS
    )
    error = _validate_runtime(delay_seconds, timeout, threshold, attempts)
    if error:
        return f"GAGAL: {error}"

    resolved_config_dir = _config_dir_arg(config_dir)
    resolved_log_dir = _resolve_log_dir(log_dir)

    if dry_run:
        if live_topology:
            return await _dry_run_all_live(
                ctx, resolved_config_dir, resolved_log_dir, only, threshold
            )
        try:
            root = resolve_config_dir(resolved_config_dir)
        except PushConfigError as exc:
            return f"GAGAL: {exc}"
        names = list(only) if only is not None else iter_config_file_names(root)
        if not names:
            return (
                "Tidak ada target. config_dir tidak berisi file .txt dan `only` kosong.\n"
                "Dry-run tidak menghubungi bridge."
            )
        output = [
            "BULK STARTUP-CONFIG PUSH - DRY RUN (ALL)",
            f"Config dir: {root}",
            "Tidak ada panggilan ke bridge/Packet Tracer.",
            (
                "Target diambil dari `only` atau file .txt. Tipe device (PC/server) "
                "tidak dapat dideteksi tanpa topologi."
            ),
        ]
        for name in names:
            output.append("")
            try:
                source = load_config_source(root, name)
            except PushConfigError as exc:
                output.append(f"[{name}] GAGAL: {exc}")
                continue
            output.append(_dry_run_text(source, resolved_log_dir))
        return "\n".join(output)

    if ctx is None:
        return "GAGAL: ctx tidak tersedia untuk mode live."

    provider = _status_provider(ctx)
    if provider is not None:
        watchdog_error = _watchdog_error(provider(), threshold)
        if watchdog_error:
            return watchdog_error

    queue = ctx.request_context.lifespan_context.queue
    topology = await queue.get_topology()
    if topology.get("state") != "connected":
        return (
            "GAGAL: topologi tidak tersedia. "
            f"{topology.get('error', topology.get('state', 'unknown'))}"
        )

    devices = topology.get("devices", [])
    try:
        config_names = set(iter_config_file_names(resolved_config_dir))
    except PushConfigError as exc:
        return f"GAGAL: {exc}"

    selection = select_targets(devices, config_names, only)
    if not selection.targets and not selection.skipped and not selection.unknown:
        return "Tidak ada target IOS yang cocok."

    target_names = [str(item.get("name")) for item in selection.targets]
    results: list[DeviceResult] = []
    load_errors: list[tuple[str, str]] = []
    stopped: DeviceResult | None = None
    remaining: list[str] = []

    for index, target in enumerate(selection.targets):
        name = str(target.get("name"))
        if name in selection.missing_files:
            continue
        try:
            source = load_config_source(resolved_config_dir, name)
        except PushConfigError as exc:
            load_errors.append((name, str(exc)))
            continue
        result = await push_device(
            queue,
            source,
            dry_run=False,
            write_memory=write_memory,
            delay_seconds=delay_seconds,
            command_timeout=timeout,
            precondition_attempts=attempts,
            poll_threshold=threshold,
            status_provider=provider,
            log_dir=resolved_log_dir,
        )
        results.append(result)
        if result.outcome == "stopped":
            stopped = result
            remaining = target_names[index + 1 :]
            break

    output = [
        "BULK STARTUP-CONFIG PUSH - LIVE",
        f"Config dir: {resolved_config_dir}",
        f"Target IOS: {', '.join(target_names) or '(tidak ada)'}",
    ]
    for result in results:
        output.extend(["", "=" * 70, format_device_result(result)])

    if load_errors:
        output.append("")
        output.append("File config tidak valid:")
        output.extend(f"- {name}: {reason}" for name, reason in load_errors)
    if selection.skipped:
        output.extend(["", "Device dilewati:"])
        output.extend(f"- {name}: {reason}" for name, reason in selection.skipped)
    if selection.unknown:
        output.append("")
        output.append("Nama di `only` tidak ditemukan di topologi:")
        output.extend(f"- {name}" for name in selection.unknown)
    if selection.missing_files:
        output.append("")
        output.append("File config tidak ditemukan:")
        output.extend(f"- {name}.txt" for name in selection.missing_files)
    if selection.extra_files:
        output.append("")
        output.append("File config tanpa device di topologi (extra):")
        output.extend(f"- {name}.txt" for name in selection.extra_files)
    if selection.ignored_files:
        output.append("")
        output.append("File config untuk device non-IOS (diabaikan):")
        output.extend(f"- {name}.txt" for name in selection.ignored_files)

    if stopped is not None:
        completed = [
            result.device
            for result in results
            if result is not stopped and result.outcome not in {"stopped"}
        ]
        output.extend(
            [
                "",
                "BATCH DIHENTIKAN",
                f"Selesai: {', '.join(completed) or '(belum ada)'}",
                f"Sedang diproses: {stopped.device}",
                f"Sisa: {', '.join(remaining) or '(tidak ada)'}",
                f"Alasan: {stopped.reason}",
                (
                    "Petunjuk: polling melambat, webview bridge mungkin disembunyikan. "
                    "Tampilkan webview Builder-MCP lalu ulangi."
                    if stopped.stopped_kind == "slow"
                    else (
                        "Petunjuk: pastikan PT terbuka dengan file .pkt scratch aktif "
                        "dan Builder-MCP berjalan."
                    )
                ),
            ]
        )

    return "\n".join(output)
