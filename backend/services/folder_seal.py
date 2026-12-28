"""Open at start: an encrypted shared folder that unlocks by itself when the machine starts.

Off unless an administrator turns it on for one folder, with its password or recovery key. Then a
random secret is sealed to this machine's security chip (TPM 2.0) with systemd-creds, like a pool's
automatic unlock, and the folder's key box gets one more slot, "tpm", which opens the folder's key
with that secret. At start, before the file servers, the pools' boot step (pools_at_boot) opens the
sealed secret and unlocks the folder with it. Turning it off removes the sealed secret and the slot.

- The secret never leaves root's side: it is made, sealed and opened here (the host door, or the
  boot step), and the web process never sees it; it is never on a command line, in a log or an
  error. The web process can't ask for an opening by the chip: only the boot step opens with it.
- What is opened at start comes from root's own record beside each sealed secret
  (/etc/kiboto/keys/folders/<folder id>.json), checked again as the door checks every opening:
  a ZFS folder by its pool and its name, a gocryptfs one by its shape on disk.
- The slot is the real key: a sealed secret left in an older copy of the system after it was
  turned off opens nothing, since its slot is gone from the box.
- Only with a TPM 2.0: a machine without one is told so, and its folders stay locked at start.

Root's work, through the existing operation fenc.seal (both engines: folder_zfs.seal_here,
encrypted_shares.seal_in_door); the opening at start is folder_open_at_start's. This module only
seals, opens and forgets the secrets, and knows no engine."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
from collections.abc import Callable
from typing import Any

from backend.config import logger

KEY_DIR = "/etc/kiboto/keys/folders"  # root 0700, outside DATA_DIR: never in a backup of Kiboto's data
CRED_PREFIX = "kiboto-folder-"
SLOT = "tpm"
FOLDER_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
NO_CHIP = (
    "This server has no TPM 2.0 security chip that Kiboto can use, so an encrypted folder can't open by "
    "itself at start here. It stays locked after a restart until someone unlocks it."
)
NOT_SEALED = "The folder's key could not be sealed to this machine's security chip."
NOT_HERE = (
    "An encrypted folder opens by itself at start only where Kiboto is installed on the machine itself "
    "(Kiboto OS, or Kiboto on Linux)."
)
Run = Callable[..., tuple[int, str, str]]


def run(cmd: list[str], feed: str | None = None) -> tuple[int, str, str]:
    """systemd-creds with the secret on stdin, through machine_key.run (a runner ADR 0006 counts)."""
    from backend import machine_key

    return machine_key.run(cmd, feed, 60)


def offered() -> bool:
    """Open at start is offered where Kiboto's own start step (kiboto-pools.service) runs."""
    from backend import runtime

    return runtime.native()


def _checked(folder_id: str) -> str:
    if not FOLDER_ID.match(folder_id or "") or folder_id.startswith("."):
        raise ValueError("folder_id: 1-64 letters, digits, '.', '-' or '_'")
    return folder_id


def cred_path(folder_id: str) -> str:
    return os.path.join(KEY_DIR, f"{_checked(folder_id)}.cred")


def _about_path(folder_id: str) -> str:
    return os.path.join(KEY_DIR, f"{_checked(folder_id)}.json")


def is_sealed(folder_id: str) -> bool:
    try:
        return os.path.isfile(cred_path(folder_id))
    except ValueError:
        return False


def _write_root_only(path: str, text: str) -> None:
    part = path + ".part"
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, path)


def new_secret() -> str:
    """The random secret of a folder's "tpm" slot (256 bits)."""
    return secrets.token_urlsafe(32)


def seal_secret(folder_id: str, about: dict[str, str], secret: str, do: Run | None = None) -> None:
    """`secret` sealed to this machine's TPM (and its own host key), kept with what it opens.
    ValueError without a chip; RuntimeError when it could not be sealed."""
    from backend import machine_key

    do = do or run
    target = cred_path(folder_id)
    if not machine_key.has_chip(do):
        raise ValueError(NO_CHIP)
    os.makedirs(KEY_DIR, mode=0o700, exist_ok=True)
    part = target + ".part"
    how = ["--with-key=host+tpm2", "--tpm2-pcrs="]
    code, _, said = do(["systemd-creds", "encrypt", f"--name={CRED_PREFIX}{folder_id}", *how, "-", part], feed=secret)
    if code != 0 or not os.path.isfile(part):
        with contextlib.suppress(OSError):
            os.remove(part)
        logger.warning("[Encrypted shares] sealing failed: %s", (said or "systemd-creds failed")[:200])
        raise RuntimeError(NOT_SEALED)
    try:
        os.chmod(part, 0o600)
        _write_root_only(_about_path(folder_id), json.dumps({"id": folder_id, **about}, sort_keys=True))
        os.replace(part, target)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(part)
        raise


def unseal_secret(folder_id: str, do: Run | None = None) -> str:
    from backend import machine_key

    do = do or run
    code, out, said = do(["systemd-creds", "decrypt", f"--name={CRED_PREFIX}{folder_id}", cred_path(folder_id), "-"])
    secret = (out or "").strip()
    if code != 0 or len(secret) < 32:
        logger.warning("[Encrypted shares] a sealed folder key did not open: %s", (said or "systemd-creds")[:200])
        if code != 0 and machine_key.chip_waits(said):
            raise RuntimeError(machine_key.CHIP_WAITS)
        raise RuntimeError("The folder's sealed key did not open on this machine (a new security chip or system?).")
    return secret


def forget(folder_id: str) -> bool:
    """The sealed secret and its record gone; True when there was one."""
    gone = False
    for path in (cred_path(folder_id), _about_path(folder_id)):
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
            gone = True
    return gone


def sealed() -> list[tuple[str, dict[str, Any]]]:
    """(folder id, what it opens) of every sealed folder, from root's own record."""
    try:
        names = sorted(os.listdir(KEY_DIR))
    except OSError:
        return []
    out = []
    for name in names:
        fid = name[: -len(".cred")]
        if not name.endswith(".cred") or not FOLDER_ID.match(fid):
            continue
        try:
            with open(_about_path(fid), encoding="utf-8") as f:
                about = json.load(f)
        except (OSError, ValueError):
            logger.warning("[Encrypted shares] %s is sealed but says nothing of its folder: left locked", fid)
            continue
        if isinstance(about, dict) and about.get("id") == fid:
            out.append((fid, about))
    return out
