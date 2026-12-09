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
import contextlib
import hashlib
import hmac
import json
import os
import pwd
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from backend import door, runtime
from backend.config import logger

USER = "kibadmin"
MARK = "Kiboto SSH admin"  # the account's comment field (useradd -c): the account is Kiboto's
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
            f.flush()
            os.fchown(f.fileno(), uid, gid)
            os.fchmod(f.fileno(), mode)
        os.replace(tmp, path)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


def _ours(pw: Any, do: Run) -> bool:
    """Whether the machine's kibadmin is Kiboto's SSH admin account, never a person's: marked (MARK),
    or a system account below the people's range with a sign-in shell. An account an earlier Kiboto
    made in the people's range (useradd without --system) is taken as ours and marked, only when it
    looks exactly like that: a sign-in shell, its own group named kibadmin, in the sudo group, no
    comment, and not in the record of the accounts Kiboto made for people (machine_accounts)."""
    import grp

    from backend.services import machine_accounts
    from backend.services.smb_accounts import FIRST_UID

    comment = str(getattr(pw, "pw_gecos", "") or "").split(",", 1)[0]
    shell = str(getattr(pw, "pw_shell", "") or "")
    if shell.endswith(("nologin", "false")) or comment == machine_accounts.MARK:
        return False
    if comment == MARK:
        return True
    if not FIRST_UID <= pw.pw_uid < 60000:
        return True  # a system account, as Kiboto makes it
    try:
        own_group = grp.getgrgid(pw.pw_gid).gr_name == USER
        in_sudo = USER in grp.getgrnam("sudo").gr_mem
        recorded = USER in machine_accounts.listed()
    except (KeyError, RuntimeError):
        return False
    if comment or not own_group or not in_sudo or recorded:
        return False
    if do(["usermod", "--comment", MARK, USER])[0] != 0:
        return False
    logger.warning("[Machine] The %s account an earlier Kiboto made in the people's range is marked as its own", USER)
    return True


def set_keys_here(lines: list[str], do: Run | None = None) -> dict[str, Any]:
    """Root: the account (made the first time, no password, sudo) and exactly these keys. No keys
    leaves the account without any: nobody signs in as it then."""
    do = do or run
    keys = parse_keys(lines)
    if not runtime.managed_host():
        raise ValueError("SSH keys are set here only on Kiboto OS.")
    if keys and not _home():
        # a system account: a number below the people's range (useradd took the next person's
        # number before, and the check below then refused the account it had just made)
        made = ["useradd", "--system", "--create-home", "--shell", "/bin/bash", "--groups", "sudo"]
        code, said = do([*made, "--comment", MARK, USER])
        if code != 0:
            raise RuntimeError(f"The account could not be made: {said[:200]}")
        do(["passwd", "--lock", USER])  # a key signs in, never a password
    home = _home()
    if not home:
        return status_here()
    pw = pwd.getpwnam(USER)
    if not _ours(pw, do):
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


# E5: on Kiboto OS the root service sets the keys only with a ticket it gave out itself, after it
# checked the person's password and code against its own copies (OS9-DOOR-25). A call that reaches
# the door from elsewhere in the web process (a tool Kib runs, a mistaken route) has no password, so
# no ticket. Someone who controls the web process entirely still sees the password and code an
# administrator types into it: this narrows who can add a key, it does not stand in for the web
# process being sound.
TICKET_FILE = "/run/kiboto/ssh-admin.ticket"
TICKET_SECONDS = 120


def _digest(ticket: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", ticket.encode("utf-8"), b"kiboto-ssh-admin-ticket-v1", 200_000).hex()


def _reauth(user_id: str, password: str, code: str) -> bool:
    """Root: the password against the root service's own copy (admin_verifiers) and the code against
    its own copy of the second steps (admin_second_steps), never the accounts database the web
    process can write; then the account itself (still active, still an administrator, and its
    second step as the database has it, which can only refuse more) as the database's owner. The
    password never leaves root."""
    from backend.services import admin_second_steps, admin_verifiers

    if not admin_verifiers.verify_here(user_id, password):
        return False
    if not admin_second_steps.check_here(user_id, code):
        return False
    from backend.services import as_data_owner

    code_, out = as_data_owner.run("backend.services.ssh_reauth", {"user_id": user_id, "code": code})
    said = out.strip()
    if code_ == 0 and said in ("yes", "no"):
        return said == "yes"
    # the check itself failed (it could not read the database, say): not a wrong password
    raise RuntimeError(f"The password check did not run (code {code_}).")


def ticket_here(user_id: str, password: str, code: str = "") -> dict[str, Any]:
    """Root: a ticket for setting the keys once in the next two minutes, given only when the password
    (and the code, where the account has one) is right. A new ticket replaces any earlier one."""
    if not runtime.managed_host():
        raise ValueError("SSH keys are set here only on Kiboto OS.")
    if not _reauth(user_id, password, code):
        raise PermissionError("The password or the code is not right.")
    from backend.fsutil import atomic_write_json

    ticket = secrets.token_urlsafe(32)
    os.makedirs(os.path.dirname(TICKET_FILE), mode=0o700, exist_ok=True)
    # root's alone (0600), in /run: gone at the next start
    atomic_write_json(TICKET_FILE, {"digest": _digest(ticket), "user": user_id, "until": time.time() + TICKET_SECONDS})
    return {"ticket": ticket, "seconds": TICKET_SECONDS}


def _use_ticket(ticket: str, user_id: str) -> bool:
    """The ticket matches the one given out, to the same account, and has not run out; it is gone
    afterwards either way."""
    try:
        with open(TICKET_FILE, encoding="utf-8") as f:
            noted = json.load(f)
    except (OSError, ValueError):
        return False
    finally:
        with contextlib.suppress(OSError):  # gone already: nothing to use up
            os.remove(TICKET_FILE)
    if not isinstance(noted, dict) or float(noted.get("until") or 0) < time.time():
        return False
    if not user_id or not hmac.compare_digest(str(noted.get("user") or ""), str(user_id)):
        return False  # given to another account's password: never this one's
    return bool(ticket) and hmac.compare_digest(str(noted.get("digest") or ""), _digest(ticket))


def set_keys_with_ticket_here(
    lines: list[str], ticket: str, user_id: str = "", do: Run | None = None
) -> dict[str, Any]:
    """Root: the keys, only with a ticket from ticket_here for the same account (used up here)."""
    if not _use_ticket(ticket, user_id):
        raise PermissionError("Confirm with your password again: the confirmation ran out or was used.")
    return set_keys_here(lines, do)


def status() -> dict[str, Any]:
    if not runtime.managed_host():
        return {"user": USER, "account": False, "keys": [], "managed": False}
    return {**door.via("host.ssh_admin_status", status_here), "managed": True}


def _no_ticket(**_: Any) -> None:
    return None  # no door here (Companion), or a door of the version before: the old way below


def set_keys(lines: list[str], user_id: str = "", password: str = "", code: str = "") -> dict[str, Any]:
    """Save SSH admin keys strictly via a single-use root-verified ticket (E5)."""
    parse_keys(lines)  # refused here already, before anything reaches the root service
    got = door.via("host.ssh_admin_ticket", _no_ticket, user_id=user_id, password=password, code=code)
    if isinstance(got, dict) and got.get("ticket"):
        return door.via(
            "host.ssh_admin_keys_ticket",
            set_keys_with_ticket_here,
            lines=list(lines),
            ticket=str(got["ticket"]),
            user_id=user_id,
        )
    raise ValueError("SSH admin keys require a root-verified ticket from the host service.")
