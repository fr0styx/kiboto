"""Tests for Batch 5.3 (r575): live QGA fsfreeze VM snapshots and scheduled retention."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from backend.services import vm_snapshots


def test_live_snapshot_quiesces_and_always_thaws(tmp_path):
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"qcow2")
    qga_calls: list[str] = []
    qmp_calls: list[tuple[str, dict]] = []

    def fake_qga(_vm_id, cmd, _timeout):
        qga_calls.append(cmd)
        return {"return": 2}

    def fake_qmp(_vm_id, cmd, args, _timeout):
        qmp_calls.append((cmd, args))
        return {"return": ""}

    res = vm_snapshots.live_create_snapshot(
        "vm-1",
        "before_patch",
        disk_path=str(disk),
        is_running=True,
        quiesce=True,
        qga_fn=fake_qga,
        qmp_fn=fake_qmp,
    )
    assert res["mode"] == "live"
    assert res["quiesced"] is True
    assert res["frozen_filesystems"] == 2
    assert qga_calls == ["guest-fsfreeze-freeze", "guest-fsfreeze-thaw"]
    assert qmp_calls == [("human-monitor-command", {"command-line": "savevm before_patch"})]


def test_live_snapshot_guarantees_thaw_even_when_savevm_fails(tmp_path):
    qga_calls: list[str] = []

    def fake_qga(_vm_id, cmd, _timeout):
        qga_calls.append(cmd)
        return {"return": 1}

    def failing_qmp(_vm_id, _cmd, _args, _timeout):
        return {"error": {"desc": "disk full"}}

    with pytest.raises(RuntimeError, match="disk full"):
        vm_snapshots.live_create_snapshot(
            "vm-1",
            "snap_fail",
            disk_path=str(tmp_path / "disk.qcow2"),
            is_running=True,
            quiesce=True,
            qga_fn=fake_qga,
            qmp_fn=failing_qmp,
        )
    assert qga_calls == ["guest-fsfreeze-freeze", "guest-fsfreeze-thaw"]


def test_live_snapshot_degrades_gracefully_without_qga_and_supports_offline(tmp_path):
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"qcow2")

    res = vm_snapshots.live_create_snapshot(
        "vm-1",
        "no_qga_snap",
        disk_path=str(disk),
        is_running=True,
        quiesce=True,
        qga_fn=lambda _v, _c, _t: {"error": "guest agent socket not found"},
        qmp_fn=lambda _v, _c, _a, _t: {"return": ""},
    )
    assert res["mode"] == "live"
    assert res["quiesced"] is False

    img_calls: list[tuple[str, str, str]] = []
    off = vm_snapshots.live_create_snapshot(
        "vm-1",
        "off_snap",
        disk_path=str(disk),
        is_running=False,
        qemu_img_fn=lambda f, n, p: img_calls.append((f, n, p)),
    )
    assert off == {"name": "off_snap", "mode": "offline", "quiesced": False, "state": "stopped"}
    assert img_calls == [("-c", "off_snap", str(disk))]

    with pytest.raises(ValueError):
        vm_snapshots.validate_snapshot_name("-bad")


def test_schedule_crud_due_check_and_retention_pruning(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_snapshots, "DATA_DIR", str(tmp_path))
    assert vm_snapshots.has_due_schedules(now=1000.0) is False

    default = vm_snapshots.get_schedule("vm-1")
    assert default["enabled"] is False
    assert default["keep"] == 7

    saved = vm_snapshots.save_schedule("vm-1", enabled=True, cadence="hourly", keep=2, quiesce=True)
    assert saved["enabled"] is True
    assert vm_snapshots.has_due_schedules(now=10000.0) is True

    deleted_snaps: list[str] = []
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"x")

    runs = vm_snapshots.run_due_schedules(
        now=10000.0,
        vms_loader=lambda: [{"id": "vm-1", "disk_path": str(disk)}],
        running_checker=lambda _vid: True,
        snapshot_fn=lambda vid, name, **_kw: {"name": name, "mode": "live", "quiesced": True, "state": "running"},
        list_snaps_fn=lambda _dp: [
            "manual-keep",
            "auto-20260101-010000",
            "auto-20260101-020000",
            "auto-20260101-030000",
        ],
        delete_snap_fn=lambda name, _dp: deleted_snaps.append(name),
    )
    assert len(runs) == 1 and runs[0]["ok"] is True
    assert deleted_snaps == ["auto-20260101-010000"]
    assert vm_snapshots.has_due_schedules(now=10050.0) is False
    assert vm_snapshots.has_due_schedules(now=13700.0) is True

    assert vm_snapshots.delete_schedule("vm-1") is True
    assert vm_snapshots.delete_schedule("vm-1") is False


def test_api_live_snapshot_and_schedule_routes(client, auth_headers, tmp_path, monkeypatch):
    from backend.services import vm_qemu

    monkeypatch.setattr(vm_snapshots, "DATA_DIR", str(tmp_path))
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"qcow2")
    vm = {"id": "vm-live", "name": "DevBox", "disk_path": str(disk)}

    with (
        patch.object(vm_qemu, "_load_vms", return_value=[vm]),
        patch.object(vm_qemu, "_is_qemu_process_alive", return_value=True),
        patch.object(
            vm_snapshots,
            "live_create_snapshot",
            return_value={"name": "live_ok", "mode": "live", "quiesced": True, "state": "running"},
        ),
        patch("backend.api.vms._get_vm_snapshots_metadata", return_value={}),
        patch("backend.api.vms._save_vm_snapshots_metadata"),
    ):
        r = client.post(
            "/api/vms/vm-live/snapshots",
            json={"name": "live_ok", "description": "online", "live": True, "quiesce": True},
            headers=auth_headers,
        )
        assert r.status_code == 200
        body = r.json()
        assert body["mode"] == "live" and body["quiesced"] is True

        r_get = client.get("/api/vms/vm-live/snapshot-schedule", headers=auth_headers)
        assert r_get.status_code == 200 and r_get.json()["enabled"] is False

        r_put = client.put(
            "/api/vms/vm-live/snapshot-schedule",
            json={"enabled": True, "cadence": "daily", "keep": 5, "quiesce": True},
            headers=auth_headers,
        )
        assert r_put.status_code == 200 and r_put.json()["keep"] == 5

        r_del = client.delete("/api/vms/vm-live/snapshot-schedule", headers=auth_headers)
        assert r_del.status_code == 200 and r_del.json()["removed"] is True


def test_vm_snapshots_error_branches_and_scheduler_hook(client, auth_headers, tmp_path, monkeypatch):
    from backend import machine_key
    from backend.services import scheduler, vm_qemu

    monkeypatch.setattr(vm_snapshots, "DATA_DIR", str(tmp_path))

    # _default_qemu_img success and non-zero exit
    with patch.object(machine_key, "run", return_value=(0, "", "")):
        vm_snapshots._default_qemu_img("-c", "s1", str(tmp_path / "d.qcow2"))
    with patch.object(machine_key, "run", return_value=(1, "", "disk busy")):
        with pytest.raises(RuntimeError, match="disk busy"):
            vm_snapshots._default_qemu_img("-c", "s1", str(tmp_path / "d.qcow2"))

    # Missing offline disk, HMP error string, bad cadence
    with pytest.raises(FileNotFoundError):
        vm_snapshots.live_create_snapshot("vm-1", "s1", disk_path=str(tmp_path / "nope.qcow2"), is_running=False)
    with pytest.raises(RuntimeError, match="Could not"):
        vm_snapshots.live_create_snapshot(
            "vm-1",
            "s1",
            disk_path=str(tmp_path / "d.qcow2"),
            is_running=True,
            quiesce=False,
            qmp_fn=lambda _v, _c, _a, _t: {"return": "Could not open snapshot"},
        )
    with pytest.raises(ValueError, match="Unsupported cadence"):
        vm_snapshots.save_schedule("vm-1", enabled=True, cadence="yearly")

    # Missing VM in scheduled run & scheduler hook
    vm_snapshots.save_schedule("vm-ghost", enabled=True, cadence="hourly", keep=2)
    res = vm_snapshots.run_due_schedules(now=10000.0, vms_loader=lambda: [])
    assert res[0]["status"] == "skipped:vm_missing"

    ran = []
    with (
        patch.object(vm_snapshots, "has_due_schedules", return_value=True),
        patch.object(vm_snapshots, "run_due_schedules", side_effect=lambda now=None: ran.append(now) or []),
    ):
        scheduler._maybe_run_vm_snapshots(12345.0)
    assert ran == [12345.0]
    with patch.object(vm_snapshots, "has_due_schedules", side_effect=OSError("io")):
        scheduler._maybe_run_vm_snapshots(12345.0)

    # 404 on unknown VM schedule GET/PUT
    with patch.object(vm_qemu, "_load_vms", return_value=[]):
        assert client.get("/api/vms/missing/snapshot-schedule", headers=auth_headers).status_code == 404
        assert (
            client.put(
                "/api/vms/missing/snapshot-schedule",
                json={"enabled": True, "cadence": "daily", "keep": 3},
                headers=auth_headers,
            ).status_code
            == 404
        )
