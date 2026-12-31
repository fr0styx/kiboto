"""Tests for Kiboto OS v2.1.7 PR 3:
1. Automatic kernel/apt boot-failure rollback watchdog on UEFI btrfs.
2. Safe UUID-based foreign pool discovery and read-only non-ZFS import + allow_changes remount.
3. pool_luks.change_key() / remove_key() on degraded mirrors and active spares.
4. Honest USB auto_backup guard on Kiboto OS.
5. Plain-English error mapping for raw stderr leaks across host_ntp, zfs_aux, host_door, generic_linux.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend import config, door
from backend import main as app_main
from backend.hardware.pal import generic_linux, pool_live, pool_luks, pool_probe, pool_registry, zfs_aux
from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter
from backend.services import boot_environments as be
from backend.services import host_door, host_ntp, system_disk_start, usb_copy

BLOCK = b"# GRUB Environment Block\n".ljust(1024, b"#")
MOUNTS_UEFI = (
    "/dev/vda2 / btrfs rw,relatime,space_cache=v2,subvolid=256,subvol=/@rootfs 0 0\n"
    "/dev/vda2 /var/lib/docker btrfs rw,relatime,subvolid=257,subvol=/@docker 0 0\n"
    "/dev/vda1 /boot/efi vfat rw 0 0\n"
)
FSTAB = (
    "# /etc/fstab\n"
    "UUID=abcd / btrfs defaults,subvol=@rootfs 0 0\n"
    "UUID=abcd /var/lib/docker btrfs defaults,subvol=@docker 0 0\n"
    "UUID=ef01 /boot/efi vfat umask=0077 0 1\n"
)
U1 = "11111111-2222-3333-4444-555555555555"
U2 = "66666666-7777-8888-9999-000000000000"
U3 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _make_btrfs_disk(tmp_path: Path) -> Path:
    top = tmp_path / "top"
    (top / "@rootfs" / "boot").mkdir(parents=True)
    (top / "@rootfs" / "etc").mkdir()
    (top / "@rootfs" / "etc" / "fstab").write_text(FSTAB)
    (top / "@rootfs" / "boot" / "vmlinuz-6.12.57+deb13-amd64").write_text("k")
    (top / "@rootfs" / "boot" / "initrd.img-6.12.57+deb13-amd64").write_text("i")
    return top


class _GrubEnvRig:
    """Simulated root runner supporting btrfs snapshot, findmnt ESP UUID, and grub-editenv."""

    def __init__(self, top: Path, esp_uuid: str = "EF01-2345", fail_cmds: set[str] | None = None):
        self.top = top
        self.esp_uuid = esp_uuid
        self.fail_cmds = set(fail_cmds or set())
        self.calls: list[list[str]] = []
        self.envs: dict[str, dict[str, str]] = {}

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        if cmd[0] in self.fail_cmds or " ".join(cmd[:2]) in self.fail_cmds:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="simulated failure")
        if cmd[1:3] == ["subvolume", "snapshot"]:
            shutil.copytree(cmd[3], cmd[4], symlinks=True)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[1:3] == ["subvolume", "delete"]:
            shutil.rmtree(cmd[3])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[0] == "blkid":
            return subprocess.CompletedProcess(cmd, 0, stdout="abcd\n", stderr="")
        if cmd[:3] == ["findmnt", "-no", "UUID"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{self.esp_uuid}\n" if self.esp_uuid else "", stderr="")
        if os.path.basename(cmd[0]) == "grub-editenv":
            env_path = cmd[1]
            action = cmd[2]
            if action == "create":
                Path(env_path).parent.mkdir(parents=True, exist_ok=True)
                Path(env_path).write_bytes(BLOCK)
                self.envs.setdefault(env_path, {})
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if action == "list":
                data = self.envs.get(env_path, {})
                text = "".join(f"{k}={v}\n" for k, v in data.items())
                return subprocess.CompletedProcess(cmd, 0, stdout=text, stderr="")
            if action == "set":
                if "grub-editenv-set" in self.fail_cmds:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="disk full")
                store = self.envs.setdefault(env_path, {})
                for kv in cmd[3:]:
                    k, v = kv.split("=", 1)
                    store[k] = v
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if action == "unset":
                store = self.envs.setdefault(env_path, {})
                for k in cmd[3:]:
                    store.pop(k, None)
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[0] == "update-grub" and "update-grub-raise" in self.fail_cmds:
            raise subprocess.CalledProcessError(1, cmd, stderr="grub failed")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


# ==============================================================================
# 1. Automatic kernel/apt boot-failure rollback watchdog
# ==============================================================================


def test_once_block_includes_boot_trial_state_machine_and_manual_priority():
    cfg = be.once_block("EF01-2345")
    assert be.ONCE_MARK in cfg
    assert be.TRIAL_MARK in cfg
    assert "set kiboto_override=0" in cfg
    assert "set kiboto_override=1" in cfg
    assert f"($kbesp)/{be.TRIAL_ENV}" in cfg
    assert f'if [ "${{{be.TRIAL_STATE_VAR}}}" = "pending" ]; then' in cfg
    assert f"set {be.TRIAL_STATE_VAR}=booting" in cfg
    assert f'elif [ "${{{be.TRIAL_STATE_VAR}}}" = "booting" ]; then' in cfg
    assert f'set default="${{kiboto_more}}kiboto-boot-envs>${{{be.TRIAL_FALLBACK_VAR}}}"' in cfg
    assert f"set {be.TRIAL_STATE_VAR}=rolled_back" in cfg
    assert be.TRIAL_ENV in system_disk_start.KEEP_APART


def test_pre_apt_snapshot_arms_trial_and_clear_confirms_boot(tmp_path):
    top = _make_btrfs_disk(tmp_path)
    esp = tmp_path / "esp"
    esp.mkdir()
    grub = tmp_path / "42_kiboto_boot_envs"
    data = tmp_path / "data"
    data.mkdir()
    rig = _GrubEnvRig(top, esp_uuid="EF01-2345")
    layout = be.detect_root_layout(mounts_text=MOUNTS_UEFI, mdstat_text="")

    res = be.create_pre_upgrade_snapshot(
        "packages",
        kind="apt",
        layout=layout,
        run_fn=rig,
        now=1764471600.0,
        top=str(top),
        grub_script_path=str(grub),
        data_dir=str(data),
        esp=str(esp),
    )
    assert res["ok"] is True
    assert res["boot_trial"]["armed"] is True
    assert res["boot_trial"]["state"] == "pending"
    snap_name = res["name"]
    assert res["boot_trial"]["fallback"] == f"kiboto-be-{snap_name}"

    state = be.read_boot_trial(rig, esp=str(esp))
    assert state == {"state": "pending", "fallback": f"kiboto-be-{snap_name}", "copy": snap_name}

    # Simulate GRUB flipping pending -> booting on first boot of new kernel
    trial_path = str(esp / be.TRIAL_ENV)
    rig.envs[trial_path][be.TRIAL_STATE_VAR] = "booting"
    assert be.read_boot_trial(rig, esp=str(esp))["state"] == "booting"

    # Healthy boot into @rootfs clears the trial permanently
    cleared = be.clear_boot_trial(layout=layout, run_fn=rig, esp=str(esp))
    assert cleared == {"cleared": True, "previous_state": "booting", "state": "ok"}
    assert rig.envs[trial_path][be.TRIAL_STATE_VAR] == "ok"
    assert be.TRIAL_FALLBACK_VAR not in rig.envs[trial_path]

    # Calling clear again when already ok is a clean no-op
    again = be.clear_boot_trial(layout=layout, run_fn=rig, esp=str(esp))
    assert again == {"cleared": False, "reason": "already_ok", "state": "ok"}


def test_boot_trial_noop_on_bios_encrypted_boot_and_preserves_rolled_back_in_copy(tmp_path):
    top = _make_btrfs_disk(tmp_path)
    esp = tmp_path / "esp"
    esp.mkdir()
    uefi_layout = be.detect_root_layout(mounts_text=MOUNTS_UEFI, mdstat_text="")
    apart_boot = be.detect_root_layout(mounts_text=MOUNTS_UEFI + "/dev/vda3 /boot ext4 rw 0 0\n", mdstat_text="")
    copy_layout = be.detect_root_layout(
        mounts_text=MOUNTS_UEFI.replace("/@rootfs", "/@kiboto-pre-packages-1"), mdstat_text=""
    )
    ext4_layout = be.detect_root_layout(mounts_text="/dev/vda2 / ext4 rw 0 0\n", mdstat_text="")

    # BIOS (no ESP UUID) -> safe no-op
    rig_bios = _GrubEnvRig(top, esp_uuid="")
    assert be.arm_boot_trial("@kiboto-pre-packages-1", layout=uefi_layout, run_fn=rig_bios, esp=str(esp)) == {
        "armed": False,
        "reason": "no_esp",
    }
    # Separate /boot or ext4 or invalid copy name -> unsupported / invalid
    rig = _GrubEnvRig(top, esp_uuid="EF01-2345")
    assert (
        be.arm_boot_trial("@kiboto-pre-packages-1", layout=apart_boot, run_fn=rig, esp=str(esp))["reason"]
        == "unsupported"
    )
    assert (
        be.arm_boot_trial("@kiboto-pre-packages-1", layout=ext4_layout, run_fn=rig, esp=str(esp))["reason"]
        == "unsupported"
    )
    assert be.arm_boot_trial("bad-name", layout=uefi_layout, run_fn=rig, esp=str(esp))["reason"] == "invalid_copy"
    assert be.clear_boot_trial(layout=apart_boot, run_fn=rig, esp=str(esp))["reason"] == "unsupported"
    assert be.clear_boot_trial(layout=uefi_layout, run_fn=rig, esp=str(esp))["reason"] == "no_trial"

    # Arm and simulate rollback boot (started_from_copy=True): clear_boot_trial preserves rolled_back
    assert be.arm_boot_trial("@kiboto-pre-packages-1", layout=uefi_layout, run_fn=rig, esp=str(esp))["armed"] is True
    trial_path = str(esp / be.TRIAL_ENV)
    rig.envs[trial_path][be.TRIAL_STATE_VAR] = "rolled_back"
    kept = be.clear_boot_trial(layout=copy_layout, run_fn=rig, esp=str(esp))
    assert kept == {"cleared": False, "reason": "started_from_copy", "state": "rolled_back"}
    assert rig.envs[trial_path][be.TRIAL_STATE_VAR] == "rolled_back"

    # Damaged trial.env returns {} safely on read
    Path(trial_path).write_bytes(b"corrupt")
    assert be.read_boot_trial(rig, esp=str(esp)) == {}

    # Write failure paths handled gracefully
    rig_fail = _GrubEnvRig(top, esp_uuid="EF01-2345", fail_cmds={"grub-editenv-set"})
    assert (
        be.arm_boot_trial("@kiboto-pre-packages-1", layout=uefi_layout, run_fn=rig_fail, esp=str(esp))["reason"]
        == "write_failed"
    )
    Path(trial_path).write_bytes(BLOCK)
    rig_fail.envs[trial_path] = {
        be.TRIAL_STATE_VAR: "booting",
        be.TRIAL_FALLBACK_VAR: "kiboto-be-@kiboto-pre-packages-1",
    }
    assert be.clear_boot_trial(layout=uefi_layout, run_fn=rig_fail, esp=str(esp))["reason"] == "write_failed"

    # Subprocess error on read/write is handled without crashing
    def raising_run(cmd):
        if cmd[:3] == ["findmnt", "-no", "UUID"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="EF01-2345\n", stderr="")
        raise OSError("esp gone")

    assert (
        be.arm_boot_trial("@kiboto-pre-packages-1", layout=uefi_layout, run_fn=raising_run, esp=str(esp))["reason"]
        == "write_failed"
    )
    assert be.clear_boot_trial(layout=uefi_layout, run_fn=raising_run, esp=str(esp))["reason"] == "read_failed"


def test_to_prune_protects_armed_trial_fallback_and_cli_and_door_confirm_boot(monkeypatch):
    copies = [{"name": f"@kiboto-pre-packages-{i}", "made_at": 1000.0 - i * 10, "kind": "apt"} for i in range(7)]
    oldest = copies[-1]["name"]
    pruned = [c["name"] for c in be.to_prune(copies, keep=5, trial=oldest)]
    assert oldest not in pruned and len(pruned) == 2

    # CLI confirm-boot + host_door op + main._confirm_boot_trial hook
    assert "boot.clear_trial" in host_door.OPERATIONS
    called = []
    monkeypatch.setattr(be, "clear_boot_trial", lambda: called.append(True) or {"cleared": True, "state": "ok"})
    assert host_door.OPERATIONS["boot.clear_trial"].run() == {"cleared": True, "state": "ok"}
    assert be.main(["boot_environments", "confirm-boot"]) == 0
    assert len(called) == 2

    monkeypatch.setattr(be, "clear_boot_trial", lambda: (_ for _ in ()).throw(OSError("io")))
    assert be.main(["boot_environments", "confirm-boot"]) == 0

    # main._confirm_boot_trial when door is available vs unavailable vs raising DoorError
    via_calls = []
    monkeypatch.setattr(door, "available", lambda: True)
    monkeypatch.setattr(door, "via", lambda op, fn: via_calls.append(op) or {"cleared": True})
    app_main._confirm_boot_trial()
    assert via_calls == ["boot.clear_trial"]

    monkeypatch.setattr(door, "via", lambda op, fn: (_ for _ in ()).throw(door.DoorError("busy")))
    app_main._confirm_boot_trial()

    monkeypatch.setattr(door, "available", lambda: False)
    app_main._confirm_boot_trial()


# ==============================================================================
# 2. Safe UUID-based foreign pool discovery & read-only import + allow_changes
# ==============================================================================


def test_pool_probe_foreign_filesystems_covers_btrfs_ext4_xfs_mdadm_and_excludes_system(monkeypatch, tmp_path):
    lsblk_doc = {
        "blockdevices": [
            {
                "path": "/dev/sda",
                "type": "disk",
                "fstype": None,
                "uuid": None,
                "label": None,
                "mountpoints": [None],
                "children": [
                    {
                        "path": "/dev/sda1",
                        "type": "part",
                        "fstype": "ext4",
                        "uuid": "11111111-0000-4000-8000-000000000001",
                        "label": "root",
                        "mountpoints": ["/"],
                    },
                    {
                        "path": "/dev/sda2",
                        "type": "part",
                        "fstype": "ext4",
                        "uuid": "22222222-0000-4000-8000-000000000002",
                        "label": "boot",
                        "mountpoints": [None],
                    },
                ],
            },
            {
                "path": "/dev/sdb",
                "type": "disk",
                "fstype": "btrfs",
                "uuid": "33333333-0000-4000-8000-000000000003",
                "label": "Media",
                "mountpoints": [None],
            },
            {
                "path": "/dev/sdc",
                "type": "disk",
                "fstype": "btrfs",
                "uuid": "33333333-0000-4000-8000-000000000003",
                "label": "Media",
                "mountpoints": [None],
            },
            {
                "path": "/dev/sdd",
                "type": "disk",
                "fstype": "xfs",
                "uuid": "44444444-0000-4000-8000-000000000004",
                "label": None,
                "mountpoints": [],
            },
            {
                "path": "/dev/sde",
                "type": "disk",
                "fstype": "linux_raid_member",
                "uuid": "deadbeef-0000-0000-0000-000000000000",
                "label": None,
                "mountpoints": [None],
                "children": [
                    {
                        "path": "/dev/md0",
                        "type": "raid1",
                        "fstype": "ext4",
                        "uuid": "55555555-0000-4000-8000-000000000005",
                        "label": "Archive",
                        "mountpoints": [None],
                    }
                ],
            },
            {
                "path": "/dev/sdf",
                "type": "disk",
                "fstype": "linux_raid_member",
                "uuid": "deadbeef-0000-0000-0000-000000000000",
                "label": None,
                "mountpoints": [None],
                "children": [
                    {
                        "path": "/dev/md0",
                        "type": "raid1",
                        "fstype": "ext4",
                        "uuid": "55555555-0000-4000-8000-000000000005",
                        "label": "Archive",
                        "mountpoints": [None],
                    }
                ],
            },
        ]
    }
    monkeypatch.setattr(pool_live, "system_uuids", lambda run: {"22222222-0000-4000-8000-000000000002"})
    monkeypatch.setattr(pool_live, "system_devices", lambda run: set())

    found = pool_probe.foreign_filesystems(lambda cmd: (0, json.dumps(lsblk_doc), ""))
    by_uuid = {f["uuid"]: f for f in found}
    assert set(by_uuid) == {
        "33333333-0000-4000-8000-000000000003",
        "44444444-0000-4000-8000-000000000004",
        "55555555-0000-4000-8000-000000000005",
    }
    assert by_uuid["33333333-0000-4000-8000-000000000003"]["disks"] == ["/dev/sdb", "/dev/sdc"]
    assert by_uuid["44444444-0000-4000-8000-000000000004"]["fs_type"] == "xfs"
    assert by_uuid["55555555-0000-4000-8000-000000000005"]["md_array"] is True
    assert by_uuid["55555555-0000-4000-8000-000000000005"]["disks"] == ["/dev/md0"]

    # Bad JSON / failing lsblk -> []
    assert pool_probe.foreign_filesystems(lambda cmd: (0, "not-json", "")) == []
    assert pool_probe.foreign_filesystems(lambda cmd: (1, "", "err")) == []

    # XFS read-only probe fallback when kernel rejects norecovery
    seen_probe = []

    def probe_run(cmd):
        seen_probe.append(cmd)
        if "norecovery" in " ".join(cmd):
            return 32, "", "bad option"
        return 0, "", ""

    monkeypatch.setattr(pool_probe, "PROBE_ROOT", str(tmp_path / "probe"))
    got = pool_probe.look_into(
        {"kind": "xfs", "name": "unlabeled", "id": "44444444-0000-4000-8000-000000000004"},
        probe_run,
        lambda spot: "ok",
    )
    assert got == "ok"
    assert any("ro,norecovery" in " ".join(c) for c in seen_probe)
    assert any("ro,nosuid,nodev,noexec" in " ".join(c) for c in seen_probe)


def test_discover_import_by_uuid_read_only_and_allow_changes_remount(tmp_path, monkeypatch):
    store = tmp_path / "storage"
    store.mkdir()
    monkeypatch.setattr(config, "POOL_PATH", str(store))
    monkeypatch.setattr(pool_registry, "_file", lambda: str(tmp_path / "pools.json"))
    monkeypatch.setattr(pool_live, "system_uuids", lambda run: set())
    monkeypatch.setattr(pool_live, "system_devices", lambda run: set())

    # Pre-register one ejected pool and present two foreign pools sharing label "Data" + one mdadm array
    pool_registry.record("oldpool", "ext4", "single", U1, ["/dev/sdx"], str(store / "oldpool"))
    pool_registry.set_ejected("oldpool", True)

    lsblk_doc = {
        "blockdevices": [
            {
                "path": "/dev/sdx",
                "type": "disk",
                "fstype": "ext4",
                "uuid": U1,
                "label": "oldpool",
                "mountpoints": [None],
            },
            {"path": "/dev/sdb", "type": "disk", "fstype": "btrfs", "uuid": U2, "label": "Data", "mountpoints": [None]},
            {"path": "/dev/md0", "type": "raid1", "fstype": "xfs", "uuid": U3, "label": "Data", "mountpoints": [None]},
        ]
    }
    adapter = GenericLinuxStorageAdapter(pool_path=str(store))
    calls: list[list[str]] = []

    def fake_run(cmd: list[str]):
        calls.append(cmd)
        if cmd == ["zpool", "import"]:
            return 0, "", ""
        if cmd[0] == "blkid" and "-U" in cmd:
            return 0, "/dev/sdx\n", ""
        if cmd[0] == "lsblk":
            return 0, json.dumps(lsblk_doc), ""
        if cmd[:3] == ["findmnt", "-rno", "UUID"]:
            return 0, f"{U2}\n", ""
        if cmd[:3] == ["findmnt", "-rno", "SOURCE"]:
            return 0, "/dev/sdb\n", ""
        if cmd[0] == "mount" and "-U" in cmd:
            return 32, "", "simulate -U fallback"
        return 0, "", ""

    adapter._run_cmd = fake_run

    found = adapter._discover_here()
    by_uuid = {d["uuid"]: d for d in found}
    assert by_uuid[U1]["status"] == "EJECTED" and by_uuid[U1]["pool_id"] == "oldpool"
    assert by_uuid[U2]["foreign"] is True and by_uuid[U2]["fs_type"] == "btrfs" and by_uuid[U2]["pool_id"] == "Data"
    assert (
        by_uuid[U3]["foreign"] is True
        and by_uuid[U3]["fs_type"] == "xfs"
        and by_uuid[U3]["md_array"] is True
        and by_uuid[U3]["pool_id"].startswith("Data_")
    )

    # Import foreign btrfs by UUID -> mounted read-only (ro,nosuid,nodev) via /dev/disk/by-uuid fallback
    res = adapter._import_pool_here("Data", fs_type="btrfs", guid=U2)
    assert res["status"] == "imported" and res["read_only"] is True
    assert any(c[:5] == ["mount", "-t", "btrfs", "-o", "ro,nosuid,nodev"] and "-U" in c and U2 in c for c in calls)
    assert any(f"/dev/disk/by-uuid/{U2}" in c for c in calls)
    row = pool_registry.find("Data")
    assert row is not None and row["options"] == "ro" and row["uuid"] == U2

    # Invalid UUID format is rejected
    with pytest.raises(ValueError, match="valid format"):
        adapter._import_pool_here("Bad", fs_type="ext4", guid="--evil-flag")

    # _recorded_pool reports read_only=True, and allow_changes remounts rw,nosuid,nodev and clears "ro"
    monkeypatch.setattr(pool_registry, "is_there", lambda r, run: True)
    pool = adapter._recorded_pool(row, {})
    assert pool.read_only is True
    monkeypatch.setattr(adapter, "resolve_pool", lambda pid: pool)

    allow_res = adapter._allow_changes_here("Data")
    assert allow_res == {"status": "writable", "pool_id": "Data"}
    assert ["mount", "-o", "remount,rw,nosuid,nodev", "--", str(store / "Data")] in calls
    updated_row = pool_registry.find("Data")
    assert updated_row is not None and "ro" not in str(updated_row.get("options") or "").split(",")

    # Calling allow_changes again when already writable returns unchanged
    pool_rw = adapter._recorded_pool(updated_row, {})
    assert pool_rw.read_only is False
    monkeypatch.setattr(adapter, "resolve_pool", lambda pid: pool_rw)
    assert adapter._allow_changes_here("Data") == {"status": "unchanged", "pool_id": "Data"}

    # Remount failure maps raw stderr to plain English
    adapter._run_cmd = lambda cmd: (32, "", "mount: /mnt: permission denied")
    monkeypatch.setattr(adapter, "resolve_pool", lambda pid: pool)
    with pytest.raises(RuntimeError, match="Permission was denied"):
        adapter._allow_changes_here("Data")

    # host_door._imported accepts filesystem UUID for non-ZFS and rejects bad UUID
    kw = {"pool_id": "Data", "fs_type": "xfs", "guid": U3, "target_mount": None, "force": False}
    host_door._imported(kw)
    assert kw["guid"] == U3
    with pytest.raises(ValueError):
        host_door._imported(
            {"pool_id": "Data", "fs_type": "xfs", "guid": "../bad", "target_mount": None, "force": False}
        )


def test_api_storage_import_accepts_filesystem_uuid_guid(client, auth_headers, monkeypatch):
    mock_platform = MagicMock()
    mock_platform.get_capabilities.return_value = MagicMock(can_import_pools=True)
    mock_platform.import_pool.return_value = {
        "status": "imported",
        "pool_id": "media",
        "fs_type": "btrfs",
        "mountpoint": "/mnt/storage/media",
        "read_only": True,
        "message": "Pool 'media' is open for reading.",
    }
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: mock_platform)
    r = client.post(
        "/api/storage/pools/import",
        json={"pool_id": "media", "fs_type": "btrfs", "guid": U2},
        headers=auth_headers,
    )
    assert r.status_code == 200
    assert r.json()["read_only"] is True
    mock_platform.import_pool.assert_called_once_with(pool_id="media", fs_type="btrfs", target_mount=None, guid=U2)


# ==============================================================================
# 3. pool_luks.change_key() on degraded mirrors & active spare
# ==============================================================================


def test_pool_luks_change_key_degraded_mirror_and_active_spare(tmp_path, monkeypatch):
    by_uuid = tmp_path / "by-uuid"
    by_uuid.mkdir()
    monkeypatch.setattr(pool_luks, "BY_UUID", str(by_uuid))
    monkeypatch.setattr(pool_luks, "RUN_DIR", str(tmp_path / "run"))

    # Only U1 and active spare U3 are present; mirror partner U2 is missing/degraded
    (by_uuid / U1).write_text("")
    (by_uuid / U3).write_text("")
    row = {
        "name": "vault",
        "fs_type": "btrfs",
        "profile": "raid1",
        "luks": [U1, U2],
        "luks_copy": {"slot": 1, "uuid": U3},
    }
    seen: list[tuple[list[str], str | None]] = []

    def ok_do(cmd, feed=None, timeout=60):
        seen.append((cmd, feed))
        return 0, "", ""

    res = pool_luks.change_key(row, "OLDKEY", "NEWKEY", ok_do, remove_old=True)
    assert res == {"updated": [U1, U3], "skipped": [U2], "spare_updated": True}
    added_devs = [c[3] for c, _ in seen if c[:2] == ["cryptsetup", "luksAddKey"]]
    removed_devs = [c[3] for c, _ in seen if c[:2] == ["cryptsetup", "luksRemoveKey"]]
    assert added_devs == [str(by_uuid / U1), str(by_uuid / U3)]
    assert removed_devs == [str(by_uuid / U1), str(by_uuid / U3)]

    # remove_key also skips missing U2 cleanly
    seen.clear()
    pool_luks.remove_key(row, "OLDKEY", ok_do)
    assert [c[3] for c, _ in seen] == [str(by_uuid / U1), str(by_uuid / U3)]

    # Rollback when second present target fails luksAddKey
    rb_calls: list[tuple[list[str], str | None]] = []

    def fail_second(cmd, feed=None, timeout=60):
        rb_calls.append((cmd, feed))
        if cmd[:2] == ["cryptsetup", "luksAddKey"] and cmd[3].endswith(U3):
            return 1, "", "IO error"
        return 0, "", ""

    with pytest.raises(RuntimeError):
        pool_luks.change_key(row, "OLDKEY", "NEWKEY", fail_second, remove_old=True)
    assert any(c[:2] == ["cryptsetup", "luksRemoveKey"] and c[3].endswith(U1) and f == "NEWKEY" for c, f in rb_calls)

    # Zero drives present raises clearly
    (by_uuid / U1).unlink()
    (by_uuid / U3).unlink()
    with pytest.raises(RuntimeError, match="None of the pool's drives is here"):
        pool_luks.change_key(row, "OLDKEY", "NEWKEY", ok_do)
    with pytest.raises(RuntimeError, match="None of the pool's drives is here"):
        pool_luks.remove_key(row, "OLDKEY", ok_do)


# ==============================================================================
# 4. Honest USB auto_backup guard on Kiboto OS
# ==============================================================================


def test_usb_auto_backup_guard_on_kiboto_os(client, auth_headers, tmp_path, monkeypatch):
    cfg_file = tmp_path / "usb_copy.json"
    cfg_file.write_text(json.dumps({"offer": True, "auto_backup": True}))
    monkeypatch.setattr(usb_copy, "SETTINGS_FILE", str(cfg_file))
    monkeypatch.setattr(usb_copy.runtime, "managed_host", lambda: True)
    monkeypatch.setattr("backend.api.system.runtime.managed_host", lambda: True)
    monkeypatch.setattr("backend.hardware.usb_mount.unmounted", lambda: [])
    monkeypatch.setattr(usb_copy, "disks", lambda: [])

    assert usb_copy.auto_backup_supported() is False
    caps = usb_copy.capabilities()
    assert caps["auto_backup_supported"] is False
    assert "only mounted when you open them" in caps["auto_backup_reason"]

    # Even if file had auto_backup=True, Kiboto OS reports False
    assert usb_copy.settings() == {"offer": True, "auto_backup": False}

    # Saving offer=False still works, while enabling auto_backup=True fails clearly
    assert usb_copy.save_settings(offer=False) == {"offer": False, "auto_backup": False}
    with pytest.raises(ValueError, match="not available on Kiboto OS"):
        usb_copy.save_settings(auto_backup=True)

    # API GET /api/usb/disks surfaces capability metadata, PUT rejects auto_backup=True with 409
    r_get = client.get("/api/usb/disks", headers=auth_headers)
    assert r_get.status_code == 200
    assert r_get.json()["auto_backup_supported"] is False
    assert r_get.json()["auto_backup_reason"]

    r_put = client.put("/api/usb/settings", json={"auto_backup": True}, headers=auth_headers)
    assert r_put.status_code == 409
    assert "Kiboto OS" in r_put.json()["detail"]

    # Companion (unmanaged) still supports auto_backup
    monkeypatch.setattr(usb_copy.runtime, "managed_host", lambda: False)
    assert usb_copy.capabilities() == {"auto_backup_supported": True, "auto_backup_reason": ""}


# ==============================================================================
# 5. Plain-English error mapping for raw stderr leaks
# ==============================================================================


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Unit systemd-timesyncd.service could not be found.", "not installed"),
        ("Access denied by polkit", "Permission was denied"),
        ("System has not been booted with systemd as init system", "service manager is unavailable"),
        ("Device or resource busy", "busy"),
        ("dbus internal error 0x999", "restart failed"),
    ],
)
def test_host_ntp_maps_raw_stderr_to_plain_english(tmp_path, raw, expected):
    with pytest.raises(RuntimeError) as exc:
        host_ntp.set_servers_here(["pool.ntp.org"], do=lambda cmd: (1, "", raw), conf_dir=str(tmp_path))
    msg = str(exc.value)
    assert expected in msg
    assert "polkit" not in msg and "0x999" not in msg and "Unit systemd-timesyncd.service" not in msg


@pytest.mark.parametrize(
    ("action", "raw", "expected"),
    [
        ("add", "/dev/sdb is part of active pool 'other'", "already in use"),
        ("add", "cannot open 'tank': no such pool", "pool could not be found"),
        ("add", "cannot open '/dev/sdz': no such device", "drive could not be found"),
        ("add", "permission denied opening /dev/sdb", "Permission was denied"),
        ("add", "internal zfs ioctl failure 0x42", "Could not add the auxiliary drive"),
        ("remove", "cannot remove mirror-1: out of space", "cannot be removed right now"),
        ("remove", "internal zfs ioctl failure 0x43", "Could not remove the auxiliary drive"),
    ],
)
def test_zfs_aux_maps_raw_stderr_to_plain_english(action, raw, expected):
    msg = zfs_aux._friendly_zpool_aux_error(action, raw)
    assert expected in msg
    assert "ioctl" not in msg and "/dev/sd" not in msg


def test_zfs_aux_add_and_remove_here_raise_mapped_error(monkeypatch):
    monkeypatch.setattr(
        zfs_aux,
        "plan_here",
        lambda pid, do=None: {
            "read_only": False,
            "can_add_spare": True,
            "min_spare_bytes": 1,
            "drives": [{"path": "/dev/sdb", "size_bytes": 1000}],
        },
    )
    with pytest.raises(RuntimeError, match="already in use"):
        zfs_aux.add_here("tank", "cache", ["/dev/sdb"], do=lambda cmd: (1, "", "vdev is part of active pool 'x'"))

    monkeypatch.setattr(
        zfs_aux,
        "_zpool_status",
        lambda pid, do: (
            "config:\n\n\tNAME        STATE     READ WRITE CKSUM\n"
            "\ttank        ONLINE       0     0     0\n"
            "\t  /dev/sda  ONLINE       0     0     0\n"
            "\tcache\n"
            "\t  /dev/sdb  ONLINE       0     0     0\n"
        ),
    )
    monkeypatch.setattr(zfs_aux, "_is_readonly", lambda pid, do: False)
    with pytest.raises(RuntimeError, match="cannot be removed right now"):
        zfs_aux.remove_here("tank", "/dev/sdb", do=lambda cmd: (1, "", "cannot remove: out of space"))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('Cannot find device "br0"', "could not be found"),
        ("RTNETLINK answers: File exists", "busy or already in use"),
        ("RTNETLINK answers: Operation not permitted", "Permission was denied"),
        ("RTNETLINK weird kernel error 99", "Could not configure the virtual machine network device"),
    ],
)
def test_host_door_vm_tap_maps_raw_ip_stderr(raw, expected, monkeypatch):
    msg = host_door._friendly_ip_error(raw)
    assert expected in msg
    assert "RTNETLINK" not in msg

    monkeypatch.setattr(host_door.os.path, "isdir", lambda p: True)
    monkeypatch.setattr("backend.services.vm_net.is_container_bridge", lambda b: False)
    monkeypatch.setattr(host_door, "_tap_owner", lambda: host_door.USER)
    monkeypatch.setattr(host_door.os.path, "exists", lambda p: False)
    monkeypatch.setattr(
        "backend.proc.run_bounded",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 2, stdout="", stderr=raw),
    )
    with pytest.raises(RuntimeError) as exc:
        host_door._vm_tap("kbt12345678", "br0")
    assert expected in str(exc.value)
    assert "RTNETLINK" not in str(exc.value)


@pytest.mark.parametrize(
    ("action", "raw", "expected"),
    [
        ("mount", "mount: /mnt: /dev/sdb already mounted or mount point busy", "busy or already in use"),
        ("mount", "mount: can't find UUID=abcd", "No matching filesystem was found"),
        ("mount", "wrong fs type, bad option, bad superblock on /dev/sdb", "could not be recognized"),
        ("mount", "mount: permission denied", "Permission was denied"),
        ("mount", "mount: /dev/sdb: Input/output error", "disk read error"),
        ("mount", "kernel ext4_fill_super error -22", "could not be mounted"),
        ("zfs_import", "zfs kernel ioctl fail -5", "could not be imported"),
        ("remount", "remount kernel err -30", "could not be switched to writable mode"),
    ],
)
def test_generic_linux_maps_raw_stderr_to_plain_english(action, raw, expected):
    msg = generic_linux._friendly_storage_error(action, raw, "vault")
    assert expected in msg
    assert "ioctl" not in msg and "ext4_fill_super" not in msg
