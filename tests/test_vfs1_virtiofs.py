"""vfs-1: folders shared with new machines over virtiofs.

- QEMU's command: a machine made for virtiofs gets a vhost-user-fs device per folder and its memory
  shared (memfd); a machine made before keeps 9p and no shared memory; a folder whose virtiofsd did
  not come up (none installed) goes over 9p and the machine says so.
- The root service's one new operation (vm.virtiofs_start): only a folder that is its own real path
  inside the storage folders (no `..`, no link on the way, not Kiboto's data folder), a machine id and
  a folder number; virtiofsd in a unit of its own as the machines' user; callers the door does not
  know are refused before any operation.
- New machines: virtiofs when this NAS can and an administrator makes them, else 9p; existing ones are
  never rewritten.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import types

import pytest
from fastapi import HTTPException

from backend import config
from backend.auth import AuthenticatedPrincipal
from backend.services import host_door, vm_host, vm_qemu, vm_store, vm_unit, vm_usb, vm_virtiofs
from tests.vmr_helpers import rec

ADMIN = AuthenticatedPrincipal(username="sam", scopes=["system:config", "vms:manage"])
MAKER = AuthenticatedPrincipal(username="den", scopes=["vms:manage"])  # makes machines, not an administrator


@pytest.fixture
def storage(monkeypatch, tmp_path):
    """A storage root with a shared folder in it; the share roots are only this one."""
    root = tmp_path / "storage"
    (root / "media").mkdir(parents=True)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [os.path.realpath(root)])
    return os.path.realpath(root)


@pytest.fixture
def vid():
    """A machine id of this test's own: socket folders are shared by every test worker on the machine."""
    import uuid

    vm_id = f"vm-{uuid.uuid4().hex[:10]}"
    yield vm_id
    vm_unit.drop_socket_dir(vm_id)


@pytest.fixture
def room(monkeypatch):
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)


def _cmd(tmp_path, monkeypatch, **fields):
    monkeypatch.setattr(vm_usb, "plugged", lambda *_a, **_kw: [])  # never the real USB bus
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"q")
    vm = rec("vm-f1", "Den", **fields)
    cmd = vm_qemu._build_qemu_cmd(
        qemu_bin="/usr/bin/qemu-system-x86_64",
        vm_id="vm-f1",
        vm_dir=str(tmp_path),
        target_vm=vm,
        ram_mb=2048,
        has_kvm=False,
        disk_path=str(disk),
        vnc_display=3,
        sock_path=str(tmp_path / "serial.sock"),
        qmp_path=str(tmp_path / "qmp.sock"),
        qga_path=str(tmp_path / "qga.sock"),
        use_bridge=False,
        bridge_name="nat",
        bridge_helper="/usr/lib/qemu/qemu-bridge-helper",
        tap="",
        mac="52:54:00:12:34:56",
    )
    return cmd, vm


def _shares(storage, ro=False):
    return [{"host_path": os.path.join(storage, "media"), "mount_tag": "media", "mode": "ro" if ro else "rw"}]


# ---- QEMU's command for new and existing machines ----


def test_a_virtiofs_machine_gets_the_device_and_shared_memory(storage, tmp_path, monkeypatch):
    started = []

    def start(vm_id, index, folder, read_only, qemu_bin=""):
        started.append((vm_id, index, folder, read_only, qemu_bin))
        return f"/run/kiboto-vms/{vm_id}/fs{index}.sock"

    monkeypatch.setattr(vm_virtiofs, "start", start)
    cmd, vm = _cmd(tmp_path, monkeypatch, folder_sharing="virtiofs", host_shares=_shares(storage, ro=True))
    assert started == [("vm-f1", 0, os.path.join(storage, "media"), True, "/usr/bin/qemu-system-x86_64")]
    assert "socket,id=vfs0,path=/run/kiboto-vms/vm-f1/fs0.sock" in cmd
    assert "vhost-user-fs-pci,queue-size=1024,chardev=vfs0,tag=media" in cmd
    assert "memory-backend-memfd,id=kbmem,size=2048M,share=on" in cmd and "node,memdev=kbmem" in cmd
    assert cmd[cmd.index("-m") + 1] == "2048"
    assert not any("virtio-9p" in a or a == "-fsdev" for a in cmd)
    assert vm["shares_fell_back"] is False


def test_a_machine_made_before_keeps_9p_and_no_shared_memory(storage, tmp_path, monkeypatch):
    monkeypatch.setattr(vm_virtiofs, "start", lambda *a, **k: pytest.fail("no virtiofsd for a 9p machine"))
    for fields in ({}, {"folder_sharing": "9p"}):
        cmd, vm = _cmd(tmp_path, monkeypatch, host_shares=_shares(storage), **fields)
        assert "virtio-9p-pci,fsdev=fsdev0,mount_tag=media" in cmd
        assert any(a.startswith("local,id=fsdev0,path=") and "readonly=off" in a for a in cmd)
        assert not any("memory-backend" in a or "vhost-user-fs" in a for a in cmd) and "-numa" not in cmd
        assert "shares_fell_back" not in vm


def test_a_virtiofs_machine_without_folders_gets_no_shared_memory(tmp_path, monkeypatch):
    cmd, vm = _cmd(tmp_path, monkeypatch, folder_sharing="virtiofs")
    assert not any("memory-backend" in a for a in cmd) and vm["shares_fell_back"] is False


def test_without_virtiofsd_the_folders_go_over_9p_and_the_machine_says_so(storage, tmp_path, monkeypatch):
    """No virtiofsd on this NAS (the tests' own conftest points at none): the real start says no."""
    assert vm_virtiofs.program() == "" and not vm_virtiofs.host_supports("/usr/bin/qemu-system-x86_64")
    cmd, vm = _cmd(tmp_path, monkeypatch, folder_sharing="virtiofs", host_shares=_shares(storage))
    assert "virtio-9p-pci,fsdev=fsdev0,mount_tag=media" in cmd
    assert not any("memory-backend" in a or "vhost-user-fs" in a for a in cmd)
    assert vm["shares_fell_back"] is True
    assert "shares_fell_back" in __import__("backend.api.vms", fromlist=["_START_KEEPS"])._START_KEEPS
    # a refused VLAN's adapter is shown "not on its network now" only if the start keeps it too
    assert "more_nics_fell_back" in __import__("backend.api.vms", fromlist=["_START_KEEPS"])._START_KEEPS


def test_one_folder_that_did_not_come_up_goes_over_9p_beside_a_virtiofs_one(storage, tmp_path, monkeypatch):
    (tmp_path / "storage" / "docs").mkdir()
    shares = [*_shares(storage), {"host_path": os.path.join(storage, "docs"), "mount_tag": "a very long tag " * 4}]
    monkeypatch.setattr(vm_virtiofs, "start", lambda vm_id, i, *a, **k: "/run/x/fs0.sock" if i == 0 else "")
    cmd, vm = _cmd(tmp_path, monkeypatch, folder_sharing="virtiofs", host_shares=shares)
    assert "vhost-user-fs-pci,queue-size=1024,chardev=vfs0,tag=media" in cmd
    assert any(a.startswith("virtio-9p-pci,fsdev=fsdev1,") for a in cmd)
    assert "memory-backend-memfd,id=kbmem,size=2048M,share=on" in cmd and vm["shares_fell_back"] is True


def test_device_and_memory_arguments():
    tag = "x" * 50
    assert vm_virtiofs.qemu_args(2, "/s.sock", tag)[3].endswith("tag=" + "x" * vm_virtiofs.TAG_MAX)
    assert vm_virtiofs.memory_args(["q", "-m", "4096"]) == [
        "-object",
        "memory-backend-memfd,id=kbmem,size=4096M,share=on",
        "-numa",
        "node,memdev=kbmem",
    ]


# ---- what this NAS can do ----


def _program(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)
    return str(path)


def test_host_support_needs_virtiofsd_and_a_new_enough_qemu(tmp_path, monkeypatch):
    new = _program(tmp_path, "qemu-new", "print('QEMU emulator version 10.0.2 (Debian 1:10.0.2+ds-1)')")
    old = _program(tmp_path, "qemu-old", "print('QEMU emulator version 4.2.1')")
    odd = _program(tmp_path, "qemu-odd", "print('no version here')")
    vm_virtiofs.qemu_version.cache_clear()
    try:
        assert vm_virtiofs.qemu_version(new) == (10, 0) and vm_virtiofs.qemu_version(old) == (4, 2)
        assert vm_virtiofs.qemu_version(odd) is None
        assert vm_virtiofs.qemu_version(str(tmp_path / "missing")) is None
        assert not vm_virtiofs.host_supports(new)  # no virtiofsd
        monkeypatch.setattr(vm_virtiofs, "program", lambda: "/usr/libexec/virtiofsd")
        assert vm_virtiofs.host_supports(new) and not vm_virtiofs.host_supports(old)
        assert not vm_virtiofs.host_supports(odd)
    finally:
        vm_virtiofs.qemu_version.cache_clear()


def test_only_a_root_owned_virtiofsd_nobody_else_can_change_counts(tmp_path, monkeypatch):
    mine = tmp_path / "virtiofsd"
    mine.write_text("")
    mine.chmod(0o755)
    real_stat = os.stat
    owner = {"uid": 0, "mode": 0o100755}

    def fake_stat(path, *a, **k):
        st = real_stat(path, *a, **k)
        if str(path) == str(mine):
            return types.SimpleNamespace(st_mode=owner["mode"], st_uid=owner["uid"])
        return st

    monkeypatch.setattr(os, "stat", fake_stat)
    paths = (str(tmp_path / "missing"), str(mine))
    assert vm_virtiofs.program(paths) == os.path.realpath(mine)
    owner["mode"] = 0o100775  # the group may change it
    assert vm_virtiofs.program(paths) == ""
    owner.update(mode=0o100755, uid=1000)  # not root's
    assert vm_virtiofs.program(paths) == ""


# ---- new machines ----


def test_how_a_new_machine_shares_folders():
    assert vm_virtiofs.for_new(None, admin=True, supported=True) == "virtiofs"
    assert vm_virtiofs.for_new("auto", admin=True, supported=False) == "9p"  # falls back
    assert vm_virtiofs.for_new(None, admin=False, supported=True) == "9p"  # an administrator's choice
    assert vm_virtiofs.for_new("9p", admin=True, supported=True) == "9p"
    assert vm_virtiofs.for_new("virtiofs", admin=True, supported=True) == "virtiofs"
    with pytest.raises(PermissionError):
        vm_virtiofs.for_new("virtiofs", admin=False, supported=True)
    with pytest.raises(ValueError):
        vm_virtiofs.for_new("virtiofs", admin=True, supported=False)
    assert vm_virtiofs.for_new(None, admin=True) == "9p"  # this test machine: no virtiofsd


def _create(principal, **kw):
    import backend.api.vms as vms_api

    req = vms_api.VmCreateRequest(name=kw.pop("name", "box"), ram_gb=1.0, disk_size_gb=10, **kw)
    return vms_api.create_vm(req, principal=principal)


def _stored(vm_id):
    return next(v for v in vm_qemu.load_vms() if v["id"] == vm_id)


def test_new_machines_get_virtiofs_when_this_nas_can_and_an_admin_makes_them(room, monkeypatch):
    vm_qemu._save_vms([])
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: True)
    assert _stored(_create(ADMIN, name="box a")["id"])["folder_sharing"] == "virtiofs"
    assert _stored(_create(ADMIN, name="box b", folder_sharing="9p")["id"])["folder_sharing"] == "9p"
    assert _stored(_create(MAKER, name="box c")["id"])["folder_sharing"] == "9p"
    with pytest.raises(HTTPException) as e:
        _create(MAKER, name="box d", folder_sharing="virtiofs")
    assert e.value.status_code == 403
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: False)
    assert _stored(_create(ADMIN, name="box e")["id"])["folder_sharing"] == "9p"
    with pytest.raises(HTTPException) as e:
        _create(ADMIN, name="box f", folder_sharing="virtiofs")
    assert e.value.status_code == 409


def test_an_existing_machine_is_never_rewritten(monkeypatch):
    import backend.api.vms as vms_api

    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: True)
    vm_qemu._save_vms([rec("vm-old", "old")])
    req = vms_api.VmUpdateRequest.model_validate({"description": "x", "folder_sharing": "virtiofs"})
    vms_api.update_vm("vm-old", req, principal=ADMIN)
    stored = _stored("vm-old")
    assert stored["description"] == "x" and "folder_sharing" not in stored


def test_the_share_picker_says_how_a_new_machine_shares(client, auth_headers, storage, monkeypatch):
    from backend.api import vms_more
    from backend.hardware.pal.base import NetworkShare

    class Pal:
        def list_shares(self):
            return [NetworkShare(name="media", mountpoint=os.path.join(storage, "media"))]

    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda *a, **k: Pal())
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: True)
    out = client.get("/api/vms/share-folders", headers=auth_headers).json()
    assert out["method"] == "virtiofs" and out["folders"][0]["linux_hint"] == "sudo mount -t virtiofs media /mnt/media"
    assert vms_more.share_folders(principal=MAKER)["method"] == "9p"
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: False)
    out = client.get("/api/vms/share-folders", headers=auth_headers).json()
    assert out["method"] == "9p" and "mount -t 9p" in out["folders"][0]["linux_hint"]


# ---- the root service's operation ----


class Run:
    """systemctl and systemd-run as the door would run them, recorded."""

    def __init__(self, rc=0):
        self.calls: list[list[str]] = []
        self.rc = rc

    def __call__(self, cmd, timeout=30):
        self.calls.append(list(cmd))
        out = "4242" if cmd[:4] == ["systemctl", "show", "-p", "MainPID"] else ""
        if cmd[:2] == ["systemctl", "show"] and "ActiveState" in cmd:
            out = "inactive"
        return subprocess.CompletedProcess(cmd, self.rc if cmd[0] == "systemd-run" else 0, out, "nope")


@pytest.fixture
def door_side(storage, monkeypatch):
    run = Run()
    monkeypatch.setattr(vm_unit, "_run", run)
    monkeypatch.setattr(vm_virtiofs, "program", lambda: "/usr/libexec/virtiofsd")
    monkeypatch.setattr(vm_unit, "machine_user", lambda: "kiboto-vm")
    monkeypatch.setattr(vm_virtiofs, "_ids", lambda user, group: (998, 100))
    return run


def _ask(vid, **args):
    full = {"vm_id": vid, "path": "", "index": 0, "read_only": False, **args}
    return host_door.handle({"op": "vm.virtiofs_start", "args": full}, 0)


def test_the_door_starts_virtiofsd_as_the_machines_user(storage, door_side, vid):
    folder = os.path.join(storage, "media")
    sock = vm_virtiofs.socket_path(vid, 1)
    with socket.socket(socket.AF_UNIX) as left:  # the last start's socket, left behind
        left.bind(sock)
    answer = _ask(vid, path=folder, index=1, read_only=True)
    assert answer == {"ok": True, "result": 4242}
    assert not os.path.exists(sock)
    stop, *_rest = door_side.calls
    assert stop == ["systemctl", "stop", f"kiboto-vm-{vid}-fs1"]
    started = next(c for c in door_side.calls if c[0] == "systemd-run")
    assert started[started.index("--unit") + 1] == f"kiboto-vm-{vid}-fs1"
    assert "--uid=kiboto-vm" in started and "--gid=users" in started
    assert "NoNewPrivileges=yes" in started and "CapabilityBoundingSet=" in started and "UMask=0002" in started
    assert "InaccessiblePaths=-/run/kiboto-door" in started
    # virtiofsd reads /proc/sys/fs/nr_open at start: ProcSubset=pid made it exit (hardware trial 20 Dec)
    assert "ProtectProc=invisible" in started and "ProcSubset=pid" not in started
    prog = started[started.index("--") + 1 :]
    assert prog[0] == "/usr/libexec/virtiofsd"
    assert f"--socket-path={sock}" in prog and f"--shared-dir={folder}" in prog and "--readonly" in prog
    assert "--sandbox=none" in prog
    assert "--translate-uid=squash-guest:0:998:4294967295" in prog
    assert "--translate-gid=squash-guest:0:100:4294967295" in prog


def test_where_kiboto_runs_as_root_virtiofsd_gets_its_own_namespaces(storage, door_side, vid):
    vm_virtiofs.start_here(vid, os.path.join(storage, "media"), 0, False, user="root")
    started = next(c for c in door_side.calls if c[0] == "systemd-run")
    prog = started[started.index("--") + 1 :]
    assert "--uid=root" in started and "--gid=root" in started and "NoNewPrivileges=yes" not in started
    assert "--sandbox=namespace" in prog and "--readonly" not in prog
    assert not any(a.startswith("--translate-") for a in prog)


@pytest.mark.parametrize(
    "path",
    [
        "relative/media",
        "{s}/media/../media",
        "{s}/../outside",
        "/etc",
        "{s}/link-out",  # a link to a folder outside the storage folders
        "{s}/link-in",  # a link on the way, even to a folder inside them
        "{s}/link-in/sub",
        "{s}/no-such-folder",
        "{s}/a-file",
        "{data}",  # Kiboto's own data folder
    ],
)
def test_the_door_refuses_folders_outside_or_through_links(storage, door_side, tmp_path, monkeypatch, path, vid):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, os.path.join(storage, "link-out"))
    os.makedirs(os.path.join(storage, "media", "sub"))
    os.symlink(os.path.join(storage, "media"), os.path.join(storage, "link-in"))
    with open(os.path.join(storage, "a-file"), "w") as f:
        f.write("x")
    data = os.path.realpath(config.DATA_DIR)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [storage, os.path.dirname(data)])
    answer = _ask(vid, path=path.format(s=storage, data=data))
    assert answer["ok"] is False and answer["kind"] == "value", answer
    assert not any(c[0] == "systemd-run" for c in door_side.calls)


@pytest.mark.parametrize(
    "args",
    [
        {"vm_id": "../vm-f1"},
        {"vm_id": "vm f1"},
        {"index": 16},
        {"index": -1},
        {"index": True},  # the door's own check: a bool is not a number
        {"index": "0"},
        {"read_only": "yes"},
        {"extra": 1},
    ],
)
def test_the_door_refuses_wrong_arguments(storage, door_side, args, vid):
    answer = _ask(vid, path=os.path.join(storage, "media"), **args)
    assert answer["ok"] is False
    assert not any(c[0] == "systemd-run" for c in door_side.calls)


def test_the_door_says_when_virtiofsd_is_missing_or_does_not_start(storage, door_side, monkeypatch, vid):
    door_side.rc = 1
    answer = _ask(vid, path=os.path.join(storage, "media"))
    assert answer["ok"] is False and "could not be started: nope" in answer["error"]
    monkeypatch.setattr(vm_virtiofs, "program", lambda: "")
    assert _ask(vid, path=os.path.join(storage, "media"))["error"] == vm_virtiofs.NOT_INSTALLED


def test_a_unit_still_stopping_is_said(storage, door_side, monkeypatch, vid):
    monkeypatch.setattr(vm_unit, "wait_unit_gone", lambda unit, run, *a, **k: False)
    answer = _ask(vid, path=os.path.join(storage, "media"))
    assert answer["ok"] is False and answer["error"] == vm_unit.STILL_STOPPING


def test_a_caller_the_door_does_not_know_is_refused_before_any_operation(monkeypatch):
    """Only root and the web process's own user may call the door; anyone else (a person's account,
    the machines' user) gets "not allowed" and the operation is never looked at."""
    ran = []
    monkeypatch.setattr(vm_virtiofs, "start_here", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(host_door, "peer_uid", lambda conn: 20001)
    monkeypatch.setattr(host_door, "allowed_uids", lambda: {0, 999})
    audited = []
    monkeypatch.setattr(host_door, "_audit", lambda uid, op, outcome, why: audited.append((uid, op, outcome)))
    server, client = socket.socketpair()
    with client:
        client.sendall(json.dumps({"op": "vm.virtiofs_start", "args": {}}).encode() + b"\n")
        host_door._serve_one(server, {0, 999})
        assert json.loads(client.recv(1024)) == {"ok": False, "error": "not allowed"}
    assert ran == [] and audited == [(20001, "?", "refused")]


def test_every_call_is_written_to_the_door_s_log(storage, door_side, monkeypatch, vid):
    audited = []
    monkeypatch.setattr(host_door, "_audit", lambda uid, op, outcome, why: audited.append((uid, op, outcome)))
    _ask(vid, path=os.path.join(storage, "media"))
    _ask(vid, path="/etc")
    assert audited == [(0, "vm.virtiofs_start", "done"), (0, "vm.virtiofs_start", "failed")]


# ---- the web process's side ----


def test_on_kiboto_os_the_root_service_starts_it(storage, door_fake, monkeypatch, vid):
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: True)
    monkeypatch.setattr(vm_unit, "in_units", lambda: True)
    held = []

    def answer(op, **args):
        s = socket.socket(socket.AF_UNIX)
        s.bind(vm_virtiofs.socket_path(args["vm_id"], args["index"]))
        held.append(s)
        return 0

    fake = door_fake(answer)
    folder = os.path.join(storage, "media")
    try:
        sock = vm_virtiofs.start(vid, 2, folder, True)
        assert sock == vm_virtiofs.socket_path(vid, 2) and stat.S_ISSOCK(os.stat(sock).st_mode)
        assert fake.calls == [("vm.virtiofs_start", {"vm_id": vid, "path": folder, "index": 2, "read_only": True})]
    finally:
        for s in held:
            s.close()
            os.unlink(vm_virtiofs.socket_path(vid, 2))


def test_a_refusal_or_a_virtiofsd_that_never_listens_means_9p(storage, door_fake, monkeypatch, vid):
    from backend import door

    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: True)
    monkeypatch.setattr(vm_unit, "in_units", lambda: True)

    def refuse(op, **args):
        raise door.DoorError("refused")

    door_fake(refuse)
    assert vm_virtiofs.start(vid, 0, os.path.join(storage, "media"), False) == ""
    door_fake(0)  # it "started", but no socket ever comes: no process to wait for
    assert vm_virtiofs.start(vid, 0, os.path.join(storage, "media"), False) == ""


def test_companion_runs_it_as_a_child_and_ends_the_last_one(storage, tmp_path, monkeypatch, vid):
    seen = tmp_path / "argv.json"
    prog = _program(
        tmp_path,
        "virtiofsd",
        "import json, socket, sys, time\n"
        f"open({str(seen)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "path = [a for a in sys.argv if a.startswith('--socket-path=')][0].split('=', 1)[1]\n"
        "s = socket.socket(socket.AF_UNIX); s.bind(path); s.listen(1)\n"
        "time.sleep(60)\n",
    )
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: True)
    monkeypatch.setattr(vm_virtiofs, "program", lambda: prog)
    folder = os.path.join(storage, "media")
    sock = vm_virtiofs.start(vid, 0, folder, False)
    try:
        first = vm_virtiofs._CHILDREN[(vid, 0)]
        assert sock == vm_virtiofs.socket_path(vid, 0) and first.poll() is None
        assert vm_virtiofs.start(vid, 0, folder, True) == sock  # a second start (the bridge fell back)
        assert first.poll() is not None and vm_virtiofs._CHILDREN[(vid, 0)] is not first
        runs = [json.loads(line) for line in seen.read_text().splitlines()]
        sandbox = "--sandbox=chroot" if os.geteuid() == 0 else "--sandbox=none"
        assert f"--shared-dir={folder}" in runs[0] and sandbox in runs[0] and "--readonly" in runs[1]
    finally:
        vm_virtiofs._end_child((vid, 0))
        if os.path.exists(sock):
            os.unlink(sock)


def test_a_child_that_ends_at_once_means_9p(storage, tmp_path, monkeypatch, vid):
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda *a: True)
    monkeypatch.setattr(vm_virtiofs, "program", lambda: _program(tmp_path, "virtiofsd", "raise SystemExit(1)\n"))
    assert vm_virtiofs.start(vid, 0, os.path.join(storage, "media"), False) == ""
    assert (vid, 0) not in vm_virtiofs._CHILDREN


def test_never_a_socket_in_the_shared_tmp_folder(monkeypatch):
    """vm_socket_dir falls back to /tmp when the machine's folder can't be made: root never puts (or
    removes) a virtiofs socket there."""
    monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id: "/tmp")
    with pytest.raises(ValueError):
        vm_virtiofs.socket_path("vm-f1", 0)
    monkeypatch.setattr(vm_unit, "vm_socket_dir", lambda vm_id: f"/run/kiboto-vms/{vm_id}")
    assert vm_virtiofs.socket_path("vm-f1", 3) == "/run/kiboto-vms/vm-f1/fs3.sock"


def test_an_unknown_machines_account_is_said():
    with pytest.raises(ValueError):
        vm_virtiofs._ids("no-such-account-vfs1", "no-such-group-vfs1")


def _listening(sock):
    left = socket.socket(socket.AF_UNIX)
    left.bind(sock)
    return left


def test_a_virtiofsd_that_dies_after_making_its_socket_is_not_up(monkeypatch, vid):
    monkeypatch.setattr(vm_virtiofs, "SETTLE_SECS", 0.0)
    sock = vm_virtiofs.socket_path(vid, 0)  # short enough for a unix socket everywhere
    os.makedirs(os.path.dirname(sock), exist_ok=True)
    with _listening(sock):
        dead = types.SimpleNamespace(poll=lambda: 1)
        assert vm_virtiofs._came_up(sock, dead, 0) is False
        alive = types.SimpleNamespace(poll=lambda: None)
        assert vm_virtiofs._came_up(sock, alive, 0) is True
        assert vm_virtiofs._came_up(sock, None, 0) is True  # no process id to look at: the socket is all there is
        assert vm_virtiofs._came_up(sock, None, 2**22 + 12345) is False  # a unit whose process is gone


def test_a_dead_virtiofsd_leaves_no_socket_for_qemu_and_the_folder_goes_over_9p(tmp_path, monkeypatch, vid):
    sock = vm_virtiofs.socket_path(vid, 0)
    os.makedirs(os.path.dirname(sock), exist_ok=True)
    left = _listening(sock)
    monkeypatch.setattr(vm_virtiofs, "host_supports", lambda qemu_bin="": True)
    monkeypatch.setattr(vm_unit, "in_units", lambda: True)
    monkeypatch.setattr(vm_virtiofs, "_came_up", lambda *a, **k: False)
    from backend import door

    monkeypatch.setattr(door, "call", lambda *a, **k: 4242)
    try:
        assert vm_virtiofs.start(vid, 0, str(tmp_path), False) == ""
        assert not os.path.exists(sock)
    finally:
        left.close()
