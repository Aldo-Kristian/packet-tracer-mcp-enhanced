"""Shared source-device guard for tools that send IOS CLI commands.

A known non-IOS source (PC, laptop, server, printer, ...) must never reach
PTBuilder's ``configureIosDevice``: that function calls ``device.skipBoot()``
without a type check on the caixax fork, so PC-PT raises a TypeError and can
stop bridge polling until the Packet Tracer dialog is closed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import StrEnum

from ..push_config import is_ios_category

logger = logging.getLogger(__name__)


class SourceKind(StrEnum):
    """How a tool should treat a source/device name."""

    IOS = "ios"
    NON_IOS = "non_ios"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SourceCheck:
    """Result of one live topology lookup for one device name."""

    kind: SourceKind
    category: str = ""
    warning: str = ""

    @property
    def warning_text(self) -> str:
        """One warning sentence, or an empty string for a known IOS device."""
        return f"WARNING: {self.warning}." if self.warning else ""

    @property
    def warning_line(self) -> str:
        """One warning line, or an empty string for a known IOS device."""
        return f"{self.warning_text}\n" if self.warning_text else ""


async def check_source(queue, source: str) -> SourceCheck:
    """Classify ``source`` from the live topology without sending a command.

    The topology is read exactly once by the caller.  Unknown categories keep
    the old IOS-CLI behavior with a warning: refusing a real router because a
    read failed would be worse than the pre-existing risk.
    """
    try:
        topology = await queue.get_topology()
    except Exception as exc:
        logger.warning("could not read the live topology for '%s': %s", source, exc)
        return SourceCheck(
            SourceKind.UNKNOWN,
            warning="live topology lookup failed; using the IOS CLI path",
        )
    if not isinstance(topology, dict):
        return SourceCheck(
            SourceKind.UNKNOWN,
            warning="live topology is unavailable; using the IOS CLI path",
        )
    if topology.get("error"):
        return SourceCheck(
            SourceKind.UNKNOWN,
            warning=(
                f"live topology unavailable ({topology['error']}); "
                "using the IOS CLI path"
            ),
        )

    for device in topology.get("devices", []):
        if str(device.get("name", "")) != source:
            continue
        category = str(device.get("category") or "").strip().lower()
        if category and category != "unknown":
            kind = SourceKind.IOS if is_ios_category(category) else SourceKind.NON_IOS
            return SourceCheck(kind, category=category)
        return SourceCheck(
            SourceKind.UNKNOWN,
            warning=f"category for '{source}' is unknown; using the IOS CLI path",
        )
    return SourceCheck(
        SourceKind.UNKNOWN,
        warning=(
            f"source '{source}' was not found in the live topology; "
            "using the IOS CLI path"
        ),
    )


def non_ios_rejection(
    action: str,
    device: str,
    category: str,
    *,
    pc_hint: bool = False,
) -> str:
    """Build the tool-specific refusal sentence, without a ping VERDICT."""
    hint = " (for PC IP configuration use pt_configure_pc)" if pc_hint else ""
    return (
        f"✗ {action}: device '{device}' is not an IOS device (category '{category}'). "
        "The command was not sent because sending it to the IOS CLI can trigger the "
        "extension's skipBoot error and stop bridge polling until the dialog is closed; "
        "use a router or switch"
        f"{hint}."
    )
