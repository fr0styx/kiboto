"""Read-only hardware security, TPM 2.0, EFI Secure Boot, and CPU crypto offload auditor.

Reads `/sys/class/tpm`, `/sys/firmware/efi/efivars/SecureBoot-*`, `/proc/sys/kernel/random`,
and `/proc/cpuinfo` flags (`aes`, `sha_ni`, `rdrand`, `rdseed`, `avx2`) directly without
subprocesses or waking disks. Helps administrators verify TPM 2.0 auto-unlock readiness,
Secure Boot posture, and hardware-accelerated AES-GCM encryption for ZFS/SMB/TLS.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within

_CRYPTO_FLAGS = ("aes", "vaes", "sha_ni", "pclmulqdq", "rdrand", "rdseed", "avx2", "avx512f")


def _read_text(root: str, rel: str) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(4096).strip()
    return ""


def _detect_tpm(sys_root: str) -> dict[str, Any]:
    tpm_dir = os.path.join(sys_root, "class", "tpm")
    if not os.path.isdir(tpm_dir):
        return {"present": False, "devices": [], "version": ""}
    devices: list[str] = []
    version = ""
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(tpm_dir)):
            if not name.startswith("tpm"):
                continue
            devices.append(name)
            maj = _read_text(tpm_dir, f"{name}/tpm_version_major")
            if maj and not version:
                version = f"{maj}.0" if maj.isdigit() else maj
    return {"present": bool(devices), "devices": devices, "version": version or ("2.0" if devices else "")}


def _detect_secure_boot(sys_root: str) -> str:
    efi_dir = os.path.join(sys_root, "firmware", "efi")
    if not os.path.isdir(efi_dir):
        return "legacy_bios"
    ev_dir = os.path.join(efi_dir, "efivars")
    if not os.path.isdir(ev_dir):
        return "efi_unknown"
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(ev_dir)):
            if name.startswith("SecureBoot-"):
                full = os.path.join(ev_dir, name)
                with open(full, "rb") as fh:
                    raw = fh.read(8)
                if len(raw) >= 5:
                    return "enabled" if raw[4] == 1 else "disabled"
    return "efi_unknown"


def _detect_cpu_crypto(proc_root: str) -> list[str]:
    raw = _read_text(proc_root, "cpuinfo")
    if not raw:
        return []
    for line in raw.splitlines():
        if line.lower().startswith(("flags", "features")):
            _, _, rhs = line.partition(":")
            tokens = set(rhs.lower().split())
            return [flag for flag in _CRYPTO_FLAGS if flag in tokens]
    return []


def _default_proc_root() -> str:
    from backend.config import HOST_PROC

    return HOST_PROC if HOST_PROC and os.path.isdir(HOST_PROC) else "/proc"


def _default_sys_root() -> str:
    from backend.config import HOST_SYS

    return HOST_SYS if HOST_SYS and os.path.isdir(HOST_SYS) else "/sys"


def collect(proc_root: str | None = None, sys_root: str | None = None) -> dict[str, Any]:
    """Collects TPM 2.0 presence, EFI Secure Boot state, kernel entropy, and CPU crypto offload flags."""
    proc = _default_proc_root() if proc_root is None else proc_root
    sysfs = _default_sys_root() if sys_root is None else sys_root
    tpm = _detect_tpm(sysfs)
    secure_boot = _detect_secure_boot(sysfs)
    crypto_flags = _detect_cpu_crypto(proc)

    entropy_raw = _read_text(proc, "sys/kernel/random/entropy_avail")
    pool_raw = _read_text(proc, "sys/kernel/random/poolsize")
    entropy_bits = int(entropy_raw) if entropy_raw.isdigit() else 0
    pool_bits = int(pool_raw) if pool_raw.isdigit() else 0

    hw_rng = _read_text(sysfs, "class/misc/hw_random/rng_current")
    if hw_rng == "none":
        hw_rng = ""

    return {
        "tpm_present": bool(tpm["present"]),
        "tpm_version": str(tpm["version"]),
        "tpm_devices": list(tpm["devices"]),
        "secure_boot": secure_boot,
        "entropy_bits": entropy_bits,
        "entropy_pool_bits": pool_bits,
        "hw_rng": hw_rng,
        "aes_ni": "aes" in crypto_flags or "vaes" in crypto_flags,
        "crypto_flags": crypto_flags,
    }
