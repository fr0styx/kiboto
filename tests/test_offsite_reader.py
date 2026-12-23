"""Off-site backups on Kiboto OS: restic reads every file of the backup's folders through the root
service, which builds the command itself and only from folders in the storage folder."""

import os
import types
from pathlib import Path

import pytest

from backend import door, fd_mounts
from backend.services import offsite_backup as ob
from backend.services import offsite_reader as rd


@pytest.fixture
def box(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    (storage / "tank" / "family").mkdir(parents=True)
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "usb").write_text("the-key\n")
    monkeypatch.setattr(rd, "POOL_PATH", str(storage))
    monkeypatch.setattr(rd, "ENV_DIR", str(tmp_path / "run-env"))
    monkeypatch.setattr(rd, "RUN_DIR", str(tmp_path / "out"))
    repo = {"id": "usb", "location": "/mnt/disks/HOLIDAY/kiboto-backup", "paths": [str(storage / "tank" / "family")]}
    monkeypatch.setattr(ob, "get_repo", lambda repo_id: dict(repo))
    monkeypatch.setattr(ob, "_key_file", lambda repo_id: str(keys / repo_id))
    monkeypatch.setattr(ob, "host_id", lambda: "host-1234abcd")
    import pwd

    me = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
    monkeypatch.setattr(pwd, "getpwnam", lambda name: me)
    mounts = FakeMounts()
    monkeypatch.setattr(rd, "RESTORE_BINDS", str(tmp_path / "run binds"))  # a space: still one path
    monkeypatch.setattr(fd_mounts, "bind_fd", mounts.bind_fd)
    monkeypatch.setattr(fd_mounts, "detach", mounts.detach)
    return types.SimpleNamespace(storage=storage, keys=keys, repo=repo, tmp=tmp_path, mounts=mounts)


class FakeMounts:
    """fd_mounts without the kernel: what each place would be a mount of (the folder held, by its
    inode), and the folder itself through a copy of the handle while it is "mounted"."""

    def __init__(self):
        self.held = {}
        self.inodes = {}

    def bind_fd(self, fd, target):
        self.held[target] = os.dup(fd)
        self.inodes[target] = os.fstat(fd).st_ino

    def detach(self, target):
        fd = self.held.pop(target, None)
        if fd is not None:
            os.close(fd)


def test_the_root_service_builds_the_command_with_one_extra_right(box):
    seen = {}

    def run(cmd, timeout=0, **_kw):
        seen["cmd"] = cmd
        env_file = next(c.split("=", 1)[1] for c in cmd if c.startswith("EnvironmentFile="))
        seen["env"] = Path(env_file).read_text()
        return 0, ""

    assert ob.read_here("usb", run=run) == {"done": True}
    cmd = seen["cmd"]
    assert cmd[:2] == ["systemd-run", "--wait"] and "AmbientCapabilities=CAP_DAC_READ_SEARCH" in cmd
    assert "RestrictSUIDSGID=yes" in cmd and "NoNewPrivileges=yes" in cmd
    # a folder swapped for a link while it reads can't lead it to the machine's secrets
    hidden = next(c for c in cmd if c.startswith("InaccessiblePaths=")).split("=", 1)[1].split()
    assert {"/etc/kiboto", "/etc/shadow", "/etc/ssh", "-/var/lib/kiboto-samba", "-/run/kiboto-offsite"} <= set(hidden)
    assert "ProtectProc=invisible" in cmd
    assert "CapabilityBoundingSet=CAP_DAC_READ_SEARCH" in cmd and "NoNewPrivileges=yes" in cmd and "User=kiboto" in cmd
    assert cmd[-4:] == ["--exclude", ".RecycleBin", "--", str(box.storage / "tank" / "family")]
    assert (
        "RESTIC_PASSWORD=the-key" in seen["env"] and "RESTIC_REPOSITORY=/mnt/disks/HOLIDAY/kiboto-backup" in seen["env"]
    )
    assert not os.listdir(rd.ENV_DIR)  # the key does not stay on the machine's run folder


@pytest.mark.parametrize(
    "paths",
    [["/etc"], ["relative/folder"], [], ["/nowhere/at/all"], "not a list"],
)
def test_only_folders_in_the_storage_folder_are_read(box, paths):
    box.repo["paths"] = paths
    with pytest.raises(ValueError, match="Not reading"):
        ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: (0, ""))


def test_a_link_out_of_the_storage_folder_is_refused(box):
    (box.storage / "tank" / "sneaky").symlink_to("/etc")
    box.repo["paths"] = [str(box.storage / "tank" / "sneaky")]
    with pytest.raises(ValueError):
        ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: (0, ""))


def test_a_key_that_is_a_link_or_not_kibotos_is_refused(box, monkeypatch):
    os.remove(box.keys / "usb")
    (box.keys / "usb").symlink_to("/etc/hostname")
    with pytest.raises(OSError):
        ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: (0, ""))
    os.remove(box.keys / "usb")
    (box.keys / "usb").write_text("k")
    import pwd

    monkeypatch.setattr(pwd, "getpwnam", lambda name: types.SimpleNamespace(pw_uid=os.getuid() + 1, pw_gid=0))
    with pytest.raises(ValueError, match="Kiboto's own file"):
        ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: (0, ""))


def test_rclone_locations_and_line_breaks_stay_with_kiboto(box):
    box.repo["location"] = "rclone:cloud:backup"
    with pytest.raises(ValueError, match="rclone"):
        ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: (0, ""))
    with pytest.raises(ValueError, match="line break"):
        rd._env_text({"A": "one\ntwo"})


def test_a_service_that_did_not_start_is_logged(box, caplog):
    ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: (1, "Failed to start transient service unit"))
    assert "ended with code 1" in caplog.text


def test_stop_asks_systemd_for_this_backup_only():
    seen = []
    assert rd.stop_here("usb", run=lambda cmd, timeout=0, **_kw: seen.append(cmd) or (0, "")) is True
    assert seen == [["systemctl", "stop", "kiboto-offsite-read-usb", "kiboto-offsite-restore-usb"]]
    with pytest.raises(ValueError):
        rd.stop_here("../etc", run=lambda cmd, timeout=0, **_kw: (0, ""))


def _on_os(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "without_root", lambda: True)
    monkeypatch.setattr(door, "available", lambda sock=None: True)


def test_the_web_process_follows_restics_output_and_reads_its_code(box, monkeypatch):
    _on_os(monkeypatch)
    asked = []

    def call(op, timeout=None, **args):
        asked.append((op, args))
        if op == "offsite.read":
            base = rd.out_base(args["repo_id"])
            with open(base + ".out", "a") as f:
                f.write(
                    '{"message_type":"status","percent_done":0.5}\n{"message_type":"summary","snapshot_id":"abc"}\n'
                )
            Path(base + ".code").write_text("3\n")
            Path(base + ".err").write_text("could not read one file\n")
        return {"done": True}

    monkeypatch.setattr(door, "call", call)
    lines, running = [], {}
    code, out, err = rd.run(box.repo, lines.append, running)
    assert code == 3 and "summary" in out and "status" not in out and err.startswith("could not read")
    assert len(lines) == 2 and running == {}
    rd._Running("usb").terminate()
    assert asked[-1] == ("offsite.stop_read", {"repo_id": "usb"})


def test_without_a_root_service_or_for_a_refused_backup_kiboto_runs_it_itself(box, monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "without_root", lambda: False)
    with pytest.raises(rd.NotHere):
        rd.run(box.repo, print, {})
    _on_os(monkeypatch)

    def refused(op, timeout=None, **args):
        raise door.DoorError("Not reading: a folder of this backup is not in the storage folder.", kind="value")

    monkeypatch.setattr(door, "call", refused)
    with pytest.raises(rd.NotHere):
        rd.run(box.repo, print, {})

    def broken(op, timeout=None, **args):
        raise door.DoorError("the door stopped")

    monkeypatch.setattr(door, "call", broken)
    with pytest.raises(door.DoorError):
        rd.run(box.repo, print, {})


def test_a_stop_that_fails_is_logged(monkeypatch, caplog):
    def broken(op, timeout=None, **args):
        raise OSError("no door")

    monkeypatch.setattr(door, "call", broken)
    rd._Running("usb").terminate()
    assert "could not be stopped" in caplog.text


def test_the_backup_takes_the_root_service_or_its_own_restic(monkeypatch):
    repo = {"id": "usb", "location": "/x", "paths": ["/y"]}
    monkeypatch.setattr(rd, "run", lambda r, line, running: (3, "out", ""))
    assert ob._read_all(repo, ["backup"], print) == (3, "out")
    monkeypatch.setattr(rd, "run", lambda r, line, running: (12, "", "Fatal: wrong password"))
    with pytest.raises(ob.ResticError, match="wrong password"):
        ob._read_all(repo, ["backup"], print)

    def here(r, line, running):
        raise rd.NotHere("rclone locations are backed up by Kiboto itself")

    monkeypatch.setattr(rd, "run", here)
    monkeypatch.setattr(ob, "_run", lambda repo, args, **kw: (0, "own restic"))
    assert ob._read_all(repo, ["backup"], print) == (0, "own restic")

    def gone(r, line, running):
        raise OSError("door socket gone")

    monkeypatch.setattr(rd, "run", gone)
    with pytest.raises(ob.ResticError, match="could not be started"):
        ob._read_all(repo, ["backup"], print)


def test_the_door_has_the_reading_operations():
    from backend.services import host_door

    assert host_door.OPERATIONS["offsite.read"].args == {"repo_id": (str,)}
    assert host_door.OPERATIONS["offsite.stop_read"].args == {"repo_id": (str,)}
    assert door.LONG["offsite.read"] > rd.LIMIT_SECS


def _restore(box, target, run, in_storage=None):
    inside = in_storage or (lambda p: p.startswith(str(box.storage)))
    return rd.restore_with(
        "usb",
        box.repo,
        {"RESTIC_REPOSITORY": box.repo["location"], "RESTIC_CACHE_DIR": "/c"},
        str(box.keys / "usb"),
        ("abc123", "/tank/family/note.txt", target),
        inside,
        run=run,
    )


def test_a_restore_keeps_owners_on_a_machine_read_only_but_for_its_folder(box):
    seen = {}

    def run(cmd, timeout=0, **_kw):
        seen["cmd"] = cmd
        env_file = next(c.split("=", 1)[1] for c in cmd if c.startswith("EnvironmentFile="))
        seen["env"] = Path(env_file).read_text()
        return 0, ""

    target = str(box.storage / "media" / "restored")
    assert _restore(box, target, run) == {"done": True}
    cmd = seen["cmd"]
    place = os.path.join(rd.RESTORE_BINDS, "usb")  # a mount of the folder held, not its name
    assert "ProtectSystem=strict" in cmd and f'ReadWritePaths="{place}"' in cmd
    assert box.mounts.inodes[place] == os.stat(target).st_ino and not os.path.lexists(place)
    assert f"CapabilityBoundingSet={rd.RESTORE_CAPS}" in cmd and "User=kiboto" not in " ".join(cmd)
    # a backup holding a set-user-ID root program can't give one back through a root restore
    assert "RestrictSUIDSGID=yes" in cmd and "NoNewPrivileges=yes" in cmd and "ProtectKernelModules=yes" in cmd
    assert cmd[-7:] == [
        "--no-lock",
        "--no-cache",
        "restore",
        "--json",
        f"--target={place}",
        "--include=/tank/family/note.txt",
        "abc123",
    ]
    assert "RESTIC_CACHE_DIR" not in seen["env"] and "RESTIC_PASSWORD=the-key" in seen["env"]
    assert os.path.isdir(target) and not os.listdir(rd.ENV_DIR)


def test_a_folder_with_a_space_stays_one_writable_path(box):
    seen = {}
    target = str(box.storage / "My Files" / "restore")
    _restore(box, target, lambda cmd, timeout=0, **_kw: seen.update(cmd=cmd) or (0, ""))
    writable = next(c for c in seen["cmd"] if c.startswith("ReadWritePaths="))
    place = os.path.join(rd.RESTORE_BINDS, "usb")
    assert writable == f'ReadWritePaths="{place}"'  # one path, not "/…/run" and "binds/usb"
    assert os.path.isdir(target) and box.mounts.inodes[place] == os.stat(target).st_ino
    with pytest.raises(ValueError):
        rd.systemd_quote("/mnt/storage/a\nb")


def test_a_restore_goes_only_into_a_real_folder_on_the_storage(box):
    never = lambda cmd, timeout=0, **_kw: pytest.fail("restic must not run")  # noqa: E731
    with pytest.raises(ValueError, match="on the storage"):
        _restore(box, "/etc/restored", never)
    (box.storage / "media").mkdir()
    (box.storage / "media" / "out").symlink_to("/etc")
    with pytest.raises(ValueError, match="on the storage"):
        _restore(box, str(box.storage / "media" / "out" / "x"), never)
    box.repo["location"] = "rclone:cloud:x"
    with pytest.raises(ValueError, match="Kiboto restores"):
        _restore(box, str(box.storage / "media" / "ok"), never)


def test_a_restore_that_did_not_start_is_logged_and_stop_stops_both(box, caplog):
    _restore(box, str(box.storage / "media" / "r2"), lambda cmd, timeout=0, **_kw: (1, "Failed to start"))
    assert "ended with code 1" in caplog.text
    seen = []
    rd.stop_here("usb", run=lambda cmd, timeout=0, **_kw: seen.append(cmd) or (0, ""))
    assert seen == [["systemctl", "stop", "kiboto-offsite-read-usb", "kiboto-offsite-restore-usb"]]


def test_the_restore_takes_the_root_service_or_its_own_restic(monkeypatch, tmp_path):
    repo = {"id": "usb", "location": "/x", "paths": ["/y"]}
    args = ["restore", "--json", "abc123", "--target", str(tmp_path / "t"), "--include", "/a/b"]
    asked = {}

    def through(r, line, running, op="offsite.read", **kw):
        asked.update(op=op, **kw)
        return 0, "", ""

    monkeypatch.setattr(rd, "run", through)
    ob._restore_all(repo, args, str(tmp_path / "t"), None)
    assert asked == {"op": "offsite.restore", "snapshot_id": "abc123", "path": "/a/b", "target": str(tmp_path / "t")}
    monkeypatch.setattr(rd, "run", lambda *a, **k: (1, "", "Fatal: no matching ID found"))
    with pytest.raises(ob.ResticError, match="no matching"):
        ob._restore_all(repo, args, str(tmp_path / "t"), None)

    def here(*a, **k):
        raise rd.NotHere("rclone")

    ran = []
    monkeypatch.setattr(rd, "run", here)
    monkeypatch.setattr(ob, "_run", lambda repo, args, **kw: ran.append(args) or (0, ""))
    ob._restore_all(repo, args, str(tmp_path / "t"), None)
    assert ran == [args] and os.path.isdir(tmp_path / "t")

    def gone(*a, **k):
        raise OSError("no door")

    monkeypatch.setattr(rd, "run", gone)
    with pytest.raises(ob.ResticError, match="could not be started"):
        ob._restore_all(repo, args, str(tmp_path / "t"), None)


def test_the_door_restores_only_after_the_usual_checks(monkeypatch):
    from backend.services import host_door

    assert host_door.OPERATIONS["offsite.restore"].args == {
        "repo_id": (str,),
        "snapshot_id": (str,),
        "path": (str,),
        "target": (str,),
    }
    monkeypatch.setattr(ob, "get_repo", lambda repo_id: {"id": repo_id, "location": "/x", "paths": []})
    with pytest.raises(ValueError, match="version"):
        ob.restore_here("usb", "not-a-version; rm", "/a", "/mnt/storage/x")


def test_lines_written_just_before_the_end_are_still_read(tmp_path):
    """The follower looked, found nothing, then saw the run had ended and stopped: restic's last
    lines, written in between, were lost (a CI run caught it once)."""
    out = tmp_path / "usb.out"
    out.write_text("")

    class EndsAsItLooks:
        def is_set(self):
            with open(out, "a") as f:  # written just before the end was noticed
                f.write('{"message_type":"summary","snapshot_id":"abc"}\n')
            return True

    lines = []
    assert rd._follow(str(out), lines.append, EndsAsItLooks()) == ['{"message_type":"summary","snapshot_id":"abc"}\n']
    assert lines == ['{"message_type":"summary","snapshot_id":"abc"}\n']


def test_restics_output_goes_to_files_the_root_service_opened(box):
    seen = {}

    def run(cmd, timeout=0, stdout=-1, stderr=-1):
        seen["cmd"] = cmd
        os.write(stdout, b'{"message_type":"summary"}\n')
        os.write(stderr, b"warning\n")
        return 3, ""

    assert ob.read_here("usb", run=run) == {"done": True}
    cmd = seen["cmd"]
    assert cmd[:3] == ["systemd-run", "--wait", "--pipe"] and "/bin/sh" not in cmd and "PrivateDevices=yes" in cmd
    base = rd.out_base("usb")
    assert Path(base + ".out").read_text() == '{"message_type":"summary"}\n'
    assert Path(base + ".err").read_text() == "warning\n" and Path(base + ".code").read_text() == "3\n"
    # the web process's own empty .out (it follows it) is written into, not replaced
    inode = os.stat(base + ".out").st_ino
    ob.read_here("usb", run=lambda cmd, timeout=0, stdout=-1, **_kw: os.write(stdout, b"x\n") and (0, ""))
    assert os.stat(base + ".out").st_ino == inode and Path(base + ".out").read_text() == "x\n"


@pytest.mark.parametrize("end", [".out", ".err", ".code"])
def test_a_link_or_pipe_in_the_run_folder_is_refused_not_written(box, end):
    canary = box.tmp / "canary"
    canary.write_text("root's")
    os.makedirs(rd.RUN_DIR, exist_ok=True)
    base = rd.out_base("usb")
    os.symlink(canary, base + end)
    never = lambda cmd, timeout=0, **_kw: (0, "")  # noqa: E731
    with pytest.raises(ValueError, match="Kiboto's own"):
        ob.read_here("usb", run=never)
    assert canary.read_text() == "root's"
    os.remove(base + end)
    os.mkfifo(base + end)
    with pytest.raises(ValueError, match="Kiboto's own"):
        ob.read_here("usb", run=never)


@pytest.mark.parametrize("end", [".out", ".err", ".code"])
def test_restic_never_runs_when_one_of_its_files_is_refused(box, end):
    """A trial: .out and .err were checked before the run, .code only after restic had read everything."""
    canary = box.tmp / "canary"
    canary.write_text("root's")
    os.makedirs(rd.RUN_DIR, exist_ok=True)
    os.symlink(canary, rd.out_base("usb") + end)
    ran = []
    with pytest.raises(ValueError, match="Kiboto's own"):
        ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: ran.append(cmd) or (0, ""))
    assert ran == [] and canary.read_text() == "root's"
    assert os.listdir(rd.ENV_DIR) == []  # restic's settings file (with the key) is not left behind


def test_a_run_folder_that_is_a_link_is_refused(box):
    elsewhere = box.tmp / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, rd.RUN_DIR)
    with pytest.raises(ValueError, match="output folder"):
        ob.read_here("usb", run=lambda cmd, timeout=0, **_kw: (0, ""))
    assert os.listdir(elsewhere) == []


def test_the_default_runner_hands_the_files_to_systemd_run(monkeypatch, tmp_path):
    import subprocess

    seen = {}

    def fake(cmd, **kw):
        seen.update(kw)
        return types.SimpleNamespace(returncode=4)

    monkeypatch.setattr(subprocess, "run", fake)
    assert rd._piped(["systemd-run"], 5, 7, 8) == (4, "")
    assert seen["stdout"] == 7 and seen["stderr"] == 8 and seen["stdin"] == subprocess.DEVNULL
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: (_ for _ in ()).throw(OSError("no systemd-run")))
    assert rd._piped(["systemd-run"], 5, 7, 8)[0] == 127


@pytest.mark.parametrize("selection", ["apps_only", "alongside", "parent"])
def test_os_reader_uses_all_selected_app_roots(box, monkeypatch, selection):
    from backend import config
    from backend.services import backup_apps

    root = box.storage / "tank" / "apps"
    second = box.storage / "second" / "apps"
    root.mkdir()
    second.mkdir(parents=True)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(box.storage)])
    monkeypatch.setattr(backup_apps, "_managed_host", lambda: True)
    monkeypatch.setattr(backup_apps, "_roots", lambda: [str(root), str(second)])
    box.repo["apps"] = True
    if selection == "apps_only":
        box.repo["paths"] = []
    if selection == "parent":
        box.repo["paths"] = [str(root.parent)]
    expected = [*box.repo["paths"], *([] if selection == "parent" else [str(root)]), str(second)]
    seen = []
    ob.read_here("usb", run=lambda cmd, **_kw: seen.append(cmd) or (0, ""))
    assert seen[0][-len(expected) :] == expected
    assert box.repo["paths"] == [p for p in expected if p not in (str(root), str(second))]


def test_os_reader_validates_expanded_app_roots(box, monkeypatch):
    from backend.services import backup_apps

    box.repo["apps"] = True
    monkeypatch.setattr(backup_apps, "folders", lambda request: [str(box.keys)])
    with pytest.raises(ValueError, match="Not reading"):
        ob.read_here("usb", run=lambda *a, **kw: pytest.fail("outside storage"))


def test_os_reader_backs_up_gocryptfs_ciphertext_instead_of_plaintext(box, monkeypatch):
    from backend.services import encrypted_share_state as est

    secret = box.storage / "tank" / "secret"
    secret.mkdir(parents=True)
    cipher = box.storage / "tank" / est.HIDDEN / "secret"
    (cipher / est.DATA).mkdir(parents=True)
    monkeypatch.setattr(est, "record", lambda: {"secret": {"path": str(secret)}})
    box.repo["paths"] = [str(secret)]
    seen = []
    ob.read_here("usb", run=lambda cmd, **_kw: seen.append(cmd) or (0, ""))
    cmd = seen[0]
    assert cmd[-4:] == ["--exclude", ".RecycleBin", "--", str(cipher)]
    assert str(secret) not in cmd
    assert ob._covers_sources([str(cipher)], est.backup_paths([str(secret)]))


def test_os_reader_excludes_nested_encrypted_share_inside_parent_root(box, monkeypatch):
    from backend.services import encrypted_share_state as est

    tank = box.storage / "tank"
    secret = tank / "secret"
    secret.mkdir(parents=True)
    monkeypatch.setattr(est, "record", lambda: {"secret": {"path": str(secret)}})
    box.repo["paths"] = [str(tank)]
    seen = []
    ob.read_here("usb", run=lambda cmd, **_kw: seen.append(cmd) or (0, ""))
    assert seen[0][-6:] == ["--exclude", ".RecycleBin", "--exclude", str(secret), "--", str(tank)]


def test_os_reader_skips_locked_zfs_folder_and_refuses_when_all_locked(box, monkeypatch):
    from backend.services import folder_zfs_state

    family = box.storage / "tank" / "family"
    vault = box.storage / "tank" / "vault"
    vault.mkdir(parents=True)
    monkeypatch.setattr(folder_zfs_state, "locked_test", lambda: lambda p: os.path.normpath(p) == str(vault))
    box.repo["paths"] = [str(family), str(vault)]
    seen = []
    ob.read_here("usb", run=lambda cmd, **_kw: seen.append(cmd) or (0, ""))
    assert seen[0][-4:] == ["--exclude", ".RecycleBin", "--", str(family)]
    assert str(vault) not in seen[0]

    # When every folder is locked, refuse with ResticError (RuntimeError, never ValueError -> NotHere)
    box.repo["paths"] = [str(vault)]
    with pytest.raises(ob.ResticError, match="locked"):
        ob.read_here("usb", run=lambda *a, **kw: pytest.fail("restic must not run when all folders are locked"))


@pytest.mark.parametrize(
    "bad_excludes",
    [
        ["--option"],
        ["relative/path"],
        ["/etc"],
        "not-a-list",
        ["/x"] * 201,
    ],
)
def test_os_reader_rejects_invalid_excludes_shapes(box, bad_excludes):
    never = lambda *a, **kw: pytest.fail("restic must not run")  # noqa: E731
    with pytest.raises(ValueError, match="Not reading"):
        rd.read_with(
            "usb",
            box.repo,
            {"RESTIC_REPOSITORY": box.repo["location"]},
            str(box.keys / "usb"),
            ("host-1", ob.FILE_TAG),
            run=never,
            excludes=bad_excludes,
        )


def test_os_reader_validates_excludes_inside_backup_roots_and_no_globs_or_links(box):
    family = box.storage / "tank" / "family"
    other = box.storage / "tank" / "other"
    other.mkdir(parents=True)
    escape = family / "escape"
    escape.symlink_to("/etc")
    never = lambda *a, **kw: pytest.fail("restic must not run")  # noqa: E731
    for bad in (
        [str(family)],  # equals backup root itself
        [str(other)],  # inside storage but outside backup root
        [str(family / ".." / "other")],  # dotdot segment
        [str(family / "sub\n--flag")],  # newline
        [str(family / "sub\0bad")],  # null byte
        [str(family / "*")],  # glob
        [str(family / "a?b")],  # glob
        [str(family / "[a-z]")],  # glob
        [str(escape)],  # symlink outside storage
    ):
        with pytest.raises(ValueError, match="Not reading"):
            rd.read_with(
                "usb",
                box.repo,
                {"RESTIC_REPOSITORY": box.repo["location"]},
                str(box.keys / "usb"),
                ("host-1", ob.FILE_TAG),
                run=never,
                excludes=bad,
            )

    nested = family / "secret"
    nested.mkdir()
    seen = []
    rd.read_with(
        "usb",
        box.repo,
        {"RESTIC_REPOSITORY": box.repo["location"]},
        str(box.keys / "usb"),
        ("host-1", ob.FILE_TAG),
        run=lambda cmd, **_kw: seen.append(cmd) or (0, ""),
        excludes=[str(nested), str(nested)],
    )
    assert seen[0][-6:] == ["--exclude", ".RecycleBin", "--exclude", str(nested), "--", str(family)]
    # excludes=None is treated as empty
    seen.clear()
    rd.read_with(
        "usb",
        box.repo,
        {"RESTIC_REPOSITORY": box.repo["location"]},
        str(box.keys / "usb"),
        ("host-1", ob.FILE_TAG),
        run=lambda cmd, **_kw: seen.append(cmd) or (0, ""),
        excludes=None,  # type: ignore[arg-type]
    )
    assert seen[0][-4:] == ["--exclude", ".RecycleBin", "--", str(family)]
