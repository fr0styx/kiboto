"""B3-2: a new or rotated pool key is always shown, also when it cannot be sealed to the machine."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.hardware.pal import generic_linux
from backend.hardware.pal import pool_encryption as pe


def test_sealing_after_create_is_best_effort(monkeypatch):
    def no_seal(name, key):
        raise RuntimeError("systemd-creds failed")

    monkeypatch.setattr(pe, "seal_key", no_seal)
    assert generic_linux._seal_after_create("vault", "K") == ""
    monkeypatch.setattr(pe, "seal_key", lambda name, key: "chip")
    assert generic_linux._seal_after_create("vault", "K") == "chip"


@pytest.fixture
def zfs_pool(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path))
    (tmp_path / "vault.cred").write_text("old sealed key")
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pe, "_luks_row", lambda pool_id: None)
    monkeypatch.setattr(pe, "_keep_box", lambda *a, **k: None)
    monkeypatch.setattr(pe, "has_pcr7_lock", lambda pool_id: False)
    return tmp_path


def _rotate(pool_id):
    """Both steps (3 Dec): the new key, then it typed back."""
    do = lambda cmd, feed=None: (0, "", "")  # noqa: E731
    new = pe.rotate_key_here(pool_id, do=do)["recovery_key"]
    return {**pe.confirm_key_here(pool_id, new, do=do), "recovery_key": new}


def test_a_zfs_rotation_answers_the_new_key_when_it_cannot_be_sealed(zfs_pool, monkeypatch):
    def no_seal(pool_id, key, do=None, strict_pcr7=False):
        raise RuntimeError("TPM in lockout")

    monkeypatch.setattr(pe, "seal_key", no_seal)
    out = _rotate("vault")
    assert out["recovery_key"] and out["auto_unlock"] is False and out["auto_unlock_failed"] is True
    assert not (zfs_pool / "vault.cred").exists()  # the old key sealed opens nothing any more


def test_a_zfs_rotation_that_seals_says_so(zfs_pool, monkeypatch):
    monkeypatch.setattr(pe, "seal_key", lambda pool_id, key, do=None, strict_pcr7=False: "chip")
    out = _rotate("vault")
    assert out["auto_unlock"] is True and out["sealed_to"] == "chip" and "auto_unlock_failed" not in out


def test_a_failed_zfs_rotation_takes_the_pcr7_mark_and_the_box_with_the_sealed_key(zfs_pool, monkeypatch):
    (zfs_pool / "vault.pcr7").write_text("7\n")
    monkeypatch.setattr(pe, "_pcr7_marker_path", lambda pool_id: str(zfs_pool / f"{pool_id}.pcr7"))
    boxes = []
    monkeypatch.setattr(pe, "_keep_box", lambda pool_id, key, do, force=False: boxes.append(pe.has_saved_key(pool_id)))

    def no_seal(pool_id, key, do=None, strict_pcr7=False):
        raise RuntimeError("TPM in lockout")

    monkeypatch.setattr(pe, "seal_key", no_seal)
    out = _rotate("vault")
    assert out["auto_unlock_failed"] is True
    assert not (zfs_pool / "vault.pcr7").exists() and not (zfs_pool / "vault.cred").exists()
    assert boxes == [False]  # the box is kept after the seal, as the pool now asks at each start


def test_a_mark_that_cannot_be_written_leaves_the_old_sealed_key(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path))
    (tmp_path / "vault.cred").write_text("old")
    monkeypatch.setattr(pe, "_pcr7_marker_path", lambda pool_id: str(tmp_path / "no-such-folder" / "vault.pcr7"))
    monkeypatch.setattr(pe.machine_key, "has_chip", lambda do: True)

    def do(cmd, feed=None):
        Path(cmd[-1]).write_text("new")
        return 0, "", ""

    with pytest.raises(OSError):
        pe.seal_key("vault", "K", do=do, strict_pcr7=True)
    assert (tmp_path / "vault.cred").read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["vault.cred"]


def test_an_unlock_on_a_new_system_disk_keeps_the_box_that_opened_it(tmp_path, monkeypatch):
    """A3: no key is sealed yet after a new system disk; the unlock removed the box."""
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, True))
    monkeypatch.setattr(pe, "_luks_row", lambda pool_id: None)
    monkeypatch.setattr(pe, "_key_from_box", lambda pool_id, typed, do: "POOLKEY" if typed == "MACHINEKEY" else "")
    boxes, fed = [], []
    monkeypatch.setattr(pe, "_keep_box", lambda pool_id, key, do, force=False: boxes.append(key))
    monkeypatch.setattr(pe, "normalize_key", lambda k: k)

    def do(cmd, feed=None):
        fed.append((cmd[:2], feed))
        return 0, "", ""

    out = pe.unlock_pool_here("vault", recovery_key="MACHINEKEY", do=do)
    assert out["status"] == "unlocked" and boxes == []  # nothing sealed here: the box stays as it is
    assert (["zfs", "load-key"], "POOLKEY\n") in fed


def test_auto_unlock_seals_the_pools_key_never_an_unchecked_one(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pe, "_luks_row", lambda pool_id: None)
    monkeypatch.setattr(pe, "_key_from_box", lambda pool_id, typed, do: "POOLKEY" if typed == "MACHINEKEY" else "")
    monkeypatch.setattr(pe, "_keep_box", lambda *a, **k: None)
    monkeypatch.setattr(pe, "normalize_key", lambda k: k)
    sealed = []
    monkeypatch.setattr(pe, "seal_key", lambda pool_id, key, do=None, strict_pcr7=False: sealed.append(key) or "chip")

    def do(cmd, feed=None):
        if cmd[:3] == ["zfs", "load-key", "-n"]:
            return (0, "", "") if feed == "POOLKEY\n" else (255, "", "Key load error: Incorrect key provided")
        return 0, "", ""

    assert pe.set_auto_unlock_here("vault", True, recovery_key="MACHINEKEY", do=do)["auto_unlock"] is True
    assert sealed == ["POOLKEY"]
    with pytest.raises(ValueError, match="did not unlock"):
        pe.set_auto_unlock_here("vault", True, recovery_key="WRONG", do=do)
    assert sealed == ["POOLKEY"]
