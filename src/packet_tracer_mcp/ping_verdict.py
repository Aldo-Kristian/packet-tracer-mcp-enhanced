"""Classify Packet Tracer ping output without assuming success.

The classifier is intentionally strict: empty output, a waiting placeholder,
truncated output, and text without a recognizable ping statistic are all
``unknown``. Only a complete statistic or a complete run of echo characters can
produce ``ok``, ``partial``, or ``none``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_HOST_STATS_RE = re.compile(
    r"(?:packets?\s*:\s*)?sent\s*=\s*(\d+)\s*,\s*received\s*=\s*(\d+)"
    r"\s*,\s*lost\s*=\s*(\d+)(?:\s*\(\s*\d+(?:\.\d+)?\s*%\s*loss\s*\))?",
    re.IGNORECASE,
)
_IOS_STATS_RE = re.compile(
    r"success\s+rate\s+is\s*(\d+(?:\.\d+)?)\s+percent"
    r"(?:\s*\(\s*(\d+)\s*/\s*(\d+)\s*\))?",
    re.IGNORECASE,
)
_ECHO_RE = re.compile(r"(?m)^\s*([!.]+)\s*$")
_REPLY_RE = re.compile(r"(?im)^\s*reply\s+from\b")
_TIMEOUT_RE = re.compile(
    r"(?im)^\s*(?:request\s+timed\s+out|.*\btimed\s+out\b|.*\btimeout\b)"
)
_TRUNCATED_MARKERS = (
    "--more--",
    "[output dipotong",
    "output truncated",
    "truncated output",
    "[truncated",
)
_WAITING_MARKERS = (
    "waiting for ping response",
    "(waiting",
    "waiting for ping",
)


@dataclass(frozen=True)
class _Analysis:
    verdict: str
    reason: str = ""
    sent: int | None = None
    received: int | None = None
    lost: int | None = None
    loss_percent: float | None = None


def _unknown(reason: str) -> _Analysis:
    return _Analysis("unknown", reason)


def _truncated(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _TRUNCATED_MARKERS)


def _from_counts(sent: int, received: int, lost: int | None = None) -> _Analysis | None:
    if sent <= 0 or received < 0 or received > sent:
        return None
    computed_lost = sent - received
    if lost is not None and lost != computed_lost:
        return None
    if computed_lost == 0:
        verdict, reason = "ok", "all replies received"
    elif received == 0:
        verdict, reason = "none", "no replies received"
    else:
        verdict, reason = "partial", "packet loss"
    return _Analysis(
        verdict,
        reason,
        sent=sent,
        received=received,
        lost=computed_lost,
        loss_percent=round(computed_lost * 100.0 / sent, 1),
    )


def _analyze(output: str | None) -> _Analysis:
    text = (output or "").strip()
    if not text:
        return _unknown("no output")
    if _truncated(text):
        return _unknown("truncated output")

    host = _HOST_STATS_RE.search(text)
    if host:
        result = _from_counts(int(host.group(1)), int(host.group(2)), int(host.group(3)))
        return result if result is not None else _unknown("inconsistent ping statistics")

    ios = _IOS_STATS_RE.search(text)
    if ios:
        percent_text, got_text, sent_text = ios.groups()
        if got_text is not None and sent_text is not None:
            result = _from_counts(int(sent_text), int(got_text))
            return result if result is not None else _unknown("inconsistent ping statistics")
        percent = float(percent_text)
        if percent >= 100:
            verdict, reason = "ok", "all replies received"
        elif percent <= 0:
            verdict, reason = "none", "no replies received"
        else:
            verdict, reason = "partial", "packet loss"
        return _Analysis(verdict, reason, loss_percent=round(100.0 - percent, 1))

    echo_runs = [run for run in _ECHO_RE.findall(text) if run]
    if echo_runs:
        replies = sum(run.count("!") for run in echo_runs)
        misses = sum(run.count(".") for run in echo_runs)
        if replies + misses == 0:
            return _unknown("no echo results")
        if replies == 0:
            return _Analysis(
                "none",
                "no replies received",
                sent=misses,
                received=0,
                lost=misses,
                loss_percent=100.0,
            )
        return _Analysis(
            "ok" if misses == 0 else "partial",
            "all replies received" if misses == 0 else "packet loss",
            sent=replies + misses,
            received=replies,
            lost=misses,
            loss_percent=round(misses * 100.0 / (replies + misses), 1),
        )

    replies = len(_REPLY_RE.findall(text))
    timeouts = len(_TIMEOUT_RE.findall(text))
    if replies:
        return _Analysis(
            "ok" if timeouts == 0 else "partial",
            "all replies received" if timeouts == 0 else "packet loss",
            sent=replies + timeouts,
            received=replies,
            lost=timeouts,
            loss_percent=round(timeouts * 100.0 / (replies + timeouts), 1),
        )
    if timeouts:
        return _Analysis(
            "none",
            "timeout",
            sent=timeouts,
            received=0,
            lost=timeouts,
            loss_percent=100.0,
        )

    lowered = text.lower()
    if any(marker in lowered for marker in _WAITING_MARKERS):
        return _unknown("waiting message only")
    return _unknown("could not parse ping statistics")


def classify_ping(output: str | None) -> str:
    """Return ``ok``, ``partial``, ``none``, or ``unknown`` for ping output."""
    return _analyze(output).verdict


def format_ping_verdict(output: str | None) -> str:
    """Return the final, structured verdict line for a ping result."""
    analysis = _analyze(output)
    if analysis.verdict == "unknown":
        return f"VERDICT: unknown ({analysis.reason}; ping not confirmed)"
    if analysis.sent is not None and analysis.received is not None and analysis.lost is not None:
        details = (
            f"sent={analysis.sent}, received={analysis.received}, "
            f"loss={analysis.lost}, {analysis.loss_percent:g}% loss"
        )
    elif analysis.loss_percent is not None:
        details = (
            f"{100 - analysis.loss_percent:g}% success; "
            "sent/received/loss not reported"
        )
    else:
        details = "ping statistics incomplete"
    return f"VERDICT: {analysis.verdict} ({details})"
