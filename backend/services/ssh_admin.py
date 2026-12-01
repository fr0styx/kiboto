"""An administrator's SSH keys for Kiboto OS (A9).

The first sign-in to the page turns SSH passwords off, and SSH keys could only be put on the image
by building it oneself. Keys now go on a Linux account of their own, kibadmin, never on root's:
the account has no password (it signs in with a key only) and may use sudo. Adding or changing the
keys asks for the person's password and their second sign-in step again (api/machine.py), so a
stolen page session alone does not become a shell on the machine. SSH itself stays as it is
switched on the same card.

Writing the account and its keys is root's work: the host door's (ADR 0006)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import pwd
import re
import subprocess
from collections.abc import Callable
from typing import Any

from backend import door, runtime
from backend.config import logger

USER = "kibadmin"
SUDOERS = "/etc/sudoers.d/kiboto-admin"
SUDO_LINE = f"{USER} ALL=(ALL) NOPASSWD:ALL\n"
MAX_KEYS = 20
TYPES = (
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "ssh-rsa",
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
)
_COMMENT = re.compile(r"^[\w.@+:=/ -]{0,100}$")
Run = Callable[..., tuple[int, str]]


def run(cmd: list[str], timeout: float = 30) -> tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
        return done.returncode, ((done.stdout or "") + (done.stderr or "")).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def parse_key(line: str) -> dict[str, str]:
    """One public key line, checked: its type, its key and a short comment. Options (from=,
    command=, …) are refused: the page puts plain keys only."""
    parts = str(line or "").strip().split(None, 2)
    if len(parts) < 2 or parts[0] not in TYPES:
        raise ValueError("That is not a public SSH key (it starts with ssh-ed25519, ecdsa-sha2-… or ssh-rsa).")
    try:
        blob = base64.b64decode(parts[1], validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError("That public SSH key is damaged.") from e
    size = int.from_bytes(blob[:4], "big") if len(blob) > 4 else 0
    if blob[4 : 4 + size].decode("ascii", "replace") != parts[0]:
        raise ValueError("That public SSH key is damaged.")
    if parts[0] == "ssh-rsa" and len(blob) < 380:  # below 3072 bits
        raise ValueError("An RSA key needs at least 3072 bits; an ed25519 key is better.")
    comment = parts[2].strip() if len(parts) > 2 else ""
    if not _COMMENT.fullmatch(comment):
        raise ValueError("The key's comment may hold letters, digits and . @ + : = / - only.")
    digest = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    return {"type": parts[0], "key": parts[1], "comment": comment, "fingerprint": f"SHA256:{digest}"}


def parse_keys(lines: list[str]) -> list[dict[str, str]]:
    keys = [parse_key(x) for x in lines if str(x or "").strip()]
    if len(keys) > MAX_KEYS:
        raise ValueError(f"At most {MAX_KEYS} keys.")
    return keys


def _home(user: str = USER) -> str:
    try:
        return pwd.getpwnam(user).pw_dir
    except KeyError:
        return ""


def _authorized(home: str) -> str:
    return os.path.join(home, ".ssh", "authorized_keys")


def status_here() -> dict[str, Any]:
    home = _home()
    keys: list[dict[str, str]] = []
    if home and os.path.isfile(_authorized(home)) and not os.path.islink(_authorized(home)):
        with open(_authorized(home), encoding="utf-8") as f:
            for line in f:
                try:
                    k = parse_key(line)
                except ValueError:
                    continue
                keys.append({"type": k["type"], "fingerprint": k["fingerprint"], "comment": k["comment"]})
    return {"user": USER, "account": bool(home), "keys": keys}


def _write_safely(path: str, text: str, mode: int, uid: int, gid: int) -> None:
    """Writes a file the account owns, never through a link it could have left in its home."""
    tmp = f"{path}.kiboto-new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chown(tmp, uid, gid)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


def set_keys_here(lines: list[str], do: Run | None = None) -> dict[str, Any]:
    """Root: the account (made the first time, no password, sudo) and exactly these keys. No keys
    leaves the account without any: nobody signs in as it then."""
    do = do or run
    keys = parse_keys(lines)
    if not runtime.managed_host():
        raise ValueError("SSH keys are set here only on Kiboto OS.")
    if keys and not _home():
        code, said = do(["useradd", "--create-home", "--shell", "/bin/bash", "--groups", "sudo", USER])
        if code != 0:
            raise RuntimeError(f"The account could not be made: {said[:200]}")
        do(["passwd", "--lock", USER])  # a key signs in, never a password
    home = _home()
    if not home:
        return status_here()
    pw = pwd.getpwnam(USER)
    from backend.services.smb_accounts import FIRST_UID

    if FIRST_UID <= pw.pw_uid < 60000 or str(getattr(pw, "pw_shell", "")).endswith("nologin"):
        # a person's account of that name (made before such names were refused): never given keys
        # and the sudo rule (A10)
        raise ValueError(f"The account {USER} on this machine is a person's, not the SSH admin account.")
    ssh_dir = os.path.join(home, ".ssh")
    if os.path.islink(ssh_dir):
        os.remove(ssh_dir)
    os.makedirs(ssh_dir, mode=0o700, exist_ok=True)
    os.chown(ssh_dir, pw.pw_uid, pw.pw_gid)
    os.chmod(ssh_dir, 0o700)
    text = "".join(f"{k['type']} {k['key']} {k['comment']}".rstrip() + "\n" for k in keys)
    _write_safely(_authorized(home), text, 0o600, pw.pw_uid, pw.pw_gid)
    if keys and not os.path.exists(SUDOERS):
        tmp = SUDOERS + ".new"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(SUDO_LINE)
        os.chmod(tmp, 0o440)
        if do(["visudo", "-cf", tmp])[0] != 0:
            os.remove(tmp)
            raise RuntimeError("The sudo rule for the account was refused by visudo.")
        os.replace(tmp, SUDOERS)
    logger.warning("[Machine] %s now signs in over SSH with %d key(s)", USER, len(keys))
    return status_here()


def status() -> dict[str, Any]:
    if not runtime.managed_host():
        return {"user": USER, "account": False, "keys": [], "managed": False}
    return {**door.via("host.ssh_admin_status", status_here), "managed": True}


def set_keys(lines: list[str]) -> dict[str, Any]:
    parse_keys(lines)  # refused here already, before anything reaches the root service
    return door.via("host.ssh_admin_keys", set_keys_here, lines=list(lines))
