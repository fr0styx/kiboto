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


# --- B4: USB devices from the viewer's computer, and more screens --------------------------------

_REFS = ("bus", "chardev", "drive", "netdev", "audiodev", "fsdev")


def _undefined_refs(cmd):
    """Every bus=/chardev=/... must name an id defined earlier in the command (QEMU refuses it otherwise)."""
    ids, buses, missing = set(), set(), []
    for arg in cmd:
        fields = dict(f.split("=", 1) for f in arg.split(",") if "=" in f)
        for ref in _REFS:
            want = fields.get(ref)
            if want and want not in (buses if ref == "bus" else ids):
                missing.append(f"{ref}={want}")
        if fields.get("id"):
            ids.add(fields["id"])
            buses.update(f"{fields['id']}.{n}" for n in range(4))
    return missing


@pytest.fixture
def data(monkeypatch, tmp_path):
    from backend.services import vm_gpu, vm_qemu, vm_unit, vm_usb

    monkeypatch.setattr(vm_spice.config, "DATA_DIR", str(tmp_path))
    module = tmp_path / "ui-spice-core.so"
    module.write_text("")
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(module),))
    monkeypatch.setattr(vm_usb, "plugged", lambda *_a, **_kw: [])  # never the real USB bus
    monkeypatch.setattr(vm_unit, "in_units", lambda *_a, **_kw: True)
    monkeypatch.setattr(vm_unit, "stop_socket", lambda vm_id, **_kw: str(tmp_path / f"{vm_id}-stop.sock"))
    monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id, **_kw: str(tmp_path))
    gpu = {"primary": False}
    monkeypatch.setattr(vm_gpu, "primary_card", lambda vm, *_a, **_kw: gpu["primary"])
    monkeypatch.setattr(vm_gpu, "device_args", lambda *_a, **_kw: [])
    return {"tmp": tmp_path, "gpu": gpu, "build": vm_qemu._build_qemu_cmd}


def _whole(data, **vm_fields):
    """The machine's whole QEMU command, as it would start."""
    tmp = data["tmp"]
    disk = tmp / "disk.qcow2"
    disk.write_bytes(b"q")
    vm = {"id": "vm1", "name": "Den", "machine": "q35", "firmware": "seabios", **vm_fields}
    return data["build"](
        qemu_bin="/usr/bin/qemu-system-x86_64",
        vm_id="vm1",
        vm_dir=str(tmp),
        target_vm=vm,
        ram_mb=1024,
        has_kvm=False,
        disk_path=str(disk),
        vnc_display=3,
        sock_path=str(tmp / "serial.sock"),
        qmp_path=str(tmp / "qmp.sock"),
        qga_path=str(tmp / "qga.sock"),
        use_bridge=False,
        bridge_name="br0",
        bridge_helper="/usr/lib/qemu/qemu-bridge-helper",
        tap="",
        mac="52:54:00:12:34:56",
    )


def _keep(tmp, **entry):
    """What vm_desktop.json keeps for vm1, written as it is (also values the API would refuse)."""
    import json

    (tmp / "vm_desktop.json").write_text(json.dumps({"machines": {"vm1": entry}}))


def _after(cmd, value):
    return cmd[cmd.index(value) + 1 :] if value in cmd else []


def _xhci(cmd):
    return next(a for a in cmd if a.startswith("qemu-xhci"))


def test_slots_and_screens_kept_are_only_values_a_machine_takes():
    assert [vm_spice.kept_usb({"spice_usb": n}) for n in (0, 2, 4, 3, 8, -2, "4", True, None)] == [0, 2, 4] + [0] * 6
    assert [vm_spice.kept_screens({"spice_screens": n}) for n in (1, 2, 4, 0, 5, "2", True, None)] == [1, 2, 4] + [
        1
    ] * 5


def test_the_usb_controller_gets_more_ports_only_when_its_devices_would_not_fit():
    from backend.services import vm_usb

    assert vm_usb.controller(0) == "qemu-xhci,id=xhci"  # every machine as before
    assert vm_usb.controller(3, 1) == "qemu-xhci,id=xhci"  # 4 fit its own 4 ports
    assert vm_usb.controller(0, 5) == "qemu-xhci,id=xhci,p2=8,p3=8"  # at least 8 once raised
    assert vm_usb.controller(3, 5) == "qemu-xhci,id=xhci,p2=10,p3=10"  # room for two plugged in later
    assert vm_usb.controller(16, 5) == "qemu-xhci,id=xhci,p2=15,p3=15"  # QEMU's most
    assert vm_usb.controller(-3, -9) == "qemu-xhci,id=xhci"


def test_with_spice_off_the_settings_change_nothing_in_the_command(data):
    before = _whole(data)
    _keep(data["tmp"], spice=False, spice_usb=4, spice_screens=4)
    assert _whole(data) == before
    assert not any("usbredir" in a or "usb-redir" in a or "max_outputs" in a for a in before)
    assert _xhci(before) == "qemu-xhci,id=xhci" and _after(before, "-vga")[:1] == ["virtio"]


def test_spice_on_without_slots_or_screens_asked_adds_no_usb_redirection_and_one_screen(data):
    _keep(data["tmp"], spice=True)
    cmd = _whole(data)
    assert "-spice" in cmd and not any("usb-redir" in a or "usbredir" in a for a in cmd)
    assert _xhci(cmd) == "qemu-xhci,id=xhci" and _after(cmd, "-vga")[:1] == ["virtio"]


@pytest.mark.parametrize("slots, xhci", [(2, "qemu-xhci,id=xhci"), (4, "qemu-xhci,id=xhci,p2=8,p3=8")])
def test_usb_slots_are_redirection_channels_on_the_controller(data, slots, xhci):
    _keep(data["tmp"], spice=True, spice_usb=slots)
    cmd = _whole(data)
    redirs = [a for a in cmd if a.startswith("usb-redir,")]
    assert redirs == [f"usb-redir,chardev=kbusbr{i},id=kbusbrd{i},bus=xhci.0" for i in range(slots)]
    assert [a for a in cmd if "name=usbredir" in a] == [f"spicevmc,id=kbusbr{i},name=usbredir" for i in range(slots)]
    assert _xhci(cmd) == xhci  # the tablet and the slots: 3 fit its 4 ports, 5 do not
    assert cmd.index(_xhci(cmd)) < cmd.index(redirs[0]) and _undefined_refs(cmd) == []


def test_slots_count_with_the_machines_own_usb_entries(data):
    _keep(data["tmp"], spice=True, spice_usb=4)
    entries = [{"vendor_id": f"12{i}4", "product_id": "5678"} for i in range(3)]
    cmd = _whole(data, usb_passthrough=entries)
    assert _xhci(cmd) == "qemu-xhci,id=xhci,p2=10,p3=10"  # 3 entries, the tablet, 4 slots, 2 more
    assert sum(a.startswith("usb-host,") for a in cmd) == 3 and sum(a.startswith("usb-redir,") for a in cmd) == 4
    assert _undefined_refs(cmd) == []


def test_no_usb_redirection_without_qemus_spice_module_or_with_a_slot_count_it_does_not_take(data, monkeypatch):
    _keep(data["tmp"], spice=True, spice_usb=3, spice_screens=9)
    cmd = _whole(data)
    assert not any("usb-redir" in a for a in cmd) and not any("max_outputs" in a for a in cmd)
    _keep(data["tmp"], spice=True, spice_usb=4, spice_screens=4)
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(data["tmp"] / "none.so"),))
    cmd = _whole(data)
    assert "-spice" not in cmd and not any("usb-redir" in a or "max_outputs" in a for a in cmd)
    assert _xhci(cmd) == "qemu-xhci,id=xhci"


@pytest.mark.parametrize(
    "fields, display",
    [
        ({}, ["-vga", "none", "-device", "virtio-vga,id=kbvga0,max_outputs=3"]),
        ({"video_adapter": "qxl"}, ["-vga", "none", "-device", "qxl-vga,id=kbvga0,max_outputs=3"]),
        (
            {"video_adapter": "qxl", "os_family": "windows"},
            ["-vga", "qxl", "-device", "qxl,id=kbqxl1,vgamem_mb=16", "-device", "qxl,id=kbqxl2,vgamem_mb=16"],
        ),
        ({"video_adapter": "vga"}, ["-vga", "std"]),  # one screen only: as before
        ({"video_adapter": "none"}, ["-vga", "none"]),
        ({"os_family": "windows"}, ["-vga", "virtio"]),  # Windows' virtio driver shows one: as before
    ],
)
def test_screens_take_the_layout_of_the_machines_display(data, fields, display):
    _keep(data["tmp"], spice=True, spice_screens=3)
    cmd = _whole(data, **fields)
    at = cmd.index("-vga")
    assert cmd[at : at + len(display)] == display
    assert cmd[at + len(display)] != "-device" or "qxl" not in cmd[at + len(display) + 1]
    assert sum(a == "-vga" for a in cmd) == 1 and _undefined_refs(cmd) == []


def test_a_machine_whose_screen_is_its_own_graphics_card_gets_no_spice_screens(data):
    _keep(data["tmp"], spice=True, spice_screens=4)
    data["gpu"]["primary"] = True
    cmd = _whole(data)
    assert _after(cmd, "-vga")[:1] == ["none"] and not any("max_outputs" in a or "kbqxl" in a for a in cmd)
    assert vm_spice.screen_layout({}, gpu_screen=True) == "gpu"


def test_extra_qxl_cards_count_in_the_start_memory_check(data):
    from backend.services import vm_start_checks

    vm = {"id": "vm1", "ram_gb": 4, "video_adapter": "qxl", "os_family": "windows"}
    assert vm_start_checks._with_screen_memory(vm) is vm  # SPICE off: nothing more
    _keep(data["tmp"], spice=True, spice_screens=4)
    assert vm_spice.screen_memory_gb(vm) == 0.375
    assert vm_start_checks._with_screen_memory(vm)["ram_gb"] == 4.375
    assert vm_spice.screen_memory_gb({**vm, "os_family": "linux"}) == 0.0  # one card, several outputs
    assert vm_spice.screen_memory_gb({"ram_gb": 4}) == 0.0


def test_slots_and_screens_go_with_a_machines_backup_as_values_it_takes(data):
    from backend.services import vm_desktop

    vm_desktop.set_machine("vm1", spice=True, spice_usb=4, spice_screens=2)
    assert vm_desktop.for_backup("vm1") == {"spice": True, "spice_usb": 4, "spice_screens": 2}
    vm_desktop.forget_machine("vm1")
    vm_desktop.from_backup("vm1", {"spice": True, "spice_usb": 3, "spice_screens": 7})
    m = vm_desktop.machine("vm1")
    assert (m["spice"], m["spice_usb"], m["spice_screens"]) == (True, 0, 1)
    vm_desktop.set_machine("vm1", spice_usb=9, spice_screens=0)  # the service keeps only values a machine takes
    assert (vm_desktop.machine("vm1")["spice_usb"], vm_desktop.machine("vm1")["spice_screens"]) == (0, 1)


def test_the_desktop_settings_take_slots_and_screens_from_those_who_manage(client, auth_headers, vm, monkeypatch):
    from backend.api import vm_desktop as api

    audits = []
    monkeypatch.setattr(api.console_shares, "audit", lambda event, **kw: audits.append((event, kw)))
    for bad in ({"spice_usb": 3}, {"spice_usb": 8}, {"spice_screens": 0}, {"spice_screens": 5}):
        assert client.put("/api/vms/vm1/desktop", json=bad, headers=auth_headers).status_code == 422
    r = client.put(
        "/api/vms/vm1/desktop", json={"spice": True, "spice_usb": 2, "spice_screens": 3}, headers=auth_headers
    )
    assert r.status_code == 200
    body = r.json()
    assert (body["spice_usb"], body["spice_screens"], body["screen_layout"]) == (2, 3, "virtio")
    assert ("vm_desktop.spice_options", {"actor": "admin", "vm": "vm1", "usb": 2, "screens": 3}) in audits
    vm["box"]["video_adapter"] = "vga"
    assert client.get("/api/vms/vm1/desktop", headers=auth_headers).json()["screen_layout"] == "one"


def test_the_file_turns_remote_viewers_usb_menu_on_only_for_a_machine_with_slots(client, auth_headers, vm):
    lines = client.post("/api/vms/vm1/spice/file", headers=auth_headers).text.splitlines()
    assert not any(line.startswith(("enable-usbredir", "enable-usb-autoshare")) for line in lines)
    vm["qmp"].chardevs = ["qga0", "kbspice0", "kbusbr0", "kbusbr1"]
    lines = client.post("/api/vms/vm1/spice/file", headers=auth_headers).text.splitlines()
    assert "enable-usbredir=1" in lines and "enable-usb-autoshare=0" in lines  # nothing is handed over by itself
    assert vm_spice.running_usb_slots(vm["qmp"]) == 2
    assert vm_spice.running_usb_slots(lambda c, a=None: {"error": {}}) == 0
