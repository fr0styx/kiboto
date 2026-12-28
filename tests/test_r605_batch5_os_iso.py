"""Batch 5 (r605) tests: UEFI qcow2 NVRAM snapshots, boot_environments hardening + permanent rollback, offline ISO + Btrfs-on-LUKS."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.auth import AuthenticatedPrincipal

# OS10-OS-5: the route asks a person's own sign-in and a confirmation; the tests call it as the
# page does once asked (conftest treats the confirmation as given)
_ASKED = {
    "request": SimpleNamespace(headers={}, url=SimpleNamespace(path="/x"), client=None),
    "principal": AuthenticatedPrincipal(user_id="u1", username="admin", role_id="admin"),
}


def test_uefi_vm_converts_and_uses_qcow2_nvram(tmp_path, monkeypatch):
    from backend.services import vm_qemu

    vm_dir = tmp_path / "vm1"
    vm_dir.mkdir()
    code_path = tmp_path / "OVMF_CODE.fd"
    vars_path = tmp_path / "OVMF_VARS.fd"
    code_path.write_bytes(b"code")
    vars_path.write_bytes(b"vars")

    monkeypatch.setattr(vm_qemu.vm_host, "_find_ovmf_firmware", lambda: (str(code_path), str(vars_path)))
    monkeypatch.setattr(
        vm_qemu.vm_host, "ovmf_for", lambda secure: (str(code_path), str(vars_path))
    )  # not the host's own firmware files

    def fake_qemu_img(args, *, check=False, timeout=120):
        Path(args[-1]).write_bytes(b"QFI\xfb")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(vm_qemu, "_run_qemu_img", fake_qemu_img)

    disk = vm_dir / "disk.qcow2"
    disk.write_bytes(b"QFI\xfb")
    vm = {"id": "vm1", "firmware": "uefi", "disk_bus": "virtio", "disk_format": "qcow2"}
    cmd: list[str] = []
    vm_qemu._append_qemu_uefi_and_boot_disks(cmd, "vm1", str(vm_dir), vm, str(disk))
    joined = " ".join(cmd)
    assert "format=qcow2" in joined
    assert "OVMF_VARS.qcow2" in joined
    assert (vm_dir / "OVMF_VARS.qcow2").exists()


def test_boot_environments_cmdline_inheritance_and_promote(tmp_path, monkeypatch):
    from backend.services import boot_environments as be

    grub_default = tmp_path / "grub"
    grub_default.write_text('GRUB_CMDLINE_LINUX_DEFAULT="quiet intel_iommu=on iommu=pt"\n', encoding="utf-8")
    assert be._kernel_cmdline(str(grub_default)) == "quiet intel_iommu=on iommu=pt"

    # Malicious shell metacharacters are rejected safely
    bad_grub = tmp_path / "grub_bad"
    bad_grub.write_text('GRUB_CMDLINE_LINUX_DEFAULT="quiet; rm -rf /"\n', encoding="utf-8")
    assert be._kernel_cmdline(str(bad_grub)) == "quiet"

    # the files in grub.d count too, as for the main system's entry: each adds to the one before
    parts = tmp_path / "grub.d"
    parts.mkdir()
    (parts / "92-kiboto-iommu.cfg").write_text(
        'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT amd_iommu=on"\n', encoding="utf-8"
    )
    (parts / "91-look.cfg").write_text(
        'GRUB_TIMEOUT=5\nGRUB_CMDLINE_LINUX_DEFAULT="quiet splash vt.default_red=13,255"\n', encoding="utf-8"
    )
    (parts / "93-bad.cfg").write_text('GRUB_CMDLINE_LINUX_DEFAULT="$(reboot)"\n', encoding="utf-8")
    (parts / "94-broken.cfg").write_bytes(b"\xff\xfe")
    (parts / "95-other.txt").write_text('GRUB_CMDLINE_LINUX_DEFAULT="no"\n', encoding="utf-8")
    assert be._kernel_cmdline(str(grub_default)) == "quiet splash vt.default_red=13,255 amd_iommu=on"
    # Kiboto's own look: a copy starts with the splash and in the console's colours
    look = Path(__file__).resolve().parent.parent / "packaging/brand/grub/kiboto-look.cfg"
    (tmp_path / "own.d").mkdir()
    (tmp_path / "own.d/91-kiboto-look.cfg").write_text(look.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(be, "GRUB_DEFAULT_FILE", str(tmp_path / "own"))
    monkeypatch.setattr(be, "_kernel", lambda boot, root="": "6.12.1")
    copy = {"name": "@kiboto-pre-x", "kind": "kiboto", "before": "2.1.6", "made_at": 1764471600.0}
    entry = next(s for s in be.grub_script("/t", "u-1", [copy]).splitlines() if s.strip().startswith("linux "))
    assert " quiet splash vt.default_red=13," in entry and "vt.default_blu=43," in entry

    # making a copy the main system is tested in tests/test_boot_promote.py


def test_offline_iso_scripts_and_btrfs_luks_preseed():
    root = Path(__file__).resolve().parents[1]
    install_sh = (root / "packaging" / "install.sh").read_text(encoding="utf-8")
    late_sh = (root / "packaging" / "image" / "late.sh").read_text(encoding="utf-8")
    preseed = (root / "packaging" / "image" / "preseed-mirror-luks.cfg").read_text(encoding="utf-8")

    assert "KIBOTO_OFFLINE_CACHE" in install_sh
    assert "kiboto-install-medium.sources" in install_sh
    assert "docker load" in install_sh
    assert "cosign-linux-$arch" in install_sh

    assert 'export KIBOTO_OFFLINE_CACHE="$OFF"' in late_sh
    assert '[ -f "$OFF/debian/dists/trixie/InRelease" ] && wait=10' in late_sh
    assert "d-i partman/default_filesystem string btrfs" in preseed

    # Syntax-check both POSIX shell scripts
    for script in (root / "packaging" / "install.sh", root / "packaging" / "image" / "late.sh"):
        chk = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, f"sh -n failed for {script}: {chk.stderr}"


@pytest.mark.asyncio
async def test_promote_boot_environment_api_and_door_op(monkeypatch):
    from fastapi import HTTPException

    from backend import door, machine_key
    from backend.api import machine
    from backend.api.machine import StartOnceRequest, promote_boot_environment
    from backend.services import boot_environments, host_door

    # Disabled when machine_key is inactive
    monkeypatch.setattr(machine_key, "active", lambda: False)
    with pytest.raises(HTTPException) as exc:
        await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"), **_ASKED)
    assert exc.value.status_code == 404

    # Active machine_key delegates through door.via -> boot.promote_copy
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(
        door,
        "via",
        lambda op, fn, **kw: {"ok": True, "promote": kw["name"], "previous_saved_as": "@kiboto-pre-rollback-1"},
    )
    monkeypatch.setattr(
        boot_environments,
        "boot_environment_status",
        lambda: {"root_fs": "btrfs", "snapshots": [], "promote_pending": "@kiboto-pre-20261201-010203"},
    )
    res = await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"), **_ASKED)
    assert res["promote_pending"] == "@kiboto-pre-20261201-010203"
    assert res["previous_saved_as"] == "@kiboto-pre-rollback-1"

    # refused while this start is from a copy, and a failure in the root service is a said error
    from backend.errors import ApiError

    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: True)
    with pytest.raises(ApiError) as said_exc:
        await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"), **_ASKED)
    assert said_exc.value.status_code == 409
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)

    def broken(op, fn, **kw):
        raise RuntimeError("btrfs said no")

    monkeypatch.setattr(door, "via", broken)
    with pytest.raises(ApiError) as said_exc:
        await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"), **_ASKED)
    assert said_exc.value.status_code == 500

    # ValueError surfaces as 409 ApiError
    monkeypatch.setattr(door, "via", lambda *a, **kw: (_ for _ in ()).throw(ValueError("not found")))
    with pytest.raises(machine.ApiError):
        await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"), **_ASKED)

    # host_door wrapper forwards to boot_environments.promote_copy
    called = {}
    monkeypatch.setattr(
        boot_environments,
        "promote_copy",
        lambda name, data_dir="", **kw: called.update(name=name, data_dir=data_dir, **kw) or {"ok": True},
    )
    assert host_door._boot_promote_copy("@kiboto-pre-20261201-010203", "", "") == {"ok": True}
    assert called["older_ok"].password == ""  # the password is checked only for an older copy (OS10-DOOR-7)
    assert called["name"] == "@kiboto-pre-20261201-010203"
