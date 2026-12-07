"""Re-audit R5: what "Bring your files over" needs from the copy engine: a folder listing that
works, and the number of files a copy (or a dry run) moves."""

import json
import shutil
import subprocess
import time

import pytest

from backend import rclone_bin
from backend.services import rclone_engine


def _engine(tmp_path):
    eng = rclone_engine.RcloneEngine.__new__(rclone_engine.RcloneEngine)
    eng.config_file = str(tmp_path / "rclone.conf")
    eng._sync_jobs = {}
    eng._get_rclone_bin = lambda: "rclone"
    return eng


def test_the_listing_asks_rclone_for_json_and_puts_folders_first(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        out = json.dumps(
            [
                {"Path": "readme.txt", "Name": "readme.txt", "IsDir": False, "Size": 3},
                {"Path": "video", "Name": "video", "IsDir": True, "Size": -1},
                {"Path": "Photos", "Name": "Photos", "IsDir": True, "Size": -1},
            ]
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    items = _engine(tmp_path).list_remote_files("oldnas", "")
    assert seen["cmd"][:3] == ["rclone", "lsjson", "oldnas:"]  # `lsf --json` is no rclone command
    assert "--no-modtime" in seen["cmd"] and "--json" not in seen["cmd"]
    assert [i["Path"] for i in items] == ["Photos", "video", "readme.txt"]


def test_a_listing_that_fails_or_is_not_json(tmp_path, monkeypatch):
    eng = _engine(tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "logon failure"))
    with pytest.raises(RuntimeError, match="logon failure"):
        eng.list_remote_files("oldnas", "Photos")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "not json", ""))
    assert eng.list_remote_files("oldnas", "Photos") == []


@pytest.mark.skipif(shutil.which(rclone_bin.path()) is None, reason="rclone is not installed here")
def test_a_dry_run_counts_the_files_it_would_copy_and_the_copy_then_leaves_none(tmp_path, monkeypatch):
    src, dst = tmp_path / "old", tmp_path / "new"
    (src / "sub").mkdir(parents=True)
    dst.mkdir()
    (src / "a.txt").write_text("hello")
    (src / "sub" / "b.txt").write_text("hi")
    (dst / "a.txt").write_text("hello")
    shutil.copystat(src / "a.txt", dst / "a.txt")  # already here: same size and date
    eng = _engine(tmp_path)
    eng._get_rclone_bin = rclone_bin.path  # the rclone the skip above looked for (Kiboto's own, SFTP-1)
    (tmp_path / "rclone.conf").write_text("")
    monkeypatch.setattr(rclone_engine, "_tell_sync_done", lambda *a, **k: None)

    def run(dry):
        job = eng.start_sync_job(str(src), str(dst), action="copy", dry_run=dry, notify=False)
        deadline = time.time() + 30
        while job["status"] == "running" and time.time() < deadline:
            time.sleep(0.05)
        assert job["status"] == "success", job
        return job

    would = run(True)
    assert would["total_files"] == 1 and would["total_bytes"] == 2
    assert not (dst / "sub").exists()  # a dry run writes nothing
    done = run(False)
    assert done["files_transferred"] == 1 and (dst / "sub" / "b.txt").read_text() == "hi"
    # the list of files, asked of rclone for the owners only, is not kept in the job
    assert done["successful_files"] == [] and [e for e in done["transfer_log"] if e["level"] == "info"] == []
    assert run(True)["total_files"] == 0  # the check after the copy: nothing left


def test_what_a_copy_brings_here_is_the_destinations(tmp_path, monkeypatch):
    """rclone makes its files as root. For a folder here it is asked for the list of what it
    copied, and each file and the folders made for it follow the destination (backend/owned.py)."""
    import os
    from unittest.mock import MagicMock

    from backend import owned

    dst = tmp_path / "Films"
    (dst / "album" / "deep").mkdir(parents=True)
    (dst / "album" / "deep" / "b.txt").write_text("hi")
    os.chmod(dst / "album" / "deep" / "b.txt", 0o644)
    for folder in (dst / "album" / "deep", dst / "album"):
        os.chmod(folder, 0o755)
    os.chmod(dst, 0o777)  # as a shared folder on Unraid is
    monkeypatch.setattr(owned, "_me", lambda: os.lstat(dst).st_uid)
    monkeypatch.setattr(owned, "_give", lambda *a: None)
    monkeypatch.setattr(rclone_engine, "_tell_sync_done", lambda *a, **k: None)
    lines = [
        json.dumps({"level": "info", "msg": "Copied (new)", "object": "album/deep/b.txt"}),
        json.dumps({"level": "info", "msg": "There was nothing to transfer"}),
        json.dumps({"level": "warning", "msg": "stats", "stats": {"bytes": 2, "totalBytes": 2, "transfers": 1}}),
    ]
    started = []

    def popen(cmd, **kw):
        started.append(cmd)
        proc = MagicMock()
        proc.stdout.readline.side_effect = [line + "\n" for line in lines] + [""]
        proc.returncode = 0
        return proc

    monkeypatch.setattr(subprocess, "Popen", popen)
    eng = _engine(tmp_path)

    def run(**how):
        job = eng.start_sync_job("oldnas:Films", str(dst), action="copy", notify=False, **how)
        deadline = time.time() + 10
        while job["status"] == "running" and time.time() < deadline:
            time.sleep(0.02)
        assert job["status"] == "success", job
        return job

    job = run()
    assert "-v" in started[-1]  # asked for the list, though the person did not ask to see it
    assert [(e["level"], e["message"]) for e in job["transfer_log"]] == [("warning", "stats")]
    assert job["successful_files"] == []
    modes = [
        oct(os.stat(p).st_mode & 0o777)
        for p in (dst / "album", dst / "album" / "deep", dst / "album" / "deep" / "b.txt")
    ]
    assert modes == ["0o777", "0o777", "0o666"]
    # a dry run writes nothing, so nothing is asked for; a copy to another machine is not this box's to settle
    run(dry_run=True)
    assert "-v" not in started[-1]
    job = eng.start_sync_job(str(dst), "cloud:Films", action="copy", notify=False)
    deadline = time.time() + 10
    while job["status"] == "running" and time.time() < deadline:
        time.sleep(0.02)
    assert "-v" not in started[-1]
    assert run(verbose=True)["successful_files"][0]["file"] == "album/deep/b.txt"  # asked to see it: kept as before
