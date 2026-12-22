"""FEAT-06: two-way sync with conflict copies and a dry run first. The rclone tests run the real
rclone bisync between two local folders, so the parsing is checked against its real output."""

import os
import shutil
import time

import pytest

from backend import rclone_bin
from backend.services import two_way_sync as tws

HAVE_RCLONE = shutil.which(rclone_bin.path()) is not None  # Kiboto's own rclone (SFTP-1)
REAL_BLOCKED = tws._blocked


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(tws, "PAIRS_FILE", str(tmp_path / "pairs.json"))
    monkeypatch.setattr(tws, "WORKDIR", str(tmp_path / "work"))
    monkeypatch.setattr(tws, "RCLONE_CONFIG_FILE", str(tmp_path / "rclone.conf"))
    monkeypatch.setattr(tws, "_blocked", lambda pair: None)
    # the test's folder is a shared folder: a pair's folder is held from it at each run (secfix-6)
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: {"t": str(tmp_path)})
    tws._RUNNING.clear()
    return tmp_path


def _sides(tmp_path):
    a, b = tmp_path / "nas", tmp_path / "cloud"
    a.mkdir()
    b.mkdir()
    return a, b


def _pair(store, a, b, **kw):
    # the cloud side is a plain folder here; the API only accepts remote:path
    return tws.save_pair("photos", "Photos", str(a), "cloud:photos", check=lambda s: s, **kw) and tws._update(
        "photos", remote=str(b)
    )


def test_saving_checks_both_sides(store):
    with pytest.raises(ValueError, match="lowercase"):
        tws.save_pair("Bad Id", "x", "/a", "r:b", check=lambda s: s)
    with pytest.raises(ValueError, match="folder on this NAS"):
        tws.save_pair("p", "x", "r:a", "r:b", check=lambda s: s)
    with pytest.raises(ValueError, match="cloud folder"):
        tws.save_pair("p", "x", "/a", "/b", check=lambda s: s)
    p = tws.save_pair("p", "", "/a", "r:b", every_hours=500, max_delete=0, check=lambda s: s)
    assert p["name"] == "p" and p["every_hours"] == 168 and p["max_delete"] == 25 and p["state"] == "new"


def test_a_new_place_means_a_new_preview_and_first_run(store):
    tws.save_pair("p", "x", "/a", "r:b", check=lambda s: s)
    tws._update("p", state="active", baseline=True, preview={"ok": True})
    kept = tws.save_pair("p", "renamed", "/a", "r:b", check=lambda s: s)
    assert kept["state"] == "active" and kept["baseline"] is True
    moved = tws.save_pair("p", "renamed", "/a", "r:other", check=lambda s: s)
    assert moved["state"] == "new" and moved["baseline"] is False and moved["preview"] is None


def test_the_command(monkeypatch):
    pair = {"local": "/mnt/user/a", "remote": "r:b", "max_delete": 10}
    monkeypatch.setattr(rclone_bin, "version", lambda binary="": (1, 75, 0))
    cmd = tws.command(pair, dry_run=True)
    assert cmd[:4] == [rclone_bin.path(), "bisync", "/mnt/user/a", "r:b"] and "--resync" in cmd and "--dry-run" in cmd
    assert cmd[cmd.index("--conflict-suffix") + 1] == "path" and cmd[cmd.index("--conflict-loser") + 1] == "pathname"
    # an older rclone has no such flags, and would refuse the whole run if given them
    monkeypatch.setattr(rclone_bin, "version", lambda binary="": (1, 60, 1))
    assert "--conflict-loser" not in tws.command(pair, dry_run=True)
    assert cmd[cmd.index("--max-delete") + 1] == "10"
    assert "--resync" not in tws.command({**pair, "baseline": True}, dry_run=False)


def test_parse_normal_run_output():
    text = """
INFO  : Path1 checking for diffs
INFO  : - Path1    File is new                         - a.txt
INFO  : Applying changes
INFO  : - Path1    Queue copy to Path2                 - {path2/}a.txt
INFO  : - Path2    Queue copy to Path1                 - {path1/}b.txt
INFO  : - Path2    Queue delete                        - {path2/}old.txt
NOTICE: - WARNING  New or changed in both paths        - both.txt
"""
    s = tws.parse(text)
    assert (s["to_remote"], s["to_local"], s["delete_remote"], s["delete_local"], s["conflicts"]) == (1, 1, 1, 0, 1)
    assert s["files"]["to_remote"] == ["a.txt"] and s["too_many_deletes"] is False
    assert tws.parse("ERROR : Safety abort: too many deletes (>25%, 3 of 4)")["too_many_deletes"] is True


def test_parse_the_output_of_newer_rclone():
    """rclone 1.66 and later (Kiboto's own, SFTP-1) word a --resync dry run differently."""
    text = """
INFO  : Copying Path2 files to Path1
INFO  : - Path2    Resync is copying files to         - Path1
NOTICE: only-cloud.txt: Skipped copy as --dry-run is set (size 5)
INFO  : - Path1    Resync is copying files to         - Path2
NOTICE: only-here.txt: Skipped copy as --dry-run is set (size 3)
NOTICE: both.txt: Skipped copy (or update modification time) as --dry-run is set (size 9)
INFO  : Resync updating listings
"""
    s = tws.parse(text)
    assert s["files"]["to_local"] == ["only-cloud.txt"]
    assert s["files"]["to_remote"] == ["only-here.txt", "both.txt"]


def test_approve_needs_a_good_recent_preview(store):
    tws.save_pair("p", "x", "/a", "r:b", check=lambda s: s)
    with pytest.raises(ValueError, match="preview first"):
        tws.approve("p")
    tws._update("p", state="previewed", preview={"ok": True, "at": time.time() - 2 * 86400})
    with pytest.raises(ValueError, match="more than a day old"):
        tws.approve("p")
    tws._update("p", preview={"ok": True, "at": time.time()})
    assert tws.approve("p")["state"] == "active"
    with pytest.raises(KeyError):
        tws.approve("nope")


def test_nothing_runs_unapproved_or_blocked(store, monkeypatch):
    tws.save_pair("p", "x", "/a", "r:b", check=lambda s: s)
    with pytest.raises(ValueError, match="approve"):
        tws.run_now("p", run=lambda *a, **k: pytest.fail("ran"))
    tws._update("p", state="active")
    monkeypatch.setattr(tws, "_blocked", lambda pair: "Writes are frozen by the ransomware guard")
    assert tws.run_now("p", run=lambda *a, **k: pytest.fail("ran"))["last_result"].startswith("Writes are frozen")


def test_run_due_and_delete(store):
    tws.save_pair("p", "x", "/a", "r:b", every_hours=1, check=lambda s: s)
    tws.save_pair("q", "y", "/a", "r:c", check=lambda s: s)
    tws._update("p", state="active", last_run=time.time() - 7200)
    tws._update("q", state="active", last_run=time.time())
    started = []
    assert tws.run_due(start=started.append) == ["p"] and started == ["p"]
    tws._RUNNING.add("p")
    assert tws.run_due(start=started.append) == []
    assert tws.delete_pair("q") and not tws.delete_pair("q")
    assert [p["id"] for p in tws.list_pairs()] == ["p"] and tws.list_pairs()[0]["running"] is True


@pytest.mark.skipif(not HAVE_RCLONE, reason="needs rclone")
def test_real_bisync_preview_first_run_and_conflict_copies(store):
    a, b = _sides(store)
    (a / "only-here.txt").write_text("nas")
    (b / "only-cloud.txt").write_text("cloud")
    _pair(store, a, b)

    p = tws.preview("photos")
    assert p["ok"] and p["first_run"] is True
    assert "only-here.txt" in p["files"]["to_remote"] and "only-cloud.txt" in p["files"]["to_local"]
    assert not (b / "only-here.txt").exists()  # a dry run changes nothing
    tws.approve("photos")

    first = tws.run_now("photos")
    assert first["last_result"] == "ok" and first["baseline"] is True
    assert (b / "only-here.txt").read_text() == "nas" and (a / "only-cloud.txt").read_text() == "cloud"

    # changed on both sides since the last run: both versions are kept
    time.sleep(1.1)
    (a / "only-here.txt").write_text("nas v2")
    (b / "only-here.txt").write_text("cloud v2")
    (b / "new-in-cloud.txt").write_text("hello")
    second = tws.run_now("photos")
    assert second["last_result"] == "ok", second.get("last_summary")
    assert second["last_summary"]["conflicts"] == 1
    names = set(os.listdir(a))
    sep = "." if (rclone_bin.version() or (0, 0, 0)) >= tws.CONFLICT_FLAGS_SINCE else ".."
    assert {f"only-here.txt{sep}path1", f"only-here.txt{sep}path2", "new-in-cloud.txt"} <= names


@pytest.mark.skipif(not HAVE_RCLONE, reason="needs rclone")
def test_real_bisync_stops_on_a_mass_delete(store, monkeypatch):
    a, b = _sides(store)
    for i in range(8):
        (a / f"f{i}.txt").write_text(str(i))
    _pair(store, a, b, max_delete=25)
    tws.preview("photos")
    tws.approve("photos")
    assert tws.run_now("photos")["last_result"] == "ok"
    for i in range(6):  # 75% gone on this side, say by mistake or ransomware
        os.remove(a / f"f{i}.txt")
    sent = []
    monkeypatch.setattr(tws, "_notify", lambda pair, msg: sent.append(msg))
    out = tws.run_now("photos")
    assert out["state"] == "previewed" and "more than 25%" in out["last_result"] and sent
    assert len(os.listdir(b)) == 8  # nothing was deleted in the cloud


def test_blocked_checks(monkeypatch):
    from backend.services import rag_standby, ransomware_guard

    pair = {"local": "/mnt/user/photos"}
    monkeypatch.setattr(ransomware_guard, "writes_frozen", lambda: True)
    assert "frozen" in REAL_BLOCKED(pair)
    monkeypatch.setattr(ransomware_guard, "writes_frozen", lambda: False)
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda p: True)
    assert "asleep" in REAL_BLOCKED(pair)
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda p: False)
    assert REAL_BLOCKED(pair) is None

    # a check that can't answer doesn't block the sync (ARC-01: logged, not silent)
    def broken(*a):
        raise OSError("no such device")

    def missing():
        raise ImportError("no guard")

    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", broken)
    monkeypatch.setattr(ransomware_guard, "writes_frozen", missing)
    assert REAL_BLOCKED(pair) is None


def test_api(client, auth_headers, store, monkeypatch):
    from backend.services import rclone_engine

    class Eng:
        def checked_location(self, spec, confine_local=True):
            return spec

    monkeypatch.setattr(rclone_engine, "get_rclone_engine", lambda: Eng())
    from backend.services import app_catalog

    monkeypatch.setattr(app_catalog, "share_mounts", lambda: {"docs": "/mnt/user/docs"})
    body = {"id": "docs", "name": "Docs", "local": "/mnt/user/docs", "remote": "gdrive:docs"}
    for above in ("/mnt/user", "/mnt/user/appdata", "/mnt/cache"):  # it deletes here what the cloud lost
        assert client.put("/api/sync/pairs", json={**body, "local": above}, headers=auth_headers).status_code == 400
    assert client.put("/api/sync/pairs", json=body, headers=auth_headers).json()["state"] == "new"
    assert client.put("/api/sync/pairs", json={**body, "local": "gdrive:x"}, headers=auth_headers).status_code == 400
    assert client.get("/api/sync/pairs", headers=auth_headers).json()["pairs"][0]["id"] == "docs"
    monkeypatch.setattr(tws, "preview", lambda pid: {"ok": True, "at": time.time()})
    assert client.post("/api/sync/pairs/docs/preview", headers=auth_headers).json()["ok"] is True
    assert client.post("/api/sync/pairs/docs/approve", headers=auth_headers).status_code == 400
    assert client.post("/api/sync/pairs/docs/run", headers=auth_headers).status_code == 400
    assert client.post("/api/sync/pairs/nope/approve", headers=auth_headers).status_code == 404
    assert client.delete("/api/sync/pairs/docs", headers=auth_headers).status_code == 200
    assert client.delete("/api/sync/pairs/docs", headers=auth_headers).status_code == 404


def test_what_the_sync_brings_here_follows_the_folder(store, tmp_path, monkeypatch):
    """rclone makes its files as root: it is started with the local folder's group and right to
    write, so the folder's people can change what the sync brought (backend/owned.py)."""
    import subprocess

    from backend import owned

    local = tmp_path / "Photos"
    local.mkdir()
    monkeypatch.setattr(tws, "WORKDIR", str(tmp_path / "bisync"))
    monkeypatch.setattr(owned, "for_helper", lambda folder, ours: {"umask": 0o002, "group": 100, "for": folder})
    pair = {"id": "p", "name": "Photos", "local": str(local), "remote": "cloud:Photos", "max_delete": 25}
    ran = []

    def run(cmd, **how):
        ran.append((cmd[1], how))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert tws._run(pair, True, run)["ok"] is True
    assert ran[-1][0] == "bisync" and "umask" not in ran[-1][1]  # a preview writes nothing
    ran.clear()
    assert tws._run(pair, False, run)["ok"] is True  # a first run: the newer files each way, then bisync
    assert [name for name, _how in ran] == ["copy", "copy", "bisync"]
    for _name, how in ran:
        assert (how["umask"], how["group"], how["for"]) == (0o002, 100, str(local))
    assert oct(os.stat(tmp_path / "bisync").st_mode & 0o777) == "0o700"


def test_on_kiboto_os_what_the_sync_brought_goes_to_the_folders_people(monkeypatch, tmp_path):
    """There rclone runs as Kiboto's own user: what it brought kept that user's group, and the
    folder's people could only read it."""
    from types import SimpleNamespace

    from backend import owned, runtime
    from backend.services import two_way_sync as tws

    handed = []
    monkeypatch.setattr(owned, "give_back", lambda top, keep_out=None: handed.append(top) or {"seen": 1, "given": 1})
    monkeypatch.setattr(tws, "WORKDIR", str(tmp_path / "work"))
    monkeypatch.setattr(tws, "command", lambda pair, dry_run: ["rclone"])

    def ran(cmd, **kw):
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    pair = {"local": str(tmp_path / "family"), "baseline": True}
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    tws._run(pair, True, ran)  # a preview changes nothing
    assert handed == []
    tws._run(pair, False, ran)
    assert handed == [str(tmp_path / "family")]
    monkeypatch.setattr(runtime, "without_root", lambda: False)
    tws._run(pair, False, ran)
    assert handed == [str(tmp_path / "family")]


def test_rclone_s_coloured_resync_lines_still_say_which_way_files_go():
    # rclone 1.76 colours the phase lines of a --resync; the files under each still count
    text = (
        "NOTICE: - \x1b[34mPath2\x1b[0m    \x1b[35mResync is copying files to\x1b[0m         - \x1b[36mPath1\x1b[0m\n"
        "NOTICE: only-cloud.txt: Skipped copy as --dry-run is set (size 6)\n"
        "NOTICE: - \x1b[36mPath1\x1b[0m    \x1b[35mResync is copying files to\x1b[0m         - \x1b[36mPath2\x1b[0m\n"
        "NOTICE: only-here.txt: Skipped copy as --dry-run is set (size 4)\n"
    )
    out = tws.parse(text)
    assert out["files"] == {"to_local": ["only-cloud.txt"], "to_remote": ["only-here.txt"]}
