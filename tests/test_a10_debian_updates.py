"""A10: Debian's point releases on the Updates card, installed on a click with a copy first."""

import json

import pytest

from backend import runtime
from backend.services import debian_updates as du

SIM = """NOTE: This is only a simulation!
Inst libc6 [2.41-12] (2.41-12+deb13u1 Debian:13.3/stable [amd64])
Inst samba [2:4.22.3+dfsg-4] (2:4.22.4+dfsg-1~deb13u1 Debian:13.3/stable [amd64])
Inst openssl [3.5.1-1] (3.5.1-1+deb13u2 Debian-Security:13/stable-security [amd64])
Inst linux-image-6.12.60+deb13-amd64 (6.12.60-1 Debian:13.3/stable [amd64])
Conf libc6 (2.41-12+deb13u1 Debian:13.3/stable [amd64])
"""


class Machine:
    def __init__(self, sim=SIM, active=False):
        self.sim, self.active, self.seen = sim, active, []

    def __call__(self, cmd, timeout=120):
        self.seen.append(cmd)
        if cmd[:2] == ["apt-get", "-s"]:
            return 0, self.sim
        if cmd[:2] == ["systemctl", "is-active"]:
            return (0 if self.active else 3), ""
        if cmd[:2] == ["apt-get", "-y"]:
            self.sim = ""
        return 0, ""


@pytest.fixture
def managed(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(du, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(du, "REBOOT_FLAG", str(tmp_path / "reboot-required"))
    return tmp_path


def test_apts_simulation_is_read_point_release_apart_from_security():
    found = du.parse_simulation(SIM)
    assert [p["name"] for p in found] == ["libc6", "samba", "openssl", "linux-image-6.12.60+deb13-amd64"]
    assert found[0] == {
        "name": "libc6",
        "from": "2.41-12",
        "to": "2.41-12+deb13u1",
        "suite": "Debian:13.3/stable",
        "security": False,
    }
    assert found[2]["security"] is True and found[3]["from"] == ""  # a new package has no old version


def test_the_card_counts_what_is_waiting(managed):
    st = du.status(Machine())
    assert st["managed"] and st["count"] == 3 and st["security_count"] == 1
    assert st["packages"] == ["libc6", "samba", "linux-image-6.12.60+deb13-amd64"] and st["running"] is False


def test_beside_another_system_there_is_nothing(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert du.status(Machine()) == {"managed": False}
    assert du._start_here(Machine()) is False


def test_the_install_runs_as_a_unit_of_its_own(managed):
    m = Machine()
    assert du._start_here(m) is True
    unit = next(c for c in m.seen if c[0] == "systemd-run")
    assert du.UNIT in unit and unit[-2:] == ["backend.services.debian_updates", "apply"]
    assert du._start_here(Machine(active=True)) is False  # one at a time
    assert du._start_here(Machine(sim="")) is False  # nothing waiting


def test_a_copy_comes_first_then_debians_updates_keeping_changed_settings(managed):
    m = Machine()
    order = []
    res = du.apply(m, copy=lambda: order.append("copy") or {"name": "@kiboto-pre-debian-1"})
    install = next(c for c in m.seen if c[:2] == ["apt-get", "-y"])
    assert order == ["copy"] and m.seen.index(install) > 0
    assert "Dpkg::Options::=--force-confold" in install and install[-1] == "dist-upgrade"
    assert "autoremove" not in install and not any("reboot" in " ".join(c) for c in m.seen)
    assert res["result"] == "installed" and res["copy"] == "@kiboto-pre-debian-1" and res["count"] == 4
    assert json.loads((managed / "debian_updates_result.json").read_text())["result"] == "installed"


def test_a_failed_install_is_written_down_and_nothing_waiting_does_nothing(managed):
    class Fails(Machine):
        def __call__(self, cmd, timeout=120):
            if cmd[:2] == ["apt-get", "-y"]:
                self.seen.append(cmd)
                return 100, "E: dpkg was interrupted"
            return super().__call__(cmd, timeout)

    res = du.apply(Fails(), copy=lambda: {"skipped": True, "reason": "recent_copy"})
    assert res["result"] == "failed" and "dpkg was interrupted" in res["error"] and res["copy"] == "recent_copy"
    assert du.apply(Machine(sim=""), copy=lambda: pytest.fail("no copy"))["result"] == "nothing"


def test_the_door_and_the_route(client, auth_headers, managed, monkeypatch):
    from backend import door, machine_key
    from backend.services import host_door, host_set

    assert "packages.debian_updates" in host_door.OPERATIONS
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(host_set, "status", lambda do=None: {"managed": True, "debian": {"count": 0}})
    started = {"ok": True}
    monkeypatch.setattr(door, "via", lambda op, here, **a: op == "packages.debian_updates" and started["ok"])
    r = client.post("/api/system/host-set/debian", headers=auth_headers)
    assert r.status_code == 200 and r.json()["managed"] is True
    started["ok"] = False
    r = client.post("/api/system/host-set/debian", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.debian_updates_nothing"
    monkeypatch.setattr(machine_key, "active", lambda: False)
    assert client.post("/api/system/host-set/debian", headers=auth_headers).status_code == 404


def test_host_set_status_carries_debians_updates(managed, monkeypatch):
    from backend.services import host_set

    monkeypatch.setattr(du, "status", lambda do=None: {"managed": True, "count": 2})
    assert host_set._debian(None) == {"managed": True, "count": 2}
    monkeypatch.setattr(du, "status", lambda do=None: (_ for _ in ()).throw(OSError("apt is busy")))
    assert host_set._debian(None)["count"] == 0


def test_an_upgrade_that_would_remove_something_is_not_done_on_a_click(managed):
    m = Machine(sim=SIM + "Remv old-lib [1.0]\n")
    st = du.status(m)
    assert st["removes"] == ["old-lib"] and st["count"] == 3
    assert du._start_here(m) is False
    assert not any(c[0] == "systemd-run" for c in m.seen)


def test_the_install_never_removes_waits_for_apts_lock_and_is_not_cut_short(managed, monkeypatch):
    seen = {}

    def m(cmd, timeout=120):
        if cmd[:2] == ["apt-get", "-y"]:
            seen.update(cmd=cmd, timeout=timeout)
        return Machine()(cmd, timeout)

    monkeypatch.setattr(du, "for_kiboto", lambda path: seen.update(handed=path))
    du.apply(m, copy=lambda: {"name": "c1"})
    assert "--no-remove" in seen["cmd"] and "DPkg::Lock::Timeout=600" in seen["cmd"]
    assert seen["timeout"] is None
    assert seen["handed"].endswith("debian_updates_result.json")


def test_an_apt_error_is_said_not_shown_as_nothing_waiting(managed):
    st = du.status(lambda cmd, timeout=120: (100, "E: broken packages") if cmd[1] == "-s" else (3, ""))
    assert st["count"] == 0 and st["error"] == "E: broken packages"


def test_the_simulation_runs_again_only_when_apt_changed(managed, monkeypatch):
    calls = []
    monkeypatch.setattr(du, "run", lambda cmd, timeout=120: calls.append(cmd) or (0, SIM))
    monkeypatch.setattr(du, "_cache", {})
    key = [(1.0, 2.0)]
    monkeypatch.setattr(du, "_state_key", lambda: key[0])
    assert len(du.simulate()["packages"]) == 4
    du.simulate()
    assert len(calls) == 1
    key[0] = (1.0, 3.0)
    du.simulate()
    assert len(calls) == 2
