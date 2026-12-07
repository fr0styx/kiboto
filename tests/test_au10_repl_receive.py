"""A copy brought back from the replica never takes the stream's own mount point or rights
(OS10-DOOR-5): received without them, refused when it would still open outside its pool."""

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
