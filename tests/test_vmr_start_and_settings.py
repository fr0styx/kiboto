"""VMs rebuild: what a start checks and says (a device another machine holds, no TPM for Windows 11),
the command-line pieces (SATA and NVMe disks, Secure Boot on or off, memory from a live snapshot, the
clipboard channel), the settings the page edits, and the one-click presets."""

import os

import pytest

from backend.services import vm_catalog, vm_devices, vm_host, vm_presets, vm_qemu, vm_store
from tests.vmr_helpers import installer, rec


def _roomy(monkeypatch):
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda vms, total, rss_of=None: None)


# ---- devices ----


def test_a_device_held_by_another_running_machine_is_named():
    stick = {"vendor_id": "10c4", "product_id": "ea60", "description": "Sonoff Zigbee"}
    ha = {"id": "a", "name": "ha", "state": "running", "usb_passthrough": [stick]}
    other = {"id": "b", "name": "lab", "state": "stopped", "usb_passthrough": [dict(stick)]}
    found = vm_devices.conflict(other, [ha, other], lambda vm_id: True)
    assert found["text_key"] == "srv.vmx_device_held" and found["params"] == {"device": "Sonoff Zigbee", "vm": "ha"}
    assert vm_devices.conflict(other, [ha, other], lambda vm_id: False) is None  # its process is gone
    gpu = {"id": "c", "state": "running", "name": "g", "pci_passthrough": [{"slot": "0000:01:00.0"}]}
    assert vm_devices.conflict({"id": "d", "pci_passthrough": [{"slot": "01:00.0"}]}, [gpu], lambda i: True)


def test_start_refused_when_a_device_is_held(client, auth_headers, monkeypatch):
    _roomy(monkeypatch)
    stick = {"vendor_id": "0451", "product_id": "16a8"}
    vm_qemu._save_vms(
        [
            rec("vm-ha", "ha", state="running", usb_passthrough=[stick]),
            rec("vm-two", "two", usb_passthrough=[stick]),
        ]
    )
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: vm_id == "vm-ha")
    res = client.post("/api/vms/vm-two/action", json={"action": "start"}, headers=auth_headers)
    assert res.status_code == 409
    body = res.json()
    assert body["error"] == "vm_device_in_use" and body["text"]["msg_key"] == "srv.vmx_device_held"
    assert body["text_key"] == "srv.vmx_device_held" and body["params"]["vm"] == "ha"  # what the page reads


def test_usb_picker_flags_radios():
    devices = [
        {"vendor_id": "1d6b", "product_id": "0002", "is_root_hub": True, "description": "hub"},
        {"vendor_id": "10c4", "product_id": "ea60", "product": "Sonoff Zigbee 3.0 USB Dongle Plus", "description": "S"},
        {"vendor_id": "0658", "product_id": "0200", "product": "", "description": "Z"},
        {"vendor_id": "1a86", "product_id": "7523", "product": "USB Serial", "description": "C"},
        {"vendor_id": "046d", "product_id": "c52b", "product": "Receiver", "description": "Mouse"},
        {"vendor_id": "0781", "product_id": "5583", "nas_use": "storage", "description": "Disk"},
    ]
    out = vm_devices.picker(devices)
    assert [d["radio"] for d in out[:2]] == ["zigbee", "zwave"] or [d["radio"] for d in out[:2]] == ["zwave", "zigbee"]
    assert out[2]["maybe_radio"] is True and out[-1]["description"] == "Mouse"
    assert not any(d.get("is_root_hub") or d.get("nas_use") == "storage" for d in out)


# ---- start warnings ----


def test_windows_without_swtpm_starts_with_a_warning(client, auth_headers, monkeypatch):
    _roomy(monkeypatch)
    monkeypatch.setattr(vm_host, "_swtpm_binary", lambda: None)
    vm_qemu._save_vms([rec("vm-w11", "w11", tpm_enabled=True, iso_path=installer(client, auth_headers))])
    res = client.post("/api/vms/vm-w11/action", json={"action": "start"}, headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["warnings"][0]["text_key"] == "srv.vmx_tpm_missing"
    detail = client.get("/api/vms/vm-w11", headers=auth_headers).json()
    assert detail["boot"]["tpm"] == "missing"
    client.post("/api/vms/vm-w11/action", json={"action": "force_off"}, headers=auth_headers)


def test_stop_clears_the_address(client, auth_headers, monkeypatch):
    _roomy(monkeypatch)
    vm_qemu._save_vms([rec("vm-ip", "ip", ip_address="10.0.0.9", iso_path=installer(client, auth_headers))])
    assert client.post("/api/vms/vm-ip/action", json={"action": "start"}, headers=auth_headers).status_code == 200
    client.post("/api/vms/vm-ip/action", json={"action": "force_off"}, headers=auth_headers)
    detail = client.get("/api/vms/vm-ip", headers=auth_headers).json()
    assert detail["ip"] is None and detail["ip_address"] == "" and detail["connection_summary"]["ssh_command"] == ""
    assert "vnc_uri" not in detail["connection_summary"]


# ---- command line ----


def test_sata_and_nvme_disks_are_attached_as_devices():
    """-drive if=sata and if=nvme do not exist: such machines did not start."""
    assert vm_qemu.drive_args("/d.qcow2", "sata", "qcow2", "drive0") == [
        "-drive",
        "file=/d.qcow2,if=none,format=qcow2,id=drive0",
        "-device",
        "ide-hd,drive=drive0",
    ]
    nvme = vm_qemu.drive_args("/d.qcow2", "nvme", "qcow2", "drive0")
    assert nvme[1] == "file=/d.qcow2,if=none,format=qcow2,id=drive0" and nvme[3].startswith(
        "nvme,drive=drive0,serial=kb"
    )
    assert vm_qemu.drive_args("/d.raw", "virtio", "raw", "sdisk0") == [
        "-drive",
        "file=/d.raw,if=virtio,format=raw,id=sdisk0",
    ]


def test_a_linked_clone_names_its_base(tmp_path, monkeypatch):
    """On Kiboto OS only the folders the command names reach the machine's unit."""
    from tests.test_rv4_vms import qcow2

    disk, base = tmp_path / "disk.qcow2", tmp_path / "base.qcow2"
    base.write_text("")
    qcow2(disk, str(base))  # the clone's own header names its base (AV-2)
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: p)
    c: list[str] = []
    vm_qemu._append_qemu_uefi_and_boot_disks(c, "vm-l", str(tmp_path), {"disk_base": str(base)}, str(disk))
    assert f"backing.file.filename={base}" in c[1]
    from backend.services import vm_unit

    assert str(base) in vm_unit.named_paths(["qemu", *c])


def test_secure_boot_switch_on_the_command_line():
    on = vm_qemu._machine_args({"machine": "q35", "firmware": "uefi", "secure_boot": True})
    off = vm_qemu._machine_args({"machine": "q35", "firmware": "uefi", "secure_boot": False})
    assert "driver=cfi.pflash01,property=secure,value=on" in on
    assert off == ["-machine", "q35,smm=on"]


def test_firmware_for_secure_boot_on_and_off(monkeypatch):
    have = {
        "/usr/share/OVMF/OVMF_CODE_4M.ms.fd",
        "/usr/share/OVMF/OVMF_VARS_4M.ms.fd",
        "/usr/share/OVMF/OVMF_CODE_4M.fd",
        "/usr/share/OVMF/OVMF_VARS_4M.fd",
    }
    monkeypatch.setattr(vm_host.os.path, "exists", lambda p: p in have)
    assert vm_host.ovmf_for(True) == ("/usr/share/OVMF/OVMF_CODE_4M.ms.fd", "/usr/share/OVMF/OVMF_VARS_4M.ms.fd")
    assert vm_host.ovmf_for(False) == ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd")


def test_live_snapshot_memory_and_clipboard_channel_at_start():
    args = vm_qemu._extra_channels({"loadvm_next_start": "snap-1", "clipboard_channel": True})
    assert args[-2:] == ["-loadvm", "snap-1"] and "qemu-vdagent,id=vdagent0,name=vdagent,clipboard=on" in args
    assert vm_qemu._extra_channels({"loadvm_next_start": "-bad"}) == []
    assert vm_qemu._extra_channels({}) == []


# ---- settings ----


def test_settings_the_page_edits(client, auth_headers, monkeypatch, tmp_path):
    _roomy(monkeypatch)
    vm_qemu._save_vms([rec("vm-set", "set", firmware="seabios", machine="pc")])
    vars_path = vm_store.vm_file("vm-set", "OVMF_VARS.qcow2")
    os.makedirs(os.path.dirname(vars_path), exist_ok=True)
    open(vars_path, "w").close()
    res = client.patch(
        "/api/vms/vm-set",
        json={
            "firmware": "uefi",
            "bridge": "nat",
            "autostart": True,
            "autostart_order": 3,
            "autostart_delay_s": 20,
            "disk_bus": "sata",
        },
        headers=auth_headers,
    ).json()
    assert res["machine"] == "q35" and res["bridge"] == "nat" and res["disk_bus"] == "sata"  # UEFI moves to q35
    assert res["autostart"] == {"on": True, "order": 3, "delay_s": 20}
    res = client.patch("/api/vms/vm-set", json={"secure_boot": True}, headers=auth_headers).json()
    assert res["boot"]["secure_boot"] is True
    assert not os.path.exists(vars_path)  # moved aside: the next start makes them from the matching template
    assert any(n.startswith("OVMF_VARS.qcow2.before-") for n in os.listdir(os.path.dirname(vars_path)))
    bad = client.patch("/api/vms/vm-set", json={"bridge": "no spaces"}, headers=auth_headers)
    assert bad.status_code == 422


def test_secure_boot_needs_uefi_and_a_stopped_machine(client, auth_headers, monkeypatch):
    vm_qemu._save_vms([rec("vm-sb", "sb", firmware="seabios")])
    assert client.patch("/api/vms/vm-sb", json={"secure_boot": True}, headers=auth_headers).status_code == 400


def test_new_machines_join_the_private_network_unless_their_catalog_entry_needs_home(client, auth_headers, monkeypatch):
    """Owner's answer (8 Dec): a new machine is on the private network (it reaches the internet,
    nothing at home reaches it); a catalog entry that needs the home network (Home Assistant OS)
    joins the home bridge when there is one."""
    _roomy(monkeypatch)
    from backend.services import vm_net

    monkeypatch.setattr(vm_net, "networks", lambda: [{"id": "nat", "kind": "nat"}, {"id": "br1", "kind": "home"}])
    made = client.post("/api/vms", json={"name": "plain one", "ram_gb": 1}, headers=auth_headers).json()
    assert made["bridge"] == "nat" and made["network"]["mode"] == "nat"
    made = client.post("/api/vms", json={"name": "hub", "ram_gb": 1, "catalog_id": "haos"}, headers=auth_headers).json()
    assert made["bridge"] == "br1" and made["network"]["mode"] == "bridge"
    chosen = client.post("/api/vms", json={"name": "asked", "ram_gb": 1, "bridge": "br1"}, headers=auth_headers).json()
    assert chosen["bridge"] == "br1"  # a network the person chose is kept
    monkeypatch.setattr(vm_net, "networks", lambda: [{"id": "nat", "kind": "nat"}])
    made = client.post(
        "/api/vms", json={"name": "hub two", "ram_gb": 1, "catalog_id": "haos"}, headers=auth_headers
    ).json()
    assert made["bridge"] == "nat" and made["network"]["note_key"] == "srv.vmx_net_private"


# ---- presets ----


def test_windows11_preset(monkeypatch):
    isos = [
        {"name": "Win11_25H2_English_x64.iso", "path": "/isos/Win11_25H2_English_x64.iso", "mtime": 2},
        {"name": "virtio-win-0.1.262.iso", "path": "/isos/virtio-win-0.1.262.iso", "mtime": 1},
    ]
    out = vm_presets.apply("windows11", {"vcpus": 1, "ram_gb": 2, "disk_size_gb": 32}, set(), isos, [])
    assert out["firmware"] == "uefi" and out["machine"] == "q35" and out["secure_boot"] is True and out["tpm_enabled"]
    assert out["disk_bus"] == "sata" and out["iso_path"].endswith("Win11_25H2_English_x64.iso")
    assert (
        out["driver_iso_path"].endswith("virtio-win-0.1.262.iso") and out["ram_gb"] == 4 and out["disk_size_gb"] == 64
    )
    chosen = vm_presets.apply("windows11", {"disk_bus": "virtio", "ram_gb": 8}, {"disk_bus", "ram_gb"}, isos, [])
    assert chosen["disk_bus"] == "virtio" and chosen["ram_gb"] == 8
    with pytest.raises(vm_presets.PresetError) as e:
        vm_presets.apply("windows11", {}, set(), [], [])
    assert e.value.text_key == "srv.vmx_preset_no_windows" and e.value.params["url"] == vm_catalog.WINDOWS_GUIDED_URL


def test_home_assistant_preset_and_cloud_preset():
    disks = [{"name": "haos_ova-18.4.qcow2", "path": "/isos/haos_ova-18.4.qcow2"}]
    ha = vm_presets.apply(
        "home_assistant",
        {"usb_passthrough": [{"vendor_id": "1cf1", "product_id": "0030"}]},
        {"usb_passthrough"},
        [],
        disks,
    )
    assert (
        ha["disk_image_path"] == "/isos/haos_ova-18.4.qcow2" and ha["secure_boot"] is False and ha["firmware"] == "uefi"
    )
    assert ha["usb_passthrough"] and ha["boot_order"] == "disk"
    isos = [{"name": "ubuntu-24.04-server-cloudimg-amd64-20261017.img", "path": "/isos/u.img"}]
    cloud = vm_presets.apply("cloud", {"cloud_image_id": "ubuntu-2404-cloud"}, {"cloud_image_id"}, isos, [])
    assert cloud["disk_image_path"] == "/isos/u.img" and cloud["iso_path"] is None
    with pytest.raises(vm_presets.PresetError):
        vm_presets.apply("cloud", {"cloud_image_id": "debian-13-cloud"}, {"cloud_image_id"}, isos, [])


def test_android_preset_takes_the_persons_own_disc():
    isos = [
        {"name": "debian-13.iso", "path": "/isos/debian-13.iso", "mtime": 9},
        {"name": "android-x86_64-9.0-r2.iso", "path": "/isos/android-x86_64-9.0-r2.iso", "mtime": 1},
        {"name": "Bliss-v16.9.7-x86_64.iso", "path": "/isos/Bliss-v16.9.7-x86_64.iso", "mtime": 2},
    ]
    out = vm_presets.apply("android", {"vcpus": 1, "ram_gb": 2, "disk_size_gb": 10}, set(), isos, [])
    assert out["iso_path"] == "/isos/Bliss-v16.9.7-x86_64.iso"  # the newest Android disc, not Debian
    assert out["firmware"] == "uefi" and out["machine"] == "q35" and out["secure_boot"] is False
    assert out["disk_bus"] == "sata" and out["video_adapter"] == "virtio-gpu" and out["tablet_input"] is True
    assert (out["vcpus"], out["ram_gb"], out["disk_size_gb"], out["preset"]) == (2, 4.0, 32, "android")
    picked = vm_presets.apply("android", {"iso_path": "/isos/my.iso"}, {"iso_path"}, isos, [])
    assert picked["iso_path"] == "/isos/my.iso"  # the disc the person chose is kept
    with pytest.raises(vm_presets.PresetError) as e:
        vm_presets.apply("android", {}, set(), isos[:1], [])
    assert e.value.text_key == "srv.vmx_preset_no_android"


def test_android_preset_without_a_disc_answers_409(client, auth_headers, monkeypatch):
    _roomy(monkeypatch)
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: [])
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda *a, **k: [])
    res = client.post("/api/vms", json={"name": "tablet", "preset": "android"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmx_preset_no_android"


def test_preset_missing_file_answers_409_with_its_key(client, auth_headers, monkeypatch):
    _roomy(monkeypatch)
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: [])
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda *a, **k: [])
    res = client.post("/api/vms", json={"name": "hass", "preset": "home_assistant"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmx_preset_no_image"


def test_screen_picture_is_cheap_and_204_when_there_is_none(client, auth_headers, monkeypatch):
    import backend.api.vms as vms_api

    vm_qemu._save_vms([rec("vm-scr", "scr"), rec("vm-hl", "hl", video_adapter="none", state="running")])
    assert client.get("/api/vms/vm-scr/screenshot", headers=auth_headers).status_code == 204  # off
    assert client.get("/api/vms/vm-hl/screenshot", headers=auth_headers).status_code == 204  # no screen
    assert client.get("/api/vms/vm-nope/screenshot", headers=auth_headers).status_code == 404
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    asked = []

    def dump(vm_id, cmd, args=None, *a, **k):
        asked.append(args)
        with open(args["filename"], "wb") as f:
            f.write(b"\x89PNG fake")
        return {"return": {}}

    monkeypatch.setattr(vm_qemu, "_qmp_command", dump)
    vms_api._SCREENS.clear()
    first = client.get("/api/vms/vm-scr/screenshot", headers=auth_headers)
    again = client.get("/api/vms/vm-scr/screenshot", headers=auth_headers)
    assert first.status_code == 200 and first.headers["content-type"] == "image/png" and again.content == first.content
    assert len(asked) == 1 and asked[0]["format"] == "png"  # one dump for both: kept a few seconds


def test_the_screen_picture_is_written_beside_the_sockets_not_on_the_pool(client, auth_headers, monkeypatch, tmp_path):
    """A11-PERF-3: QEMU writes the picture into the machine's runtime folder (memory, under /run);
    the machine's pool folder only when that fails."""
    import backend.api.vms as vms_api
    from backend.services import vm_unit

    vm_qemu._save_vms([rec("vm-run", "run")])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    run = tmp_path / "run" / "vm-run"
    run.mkdir(parents=True)
    monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id: str(run))
    written = []
    refuse = []

    def dump(vm_id, cmd, args=None, *a, **k):
        written.append(os.path.dirname(args["filename"]))
        if args["filename"].startswith(str(run)) and refuse:
            return {"error": {"desc": "could not open"}}
        with open(args["filename"], "wb") as f:
            f.write(b"\x89PNG fake")
        return {"return": {}}

    monkeypatch.setattr(vm_qemu, "_qmp_command", dump)
    vms_api._SCREENS.clear()
    assert client.get("/api/vms/vm-run/screenshot", headers=auth_headers).status_code == 200
    assert written == [str(run)]
    refuse.append(1)
    vms_api._SCREENS.clear()
    assert client.get("/api/vms/vm-run/screenshot", headers=auth_headers).status_code == 200
    assert written[1] == str(run)  # tried there first (as PNG, then as the older QEMU's picture)
    assert os.path.basename(written[-1]) == "vm-run" and os.path.dirname(written[-1]).endswith("vms")
    monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id: "/tmp")  # the shared fallback: never used
    assert vms_api._screen_dir("vm-run") == ""

    def bad(vm_id):
        raise ValueError("Invalid virtual machine id.")

    monkeypatch.setattr(vm_unit, "vm_socket_dir", bad)
    assert vms_api._screen_dir("vm-run") == ""
