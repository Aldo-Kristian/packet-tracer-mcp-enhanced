from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

from packet_tracer_mcp.bridge.command_queue import CommandResult
from packet_tracer_mcp.push_config import (
    MAX_CONFIG_BYTES,
    ConfigFileTooLarge,
    ConfigFileTypeError,
    ConfigPathError,
    ConfigSource,
    build_plan,
    dry_run_device,
    ensure_enable,
    evaluate_watchdog,
    format_device_result,
    format_plan,
    is_ios_category,
    iter_config_file_names,
    load_config_source,
    push_device,
    resolve_config_path,
    select_targets,
    verify_against_running_config,
)
from packet_tracer_mcp.tools.push_config import (
    pt_push_startup_config,
    pt_push_startup_config_all,
)


def make_source(lines: list[str], device: str = "R1") -> ConfigSource:
    size = sum(len(line) + 1 for line in lines)
    return ConfigSource(
        device=device,
        path=Path(f"{device}.txt"),
        lines=tuple(lines),
        size=size,
    )


def status_ok() -> dict[str, Any]:
    return {"connected": True, "last_poll_ago": 0.2}


class FakeQueue:
    def __init__(
        self,
        *,
        states: list[dict[str, Any]] | None = None,
        first_by_command: dict[str, Any] | None = None,
        running_config: str = "",
        fail_commands: set[str] | None = None,
        topology: dict[str, Any] | None = None,
    ) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.states = list(states or [])
        self.first_by_command = first_by_command or {}
        self.running_config = running_config
        self.fail_commands = fail_commands or set()
        self.topology = topology or {"state": "connected", "devices": [], "links": []}
        self.write_memory_calls = 0

    async def get_device_state(self, device: str, timeout: float = 15.0) -> CommandResult:
        self.calls.append(("state", device))
        state = (
            self.states.pop(0)
            if self.states
            else {"mode": "enable", "prompt": "Router#", "booting": False}
        )
        return CommandResult(True, data=state)

    async def terminal_command(
        self, device: str, command: str, timeout: float = 15.0
    ) -> CommandResult:
        self.calls.append(("terminal", command))
        return CommandResult(True, data={"afterMode": "enable"})

    async def enter_command(
        self, device: str, command: str, mode: str, timeout: float = 15.0
    ) -> CommandResult:
        self.calls.append(("enter", command, mode))
        if command in self.fail_commands:
            return CommandResult(False, error=f"bridge error: {command}")
        if command == "show running-config":
            return CommandResult(True, data={"first": 0, "second": self.running_config})
        if command == "write memory":
            self.write_memory_calls += 1
            return CommandResult(
                True, data={"first": 0, "second": "Building configuration..."}
            )
        value = self.first_by_command.get(command, 0)
        first = (value.pop(0) if value else 0) if isinstance(value, list) else value
        return CommandResult(True, data={"first": first, "second": ""})

    async def get_topology(self) -> dict[str, Any]:
        self.calls.append(("topology",))
        return self.topology


class FakeConnection:
    def __init__(self, status: dict[str, Any] | None = None) -> None:
        self._status = status or status_ok()

    def status(self) -> dict[str, Any]:
        return self._status


class FakeLifespan:
    def __init__(self, queue: FakeQueue, connection: FakeConnection) -> None:
        self.queue = queue
        self.connection = connection


class FakeRequestContext:
    def __init__(self, queue: FakeQueue, connection: FakeConnection) -> None:
        self.lifespan_context = FakeLifespan(queue, connection)


class FakeContext:
    def __init__(self, queue: FakeQueue, connection: FakeConnection | None = None) -> None:
        self.request_context = FakeRequestContext(queue, connection or FakeConnection())


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Path and file validation                                                    #
# --------------------------------------------------------------------------- #


def test_load_config_source_reads_utf8_bom(tmp_path):
    (tmp_path / "R1.txt").write_text(
        "\ufeffhostname R1\ninterface Gi0/0\n", encoding="utf-8"
    )
    source = load_config_source(tmp_path, "R1")
    assert source.lines == ("hostname R1", "interface Gi0/0")
    assert source.size > 0
    assert source.path.is_absolute()


@pytest.mark.parametrize(
    "name",
    [
        "../R1",
        "R1/../../evil",
        "..\\evil",
        "C:\\evil",
        "R1\\evil",
        "R1/evil",
        "",
        ".",
        "CON",
        "R1.",
    ],
)
def test_unsafe_device_names_are_rejected(tmp_path, name):
    with pytest.raises(ConfigPathError):
        resolve_config_path(tmp_path, name)


def test_missing_config_file_is_rejected(tmp_path):
    with pytest.raises(ConfigPathError, match="tidak ditemukan"):
        load_config_source(tmp_path, "R1")


def test_oversized_config_is_rejected(tmp_path):
    (tmp_path / "R1.txt").write_bytes(b"x" * (MAX_CONFIG_BYTES + 1))
    with pytest.raises(ConfigFileTooLarge):
        load_config_source(tmp_path, "R1")


def test_directory_named_txt_is_rejected(tmp_path):
    (tmp_path / "R1.txt").mkdir()
    with pytest.raises(ConfigPathError, match="bukan file biasa"):
        load_config_source(tmp_path, "R1")


def test_symlink_outside_config_dir_is_rejected(tmp_path):
    root = tmp_path / "configs"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("hostname EVIL\n", encoding="utf-8")
    link = root / "R1.txt"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("symlink tidak didukung di lingkungan ini")
    with pytest.raises(ConfigPathError, match="di luar config_dir"):
        load_config_source(root, "R1")


def test_symlink_to_non_txt_file_is_rejected(tmp_path):
    root = tmp_path / "configs"
    root.mkdir()
    secret = root / "secret.cfg"
    secret.write_text("hostname X\n", encoding="utf-8")
    link = root / "R1.txt"
    try:
        os.symlink(secret, link)
    except OSError:
        pytest.skip("symlink tidak didukung di lingkungan ini")
    with pytest.raises(ConfigFileTypeError, match=r"\.txt"):
        load_config_source(root, "R1")


def test_iter_config_file_names_filters_non_txt_and_directories(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    (tmp_path / "R2.cfg").write_text("hostname R2\n", encoding="utf-8")
    (tmp_path / ".hidden.txt").write_text("hostname H\n", encoding="utf-8")
    (tmp_path / "R3.txt").mkdir()
    assert iter_config_file_names(tmp_path) == ["R1"]


# --------------------------------------------------------------------------- #
# State-machine fixtures from Probe 3.0                                       #
# --------------------------------------------------------------------------- #


def test_interface_sequence_without_exit():
    plan = build_plan(
        make_source(
            [
                "hostname R1",
                "interface Gi0/0",
                "ip address 10.0.0.1 255.255.255.0",
                "no shutdown",
                "interface Gi0/1",
                "ip address 10.0.1.1 255.255.255.0",
                "exit",
                "hostname R2",
            ]
        )
    )
    assert plan.lines[0].mode == "global"
    assert plan.lines[1].mode == "global"
    assert plan.lines[1].enters_submode == "interface"
    assert plan.lines[2].mode == ""
    assert plan.lines[3].mode == ""
    assert plan.lines[4].mode == "global"
    assert plan.lines[4].stack_before == ("interface",)
    assert plan.lines[4].stack_after == ("interface",)
    assert plan.lines[5].mode == ""
    assert plan.lines[6].mode == ""
    assert plan.lines[6].state_after == "global"
    assert plan.lines[7].mode == "global"


def test_global_from_submode_then_submode_outside_is_skipped():
    plan = build_plan(
        make_source(
            [
                "interface Gi0/0",
                "hostname R1",
                "ip address 10.0.0.1 255.255.255.0",
            ]
        )
    )
    assert plan.lines[1].mode == "global"
    assert plan.lines[1].state_after == "global"
    assert plan.lines[2].action == "skip"
    assert plan.lines[2].flag == "sub-mode di luar sub-mode"


def test_no_interface_is_global_and_does_not_enter_submode():
    plan = build_plan(make_source(["no interface loopback 199", "hostname R1"]))
    assert plan.lines[0].action == "send"
    assert plan.lines[0].mode == "global"
    assert plan.lines[0].enters_submode is None
    assert plan.lines[0].state_after == "global"
    assert plan.lines[1].mode == "global"


def test_comments_do_not_change_state():
    plan = build_plan(
        make_source(
            [
                "interface Gi0/0",
                "! comment",
                "# comment",
                "ip address 10.0.0.1 255.255.255.0",
            ]
        )
    )
    assert plan.lines[1].action == "skip"
    assert plan.lines[1].flag == "komentar"
    assert plan.lines[2].action == "skip"
    assert plan.lines[2].flag == "komentar"
    assert plan.lines[3].action == "send"
    assert plan.lines[3].mode == ""


def test_indented_lines_are_stripped_without_guessing_mode():
    plan = build_plan(
        make_source(
            [
                "   interface Gi0/0",
                "      ip address 10.0.0.1 255.255.255.0",
            ]
        )
    )
    assert plan.lines[0].text == "interface Gi0/0"
    assert plan.lines[0].mode == "global"
    assert plan.lines[1].text == "ip address 10.0.0.1 255.255.255.0"
    assert plan.lines[1].mode == ""


def test_unknown_in_submode_is_not_sent():
    plan = build_plan(make_source(["interface Gi0/0", "frobnicate 1"]))
    assert plan.lines[1].action == "skip"
    assert plan.lines[1].flag == "tidak pasti"


def test_unknown_in_global_is_sent_with_inferred_flag():
    plan = build_plan(make_source(["frobnicate 1"]))
    assert plan.lines[0].action == "send"
    assert plan.lines[0].mode == "global"
    assert plan.lines[0].flag == "dugaan"


def test_ip_routing_is_a_known_global_command():
    plan = build_plan(make_source(["ip routing", "hostname CORE-SW1"]))
    assert plan.lines[0].action == "send"
    assert plan.lines[0].mode == "global"
    assert plan.lines[0].flag == ""
    assert plan.lines[1].mode == "global"


def test_dhcp_snooping_global_commands_stay_global():
    plan = build_plan(
        make_source(
            [
                "ip dhcp snooping",
                "ip dhcp snooping vlan 10,95",
                "no ip dhcp snooping information option",
            ]
        )
    )
    assert all(line.action == "send" for line in plan.lines)
    assert all(line.mode == "global" for line in plan.lines)
    assert all(line.flag == "" for line in plan.lines)


def test_dhcp_snooping_interface_commands_keep_submode():
    plan = build_plan(
        make_source(
            [
                "interface GigabitEthernet0/1",
                "switchport mode trunk",
                "ip dhcp snooping trust",
                "no shutdown",
                "exit",
                "interface FastEthernet0/11",
                "switchport mode access",
                "ip dhcp snooping limit rate 15",
                "no shutdown",
                "exit",
                "hostname AFTER",
            ]
        )
    )
    trust = plan.lines[2]
    assert (trust.action, trust.mode, trust.state_after) == ("send", "", "submode")
    assert plan.lines[3].action == "send" and plan.lines[3].mode == ""
    assert plan.lines[4].action == "send" and plan.lines[4].flag == "exit-submode"
    limit = plan.lines[7]
    assert (limit.action, limit.mode, limit.state_after) == ("send", "", "submode")
    assert plan.lines[8].action == "send" and plan.lines[8].mode == ""
    assert plan.lines[9].flag == "exit-submode"
    assert plan.lines[10].mode == "global"
    assert not any(
        line.flag in {"dugaan", "tidak pasti", "sub-mode di luar sub-mode", "exit-global"}
        for line in plan.lines
    )


def test_ipv6_access_list_block_enters_submode():
    plan = build_plan(
        make_source(
            [
                "ipv6 access-list V6_CLIENT_IN",
                "permit icmp any any",
                "permit udp any eq 546 any eq 547",
                "deny ipv6 any any",
                "exit",
                "interface Vlan10",
                "ipv6 traffic-filter V6_CLIENT_IN in",
                "exit",
            ]
        )
    )
    acl = plan.lines[0]
    assert acl.action == "send"
    assert acl.enters_submode == "ipv6_acl"
    assert all(plan.lines[i].action == "send" and plan.lines[i].mode == "" for i in (1, 2, 3))
    assert plan.lines[4].flag == "exit-submode"
    assert plan.lines[5].enters_submode == "interface"
    assert plan.lines[6].action == "send" and plan.lines[6].mode == ""
    assert plan.lines[7].flag == "exit-submode"
    assert not any(line.flag == "sub-mode di luar sub-mode" for line in plan.lines)


def test_unknown_line_is_still_flagged_after_known_blocks():
    plan = build_plan(
        make_source(
            [
                "ip routing",
                "ipv6 access-list V6_CLIENT_IN",
                "permit icmp any any",
                "exit",
                "frobnicate 1",
            ]
        )
    )
    assert plan.lines[-1].action == "send"
    assert plan.lines[-1].flag == "dugaan"


def test_exit_at_global_is_skipped_unless_it_is_the_last_line():
    plan = build_plan(make_source(["hostname R1", "exit", "hostname R2"]))
    assert plan.lines[1].action == "skip"
    assert plan.lines[1].flag == "exit-global"

    last_plan = build_plan(make_source(["hostname R1", "exit"]))
    assert last_plan.lines[1].action == "send"
    assert last_plan.lines[1].mode == ""
    assert last_plan.lines[1].flag == "exit-global-terakhir"


def test_interactive_commands_are_skipped():
    plan = build_plan(
        make_source(
            [
                "banner motd ^CWelcome^C",
                "crypto key generate rsa",
                "hostname R1",
            ]
        )
    )
    assert plan.lines[0].action == "skip"
    assert plan.lines[0].flag == "interaktif"
    assert plan.lines[1].action == "skip"
    assert plan.lines[1].flag == "interaktif"
    assert plan.lines[2].action == "send"


def test_router_ospf_network_and_exit():
    plan = build_plan(
        make_source(
            [
                "router ospf 1",
                "network 199.199.199.0 0.0.0.255 area 0",
                "exit",
                "hostname R1",
            ]
        )
    )
    assert plan.lines[0].mode == "global"
    assert plan.lines[0].enters_submode == "router"
    assert plan.lines[1].mode == ""
    assert plan.lines[2].mode == ""
    assert plan.lines[2].state_after == "global"
    assert plan.lines[3].mode == "global"


def test_nested_policy_map_class_and_exit_depth():
    plan = build_plan(
        make_source(
            [
                "policy-map PM",
                "class CM",
                "bandwidth 100",
                "exit",
                "exit",
                "hostname R1",
            ]
        )
    )
    assert plan.lines[0].mode == "global"
    assert plan.lines[0].stack_after == ("policy_map",)
    assert plan.lines[1].mode == ""
    assert plan.lines[1].stack_after == ("policy_map", "policy_map_class")
    assert plan.lines[2].mode == ""
    assert plan.lines[3].mode == ""
    assert plan.lines[3].stack_after == ("policy_map",)
    assert plan.lines[4].mode == ""
    assert plan.lines[4].state_after == "global"
    assert plan.lines[5].mode == "global"


def test_dhcp_pool_commands_are_submode():
    plan = build_plan(
        make_source(
            [
                "ip dhcp pool LAN",
                "network 192.168.1.0 255.255.255.0",
                "default-router 192.168.1.1",
                "dns-server 8.8.8.8",
                "exit",
            ]
        )
    )
    assert plan.lines[0].mode == "global"
    assert plan.lines[0].enters_submode == "dhcp_pool"
    assert [line.mode for line in plan.lines[1:4]] == ["", "", ""]
    assert plan.lines[4].state_after == "global"


def test_exit_after_end_is_skipped():
    plan = build_plan(make_source(["hostname R1", "end", "exit", "hostname R2"]))
    assert plan.lines[1].mode == ""
    assert plan.lines[1].state_after == "enable"
    assert plan.lines[2].action == "skip"
    assert plan.lines[2].flag == "exit-enable"
    assert plan.lines[3].mode == "global"


# --------------------------------------------------------------------------- #
# Verification                                                                #
# --------------------------------------------------------------------------- #


def test_verification_uses_full_running_config_and_python_filter():
    plan = build_plan(
        make_source(
            [
                "hostname R1",
                "interface Gi0/0",
                "ip address 10.0.0.1 255.255.255.0",
                "no shutdown",
                "exit",
            ]
        )
    )
    running = (
        "Building configuration...\n"
        "hostname R1\n"
        "!\n"
        "interface GigabitEthernet0/0\n"
        " ip address 10.0.0.1 255.255.255.0\n"
        "!\n"
        "end\n"
    )
    warnings = verify_against_running_config(plan, running)
    warning_lines = {warning.line_no for warning in warnings}
    assert 2 in warning_lines
    assert 4 in warning_lines
    assert 1 not in warning_lines
    assert 3 not in warning_lines


def test_verification_exact_match_has_no_warnings():
    plan = build_plan(
        make_source(
            [
                "hostname R1",
                "interface Gi0/0",
                "ip address 10.0.0.1 255.255.255.0",
            ]
        )
    )
    running = (
        "hostname R1\n"
        "interface Gi0/0\n"
        " ip address 10.0.0.1 255.255.255.0\n"
    )
    assert verify_against_running_config(plan, running) == []


# --------------------------------------------------------------------------- #
# Watchdog                                                                    #
# --------------------------------------------------------------------------- #


def test_watchdog_ok():
    result = evaluate_watchdog({"connected": True, "last_poll_ago": 0.3}, 5.0)
    assert result.ok is True
    assert result.kind == "ok"


def test_watchdog_slow_polling_has_webview_hint():
    result = evaluate_watchdog({"connected": False, "last_poll_ago": 30.0}, 5.0)
    assert result.ok is False
    assert result.kind == "slow"
    assert "webview bridge" in result.message


def test_watchdog_never_polled_is_disconnected():
    result = evaluate_watchdog({"connected": False, "last_poll_ago": None}, 5.0)
    assert result.ok is False
    assert result.kind == "disconnected"


def test_watchdog_long_absence_is_disconnected():
    result = evaluate_watchdog({"connected": False, "last_poll_ago": 300.0}, 5.0)
    assert result.ok is False
    assert result.kind == "disconnected"
    assert "tidak terhubung" in result.message


# --------------------------------------------------------------------------- #
# Target selection                                                            #
# --------------------------------------------------------------------------- #


def sample_devices() -> list[dict[str, Any]]:
    return [
        {"name": "R1", "category": "router"},
        {"name": "SW1", "category": "switch"},
        {"name": "PC1", "category": "pc"},
        {"name": "SRV", "category": "server"},
    ]


def test_select_targets_skips_pc_server_and_reports_extras():
    selection = select_targets(sample_devices(), {"R1", "SW1", "PC1", "EXTRA"})
    assert [device["name"] for device in selection.targets] == ["R1", "SW1"]
    assert ("PC1", "gunakan pt_configure_pc") in selection.skipped
    assert ("SRV", "gunakan pt_configure_pc") in selection.skipped
    assert selection.extra_files == ["EXTRA"]
    assert selection.ignored_files == ["PC1"]
    assert selection.missing_files == []


def test_select_targets_only_reports_unknown_and_missing():
    selection = select_targets(
        sample_devices(), {"R1"}, only=["R1", "SW1", "PC1", "NOPE"]
    )
    assert [device["name"] for device in selection.targets] == ["R1", "SW1"]
    assert selection.missing_files == ["SW1"]
    assert ("PC1", "gunakan pt_configure_pc") in selection.skipped
    assert selection.unknown == ["NOPE"]


def test_is_ios_category():
    assert is_ios_category("router")
    assert is_ios_category("SWITCH")
    assert not is_ios_category("pc")


# --------------------------------------------------------------------------- #
# Async push orchestration (fake bridge)                                      #
# --------------------------------------------------------------------------- #


def test_push_device_dry_run_needs_no_queue(tmp_path):
    source = make_source(["hostname R1", "interface Gi0/0", "ip address 1.1.1.1 255.255.255.0"])
    result = dry_run_device(source, tmp_path / "logs")
    assert result.outcome == "dry_run"
    assert result.log_path is not None
    assert result.log_path.exists()
    assert result.plan.send_lines
    log_text = result.log_path.read_text(encoding="utf-8")
    assert "mode='\"\"'" in log_text


def test_push_device_success_writes_memory(tmp_path):
    source = make_source(
        [
            "hostname R1",
            "interface Gi0/0",
            "ip address 10.0.0.1 255.255.255.0",
            "no shutdown",
        ]
    )
    queue = FakeQueue(
        running_config=(
            "hostname R1\n"
            "interface Gi0/0\n"
            " ip address 10.0.0.1 255.255.255.0\n"
            " no shutdown\n"
        )
    )
    result = run(
        push_device(
            queue,
            source,
            dry_run=False,
            write_memory=True,
            command_timeout=1.0,
            precondition_attempts=3,
            poll_threshold=5.0,
            status_provider=status_ok,
            log_dir=tmp_path / "logs",
        )
    )
    assert result.outcome == "pushed"
    assert result.write_memory is not None
    assert result.write_memory["success"] is True
    assert result.verify_warnings == []
    assert queue.write_memory_calls == 1
    rendered = format_device_result(result)
    assert "Write memory: OK" in rendered
    assert "Building configuration..." in rendered
    assert ("enter", "hostname R1", "global") in queue.calls
    assert ("enter", "ip address 10.0.0.1 255.255.255.0", "") in queue.calls
    assert ("enter", "write memory", "enable") in queue.calls


def test_plan_ending_with_end_does_not_send_second_end(tmp_path):
    source = make_source(["hostname R1", "end"])
    queue = FakeQueue(running_config="hostname R1\n")
    result = run(
        push_device(
            queue,
            source,
            dry_run=False,
            write_memory=True,
            command_timeout=1.0,
            precondition_attempts=3,
            poll_threshold=5.0,
            status_provider=status_ok,
            log_dir=tmp_path / "logs",
        )
    )
    assert result.outcome == "pushed"
    assert result.end_skipped_reason
    assert queue.calls.count(("enter", "end", "")) == 1


def test_one_failed_line_does_not_stop_following_lines_and_skips_write_memory(tmp_path):
    source = make_source(
        [
            "interface Gi0/0",
            "ip address 10.0.0.1 255.255.255.0",
            "description AFTER_FAILURE",
        ]
    )
    queue = FakeQueue(
        first_by_command={"ip address 10.0.0.1 255.255.255.0": 2},
        running_config="interface Gi0/0\n description AFTER_FAILURE\n",
    )
    result = run(
        push_device(
            queue,
            source,
            dry_run=False,
            write_memory=True,
            command_timeout=1.0,
            precondition_attempts=3,
            poll_threshold=5.0,
            status_provider=status_ok,
            log_dir=tmp_path / "logs",
        )
    )
    assert result.outcome == "pushed_with_errors"
    assert queue.write_memory_calls == 0
    assert "1 baris gagal" in result.write_memory_skipped_reason
    assert ("enter", "description AFTER_FAILURE", "") in queue.calls
    failed = [line for line in result.lines if line.sent and line.first != 0]
    assert len(failed) == 1


def test_precondition_logout_uses_terminal_enter():
    queue = FakeQueue(
        states=[
            {"mode": "logout", "prompt": ""},
            {"mode": "user", "prompt": "Router>"},
            {"mode": "enable", "prompt": "Router#"},
        ]
    )
    result = run(
        ensure_enable(
            queue,
            "R1",
            attempts=5,
            timeout=1.0,
            status_provider=status_ok,
            poll_threshold=5.0,
        )
    )
    assert result.ok is True
    assert result.attempts == 3
    assert ("terminal", "enable") in queue.calls
    assert ("enter", "show version", "enable") in queue.calls


def test_precondition_initial_dialog_sends_no():
    queue = FakeQueue(
        states=[
            {
                "mode": "",
                "prompt": "Would you like to enter the initial configuration dialog? [yes/no]:",
            },
            {"mode": "logout", "prompt": ""},
            {"mode": "user", "prompt": "Router>"},
            {"mode": "enable", "prompt": "Router#"},
        ]
    )
    result = run(
        ensure_enable(
            queue,
            "R1",
            attempts=5,
            timeout=1.0,
            status_provider=status_ok,
            poll_threshold=5.0,
        )
    )
    assert result.ok is True
    assert ("terminal", "no") in queue.calls
    assert queue.calls.count(("terminal", "enable")) == 2


def test_precondition_is_bounded():
    queue = FakeQueue(
        states=[{"mode": "logout", "prompt": ""} for _ in range(10)]
    )
    result = run(
        ensure_enable(
            queue,
            "R1",
            attempts=2,
            timeout=1.0,
            status_provider=status_ok,
            poll_threshold=5.0,
        )
    )
    assert result.ok is False
    assert result.attempts == 2
    assert queue.calls.count(("terminal", "enable")) == 2


def test_precondition_stale_config_mode_sends_end_and_retries():
    queue = FakeQueue(first_by_command={"show version": [2, 0]})
    result = run(
        ensure_enable(
            queue,
            "R1",
            attempts=3,
            timeout=1.0,
            status_provider=status_ok,
            poll_threshold=5.0,
        )
    )
    assert result.ok is True
    assert result.attempts == 2
    assert ("enter", "end", "") in queue.calls
    assert queue.calls.count(("enter", "show version", "enable")) == 2


def test_watchdog_stops_batch_mid_device(tmp_path):
    source = make_source(
        [
            "interface Gi0/0",
            "ip address 10.0.0.1 255.255.255.0",
            "description NEVER_SENT",
        ]
    )
    queue = FakeQueue()

    def provider() -> dict[str, Any]:
        if any(call[0] == "enter" and call[1] == "interface Gi0/0" for call in queue.calls):
            return {"connected": False, "last_poll_ago": 30.0}
        return {"connected": True, "last_poll_ago": 0.2}

    result = run(
        push_device(
            queue,
            source,
            dry_run=False,
            write_memory=True,
            command_timeout=1.0,
            precondition_attempts=3,
            poll_threshold=5.0,
            status_provider=provider,
            log_dir=tmp_path / "logs",
        )
    )
    assert result.outcome == "stopped"
    assert result.stopped_kind == "slow"
    assert result.stopped_at_line == 2
    assert ("enter", "interface Gi0/0", "global") in queue.calls
    assert ("enter", "ip address 10.0.0.1 255.255.255.0", "") not in queue.calls
    assert ("enter", "description NEVER_SENT", "") not in queue.calls


def test_transport_failure_stops_batch(tmp_path):
    source = make_source(["interface Gi0/0", "ip address 10.0.0.1 255.255.255.0"])
    queue = FakeQueue(fail_commands={"ip address 10.0.0.1 255.255.255.0"})
    result = run(
        push_device(
            queue,
            source,
            dry_run=False,
            write_memory=True,
            command_timeout=1.0,
            precondition_attempts=3,
            poll_threshold=5.0,
            status_provider=status_ok,
            log_dir=tmp_path / "logs",
        )
    )
    assert result.outcome == "stopped"
    assert result.stopped_kind == "transport"
    assert result.stopped_at_line == 2


# --------------------------------------------------------------------------- #
# Tool wrappers (dry-run must not touch ctx)                                  #
# --------------------------------------------------------------------------- #


def test_tool_dry_run_single_works_without_ctx(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\ninterface Gi0/0\n", encoding="utf-8")
    text = run(
        pt_push_startup_config(
            device="R1",
            config_dir=str(tmp_path),
            dry_run=True,
            ctx=None,
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "Dry-run: tidak ada perintah config" in text
    assert "hostname R1" in text
    assert "ctx tidak tersedia" not in text


def test_tool_dry_run_all_only_reports_missing(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    text = run(
        pt_push_startup_config_all(
            config_dir=str(tmp_path),
            only=["R1", "SW1"],
            dry_run=True,
            ctx=None,
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "hostname R1" in text
    assert "SW1" in text
    assert "GAGAL: file config tidak ditemukan" in text


def test_tool_live_skips_pc_and_pushes_ios(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    (tmp_path / "SW1.txt").write_text("hostname SW1\n", encoding="utf-8")
    queue = FakeQueue(
        topology={
            "state": "connected",
            "devices": [
                {"name": "R1", "category": "router"},
                {"name": "SW1", "category": "switch"},
                {"name": "PC1", "category": "pc"},
            ],
            "links": [],
        }
    )
    text = run(
        pt_push_startup_config_all(
            config_dir=str(tmp_path),
            dry_run=False,
            ctx=FakeContext(queue),
            write_memory=False,
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "R1" in text
    assert "SW1" in text
    assert "PC1" in text
    assert "pt_configure_pc" in text
    assert ("enter", "hostname R1", "global") in queue.calls
    assert ("enter", "hostname SW1", "global") in queue.calls
    assert not any(call[0] == "enter" and "PC1" in str(call) for call in queue.calls)


def test_tool_live_single_pc_is_skipped(tmp_path):
    (tmp_path / "PC1.txt").write_text("hostname PC1\n", encoding="utf-8")
    queue = FakeQueue(
        topology={
            "state": "connected",
            "devices": [{"name": "PC1", "category": "pc"}],
            "links": [],
        }
    )
    text = run(
        pt_push_startup_config(
            device="PC1",
            config_dir=str(tmp_path),
            dry_run=False,
            ctx=FakeContext(queue),
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "pt_configure_pc" in text
    assert not any(call[0] == "enter" for call in queue.calls)


def test_tool_live_single_missing_device(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    queue = FakeQueue(
        topology={
            "state": "connected",
            "devices": [{"name": "R1", "category": "router"}],
            "links": [],
        }
    )
    text = run(
        pt_push_startup_config(
            device="R2",
            config_dir=str(tmp_path),
            dry_run=False,
            ctx=FakeContext(queue),
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "tidak ditemukan" in text
    assert "R1" in text


def test_tool_live_slow_watchdog_stops_before_topology(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    queue = FakeQueue()
    slow = FakeConnection({"connected": False, "last_poll_ago": 30.0})
    text = run(
        pt_push_startup_config_all(
            config_dir=str(tmp_path),
            dry_run=False,
            ctx=FakeContext(queue, slow),
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "Batch dihentikan" in text
    assert "webview bridge" in text
    assert ("topology",) not in queue.calls


def test_dry_run_plan_displays_empty_mode_explicitly():
    plan = build_plan(
        make_source(["interface Gi0/0", "ip address 10.0.0.1 255.255.255.0"])
    )
    text = format_plan(plan)
    assert 'ip address 10.0.0.1 255.255.255.0' in text
    assert '""' in text


def test_live_all_continues_to_next_device_after_line_failure(tmp_path):
    (tmp_path / "R1.txt").write_text(
        "hostname R1\ninterface Gi0/0\nip address 10.0.0.1 255.255.255.0\n",
        encoding="utf-8",
    )
    (tmp_path / "SW1.txt").write_text("hostname SW1\n", encoding="utf-8")
    queue = FakeQueue(
        topology={
            "state": "connected",
            "devices": [
                {"name": "R1", "category": "router"},
                {"name": "SW1", "category": "switch"},
            ],
            "links": [],
        },
        first_by_command={"ip address 10.0.0.1 255.255.255.0": 2},
    )
    text = run(
        pt_push_startup_config_all(
            config_dir=str(tmp_path),
            dry_run=False,
            ctx=FakeContext(queue),
            write_memory=False,
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert ("enter", "hostname R1", "global") in queue.calls
    assert ("enter", "hostname SW1", "global") in queue.calls
    assert text.count("Status: pushed") >= 1
    assert "pushed_with_errors" in text
    state_calls = sum(1 for call in queue.calls if call[0] == "state")
    assert state_calls >= 4


def test_tool_dry_run_all_live_reads_topology_and_skips_pc(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    queue = FakeQueue(
        topology={
            "state": "connected",
            "devices": [
                {"name": "R1", "category": "router"},
                {"name": "SW1", "category": "switch"},
                {"name": "PC1", "category": "pc"},
            ],
            "links": [],
        }
    )
    text = run(
        pt_push_startup_config_all(
            config_dir=str(tmp_path),
            dry_run=True,
            live_topology=True,
            ctx=FakeContext(queue),
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "TOPOLOGY READ-ONLY" in text
    assert "hostname R1" in text
    assert "PC1" in text
    assert "pt_configure_pc" in text
    assert "SW1" in text
    assert "file config tidak ditemukan" in text
    assert ("topology",) in queue.calls
    assert not any(call[0] == "enter" for call in queue.calls)


def test_tool_dry_run_live_without_ctx_is_rejected(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    text = run(
        pt_push_startup_config_all(
            config_dir=str(tmp_path),
            dry_run=True,
            live_topology=True,
            ctx=None,
        )
    )
    assert "membutuhkan ctx" in text


def test_live_all_reports_missing_and_extra_files(tmp_path):
    (tmp_path / "R1.txt").write_text("hostname R1\n", encoding="utf-8")
    (tmp_path / "EXTRA.txt").write_text("hostname EXTRA\n", encoding="utf-8")
    queue = FakeQueue(
        topology={
            "state": "connected",
            "devices": [
                {"name": "R1", "category": "router"},
                {"name": "SW1", "category": "switch"},
            ],
            "links": [],
        }
    )
    text = run(
        pt_push_startup_config_all(
            config_dir=str(tmp_path),
            dry_run=False,
            ctx=FakeContext(queue),
            write_memory=False,
            log_dir=str(tmp_path / "logs"),
        )
    )
    assert "SW1.txt" in text
    assert "EXTRA.txt" in text
    assert ("enter", "hostname R1", "global") in queue.calls
