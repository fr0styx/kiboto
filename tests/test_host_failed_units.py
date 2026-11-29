"""Unit tests for systemd failed units & boot error journal quick-view."""

from __future__ import annotations

import json

import pytest

from backend.services import host_failed_units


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

    errs = host_failed_units.parse_journal_errors(
        "-- Boot abc --\n2026-11-29T01:00:00Z nas kernel: I/O error\n\n", limit=5
    )
    assert errs == ["2026-11-29T01:00:00Z nas kernel: I/O error"]


def test_get_failed_units_here_handles_systemd_and_missing(monkeypatch: pytest.MonkeyPatch):
    def fake_run(cmd: list[str]) -> tuple[int, str, str]:
        if "systemctl" in cmd[0]:
            payload = json.dumps(
                [
                    {
                        "unit": "nfs-server.service",
                        "load": "loaded",
                        "active": "failed",
                        "sub": "failed",
                        "description": "NFS",
                    }
                ]
            )
            return 0, payload, ""
        return 0, "2026-11-29T01:00:00Z nas nfsd: export error\n", ""

    res = host_failed_units.get_failed_units_here(limit=10, do=fake_run)
    assert res["available"] is True
    assert res["failed_count"] == 1
    assert res["units"][0]["unit"] == "nfs-server.service"
    assert len(res["boot_errors"]) == 1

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
