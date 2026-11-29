"""Unit tests for system cron & periodic jobs auditor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_cron

SAMPLE_CRONTAB = """# System crontab
SHELL=/bin/sh
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
17 * * * * root cd / && run-parts --report /etc/cron.hourly
@reboot root /usr/local/bin/boot-check.sh
"""


def test_parse_crontab_text():
    jobs = host_cron.parse_crontab_text(SAMPLE_CRONTAB, "/etc/crontab")
    assert len(jobs) == 2
    assert jobs[0]["schedule"] == "17 * * * *"
    assert jobs[0]["user"] == "root"
    assert jobs[1]["schedule"] == "@reboot"
    assert jobs[1]["command"] == "/usr/local/bin/boot-check.sh"


def test_collect_reads_crontab_cron_d_and_periodic_dirs(tmp_path: Path):
    (tmp_path / "crontab").write_text(SAMPLE_CRONTAB, encoding="utf-8")
    cron_d = tmp_path / "cron.d"
    cron_d.mkdir()
    (cron_d / "zfsutils").write_text("24 0 * * 0 root /usr/lib/zfs-linux/scrub\n", encoding="utf-8")
    (cron_d / ".placeholder").write_text("", encoding="utf-8")

    daily = tmp_path / "cron.daily"
    daily.mkdir()
    (daily / "logrotate").write_text("#!/bin/sh\n", encoding="utf-8")
    (daily / ".placeholder").write_text("", encoding="utf-8")

    res = host_cron.collect(str(tmp_path))
    assert res["available"] is True
    assert res["crontab_count"] == 3
    assert res["periodic_count"] == 1
    assert res["total_count"] == 4
    assert any(j["kind"] == "daily" and "logrotate" in j["command"] for j in res["jobs"])


def test_collect_missing_etc(tmp_path: Path):
    res = host_cron.collect(str(tmp_path / "missing"))
    assert res["available"] is False
    assert res["jobs"] == []


def test_api_machine_cron_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_cron,
        "collect",
        lambda: {
            "available": True,
            "total_count": 1,
            "crontab_count": 1,
            "periodic_count": 0,
            "jobs": [
                {
                    "schedule": "0 3 * * *",
                    "user": "root",
                    "command": "/usr/local/bin/nightly.sh",
                    "source": "/etc/cron.d/nightly",
                    "kind": "crontab",
                }
            ],
        },
    )
    r = client.get("/api/system/machine/cron", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total_count"] == 1
    assert body["jobs"][0]["schedule"] == "0 3 * * *"
