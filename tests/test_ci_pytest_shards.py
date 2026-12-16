"""CI runs the Python unit suite in balanced shards; every non-E2E test runs in exactly one."""

from __future__ import annotations

import pytest

from scripts import pytest_shard


def test_parse_shard_validates_format_and_bounds():
    assert pytest_shard.parse_shard("1/4") == (1, 4)
    assert pytest_shard.parse_shard(" 3 / 4 ") == (3, 4)
    for bad in ("", "0/4", "5/4", "1/0", "abc", "1/2/3"):
        with pytest.raises(ValueError):
            pytest_shard.parse_shard(bad)


@pytest.mark.parametrize("count", [2, 3, 4])
def test_every_unit_test_file_runs_in_exactly_one_shard(count):
    files = pytest_shard.list_unit_test_files()
    assert len(files) > 100
    assert all(not f.startswith("tests/test_e2e_") for f in files)
    assert "tests/test_ci_pytest_shards.py" in files

    shards = pytest_shard.plan_shards(files, count)
    assert len(shards) == count
    assert all(len(s) > 0 for s in shards)

    seen = [f for s in shards for f in s]
    assert sorted(seen) == sorted(files), "a unit test file runs twice or never"


def test_xdist_source_scan_group_stays_in_one_shard():
    files = pytest_shard.list_unit_test_files()
    shards = pytest_shard.plan_shards(files, 4)
    source_scan = [
        "tests/test_arc22_arch_ratchets.py",
        "tests/test_arc_ratchets.py",
        "tests/test_nperf3_event_loop.py",
        "tests/test_arc33_state_access.py",
    ]
    present = [f for f in source_scan if f in files]
    assert len(present) >= 2
    owners = {i for i, s in enumerate(shards) for f in present if f in s}
    assert len(owners) == 1, f"source_scan files split across shards {owners}"
