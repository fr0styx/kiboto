"""Unit tests for Linux inotify file watchers & kernel AIO limits auditor."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend.services import host_inotify


def test_collect_reads_inotify_limits_and_consumers(tmp_path: Path):
    (tmp_path / "sys" / "fs" / "inotify").mkdir(parents=True)
    (tmp_path / "sys" / "fs" / "inotify" / "max_user_watches").write_text("8192\n", encoding="utf-8")
    (tmp_path / "sys" / "fs" / "inotify" / "max_user_instances").write_text("512\n", encoding="utf-8")
    (tmp_path / "sys" / "fs" / "inotify" / "max_queued_events").write_text("16384\n", encoding="utf-8")
    (tmp_path / "sys" / "fs" / "aio-nr").write_text("128\n", encoding="utf-8")
    (tmp_path / "sys" / "fs" / "aio-max-nr").write_text("65536\n", encoding="utf-8")

    # Process with 1 inotify fd holding 3 watches + 1 regular fd
    p1 = tmp_path / "200"
    (p1 / "fd").mkdir(parents=True)
    (p1 / "fdinfo").mkdir(parents=True)
    (p1 / "comm").write_text("syncthing\n", encoding="utf-8")
    os.symlink("anon_inode:inotify", p1 / "fd" / "5")
    os.symlink("/dev/null", p1 / "fd" / "6")
    (p1 / "fd" / "7").write_text("not-a-link", encoding="utf-8")
    (p1 / "fdinfo" / "5").write_text(
        "pos: 0\ninotify wd:1 ino:10\ninotify wd:2 ino:20\ninotify wd:3 ino:30\n", encoding="utf-8"
    )
    (tmp_path / "201").mkdir()  # missing fd dir

    res = host_inotify.collect(str(tmp_path), limit=10)
    assert res["available"] is True
    assert res["active_instances"] == 1
    assert res["active_watches"] == 3
    assert res["consumers"][0] == {"pid": 200, "name": "syncthing", "instances": 1, "watches": 3}
    assert res["status"] == "attention"
    assert "524288" in res["hint"]

    # High watch usage >= 80%
    (tmp_path / "sys" / "fs" / "inotify" / "max_user_watches").write_text("3\n", encoding="utf-8")
    res_hi = host_inotify.collect(str(tmp_path))
    assert res_hi["watch_usage_pct"] == 100.0
    assert "100.0%" in res_hi["hint"]

    assert host_inotify.collect(str(tmp_path / "missing"))["available"] is False
    assert host_inotify._scan_inotify_consumers(str(tmp_path / "missing")) == (0, 0, [])
    assert host_inotify._read_text(str(tmp_path), "../escape") == ""


def test_api_machine_inotify_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_inotify,
        "collect",
        lambda _root, limit: {
            "available": True,
            "max_user_watches": 524288,
            "max_user_instances": 1024,
            "max_queued_events": 16384,
            "aio_nr": 64,
            "aio_max_nr": 65536,
            "active_instances": 4,
            "active_watches": 1200,
            "watch_usage_pct": 0.23,
            "status": "ok",
            "hint": "",
            "consumers": [{"pid": 200, "name": "immich", "instances": 2, "watches": 800}],
        },
    )
    r = client.get("/api/system/machine/inotify?limit=10", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["max_user_watches"] == 524288
    assert body["consumers"][0]["name"] == "immich"
