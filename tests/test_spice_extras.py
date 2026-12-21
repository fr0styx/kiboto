"""SPICE extras (ADR 0031 B3/B4): how the SPICE guest agent goes into a machine, the lines the
Desktop app dialog and Screen with sound show."""

import pytest

from backend import web_front
from backend.services import local_tls, vm_guest_tools, vm_spice

WANTED = (["kiboto.local"], ["127.0.0.1"])


class Qmp:
    """A machine's monitor on its SPICE socket that records what it was asked."""

    def __init__(self, chardevs=()):
        self.asked = []
        self.chardevs = list(chardevs)

    def __call__(self, command, arguments=None):
        self.asked.append((command, arguments))
        if command == "query-spice":
            return {"return": {"enabled": True, "family": "unix", "host": "/run/x.sock"}}
        if command == "query-chardev":
            return {"return": [{"label": c, "filename": "spicevmc"} for c in self.chardevs]}
        return {"return": {}}


# --- B3: the SPICE guest agent -------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, line",
    [
        ("Debian 13 desktop", "sudo apt install -y spice-vdagent"),
        ("Fedora Workstation", "sudo dnf install -y spice-vdagent && sudo systemctl enable --now spice-vdagentd"),
        ("openSUSE Tumbleweed", "sudo zypper install -y spice-vdagent && sudo systemctl enable --now spice-vdagentd"),
        ("Alpine", "apk add spice-vdagent && rc-update add spice-vdagentd && rc-service spice-vdagentd start"),
        ("Arch", "sudo pacman -S --needed --noconfirm spice-vdagent && sudo systemctl enable --now spice-vdagentd"),
    ],
)
def test_a_linux_machine_of_a_known_family_gets_its_one_spice_agent_line(name, line):
    assert vm_guest_tools.spice_agent({"name": name, "os_family": "linux"}) == {
        "system": "linux",
        "command": line,
        "commands": [],
        "exe": "",
    }


def test_a_machine_of_an_unknown_family_gets_every_familys_line():
    how = vm_guest_tools.spice_agent({"name": "Den"})
    assert how["system"] == "linux" and how["command"] == ""
    assert how["commands"] == list(vm_guest_tools.SPICE_FAMILIES.values())
    assert all("spice-vdagent" in line for line in how["commands"])


def test_windows_gets_the_guest_tools_disc_and_other_systems_nothing():
    assert vm_guest_tools.spice_agent({"name": "Den", "os_family": "windows"}) == {
        "system": "windows",
        "command": "",
        "commands": [],
        "exe": vm_guest_tools.TOOLS_EXE,
    }
    assert vm_guest_tools.spice_agent({"name": "Debian", "os_family": "bsd"}) == {
        "system": "bsd",
        "command": "",
        "commands": [],
        "exe": "",
    }


@pytest.fixture
def vm(monkeypatch, tmp_path):
    from backend import rate_limit
    from backend.api import vm_desktop as api
    from backend.services import vm_qemu

    monkeypatch.setattr(vm_spice.config, "DATA_DIR", str(tmp_path))
    box = {"id": "vm1", "name": "Debian 13", "state": "running", "network_mode": "bridge", "os_family": "linux"}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [box])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_get_qemu_vnc_port", lambda vms, vm_id: 5903)
    qmp = Qmp()
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda vm_id, c, a=None: qmp(c, a))
    monkeypatch.setattr(api.console_shares, "from_home", lambda ip, headers, peer="": True)
    monkeypatch.setattr(api.console_shares, "audit", lambda event, **kw: None)
    monkeypatch.setattr(web_front, "serving_tls", lambda: True)
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=WANTED)
    monkeypatch.setattr(local_tls, "LOCAL_DIR", base)
    rate_limit.reset()
    return {"box": box, "qmp": qmp}


def test_the_desktop_settings_and_a_browser_ticket_say_how_the_agent_goes_in(client, auth_headers, vm):
    line = "sudo apt install -y spice-vdagent"
    r = client.get("/api/vms/vm1/desktop", headers=auth_headers)
    assert r.status_code == 200 and r.json()["spice_agent"]["command"] == line
    r = client.post("/api/vms/vm1/spice/ticket", headers=auth_headers)
    assert r.status_code == 200 and r.json()["agent"] == {"system": "linux", "command": line, "commands": [], "exe": ""}
    vm["box"]["os_family"] = "windows"
    r = client.post("/api/vms/vm1/spice/ticket", headers=auth_headers)
    assert r.json()["agent"]["exe"] == "virtio-win-guest-tools.exe"
