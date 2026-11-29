"""Unit tests for active host login sessions & SSH authentication audit."""

from __future__ import annotations

import pytest

from backend.services import host_logins

SAMPLE_WHO = """root     sshd         2026-11-29 00:24 (192.168.1.20)
admin    tty1         2026-11-28 21:00
"""

SAMPLE_JOURNAL = """2026-11-29T00:21:01-04:00 nas sshd-session[43767]: Accepted publickey for root from 192.168.1.20 port 57024 ssh2
2026-11-29T00:22:05-04:00 nas sshd-session[43801]: Failed password for invalid user test from 192.168.1.99 port 51234 ssh2
2026-11-29T00:23:10-04:00 nas sshd-session[43812]: Invalid user scanner from 192.168.1.99 port 51235
2026-11-29T00:24:32-04:00 nas sshd-session[44036]: Accepted password for admin from 192.168.1.25 port 38132 ssh2
"""


def test_parse_who_and_ssh_journal():
    sessions = host_logins.parse_who_output(SAMPLE_WHO)
    assert len(sessions) == 2
    assert sessions[0] == {"user": "root", "terminal": "sshd", "since": "2026-11-29 00:24", "source": "192.168.1.20"}
    assert sessions[1]["source"] == "local"

    events, failed = host_logins.parse_ssh_journal(SAMPLE_JOURNAL, limit=10)
    assert len(events) == 4
    assert failed == 2
    assert events[0]["outcome"] == "accepted"
    assert events[0]["user"] == "admin"
    assert events[1]["outcome"] == "invalid_user"
    assert events[2]["outcome"] == "failed"


def test_get_logins_here():
    def fake_run(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[0] == "who":
            return 0, SAMPLE_WHO, ""
        return 0, SAMPLE_JOURNAL, ""

    res = host_logins.get_logins_here(limit=20, do=fake_run)
    assert res["available"] is True
    assert res["active_count"] == 2
    assert res["recent_count"] == 4
    assert res["failed_count"] == 2


def test_api_machine_logins_ok_and_500(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_logins,
        "get_logins",
        lambda limit=40: {
            "available": True,
            "active_count": 1,
            "recent_count": 1,
            "failed_count": 0,
            "active_sessions": [
                {"user": "root", "terminal": "sshd", "since": "2026-11-29 00:24", "source": "192.168.1.20"}
            ],
            "recent_events": [
                {
                    "timestamp": "2026-11-29T00:24:32Z",
                    "outcome": "accepted",
                    "method": "publickey",
                    "user": "root",
                    "source": "192.168.1.20",
                }
            ],
        },
    )
    r = client.get("/api/system/machine/logins?limit=25", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["active_count"] == 1
    assert body["recent_events"][0]["outcome"] == "accepted"

    monkeypatch.setattr(host_logins, "get_logins", lambda limit=40: (_ for _ in ()).throw(RuntimeError("journal err")))
    r500 = client.get("/api/system/machine/logins", headers=auth_headers)
    assert r500.status_code == 500
    assert "journal err" not in r500.text
