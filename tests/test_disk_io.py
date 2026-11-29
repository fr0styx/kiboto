"""Tests for live per-drive disk I/O throughput, IOPS, queue depth, and % busy."""

from backend.hardware import disk_io

SAMPLE_BEFORE = """ 259       0 nvme0n1 100 0 2000 50 200 0 4000 80 0 100 130
   8       0 sda 50 0 1000 20 10 0 200 10 0 25 30
   8       1 sda1 50 0 1000 20 10 0 200 10 0 25 30
   7       0 loop0 10 0 100 1 0 0 0 0 0 1 1
"""

SAMPLE_AFTER = """ 259       0 nvme0n1 200 0 22000 100 250 0 14000 120 3 350 220
   8       0 sda 50 0 1000 20 10 0 200 10 0 25 30
"""


def test_parse_and_compute_rates():
    before = disk_io.parse_diskstats(SAMPLE_BEFORE)
    assert set(before.keys()) == {"nvme0n1", "sda"}
    after = disk_io.parse_diskstats(SAMPLE_AFTER)
    rows = disk_io.compute_rates(before, after, elapsed_s=0.5)
    assert len(rows) == 2
    nvme = rows[0]
    assert nvme["name"] == "nvme0n1"
    assert nvme["read_iops"] == 200.0
    assert nvme["write_iops"] == 100.0
    assert nvme["read_mb_s"] == 20.48
    assert nvme["write_mb_s"] == 10.24
    assert nvme["busy_percent"] == 50.0
    assert nvme["in_flight"] == 3
    assert rows[1]["name"] == "sda" and rows[1]["busy_percent"] == 0.0


def test_sample_disk_io_and_api(client, auth_headers, tmp_path, monkeypatch):
    pdir = tmp_path / "proc"
    pdir.mkdir()
    (pdir / "diskstats").write_text(SAMPLE_BEFORE, encoding="utf-8")
    monkeypatch.setattr(
        disk_io.time, "sleep", lambda s: (pdir / "diskstats").write_text(SAMPLE_AFTER, encoding="utf-8")
    )
    res = disk_io.sample_disk_io(interval_s=0.1, proc_roots=(str(pdir),))
    assert res["disk_count"] == 2
    assert res["total_read_mb_s"] >= 0

    monkeypatch.setattr(disk_io, "sample_disk_io", lambda interval_s=0.4: dict(res))
    r = client.get("/api/storage/disks/io", headers=auth_headers)
    assert r.status_code == 200 and r.json()["disk_count"] == 2
