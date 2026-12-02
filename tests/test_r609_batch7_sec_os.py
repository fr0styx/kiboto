"""Tests for Batch 7 (r609): fd-pinned app_folders_root, docker elevation policy, UID isolation, boot promotion, LUKS current_key, offline ISO & OVMF_VARS snapshots."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import docker_client, docker_proxy
from backend.hardware.pal import pool_encryption
from backend.services import (
    app_folders_root as afr,
)
from backend.services import (
    boot_environments as be,
)
from backend.services import (
    host_door,
    image_signature,
    user_scripts_door,
    vm_passthrough,
    vm_snapshots,
    vm_unit,
    web_user,
)


def test_app_folders_root_fd_pinned_and_blocks_root_uid_and_symlink_parts(tmp_path, monkeypatch):
    apps = tmp_path / "apps"
    target = apps / "nextcloud" / "db"
    target.mkdir(parents=True)
    backups = tmp_path / "backups"
    backups.mkdir()
    monkeypatch.setattr(afr, "_apps_roots", lambda: [os.path.realpath(apps)])
    monkeypatch.setattr("backend.services.app_backup.get_app_backup_base_dir", lambda: str(backups))

    # _keep_owner never restores uid=0 / gid=0
    info = tarfile.TarInfo("./file.txt")
    info.uid = 0
    info.gid = 0
    info.mode = 0o4755
    cleaned = afr._keep_owner(info, str(target))
    assert cleaned.uid > 0 and cleaned.gid > 0
    assert cleaned.mode == 0o755

    # restore_here rejects symlinked tar part via O_NOFOLLOW
    real_part = backups / "real.root.tar"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        ti = tarfile.TarInfo("./hello.txt")
        ti.size = 5
        ti.uid = 1000
        ti.gid = 1000
        tar.addfile(ti, io.BytesIO(b"hello"))
    real_part.write_bytes(buf.getvalue())

    link_part = backups / "link.root.tar"
    os.symlink(real_part, link_part)
    with pytest.raises(OSError):
        afr.restore_here(str(link_part), str(target))

    # Legitimate restore succeeds using dirfd placement
    res = afr.restore_here(str(real_part), str(target))
    assert res["entries"] == 1
    assert (target / "hello.txt").read_text() == "hello"

    # Intermediate symlink under apps_root is rejected by _open_dir_nofollow
    evil_parent = apps / "evil"
    os.symlink(tmp_path, evil_parent)
    with pytest.raises(OSError):
        afr._open_dir_nofollow(str(apps), os.path.join("evil", "sub"), create=True)


def test_docker_proxy_strict_builtin_profile_image_tag_block_and_door_policy(monkeypatch):
    # Re-tagging an image onto a built-in system repo is refused
    ok, msg, _ = docker_proxy.check_request("POST", "/images/alpine:latest/tag?repo=ollama/ollama&tag=latest", {}, None)
    assert ok is False
    assert "built-in" in msg

    # Built-in image with Privileged / Entrypoint / SYS_ADMIN is rejected under require_ticket=True
    for payload in (
        {"Image": "ollama/ollama:latest", "HostConfig": {"Privileged": True}},
        {"Image": "ollama/ollama:latest", "Entrypoint": ["/bin/sh"], "HostConfig": {"NetworkMode": "host"}},
        {"Image": "openvino/model_server:latest", "HostConfig": {"CapAdd": ["SYS_ADMIN"]}},
    ):
        ok_p, _, _ = docker_proxy.check_request(
            "POST",
            "/containers/create",
            {"x-kiboto-elevated": "1"},
            json.dumps(payload).encode(),
            require_ticket=True,
        )
        assert ok_p is False

    # host_door refuses elevation ticket for arbitrary host-root bind mounts
    bad_body = json.dumps({"Image": "alpine:latest", "HostConfig": {"Binds": ["/etc:/host_etc"]}}).encode()
    with pytest.raises(ValueError, match="denied"):
        host_door._docker_elevation_ticket(
            "POST",
            "/containers/create",
            hashlib.sha256(bad_body).hexdigest(),
            base64.b64encode(bad_body).decode("ascii"),
        )

    # Digest mismatch rejected
    with pytest.raises(ValueError, match="digest"):
        host_door._docker_elevation_ticket(
            "POST",
            "/containers/create",
            "0" * 64,
            base64.b64encode(bad_body).decode("ascii"),
        )

    # Valid container payload gets a single-use ticket
    good_body = json.dumps({"Image": "tailscale/tailscale:latest", "HostConfig": {"NetworkMode": "host"}}).encode()
    res = host_door._docker_elevation_ticket(
        "POST",
        "/containers/create",
        hashlib.sha256(good_body).hexdigest(),
        base64.b64encode(good_body).decode("ascii"),
    )
    assert res["ticket"]

    # docker_client helper mints ticket through door when available
    monkeypatch.setattr("backend.door.available", lambda: True)
    monkeypatch.setattr(
        "backend.door.call", lambda op, **kw: {"ticket": "t.1.sig"} if op == "docker.elevation_ticket" else {}
    )
    assert docker_client._request_elevation_ticket("POST", "/containers/create", good_body) == "t.1.sig"


def test_uid_isolation_private_pids_and_vm_runtime_user(tmp_path, monkeypatch):
    cmd = user_scripts_door.unit_command(
        {"id": "s2", "name": "Backup", "timeout_min": 5, "body": "#!/bin/sh\necho ok"},
        "/var/lib/kiboto-door/scripts/s2/script",
        "kiboto-script",
        str(tmp_path),
    )
    assert "PrivatePIDs=yes" in cmd
    assert "User=kiboto-script" in cmd

    # vm_passthrough._vm_runtime_user picks kiboto-vm when web_user is on and user exists
    monkeypatch.setattr(web_user, "is_on", lambda: True)
    monkeypatch.setattr("pwd.getpwnam", lambda name: SimpleNamespace(pw_name=name))
    assert vm_passthrough._vm_runtime_user() == vm_unit.VM_USER

    # Fallback to kiboto when kiboto-vm does not exist
    def missing(_name):
        raise KeyError("nope")

    monkeypatch.setattr("pwd.getpwnam", missing)
    assert vm_passthrough._vm_runtime_user() == web_user.USER


def test_promote_copy_guards_separate_boot_rewrites_rollback_fstab_and_runs_update_grub(tmp_path, monkeypatch):
    # Separate /boot (menu_entries=False) must refuse promotion
    with pytest.raises(ValueError, match="separate partition"):
        be.promote_copy(
            "@kiboto-pre-20261201-010203",
            layout={"root_fs": "btrfs", "root_source": "/dev/sda2", "menu_entries": False},
        )

    top = tmp_path / "top"
    snap_name = "@kiboto-pre-20261201-010203"
    cur = top / "@rootfs"
    snap = top / snap_name
    (cur / "etc").mkdir(parents=True)
    (cur / "etc" / "fstab").write_text("UUID=abc / btrfs subvol=@rootfs 0 0\n", encoding="utf-8")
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
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    calls: list[list[str]] = []

    def fake_run(cmd):
        calls.append(list(cmd))
        if len(cmd) >= 5 and cmd[1:3] == ["subvolume", "snapshot"]:
            src, dst = Path(cmd[-2]), Path(cmd[-1])
            dst.mkdir(parents=True, exist_ok=True)
            (dst / "etc" / "kiboto").mkdir(parents=True, exist_ok=True)
            (dst / "etc" / "fstab").write_text((src / "etc" / "fstab").read_text(encoding="utf-8"), encoding="utf-8")
            (dst / "etc" / "kiboto" / "boot-env.json").write_text("{}", encoding="utf-8")
        if cmd[0] == "blkid":
            return SimpleNamespace(returncode=0, stdout="1111-2222\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(be, "TOP_LOCK", str(tmp_path / "be.lock"))
    res = be.promote_copy(
        snap_name,
        layout={"root_fs": "btrfs", "root_source": "/dev/sda2", "root_subvol": "@rootfs", "menu_entries": True},
        run_fn=fake_run,
        top=str(top),
        grub_script_path=str(grub_out),
        data_dir=str(data_dir),
        now=1700001000,
    )
    assert res["ok"] is True
    assert ["update-grub"] in calls
    bk_name = res["previous_saved_as"]
    assert f"subvol={bk_name}" in (top / bk_name / "etc" / "fstab").read_text(encoding="utf-8")
    assert (data_dir / be.STATUS_NAME).exists()


def test_luks_current_key_wiring_offline_bundle_and_ovmf_vars_snapshot(tmp_path, monkeypatch):
    # 1) rotate_key forwards current_key through door.via
    seen: list[tuple] = []
    monkeypatch.setattr(
        pool_encryption.door,
        "via",
        lambda op, fn, **kw: seen.append((op, kw)) or {"status": "rotated"},
    )
    pool_encryption.rotate_key("tank", current_key="AAAA-BBBB")
    assert seen == [("storage.rotate_pool_key", {"pool_id": "tank", "current_key": "AAAA-BBBB"})]
    assert "current_key" in host_door.OPERATIONS["storage.rotate_pool_key"].args

    # 2) image_signature.verify_image supports local offline bundle_path
    import importlib

    real_sig = importlib.reload(image_signature)
    missing_res = real_sig.verify_image("sha256:" + "a" * 64, bundle_path=str(tmp_path / "missing.json"))
    assert missing_res.ok is False and "offline signature bundle" in missing_res.reason

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(real_sig, "_verifier", lambda: object())
    monkeypatch.setattr(
        image_signature,
        "verify_bundle",
        lambda b, d, v, t: "https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/v2.2.0",
    )
    ok_res = real_sig.verify_image("sha256:" + "a" * 64, tags_only=True, bundle_path=str(bundle_file))
    assert ok_res.ok is True

    # 3) vm_snapshots._default_qemu_img takes the snapshot on OVMF_VARS.qcow2 too (first, so a
    #    failure there makes nothing), from the machine's folder it is given
    disk = tmp_path / "disk.qcow2"
    ovmf = tmp_path / "OVMF_VARS.qcow2"
    disk.write_bytes(b"d")
    ovmf.write_bytes(b"v")
    snap_cmds: list[list[str]] = []
    monkeypatch.setattr("backend.machine_key.run", lambda cmd: snap_cmds.append(list(cmd)) or (0, "", ""))
    vm_snapshots._default_qemu_img("-c", "snap1", str(disk), str(ovmf))
    assert len(snap_cmds) == 2
    assert snap_cmds[0][-1] == str(ovmf)
    assert snap_cmds[1][-1] == str(disk)

    # 4) install.sh offline flags and syntax check
    install_sh = (Path(__file__).resolve().parents[1] / "packaging" / "install.sh").read_text(encoding="utf-8")
    assert "Dir::Etc::sourcelist=" in install_sh
    assert "loaded_ref" in install_sh
    assert "--offline --bundle" in install_sh
    assert "require-elevation-ticket" in install_sh
    res_sh = subprocess.run(
        ["sh", "-n", str(Path(__file__).resolve().parents[1] / "packaging" / "install.sh")], check=False
    )
    assert res_sh.returncode == 0


def test_batch7_diffcov_helpers_dirfd_copy_sandbox_users_and_payload_validation(tmp_path, monkeypatch):
    # 1) _copy_into_dirfd + _unlink_in_dirfd cover files, subdirectories, and symlinks
    src_dir = tmp_path / "src"
    (src_dir / "nested").mkdir(parents=True)
    (src_dir / "nested" / "f.txt").write_text("data", encoding="utf-8")
    os.symlink("f.txt", src_dir / "nested" / "ln")
    dst_dir = tmp_path / "dst"
    dst_dir.mkdir()
    dst_fd = os.open(dst_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        afr._copy_into_dirfd(str(src_dir / "nested"), dst_fd, "nested")
        assert (dst_dir / "nested" / "f.txt").read_text(encoding="utf-8") == "data"
        assert os.path.islink(dst_dir / "nested" / "ln")
        afr._unlink_in_dirfd(dst_fd, "nested")
        assert not (dst_dir / "nested").exists()
    finally:
        os.close(dst_fd)

    # 2) web_user._ensure_sandbox_users provisions kiboto-vm, kiboto-script, /run/kiboto-vms, and tmpfiles
    vm_run = tmp_path / "run-vms"
    tmpfiles = tmp_path / "tmpfiles.d" / "kiboto-vms.conf"
    vm_data = tmp_path / "vms"
    vm_data.mkdir()
    cmds: list[list[str]] = []

    def fake_do(cmd, timeout=60):
        cmds.append(list(cmd))
        if cmd[:2] == ["id", "-u"]:
            return 1, ""
        return 0, ""

    monkeypatch.setattr(web_user, "VM_RUN_DIR", str(vm_run))
    monkeypatch.setattr(web_user, "VM_TMPFILES", str(tmpfiles))
    monkeypatch.setattr(web_user, "_vm_folders", lambda _d: [str(vm_data)])
    web_user._ensure_sandbox_users(fake_do, str(tmp_path), on_host=True)
    assert any(c[0] == "useradd" and web_user.VM_USER in c for c in cmds)
    assert any(c[0] == "useradd" and web_user.SCRIPT_USER in c for c in cmds)
    assert any(c[0] == "setfacl" and f"u:{web_user.VM_USER}:rwX" in c for c in cmds)
    assert tmpfiles.exists() and str(vm_run) in tmpfiles.read_text(encoding="utf-8")

    # 3) docker_proxy.validate_elevation_payload edge cases
    assert docker_proxy.validate_elevation_payload("POST", "/../bad", b"{}")[0] is False
    assert docker_proxy.validate_elevation_payload("POST", "/swarm/init", b"{}")[0] is False
    assert docker_proxy.validate_elevation_payload("POST", "/containers/create", b"not-json")[0] is False
    assert docker_proxy.validate_elevation_payload("POST", "/containers/create", b"[]")[0] is False
    assert docker_proxy.validate_elevation_payload("POST", "/containers/create", b"")[0] is False
