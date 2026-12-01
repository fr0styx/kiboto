"""Root reads and writes files in the web user's folder without being led by a link or a FIFO."""

from __future__ import annotations

import json
import os

import pytest

from backend import fsutil
from backend.services import boot_environments as be
from backend.services import pool_copy


def test_a_small_file_is_read_and_nothing_else_is(tmp_path):
    f = tmp_path / "a.json"
    f.write_text('{"x": 1}')
    assert fsutil.read_small_file(str(f)) == b'{"x": 1}'
    link = tmp_path / "link"
    link.symlink_to(f)
    assert fsutil.read_small_file(str(link)) is None
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    assert fsutil.read_small_file(str(fifo)) is None  # returns at once: nothing writes to it
    assert fsutil.read_small_file(str(tmp_path)) is None
    big = tmp_path / "big"
    big.write_bytes(b"x" * 11)
    assert fsutil.read_small_file(str(big), limit=10) is None
    assert fsutil.read_small_file(str(tmp_path / "none")) is None


def test_the_copies_list_is_read_safely(tmp_path):
    os.mkfifo(tmp_path / be.STATUS_NAME)
    assert be._read_status(str(tmp_path)) == {}
    os.remove(tmp_path / be.STATUS_NAME)
    (tmp_path / be.STATUS_NAME).write_text(json.dumps({"copies": [], "once": {"name": "x"}}))
    assert be._read_status(str(tmp_path))["once"] == {"name": "x"}
    (tmp_path / be.STATUS_NAME).write_text("[1]")
    assert be._read_status(str(tmp_path)) == {}


def test_the_found_folder_is_made_new_whatever_was_left_there(tmp_path, monkeypatch):
    found = tmp_path / "run" / "found"
    monkeypatch.setattr(pool_copy, "FOUND", str(found))
    pool_copy._fresh_found()  # nothing there yet
    assert found.is_dir() and not any(found.iterdir())
    (found / "planted").mkdir()
    pool_copy._fresh_found()  # the web user's folder from the last look: moved aside, a new one made
    assert not any(found.iterdir())
    os.rmdir(found)
    target = tmp_path / "etc"
    target.mkdir()
    found.symlink_to(target)
    pool_copy._fresh_found()  # a link in its place is taken away, never followed
    assert found.is_dir() and not found.is_symlink() and target.is_dir()
    assert [p.name for p in found.parent.iterdir() if p.name.startswith("found.old")] == []


def test_a_folder_put_back_in_between_fails_the_look(tmp_path, monkeypatch):
    found = tmp_path / "found"
    monkeypatch.setattr(pool_copy, "FOUND", str(found))
    real_mkdir = os.mkdir

    def racing(path, mode=0o777):
        real_mkdir(path, mode)  # someone else made it first
        real_mkdir(path, mode)

    monkeypatch.setattr(pool_copy.os, "mkdir", racing)
    with pytest.raises(FileExistsError):
        pool_copy._fresh_found()


def test_the_docker_proxy_appends_only_to_its_own_plain_log(tmp_path, monkeypatch):
    from backend import docker_proxy

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    log = tmp_path / "docker-proxy-audit.log"
    docker_proxy._audit("POST", "/containers/create", ["privileged"], b'{"Image": "x"}')
    assert json.loads(log.read_text())["image"] == "x"
    log.unlink()
    os.mkfifo(log)
    docker_proxy._audit("POST", "/containers/create", [], b"{}")  # returns, never blocks
    log.unlink()
    victim = tmp_path / "victim"
    victim.write_text("keep")
    log.symlink_to(victim)
    docker_proxy._audit("POST", "/containers/create", [], b"{}")
    assert victim.read_text() == "keep"
    log.unlink()
    log.write_text("")
    monkeypatch.setattr(docker_proxy.os, "geteuid", lambda: os.getuid() + 1)  # not this process's file
    docker_proxy._audit("POST", "/containers/create", [], b"{}")
    assert log.read_text() == ""


def test_a_download_is_stopped_when_the_system_disk_runs_low_while_it_runs():
    """C3-5: the free-space check ran once before a pull; one large image could still fill the disk."""
    import asyncio
    from types import SimpleNamespace

    from backend import docker_proxy

    frees = iter([10, 5, 1.5])  # GB, one look every few seconds

    def statvfs(path):
        return SimpleNamespace(f_bavail=int(next(frees) * 1024**3), f_frsize=1)

    closed = []
    up = SimpleNamespace(close=lambda: closed.append(True))
    assert asyncio.run(docker_proxy.watch_room(up, every=0, statvfs=statvfs)) is True
    assert closed == [True]

    def unreadable(path):
        raise OSError("no such folder")

    assert docker_proxy.free_for_images(unreadable) is None
    assert docker_proxy.room_for_images(unreadable) == ""
