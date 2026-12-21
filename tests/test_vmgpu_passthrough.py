"""A graphics card in a machine (vm_gpu, ADR 0013's last part): all functions as one multifunction
device, the card as the primary screen (x-vga, no emulated screen), its own vBIOS read by the root
service (door op vm.read_rom) or uploaded, and the one-click Gaming PC."""

import json
import os
import subprocess
import uuid

import pytest

from backend import runtime
from backend.errors import SaidError
from backend.services import host_door, ssh_admin, vm_gpu, vm_host, vm_presets, vm_qemu, vm_store, vm_unit
from backend.services import vm_passthrough as vp


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _pci(sys_root, slot, cls, group, vendor, device, driver="", boot_vga=False, rom=b""):
    real = os.path.join(sys_root, "devices", "pci0000:00", slot)
    for k, v in {"class": cls, "vendor": f"0x{vendor}", "device": f"0x{device}"}.items():
        _w(os.path.join(real, k), v + "\n")
    _w(os.path.join(real, "power", "control"), "auto\n")
    if boot_vga:
        _w(os.path.join(real, "boot_vga"), "1\n")
    if rom:
        with open(os.path.join(real, "rom"), "wb") as f:
            f.write(rom)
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


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _text(path):
    with open(path) as f:
        return f.read()


def _run(cmd, timeout=30):
    out = {"findmnt": "/dev/sda2[/@rootfs]\n" if cmd[1:2] == ["-no"] else "", "ip": "", "zpool": ""}
    return subprocess.CompletedProcess(cmd, 0, out.get(cmd[0], ""), "")


def make_rom(vendor=0x10DE, device=0x2484, size=64 * 1024, lead=b""):
    b = bytearray(size)
    b[0:2] = b"\x55\xaa"
    b[2] = min(255, size // 512)
    b[0x18:0x1A] = (0x40).to_bytes(2, "little")
    b[0x40:0x44] = b"PCIR"
    b[0x44:0x46] = vendor.to_bytes(2, "little")
    b[0x46:0x48] = device.to_bytes(2, "little")
    return lead + bytes(b)


@pytest.fixture
def box(tmp_path, monkeypatch):
    """The NAS's own screen on the onboard card, a second card with its sound part in one group
    (handed to vfio-pci), a 3D controller, and a machine record that has the second card."""
    sys_root = str(tmp_path / "sys")
    _pci(sys_root, "0000:00:02.0", "0x030000", 1, "8086", "4680", driver="i915", boot_vga=True)
    _pci(sys_root, "0000:01:00.0", "0x030000", 12, "10de", "2484", driver="vfio-pci", rom=make_rom())
    _pci(sys_root, "0000:01:00.1", "0x040300", 12, "10de", "228b", driver="vfio-pci")
    _pci(sys_root, "0000:02:00.0", "0x030200", 13, "10de", "20b0", driver="nvidia")
    os.makedirs(os.path.join(sys_root, "class", "block"))
    monkeypatch.setattr(vm_host, "_PCI_SYSFS_BASES", (os.path.join(sys_root, "bus", "pci", "devices"),))
    vm_id = "vm-" + uuid.uuid4().hex[:8]
    os.makedirs(os.path.dirname(vm_store.vm_file(vm_id, "x")), exist_ok=True)
    vms = tmp_path / "vms.json"
    vms.write_text(json.dumps([{"id": vm_id, "pci_passthrough": [{"slot": "01:00.0", "name": "GPU"}]}]))
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(vms))
    monkeypatch.setattr(vm_unit, "main_pid", lambda vm_id, tpm=False, run=None: 0)
    return {"sys": sys_root, "vm": vm_id, "tmp": tmp_path}


# --- the record ------------------------------------------------------------------------------------
def test_choices_are_kept_only_when_on_and_one_card_is_primary():
    out = vm_host._sanitize_pci_list(
        [
            {"slot": "01:00.0", "all_functions": True, "primary": True, "rom": True, "x": 1},
            {"slot": "02:00.0", "primary": True, "all_functions": "yes"},
            {"slot": "03:00.0", "name": "NIC"},
        ]
    )
    assert out == [
        {"slot": "01:00.0", "name": "", "all_functions": True, "primary": True, "rom": True},
        {"slot": "02:00.0", "name": ""},  # a second primary and a non-boolean choice are dropped
        {"slot": "03:00.0", "name": "NIC"},  # machines made before keep exactly their record
    ]


def test_functions_of_a_card_and_the_slots_handed_over(box):
    assert vm_host.pci_functions("01:00.0") == ["01:00.0", "01:00.1"]
    assert vm_host.pci_functions("0000:02:00.0") == ["02:00.0"]
    assert vm_host.pci_functions("09:00.0") == ["09:00.0"]  # not in sysfs: the slot alone
    assert vm_host.pci_functions("bad") == []
    entries = [{"slot": "01:00.1"}, {"slot": "01:00.0", "all_functions": True}, {"slot": "02:00.0"}]
    assert vm_host.pci_slots(entries) == ["01:00.1", "01:00.0", "02:00.0"]


def test_marks_come_only_from_the_machines_record():
    sent = vm_host._sanitize_pci_list([{"slot": "01:00.0", "rom": True}, {"slot": "02:00.0"}])
    assert vm_gpu.kept_marks(sent, []) == [{"slot": "01:00.0", "name": ""}, {"slot": "02:00.0", "name": ""}]
    sent = vm_host._sanitize_pci_list([{"slot": "01:00.0"}, {"slot": "02:00.0", "rom": True}])
    kept = vm_gpu.kept_marks(sent, [{"slot": "01:00.0", "rom": True}])
    assert kept == [{"slot": "01:00.0", "name": "", "rom": True}, {"slot": "02:00.0", "name": ""}]
    marked = vm_gpu.with_rom([{"slot": "01:00.0"}, {"slot": "02:00.0"}], "0000:02:00.0", True)
    assert marked[1]["rom"] is True and "rom" not in marked[0]
    assert "rom" not in vm_gpu.with_rom(marked, "02:00.0", False)[1]


# --- QEMU's arguments ------------------------------------------------------------------------------
def test_a_plain_entry_starts_as_before(box):
    vm = {"id": box["vm"], "machine": "q35", "pci_passthrough": [{"slot": "01:00.0"}, {"slot": "01:00.1"}]}
    assert vm_gpu.device_args(box["vm"], vm, box["sys"]) == [
        "-device",
        "vfio-pci,host=01:00.0,id=vfio_pass_0",
        "-device",
        "vfio-pci,host=01:00.1,id=vfio_pass_1",
    ]
    assert vm_gpu.primary_card(vm, box["sys"]) is False


def test_all_functions_primary_and_rom_on_q35(box):
    rom = vm_store.vm_file(box["vm"], vm_host.rom_name("01:00.0"))
    _w(rom, "x")
    vm = {
        "id": box["vm"],
        "machine": "q35",
        "pci_passthrough": [
            {"slot": "01:00.1"},  # its sound part, listed too: handed over once, with the card
            {"slot": "01:00.0", "all_functions": True, "primary": True, "rom": True},
        ],
    }
    args = vm_gpu.device_args(box["vm"], vm, box["sys"])
    assert args == [
        "-device",
        "pcie-root-port,id=kbgpu1,chassis=41,slot=41,bus=pcie.0",
        "-device",
        f"vfio-pci,host=01:00.0,id=vfio_pass_1,bus=kbgpu1,addr=0x0.0,multifunction=on,romfile={rom},x-vga=on",
        "-device",
        "vfio-pci,host=01:00.1,id=vfio_pass_1_1,bus=kbgpu1,addr=0x0.1",
    ]
    assert vm_gpu.primary_card(vm, box["sys"]) is True
    assert rom in vm_unit.named_paths(["qemu", *args])  # the machine's folder is bound into its unit


def test_i440fx_slot_and_a_3d_controller_gets_no_x_vga(box):
    vm = {"id": box["vm"], "machine": "pc", "pci_passthrough": [{"slot": "02:00.0", "primary": True, "rom": True}]}
    # no file yet: no romfile (the start problem says so); a 3D controller has no VGA ranges
    assert vm_gpu.device_args(box["vm"], vm, box["sys"]) == [
        "-device",
        "vfio-pci,host=02:00.0,id=vfio_pass_0,bus=pci.0,addr=0x18.0",
    ]
    assert vm_gpu.primary_card(vm, box["sys"]) is True
    nic = {"pci_passthrough": [{"slot": "05:00.0", "primary": True}]}
    assert vm_gpu.primary_card(nic, box["sys"]) is False  # not a display card: the emulated screen stays


def test_the_start_hands_over_every_function_and_wants_the_rom_file(box, tmp_path, monkeypatch):
    monkeypatch.setattr(vm_host, "_ensure_vfio_dev", lambda: True)
    vm = {"id": box["vm"], "pci_passthrough": [{"slot": "01:00.0", "all_functions": True, "rom": True}]}
    assert "vBIOS file of 01:00.0 is missing" in vm_host._pci_passthrough_problem(vm)
    _w(vm_store.vm_file(box["vm"], vm_host.rom_name("01:00.0")), "x")
    assert vm_host._pci_passthrough_problem(vm) is None
    os.remove(os.path.join(box["sys"], "devices", "pci0000:00", "0000:01:00.1", "driver"))
    assert "01:00.1 is on no driver" in vm_host._pci_passthrough_problem(vm)
    from backend import door

    asked = {}
    monkeypatch.setattr(door, "via", lambda op, here, **kw: asked.update(kw) or {})
    vp.grant(vm, usb=[])
    assert asked["pci"] == ["01:00.0", "01:00.1"]


def test_qemu_command_uses_the_card_choices(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(vm_gpu, "device_args", lambda vm_id, vm: calls.append(vm_id) or ["-device", "card"])
    monkeypatch.setattr(vm_gpu, "primary_card", lambda vm: True)
    monkeypatch.setattr(vm_qemu.vm_usb, "qemu_args", lambda vm_id, vm, **_kw: [])
    monkeypatch.setattr(vm_qemu, "_append_qemu_uefi_and_boot_disks", lambda c, *a: None)
    vm = {"id": "vm-x", "name": "Gamer", "pci_passthrough": [], "video_adapter": "vga"}
    paths = {k: str(tmp_path / k) for k in ("sock_path", "qmp_path", "qga_path")}
    c = vm_qemu._build_qemu_cmd(
        qemu_bin="qemu", vm_id="vm-x", vm_dir=str(tmp_path), target_vm=vm, ram_mb=1024, has_kvm=False,
        disk_path="", vnc_display=1, use_bridge=False, bridge_name="nat", bridge_helper="", tap="",
        mac="52:54:00:00:00:01", **paths,
    )  # fmt: skip
    line = " ".join(c)
    assert "-vga none" in line and "-device card" in line and calls == ["vm-x"]


# --- the vBIOS file --------------------------------------------------------------------------------
def test_a_good_rom_and_every_way_one_is_refused():
    assert vm_gpu.check_rom(make_rom(), "10de") == {"size": 65536, "vendor_id": "10de", "device_id": "2484"}
    assert vm_gpu.check_rom(make_rom(vendor=0x1002), "")["vendor_id"] == "1002"  # no card to compare with

    def key(data, vendor=""):
        with pytest.raises(SaidError) as e:
            vm_gpu.check_rom(data, vendor)
        return e.value.text["msg_key"]

    assert key(make_rom(size=8 * 1024)) == "srv.vmgpu_rom_size"
    assert key(make_rom(size=5 * 1024 * 1024)) == "srv.vmgpu_rom_size"
    assert key(b"\x00" * 65536) == "srv.vmgpu_rom_signature"
    assert key(make_rom(lead=b"NVGI" + b"\x00" * 1532)) == "srv.vmgpu_rom_header"
    no_pcir = bytearray(make_rom())
    no_pcir[0x40:0x44] = b"XXXX"
    assert key(bytes(no_pcir)) == "srv.vmgpu_rom_signature"
    short = bytearray(make_rom(size=32 * 1024))
    short[2] = 200  # says 100 KB in a 32 KB file
    assert key(bytes(short)) == "srv.vmgpu_rom_short"
    assert key(make_rom(vendor=0x1002), "0x10de") == "srv.vmgpu_rom_vendor"


def test_the_file_is_kept_in_the_machines_folder_never_through_a_link(box, tmp_path):
    path = vm_gpu.store_rom(box["vm"], "01:00.0", b"one")
    assert path.endswith("/rom-01-00.0.rom") and _bytes(path) == b"one"
    assert oct(os.stat(path).st_mode & 0o777) == "0o640"  # QEMU reads it through Kiboto's group; others nothing
    outside = tmp_path / "outside"
    outside.write_text("keep")
    os.remove(path)
    os.symlink(outside, path)  # a link put where the file goes is replaced, not followed
    vm_gpu.store_rom(box["vm"], "01:00.0", b"two")
    assert outside.read_text() == "keep" and not os.path.islink(path) and _bytes(path) == b"two"
    assert vm_gpu.drop_rom(box["vm"], "01:00.0") is True and vm_gpu.drop_rom(box["vm"], "01:00.0") is False
    real = os.path.dirname(path)
    os.rename(real, real + ".real")
    os.symlink(real + ".real", real)  # the machine's folder itself a link: refused
    try:
        with pytest.raises(OSError):
            vm_gpu.store_rom(box["vm"], "01:00.0", b"three")
    finally:
        os.remove(real)
        os.rename(real + ".real", real)


def test_root_reads_the_rom_of_the_machines_card(box, monkeypatch):
    writes = []
    real_write = vm_gpu._write
    monkeypatch.setattr(
        vm_gpu,
        "_write",
        lambda p, t: writes.append((p.rsplit("/", 2)[-2:], t)) or (real_write(p, t) if p.endswith("control") else None),
    )
    done = vm_gpu.read_rom_here(box["vm"], "01:00.0", box["sys"], _run)
    assert done == {"size": 65536, "vendor_id": "10de", "device_id": "2484", "slot": "0000:01:00.0"}
    kept = vm_store.vm_file(box["vm"], "rom-01-00.0.rom")
    assert _bytes(kept) == make_rom()
    # woken, enabled, read, disabled, put back to sleep
    assert [t for _, t in writes] == ["on", "1", "0", "auto"]
    assert _text(os.path.join(box["sys"], "bus", "pci", "devices", "0000:01:00.0", "power", "control")) == "auto"


def test_root_refuses_what_it_may_not_read(box, monkeypatch):
    def key(slot, vm_id=None):
        with pytest.raises(SaidError) as e:
            vm_gpu.read_rom_here(vm_id or box["vm"], slot, box["sys"], _run)
        return e.value.text["msg_key"]

    with pytest.raises(SaidError):
        vm_gpu.read_rom_here(box["vm"], "01:00.0,romfile=/etc/shadow", box["sys"], _run)
    assert key("00:02.0") == "srv.vmgpu_not_its_card"
    assert key("01:00.0", vm_id="vm-other") == "srv.vmgpu_not_its_card"
    vms = [{"id": box["vm"], "pci_passthrough": [{"slot": s} for s in ("01:00.0", "01:00.1", "00:02.0", "02:00.0")]}]
    with open(vm_store.VMS_CONFIG_FILE, "w") as f:
        json.dump(vms, f)
    assert key("01:00.1") == "srv.vmgpu_not_graphics"
    assert key("00:02.0") == "srv.vm_pci_console_gpu"  # the PCI page's own refusal
    assert key("02:00.0") == "srv.vmgpu_rom_not_vfio"
    monkeypatch.setattr(vm_unit, "main_pid", lambda vm_id, tpm=False, run=None: 4242)
    assert key("01:00.0") == "srv.vmgpu_rom_running"
    assert not os.path.exists(vm_store.vm_file(box["vm"], "rom-01-00.0.rom"))


def test_a_card_that_gives_no_rom(box, monkeypatch):
    base = os.path.join(box["sys"], "bus", "pci", "devices", "0000:01:00.0")
    with pytest.raises(SaidError) as e:
        monkeypatch.setattr(vm_gpu, "_write", lambda p, t: (_ for _ in ()).throw(OSError(5, "Input/output error")))
        vm_gpu._sysfs_rom(base)
    assert e.value.text["msg_key"] == "srv.vmgpu_rom_unreadable"
    os.remove(os.path.join(base, "rom"))
    with pytest.raises(SaidError) as e:
        vm_gpu._sysfs_rom(base)
    assert e.value.text["msg_key"] == "srv.vmgpu_rom_none"


def test_the_root_side_checks_the_admins_password_and_kiboto_os(box, monkeypatch):
    with pytest.raises(SaidError) as e:
        vm_gpu.read_rom(box["vm"], "01:00.0", "u1", "x")
    assert e.value.text["msg_key"] == "srv.vmgpu_rom_only_os"
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: False)
    with pytest.raises(PermissionError):
        vm_gpu.read_rom_with_password(box["vm"], "01:00.0", "u1", "Dummy-Other-77", "")
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: True)
    monkeypatch.setattr(vm_gpu, "read_rom_here", lambda vm_id, slot: {"slot": slot, "vm": vm_id})
    assert vm_gpu.read_rom(box["vm"], "01:00.0", "u1", "x") == {"slot": "0000:01:00.0", "vm": box["vm"]}
    op = host_door.OPERATIONS["vm.read_rom"]
    assert set(op.args) == {"vm_id", "slot", "user_id", "password", "code"}
    assert op.run(vm_id=box["vm"], slot="01:00.0", user_id="u1", password="x", code="") == {
        "slot": "01:00.0",
        "vm": box["vm"],
    }


def test_root_hands_the_file_to_the_web_user(monkeypatch):
    import pwd

    monkeypatch.setattr(vm_gpu.os, "geteuid", lambda: 1000)
    assert vm_gpu._web_owner() is None
    monkeypatch.setattr(vm_gpu.os, "geteuid", lambda: 0)
    monkeypatch.setattr(pwd, "getpwnam", lambda name: type("P", (), {"pw_uid": 999, "pw_gid": 998})())
    assert vm_gpu._web_owner() == (999, 998)
    monkeypatch.setattr(pwd, "getpwnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    assert vm_gpu._web_owner() is None


# --- the one-click Gaming PC -----------------------------------------------------------------------
def test_the_gaming_preset():
    isos = [{"name": "Win11_24H2_English_x64.iso", "path": "/isos/Win11_24H2_English_x64.iso", "mtime": 1}]
    sent = {"pci_passthrough"}
    out = vm_presets.apply("gaming", {"pci_passthrough": [{"slot": "01:00.0", "name": "GPU"}]}, sent, isos, [])
    assert out["preset"] == "gaming" and out["os_family"] == "windows" and out["windows_speed"] is True
    assert out["firmware"] == "uefi" and out["machine"] == "q35" and out["tpm_enabled"] is True
    assert (out["vcpus"], out["ram_gb"], out["disk_size_gb"]) == (4, 8.0, 128)
    assert out["pci_passthrough"] == [{"slot": "01:00.0", "name": "GPU", "all_functions": True}]
    assert out["iso_path"] == isos[0]["path"]
    off = vm_presets.apply("gaming", {"windows_speed": False}, {"windows_speed"}, isos, [])
    assert off["windows_speed"] is False  # a setting the person sent is kept
    plain = vm_presets.apply("windows11", {}, set(), isos, [])
    assert "windows_speed" not in plain and "pci_passthrough" not in plain


def test_the_gaming_card_is_one_the_pci_page_allows(box, monkeypatch):
    def key(entries):
        with pytest.raises(SaidError) as e:
            vm_gpu.check_gaming(entries, box["sys"], _run)
        return e.value.text["msg_key"]

    assert key([]) == "srv.vmgpu_need_card"
    assert key([{"slot": "01:00.1"}]) == "srv.vmgpu_need_card"
    assert key([{"slot": "01:00.0"}, {"slot": "02:00.0"}]) == "srv.vmgpu_need_card"
    assert key([{"slot": "00:02.0"}]) == "srv.vm_pci_console_gpu"
    vm_gpu.check_gaming([{"slot": "01:00.0"}], box["sys"], _run)


# --- the routes ------------------------------------------------------------------------------------
@pytest.fixture
def gpu_vm(client, auth_headers, monkeypatch):
    # the card at 01:00.0 is the test's own NVIDIA card, never whatever sits at that slot on this machine
    monkeypatch.setattr(vm_gpu, "card_vendor", lambda slot, sys_root=vm_gpu.SYS: "10de")
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    req = {
        "name": "game-" + uuid.uuid4().hex[:6],
        "os_family": "windows",
        "vcpus": 2,
        "ram_gb": 1.0,
        "disk_size_gb": 10,
        "pci_passthrough": [{"slot": "0000:01:00.0", "name": "GPU", "rom": True, "primary": True}],
        "override_limits": True,
    }
    res = client.post("/api/vms", json=req, headers=auth_headers)
    assert res.status_code == 200, res.text
    vm = res.json()
    assert vm["pci_passthrough"] == [{"slot": "01:00.0", "name": "GPU", "primary": True}]  # no mark sent in
    yield vm
    client.delete(f"/api/vms/{vm['id']}", headers=auth_headers)


def _stored(vm_id):
    return next(v for v in vm_qemu._load_vms() if v["id"] == vm_id)["pci_passthrough"]


def _logged(kind):
    from backend.users_db import query_security_audit_logs

    return [r for r in query_security_audit_logs(limit=50) if r["event_type"] == f"vm.gpu_rom.{kind}"]


def test_upload_check_and_remove_a_rom(client, auth_headers, gpu_vm):
    url = f"/api/vms/{gpu_vm['id']}/pci/01:00.0/rom"
    octet = {**auth_headers, "Content-Type": "application/octet-stream"}
    res = client.post(url, content=make_rom(), headers=octet)
    assert res.status_code == 200, res.text
    assert res.json()["rom"] is True and res.json()["vendor_id"] == "10de"
    assert _stored(gpu_vm["id"])[0]["rom"] is True
    assert _bytes(vm_store.vm_file(gpu_vm["id"], "rom-01-00.0.rom")) == make_rom()
    assert any(r["details"].get("vm_id") == gpu_vm["id"] for r in _logged("uploaded"))
    bad = client.post(url, content=b"\x00" * 65536, headers=octet)
    assert bad.status_code == 409 and bad.json()["text"]["msg_key"] == "srv.vmgpu_rom_signature"
    big = client.post(url, content=b"\x55\xaa" + b"\x00" * vm_gpu.ROM_MAX, headers=octet)
    assert big.status_code == 413 and big.json()["text"]["msg_key"] == "srv.vmgpu_rom_size"
    other = client.post(f"/api/vms/{gpu_vm['id']}/pci/02:00.0/rom", content=make_rom(), headers=octet)
    assert other.status_code == 404 and other.json()["error"] == "vmgpu_not_its_card"
    # a save of the settings keeps the mark the file set, whatever the page sends
    res = client.put(f"/api/vms/{gpu_vm['id']}", json={"pci_passthrough": [{"slot": "01:00.0"}]}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert _stored(gpu_vm["id"]) == [{"slot": "01:00.0", "name": "", "rom": True}]
    res = client.delete(url, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"slot": "0000:01:00.0", "rom": False}
    assert _stored(gpu_vm["id"]) == [{"slot": "01:00.0", "name": ""}]
    assert not os.path.exists(vm_store.vm_file(gpu_vm["id"], "rom-01-00.0.rom")) and _logged("removed")


def test_reading_the_rom_asks_for_the_password_and_the_machine_off(client, auth_headers, gpu_vm, monkeypatch):
    url = f"/api/vms/{gpu_vm['id']}/pci/01:00.0/rom/read"
    res = client.post(url, json={}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "vmpci_only_os"
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    res = client.post(url, json={}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "vmpci_password_needed"
    from backend.api import elevation_auth

    monkeypatch.setattr(elevation_auth, "check_person", lambda principal, password, code, **_kw: None)
    monkeypatch.setattr(ssh_admin, "_reauth", lambda u, p, c: True)

    def refuse(vm_id, slot):
        raise SaidError("The NAS still uses this card.", "vmgpu_rom_not_vfio", slot=slot)

    monkeypatch.setattr(vm_gpu, "read_rom_here", refuse)
    res = client.post(url, json={"current_password": "x"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmgpu_rom_not_vfio"
    assert any(r["status"] == "failure" and r["details"].get("vm_id") == gpu_vm["id"] for r in _logged("read"))
    monkeypatch.setattr(vm_gpu, "read_rom_here", lambda vm_id, slot: {"size": 65536, "slot": slot})
    res = client.post(url, json={"current_password": "x"}, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"size": 65536, "slot": "0000:01:00.0", "rom": True}
    assert _stored(gpu_vm["id"])[0]["rom"] is True
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{**gpu_vm, "state": "running"}])
    res = client.post(url, json={"current_password": "x"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "vmgpu_rom_running"


def test_gaming_pc_route(client, auth_headers, monkeypatch):
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    win = [{"name": "Win11_24H2_English_x64.iso", "path": "/isos/Win11_24H2_English_x64.iso", "mtime": 1}]
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: win)
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda *a, **k: [])
    req = {"name": "Gaming PC " + uuid.uuid4().hex[:4], "os_family": "windows", "vcpus": 2, "ram_gb": 1.0}
    req |= {"disk_size_gb": 10, "preset": "gaming", "override_limits": True}
    res = client.post("/api/vms", json={**req, "pci_passthrough": []}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmgpu_need_card"
    monkeypatch.setattr(vm_gpu, "is_display", lambda slot, sys_root="/sys": True)
    monkeypatch.setattr(vp, "check_pci", lambda slot, sys_root="/sys", run=None: "console_gpu")
    res = client.post("/api/vms", json={**req, "pci_passthrough": [{"slot": "00:02.0"}]}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vm_pci_console_gpu"
    monkeypatch.setattr(vp, "check_pci", lambda slot, sys_root="/sys", run=None: "")
    res = client.post("/api/vms", json={**req, "pci_passthrough": [{"slot": "01:00.0"}]}, headers=auth_headers)
    assert res.status_code == 200, res.text
    vm = res.json()
    try:
        assert vm["pci_passthrough"] == [{"slot": "01:00.0", "name": "", "all_functions": True}]
        stored = next(v for v in vm_qemu._load_vms() if v["id"] == vm["id"])
        assert stored["preset"] == "gaming" and stored.get("windows_speed") is True
    finally:
        client.delete(f"/api/vms/{vm['id']}", headers=auth_headers)
