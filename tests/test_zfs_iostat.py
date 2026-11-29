"""Unit tests for OpenZFS per-vdev & per-drive live I/O statistics."""

from __future__ import annotations

import pytest

from backend.hardware.pal import zfs_iostat

SAMPLE_IOSTAT = """tank\t113229824\t7939833856\t10\t20\t40960\t81920
mirror-0\t113229824\t7939833856\t10\t20\t40960\t81920
virtio-DISK1\t0\t0\t5\t10\t20480\t40960
virtio-DISK2\t0\t0\t5\t10\t20480\t40960
cache\t-\t-\t-\t-\t-\t-
nvme0n1\t1048576\t9999999\t2\t1\t8192\t4096
tank\t113229824\t7939833856\t120\t45\t5242880\t1048576
mirror-0\t113229824\t7939833856\t120\t45\t5242880\t1048576
virtio-DISK1\t0\t0\t60\t23\t2621440\t524288
virtio-DISK2\t0\t0\t60\t22\t2621440\t524288
cache\t-\t-\t-\t-\t-\t-
nvme0n1\t1048576\t9999999\t8\t0\t65536\t0
"""


def test_parse_zpool_iostat_merges_live_and_avg():
    rows = zfs_iostat.parse_zpool_iostat(SAMPLE_IOSTAT, "tank")
    assert len(rows) == 6
    by_name = {r["name"]: r for r in rows}
    assert by_name["tank"]["kind"] == "pool"
    assert by_name["tank"]["read_iops"] == 120
    assert by_name["tank"]["read_bytes_per_sec"] == 5242880
    assert by_name["tank"]["avg_read_bytes_per_sec"] == 40960
    assert by_name["mirror-0"]["kind"] == "vdev"
    assert by_name["virtio-DISK1"]["kind"] == "device"
    assert by_name["cache"]["kind"] == "cache"
    assert by_name["nvme0n1"]["kind"] == "cache"
    assert by_name["nvme0n1"]["read_bytes_per_sec"] == 65536


def test_get_iostat_here_success_and_errors():
    def ok_run(cmd: list[str]) -> tuple[int, str, str]:
        assert cmd == ["zpool", "iostat", "-vHp", "tank", "1", "2"]
        return 0, SAMPLE_IOSTAT, ""

    res = zfs_iostat.get_iostat_here("tank", do=ok_run)
    assert res["pool_id"] == "tank"
    assert res["sample_seconds"] == 1
    assert res["vdev_count"] == 6

    with pytest.raises(LookupError):
        zfs_iostat.get_iostat_here("missing", do=lambda _c: (1, "", "cannot open 'missing': no such pool"))

    with pytest.raises(RuntimeError):
        zfs_iostat.get_iostat_here("tank", do=lambda _c: (1, "", "zpool busy"))

    with pytest.raises(ValueError):
        zfs_iostat.get_iostat_here("../bad", do=ok_run)


def test_api_zfs_iostat_ok_404_400_500(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        zfs_iostat,
        "get_iostat",
        lambda pid: {
            "pool_id": pid,
            "sample_seconds": 1,
            "vdev_count": 1,
            "vdevs": [
                {
                    "name": pid,
                    "kind": "pool",
                    "alloc_bytes": 1000,
                    "free_bytes": 9000,
                    "read_iops": 50,
                    "write_iops": 10,
                    "read_bytes_per_sec": 1048576,
                    "write_bytes_per_sec": 262144,
                    "avg_read_bytes_per_sec": 4096,
                    "avg_write_bytes_per_sec": 2048,
                }
            ],
        },
    )
    r = client.get("/api/storage/pools/tank/zfs-iostat", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["pool_id"] == "tank"
    assert body["vdevs"][0]["read_iops"] == 50

    monkeypatch.setattr(zfs_iostat, "get_iostat", lambda _p: (_ for _ in ()).throw(LookupError("no such pool")))
    assert client.get("/api/storage/pools/tank/zfs-iostat", headers=auth_headers).status_code == 404

    monkeypatch.setattr(zfs_iostat, "get_iostat", lambda _p: (_ for _ in ()).throw(ValueError("bad pool")))
    assert client.get("/api/storage/pools/tank/zfs-iostat", headers=auth_headers).status_code == 400

    monkeypatch.setattr(zfs_iostat, "get_iostat", lambda _p: (_ for _ in ()).throw(RuntimeError("internal err")))
    r500 = client.get("/api/storage/pools/tank/zfs-iostat", headers=auth_headers)
    assert r500.status_code == 500
    assert "internal err" not in r500.text


def test_parse_zpool_iostat_edge_cases_and_wrapper(monkeypatch: pytest.MonkeyPatch):
    assert zfs_iostat.parse_zpool_iostat("", "tank") == []
    assert zfs_iostat._parse_int("notanumber") == 0
    assert zfs_iostat._classify_row("cache", "tank", "") == "cache"
    spaced = "short\ntank 10 20 1 2 3 4\n"
    rows = zfs_iostat.parse_zpool_iostat(spaced, "tank")
    assert len(rows) == 1
    assert rows[0]["alloc_bytes"] == 10

    monkeypatch.setattr(
        zfs_iostat, "get_iostat_here", lambda pid: {"pool_id": pid, "sample_seconds": 1, "vdev_count": 0, "vdevs": []}
    )
    assert zfs_iostat.get_iostat("tank")["pool_id"] == "tank"
