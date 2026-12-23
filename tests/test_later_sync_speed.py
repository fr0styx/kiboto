"""later-sync: how fast a cloud sync run goes, from the stats rclone writes every few seconds into its log."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest

import backend.config as config
from backend.api import sync_hub as api
from backend.auth import AuthenticatedPrincipal
from backend.services import path_access, sync_hub, sync_speed
from backend.services import two_way_sync as tws


def _block(moved: str, elapsed: str) -> str:
    return (
        "2026/12/22 10:00:05 INFO  : \n"
        f"Transferred:   \t   {moved} / 100 MiB, 12%, 2.4 MiB/s, ETA 36s\n"
        "Transferred:            0 / 1, 0%\n"
        f"Elapsed time:  \x1b[32m{elapsed}\x1b[0m\n"
    )


LOG = (
    "2026/12/22 10:00:00 INFO  : Path1 checking for diffs\n"
    + _block("10 MiB", "5.0s")
    + _block("30 MiB", "10.0s")
    + _block("35 MiB", "15.0s")
    + "2026/12/22 10:00:16 INFO  : - Path1    File is new                         - a.txt\n"
)


def test_samples_from_the_stats_blocks():
    assert sync_speed.samples_from(LOG) == [(5.0, 10 * 1024**2), (10.0, 30 * 1024**2), (15.0, 35 * 1024**2)]
    # longer runs, other units, and "Transferred: n / m" (files, not bytes) never taken for bytes
    text = _block("1.5 GiB", "1m5.5s") + _block("2 GB", "1h0m0.5s") + "Transferred: 3 / 10, 30%\nElapsed time: 2h0m0s\n"
    assert sync_speed.samples_from(text) == [(65.5, int(1.5 * 1024**3)), (3600.5, 2 * 1000**3)]
    # a block whose time went backwards (or repeats) is left out
    assert sync_speed.samples_from(_block("1 MiB", "10s") + _block("2 MiB", "10s")) == [(10.0, 1024**2)]
    assert sync_speed.samples_from("") == [] and sync_speed.samples_from("Elapsed time: 5s\n") == []


def test_the_summary_of_a_run():
    got = sync_speed.summary(sync_speed.samples_from(LOG), 1000.0)
    assert got is not None
    mib = 1024**2
    assert got["samples"] == [[5.0, 2 * mib], [10.0, 4 * mib], [15.0, mib]]
    assert got["now"] == mib and got["peak"] == 4 * mib and got["average"] == int(round(35 * mib / 15))
    assert got["bytes"] == 35 * mib and got["seconds"] == 15.0 and got["every"] == 5 and got["started_at"] == 1000.0
    assert sync_speed.summary([]) is None
    assert "started_at" not in (sync_speed.summary([(5.0, 10)]) or {})


def test_a_long_run_keeps_at_most_sixty_points_and_its_last():
    points = [(float(i * 5), i * 1000) for i in range(1, 500)]
    got = sync_speed.summary(points)
    assert got is not None
    assert len(got["samples"]) == sync_speed.MAX_POINTS and got["samples"][-1][0] == points[-1][0]
    assert got["peak"] == 200 and got["bytes"] == points[-1][1]


def test_a_run_from_start_to_end(tmp_path):
    path = sync_speed.start("photos", str(tmp_path))
    assert path == str(tmp_path / "bisync-speed" / "photos.log")
    # rclone's log is Kiboto's alone, in a folder of its own on the system disk
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(tmp_path / "bisync-speed").st_mode) == 0o700
    assert sync_speed.rclone_flags(path) == ["--stats=5s", f"--log-file={path}"]
    assert sync_speed.live("photos") is None and sync_speed.live("other") is None

    with open(path, "a", encoding="utf-8") as f:
        f.write(_block("10 MiB", "5.0s"))
        # half a block (and half a line): waits for the next look
        f.write("2026/12/22 10:00:10 INFO  : \nTransferred:   \t   30 MiB / 100 MiB, 30%\nElap")
    first = sync_speed.live("photos")
    assert first is not None and first["bytes"] == 10 * 1024**2 and len(first["samples"]) == 1
    with open(path, "a", encoding="utf-8") as f:
        f.write("sed time:  10.0s\n")
    second = sync_speed.live("photos")
    assert second is not None and second["bytes"] == 30 * 1024**2 and second["now"] == 4 * 1024**2

    text, done = sync_speed.finish("photos")
    assert "Transferred:" in text and done is not None and done["bytes"] == 30 * 1024**2
    assert not os.path.exists(path) and sync_speed.live("photos") is None
    assert sync_speed.finish("photos") == ("", None)


def test_a_long_log_is_read_from_its_end(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_speed, "READ_LIMIT", 400)
    path = sync_speed.start("big", str(tmp_path))
    with open(path, "a", encoding="utf-8") as f:
        f.write("INFO  : - Path1    File is new - x.txt\n" * 200 + _block("8 MiB", "5s") + _block("9 MiB", "10s"))
    got = sync_speed.live("big")
    assert got is not None and got["bytes"] == 9 * 1024**2
    # the file gone under it (or a shorter one): no speed, no error
    os.unlink(path)
    assert sync_speed.live("big") == got
    sync_speed.drop("big")
    sync_speed.drop("big")
    assert sync_speed.live("big") is None


def test_only_a_pair_id_names_a_log(tmp_path):
    for bad in ("../x", "", "A", "a/b", "x" * 60):
        with pytest.raises(ValueError):
            sync_speed.start(bad, str(tmp_path))
    assert not (tmp_path / "bisync-speed").exists()


# --- a real run of a pair, rclone stood in for ---------------------------------------------------------------


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(tws, "PAIRS_FILE", str(tmp_path / "pairs.json"))
    monkeypatch.setattr(tws, "WORKDIR", str(tmp_path / "work"))
    monkeypatch.setattr(tws, "RCLONE_CONFIG_FILE", str(tmp_path / "rclone.conf"))
    monkeypatch.setattr(tws, "_blocked", lambda pair: None)
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: {"t": str(tmp_path)})
    monkeypatch.setattr(tws, "_RUNNING", set())
    (tmp_path / "nas").mkdir()
    tws.save_pair("photos", "Photos", str(tmp_path / "nas"), "cloud:photos", check=lambda s: s)
    tws._update("photos", state="active", baseline=True, direction="push")
    return tmp_path


def _rclone(log: str, code: int = 0, printed: str = "", seen: list | None = None):
    """Stands in for rclone: writes `log` into its --log-file (as the real one does with -v), prints `printed`."""

    def run(cmd, **kw):
        if seen is not None:
            seen.append(list(cmd))
        where = [c.split("=", 1)[1] for c in cmd if c.startswith("--log-file=")]
        if where:
            # while it runs, Sync Hub sees how fast it goes
            with open(where[0], "a", encoding="utf-8") as f:
                f.write(log)
            if seen is not None:
                seen.append(sync_speed.live("photos"))
        return subprocess.CompletedProcess(cmd, code, printed, "")

    return run


def test_a_run_keeps_its_speed_in_the_history(store):
    seen: list[Any] = []
    log = LOG + "2026/12/22 10:00:16 INFO  : a.txt: Copied (new)\n"
    pair = tws.run_now("photos", run=_rclone(log, seen=seen))
    cmd, during = seen
    assert cmd[-2] == "--stats=5s" and cmd[-1] == f"--log-file={store / 'bisync-speed' / 'photos.log'}"
    assert during is not None and during["bytes"] == 35 * 1024**2
    # what rclone wrote to its log counts as before (it no longer prints it)
    assert pair["last_result"] == "ok" and pair["last_summary"]["to_remote"] == 1
    assert pair["last_summary"]["bytes_transferred"] == 35 * 1024**2
    # the pair's own record has no graph and nothing of the run's text
    assert not {"speed", "_text", "_code"} & set(pair["last_summary"])
    run = tws.list_history()[0]
    assert run["speed"]["peak"] == 4 * 1024**2 and run["speed"]["bytes"] == 35 * 1024**2
    assert len(run["speed"]["samples"]) == 3
    assert not os.path.exists(store / "bisync-speed" / "photos.log")
    # Sync Hub's answer for the run (the model keeps it)
    out = api.SyncRunHistoryItemOut(**run)
    assert out.speed is not None and out.speed.peak == 4 * 1024**2


def test_a_failed_run_says_the_error_from_its_log(store):
    log = _block("1 MiB", "5s") + "2026/12/22 10:00:06 ERROR : a.txt: Failed to copy: quota exceeded\n"
    pair = tws.run_now("photos", run=_rclone(log, code=1))
    assert pair["last_result"].endswith("Failed to copy: quota exceeded")
    assert tws.list_history()[0]["status"] == "error" and tws.list_history()[0]["speed"]["bytes"] == 1024**2


def test_a_mass_delete_in_the_log_still_stops_the_pair(store):
    pair = tws.run_now("photos", run=_rclone("ERROR : too many deletes - 50 > 25\n", code=7))
    assert pair["state"] == "previewed" and "Check the preview" in pair["last_result"]
    # no stats before it stopped: no graph
    assert "speed" not in tws.list_history()[0]


def test_a_run_with_an_empty_log_and_a_stopped_rclone(store):
    pair = tws.run_now("photos", run=_rclone("", code=0, printed="Transferred: 2 KiB / 2 KiB, 100%\n"))
    assert pair["last_summary"]["bytes_transferred"] == 2048 and "speed" not in tws.list_history()[0]

    def broken(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)

    with pytest.raises(subprocess.TimeoutExpired):
        tws.run_now("photos", run=broken)
    assert not os.path.exists(store / "bisync-speed" / "photos.log") and sync_speed.live("photos") is None


def test_a_dry_run_and_a_friends_folder_run_as_before(store):
    seen: list[Any] = []
    tws.preview("photos", run=_rclone("", seen=seen))
    tws.execute(tws.get_pair("photos"), False, run=_rclone("", seen=seen))
    assert all(not any(str(c).startswith(("--stats", "--log-file")) for c in cmd) for cmd in seen)
    assert not (store / "bisync-speed").exists()


# --- the Sync window's overview: a running pair's speed so far ------------------------------------------------


def test_the_overview_says_how_fast_a_running_pair_goes(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "pool" / "nas").mkdir(parents=True)
    (data / "rclone.conf").write_text("[cloud]\ntype = drive\n", encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone.conf"))
    monkeypatch.setattr(tws, "PAIRS_FILE", str(data / "two_way_sync.json"))
    monkeypatch.setattr(tws, "_RUNNING", {"photos"})
    monkeypatch.setattr(path_access, "indexed_path_checker", lambda principal, write=False: lambda _p: True)
    tws.save_pair("photos", "Photos", str(tmp_path / "pool" / "nas"), "cloud:photos", check=lambda s: s)
    tws.save_pair("docs", "Docs", str(tmp_path / "pool" / "nas"), "cloud:docs", check=lambda s: s)
    path = sync_speed.start("photos", str(data))
    Path(path).write_text(LOG, encoding="utf-8")
    admin = AuthenticatedPrincipal({"user_id": "sam", "username": "sam", "role_id": "admin", "scopes": ["*"]})
    pairs = {p["id"]: p for p in sync_hub.get_overview(admin)["cloud_pairs"]}
    assert pairs["photos"]["speed"]["now"] == 1024**2 and pairs["docs"]["speed"] is None
    out = api.CloudPairOut(**pairs["photos"])
    assert out.speed is not None and out.speed.samples[-1] == [15.0, float(1024**2)]
    # only numbers: no file names, folders or anything rclone logged
    assert set(pairs["photos"]["speed"]) == {
        "samples",
        "now",
        "average",
        "peak",
        "bytes",
        "seconds",
        "every",
        "started_at",
    }
    assert "a.txt" not in repr(pairs["photos"]["speed"])
    sync_speed.drop("photos")
