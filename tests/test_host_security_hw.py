"""Unit tests for hardware security posture (TPM 2.0, Secure Boot, AES-NI & entropy)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_security_hw


def test_collect_reads_tpm_secure_boot_entropy_and_crypto_flags(tmp_path: Path):
    proc = tmp_path / "proc"
    sys = tmp_path / "sys"
    (proc / "sys" / "kernel" / "random").mkdir(parents=True)
    (proc / "sys" / "kernel" / "random" / "entropy_avail").write_text("256\n", encoding="utf-8")
    (proc / "sys" / "kernel" / "random" / "poolsize").write_text("256\n", encoding="utf-8")
    (proc / "cpuinfo").write_text("processor\t: 0\nflags\t\t: fpu aes sha_ni avx2 rdrand\n", encoding="utf-8")

    (sys / "class" / "tpm" / "tpm0").mkdir(parents=True)
    (sys / "class" / "tpm" / "tpm0" / "tpm_version_major").write_text("2\n", encoding="utf-8")
    (sys / "firmware" / "efi" / "efivars").mkdir(parents=True)
    (sys / "firmware" / "efi" / "efivars" / "SecureBoot-8be4df61").write_bytes(b"\x06\x00\x00\x00\x01")
    (sys / "class" / "misc" / "hw_random").mkdir(parents=True)
    (sys / "class" / "misc" / "hw_random" / "rng_current").write_text("tpm-rng-0\n", encoding="utf-8")

    res = host_security_hw.collect(proc_root=str(proc), sys_root=str(sys))
    assert res["tpm_present"] is True
    assert res["tpm_version"] == "2.0"
    assert res["tpm_devices"] == ["tpm0"]
    assert res["secure_boot"] == "enabled"
    assert res["entropy_bits"] == 256
    assert res["hw_rng"] == "tpm-rng-0"
    assert res["aes_ni"] is True
    assert "sha_ni" in res["crypto_flags"]


def test_collect_handles_legacy_bios_and_missing(tmp_path: Path):
    res = host_security_hw.collect(proc_root=str(tmp_path / "p"), sys_root=str(tmp_path / "s"))
    assert res["tpm_present"] is False
    assert res["secure_boot"] == "legacy_bios"
    assert res["aes_ni"] is False

    proc = tmp_path / "p2"
    sys = tmp_path / "s2"
    proc.mkdir()
    (proc / "cpuinfo").write_text("processor\t: 0\n", encoding="utf-8")
    (sys / "class" / "tpm" / "other").mkdir(parents=True)
    (sys / "firmware" / "efi").mkdir(parents=True)
    (sys / "class" / "misc" / "hw_random").mkdir(parents=True)
    (sys / "class" / "misc" / "hw_random" / "rng_current").write_text("none\n", encoding="utf-8")
    res2 = host_security_hw.collect(proc_root=str(proc), sys_root=str(sys))
    assert res2["secure_boot"] == "efi_unknown"
    assert res2["hw_rng"] == ""
    assert res2["crypto_flags"] == []

    (sys / "firmware" / "efi" / "efivars").mkdir()
    assert host_security_hw._detect_secure_boot(str(sys)) == "efi_unknown"
    assert host_security_hw._read_text(str(proc), "../escape") == ""


def test_api_machine_hardware_security_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_security_hw,
        "collect",
        lambda: {
            "tpm_present": True,
            "tpm_version": "2.0",
            "tpm_devices": ["tpm0"],
            "secure_boot": "enabled",
            "entropy_bits": 256,
            "entropy_pool_bits": 256,
            "hw_rng": "tpm-rng-0",
            "aes_ni": True,
            "crypto_flags": ["aes", "sha_ni"],
        },
    )
    r = client.get("/api/system/machine/hardware-security", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["tpm_present"] is True
    assert body["secure_boot"] == "enabled"
