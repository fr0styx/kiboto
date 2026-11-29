"""Regression tests for Batch 3.2 (r563): opt-in TPM 2.0 Strict Secure Boot Lock (PCR 7)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.hardware.pal import pool_encryption


def test_seal_key_supports_opt_in_strict_pcr7(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pool_encryption, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(pool_encryption.machine_key, "has_chip", lambda do=None: True)
    seen: list[list[str]] = []

    def fake_do(cmd: list[str], feed: str | None = None):
        seen.append(cmd)
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            Path(cmd[-1]).write_text("sealed", encoding="utf-8")
            return 0, "", ""
        if cmd[:2] == ["systemd-creds", "decrypt"]:
            return 0, "ABCD-EFGH-IJKL-MNOP-QRST", ""
        if cmd[:2] == ["zfs", "get"]:
            return 0, "aes-256-gcm\navailable\n", ""
        return 0, "", ""

    # Strict PCR 7 requires explicit recovery_key_confirmed=True
    with pytest.raises(ValueError, match="backed up the recovery key"):
        pool_encryption.set_auto_unlock_here(
            "tank", enabled=True, recovery_key="ABCD-EFGH-IJKL-MNOP-QRST", do=fake_do, strict_pcr7=True
        )

    # Enabling with recovery_key_confirmed seals with --tpm2-pcrs=7
    res = pool_encryption.set_auto_unlock_here(
        "tank",
        enabled=True,
        recovery_key="ABCD-EFGH-IJKL-MNOP-QRST",
        do=fake_do,
        strict_pcr7=True,
        recovery_key_confirmed=True,
    )
    assert res["sealed_to"] == "chip+pcr7"
    assert res["strict_pcr7"] is True
    assert any("--tpm2-pcrs=7" in cmd for cmd in seen)
    assert pool_encryption.key_status_here("tank")["strict_pcr7"] is True

    # Re-sealing back to default (strict_pcr7=False) without passing recovery_key unseals and re-seals
    seen.clear()
    res2 = pool_encryption.set_auto_unlock_here("tank", enabled=True, do=fake_do, strict_pcr7=False)
    assert res2["sealed_to"] == "chip"
    assert res2["strict_pcr7"] is False
    assert any("--tpm2-pcrs=" in cmd for cmd in seen)
    assert pool_encryption.has_pcr7_lock("tank") is False

    # Disabling removes both credential and marker
    res3 = pool_encryption.set_auto_unlock_here("tank", enabled=False, do=fake_do)
    assert res3["auto_unlock"] is False and res3["strict_pcr7"] is False


def test_strict_pcr7_requires_tpm_chip(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pool_encryption, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(pool_encryption.machine_key, "has_chip", lambda do=None: False)
    with pytest.raises(ValueError, match="TPM 2.0"):
        pool_encryption.seal_key("tank", "ABCD-EFGH-IJKL-MNOP-QRST", do=lambda *a, **k: (0, "", ""), strict_pcr7=True)


def test_pcr7_edge_branches_and_api_forwarding(monkeypatch, tmp_path: Path) -> None:
    from types import SimpleNamespace

    from backend.api import storage as storage_api

    monkeypatch.setattr(pool_encryption, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(pool_encryption.machine_key, "has_chip", lambda do=None: True)
    assert pool_encryption.has_pcr7_lock("../bad") is False

    def fake_locked(cmd: list[str], feed: str | None = None):
        if cmd[:2] == ["zfs", "get"]:
            return 0, "aes-256-gcm\nunavailable\n", ""
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            Path(cmd[-1]).write_text("sealed", encoding="utf-8")
            return 0, "", ""
        return 0, "", ""

    monkeypatch.setattr(
        pool_encryption,
        "unlock_pool_here",
        lambda pool_id, **kw: {"pool_id": pool_id, "auto_unlock": True, "sealed_to": "chip"},
    )
    res_locked = pool_encryption.set_auto_unlock_here(
        "vault",
        enabled=True,
        recovery_key="ABCD-EFGH-IJKL-MNOP-QRST",
        do=fake_locked,
        strict_pcr7=True,
        recovery_key_confirmed=True,
    )
    assert res_locked["sealed_to"] == "chip+pcr7" and res_locked["strict_pcr7"] is True

    # No-op when saved key already matches requested strict_pcr7
    res_noop = pool_encryption.set_auto_unlock_here(
        "vault",
        enabled=True,
        do=lambda cmd, feed=None: (0, "aes-256-gcm\navailable\n", "") if cmd[:2] == ["zfs", "get"] else (0, "", ""),
        strict_pcr7=True,
        recovery_key_confirmed=True,
    )
    assert res_noop["auto_unlock"] is True and res_noop["strict_pcr7"] is True

    # API route forwards strict_pcr7 & recovery_key_confirmed
    seen: dict = {}
    monkeypatch.setattr(storage_api, "_require_manageable_pool_adapter", lambda: None)
    monkeypatch.setattr(storage_api, "_check_admin_password", lambda p, pw: None)
    monkeypatch.setattr(
        pool_encryption,
        "set_auto_unlock",
        lambda pool_id, **kw: seen.update(pool_id=pool_id, **kw) or {"pool_id": pool_id, **kw},
    )
    req = storage_api.StoragePoolAutoUnlockRequest(
        enabled=True, recovery_key="ABCD-EFGH-IJKL-MNOP-QRST", strict_pcr7=True, recovery_key_confirmed=True
    )
    out = storage_api.set_storage_pool_auto_unlock("vault", req, SimpleNamespace(username="admin"))
    assert out["strict_pcr7"] is True and seen["recovery_key_confirmed"] is True
