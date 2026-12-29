"""Unit tests for systemd failed units & boot error journal quick-view."""

from __future__ import annotations

import json

import pytest

from backend.services import helper_accounts, host_door, host_failed_units, host_logins, journal_log
from tests.test_actlog_change_record import _signed_in
from tests.test_oslogs1_log import NOW, SUDO, Journal, S, entry

LATER = NOW - 5 * S
AUDIT_RECORD = f"audit: type=1123 audit(1767000000.1:7): pid=9 msg='{SUDO}'"
EXPORTFS = {"_TRANSPORT": "stdout", "SYSLOG_IDENTIFIER": "exportfs"}


class Failed(Journal):
    """The machine as `systemctl --failed` and journalctl show it; every line, whatever was asked for."""

    said = "zebra"  # each unit's description

    def __init__(self, *entries, **how):
        super().__init__(*entries, all_of_it=True, **how)

    def __call__(self, cmd):
        if cmd[:2] == ["systemctl", "--failed"]:
            self.asked.append(cmd)
            return 0, json.dumps([{"unit": u, "active": "failed", "description": self.said} for u in self.failed]), ""
        return super().__call__(cmd)


def test_parsers_handle_valid_and_malformed_inputs():
    raw = json.dumps(
        [
            {
                "unit": "smbd.service",
                "load": "loaded",
                "active": "failed",
                "sub": "failed",
                "description": "Samba SMB Daemon",
            },
            {"unit": ""},
            "not-a-dict",
        ]
    )
    units = host_failed_units.parse_failed_units_json(raw)
    assert len(units) == 1
    assert units[0]["unit"] == "smbd.service"
    assert host_failed_units.parse_failed_units_json("not-json") == []
    assert host_failed_units.parse_failed_units_json("{}") == []


def test_get_failed_units_here_handles_systemd_and_missing(monkeypatch: pytest.MonkeyPatch):
    journal = Failed(entry(LATER, "export error", unit="nfs-server.service", priority=3, **EXPORTFS))
    journal.failed = ("nfs-server.service",)
    res = host_failed_units.get_failed_units_here(limit=10, do=journal)
    assert res["available"] is True
    assert res["failed_count"] == 1
    assert res["units"][0]["unit"] == "nfs-server.service"
    assert len(res["boot_errors"]) == 1 and res["boot_errors"][0].endswith(" nfs-server: export error")

    # Non-systemd container fallback
    res_no_sd = host_failed_units.get_failed_units_here(
        do=lambda _cmd: (1, "", "System has not been booted with systemd as init system")
    )
    assert res_no_sd["available"] is False

    # OSError fallback
    def boom(_cmd: list[str]) -> tuple[int, str, str]:
        raise OSError("missing")

    assert host_failed_units.get_failed_units_here(do=boom)["available"] is False

    monkeypatch.setattr(host_failed_units.shutil, "which", lambda _n: None)
    assert host_failed_units.get_failed_units_here()["available"] is False


def test_api_machine_failed_units_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_failed_units,
        "collect",
        lambda limit=40, with_log=False: {
            "available": True,
            "failed_count": 1,
            "units": [
                {"unit": "smbd.service", "load": "loaded", "active": "failed", "sub": "failed", "description": "Samba"}
            ],
            "boot_errors": ["2026-11-29T01:00:00Z nas smbd: failed"],
        },
    )
    r = client.get("/api/system/machine/failed-units?limit=20", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["failed_count"] == 1
    assert body["units"][0]["unit"] == "smbd.service"


def test_the_errors_keep_to_what_services_and_logs_may_show():
    kernel = {"unit": None, "_TRANSPORT": "kernel", "priority": 3}
    journal = Failed(
        entry(LATER, "disk is full", priority=3),
        entry(LATER - S, "I/O error, dev sda, sector 5", SYSLOG_FACILITY="0", **kernel),
        entry(LATER - 2 * S, "I/O error, dev sda, sector 77", SYSLOG_FACILITY="0", **kernel),
        entry(LATER - 3 * S, "cups can't start", unit="cups.service", priority=3),
        entry(LATER - 4 * S, "only a warning", priority=4),
        entry(LATER - 5 * S, "zebra written by a program", SYSLOG_FACILITY="3", **kernel),
        entry(LATER - 6 * S, AUDIT_RECORD, SYSLOG_FACILITY="0", **kernel),
        entry(LATER - 7 * S, "sam : COMMAND=/bin/zebra", unit="session-3.scope", priority=1, _COMM="sudo"),
        entry(LATER - 8 * S, "zebra from a program that runs", unit="other.service", priority=3),
        entry(LATER - 9 * S, "zebra typed", unit="run-p1-i2.service", priority=3),
        failed=("cups.service", "run-p1-i2.service"),
    )
    lines = host_failed_units.get_failed_units_here(do=journal)["boot_errors"]
    assert [line.split(" ", 1)[1] for line in lines] == [
        "cups.service: cups can't start",
        "kernel: I/O error, dev sda, sector 5 (\u00d72)",
        "smbd: disk is full",
    ]
    asked = [cmd for cmd in journal.asked if cmd[0] == "journalctl"]
    assert asked and all("--boot" in cmd and "PRIORITY=3" in cmd and "PRIORITY=4" not in cmd for cmd in asked)


def test_a_unit_that_runs_what_people_typed_is_named_without_its_description():
    names = ("cups.service", "run-p1-i2.service", "cron.service", "backup.service", "kiboto.service")
    units = host_failed_units.get_failed_units_here(do=Failed(failed=names, transient=("backup.service",)))["units"]
    assert {u["unit"]: u["description"] for u in units} == {
        **dict.fromkeys(names, ""),
        "cups.service": "zebra",
        "kiboto.service": "zebra",
    }


def test_a_secret_in_a_description_is_hidden_also_where_it_is_cut():
    journal = Failed(failed=("cups.service",))
    journal.said = "x" * 180 + ' "password": "Hunter2 is-long ' + "y" * 200 + '"'
    said = host_failed_units.get_failed_units_here(do=journal)["units"][0]["description"]
    assert "Hunter2" not in said and len(said) <= 200


def test_a_log_that_can_not_be_read_leaves_the_units(monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("The log could not be read.")

    monkeypatch.setattr(journal_log, "read_here", broken)
    got = host_failed_units.get_failed_units_here(do=Failed(failed=("cups.service",)))
    assert got["failed_count"] == 1 and got["boot_errors"] == []


def _people(client, auth_headers):
    """The administrator, an ordinary person, a helper and an API token with every right."""
    from backend.users_db import create_scoped_api_token, create_user_session, get_user_by_username

    raw, _meta = create_scoped_api_token(get_user_by_username("admin")["id"], "a script", scopes=["*"])
    made = helper_accounts.add("Den Fixer", "24h", made_by="admin")["helper"]
    helper = create_user_session(made["id"], made["username"], ip="192.0.2.10", user_agent="Firefox/133.0")
    client.cookies.clear()
    return {
        "admin": auth_headers,
        "person": _signed_in(client, "sam")[1],
        "helper": {"Authorization": f"Bearer {helper}"},
        "token": {"Authorization": f"Bearer {raw}"},
    }


def test_the_errors_and_descriptions_are_only_for_an_administrator_who_is_signed_in(client, auth_headers, monkeypatch):
    journal = Failed(entry(LATER, "Invalid user zebra", priority=3), failed=("cups.service",))
    real, looked = host_failed_units.get_failed_units_here, []
    monkeypatch.setattr(host_failed_units, "get_failed_units_here", lambda limit, **k: real(limit, do=journal, **k))
    monkeypatch.setattr(
        host_failed_units.door, "via", lambda op, _here, limit: looked.append(op) or real(limit, do=journal)
    )
    for who, headers in _people(client, auth_headers).items():
        r = client.get("/api/system/machine/failed-units", headers=headers)
        assert r.status_code == 200, who
        said = r.json()
        assert said["failed_count"] == 1 and said["units"][0]["unit"] == "cups.service"
        assert said["errors_shown"] is (who == "admin") and ("zebra" in r.text) is (who == "admin"), who
    assert looked == ["machine.failed_units"]  # the root service is not even asked for the others


def test_who_signed_in_is_only_for_an_administrator_who_is_signed_in(client, auth_headers, monkeypatch):
    seen = {"available": True, "active_sessions": [], "recent_events": []}
    monkeypatch.setattr(host_logins, "get_logins", lambda limit=40: seen)
    got = {
        who: client.get("/api/system/machine/logins", headers=headers).status_code
        for who, headers in _people(client, auth_headers).items()
    }
    assert got == {"admin": 200, "person": 403, "helper": 403, "token": 403}


def test_a_second_look_waits_a_moment_and_then_says_that_it_is_busy(client, auth_headers, monkeypatch):
    monkeypatch.setattr(host_failed_units, "WAIT", 0.01)
    with host_failed_units._ONE:
        r = client.get("/api/system/machine/failed-units", headers=auth_headers)
    assert r.status_code == 429 and r.json()["error"] == "log_busy"
    monkeypatch.setattr(host_failed_units.door, "via", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("/zebra")))
    r = client.get("/api/system/machine/failed-units", headers=auth_headers)
    assert r.status_code == 500 and "zebra" not in r.text
    assert host_failed_units._ONE.acquire(blocking=False)  # given back after a fault
    host_failed_units._ONE.release()


def test_the_root_services_question_for_the_log_got_no_new_arguments():
    assert set(host_door.OPERATIONS["machine.log_read"].args) == {"service", "level", "since", "before", "skip", "find"}
    assert set(host_door.OPERATIONS["machine.failed_units"].args) == {"limit"}
