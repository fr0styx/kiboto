"""The file server's settings as root lets smbd read them, on a machine set up for Kiboto.

The web process writes Kiboto's Samba settings into its data folder, which it owns. smbd runs as
root, so a line there such as `root preexec`, `path = /` or `force user = root` would hand the web
process root. The host door therefore never lets smbd read that file: at each reload it reads it,
keeps only the settings Kiboto itself writes (samba_engine.generate_and_save_conf), checks their
values (share folders inside the storage folders, forced users and groups that are people or the
file server, known modules only) and writes what is left to a file of root's that
/etc/samba/smb.conf includes. Whatever else the file says is left out, and logged.
"""

from __future__ import annotations

import grp
import os
import pwd
import re
import threading
from collections.abc import Callable

from backend.config import logger

TRUSTED_CONF = "/etc/samba/kiboto.conf"
MAX_BYTES = 4 * 1024 * 1024
_SAID: set[str] = set()  # lines already logged as left out since the door started
_WRITE = threading.Lock()  # two writers at the door's first start raced on the one .part file (EEXIST)

# [global]: the keys of samba_engine._DEFAULT_GLOBAL_CONFIG, plus hosts deny. private dir, passdb
# backend and log level come from the door itself (samba_host.global_lines), never from the file.
GLOBAL_KEYS = frozenset(
    {
        "workgroup",
        "server string",
        "server role",
        "security",
        "map to guest",
        "dns proxy",
        "usershare allow guests",
        "min protocol",
        "server multi channel support",
        "aio read size",
        "aio write size",
        "deadtime",
        "vfs objects",
        "fruit:metadata",
        "fruit:model",
        "fruit:nfs_aces",
        "fruit:posix_rename",
        "fruit:veto_appledouble",
        "fruit:wipe_intentionally_left_blank_rfork",
        "fruit:delete_empty_adfiles",
        "hosts deny",
    }
)
# the door's own [global] lines (samba_host.global_lines), which the web process writes into the file
# too: replaced by the door's, without a word
DOOR_GLOBAL_KEYS = frozenset({"private dir", "passdb backend", "log level"})
SHARE_KEYS = frozenset(
    {
        "path",
        "comment",
        "browseable",
        "read only",
        "guest ok",
        "create mask",
        "directory mask",
        "force user",
        "force group",
        "veto files",
        "delete veto files",
        "valid users",
        "read list",
        "write list",
        "available",
        "vfs objects",
        "shadow:snapdir",
        "shadow:basedir",
        "shadow:format",
        "shadow:sort",
        "shadow:localtime",
        "recycle:repository",
        "recycle:keeptree",
        "recycle:versions",
        "recycle:touch_mtime",
        "recycle:directory_mode",
        "recycle:exclude",
        "recycle:exclude_dir",
        "fruit:time machine",
        "fruit:time machine max size",
        "full_audit:prefix",
        "full_audit:success",
        "full_audit:failure",
        "full_audit:syslog",
    }
)
MODULES = frozenset({"catia", "fruit", "streams_xattr", "shadow_copy2", "recycle", "full_audit"})
# full_audit on a share whose changes are recorded (services/smb_audit.py): only these values. Its
# lines go where the door's own log level sends them (samba_host.global_lines), never elsewhere.
AUDIT_PREFIX = "kbaudit|%U|%I|%m|%S"
AUDIT_OPS = (
    "create_file",
    "mkdirat",
    "renameat",
    "unlinkat",
    "pwrite",
    "pwrite_send",
    "fchmod",
    "fchown",
    "fset_nt_acl",
)
# the Recycle Bin's names it never keeps and its own folder (samba_engine.RECYCLE_LINES); a delete
# of such a file is for good, which the activity log says (smb_audit.bin_skips)
RECYCLE_EXCLUDE = ("*.tmp", "~$*", ".~lock.*")
RECYCLE_EXCLUDE_DIR = (".RecycleBin",)
_AUDIT_FIXED = {"full_audit:prefix": AUDIT_PREFIX, "full_audit:failure": "none", "full_audit:syslog": "false"}
_SECTION = re.compile(r"^\[([A-Za-z0-9 _.$'-]{1,80})\]$")
_LINE = re.compile(r"^([A-Za-z][A-Za-z0-9 :_]*?)\s*=\s*(.*)$")
_NAME = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
# Kiboto's own snapshot names (samba_engine.shadow_settings): "<share>@auto-" on btrfs, "<share>-auto-" on ZFS
_SHADOW_FORMAT = re.compile(r"^[A-Za-z0-9_.@-]{1,96}[@-]auto-%Y%m%d-%H%M$")
_MASK = re.compile(r"^0?[0-7]{3}$")
_HOSTS = re.compile(r"^[0-9A-Fa-f:./ ]*$")
_PEOPLE = re.compile(r"^[A-Za-z0-9_.@+% -]*$")  # account names, %S in [homes]; no @group lists of system groups
_SYSTEM_GROUPS = frozenset(
    {"root", "wheel", "sudo", "adm", "shadow", "disk", "docker", "kiboto", "staff", "systemd-journal"}
)


def _uid(name: str) -> int | None:
    try:
        return pwd.getpwnam(name).pw_uid
    except KeyError:
        return None


def _gid(name: str) -> int | None:
    try:
        return grp.getgrnam(name).gr_gid
    except KeyError:
        return None


def _machines_own() -> set[str]:
    """Accounts smbd never acts as nor lets in: root, the web process's user and the administrators'
    sign-in account (sudo), whatever Kiboto's settings say."""
    from backend.services import ssh_admin, web_user

    return {"root", web_user.USER, ssh_admin.USER}


def _person_or_file_server(name: str) -> bool:
    """A forced user smbd may act as: a person's account (Kiboto's numbers) or nobody, never root,
    the administrators' sign-in account or another of the machine's own accounts."""
    from backend.services import smb_accounts

    uid = _uid(name) if _NAME.match(name) and name.lower() not in _machines_own() else None
    return uid is not None and (smb_accounts.FIRST_UID <= uid < smb_accounts.LAST_UID or name == "nobody")


def _people_group(name: str) -> bool:
    gid = _gid(name) if _NAME.match(name) and name.lower() not in _machines_own() else None
    return gid is not None and name not in _SYSTEM_GROUPS and (gid == 100 or 1000 <= gid < 60000 or name == "nogroup")


def _relative(value: str) -> bool:
    return bool(value) and not value.startswith("/") and ".." not in value.split("/")


RESOLVED = ("path", "shadow:basedir", "shadow:snapdir", "recycle:repository")


def _as_written(key: str, value: str, inside: Callable[[str], str]) -> str:
    """A folder is written as the real path the check found, never the string the settings gave:
    smbd looks it up again at each connection, and a link put on the way would lead elsewhere."""
    if key in RESOLVED and value.startswith("/") and "%" not in value:
        return inside(value)
    return value


def _value_ok(section: str, key: str, value: str, inside: Callable[[str], str], homes: str) -> bool:
    if key.startswith("full_audit:"):  # never in the private folders' section
        if section == "homes":
            return False
        if key == "full_audit:success":
            return bool(value.split()) and set(value.split()) <= set(AUDIT_OPS)
        return _AUDIT_FIXED.get(key) == value
    if key == "shadow:format":
        return bool(_SHADOW_FORMAT.match(value))
    if "%" in value and not (section == "homes" and key in ("path", "valid users")):
        return False  # Samba's substitutions only where Kiboto writes them
    if key == "path":
        if section == "homes":
            return value == f"{homes.rstrip('/')}/%S"
        try:
            inside(value)
        except ValueError:
            return False
        return True
    if key == "force user":
        return _person_or_file_server(value)
    if key == "force group":
        return _people_group(value)
    if key in ("create mask", "directory mask", "recycle:directory_mode"):
        return bool(_MASK.match(value))
    if key == "vfs objects":
        return set(value.split()) <= MODULES and not (section == "homes" and "full_audit" in value.split())
    if key in ("valid users", "read list", "write list"):
        return bool(_PEOPLE.match(value)) and "@" not in value  # people by name; no group lists
    if key == "hosts deny":
        return bool(_HOSTS.match(value))
    if key == "shadow:basedir":
        try:
            inside(value)
        except ValueError:
            return False
        return True
    if key in ("shadow:snapdir", "recycle:repository"):
        if value.startswith("/"):
            try:
                inside(value)
            except ValueError:
                return False
            return True
        return _relative(value)
    return True


def build(text: str, inside: Callable[[str], str], homes: str, global_lines: list[str]) -> tuple[str, list[str]]:
    """The settings smbd may read, and what was left out. `inside` raises ValueError for a folder
    outside the storage folders (samba_engine.validate_share_path); `homes` is the private folders'
    root; `global_lines` are the door's own [global] lines."""
    out: list[str] = []
    dropped: list[str] = []
    section = ""
    block: list[str] = []  # the section being read; a share is kept only with a folder that passed

    def close() -> None:
        if not block:
            return
        if section == "global" or any(line.startswith("   path = ") for line in block):
            out.extend(["", *block])
        else:
            dropped.append(f"{block[0]} (no folder inside the storage folders)")

    keep_section = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        m = _SECTION.match(line)
        if m:
            close()
            block = []
            section = m.group(1).strip().lower()
            keep_section = section not in ("printers", "print$")
            if not keep_section:
                dropped.append(line)
                continue
            block.append(f"[{m.group(1).strip()}]")
            if section == "global":
                block.extend(global_lines)
                block.append(f"   invalid users = {' '.join(sorted(_machines_own()))} @sudo")
            continue
        if line.startswith("[") or not keep_section or not section:
            dropped.append(line)
            continue
        m = _LINE.match(line)
        if not m:
            dropped.append(line)
            continue
        key = " ".join(m.group(1).lower().split())
        value = m.group(2).strip()
        if section == "global" and key in DOOR_GLOBAL_KEYS:
            continue
        allowed = GLOBAL_KEYS if section == "global" else SHARE_KEYS
        if key not in allowed or value.endswith("\\") or not _value_ok(section, key, value, inside, homes):
            dropped.append(line)
            continue
        block.append(f"   {key} = {_as_written(key, value, inside)}")
    close()
    return "\n".join(out).lstrip("\n") + "\n", dropped


def _read(path: str) -> str:
    """Kiboto's settings file, never through a link; empty when there is none yet."""
    from backend.fsutil import read_small_file

    data = read_small_file(path, MAX_BYTES)  # never a link, never a pipe that would hold root here
    if data is None:
        if os.path.lexists(path):
            raise ValueError("Kiboto's Samba settings are not a plain file of a size it writes")
        return ""
    return data.decode("utf-8", errors="replace")


def _inside_storage(path: str) -> str:
    from backend.fsutil import in_storage

    inside = in_storage(path)
    if inside is None:
        raise ValueError(f"{path} is not inside the storage folders")
    return inside


def _current(dest: str) -> str | None:
    """The copy smbd reads now; None when there is none yet."""
    try:
        with open(dest, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write(src: str, dest: str = TRUSTED_CONF, global_lines: list[str] | None = None) -> bool:
    """Writes the checked settings for smbd (root's, 644). True when they changed. `global_lines`
    are samba_host's own [global] lines (where the accounts are kept)."""
    from backend import places

    text, dropped = build(_read(src), _inside_storage, places.homes_root(), list(global_lines or []))
    for line in [d for d in dropped if d not in _SAID][:20]:  # each line once a start, not at every write
        _SAID.add(line)
        logger.warning("[Samba] left out of the file server's settings: %s", line[:200])
    with _WRITE:
        if _current(dest) == text:
            return False
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = f"{dest}.part"
        if os.path.lexists(part):
            os.unlink(part)  # a copy an earlier write left half done
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(part, dest)
    return True
