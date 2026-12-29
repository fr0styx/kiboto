"""Settings to new, including restarts between the move and the first health check.

A private set of folders and a fake service manager only. No real power, Docker or mount operations.
"""

import asyncio
import io
import json
import os
import sqlite3
import stat
import zipfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import docker_client
from backend.api import system_reset as api
from backend.api.system import busy_work as check_live_jobs
from backend.errors import ApiError, SaidError
from backend.services import admin_verifiers, app_folder_remove, apps_kept, smb_accounts
from backend.services import system_reset as root
from backend.services import system_reset_list as names
from backend.services import system_resets as web

OLD = "c" * 64
NEW = "b" * 64
OWNER = "owner-id"
MOUNT = "21 1 8:1 / / rw - ext4 /dev/test rw\n"


def _run(cmd, timeout):
    assert cmd[0] == "systemctl"
    if cmd[1] == "is-active":
        return 3, "inactive\ninactive"
    return 0, ""


def _check(who, password):
    if who != OWNER or password != "test-only":
        raise PermissionError("The password is not right.")


@pytest.fixture
def place(tmp_path, monkeypatch):
    def here(name):
        return str(tmp_path / name)

    from backend.services import system_disk_start

    monkeypatch.setattr(system_disk_start, "WORK_LOCK", here("disk-work.lock"))
    at = root.Places(
        data=here("data"),
        aside=here("aside"),
        before=here("closed"),
        etc=here("etc"),
        door=here("door"),
        state=here("etc/note.json"),
        unit=here(root.UNIT),
        mounts=here("mounts"),
        hold=here("etc/hold"),
        holds=(here("service/reset.conf"), here("door-service/reset.conf")),
        exports=here("exports"),
        docker=here("apps"),
        others_go=(here("samba"),),
        others_closed=(here("saved"),),
    )
    for folder in (at.data, at.etc, at.door, at.docker):
        Path(folder).mkdir()
    Path(at.mounts).write_text(MOUNT)
    Path(at.docker, OLD).mkdir()
    data = Path(at.data)
    with closing(sqlite3.connect(data / "users.db")) as db:
        db.execute("CREATE TABLE users(id TEXT,username TEXT)")
        db.execute("INSERT INTO users VALUES ('1','former')")
        db.commit()
    (data / "smb_accounts.json").write_text('{"uids":{"former":25000},"next":27000}')
    (data / "encrypted_folders.json").write_text(
        '{"folders":{"papers":{"people":["former"],"password":"old","path":"papers"}}}'
    )
    (data / "vm_household.json").write_text('{"makers":"everyone"}')
    (data / "notes.db").write_bytes(b"notes")
    (data / "secret.key").write_bytes(b"test only")
    (data / "new-kind").write_bytes(b"unknown")
    (data / "vms").mkdir()
    (data / "vms/disk").write_bytes(b"disk")
    (data / "lxc").mkdir()
    (data / "lxc/root").write_bytes(b"guest")
    (data / "backups/daily").mkdir(parents=True)
    (data / "backups/manual").write_bytes(b"keep")
    Path(at.exports).write_text('/manual share(ro)\n# Kiboto NFS\n"/kiboto" share(ro)\n')
    Path(at.etc, "admin-verifiers.json").write_text("old verifier")
    monkeypatch.setattr(root.os, "sync", lambda: None)
    monkeypatch.setattr(root.os, "geteuid", lambda: 0)
    monkeypatch.setattr(root, "_full", lambda _: False)
    monkeypatch.setattr(root, "_owners", lambda: set())
    monkeypatch.setattr(root.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(root, "_nothing_else", lambda fn: None)
    monkeypatch.setattr(root.boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(root.boot_environments, "names_on_disk", lambda: [])
    monkeypatch.setattr(root, "TRY_SECS", 0)
    monkeypatch.setattr(app_folder_remove, "apps_roots", lambda: [here("appdata")])
    monkeypatch.setattr(admin_verifiers, "check_admin_here", _check)
    monkeypatch.setattr(apps_kept, "FILE", str(data / root.KEPT_APPS))
    live = {OLD}

    def docker(method, path, timeout):
        if method == "GET" and path == "/containers/json?all=1":
            return 200, [{"Id": cid, "Names": ["/demo"]} for cid in live]
        if method == "GET" and path == f"/containers/{OLD}/json":
            return 200, {"Id": OLD, "Name": "/demo", "Mounts": [{"Type": "volume", "Name": "photos"}]}
        assert method == "DELETE" and path == f"/containers/{OLD}?v=false&force=true"
        live.remove(OLD)
        return 204, {}

    monkeypatch.setattr(docker_client, "docker_request", docker)
    return at


def _ask(at):
    shown = root.look_here(at, _run)
    assert shown["mark"] and "new-kind" in shown["unknown"]
    assert root.ask_here(OWNER, "test-only", shown["mark"], at, _run) == {"asked": True}
    assert stat.S_IMODE(Path(at.state).stat().st_mode) == 0o600
    assert "test-only" not in Path(at.state).read_text()
    for drop in at.holds:
        assert f"ConditionPathExists=!{at.hold}" in Path(drop).read_text()


def _kept(at):
    data = Path(at.data)
    assert (data / "vms/disk").read_bytes() == b"disk"
    assert (data / "lxc/root").read_bytes() == b"guest"
    assert (data / "backups/manual").read_bytes() == b"keep"


def test_health_success_retains_private_data_and_protects_old_volumes(place):
    at = place
    _ask(at)
    data = Path(at.data)
    assert root.start(at, _run) == "trying"
    doc = root.state(at)
    closed = Path(at.before, doc["stamp"])
    assert (closed / "data/notes.db").read_bytes() == b"notes"
    assert (closed / "data/secret.key").read_bytes() == b"test only"
    assert (closed / "data/new-kind").read_bytes() == b"unknown"
    assert json.loads((closed / "people.json").read_text()) == {"1": "former"}
    assert (closed / "lists/encrypted_folders.json").exists()
    for folder in (Path(at.before), closed, closed / "data", closed / "lists", Path(at.aside)):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert not Path(at.hold).exists() and not (data / "users.db").exists()
    assert not Path(at.etc, "admin-verifiers.json").exists()
    assert Path(at.exports).read_text() == "/manual share(ro)\n"
    assert json.loads((data / "vm_household.json").read_text())["makers"] == "admins"
    papers = json.loads((data / "encrypted_folders.json").read_text())["folders"]["papers"]
    assert papers == {"people": [], "password": "", "path": "papers"}
    smb = json.loads((data / "smb_accounts.json").read_text())
    assert smb["uids"] == {} and smb["next"] >= 27000
    assert root.settle(at, _run, lambda *a, **kw: (True, "")) == "done"
    assert root.kept(at)[0]["id"] == doc["stamp"]
    assert (closed / "data/secret.key").read_bytes() == b"test only"
    assert apps_kept.volumes() == {"photos"}
    assert not Path(at.unit).exists()
    assert not (data / "backups/daily").exists()
    _kept(at)


def test_unhealthy_first_start_reverts_even_the_private_lists_and_sidecars(place):
    at = place
    data = Path(at.data)
    before = {f: f.read_bytes() for f in data.rglob("*") if f.is_file()}
    _ask(at)
    assert root.start(at, _run) == "trying"
    (data / "users.db").write_bytes(b"new accounts")
    (data / "users.db-wal").write_bytes(b"new transaction")
    assert root.settle(at, _run, lambda *a, **kw: (False, "unwell")) == "back"
    assert root.start(at, _run) == "back"
    assert all(f.read_bytes() == old for f, old in before.items())
    assert not (data / "users.db-wal").exists()
    assert Path(at.etc, "admin-verifiers.json").read_text() == "old verifier"
    assert "# Kiboto NFS" in Path(at.exports).read_text()
    assert not Path(at.hold).exists() and not Path(at.unit).exists()
    assert not apps_kept.volumes()
    _kept(at)


def test_failed_move_puts_everything_back(place, monkeypatch):
    _ask(place)
    original = root._move

    def fault(src, dst):
        if src.endswith("/users.db"):
            raise OSError("no space")
        original(src, dst)

    monkeypatch.setattr(root, "_move", fault)
    assert root.start(place, _run) == "back"
    assert Path(place.data, "users.db").exists()
    assert Path(place.data, "notes.db").read_bytes() == b"notes"
    assert Path(place.data, "backups/daily").exists()
    _kept(place)


def test_interrupted_rollback_cannot_release_the_hold_until_complete(place, monkeypatch):
    _ask(place)
    original = root._move

    def stop(src, dst):
        if src.endswith("/users.db"):
            raise InterruptedError
        original(src, dst)

    def interrupted(*_):
        raise InterruptedError

    with monkeypatch.context() as m:
        m.setattr(root, "_move", stop)
        m.setattr(root, "_put_back", interrupted)
        with pytest.raises(InterruptedError):
            root.start(place, _run)
    assert Path(place.hold).exists()
    assert root.start(place, _run) == "back"
    assert Path(place.data, "notes.db").read_bytes() == b"notes"
    _kept(place)


def test_corrupt_note_cannot_release_an_interrupted_reset(place):
    Path(place.hold).write_text("incomplete")
    Path(place.state).write_text("bad")
    with pytest.raises(RuntimeError):
        root.start(place, _run)
    assert Path(place.hold).exists()


def test_wrong_password_changed_list_stale_request_and_cancel(place):
    at = place
    shown = root.look_here(at, _run)
    with pytest.raises(PermissionError):
        root.ask_here(OWNER, "wrong", shown["mark"], at, _run)
    Path(at.data, "unknown-again").touch()
    with pytest.raises(SaidError):
        root.ask_here(OWNER, "test-only", shown["mark"], at, _run)
    assert not Path(at.unit).exists()
    _ask(at)
    assert root.cancel_here(at, _run) == {"asked": False}
    assert not Path(at.state).exists() and not Path(at.unit).exists()
    _ask(at)
    root._save({**root.state(at), "at": 1}, at)
    assert root.start(at, _run) == "back"
    assert Path(at.data, "notes.db").read_bytes() == b"notes"


@pytest.mark.parametrize("change", ["stamp", "app", "file"])
def test_restart_refuses_a_collision_or_unapproved_contents(place, change):
    _ask(place)
    if change == "stamp":
        stamp = root.time.strftime("%Y-%m-%d-%H%M%S", root.time.gmtime(root.state(place)["at"]))
        Path(place.before, stamp).mkdir(parents=True)
    if change == "app":
        Path(place.docker, NEW).mkdir()
    if change == "file":
        Path(place.data, "another-new-kind").touch()
    assert root.start(place, _run) == "back"
    assert Path(place.data, "users.db").exists()
    _kept(place)


def test_unreadable_mounts_or_mounted_settings_block_the_move(place):
    at = place
    Path(at.mounts).unlink()
    assert not root.look_here(at, _run)["mark"]
    Path(at.mounts).write_text(MOUNT + f"22 1 8:1 / {at.data}/users.db rw - ext4 /dev/test rw\n")
    assert not root.look_here(at, _run)["mark"]


def test_unknown_mounts_during_cleanup_keep_the_old_files(place):
    _ask(place)
    assert root.start(place, _run) == "trying"
    Path(place.mounts).unlink()
    assert root.settle(place, _run, lambda *a, **kw: (True, "")) == "clearing"
    assert list(Path(place.aside).rglob("users.db"))
    Path(place.mounts).write_text(MOUNT)
    assert root.settle(place, _run) == "done"


def test_retry_inventory_before_dropping_containers(place):
    _ask(place)
    assert root.start(place, _run) == "trying"
    index = Path(apps_kept.FILE)
    index.write_text("not-json")
    assert root.settle(place, _run, lambda *a, **kw: (True, "")) == "clearing"
    assert index.read_text() == "not-json"
    assert root.state(place)["still"]["apps"] == 1
    index.write_text('{"apps":[]}')
    assert root.settle(place, _run) == "done"
    assert apps_kept.volumes() == {"photos"}


def test_a_broken_volume_list_cannot_be_overwritten(place):
    path = Path(apps_kept.FILE)
    path.write_text('{"apps":[{"name":"demo","volumes":"photos","folders":[]}]}')
    with pytest.raises(apps_kept.Unreadable):
        apps_kept.volumes()


def test_reset_keeps_the_exhausted_account_range_exhausted(place):
    Path(place.data, "smb_accounts.json").write_text(json.dumps({"next": smb_accounts.LAST_UID}))
    assert root.next_number(place) == smb_accounts.LAST_UID


def test_public_services_do_not_offer_deleting_private_content():
    assert not hasattr(root, "delete_kept_here")
    assert not hasattr(web, "delete_kept")
    assert not hasattr(apps_kept, "delete")


def test_the_file_lists_are_disjoint_and_unrecognised_data_is_private():
    assert not (names.GOES & names.STAYS or names.GOES & names.CLOSED or names.STAYS & names.CLOSED)
    assert names.answer("users.db-wal") == "goes"
    assert names.answer("notes.db-shm") == "closed"
    assert names.answer("vms") == names.answer("lxc") == "stays"
    assert not names.known("future-module.json")
    assert names.answer("future-module.json") == "closed"


def test_a_power_cut_mid_move_resumes_without_replacing_the_first_private_files(place, monkeypatch):
    class Cut(BaseException):
        pass

    original = root._move

    def stop(src, dst):
        if src.endswith("/users.db"):
            raise Cut
        original(src, dst)

    _ask(place)
    with monkeypatch.context() as m:
        m.setattr(root, "_move", stop)
        with pytest.raises(Cut):
            root.start(place, _run)
    assert root.state(place)["phase"] == "moving" and Path(place.hold).exists()
    assert root.start(place, _run) == "trying"
    assert root.settle(place, _run, lambda *a, **kw: (True, "")) == "done"
    stamp = root.kept(place)[0]["id"]
    assert Path(place.before, stamp, "data/notes.db").read_bytes() == b"notes"
    _kept(place)


def test_two_failed_starts_restore_the_original_files(place):
    _ask(place)
    for _ in range(root.STARTS):
        assert root.start(place, _run) == "trying"
    assert root.start(place, _run) == "back"
    assert Path(place.data, "notes.db").read_bytes() == b"notes"
    assert Path(place.data, "users.db").exists()


def test_links_and_foreign_files_are_not_followed(place, tmp_path):
    other = tmp_path / "outside"
    other.write_text("private")
    Path(place.data, "future").symlink_to(other)
    assert "future" in root.look_here(place, _run)["left"]
    Path(place.data, "security.json").symlink_to(other)
    assert not root.look_here(place, _run)["mark"]
    assert other.read_text() == "private"


def test_only_the_managed_os_can_queue_a_reset(place, monkeypatch):
    seen = root.look_here(place, _run)["mark"]
    monkeypatch.setattr(root.runtime, "managed_host", lambda: False)
    with pytest.raises(ValueError):
        root.ask_here(OWNER, "test-only", seen, place, _run)
    monkeypatch.setattr(root.os, "geteuid", lambda: 123)
    with pytest.raises(PermissionError):
        root.look_here(place, _run)
    assert not Path(place.state).exists()


def test_no_reset_while_system_files_are_changing(monkeypatch):
    from backend.services import system_disk_start

    monkeypatch.setattr(system_disk_start, "disk_busy", lambda run: False)
    monkeypatch.setattr(system_disk_start, "state", lambda: {})
    monkeypatch.setattr(root.boot_environments, "detect_root_layout", lambda: {})
    seen = []

    def pending(layout, prefix, run, locked=False):
        seen.append((prefix, run, locked))
        return "update"

    monkeypatch.setattr(root.system_disk_clean, "waits_for", pending)
    with pytest.raises(SaidError):
        root._nothing_else(_run)
    assert seen == [(root.native_update.PREFIX, _run, False)]


def test_verify_the_copy_and_reject_a_replacement_expiry_or_link(tmp_path, monkeypatch):
    folder = tmp_path / web.pool_copy.FOLDER
    folder.mkdir()
    key = folder / web.pool_copy.WRAPPED
    key.write_text("demo")
    archive = folder / web.pool_copy.ARCHIVE
    archive.write_bytes(b"encrypted")
    pools = [{"mountpoint": str(tmp_path), "name": "test"}]
    monkeypatch.setattr(web.pool_copy, "pools", lambda: pools)

    def backup(force):
        assert force is True
        return {"test": "copied"}

    monkeypatch.setattr(web.pool_copy, "copy_if_due", backup)
    monkeypatch.setattr(web, "_made", {})
    monkeypatch.setattr(web.machine_key, "key_text", lambda: "test")
    monkeypatch.setattr(web.machine_key, "check_pair", lambda *a: None)
    monkeypatch.setattr(web.pool_copy, "passphrase", lambda *a: "test-only")
    buf = io.BytesIO()
    monkeypatch.setattr(web.backup_engine, "decrypt_backup", lambda *a: buf.getvalue())
    assert web.copy_now()["failed"] == ["test"]
    with zipfile.ZipFile(buf, "w") as copy:
        copy.writestr(web.backup_engine.MANIFEST_NAME, "manifest")
        copy.writestr("users.db", "people")
    assert web.copy_now()["copied"] == ["test"]
    assert web.still_there(["test"])
    with monkeypatch.context() as m:
        at = web._made["test"][0]
        m.setattr(web.time, "time", lambda: at + web.COPY_COUNTS_FOR)
        assert not web.still_there(["test"])
    replacement = tmp_path / "replacement"
    replacement.write_text("demo")
    replacement.replace(key)
    assert not web.still_there(["test"])
    key.unlink()
    key.symlink_to(archive)
    assert web.copy_now()["failed"] == ["test"]


def test_web_process_requires_the_list_and_a_verified_copy_even_with_a_waiver(monkeypatch):
    sent = []
    monkeypatch.setattr(web, "_stands_in", lambda: False)
    shown = {"people": [OWNER], "pools": ["safe"]}
    monkeypatch.setattr(web, "_shown", lambda: shown)
    monkeypatch.setattr(web.pool_copy, "pools", lambda: [])
    monkeypatch.setattr(web.door, "via", lambda op, fn, **kw: sent.append((op, kw)))
    seen = web._mark(shown) + "f" * 64
    with pytest.raises(SaidError):
        web.ask(OWNER, "pw", seen, [], False)
    with pytest.raises(SaidError):
        web.ask(OWNER, "pw", seen, ["missing"], False)
    with pytest.raises(SaidError):
        web.ask(OWNER, "pw", seen, [], True)
    monkeypatch.setattr(web, "still_there", lambda pools: pools == ["safe"])
    with pytest.raises(SaidError):
        web.ask(OWNER, "pw", seen, ["safe"], True)
    with pytest.raises(SaidError):
        web.ask(OWNER, "pw", "0" * 128, ["safe"], False)
    assert not sent
    web.ask(OWNER, "pw", seen, ["safe"], False)
    assert sent == [("sysreset.ask", {"user_id": OWNER, "password": "pw", "seen": "f" * 64})]
    monkeypatch.setattr(web, "_stands_in", lambda: True)
    with pytest.raises(SaidError):
        web.ask(OWNER, "pw", seen, ["safe"], False)
    assert len(sent) == 1


def test_api_checks_the_person_confirmation_and_work_before_any_reboot(monkeypatch):
    order = []
    monkeypatch.setattr(api, "refuse_unless_person", lambda p: order.append("person"))
    monkeypatch.setattr(api, "confirm_or_raise", lambda req, p, op, what: order.append(op))
    monkeypatch.setattr(api, "nothing_in_the_way", lambda: order.append("work"))
    monkeypatch.setattr(api, "_power", lambda what, forced: order.append(what) or True)
    req = api.ResetIn(current_password="wrong", seen="f" * 128, copied=["safe"])
    who = SimpleNamespace(user_id=OWNER)

    def ask(user, password, *args):
        order.append("root")
        _check(user, password)
        return {"asked": True}

    monkeypatch.setattr(web, "ask", ask)
    refused = asyncio.run(api.reset_settings(req, None, who))
    assert refused.status_code == 403 and order == ["person", "system.reset", "work", "root"]
    order.clear()
    req.current_password = "test-only"
    assert asyncio.run(api.reset_settings(req, None, who)) == {"asked": True, "restarts": True}
    assert order == ["person", "system.reset", "work", "root", "reboot"]

    def changed(*args):
        raise SaidError("Changed", "sysreset_changed")

    monkeypatch.setattr(web, "ask", changed)
    order.clear()
    with pytest.raises(ApiError) as exc:
        asyncio.run(api.reset_settings(req, None, who))
    assert exc.value.status_code == 409 and "reboot" not in order


def test_reused_folders_and_volumes_are_never_counted_as_free(place, tmp_path, monkeypatch):
    from backend.hardware.pal import system_disk

    root_path = tmp_path / "appdata"
    active, free, pool = (root_path / name for name in ("active", "free", "pool"))
    for folder in (active, free, pool):
        folder.mkdir(parents=True)
    old = [{"name": "demo", "volumes": ["kept", "lost"], "folders": [str(active), str(free)]}]
    more = [{"name": "demo", "volumes": ["used"], "folders": [str(pool)]}]
    assert not apps_kept.page()
    apps_kept.add(old, apps_kept.FILE)
    apps_kept.add(more, apps_kept.FILE)

    def docker(method, path, timeout):
        assert method == "GET"
        if path == "/containers/json?all=1":
            return 200, [{"Id": NEW}]
        if path == f"/containers/{NEW}/json":
            return 200, {
                "Mounts": [
                    {"Type": "bind", "Source": str(active / "child")},
                    {"Type": "volume", "Name": "used"},
                ]
            }
        if path == "/volumes":
            return 200, {"Volumes": [{"Name": "used"}, {"Name": "kept"}]}
        assert path == "/system/df?type=volume"
        return 200, {"Volumes": [{"Name": "kept", "UsageData": {"Size": 55}}]}

    scanned = []
    monkeypatch.setattr(docker_client, "docker_request", docker)
    monkeypatch.setattr(system_disk, "on_it", lambda p: p != str(pool))
    monkeypatch.setattr(system_disk, "allocated", lambda p: scanned.append(p) or 45)
    assert apps_kept.page() == [{"name": "demo", "bytes": 100, "more": True}]
    assert scanned == [str(free)]
    assert apps_kept.volumes() == {"kept", "lost", "used"}


def test_summary_counts_the_same_things_as_the_persons_list(place, monkeypatch):
    from backend import config, users_db
    from backend.hardware import docker_stats
    from backend.hardware.pal import system_disk
    from backend.services import data_health, ha_link, lxc_machines, vm_qemu

    monkeypatch.setattr(config, "DATA_DIR", place.data)
    monkeypatch.setattr(config, "POOL_PATH", place.data)
    monkeypatch.setattr(users_db, "list_users", lambda: [{"id": OWNER}])
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [{"id": "vm"}])
    monkeypatch.setattr(lxc_machines, "containers", lambda: [{"name": "debian"}])
    monkeypatch.setattr(ha_link, "role", lambda: "")
    monkeypatch.setattr(data_health, "_snapshot_dirs", lambda folder: ["copy"])
    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda: [{"id": OLD, "name": "demo"}])
    monkeypatch.setattr(system_disk, "on_it", lambda p: True)
    monkeypatch.setattr(system_disk, "_folders", lambda p: ["demo"])
    monkeypatch.setattr(system_disk, "allocated", lambda p: 1024)
    monkeypatch.setattr(web.pool_copy, "pools", lambda: [{"name": "my-pool"}])
    monkeypatch.setattr(web.boot_environments, "_read_status", lambda _: {"copies": [{"name": "old"}]})
    monkeypatch.setattr(web.door, "via", lambda op, fn: fn(place, _run))
    shown = asyncio.run(api.get_system_reset())
    assert shown["mark"] == web._mark(web._shown()) + root.look_here(place, _run)["mark"]
    assert all(shown[k] == 1 for k in ("people", "machines", "light", "apps", "copies", "old_copies"))
    assert shown["pools"] == ["my-pool"]
    assert shown["on_disk"] == {"apps": ["demo"], "bytes": 1024}
    assert not shown["stands_in"]
    assert "notes" in shown["kinds"] and "box" in shown["kinds"]
    _ask(place)
    assert asyncio.run(api.cancel_reset()) == {"asked": False}


def test_reset_keeps_the_requested_note_when_restart_is_delayed(monkeypatch):
    monkeypatch.setattr(api, "refuse_unless_person", lambda p: None)
    monkeypatch.setattr(api, "confirm_or_raise", lambda *a: None)
    monkeypatch.setattr(api, "nothing_in_the_way", lambda: None)
    monkeypatch.setattr(web, "ask", lambda *a: {"asked": True})

    def unavailable(*args):
        raise OSError("restart later")

    monkeypatch.setattr(api, "_power", unavailable)
    req = api.ResetIn(current_password="test-only", seen="f" * 128, copied=["safe"])
    who = SimpleNamespace(user_id=OWNER)
    assert asyncio.run(api.reset_settings(req, None, who)) == {"asked": True, "restarts": False}


def test_reset_requires_all_preparation_steps(place):
    def fail_enable(cmd, timeout):
        if cmd[1] == "enable":
            return 1, "unit unavailable"
        return _run(cmd, timeout)

    seen = root.look_here(place, _run)["mark"]
    with pytest.raises(SaidError):
        root.ask_here(OWNER, "test-only", seen, place, fail_enable)
    assert not Path(place.state).exists()
    assert not any(Path(f).exists() for f in (place.unit, *place.holds))
    assert Path(place.data, "notes.db").read_bytes() == b"notes"


@pytest.mark.parametrize("faces", [False, True])
def test_rollback_moves_the_new_models_folder_whole_without_following_a_replacement(place, tmp_path, faces):
    models = Path(place.data, "models")
    models.mkdir()
    (models / "weights").write_bytes(b"old weights")
    if faces:
        (models / "faces").mkdir()
        (models / "faces" / "data").write_bytes(b"original")
    _ask(place)
    assert root.start(place, _run) == "trying"
    elsewhere = tmp_path / "unrelated"
    elsewhere.mkdir()
    (elsewhere / "faces").write_bytes(b"unrelated data")
    models.symlink_to(elsewhere, target_is_directory=True)
    assert root.settle(place, _run, lambda *a, **kw: (False, "unwell")) == "back"
    assert root.start(place, _run) == "back"
    assert (elsewhere / "faces").read_bytes() == b"unrelated data"
    assert not models.is_symlink()
    assert (models / "weights").read_bytes() == b"old weights"
    assert (models / "faces").exists() == faces
    if faces:
        assert (models / "faces" / "data").read_bytes() == b"original"


@pytest.mark.parametrize("answer", [(1, ""), (3, "inactive"), (4, "unknown\ninactive"), (0, "inactive\ninactive")])
def test_uncertain_service_state_prevents_the_first_move(place, answer):
    _ask(place)

    def uncertain(cmd, timeout):
        if cmd[1] == "is-active":
            return answer
        return _run(cmd, timeout)

    assert root.start(place, uncertain) == "back"
    assert root.state(place)["back"] == "running"
    assert Path(place.data, "notes.db").read_bytes() == b"notes"
    assert not Path(place.hold).exists()
    assert not Path(place.before).exists()


@pytest.mark.parametrize("copied", [["one"], ["one", "one"], ["one", "two", "two"], ["one", "three"]])
def test_reset_api_rejects_partial_duplicate_or_changed_pool_lists(monkeypatch, copied):
    checked = []
    shown = {"pools": ["one", "two"]}
    monkeypatch.setattr(api, "refuse_unless_person", lambda p: None)
    monkeypatch.setattr(api, "confirm_or_raise", lambda *args: None)
    monkeypatch.setattr(api, "nothing_in_the_way", lambda: None)
    monkeypatch.setattr(api, "_power", lambda *args: pytest.fail("an unverified reset must not restart"))
    monkeypatch.setattr(web, "_stands_in", lambda: False)
    monkeypatch.setattr(web, "_shown", lambda: shown)
    monkeypatch.setattr(web, "still_there", lambda pools: checked.append(pools) or True)
    monkeypatch.setattr(web.door, "via", lambda *a, **kw: pytest.fail("incomplete verification reached root"))
    req = api.ResetIn(current_password="test-only", seen=web._mark(shown) + "a" * 64, copied=copied)
    with pytest.raises(ApiError) as exc:
        asyncio.run(api.reset_settings(req, None, SimpleNamespace(user_id=OWNER)))
    assert exc.value.status_code == 409 and not checked


@pytest.mark.parametrize(
    "note",
    [{"job": {"kind": "add"}}, {"left": {"id": "other"}}, {"moved": {"trying": True}}, {"moved": {"unwell": True}}],
)
def test_unsettled_disks_block_reset_before_a_power_change(monkeypatch, note):
    from backend.services import system_disk_start

    monkeypatch.setattr(system_disk_start, "disk_busy", lambda run: False)
    monkeypatch.setattr(system_disk_start, "state", lambda: note)
    monkeypatch.setattr(root.boot_environments, "detect_root_layout", lambda: pytest.fail("already blocked"))
    with pytest.raises(SaidError):
        root._nothing_else(_run)


def test_disk_lock_serializes_reset_requests_and_cancellation(place):
    import fcntl

    from backend.services import system_disk_start

    shown = root.look_here(place, _run)
    with open(system_disk_start.WORK_LOCK, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SaidError):
            root.ask_here(OWNER, "test-only", shown["mark"], place, _run)
        assert not Path(place.state).exists()
    _ask(place)
    with open(system_disk_start.WORK_LOCK, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SaidError):
            root.cancel_here(place, _run)
        assert root.state(place)["phase"] == "asked"
    assert root.cancel_here(place, _run) == {"asked": False}


@pytest.mark.parametrize("later", [False, True])
def test_unmovable_private_item_blocks_direct_request_and_startup(place, tmp_path, later):
    target = tmp_path / "private"
    target.write_bytes(b"private")
    if later:
        _ask(place)
    Path(place.data, "notes.db").unlink()
    Path(place.data, "notes.db").symlink_to(target)
    if later:
        assert root.start(place, _run) == "back"
        assert root.state(place)["back"] == "stuck"
    else:
        shown = root.look_here(place, _run)
        assert "notes.db" in shown["left"]
        with pytest.raises(SaidError):
            root.ask_here(OWNER, "test-only", shown["mark"], place, _run)
        assert not Path(place.state).exists()
    assert not Path(place.before).exists()
    assert target.read_bytes() == b"private"


@pytest.fixture
def cloud_guard(place, monkeypatch):
    from backend.api import system
    from backend.services import encrypted_folders, jobs, rclone_engine

    folder = Path(place.data, "rclone")
    monkeypatch.setattr(rclone_engine.config, "RCLONE_CONFIG_FILE", str(folder / "config"))
    monkeypatch.setattr(rclone_engine.config, "RCLONE_CACHE_DIR", str(folder / "cache"))
    monkeypatch.setattr(rclone_engine.config, "REMOTES_PATH", str(folder / "remotes"))
    monkeypatch.setattr(rclone_engine, "_rclone_engine", None)
    monkeypatch.setattr(rclone_engine, "_PERSON_ENGINES", {})
    monkeypatch.setattr(jobs, "job_manager", jobs.JobManager(_history_loaded=True, _cut_off_told=True))
    monkeypatch.setattr(jobs, "SOURCES", {"sync": (jobs._cloud_syncs, None)})
    monkeypatch.setattr(encrypted_folders, "listing", lambda: [])
    # Conftest stubs the power check for unrelated update tests. Exercise the real check here.
    monkeypatch.setattr(system, "busy_work", check_live_jobs)
    monkeypatch.setattr(system, "_package_work_now", lambda whole: False)
    return system, rclone_engine, folder


def test_first_power_check_does_not_invalidate_the_approved_settings(place, cloud_guard):
    system, engine, folder = cloud_guard
    reviewed = root.look_here(place, _run)["mark"]
    system.nothing_in_the_way()
    assert engine._rclone_engine is None and not folder.exists()
    assert reviewed and root.look_here(place, _run)["mark"] == reviewed
    folder.mkdir()
    (folder / "config").write_text("a real cloud account")
    assert root.look_here(place, _run)["mark"] != reviewed
    with pytest.raises(SaidError):
        root.ask_here(OWNER, "test-only", reviewed, place, _run)


@pytest.mark.parametrize("status", ["running", "paused"])
def test_both_private_and_shared_transfers_hold_a_restart(cloud_guard, monkeypatch, status):
    system, engine, _ = cloud_guard
    job = {"id": "private-id", "status": status, "src": "confidential", "dst": "private-records"}
    engine._PERSON_ENGINES["alex/test"] = SimpleNamespace(get_sync_jobs=lambda: [job, job])
    with pytest.raises(ApiError) as error:
        system.nothing_in_the_way()
    assert error.value.body_extra["busy"] == [
        {"name": "Cloud sync", "text": {"msg_key": "jobs.kind_cloud_sync", "params": {}}}
    ]
    assert system.busy_work() == ["Cloud sync"]
    job["status"] = "success"
    system.nothing_in_the_way()
    shared = dict(job, id="shared", src="library", dst="backup", status=status)
    monkeypatch.setattr(engine, "_rclone_engine", SimpleNamespace(get_sync_jobs=lambda: [shared]))
    with pytest.raises(ApiError):
        system.nothing_in_the_way()
    assert system.busy_work() == ["Sync library → backup"]


def test_docker_clean_up_skips_all_volumes_when_any_were_kept(place, monkeypatch):
    from backend.services import docker_cleanup

    # NEW is a named volume even though its name looks exactly like an anonymous volume ID.
    calls = []

    def docker(method, path, timeout):
        calls.append((method, path))
        if path == "/system/df":
            return 200, {"Volumes": [{"Name": n, "UsageData": {"Size": 7}} for n in (OLD, NEW)]}
        return 200, {"VolumesDeleted": [NEW]}

    monkeypatch.setattr(docker_cleanup, "_docker_request", docker)
    for inventory, status in [
        ("unreadable", 503),
        (json.dumps({"apps": [{"name": "photo", "folders": [], "volumes": [OLD]}]}), 409),
    ]:
        Path(apps_kept.FILE).write_text(inventory)
        assert docker_cleanup._prune_volumes(1)[0] == status
        assert docker_cleanup.get_docker_system_df()["volumes"]["reclaimable_bytes"] == 0
        assert calls == [("GET", "/system/df")]
        calls.clear()
    Path(apps_kept.FILE).write_text('{"apps":[]}')
    assert docker_cleanup._prune_volumes(1)[0] == 200
    assert calls == [("POST", "/volumes/prune")]


def test_unreadable_inventory_folder_does_not_enable_a_volume_sweep(place, monkeypatch):
    from backend.services import docker_cleanup

    real = os.lstat

    def cannot_list(path, *args, **kwargs):
        if path == apps_kept.FILE:
            raise PermissionError("cannot inspect the inventory")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", cannot_list)
    monkeypatch.setattr(docker_cleanup, "_docker_request", lambda *a, **kw: pytest.fail("unexpected volume sweep"))
    assert docker_cleanup._prune_volumes(1)[0] == 503
