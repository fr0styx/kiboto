"""Tests for Batch 5.1 (r576): OS boot environments, mirrored LUKS preseed, and offline ISO support."""

from __future__ import annotations

import pathlib
import subprocess

from backend.services import boot_environments as be


def test_detect_root_layout_variants():
    zfs = be.detect_root_layout(
        mounts_text="rpool/ROOT/kiboto / zfs rw,xattr,noacl 0 0\n",
        mdstat_text="",
    )
    assert zfs["root_fs"] == "zfs"
    assert zfs["supports_boot_envs"] is True
    assert zfs["encrypted_root"] is False

    luks_md = be.detect_root_layout(
        mounts_text="/dev/mapper/kiboto--vg-root / btrfs rw,relatime 0 0\n",
        mdstat_text="Personalities : [raid1]\nmd0 : active raid1 nvme0n1p2[0] nvme1n1p2[1]\n",
    )
    assert luks_md["root_fs"] == "btrfs"
    assert luks_md["encrypted_root"] is True
    assert luks_md["mirrored"] is True
    assert luks_md["supports_boot_envs"] is True

    ext4 = be.detect_root_layout(
        mounts_text="/dev/sda2 / ext4 rw,relatime 0 0\n",
        mdstat_text="",
    )
    assert ext4["root_fs"] == "ext4"
    assert ext4["supports_boot_envs"] is False
    assert ext4["mirrored"] is False


def test_zfs_boot_environment_create_list_and_prune():
    cmds: list[list[str]] = []

    def fake_run(cmd: list[str]):
        cmds.append(cmd)
        if "list" in cmd:
            lines = "\n".join(
                f"rpool/ROOT/kiboto@kiboto-pre-v2.0.{i}-20261129-00000{i}\t2026-11-29 00:00:0{i}"
                for i in range(6, 0, -1)
            )
            return subprocess.CompletedProcess(cmd, 0, stdout=lines + "\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    layout = {"root_fs": "zfs", "root_source": "rpool/ROOT/kiboto", "supports_boot_envs": True}
    res = be.create_pre_upgrade_snapshot("v2.1.0", layout=layout, run_fn=fake_run, now=1764374400.0)
    assert res["ok"] is True
    assert res["fs"] == "zfs"
    assert res["name"].startswith("kiboto-pre-v2.1.0-")
    assert len(res["pruned"]) == 1
    assert any("snapshot" in c for c in cmds)
    assert any("destroy" in c for c in cmds)


def test_btrfs_boot_environment_create_list_prune_and_ext4_skip(tmp_path):
    snap_dir = tmp_path / ".snapshots"
    snap_dir.mkdir()
    for i in range(1, 7):
        (snap_dir / f"kiboto-pre-v2.0.{i}-20261129-00000{i}").mkdir()

    cmds: list[list[str]] = []

    def fake_run(cmd: list[str]):
        cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    layout = {"root_fs": "btrfs", "root_source": "/dev/nvme0n1p2", "supports_boot_envs": True}
    res = be.create_pre_upgrade_snapshot(
        "v2.1.0",
        layout=layout,
        run_fn=fake_run,
        btrfs_snap_dir=str(snap_dir),
        now=1764374400.0,
    )
    assert res["ok"] is True
    assert res["fs"] == "btrfs"
    assert len(res["pruned"]) == 1
    assert any("subvolume" in c and "snapshot" in c for c in cmds)
    assert any("delete" in c for c in cmds)

    ext4_res = be.create_pre_upgrade_snapshot("v2.1.0", layout={"root_fs": "ext4", "supports_boot_envs": False})
    assert ext4_res["ok"] is False and ext4_res["skipped"] is True


def test_boot_environments_api_and_iso_packaging_assets(client, auth_headers, tmp_path):
    cache = tmp_path / "offline"
    cache.mkdir()
    st = be.boot_environment_status(
        layout={
            "root_fs": "ext4",
            "root_source": "/dev/sda2",
            "mirrored": False,
            "encrypted_root": False,
            "supports_boot_envs": False,
        },
        offline_cache_dir=str(cache),
    )
    assert st["offline_cache_present"] is True
    assert st["snapshots"] == []

    r = client.get("/api/system/machine/boot-environments", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert "root_fs" in body and "supports_boot_envs" in body

    root = pathlib.Path(__file__).resolve().parents[1]
    preseed = (root / "packaging/image/preseed-mirror-luks.cfg").read_text(encoding="utf-8")
    build_sh = (root / "packaging/image/build-image.sh").read_text(encoding="utf-8")
    late_sh = (root / "packaging/image/late.sh").read_text(encoding="utf-8")
    assert "partman-auto/method string crypto" in preseed
    assert "KIBOTO_OFFLINE_DIR" in build_sh
    assert "preseed-mirror-luks.cfg" in build_sh
    assert "/cdrom/kiboto/offline" in late_sh
