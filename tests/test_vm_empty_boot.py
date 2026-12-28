"""Starting a machine with only empty disks should lead to the installer, not a firmware loop."""

import json
import shutil
import subprocess

import pytest

import backend.api.vms as vms_api
import backend.main as main
from backend.services import vm_qemu, vm_start_checks, vm_store, vm_tools

SIZE = 32 * 1024**3


@pytest.fixture
def empty_machine(tmp_path, monkeypatch):
    def disk(name):
        path = tmp_path / name
        header = bytearray(104)
        header[:8] = b"QFI\xfb\x00\x00\x00\x03"
        header[24:32] = SIZE.to_bytes(8, "big")
        path.write_bytes(header)
        return str(path)

    vm = {
        "id": "vm-empty",
        "name": "lab",
        "state": "stopped",
        "ram_gb": 1,
        "disk_path": disk("disk.qcow2"),
        "disk_format": "qcow2",
        "secondary_disks": [{"path": disk("extra.qcow2")}],
        "bridge": "nat",
        "boot_order": "disk",
        "ever_started": True,
    }
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [vm])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda _id: False)
    return vm


def blank_map(argv, timeout):
    assert argv[1:5] == ["map", "--output=json", "-f", "qcow2"] and len(argv) == 6
    assert 0 < timeout <= 3
    return json.dumps([{"start": 0, "length": SIZE, "zero": True, "data": False, "depth": 0}])


def test_manual_and_automatic_start_refuse_empty_disks_without_an_installer(
    empty_machine, monkeypatch, client, auth_headers
):
    vm = empty_machine
    monkeypatch.setattr(vm_tools, "run", blank_map)

    def unexpected(*args, **kwargs):
        pytest.fail("a blank machine must not be launched")

    monkeypatch.setattr(vm_qemu, "_start_qemu", unexpected)
    monkeypatch.setattr(vms_api, "_start_qemu", unexpected)
    monkeypatch.setattr(main, "add_event", lambda *args: None)
    res = client.post("/api/vms/vm-empty/action", headers=auth_headers, json={"action": "start"})
    assert res.status_code == 409, res.text
    assert res.json()["error"] == "vm_no_boot_media"
    assert "installer" in res.json()["detail"]
    assert "installer" in main.start_vm_now(vm, [vm])
    assert vm["state"] == "stopped"


@pytest.mark.parametrize(
    "extra",
    [
        {"loadvm_next_start": "resume"},
        {"disk_base": "base"},
        {"usb_passthrough": ["device"]},
        {"pci_passthrough": ["device"]},
        {"state": "saved"},
        {"bridge": "br0"},
        {"bridge": "br0", "network_mode": "slirp", "network_fell_back": True},
        {"network_mode": "bridge"},
        {"disk_format": "raw"},
    ],
)
def test_alternate_boot_sources_skip_probing(empty_machine, monkeypatch, extra):
    monkeypatch.setattr(vm_tools, "run", lambda *a, **kw: pytest.fail("unexpected probe"))
    assert not vm_start_checks.empty_boot_disks({**empty_machine, **extra})


@pytest.mark.parametrize(
    "mapping",
    [
        "",
        "[]",
        "bad",
        "{}",
        "[null]",
        '[{"zero":true}]',
        '[{"start":0,"length":512,"zero":true,"data":false,"depth":0}]',
        '[{"start":0,"length":34359738368,"zero":false,"data":true,"depth":0}]',
    ],
)
def test_never_refuse_an_uncertain_or_populated_second_disk(empty_machine, monkeypatch, mapping):
    monkeypatch.setattr(
        vm_tools, "run", lambda argv, timeout: mapping if "extra.qcow2" in argv[-1] else blank_map(argv, timeout)
    )
    assert not vm_start_checks.empty_boot_disks(empty_machine)


def test_tool_failure_and_untrusted_images_are_not_empty(empty_machine, monkeypatch, tmp_path):
    vm = empty_machine

    def unavailable(*args, **kwargs):
        raise vm_tools.ToolError("locked")

    monkeypatch.setattr(vm_tools, "run", unavailable)
    assert not vm_start_checks.empty_boot_disks(vm)
    monkeypatch.setattr(vm_tools, "run", lambda *a, **kw: pytest.fail("unexpected probe"))
    assert not vm_start_checks.empty_boot_disks({**vm, "disk_path": str(tmp_path.parent / "other.qcow2")})
    path = tmp_path / "disk.qcow2"
    with path.open("r+b") as f:
        f.seek(8)
        f.write((104).to_bytes(8, "big") + (8).to_bytes(4, "big"))
    assert not vm_start_checks.empty_boot_disks(vm)
    path.write_bytes(b"bad")
    assert not vm_start_checks.empty_boot_disks(vm)


@pytest.mark.parametrize("slot", ["iso_path", "driver_iso_path"])
def test_missing_installer_does_not_count_as_media(empty_machine, tmp_path, monkeypatch, slot):
    installer = tmp_path / "installer.iso"
    vm = {**empty_machine, slot: str(installer)}
    monkeypatch.setattr(vm_tools, "run", blank_map)
    assert vm_start_checks.empty_boot_disks(vm)
    installer.write_bytes(b"installer")
    assert not vm_start_checks.empty_boot_disks(vm)


def test_first_start_without_media_precedes_disk_creation_and_preserves_missing_disk_errors(
    empty_machine, tmp_path, monkeypatch
):
    directory = tmp_path / "new"
    directory.mkdir()
    primary = directory / "disk.qcow2"
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(directory / name))
    vm = {
        **empty_machine,
        "ever_started": False,
        "disk_path": None,
        "created_at": 1,
        "disk_size_gb": 32,
        "secondary_disks": [],
    }
    assert vm_start_checks.empty_boot_disks(vm)
    assert not primary.exists()
    assert not vm_start_checks.empty_boot_disks({**vm, "disk_image_path": "system.qcow2"})
    assert not vm_start_checks.empty_boot_disks({**vm, "ever_started": True})
    assert not vm_start_checks.empty_boot_disks({**vm, "disk_path": str(tmp_path.parent / "other.qcow2")})
    (directory / "qemu.log").touch()
    assert not vm_start_checks.empty_boot_disks(vm)


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="requires qemu-img")
def test_real_blank_pair_then_installer_or_installed_disk(empty_machine, tmp_path):
    vm = empty_machine
    vm.update(bridge="br-abcdef123456", network_mode="slirp", network_fell_back=True)
    for name, size in (("disk.qcow2", "32G"), ("extra.qcow2", "50G")):
        subprocess.run(["qemu-img", "create", "-f", "qcow2", str(tmp_path / name), size], check=True)
    assert vm_start_checks.empty_boot_disks(vm)
    installer = tmp_path / "setup.iso"
    installer.write_bytes(b"installer")
    assert not vm_start_checks.empty_boot_disks({**vm, "iso_path": str(installer)})
    # A populated second drive alone is enough to leave the boot decision to the firmware.
    raw = tmp_path / "source.raw"
    raw.write_bytes(b"boot" + bytes(508))
    subprocess.run(
        ["qemu-img", "convert", "-f", "raw", "-O", "qcow2", str(raw), str(tmp_path / "extra.qcow2")], check=True
    )
    assert not vm_start_checks.empty_boot_disks(vm)


def _never_ran(vm, folder, **more):
    """A machine made from a disk image, cut off before its first start: in the list, no files."""
    return {
        **vm,
        "ever_started": False,
        "disk_path": str(folder / "disk.qcow2"),
        "disk_image_path": "debian.qcow2",
        "secondary_disks": [],
        **more,
    }


def test_a_new_machine_without_its_setup_disc_is_not_started_without_the_user_it_was_to_have(
    empty_machine, tmp_path, monkeypatch, client, auth_headers
):
    folder = tmp_path / "vm-new"  # the list survived the power cut, the folder did not
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(folder / name))
    cloud = _never_ran(empty_machine, folder, iso_path=str(folder / "seed.iso"), cloud_init_user="sam")
    windows = _never_ran(empty_machine, folder, iso_path=str(tmp_path / "windows.iso"), unattend=True)
    for vm, disc in ((cloud, "seed.iso"), (windows, "unattend.iso")):
        problem = vm_start_checks.start_problem(vm, [vm], lambda _id: False)
        assert problem["slug"] == "vm_setup_disc_missing" and problem["params"] == {"path": str(folder / disc)}
        assert str(folder / disc) in problem["text"]
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [cloud])
    monkeypatch.setattr(vms_api, "_start_qemu", lambda *a, **k: pytest.fail("started without its setup disc"))
    res = client.post("/api/vms/vm-empty/action", headers=auth_headers, json={"action": "start"})
    assert res.status_code == 409 and res.json()["text_key"] == "srv.vm_setup_disc_missing"


def test_a_setup_disc_that_is_there_or_no_longer_needed_stops_no_start(empty_machine, tmp_path, monkeypatch):
    folder = tmp_path / "vm-new"
    folder.mkdir()
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(folder / name))
    cloud = _never_ran(empty_machine, folder, iso_path=str(folder / "seed.iso"), cloud_init_user="sam")
    windows = _never_ran(empty_machine, folder, unattend=True)
    lost = vm_start_checks.setup_disc_lost
    assert lost(cloud) and lost(windows)
    assert not lost({**cloud, "iso_path": None}) and not lost({**cloud, "iso_path": str(tmp_path / "own.iso")})
    assert not lost({**cloud, "ever_started": True}) and not lost({**windows, "ever_started": True})
    (folder / "disk.qcow2").touch()  # started once, copied or restored: Windows' disc goes when Setup is done
    assert not lost(cloud) and not lost(windows)
    (folder / "disk.qcow2").unlink()
    (folder / "seed.iso").touch()
    (folder / "unattend.iso").touch()
    assert not lost(cloud) and not lost(windows)
