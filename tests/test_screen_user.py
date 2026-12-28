"""The machine's own screen runs as a user of its own: root makes it and the folder it is answered in, and
never takes an account that is somebody else's for it."""

import grp
import os
import pwd
from types import SimpleNamespace

import pytest

from backend.services import web_user


class Machine:
    """The accounts of a machine, and the commands root would run on them."""

    def __init__(self, tmp_path, monkeypatch):
        self.cmds: list[list[str]] = []
        self.fail: set[str] = set()
        self.people = {"kiboto": (997, 988, "/usr/sbin/nologin")}
        self.groups = {"kiboto": (988, []), "users": (100, ["kiboto"]), "video": (44, [])}
        self.managed, self.image = tmp_path / "managed", tmp_path / "from-install-image"
        self.managed.touch()
        self.image.touch()
        self.folder = tmp_path / "run" / "kiboto-screen"
        self.gave: list[tuple[int, int]] = []
        self.web = True
        monkeypatch.setattr(pwd, "getpwnam", self.person)
        monkeypatch.setattr(grp, "getgrnam", lambda name: self.group(name))
        monkeypatch.setattr(grp, "getgrall", lambda: [self.group(n) for n in self.groups])
        monkeypatch.setattr(web_user, "is_on", lambda *_: self.web)
        monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: self.gave.append((uid, gid)))

    def person(self, name):
        uid, gid, shell = self.people[name]
        return SimpleNamespace(pw_uid=uid, pw_gid=gid, pw_shell=shell)

    def group(self, name):
        gid, members = self.groups[name]
        return SimpleNamespace(gr_name=name, gr_gid=gid, gr_mem=members)

    def do(self, cmd, timeout=600):
        self.cmds.append(list(cmd))
        if cmd[0] in self.fail:
            return 1, "no"
        if cmd[:2] == ["id", "-u"]:
            return (0, "1") if cmd[2] in self.people else (1, "no such user")
        if cmd[0] == "useradd":
            self.people[cmd[-1]], self.groups[cmd[-1]] = (996, 987, cmd[cmd.index("--shell") + 1]), (987, [])
        return 0, ""

    def ensure(self):
        self.cmds.clear()
        self.gave.clear()
        return web_user.ensure_screen_user(self.do, str(self.managed), str(self.image), str(self.folder))


@pytest.fixture
def machine(tmp_path, monkeypatch):
    return Machine(tmp_path, monkeypatch)


def test_the_user_and_the_folder_are_made(machine):
    assert machine.ensure() == ""
    made = next(c for c in machine.cmds if c[0] == "useradd")
    assert made[1:] == [
        "--system",
        "--home-dir",
        "/nonexistent",
        "--no-create-home",
        "--shell",
        "/usr/sbin/nologin",
    ] + ["kiboto-screen"]
    assert not [c for c in machine.cmds if c[0] == "usermod"]  # in nobody's group, video neither: the unit adds that
    assert machine.gave == [(997, 987)]  # the web process writes in it, the screen's group goes in
    assert os.stat(machine.folder).st_mode & 0o7777 == 0o2750
    assert machine.ensure() == "" and [c[0] for c in machine.cmds] == ["id"]  # once
    machine.web = False  # Kiboto kept as root on this machine
    assert machine.ensure() == "" and machine.gave == [(0, 987)]


def test_only_on_a_machine_with_such_a_screen(machine):
    machine.image.unlink()
    assert machine.ensure() and machine.cmds == [] and not machine.folder.exists()
    machine.image.touch()
    machine.managed.unlink()
    assert machine.ensure() and machine.cmds == [] and not machine.folder.exists()


@pytest.mark.parametrize(
    "account",
    [(1005, 987, "/usr/sbin/nologin"), (996, 100, "/usr/sbin/nologin"), (996, 987, "/bin/bash"), (0, 987, "/x")],
)
def test_an_account_that_is_not_such_a_user_is_not_used(machine, account):
    machine.people["kiboto-screen"], machine.groups["kiboto-screen"] = account, (987, [])
    assert "not the one Kiboto makes" in machine.ensure()
    assert machine.gave == [] and [c[0] for c in machine.cmds] == ["id"]  # nor changed


def test_it_is_taken_out_of_other_groups(machine):
    machine.ensure()
    machine.groups["users"][1].append("kiboto-screen")
    assert machine.ensure() == "" and ["usermod", "-G", "", "kiboto-screen"] in machine.cmds
    machine.fail.add("usermod")
    assert "could not be taken out" in machine.ensure() and machine.gave == []


def test_what_could_not_be_made_is_said(machine):
    machine.fail.add("useradd")
    assert "could not be made" in machine.ensure()
    machine.fail.clear()
    machine.folder.parent.mkdir()
    machine.folder.symlink_to(machine.folder.parent)  # never through a link
    assert "could not be set up" in machine.ensure() and machine.gave == []


def test_the_root_service_makes_them_before_kiboto_starts(monkeypatch, capsys):
    monkeypatch.setattr(web_user, "default", lambda: "already on")
    monkeypatch.setattr(web_user, "ensure_sandbox_users", lambda: "set up before")
    monkeypatch.setattr(web_user, "ensure_screen_user", lambda: "")
    assert web_user.main(["", "default"]) == 0
    assert "its user and folder are there" in capsys.readouterr().out
