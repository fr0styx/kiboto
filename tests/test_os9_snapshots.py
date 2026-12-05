"""Snapshot, backup and fan fixes from the full storage review (OS9-STORAGE-5, -6, -10, -11, -14,
-15, -17): "Snapshot now" on the private folders keeps their saved schedule, a full pool prunes
before it snapshots, a lowered keep prunes at once, Previous versions finds the file's own pool,
app folders go through the root service both ways, an off-site restore never writes where no
pool is, scheduled off-site runs mark the repository busy, and the Linux install has the fan
watchdog."""

import io
import os
import tarfile
import threading

import pytest
import yaml

from backend import places
from backend.services import app_backup, file_versions, offsite_backup
from backend.services import snapshot_service as ss

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Pal:
    """Snapshots in a list; `full` makes a create fail as a full pool does until one is deleted."""

    def __init__(self, snaps=(), full=False):
        self.snaps = [{"name": n} for n in snaps]
        self.made, self.deleted, self.full = [], [], full

    def create_snapshot(self, pool_id, share, name, readonly=True, **kw):
        self.made.append(name)
        if self.full:
            return {"status": "error", "error": "ERROR: cannot snapshot: No space left on device"}
        self.snaps.append({"name": name})
        return {"status": "created"}

    def list_snapshots(self, pool_id):
        return list(self.snaps)

    def delete_snapshot(self, pool_id, name):
        self.deleted.append(name)
        self.snaps = [s for s in self.snaps if s["name"] != name]
        self.full = False
        return {"status": "ok"}

    def snapshot_pool_of(self, share):
        return "tank"


def _hourly(share, days, per_day=2):
    return [f"{share}{ss.AUTO_TAG}202611{d:02d}-{h:02d}00" for d in range(1, days + 1) for h in range(per_day)]


@pytest.fixture
def homes(tmp_path, monkeypatch):
    root = tmp_path / "tank" / "homes"
    (root / "anna").mkdir(parents=True)
    monkeypatch.setattr(places, "recorded", lambda key: str(root) if key == "homes" else "")
    monkeypatch.setattr(ss, "_own_unit", lambda path: True)
    return root


# --- OS9-STORAGE-5 -------------------------------------------------------------------------------
def test_snapshot_now_on_the_private_folders_keeps_their_saved_dailies(homes, monkeypatch):
    saved = {"share": "homes", "every": "hourly", "keep": 24, "keep_daily": 30}
    monkeypatch.setattr(ss, "list_schedules", lambda: [saved])
    pal = Pal(_hourly("homes.anna", 26))  # 52 snapshots over 26 days
    out = ss.take("homes", pal=pal)
    assert out["ok"] and out["taken"] == ["anna"]
    days = {s["name"].split(ss.AUTO_TAG)[1][:8] for s in pal.snaps}
    assert len(days) >= 26  # one a day is still there for every day (before: only the newest 30 snapshots)


# --- OS9-STORAGE-11 ------------------------------------------------------------------------------
def test_a_full_pool_prunes_first_and_then_takes_the_snapshot(monkeypatch):
    pal = Pal(_hourly("photos", 3), full=True)
    out = ss.take("photos", {"keep": 2, "keep_daily": 0}, pal=pal)
    assert out["ok"] and len(pal.made) == 2 and len(pal.deleted) >= 4
    assert len([s for s in pal.snaps if s["name"].startswith("photos@")]) == 2


def test_a_failure_that_is_not_a_full_pool_prunes_nothing():
    class Broken(Pal):
        def create_snapshot(self, pool_id, share, name, readonly=True, **kw):
            self.made.append(name)
            return {"status": "error", "error": "not a subvolume"}

    pal = Broken(_hourly("photos", 3))
    out = ss.take("photos", {"keep": 2}, pal=pal)
    assert not out["ok"] and pal.deleted == [] and len(pal.made) == 1


def test_lowering_keep_prunes_at_once(monkeypatch, tmp_path):
    monkeypatch.setattr(ss, "SCHEDULES_FILE", str(tmp_path / "schedules.json"))
    monkeypatch.setattr(ss, "availability", lambda pal=None: (True, ""))
    monkeypatch.setattr(ss, "_keeps_snapshots", lambda share, pool_id: None)
    monkeypatch.setattr(ss, "_set_previous_versions", lambda share, on: None)
    pal = Pal(_hourly("photos", 5))
    monkeypatch.setattr(ss, "_pal", lambda: pal)
    ss.save_schedule("photos", "hourly", 24, keep_daily=30)
    assert pal.deleted == []  # a new schedule: nothing to prune
    ss.save_schedule("photos", "hourly", 3, keep_daily=0)
    for t in threading.enumerate():
        if t.name == "snapshots-prune":
            t.join(5)
    assert len(pal.deleted) == 7 and len(pal.snaps) == 3
    assert ss.prune_saved("other") == []  # no schedule: nothing


def test_lowering_keep_for_the_private_folders_prunes_each_persons(homes, monkeypatch):
    monkeypatch.setattr(ss, "list_schedules", lambda: [{"share": "homes", "keep": 1, "keep_daily": 0}])
    pal = Pal(_hourly("homes.anna", 2))
    assert len(ss.prune_saved("homes", pal)) == 3 and len(pal.snaps) == 1


# --- OS9-STORAGE-15 ------------------------------------------------------------------------------
def test_previous_versions_finds_the_files_own_pool_and_reads_the_shares_once(tmp_path, monkeypatch):
    first, second = tmp_path / "pool1" / "docs", tmp_path / "pool2" / "photos"
    for d in (first, second):
        d.mkdir(parents=True)
    (second / "cat.jpg").write_text("today")
    snap = tmp_path / "snaps" / "photos@auto-20261101-0000"
    snap.mkdir(parents=True)
    (snap / "cat.jpg").write_text("earlier")
    asked = {"shares": 0, "pools": []}

    class Share:
        def __init__(self, name, mp):
            self.name, self.mountpoint = name, str(mp)

    class TwoPools:
        def list_shares(self):
            asked["shares"] += 1
            return [Share("docs", first), Share("photos", second)]

        def snapshot_pool_of(self, share):
            return {"docs": "pool1", "photos": "pool2"}.get(share, "")

        def list_snapshots(self, pool_id):
            asked["pools"].append(pool_id)
            if pool_id != "pool2":
                return []
            return [
                {"name": f"photos@auto-2026110{i}-0000", "path": str(snap), "created_at": i} for i in range(1, 9)
            ] + [{"name": "pool2-whole", "path": str(tmp_path / "x"), "created_at": 1}]

        def get_pool_path(self, pool_id):
            return str(tmp_path / "pool2")

        def list_pools(self):
            raise AssertionError("not needed when the share says its pool")

    monkeypatch.setattr(ss, "_pal", lambda: TwoPools())
    monkeypatch.setattr(places, "recorded", lambda key: "")
    found = file_versions._btrfs_candidates(os.path.realpath(second / "cat.jpg"))
    assert len(found) == 9 and asked == {"shares": 1, "pools": ["pool2"]}  # 8 of the share, 1 of the whole pool
    assert file_versions.list_versions(str(second / "cat.jpg"))[0]["id"].startswith("btrfs:photos@")


def test_a_file_in_a_private_folder_is_matched_to_that_persons_snapshots(homes):
    shares = {"tank": os.path.realpath(homes.parent)}
    assert file_versions._share_of(os.path.realpath(homes / "anna" / "a.txt"), shares) == "homes.anna"
    assert file_versions._share_of(os.path.realpath(homes.parent / "b.txt"), shares) == "tank"
    assert file_versions._share_of("/elsewhere/c.txt", shares) == ""


# --- OS9-STORAGE-6 -------------------------------------------------------------------------------
def test_on_kiboto_os_every_app_folder_goes_to_the_root_service(monkeypatch, tmp_path):
    folder = tmp_path / "grafana"
    folder.mkdir()
    monkeypatch.setattr(app_backup, "_readable", lambda src: True)  # its top is readable, a file in it is not
    monkeypatch.setattr(app_backup, "_root_reads", lambda: True)
    monkeypatch.setattr("backend.services.apps_place.roots", lambda: [str(tmp_path.resolve())])
    inspect = {"Mounts": [{"Type": "bind", "Source": str(folder), "Destination": "/var/lib/grafana"}]}
    kept, skipped = app_backup._sort_mounts([inspect], folder_of=lambda n: "")
    assert kept[0]["root"] is True and skipped == []
    monkeypatch.setattr(app_backup, "_root_reads", lambda: False)  # Companion: archived here, as before
    kept, _ = app_backup._sort_mounts([inspect], folder_of=lambda n: "")
    assert "root" not in kept[0]


def test_an_older_backup_is_restored_by_the_root_service_with_its_owners(monkeypatch, tmp_path):
    from backend import door

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        top = tarfile.TarInfo("data/mount_0")
        top.type, top.mode, top.uid, top.gid = tarfile.DIRTYPE, 0o750, 472, 472
        tar.addfile(top)
        db = tarfile.TarInfo("data/mount_0/grafana.db")
        db.size, db.mode, db.uid, db.gid = 5, 0o640, 472, 0
        tar.addfile(db, io.BytesIO(b"rows!"))
        link = tarfile.TarInfo("data/mount_0/same.db")
        link.type, link.linkname = tarfile.LNKTYPE, "data/mount_0/grafana.db"
        tar.addfile(link)
        tar.addfile(tarfile.TarInfo("data/mount_1/other"), io.BytesIO(b""))
    buf.seek(0)
    seen = {}

    def call(op, **kw):
        with tarfile.open(kw["part"]) as part:
            seen[op] = [(m.name, m.uid, m.mode, m.linkname) for m in part.getmembers()]
            seen["data"] = part.extractfile("./grafana.db").read()
        return {"kept": "/apps/grafana.before-restore-x"}

    monkeypatch.setattr(door, "call", call)
    with tarfile.open(fileobj=buf, mode="r:gz") as tar:
        kept = app_backup._restore_as_root(tar, "data/mount_0/", "/apps/grafana", str(tmp_path))
        assert app_backup._restore_as_root(tar, "data/mount_9", "/apps/x", str(tmp_path)) is None
    assert kept == "/apps/grafana.before-restore-x" and seen["data"] == b"rows!"
    assert seen["apps.restore_folder"] == [
        (".", 472, 0o750, ""),
        ("./grafana.db", 472, 0o640, ""),
        ("./same.db", 0, 0o644, "./grafana.db"),
    ]
    assert os.listdir(tmp_path) == []  # the part is removed again

    def refused(op, **kw):
        raise door.DoorError("refused")

    monkeypatch.setattr(door, "call", refused)
    buf.seek(0)
    with tarfile.open(fileobj=buf, mode="r:gz") as tar, pytest.raises(OSError, match="did not restore"):
        app_backup._restore_as_root(tar, "data/mount_0", "/apps/grafana", str(tmp_path))


def test_put_back_sends_an_older_folder_to_the_root_service_on_kiboto_os(monkeypatch, tmp_path):
    target = tmp_path / "apps" / "grafana"
    monkeypatch.setattr(app_backup, "restore_target", lambda src, compose: (str(target), ""))
    monkeypatch.setattr(app_backup, "_root_reads", lambda: True)
    monkeypatch.setattr("backend.services.apps_place.roots", lambda: [str((tmp_path / "apps").resolve())])
    asked = []
    monkeypatch.setattr(app_backup, "_restore_as_root", lambda tar, prefix, src, d: asked.append(src) or "")
    monkeypatch.setattr(app_backup, "_restore_mount", lambda *a: pytest.fail("restored as Kiboto's own user"))
    restored = []
    manifest = {"mounts": [{"source": str(target), "archive_prefix": "data/mount_0"}]}
    app_backup._put_back(None, manifest, str(tmp_path / "b.tar.gz"), restored, [], [], [])
    assert asked == [str(target)] and restored == [str(target)]


# --- OS9-STORAGE-10 ------------------------------------------------------------------------------
def test_an_off_site_restore_never_writes_where_no_pool_is(monkeypatch, tmp_path):
    from backend.hardware.pal import pool_registry, system_disk

    pool = tmp_path / "newpool"
    pool.mkdir()
    monkeypatch.setattr(pool_registry, "away_pool_of", lambda path, rows=None: "")
    monkeypatch.setattr(system_disk, "on_it", lambda path, rows=None: False)
    offsite_backup._target_fits(str(pool / "Restored from backup"))  # fine
    with pytest.raises(ValueError, match="does not exist"):
        offsite_backup._target_fits(str(tmp_path / "oldpool" / "Restored from backup"))
    monkeypatch.setattr(pool_registry, "away_pool_of", lambda path, rows=None: "travel")
    with pytest.raises(ValueError, match="travel is not connected"):
        offsite_backup._target_fits(str(pool / "Restored from backup"))
    monkeypatch.setattr(pool_registry, "away_pool_of", lambda path, rows=None: "")
    monkeypatch.setattr(system_disk, "on_it", lambda path, rows=None: True)
    with pytest.raises(ValueError, match="system disk"):
        offsite_backup._target_fits(str(pool / "Restored from backup"))


def test_the_restore_plan_checks_the_target(monkeypatch, tmp_path):
    monkeypatch.setattr(offsite_backup, "get_repo", lambda rid: {"id": rid})
    monkeypatch.setattr(offsite_backup, "_in_storage", lambda path: True)
    with pytest.raises(ValueError, match="does not exist"):
        offsite_backup._restore_plan("r1", "latest", "/photos", str(tmp_path / "gone" / "Restored"))


# --- OS9-STORAGE-17 ------------------------------------------------------------------------------
def test_scheduled_runs_mark_the_repository_busy(monkeypatch):
    monkeypatch.setattr(offsite_backup, "_BUSY", set())
    monkeypatch.setattr(offsite_backup, "_RUNNING", {})
    gate, inside = threading.Event(), threading.Event()

    def slow_backup(repo_id):
        inside.set()
        gate.wait(5)

    repo = {"id": "r1", "hour": 2}
    monkeypatch.setattr(offsite_backup, "list_repos", lambda: [repo])
    monkeypatch.setattr(offsite_backup, "_due_and_awake", lambda r, now: True)
    monkeypatch.setattr(offsite_backup, "_update", lambda rid, **f: None)
    monkeypatch.setattr(offsite_backup, "backup", slow_backup)
    assert offsite_backup.run_due(1000.0) == ["r1"] and inside.wait(5)
    assert "r1" in offsite_backup._BUSY  # held for the whole run, prune included
    with pytest.raises(offsite_backup.BusyError):
        offsite_backup.check_now("r1")
    assert offsite_backup._scheduled("r1", slow_backup) is False
    gate.set()
    for t in threading.enumerate():
        if t.name == "offsite-slow_backup-r1":
            t.join(5)
    assert not offsite_backup._BUSY
    monkeypatch.setattr(offsite_backup, "check", lambda rid, pct=5: {"ok": rid in offsite_backup._BUSY})
    assert offsite_backup.check_now("r1") == {"ok": True} and not offsite_backup._BUSY


# --- OS9-STORAGE-14 ------------------------------------------------------------------------------
def test_the_linux_install_file_has_the_fan_watchdog():
    with open(os.path.join(ROOT, "docker-compose.linux.yml"), encoding="utf-8") as f:
        linux = yaml.safe_load(f)["services"]
    with open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8") as f:
        main = yaml.safe_load(f)["services"]
    dog = linux["fan-watchdog"]
    for key in ("image", "command", "network_mode", "volumes", "environment", "cap_add", "device_cgroup_rules"):
        assert dog[key] == main["fan-watchdog"][key], key
    assert "/dev:/host/dev:rw" in linux["kiboto"]["volumes"]  # where the app's heartbeat goes
