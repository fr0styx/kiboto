"""A copy brought back from the replica never takes the stream's own mount point or rights
(OS10-DOOR-5): received without them, refused when it would still open outside its pool. A btrfs
job's own snapshots are made, sent and deleted from folders held open (OS10-DOOR-9)."""

import os

import pytest

from backend.services import replication_engine as re_
from tests.test_b11_replica_bring_back import JOB, TAG, Adapter, calls  # noqa: F401 (the fixture)


def test_the_stream_cannot_choose_where_it_mounts_or_what_runs(calls):  # noqa: F811
    re_.bring_back(JOB, f"{TAG}20261130-010000", Adapter("zfs"))
    recv = calls["pipe"][0][1]
    for flag in ("mountpoint", "canmount", "overlay", "sharenfs", "sharesmb"):
        assert recv[recv.index(flag) - 1] == "-x"
    for value in ("setuid=off", "devices=off", "exec=off"):
        assert recv[recv.index(value) - 1] == "-o"
    assert "-F" not in recv


def test_a_copy_that_would_open_outside_its_pool_is_destroyed(calls, monkeypatch):  # noqa: F811
    destroyed = []

    def run(argv, timeout=600):
        calls["run"].append(argv)
        if argv[:2] == ["zfs", "get"]:
            return "/etc/cron.d\n" if argv[-1].endswith("restored-x") else "/mnt/tank\n"
        return ""

    monkeypatch.setattr(re_, "_run", run)
    monkeypatch.setattr(re_, "_ok", lambda argv: destroyed.append(argv) if "destroy" in argv else False)
    with pytest.raises(re_.ReplicationError, match="outside its pool"):
        re_.bring_back(JOB, f"{TAG}20261130-010000", Adapter("zfs"))
    assert destroyed == [["zfs", "destroy", "-r", "--", "tank/photos.restored-x"]]
    assert not any(a[:2] == ["zfs", "mount"] for a in calls["run"])


@pytest.mark.parametrize(
    ("path", "top", "ok"),
    [
        ("/mnt/tank/a", "/mnt/tank", True),
        ("/mnt/tank", "/mnt/tank", True),
        ("/mnt/tankx/a", "/mnt/tank", False),
        ("/etc", "/mnt/tank", False),
        ("legacy", "/mnt/tank", False),
        ("/mnt/tank/a", "/", False),
        ("/mnt/tank/../../etc", "/mnt/tank", False),
    ],
)
def test_inside_its_pool_by_the_words(path, top, ok):
    assert re_._inside_folder(path, top) is ok


# --- a btrfs job's own snapshots, held open (OS10-DOOR-9) ------------------------------------------


@pytest.fixture
def job_dir(tmp_path, monkeypatch):
    import types

    pool = tmp_path / "pool"
    (pool / "photos").mkdir(parents=True)
    (tmp_path / "usb").mkdir()
    adapter = types.SimpleNamespace(get_pool_path=lambda p: str(tmp_path / p))
    job = {"id": "abcdef12-0000", "source_pool": "pool", "source_dataset": "photos", "target_pool": "usb"}
    monkeypatch.setattr(re_, "_tag", lambda job: "kiboto-repl-abcdef12-")
    side = types.SimpleNamespace(remote=False, run=lambda argv, timeout=600: "")
    return re_._Btrfs(job, side, adapter), pool, tmp_path  # type: ignore[arg-type]


def test_a_link_named_like_a_snapshot_is_never_deleted_through(job_dir, monkeypatch):
    from backend.services import held_subvolume

    b, pool, tmp = job_dir
    victim = tmp / "share-snapshot"
    victim.mkdir()
    (pool / ".kiboto-repl" / "abcdef12").mkdir(parents=True)
    os.symlink(victim, pool / ".kiboto-repl" / "abcdef12" / "kiboto-repl-abcdef12-20261201-010000")
    ran = []
    monkeypatch.setattr(held_subvolume, "_btrfs", lambda args, timeout=120: ran.append(args))
    with pytest.raises(re_.ReplicationError, match="not a snapshot"):
        b.drop("kiboto-repl-abcdef12-20261201-010000")
    assert victim.is_dir() and not ran


def test_a_link_in_place_of_the_job_folders_is_refused(job_dir, monkeypatch):
    b, pool, tmp = job_dir
    elsewhere = tmp / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, pool / ".kiboto-repl")
    ran = []
    monkeypatch.setattr(re_, "_run", lambda argv, timeout=600: ran.append(argv) or "")
    with pytest.raises(re_.ReplicationError, match="not a folder"):
        b.snapshot("kiboto-repl-abcdef12-20261201-010000")
    assert b.mine() == [] and not ran and os.listdir(elsewhere) == []


def test_snapshots_go_into_the_held_folder_and_root_takes_it_over(job_dir, monkeypatch):
    b, pool, _ = job_dir
    (pool / ".kiboto-repl").mkdir(mode=0o777)
    os.chmod(pool / ".kiboto-repl", 0o777)  # made by someone else, open to all
    taken = []
    monkeypatch.setattr(re_.os, "geteuid", lambda: 0)
    monkeypatch.setattr(re_.os, "fchown", lambda fd, u, g: taken.append((u, g)))
    ran = []
    monkeypatch.setattr(re_, "_run", lambda argv, timeout=600: ran.append(argv) or os.makedirs(argv[-1]) or "")
    b.snapshot("kiboto-repl-abcdef12-20261201-010000")
    assert taken and oct((pool / ".kiboto-repl").stat().st_mode & 0o777) == "0o700"
    assert ran[0][:5] == ["btrfs", "subvolume", "snapshot", "-r", "--"]
    assert b.mine() == ["kiboto-repl-abcdef12-20261201-010000"]
