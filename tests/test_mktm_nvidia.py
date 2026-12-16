"""Settings › Hardware & power › Graphics (mkt-m): NVIDIA's own driver on Kiboto OS, through the
host door's narrow packages.nvidia (only on/off). Stand-in sysfs trees, dpkg lists and a recording
command runner; no real NVIDIA card is needed and no program runs."""

import json
import os

import pytest

from backend import runtime
from backend.services import boot_environments, host_door, nvidia_driver, package_work, secure_boot


class Runner:
    """Answers as systemctl, systemd-run and apt-get would, and keeps every command."""

    def __init__(self, active=False, fail=()):
        self.active, self.fail, self.seen = active, fail, []

    def __call__(self, cmd, timeout=60):
        self.seen.append(cmd)
        if cmd[0] == "systemctl":
            return (0 if self.active else 3), ""
        if cmd[0] in self.fail or (len(cmd) > 1 and cmd[1] in self.fail):
            return 100, "E: Unable to locate package nvidia-driver"
        return 0, ""


def _dev(root, slot, vendor, cls, device="2504", driver=""):
    d = root / "bus" / "pci" / "devices" / slot
    d.mkdir(parents=True)
    (d / "vendor").write_text(f"0x{vendor}\n")
    (d / "class").write_text(f"0x{cls}\n")
    (d / "device").write_text(f"0x{device}\n")
    if driver:
        target = root / "bus" / "pci" / "drivers" / driver
        target.mkdir(parents=True, exist_ok=True)
        os.symlink(target, d / "driver")


@pytest.fixture
def sysfs(tmp_path):
    root = tmp_path / "sys"
    _dev(root, "0000:00:02.0", "8086", "030000", "46a6", "i915")  # Intel graphics
    _dev(root, "0000:01:00.0", "10de", "030000", "2504", "nouveau")  # the NVIDIA card
    _dev(root, "0000:01:00.1", "10de", "040300", "228e", "snd_hda_intel")  # its HDMI sound
    return root


@pytest.fixture
def managed(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(secure_boot, "status", lambda: "off")
    monkeypatch.setattr(nvidia_driver, "DATA_DIR", str(tmp_path))


def _status(sysfs, tmp_path, have=(), release='VERSION_CODENAME="forky"\n', do=None):
    info = tmp_path / "dpkg"
    info.mkdir(exist_ok=True)
    for pkg in have:
        (info / f"{pkg}.list").write_text("")
    os_rel = tmp_path / "os-release"
    os_rel.write_text(release)
    return nvidia_driver.status((str(sysfs),), str(info), str(os_rel), do=do or Runner())


def test_only_nvidia_graphics_functions_count(sysfs):
    assert nvidia_driver.cards((str(sysfs),)) == [{"slot": "0000:01:00.0", "pci_id": "10de:2504", "driver": "nouveau"}]


def test_the_next_root_is_read_when_the_first_has_no_pci_list(sysfs, tmp_path):
    assert nvidia_driver.cards((str(tmp_path / "missing"), str(sysfs)))[0]["slot"] == "0000:01:00.0"
    assert nvidia_driver.cards((str(tmp_path / "missing"),)) == []


def test_companion_shows_the_cards_and_leaves_drivers_to_the_host(sysfs, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    st = _status(sysfs, tmp_path)
    assert st["managed"] is False and len(st["cards"]) == 1
    assert "commands" not in st and "can_switch" not in st


def test_off_by_default_with_the_commands_by_hand(sysfs, tmp_path, managed):
    st = _status(sysfs, tmp_path)
    assert st["installed"] is False and st["in_use"] is False and st["restart"] is False
    assert st["can_switch"] is True and st["busy"] is False and st["failed"] == ""
    busy = _status(sysfs, tmp_path, do=Runner(active=True))
    assert busy["busy"] is True and busy["can_switch"] is False
    cmds = st["commands"]
    assert "Suites: forky forky-updates" in cmds[0] and "Components: non-free" in cmds[0]
    assert cmds[0].endswith("sudo tee /etc/apt/sources.list.d/kiboto-nvidia.sources")
    assert cmds[-1] == "sudo apt-get install -y nvidia-kernel-dkms nvidia-driver firmware-misc-nonfree"
    assert not any("reboot" in c for c in cmds)  # the person restarts the NAS; Kiboto never does
    assert st["docs"].endswith("HARDWARE.md#nvidia-graphics-cards")


def test_installed_but_not_loaded_asks_for_a_restart(sysfs, tmp_path, managed):
    st = _status(sysfs, tmp_path, have=("nvidia-kernel-dkms",))
    assert st["installed"] is True and st["restart"] is True and st["in_use"] is False


def test_running_on_nvidias_driver(tmp_path, managed, monkeypatch):
    root = tmp_path / "sys2"
    _dev(root, "0000:02:00.0", "10de", "030200", "1eb8", "nvidia")  # a 3D controller (Tesla T4)
    monkeypatch.setattr(secure_boot, "status", lambda: "waiting")
    st = _status(root, tmp_path, have=("nvidia-open-kernel-dkms",))
    assert st["in_use"] is True and st["restart"] is False and st["secure_boot"] == "waiting"


def test_an_odd_release_name_falls_back_to_trixie(tmp_path):
    p = tmp_path / "os-release"
    p.write_text("VERSION_CODENAME=bad name;rm\n")
    assert nvidia_driver.codename(str(p)) == "trixie"
    assert nvidia_driver.codename(str(tmp_path / "none")) == "trixie"


@pytest.fixture
def startable(monkeypatch, managed, sysfs):
    monkeypatch.setattr(nvidia_driver, "HOST_SYS", str(sysfs))
    monkeypatch.setattr(package_work, "refuse_while_updating", lambda prefix="": None)
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    run = Runner()
    monkeypatch.setattr(nvidia_driver, "_run", run)
    return run


def test_the_door_takes_only_on_or_off(startable, monkeypatch, tmp_path):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))

    def op(**args):
        return host_door.handle({"op": "packages.nvidia", "args": args}, 0)

    for wrong in ({}, {"on": "yes"}, {"on": 1}, {"on": True, "packages": ["openssh-server"]}, {"path": "/etc"}):
        assert op(**wrong)["ok"] is False, wrong
    assert startable.seen == []  # nothing ran for a refused call
    assert op(on=True) == {"ok": True, "result": True}
    unit = startable.seen[-1]
    assert unit[:3] == ["systemd-run", "--unit", "kiboto-nvidia"]
    assert unit[-3:] == ["-m", "backend.services.nvidia_driver", "install"]
    assert op(on=False)["ok"] is True and startable.seen[-1][-1] == "remove"


def test_the_door_refuses_without_a_card_off_the_os_and_while_updating(startable, monkeypatch, tmp_path):
    monkeypatch.setattr(nvidia_driver, "HOST_SYS", str(tmp_path / "nothing"))
    monkeypatch.setattr(nvidia_driver, "cards", lambda sys_roots=None: [])
    with pytest.raises(ValueError, match="No NVIDIA"):
        nvidia_driver._start_here(True)
    assert nvidia_driver._start_here(False) is True  # removing needs no card
    startable.active = True
    assert nvidia_driver._start_here(False) is False  # one at a time

    def updating(prefix=""):
        raise ValueError("A Kiboto update is running.")

    monkeypatch.setattr(package_work, "refuse_while_updating", updating)
    with pytest.raises(ValueError, match="update"):
        nvidia_driver._start_here(False)
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    with pytest.raises(ValueError, match="belong"):
        nvidia_driver._start_here(False)


def test_start_goes_through_the_door_with_on_only(door_fake):
    fake = door_fake(True)
    assert nvidia_driver.start(True) is True and nvidia_driver.start(False) is True
    assert fake.calls == [("packages.nvidia", {"on": True}), ("packages.nvidia", {"on": False})]


def test_the_unit_installs_exactly_the_fixed_list(tmp_path, monkeypatch):
    monkeypatch.setattr(nvidia_driver, "DATA_DIR", str(tmp_path))
    src, rel = tmp_path / "kiboto-nvidia.sources", tmp_path / "os-release"
    rel.write_text("VERSION_CODENAME=trixie\n")
    run = Runner()
    done = nvidia_driver.apply(True, run, str(src), str(rel))
    assert done["result"] == "done" and "Components: non-free\n" in src.read_text()
    assert oct(src.stat().st_mode & 0o777) == "0o644"
    assert run.seen[0] == ["apt-get", "update", "-qq"]
    assert run.seen[1][-3:] == list(nvidia_driver.PACKAGES) and run.seen[1][:4] == ["apt-get", "install", "-y", "-qq"]
    assert nvidia_driver.last()["action"] == "install"

    run = Runner()
    assert nvidia_driver.apply(False, run, str(src), str(rel))["result"] == "done"
    assert run.seen[0][:2] == ["apt-get", "remove"] and run.seen[0][-2:] == list(nvidia_driver.REMOVE)
    assert not src.exists() and run.seen[-1] == ["apt-get", "update", "-qq"]

    failed = nvidia_driver.apply(True, Runner(fail=("install",)), str(src), str(rel))
    assert failed["result"] == "failed" and "Unable to locate" in failed["error"]
    assert json.loads((tmp_path / "nvidia_driver_result.json").read_text())["result"] == "failed"
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(secure_boot, "status", lambda: "off")
    sysfs = tmp_path / "sys"
    _dev(sysfs, "0000:01:00.0", "10de", "030000", "2504", "nouveau")
    assert "Unable to locate" in _status(sysfs, tmp_path)["failed"]
    assert _status(sysfs, tmp_path, have=("nvidia-kernel-dkms",))["failed"] == ""  # installed by hand since


def test_main_takes_install_or_remove_only(monkeypatch):
    monkeypatch.setattr(nvidia_driver, "apply", lambda on: {"result": "done" if on else "failed"})
    assert nvidia_driver.main(["x", "install"]) == 0 and nvidia_driver.main(["x", "remove"]) == 1
    assert nvidia_driver.main(["x", "nvidia-driver; rm"]) == 2 and nvidia_driver.main(["x"]) == 2


def test_put_route_is_for_kiboto_os_and_written_to_the_security_log(client, auth_headers, monkeypatch, sysfs):
    from backend import users_db

    logged = []
    monkeypatch.setattr(users_db, "log_security_event", lambda kind, status, **kw: logged.append((kind, status)))
    monkeypatch.setattr(nvidia_driver, "HOST_SYS", str(sysfs))
    monkeypatch.setattr(nvidia_driver, "busy", lambda do=None: False)
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    url = "/api/system/machine/nvidia"
    assert client.put(url, json={"on": True}, headers=auth_headers).status_code == 409
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(secure_boot, "status", lambda: "off")
    asked = []
    monkeypatch.setattr(nvidia_driver, "start", lambda on: asked.append(on) or True)
    assert client.put(url, json={"on": "please"}, headers=auth_headers).status_code == 422
    r = client.put(url, json={"on": True}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert asked == [True] and logged == [("system.nvidia_on", "success")]
    monkeypatch.setattr(nvidia_driver, "start", lambda on: False)
    assert client.put(url, json={"on": False}, headers=auth_headers).status_code == 409
    assert logged == [("system.nvidia_on", "success")]  # nothing started, nothing written

    def updating(on):
        raise ValueError("A Kiboto update is running.")

    monkeypatch.setattr(nvidia_driver, "start", updating)
    r = client.put(url, json={"on": False}, headers=auth_headers)
    assert r.status_code == 409 and "update" in r.text
    client.cookies.clear()
    assert client.put(url, json={"on": True}).status_code in (401, 403)


def test_route_answers_admins_only(client, auth_headers, monkeypatch, sysfs, tmp_path):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    monkeypatch.setattr(nvidia_driver, "HOST_SYS", str(sysfs))
    r = client.get("/api/system/machine/nvidia", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["managed"] is False and "commands" not in body
    client.cookies.clear()  # the sign-in above left its cookie
    assert client.get("/api/system/machine/nvidia").status_code in (401, 403)
