"""The other machines a copy is brought back from, as the root service knows them (OS10-DOOR-5).

Bringing a copy back receives a stream from another machine into this one's pools, as root. The
machine (host, user, port) came from the job the web process sent, and its host key was taken on
first sight, so a taken-over web process could point it at a machine of its own. On Kiboto OS the
host door now keeps a record of each such machine:

- written only by its own operation (replication.remote_save), which takes an administrator's
  password and checks it against root's own copy (admin_verifiers);
- holding the machine's host key, pinned in a known-hosts file of its own: the one the door already
  remembered from its runs to that machine, or, for a machine it never reached, the one the machine
  shows when the administrator confirms (or the one they give, by its SHA256 fingerprint);
- named by the web process by its id only: the door takes host, user and port from the record and
  signs in with StrictHostKeyChecking=yes against that file alone.

The strict receive flags (replication_engine.SAFE_RECEIVE) stay on every copy brought back. Elsewhere
(the Companion, which runs as root itself) the job's machine is used as before."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import re
import secrets
import threading
import time
from typing import Any

from backend.config import logger

KEY_DIR = "/etc/kiboto/replication"  # the door's own, beside its replication key (replication_engine)
# another machine's name and the user on it, as every replication job takes them (replication_engine)
HOST_NAME = re.compile(r"^[A-Za-z0-9_\-.:]{1,256}$")
USER_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,31}$")
HOST_KEY_SAID = (
    "Kiboto does not recognise the other machine: its identity (SSH host key) is not the one Kiboto "
    "remembered. If that machine was reinstalled, forget its old key and run the copy again; if not, "
    "someone may be in between."
)
_ID = re.compile(r"^[a-f0-9]{12}$")
_FINGERPRINT = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")
_KEY_TYPE = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-[a-z0-9@.-]+)$")
_BLOB = re.compile(r"^[A-Za-z0-9+/]+={0,3}$")
_lock = threading.Lock()


class NeedsRecord(ValueError):
    """No record of that machine yet: an administrator's password makes one (the page asks)."""

    def __init__(self, host: str):
        super().__init__(f"Bringing a copy back from {host} needs an administrator to confirm that machine.")
        self.host = host


# --- root: the records ----------------------------------------------------------------------------
def _file() -> str:
    return os.path.join(KEY_DIR, "remotes.json")


def known_hosts_of(remote_id: str) -> str:
    return os.path.join(KEY_DIR, f"remote-{remote_id}.known_hosts")


def _load() -> dict[str, dict[str, Any]]:
    from backend.fsutil import read_json

    data = read_json(_file(), {})
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and _ID.match(k) and isinstance(v, dict)}


def _shown(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: rec.get(k) for k in ("id", "host", "user", "port", "fingerprints", "saved_at")}


def list_here() -> list[dict[str, Any]]:
    """The host door's operation: the machines it holds a record of (no paths, no keys)."""
    return [_shown(r) for r in _load().values()]


def record_here(remote_id: Any) -> dict[str, Any]:
    """Root: the record named by the web process, with its pinned known-hosts file; ValueError when
    there is none (or its file is gone)."""
    if not isinstance(remote_id, str) or not _ID.match(remote_id):
        raise ValueError("Not bringing back: that machine is not one the root service knows.")
    rec = _load().get(remote_id)
    known = known_hosts_of(remote_id)
    if not rec or not os.path.isfile(known) or os.path.islink(known):
        raise ValueError("Not bringing back: that machine is not one the root service knows.")
    return {**_checked_target(rec.get("host"), rec.get("user"), rec.get("port")), "id": remote_id, "known_hosts": known}


def _checked_target(host: Any, user: Any, port: Any) -> dict[str, Any]:
    if not isinstance(host, str) or not HOST_NAME.match(host) or host.startswith("-"):
        raise ValueError("That is not the name of a machine.")
    if not isinstance(user, str) or not USER_NAME.match(user):
        raise ValueError("That user name can't be used.")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("That is not a port.")
    return {"host": host, "user": user, "port": port}


def fingerprint_of(blob: str) -> str:
    """OpenSSH's SHA256 fingerprint of a key (its base64 part)."""
    raw = base64.b64decode(blob.encode("ascii"), validate=True)
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")


def _keys(text: str) -> list[tuple[str, str]]:
    """(type, blob) of each key line (known-hosts or ssh-keyscan output), comments skipped."""
    found = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and not parts[0].startswith("#") and _KEY_TYPE.match(parts[1]) and _BLOB.match(parts[2]):
            if (parts[1], parts[2]) not in found:
                found.append((parts[1], parts[2]))
    return found


def _name(host: str, port: int) -> str:
    return host if port == 22 else f"[{host}]:{port}"


def _remembered(host: str, port: int, run: Any) -> list[tuple[str, str]]:
    """The keys the door already remembered for that machine (its replication runs, accept-new)."""
    known = os.path.join(KEY_DIR, "known_hosts")
    if not os.path.isfile(known):
        return []
    _code, said = run(["ssh-keygen", "-F", _name(host, port), "-f", known], timeout=30)
    return _keys(said)


def _shown_now(host: str, port: int, run: Any) -> list[tuple[str, str]]:
    _code, said = run(["ssh-keyscan", "-T", "10", "-p", str(port), host], timeout=30)
    keys = _keys(said)
    if not keys:
        raise ValueError(f"{host} did not answer with its identity (SSH host key).")
    return keys


def _pinned(host: str, port: int, given: str, run: Any) -> list[tuple[str, str]]:
    """The keys to pin: the machine's own now, matched to the fingerprint given or to the ones the door
    remembered; a machine never reached before is taken as it is now, on the administrator's word."""
    now = _shown_now(host, port, run)
    if given:
        keep = [k for k in now if fingerprint_of(k[1]) == given]
        if not keep:
            raise ValueError(f"{host}'s identity (SSH host key) is not the one given: {given}.")
        return keep
    before = _remembered(host, port, run)
    if not before:
        return now
    keep = [k for k in now if k in before]
    if not keep:
        raise ValueError(HOST_KEY_SAID)
    return keep


def save_here(host: Any, user: Any, port: Any, fingerprint: Any, user_id: Any, password: Any) -> dict[str, Any]:
    """The host door's operation: a record of another machine, only with an administrator's password
    (PermissionError when it is not right). One record per host, user and port: saving again
    replaces its key (the machine was reinstalled). Returns the record as list_here shows it."""
    from backend.services import admin_verifiers
    from backend.services.host_basics import run

    target = _checked_target(host, user, port)
    given = str(fingerprint or "")
    if given and not _FINGERPRINT.match(given):
        raise ValueError("That is not an SSH fingerprint (SHA256:…).")
    admin_verifiers.check_admin_here(str(user_id or ""), str(password or ""))
    keys = _pinned(target["host"], target["port"], given, run)
    with _lock:
        records = _load()
        same = next(
            (k for k, r in records.items() if (r.get("host"), r.get("user"), r.get("port")) == tuple(target.values())),
            None,
        )
        rid = same or secrets.token_hex(6)
        os.makedirs(KEY_DIR, mode=0o700, exist_ok=True)
        name = _name(target["host"], target["port"])
        _write_private(known_hosts_of(rid), "".join(f"{name} {kind} {blob}\n" for kind, blob in keys))
        records[rid] = {
            **target,
            "id": rid,
            "fingerprints": [fingerprint_of(blob) for _kind, blob in keys],
            "saved_at": int(time.time()),
            "saved_by": str(user_id or "")[:64],
        }
        from backend.fsutil import atomic_write_json

        atomic_write_json(_file(), records)
    logger.warning(
        "[Replication] %s@%s:%s is a machine copies come back from now", target["user"], target["host"], target["port"]
    )
    return _shown(records[rid])


def _write_private(path: str, text: str) -> None:
    """A file only root reads, written in one go, never through a link."""
    tmp = f"{path}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def forget_here(host: str, port: int) -> int:
    """Root: the records of that machine are dropped (its key was forgotten: replication_engine
    forget_host_here); a new one needs the password again. How many were dropped."""
    with _lock:
        records = _load()
        gone = [k for k, r in records.items() if r.get("host") == host and r.get("port") == port]
        if not gone:
            return 0
        for k in gone:
            records.pop(k)
            with contextlib.suppress(FileNotFoundError):
                os.unlink(known_hosts_of(k))
        from backend.fsutil import atomic_write_json

        atomic_write_json(_file(), records)
    return len(gone)


# --- the web process: which record a job's machine has ---------------------------------------------
def remote_id_for(job: dict[str, Any], user_id: str = "", password: str = "") -> str:
    """The id of the root service's record of the job's machine: "" for a copy on this machine or
    where there is no root service. Made with the administrator's password when there is none yet;
    NeedsRecord without one. PermissionError when the password is not right."""
    from backend import door, runtime

    if job.get("target_type", "local") == "local" or not runtime.without_root():
        return ""
    host, user = str(job.get("target_host") or ""), str(job.get("target_user") or "root")
    port = int(job.get("target_port") or 22)
    for rec in door.via("replication.remotes", list_here) or []:
        if (rec.get("host"), rec.get("user"), rec.get("port")) == (host, user, port):
            return str(rec.get("id"))
    if not password:
        raise NeedsRecord(host)
    saved = door.via(
        "replication.remote_save",
        save_here,
        host=host,
        user=user,
        port=port,
        fingerprint="",
        user_id=user_id,
        password=password,  # gitleaks:allow (the typed password field, not a secret)
    )
    return str(saved.get("id"))


def confirmed(job: dict[str, Any], user_id: str, password: str) -> Any:
    """For a route that brings a copy back: None when the root service holds a record of the job's
    machine (made now with the password given), else the answer to send: 409 admin_password_needed
    naming the machine (the page asks and sends again), 403 or 429 for a wrong password, 409 when the
    machine could not be confirmed (it did not answer, or its identity is not the one remembered)."""
    from backend.errors import error_response, said
    from backend.services import release_floor

    try:
        remote_id_for(job, user_id, password)
    except NeedsRecord as e:
        return error_response(
            409, str(e), error="admin_password_needed", text=said("repl_remote_needs_password", host=e.host)
        )
    except PermissionError as e:  # the root service checked the password (never said as one when it is down)
        if (answer := release_floor.refused_by_root(e)) is None:
            raise
        return answer
    except ValueError as e:
        return error_response(409, str(e), error="remote_not_confirmed")
    return None
