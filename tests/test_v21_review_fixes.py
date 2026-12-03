"""VM snapshot schedules remove old automatic snapshots; the PCR 7 lock outlives key rotation and pool
rename; the remote access plan uses Kiboto's own port."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.hardware.pal import pool_encryption
from backend.services import vm_snapshots, zero_vpn_access

QEMU_IMG_LIST = """Snapshot list:
ID        TAG                     VM SIZE                DATE     VM CLOCK     ICOUNT
1         manual-keep                 0 B 2026-11-01 10:00:00 00:00:00.000          0
2         auto-20261101-010000    512 MiB 2026-11-01 01:00:00 00:10:00.000          0
3         auto-20261102-010000    512 MiB 2026-11-02 01:00:00 00:10:00.000          0
"""


def test_snapshot_names_are_read_from_qemu_img_without_its_lock(monkeypatch):
    seen = []
    monkeypatch.setattr(vm_snapshots.shutil, "which", lambda _n: "/usr/bin/qemu-img")

    def run(cmd, feed=None, timeout=60):
        seen.append(cmd)
        return 0, QEMU_IMG_LIST, ""

    monkeypatch.setattr("backend.machine_key.run", run)
    assert vm_snapshots.list_snapshot_names("/vms/a/disk.qcow2") == [
        "manual-keep",
        "auto-20261101-010000",
        "auto-20261102-010000",
    ]
    assert seen == [["/usr/bin/qemu-img", "snapshot", "-l", "-U", "/vms/a/disk.qcow2"]]


def test_a_running_vm_loses_a_snapshot_through_qemu_not_qemu_img():
    asked, img = [], []
    ok = lambda vid, cmd, args, timeout: asked.append((vid, args["command-line"])) or {"return": ""}  # noqa: E731
    vm_snapshots.delete_snapshot(
        "vm-1", "auto-1", "/d.qcow2", running=True, qmp_fn=ok, qemu_img_fn=lambda *a: img.append(a)
    )
    assert asked == [("vm-1", "delvm auto-1")] and img == []
    vm_snapshots.delete_snapshot(
        "vm-1", "auto-1", "/d.qcow2", running=False, qmp_fn=ok, qemu_img_fn=lambda *a: img.append(a)
    )
    assert img == [("-d", "auto-1", "/d.qcow2")]
    bad = lambda *a: {"return": "Error: Snapshot 'auto-1' not found"}  # noqa: E731
    with pytest.raises(RuntimeError):
        vm_snapshots.delete_snapshot("vm-1", "auto-1", "/d.qcow2", running=True, qmp_fn=bad)


def test_the_schedule_removes_old_automatic_snapshots_by_itself(monkeypatch, tmp_path: Path):
    # the scheduler calls run_due_schedules(now=...) only: keep must still hold
    monkeypatch.setattr(vm_snapshots, "DATA_DIR", str(tmp_path))
    vm_snapshots.save_schedule("vm-1", enabled=True, cadence="hourly", keep=1, quiesce=True)
    removed = []
    monkeypatch.setattr(vm_snapshots, "list_snapshot_names", lambda dp: ["manual-keep", "auto-1", "auto-2"])
    monkeypatch.setattr(
        vm_snapshots, "delete_snapshot", lambda vid, n, dp, running: removed.append((vid, n, dp, running))
    )
    runs = vm_snapshots.run_due_schedules(
        now=10000.0,
        vms_loader=lambda: [{"id": "vm-1", "disk_path": "/vms/vm-1/disk.qcow2"}],
        running_checker=lambda _vid: True,
        snapshot_fn=lambda vid, name, **_kw: {"name": name, "mode": "live"},
    )
    assert runs[0]["ok"] is True
    assert removed == [("vm-1", "auto-1", "/vms/vm-1/disk.qcow2", True)]


def test_a_vm_without_a_disk_path_uses_its_usual_disk(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(vm_snapshots, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr("backend.services.pool_places.vms_root", lambda _d: str(tmp_path / "vms"))
    vm_snapshots.save_schedule("vm-2", enabled=True, cadence="daily", keep=3, quiesce=False)
    used = []
    vm_snapshots.run_due_schedules(
        now=200000.0,
        vms_loader=lambda: [{"id": "vm-2"}],
        running_checker=lambda _vid: False,
        snapshot_fn=lambda vid, name, disk_path, **_kw: used.append(disk_path) or {"name": name},
        list_snaps_fn=lambda dp: [],
        delete_snap_fn=lambda n, dp: None,
    )
    assert used == [str(tmp_path / "vms" / "vm-2" / "disk.qcow2")]


def _sealing(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(pool_encryption, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(pool_encryption.machine_key, "has_chip", lambda do=None: True)
    seen: list[list[str]] = []

    def do(cmd, feed=None):
        seen.append(cmd)
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            Path(cmd[-1]).write_text("sealed", encoding="utf-8")
        if cmd[:2] == ["systemd-creds", "decrypt"]:
            return 0, "ABCD-EFGH-IJKL-MNOP-QRST", ""
        if cmd[:2] == ["zfs", "get"]:
            return 0, "aes-256-gcm\navailable\n", ""
        return 0, "", ""

    pool_encryption.set_auto_unlock_here(
        "tank",
        enabled=True,
        recovery_key="ABCD-EFGH-IJKL-MNOP-QRST",
        do=do,
        strict_pcr7=True,
        recovery_key_confirmed=True,
    )
    seen.clear()
    return do, seen


def test_a_new_recovery_key_stays_locked_to_secure_boot(monkeypatch, tmp_path: Path):
    do, seen = _sealing(monkeypatch, tmp_path)
    new = pool_encryption.rotate_key_here("tank", do=do)["recovery_key"]
    res = pool_encryption.confirm_key_here("tank", new, do=do)
    assert res["sealed_to"] == "chip+pcr7"
    assert any("--tpm2-pcrs=7" in cmd for cmd in seen)
    assert pool_encryption.has_pcr7_lock("tank") is True


def test_a_renamed_pool_stays_locked_to_secure_boot(monkeypatch, tmp_path: Path):
    do, seen = _sealing(monkeypatch, tmp_path)
    assert pool_encryption.move_key("tank", "vault", do=do) is True
    assert any("--tpm2-pcrs=7" in cmd for cmd in seen)
    assert pool_encryption.has_pcr7_lock("vault") is True
    assert pool_encryption.has_pcr7_lock("tank") is False


def test_the_remote_access_plan_never_puts_kibotos_page_on_the_internet(monkeypatch):
    monkeypatch.setattr(zero_vpn_access, "_web_port", lambda: 9443)
    plan = zero_vpn_access.build_zero_vpn_plan(
        ts_state={}, cloudflared_active=False, apps=[], tailscale_bin="", funnel={}
    )
    steps = {p["id"]: " ".join(p["steps"]) for p in plan["providers"]}
    assert "funnel --bg" not in steps["tailscale_funnel"] and "port 8443" in steps["tailscale_funnel"]
    # Cloudflare reaches Kiboto's own port, but only the portal's and share links' paths
    assert "^/(api/fs/shared|portal)(/|$)" in steps["cloudflare_tunnel"] and ":9443" in steps["cloudflare_tunnel"]
    assert plan["kiboto_page_public"] is False and "8082" not in " ".join(steps.values())
