"""Encrypting a shared folder that has files (fconv-1, folder_convert): every refusal, the free-space
check, the jobs (check, copy, stop, go on, switch over), a restart in the middle, the old folder
never deleted, and the new folder's password never kept or said anywhere."""

import json
import logging
import os
import time
from types import SimpleNamespace

import pytest

from backend.services import (
    encrypted_share_state,
    encrypted_shares,
    folder_convert,
    folder_convert_state,
    folder_copy,
    folder_zfs_shares,
    samba_engine,
)
from backend.services.nfs_engine import NfsExportRule
from backend.services.samba_engine import SambaShareConfig

PASSWORD = "correct horse battery"


class FakeSamba:
    def __init__(self):
        self.shares, self.reloads = {}, []

    def get_share(self, name):
        return self.shares.get(name)

    def add_or_update_share(self, cfg):
        if getattr(self, "refuse", None) in (True, cfg.path):
            raise ValueError("refused")
        self.shares[cfg.name] = cfg
        return cfg

    def generate_and_save_conf(self, **kw):
        return ""

    def reload_service(self, close_sessions=False):
        self.reloads.append(close_sessions)
        return True


class FakeNfs:
    def __init__(self):
        self.exports, self.applied = {}, 0

    def get_export(self, name):
        return self.exports.get(name)

    def add_or_update_export(self, rule):
        self.exports[rule.name] = rule

    def apply_exports(self, inside_storage_only=False):
        self.applied += 1
        return True


class FakeAdapter:
    def __init__(self, observer=False):
        self.observer, self.limits, self.folders = observer, [], []

    def get_capabilities(self):
        return SimpleNamespace(is_observer_mode=self.observer)

    def make_share_folder(self, path, quota_bytes=0):
        os.makedirs(path, exist_ok=True)
        self.folders.append(path)
        return {"made": "folder", "quota": None}

    def set_share_limit(self, path, quota_bytes=0):
        self.limits.append((path, quota_bytes))
        return {}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A shared folder "Family" with files on a pool that is not ZFS, and everything around it."""
    pool = tmp_path / "pool"
    src = pool / "Family"
    (src / "Docs").mkdir(parents=True)
    (src / "Docs" / "letter.txt").write_text("dear sam")
    (src / "photo.jpg").write_bytes(b"\x89" * 4000)
    samba, nfs, adapter = FakeSamba(), FakeNfs(), FakeAdapter()
    samba.shares["Family"] = SambaShareConfig(name="Family", path=str(src), previous_versions=True)
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: samba)
    monkeypatch.setattr("backend.services.nfs_engine.get_nfs_engine", lambda: nfs)
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda *a, **k: adapter)
    monkeypatch.setattr("backend.hardware.pal.generic_linux.fs_of", lambda path, *a: "ext4")
    monkeypatch.setattr("backend.services.share_quiet.apps_on", lambda root: [])
    monkeypatch.setattr("backend.merged_folders.of", lambda path: None)
    monkeypatch.setattr(encrypted_shares, "why_not_here", lambda: "")
    monkeypatch.setattr(folder_zfs_shares, "pools", lambda mountinfo="": [])
    monkeypatch.setattr(encrypted_share_state, "RECORD_FILE", str(tmp_path / "encrypted_shares.json"))
    monkeypatch.setattr(folder_convert, "_levels", lambda share: {"den": "read"})
    monkeypatch.setattr(folder_convert, "_runs", {})
    monkeypatch.setattr(folder_convert, "_spawn", folder_convert._spawn_thread)
    monkeypatch.setattr("backend.services.snapshot_service.delete_schedule", lambda share: seen.append(share))
    seen = []
    made = {}

    def make_copy(info, password, people):  # the gocryptfs engine's part is its own tests'
        dest = os.path.join(info["parent"], info["dest_name"])
        os.makedirs(dest)
        encrypted_shares._save({info["dest_name"]: {"id": "0123456789abcdef", "path": dest, "people": people}})
        made.update(dest=dest, password=password, people=people)
        return {"dest": dest, "recovery_key": "ABCD-EFGH", "unlocked": True}

    monkeypatch.setattr(folder_convert, "_make_copy", make_copy)
    monkeypatch.setattr(folder_convert, "_dest_open", lambda rec: bool(rec.get("dest")) and os.path.isdir(rec["dest"]))
    owners = []
    monkeypatch.setattr(folder_convert, "_give_owners", lambda s, d: owners.append((s, d)))
    yield SimpleNamespace(
        src=src, pool=pool, samba=samba, nfs=nfs, adapter=adapter, made=made, owners=owners, schedules=seen
    )
    for run in list(folder_convert._runs.values()):  # no job left running into the next test
        run.stop.set()
    end = time.monotonic() + 10
    while folder_convert._runs and time.monotonic() < end:
        time.sleep(0.01)


def wait(share="Family", timeout=10.0):
    end = time.monotonic() + timeout
    while share in folder_convert._runs:
        assert time.monotonic() < end, "the job did not end"
        time.sleep(0.01)
    return folder_convert.status(share)


def checked(world):
    folder_convert.start_check("Family", "admin")
    return wait()


# --- refusals --------------------------------------------------------------------------------------


def _guests(w, mp):
    w.samba.shares["Family"].guest_ok = True


def _timemachine(w, mp):
    w.samba.shares["Family"].timemachine = True


def _merged(w, mp):
    mp.setattr("backend.merged_folders.of", lambda path: {"path": path})


def _missing(w, mp):
    w.samba.shares["Family"].path = str(w.pool / "Gone")


def _inner(w, mp):
    from backend import encrypted_places

    encrypted_places.register(str(w.src / "Docs"), "gocryptfs", "f1")


def _hidden(w, mp):
    (w.src / ".kiboto-crypt").mkdir()


def _homes(w, mp):
    w.samba.shares["homes"] = SambaShareConfig(name="homes", path=str(w.src))
    return "homes"


def _private(w, mp):
    def no(path):
        raise ValueError("private folders")

    mp.setattr(SambaShareConfig, "refuse_new_path", staticmethod(no))


def _encrypted(w, mp):
    encrypted_shares._save({"Family": {"id": "0123456789abcdef", "path": str(w.src), "people": ["sam"]}})


def _nfs(w, mp):
    w.nfs.exports["Family"] = NfsExportRule(name="Family", path=str(w.src))


def _apps(w, mp):
    mp.setattr("backend.services.share_quiet.apps_on", lambda root: [{"id": "c1", "name": "photoprism"}])


def _apps_unknown(w, mp):
    from backend.services import share_quiet

    def no(root):
        raise share_quiet.NotQuiet("Docker did not list its containers")

    mp.setattr("backend.services.share_quiet.apps_on", no)


def _observer(w, mp):
    w.adapter.observer = True


def _no_tool(w, mp):
    mp.setattr(encrypted_shares, "why_not_here", lambda: "no_tool")


def _zfs_closed(w, mp):
    mp.setattr("backend.hardware.pal.generic_linux.fs_of", lambda path, *a: "zfs")


def _pool_top(w, mp):
    mp.setattr(folder_zfs_shares, "pools", lambda mountinfo="": [{"name": "tank", "path": str(w.src)}])


@pytest.mark.parametrize(
    ("setup", "key"),
    [
        (_guests, "guests"),
        (_timemachine, "timemachine"),
        (_merged, "merged"),
        (_missing, "missing"),
        (_inner, "has_encrypted"),
        (_hidden, "has_encrypted"),
        (_homes, "private"),
        (_private, "private"),
        (_encrypted, "encrypted"),
        (_nfs, "nfs"),
        (_apps, "apps"),
        (_apps_unknown, "apps_unknown"),
        (_observer, "not_here"),
        (_no_tool, "no_tool"),
        (_zfs_closed, "zfs_closed"),
        (_pool_top, "pool_top"),
    ],
)
def test_every_refusal_is_told_apart_and_changes_nothing(world, monkeypatch, setup, key):
    share = setup(world, monkeypatch) or "Family"
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.start_check(share, "admin")
    assert e.value.key == key
    assert folder_convert_state.record() == {} and not folder_convert._runs


def test_a_share_that_is_not_there_is_not_found(world):
    with pytest.raises(KeyError):
        folder_convert.start_check("Nope", "admin")


def test_nfs_on_a_zfs_pool_is_kept_and_the_copy_goes_in_the_pools_own_folder(world, monkeypatch):
    world.nfs.exports["Family"] = NfsExportRule(name="Family", path=str(world.src))
    monkeypatch.setattr(folder_zfs_shares, "pools", lambda mountinfo="": [{"name": "tank", "path": str(world.pool)}])
    info = folder_convert.check("Family")
    assert (info["engine"], info["pool"], info["dest_name"]) == ("zfs", "tank", "Family-encrypted")


def test_the_copys_name_is_free_and_safe(world):
    (world.pool / "Family-encrypted").mkdir()
    world.samba.shares["Family-encrypted-2"] = SambaShareConfig(name="Family-encrypted-2", path="/x")
    assert folder_convert.check("Family")["dest_name"] == "Family-encrypted-3"
    assert folder_convert._free_name("My Photos & más", str(world.pool)) == "My-Photos-m-s-encrypted"


# --- the whole way ------------------------------------------------------------------------------------


def test_check_copy_and_switch_over_keeping_the_old_folder(world, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    held = []
    real_serve = folder_convert._serve_again
    monkeypatch.setattr(
        folder_convert,
        "_serve_again",
        lambda close=False: held.append(samba_engine._locked_test()(str(world.src))) or real_serve(close),
    )
    st = checked(world)
    assert st["state"] == "measured" and st["counted"]["files"] == 2 and st["need"] > folder_convert.RESERVE
    made = folder_convert.begin("Family", PASSWORD, "admin")
    assert made["recovery_key"] == "ABCD-EFGH" and made["dest"].endswith("Family-encrypted")
    assert world.made["people"] == ["admin", "den"]
    st = wait()
    assert st["state"] == "copied" and st["copied"]["problems_n"] == 0
    assert (world.pool / "Family-encrypted" / "Docs" / "letter.txt").read_text() == "dear sam"
    (world.src / "late.txt").write_text("written before the switch")
    folder_convert.switch("Family", "admin")
    st = wait()
    assert st["state"] == "done", st
    assert held[:1] == [True] and held[-1] is False  # Samba left the old folder alone while it switched
    assert world.samba.reloads[0] is True  # its open files closed first
    cfg = world.samba.shares["Family"]
    assert cfg.path == made["dest"] and cfg.previous_versions is False
    assert (world.pool / "Family-encrypted" / "late.txt").exists()
    assert (world.src / "photo.jpg").exists()  # the old folder is kept
    assert "Family" in encrypted_share_state.record() and "Family-encrypted" not in encrypted_share_state.record()
    assert world.owners == [(str(world.src), made["dest"])] and world.schedules == ["Family"]
    assert st["old"] == str(world.src) and "unencrypted" in st["note"]
    # the password is kept nowhere and said nowhere
    from backend.services.jobs import job_manager

    said = json.dumps([folder_convert_state.record(), job_manager.list(everyone=True)]) + caplog.text
    assert PASSWORD not in said
    assert folder_convert.dismiss("Family") is True and folder_convert.status("Family") is None


def test_no_room_for_a_copy_is_said_before_anything_is_made(world, monkeypatch):
    monkeypatch.setattr(folder_convert.shutil, "disk_usage", lambda p: SimpleNamespace(free=1000))
    st = checked(world)
    assert st["state"] == "no_room" and st["free"] == 1000
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.begin("Family", PASSWORD, "admin")
    assert e.value.key == "not_measured" and not world.made


def test_room_gone_since_the_check_is_refused(world, monkeypatch):
    checked(world)
    monkeypatch.setattr(folder_convert.shutil, "disk_usage", lambda p: SimpleNamespace(free=1000))
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.begin("Family", PASSWORD, "admin")
    assert e.value.key == "no_room" and folder_convert.status("Family")["state"] == "no_room"


def test_a_folder_moved_since_the_check_is_checked_again(world):
    checked(world)
    other = world.pool / "Moved"
    other.mkdir()
    world.samba.shares["Family"].path = str(other)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.begin("Family", PASSWORD, "admin")
    assert e.value.key == "changed"


def _slow_copy(monkeypatch):
    started = []

    def copy_tree(src, dst, stop=lambda: False, progress=None):
        started.append(1)
        while not stop():
            time.sleep(0.01)
        raise folder_copy.Stopped()

    monkeypatch.setattr(folder_convert.folder_copy, "copy_tree", copy_tree)
    return started


def test_a_copy_stops_and_goes_on_from_where_it_was(world, monkeypatch):
    checked(world)
    real = folder_copy.copy_tree
    started = _slow_copy(monkeypatch)
    folder_convert.begin("Family", PASSWORD, "admin")
    while not started:
        time.sleep(0.01)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.switch("Family", "admin")
    assert e.value.key == "busy"
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.start_check("Other", "admin")
    assert e.value.key == "busy_other"
    assert folder_convert.cancel("Family") == {"name": "Family", "stopping": True}
    assert wait()["state"] == "stopped"
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.cancel("Family")
    assert e.value.key == "not_running"
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.start_check("Family", "admin")
    assert e.value.key == "has_copy"
    monkeypatch.setattr(folder_convert.folder_copy, "copy_tree", real)
    folder_convert.go_on("Family", "admin")
    assert wait()["state"] == "copied"


def test_a_copy_that_fails_says_why_and_goes_on_later(world, monkeypatch):
    checked(world)

    def broken(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(folder_convert.folder_copy, "copy_tree", broken)
    folder_convert.begin("Family", PASSWORD, "admin")
    st = wait()
    assert st["state"] == "failed" and "No space" in st["error"]
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.dismiss("Family")
    assert e.value.key == "has_copy"


def test_a_locked_copy_is_unlocked_to_go_on(world, monkeypatch):
    checked(world)
    folder_convert.begin("Family", PASSWORD, "admin")
    wait()
    folder_convert_state.put("Family", state="stopped")
    monkeypatch.setattr(folder_convert, "_dest_open", lambda rec: False)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.go_on("Family", "admin")
    assert e.value.key == "dest_locked"
    asked = []

    def unlock(name, secret):
        asked.append((name, secret))
        raise encrypted_shares.EncryptedShareError("wrong", "wrong_secret")

    monkeypatch.setattr(encrypted_shares, "unlock", unlock)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.go_on("Family", "admin", "a guess")
    assert e.value.key == "wrong_secret" and asked == [("Family-encrypted", "a guess")]


def test_a_copy_job_finds_its_copy_locked(world, monkeypatch):
    checked(world)
    monkeypatch.setattr(folder_convert, "_dest_open", lambda rec: False)
    folder_convert.begin("Family", PASSWORD, "admin")
    st = wait()
    assert st["state"] == "failed" and st["error_key"] == "dest_locked"
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.switch("Family", "admin")
    assert e.value.key == "not_copied"


def test_the_switch_waits_for_a_whole_copy(world, monkeypatch):
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.begin("Family", PASSWORD, "admin")
    assert e.value.key == "not_measured"
    checked(world)
    folder_convert.begin("Family", PASSWORD, "admin")
    wait()
    folder_convert_state.put("Family", copied={"problems_n": 2})
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.switch("Family", "admin")
    assert e.value.key == "problems"
    folder_convert_state.put("Family", copied={"problems_n": 0})
    monkeypatch.setattr(folder_convert, "_dest_open", lambda rec: False)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.switch("Family", "admin")
    assert e.value.key == "dest_locked"


def test_a_copy_that_differs_is_not_switched_to(world, monkeypatch):
    checked(world)
    folder_convert.begin("Family", PASSWORD, "admin")
    wait()
    monkeypatch.setattr(
        folder_convert.folder_copy,
        "verify",
        lambda s, d, stop=None: SimpleNamespace(problems_n=1, problems=["x: different contents"], as_dict=dict),
    )
    folder_convert.switch("Family", "admin")
    st = wait()
    assert st["state"] == "failed" and st["error_key"] == "not_same"
    assert world.samba.shares["Family"].path == str(world.src) and not world.owners
    assert not folder_convert_state.held_test()(str(world.src))  # served again


def test_a_switch_samba_refuses_is_undone(world):
    checked(world)
    folder_convert.begin("Family", PASSWORD, "admin")
    wait()
    world.samba.refuse = str(world.pool / "Family-encrypted")
    folder_convert.switch("Family", "admin")
    st = wait()
    assert st["state"] == "failed" and "switched over" in st["error"]
    assert "Family-encrypted" in encrypted_share_state.record() and "Family" not in encrypted_share_state.record()
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.cancel("Family")
    assert e.value.key == "not_running"


def test_a_switch_past_its_checks_cannot_be_stopped():
    run = folder_convert._Run("Family", "switching", committed=True)
    folder_convert._runs["Family"] = run
    try:
        with pytest.raises(folder_convert.ConvertError) as e:
            folder_convert.cancel("Family")
        assert e.value.key == "too_late" and not run.stop.is_set()
    finally:
        folder_convert._runs.pop("Family")


def test_a_copy_not_switched_to_is_kept_as_its_own_shared_folder(world, monkeypatch):
    granted = []
    monkeypatch.setattr("backend.services.share_access.grant_many", lambda s, p: granted.append((s, p)))
    monkeypatch.setattr(samba_engine, "refresh_access", lambda: None)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert.keep_copy("Family")
    assert e.value.key == "nothing"
    checked(world)
    folder_convert.begin("Family", PASSWORD, "admin")
    wait()
    assert folder_convert.keep_copy("Family") == {"name": "Family", "kept_as": "Family-encrypted"}
    kept = world.samba.shares["Family-encrypted"]
    assert kept.path == world.made["dest"] and kept.guest_ok is False
    assert granted == [("Family-encrypted", {"den": "read"})]
    assert world.samba.shares["Family"].path == str(world.src) and folder_convert.status("Family") is None


def test_after_a_restart_a_job_is_stopped_and_a_half_switch_settled(world):
    folder_convert_state.put("Family", state="copying", path=str(world.src), dest="/x", engine="gocryptfs")
    assert folder_convert.status("Family")["state"] == "stopped"
    dest = str(world.pool / "Family-encrypted")
    os.makedirs(dest)
    encrypted_shares._save({"Family": {"id": "0123456789abcdef", "path": dest, "people": ["sam"]}})
    rec = {"state": "switching", "path": str(world.src), "dest": dest, "dest_name": "Family-encrypted"}
    folder_convert_state.put("Family", engine="gocryptfs", **rec)
    assert folder_convert.status("Family")["state"] == "stopped"  # Samba still had the old folder
    assert "Family-encrypted" in encrypted_share_state.record()  # renamed back
    folder_convert_state.put("Family", state="switching")
    world.samba.shares["Family"].path = dest
    assert folder_convert.status("Family")["state"] == "done"


def test_the_share_list_shows_it_to_administrators(world):
    rows = [{"name": "Family"}, {"name": "Den", "encryption": {"engine": "zfs"}}]
    out = folder_convert.on_rows(rows)
    assert out[0]["conversion"] == {"state": ""}
    assert out[1]["encryption"]["manage"] is True and "seal_offered" in out[1]["encryption"]
    checked(world)
    assert folder_convert.on_rows(rows)[0]["conversion"]["state"] == "measured"


def test_the_owners_are_given_back_by_the_door_entry_by_entry(tmp_path, monkeypatch):
    from backend import door, owned

    src, dst = tmp_path / "s", tmp_path / "d"
    for root in (src, dst):
        (root / "A").mkdir(parents=True)
        (root / "b.txt").write_text("x")
    (src / ".zfs").mkdir()
    calls, tops = [], []
    monkeypatch.setattr(folder_convert.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(door, "call", lambda op, timeout=None, **kw: calls.append((op, kw, timeout)))
    monkeypatch.setattr(owned, "to_people", lambda *a: tops.append(a))
    folder_convert._give_owners(str(src), str(dst))
    assert [c[1]["dst"] for c in calls] == [str(dst / "A"), str(dst / "b.txt")]
    assert all(c[0] == "files.like_source" and c[2] == folder_convert.OWNERS_SECS for c in calls)
    assert tops and tops[0][0] == str(dst)

    def refused(op, timeout=None, **kw):
        raise door.DoorError("only a file Kiboto made is handed on")

    monkeypatch.setattr(door, "call", refused)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert._give_owners(str(src), str(dst))
    assert e.value.key == "owners"
    monkeypatch.setattr(door, "call", lambda op, timeout=None, **kw: None)
    monkeypatch.setattr(folder_convert.folder_copy, "owners_differ", lambda s, d: ["b.txt"])
    with pytest.raises(folder_convert.ConvertError, match="owners"):
        folder_convert._give_owners(str(src), str(dst))


def test_as_root_the_owners_are_given_back_here(tmp_path, monkeypatch):
    from backend import owned

    src, dst = tmp_path / "s", tmp_path / "d"
    for root in (src, dst):
        (root / "A").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(folder_convert.os, "geteuid", lambda: 0)
    monkeypatch.setattr(owned, "like_source", lambda s, d: calls.append((s, d)))
    monkeypatch.setattr(owned, "to_people", lambda *a: None)
    folder_convert._give_owners(str(src), str(dst))
    assert calls == [(str(src / "A"), str(dst / "A"))]


def test_a_size_limit_follows_the_shared_folder(world, monkeypatch):
    monkeypatch.setattr("backend.services.share_limits.limit_gb", lambda share: 5)
    folder_convert._carry_limit("Family", "/p/Family-encrypted", True)
    folder_convert._carry_limit("Family", "/p/Family-encrypted", False)
    assert world.adapter.limits == [
        ("/p/Family-encrypted", 5 << 30),
        (encrypted_share_state.cipher_root("/p/Family-encrypted"), 5 << 30),
    ]


# --- making the encrypted folder for the copy ---------------------------------------------------------


def test_on_zfs_the_copy_is_an_encrypted_dataset_the_file_server_may_write(monkeypatch):
    from backend import owned

    seen = {}
    monkeypatch.setattr(
        folder_zfs_shares,
        "make",
        lambda pool, name, pw, people: seen.update(args=(pool, name, people)) or {"path": "/p/x", "recovery_key": "RK"},
    )
    monkeypatch.setattr(owned, "to_people", lambda *a: seen.update(owner=a))
    info = {"engine": "zfs", "pool": "tank", "dest_name": "Family-encrypted", "parent": "/p"}
    done = folder_convert._make_copy(info, PASSWORD, ["admin"])
    assert done == {"dest": "/p/x", "recovery_key": "RK", "unlocked": True}
    assert seen["args"] == ("tank", "Family-encrypted", ["admin"]) and seen["owner"] == (
        "/p/x",
        "nobody",
        "users",
        0o775,
    )
    with pytest.raises(ValueError, match="12"):
        folder_convert._make_copy(info, "short", ["admin"])


def test_with_gocryptfs_the_copy_is_made_like_a_new_encrypted_share(tmp_path, monkeypatch):
    adapter = FakeAdapter()
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda *a, **k: adapter)
    monkeypatch.setattr(encrypted_shares, "refuse_new", lambda path, **kw: None)
    monkeypatch.setattr(encrypted_shares, "check_password", lambda pw: None)
    calls = []
    monkeypatch.setattr(encrypted_shares, "prepare", lambda name, path, people: calls.append(("prepare", name)))
    monkeypatch.setattr(encrypted_shares, "create", lambda name, pw, q: {"recovery_key": "RK", "unlocked": True})
    monkeypatch.setattr(encrypted_shares, "abandon", lambda name: calls.append(("abandon", name)))
    info = {"engine": "gocryptfs", "pool": "", "dest_name": "Den-encrypted", "parent": str(tmp_path)}
    done = folder_convert._make_copy(info, PASSWORD, ["admin"])
    assert done["dest"] == str(tmp_path / "Den-encrypted") and adapter.folders == [done["dest"]]

    def broken(name, pw, q):
        raise encrypted_shares.EncryptedShareError("gocryptfs failed")

    monkeypatch.setattr(encrypted_shares, "create", broken)
    with pytest.raises(folder_convert.ConvertError, match="not made"):
        folder_convert._make_copy(info, PASSWORD, ["admin"])
    assert calls[-1] == ("abandon", "Den-encrypted")

    def taken(path, **kw):
        e = ValueError("taken")
        e.key = "taken"
        raise e

    monkeypatch.setattr(encrypted_shares, "refuse_new", taken)
    with pytest.raises(folder_convert.ConvertError) as e:
        folder_convert._make_copy(info, PASSWORD, ["admin"])
    assert e.value.key == "taken"


def test_the_record_keeps_no_secret_and_ignores_what_it_does_not_know():
    folder_convert_state.put("A", state="measured", path="/p/A")
    folder_convert_state.put("B", state="no such state")
    assert set(folder_convert_state.record()) == {"A"}
    folder_convert_state.put("A", path=None)
    assert "path" not in folder_convert_state.get("A")
    assert folder_convert_state.drop("A") is True and folder_convert_state.drop("A") is False
    folder_convert_state.hold("/p/A")
    test = folder_convert_state.held_test()
    assert test("/p/A/x") and not test("/p/AB")
    folder_convert_state.release("/p/A")
    assert not folder_convert_state.held_test()("/p/A")
