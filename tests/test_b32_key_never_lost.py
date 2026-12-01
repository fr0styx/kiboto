"""B3-2: a new or rotated pool key is always shown, also when it cannot be sealed to the machine."""

from __future__ import annotations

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


def test_a_zfs_rotation_answers_the_new_key_when_it_cannot_be_sealed(zfs_pool, monkeypatch):
    def no_seal(pool_id, key, do=None, strict_pcr7=False):
        raise RuntimeError("TPM in lockout")

    monkeypatch.setattr(pe, "seal_key", no_seal)
    out = pe.rotate_key_here("vault", do=lambda cmd, feed=None: (0, "", ""))
    assert out["recovery_key"] and out["auto_unlock"] is False and out["auto_unlock_failed"] is True
    assert not (zfs_pool / "vault.cred").exists()  # the old key sealed opens nothing any more


def test_a_zfs_rotation_that_seals_says_so(zfs_pool, monkeypatch):
    monkeypatch.setattr(pe, "seal_key", lambda pool_id, key, do=None, strict_pcr7=False: "chip")
    out = pe.rotate_key_here("vault", do=lambda cmd, feed=None: (0, "", ""))
    assert out["auto_unlock"] is True and out["sealed_to"] == "chip" and "auto_unlock_failed" not in out
