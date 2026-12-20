"""OS9-FILESMEDIA-1: making an archive never reads through a link; links are stored as links."""

import io
import os
import stat
import tarfile
import zipfile

import pytest

from backend.api.files.share_links import open_no_link
from backend.services import fs_transfer
from backend.services.fs_transfer import TransferTask, TransferTaskManager, archive_add, archive_items


def _make(tmp_path):
    secret = tmp_path / "outside" / "secret.key"
    secret.parent.mkdir()
    secret.write_bytes(b"TOP-SECRET")
    work = tmp_path / "home" / "work"
    (work / "sub").mkdir(parents=True)
    (work / "a.txt").write_bytes(b"hello")
    os.symlink(secret, work / "x")  # planted over NFS, or left by a moved folder
    os.symlink(secret.parent, work / "linked")  # a linked folder
    (work / ".RecycleBin").mkdir()
    (work / ".RecycleBin" / "old.txt").write_bytes(b"binned")
    return work


def _run(sources, dest, name, fmt):
    task = TransferTask("t1", "archive_create", sources, str(dest), "overwrite")
    TransferTaskManager()._worker_archive_create(task, name, fmt)
    return task


def test_zip_stores_links_as_links_and_never_their_target(tmp_path):
    work = _make(tmp_path)
    task = _run([str(work)], tmp_path / "home", "pack.zip", "zip")
    assert task.status == fs_transfer.TransferTaskStatus.COMPLETED, task.error
    with zipfile.ZipFile(tmp_path / "home" / "pack.zip") as zf:
        names = set(zf.namelist())
        assert names == {"work/a.txt", "work/x", "work/linked"}
        assert zf.read("work/a.txt") == b"hello"
        for link in ("work/x", "work/linked"):
            info = zf.getinfo(link)
            assert stat.S_ISLNK(info.external_attr >> 16)
            assert b"TOP-SECRET" not in zf.read(link)
        assert zf.read("work/x").decode() == str(tmp_path / "outside" / "secret.key")


def test_tar_stores_links_as_links(tmp_path):
    work = _make(tmp_path)
    task = _run([str(work)], tmp_path / "home", "pack.tar.gz", "tar.gz")
    assert task.status == fs_transfer.TransferTaskStatus.COMPLETED, task.error
    with tarfile.open(tmp_path / "home" / "pack.tar.gz") as tf:
        members = {m.name: m for m in tf.getmembers()}
        assert set(members) == {"work/a.txt", "work/x", "work/linked"}
        assert members["work/x"].issym() and members["work/linked"].issym()
        assert tf.extractfile("work/a.txt").read() == b"hello"


def test_a_file_swapped_for_a_link_after_the_walk_is_stored_as_a_link(tmp_path):
    work = _make(tmp_path)
    items = archive_items([str(work)])
    victim = work / "a.txt"
    victim.unlink()
    os.symlink(tmp_path / "outside" / "secret.key", victim)  # the swap, after the walk
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, name, _size in items:
            archive_add(zf, path, name)
    with zipfile.ZipFile(buf) as zf:
        assert all(b"TOP-SECRET" not in zf.read(n) for n in zf.namelist())
        assert stat.S_ISLNK(zf.getinfo("work/a.txt").external_attr >> 16)


def test_a_fifo_or_a_vanished_file_is_left_out(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    os.mkfifo(work / "pipe")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        archive_add(tf, str(work / "pipe"), "pipe")
        archive_add(tf, str(work / "gone"), "gone")
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tf:
        assert tf.getnames() == []


def test_an_old_file_still_zips(tmp_path):
    old = tmp_path / "old.txt"
    old.write_bytes(b"1970")
    os.utime(old, (0, 0))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        archive_add(zf, str(old), "old.txt")
    with zipfile.ZipFile(buf) as zf:
        assert zf.read("old.txt") == b"1970"


def test_a_top_level_link_is_stored_not_walked(tmp_path):
    target = tmp_path / "t"
    target.mkdir()
    (target / "inner.txt").write_bytes(b"inner")
    os.symlink(target, tmp_path / "l")
    assert archive_items([str(tmp_path / "l"), str(tmp_path / "missing")]) == [(str(tmp_path / "l"), "l", 0)]


def _tar_with_link(path, name, linkname):
    with tarfile.open(path, "w") as tf:
        ti = tarfile.TarInfo(name)
        ti.type, ti.linkname = tarfile.SYMTYPE, linkname
        tf.addfile(ti)


@pytest.mark.parametrize("problem", ["missing_archive", "blocked_destination"])
def test_extract_setup_failure_ends_the_transfer(tmp_path, problem):
    arc = tmp_path / "source.tar"
    dest = tmp_path / "dest"
    if problem == "blocked_destination":
        with tarfile.open(arc, "w"):
            pass
        dest.write_text("keep")
    manager = TransferTaskManager()
    task = TransferTask("extract", "archive_extract", [str(arc)], str(dest))
    manager._tasks[task.id] = task

    manager._worker_archive_extract(task, str(arc))

    assert task.status == fs_transfer.TransferTaskStatus.FAILED
    assert task.error and task.completed_at is not None
    assert task.id not in manager._tasks and task in manager._history
    if problem == "blocked_destination":
        assert dest.read_text() == "keep"
    else:
        assert not dest.exists()


def test_extract_refuses_a_link_that_climbs_out_of_its_folder(tmp_path):
    """The chain: a link that points 'inside' at extract time but anywhere after a move."""
    dest = tmp_path / "dest"
    dest.mkdir()
    arc = tmp_path / "evil.tar"
    _tar_with_link(arc, "deep/a/b/x", "../../outside.txt")
    task = TransferTask("t2", "archive_extract", [str(arc)], str(dest))
    TransferTaskManager()._worker_archive_extract(task, str(arc))
    assert task.status == fs_transfer.TransferTaskStatus.FAILED
    assert "own folder" in (task.error or "")
    assert not os.path.lexists(dest / "deep" / "a" / "b" / "x")


def test_extract_keeps_a_link_into_its_own_folder(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    arc = tmp_path / "ok.tar"
    _tar_with_link(arc, "d/x", "sub/y")
    task = TransferTask("t3", "archive_extract", [str(arc)], str(dest))
    TransferTaskManager()._worker_archive_extract(task, str(arc))
    assert task.status == fs_transfer.TransferTaskStatus.COMPLETED, task.error
    assert os.readlink(dest / "d" / "x") == "sub/y"


def test_download_zips_open_files_without_following_a_link(tmp_path):
    real = tmp_path / "r.txt"
    real.write_bytes(b"r")
    os.symlink(real, tmp_path / "l.txt")
    with open_no_link(str(real)) as f:
        assert f.read() == b"r"
    with pytest.raises(OSError):
        open_no_link(str(tmp_path / "l.txt"))
