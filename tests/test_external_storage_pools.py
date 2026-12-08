"""
Unit and Integration Tests for Batch 3 Community Features:
1. External JBOD USB/TB Storage Pool Lifecycle (Export, Detach, Import, Discovery).
2. Canonical persistent /dev/disk/by-id/ resolution invariant.
"""

import os
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.hardware.pal_storage import (
    GenericLinuxStorageAdapter,
    PlatformCapabilityError,
    PlatformType,
    UnraidStorageAdapter,
)
from backend.main import app


@pytest.fixture(autouse=True)
def isolated_storage_env(monkeypatch, tmp_path):
    test_storage = tmp_path / "storage"
    test_storage.mkdir()
    test_data = tmp_path / "data"
    test_data.mkdir()

    monkeypatch.setattr("backend.hardware.pal.base.POOL_PATH", str(test_storage))
    monkeypatch.setattr("backend.config.POOL_PATH", str(test_storage))
    monkeypatch.setattr("backend.config.DATA_DIR", str(test_data))
    monkeypatch.setattr("backend.hardware.pal_storage._CACHED_ADAPTER", None)
    yield


# ==============================================================================
# 1. Canonical /dev/disk/by-id/ Resolution Invariant
# ==============================================================================


def test_resolve_disk_path_by_id_symlink(tmp_path, monkeypatch):
    """Verifies _resolve_disk_path prefers persistent /dev/disk/by-id identifiers."""
    adapter = GenericLinuxStorageAdapter()

    # Create mock /dev/disk/by-id directory
    by_id_dir = tmp_path / "dev" / "disk" / "by-id"
    by_id_dir.mkdir(parents=True)
    real_dev = tmp_path / "dev" / "sde"
    real_dev.touch()

    # Create symlinks: partition link (should be skipped), ata link, and wwn link (top priority)
    part_link = by_id_dir / "ata-WDC_WD40EFRX_123-part1"
    part_link.symlink_to(real_dev)
    ata_link = by_id_dir / "ata-WDC_WD40EFRX_123"
    ata_link.symlink_to(real_dev)
    wwn_link = by_id_dir / "wwn-0x5000cca234"
    wwn_link.symlink_to(real_dev)

    # Mock by_id directory searching
    monkeypatch.setattr("backend.hardware.pal.base.HOST_DEV", str(tmp_path / "dev"))
    resolved = adapter._resolve_disk_path("sde")
    # Should resolve to top-ranked WWN identifier
    assert resolved == str(wwn_link)

    # Fallback when no by-id exists
    resolved_fallback = adapter._resolve_disk_path("sdz")
    assert resolved_fallback in ("/dev/sdz", f"{tmp_path}/dev/sdz")


# ==============================================================================
# 2. Pool Export & Safe Detachment Lifecycle
# ==============================================================================


def _listed(adapter, pool_id, fs_type, mountpoint):
    """Makes the adapter's system have this pool. Pool actions find their pool in the list of
    pools (SET-06); they used to build a path from the id and never looked."""
    from backend.hardware.pal.base import StoragePool

    kind = "zfs_pool" if fs_type == "zfs" else "single"
    pool = StoragePool(id=pool_id, name=pool_id, pool_type=kind, fs_type=fs_type, mountpoint=mountpoint)
    adapter.list_pools = lambda: [pool]


def test_export_pool_zfs_success(monkeypatch, tmp_path):
    adapter = GenericLinuxStorageAdapter()
    recorded_cmds = []

    def mock_run_cmd(cmd):
        recorded_cmds.append(cmd)
        if cmd[:2] == ["zpool", "status"]:
            return 0, "pool: ext_backup_pool state: ONLINE", ""
        if cmd[:2] == ["zfs", "get"]:
            return 0, str(tmp_path / "ext_backup_pool"), ""
        if cmd[0] in ("sync", "zpool"):
            return 0, "", ""
        return 0, "", ""

    adapter._run_cmd = mock_run_cmd
    _listed(adapter, "ext_backup_pool", "zfs", None)

    res = adapter.export_pool("ext_backup_pool", force=False)
    assert res["status"] == "exported"
    assert res["pool_id"] == "ext_backup_pool"
    assert res["fs_type"] == "zfs"
    assert res["safe_to_disconnect"] is True
    assert any("sync" in c[0] for c in recorded_cmds)
    assert any("export" in c[1] for c in recorded_cmds if len(c) > 1 and c[0] == "zpool")


def test_export_pool_busy_without_force(monkeypatch, tmp_path):
    """The programs holding the pool are read from /proc (a pretend one here), never with fuser:
    Kiboto OS has no fuser, so the check never saw a busy pool there."""
    from backend.hardware.pal import pool_erase

    adapter = GenericLinuxStorageAdapter()
    mount_dir = tmp_path / "busy_pool"
    mount_dir.mkdir()
    mp = os.path.realpath(mount_dir)
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "self" / "mountinfo").write_text(f"40 21 0:44 / {mp} rw - xfs /dev/sdb rw\n")
    for pid, held in ((1234, f"{mp}/a.db"), (5678, f"{mp}/b"), (9012, "/elsewhere/c")):
        (proc / str(pid) / "fd").mkdir(parents=True)
        os.symlink(held, proc / str(pid) / "fd" / "3")
    (proc / "1234" / "comm").write_text("sleep\n")  # 5678's name can't be read: it ended
    monkeypatch.setattr(pool_erase, "PROC", str(proc))
    ran = []

    def mock_run_cmd(cmd):
        ran.append(cmd)
        if cmd[:2] == ["zpool", "status"]:
            return 1, "", "no such pool"
        return 0, "", ""

    adapter._run_cmd = mock_run_cmd
    adapter._pool_path = str(tmp_path)
    _listed(adapter, "busy_pool", "xfs", str(mount_dir))

    # Without force: each program is named, and nothing is unmounted
    res = adapter.export_pool("busy_pool", force=False)
    assert res["status"] == "in_use"
    assert "in use by 2 program(s): sleep (1234), PID 5678 (5678)." in res["message"]
    assert [(h["pid"], h["kind"]) for h in res["holders"]] == [(1234, "other"), (5678, "other")]
    assert not [c for c in ran if c[0] in ("fuser", "umount")]

    # Force without the administrator's yes to these programs stops nothing (FORCE-EJECT)
    assert adapter.export_pool("busy_pool", force=True)["status"] == "in_use"
    assert not [c for c in ran if c[0] in ("fuser", "umount", "kill", "systemctl")]

    # Once they let go, the eject goes through
    for pid in (1234, 5678):
        os.remove(proc / str(pid) / "fd" / "3")
    res = adapter.export_pool("busy_pool", force=False)
    assert res["status"] == "exported"
    assert res["safe_to_disconnect"] is True
    assert not [c for c in ran if c[0] == "fuser"]


def test_unraid_export_pool_guardrails():
    adapter = UnraidStorageAdapter()

    # Primary unraid_array or default_pool is protected
    with pytest.raises(PlatformCapabilityError, match="Observer mode active"):
        adapter.export_pool("unraid_array")

    with pytest.raises(PlatformCapabilityError, match="Observer mode active"):
        adapter.export_pool("default_pool")

    # External detached ZFS pool can be exported
    def mock_run_cmd(cmd):
        if cmd[:2] == ["zpool", "status"]:
            return 0, "ONLINE", ""
        return 0, "", ""

    adapter._run_cmd = mock_run_cmd
    res = adapter.export_pool("usb_das_pool", force=False)
    assert res["status"] == "exported"
    assert res["safe_to_disconnect"] is True


# ==============================================================================
# 3. External Pool Discovery & Import
# ==============================================================================


def test_discover_external_pools_parsing():
    adapter = GenericLinuxStorageAdapter()
    sample_zpool_import = """
   pool: ext_das_vault
     id: 178239019283019283
  state: ONLINE
 action: The pool can be imported using its name or numeric identifier.
 config:

    ext_das_vault  ONLINE
      sda          ONLINE
      sdb          ONLINE

   pool: backup_offsite
     id: 998877665544332211
  state: ONLINE
 action: The pool can be imported using its name or numeric identifier.
 config:

    backup_offsite ONLINE
      sdc          ONLINE
"""
    adapter._run_cmd = lambda cmd: (0, sample_zpool_import, "") if cmd == ["zpool", "import"] else (1, "", "")

    discovered = adapter.discover_external_pools()
    assert len(discovered) == 2
    assert discovered[0]["pool_id"] == "ext_das_vault"
    assert discovered[0]["fs_type"] == "zfs"
    assert discovered[0]["status"] == "ONLINE"
    assert discovered[1]["pool_id"] == "backup_offsite"


def test_import_pool_zfs():
    adapter = GenericLinuxStorageAdapter()
    recorded_cmds = []

    def mock_run_cmd(cmd):
        recorded_cmds.append(cmd)
        return 0, "", ""

    adapter._run_cmd = mock_run_cmd
    res = adapter.import_pool("ext_das_vault", fs_type="zfs")
    assert res["status"] == "imported"
    assert res["pool_id"] == "ext_das_vault"
    # a pool Kiboto has no record of is opened for reading only, and never forced unasked
    assert recorded_cmds[0] == [
        "zpool",
        "import",
        "-o",
        "readonly=on",
        "-o",
        "cachefile=none",
        "-N",
        "ext_das_vault",
    ]
    assert res["read_only"] is True


# ==============================================================================
# 4. REST API Endpoint Integration Tests
# ==============================================================================


def test_storage_api_export_and_discover(client, auth_headers):
    mock_platform = MagicMock()
    mock_platform.discover_external_pools.return_value = [{"pool_id": "ext_pool", "fs_type": "zfs", "status": "ONLINE"}]
    mock_platform.export_pool.return_value = {"status": "exported", "safe_to_disconnect": True}
    mock_platform.import_pool.return_value = {"status": "imported", "pool_id": "ext_pool"}

    with (
        patch("backend.api.storage.get_storage_platform", return_value=mock_platform),
        patch("backend.api.storage._in_container", return_value=False),  # the look is closed in a container (SET-09)
    ):
        # 1. Discover external pools
        res = client.get("/api/storage/pools/discover", headers=auth_headers)
        assert res.status_code == 200
        assert len(res.json()["discovered_pools"]) == 1
        assert res.json()["discovered_pools"][0]["pool_id"] == "ext_pool"

        # 2. Export pool endpoint
        exp_res = client.post("/api/storage/pools/ext_pool/export", json={"force": False}, headers=auth_headers)
        assert exp_res.status_code == 200
        assert exp_res.json()["safe_to_disconnect"] is True

        # 3. Import pool endpoint
        imp_res = client.post(
            "/api/storage/pools/import", json={"pool_id": "ext_pool", "fs_type": "zfs"}, headers=auth_headers
        )
        assert imp_res.status_code == 200
        assert imp_res.json()["status"] == "imported"


def test_a_failed_take_in_is_an_error_not_a_200(client, auth_headers):
    """A pool taken in by its label whose mount failed answered 200 with "status": "error" inside,
    and the page said it was imported."""
    platform = MagicMock()
    platform.import_pool.return_value = {"status": "error", "pool_id": "dt", "message": "Failed to mount: no label"}
    with patch("backend.api.storage.get_storage_platform", return_value=platform):
        res = client.post("/api/storage/pools/import", json={"pool_id": "dt", "fs_type": "ext4"}, headers=auth_headers)
    assert res.status_code == 422
    assert res.json()["error"] == "pool_mount_failed" and "no label" in res.json()["detail"]


def test_a_failed_import_leaves_no_locked_folder_behind(tmp_path, monkeypatch):
    adapter = GenericLinuxStorageAdapter()
    ran = []

    def run(cmd, *a, **k):
        ran.append(cmd[0])
        return (32, "", "Can't lookup blockdev") if cmd[0] == "mount" else (0, "", "")

    monkeypatch.setattr(adapter, "_run_cmd", run)
    mnt = tmp_path / "storage" / "nopool"
    res = adapter.import_pool("nopool", fs_type="ext4")
    assert res["status"] == "error" and not mnt.exists() and ran.count("chattr") == 2

    kept = tmp_path / "storage" / "kept"
    kept.mkdir()
    adapter.import_pool("kept", fs_type="ext4")
    assert kept.is_dir()  # a folder that was there before stays
