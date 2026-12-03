"""A machine updated in place from before 2.1.2 gets the VM and script users a fresh install has
(kiboto-vm, kiboto-script), set up as there, before the root service's next start: once, only on a
machine Kiboto runs whose web process runs as its own user, and never while one of Kiboto's
virtual machines or scripts runs."""

import os

import pytest

from backend import places
from backend.services import pool_places, pools_at_boot, web_user


@pytest.fixture
def host(tmp_path, monkeypatch):
    managed = tmp_path / "managed"
    drop_in = tmp_path / "web-user.conf"
    managed.write_text("", encoding="utf-8")
    drop_in.write_text("[Service]\nUser=kiboto\n", encoding="utf-8")
    vms = tmp_path / "pool" / "vms"
    vms.mkdir(parents=True)
    monkeypatch.setattr(web_user, "VM_RUN_DIR", str(tmp_path / "run" / "kiboto-vms"))
    monkeypatch.setattr(web_user, "VM_TMPFILES", str(tmp_path / "tmpfiles.d" / "kiboto-vms.conf"))
    monkeypatch.setattr(web_user, "_vm_folders", lambda _d: [str(vms)])
    # where Kiboto wrote its VM folder down: on a pool
    monkeypatch.setattr(places, "recorded", lambda kind: str(vms) if kind == "vms" else "")
    return {
        "managed": str(managed),
        "drop_in": str(drop_in),
        "mark": str(tmp_path / "etc" / "sandbox-users"),
        "data_dir": str(tmp_path / "data"),
        "vms": str(vms),
        "tmp": tmp_path,
    }


class Machine:
    """The commands root would run, answered as an updated machine answers them."""

    def __init__(self, users=("kiboto",), units="", fail=()):
        self.users = set(users)
        self.units = units
        self.fail = set(fail)
        self.cmds: list[list[str]] = []

    def __call__(self, cmd, timeout=600):
        self.cmds.append(list(cmd))
        if cmd[0] in self.fail:
            return 1, "no"
        if cmd[:2] == ["id", "-u"]:
            return (0, "999\n") if cmd[2] in self.users else (1, "no such user")
        if cmd[0] == "useradd":
            self.users.add(cmd[-1])
        if cmd[:2] == ["systemctl", "list-units"]:
            return 0, self.units
        return 0, ""

    def ran(self, *start):
        return [c for c in self.cmds if c[: len(start)] == list(start)]


def ensure(h, machine, **kw):
    return web_user.ensure_sandbox_users(
        do=machine, drop_in=h["drop_in"], managed=h["managed"], mark=h["mark"], data_dir=h["data_dir"], **kw
    )


def test_an_updated_machine_gets_both_users_set_up_as_a_fresh_install_has_them(host):
    m = Machine()
    assert ensure(host, m) == "VM and script users set up"
    made = [c[-1] for c in m.ran("useradd")]
    assert made == [web_user.VM_USER, web_user.SCRIPT_USER]
    assert all("--system" in c and "/usr/sbin/nologin" in c for c in m.ran("useradd"))
    # the groups a fresh install gives: kvm and the web user's group for QEMU, users for scripts
    assert ["usermod", "-aG", "kvm", web_user.VM_USER] in m.cmds
    assert ["usermod", "-aG", web_user.USER, web_user.VM_USER] in m.cmds
    assert ["usermod", "-aG", "users", web_user.SCRIPT_USER] in m.cmds
    # the VM folders stay the web user's; the VM user is let in, now and for what comes later
    assert ["setfacl", "-R", "-P", "-m", f"u:{web_user.VM_USER}:rwX", host["vms"]] in m.cmds
    assert ["setfacl", "-R", "-P", "-d", "-m", f"u:{web_user.VM_USER}:rwX", host["vms"]] in m.cmds
    assert not m.ran("chown", "-R")  # nothing changes owner below the VM folders
    assert ["chown", f"{web_user.VM_USER}:{web_user.USER}", web_user.VM_RUN_DIR] in m.cmds
    with open(web_user.VM_TMPFILES, encoding="utf-8") as f:
        assert f.read() == f"d {web_user.VM_RUN_DIR} 2770 {web_user.VM_USER} {web_user.USER} -\n"
    assert os.path.isfile(host["mark"])


def test_it_runs_once(host):
    ensure(host, Machine())
    again = Machine(users=("kiboto", web_user.VM_USER, web_user.SCRIPT_USER))
    assert ensure(host, again) == "set up before"
    assert again.cmds == []


def test_a_fresh_install_from_before_the_mark_only_gets_the_mark(host):
    m = Machine(users=("kiboto", web_user.VM_USER, web_user.SCRIPT_USER))
    assert ensure(host, m) == "VM and script users set up"
    assert not m.ran("useradd") and os.path.isfile(host["mark"])


def test_never_while_a_virtual_machine_or_script_of_kibotos_runs(host):
    running = "kiboto-vm-abc.service loaded active running Kiboto VM\n"
    m = Machine(units=running)
    assert ensure(host, m) == "a virtual machine or script runs: at the next restart"
    assert not m.ran("useradd") and not m.ran("setfacl") and not os.path.exists(host["mark"])
    assert not os.path.exists(web_user.VM_RUN_DIR)  # the running machine's sockets stay where they are
    # systemd cannot say: the same
    assert ensure(host, Machine(fail=("systemctl",))) == "a virtual machine or script runs: at the next restart"
    # one that ended long ago does not count
    ended = "kiboto-vm-abc.service loaded inactive dead Kiboto VM\n"
    assert ensure(host, Machine(units=ended)) == "VM and script users set up"


def test_not_on_a_machine_kiboto_does_not_run_or_whose_web_process_is_root(host):
    os.remove(host["managed"])
    m = Machine()
    assert ensure(host, m) == "not needed" and m.cmds == []
    with open(host["managed"], "w"):
        pass
    os.remove(host["drop_in"])
    assert ensure(host, m) == "not needed" and m.cmds == []


def test_a_problem_leaves_no_mark_so_the_next_start_tries_again(host):
    m = Machine(fail=("setfacl",))
    assert ensure(host, m).startswith("VM and script users: 2 problems")
    assert not os.path.exists(host["mark"])
    assert ensure(host, Machine()) == "VM and script users set up"


def test_a_user_that_cannot_be_made_is_a_problem(host):
    m = Machine(fail=("useradd",))
    assert "problems" in ensure(host, m) and not os.path.exists(host["mark"])


def test_the_root_services_start_runs_it_after_the_default(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(web_user, "default", lambda: seen.append("default") or "already on")
    monkeypatch.setattr(web_user, "ensure_sandbox_users", lambda: seen.append("sandbox") or "set up before")
    assert web_user.main(["web_user", "default"]) == 0
    assert seen == ["default", "sandbox"]
    assert "set up before" in capsys.readouterr().out
    with open(os.path.join(os.path.dirname(__file__), "..", "packaging", "kiboto-door.service"), encoding="utf-8") as f:
        assert "ExecStartPre=-/opt/kiboto/current/venv/bin/python -m backend.services.web_user default" in f.read()


def test_turn_on_on_a_fresh_install_writes_the_mark_too(host, monkeypatch):
    monkeypatch.setattr(web_user, "SANDBOX_MARK", host["mark"])
    m = Machine()
    problems = web_user._ensure_sandbox_users(m, host["data_dir"], on_host=True, mark=web_user.SANDBOX_MARK)
    assert problems == [] and os.path.isfile(host["mark"])
    assert web_user._ensure_sandbox_users(Machine(), host["data_dir"], on_host=False) == []


def test_a_pool_not_back_yet_waits_for_it_and_the_pools_start_does_it(host):
    os.rename(host["vms"], host["vms"] + ".away")  # its pool is not mounted yet
    m = Machine()
    assert ensure(host, m) == "the virtual machines' pool is not back yet: once it is"
    assert m.cmds == [m.cmds[0]] and m.cmds[0][:2] == ["systemctl", "list-units"]
    os.rename(host["vms"] + ".away", host["vms"])
    m = Machine()
    assert ensure(host, m, pools_up=True) == "VM and script users set up"
    assert ["setfacl", "-R", "-P", "-m", f"u:{web_user.VM_USER}:rwX", host["vms"]] in m.cmds


def test_the_vm_folders_are_read_as_written_down_never_chosen(host, monkeypatch):
    monkeypatch.setattr(pool_places, "vms_root", lambda _d: (_ for _ in ()).throw(AssertionError("chose")))
    assert web_user._vm_folders_as_recorded(host["data_dir"]) == [host["vms"], os.path.join(host["vms"], "isos")]
    monkeypatch.setattr(places, "recorded", lambda kind: "")
    data_vms = os.path.join(host["data_dir"], "vms")
    assert web_user._vm_folders_as_recorded(host["data_dir"]) == [data_vms]
    m = Machine()  # VMs in the data folder (or none yet): nothing to wait for
    assert ensure(host, m) == "VM and script users set up"


def test_the_pools_start_runs_it_once_the_pools_are_back(monkeypatch):
    seen = []
    monkeypatch.setattr(pools_at_boot.pool_registry, "bring_back_all", lambda run: {})
    monkeypatch.setattr("backend.services.secure_boot.settle", lambda run: None)
    monkeypatch.setattr("backend.hardware.pal.pool_encryption.unlock_all_at_boot", lambda: None)
    monkeypatch.setattr(pools_at_boot, "adopt_zfs_marks", lambda: 0)
    monkeypatch.setattr(web_user, "let_into_pools", lambda: seen.append("pools"))
    monkeypatch.setattr(web_user, "ensure_sandbox_users", lambda **kw: seen.append(kw) or "set up before")
    assert pools_at_boot.main() == 0
    assert seen == ["pools", {"pools_up": True}]


def test_in_tests_the_machine_is_never_taken_for_one_kiboto_runs():
    assert web_user.ensure_sandbox_users(do=Machine()) == "not needed"
