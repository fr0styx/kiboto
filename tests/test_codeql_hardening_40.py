"""Regression tests for CodeQL security hardening across path confinement, log sanitization,
exception redaction, and secure-by-default file permissions."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend import fsutil, held_subvolume
from backend.api import file_versions as fv_api
from backend.hardware.pal import drive_replace, generic_linux, pool_key_rotation
from backend.services import avatars, notifications, object_lock, offsite_backup, system_disk_move, vm_places, vm_unit


def test_atomic_write_text_defaults_to_owner_only(tmp_path):
    target = tmp_path / "secret.txt"
    fsutil.atomic_write_text(str(target), "hello")
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
    pub = tmp_path / "pub.txt"
    fsutil.atomic_write_text(str(pub), "hello", mode=0o644)
    assert stat.S_IMODE(os.stat(pub).st_mode) == 0o644


def test_fsutil_hand_over_sanitizes_logged_path(tmp_path, monkeypatch, caplog):
    f = tmp_path / "a.json"
    f.write_text("{}")
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", lambda _p: (99999, 99999))
    monkeypatch.setattr(os, "chown", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("denied")))
    with caplog.at_level("WARNING"):
        fsutil._hand_over(str(f), "/tmp/line1\nline2")
    assert "\\n" in caplog.text


def test_test_single_channel_hides_raw_exception_message(monkeypatch, caplog):
    monkeypatch.setattr(
        notifications,
        "_dispatch_ntfy",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("internal secret traceback")),
    )
    with caplog.at_level("WARNING"):
        res = notifications.test_single_channel("ntfy", {"ntfy_topic": "demo"})
    assert res["success"] is False
    assert "internal secret traceback" not in res["message"]
    assert res["message"] == "Failed to send test alert via ntfy."


def test_lock_check_error_uses_reason_and_redacts_config_exception(monkeypatch):
    err = object_lock.LockCheckError("bucket missing")
    assert err.reason == "bucket missing"
    monkeypatch.setattr(offsite_backup, "get_repo", lambda _id: {"location": "rclone:s3:b"})
    monkeypatch.setattr(offsite_backup, "_update", lambda *_a, **_k: None)
    monkeypatch.setattr(object_lock, "check", lambda _loc: (_ for _ in ()).throw(err))
    out = offsite_backup.check_lock("r1")
    assert out["ok"] is False and out["error"] == "bucket missing"

    def _boom(self, *_a, **_k):
        raise OSError("raw-os-path-leak")

    monkeypatch.setattr("configparser.RawConfigParser.read", _boom)
    with pytest.raises(object_lock.LockCheckError) as exc_info:
        object_lock.remote_settings("s3", "/nonexistent")
    assert "raw-os-path-leak" not in exc_info.value.reason


def test_replace_error_reason_flows_without_str_e(tmp_path, monkeypatch):
    adapter = generic_linux.GenericLinuxStorageAdapter(pool_path=str(tmp_path))
    err = drive_replace.ReplaceError("busy", "Drive is busy.")
    assert err.reason == "Drive is busy."
    monkeypatch.setattr(drive_replace, "erase", lambda *_a, **_k: (_ for _ in ()).throw(err))
    assert adapter._erase_drive_here("/dev/sdz", "ERASE") == {
        "erased": False,
        "why": "busy",
        "message": "Drive is busy.",
    }
    monkeypatch.setattr(adapter, "resolve_pool", lambda _p: type("P", (), {"read_only": False})())
    monkeypatch.setattr("backend.hardware.pal.spare_copy.start", lambda *_a, **_k: (_ for _ in ()).throw(err))
    assert adapter._copy_to_spare_here("tank", "A", "B") == {
        "started": False,
        "why": "busy",
        "message": "Drive is busy.",
    }
    monkeypatch.setattr(drive_replace, "start", lambda *_a, **_k: (_ for _ in ()).throw(err))
    assert adapter._replace_drive_here("tank", "A", "B") == {
        "started": False,
        "why": "busy",
        "message": "Drive is busy.",
    }


def test_vm_unit_confines_drop_socket_dir_and_sanitizes_logs(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(vm_unit, "VM_RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(vm_unit, "_tmp_base", lambda: str(tmp_path / "tmp"))
    d = tmp_path / "tmp" / "vm1"
    d.mkdir(parents=True)
    assert vm_unit.drop_socket_dir("vm1") is True
    assert not d.exists()

    d.mkdir(parents=True)
    (d / "keep").write_text("x")
    with caplog.at_level("DEBUG"):
        assert vm_unit.drop_socket_dir("vm1") is False
    assert "vm1" in caplog.text

    monkeypatch.setattr(os, "makedirs", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("nope")))
    with caplog.at_level("WARNING"):
        assert vm_unit.vm_socket_dir("vm2") == "/tmp"
    assert "vm2" in caplog.text

    monkeypatch.setattr(vm_unit, "in_units", lambda: True)
    monkeypatch.setattr("backend.door.call", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("down")))
    with caplog.at_level("WARNING"):
        vm_unit.forget("vm3")
    assert "vm3" in caplog.text


def test_avatars_path_confines_inside_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(avatars.config, "DATA_DIR", str(tmp_path))
    p = avatars._path("user_1", "-256.webp")
    assert p == str((tmp_path / "avatars" / "user_1-256.webp").resolve())
    assert avatars._path("../escape", "-256.webp") is None
    assert avatars._path("user_1", "/../../etc/passwd") is None


def test_file_versions_inside_rejects_traversal_and_invalid_basename(tmp_path, monkeypatch):
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setattr(fv_api, "ALLOWED_BROWSE_ROOTS", [str(root)])
    assert fv_api._inside(str(root / "notes.txt")) == str((root / "notes.txt").resolve())
    with pytest.raises(HTTPException) as exc:
        fv_api._inside(str(root))
    assert exc.value.status_code in (400, 403)
    monkeypatch.setattr(fv_api, "resolve_within", lambda *_a, **_k: str(root))
    with pytest.raises(HTTPException) as exc2:
        fv_api._inside("/")
    assert exc2.value.status_code == 400


def test_held_subvolume_and_vm_places_confine_names(tmp_path, monkeypatch):
    fd = os.open(str(tmp_path), os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(ValueError):
            held_subvolume.delete_at(fd, "../outside", str(tmp_path))
    finally:
        os.close(fd)

    monkeypatch.setattr(vm_places, "root", lambda: str(tmp_path))
    monkeypatch.setattr(vm_places, "_is_vm_id", lambda _n: True)
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.drop_here("../escape")


def test_import_pool_and_key_rotation_and_mark_of_confine_paths(tmp_path):
    store = tmp_path / "pools"
    store.mkdir()
    adapter = generic_linux.GenericLinuxStorageAdapter(pool_path=str(store))
    with pytest.raises(ValueError, match="storage folder"):
        adapter._import_pool_here("docs", fs_type="ext4", target_mount=str(tmp_path / "outside"))
    with pytest.raises(ValueError):
        adapter._import_pool_here("../escape", fs_type="ext4")

    p = pool_key_rotation.pending_path(str(tmp_path), "tank")
    assert Path(p).parent == tmp_path.resolve()
    assert system_disk_move.mark_of(str(tmp_path / "vms")) == str(tmp_path / "vms.kiboto-move.json")


def test_grow_and_merge_errors_use_reason_attribute(tmp_path, monkeypatch):
    from backend.hardware.pal import pool_grow
    from backend.services import tier_merge

    g_err = pool_grow.GrowError("too_small", "Drive is smaller than the pool.")
    assert g_err.reason == "Drive is smaller than the pool."
    adapter = generic_linux.GenericLinuxStorageAdapter(pool_path=str(tmp_path))
    monkeypatch.setattr(adapter, "resolve_pool", lambda _p: object())
    monkeypatch.setattr(pool_grow, "start", lambda *_a, **_k: (_ for _ in ()).throw(g_err))
    assert adapter._grow_pool_here("tank", "add", "mirror", ["/dev/sdz"]) == {
        "started": False,
        "why": "too_small",
        "message": "Drive is smaller than the pool.",
    }

    m_err = tier_merge.MergeError("exists", "Already merged.")
    assert m_err.reason == "Already merged."


def test_smbd_wrong_passdb_detects_stale_stock_passdb(tmp_path):
    from backend.services import samba_host

    pid_file = tmp_path / "smbd.pid"
    assert samba_host._smbd_wrong_passdb("/var/lib/kiboto-samba/private", str(pid_file), str(tmp_path)) is False
    pid_file.write_text("not-a-pid\n")
    assert samba_host._smbd_wrong_passdb("/var/lib/kiboto-samba/private", str(pid_file), str(tmp_path)) is False

    pid_file.write_text("4242\n")
    fd_dir = tmp_path / "4242" / "fd"
    fd_dir.mkdir(parents=True)
    os.symlink("/var/lib/kiboto-samba/private/passdb.tdb", fd_dir / "25")
    assert samba_host._smbd_wrong_passdb("/var/lib/kiboto-samba/private", str(pid_file), str(tmp_path)) is False

    os.unlink(fd_dir / "25")
    os.symlink("/var/lib/samba/private/passdb.tdb", fd_dir / "25")
    assert samba_host._smbd_wrong_passdb("/var/lib/kiboto-samba/private", str(pid_file), str(tmp_path)) is True
