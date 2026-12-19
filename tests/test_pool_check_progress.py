"""A pool's running check shows how far it is: on its card in Storage and in the Jobs centre."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

from backend.hardware.pal.base import PlatformType
from backend.hardware.pal.scrub_parse import parse_btrfs_scrub, parse_zpool_scan, scan_progress
from backend.services import jobs_more

SCRUB = """  pool: tank
 state: ONLINE
  scan: scrub in progress since Mon Dec  1 12:00:00 2026
\t1.20T / 4.05T scanned at 410M/s, 1.10T / 4.05T issued at 380M/s
\t0B repaired, 29.63% done, 00:01:10 to go
config:

\tNAME        STATE     READ WRITE CKSUM
\ttank        ONLINE       0     0     0
"""

RESILVER = """  pool: fast
 state: DEGRADED
  scan: resilver in progress since Mon Dec  1 12:00:00 2026
\t10G / 100G scanned, 5G / 100G issued
\t5G resilvered, 5.00% done, 1 days 02:00:00 to go
config:
"""

DONE = """  pool: cold
 state: ONLINE
  scan: scrub repaired 0B in 01:00:00 with 0 errors on Sun Nov 30 03:00:00 2026
config:
"""


def test_a_running_scrub_says_how_far_it_is_and_how_long_it_still_needs():
    scan = parse_zpool_scan(SCRUB)
    assert scan["state"] == "running" and scan["kind"] == "scrub"
    assert scan["percent"] == 29.63 and scan["seconds_left"] == 70


def test_a_resilver_is_a_rebuild_and_counts_days():
    scan = parse_zpool_scan(RESILVER)
    assert scan["kind"] == "resilver" and scan["percent"] == 5.0
    assert scan["seconds_left"] == (26 * 60) * 60


def test_without_an_estimate_the_time_left_is_unknown():
    assert scan_progress("1G scanned, 0.50% done, no estimated completion time") == {
        "percent": 0.5,
        "seconds_left": None,
    }
    assert scan_progress("") == {"percent": None, "seconds_left": None}


def test_a_running_btrfs_scrub_gives_its_percent():
    text = "UUID: x\nStatus: running\nBytes scrubbed: 12.34GiB (45.67%)\nError summary: no errors found\n"
    assert parse_btrfs_scrub(text)["percent"] == 45.67


def test_zpool_status_is_split_into_each_pools_part():
    blocks = jobs_more._zfs_blocks(SCRUB + DONE)
    assert set(blocks) == {"tank", "cold"}
    assert "29.63% done" in blocks["tank"] and "29.63" not in blocks["cold"]


def _adapter(out: str, code: int = 0) -> MagicMock:
    adapter = MagicMock(spec=["_run_cmd", "scrub_result_of"])
    adapter._run_cmd.return_value = (code, out, "")
    return adapter


def test_only_running_checks_become_jobs_and_the_answer_is_kept_a_few_seconds(monkeypatch):
    monkeypatch.setitem(jobs_more._POOL_CHECKS, "at", 0.0)
    adapter = _adapter(SCRUB + DONE + RESILVER)
    with patch("backend.hardware.pal.pool_registry.load", return_value=[]):
        jobs = jobs_more._pool_checks(adapter, now=1000.0)
        again = jobs_more._pool_checks(adapter, now=1002.0)
    assert [j.id for j in jobs] == ["storage:check:tank", "storage:check:fast"]
    tank, fast = jobs
    assert tank.title_id == "jobs.t.scrub_pool" and tank.title_params == {"pool": "tank"}
    assert tank.percent == 29.63 and tank.detail_params == {"n": 1}
    assert fast.title_id == "jobs.t.resilver_pool" and fast.detail_params == {"n": 26 * 60}
    assert [j.id for j in again] == [j.id for j in jobs]
    assert adapter._run_cmd.call_count == 1


def test_a_running_btrfs_scrub_of_a_recorded_pool_is_a_job(monkeypatch):
    monkeypatch.setitem(jobs_more._POOL_CHECKS, "at", 0.0)
    adapter = _adapter("", code=1)
    adapter.scrub_result_of.side_effect = lambda name: (
        {"state": "running", "percent": 12.5} if name == "media" else {"state": "finished"}
    )
    rows = [
        {"name": "media", "fs_type": "btrfs"},
        {"name": "old", "fs_type": "btrfs"},
        {"name": "gone", "fs_type": "btrfs", "ejected": True},
        {"name": "tank", "fs_type": "zfs"},
    ]
    with patch("backend.hardware.pal.pool_registry.load", return_value=rows):
        jobs = jobs_more._pool_checks(adapter, now=5000.0)
    assert [(j.id, j.percent, j.detail_id) for j in jobs] == [("storage:check:media", 12.5, "")]


def test_a_btrfs_pool_that_cannot_be_read_is_left_out(monkeypatch):
    monkeypatch.setitem(jobs_more._POOL_CHECKS, "at", 0.0)
    adapter = _adapter("", code=1)
    adapter.scrub_result_of.side_effect = OSError("gone")
    with patch("backend.hardware.pal.pool_registry.load", return_value=[{"name": "media", "fs_type": "btrfs"}]):
        assert jobs_more._pool_checks(adapter, now=9000.0) == []


def test_on_unraid_only_unraids_own_checks_show_and_no_pool_command_runs():
    adapter = MagicMock()
    adapter.get_platform_type.return_value = PlatformType.UNRAID
    with (
        patch("backend.hardware.pal_storage.get_storage_platform", return_value=adapter),
        patch.object(jobs_more, "_unraid_checks", return_value=["parity"]),
    ):
        assert jobs_more._storage_checks() == ["parity"]
    adapter._run_cmd.assert_not_called()


def test_elsewhere_the_pools_checks_show_or_one_line_when_busy_without_one(monkeypatch):
    adapter = MagicMock()
    adapter.get_platform_type.return_value = PlatformType.GENERIC_LINUX
    adapter.is_storage_busy.return_value = True
    with (
        patch("backend.hardware.pal_storage.get_storage_platform", return_value=adapter),
        patch.object(jobs_more, "_pool_checks", return_value=[]),
    ):
        assert [j.id for j in jobs_more._storage_checks()] == ["storage:check"]
    with (
        patch("backend.hardware.pal_storage.get_storage_platform", return_value=adapter),
        patch.object(jobs_more, "_pool_checks", return_value=["one"]),
    ):
        assert jobs_more._storage_checks() == ["one"]


def test_btrfs_only_finished_checks_get_a_completion_time():
    start = "Sun Oct 12 00:00:01 2025"
    report = f"Scrub started: {start}\nDuration: 25:01:02\nStatus: "
    epoch = time.mktime(time.strptime(start, "%a %b %d %H:%M:%S %Y"))
    assert parse_btrfs_scrub(report + "finished")["finished_at"] == epoch + 25 * 3600 + 62
    for state in ("running", "canceled", "interrupted"):
        assert parse_btrfs_scrub(report + state)["finished_at"] is None


def test_zfs_padded_blank_line_ends_progress_block():
    result = parse_zpool_scan("scan: scrub in progress\n  25% done\n   \n  03:00:00 to go")
    assert result["percent"] == 25 and result["seconds_left"] is None
