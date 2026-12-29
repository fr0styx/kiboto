"""Kiboto OS: restart only Kiboto, and the start id in health."""

import fcntl
import os
import time

import pytest

from backend import runtime
from backend.services import host_basics, package_work, vm_qemu


@pytest.fixture
def managed(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)


@pytest.fixture
def restarts(monkeypatch):
    """What a restart of Kiboto would do, recorded: machines first, then the service."""
    done = []
    monkeypatch.setattr("backend.api.system.machines_first", lambda *a, **k: done.append(("machines", a)))
    monkeypatch.setattr(host_basics, "restart_kiboto", lambda delay=2: done.append("kiboto") or True)
    monkeypatch.setattr(vm_qemu, "running_now", lambda: [])
    return done


@pytest.fixture
def power(managed, restarts, monkeypatch):
    """The machine's own restart and shutdown, recorded; nothing of Debian's runs unless a test says so."""
    from backend.services import host_power

    monkeypatch.setattr(host_power, "can", lambda action: {"ok": True, "how": "/host/x", "why": ""})
    monkeypatch.setattr(
        host_power, "run", lambda action: restarts.append(action) or {"started": True, "how": "/host/x", "error": ""}
    )
    monkeypatch.setattr("backend.api.system.busy_work", lambda: [])
    monkeypatch.setattr(package_work, "debian_at_work", lambda run: "")
    monkeypatch.setattr(package_work, "update_at_work", lambda prefix="": False)
    return restarts


def _confirmed(client, headers, body=None):
    """The request a person sends after they said yes; returns (what was asked, the answer)."""
    url = "/api/system/restart-kiboto"
    asked = client.post(url, headers=headers, json=body or {})
    assert asked.status_code == 428, asked.text
    said = asked.json()
    token = client.post(
        "/api/confirmations", headers=headers, json={"action": said["action"], "target": said["target"]}
    ).json()["token"]
    return said, client.post(url, headers={**headers, "X-Confirm-Token": token}, json=body or {})


def test_health_names_this_start_and_nothing_about_the_machine(client):
    a, b = client.get("/api/health").json(), client.get("/api/health").json()
    assert a["run"] == b["run"] and len(a["run"]) == 8


@pytest.mark.real_confirmations
def test_restart_only_kiboto_asks_then_restarts_the_service(client, auth_headers, managed, restarts):
    asked, done = _confirmed(client, auth_headers)
    assert (asked["action"], asked["target"]) == ("system.restart_kiboto", "")
    assert done.status_code == 200 and done.json()["restarting"] is True
    assert restarts == [("machines", (True, True)), "kiboto"]


def test_it_is_only_on_kiboto_os(client, auth_headers, restarts):
    r = client.post("/api/system/restart-kiboto", headers=auth_headers, json={})
    assert r.status_code == 409 and r.json()["error"] == "power_not_here" and restarts == []
    assert client.get("/api/system/power-actions", headers=auth_headers).json()["kiboto"] == {"ok": False}


def test_the_page_is_told_it_can_and_how_many_machines_run(client, auth_headers, managed, monkeypatch):
    monkeypatch.setattr(vm_qemu, "running_now", lambda: [{"name": "HA", "stays": True}])
    said = client.get("/api/system/power-actions", headers=auth_headers).json()
    assert said["kiboto"] == {"ok": True} and said["machines"] == 1


@pytest.mark.real_confirmations
def test_work_in_progress_holds_it_until_told_anyway(client, auth_headers, managed, restarts, monkeypatch):
    monkeypatch.setattr("backend.api.system.busy_work", lambda: ["Backing up Photos"])
    r = client.post("/api/system/restart-kiboto", headers=auth_headers, json={})
    assert r.status_code == 409 and r.json()["error"] == "busy_jobs" and restarts == []
    _, done = _confirmed(client, auth_headers, {"anyway": True})
    assert done.status_code == 200 and restarts[-1] == "kiboto"


@pytest.mark.real_confirmations
def test_machines_it_would_close_are_named(client, auth_headers, managed, restarts, monkeypatch):
    running = [{"name": "HA", "stays": True}, {"name": "Windows", "stays": False}]
    monkeypatch.setattr(vm_qemu, "running_now", lambda: running)
    asked, done = _confirmed(client, auth_headers)
    assert (asked["action"], asked["target"]) == ("system.restart_kiboto_vms", "Windows")
    assert done.status_code == 200 and restarts[-1] == "kiboto"


@pytest.mark.real_confirmations
def test_a_restart_that_did_not_start_is_said(client, auth_headers, managed, restarts, monkeypatch):
    monkeypatch.setattr(host_basics, "restart_kiboto", lambda delay=2: False)
    _, r = _confirmed(client, auth_headers)
    assert r.status_code == 502


def test_which_machines_run_and_which_stay(monkeypatch):
    vms = [
        {"id": "a", "name": "HA", "state": "running"},
        {"id": "b", "name": "Windows", "state": "running"},
        {"id": "c", "name": "Off", "state": "stopped"},
        {"id": "d", "name": "Gone", "state": "running"},
    ]
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: vms)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: vm_id != "d")
    monkeypatch.setattr(vm_qemu, "_pid_file", lambda vm_id: {"a": 11, "b": 12}.get(vm_id))
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: pid == 11)
    assert vm_qemu.running_now() == [{"name": "HA", "stays": True}, {"name": "Windows", "stays": False}]


@pytest.mark.parametrize("action", ["reboot", "shutdown"])
@pytest.mark.parametrize("what", ["debian_at_work", "update_at_work"])
def test_package_work_holds_the_machine_and_anyway_does_not_help(
    client, auth_headers, power, monkeypatch, action, what
):
    monkeypatch.setattr(package_work, what, lambda *a: "Debian's updates are being installed")
    for body in ({}, {"anyway": True}):
        r = client.post(f"/api/system/{action}", headers=auth_headers, json=body)
        assert r.status_code == 409 and r.json()["error"] == "package_work"
        why = "srv.power_waits" if what == "debian_at_work" else "srv.kiboto_changing"
        assert r.json()["text"]["msg_key"] == why
    assert power == []  # no virtual machine was closed either


@pytest.mark.parametrize("action", ["reboot", "shutdown"])
def test_other_work_holds_the_machine_until_told_anyway(client, auth_headers, power, monkeypatch, action):
    monkeypatch.setattr("backend.api.system.busy_work", lambda: ["Backing up Photos"])
    r = client.post(f"/api/system/{action}", headers=auth_headers)
    assert r.status_code == 409 and r.json()["busy"] == [{"name": "Backing up Photos"}] and power == []
    assert client.post(f"/api/system/{action}", headers=auth_headers, json={"anyway": True}).status_code == 200
    assert power[-1] == action


def test_kiboto_alone_waits_for_its_own_update_only(client, auth_headers, power, monkeypatch):
    monkeypatch.setattr(package_work, "debian_at_work", lambda run: "Debian's updates are being installed")
    assert client.post("/api/system/restart-kiboto", headers=auth_headers, json={}).status_code == 200
    monkeypatch.setattr(package_work, "update_at_work", lambda prefix="": True)
    r = client.post("/api/system/restart-kiboto", headers=auth_headers, json={"anyway": True})
    assert r.status_code == 409 and r.json()["error"] == "package_work"


def test_an_emergency_or_planned_power_off_is_never_held(power, monkeypatch):
    """The UPS, the heat guard and the power schedule do not ask: they must turn the machine off."""
    from backend.api import power_schedule
    from backend.services import heat_guard, ups_watchdog

    monkeypatch.setattr(package_work, "debian_at_work", lambda run: "Debian's updates are being installed")
    monkeypatch.setattr("backend.api.system.busy_work", lambda: ["Backing up Photos"])
    assert power_schedule._power_off() is True
    assert power[-1] == "shutdown"
    for module in (heat_guard, ups_watchdog):
        with open(module.__file__, encoding="utf-8") as f:
            code = f.read()
        assert "nothing_in_the_way" not in code and "system_shutdown" not in code


def test_beside_another_system_only_kibotos_own_work_counts(client, auth_headers, power, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    monkeypatch.setattr(package_work, "debian_at_work", lambda run: "Debian's updates are being installed")
    assert client.post("/api/system/reboot", headers=auth_headers).status_code == 200
    monkeypatch.setattr("backend.api.system.busy_work", lambda: ["Backing up Photos"])
    assert client.post("/api/system/reboot", headers=auth_headers).status_code == 409


def test_another_box_hears_at_once_that_it_has_to_wait(power, monkeypatch):
    from backend.api import boxes_doers
    from backend.services import boxes_act, boxes_power

    told = []
    monkeypatch.setattr(boxes_power, "on_kiboto_os", lambda: None)
    monkeypatch.setattr(boxes_power, "tell", lambda *a: told.append(a))
    monkeypatch.setattr(boxes_power, "later", lambda fn: told.append("later"))
    monkeypatch.setattr(package_work, "debian_at_work", lambda run: "Debian's updates are being installed")
    with pytest.raises(boxes_act.Refused) as e:
        boxes_doers._power("reboot")("", {"username": "sam", "user_id": "u1"})
    assert e.value.key == "busy" and told == []


@pytest.fixture
def lock_lists(tmp_path, monkeypatch):
    """The kernel's lists as the web service reads them: a mount of its own, then the locks."""
    f = tmp_path / "lock-frontend"
    f.write_text("")
    mounts, locks = tmp_path / "mountinfo", tmp_path / "locks"
    top = os.path.realpath(tmp_path)
    mounts.write_text(
        "22 1 0:21 / / rw - ext4 /dev/sda1 rw\n"
        f"30 22 0:35 /@ {top} rw - btrfs /dev/sda2 rw\n"
        f"31 22 0:99 / {top}-other rw - tmpfs tmpfs rw\n"
    )
    monkeypatch.setattr(package_work, "MOUNTS", str(mounts))
    monkeypatch.setattr(package_work, "LOCKS", str(locks))

    def held(line="1: POSIX  ADVISORY  WRITE 2390 {name} 0 EOF"):
        locks.write_text(line.format(name=f"00:23:{f.stat().st_ino}") + "\n")

    locks.write_text("")
    return f, held


def test_dpkgs_lock_is_seen_without_root(lock_lists, monkeypatch):
    f, held = lock_lists
    assert package_work._listed(str(f)) is False
    held()
    assert package_work._listed(str(f)) is True
    held("1: POSIX  ADVISORY  READ 2390 {name} 0 EOF")
    assert package_work._listed(str(f)) is False
    held()
    monkeypatch.setattr(package_work.os, "open", lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
    monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(f))
    assert package_work.debian_at_work(lambda cmd, timeout: (3, "inactive")).startswith(package_work.DPKG_SAID)


def test_kibotos_update_is_seen_without_root_and_a_dead_one_is_not(lock_lists, tmp_path):
    _f, _held = lock_lists
    lock = tmp_path / "update.lock"
    assert package_work.update_at_work(str(tmp_path)) is False
    lock.write_text("")
    (tmp_path / "switching.json").write_text("{}")  # left by a helper that died: a restart finishes it
    assert package_work.update_at_work(str(tmp_path)) is False
    lock.write_text("handed 1\n")
    assert package_work.update_at_work(str(tmp_path)) is True
    old = time.time() - 3600
    os.utime(lock, (old, old))
    assert package_work.update_at_work(str(tmp_path)) is False
    with open(package_work.LOCKS, "w", encoding="utf-8") as f:
        f.write(f"4: FLOCK  ADVISORY  WRITE 77 00:23:{lock.stat().st_ino} 0 EOF\n")
    assert package_work.update_at_work(str(tmp_path)) is True


@pytest.mark.skipif(not os.path.exists("/proc/locks"), reason="only Linux has /proc/locks")
def test_a_real_lock_is_found_in_the_real_list(tmp_path):
    f = tmp_path / "lock"
    with open(f, "w", encoding="utf-8") as held:
        assert package_work._listed(str(f)) is False
        fcntl.flock(held, fcntl.LOCK_EX)
        assert package_work._listed(str(f)) is True
