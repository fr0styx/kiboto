"""Review of the 4 Dec fixes, Apps and VMs: a failed roll-back keeps the copy made before the update
(R5-APPSVM-2), a ready-made disk is read with its format named and nothing it points at (R5-3),
Kiboto joins its helpers' network again at its start (R5-4), only drives the NAS really uses block
passthrough (R5-5), Kib lists apps only to those the Apps page shows them to (R5-6), one change of an
app at a time and a claim that never sticks (R5-7), a commit whose apply raised is looked at again
(R5-8), keeping a card stays inside the root service's time (R5-9), an extra disk that reads another
file stops the start in plain words (R5-10), the release step names unpinned helpers (R5-11), and
the dead code in vm_devices.conflict is gone (R5-13)."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import threading

import pytest

from backend.services import (
    app_data_guard,
    app_way_back,
    docker_stacks,
    git_stacks,
    safe_update,
    tool_network,
    vm_devices,
    vm_qemu,
    vm_store,
    vm_tools,
)
from backend.services import vm_passthrough as vp
from tests.test_adr11_git_stacks import _connect, _got, repo  # noqa: F401 (the fixture)
from tests.test_rv4_apps import BRIDGE, FakeDocker
from tests.test_rv4_vms import _block, qcow2

SNAP = {
    "kind": "snapshot",
    "snapshots": [{"share": "apps", "pool_id": "p", "name": "apps@kb-update-kuma-1", "rels": ["kuma"]}],
}


@pytest.fixture
def kept(monkeypatch):
    """What the copy made before an update became: dropped guards and what the household was told."""
    from backend.services import notifications

    out = {"dropped": [], "told": []}
    monkeypatch.setattr(app_data_guard, "drop_guard", lambda guard, pal=None: out["dropped"].append(guard))
    monkeypatch.setattr(notifications, "send_notification", lambda **k: out["told"].append(k))
    monkeypatch.setattr(safe_update, "tell_rolled_back", lambda *a: None)
    return out


# ---------------------------------------------------------------- R5-2: the copy survives a failed put-back


def test_a_failed_put_back_after_an_update_keeps_the_snapshot_and_says_where(monkeypatch, kept):
    monkeypatch.setattr(safe_update, "touched", lambda name, before: True)
    monkeypatch.setattr(safe_update, "restore_data", lambda guard, names: False)
    assert safe_update.failed_after("kuma", ("old", "t0"), SNAP) is False
    assert kept["dropped"] == []  # the only whole copy of the data from before stays
    (said,) = kept["told"]
    assert "apps@kb-update-kuma-1" in said["message"] and said["level"] == "error"
    assert said["text"]["msg_key"] == "alert.app_data_kept_snapshot.msg"
    assert said["text"]["params"] == {"app": "kuma", "where": "apps@kb-update-kuma-1"}

    kept["told"].clear()
    monkeypatch.setattr(safe_update, "restore_data", lambda guard, names: True)
    assert safe_update.failed_after("kuma", ("old", "t0"), SNAP) is True
    assert kept["dropped"] == [SNAP] and kept["told"] == []


def test_a_roll_back_that_did_not_hold_keeps_the_copy_when_the_folders_did_not_go_back(monkeypatch, kept):
    monkeypatch.setattr(app_way_back, "put_back", lambda done: [])
    monkeypatch.setattr(safe_update, "restore_data", lambda guard, names: False)
    out = safe_update._take_back("kuma", [{"target_name": "kuma"}], SNAP, "it stopped", "")
    assert out["data_back"] is False and out["data_kept_in"] == "apps@kb-update-kuma-1"
    assert kept["dropped"] == []


def test_a_whole_app_update_that_could_not_put_its_folders_back_keeps_the_copy(monkeypatch, kept):
    from backend.services import whole_app

    monkeypatch.setattr(safe_update, "restore_data", lambda guard, names: False)
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: None)
    error, _key, _params = whole_app._tell_not_updated(
        "j1", "immich", "server", "it failed", [], {"guard": SNAP, "touched": True}
    )
    assert "apps@kb-update-kuma-1" in error and kept["dropped"] == []
    error, _key, _params = whole_app._tell_not_updated("j1", "immich", "server", "it failed", [], {"guard": SNAP})
    assert kept["dropped"] == [SNAP]  # nothing of the new version ran: the copy goes


def test_a_git_apply_by_itself_keeps_the_copy_when_its_folders_did_not_go_back(repo, monkeypatch, kept):  # noqa: F811
    monkeypatch.setattr(safe_update, "inspect", lambda cid: {"Id": cid})
    monkeypatch.setattr(app_data_guard, "guard_data", lambda app, inspects, stack="", **_kw: SNAP)
    monkeypatch.setattr(app_data_guard, "restore_data", lambda guard, names: False)
    monkeypatch.setattr(git_stacks, "_apply_and_wait", lambda *a: {"ok": False, "error": "web stopped"})
    _connect(policy="apply_safe")
    git_stacks.check("shop")
    assert git_stacks.apply_by_itself("shop", "c1", wait=lambda s: True)["outcome"] == "rolled_back"
    assert kept["dropped"] == [] and "apps@kb-update-kuma-1" in kept["told"][0]["message"]


def test_going_back_with_the_folders_keeps_the_copy_when_they_did_not_go_back(tmp_path, monkeypatch, kept):
    from backend.services import docker_updates

    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    monkeypatch.setattr(app_way_back, "put_back", lambda parts: [])
    monkeypatch.setattr(docker_updates, "set_container_update_policy", lambda name, policy: None)
    monkeypatch.setattr(app_data_guard, "restore_data", lambda guard, names: False)
    part = {"target_name": "kuma", "old_id": "o", "new_id": "n", "backup_name": "b"}
    app_way_back.remember_way_back("kuma", [part], now=1000.0, guard=SNAP)
    assert app_way_back.go_back("kuma", now=1001.0, with_data=True)["data_back"] is False
    assert kept["dropped"] == [] and kept["told"]


def test_where_the_copy_is_said_for_an_app_backup_too():
    assert app_data_guard.kept_where({"kind": "backup", "backup_id": "kuma-1"}) == "kuma-1"
    assert app_data_guard.kept_where(SNAP) == "apps@kb-update-kuma-1"
    assert app_data_guard.kept_where(None) == ""


def test_the_backup_variant_names_the_backup(monkeypatch, kept):
    assert app_data_guard.settle("kuma", {"kind": "backup", "backup_id": "kuma-1"}, False) == "kuma-1"
    assert kept["told"][0]["text"]["msg_key"] == "alert.app_data_kept_backup.msg"
    assert app_data_guard.settle("kuma", {"kind": "none"}, False) == "" and len(kept["told"]) == 1


# ---------------------------------------------------------------- R5-3: a ready-made disk


def _padded_vmdk(path, extent="/etc/hosts") -> str:
    """A VMDK descriptor QEMU takes (a comment line, then version=1) that names nothing in its
    first 512 bytes."""
    text = "#" + "x" * 499 + '\nversion=1\ncreateType="monolithicFlat"\n' + f'RW 2048 FLAT "{extent}" 0\n'
    path.write_text(text, encoding="utf-8")
    return str(path)


def _qed(path, backing="/etc/shadow") -> str:
    name = backing.encode()
    head = bytearray(1024)
    head[0:4] = b"QED\0"
    head[16:24] = (1).to_bytes(8, "little")  # it has a backing file
    head[56:60] = (512).to_bytes(4, "little")
    head[60:64] = len(name).to_bytes(4, "little")
    head[512 : 512 + len(name)] = name
    path.write_bytes(bytes(head))
    return str(path)


def test_a_descriptor_that_hides_its_extent_past_the_first_sector_is_seen(tmp_path):
    src = _padded_vmdk(tmp_path / "haos.vmdk")
    assert ("extent", "/etc/hosts") in vm_tools.header_refs(src)
    with pytest.raises(vm_tools.NotStandalone):
        vm_tools.check_header(src)


def test_a_qed_image_with_a_backing_file_is_seen(tmp_path):
    assert vm_tools.header_refs(_qed(tmp_path / "x.qed")) == [("backing", "/etc/shadow")]
    plain = bytearray(64)
    plain[0:4] = b"QED\0"
    (tmp_path / "plain.qed").write_bytes(bytes(plain))
    assert vm_tools.header_refs(str(tmp_path / "plain.qed")) == []


def test_an_extent_far_into_a_descriptor_is_seen(tmp_path):
    pad = "# padding line\n" * 5000  # past the first 64 KB
    (tmp_path / "far.vmdk").write_text(
        f'# Disk DescriptorFile\nversion=1\n{pad}RW 8 FLAT "/dev/sda" 0\n', encoding="utf-8"
    )
    assert ("extent", "/dev/sda") in vm_tools.header_refs(str(tmp_path / "far.vmdk"))


def test_text_that_is_not_a_descriptor_names_nothing(tmp_path):
    (tmp_path / "raw.img").write_bytes(b"\0" * 4096)
    (tmp_path / "notes.img").write_text('# a note\nhello=1\nRW 8 FLAT "/etc/hosts" 0\n', encoding="utf-8")
    assert vm_tools.header_refs(str(tmp_path / "raw.img")) == []
    assert vm_tools.header_refs(str(tmp_path / "notes.img")) == []


def _fake_qemu_img(info):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "info":
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(info), stderr="")
        if cmd[1] == "convert":
            with open(cmd[-1], "wb") as f:
                f.write(b"QFI")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    return calls, run


def test_the_ready_made_disk_is_converted_with_its_format_named(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: p)
    src = qcow2(tmp_path / "haos.qcow2")
    calls, run = _fake_qemu_img({"format": "qcow2", "virtual-size": 64 * 1024**3, "filename": src})
    vm_store.make_primary_disk({"disk_image_path": src, "disk_size_gb": 32}, str(tmp_path / "d.qcow2"), "qemu-img", run)
    assert calls[0] == ["qemu-img", "info", "-U", "--output=json", src]
    assert calls[1] == ["qemu-img", "convert", "-f", "qcow2", "-O", "qcow2", src, str(tmp_path / "d.qcow2.part")]


@pytest.mark.parametrize(
    "info",
    [
        {"format": "qcow2", "backing-filename": "/etc/shadow"},  # qemu-img sees a backing file the header hid
        {"format": "vmdk", "format-specific": {"data": {"extents": [{"filename": "/dev/sda"}]}}},
        {"format": "parallels"},  # a format Kiboto never reads
        {},
    ],
)
def test_a_ready_made_disk_that_reads_elsewhere_or_is_unknown_is_never_converted(tmp_path, monkeypatch, info):
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: p)
    src = qcow2(tmp_path / "haos.qcow2")
    calls, run = _fake_qemu_img(info)
    with pytest.raises(ValueError):
        vm_store.make_primary_disk({"disk_image_path": src}, str(tmp_path / "d.qcow2"), "qemu-img", run)
    assert [c[1] for c in calls] == ["info"]


def test_a_crafted_descriptor_or_qed_never_reaches_qemu_img(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_confined", lambda p, roots, kind: p)
    for src in (_padded_vmdk(tmp_path / "a.vmdk"), _qed(tmp_path / "b.qed")):
        calls, run = _fake_qemu_img({"format": "raw"})
        with pytest.raises(vm_tools.NotStandalone):
            vm_store.make_primary_disk({"disk_image_path": src}, str(tmp_path / "d.qcow2"), "qemu-img", run)
        assert calls == []


# ---------------------------------------------------------------- R5-4: the helpers' network after an update


def test_a_new_kiboto_container_joins_its_helpers_network_again():
    docker = FakeDocker(nets={tool_network.NETWORK: True})
    assert tool_network.rejoin(BRIDGE, docker, "guacd") is True  # BRIDGE has no kiboto-tools
    assert ("POST", "/networks/kiboto-tools/connect", {"Container": "me"}) in docker.calls
    assert tool_network.rejoin(BRIDGE, FakeDocker(answer=500), "guacd") is False  # said, never raised
    quiet = FakeDocker()
    assert tool_network.rejoin({"HostConfig": {"NetworkMode": "kiboto_default"}}, quiet, "guacd") is True
    assert tool_network.rejoin({}, quiet, "guacd") is True and quiet.calls == []


def test_remote_desktop_and_the_malware_scan_rejoin_only_when_on(monkeypatch):
    from backend.services import malware_scan, vm_desktop

    docker = FakeDocker(nets={tool_network.NETWORK: True})
    for mod in (vm_desktop, malware_scan):
        monkeypatch.setattr(mod, "_self", lambda: BRIDGE)
        monkeypatch.setattr(mod, "_docker", docker)
    monkeypatch.setattr(vm_desktop, "enabled", lambda: False)
    monkeypatch.setattr(malware_scan, "config", lambda: {"enabled": False})
    vm_desktop.rejoin()
    malware_scan.rejoin()
    assert docker.calls == []
    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    vm_desktop.rejoin()
    assert [c[1] for c in docker.calls if c[0] == "POST"] == ["/networks/kiboto-tools/connect"]
    docker.calls.clear()
    monkeypatch.setattr(malware_scan, "config", lambda: {"enabled": True})
    malware_scan.rejoin()
    assert [c[1] for c in docker.calls if c[0] == "POST"] == ["/networks/kiboto-tools/connect"]


def test_kibotos_start_rejoins_both_helpers(monkeypatch):
    from backend import main
    from backend.services import malware_scan, vm_desktop

    seen = []
    monkeypatch.setattr(vm_desktop, "rejoin", lambda: seen.append("guacd"))
    monkeypatch.setattr(malware_scan, "rejoin", lambda: seen.append("clamd"))
    main.rejoin_helpers()
    assert seen == ["guacd", "clamd"]


def test_the_extra_disk_problem_is_the_starts_error(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    vm = {"secondary_disks": [{"name": "data", "path": qcow2(tmp_path / "data.qcow2", "/etc/shadow")}]}
    said = vm_qemu._extra_disk_error("vm-1", vm, str(tmp_path / "err.log"))
    assert said and said.startswith("Extra disk 1 (data)") and vm["last_error"] == said
    assert "Extra disk 1" in (tmp_path / "err.log").read_text()
    assert vm_qemu._extra_disk_error("vm-1", {"secondary_disks": []}, str(tmp_path / "err.log")) is None
    vm_store._LAST_QEMU_ERRORS.pop("vm-1", None)


# ---------------------------------------------------------------- R5-5: a guest NAS's own pool


def test_a_pool_signature_the_nas_does_not_use_is_not_in_use(tmp_path, monkeypatch):
    from backend.services import spare_copy

    sys_root = str(tmp_path / "sys")
    os.makedirs(os.path.join(sys_root, "class", "block", "sdf", "holders", "md0"))  # an assembled array
    monkeypatch.setattr(vp, "PROC", str(tmp_path / "noproc"))
    monkeypatch.setattr(spare_copy, "copies", lambda: {})

    def run(cmd, timeout=30):
        out = ""
        if cmd[0] == "findmnt":
            out = "/dev/sdc1 u-multi\n"
        elif cmd[0] == "lsblk":
            out = "sdb linux_raid_member r1\nsdd btrfs u-multi\nsdj zfs_member z\nsdk LVM2_member l\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    assert set(vp._busy_names(sys_root, run)) == {"sdc1", "sdd", "sdf"}


def test_a_card_whose_drives_carry_a_pool_the_nas_has_not_imported_may_be_handed_over(tmp_path, monkeypatch):
    from tests.test_a6_passthrough import _pci, _w

    sys_root = str(tmp_path / "sys")
    _w(os.path.join(sys_root, "bus", "pci", "drivers_probe"))
    _pci(sys_root, "0000:00:17.0", "0x010601", 3)  # the system disk's
    _block(sys_root, "0000:00:17.0", "sda/sda2")
    _pci(sys_root, "0000:07:00.0", "0x010700", 40)  # an HBA with a TrueNAS pool on its drives
    _block(sys_root, "0000:07:00.0", "sdj", "sdk")
    monkeypatch.setattr(vp, "pool_disk_slots", lambda sys_root=vp.SYS, run=None: set())
    monkeypatch.setattr(vp, "PROC", str(tmp_path / "noproc"))

    def run(cmd, timeout=30):
        out = ""
        if cmd[0] == "findmnt":
            out = "/dev/sda2 u1\n" if "SOURCE,UUID" in cmd else "/dev/sda2\n"
        elif cmd[0] == "lsblk":
            out = "sda2 ext4 u1\nsdj zfs_member z\nsdk zfs_member z\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    assert vp.check_pci("0000:07:00.0", sys_root, run) == ""


# ---------------------------------------------------------------- R5-6: Kib and the apps


def test_kibs_app_list_asks_what_the_apps_route_asks():
    from backend.api import docker
    from backend.services import ai_chat_agent as agent

    (route,) = [r for r in docker.router.routes if getattr(r, "path", "") == "/docker/containers"]
    scopes = [getattr(d.call, "required_scopes", None) for d in route.dependant.dependencies]
    assert agent.TOOL_REQUIRED_SCOPES["list_docker_containers"] in scopes


def test_a_family_member_cannot_have_kib_list_the_apps():
    import types

    from backend.services.chat_tool_registry import tool_allowed
    from backend.users_db import DEFAULT_ROLES

    share_user = next(r for r in DEFAULT_ROLES if r["id"] == "share_user")
    member = types.SimpleNamespace(scopes=share_user["scopes"], role_id="share_user", username="m", user_id="m1")
    operator = types.SimpleNamespace(scopes=["containers:read"], role_id="x", username="o", user_id="o1")
    assert tool_allowed("list_docker_containers", member) is False
    assert tool_allowed("list_docker_containers", operator) is True


# ---------------------------------------------------------------- R5-7: the apply claim


def _quiet_apply(monkeypatch):
    from backend.services import compose_apply

    monkeypatch.setattr(
        docker_stacks,
        "_apply_inputs",
        lambda *a: {
            "built": {"services": []},
            "current": {},
            "compose": "x",
            "env": "",
            "had_file": True,
            "old_compose": "o",
            "old_env": "",
        },
    )
    monkeypatch.setattr(compose_apply, "plan", lambda *a: {"steps": [], "elevated": []})
    monkeypatch.setattr("backend.services.elevation_password.allow", lambda made, reauth: None)
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: None)


def test_an_unexpected_error_in_the_apply_frees_the_app_and_ends_the_job(monkeypatch):
    from backend.services import compose_apply
    from backend.services.jobs import job_manager

    _quiet_apply(monkeypatch)
    saved = []
    monkeypatch.setattr(docker_stacks, "save_stack_config", lambda *a: saved.append(a[1]) or {"success": True})

    def cut_off(*a, **k):
        raise http.client.IncompleteRead(b"")  # dockerd restarted mid-pull

    monkeypatch.setattr(compose_apply, "apply_built", cut_off)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)  # the thread still says it, in the log
    ended, done = [], threading.Event()
    real = job_manager.finish
    monkeypatch.setattr(
        job_manager,
        "finish",
        lambda jid, status="done", error=None, **kw: ended.append(status) or real(jid, status, error, **kw),
    )
    res = []
    docker_stacks.start_stack_apply("shop", "x", None, False, on_done=lambda r: res.append(r) or done.set())
    assert done.wait(5)
    assert not docker_stacks.applying("shop")  # the next Apply is not refused until a restart
    assert ended == ["error"] and res[0]["ok"] is False
    assert saved == ["x", "o"]  # the old file came back


def test_a_whole_app_update_and_an_apply_never_run_together(monkeypatch):
    from backend.services import whole_app
    from backend.services.jobs import job_manager

    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-web-1"])
    monkeypatch.setattr(whole_app, "database_upgrades", lambda parts: [])
    running, go = threading.Event(), threading.Event()

    def update(job_id, stack, parts, database_ok=False):
        running.set()
        go.wait(5)
        return {"outcome": "updated"}

    monkeypatch.setattr(whole_app, "run_app_update", update)
    monkeypatch.setattr(job_manager, "finish", lambda *a, **k: None)
    assert whole_app.start_app_update("shop")["status"] == "started"
    assert running.wait(5)
    with pytest.raises(docker_stacks.ApplyRunning):
        docker_stacks.start_stack_apply("shop", "x", None, False)
    go.set()
    for _ in range(500):  # the job thread ends at once; its finally frees the app
        if not docker_stacks.applying("shop"):
            break
        threading.Event().wait(0.01)
    assert not docker_stacks.applying("shop")

    docker_stacks.claim_apply("shop")  # a person's apply runs
    try:
        with pytest.raises(docker_stacks.ApplyRunning):
            whole_app.start_app_update("shop")
        from backend.services.docker_updates import claim_update, release_update

        assert claim_update("app:shop")  # the update's own mark was given back
        release_update("app:shop")
    finally:
        docker_stacks.release_apply("shop")


def test_update_all_skips_an_app_whose_apply_runs(monkeypatch):
    from backend.services import update_runs, whole_app

    monkeypatch.setattr(whole_app, "run_app_update", lambda *a: pytest.fail("updated during an apply"))
    docker_stacks.claim_apply("shop")
    try:
        line = update_runs._run_stack("j1", "shop")
    finally:
        docker_stacks.release_apply("shop")
    assert line["status"] == "skipped"


def test_the_update_route_answers_409_while_an_apply_runs(client, auth_headers, monkeypatch):
    from backend.services import whole_app

    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-web-1"])
    monkeypatch.setattr(whole_app, "database_upgrades", lambda parts: [])
    docker_stacks.claim_apply("shop")
    try:
        r = client.post("/api/docker/stacks/shop/update", json={}, headers=auth_headers)
    finally:
        docker_stacks.release_apply("shop")
    assert r.status_code == 409 and r.json()["error"] == "apply_running"


# ---------------------------------------------------------------- R5-8: a commit is looked at again


def test_a_commit_whose_apply_by_itself_raised_is_not_taken_as_done(repo, monkeypatch):  # noqa: F811
    def docker_restarting(app, commit):
        raise RuntimeError("Docker did not answer")

    monkeypatch.setattr(git_stacks, "apply_by_itself", docker_restarting)
    _connect(policy="apply_safe")
    git_stacks.apply("shop", "c1", False)
    repo["remote"], repo["got"] = "r2", _got("c2")
    assert git_stacks.look_and_act("shop") == "failed"
    assert git_stacks.record("shop").get("told") != "c2"  # the next look tries it again
    assert "shop" not in git_stacks._IN_FLIGHT


# ---------------------------------------------------------------- R5-9: keeping a card in time


@pytest.fixture
def early(tmp_path, monkeypatch):
    from backend.services import vm_pci

    for name in ("VFIO_EARLY", "VFIO_HOOK", "RESERVED"):
        monkeypatch.setattr(vm_pci, name, str(tmp_path / name.lower()))
    (tmp_path / "reserved").write_text('{"slots": [], "at": 1}')
    monkeypatch.setattr(vm_pci, "early_text", lambda keep, sys_root: "options vfio-pci ids=1:2\n")
    clock = [0.0]
    monkeypatch.setattr(vm_pci, "_clock", lambda: clock[0])
    return vm_pci, clock


def test_one_old_kernels_image_failing_keeps_the_card_for_the_running_one(early, tmp_path):
    vm_pci, _clock = early
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1 if cmd == vm_pci.INITRAMFS else 0, "", "dkms: module failed for 5.10")

    assert vm_pci._write_early(["0000:03:00.0"], str(tmp_path), run) is False
    assert calls == [vm_pci.INITRAMFS, vm_pci.INITRAMFS_NOW]
    assert vm_pci.reserved_slots() == ["0000:03:00.0"]  # kept: the running kernel keeps it


def test_every_run_ends_inside_the_root_services_time(early, tmp_path):
    from backend import door

    vm_pci, clock = early
    for kind in ("slow", "failing"):
        timeouts = []

        def run(cmd, timeout=30, kind=kind, timeouts=timeouts):
            timeouts.append(timeout)
            clock[0] += timeout
            if kind == "slow":
                raise subprocess.TimeoutExpired(cmd, timeout)
            return subprocess.CompletedProcess(cmd, 1, "", "no space left on /boot")

        clock[0] = 0.0
        with pytest.raises(RuntimeError):
            vm_pci._write_early(["0000:04:00.0"], str(tmp_path), run)
        assert sum(timeouts) <= door.LONG["vm.reserve_pci"] - 30, (kind, timeouts)
        assert vm_pci.reserved_slots() == []  # put back


# ---------------------------------------------------------------- R5-10: an extra disk with a backing file


def test_an_extra_disk_that_reads_another_file_stops_the_start_in_plain_words(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    bad = qcow2(tmp_path / "data.qcow2", "/etc/shadow")
    good = qcow2(tmp_path / "ok.qcow2")
    vm = {"secondary_disks": [{"name": "ok", "path": good}, {"name": "data", "path": bad}]}
    said = vm_qemu.extra_disk_problem(vm)
    assert said.startswith("Extra disk 2 (data) reads another file")
    assert vm_qemu.extra_disk_problem({"secondary_disks": [{"name": "ok", "path": good}, {"name": "new"}]}) == ""


# ---------------------------------------------------------------- R5-11: the release step


def _pin_script():
    import importlib.util
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("pin_catalog_images", root / "scripts" / "pin_catalog_images.py")
    pin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pin)
    return pin


def test_the_release_check_names_an_unpinned_helper_without_asking_a_registry(capsys):
    from backend.services import vm_desktop

    pin = _pin_script()
    images = ["a/b:1", vm_desktop.IMAGE]
    assert pin.check({"a/b:1": "sha256:" + "0" * 64}, images) == 1
    assert f"UNPINNED {vm_desktop.IMAGE}" in capsys.readouterr().out
    assert pin.check({i: "sha256:" + "0" * 64 for i in images}, images) == 0


# ---------------------------------------------------------------- R5-13


def test_the_old_clash_loop_is_gone():
    assert "clash" not in vm_devices.conflict.__code__.co_varnames
