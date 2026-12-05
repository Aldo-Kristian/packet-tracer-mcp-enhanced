"""Safe bulk startup-config push planning and execution.

The pure helpers in this module do not talk to Packet Tracer.  The async
orchestrator accepts a queue-like object, so tests can substitute a fake
bridge and dry-runs never touch the live bridge.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .bridge.command_queue import CommandResult

MAX_CONFIG_BYTES = 256 * 1024
DEFAULT_CONFIG_DIR = "./configs-test"
DEFAULT_LOG_DIR = "dev-test/logs"
DEFAULT_POLL_THRESHOLD = 5.0
DEFAULT_COMMAND_TIMEOUT = 15.0
DEFAULT_PRECONDITION_ATTEMPTS = 5
MAX_DEVICE_NAME_LENGTH = 64
DISCONNECTED_AFTER_SECONDS = 120.0
# PT rejects "terminal length 0" with first=2; "show version" is a proven
# privileged-exec readiness probe.
READINESS_COMMAND = "show version"

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_DEVICE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")
_WHITESPACE_RE = re.compile(r"\s+")

IOS_CATEGORIES = {"router", "switch", "multilayer_switch", "wireless_router"}
PC_SERVER_CATEGORIES = {"pc", "server", "laptop"}


class PushConfigError(Exception):
    """Base error for safe config loading and validation."""


class ConfigPathError(PushConfigError):
    """Raised when a config path is missing, unsafe, or outside config_dir."""


class ConfigFileTooLarge(PushConfigError):
    """Raised when a config file exceeds the size limit."""


class ConfigFileTypeError(PushConfigError):
    """Raised when a config file is not a regular .txt file."""


# --------------------------------------------------------------------------- #
# Config file loading                                                         #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ConfigSource:
    device: str
    path: Path
    lines: tuple[str, ...]
    size: int


def validate_device_name(device: str) -> str:
    """Validate a Packet Tracer device name used as a config file stem."""
    name = device.strip()
    if not name:
        raise ConfigPathError("nama device kosong")
    if len(name) > MAX_DEVICE_NAME_LENGTH:
        raise ConfigPathError(f"nama device terlalu panjang (maks {MAX_DEVICE_NAME_LENGTH})")
    if name in {".", ".."} or ".." in name:
        raise ConfigPathError("nama device tidak boleh mengandung '..'")
    if name.endswith(".") or name.endswith(" "):
        raise ConfigPathError("nama device tidak boleh berakhir dengan titik/spasi")
    if not _DEVICE_NAME_RE.fullmatch(name):
        raise ConfigPathError(
            "nama device hanya boleh berisi huruf, angka, spasi, titik, garis bawah, dan strip"
        )
    if name.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
        raise ConfigPathError("nama device memakai nama file yang dicadangkan Windows")
    return name


def resolve_config_dir(config_dir: str | Path | None = None) -> Path:
    """Resolve an existing config directory, using PT_MCP_CONFIG_DIR if omitted."""
    raw = config_dir
    if raw is None:
        raw = os.environ.get("PT_MCP_CONFIG_DIR", DEFAULT_CONFIG_DIR)
    path = Path(raw).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ConfigPathError(f"config_dir tidak ditemukan: {path}") from exc
    except OSError as exc:
        raise ConfigPathError(f"config_dir tidak dapat diakses: {path}: {exc}") from exc
    if not resolved.is_dir():
        raise ConfigPathError(f"config_dir bukan direktori: {resolved}")
    return resolved


def resolve_config_path(config_dir: str | Path | None, device: str) -> Path:
    """Resolve <config_dir>/<device>.txt and reject traversal/symlink escapes."""
    name = validate_device_name(device)
    root = resolve_config_dir(config_dir)
    candidate = root / f"{name}.txt"
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ConfigPathError(f"file config tidak ditemukan: {name}.txt") from exc
    except OSError as exc:
        raise ConfigPathError(f"file config tidak dapat diakses: {name}.txt: {exc}") from exc
    if not resolved.is_relative_to(root):
        raise ConfigPathError(f"file config '{name}.txt' berada di luar config_dir")
    if resolved.suffix.lower() != ".txt":
        raise ConfigFileTypeError(f"file config '{name}.txt' harus berupa file .txt biasa")
    if not resolved.is_file():
        raise ConfigPathError(f"file config '{name}.txt' bukan file biasa")
    return resolved


def load_config_source(config_dir: str | Path | None, device: str) -> ConfigSource:
    """Read one config file after validation."""
    path = resolve_config_path(config_dir, device)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ConfigPathError(f"gagal membaca ukuran {path.name}: {exc}") from exc
    if size > MAX_CONFIG_BYTES:
        raise ConfigFileTooLarge(
            f"{path.name} berukuran {size} byte; batas maksimum {MAX_CONFIG_BYTES} byte"
        )
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigPathError(f"{path.name} bukan teks UTF-8 yang valid") from exc
    except OSError as exc:
        raise ConfigPathError(f"gagal membaca {path.name}: {exc}") from exc
    if "\x00" in text:
        raise ConfigPathError(f"{path.name} mengandung byte NUL")
    return ConfigSource(
        device=validate_device_name(device),
        path=path,
        lines=tuple(text.splitlines()),
        size=size,
    )


def iter_config_file_names(config_dir: str | Path | None = None) -> list[str]:
    """List visible .txt stems in config_dir without following unsafe links."""
    root = resolve_config_dir(config_dir)
    names: list[str] = []
    try:
        entries = sorted(root.iterdir(), key=lambda item: item.name.lower())
    except OSError as exc:
        raise ConfigPathError(f"gagal membaca config_dir: {exc}") from exc
    for entry in entries:
        if entry.name.startswith(".") or entry.suffix.lower() != ".txt":
            continue
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        names.append(entry.stem)
    return names


def list_config_sources(config_dir: str | Path | None = None) -> dict[str, ConfigSource]:
    """Load every valid config file, keyed by device stem."""
    sources: dict[str, ConfigSource] = {}
    for name in iter_config_file_names(config_dir):
        try:
            sources[name] = load_config_source(config_dir, name)
        except PushConfigError:
            continue
    return sources


# --------------------------------------------------------------------------- #
# State-machine planning                                                      #
# --------------------------------------------------------------------------- #


@dataclass
class PlannedLine:
    line_no: int
    raw: str
    text: str
    action: str
    mode: str
    flag: str = ""
    reason: str = ""
    verify: bool = True
    enters_submode: str | None = None
    state_before: str = ""
    state_after: str = ""
    stack_before: tuple[str, ...] = ()
    stack_after: tuple[str, ...] = ()


@dataclass
class Plan:
    source: ConfigSource
    lines: list[PlannedLine]
    warnings: list[str] = field(default_factory=list)

    @property
    def send_lines(self) -> list[PlannedLine]:
        return [line for line in self.lines if line.action == "send"]

    @property
    def skip_lines(self) -> list[PlannedLine]:
        return [line for line in self.lines if line.action == "skip"]

    @property
    def final_state(self) -> str:
        if not self.lines:
            return "global"
        return self.lines[-1].state_after or "global"


@dataclass(frozen=True)
class _Classification:
    kind: str
    mode: str = ""
    enters: str | None = None
    inferred: bool = False
    reason: str = ""


def _patterns(items: Iterable[str]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(item, re.IGNORECASE) for item in items)


# Commands that are entered from global config and create a sub-mode.
_ENTER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("interface", re.compile(r"^interface\s+", re.IGNORECASE)),
    ("router", re.compile(r"^router\s+", re.IGNORECASE)),
    ("line", re.compile(r"^line\s+", re.IGNORECASE)),
    ("vlan", re.compile(r"^vlan\s+", re.IGNORECASE)),
    ("dhcp_pool", re.compile(r"^ip\s+dhcp\s+pool\s+", re.IGNORECASE)),
    ("acl", re.compile(r"^ip\s+access-list\s+", re.IGNORECASE)),
    ("ipv6_acl", re.compile(r"^ipv6\s+access-list\s+", re.IGNORECASE)),
    ("route_map", re.compile(r"^route-map\s+", re.IGNORECASE)),
    ("policy_map", re.compile(r"^policy-map\s+", re.IGNORECASE)),
    ("class_map", re.compile(r"^class-map\s+", re.IGNORECASE)),
)

_GLOBAL_PATTERNS = _patterns(
    (
        r"^hostname\s+",
        r"^ip\s+route\s+",
        r"^ip\s+routing\b",
        r"^ip\s+default-gateway\s+",
        r"^ip\s+domain-name\s+",
        r"^ip\s+domain-lookup\b",
        r"^ip\s+name-server\s+",
        r"^ip\s+ssh\b",
        r"^ip\s+cef\b",
        r"^ip\s+multicast-routing\b",
        r"^ip\s+dhcp\s+excluded-address\s+",
        r"^ip\s+dhcp\s+snooping(?:\s+(?:vlan|information)\b|\s*$)",
        r"^ip\s+nat\s+(?:inside|outside)\s+source\s+",
        r"^ip\s+http\s+(?:server|secure-server)\b",
        r"^ip\s+scp\s+server\s+enable\b",
        r"^ipv6\s+unicast-routing\b",
        r"^ipv6\s+route\s+",
        r"^ipv6\s+cef\b",
        r"^ipv6\s+general-prefix\s+",
        r"^enable\s+(?:secret|password|algorithm-type)\b",
        r"^service\s+",
        r"^username\s+",
        r"^access-list\s+",
        r"^logging\s+(?!synchronous\b)",
        r"^snmp-server\s+",
        r"^ntp\s+server\s+",
        r"^clock\s+(?:timezone|summer-time)\s+",
        r"^aaa\s+",
        r"^vtp\s+",
        r"^spanning-tree\s+(?:mode|vlan|extend)\b",
        r"^archive\b",
        r"^file\s+prompt\b",
        r"^license\s+",
        r"^boot\s+",
        r"^monitor\s+session\s+",
        r"^udld\b",
        r"^errdisable\s+",
        r"^port-channel\s+load-balance\b",
        r"^sdm\s+prefer\b",
        r"^system\s+mtu\b",
        r"^default\s+interface\s+",
        r"^crypto\s+pki\b",
    )
)

_SUBMODE_PATTERNS = _patterns(
    (
        r"^ip\s+address\s+",
        r"^ip\s+unnumbered\s+",
        r"^ip\s+dhcp\s+client\b",
        r"^ip\s+inspect\s+",
        r"^ip\s+ips\s+",
        r"^ip\s+accounting\s+",
        r"^ip\s+flow\s+",
        r"^ip\s+ttl\s+",
        r"^ipv6\s+address\s+",
        r"^ipv6\s+",
        r"^shutdown\b",
        r"^description\s+",
        r"^name\s+",
        r"^state\s+",
        r"^private-vlan\s+",
        r"^remote-span\b",
        r"^switchport\b",
        r"^network\s+",
        r"^default-router\s+",
        r"^dns-server\s+",
        r"^domain-name\s+",
        r"^lease\s+",
        r"^netbios-name-server\s+",
        r"^option\s+",
        r"^host\s+",
        r"^client-identifier\s+",
        r"^hardware-address\s+",
        r"^address\s+",
        r"^neighbor\s+",
        r"^passive-interface\s+",
        r"^default-information\s+originate\b",
        r"^redistribute\s+",
        r"^area\s+",
        r"^encapsulation\s+",
        r"^permit\s+",
        r"^deny\s+",
        r"^remark\s+",
        r"^match\s+",
        r"^set\s+",
        r"^service-policy\s+",
        r"^bandwidth\s+",
        r"^delay\s+",
        r"^priority\s+",
        r"^police\s+",
        r"^shape\s+",
        r"^queue-limit\s+",
        r"^duplex\s+",
        r"^speed\s+",
        r"^mtu\s+",
        r"^channel-group\s+",
        r"^channel-protocol\s+",
        r"^lacp\s+",
        r"^pagp\s+",
        r"^ip\s+helper-address\s+",
        r"^ip\s+access-group\s+",
        r"^ip\s+dhcp\s+snooping\s+trust\b",
        r"^ip\s+dhcp\s+snooping\s+limit\s+rate\b",
        r"^ip\s+nat\s+(?:inside|outside)\b",
        r"^ip\s+ospf\s+",
        r"^ip\s+rip\s+",
        r"^ip\s+pim\s+",
        r"^ip\s+igmp\s+",
        r"^ip\s+policy\s+",
        r"^ip\s+verify\s+",
        r"^ip\s+arp\s+",
        r"^ip\s+proxy-arp\b",
        r"^ip\s+summary-address\s+",
        r"^ip\s+authentication\s+",
        r"^ip\s+split-horizon\b",
        r"^ip\s+directed-broadcast\b",
        r"^ip\s+mask-reply\b",
        r"^ip\s+redirects\b",
        r"^ip\s+unreachables\b",
        r"^ip\s+mtu\s+",
        r"^ip\s+tcp\s+",
        r"^ip\s+virtual-reassembly\b",
        r"^ip\s+flow-export\s+",
        r"^continue\s+",
        r"^on-match\s+",
        r"^call\s+",
        r"^motd-banner\b",
        r"^vacant-message\b",
        r"^standby\s+",
        r"^vrrp\s+",
        r"^glbp\s+",
        r"^cdp\s+enable\b",
        r"^login\b",
        r"^password\s+",
        r"^exec-timeout\s+",
        r"^transport\s+input\s+",
        r"^access-class\s+",
        r"^privilege\s+level\s+",
        r"^history\s+",
        r"^logging\s+synchronous\b",
        r"^storm-control\s+",
        r"^spanning-tree\s+(?:portfast|bpduguard|guard|cost|priority|link-type)\b",
        r"^power\s+inline\s+",
        r"^srr-queue\s+",
        r"^mls\s+",
        r"^qos\s+",
        r"^bfd\b",
        r"^carrier-delay\s+",
        r"^load-interval\s+",
        r"^keepalive\s+",
        r"^tunnel\s+",
        r"^vrf\s+forwarding\s+",
        r"^ip\s+mroute\s+",
        r"^ip\s+multicast\s+",
        r"^authentication\s+",
        r"^key\s+",
        r"^key-string\s+",
        r"^accounting\s+",
        r"^authorization\s+",
    )
)

_INTERACTIVE_PATTERNS = _patterns(
    (
        r"^banner\s+",
        r"^crypto\s+key\s+generate\b",
        r"^crypto\s+pki\s+(?:authenticate|enroll|import|export)\b",
        r"^license\s+(?:accept|install)\b",
        r"^copy\s+",
        r"^erase\s+",
        r"^delete\s+",
        r"^format\s+",
        r"^reload\b",
        r"^setup\b",
        r"^auto\s+secure\b",
        r"^write\s+erase\b",
        r"^factory-reset\b",
    )
)


def _match_enter(text: str) -> str | None:
    for name, pattern in _ENTER_PATTERNS:
        if pattern.match(text):
            return name
    return None


def _match_any(text: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    return any(pattern.match(text) for pattern in patterns)


def _classify(text: str, state: str, stack: tuple[str, ...]) -> _Classification:
    lower = text.lower()

    if re.match(r"^exit\b", lower):
        return _Classification("exit")
    if re.match(r"^end\b", lower):
        return _Classification("end")
    if _match_any(text, _INTERACTIVE_PATTERNS):
        return _Classification("interactive", reason="dilewati, butuh input interaktif")

    # Context-specific nested sub-modes.
    if stack and stack[-1] == "policy_map" and re.match(r"^class\s+", lower):
        return _Classification("enter", mode="", enters="policy_map_class")
    if stack and stack[-1] in {"router", "address_family"} and re.match(
        r"^address-family\s+", lower
    ):
        return _Classification("enter", mode="", enters="address_family")

    if lower.startswith("no "):
        underlying = text[3:].strip()
        if not underlying:
            return _Classification("uncertain", reason="perintah 'no' tanpa target")
        if re.match(r"^banner\s+", underlying, re.IGNORECASE):
            return _Classification("global", mode="global")
        nested = _classify(underlying, state, stack)
        if nested.kind == "enter":
            # "no interface X" removes the interface and does not enter it.
            return _Classification("global", mode="global")
        if nested.kind == "global":
            return nested
        if nested.kind == "submode":
            return _Classification("submode", mode="")
        if nested.kind == "interactive":
            return _Classification("interactive", reason=nested.reason)
        if state == "submode":
            return _Classification("uncertain", reason="mode tidak pasti")
        return _Classification("global", mode="global", inferred=True)

    entered = _match_enter(text)
    if entered is not None:
        return _Classification("enter", mode="global", enters=entered)
    if _match_any(text, _GLOBAL_PATTERNS):
        return _Classification("global", mode="global")
    if _match_any(text, _SUBMODE_PATTERNS):
        return _Classification("submode", mode="")
    if state == "submode":
        return _Classification("uncertain", reason="mode tidak pasti")
    return _Classification("global", mode="global", inferred=True)


def _is_comment(text: str) -> bool:
    return text.startswith("!") or text.startswith("#")


def build_plan(source: ConfigSource) -> Plan:
    """Classify every config line into a send/skip decision and CLI mode."""
    state = "global"
    stack: tuple[str, ...] = ()
    planned: list[PlannedLine] = []
    meaningful = {
        index
        for index, raw in enumerate(source.lines)
        if raw.strip() and not _is_comment(raw.strip())
    }
    last_meaningful = max(meaningful) if meaningful else -1

    for index, raw in enumerate(source.lines):
        line_no = index + 1
        text = raw.strip()
        state_before = state
        stack_before = stack

        if not text:
            planned.append(
                PlannedLine(
                    line_no=line_no,
                    raw=raw,
                    text=text,
                    action="skip",
                    mode="",
                    flag="kosong",
                    reason="baris kosong dilewati",
                    verify=False,
                    state_before=state_before,
                    state_after=state,
                    stack_before=stack_before,
                    stack_after=stack,
                )
            )
            continue
        if _is_comment(text):
            planned.append(
                PlannedLine(
                    line_no=line_no,
                    raw=raw,
                    text=text,
                    action="skip",
                    mode="",
                    flag="komentar",
                    reason="komentar dilewati dan tidak mengubah state",
                    verify=False,
                    state_before=state_before,
                    state_after=state,
                    stack_before=stack_before,
                    stack_after=stack,
                )
            )
            continue

        classified = _classify(text, state, stack)

        if classified.kind == "exit":
            if state == "enable":
                action, mode, flag = "skip", "", "exit-enable"
                reason = "exit saat state enable diabaikan"
            elif stack:
                action, mode, flag = "send", "", "exit-submode"
                reason = ""
                stack = stack[:-1]
                state = "global" if not stack else "submode"
            elif index == last_meaningful:
                action, mode, flag = "send", "", "exit-global-terakhir"
                reason = ""
                state = "enable"
            else:
                action, mode, flag = "skip", "", "exit-global"
                reason = "exit saat state global diabaikan agar baris berikutnya tetap di config"

            planned.append(
                PlannedLine(
                    line_no=line_no,
                    raw=raw,
                    text=text,
                    action=action,
                    mode=mode,
                    flag=flag,
                    reason=reason,
                    verify=False,
                    state_before=state_before,
                    state_after=state,
                    stack_before=stack_before,
                    stack_after=stack,
                )
            )
            continue

        if classified.kind == "end":
            planned.append(
                PlannedLine(
                    line_no=line_no,
                    raw=raw,
                    text=text,
                    action="send",
                    mode="",
                    flag="end",
                    verify=False,
                    state_before=state_before,
                    state_after="enable",
                    stack_before=stack_before,
                    stack_after=(),
                )
            )
            state = "enable"
            stack = ()
            continue

        if classified.kind == "interactive":
            planned.append(
                PlannedLine(
                    line_no=line_no,
                    raw=raw,
                    text=text,
                    action="skip",
                    mode="",
                    flag="interaktif",
                    reason=classified.reason,
                    verify=False,
                    state_before=state_before,
                    state_after=state,
                    stack_before=stack_before,
                    stack_after=stack,
                )
            )
            continue

        if classified.kind == "enter":
            if classified.mode == "global":
                new_stack = (classified.enters,) if classified.enters else ()
            else:
                new_stack = stack + ((classified.enters,) if classified.enters else ())
            planned.append(
                PlannedLine(
                    line_no=line_no,
                    raw=raw,
                    text=text,
                    action="send",
                    mode=classified.mode,
                    enters_submode=classified.enters,
                    state_before=state_before,
                    state_after="submode",
                    stack_before=stack_before,
                    stack_after=new_stack,
                )
            )
            state = "submode"
            stack = new_stack
            continue

        if classified.kind == "global":
            flag = "dugaan" if classified.inferred else ""
            reason = "klasifikasi dugaan" if classified.inferred else ""
            planned.append(
                PlannedLine(
                    line_no=line_no,
                    raw=raw,
                    text=text,
                    action="send",
                    mode="global",
                    flag=flag,
                    reason=reason,
                    state_before=state_before,
                    state_after="global",
                    stack_before=stack_before,
                    stack_after=(),
                )
            )
            state = "global"
            stack = ()
            continue

        if classified.kind == "submode":
            if state == "submode":
                planned.append(
                    PlannedLine(
                        line_no=line_no,
                        raw=raw,
                        text=text,
                        action="send",
                        mode="",
                        state_before=state_before,
                        state_after=state,
                        stack_before=stack_before,
                        stack_after=stack,
                    )
                )
            else:
                planned.append(
                    PlannedLine(
                        line_no=line_no,
                        raw=raw,
                        text=text,
                        action="skip",
                        mode="",
                        flag="sub-mode di luar sub-mode",
                        reason="perintah sub-mode di luar sub-mode; tidak dikirim",
                        verify=False,
                        state_before=state_before,
                        state_after=state,
                        stack_before=stack_before,
                        stack_after=stack,
                    )
                )
            continue

        # uncertain
        planned.append(
            PlannedLine(
                line_no=line_no,
                raw=raw,
                text=text,
                action="skip",
                mode="",
                flag="tidak pasti",
                reason=classified.reason or "mode tidak pasti; tidak dikirim",
                verify=False,
                state_before=state_before,
                state_after=state,
                stack_before=stack_before,
                stack_after=stack,
            )
        )

    return Plan(source=source, lines=planned)


def _normalize_config_line(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text.strip()).casefold()


@dataclass(frozen=True)
class VerifyWarning:
    line_no: int
    text: str
    reason: str


def verify_against_running_config(plan: Plan, running_config: str) -> list[VerifyWarning]:
    """Return warnings for sent lines that do not appear in running-config."""
    config_lines = {
        _normalize_config_line(line) for line in running_config.splitlines() if line.strip()
    }
    warnings: list[VerifyWarning] = []
    for planned in plan.lines:
        if planned.action != "send" or not planned.verify:
            continue
        if _normalize_config_line(planned.text) not in config_lines:
            warnings.append(
                VerifyWarning(
                    line_no=planned.line_no,
                    text=planned.text,
                    reason=(
                        "tidak ditemukan di running-config "
                        "(mungkin default, terenkripsi, atau disingkat)"
                    ),
                )
            )
    return warnings


# --------------------------------------------------------------------------- #
# Target selection                                                            #
# --------------------------------------------------------------------------- #


@dataclass
class TargetSelection:
    targets: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)
    extra_files: list[str] = field(default_factory=list)
    ignored_files: list[str] = field(default_factory=list)


def is_ios_category(category: str) -> bool:
    return category.strip().lower() in IOS_CATEGORIES


def skip_reason(category: str) -> str:
    normalized = category.strip().lower()
    if normalized in PC_SERVER_CATEGORIES:
        return "gunakan pt_configure_pc"
    return f"kategori '{category or 'unknown'}' bukan perangkat IOS; dilewati"


def select_targets(
    devices: list[dict[str, Any]],
    config_names: Iterable[str],
    only: list[str] | None = None,
) -> TargetSelection:
    """Match topology devices to config file stems and classify skips/extras."""
    config_set = set(config_names)
    by_name = {str(device.get("name", "")): device for device in devices}
    names = list(only) if only is not None else list(by_name)
    selection = TargetSelection()

    for name in names:
        device = by_name.get(name)
        if device is None:
            selection.unknown.append(name)
            continue
        category = str(device.get("category", ""))
        if not is_ios_category(category):
            selection.skipped.append((name, skip_reason(category)))
            continue
        selection.targets.append(device)
        if name not in config_set:
            selection.missing_files.append(name)

    selection.extra_files = sorted(name for name in config_set if name not in by_name)
    selection.ignored_files = sorted(
        name
        for name in config_set
        if name in by_name and not is_ios_category(str(by_name[name].get("category", "")))
    )
    return selection


# --------------------------------------------------------------------------- #
# Watchdog and async push orchestration                                       #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class WatchdogStatus:
    ok: bool
    kind: str
    last_poll_ago: float | None
    message: str


def evaluate_watchdog(status: dict[str, Any], threshold: float) -> WatchdogStatus:
    """Distinguish a disconnected bridge from slow/throttled polling."""
    ago = status.get("last_poll_ago")
    if ago is None:
        return WatchdogStatus(
            False,
            "disconnected",
            None,
            "bridge belum pernah polling; pastikan PT terbuka dan Builder-MCP aktif",
        )
    try:
        ago_value = float(ago)
    except (TypeError, ValueError):
        return WatchdogStatus(
            False, "disconnected", None, f"last_poll_ago tidak valid: {ago!r}"
        )
    if ago_value > DISCONNECTED_AFTER_SECONDS:
        return WatchdogStatus(
            False,
            "disconnected",
            ago_value,
            (
                f"bridge tidak terhubung (poll terakhir {ago_value:.1f}s lalu); "
                "pastikan PT terbuka dan Builder-MCP aktif"
            ),
        )
    if ago_value > threshold:
        return WatchdogStatus(
            False,
            "slow",
            ago_value,
            (
                f"polling melambat ({ago_value:.1f}s > {threshold:.1f}s); "
                "webview bridge mungkin disembunyikan"
            ),
        )
    return WatchdogStatus(True, "ok", ago_value, "")


def _watchdog(
    status_provider: Callable[[], dict[str, Any]] | None,
    threshold: float,
) -> WatchdogStatus:
    if status_provider is None:
        return WatchdogStatus(True, "ok", None, "")
    try:
        status = status_provider() or {}
    except Exception as exc:
        return WatchdogStatus(
            False, "disconnected", None, f"gagal membaca status bridge: {exc}"
        )
    return evaluate_watchdog(status, threshold)


class DeviceQueue(Protocol):
    async def get_device_state(self, device: str, timeout: float = ...) -> CommandResult: ...

    async def terminal_command(
        self, device: str, command: str, timeout: float = ...
    ) -> CommandResult: ...

    async def enter_command(
        self, device: str, command: str, mode: str, timeout: float = ...
    ) -> CommandResult: ...


@dataclass
class PreconditionResult:
    ok: bool
    attempts: int
    reason: str = ""
    state: dict[str, Any] = field(default_factory=dict)
    stopped_kind: str = ""


@dataclass
class LineExecution:
    planned: PlannedLine
    sent: bool
    first: int | None = None
    second: str = ""
    error: str = ""
    skipped_reason: str = ""


@dataclass
class DeviceResult:
    device: str
    path: Path
    plan: Plan
    outcome: str
    reason: str = ""
    precondition: PreconditionResult | None = None
    lines: list[LineExecution] = field(default_factory=list)
    end_first: int | None = None
    end_error: str = ""
    end_skipped_reason: str = ""
    returned_to_enable: bool | None = None
    verification_ok: bool | None = None
    verification_error: str = ""
    verify_warnings: list[VerifyWarning] = field(default_factory=list)
    write_memory: dict[str, Any] | None = None
    write_memory_skipped_reason: str = ""
    stopped_kind: str = ""
    stopped_at_line: int | None = None
    log_path: Path | None = None


def _first(result: CommandResult) -> int:
    try:
        return int(result.data.get("first", -1))
    except (TypeError, ValueError):
        return -1


def _second(result: CommandResult) -> str:
    value = result.data.get("second", "")
    return str(value)


async def ensure_enable(
    queue: DeviceQueue,
    device: str,
    *,
    attempts: int,
    timeout: float,
    delay_seconds: float = 0.0,
    status_provider: Callable[[], dict[str, Any]] | None = None,
    poll_threshold: float = DEFAULT_POLL_THRESHOLD,
) -> PreconditionResult:
    """Bring a device to privileged-exec mode with a bounded number of attempts."""
    last_state: dict[str, Any] = {}
    for attempt in range(1, attempts + 1):
        watchdog = _watchdog(status_provider, poll_threshold)
        if not watchdog.ok:
            return PreconditionResult(
                False,
                attempt - 1,
                watchdog.message,
                last_state,
                stopped_kind=watchdog.kind,
            )

        state_result = await queue.get_device_state(device, timeout)
        if not state_result.success:
            return PreconditionResult(
                False, attempt, state_result.error, last_state, stopped_kind="transport"
            )
        last_state = dict(state_result.data or {})
        mode = str(last_state.get("mode", ""))
        prompt = str(last_state.get("prompt", ""))

        if mode == "enable":
            watchdog = _watchdog(status_provider, poll_threshold)
            if not watchdog.ok:
                return PreconditionResult(
                    False,
                    attempt,
                    watchdog.message,
                    last_state,
                    stopped_kind=watchdog.kind,
                )
            terminal = await queue.enter_command(
                device, READINESS_COMMAND, "enable", timeout
            )
            if not terminal.success:
                return PreconditionResult(
                    False, attempt, terminal.error, last_state, stopped_kind="transport"
                )
            if _first(terminal) == 0:
                return PreconditionResult(True, attempt, "", last_state)
            # A stale config mode can report "enable" via getMode(); end it.
            watchdog = _watchdog(status_provider, poll_threshold)
            if not watchdog.ok:
                return PreconditionResult(
                    False,
                    attempt,
                    watchdog.message,
                    last_state,
                    stopped_kind=watchdog.kind,
                )
            await queue.enter_command(device, "end", "", timeout)
        else:
            watchdog = _watchdog(status_provider, poll_threshold)
            if not watchdog.ok:
                return PreconditionResult(
                    False,
                    attempt,
                    watchdog.message,
                    last_state,
                    stopped_kind=watchdog.kind,
                )
            command = "no" if "[yes/no]" in prompt else "enable"
            terminal = await queue.terminal_command(device, command, timeout)
            if not terminal.success:
                return PreconditionResult(
                    False, attempt, terminal.error, last_state, stopped_kind="transport"
                )

        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

    return PreconditionResult(
        False,
        attempts,
        f"tidak mencapai mode enable setelah {attempts} percobaan",
        last_state,
    )


def dry_run_device(
    source: ConfigSource, log_dir: str | Path | None = None
) -> DeviceResult:
    """Build a plan and optional log without touching the bridge."""
    plan = build_plan(source)
    result = DeviceResult(
        device=source.device,
        path=source.path,
        plan=plan,
        outcome="dry_run",
    )
    result.log_path = write_device_log(result, log_dir, dry_run=True)
    return result


async def push_device(
    queue: DeviceQueue,
    source: ConfigSource,
    *,
    dry_run: bool = True,
    write_memory: bool = True,
    delay_seconds: float = 0.0,
    command_timeout: float = DEFAULT_COMMAND_TIMEOUT,
    precondition_attempts: int = DEFAULT_PRECONDITION_ATTEMPTS,
    poll_threshold: float = DEFAULT_POLL_THRESHOLD,
    status_provider: Callable[[], dict[str, Any]] | None = None,
    log_dir: str | Path | None = None,
) -> DeviceResult:
    """Plan and, when dry_run is false, push one device config line by line."""
    plan = build_plan(source)
    result = DeviceResult(device=source.device, path=source.path, plan=plan, outcome="dry_run")

    if dry_run:
        result.log_path = write_device_log(result, log_dir, dry_run=True)
        return result

    if not plan.send_lines:
        result.outcome = "skipped"
        result.reason = "tidak ada baris yang akan dikirim"
        result.log_path = write_device_log(result, log_dir, dry_run=False)
        return result

    watchdog = _watchdog(status_provider, poll_threshold)
    if not watchdog.ok:
        result.outcome = "stopped"
        result.reason = watchdog.message
        result.stopped_kind = watchdog.kind
        result.log_path = write_device_log(result, log_dir, dry_run=False)
        return result

    precondition = await ensure_enable(
        queue,
        source.device,
        attempts=precondition_attempts,
        timeout=command_timeout,
        delay_seconds=delay_seconds,
        status_provider=status_provider,
        poll_threshold=poll_threshold,
    )
    result.precondition = precondition
    if not precondition.ok:
        result.outcome = "stopped" if precondition.stopped_kind else "skipped"
        result.reason = precondition.reason
        result.stopped_kind = precondition.stopped_kind
        result.log_path = write_device_log(result, log_dir, dry_run=False)
        return result

    watchdog = _watchdog(status_provider, poll_threshold)
    if not watchdog.ok:
        result.outcome = "stopped"
        result.reason = watchdog.message
        result.stopped_kind = watchdog.kind
        result.log_path = write_device_log(result, log_dir, dry_run=False)
        return result

    configure = await queue.enter_command(
        source.device, "configure terminal", "enable", command_timeout
    )
    if not configure.success:
        result.outcome = "stopped"
        result.reason = configure.error
        result.stopped_kind = "transport"
        result.log_path = write_device_log(result, log_dir, dry_run=False)
        return result
    configure_first = _first(configure)
    if configure_first != 0:
        result.outcome = "error"
        result.reason = f"configure terminal gagal (first={configure_first})"
        result.log_path = write_device_log(result, log_dir, dry_run=False)
        return result

    for planned in plan.lines:
        execution = LineExecution(planned=planned, sent=False)
        if planned.action != "send":
            execution.skipped_reason = planned.reason or planned.flag
            result.lines.append(execution)
            continue

        watchdog = _watchdog(status_provider, poll_threshold)
        if not watchdog.ok:
            result.outcome = "stopped"
            result.reason = watchdog.message
            result.stopped_kind = watchdog.kind
            result.stopped_at_line = planned.line_no
            result.log_path = write_device_log(result, log_dir, dry_run=False)
            return result

        response = await queue.enter_command(
            source.device, planned.text, planned.mode, command_timeout
        )
        execution.sent = True
        if not response.success:
            execution.error = response.error
            result.lines.append(execution)
            result.outcome = "stopped"
            result.reason = f"bridge error: {response.error}"
            result.stopped_kind = "transport"
            result.stopped_at_line = planned.line_no
            result.log_path = write_device_log(result, log_dir, dry_run=False)
            return result
        execution.first = _first(response)
        execution.second = _second(response)[:2000]
        result.lines.append(execution)
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

    if plan.final_state == "enable":
        result.end_skipped_reason = "plan sudah berakhir di mode enable"
    else:
        watchdog = _watchdog(status_provider, poll_threshold)
        if not watchdog.ok:
            result.outcome = "stopped"
            result.reason = watchdog.message
            result.stopped_kind = watchdog.kind
            result.log_path = write_device_log(result, log_dir, dry_run=False)
            return result

        end_response = await queue.enter_command(
            source.device, "end", "", command_timeout
        )
        result.end_first = _first(end_response)
        result.end_error = "" if end_response.success else end_response.error
        if not end_response.success:
            result.outcome = "stopped"
            result.reason = end_response.error
            result.stopped_kind = "transport"
            result.log_path = write_device_log(result, log_dir, dry_run=False)
            return result

    post = await ensure_enable(
        queue,
        source.device,
        attempts=precondition_attempts,
        timeout=command_timeout,
        delay_seconds=delay_seconds,
        status_provider=status_provider,
        poll_threshold=poll_threshold,
    )
    result.returned_to_enable = post.ok
    if not post.ok:
        result.reason = post.reason
        if post.stopped_kind:
            result.outcome = "stopped"
            result.stopped_kind = post.stopped_kind
            result.log_path = write_device_log(result, log_dir, dry_run=False)
            return result

    watchdog = _watchdog(status_provider, poll_threshold)
    if not watchdog.ok:
        result.outcome = "stopped"
        result.reason = watchdog.message
        result.stopped_kind = watchdog.kind
        result.log_path = write_device_log(result, log_dir, dry_run=False)
        return result

    verify_response = await queue.enter_command(
        source.device, "show running-config", "enable", command_timeout
    )
    if verify_response.success and _first(verify_response) == 0:
        result.verification_ok = True
        result.verify_warnings = verify_against_running_config(
            plan, _second(verify_response)
        )
    else:
        result.verification_ok = False
        result.verification_error = (
            verify_response.error
            if not verify_response.success
            else f"show running-config first={_first(verify_response)}"
        )

    failures = [
        execution
        for execution in result.lines
        if execution.sent and (execution.first is None or execution.first != 0)
    ]

    if not write_memory:
        result.write_memory_skipped_reason = "write_memory=False"
    elif failures:
        result.write_memory_skipped_reason = (
            f"{len(failures)} baris gagal (first != 0); write memory dilewati"
        )
    elif not post.ok:
        result.write_memory_skipped_reason = "device tidak kembali ke mode enable"
    else:
        watchdog = _watchdog(status_provider, poll_threshold)
        if not watchdog.ok:
            result.outcome = "stopped"
            result.reason = watchdog.message
            result.stopped_kind = watchdog.kind
            result.log_path = write_device_log(result, log_dir, dry_run=False)
            return result
        memory = await queue.enter_command(source.device, "write memory", "enable", command_timeout)
        result.write_memory = {
            "attempted": True,
            "success": memory.success and _first(memory) == 0,
            "first": _first(memory),
            "error": memory.error,
            "second": _second(memory),
        }

    if failures:
        result.outcome = "pushed_with_errors"
        result.reason = result.reason or f"{len(failures)} baris gagal (first != 0)"
    else:
        result.outcome = "pushed"

    result.log_path = write_device_log(result, log_dir, dry_run=False)
    return result


# --------------------------------------------------------------------------- #
# Formatting and logs                                                         #
# --------------------------------------------------------------------------- #


def _flag_text(flag: str) -> str:
    return flag or "-"


def _display_mode(planned: PlannedLine) -> str:
    if planned.action == "send" and planned.mode == "":
        return '""'
    return planned.mode or "-"


def format_plan(plan: Plan) -> str:
    """Format a dry-run plan with line number, mode, action, flag, and command."""
    output = [
        f"Device: {plan.source.device}",
        (
            f"Config: {plan.source.path} "
            f"({plan.source.size} byte, {len(plan.source.lines)} baris)"
        ),
        "Dry-run: tidak ada perintah config yang dikirim.",
        "",
        f"{'LINE':>4}  {'MODE':<8}  {'ACTION':<6}  {'FLAG':<26}  COMMAND",
    ]
    for planned in plan.lines:
        mode = _display_mode(planned)
        action = "SEND" if planned.action == "send" else "SKIP"
        output.append(
            f"{planned.line_no:>4}  {mode:<8}  {action:<6}  "
            f"{_flag_text(planned.flag):<26}  {planned.text or '<kosong>'}"
        )
    send_count = len(plan.send_lines)
    skip_count = len(plan.skip_lines)
    inferred = sum(1 for line in plan.lines if line.flag == "dugaan")
    uncertain = sum(1 for line in plan.lines if line.flag == "tidak pasti")
    output.extend(
        [
            "",
            (
                f"Ringkasan: {send_count} dikirim, {skip_count} dilewati, "
                f"{inferred} dugaan, {uncertain} tidak pasti."
            ),
        ]
    )
    if plan.warnings:
        output.append("Peringatan:")
        output.extend(f"- {warning}" for warning in plan.warnings)
    return "\n".join(output)


def format_device_result(result: DeviceResult) -> str:
    """Format one live/dry-run device result."""
    output = [
        f"Device: {result.device}",
        f"Config: {result.path}",
        f"Status: {result.outcome}",
    ]
    if result.reason:
        output.append(f"Alasan: {result.reason}")
    if result.precondition is not None:
        state = result.precondition.state or {}
        output.append(
            "Pra-kondisi: "
            f"{'OK' if result.precondition.ok else 'GAGAL'} "
            f"({result.precondition.attempts} percobaan, "
            f"mode={state.get('mode', '?')}, prompt={state.get('prompt', '?')})"
        )
    output.extend(
        [
            "",
            f"{'LINE':>4}  {'MODE':<8}  {'STATUS':<8}  {'FIRST':<5}  "
            f"{'FLAG':<26}  COMMAND",
        ]
    )
    for execution in result.lines:
        planned = execution.planned
        if not execution.sent:
            status = "SKIP"
            first = "-"
        elif execution.first == 0:
            status = "OK"
            first = "0"
        else:
            status = "GAGAL"
            first = str(execution.first if execution.first is not None else "?")
        mode = _display_mode(planned)
        output.append(
            f"{planned.line_no:>4}  {mode:<8}  {status:<8}  {first:<5}  "
            f"{_flag_text(planned.flag):<26}  {planned.text or '<kosong>'}"
        )
        if execution.error:
            output.append(f"      error: {execution.error}")
        if execution.skipped_reason and not execution.sent:
            output.append(f"      alasan: {execution.skipped_reason}")

    if result.verification_ok is True:
        output.append(
            f"Verifikasi running-config: OK ({len(result.verify_warnings)} peringatan)"
        )
        for warning in result.verify_warnings:
            output.append(
                f"  WARNING baris {warning.line_no}: {warning.text} -> {warning.reason}"
            )
    elif result.verification_ok is False:
        output.append(f"Verifikasi running-config: TIDAK TERSEDIA ({result.verification_error})")

    if result.end_first is not None:
        output.append(f"End: first={result.end_first}")
    elif result.end_skipped_reason:
        output.append(f"End: DILEWATI ({result.end_skipped_reason})")

    if result.write_memory is not None:
        memory = result.write_memory
        memory_status = "OK" if memory.get("success") else "GAGAL"
        output.append(
            f"Write memory: {memory_status} (first={memory.get('first', '?')})"
        )
        if memory.get("second"):
            output.append("  output:")
            output.append(str(memory["second"]))
        if memory.get("error"):
            output.append(f"  error: {memory['error']}")
    elif result.write_memory_skipped_reason:
        output.append(f"Write memory: DILEWATI ({result.write_memory_skipped_reason})")

    if result.log_path is not None:
        output.append(f"Log: {result.log_path}")
    return "\n".join(output)


_SECRET_WORD_RE = re.compile(
    r"(?i)\b(password|secret|key-string|authentication-key|pre-shared-key|"
    r"wpa-psk|community|key)\b.*$",
    re.MULTILINE,
)


def mask_secrets(line: str) -> str:
    """Mask secrets in a command/result line for UI and logs."""
    return _SECRET_WORD_RE.sub(lambda match: f"{match.group(1)} [REDACTED]", line)


def write_device_log(
    result: DeviceResult,
    log_dir: str | Path | None,
    *,
    dry_run: bool,
) -> Path | None:
    """Write a per-device log; failures to write never fail the push."""
    if log_dir is None:
        return None
    try:
        directory = Path(log_dir).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{validate_device_name(result.device)}.log"
        lines = [
            "# pt_push_startup_config",
            f"time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"device: {result.device}",
            f"config: {result.path}",
            f"dry_run: {dry_run}",
            f"outcome: {result.outcome}",
            f"reason: {result.reason}",
            "",
            "plan:",
        ]
        for planned in result.plan.lines:
            mode = _display_mode(planned)
            lines.append(
                f"  {planned.line_no:>4} mode={mode!r} action={planned.action} "
                f"flag={planned.flag!r} cmd={mask_secrets(planned.text)}"
            )
        if result.precondition is not None:
            lines.extend(
                [
                    "",
                    f"precondition_ok: {result.precondition.ok}",
                    f"precondition_attempts: {result.precondition.attempts}",
                    f"precondition_reason: {result.precondition.reason}",
                ]
            )
        if result.lines:
            lines.extend(["", "results:"])
            for execution in result.lines:
                lines.append(
                    f"  {execution.planned.line_no:>4} "
                    f"mode={_display_mode(execution.planned)!r} "
                    f"sent={execution.sent} first={execution.first} "
                    f"cmd={mask_secrets(execution.planned.text)} "
                    f"error={execution.error!r} skip={execution.skipped_reason!r}"
                )
        if result.end_first is not None:
            lines.append(f"end_first: {result.end_first}")
        elif result.end_skipped_reason:
            lines.append(f"end_skipped: {result.end_skipped_reason}")
        if result.verification_ok is not None:
            lines.append(f"verification_ok: {result.verification_ok}")
        for warning in result.verify_warnings:
            lines.append(
                f"verify_warning: line={warning.line_no} "
                f"cmd={mask_secrets(warning.text)} reason={warning.reason}"
            )
        if result.write_memory is not None:
            lines.append(f"write_memory: {result.write_memory}")
        elif result.write_memory_skipped_reason:
            lines.append(f"write_memory_skipped: {result.write_memory_skipped_reason}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path
    except (OSError, PushConfigError):
        return None
