"""Encrypted shared folders with the real zfs command (fzfs-1), on a pool made over a file.

Runs only as root with KIBOTO_REAL_DISKS=1 where zfs is installed (CI's real-storage-tools job, the
test machine); skipped everywhere else. Makes a folder, writes to it, locks and unlocks it with its
password and its recovery key, changes the password, and sends a raw copy that opens with the box."""

import os
import shutil
import subprocess

import pytest

from backend import config
from backend.services import folder_keyslots, folder_zfs

REAL = os.environ.get("KIBOTO_REAL_DISKS") == "1" and hasattr(os, "geteuid") and os.geteuid() == 0
pytestmark = [
    pytest.mark.real_storage_tools,
    pytest.mark.skipif(not REAL or not shutil.which("zfs"), reason="needs root, zfs and KIBOTO_REAL_DISKS=1"),
]

POOL = "kbtfzfs"
PASSWORD = "correct horse battery"


def sh(*cmd, check=True, feed=None):
    r = subprocess.run(list(cmd), capture_output=True, input=feed, timeout=180)
    if check and r.returncode != 0:
        raise AssertionError(f"{' '.join(cmd)}: {(r.stderr or r.stdout).decode(errors='replace').strip()}")
    return r.stdout.decode()


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setattr(folder_keyslots, "ARGON2", {"t": 1, "m": 8, "p": 1})
    root = tmp_path / "pools"
    root.mkdir()
    image = tmp_path / "vdev.img"
    with open(image, "wb") as fh:
        fh.truncate(256 << 20)
    sh("zpool", "destroy", "-f", POOL, check=False)
    sh("zpool", "create", "-f", "-m", str(root / POOL), POOL, str(image))
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    yield root / POOL
    sh("zpool", "destroy", "-f", POOL, check=False)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def prop(ds, name):
    return sh("zfs", "get", "-H", "-o", "value", name, ds).strip()


def test_a_real_encrypted_folder(pool):
    done = folder_zfs.create_here(POOL, "Vault", "fz-real", PASSWORD)
    ds, path = f"{POOL}/Vault", done["path"]
    assert prop(ds, "encryption") == "aes-256-gcm" and prop(ds, "keyformat") == "hex"
    assert prop(ds, "keylocation") == "prompt" and prop(ds, "canmount") == "noauto"
    assert os.path.ismount(path)
    with open(os.path.join(path, "note.txt"), "w") as f:
        f.write("kept")

    folder_zfs.lock_here(POOL, "Vault")
    assert prop(ds, "keystatus") == "unavailable" and not os.path.ismount(path)
    assert not os.path.exists(os.path.join(path, "note.txt"))
    with pytest.raises(OSError):  # the empty folder under it takes no files while it is locked
        open(os.path.join(path, "stray.txt"), "w").close()
    with pytest.raises(ValueError):
        folder_zfs.unlock_here(POOL, "Vault", "not the password")

    folder_zfs.unlock_here(POOL, "Vault", done["recovery_key"])
    assert read(os.path.join(path, "note.txt")) == "kept"
    folder_zfs.password_here(POOL, "Vault", PASSWORD, "a brand new password")
    folder_zfs.lock_here(POOL, "Vault")
    folder_zfs.unlock_here(POOL, "Vault", "a brand new password")
    assert read(os.path.join(path, "note.txt")) == "kept"

    # a raw copy stays encrypted, and the box (carried as replication does) opens it
    sh("zfs", "snapshot", f"{ds}@s1")
    stream = subprocess.run(["zfs", "send", "-w", f"{ds}@s1"], capture_output=True, timeout=180, check=True).stdout
    sh("zfs", "receive", "-u", f"{POOL}/Copy", feed=stream)
    assert prop(f"{POOL}/Copy", "encryption") == "aes-256-gcm"
    assert prop(f"{POOL}/Copy", "keystatus") == "unavailable"
    box = prop(ds, folder_zfs.BOX_PROP)
    sh("zfs", "set", f"{folder_zfs.BOX_PROP}={box}", f"{folder_zfs.ID_PROP}=fz-real", f"{POOL}/Copy")
    key = folder_keyslots.unwrap(box, "fz-real", "a brand new password")
    sh("zfs", "load-key", f"{POOL}/Copy", feed=key.hex().encode() + b"\n")
    assert prop(f"{POOL}/Copy", "keystatus") == "available"
