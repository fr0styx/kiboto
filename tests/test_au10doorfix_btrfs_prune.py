"""A btrfs job's snapshots are deleted by their id with the top of the subvolume the job's folder is
in as the filesystem to delete on (DOOR-9 found in a trial): btrfs-progs refuses a --subvolid delete
given a folder that is not a subvolume's top, so pruning deleted nothing and snapshots piled up."""

import os
import types

import pytest

from backend import held_subvolume
from backend.services import replication_engine as re_
from tests.test_au10_repl_receive import job_dir  # noqa: F401 (the fixture)

SNAP = "kiboto-repl-abcdef12-20261201-010000"


def _key(st):
    return (st.st_dev, st.st_ino)


@pytest.fixture
def progs(monkeypatch):
    """btrfs-progs as it behaves: rootid of a subvolume's top, and a --subvolid delete that works only
    when the path given is a subvolume's top ("Not a Btrfs subvolume" otherwise)."""
    tops: set = set()
    deleted: list = []
    monkeypatch.setattr(held_subvolume, "_top_inode", lambda fd: 256 if _key(os.fstat(fd)) in tops else 4242)

    def btrfs(args, timeout=120, **_kw):
        if args[:2] == ["inspect-internal", "rootid"]:
            return types.SimpleNamespace(returncode=0, stdout="300\n", stderr="")
        if args[:3] == ["subvolume", "delete", "--subvolid"]:
            if _key(os.stat(args[-1])) not in tops:
                return types.SimpleNamespace(returncode=1, stdout="", stderr="Not a Btrfs subvolume: Invalid argument")
            deleted.append((args[3], _key(os.stat(args[-1]))))
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(args)

    monkeypatch.setattr(held_subvolume, "_btrfs", btrfs)
    return types.SimpleNamespace(tops=tops, deleted=deleted)


def test_pruning_deletes_on_the_subvolume_top_above_the_job_folder(job_dir, progs):  # noqa: F811
    b, pool, _tmp = job_dir
    snap = pool / ".kiboto-repl" / "abcdef12" / SNAP
    snap.mkdir(parents=True)
    progs.tops.update({_key(os.stat(pool)), _key(os.stat(snap))})  # the pool's mount and the snapshot
    b.drop(SNAP)  # raised "… could not be deleted" before
    assert progs.deleted == [("300", _key(os.stat(pool)))]


def test_a_job_folder_that_is_itself_a_subvolume_is_used_as_it_is(job_dir, progs):  # noqa: F811
    b, pool, _tmp = job_dir
    jobdir = pool / ".kiboto-repl" / "abcdef12"
    (jobdir / SNAP).mkdir(parents=True)
    progs.tops.update({_key(os.stat(jobdir)), _key(os.stat(jobdir / SNAP))})
    b.drop(SNAP)
    assert progs.deleted == [("300", _key(os.stat(jobdir)))]


def test_no_subvolume_top_above_means_nothing_is_deleted(job_dir, progs):  # noqa: F811
    b, pool, _tmp = job_dir
    snap = pool / ".kiboto-repl" / "abcdef12" / SNAP
    snap.mkdir(parents=True)
    progs.tops.add(_key(os.stat(snap)))  # a snapshot's top, but no subvolume's top up to the root
    with pytest.raises(re_.ReplicationError, match="could not be deleted"):
        b.drop(SNAP)
    assert progs.deleted == []


def test_a_planted_link_is_still_refused(job_dir, progs):  # noqa: F811
    b, pool, tmp = job_dir
    victim = tmp / "share-snapshot"
    victim.mkdir()
    (pool / ".kiboto-repl" / "abcdef12").mkdir(parents=True)
    os.symlink(victim, pool / ".kiboto-repl" / "abcdef12" / SNAP)
    progs.tops.update({_key(os.stat(pool)), _key(os.stat(victim))})
    with pytest.raises(re_.ReplicationError, match="is not a snapshot of this job"):
        b.drop(SNAP)
    assert victim.is_dir() and progs.deleted == []


def test_held_top_walks_up_and_gives_the_path_with_it(tmp_path, monkeypatch):
    (tmp_path / "a" / "b").mkdir(parents=True)
    top = _key(os.stat(tmp_path))
    monkeypatch.setattr(held_subvolume, "_top_inode", lambda fd: 256 if _key(os.fstat(fd)) == top else 7)
    fd = os.open(tmp_path / "a" / "b", os.O_RDONLY | os.O_DIRECTORY)
    try:
        tfd, path = held_subvolume.held_top(fd, str(tmp_path / "a" / "b"))
        try:
            assert _key(os.fstat(tfd)) == top and path == str(tmp_path)
        finally:
            os.close(tfd)
    finally:
        os.close(fd)


@pytest.mark.parametrize("lose_after_id", [False, True])
def test_delete_requires_a_held_path_even_after_walking_up(tmp_path, progs, monkeypatch, lose_after_id):
    pool = tmp_path / "pool"
    job = pool / "jobs" / "test"
    snap = job / SNAP
    snap.mkdir(parents=True)
    progs.tops.update({_key(os.stat(pool)), _key(os.stat(snap)), _key(os.stat("/"))})
    fd = os.open(job, os.O_RDONLY | os.O_DIRECTORY)
    try:
        if lose_after_id:
            sfd = os.open(snap, os.O_RDONLY | os.O_DIRECTORY)
            try:
                sid = held_subvolume.subvolume_id(sfd, str(snap))
            finally:
                os.close(sfd)
            assert sid == "300"
        monkeypatch.setattr(held_subvolume.fsutil, "held_path", lambda fd, fallback: fallback)
        with pytest.raises(OSError, match="held"):
            if lose_after_id:
                held_subvolume.delete_by_id(fd, sid, "")
            else:
                held_subvolume.delete_at(fd, SNAP, str(job))
        assert progs.deleted == []
    finally:
        os.close(fd)


@pytest.mark.parametrize("operation", ["home", "move"])
def test_unavailable_held_identity_is_never_an_ordinary_folder(tmp_path, progs, monkeypatch, operation):
    from backend.hardware.pal import held_places
    from backend.services import door_homes

    snap = tmp_path / SNAP
    snap.mkdir()
    progs.tops.update({_key(os.stat(snap)), _key(os.stat(tmp_path))})
    monkeypatch.setattr(held_subvolume.fsutil, "held_path", lambda fd, fallback: fallback)
    monkeypatch.setattr(door_homes, "_dataset_of", lambda *_: None)
    monkeypatch.setattr(held_places, "dataset_at", lambda *_: None)
    fd = os.open(tmp_path if operation == "home" else snap, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError, match="held"):
            if operation == "home":
                door_homes._remove(fd, str(tmp_path), SNAP)
            else:
                held_places.id_of(lambda *_: (0, "", ""), fd, str(snap))
        assert snap.is_dir() and not progs.deleted
    finally:
        os.close(fd)
