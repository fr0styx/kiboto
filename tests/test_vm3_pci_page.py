"""ADR 0013: the PCI and graphics card page. Names from the PCI ID list, groups in plain words, why a
device can't go to a machine, and the two things Kiboto OS prepares itself on an admin's password:
the IOMMU flags for the next start and a card kept for machines from the start (off by default)."""

import os
import pathlib
import subprocess

import pytest

from backend import runtime
from backend.errors import SaidError
from backend.services import boot_environments, host_door, ssh_admin, vm_pci
from backend.services import vm_passthrough as vp

PCI_IDS = """# a short PCI ID list
10de  NVIDIA Corporation
\t2484  GA104 [GeForce RTX 3070]
\t228b  GA104 High Definition Audio Controller
\t\t1043 87b9  a subsystem line, skipped
8086  Intel Corporation
\t4680  AlderLake-S GT1
\t15f3  Ethernet Controller I225-V
C 03  Display controller
\t00  VGA compatible controller
"""


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _pci(sys_root, slot, cls, group, vendor, device, driver="", boot_vga=False, reset=None):
    real = os.path.join(sys_root, "devices", "pci0000:00", slot)
    for k, v in {"class": cls, "vendor": f"0x{vendor}", "device": f"0x{device}", "driver_override": ""}.items():
        _w(os.path.join(real, k), v + "\n")
    if boot_vga:
        _w(os.path.join(real, "boot_vga"), "1\n")
    if reset is not None:
        _w(os.path.join(real, "reset_method"), reset + "\n")
    link = os.path.join(sys_root, "bus", "pci", "devices", slot)
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(real, link)
    gdir = os.path.join(sys_root, "kernel", "iommu_groups", str(group))
    os.makedirs(os.path.join(gdir, "devices"), exist_ok=True)
    os.symlink(gdir, os.path.join(real, "iommu_group"))
    os.symlink(real, os.path.join(gdir, "devices", slot))
    if driver:
        drv = os.path.join(sys_root, "bus", "pci", "drivers", driver)
        os.makedirs(drv, exist_ok=True)
        os.symlink(drv, os.path.join(real, "driver"))


def _run(cmd, timeout=30):
    out = {"findmnt": "/dev/sda2[/@rootfs]\n" if cmd[1:2] == ["-no"] else "", "ip": "", "zpool": ""}
    return subprocess.CompletedProcess(cmd, 0, out.get(cmd[0], ""), "")


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A machine with an onboard card the NAS shows its screen on, a second card with its sound part
    in one group, and the system disk's controller."""
    sys_root, proc = str(tmp_path / "sys"), str(tmp_path / "proc")
    _w(os.path.join(proc, "cpuinfo"), "vendor_id\t: GenuineIntel\n")
    _w(os.path.join(proc, "cmdline"), "BOOT_IMAGE=/vmlinuz quiet\n")
    _pci(sys_root, "0000:00:02.0", "0x030000", 1, "8086", "4680", driver="i915", boot_vga=True)
    _pci(sys_root, "0000:01:00.0", "0x030000", 12, "10de", "2484", driver="nouveau", reset="bus")
    _pci(sys_root, "0000:01:00.1", "0x040300", 12, "10de", "228b", driver="snd_hda_intel")
    _w(os.path.join(sys_root, "devices", "pci0000:00", "0000:01:00.0", "drm", "renderD128", "dev"), "226:128\n")
    _pci(sys_root, "0000:00:17.0", "0x010601", 3, "8086", "7ae2", driver="ahci")
    sata = os.path.join(sys_root, "devices", "pci0000:00", "0000:00:17.0", "ata1", "block", "sda", "sda2")
    os.makedirs(sata)
    os.makedirs(os.path.join(sys_root, "class", "block"))
    os.symlink(sata, os.path.join(sys_root, "class", "block", "sda2"))
    ids = tmp_path / "pci.ids"
    ids.write_text(PCI_IDS)
    monkeypatch.setattr(vm_pci, "PCI_IDS", (str(ids),))
    etc = tmp_path / "etc"
    monkeypatch.setattr(vm_pci, "IOMMU_CFG", str(etc / "default/grub.d/92-kiboto-iommu.cfg"))
    monkeypatch.setattr(vm_pci, "VFIO_LOAD", str(etc / "modules-load.d/kiboto-vfio.conf"))
    monkeypatch.setattr(vm_pci, "VFIO_EARLY", str(etc / "modprobe.d/kiboto-vfio.conf"))
    monkeypatch.setattr(vm_pci, "VFIO_HOOK", str(etc / "initramfs-tools/hooks/kiboto-vfio"))
    monkeypatch.setattr(vm_pci, "RESERVED", str(etc / "kiboto/vfio-reserved.json"))
    monkeypatch.setattr(vm_pci, "_held_by_machines", lambda: {})
    monkeypatch.setattr(vm_pci, "_apps_use_gpu", lambda: True)
    monkeypatch.setattr(vp, "pool_disk_slots", lambda sys_root=vp.SYS, run=None: set())
    return sys_root, proc, etc


def _dev(page, slot):
    return next(d for g in page["groups"] for d in g["devices"] if d["slot"] == slot)


def test_names_come_from_the_pci_id_list_and_stop_at_the_classes(box):
    found = vm_pci.names({("10de", "2484"), ("8086", "15f3"), ("dead", "beef")})
    assert found["10de"] == "NVIDIA Corporation" and found["10de:2484"] == "GA104 [GeForce RTX 3070]"
    assert found["8086:15f3"] == "Ethernet Controller I225-V" and found["dead:beef"] == ""
    assert vm_pci.names({("10de", "2484")}) is vm_pci.names({("10de", "2484")})  # read once
    assert vm_pci.names({("10de", "2484")}, path="") == {}  # no list (the Companion): no names


def test_kinds_in_words():
    assert vm_pci.kind_of("0x030000") == "graphics" and vm_pci.kind_of("0x040300", "1") == "graphics_audio"
    assert vm_pci.kind_of("0x040300") == "audio" and vm_pci.kind_of("0x048000") == "media"
    assert vm_pci.kind_of("0x0c0330") == "usb" and vm_pci.kind_of("0x010802") == "nvme"
    assert vm_pci.kind_of("0x010601") == "storage" and vm_pci.kind_of("0x0c0500") == "other"
    assert vm_pci.kind_of("0x060400") == "bridge" and vm_pci.kind_of("0x020000") == "network"


def test_the_page_groups_names_refuses_and_warns(box):
    sys_root, proc, _etc = box
    page = vm_pci.page(sys_root, proc, run=_run, managed=True)
    assert page["managed"] and page["iommu"] and page["cpu"] == "intel" and page["names"]
    gpu, sound = _dev(page, "0000:01:00.0"), _dev(page, "0000:01:00.1")
    assert gpu["name"] == "GA104 [GeForce RTX 3070]" and gpu["vendor"] == "NVIDIA Corporation"
    assert gpu["kind"] == "graphics" and sound["kind"] == "graphics_audio"
    assert gpu["state"] == "at_start" and gpu["why"] == "" and not gpu["reserved"]
    assert "apps_use" in gpu["warnings"] and "may_not_reset" in gpu["warnings"]
    group = next(g for g in page["groups"] if g["group"] == "12")
    assert group["together"] is True  # "these go to a machine together"
    console = _dev(page, "0000:00:02.0")
    assert console["why"] == "console_gpu" and console["why_key"] == "srv.vm_pci_console_gpu"
    assert console["state"] == "nas" and console["driver"] == "i915" and console["warnings"] == []
    assert _dev(page, "0000:00:17.0")["why"] == "system_disk"
    # the Companion reads the same page and changes nothing: no device "goes to a machine when it starts"
    assert _dev(vm_pci.page(sys_root, proc, run=_run, managed=False), "0000:01:00.0")["state"] == "nas"


def test_a_card_a_machine_has_and_one_on_vfio(box, monkeypatch):
    sys_root, proc, _etc = box
    monkeypatch.setattr(vm_pci, "_held_by_machines", lambda: {"0000:01:00.0": "gaming"})
    _pci(sys_root, "0000:03:00.0", "0x0c0330", 20, "1912", "0014", driver="vfio-pci")
    page = vm_pci.page(sys_root, proc, run=_run, managed=True)
    assert _dev(page, "0000:01:00.0")["state"] == "in_use" and _dev(page, "0000:01:00.0")["used_by"] == "gaming"
    assert _dev(page, "0000:03:00.0")["state"] == "ready" and _dev(page, "0000:03:00.0")["name"] == ""


def test_the_checklist_says_what_kiboto_can_do_and_what_only_the_firmware_can(box):
    sys_root, proc, _etc = box
    states = {c["id"]: c["state"] for c in vm_pci.checklist(sys_root, proc)}
    assert states == {"firmware": "ok", "flags": "todo", "vfio": "todo", "remap": "check", "above4g": "check"}
    _w(os.path.join(proc, "cmdline"), "quiet intel_iommu=on iommu=pt\n")
    _w(os.path.join(sys_root, "class", "iommu", "dmar0", "intel-iommu", "ecap"), "f02056\n")  # bit 3 off
    states = {c["id"]: c["state"] for c in vm_pci.checklist(sys_root, proc)}
    assert states["flags"] == "ok" and states["remap"] == "firmware"
    _w(os.path.join(sys_root, "class", "iommu", "dmar0", "intel-iommu", "ecap"), "f0205e\n")
    assert vm_pci.interrupt_remapping(sys_root) == "yes"
    os.makedirs(os.path.join(sys_root, "class", "iommu", "ivhd0"))
    assert vm_pci.interrupt_remapping(sys_root) == "yes"  # an AMD IOMMU always has it


def test_iommu_flags_are_fixed_written_for_the_next_start_and_kept_by_boot_copies(box, monkeypatch):
    _sys_root, proc, _etc = box
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(SaidError):  # never off Kiboto OS
        vm_pci.iommu_here(True, run, proc)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    out = vm_pci.iommu_here(True, run, proc)
    assert out == {"on": True, "flags": ["intel_iommu=on", "iommu=pt"], "restart": True}
    text = pathlib.Path(vm_pci.IOMMU_CFG).read_text()
    assert 'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT intel_iommu=on iommu=pt"' in text
    assert "vfio_pci" in pathlib.Path(vm_pci.VFIO_LOAD).read_text()
    assert calls == [["update-grub"]]  # and nothing that restarts the machine
    assert vm_pci.iommu_here(True, run, proc)["restart"] is False and len(calls) == 1  # unchanged: not again
    assert boot_environments.with_iommu_flags("quiet iommu=pt") == "quiet iommu=pt intel_iommu=on"
    _w(os.path.join(proc, "cpuinfo"), "vendor_id\t: AuthenticAMD\n")
    assert vm_pci.iommu_here(True, run, proc)["flags"] == ["iommu=pt"]
    assert vm_pci.iommu_here(False, run, proc)["restart"] is True and not os.path.exists(vm_pci.IOMMU_CFG)
    assert boot_environments.with_iommu_flags("quiet") == "quiet"
    _w(os.path.join(proc, "cpuinfo"), "vendor_id\t: SomethingElse\n")
    with pytest.raises(SaidError):
        vm_pci.iommu_here(True, run, proc)


def test_update_grub_failing_is_said(box, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    bad = lambda cmd, timeout=30: subprocess.CompletedProcess(cmd, 1, "", "no grub here")  # noqa: E731
    with pytest.raises(RuntimeError, match="no grub here"):
        vm_pci.iommu_here(True, bad, box[1])


def test_keeping_a_card_takes_its_group_and_waits_for_its_drivers(box, monkeypatch):
    sys_root, _proc, _etc = box
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        return _run(cmd, timeout)

    out = vm_pci.reserve_here("01:00.0", True, sys_root, run)
    assert out == {"reserved": ["0000:01:00.0", "0000:01:00.1"], "restart": True, "every_kernel": True}
    conf = pathlib.Path(vm_pci.VFIO_EARLY).read_text()
    assert "options vfio-pci ids=10de:228b,10de:2484" in conf
    assert "softdep nouveau pre: vfio-pci" in conf and "softdep snd_hda_intel pre: vfio-pci" in conf
    assert "manual_add_modules vfio vfio_iommu_type1 vfio_pci" in pathlib.Path(vm_pci.VFIO_HOOK).read_text()
    assert ["update-initramfs", "-u", "-k", "all"] in calls  # every kernel, an older one too (AV-22)
    assert vm_pci.reserved_slots() == ["0000:01:00.0", "0000:01:00.1"]
    assert _dev(vm_pci.page(sys_root, box[1], run=_run, managed=True), "0000:01:00.0")["state"] == "reserved"
    with pytest.raises(SaidError):  # the IOMMU can't be turned off while a card is kept
        vm_pci.iommu_here(False, run, box[1])
    assert vm_pci.reserve_here("01:00.1", False, sys_root, run)["reserved"] == []
    assert not os.path.exists(vm_pci.VFIO_EARLY) and not os.path.exists(vm_pci.VFIO_HOOK)
    bad = lambda cmd, timeout=30: subprocess.CompletedProcess(cmd, 1, "", "initramfs broke")  # noqa: E731
    with pytest.raises(RuntimeError, match="initramfs broke"):
        vm_pci.reserve_here("01:00.0", False, sys_root, bad)


def test_keeping_is_refused_for_the_console_card_and_a_twin_of_another_card(box, monkeypatch):
    sys_root, _proc, _etc = box
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    with pytest.raises(SaidError) as e:
        vm_pci.reserve_here("00:02.0", True, sys_root, _run)
    assert e.value.text["msg_key"] == "srv.vm_pci_console_gpu"
    _pci(sys_root, "0000:02:00.0", "0x030000", 14, "10de", "2484", driver="nouveau")  # the same model
    with pytest.raises(SaidError) as e:
        vm_pci.reserve_here("01:00.0", True, sys_root, _run)
    assert e.value.text["msg_key"] == "srv.vmpci_same_model" and e.value.text["params"]["other"] == "0000:02:00.0"
    assert not os.path.exists(vm_pci.VFIO_EARLY)  # nothing written


def test_the_door_checks_the_admins_password_itself(box, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    asked = []
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: asked.append((u, c)) or False)
    with pytest.raises(PermissionError):
        vm_pci.iommu_with_password(True, "u1", "Dummy-Other-77", "")
    with pytest.raises(PermissionError):
        vm_pci.reserve_with_password("01:00.0", True, "u1", "Dummy-Other-77", "123456")
    assert asked == [("u1", ""), ("u1", "123456")] and not os.path.exists(vm_pci.IOMMU_CFG)
    for op in ("vm.iommu_flags", "vm.reserve_pci"):
        assert {"user_id", "password", "code", "on"} <= set(host_door.OPERATIONS[op].args)
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: True)
    monkeypatch.setattr(vm_pci, "iommu_here", lambda on: {"on": on})
    monkeypatch.setattr(vm_pci, "reserve_here", lambda slot, on: {"slot": slot})
    assert vm_pci.iommu_with_password(True, "u1", "x", "") == {"on": True}
    assert vm_pci.set_iommu(True, "u1", "x") == {"on": True}  # no door here: done in this process
    assert vm_pci.set_reserved("01:00.0", True, "u1", "x") == {"slot": "0000:01:00.0"}


def test_apps_on_the_graphics_card_are_asked_of_docker(monkeypatch):
    from backend import docker_client

    answers = {
        "/containers/json": [{"Id": "abc"}],
        "/containers/abc/json": {"HostConfig": {"Devices": [{"PathOnHost": "/dev/dri/renderD128"}]}},
    }
    monkeypatch.setattr(docker_client, "call", lambda method, path, timeout=5: answers[path])
    assert vm_pci._apps_use_gpu() is True
    monkeypatch.setattr(docker_client, "call", lambda method, path, timeout=5: (_ for _ in ()).throw(OSError("no")))
    assert vm_pci._apps_use_gpu() is False


def test_routes_ask_for_the_password_and_only_on_kiboto_os(client, auth_headers, monkeypatch):
    res = client.post("/api/vms/devices/iommu", json={"on": True}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "vmpci_only_os"
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    res = client.post("/api/vms/devices/pci/01:00.0/reserve", json={"on": True}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "vmpci_password_needed"
    assert res.json()["code_needed"] is False
    res = client.post(
        "/api/vms/devices/iommu", json={"on": True, "current_password": "Dummy-Other-77"}, headers=auth_headers
    )
    assert res.status_code == 403 and res.json()["error"] == "reauth_failed"
    from backend.api import elevation_auth

    monkeypatch.setattr(elevation_auth, "check_person", lambda principal, password, code, **_kw: None)
    seen = []
    monkeypatch.setattr(vm_pci, "set_iommu", lambda on, user, password, code: seen.append(on) or {"on": on})
    ok = client.post("/api/vms/devices/iommu", json={"on": True, "current_password": "x"}, headers=auth_headers)
    assert ok.status_code == 200 and seen == [True]

    def refuse(slot, on, user, password, code):
        raise SaidError("Stop keeping cards for machines first.", "vmpci_still_kept")

    monkeypatch.setattr(vm_pci, "set_reserved", refuse)
    res = client.post(
        "/api/vms/devices/pci/01:00.0/reserve", json={"on": True, "current_password": "x"}, headers=auth_headers
    )
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmpci_still_kept"

    def broke(on, user, password, code):
        raise RuntimeError("update-grub failed")

    monkeypatch.setattr(vm_pci, "set_iommu", broke)
    res = client.post("/api/vms/devices/iommu", json={"on": True, "current_password": "x"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmpci_failed"
    page = client.get("/api/vms/devices/pci", headers=auth_headers)
    assert page.status_code == 200 and "checklist" in page.json() and "groups" in page.json()
