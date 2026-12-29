"""Unit tests for systemd failed units & boot error journal quick-view."""

from __future__ import annotations

import json

import pytest

from backend.services import host_door, host_failed_units, journal_log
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
        lambda limit=40: {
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


def test_the_root_services_question_for_the_log_got_no_new_arguments():
    assert set(host_door.OPERATIONS["machine.log_read"].args) == {"service", "level", "since", "before", "skip", "find"}
    assert set(host_door.OPERATIONS["machine.failed_units"].args) == {"limit"}
