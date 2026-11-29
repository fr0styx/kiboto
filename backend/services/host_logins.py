"""Active host login sessions (`who`) and recent SSH authentication audit (`journalctl`).

Read-only, on-demand security audit for Kiboto OS and systemd Linux hosts (routed through
the host door on Kiboto OS, ADR 0006). Surfaces currently logged-in TTY/SSH sessions and
recent accepted or failed SSH authentication attempts without requiring wtmp/last.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from typing import Any

from backend import door, machine_key

Run = Callable[[list[str]], tuple[int, str, str]]

_WHO_RE = re.compile(r"^(\S+)\s+(\S+)\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?)\s*(?:\(([^)]+)\))?")
_SSH_ACCEPTED_RE = re.compile(
    r"^(\S+)\s+\S+\s+\S+:\s+Accepted\s+(\S+)\s+for\s+(\S+)\s+from\s+(\S+)(?:\s+port\s+(\d+))?"
)
_SSH_FAILED_RE = re.compile(
    r"^(\S+)\s+\S+\s+\S+:\s+Failed\s+(\S+)\s+for\s+(?:invalid user\s+)?(\S+)\s+from\s+(\S+)(?:\s+port\s+(\d+))?"
)
_SSH_INVALID_RE = re.compile(r"^(\S+)\s+\S+\s+\S+:\s+Invalid user\s+(\S+)\s+from\s+(\S+)(?:\s+port\s+(\d+))?")


def parse_who_output(raw: str) -> list[dict[str, str]]:
    """Parses `who` lines into active session records."""
    sessions: list[dict[str, str]] = []
    for line in (raw or "").splitlines():
        m = _WHO_RE.match(line.strip())
        if not m:
            continue
        sessions.append(
            {
                "user": m.group(1),
                "terminal": m.group(2),
                "since": m.group(3),
                "source": (m.group(4) or "local").strip(),
            }
        )
    return sessions


def parse_ssh_journal(raw: str, limit: int = 40) -> tuple[list[dict[str, str]], int]:
    """Parses `journalctl -u ssh.service -o short-iso` into recent SSH auth events newest-first."""
    cap = max(1, min(100, int(limit)))
    events: list[dict[str, str]] = []
    failed_count = 0

    for raw_line in (raw or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_ok = _SSH_ACCEPTED_RE.match(line)
        if m_ok:
            events.append(
                {
                    "timestamp": m_ok.group(1),
                    "outcome": "accepted",
                    "method": m_ok.group(2),
                    "user": m_ok.group(3),
                    "source": m_ok.group(4),
                }
            )
            continue
        m_fail = _SSH_FAILED_RE.match(line)
        if m_fail:
            failed_count += 1
            events.append(
                {
                    "timestamp": m_fail.group(1),
                    "outcome": "failed",
                    "method": m_fail.group(2),
                    "user": m_fail.group(3),
                    "source": m_fail.group(4),
                }
            )
            continue
        m_inv = _SSH_INVALID_RE.match(line)
        if m_inv:
            failed_count += 1
            events.append(
                {
                    "timestamp": m_inv.group(1),
                    "outcome": "invalid_user",
                    "method": "ssh",
                    "user": m_inv.group(2),
                    "source": m_inv.group(3),
                }
            )

    events.reverse()
    return events[:cap], failed_count


def get_logins_here(limit: int = 40, do: Run | None = None) -> dict[str, Any]:
    """Collects active host login sessions (`who`) and recent SSH auth events (`journalctl`)."""
    cap = max(1, min(100, int(limit)))
    runner = do or machine_key.run

    has_who = do is not None or shutil.which("who") is not None
    has_journal = do is not None or shutil.which("journalctl") is not None
    if not has_who and not has_journal:
        return {
            "available": False,
            "active_count": 0,
            "recent_count": 0,
            "failed_count": 0,
            "active_sessions": [],
            "recent_events": [],
        }

    active_sessions: list[dict[str, str]] = []
    if has_who:
        c_w, w_out, _ = runner(["who"])
        if c_w == 0:
            active_sessions = parse_who_output(w_out)

    recent_events: list[dict[str, str]] = []
    failed_count = 0
    if has_journal:
        c_j, j_out, _ = runner(
            [
                "journalctl",
                "-u",
                "ssh.service",
                "-u",
                "sshd.service",
                "-n",
                "120",
                "--no-pager",
                "-o",
                "short-iso",
            ]
        )
        if c_j == 0:
            recent_events, failed_count = parse_ssh_journal(j_out, limit=cap)

    return {
        "available": True,
        "active_count": len(active_sessions),
        "recent_count": len(recent_events),
        "failed_count": failed_count,
        "active_sessions": active_sessions,
        "recent_events": recent_events,
    }


def get_logins(limit: int = 40) -> dict[str, Any]:
    cap = max(1, min(100, int(limit)))
    return door.via("machine.logins", get_logins_here, limit=cap)
