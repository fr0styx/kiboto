"""Batch 5 (r605) tests: UEFI qcow2 NVRAM snapshots, boot_environments hardening + permanent rollback, offline ISO + Btrfs-on-LUKS."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_uefi_vm_converts_and_uses_qcow2_nvram(tmp_path, monkeypatch):
    from backend.services import vm_qemu

    vm_dir = tmp_path / "vm1"
    vm_dir.mkdir()
    code_path = tmp_path / "OVMF_CODE.fd"
    vars_path = tmp_path / "OVMF_VARS.fd"
    code_path.write_bytes(b"code")
    vars_path.write_bytes(b"vars")

    monkeypatch.setattr(vm_qemu.vm_host, "_find_ovmf_firmware", lambda: (str(code_path), str(vars_path)))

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

    # Set up fake btrfs top-level mount dir with @rootfs and a pre-upgrade copy
    top = tmp_path / "top"
    rootfs = top / "@rootfs"
    (rootfs / "etc").mkdir(parents=True)
    (rootfs / "etc" / "fstab").write_text("UUID=abc / btrfs subvol=@rootfs 0 0\n", encoding="utf-8")

    snap_name = "@kiboto-pre-20261201-010203"
    snap = top / snap_name
    (snap / "boot").mkdir(parents=True)
    (snap / "etc" / "kiboto").mkdir(parents=True)
    (snap / "boot" / "vmlinuz-6.12.0").write_bytes(b"k")
    (snap / "boot" / "initrd.img-6.12.0").write_bytes(b"i")
    (snap / "etc" / "fstab").write_text(f"UUID=abc / btrfs subvol={snap_name} 0 0\n", encoding="utf-8")
    (snap / "etc" / "kiboto" / "boot-env.json").write_text(
        json.dumps({"name": snap_name, "made_at": 1700000000, "kind": "kiboto", "before": "2.1.1"}),
        encoding="utf-8",
    )

    grub_out = tmp_path / "45_kiboto"
    calls: list[list[str]] = []

    def fake_run(cmd):
        calls.append(list(cmd))
        if cmd[:3] == ["/usr/bin/btrfs", "subvolume", "snapshot"] or (
            len(cmd) >= 5 and cmd[1:3] == ["subvolume", "snapshot"]
        ):
            src, dst = Path(cmd[-2]), Path(cmd[-1])
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "etc" / "kiboto").mkdir(parents=True, exist_ok=True)
            (dst / "etc" / "fstab").write_text((src / "etc" / "fstab").read_text(encoding="utf-8"), encoding="utf-8")
            (dst / "etc" / "kiboto" / "boot-env.json").write_text("{}", encoding="utf-8")
        if cmd[0] == "blkid":
            return SimpleNamespace(returncode=0, stdout="1111-2222\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(be, "GRUB_DEFAULT_FILE", str(grub_default))
    monkeypatch.setattr(be, "TOP_LOCK", str(tmp_path / "be.lock"))

    res = be.promote_copy(
        snap_name,
        layout={"root_fs": "btrfs", "root_source": "/dev/sda2", "menu_entries": True},
        run_fn=fake_run,
        top=str(top),
        grub_script_path=str(grub_out),
        now=1700001000,
    )
    assert res["ok"] is True
    assert res["promoted"] == snap_name
    assert res["previous_saved_as"].startswith("@kiboto-pre-rollback-")
    assert (top / res["previous_saved_as"]).is_dir()
    # Promoted @rootfs should have boot-env marker removed and fstab rewritten back to @rootfs
    assert not (top / "@rootfs" / "etc" / "kiboto" / "boot-env.json").exists()
    assert "subvol=@rootfs" in (top / "@rootfs" / "etc" / "fstab").read_text(encoding="utf-8")
    # Generated GRUB menu inherits GRUB_CMDLINE_LINUX_DEFAULT
    assert "intel_iommu=on iommu=pt" in grub_out.read_text(encoding="utf-8")

    with pytest.raises(ValueError):
        be.promote_copy("not-a-valid-name")


def test_offline_iso_scripts_and_btrfs_luks_preseed():
    root = Path(__file__).resolve().parents[1]
    install_sh = (root / "packaging" / "install.sh").read_text(encoding="utf-8")
    late_sh = (root / "packaging" / "image" / "late.sh").read_text(encoding="utf-8")
    preseed = (root / "packaging" / "image" / "preseed-mirror-luks.cfg").read_text(encoding="utf-8")

    assert "KIBOTO_OFFLINE_CACHE" in install_sh
    assert "kiboto-offline.list" in install_sh
    assert "docker load" in install_sh
    assert "cosign-linux-$arch" in install_sh

    assert 'if [ -z "${KIBOTO_OFFLINE_CACHE:-}" ]; then' in late_sh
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
        await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"))
    assert exc.value.status_code == 404

    # Active machine_key delegates through door.via -> boot.promote_copy
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(
        door,
        "via",
        lambda op, fn, **kw: {"ok": True, "promoted": kw["name"], "previous_saved_as": "@kiboto-pre-rollback-1"},
    )
    monkeypatch.setattr(boot_environments, "boot_environment_status", lambda: {"root_fs": "btrfs", "snapshots": []})
    res = await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"))
    assert res["promoted"] == "@kiboto-pre-20261201-010203"
    assert res["previous_saved_as"] == "@kiboto-pre-rollback-1"

    # ValueError surfaces as 409 ApiError
    monkeypatch.setattr(door, "via", lambda *a, **kw: (_ for _ in ()).throw(ValueError("not found")))
    with pytest.raises(machine.ApiError):
        await promote_boot_environment(StartOnceRequest(name="@kiboto-pre-20261201-010203"))

    # host_door wrapper forwards to boot_environments.promote_copy
    called = {}
    monkeypatch.setattr(
        boot_environments,
        "promote_copy",
        lambda name, data_dir="": called.update(name=name, data_dir=data_dir) or {"ok": True},
    )
    assert host_door._boot_promote_copy("@kiboto-pre-20261201-010203") == {"ok": True}
    assert called["name"] == "@kiboto-pre-20261201-010203"
