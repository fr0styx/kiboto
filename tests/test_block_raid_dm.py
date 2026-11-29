"""Unit tests for Linux MDADM software RAID & Device-Mapper/LUKS inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.hardware import block_raid_dm


def test_parse_mdstat_and_collect_dm(tmp_path: Path):
    proc = tmp_path / "proc"
    sys_blk = tmp_path / "sys_block"
    proc.mkdir()
    (proc / "mdstat").write_text(
        "Personalities : [raid1] [raid5]\n"
        "md0 : active raid1 sda1[0] sdb1[1]\n"
        "      1048576 blocks super 1.2 [2/1] [U_]\n"
        "      [=====>...............]  recovery = 28.4% (298000/1048576)\n"
        "md1 : active raid5 sdc1[0] sdd1[1] sde1[2]\n"
        "      2097152 blocks super 1.2 [3/3] [UUU]\n"
        "unused devices: <none>\n",
        encoding="utf-8",
    )

    for dev, name, uuid in (
        ("dm-0", "crypt-data", "CRYPT-LUKS2-abc"),
        ("dm-1", "vg0-root", "LVM-xyz"),
        ("dm-2", "mpatha", "mpath-123"),
        ("dm-3", "other", "OTHER-1"),
    ):
        d = sys_blk / dev / "dm"
        d.mkdir(parents=True)
        (d / "name").write_text(name + "\n", encoding="utf-8")
        (d / "uuid").write_text(uuid + "\n", encoding="utf-8")
    (sys_blk / "dm-4" / "dm").mkdir(parents=True)  # empty
    (sys_blk / "sda").mkdir(parents=True)  # ignored

    res = block_raid_dm.collect(proc_root=str(proc), sys_block=str(sys_blk))
    assert res["available"] is True
    assert res["degraded_count"] == 1
    assert res["md_arrays"][0]["array"] == "md0"
    assert res["md_arrays"][0]["degraded"] is True
    assert res["md_arrays"][0]["sync_action"] == "recovery"
    assert res["md_arrays"][0]["sync_pct"] == "28.4%"
    assert res["md_arrays"][1]["degraded"] is False
    kinds = {v["device"]: v["kind"] for v in res["dm_volumes"]}
    assert kinds == {"dm-0": "luks", "dm-1": "lvm", "dm-2": "multipath", "dm-3": "dm"}

    assert block_raid_dm.collect(proc_root=str(tmp_path / "p"), sys_block=str(tmp_path / "s"))["available"] is False
    assert block_raid_dm._read_text(str(proc), "../escape") == ""


def test_api_storage_disks_raid_dm_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        block_raid_dm,
        "collect",
        lambda: {
            "available": True,
            "degraded_count": 0,
            "md_arrays": [
                {
                    "array": "md0",
                    "state": "active",
                    "level": "raid1",
                    "members": ["sda1", "sdb1"],
                    "active_devices": 2,
                    "raid_devices": 2,
                    "health_map": "UU",
                    "degraded": False,
                    "sync_action": "",
                    "sync_pct": "",
                }
            ],
            "dm_volumes": [{"device": "dm-0", "name": "crypt-root", "kind": "luks"}],
        },
    )
    r = client.get("/api/storage/disks/raid-dm", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["md_arrays"][0]["array"] == "md0"
    assert body["dm_volumes"][0]["kind"] == "luks"
