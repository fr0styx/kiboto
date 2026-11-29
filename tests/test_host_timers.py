"""Unit tests for systemd timers & scheduled host maintenance inspector."""

from __future__ import annotations

import json

import pytest

from backend.services import host_timers

SAMPLE_JSON = json.dumps(
    [
        {
            "next": 1795958500459433,
            "left": 1000,
            "last": 1795903534328842,
            "passed": 1000,
            "unit": "apt-daily.timer",
            "activates": "apt-daily.service",
        },
        {
            "next": 1795936257466531,
            "left": 500,
            "last": 1795776454002000,
            "passed": 0,
            "unit": "e2scrub_all.timer",
            "activates": "e2scrub_all.service",
        },
        {
            "next": None,
            "left": None,
            "last": None,
            "passed": None,
            "unit": "kiboto-nightly.timer",
            "activates": "kiboto-nightly.service",
        },
    ]
)


def test_parse_timers_json_sorts_and_categorizes():
    rows = host_timers.parse_timers_json(SAMPLE_JSON)
    assert len(rows) == 3
    assert [r["unit"] for r in rows] == ["e2scrub_all.timer", "apt-daily.timer", "kiboto-nightly.timer"]
    assert rows[0]["category"] == "storage"
    assert rows[0]["scheduled"] is True
    assert rows[0]["next_iso"].endswith("Z")
    assert rows[1]["category"] == "updates"
    assert rows[2]["category"] == "kiboto"
    assert rows[2]["scheduled"] is False
    assert rows[2]["next_iso"] == ""


def test_parse_timers_json_handles_invalid():
    assert host_timers.parse_timers_json("") == []
    assert host_timers.parse_timers_json("not json") == []
    assert host_timers.parse_timers_json("{}") == []


def test_list_timers_here_ok_and_unavailable():
    res = host_timers.list_timers_here(do=lambda _cmd: (0, SAMPLE_JSON, ""))
    assert res["available"] is True
    assert res["total_count"] == 3
    assert res["scheduled_count"] == 2

    res_fail = host_timers.list_timers_here(do=lambda _cmd: (1, "", "System has not been booted with systemd"))
    assert res_fail["available"] is False
    assert res_fail["timers"] == []


def test_api_machine_timers_ok_and_500(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_timers,
        "list_timers",
        lambda: {
            "available": True,
            "total_count": 1,
            "scheduled_count": 1,
            "timers": [
                {
                    "unit": "fstrim.timer",
                    "activates": "fstrim.service",
                    "category": "storage",
                    "scheduled": True,
                    "next_epoch": 1796000000,
                    "next_iso": "2026-11-30T00:00:00Z",
                    "last_epoch": 1795400000,
                    "last_iso": "2026-11-23T00:00:00Z",
                }
            ],
        },
    )
    r = client.get("/api/system/machine/timers", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["scheduled_count"] == 1
    assert body["timers"][0]["unit"] == "fstrim.timer"

    monkeypatch.setattr(host_timers, "list_timers", lambda: (_ for _ in ()).throw(RuntimeError("dbus secret")))
    r500 = client.get("/api/system/machine/timers", headers=auth_headers)
    assert r500.status_code == 500
    assert "dbus secret" not in r500.text


def test_parse_timers_edge_cases_and_wrappers(monkeypatch: pytest.MonkeyPatch):
    rows = host_timers.parse_timers_json(
        json.dumps(
            ["bad", {"unit": ""}, {"unit": "logrotate.timer", "activates": "logrotate.service", "next": 500, "last": 0}]
        )
    )
    assert len(rows) == 1
    assert rows[0]["category"] == "system"
    assert rows[0]["scheduled"] is False

    monkeypatch.setattr(host_timers.shutil, "which", lambda _name: None)
    assert host_timers.list_timers_here()["available"] is False

    called = {}
    monkeypatch.setattr(
        host_timers.door,
        "via",
        lambda op, fn, **kw: (
            called.update(op=op),
            {"available": True, "total_count": 0, "scheduled_count": 0, "timers": []},
        )[1],
    )
    assert host_timers.list_timers()["available"] is True
    assert called["op"] == "machine.timers"
