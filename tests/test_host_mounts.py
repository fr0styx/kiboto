"""Unit tests for mounted filesystems & inode capacity inspector."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import host_mounts

SAMPLE_MOUNTS = r"""/dev/sda1 / ext4 rw,relatime 0 0
/dev/sdb1 /mnt/data\040pool xfs ro,noatime 0 0
tmpfs /run tmpfs rw,nosuid 0 0
192.168.1.5:/export /mnt/remote nfs4 rw 0 0
proc /proc proc rw 0 0
/dev/sda1 / ext4 rw,relatime 0 0
"""


def test_parse_proc_mounts_filters_remote_and_deduplicates():
    rows = host_mounts.parse_proc_mounts(SAMPLE_MOUNTS)
    assert len(rows) == 3
    assert [r["mountpoint"] for r in rows] == ["/", "/mnt/data pool", "/run"]
    assert rows[1]["read_only"] is True
    assert rows[0]["read_only"] is False


def test_collect_flags_ro_and_inode_exhaustion(tmp_path: Path):
    mp_file = tmp_path / "mounts"
    mp_file.write_text(SAMPLE_MOUNTS, encoding="utf-8")

    def fake_stat(path: str):
        if path == "/":
            return SimpleNamespace(f_frsize=4096, f_blocks=1000, f_bfree=500, f_bavail=450, f_files=1000, f_ffree=20)
        if path == "/mnt/data pool":
            return SimpleNamespace(f_frsize=4096, f_blocks=1000, f_bfree=800, f_bavail=800, f_files=0, f_ffree=0)
        return SimpleNamespace(f_frsize=4096, f_blocks=100, f_bfree=90, f_bavail=90, f_files=500, f_ffree=490)

    res = host_mounts.collect(mounts_path=str(mp_file), statvfs_fn=fake_stat)
    assert res["available"] is True
    assert res["mount_count"] == 3
    assert res["attention_count"] == 2
    assert res["mounts"][0]["mountpoint"] == "/"
    assert res["mounts"][0]["status"] == "critical"
    assert res["mounts"][0]["inode_pct"] == 98.0
    assert res["mounts"][1]["mountpoint"] == "/mnt/data pool"
    assert res["mounts"][1]["status"] == "attention"
    assert res["mounts"][2]["status"] == "ok"


def test_collect_handles_missing_and_stat_error(tmp_path: Path):
    assert host_mounts.collect(mounts_path=str(tmp_path / "missing"))["available"] is False

    mp_file = tmp_path / "mounts"
    mp_file.write_text("/dev/sda1 / ext4 rw 0 0\n", encoding="utf-8")

    def fail_stat(_p: str):
        raise OSError("permission denied")

    res = host_mounts.collect(mounts_path=str(mp_file), statvfs_fn=fail_stat)
    assert res["available"] is True
    assert res["mount_count"] == 0


def test_api_machine_mounts_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_mounts,
        "collect",
        lambda: {
            "available": True,
            "mount_count": 1,
            "attention_count": 0,
            "mounts": [
                {
                    "device": "/dev/vda1",
                    "mountpoint": "/",
                    "fstype": "ext4",
                    "read_only": False,
                    "options": "rw,relatime",
                    "total_bytes": 20_000_000_000,
                    "used_bytes": 5_000_000_000,
                    "avail_bytes": 14_000_000_000,
                    "space_pct": 25.0,
                    "inodes_total": 1_000_000,
                    "inodes_used": 100_000,
                    "inode_pct": 10.0,
                    "status": "ok",
                    "hint": "",
                }
            ],
        },
    )
    r = client.get("/api/system/machine/mounts", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["mount_count"] == 1
    assert body["mounts"][0]["inode_pct"] == 10.0
