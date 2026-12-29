"""osdisk-1: the system disk's clean-up. What goes, and above all what always stays: a person's files,
apps and settings, and every version there is to go back to. All of it on temporary folders."""

from __future__ import annotations

import contextlib
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from backend.services import boot_environments as be
from backend.services import docker_client, host_door, native_update, package_work
from backend.services import system_disk_clean as sdc

NOW = 1_800_000_000.0
DAY = 86400
MACHINE = "0123456789abcdef0123456789abcdef"
EXT4 = {"root_fs": "ext4", "root_source": "/dev/vda2", "root_subvol": "", "started_from_copy": False}
BTRFS = {**EXT4, "root_fs": "btrfs", "root_subvol": "@rootfs", "menu_entries": True}


def _run(cmd, timeout=60):
    """dpkg's own rule for plain numbers; everything else answers with nothing."""
    if cmd[:2] == ["dpkg", "--compare-versions"]:
        a, b = ([int(n) for n in v.replace("-", ".").replace(":", ".").split(".")] for v in (cmd[2], cmd[4]))
        return (0 if a < b else 1), ""
    return 0, ""


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A Kiboto OS system disk in a folder: apt's cache, logs, versions; nothing of this machine's."""
    apt, logs, opt, data = tmp_path / "archives", tmp_path / "log", tmp_path / "opt", tmp_path / "data"
    for d in (apt / "partial", logs / "journal" / MACHINE, logs / "apt", opt / "releases", data):
        d.mkdir(parents=True)
    (tmp_path / "machine-id").write_text(MACHINE + "\n")
    (tmp_path / "status").write_text("")
    monkeypatch.setattr(sdc, "PACKAGES", str(apt.resolve()))
    monkeypatch.setattr(sdc, "DPKG_STATUS", str(tmp_path / "status"))
    monkeypatch.setattr(sdc, "LOGS", str(logs.resolve()))
    monkeypatch.setattr(sdc, "MACHINE_ID", str(tmp_path / "machine-id"))
    monkeypatch.setattr(sdc, "RESULT", str(tmp_path / "result.json"))
    monkeypatch.setattr(sdc, "_on_system_disk", lambda *a, **k: True)
    monkeypatch.setattr(sdc, "_started_at", lambda: NOW - 3600)
    monkeypatch.setattr(sdc.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(sdc.os, "geteuid", lambda: 0)
    monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(tmp_path / "no-dpkg"))
    monkeypatch.setattr(package_work, "PREFIX", str(opt))
    monkeypatch.setattr(be, "OFFLINE_CACHE_DIR", str(tmp_path / "offline"))
    monkeypatch.setattr(docker_client, "request", _no_docker)
    return tmp_path


def _no_docker(*_a, **_k):
    raise docker_client.DockerUnavailable(503, "none here")


def _look(machine, layout=EXT4, now=NOW):
    return sdc.look(layout, _run, str(machine / "opt"), str(machine / "data"), now)


def _clean(machine, layout=EXT4, now=NOW, run=_run):
    return sdc.clean(layout, run, str(machine / "opt"), str(machine / "data"), now)


def _status(machine, *rows):
    (machine / "status").write_text(
        "\n\n".join(f"Package: {n}\nStatus: {s}\nArchitecture: amd64\nVersion: {v}" for n, v, s in rows) + "\n"
    )


def _deb(machine, name, size=8192):
    f = machine / "archives" / name
    f.write_bytes(b"x" * size)
    return f


def _arrived(monkeypatch, days):
    """Every package looks as if it had arrived `days` ago (a file's ctime can't be set)."""
    monkeypatch.setattr(sdc, "_package_goes", _with_ctime(sdc._package_goes, NOW - days * DAY))


def _with_ctime(real, ctime):
    class St:
        st_ctime = ctime

    return lambda name, _st, *rest: real(name, St, *rest)


OK = "install ok installed"


# --- update packages ------------------------------------------------------------------------------
def test_only_packages_that_are_done_with_go(machine, monkeypatch):
    _status(
        machine, ("same", "1.0", OK), ("older", "2.0", OK), ("newer", "1.0", OK), ("half", "1.0", "x y half-installed")
    )
    for name in ("same_1.0", "older_1.0", "newer_2.0", "half_1.0", "never_1.0"):
        _deb(machine, name + "_amd64.deb")
    (machine / "archives" / "lock").write_text("")
    (machine / "archives" / "notes.txt").write_text("someone's own")
    _arrived(monkeypatch, 5)
    assert _look(machine)["items"][0]["count"] == 2
    _clean(machine)
    assert sorted(os.listdir(machine / "archives")) == [
        "half_1.0_amd64.deb",
        "lock",
        "never_1.0_amd64.deb",
        "newer_2.0_amd64.deb",
        "notes.txt",
        "partial",
    ]


def test_a_package_never_installed_goes_after_a_month(machine, monkeypatch):
    _status(machine, ("other", "1.0", OK))
    f = _deb(machine, "never_1.0_amd64.deb")
    _arrived(monkeypatch, 29)
    _clean(machine)
    assert f.exists()


def test_a_package_never_installed_over_a_month_ago(machine, monkeypatch):
    _status(machine, ("other", "1.0", OK))
    f = _deb(machine, "never_1.0_amd64.deb")
    _arrived(monkeypatch, 31)
    _clean(machine)
    assert not f.exists()


def test_an_epoch_in_a_package_name_is_read_as_apt_writes_it(machine):
    _status(machine, ("tool", "1:2.0", OK))
    f = _deb(machine, "tool_1%3a2.0_amd64.deb")
    _clean(machine)
    assert not f.exists()


def test_without_dpkgs_list_no_package_goes(machine):
    f = _deb(machine, "same_1.0_amd64.deb")
    (machine / "status").unlink()
    assert _look(machine)["items"][0]["count"] == 0
    _clean(machine)
    assert f.exists()


def test_a_link_in_place_of_a_package_or_its_folder_is_never_followed(machine, monkeypatch):
    _status(machine, ("same", "1.0", OK))
    mine = machine / "mine"
    mine.mkdir()
    (mine / "same_1.0_amd64.deb").write_text("kept")
    os.symlink(mine / "same_1.0_amd64.deb", machine / "archives" / "same_1.0_amd64.deb")
    (machine / "archives" / "partial").rmdir()
    os.symlink(mine, machine / "archives" / "partial")
    _clean(machine)
    assert (mine / "same_1.0_amd64.deb").read_text() == "kept"
    assert os.path.islink(machine / "archives" / "same_1.0_amd64.deb")


def test_apts_own_lock_keeps_every_package(machine):
    _status(machine, ("same", "1.0", OK))
    f = _deb(machine, "same_1.0_amd64.deb")
    lock = machine / "archives" / "lock"
    lock.write_text("")
    code = f"import fcntl,sys;f=open({str(lock)!r},'r+');fcntl.lockf(f,fcntl.LOCK_EX);print('held',flush=True);sys.stdin.read()"
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert p.stdout.readline().strip() == b"held"
        assert _clean(machine)["items"][0]["count"] == 0 and f.exists()
    finally:
        p.communicate(b"")
    _clean(machine)
    assert not f.exists()


# --- logs -----------------------------------------------------------------------------------------
def _journal(machine, name, first, last, size=4096):
    f = machine / "log" / "journal" / MACHINE / name
    f.write_bytes(b"LPKSHHRH" + b"\0" * 176 + struct.pack("<QQ", int(first * 1e6), int(last * 1e6)) + b"\0" * size)
    os.utime(f, (last, last))
    return f


def test_closed_journal_files_go_after_a_month_and_never_the_ones_in_use(machine):
    old, older = NOW - 40 * DAY, NOW - 50 * DAY
    gone = _journal(machine, "system@00aa-0001-0002.journal", older, old)
    stays = [
        _journal(machine, "system@00aa-0003-0004.journal", old, NOW - 20 * DAY),  # its newer half
        _journal(machine, "system.journal", older, old),
        _journal(machine, "user-1000.journal", older, old),
        _journal(machine, "notes.journal", older, old),
    ]
    items = _look(machine)["items"]
    assert (items[1]["count"], items[1]["from"], items[1]["to"]) == (1, int(older), int(old))
    _clean(machine)
    assert not gone.exists() and all(f.exists() for f in stays)


def test_an_unreadable_journal_header_goes_by_the_files_own_date(machine):
    f = _journal(machine, "system@00aa-0001-0002.journal", 0, NOW - 2 * DAY)
    f.write_bytes(b"broken")
    os.utime(f, (NOW - 2 * DAY, NOW - 2 * DAY))
    _clean(machine)
    assert f.exists()


def test_over_the_limit_the_oldest_go_first_but_never_the_last_week(machine, monkeypatch):
    monkeypatch.setattr(sdc, "LOG_ROOM", 1)
    a = _journal(machine, "system@00aa-0001-0002.journal", NOW - 20 * DAY, NOW - 15 * DAY)
    b = _journal(machine, "system@00aa-0003-0004.journal", NOW - 15 * DAY, NOW - 6 * DAY)
    _clean(machine)
    assert not a.exists() and b.exists()


def test_the_logs_of_this_start_stay_however_old(machine, monkeypatch):
    monkeypatch.setattr(sdc, "_started_at", lambda: NOW - 90 * DAY)
    f = _journal(machine, "system@00aa-0001-0002.journal", NOW - 80 * DAY, NOW - 60 * DAY)
    _clean(machine)
    assert f.exists()


def test_another_machines_journal_and_apps_logs_stay(machine):
    long_ago = NOW - 400 * DAY
    stays = [
        machine / "log" / "journal" / ("f" * 32) / "system@00aa-0001-0002.journal",
        machine / "log" / "kiboto" / "install.log.1",
        machine / "log" / "samba" / "log.smbd.1",
        machine / "log" / "myapp.log.1",
        machine / "log" / "dpkg.log",
        machine / "log" / "apt" / "history.log",
    ]
    goes = [machine / "log" / "dpkg.log.2.gz", machine / "log" / "apt" / "history.log.1.gz"]
    for f in stays + goes:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        os.utime(f, (long_ago, long_ago))
    young = machine / "log" / "dpkg.log.1"
    young.write_text("x")
    os.utime(young, (NOW - 20 * DAY,) * 2)
    _clean(machine)
    assert all(f.exists() for f in [*stays, young]) and not any(f.exists() for f in goes)


# --- Kiboto's own versions ------------------------------------------------------------------------
def _releases(machine, *names):
    out = []
    for i, name in enumerate(names):  # oldest first
        rel = machine / "opt" / "releases" / name
        venv = machine / "opt" / "venvs" / name
        rel.mkdir(parents=True)
        venv.mkdir(parents=True)
        (venv / ".ready").write_text("")
        (rel / "code").write_bytes(b"x" * 8192)
        os.symlink(venv, rel / "venv")
        os.utime(rel, (NOW - (100 - i) * DAY,) * 2)
        out.append(rel)
    return out


def test_versions_beyond_three_go_with_their_environment_and_previous_stays(machine):
    r = _releases(machine, "1", "2", "3", "4", "5", "6")
    os.symlink(r[5], machine / "opt" / "current")
    (machine / "opt" / "previous").write_text(f"{r[1]}\n")  # an old one, but the one to go back to
    making = machine / "opt" / "venvs" / "being-made"
    making.mkdir()
    (machine / "opt" / "downloads").mkdir()
    (machine / "opt" / "downloads" / "kiboto-7.part").write_bytes(b"x" * 4096)
    found = _look(machine)["items"][2]
    assert found["count"] == 5 and found["bytes"] >= 2 * 8192  # two versions, two environments, one download
    assert len(os.listdir(machine / "opt" / "releases")) == 6  # looking removes nothing
    _clean(machine)
    assert sorted(os.listdir(machine / "opt" / "releases")) == ["2", "4", "5", "6"]
    assert sorted(os.listdir(machine / "opt" / "venvs")) == ["2", "4", "5", "6", "being-made"]
    assert os.listdir(machine / "opt" / "downloads") == []


def _docker(images, used=(), root="/var/lib/docker"):
    gone = []

    def request(method, path, *_a, **_k):
        if method == "DELETE":
            gone.append(path)
            return 200, []
        if path.startswith("/info"):
            return 200, {"DockerRootDir": root}
        if path.startswith("/containers"):
            return 200, [{"ImageID": i} for i in used]
        return 200, images

    return request, gone


def test_kibotos_own_left_over_image_goes_only_a_day_after_the_last_update(machine, monkeypatch):
    from backend.services.image_signature import IMAGE_REPOS

    ours, busy, new = ("sha256:" + c * 64 for c in "abc")
    repo = sorted(IMAGE_REPOS)[0]
    images = [{"Id": i, "RepoTags": [f"{repo}:1"], "Size": 2_000_000_000} for i in (ours, busy, new)]
    images.append({"Id": "sha256:" + "d" * 64, "RepoTags": ["postgres:17"], "Size": 5})
    request, gone = _docker(images, used=[busy])
    monkeypatch.setattr(docker_client, "request", request)
    monkeypatch.setattr(sdc, "_image_came", lambda _root, i: NOW - (3600 if i == new else 5 * DAY))
    lock = machine / "opt" / native_update.LOCK

    def tried():
        return sdc._last_update(str(machine / "opt"), str(machine / "data"))

    lock.write_text("")
    os.utime(lock, (NOW - 3600,) * 2)
    assert sdc._old_images(EXT4, tried(), NOW) == []
    os.utime(lock, (NOW - 2 * DAY,) * 2)
    assert [i["id"] for i in sdc._old_images(EXT4, tried(), NOW)] == [ours]
    assert _look(machine)["items"][2]["bytes"] == 2_000_000_000
    _clean(machine)
    assert len(gone) == 1 and ours in gone[0]


def test_taking_the_updates_lock_is_not_an_update(machine, monkeypatch):
    """On a machine that never had an update the clean-up itself makes the lock's file."""
    from backend.services.image_signature import IMAGE_REPOS

    now = time.time()  # the clock the lock's file is made by
    ours = "sha256:" + "a" * 64
    request, gone = _docker([{"Id": ours, "RepoTags": [f"{sorted(IMAGE_REPOS)[0]}:1"], "Size": 2_000_000_000}])
    monkeypatch.setattr(docker_client, "request", request)
    monkeypatch.setattr(sdc, "_image_came", lambda _root, _i: now - 5 * DAY)
    assert not (machine / "opt" / native_update.LOCK).exists()
    assert _look(machine, now=now)["items"][2]["count"] == 1
    assert _clean(machine, now=now)["items"][2]["count"] == 1
    assert len(gone) == 1 and ours in gone[0]


def test_an_image_whose_arrival_is_not_known_stays(machine):
    assert sdc._image_came(str(machine), "sha256:" + "a" * 64) == 0.0
    assert sdc._image_came(str(machine), "../../etc/passwd") == 0.0


# --- copies of the system -------------------------------------------------------------------------
def test_only_copies_beyond_the_kept_ones_are_named(tmp_path, monkeypatch):
    made = [{"name": f"kiboto-pre-{i}", "kind": "apt", "made_at": NOW - i} for i in range(7)]
    made += [{"name": "kiboto-pre-k", "kind": "kiboto", "made_at": NOW - 90}]
    made += [{"name": "kiboto-pre-r", "kind": "rollback", "made_at": NOW - 99}]
    made += [{"name": "kiboto-pre-u", "kind": "apt", "made_at": 0}]
    monkeypatch.setattr(be, "_copies", lambda _top: made)
    monkeypatch.setattr(be, "_acquire_top_lock", contextlib.nullcontext)
    monkeypatch.setattr(be, "once_choice", lambda *_a: "kiboto-pre-6")
    monkeypatch.setattr(be.boot_nested, "nested", lambda _t, n, _r: ["mnt/homes/sam"] if n == "kiboto-pre-5" else [])
    ran = []

    def run(cmd):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    top = str(tmp_path / "top")
    ask = {"run_fn": run, "top": top}
    # kept: the Kiboto one, the chosen one, and the newest three; 5 holds a private folder
    assert be.copies_to_clean(BTRFS, **ask) == ["kiboto-pre-3", "kiboto-pre-4"]
    assert [c[0] for c in ran] == ["mount", "umount"]
    assert be.copies_to_clean({**BTRFS, "started_from_copy": True}, **ask) == []
    assert be.copies_to_clean(EXT4, **ask) == []
    (tmp_path / "top" / be.STAGED).mkdir()
    assert be.copies_to_clean(BTRFS, **ask) == []


def test_a_surplus_copy_goes_by_its_exact_name_or_stays(monkeypatch):
    asked = []
    monkeypatch.setattr(be, "delete_copy", lambda name, **_k: asked.append(name))
    assert be.delete_extra("@kiboto-pre-3", BTRFS, run_fn=_run) is True
    assert asked == ["@kiboto-pre-3"]

    def refuses(_name, **_k):
        raise ValueError("chosen for the next start")

    monkeypatch.setattr(be, "delete_copy", refuses)
    assert be.delete_extra("@kiboto-pre-3", BTRFS, run_fn=_run) is False

    zfs = {"root_fs": "zfs", "root_source": "rpool/ROOT/kiboto"}
    made = [{"name": f"kiboto-pre-{i}", "kind": "apt", "made_at": NOW - i} for i in range(7)]
    monkeypatch.setattr(be, "_zfs_copies", lambda *_a: made)
    ran = []
    assert be.copies_to_clean(zfs, run_fn=ran.append) == ["kiboto-pre-5", "kiboto-pre-6"]
    assert be.delete_extra("kiboto-pre-0", zfs, run_fn=ran.append) is False
    assert ran == []
    assert be.delete_extra("kiboto-pre-6", zfs, run_fn=ran.append) is True
    assert [c[1:] for c in ran] == [["destroy", "rpool/ROOT/kiboto@kiboto-pre-6"]]


def test_a_new_copy_leaves_the_downloaded_packages_out_and_follows_no_link(tmp_path):
    copy, live = tmp_path / "copy", tmp_path / "live"
    apt = copy / "var" / "cache" / "apt" / "archives"
    apt.mkdir(parents=True)
    live.mkdir()
    for f in (apt / "a_1_amd64.deb", apt / "lock", live / "b_1_amd64.deb"):
        f.write_text("x")
    os.symlink(live, apt / "partial")
    assert be._leave_out_packages(str(copy)) == 1
    assert sorted(os.listdir(apt)) == ["lock", "partial"] and (live / "b_1_amd64.deb").exists()


def test_a_deleted_copys_room_is_waited_for_and_a_failure_is_no_failure():
    ran = []

    def run(cmd):
        ran.append(cmd)
        raise subprocess.CalledProcessError(1, cmd)

    be._settle("/top", run)
    assert [c[-3:] for c in ran] == [["subvolume", "sync", "/top"], ["filesystem", "sync", "/top"]]


# --- when nothing at all goes ---------------------------------------------------------------------
@pytest.mark.parametrize("why", ["copy", "promote", "disk", "offline", "kiboto", "debian"])
def test_nothing_goes_while_something_else_owns_the_system(machine, monkeypatch, why):
    _status(machine, ("same", "1.0", OK))
    f = _deb(machine, "same_1.0_amd64.deb")
    layout = {**EXT4, "started_from_copy": why == "copy"}
    if why == "promote":
        monkeypatch.setattr(be, "chosen_main_on", lambda _layout: "@kiboto-pre-1")
    if why == "disk":
        monkeypatch.setattr(be, "chosen_main_on", lambda _layout: (_ for _ in ()).throw(OSError(5, "no answer")))
    if why == "offline":
        (machine / "offline").mkdir()
    if why == "debian":
        monkeypatch.setattr(package_work, "debian_at_work", lambda _run: "Debian's updates are being installed.")
    held = native_update._update_lock(str(machine / "opt")) if why == "kiboto" else contextlib.nullcontext()
    with held:
        assert _look(machine, layout)["waits"] == why
        assert _clean(machine, layout) == {"waits": why}
    assert f.exists()


def test_a_switch_that_never_finished_keeps_everything(machine):
    _status(machine, ("same", "1.0", OK))
    f = _deb(machine, "same_1.0_amd64.deb")
    (machine / "opt" / native_update.SWITCHING).write_text("{}")
    assert _clean(machine) == {"waits": "kiboto"} and f.exists()


def test_it_never_runs_off_a_kiboto_machine_or_without_root(machine, monkeypatch):
    monkeypatch.setattr(sdc.os, "geteuid", lambda: 999)
    with pytest.raises(PermissionError):
        _clean(machine)
    monkeypatch.setattr(sdc.runtime, "managed_host", lambda: False)
    with pytest.raises(ValueError):
        _clean(machine)


# --- figures --------------------------------------------------------------------------------------
def test_the_disk_is_counted_as_df_does(monkeypatch):
    class S:
        f_frsize, f_blocks, f_bfree, f_bavail = 4096, 1000, 170, 0

    monkeypatch.setattr(sdc.os, "statvfs", lambda _p: S)
    assert sdc.fill(BTRFS, _run)["pct"] == 100.0  # plain used/total says 83
    zfs = {**EXT4, "root_fs": "zfs", "root_source": "rpool/ROOT/debian"}
    asked = []

    def run(cmd, timeout=60):
        asked.append(cmd[-1])
        return 0, "800\t200\n"

    assert sdc.fill(zfs, run)["pct"] == 80.0 and asked == ["rpool"]
    assert sdc.fill(zfs, lambda *_a, **_k: (1, "no such pool")) == {}


def test_what_a_copy_shares_is_not_promised(machine, monkeypatch):
    _status(machine, ("same", "1.0", OK))
    _deb(machine, "same_1.0_amd64.deb")
    monkeypatch.setattr(sdc, "_alone", lambda _fd: (3000, 8192, False))
    monkeypatch.setattr(be, "copies_to_clean", lambda *_a, **_k: [])
    item = _look(machine, BTRFS)["items"][0]
    assert (item["bytes"], item["held"], item["about"]) == (3000, 5192, False)


def test_a_file_whose_blocks_cant_be_read_is_not_promised(machine, monkeypatch):
    _status(machine, ("same", "1.0", OK))
    _deb(machine, "same_1.0_amd64.deb")

    def broken(_fd):
        raise OSError(25, "not a typewriter")

    monkeypatch.setattr(sdc, "_alone", broken)
    monkeypatch.setattr(be, "copies_to_clean", lambda *_a, **_k: [])
    item = _look(machine, BTRFS)["items"][0]
    assert item["bytes"] == 0 and item["about"] is True


def test_another_disks_folders_are_left_alone():
    mounts = "/dev/vda2 / btrfs rw 0 0\n/dev/sdb1 /srv/logs ext4 rw 0 0\nrpool/ROOT/x /z zfs rw 0 0\n"
    root = {"root_fs": "btrfs", "root_source": "/dev/vda2"}
    assert sdc._on_system_disk("/srv/other", root, mounts)
    assert not sdc._on_system_disk("/srv/logs/apt", root, mounts)
    assert sdc._on_system_disk("/srv/logs-2", root, mounts)


def test_the_result_is_what_was_measured(machine, monkeypatch):
    _status(machine, ("same", "1.0", OK))
    _deb(machine, "same_1.0_amd64.deb")
    fills = iter([{"free": 100, "pct": 90.0}, {"free": 100}, {"free": 9000, "pct": 80.0}])
    monkeypatch.setattr(sdc, "fill", lambda *_a: next(fills))
    res = _clean(machine)
    assert (res["bytes"], res["before"], res["after"]) == (8900, 90.0, 80.0)
    assert sdc.last_result()["bytes"] == 8900


def test_one_step_that_fails_does_not_stop_the_others(machine, monkeypatch):
    f = _journal(machine, "system@00aa-0001-0002.journal", NOW - 50 * DAY, NOW - 40 * DAY)

    def broken(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sdc, "_clean_packages", broken)
    assert [i["id"] for i in _clean(machine)["items"]] == ["logs", "versions"] and not f.exists()


# --- the door -------------------------------------------------------------------------------------
def test_the_door_takes_no_argument_for_either_step(monkeypatch):
    for op in ("system_disk.look", "system_disk.clean"):
        assert host_door.OPERATIONS[op].args == {}
    monkeypatch.setattr(sdc, "look", lambda: {"looked": True})
    monkeypatch.setattr(sdc, "clean", lambda: {"cleaned": True})
    assert host_door.OPERATIONS["system_disk.look"].run() == {"looked": True}
    assert host_door.OPERATIONS["system_disk.clean"].run() == {"cleaned": True}


def test_on_a_full_disk_the_audit_line_goes_to_the_journal_and_the_work_goes_on(monkeypatch):
    said = []

    def full(_path):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(host_door, "_audit_file", full)
    monkeypatch.setattr(host_door, "_rotate_audit", lambda _p: False)
    monkeypatch.setattr(host_door.syslog, "syslog", lambda _level, line: said.append(line))
    host_door._audit(999, "system_disk.clean", "done", "")
    assert len(said) == 1 and '"op": "system_disk.clean"' in said[0] and '"outcome": "done"' in said[0]


def test_time_is_todays():
    assert sdc._started_at() <= time.time()
