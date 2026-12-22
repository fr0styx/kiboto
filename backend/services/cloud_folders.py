"""The cloud folders and servers one person may open, as the File Explorer's sidebar lists them
(ADR 0021). Read from Kiboto's own records and the kernel's list of mounts: no rclone run, no
stat of a mount (which could hang), no cloud asked."""

from __future__ import annotations

from typing import Any

import backend.config as config
from backend.services import remote_guard, remote_meta, remote_mounts


def mounted_paths(mounts: str = "/proc/mounts") -> set[str]:
    try:
        with open(mounts, encoding="utf-8") as f:
            return {p[1].replace("\\040", " ") for p in (ln.split() for ln in f) if len(p) >= 2}
    except OSError:
        return set()


def _shared_settings() -> dict[str, dict[str, str]]:
    return remote_guard.conf_sections(config.RCLONE_CONFIG_FILE)


def entry(owner: str, name: str, kind: str, rtype: str, level: str, mounted: set[str]) -> dict[str, Any]:
    path = remote_guard.mount_root(owner, name)
    info = remote_guard.describe(path) or {}
    is_mounted = path in mounted
    record = {} if owner else remote_meta.record(name)
    return {
        "name": name,
        "owner": owner,
        "path": path,
        "kind": kind,
        "type": rtype or kind,
        "level": level,
        "is_mounted": is_mounted,
        "available": True,
        "state": remote_mounts.state_of(owner, name, is_mounted),
        "error": remote_mounts.last_error(owner, name),
        "crypt": bool(info.get("crypt")),
        "bin": info.get("bin", "none"),
        "provider": info.get("provider", ""),
        "auto_mount": record.get("auto_mount") is not False,
        **_friend_fields(record),
    }


def _friend_fields(record: dict[str, Any]) -> dict[str, Any]:
    """A friend's shared folder (ADR 0028 F6): shown by its own name and box, and its kind."""
    friend = remote_meta.friend_of(record)
    if friend is None:
        return {}
    name, box = str(friend.get("name") or ""), str(friend.get("box") or "")
    return {"kind": "friend", "label": f"{name} ({box})" if box else name, "box": box, "given": friend.get("level")}


def visible(username: str, role_id: str, is_admin: bool, mounted: set[str] | None = None) -> list[dict[str, Any]]:
    """Every shared remote and server this person may open (admins: all of them), then their own
    accounts (never anyone else's, admins included)."""
    from backend.services.people_groups import list_groups

    mounted = mounted_paths() if mounted is None else mounted
    groups = list_groups()
    data = remote_meta.load()
    out = []
    shared = [(n, "cloud", s.get("type", "")) for n, s in sorted(_shared_settings().items())]
    shared += [(n, "nfs", "nfs") for n in sorted(data["servers"])]
    for name, kind, rtype in shared:
        if name == remote_meta.PEOPLE:
            continue
        rec = data["remotes"].get(name) or data["servers"].get(name) or {}
        level = "write" if is_admin else remote_meta.level_in(rec, username, groups) if rec else "none"
        level = remote_meta.friend_level(rec, level, username, "" if is_admin else role_id)  # F6: both boxes' lower
        if role_id == "guest" and level == "write":
            level = "read"
        if level == "none":
            continue
        out.append(entry("", name, kind, rtype, level, mounted))
    if remote_meta.may_connect_own(username, role_id):
        for name, rtype in sorted(remote_meta.person_remotes(username).items()):
            out.append(entry(username.lower(), name, "cloud", rtype, "write", mounted))
    return out


def sidebar(principal: Any, listed: list[dict[str, Any]], is_admin: bool) -> list[dict[str, Any]]:
    """fs/roots' remotes for this person: what they may open with its state, and for admins the
    other folders mounted under /mnt/remotes (Unraid's Unassigned Devices puts SMB and NFS there)."""
    username = str(getattr(principal, "username", "") or "")
    role = str(getattr(principal, "role_id", "") or "")
    mine = visible(username, role, is_admin)
    known = {(e["owner"], e["name"]) for e in mine}
    if is_admin:
        for r in listed:
            name = str(r.get("name") or "")
            if name and name != remote_meta.PEOPLE and ("", name) not in known:
                mine.append({**r, "owner": "", "kind": "mount", "level": "write", "state": "connected"})
    return mine


def openable(username: str, role_id: str, is_admin: bool, owner: str, name: str) -> str:
    """This person's level on a remote they ask to open ("none" when they may not)."""
    for e in visible(username, role_id, is_admin, mounted=set()):
        if e["owner"] == owner and e["name"] == name:
            return str(e["level"])
    return "none"
