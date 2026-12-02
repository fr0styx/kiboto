"""Tests for Batch 2 (r603): ADR-0006 containment, docker_proxy tickets, firewall CGNAT scope, and storage hardening."""

import json
import os
import stat
from types import SimpleNamespace

import pytest

from backend import docker_proxy
from backend.hardware.pal import pool_encryption, pool_luks
from backend.services import app_folders_root, firewall, user_scripts_door, vm_unit, web_user


def test_vm_and_script_units_enforce_proc_and_door_isolation(tmp_path):
    assert "ProtectProc=invisible" in vm_unit.HARDENING
    assert "ProcSubset=pid" in vm_unit.HARDENING
    # the data folder is hidden per machine (all of it, or all but the machine's own folders in it)
    assert vm_unit.data_props(["/usr/bin/qemu-system-x86_64"], "/mnt/pool/vms/x/qemu.log", str(tmp_path)) == [
        f"InaccessiblePaths=-{os.path.realpath(tmp_path)}"
    ]
    assert "InaccessiblePaths=-/run/kiboto-door" in vm_unit.HARDENING

    sock_dir = vm_unit.vm_socket_dir("vm-iso-1")
    assert os.path.isdir(sock_dir)
    assert stat.S_IMODE(os.stat(sock_dir).st_mode) == 0o700
    assert vm_unit.stop_socket("vm-iso-1").startswith(sock_dir)

    cmd = user_scripts_door.unit_command(
        {"id": "s1", "name": "Test", "timeout_min": 5, "body": "#!/bin/sh\necho hi"},
        "/run/kiboto-scripts/s1/run.sh",
        "kiboto",
        str(tmp_path),
    )
    assert "ProtectProc=invisible" in cmd
    assert "ProcSubset=pid" in cmd

    sysctl_file = tmp_path / "90-kiboto-yama.conf"
    calls = []
    assert web_user.ensure_ptrace_scope(str(sysctl_file), do=lambda c: calls.append(c) or (0, ""))
    assert "kernel.yama.ptrace_scope = 1" in sysctl_file.read_text()
    assert calls == [["sysctl", "-w", "kernel.yama.ptrace_scope=1"]]


def test_chown_app_dir_rejects_root_and_uses_fchown(tmp_path, monkeypatch):
    apps_dir = tmp_path / "apps"
    target = apps_dir / "immich" / "data"
    target.mkdir(parents=True)
    monkeypatch.setattr(app_folders_root, "_apps_roots", lambda: [os.path.realpath(apps_dir)])

    with pytest.raises(ValueError, match="non-root"):
        app_folders_root.chown_app_dir_here(str(target), 0, 1000)

    fchown_calls = []
    monkeypatch.setattr(app_folders_root.os, "fchown", lambda fd, u, g: fchown_calls.append((u, g)))
    res = app_folders_root.chown_app_dir_here(str(target), 1000, 1000)
    assert res["uid"] == 1000
    assert fchown_calls == [(1000, 1000)]

    # Client wrapper falls back to host_door on PermissionError
    door_calls = []
    from backend import door

    monkeypatch.setattr(door.os, "chown", lambda *_a: (_ for _ in ()).throw(PermissionError("denied")))
    monkeypatch.setattr(door, "available", lambda: True)
    monkeypatch.setattr(door, "call", lambda op, **kw: door_calls.append((op, kw)) or {"ok": True})
    assert door.chown_app_dir(str(target), 1000, 1000) is True
    assert door_calls[0][0] == "apps.chown_app_dir"


def test_docker_proxy_single_use_tickets_and_builtin_profile():
    body = json.dumps({"Image": "alpine:latest", "HostConfig": {"Privileged": True}}).encode()
    # With require_ticket=True, static X-Kiboto-Elevated alone is rejected for arbitrary images
    ok, msg, _ = docker_proxy.check_request(
        "POST", "/containers/create", {"x-kiboto-elevated": "1"}, body, require_ticket=True
    )
    assert not ok
    assert "confirmation" in msg

    # Mint a single-use ticket bound to method, path, and body
    ticket = docker_proxy.mint_elevation_ticket("POST", "/containers/create", body)
    ok2, _, _ = docker_proxy.check_request(
        "POST",
        "/containers/create",
        {"x-kiboto-elevation-ticket": ticket},
        body,
        require_ticket=True,
    )
    assert ok2 is True

    # Replay of the same ticket must fail
    ok3, _, _ = docker_proxy.check_request(
        "POST",
        "/containers/create",
        {"x-kiboto-elevation-ticket": ticket},
        body,
        require_ticket=True,
    )
    assert ok3 is False

    # Built-in GPU/VPN image without forbidden host mounts is allowed under require_ticket
    builtin_body = json.dumps(
        {"Image": "openvino/model_server:latest", "HostConfig": {"Devices": [{"PathOnHost": "/dev/accel/accel0"}]}}
    ).encode()
    ok4, _, _ = docker_proxy.check_request(
        "POST", "/containers/create", {"x-kiboto-elevated": "1"}, builtin_body, require_ticket=True
    )
    assert ok4 is True

    # Built-in image attempting to mount docker.sock is still rejected without a ticket
    bad_builtin = json.dumps(
        {
            "Image": "openvino/model_server:latest",
            "HostConfig": {"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]},
        }
    ).encode()
    ok5, _, _ = docker_proxy.check_request(
        "POST", "/containers/create", {"x-kiboto-elevated": "1"}, bad_builtin, require_ticket=True
    )
    assert ok5 is False


def test_firewall_scopes_cgnat_to_mesh_interfaces():
    rules = firewall.ruleset({"enabled": True, "outside": {}}, onlink=())
    assert "100.64.0.0/10" not in firewall.LAN4
    assert 'iifname { "tailscale*", "wt*" } ip saddr 100.64.0.0/10 accept  # mesh VPN peers' in rules
    assert 'ct status dnat iifname { "tailscale*", "wt*" } ip saddr 100.64.0.0/10 accept' in rules
    assert firewall.is_home("100.64.1.5") is True


def test_pool_encryption_per_pool_mount_and_luks_rollback(tmp_path, monkeypatch):
    cmds = []

    def fake_do(cmd, feed=None):
        cmds.append(cmd)
        if cmd[:3] == ["zfs", "list", "-H"]:
            return 0, "tank\tno\ton\ntank/photos\tyes\ton\ntank/docs\tno\ton\n", ""
        return 0, "", ""

    pool_encryption._mount_zfs_pool_datasets("tank", fake_do)
    assert ["zfs", "mount", "tank"] in cmds
    assert ["zfs", "mount", "tank/docs"] in cmds
    assert ["zfs", "mount", "tank/photos"] not in cmds
    assert not any(c == ["zfs", "mount", "-a"] for c in cmds)

    # LUKS mid-loop failure rolls back luksAddKey on already-updated drives
    monkeypatch.setattr(pool_luks, "RUN_DIR", str(tmp_path))
    luks_cmds = []

    def failing_luks(cmd, feed=None):
        luks_cmds.append((cmd, feed))
        if cmd[:2] == ["cryptsetup", "luksAddKey"] and "22222222" in cmd[3]:
            return 1, "", "disk error"
        return 0, "", ""

    row = {"name": "vault", "luks": ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"]}
    with pytest.raises(RuntimeError):
        pool_luks.change_key(row, "old-key", "new-key", failing_luks)
    assert any(
        c[0][:2] == ["cryptsetup", "luksRemoveKey"] and "11111111" in c[0][3] and c[1] == "new-key" for c in luks_cmds
    )


def test_disks_legacy_smartctl_fallback_uses_smart_read(monkeypatch):
    from backend.hardware import disks

    calls = []

    def fake_smart_run(args, timeout=8):
        calls.append(args)
        if "-j" in args:
            return SimpleNamespace(returncode=1, stdout="", stderr="unrecognized option '-j'")
        return SimpleNamespace(returncode=2, stdout="Device is in STANDBY mode", stderr="")

    monkeypatch.setattr(disks.smart_read, "run", fake_smart_run)
    monkeypatch.setattr(disks, "virtual_disk", lambda *_a: False)
    disks.poll_disk_smart("sda", False)
    assert len(calls) == 2
    assert "-j" in calls[0]
    assert "-j" not in calls[1]


def test_docker_proxy_ticket_key_persistence_and_edge_rejections(tmp_path, monkeypatch):
    from backend import docker_proxy

    key_file = tmp_path / "elevation.key"
    monkeypatch.setattr(docker_proxy, "TICKET_KEY_PATH", str(key_file))
    k1 = docker_proxy._ticket_key()
    assert len(k1) == 32 and key_file.exists()
    k2 = docker_proxy._ticket_key()
    assert k1 == k2

    assert not docker_proxy.verify_elevation_ticket("", "POST", "/containers/create", b"{}")
    assert not docker_proxy.verify_elevation_ticket("bad.format", "POST", "/containers/create", b"{}")
    assert not docker_proxy.verify_elevation_ticket("notanint.12345678.sig", "POST", "/containers/create", b"{}")
    assert not docker_proxy.verify_elevation_ticket("100.12345678.sig", "POST", "/containers/create", b"{}")
    assert not docker_proxy.verify_elevation_ticket("9999999999.short.sig", "POST", "/containers/create", b"{}")

    docker_proxy._USED_TICKET_NONCES["stale_nonce_00"] = 1.0
    t = docker_proxy.mint_elevation_ticket("POST", "/containers/create", b"{}")
    parts = t.split(".")
    bad_sig = f"{parts[0]}.{parts[1]}.{'0' * 64}"
    assert not docker_proxy.verify_elevation_ticket(bad_sig, "POST", "/containers/create", b"{}")
    assert "stale_nonce_00" not in docker_proxy._USED_TICKET_NONCES

    assert not docker_proxy._is_builtin_elevated_profile(
        "/images/create", {"Image": "tailscale/tailscale"}, ["net=host"]
    )
    assert not docker_proxy._is_builtin_elevated_profile("/containers/create", {"Image": "ubuntu:latest"}, ["net=host"])


def test_vm_unit_socket_dir_and_user_selection_and_door_ops(tmp_path, monkeypatch):
    import os
    import pwd
    from types import SimpleNamespace

    import pytest

    from backend.services import app_folders_root, host_door, vm_unit, web_user

    monkeypatch.setattr(vm_unit, "VM_RUN_DIR", str(tmp_path / "vms"))
    (tmp_path / "vms").mkdir()
    d = vm_unit.vm_socket_dir("vm_alpha1")
    assert d.endswith("/vm_alpha1") and os.path.isdir(d)
    with pytest.raises(ValueError):
        vm_unit.vm_socket_dir("../escape")

    calls = []
    monkeypatch.setattr(web_user, "is_on", lambda: True)
    monkeypatch.setattr(pwd, "getpwnam", lambda name: SimpleNamespace(pw_name=name))

    def fake_run(cmd, timeout=30):
        calls.append(cmd)
        if cmd[:2] == ["systemctl", "show"]:
            return SimpleNamespace(returncode=0, stdout="12345\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    vm_unit.start_here(
        "vm_alpha1",
        ["/usr/bin/qemu-system-x86_64", "-version"],
        str(tmp_path / "vm.log"),
        run=fake_run,
        find=lambda n: "/usr/bin/" + n,
        user="",
        here=lambda: str(tmp_path),
    )
    assert any("--uid=kiboto-vm" in arg for cmd in calls for arg in cmd)

    monkeypatch.setattr(host_door, "DATA_DIR", str(tmp_path))
    tk = host_door._docker_elevation_ticket("POST", "/containers/create", "abc")
    assert "ticket" in tk and "." in tk["ticket"]

    called = {}
    monkeypatch.setattr(
        app_folders_root,
        "chown_app_dir_here",
        lambda path, uid, gid: called.update(path=path, uid=uid, gid=gid) or {"ok": True},
    )
    assert host_door._app_folders("chown_app_dir_here")(path="/data/app", uid=1000, gid=1000) == {"ok": True}
    assert called == {"path": "/data/app", "uid": 1000, "gid": 1000}


def test_pool_encryption_mount_datasets_handles_errors():
    from backend.hardware.pal import pool_encryption

    # zfs list failure falls back to mounting pool root and logs on failure
    pool_encryption._mount_zfs_pool_datasets("tank", lambda cmd, **kw: (1, "", "err"))

    # already-mounted and malformed lines skipped; mount failure logged cleanly
    def fake_do(cmd, **kw):
        if cmd[1] == "list":
            return (
                0,
                "badline\ntank\tno\ton\ntank/photos\tyes\ton\ntank/off\tno\toff\n",
                "",
            )
        return (1, "", "busy")

    pool_encryption._mount_zfs_pool_datasets("tank", fake_do)
