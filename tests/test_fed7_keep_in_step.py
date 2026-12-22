"""Friends' Kiboto F7 (ADR 0028): a friend's folder kept in step here.

Proven here: nothing runs until an administrator sets it up, sees its dry run and starts it; the copy lives
only in one of this box's shared folders (never a private, encrypted or system folder, never through a
link, never inside another friend's copy); a folder given to change is a two-way sync, one given to read a
one-way pull that deletes here at most max_delete per cent; a file changed on both boxes is kept twice, the
friend's version beside this box's under the friend's box's name (`report (cellar, 2026-12-22).odt`), so
nothing is lost and the sync then finds both sides the same; every rclone run of it carries the friend
flags (the folder server keeps file times; the relay can end it); stopping the share, making it read only,
unpairing and blocking stop it at once and say why, and the relay refuses its requests from then on; each
run is a job of the normal shape. The rclone tests at the end run the real rclone where there is one."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend import rclone_bin
from backend.services import fed_folders_in, fed_folders_sync, peer_link, two_way_sync
from backend.services.peer_link import LinkError

SID = "a1b2c3d4e5f60718"
PEER = "eeeeeeeeeeeeeeee"
HAVE_RCLONE = shutil.which(rclone_bin.path()) is not None


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.pool = tmp_path / "pool"
        self.photos = self.pool / "Photos"
        self.photos.mkdir(parents=True)
        (self.pool / "appdata").mkdir()
        self.there = tmp_path / "there"  # the friend's folder, as rclone sees it through the relay
        self.there.mkdir()
        self.audit: list[tuple[str, str]] = []
        self.on = True
        self.blocked: set[str] = set()
        monkeypatch.setattr(fed_folders_sync, "FILE", str(tmp_path / "fed" / "folders_sync.json"))
        monkeypatch.setattr(fed_folders_in, "FILE", str(tmp_path / "fed" / "folders_in.json"))
        monkeypatch.setattr(two_way_sync, "PAIRS_FILE", str(tmp_path / "sync" / "two_way_sync.json"))
        monkeypatch.setattr(two_way_sync, "WORKDIR", str(tmp_path / "sync" / "bisync"))
        monkeypatch.setattr(two_way_sync, "_blocked", lambda pair: None)
        monkeypatch.setattr(two_way_sync, "current_bwlimit_spec", lambda: "")
        monkeypatch.setattr(two_way_sync, "_notify", lambda pair, msg: None)
        monkeypatch.setattr(two_way_sync, "_log_finished", lambda pair: None)
        monkeypatch.setattr(peer_link, "friends_enabled", lambda: self.on)
        monkeypatch.setattr(peer_link, "link", lambda peer: {"box_pub": "pub-cellar", "name": "cellar"})
        monkeypatch.setattr(peer_link, "is_blocked", lambda pub: pub in self.blocked)
        monkeypatch.setattr(peer_link, "audit", lambda e, d, a: self.audit.append((e, d)))
        monkeypatch.setattr(fed_folders_sync, "_relay", lambda: None)
        # the friend's cloud folder here (F6's own tests prove it): kept as it is
        monkeypatch.setattr(fed_folders_in, "_still_there", lambda folder: True)
        monkeypatch.setattr(fed_folders_in, "_update", lambda folder: None)
        monkeypatch.setattr(fed_folders_in, "_remove", lambda folder: None)
        shares = [{"name": "Photos", "path": str(self.photos)}, {"name": "appdata", "path": str(self.pool / "appdata")}]
        monkeypatch.setattr("backend.services.share_access.known_shares", lambda: shares)
        monkeypatch.setattr("backend.services.fed_folders._known", lambda: {s["name"]: s["path"] for s in shares})
        monkeypatch.setattr(
            "backend.services.shared_folders.in_a_shared_folder",
            lambda path: os.path.realpath(path).startswith(os.path.realpath(self.photos)),
        )
        self.given("write")

    def given(self, level, away=None):
        os.makedirs(os.path.dirname(fed_folders_in.FILE), exist_ok=True)
        folder = {"id": SID, "peer": PEER, "name": "Holiday", "level": level, "box": "cellar"}
        folder.update(remote="Holiday-cellar", away_since=away)
        with open(fed_folders_in.FILE, "w") as f:
            json.dump({"folders": [folder]}, f)
        return folder


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


class Rclone:
    """Stands in for rclone: the friend's folder is env.there ("Holiday-cellar:" in a command)."""

    def __init__(self, env, conflicts=(), fail=()):
        self.env = env
        self.cmds: list[list[str]] = []
        self.conflicts = list(conflicts)
        self.fail = set(fail)
        self.kwargs: list[dict] = []

    def where(self, spec):
        return str(self.env.there / spec.split(":", 1)[1]) if spec.startswith("Holiday-cellar:") else spec

    def __call__(self, cmd, timeout, **kw):
        self.cmds.append(list(cmd))
        self.kwargs.append(kw)
        res = self.answer(cmd, kw)
        out = kw.get("stdout")
        if isinstance(out, int) and res.stdout:  # as rclone does: written to the pipe it was given
            os.write(out, res.stdout.encode())
            res = subprocess.CompletedProcess(cmd, res.returncode, None, res.stderr)
        return res

    def answer(self, cmd, kw):
        verb = cmd[1]
        args = [a for a in cmd[2:] if not a.startswith("-")]
        if verb in self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "ERROR : failed")
        if verb == "lsjson":
            root = self.where(args[0])
            if os.path.isfile(root):
                stamp = datetime.fromtimestamp(int(os.path.getmtime(root)), UTC).isoformat().replace("+00:00", "Z")
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps([{"Path": os.path.basename(root), "ModTime": stamp}]), ""
                )
            items = []
            for base, _dirs, files in os.walk(root):
                for name in files:
                    full = os.path.join(base, name)
                    items.append({"Path": os.path.relpath(full, root), "Size": os.path.getsize(full)})
            return subprocess.CompletedProcess(cmd, 0, json.dumps(items), "")
        if verb == "cat":
            with open(self.where(args[0]), "rb") as f:
                os.write(kw["stdout"], f.read())
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if verb == "rcat":
            dst = self.where(args[0])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                while chunk := os.read(kw["stdin"], 65536):
                    f.write(chunk)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if verb == "bisync" and "--dry-run" in cmd:
            lines = [f"NOTICE: - WARNING  New or changed in both paths        - {c}" for c in self.conflicts]
            return subprocess.CompletedProcess(cmd, 0, "\n".join(lines), "")
        return subprocess.CompletedProcess(cmd, 0, "Transferred:   0 B / 0 B", "")

    def verbs(self):
        return [c[1] for c in self.cmds]


def _keep(env, sub="Holiday (cellar)"):
    return fed_folders_sync.setup(SID, "Photos", sub, actor="sam")


# --- setting it up ------------------------------------------------------------------------------------------------
def test_nothing_until_set_up_and_only_in_a_shared_folder(env, tmp_path):
    assert fed_folders_sync.shown() == [] and fed_folders_sync.tick(1e12) == []
    env.on = False
    with pytest.raises(LinkError) as e:
        _keep(env)
    assert e.value.key == "off"
    env.on = True
    with pytest.raises(LinkError) as e:
        fed_folders_sync.setup("ffffffffffffffff", "Photos", "x")
    assert e.value.key == "not_found"
    for target, sub, key in (
        ("appdata", "", "folder_refused"),
        ("Nope", "", "folder_refused"),
        ("Photos", "../out", "folder_bad"),
        ("Photos", "a/b/c/d/e", "folder_bad"),
        ("Photos", ".recyclebin", "folder_bad"),
    ):
        with pytest.raises(LinkError) as e:
            fed_folders_sync.setup(SID, target, sub)
        assert e.value.key == key, (target, sub)
    os.symlink(tmp_path, env.photos / "away")
    with pytest.raises(LinkError) as e:
        fed_folders_sync.setup(SID, "Photos", "away/x")
    assert e.value.key == "folder_bad"
    (env.photos / "afile").write_text("x")
    with pytest.raises(LinkError) as e:
        fed_folders_sync.setup(SID, "Photos", "afile")
    assert e.value.key == "folder_bad"
    rec = _keep(env)
    assert rec["direction"] == "two-way" and rec["state"] == "new" and rec["target"] == "Photos"
    assert (env.photos / "Holiday (cellar)").is_dir()
    assert env.audit[-1][0] == "federation.folder_sync_on"
    with pytest.raises(LinkError) as e:  # nothing runs before its dry run was seen and started
        fed_folders_sync.run_now(SID)
    assert e.value.key == "sync_preview"


def test_another_friends_copy_is_never_inside_or_around_it(env):
    _keep(env, "Friends/Holiday")
    other = dict(env.given("write"), id="0000000000000001")
    with open(fed_folders_in.FILE, "w") as f:
        json.dump({"folders": [env.given("write"), other]}, f)
    for sub in ("Friends", "Friends/Holiday/inner", "Friends/Holiday"):
        with pytest.raises(LinkError) as e:
            fed_folders_sync.setup(other["id"], "Photos", sub)
        assert e.value.key == "folder_taken"
    assert fed_folders_sync.setup(other["id"], "Photos", "Friends/Other")["share"] == other["id"]


def test_a_folder_given_to_read_is_a_pull_and_the_numbers_are_bounded(env):
    env.given("read")
    rec = fed_folders_sync.setup(SID, "Photos", "", every_hours=900, max_delete=0, limit_mb_s=0.01)
    assert rec["direction"] == "pull" and rec["every_hours"] == 168 and rec["max_delete"] == 1
    assert rec["limit_mb_s"] == 0.1
    assert fed_folders_sync.setup(SID, "Photos", "", limit_mb_s="x")["limit_mb_s"] == 0


# --- the dry run, starting, running ------------------------------------------------------------------------------
def test_dry_run_shows_files_kept_twice_with_the_boxs_name(env):
    _keep(env)
    here = env.photos / "Holiday (cellar)"
    (here / "report.odt").write_text("mine, longer")
    (env.there / "report.odt").write_text("theirs")
    (env.there / "same.txt").write_text("x")
    (here / "same.txt").write_text("y")  # the same size: the first run takes it as the same file
    rc = Rclone(env)
    p = fed_folders_sync.preview(SID, run=rc)
    day = time.strftime("%Y-%m-%d")
    assert p["ok"] and p["first_run"] and p["conflicts"] == 1
    assert p["kept_both"] == [{"path": "report.odt", "copy": f"report (cellar, {day}).odt"}]
    assert "--dry-run" in rc.cmds[0] and "--resync" in rc.cmds[0]
    assert "--webdav-vendor=rclone" in rc.cmds[0] and f"--header=X-Kiboto-Sync: friend-{SID}" in rc.cmds[0]
    assert "--size-only" in rc.cmds[0]
    assert not (here / f"report (cellar, {day}).odt").exists()  # a dry run changes nothing
    [shown] = fed_folders_sync.shown()
    assert shown["state"] == "previewed" and shown["preview"]["kept_both"] == p["kept_both"]
    assert two_way_sync.list_history()[0]["kind"] == "preview"


def test_starting_needs_a_fresh_good_dry_run(env, monkeypatch):
    _keep(env)
    with pytest.raises(LinkError) as e:
        fed_folders_sync.approve(SID)
    assert e.value.key == "sync_preview"
    fed_folders_sync.preview(SID, run=Rclone(env))
    real = time.time
    monkeypatch.setattr(fed_folders_sync.time, "time", lambda: real() + 2 * 86400)
    with pytest.raises(LinkError):
        fed_folders_sync.approve(SID)
    monkeypatch.setattr(fed_folders_sync.time, "time", real)
    assert fed_folders_sync.approve(SID, "sam")["state"] == "active"
    assert env.audit[-1][0] == "federation.folder_sync_started"


def _active(env):
    _keep(env)
    fed_folders_sync.preview(SID, run=Rclone(env))
    fed_folders_sync.approve(SID)


def test_first_run_keeps_both_then_syncs(env):
    _active(env)
    here = env.photos / "Holiday (cellar)"
    (here / "docs").mkdir()
    (here / "docs" / "report.odt").write_text("mine, longer")
    (env.there / "docs").mkdir()
    (env.there / "docs" / "report.odt").write_text("theirs")
    rc = Rclone(env)
    rec = fed_folders_sync.run_once(SID, run=rc)
    day = time.strftime("%Y-%m-%d")
    copy = f"docs/report (cellar, {day}).odt"
    assert (here / copy).read_text() == "theirs"  # the friend's version, kept here under its box's name
    assert (env.there / "docs" / "report.odt").read_text() == "mine, longer"  # this box's, over theirs
    assert rec["last_result"] == "ok" and rec["baseline"] is True
    assert rec["last_summary"]["kept_both"] == [{"path": "docs/report.odt", "copy": copy}]
    assert rc.verbs() == ["lsjson", "lsjson", "cat", "rcat", "lsjson", "copy", "copy", "bisync"]
    bisync = rc.cmds[-1]
    assert "--resync" in bisync and "--size-only" in bisync and "--webdav-vendor=rclone" in bisync
    assert all("--webdav-vendor=rclone" in c for c in rc.cmds)
    copies = rc.cmds[2:5]  # one named file: never filters (rclone refuses them)
    assert not any(a.startswith("--exclude") or a.startswith("--filter") for c in copies for a in c)
    assert isinstance(rc.kwargs[2]["stdout"], int) and isinstance(rc.kwargs[3]["stdin"], int)  # files held here
    # this box's copy then has the time the friend's box gave it, so the sync finds the two the same
    assert int((here / "docs" / "report.odt").stat().st_mtime) == int(
        (env.there / "docs" / "report.odt").stat().st_mtime
    )


def test_a_later_run_keeps_both_for_what_changed_on_both(env):
    _active(env)
    fed_folders_sync.run_once(SID, run=Rclone(env))
    here = env.photos / "Holiday (cellar)"
    (here / "a.txt").write_text("mine")
    (env.there / "a.txt").write_text("theirs!")
    (here / f"a (cellar, {time.strftime('%Y-%m-%d')}).txt").write_text("taken")
    rc = Rclone(env, conflicts=["a.txt", "../escape.txt"])
    rec = fed_folders_sync.run_once(SID, run=rc)
    day = time.strftime("%Y-%m-%d")
    assert rec["last_summary"]["kept_both"] == [{"path": "a.txt", "copy": f"a (cellar, {day}, 2).txt"}]
    assert (here / f"a (cellar, {day}, 2).txt").read_text() == "theirs!"
    assert rc.verbs() == ["bisync", "cat", "rcat", "lsjson", "bisync"]
    assert "--dry-run" in rc.cmds[0] and "--dry-run" not in rc.cmds[-1]
    assert "--resync" not in rc.cmds[-1] and "--size-only" not in rc.cmds[-1]


def test_a_copy_that_fails_stops_the_run_before_the_sync(env):
    _active(env)
    (env.photos / "Holiday (cellar)" / "r.txt").write_text("mine, longer")
    (env.there / "r.txt").write_text("x")
    rc = Rclone(env, fail={"cat"})
    rec = fed_folders_sync.run_once(SID, run=rc)
    assert "could not be fetched" in rec["last_result"] and "bisync" not in rc.verbs()
    assert sorted(os.listdir(env.photos / "Holiday (cellar)")) == ["r.txt"]  # no half copy left
    rc = Rclone(env, fail={"lsjson"})
    assert fed_folders_sync.run_once(SID, run=rc)["last_result"] == "The friend's folder could not be listed."


def test_a_pull_deletes_here_at_most_its_share(env):
    env.given("read")
    fed_folders_sync.setup(SID, "Photos", "Copy", max_delete=25)
    here = env.photos / "Copy"
    for i in range(8):
        (here / f"f{i}.txt").write_text("x")

    def dry(cmd, timeout, **kw):
        out = "\n".join(f"NOTICE: f{i}.txt: Skipped delete as --dry-run is set" for i in range(3))
        return subprocess.CompletedProcess(cmd, 0, out, "")

    p = fed_folders_sync.preview(SID, run=dry)
    assert not p["ok"] and p["too_many_deletes"] and p["delete_local"] == 3
    assert fed_folders_sync.shown()[0]["state"] == "new"
    fed_folders_sync._change(SID, state="active")
    rc = Rclone(env)
    fed_folders_sync.run_once(SID, run=rc)
    [cmd] = rc.cmds
    assert cmd[1:4] == ["sync", "Holiday-cellar:", str(here)] and "--max-delete=2" in cmd
    assert "--size-only" not in cmd and "--webdav-vendor=rclone" in cmd


def test_what_a_run_says_when_it_fails(env, monkeypatch):
    _active(env)
    outcomes = iter(
        [
            {"ok": False, "too_many_deletes": True, "error": "too many deletes"},
            {"ok": False, "error": "Bisync critical error: cannot find prior listing; run --resync"},
            {"ok": False, "error": "something else"},
        ]
    )
    monkeypatch.setattr(two_way_sync, "execute", lambda pair, dry, run=None: next(outcomes))
    monkeypatch.setattr(fed_folders_sync, "keep_both", lambda rec, pair, runner, **kw: ([], ""))
    rec = fed_folders_sync.run_once(SID)
    assert rec["state"] == "previewed" and rec["last_result"].startswith("Stopped: more than 25%")
    fed_folders_sync._change(SID, state="active")
    rec = fed_folders_sync.run_once(SID)
    assert rec["state"] == "new" and not rec["baseline"]
    fed_folders_sync._change(SID, state="active")
    assert fed_folders_sync.run_once(SID)["last_result"] == "something else"
    monkeypatch.setattr(two_way_sync, "blocked", lambda pair: "Writes are frozen by the ransomware guard")
    assert fed_folders_sync.run_once(SID)["last_result"] == "Writes are frozen by the ransomware guard"


def test_its_own_speed_limit_and_sync_hubs_the_lower_wins(monkeypatch):
    pair = {"limit_mb_s": 2}
    monkeypatch.setattr(two_way_sync, "current_bwlimit_spec", lambda: "")
    assert two_way_sync.bwlimit_for(pair) == "2048k" and two_way_sync.bwlimit_for({}) == ""
    monkeypatch.setattr(two_way_sync, "current_bwlimit_spec", lambda: "1024k")
    assert two_way_sync.bwlimit_for(pair) == "1024k" and two_way_sync.bwlimit_for({"limit_mb_s": 0.5}) == "512k"
    monkeypatch.setattr(two_way_sync, "current_bwlimit_spec", lambda: "08:00,4096k 22:00,off")
    assert two_way_sync.bwlimit_for(pair) == "08:00,2048k 22:00,2048k"
    assert two_way_sync.bwlimit_for({"limit_mb_s": "bad"}) == "08:00,4096k 22:00,off"
    assert two_way_sync._lower_rate("weird", 5) == "5k"
    cmd = two_way_sync.command({"local": "/a", "remote": "r:", "direction": "push", "limit_mb_s": 1}, dry_run=False)
    assert "--bwlimit=08:00,1024k 22:00,1024k" in cmd and not any(c.startswith("--max-delete") for c in cmd)


def test_the_copys_name(tmp_path):
    (tmp_path / "x (Den's box, 2026-12-20).txt").write_text("")
    assert fed_folders_sync.copy_name(str(tmp_path), "report.odt", "Den's box", "2026-12-20") == (
        "report (Den's box, 2026-12-20).odt"
    )
    assert fed_folders_sync.copy_name(str(tmp_path), "x.txt", "Den's box", "2026-12-20") == (
        "x (Den's box, 2026-12-20, 2).txt"
    )
    assert fed_folders_sync.copy_name(str(tmp_path), "a/.bashrc", "a/b\x00", "d") == "a/.bashrc (ab, d)"
    long = fed_folders_sync.copy_name(str(tmp_path), "n" * 300 + ".txt", "", "d")
    assert len(os.path.basename(long).encode()) <= 255 and long.endswith("(friend's box, d).txt")


# --- stopping ------------------------------------------------------------------------------------------------------
def test_stopping_the_share_or_read_only_stops_it_at_once(env):
    _active(env)
    fed_folders_in.apply(PEER, "cellar", [{"id": SID, "name": "Holiday", "level": "read"}])
    [s] = fed_folders_sync.shown()
    assert s["stopped"] == "read_only" and s["state"] == "stopped"
    assert fed_folders_in.halted(f"friend-{SID}")
    with pytest.raises(LinkError) as e:
        fed_folders_sync.preview(SID)
    assert e.value.key == "sync_stopped"
    with pytest.raises(LinkError):
        fed_folders_sync.approve(SID)
    # set up again: a one-way pull now, a new dry run first; the relay lets it through again
    rec = fed_folders_sync.setup(SID, "Photos", "Holiday (cellar)")
    assert rec["direction"] == "pull" and rec["state"] == "new" and not rec["stopped"]
    assert not fed_folders_in.halted(f"friend-{SID}")
    fed_folders_in.apply(PEER, "cellar", [])
    assert fed_folders_sync.shown()[0]["stopped"] == "unshared"


def test_a_pull_stays_when_changes_are_allowed_and_says_it_could_be_two_way(env):
    env.given("read")
    fed_folders_sync.setup(SID, "Photos", "")
    fed_folders_in.apply(PEER, "cellar", [{"id": SID, "name": "Holiday", "level": "write"}])
    [s] = fed_folders_sync.shown()
    assert not s["stopped"] and s["can_two_way"]
    fed_folders_sync.on_folder({"id": "ffffffffffffffff"}, "gone")  # not kept in step here: nothing


def test_unpairing_and_blocking_stop_it_and_say_which(env):
    _active(env)
    fed_folders_sync.on_unpair(PEER)
    assert fed_folders_sync.shown()[0]["stopped"] == "unpaired"
    fed_folders_sync.on_unpair(PEER)  # already stopped: kept as it was
    fed_folders_sync.setup(SID, "Photos", "Holiday (cellar)")
    env.blocked.add("pub-cellar")
    fed_folders_sync.on_unpair(PEER)
    assert fed_folders_sync.shown()[0]["stopped"] == "blocked"
    fed_folders_sync._stop_for("ffffffffffffffff", "unshared")  # gone already: nothing


def test_why_it_waits(env):
    _active(env)
    rec = fed_folders_sync.of(SID)
    assert fed_folders_sync.why_not(rec) == ""
    env.given("write", away=time.time())
    assert fed_folders_sync.why_not(rec) == "away" and fed_folders_sync.tick(1e12) == []
    env.given("read")
    assert fed_folders_sync.why_not(rec) == "read_only"
    os.unlink(fed_folders_in.FILE)
    assert fed_folders_sync.why_not(rec) == "unshared"
    env.on = False
    assert fed_folders_sync.why_not(rec) == "off" and fed_folders_sync.tick(1e12) == []


def test_stopping_it_here_keeps_the_copy_and_ends_a_run(env):
    _active(env)
    (env.photos / "Holiday (cellar)" / "kept.txt").write_text("x")
    fed_folders_sync.stop(SID, "sam")
    assert fed_folders_sync.shown() == [] and fed_folders_in.halted(f"friend-{SID}")
    assert (env.photos / "Holiday (cellar)" / "kept.txt").exists()
    assert env.audit[-1][0] == "federation.folder_sync_off"
    with pytest.raises(LinkError):
        fed_folders_sync.stop(SID)
    with pytest.raises(LinkError):
        fed_folders_sync.run_now(SID)
    with pytest.raises(LinkError):
        fed_folders_sync.approve(SID)
    with pytest.raises(LinkError):
        fed_folders_sync.preview(SID)


def test_a_run_stopped_on_the_way_stays_stopped(env, monkeypatch):
    _active(env)

    def execute(pair, dry, run=None):
        fed_folders_sync.on_unpair(PEER)  # unpaired while rclone ran: its requests are refused
        return {"ok": False, "too_many_deletes": True, "error": "too many deletes"}

    monkeypatch.setattr(two_way_sync, "execute", execute)
    monkeypatch.setattr(fed_folders_sync, "keep_both", lambda rec, pair, runner, **kw: ([], ""))
    rec = fed_folders_sync.run_once(SID)
    assert rec["state"] == "stopped" and rec["stopped"] == "unpaired"

    def gone(pair, dry, run=None):
        fed_folders_sync.stop(SID)
        return {"ok": False, "error": "refused"}

    fed_folders_sync.setup(SID, "Photos", "Holiday (cellar)")
    fed_folders_sync._change(SID, state="active")
    monkeypatch.setattr(two_way_sync, "execute", gone)
    assert fed_folders_sync.run_once(SID)["last_result"] == "stopped"


def test_keep_both_ends_when_halted(env):
    _active(env)
    fed_folders_sync.run_once(SID, run=Rclone(env))
    pair = fed_folders_sync.pair_of(fed_folders_sync.of(SID))
    fed_folders_in.halt(pair["id"])
    kept, why = fed_folders_sync.keep_both(fed_folders_sync.of(SID), pair, Rclone(env, conflicts=["a"]))
    assert kept == [] and why == "stopped"
    up_fails = Rclone(env, conflicts=["b.txt"])
    (env.there / "b.txt").write_text("b")
    (env.photos / "Holiday (cellar)" / "b.txt").write_text("mine")
    fed_folders_in.resume(pair["id"])
    real = up_fails.__call__

    def runner(cmd, timeout, **kw):
        if cmd[1] == "rcat":
            return subprocess.CompletedProcess(cmd, 1, "", "")
        return real(cmd, timeout, **kw)

    kept, why = fed_folders_sync.keep_both(fed_folders_sync.of(SID), pair, runner)
    assert why == "b.txt: this box's version could not be sent."
    assert fed_folders_sync.keep_both({}, {"direction": "pull"}, runner) == ([], "")


def test_a_bad_listing_is_none(env):
    pair = {"local": "/x", "remote": "r:", "id": "friend-x", "friend": {}}
    bad = lambda cmd, timeout, **kw: subprocess.CompletedProcess(cmd, 0, "not json", "")  # noqa: E731
    assert fed_folders_sync.differ_now(pair, bad) is None
    odd = lambda cmd, timeout, **kw: subprocess.CompletedProcess(cmd, 0, '{"a": 1}', "")  # noqa: E731
    assert fed_folders_sync.differ_now(pair, odd) == []


# --- jobs and the schedule -------------------------------------------------------------------------------------------
def test_each_run_is_a_job_of_the_normal_shape(env, monkeypatch):
    from backend.api.jobs import JobOut
    from backend.services import jobs

    manager = jobs.JobManager()
    monkeypatch.setattr(jobs, "job_manager", manager)
    _active(env)
    started = []
    monkeypatch.setattr(fed_folders_sync, "_spawn", lambda target, name, *a: started.append((target, a)))
    job_id = fed_folders_sync.run_now(SID, "sam")["job_id"]
    [mine] = [j for j in manager.list(everyone=True)["active"] if j["id"] == job_id]
    JobOut.model_validate(mine)
    assert mine["kind"] == "cloud_sync" and mine["title_id"] == "jobs.t.fedsync" and mine["can_cancel"]
    assert mine["title_params"] == {"folder": "Holiday", "box": "cellar"}
    with pytest.raises(LinkError) as e:
        fed_folders_sync.run_now(SID)
    assert e.value.key == "sync_busy"
    target, args = started[0]
    target(*args, Rclone(env))
    done = manager.finished(job_id)
    JobOut.model_validate(done)
    assert done["status"] == "done" and not fed_folders_sync.shown()[0]["running"]
    # a run that fails, one cancelled, one that can't run now
    for how, want in (("fail", "error"), ("cancel", "cancelled"), ("off", "error")):
        job_id = fed_folders_sync.run_now(SID)["job_id"]
        target, args = started[-1]
        if how == "cancel":
            [j] = [j for j in manager.list(everyone=True)["active"] if j["id"] == job_id]
            assert manager.cancel(job_id, everyone=True)
        if how == "off":
            env.on = False
        run = Rclone(env, fail={"bisync"} if how != "off" else ())
        target(*args, run)
        env.on = True
        got = manager.finished(job_id)
        JobOut.model_validate(got)
        assert got["status"] == want, (how, got)
        fed_folders_in.resume(f"friend-{SID}")


def test_due_syncs_start_once_a_minute(env, monkeypatch):
    _active(env)
    begun = []
    monkeypatch.setattr(fed_folders_sync, "_start", lambda rec, actor="": begun.append(rec["share"]) or "job")
    assert fed_folders_sync.tick(time.time()) == [SID]
    fed_folders_sync._change(SID, last_run=time.time())
    assert fed_folders_sync.tick(time.time()) == []

    def busy(rec, actor=""):
        raise LinkError("sync_busy", "busy")

    monkeypatch.setattr(fed_folders_sync, "_start", busy)
    assert fed_folders_sync.tick(time.time() + 7 * 3600) == []
    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(fed_folders_in, "tick", lambda now=None: ran.append("in"))
    monkeypatch.setattr(fed_folders_sync, "tick", lambda now=None: ran.append("sync"))
    scheduler._run_friends_folders(1.0)
    monkeypatch.setattr(fed_folders_sync, "tick", lambda now=None: (_ for _ in ()).throw(OSError("x")))
    scheduler._run_friends_folders(2.0)  # logged, never raised
    assert ran == ["in", "sync", "in"]


# --- the routes ------------------------------------------------------------------------------------------------------
def test_routes(client, auth_headers, env, monkeypatch):
    from backend.services import jobs

    monkeypatch.setattr(jobs, "job_manager", jobs.JobManager())
    url = f"/api/federation/folders/in/{SID}/sync"
    monkeypatch.setattr(fed_folders_sync, "run_bounded", Rclone(env))
    r = client.put(url, json={"target": "Photos", "sub": "Holiday (cellar)"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["sync"]["direction"] == "two-way"
    bad = client.put(url, json={"target": "appdata"}, headers=auth_headers)
    assert bad.status_code == 422 and bad.json()["error"] == "fed_folder_refused"
    assert client.post(f"{url}/start", headers=auth_headers).status_code == 409
    r = client.post(f"{url}/preview", headers=auth_headers)
    assert r.status_code == 200 and r.json()["preview"]["ok"], r.text
    assert client.post(f"{url}/start", headers=auth_headers).json()["sync"]["state"] == "active"
    assert client.post(f"{url}/run", headers=auth_headers).json()["job_id"].startswith("job:")
    st = client.get("/api/federation/folders", headers=auth_headers).json()
    assert st["syncs"][0]["share"] == SID and st["syncs"][0]["running"]
    assert "pass" not in json.dumps(st["syncs"]) and "box_pub" not in json.dumps(st["syncs"])
    from tests.test_fed6_folders import _account

    adult = _account(client)
    assert client.put(url, json={"target": "Photos"}, headers=adult).status_code == 403
    assert client.delete(url, headers=adult).status_code == 403
    assert client.delete(url, headers=auth_headers).json() == {"status": "ok"}
    assert client.delete(url, headers=auth_headers).status_code == 404


# --- the real rclone ------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not HAVE_RCLONE, reason="rclone is not here")
def test_real_rclone_keeps_both_and_then_finds_them_the_same(env, monkeypatch):
    """Both sides are plain folders here (the WebDAV vendor flag is for the friend's folder server)."""
    from backend.services import recycle_bin

    monkeypatch.setattr(recycle_bin, "bin_for", lambda path: str(env.photos / ".RecycleBin"))
    monkeypatch.setattr(two_way_sync, "RCLONE_CONFIG_FILE", str(env.tmp / "rclone.conf"))
    monkeypatch.setattr(fed_folders_sync, "RCLONE_CONFIG_FILE", str(env.tmp / "rclone.conf"))
    (env.tmp / "rclone.conf").write_text("")
    _keep(env)
    fed_folders_sync._change(SID, remote=str(env.there) + "/", state="active")
    here = env.photos / "Holiday (cellar)"
    (here / "report.odt").write_text("mine, longer")
    (here / "only-here.txt").write_text("h")
    (env.there / "report.odt").write_text("theirs")
    (env.there / "only-there.txt").write_text("t")
    rec = fed_folders_sync.run_once(SID)
    assert rec["last_result"] == "ok", rec["last_summary"]
    day = time.strftime("%Y-%m-%d")
    for side in (here, env.there):
        names = sorted(os.listdir(side))
        assert names == ["only-here.txt", "only-there.txt", f"report (cellar, {day}).odt", "report.odt"], names
        assert (side / "report.odt").read_text() == "mine, longer"
        assert (side / f"report (cellar, {day}).odt").read_text() == "theirs"
    # changed on both after the first run: kept twice again, and the sync finds both sides the same
    (here / "only-here.txt").write_text("changed here")
    (env.there / "only-here.txt").write_text("changed there, longer")
    future = time.time() + 5
    os.utime(env.there / "only-here.txt", (future, future))
    rec = fed_folders_sync.run_once(SID)
    assert rec["last_result"] == "ok", rec["last_summary"]
    assert rec["last_summary"]["kept_both"] == [{"path": "only-here.txt", "copy": f"only-here (cellar, {day}).txt"}]
    assert (env.there / "only-here.txt").read_text() == "changed here"
    assert (env.there / f"only-here (cellar, {day}).txt").read_text() == "changed there, longer"
    assert not [n for n in os.listdir(here) if ".path1" in n or ".path2" in n or ".conflict" in n]
    # deleted on the friend's box: deleted here into the shared folder's Recycle Bin
    (env.there / "only-there.txt").unlink()
    rec = fed_folders_sync.run_once(SID)
    assert rec["last_result"] == "ok", rec["last_summary"]
    assert not (here / "only-there.txt").exists()
    kept = [os.path.join(i["path"], "only-there.txt") for i in recycle_bin.items(str(env.photos / ".RecycleBin"))]
    assert [Path(k).read_text() for k in kept if os.path.exists(k)] == ["t"]


@pytest.mark.skipif(not HAVE_RCLONE, reason="rclone is not here")
def test_real_rclone_keeps_a_whole_shared_folder_in_step_with_its_bin_inside(env, monkeypatch):
    """Kept at the shared folder's top: the bin is inside the folder kept in step, never carried across."""
    from backend.services import recycle_bin

    monkeypatch.setattr(recycle_bin, "bin_for", lambda path: str(env.photos / ".RecycleBin"))
    monkeypatch.setattr(two_way_sync, "RCLONE_CONFIG_FILE", str(env.tmp / "rclone.conf"))
    monkeypatch.setattr(fed_folders_sync, "RCLONE_CONFIG_FILE", str(env.tmp / "rclone.conf"))
    (env.tmp / "rclone.conf").write_text("")
    fed_folders_sync.setup(SID, "Photos", "", max_delete=100)
    fed_folders_sync._change(SID, remote=str(env.there) + "/", state="active")
    (env.photos / "a.txt").write_text("a")
    (env.there / "b.txt").write_text("b")
    assert fed_folders_sync.run_once(SID)["last_result"] == "ok"
    (env.there / "a.txt").unlink()
    rec = fed_folders_sync.run_once(SID)
    assert rec["last_result"] == "ok", rec["last_summary"]
    assert sorted(os.listdir(env.photos)) == [".RecycleBin", "b.txt"]
    assert sorted(os.listdir(env.there)) == ["b.txt"]  # the bin never goes to the friend's box


def test_a_hook_that_fails_is_logged_and_the_rest_goes_on(env, monkeypatch, caplog):
    told = []

    def bad(folder, what):
        raise OSError("disk")

    monkeypatch.setattr(fed_folders_in, "CHANGED", [bad, lambda folder, what: told.append(what)])
    assert fed_folders_in.apply(PEER, "cellar", []) == 1
    assert told == ["gone"] and "not passed on" in caplog.text


# --- hardening (security review of F7) -----------------------------------------------------------------------------
def test_a_folder_swapped_for_a_link_stops_the_sync_before_rclone_runs(env):
    _active(env)
    private = env.tmp / "private"
    private.mkdir()
    (private / "secret.txt").write_text("not for the friend")
    here = env.photos / "Holiday (cellar)"
    shutil.rmtree(here)
    here.symlink_to(private)  # someone who may write to the share swaps the folder for a link
    for step, key in ((fed_folders_sync.preview, "sync_moved"), (fed_folders_sync.run_once, "sync_stopped")):
        rc = Rclone(env)
        with pytest.raises(LinkError) as e:
            step(SID, run=rc)
        assert e.value.key == key and rc.cmds == []
    rec = fed_folders_sync.of(SID)
    assert rec["stopped"] == "moved" and fed_folders_in.halted(fed_folders_sync.sync_id(SID))
    assert not (env.there / "secret.txt").exists()
    # a folder renamed and another put at its place is another folder too
    here.unlink()
    here.mkdir()
    fed_folders_sync.setup(SID, "Photos", "Holiday (cellar)")
    os.rename(here, env.photos / "old")
    (env.photos / "inner").mkdir()
    os.symlink(env.photos / "inner", here)
    with pytest.raises(LinkError):
        fed_folders_sync.preview(SID, run=Rclone(env))


def test_a_folder_swapped_while_a_run_runs_stops_the_sync(env):
    _active(env)
    here = env.photos / "Holiday (cellar)"
    rc = Rclone(env)
    real = rc.answer

    def swap(cmd, kw):
        if cmd[1] == "bisync" and "--dry-run" not in cmd:
            os.rename(here, env.photos / "away")
            here.mkdir()
        return real(cmd, kw)

    rc.answer = swap
    rec = fed_folders_sync.run_once(SID, run=rc)
    assert rec["stopped"] == "moved" and rec["last_result"].startswith("The folder here was moved")


def test_setup_makes_the_folder_without_following_a_link_put_there_meanwhile(env, monkeypatch):
    outside = env.tmp / "outside"
    outside.mkdir()
    (env.photos / "Trips").mkdir()
    swapped = []

    def check(path):
        ok = os.path.realpath(path).startswith(os.path.realpath(env.photos))
        if not swapped:  # the folder is swapped for a link right after it was checked
            swapped.append(1)
            shutil.rmtree(env.photos / "Trips")
            os.symlink(outside, env.photos / "Trips")
        return ok

    monkeypatch.setattr("backend.services.shared_folders.in_a_shared_folder", check)
    with pytest.raises(LinkError):
        fed_folders_sync.setup(SID, "Photos", "Trips/Holiday")
    assert os.listdir(outside) == [] and fed_folders_sync.of(SID) is None


def test_keep_both_never_copies_through_a_link_inside_the_folder(env):
    _active(env)
    here = env.photos / "Holiday (cellar)"
    private = env.tmp / "private"
    private.mkdir()
    (private / "r.txt").write_text("someone's private file")
    (here / "s.txt").symlink_to(private / "r.txt")  # a file of the folder that is a link
    (env.there / "s.txt").write_text("x")
    rc = Rclone(env, conflicts=["s.txt"])
    pair = fed_folders_sync.pair_of(fed_folders_sync.of(SID))
    kept, why = fed_folders_sync.keep_both(fed_folders_sync.of(SID), pair, rc)
    assert kept == [] and why == "s.txt: this box's version is a link or not there."
    assert (env.there / "s.txt").read_text() == "x" and "rcat" not in rc.verbs()
    assert not [n for n in os.listdir(here) if n.startswith("s (")]  # nothing fetched for it either
    # a folder on the way swapped for a link after the listing: neither copy goes through it
    (here / "s.txt").unlink()
    (env.there / "s.txt").unlink()
    (here / "docs").mkdir()
    (here / "docs" / "r.txt").write_text("mine")
    (env.there / "docs").mkdir()
    (env.there / "docs" / "r.txt").write_text("theirs, longer")
    rc = Rclone(env, conflicts=["docs/r.txt"])
    real = rc.answer

    def swap(cmd, kw):
        res = real(cmd, kw)
        if cmd[1] == "lsjson" and not (here / "docs").is_symlink():
            shutil.rmtree(here / "docs")
            os.symlink(private, here / "docs")
        return res

    rc.answer = swap
    kept, why = fed_folders_sync.keep_both(fed_folders_sync.of(SID), pair, rc)
    assert kept == [] and why == "docs/r.txt: its folder here is a link or not there."
    assert sorted(os.listdir(private)) == ["r.txt"]  # nothing written there
    assert (env.there / "docs" / "r.txt").read_text() == "theirs, longer"  # nothing sent from there
    assert "cat" not in rc.verbs() and "rcat" not in rc.verbs()


def _flood(n):
    def run(cmd, timeout, **kw):
        out = kw.get("stdout")
        data = b"[" + b'{"Path": "x", "Size": 1},' * n + b'{"Path": "y", "Size": 1}]'
        if not isinstance(out, int):
            return subprocess.CompletedProcess(cmd, 0, data.decode(), "")
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(out, view) :]
        except BrokenPipeError:
            return subprocess.CompletedProcess(cmd, 141, None, None)
        return subprocess.CompletedProcess(cmd, 0, None, None)

    return run


def test_a_listing_past_the_cap_stops_and_says_so(env, monkeypatch):
    monkeypatch.setattr(fed_folders_sync, "OUT_CAP", 4096, raising=False)
    _keep(env)
    pair = fed_folders_sync.pair_of(fed_folders_sync.of(SID))
    kept, why = fed_folders_sync.keep_both(fed_folders_sync.of(SID), pair, _flood(100_000))
    assert kept == [] and why == "The friend's folder lists more than a run can take; nothing was changed."
    assert fed_folders_sync.differ_now(pair, _flood(10)) == []  # under it: read as before


def test_the_capped_runner_keeps_at_most_the_cap():
    from backend.services import fed_folders_sync as fs

    small = fs.capped(_flood(10))(["rclone", "lsjson"], timeout=5)
    assert small.returncode == 0 and json.loads(small.stdout)[0] == {"Path": "x", "Size": 1}
    big = fs.capped(_flood(10_000_000))(["rclone", "lsjson"], timeout=60)
    assert big.returncode != 0 and fs.TOO_MUCH in big.stderr and len(big.stdout) <= fs.OUT_CAP
    # a real run goes on with what is past the cap left unread
    run = fs.capped(_flood(10_000_000), stop=False)(["rclone", "bisync"], timeout=60)
    assert run.returncode == 0 and len(run.stdout) == fs.OUT_CAP and fs.TOO_MUCH not in run.stderr


def test_a_file_time_is_ascii_digits_and_never_far_ahead():
    from backend.services.fed_folders_dav import file_time

    now = int(time.time())
    assert file_time(str(now)) == now
    assert file_time("²") is None and file_time("١٢٣") is None  # digits int() refuses, or other scripts'
    assert file_time(str(now + 3 * 86400)) is None
    assert file_time(str(now + 3600)) == now + 3600


def test_what_a_friend_deletes_or_replaces_here_goes_to_the_recycle_bin(env, monkeypatch):
    from backend.services import recycle_bin

    bin_dir = env.photos / ".RecycleBin"
    monkeypatch.setattr(recycle_bin, "bin_for", lambda path: str(bin_dir))
    _active(env)
    here = env.photos / "Holiday (cellar)"
    (here / "gone.txt").write_text("deleted on the friend's box")
    rc = Rclone(env)
    real = rc.answer

    def bisync(cmd, kw):
        flag = next((a for a in cmd if a.startswith("--backup-dir1=")), "")
        if cmd[1] == "bisync" and flag:  # as rclone does: what it deletes here is moved there
            place = flag.split("=", 1)[1]
            os.makedirs(place, exist_ok=True)
            os.rename(here / "gone.txt", os.path.join(place, "gone.txt"))
        return real(cmd, kw)

    rc.answer = bisync
    rec = fed_folders_sync.run_once(SID, run=rc)
    assert rec["last_result"] == "ok"
    run = rc.cmds[-1]
    flag = next(a for a in run if a.startswith("--backup-dir1="))
    assert flag.startswith(f"--backup-dir1={bin_dir}/files/") and flag.endswith("_Holiday (kept in step with cellar)")
    assert run[run.index("/.RecycleBin/**") - 1 : run.index("/.RecycleBin/**") + 1] == ["--exclude", "/.RecycleBin/**"]
    items = recycle_bin.items(str(bin_dir))
    assert [i["name"] for i in items] == [os.path.basename(flag.split("=", 1)[1])]
    assert os.listdir(items[0]["path"]) == ["gone.txt"]
    info = (bin_dir / "info" / f"{items[0]['name']}.trashinfo").read_text()
    assert f"Path={here}" in info
    # a pull keeps them too (rclone sync --backup-dir); a dry run puts nothing there
    env.given("read")
    fed_folders_sync.setup(SID, "Photos", "Copy")
    pull = Rclone(env)
    fed_folders_sync.preview(SID, run=pull)
    assert not any(a.startswith("--backup-dir") for a in pull.cmds[-1])
    fed_folders_sync.approve(SID)
    fed_folders_sync.run_once(SID, run=pull)
    assert any(a.startswith(f"--backup-dir={bin_dir}/files/") for a in pull.cmds[-1])
