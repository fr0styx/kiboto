"""OS9-OSIMAGE-1, -3, -4, -11, -12: updates on Kiboto OS leave root's files root's, run one at a time
with Debian's package work, refuse on a full system disk, let a copy of the system be deleted, and
go back with the code of the version gone back to."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from backend.errors import SaidError
from backend.services import boot_environments as be
from backend.services import data_snapshot, host_door, native_update, package_work, web_user

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _not_this_machines(tmp_path, monkeypatch):
    """Never this machine's dpkg lock, update lock or free space."""
    monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(tmp_path / "no-dpkg"))
    monkeypatch.setattr(package_work, "PREFIX", str(tmp_path / "no-opt"))
    monkeypatch.setattr(native_update, "UPDATE_ROOM_BYTES", 0)


# --- OS9-OSIMAGE-1/-12: root's files in the data folder ----------------------------------------------
def _as_someone_elses(monkeypatch):
    """Every file looks like the web user's (999), whoever runs the test (root on the NAS image)."""
    real_stat, real_fstat = os.stat, os.fstat

    def other(st):
        return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, 999, 999, st.st_size, 0, 0, 0))

    monkeypatch.setattr(os, "stat", lambda *a, **k: other(real_stat(*a, **k)))
    monkeypatch.setattr(os, "fstat", lambda fd: other(real_fstat(fd)))
    done = []
    monkeypatch.setattr(os, "fchown", lambda fd, u, g: done.append(("fchown", u, g)))
    monkeypatch.setattr(os, "fchmod", lambda fd, m: done.append(("fchmod", m)))
    monkeypatch.setattr(os, "chown", lambda p, u, g, **k: done.append(("chown", p, u, g)))
    monkeypatch.setattr(web_user, "_web_gid", lambda: 999)
    monkeypatch.setattr(web_user, "_web_uid", lambda: 999)
    return done


def test_samba_private_and_roots_logs_go_back_to_root(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "samba" / "private" / "msg.sock").mkdir(parents=True)
    (data / "samba" / "private" / "passdb.tdb").write_text("x")
    (data / "samba" / "smb.conf").write_text("x")
    for name in ("door-audit.log", "door-audit.log.1", "docker-proxy-audit.log.2", "users.db"):
        (data / name).write_text("")
    os.symlink("/etc/shadow", data / "door-audit.log.3")  # a link is never opened
    done = _as_someone_elses(monkeypatch)
    said = web_user.keep_roots_own(str(data))
    assert said[0] == "samba/private"
    assert {"samba/private/msg.sock", "samba/private/passdb.tdb"} <= set(said)
    assert "samba/smb.conf" not in said and "users.db" not in said
    assert {"door-audit.log", "door-audit.log.1", "docker-proxy-audit.log.2"} <= set(said)
    assert "door-audit.log.3" not in said
    assert ("fchown", 0, 0) in done and ("fchmod", 0o700) in done  # the folder and msg.sock: smbd insists
    assert ("fchown", 0, 999) in done and ("fchmod", 0o640) in done  # the logs: read by the web user's group
    assert web_user.keep_roots_own(str(tmp_path / "missing")) == []


def test_a_link_in_place_of_the_samba_folder_is_not_followed(tmp_path, monkeypatch):
    data, elsewhere = tmp_path / "data", tmp_path / "etc"
    (elsewhere / "private").mkdir(parents=True)
    data.mkdir()
    os.symlink(elsewhere, data / "samba")
    done = _as_someone_elses(monkeypatch)
    assert web_user.keep_roots_own(str(data)) == [] and done == []


def test_a_failure_is_said_and_the_rest_goes_on(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "samba" / "private").mkdir(parents=True)
    (data / "door-audit.log").write_text("")
    _as_someone_elses(monkeypatch)

    def refused(fd, u, g):
        raise PermissionError("not root")

    monkeypatch.setattr(os, "fchown", refused)
    assert web_user.keep_roots_own(str(data)) == []


def test_the_door_puts_them_right_at_its_start(monkeypatch):
    seen = []
    monkeypatch.setattr(web_user, "keep_roots_own", lambda d: seen.append(d) or ["samba/private"])
    assert host_door.roots_own_at_start() == ["samba/private"] and seen == [host_door.DATA_DIR]

    def broken(d):
        raise OSError("gone")

    monkeypatch.setattr(web_user, "keep_roots_own", broken)
    assert host_door.roots_own_at_start() == []


def test_a_restore_leaves_what_isnt_kibotos_in_place(tmp_path, monkeypatch):
    """Without root (the web user) Samba's private folder is root's: a snapshot leaves it out, and a
    restore keeps today's, also from an older snapshot that root took with it inside."""
    data, snap = tmp_path / "data", tmp_path / "snap"
    (data / "samba" / "private").mkdir(parents=True)
    (data / "samba" / "private" / "passdb.tdb").write_text("today")
    (data / "samba" / "smb.conf").write_text("today")
    (data / "samba" / "old.conf").write_text("gone after")
    (data / "samba" / "stale").mkdir()
    (snap / "samba" / "private").mkdir(parents=True)
    (snap / "samba" / "private" / "passdb.tdb").write_text("then")
    (snap / "samba" / "smb.conf").write_text("then")
    (snap / "manifest.json").write_text(json.dumps({"files": ["samba/"]}))
    monkeypatch.setattr(data_snapshot, "_unreadable", lambda p: os.path.basename(p) == "private")
    assert data_snapshot.restore_snapshot(str(snap), str(data)) == ["samba/"]
    assert (data / "samba" / "smb.conf").read_text() == "then"
    assert (data / "samba" / "private" / "passdb.tdb").read_text() == "today"
    assert not (data / "samba" / "old.conf").exists() and not (data / "samba" / "stale").exists()
    os.symlink(tmp_path, data / "rclone")  # a link in a folder's place goes; it is never followed
    (snap / "rclone").mkdir()
    (snap / "manifest.json").write_text(json.dumps({"files": ["rclone/"]}))
    data_snapshot.restore_snapshot(str(snap), str(data))
    assert (data / "rclone").is_dir() and not (data / "rclone").is_symlink()


# --- OS9-OSIMAGE-3: one at a time with Debian's package work -------------------------------------------
def _holder(path: Path, how: str):
    """Another process holding a lock on `path` (fcntl or flock), until its stdin closes."""
    code = (
        "import fcntl, os, sys\n"
        f"fd = os.open({str(path)!r}, os.O_RDWR | os.O_CREAT)\n"
        + ("fcntl.lockf(fd, fcntl.LOCK_EX)\n" if how == "fcntl" else "fcntl.flock(fd, fcntl.LOCK_EX)\n")
        + "print('held', flush=True)\nsys.stdin.read()\n"
    )
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert p.stdout is not None and p.stdout.readline().strip() == "held"
    return p


def _let_go(p):
    assert p.stdin is not None
    p.stdin.close()
    p.wait(timeout=30)


def test_debians_package_work_is_said_in_plain_words(tmp_path, monkeypatch):
    lock = tmp_path / "lock-frontend"
    lock.write_text("")
    monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(lock))

    def states(text):
        return lambda cmd, timeout=30: (0 if "active" in text.split() else 3, text)

    assert package_work.debian_at_work(states("inactive\ninactive\ninactive\n")) == ""
    said = package_work.debian_at_work(states("inactive\nactive\ninactive\n"))
    assert said.startswith("The kernel, ZFS and Docker") and said.endswith(package_work.LATER)
    assert package_work.debian_at_work(states("inactive\ninactive\nactivating\n")).startswith("Debian's daily")
    p = _holder(lock, "fcntl")
    try:
        assert package_work.debian_at_work(states("")) == package_work.DPKG_SAID + package_work.LATER
        with package_work.dpkg_quiet(wait=0, path=str(lock)) as quiet:
            assert quiet is False
    finally:
        _let_go(p)
    assert package_work.debian_at_work(states("")) == ""
    with package_work.dpkg_quiet(wait=0, path=str(lock)) as quiet:
        assert quiet is True
    with package_work.dpkg_quiet(path=str(tmp_path / "no-dpkg")) as quiet:
        assert quiet is True  # no dpkg on this system
    with package_work.dpkg_quiet(path=str(tmp_path)) as quiet:
        assert quiet is False  # it could not be opened: said, and no copy is taken


def test_dpkg_quiet_waits_for_the_lock(tmp_path):
    lock = tmp_path / "lock-frontend"
    lock.write_text("")
    p = _holder(lock, "fcntl")
    waited = []
    with package_work.dpkg_quiet(wait=60, path=str(lock), sleep=lambda s: waited.append(s) or _let_go(p)) as quiet:
        assert quiet is True and waited == [2.0]


def test_a_kiboto_update_is_seen_running(tmp_path):
    prefix = tmp_path
    assert package_work.update_running(str(prefix)) is False
    (prefix / "update.lock").write_text(f"handed {1000:.0f}\n")
    assert package_work.update_running(str(prefix), now=1050) is True  # its helper on its way
    assert package_work.update_running(str(prefix), now=1500) is False
    (prefix / "update.lock").write_text("helper 12\n")
    p = _holder(prefix / "update.lock", "flock")
    try:
        assert package_work.update_running(str(prefix)) is True
        with pytest.raises(ValueError, match="Kiboto is changing its own files"):
            package_work.refuse_while_updating(str(prefix))
    finally:
        _let_go(p)
    (prefix / "update.lock").write_text("handed soon\n")
    assert package_work.update_running(str(prefix)) is False
    (prefix / "switching.json").write_text("{}")
    assert package_work.update_running(str(prefix)) is True
    assert f"PREFIX = {native_update.PREFIX!r}".replace("'", '"') in Path(package_work.__file__).read_text()
    assert package_work.UPDATE_LOCK == native_update.LOCK
    assert package_work.SWITCHING == native_update.SWITCHING
    assert package_work.HANDOVER_SECS == native_update.HANDOVER_SECS


def test_debians_work_is_refused_while_kiboto_updates(monkeypatch):
    from backend import runtime
    from backend.services import debian_updates, host_set

    monkeypatch.setattr(package_work, "update_running", lambda prefix="": True)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    with pytest.raises(ValueError, match="Kiboto is changing its own files"):
        host_set._start_here(lambda cmd, timeout=60: (3, "inactive"))
    with pytest.raises(ValueError, match="Kiboto is changing its own files"):
        debian_updates._start_here(lambda cmd, timeout=120: (3, "inactive"))


def test_the_routes_say_it_as_busy(client, auth_headers, monkeypatch):
    from backend import door, machine_key
    from backend.services import host_set

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(host_set, "status", lambda do=None: {"managed": True})

    def refused(op, here, **a):
        raise ValueError(package_work.UPDATE_SAID)

    monkeypatch.setattr(door, "via", refused)
    for path in ("/api/system/host-set/apply", "/api/system/host-set/debian"):
        r = client.post(path, headers=auth_headers)
        assert r.status_code == 409 and package_work.UPDATE_SAID in r.text


def _box(tmp_path):
    prefix = tmp_path / "opt"
    (prefix / "releases" / "now" / "venv" / "bin").mkdir(parents=True)
    os.symlink(prefix / "releases" / "now", prefix / "current")
    return prefix


def test_a_kiboto_update_waits_for_debians_work(tmp_path, monkeypatch):
    prefix = _box(tmp_path)
    recorded = []
    monkeypatch.setattr(native_update, "_record", lambda *a, **k: recorded.append(a))
    monkeypatch.setattr(native_update, "prepare", lambda *a, **k: pytest.fail("nothing is downloaded"))

    def busy(cmd, timeout=60, **k):
        return (0, "active\ninactive\ninactive\n") if cmd[:2] == ["systemctl", "is-active"] else (0, "")

    with pytest.raises(native_update.UpdateBusy, match="Debian's updates are being installed"):
        native_update.start("img", "9.9.9", str(tmp_path / "data"), 8082, str(prefix), busy)
    assert not recorded  # nothing began: nothing to say afterwards
    native_update._let_go(native_update._take_over(str(prefix), wait=0))  # the lock was let go


def test_the_door_says_debians_work_as_busy(monkeypatch):
    from backend import door

    def refused(op, here, **a):
        raise RuntimeError("Debian's updates are being installed" + package_work.LATER)

    monkeypatch.setattr(door, "via", refused)
    with pytest.raises(native_update.UpdateBusy):
        native_update._door("update.start", lambda: None)


def test_the_copy_of_the_system_waits_for_dpkg(monkeypatch):
    import contextlib

    kept = []
    monkeypatch.setattr(be, "before_update", lambda v, d: kept.append(v))
    for quiet in (False, True):
        monkeypatch.setattr(package_work, "dpkg_quiet", lambda q=quiet: contextlib.nullcontext(q))
        native_update._keep_a_copy("/opt/kiboto/releases/2.1.4-abcdef1-20261205", "/data")
    assert kept == ["2.1.4 (abcdef1)"]  # none while dpkg stayed busy


# --- OS9-OSIMAGE-4: room on the system disk, and deleting a copy -------------------------------------
def test_an_update_is_refused_on_a_full_system_disk(tmp_path, monkeypatch):
    prefix = _box(tmp_path)
    recorded = []
    monkeypatch.setattr(native_update, "_record", lambda *a, **k: recorded.append(a))
    monkeypatch.setattr(native_update, "prepare", lambda *a, **k: pytest.fail("nothing is downloaded"))
    monkeypatch.setattr(native_update, "UPDATE_ROOM_BYTES", 4 * 10**9)
    monkeypatch.setattr(be, "free_bytes", lambda place, **_kw: int(1.5e9))
    with pytest.raises(native_update.UpdateFailed, match="not enough free space on the system disk"):
        native_update.start("img", "9.9.9", "/data", 8082, str(prefix), lambda cmd, timeout=60, **k: (0, ""))
    assert recorded[0][1] == "not_applied" and "1.5 GB free" in recorded[0][2]

    def gone(place, **_kw):
        raise FileNotFoundError(place)

    monkeypatch.setattr(be, "free_bytes", gone)
    native_update._room_for_an_update(str(prefix))  # a place that is not there is not counted


NAME = "@kiboto-pre-2.1.3-20261204-1200"
LAYOUT = {
    "root_fs": "btrfs",
    "root_source": "/dev/vda2",
    "root_subvol": "@rootfs",
    "menu_entries": True,
    "started_from_copy": False,
}


@pytest.fixture
def disk(tmp_path, monkeypatch):
    top, data, esp = tmp_path / "top", tmp_path / "data", tmp_path / "efi"
    data.mkdir()
    esp.mkdir()
    for i, name in enumerate((NAME, "@kiboto-pre-packages-20261205-0100")):
        (top / name / "etc" / "kiboto").mkdir(parents=True)
        (top / name / be.MARK).write_text(json.dumps({"name": name, "made_at": 1796000000.0 + i, "kind": "apt"}))
    monkeypatch.setattr(be, "TOP_LOCK", str(tmp_path / "be.lock"))
    calls: list[list[str]] = []
    once = {"name": ""}

    def run(cmd):
        calls.append(cmd)
        out = ""
        if cmd[1:3] == ["subvolume", "delete"]:
            if "refuse" in once:
                raise subprocess.CalledProcessError(1, cmd, output="", stderr="ERROR: busy")
            import shutil

            shutil.rmtree(cmd[3])
        elif cmd[0] == "blkid" or cmd[0] == "findmnt":
            out = "ABCD-1234\n"
        elif cmd[0].endswith("grub-editenv") and cmd[2] == "list" and once["name"]:
            out = f"kiboto_once=kiboto-be-{once['name']}\n"
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    def delete(name, layout=LAYOUT):
        return be.delete_copy(
            name,
            layout=layout,
            run_fn=run,
            esp=str(esp),
            top=str(top),
            grub_script_path=str(tmp_path / "42_kiboto"),
            data_dir=str(data),
        )

    (esp / be.ONCE_ENV).parent.mkdir(parents=True)
    (esp / be.ONCE_ENV).write_bytes(b"# GRUB Environment Block\n".ljust(1024, b"#"))
    return types.SimpleNamespace(
        top=top, data=data, calls=calls, once=once, delete=delete, run=run, grub=tmp_path / "42_kiboto"
    )


def test_a_copy_of_the_system_can_be_deleted(disk):
    assert disk.delete(NAME) == {"ok": True, "deleted": NAME}
    assert not (disk.top / NAME).exists()
    assert ["update-grub"] in disk.calls and disk.calls[-2][0] == "umount"
    listed = json.loads((disk.data / be.STATUS_NAME).read_text())["copies"]
    assert [c["name"] for c in listed] == ["@kiboto-pre-packages-20261205-0100"]
    assert NAME not in disk.grub.read_text()


def test_a_copy_is_deleted_only_when_it_may_be(disk):
    for name in ("../../etc", "@kiboto-pre-gone-1"):
        with pytest.raises(SaidError, match="no such copy"):
            disk.delete(name)
    with pytest.raises(SaidError, match="from a copy already"):
        disk.delete(NAME, {**LAYOUT, "started_from_copy": True})
    with pytest.raises(SaidError, match="no such copy"):
        disk.delete(NAME, {**LAYOUT, "root_fs": "ext4"})
    disk.once["name"] = NAME
    with pytest.raises(SaidError, match="chosen for the next start"):
        disk.delete(NAME)
    disk.once["name"] = ""
    pending = disk.top / be.STAGED / be.PENDING
    pending.parent.mkdir(parents=True)
    pending.write_text(json.dumps({"from": NAME, "at": time.time()}))
    with pytest.raises(SaidError, match="main system"):
        disk.delete(NAME, LAYOUT)
    pending.unlink()
    disk.once["refuse"] = ""
    with pytest.raises(SaidError, match="could not be deleted: ERROR: busy"):
        disk.delete(NAME)
    assert (disk.top / NAME).exists() and disk.calls[-1][0] == "umount"


def test_no_copy_is_kept_on_an_almost_full_system_disk(disk, monkeypatch):
    monkeypatch.setattr(be, "free_bytes", lambda place, **_kw: int(1e9))
    res = be.create_pre_upgrade_snapshot(
        "2.1.4", layout=LAYOUT, run_fn=disk.run, top=str(disk.top), grub_script_path=str(disk.grub)
    )
    assert res == {"ok": False, "skipped": True, "reason": "low_space"}
    assert not [c for c in disk.calls if c[1:3] == ["subvolume", "snapshot"]] and disk.calls[-1][0] == "umount"


def test_the_delete_route_is_confirmed_and_goes_through_the_door(client, auth_headers, monkeypatch):
    from backend import door, machine_key

    monkeypatch.setattr(machine_key, "active", lambda: True)
    asked = []

    def via(op, here, **args):
        asked.append((op, args))
        if args["name"] == "@kiboto-pre-gone-1":
            raise SaidError("There is no such copy.", "boot_once_unknown")
        return {"ok": True}

    monkeypatch.setattr(door, "via", via)
    monkeypatch.setattr(be, "boot_environment_status", lambda **k: {"root_fs": "btrfs", "snapshots": []})
    url = "/api/system/machine/boot-environments/delete"
    r = client.post(url, json={"name": NAME}, headers=auth_headers)
    assert r.status_code == 200 and asked[-1] == ("boot.delete_copy", {"name": NAME})
    r = client.post(url, json={"name": "@kiboto-pre-gone-1"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.boot_once_unknown"
    assert client.post(url, json={"name": "../etc"}, headers=auth_headers).status_code == 422
    assert "boot.delete_copy" in host_door.OPERATIONS
    seen = []
    monkeypatch.setattr(be, "delete_copy", lambda name, **k: seen.append((name, k)) or {"ok": True})
    host_door._boot_delete_copy(NAME)
    assert seen == [(NAME, {"data_dir": host_door.DATA_DIR})]
    monkeypatch.setattr(machine_key, "active", lambda: False)
    assert client.post(url, json={"name": NAME}, headers=auth_headers).status_code == 404


@pytest.mark.real_confirmations
def test_deleting_a_copy_asks_first(client, auth_headers, monkeypatch):
    from backend import machine_key

    monkeypatch.setattr(machine_key, "active", lambda: True)
    r = client.post("/api/system/machine/boot-environments/delete", json={"name": NAME}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "system.boot_delete" and r.json()["target"] == NAME


# --- OS9-OSIMAGE-11: going back runs the code of the version gone back to ---------------------------
def _release(
    prefix,
    name,
    code='def _root_for_older():\n    pass\n# "back-latest" "recovery_pending" "KIBOTO_BACK_TO"\n',
    venv=True,
    snap="take_snapshot(a, protect=protect)\nsignin_carry.make()\nrecords_carry.machines()\n",
):
    rel = prefix / "releases" / name
    (rel / "backend" / "services").mkdir(parents=True)
    (rel / "backend" / "services" / "native_update.py").write_text(code)
    (rel / "backend" / "services" / "data_snapshot.py").write_text(snap)
    if venv:
        (rel / "venv" / "bin").mkdir(parents=True)
        (rel / "venv" / "bin" / "python").write_text("")
        (rel / "venv" / "bin" / "python").chmod(0o755)
    return rel


def test_going_back_runs_the_code_of_the_version_gone_back_to(tmp_path):
    prefix = _box(tmp_path)
    current = os.path.realpath(prefix / "current")
    good = _release(prefix, "2.1.3-abcdef1-20261201")
    assert native_update._code_for_going_back({"from_release": good.name}, str(prefix)) == os.path.realpath(good)
    old = _release(prefix, "2.0.5-1234567-20261120", code="def back():\n    pass\n")
    assert native_update._code_for_going_back({"from_release": old.name}, str(prefix)) == current
    legacy = _release(prefix, "2.1.4-1357924-20261204", code='def _root_for_older(): pass  # "back-latest"')
    assert native_update._code_for_going_back({"from_release": legacy.name}, str(prefix)) == current
    bare = _release(prefix, "2.1.2-7654321-20261203", venv=False)
    assert native_update._code_for_going_back({"from_release": bare.name}, str(prefix)) == current
    assert native_update._code_for_going_back({"from_release": "../x"}, str(prefix)) == current
    # 2.1.3 can go back, but its before-revert snapshot prunes the one it is about to put back
    unsafe = _release(prefix, "2.1.3-1111111-20261205", snap="take_snapshot(a, label=b)\n")
    assert native_update._code_for_going_back({"from_release": unsafe.name}, str(prefix)) == current
    (good / "backend" / "services" / "native_update.py").unlink()
    assert native_update._code_for_going_back({"from_release": good.name}, str(prefix)) == current


def test_the_helper_for_going_back_starts_in_that_release(tmp_path, monkeypatch):
    prefix = _box(tmp_path)
    good = _release(prefix, "2.1.3-abcdef1-20261201")
    snap = {"id": "s1", "path": "/data/backups/pre-update/s1", "from_release": good.name, "kind": "update"}
    monkeypatch.setattr(data_snapshot, "list_snapshots", lambda d: [snap])
    ran = []
    native_update._start_back_here("s1", "/data", 8082, str(prefix), lambda cmd, timeout=30: ran.append(cmd) or (0, ""))
    helper = next(c for c in ran if c[0] == "systemd-run")
    assert f"--working-directory={os.path.realpath(good)}" in helper
    assert os.path.join(os.path.realpath(good), "venv", "bin", "python") in helper


def test_the_console_revert_runs_the_version_before(tmp_path):
    script = (ROOT / "packaging" / "kiboto-cli.sh").read_text()
    assert "prev=$(cat /opt/kiboto/previous" in script and '"$back/venv/bin/python"' in script
    assert "back-latest" in script and "*..*) ;;" in script
    assert subprocess.run(["sh", "-n", str(ROOT / "packaging" / "kiboto-cli.sh")]).returncode == 0
