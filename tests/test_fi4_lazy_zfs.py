"""ZFS added when it is first needed (ADR 0027, option 5).

A fresh Kiboto OS installs without ZFS, its kernel headers or a compiler; Kiboto adds them through
the host door's packages.zfs (no argument) the first time a ZFS pool is made or found. A machine that
already has ZFS, or needs it now, keeps it exactly as before: nothing of it is ever removed. Stand-in
dpkg lists, a recording command runner and stub programs; nothing is installed and no program of the
machine runs."""

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

from backend import runtime
from backend.services import boot_environments, host_door, package_work, secure_boot, zfs_add

ROOT = Path(__file__).resolve().parents[1]
INSTALL = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")
REAL_READY = zfs_add.ready  # conftest makes every machine "ready" for the other tests
NEVER = ("remove", "purge", "autoremove", "unhold", "--revoke-import")


def _shell_list(name: str) -> list[str]:
    start = INSTALL.index(f'\n{name}="') + len(name) + 3
    return INSTALL[start : INSTALL.index('"', start)].replace("\\\n", " ").split()


# --- install.sh: ZFS only where it is or is needed ---------------------------------------------------

KERNEL = "6.12.99-test-amd64"
STUBS = {
    "dpkg": 'case "$1" in -s) for p in $INSTALLED; do [ "$p" = "$2" ] && { echo "Status: install ok installed"; exit 0; }; done; exit 1;; esac; exit 0',
    "apt-get": "exit 0",
    "apt-cache": 'echo "  Candidate: ${CANDIDATE:-2.3.9-0+deb13u1}"',
    "apt-mark": "exit 0",
    "dpkg-query": "echo 2.3.9-0+deb13u1",
    "lsblk": 'printf "%s\\n" "$LSBLK_OUT"',
    "modprobe": "exit 0",
    "systemctl": "exit 0",
    "uname": f'[ "$1" = -r ] && echo {KERNEL} || echo Linux',
}


def _install(tmp_path, installed=(), pools="", lsblk="ext4\nbtrfs", candidate="2.3.9-0+deb13u1"):
    """packages() of install.sh, run with stub programs: (what it said, every program call)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "calls.log"
    for name, body in STUBS.items():
        (bin_ / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {log}\n{body}\n')
        (bin_ / name).chmod(0o755)
    funcs = tmp_path / "functions.sh"
    funcs.write_text(INSTALL[: INSTALL.index('\ncase "${1:-}" in\n')])
    pool_list = tmp_path / "pools.json"
    pool_list.write_text(pools)
    script = (
        f". {funcs}\n"
        "disk_note() { :; }\ncontrib_sources() { :; }\nstick_sources() { return 1; }\nsleep() { :; }\n"
        "packages\necho finished\n"
    )
    env = {
        "PATH": f"{bin_}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "INSTALLED": " ".join(installed),
        "LSBLK_OUT": lsblk,
        "KIBOTO_POOLS_LIST": str(pool_list),
        "CANDIDATE": candidate,
    }
    done = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env, timeout=60)
    assert "finished" in done.stdout, done.stdout + done.stderr
    calls = log.read_text().splitlines() if log.exists() else []
    for call in calls:
        assert not any(f" {word}" in f" {call} " for word in NEVER), call  # nothing ever taken away
    return done.stdout, calls


def _installs(calls):
    return [c for c in calls if c.startswith("apt-get ") and " install " in f"{c} " and "--print-uris" not in c]


def test_a_fresh_machine_gets_no_zfs_headers_or_compiler(tmp_path):
    said, calls = _install(tmp_path)
    installs = " ".join(_installs(calls))
    for pkg in ("zfs-dkms", "zfsutils-linux", "zfs-zed", "linux-headers", "dkms", "gcc"):
        assert pkg not in installs, pkg
    assert "mokutil" in installs and "smartmontools" in installs  # the tools Kiboto drives
    assert not [c for c in calls if c.startswith(("apt-mark", "modprobe", "apt-cache"))]  # no hold, no load
    assert "ZFS is not installed now: Kiboto adds it when the first ZFS pool is made" in said
    assert "ZFS is built for this kernel" not in said


@pytest.mark.parametrize(
    "installed",
    [
        ("zfs-dkms", "zfsutils-linux", "zfs-zed"),  # an install before this one
        ("zfsutils-linux",),  # a Debian set up by hand, without the module
        ("zfs-zed",),
    ],
)
def test_a_machine_with_zfs_keeps_it_and_holds_it_as_before(tmp_path, installed):
    said, calls = _install(tmp_path, installed=(*installed, f"linux-headers-{KERNEL}", "linux-headers-amd64"))
    assert "ZFS is built for this kernel" in said and "ZFS is not installed now" not in said
    holds = [c for c in calls if c.startswith("apt-mark ")]
    assert holds and all(c == "apt-mark hold zfs-dkms zfsutils-linux zfs-zed" for c in holds)
    assert "modprobe zfs" in calls
    installs = _installs(calls)
    for pkg in installed:  # what is there is never installed again (the hold keeps its version)
        assert not any(c.endswith(f" {pkg}") for c in installs), pkg


def test_a_zfs_pool_in_kibotos_list_or_on_a_drive_brings_zfs_with_the_install(tmp_path):
    for case, kw in {
        "list": {"pools": json.dumps([{"name": "tank", "fs_type": "zfs"}], indent=2)},
        "drive": {"lsblk": "ext4\nzfs_member\nzfs_member"},
    }.items():
        here = tmp_path / case
        here.mkdir()
        said, calls = _install(here, **kw)
        installs = _installs(calls)
        assert any(c.endswith(f"linux-headers-{KERNEL}") for c in installs), case
        assert any(c.endswith(" zfs-dkms") for c in installs) and any(c.endswith(" zfsutils-linux") for c in installs)
        assert any("zfs-zed=2.3.9-0+deb13u1" in c for c in installs)
        assert "apt-mark hold zfs-dkms zfsutils-linux zfs-zed" in calls and "modprobe zfs" in calls, case
    # a btrfs pool in the list, or ZFS's name somewhere else in it, does not
    (tmp_path / "btrfs").mkdir()
    said, calls = _install(tmp_path / "btrfs", pools='[{"name": "zfs", "fs_type": "btrfs"}]')
    assert "ZFS is not installed now" in said and not any("zfs-dkms" in c for c in _installs(calls))


def test_a_zfs_drive_without_the_network_never_stops_the_install(tmp_path):
    said, calls = _install(tmp_path, lsblk="zfs_member", candidate="(none)")
    assert "ZFS is not installed now" in said and "Kiboto adds it from Storage once the network is there" in said
    assert not any(p in " ".join(_installs(calls)) for p in ("zfs-dkms", "linux-headers"))


def test_the_lists_say_where_zfs_comes_from():
    assert _shell_list("FIRST_START") == ["systemd-resolved"]  # the image carries no ZFS
    assert _shell_list("ZFS") == ["linux-headers-amd64", "zfs-dkms", "zfsutils-linux", "zfs-zed"]
    assert _shell_list("HELD") == ["zfs-dkms", "zfsutils-linux", "zfs-zed"]
    assert not {"zfs-dkms", "zfsutils-linux", "zfs-zed", "linux-headers-amd64"} & set(_shell_list("TOOLS"))
    assert tuple(_shell_list("HELD")) == zfs_add.HELD and _shell_list("ZFS")[0] == zfs_add.HEADERS
    # the uninstall still gives ZFS back held as it was, and never takes it away
    un = INSTALL[INSTALL.index("uninstall() {") : INSTALL.index('case "${1:-}" in')]
    assert "apt-mark unhold $HELD $KERNEL $FOLLOWS" in un and "zfs-dkms" not in un.replace("zzz-kiboto-zfs", "")


# --- zfs_add: the door's packages.zfs ------------------------------------------------------------------


class Machine:
    """Answers as dpkg-query, apt, systemctl, mokutil and modprobe would; keeps every command. `have`
    grows with what apt installs."""

    def __init__(self, have=(), candidate=True, active=False, load=True, mok="", fail=()):
        self.have, self.candidate, self.active, self.load = set(have), candidate, active, load
        self.mok, self.fail, self.seen = mok, set(fail), []

    def __call__(self, cmd, timeout=60):
        self.seen.append(list(cmd))
        if cmd[0] == "systemctl" and cmd[1] == "is-active":
            if "--quiet" in cmd:
                return (0 if self.active else 3), ""
            return 3, "\n".join("inactive" for _ in cmd[2:])
        if cmd[0] == "dpkg-query":
            pkg = cmd[-1]
            if "${Version}" in cmd[2]:
                return (0, "2.3.9-0+deb13u1") if pkg in self.have else (1, "")
            return (0, "install ok installed") if pkg in self.have else (1, "")
        if cmd[:2] == ["apt-cache", "policy"]:
            return 0, "  Candidate: 2.3.9-0+deb13u1" if self.candidate else "  Candidate: (none)"
        if cmd[:2] == ["apt-get", "install"]:
            pkgs = [p.split("=")[0] for p in cmd[2:] if not p.startswith("-") and "::" not in p and "Lock" not in p]
            if self.fail & set(pkgs):
                return 100, "E: Unable to locate package " + pkgs[0]
            self.have |= set(pkgs)
            return 0, ""
        if cmd[0] == "modprobe":
            return (0, "") if self.load else (1, "modprobe: ERROR: could not insert 'zfs': Key was rejected by service")
        if cmd[:2] == ["mokutil", "--test-key"]:
            return 0, self.mok
        if cmd[:2] == ["mokutil", "--list-new"]:
            return 0, ""
        if cmd[0] == "mokutil" and cmd[1].startswith("--generate-hash"):
            return 0, "$6$salt$hash"
        return 0, ""


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """Kiboto OS with a stand-in dpkg list, module folder and Secure Boot files."""
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(zfs_add, "ready", REAL_READY)
    monkeypatch.setattr(zfs_add, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(tmp_path / "data")
    info, module = tmp_path / "dpkg", tmp_path / "module" / "zfs"
    info.mkdir()
    monkeypatch.setattr(zfs_add, "DPKG_INFO", str(info))
    monkeypatch.setattr(zfs_add, "MODULE", str(module))
    for name in ("CODE", "HASH", "ISSUE", "KEY"):
        monkeypatch.setattr(secure_boot, name, str(tmp_path / "sb" / name.lower()))
    os.makedirs(tmp_path / "sb")
    monkeypatch.setattr(secure_boot, "on", lambda efivars=None: False)
    monkeypatch.setattr(package_work, "refuse_while_updating", lambda prefix="": None)
    monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(tmp_path / "no-lock"))
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr("backend.services.debian_updates.for_kiboto", lambda path: None)
    brought = []
    from backend.services import pools_at_boot, web_user

    monkeypatch.setattr(pools_at_boot, "bring_back", lambda: brought.append(1) or ["tank"])
    monkeypatch.setattr(web_user, "let_into_pools", lambda roots=None, do=None: 0)

    def there(have=True, up=True):
        for pkg in zfs_add.PACKAGES:
            p = info / f"{pkg}.list"
            p.write_text("") if have else p.unlink(missing_ok=True)
        module.mkdir(parents=True, exist_ok=True) if up else None

    return type("M", (), {"there": staticmethod(there), "brought": brought, "tmp": tmp_path})


def _never_takes_away(seen):
    for cmd in seen:
        assert not set(NEVER) & set(cmd), cmd


def test_the_door_takes_no_argument_and_starts_its_own_unit(machine, monkeypatch, tmp_path):
    run = Machine()
    monkeypatch.setattr(zfs_add, "_run", run)
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    assert host_door.OPERATIONS["packages.zfs"].args == {}

    def op(**args):
        return host_door.handle({"op": "packages.zfs", "args": args}, 0)

    for wrong in ({"packages": ["openssh-server"]}, {"on": True}, {"kernel": "6.1"}, {"path": "/etc"}):
        assert op(**wrong)["ok"] is False, wrong
    assert run.seen == []  # nothing ran for a refused call
    assert op() == {"ok": True, "result": "started"}
    unit = run.seen[-1]
    assert unit[:5] == ["systemd-run", "--unit", "kiboto-zfs-add", "--collect", "--quiet"]
    assert unit[-3:] == ["-m", "backend.services.zfs_add", "apply"]
    assert not [a for a in unit if a.startswith("--setenv") and not a.startswith("--setenv=DATA_DIR=")]


def test_the_door_is_idempotent_and_one_at_a_time(machine, monkeypatch):
    run = Machine(active=True)
    assert zfs_add._start_here(run) == "running" and not any(c[0] == "systemd-run" for c in run.seen)
    machine.there()
    run = Machine()
    assert zfs_add._start_here(run) == "there" and not any(c[0] == "systemd-run" for c in run.seen)


def test_the_door_refuses_off_the_os_from_a_copy_during_an_update_or_other_package_work(machine, monkeypatch):
    class Busy(Machine):
        def __call__(self, cmd, timeout=60):
            if cmd[:2] == ["systemctl", "is-active"] and "--quiet" not in cmd:
                self.seen.append(cmd)
                return 0, "inactive\ninactive\nactive\ninactive"  # Debian's daily security fixes
            return super().__call__(cmd, timeout)

    run = Busy()
    with pytest.raises(ValueError, match="security fixes are being installed"):
        zfs_add._start_here(run)
    assert not any(c[0] == "systemd-run" for c in run.seen)
    lock = machine.tmp / "lock-frontend"
    lock.write_text("")
    monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(lock))
    monkeypatch.setattr(package_work, "_held", lambda path: True)  # dpkg changes packages by hand
    with pytest.raises(ValueError, match="package manager"):
        zfs_add._start_here(Machine())
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: True)
    with pytest.raises(ValueError, match="copy of the system"):
        zfs_add._start_here(Machine())

    def updating(prefix=""):
        raise ValueError("A Kiboto update is running.")

    monkeypatch.setattr(package_work, "refuse_while_updating", updating)
    with pytest.raises(ValueError, match="update"):
        zfs_add._start_here(Machine())
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    with pytest.raises(ValueError, match="belongs to the system"):
        zfs_add._start_here(Machine())
    # and the other way round: a Kiboto update waits while ZFS is being added
    assert ("kiboto-zfs-add", "ZFS is being added") in package_work.UNITS


def test_a_unit_that_does_not_start_is_said(machine):
    class NoUnit(Machine):
        def __call__(self, cmd, timeout=60):
            return (
                (1, "Failed to start transient service") if cmd[0] == "systemd-run" else super().__call__(cmd, timeout)
            )

    with pytest.raises(RuntimeError, match="did not start"):
        zfs_add._start_here(NoUnit())


def test_start_goes_through_the_door_without_arguments(door_fake):
    fake = door_fake("started")
    assert zfs_add.start() == "started"
    assert fake.calls == [("packages.zfs", {})]


def test_the_unit_installs_exactly_what_the_installer_did_in_its_order(machine):
    run = Machine()
    done = zfs_add.apply(run)
    assert done["result"] == "done" and done["percent"] == 100, done
    installs = [c for c in run.seen if c[:2] == ["apt-get", "install"]]
    names = [[a for a in c[2:] if not a.startswith("-") and "::" not in a and "Lock" not in a] for c in installs]
    kernel = os.uname().release
    assert names == [
        [f"linux-headers-{kernel}", "linux-headers-amd64"],  # the running kernel's, and every later one's
        ["zfs-dkms"],  # the module first, then its tools (a service of the tools loads the module)
        ["zfsutils-linux"],
        ["zfs-zed=2.3.9-0+deb13u1"],  # exactly the tools' version: never past what is held
    ]
    assert all("--no-install-recommends" in c and "DPkg::Lock::Timeout=600" in c for c in installs)
    assert ["apt-mark", "hold", "zfs-dkms", "zfsutils-linux", "zfs-zed"] in run.seen
    assert run.seen.index(["apt-mark", "hold", "zfs-dkms", "zfsutils-linux", "zfs-zed"]) < run.seen.index(
        ["modprobe", "zfs"]
    )
    assert ["systemctl", "reset-failed", "zfs-load-module.service"] in run.seen
    assert machine.brought == [1]  # the pools in Kiboto's list come back at once
    _never_takes_away(run.seen)
    record = zfs_add.last()
    assert record["done_steps"] == ["lists", "headers", "build", "tools", "events", "load", "pools"]
    assert record["id"].startswith("zfs:")


def test_a_second_run_installs_nothing_again(machine):
    have = {"zfs-dkms", "zfsutils-linux", "zfs-zed", "linux-headers-amd64", f"linux-headers-{os.uname().release}"}
    run = Machine(have=have)
    assert zfs_add.apply(run)["result"] == "done"
    assert not [c for c in run.seen if c[:2] == ["apt-get", "install"]]
    assert ["modprobe", "zfs"] in run.seen
    _never_takes_away(run.seen)


def test_without_debians_zfs_or_this_kernels_files_it_stops_and_says_why(machine):
    run = Machine(candidate=False)
    done = zfs_add.apply(run)
    assert done["result"] == "failed" and "contrib" in done["error"]
    assert not [c for c in run.seen if c[:2] == ["apt-get", "install"]]
    run = Machine(fail={f"linux-headers-{os.uname().release}"})
    done = zfs_add.apply(run)
    assert done["result"] == "failed" and "update Debian" in done["error"]
    assert not any(c[:2] == ["apt-get", "install"] and "zfs-dkms" in c for c in run.seen)
    assert zfs_add.state_of(False, False, zfs_add.last(), "off") == "failed"
    run = Machine(load=False)  # built, but it does not load, Secure Boot off
    assert zfs_add.apply(run)["error"] == "ZFS was built but does not load on this kernel."
    _never_takes_away(run.seen)


def test_with_secure_boot_the_key_is_queued_as_the_installer_did_and_a_restart_asked(machine, monkeypatch):
    monkeypatch.setattr(secure_boot, "on", lambda efivars=None: True)
    Path(secure_boot.KEY).write_text("key")  # DKMS made it when it built ZFS
    run = Machine(load=False, mok="/var/lib/dkms/mok.pub is not enrolled")
    done = zfs_add.apply(run)
    assert done["result"] == "restart" and done["error"] == zfs_add.RESTART_SAID
    code = Path(secure_boot.CODE).read_text().strip()
    assert len(code) == 8 and code.isdigit()
    assert oct(os.stat(secure_boot.CODE).st_mode & 0o777) == "0o600"
    assert code in Path(secure_boot.ISSUE).read_text()
    assert ["mokutil", "--import", secure_boot.KEY, "--hash-file", secure_boot.HASH] in run.seen
    assert not os.path.exists(secure_boot.HASH)  # the hash file is not left behind
    assert zfs_add.last()["done_steps"][-2:] == ["events", "key"]  # "load" is not shown as done
    monkeypatch.setattr(secure_boot, "status", lambda: "waiting")
    machine.there(up=False)
    st = zfs_add.status(Machine())
    assert st["state"] == "restart" and st["ready"] is False and st["secure_boot"] == "waiting"
    job = zfs_add.jobs()[0]
    assert job.status == "done" and job.detail_id == "zfsadd.restart"
    # added again before the restart: the same code stays, the screen shows the right one
    run = Machine(load=False, mok="/var/lib/dkms/mok.pub is already in the enrollment request")
    assert zfs_add.apply(run)["result"] == "restart"
    assert Path(secure_boot.CODE).read_text().strip() == code
    assert not any(c[:2] == ["mokutil", "--import"] for c in run.seen)


def test_with_secure_boot_a_known_key_that_still_does_not_load_is_said(machine, monkeypatch):
    monkeypatch.setattr(secure_boot, "on", lambda efivars=None: True)
    Path(secure_boot.KEY).write_text("key")
    done = zfs_add.apply(Machine(load=False, mok="/var/lib/dkms/mok.pub is already enrolled"))
    assert done["result"] == "failed" and "firmware knows" in done["error"]
    assert not os.path.exists(secure_boot.CODE)
    # no key could be made: said, nothing queued
    os.remove(secure_boot.KEY)
    done = zfs_add.apply(Machine(load=False))
    assert done["result"] == "failed" and "generate_mok" in done["error"]


def test_the_status_says_what_waits_for_zfs(machine, monkeypatch):
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(secure_boot, "status", lambda: "off")
    monkeypatch.setattr(
        pool_registry,
        "load",
        lambda: [{"name": "tank", "fs_type": "zfs"}, {"name": "media", "fs_type": "btrfs"}],
    )
    monkeypatch.setattr(zfs_add, "members", lambda: [{"kind": "zfs", "name": "old", "id": "123", "needs_zfs": True}])
    st = zfs_add.status(Machine())
    assert st["state"] == "absent" and st["ready"] is False and st["waiting"] == ["tank"] and st["members"] == []
    assert zfs_add.status(Machine(), drives=True)["members"][0]["name"] == "old"
    assert zfs_add.status(Machine(active=True))["state"] == "adding"
    machine.there()
    st = zfs_add.status(Machine())
    assert st["state"] == "ready" and "waiting" not in st and "members" not in st
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert zfs_add.status() == {"managed": False, "ready": True}
    assert zfs_add.ready() is True  # Companion: the host's own ZFS


def test_a_loaded_module_is_not_ready_while_the_add_still_runs(machine, monkeypatch):
    # installing ZFS's tools loads the module half way; the event daemon, the holds and the pools come
    # after, and the page (and a pool made now) waits for them
    assert zfs_add.state_of(True, True, {"result": "running", "step": "events"}, "off") == "adding"
    assert zfs_add.state_of(True, False, {"result": "done"}, "off") == "ready"
    monkeypatch.setattr(secure_boot, "status", lambda: "off")
    machine.there()
    st = zfs_add.status(Machine(active=True))
    assert st["installed"] and st["loaded"] and st["busy"]
    assert st["state"] == "adding" and st["ready"] is False
    st = zfs_add.status(Machine())
    assert st["state"] == "ready" and st["ready"] is True
    monkeypatch.setattr(zfs_add, "busy", lambda do=None: True)
    assert zfs_add.ready() is False
    monkeypatch.setattr(zfs_add, "busy", lambda do=None: False)
    assert zfs_add.ready() is True


def _os_upgrade_data():
    spec = importlib.util.spec_from_file_location(
        "os_upgrade_data_fi4", os.path.join(os.path.dirname(__file__), "..", "scripts", "os_upgrade_data.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_install_check_waits_for_the_add_to_end_not_for_the_module(monkeypatch, tmp_path):
    data = _os_upgrade_data()
    answers = iter(
        [
            {"state": "adding", "busy": True, "step": "tools"},
            {"state": "ready", "busy": True, "step": "events"},  # as an add from before this fix answered
            {"state": "adding", "busy": True, "step": "pools"},
            {"state": "ready", "busy": False, "step": "pools"},
        ]
    )
    asked, slept = [], []
    monkeypatch.setattr(data, "call", lambda method, path, token="", **kw: asked.append(path) or (200, next(answers)))
    out = data.zfs_add_ended("t", polls=10, pause=3, sleep=slept.append)
    assert out == {"state": "ready", "busy": False, "step": "pools"}
    assert asked == ["/api/storage/zfs"] * 4 and slept == [3, 3, 3]
    # one that never ends stops at its time limit and says so
    monkeypatch.setattr(data, "call", lambda *a, **kw: (200, {"state": "adding", "busy": True, "step": "build"}))
    out = data.zfs_add_ended("t", polls=5, pause=1, sleep=slept.append)
    assert out["state"] == "adding" and "did not end" in out["error"]
    for end in ("restart", "failed"):
        monkeypatch.setattr(data, "call", lambda *a, end=end, **kw: (200, {"state": end, "busy": False}))
        assert data.zfs_add_ended("t", polls=2, sleep=slept.append)["state"] == end
    record = tmp_path / "zfs_add.json"
    record.write_text('{"result": "running", "step": "events"}')
    assert data.zfs_record(str(record)) == {"result": "running", "step": "events"}
    assert "not readable" in data.zfs_record(str(tmp_path / "none.json"))


def test_the_install_check_says_what_it_found_when_zfs_is_not_held():
    with open(os.path.join(os.path.dirname(__file__), "..", "scripts", "os_install_check.sh"), encoding="utf-8") as f:
        sh = f.read()
    stage = sh[sh.index('stage "ZFS added when first needed, through the page\'s API"') :]
    stage = stage[: stage.index("\nfi\n")]
    assert "apt-mark showhold; $record" in stage and 'echo \\"result: \\$r\\"; $record' in stage
    assert "cat /var/lib/kiboto/zfs_add.json" in stage and "journalctl -u kiboto-zfs-add" in stage


def test_the_jobs_centre_shows_the_steps(machine, monkeypatch):
    assert zfs_add.jobs() == []
    zfs_add.apply(Machine(candidate=False))
    job = zfs_add.jobs()[0]
    assert job.kind == "zfs_add" and job.title_id == "jobs.t.zfs_add" and job.status == "error"
    assert "contrib" in (job.error or "")
    from backend.services import jobs

    monkeypatch.setattr(zfs_add, "busy", lambda do=None: True)
    record = zfs_add.last() | {"result": "running", "step": "build"}
    Path(zfs_add._progress_file()).write_text(json.dumps(record))
    job = zfs_add.jobs()[0]
    assert job.status == "running" and job.detail_id == "zfsadd.step_build" and job.finished_at is None
    assert "zfs" in jobs.SOURCES


def test_main_takes_apply_only(monkeypatch):
    monkeypatch.setattr(zfs_add, "apply", lambda: {"result": "restart"})
    assert zfs_add.main(["x", "apply"]) == 0
    assert zfs_add.main(["x", "zfs-dkms; rm"]) == 2 and zfs_add.main(["x"]) == 2
    monkeypatch.setattr(zfs_add, "apply", lambda: {"result": "failed"})
    assert zfs_add.main(["x", "apply"]) == 1


# --- the drives: ZFS pools seen without ZFS --------------------------------------------------------------


def _lsblk(nodes):
    return 0, json.dumps({"blockdevices": nodes}), ""


def test_zfs_pools_are_seen_on_the_drives_by_their_type_without_zfs():
    from backend.hardware.pal import pool_probe

    nodes = [
        {
            "path": "/dev/sda",
            "fstype": None,
            "children": [{"path": "/dev/sda1", "fstype": "zfs_member", "uuid": "1234567890123", "label": "tank"}],
        },
        {"path": "/dev/sdb1", "fstype": "zfs_member", "uuid": "1234567890123", "label": "tank"},  # the same pool
        {"path": "/dev/sdc1", "fstype": "zfs_member", "uuid": "99887766", "label": "-bad name"},
        {"path": "/dev/sdd1", "fstype": "btrfs", "uuid": "abcd-ef", "label": "data"},
    ]
    seen = []

    def run(cmd):
        seen.append(cmd)
        if cmd[0] == "zpool":
            return 127, "", "Command not found: zpool"
        if cmd[0] == "lsblk":
            return _lsblk(nodes)
        return 1, "", ""

    found = pool_probe.zfs_members(run)
    assert found == [
        {"kind": "zfs", "name": "tank", "id": "1234567890123", "needs_zfs": True},
        {"kind": "zfs", "name": "99887766", "id": "99887766", "needs_zfs": True},
    ]
    assert pool_probe._zfs_candidates(run) == found
    # looked into only once ZFS is there: nothing is opened for them
    assert pool_probe.look_into(found[0], run, lambda root: root) is None
    assert pool_probe.zfs_missing(1, "The ZFS modules are not loaded.\nTry running 'modprobe zfs' as root")
    assert not pool_probe.zfs_missing(1, "no pools available to import")
    assert pool_probe.zfs_members(lambda cmd: (0, "not json", "")) == []


def test_look_for_pools_offers_zfs_pools_with_add_zfs_first(monkeypatch):
    from backend.hardware.pal import pool_registry
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    monkeypatch.setattr(pool_registry, "load", lambda: [])
    adapter = GenericLinuxStorageAdapter.__new__(GenericLinuxStorageAdapter)
    nodes = [{"path": "/dev/sdb1", "fstype": "zfs_member", "uuid": "4711", "label": "tank"}]
    answers = {"zpool": (127, "", "Command not found: zpool"), "lsblk": _lsblk(nodes)}
    monkeypatch.setattr(adapter, "_run_cmd", lambda cmd: answers[cmd[0]], raising=False)
    found = adapter._discover_here()
    assert found == [
        {
            "pool_id": "tank",
            "fs_type": "zfs",
            "status": "NEEDS_ZFS",
            "numeric_id": "4711",
            "detachable": True,
            "needs_zfs": True,
        }
    ]
    answers["zpool"] = (0, "   pool: tank\n     id: 4711\n  state: ONLINE\n", "")  # ZFS is there now
    assert adapter._discover_here()[0] == {
        "pool_id": "tank",
        "fs_type": "zfs",
        "status": "ONLINE",
        "detachable": True,
        "numeric_id": "4711",
    }


def test_a_kernel_update_on_a_machine_without_zfs_is_no_zfs_warning(tmp_path):
    from backend.services import host_set

    (tmp_path / "6.12.99-amd64" / "kernel").mkdir(parents=True)
    calls = []

    def run(cmd, timeout=60):
        calls.append(cmd)
        return (1, "") if cmd[0] == "dpkg-query" else (0, "")

    assert host_set.zfs_built_for_every_kernel(run, str(tmp_path)) == []
    # where dpkg knows ZFS's module source, a kernel without its module is still said
    assert host_set.zfs_built_for_every_kernel(lambda cmd, timeout=60: (0, ""), str(tmp_path)) == ["6.12.99-amd64"]


# --- the API --------------------------------------------------------------------------------------------


def test_the_routes_answer_and_adding_is_for_administrators(client, auth_headers, monkeypatch):
    from backend import users_db
    from backend.users_db import create_scoped_api_token, create_user

    logged = []
    monkeypatch.setattr(users_db, "log_security_event", lambda kind, status, **kw: logged.append(kind))
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    r = client.get("/api/storage/zfs", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"managed": False, "ready": True}
    assert client.post("/api/storage/zfs", json={}, headers=auth_headers).status_code == 409
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    asked = []
    monkeypatch.setattr(zfs_add, "start", lambda: asked.append(1) or "started")
    monkeypatch.setattr(
        zfs_add,
        "status",
        lambda do=None, drives=False: {"managed": True, "ready": False, "state": "adding", "busy": True},
    )
    r = client.post("/api/storage/zfs", json={}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["state"] == "adding" and asked == [1]
    assert logged == ["storage.zfs_add"]
    monkeypatch.setattr(zfs_add, "start", lambda: "running")
    assert client.post("/api/storage/zfs", json={}, headers=auth_headers).status_code == 200
    assert logged == ["storage.zfs_add"]  # nothing new started, nothing written

    def updating():
        raise ValueError("A Kiboto update is running.")

    monkeypatch.setattr(zfs_add, "start", updating)
    r = client.post("/api/storage/zfs", json={}, headers=auth_headers)
    assert r.status_code == 409 and "update" in r.text
    # a storage administrator may see it, but installing system packages is an administrator's
    user = create_user("zfs_sa_fi4", "Storage admin", "GoodPass123!", role_id="storage_admin")
    raw, _ = create_scoped_api_token(user["id"], "t", ["storage:*", "shares:*", "system:view"])
    client.cookies.clear()
    bearer = {"Authorization": f"Bearer {raw}"}
    assert client.get("/api/storage/zfs", headers=bearer).status_code == 200
    assert client.post("/api/storage/zfs", json={}, headers=bearer).status_code == 403
    assert client.post("/api/storage/zfs", json={}).status_code in (401, 403)


def test_a_zfs_pool_waits_for_zfs_and_others_do_not(monkeypatch):
    from backend.api import storage

    monkeypatch.setattr(zfs_add, "ready", lambda: False)
    with pytest.raises(storage.ApiError) as no:
        storage._zfs_first("zfs")
    assert no.value.status_code == 409 and no.value.error == "zfs_needed"
    storage._zfs_first("btrfs")
    storage._zfs_first("ext4")
    monkeypatch.setattr(zfs_add, "ready", lambda: True)
    storage._zfs_first("zfs")


def test_making_or_importing_a_zfs_pool_without_zfs_is_refused_before_any_drive_is_touched(
    client, auth_headers, monkeypatch
):
    from backend.hardware import pal_storage
    from backend.hardware.pal import generic_linux

    # Kiboto OS's own platform, whatever an earlier test in this process left cached
    monkeypatch.setattr(pal_storage, "_CACHED_ADAPTER", generic_linux.GenericLinuxStorageAdapter())
    monkeypatch.setattr(zfs_add, "ready", lambda: False)
    imported = []
    monkeypatch.setattr(
        generic_linux.GenericLinuxStorageAdapter, "import_pool", lambda self, **kw: imported.append(kw), raising=False
    )
    r = client.post("/api/storage/pools/import", json={"pool_id": "tank", "fs_type": "zfs"}, headers=auth_headers)
    assert r.status_code == 409 and r.json().get("error") == "zfs_needed", r.text
    assert imported == []
    body = {"name": "tank", "fs_type": "zfs", "profile": "mirror", "disks": ["sdx", "sdy"], "confirm_name": "tank"}
    r = client.post("/api/storage/pools", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json().get("error") == "zfs_needed", r.text
    body["fs_type"], body["profile"] = "btrfs", "raid1"  # btrfs goes on to its own checks
    assert client.post("/api/storage/pools", json=body, headers=auth_headers).json().get("error") != "zfs_needed"


def test_contrib_sources_enables_non_free_even_when_non_free_firmware_exists(tmp_path):
    apt_dir = tmp_path / "apt"
    (apt_dir / "sources.list.d").mkdir(parents=True)
    (apt_dir / "sources.list").write_text(
        "deb http://deb.debian.org/debian trixie main non-free-firmware\n", encoding="utf-8"
    )
    funcs = tmp_path / "functions.sh"
    funcs.write_text(INSTALL[: INSTALL.index('\ncase "${1:-}" in\n')], encoding="utf-8")
    done = subprocess.run(
        ["sh", "-c", f". {funcs}\ncontrib_sources {apt_dir}\n"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert done.returncode == 0
    written = (apt_dir / "sources.list.d" / "kiboto-contrib.sources").read_text(encoding="utf-8")
    assert "Components: contrib non-free\n" in written

    # Re-running contrib_sources() when kiboto-contrib.sources and kiboto-nvidia.sources already exist
    # must NOT self-clobber contrib or non-free out of kiboto-contrib.sources.
    (apt_dir / "sources.list.d" / "kiboto-nvidia.sources").write_text(
        "Types: deb\nURIs: http://deb.debian.org/debian\nSuites: trixie\nComponents: non-free\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["sh", "-c", f". {funcs}\ncontrib_sources {apt_dir}\n"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    rewritten = (apt_dir / "sources.list.d" / "kiboto-contrib.sources").read_text(encoding="utf-8")
    assert "Components: contrib non-free\n" in rewritten
    for pkg in (
        "intel-media-va-driver-non-free",
        "firmware-realtek",
        "firmware-intel-misc",
        "firmware-misc-nonfree",
        "firmware-bnx2",
        "firmware-bnx2x",
        "firmware-qlogic",
        "firmware-intel-graphics",
        "firmware-amd-graphics",
        "intel-microcode",
        "amd64-microcode",
    ):
        assert pkg in INSTALL, pkg
