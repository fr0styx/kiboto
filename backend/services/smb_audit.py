"""Changes made over SMB, from Samba's own full_audit module (Activity, part B).

A shared folder an administrator turned recording on for gets full_audit in its `vfs objects`
(samba_engine.generate_and_save_conf), above the Recycle Bin module so a delete is seen as the
person's delete. Only successful operations, and only these: new files and saves (create_file,
pwrite), new folders (mkdirat), renames and moves (renameat), deletes (unlinkat) and permission
changes (fchmod, fchown, fset_nt_acl). Each line starts with PREFIX: the account the person signed
in as (%U: the shares write as one forced user, so %u would name that user), their address, their
computer's name and the share. Reads come from create_file too, so the tick for reads changes
nothing in Samba's settings.

Where the lines go depends on the machine:
- Kiboto OS (samba_host.active): smbd writes them to FILES_LOG, a file of root's in Kiboto's own
  log folder on the system disk (samba_host.LOG_DIR, which the web process's group may enter; the
  door makes it at its start), and starts a new one at Samba's "max log size". Kiboto keeps where
  it stopped reading, so a restart loses nothing and counts nothing twice. A file it can't read is
  said once in the server log and in the share's Activity dialog (problem), never passed over.
- Kiboto Companion on plain Linux: the Samba container logs to its standard output
  (--debug-stdout), and Kiboto reads the container's log through the Docker socket. Kiboto runs as
  root there and no log file is involved.
- Beside Unraid and other NAS systems the host's own Samba serves the folders. Kiboto leaves its
  settings alone (Unraid writes each share's `vfs objects` itself), so SMB is not covered there.
One operation name a Samba does not know makes every connection to the share fail, so a share gets
full_audit only from a Samba new enough for all of OPS (MIN_SAMBA); otherwise SMB is not recorded
and the dialog says why. Nothing here reads a storage drive.
"""

from __future__ import annotations

import collections
import datetime as dt
import fnmatch
import os
import re
import struct
import time
from collections.abc import Callable, Container
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json
from backend.services.samba_host import FILES_LOG
from backend.services.samba_trusted import AUDIT_OPS as OPS
from backend.services.samba_trusted import AUDIT_PREFIX as PREFIX
from backend.services.samba_trusted import RECYCLE_EXCLUDE, RECYCLE_EXCLUDE_DIR

MARK = PREFIX.split("|", 1)[0]
MAX_READ = 8 * 1024 * 1024
_HEADER = re.compile(r"^\[(\d{4})/(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d)(?:\.(\d+))?")
_DOCKER_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z ")
READ_BITS = 0x1 | 0x80000000  # FILE_READ_DATA, GENERIC_READ
WRITE_BITS = 0x2 | 0x4 | 0x40000000 | 0x10000000  # FILE_WRITE_DATA, FILE_APPEND_DATA, GENERIC_WRITE, GENERIC_ALL
_SAVED = ("overwrite", "overwrite_if", "supersede")
# Samba 4.22 makes a new folder under a temporary name in the same folder, then renames it into place
_TMPNAME = ".::TMPNAME:"
MIN_SAMBA = (4, 14)  # mkdirat, renameat and unlinkat: an older Samba knows none of them
_VERSION_AGAIN = 600.0  # seconds before a Samba whose version could not be told is asked again
_version: dict[str, tuple[float, tuple[int, ...] | None]] = {}
_problem: dict[str, str] = {"code": ""}
_FOLDERS_KEPT = 4096
_folders: collections.OrderedDict[str, None] = collections.OrderedDict()  # paths last seen as folders


def share_lines() -> list[str]:
    """The lines a recorded share's section gets, besides full_audit in its `vfs objects`."""
    return [
        f"   full_audit:prefix = {PREFIX}",
        f"   full_audit:success = {' '.join(OPS)}",
        "   full_audit:failure = none",
        "   full_audit:syslog = false",
    ]


SIDECAR_GLOBAL = "   log level = 0 full_audit:1"  # the Samba container: audit lines to its standard output


REASONS = {
    "unraid": "Unraid's own file server shares this folder over SMB, and Unraid writes its settings itself. "
    "Kiboto leaves them alone, so changes over SMB are not recorded here.",
    "host": "The system Kiboto runs beside shares this folder over SMB with its own file server, and Kiboto "
    "leaves its settings alone, so changes over SMB are not recorded here.",
    "samba_old": "The file server here is older than Samba 4.14 and does not know the names Kiboto records "
    "changes by. Recording them would stop the folder from opening over SMB, so changes over SMB are not "
    "recorded here.",
    "samba_unknown": "Kiboto could not tell which version of Samba serves this folder. A Samba that does not know "
    "the names Kiboto records changes by stops the folder from opening over SMB, so changes over SMB are not "
    "recorded until Kiboto can tell.",
    "unreadable": "Kiboto can't read the file its file server writes changes to, so changes over SMB are not being "
    "recorded. Restart the machine to set its permissions again; if it stays, the diagnostics file says why.",
    "no_log_folder": "The folder Kiboto's file server writes changes to is missing, so changes over SMB are not "
    "being recorded. Kiboto's root service makes it at its start: restart the machine; if it stays, the "
    "diagnostics file says why.",
}


def _parse_version(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(g) for g in m.groups() if g is not None) if m else None


def _host_version() -> str:
    """The machine's own smbd: "Version 4.22.11-Debian"."""
    from backend.services import samba_host

    code, out, _ = samba_host.run(["smbd", "-V"], timeout=10)
    return out if code == 0 else ""


def _container_version() -> str:
    """The Samba container's, from its image: the version label, SAMBA_VERSION or the image's tag
    (crazymax/samba:4.23.8). Empty when there is no container or none of them says it."""
    import httpx

    from backend import legacy_names

    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=config.docker_sock()), timeout=5.0) as client:
            for name in ("kiboto-samba", legacy_names.OLD_SAMBA):
                r = client.get(f"http://localhost/containers/{name}/json")
                if r.status_code == 200:
                    break
            else:
                return ""
    except httpx.HTTPError:
        return ""
    cfg = r.json().get("Config") or {}
    label = str((cfg.get("Labels") or {}).get("org.opencontainers.image.version") or "")
    env = next((str(e)[14:] for e in cfg.get("Env") or [] if str(e).startswith("SAMBA_VERSION=")), "")
    image = str(cfg.get("Image") or "").rsplit("/", 1)[-1]
    return label or env or (image.split(":", 1)[1] if ":" in image else "")


def samba_version(where: str) -> tuple[int, ...] | None:
    """The version of the Samba that serves the folders ("host": the machine's smbd, "container":
    the Samba container), asked once; an answer that said nothing is asked again in a while."""
    now = time.monotonic()
    have = _version.get(where)
    if have and (have[1] is not None or now - have[0] < _VERSION_AGAIN):
        return have[1]
    try:
        found = _parse_version(_host_version() if where == "host" else _container_version())
    except (OSError, ValueError, RuntimeError):
        found = None
    _version[where] = (now, found)
    if found is None:
        logger.warning("[Activity] Which Samba serves the shared folders could not be told; SMB is not recorded")
    return found


def _new_enough(where: str) -> tuple[bool, str]:
    found = samba_version(where)
    if found is None:
        return False, "samba_unknown"
    return (True, "") if found[:2] >= MIN_SAMBA else (False, "samba_old")


def support() -> tuple[bool, str]:
    """Whether changes over SMB can be recorded on this machine, and if not which reason (REASONS)."""
    from backend import runtime
    from backend.services import samba_host

    if samba_host.active():
        return _new_enough("host")
    from backend.hardware.pal.base import PlatformType
    from backend.hardware.pal.detect import StoragePlatformDetector

    try:
        platform = StoragePlatformDetector.detect()
    except (OSError, RuntimeError, ValueError):
        platform = PlatformType.UNKNOWN
    if platform == PlatformType.UNRAID:
        return False, "unraid"
    from backend.hardware.pal_storage import get_storage_platform

    try:
        ours = bool(get_storage_platform().get_capabilities().can_manage_shares)  # the Samba container's
    except (OSError, RuntimeError, ValueError):
        ours = False
    return _new_enough("container") if runtime.in_container() and ours else (False, "host")


def problem() -> str:
    """Why recorded changes are not being read now (a code of REASONS), or ""."""
    return _problem["code"]


def _trouble(code: str, said: object = "") -> None:
    """A reading problem, said once in the server log until it is over (code "")."""
    if code and code != _problem["code"]:
        logger.warning("[Activity] Changes over SMB can't be read: %s (%s)", REASONS.get(code, code), said)
    elif not code and _problem["code"]:
        logger.info("[Activity] Changes over SMB are read again")
    _problem["code"] = code


# --- the lines --------------------------------------------------------------------------------


def _local_ts(m: re.Match[str]) -> float:
    y, mo, d, h, mi, s = (int(m.group(i)) for i in range(1, 7))
    frac = float("0." + m.group(7)) if m.group(7) else 0.0
    return time.mktime((y, mo, d, h, mi, s, 0, 0, -1)) + frac


def _docker_ts(m: re.Match[str]) -> float:
    base = dt.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.UTC).timestamp()
    return base + (float("0." + m.group(2)[:6]) if m.group(2) else 0.0)


def _paths(args: str) -> tuple[str, str]:
    """Two paths as full_audit writes them, "old|new": cut where the second absolute one starts
    (a name may hold a "|" too)."""
    cut = args.find("|/", 1)
    if cut < 0:
        old, _, new = args.partition("|")
        return old, new
    return args[:cut], args[cut + 1 :]


def parse(lines: list[str], now: float | None = None) -> list[dict[str, Any]]:
    """The audit lines among Samba's lines, as {ts, user, ip, machine, share, op, args}. A Samba log
    header gives the time of the line after it; a Docker log line has its own time."""
    out: list[dict[str, Any]] = []
    when = now if now is not None else time.time()
    for raw in lines:
        line = raw.rstrip("\r\n")
        head = _HEADER.match(line)
        if head:
            when = _local_ts(head)
        stamp = _DOCKER_TS.match(line)
        if stamp:
            when = _docker_ts(stamp)
        at = line.find(MARK + "|")
        if at < 0:
            continue
        parts = line[at:].split("|", 7)
        if len(parts) < 7 or parts[6] != "ok":
            continue
        ip = parts[2].strip()
        ip = ip[7:] if ip.startswith("::ffff:") else ip
        out.append(
            {
                "ts": when,
                "user": parts[1].strip(),
                "ip": ip,
                "machine": parts[3].strip(),
                "share": parts[4].strip(),
                "op": parts[5].strip(),
                "args": parts[7] if len(parts) > 7 else "",
            }
        )
    return out


def bin_skips(path: str) -> bool:
    """Whether the Recycle Bin module deletes this file for good instead of keeping it: a name its
    recycle:exclude matches, or a file in a folder its recycle:exclude_dir matches (Samba matches
    them without regard to case)."""
    parts = [p.lower() for p in path.split("/") if p]
    if not parts:
        return False
    if any(fnmatch.fnmatchcase(parts[-1], pat.lower()) for pat in RECYCLE_EXCLUDE):
        return True
    return any(fnmatch.fnmatchcase(d, pat.lower()) for d in parts[:-1] for pat in RECYCLE_EXCLUDE_DIR)


def folder_in(ev: dict[str, Any], share_path: str = "") -> str:
    """The folder a line shows (a folder opened, made, or made under a temporary name and renamed
    into place), so that its delete is told from a file's: full_audit writes both alike."""
    op, args = ev["op"], ev["args"]
    path = ""
    if op == "create_file":
        bits = args.split("|", 3)
        path = bits[3] if len(bits) == 4 and bits[1] == "dir" else ""
    elif op == "mkdirat":
        path = args
    elif op == "renameat":
        old, new = _paths(args)
        path = new if os.path.basename(old.strip()).startswith(_TMPNAME) else ""
    path = path.strip()
    return path if not path or path.startswith("/") or not share_path else os.path.join(share_path, path)


def change_of(
    ev: dict[str, Any], share_path: str = "", recycle: bool = False, folders: Container[str] = ()
) -> dict[str, Any] | None:
    """What one audit line means for the activity log: {action, path, target, detail}, or None for
    an operation that is not a change (opening a folder, a write opened but not yet written).
    `folders` are paths seen as folders: a folder's delete never goes to the Recycle Bin."""
    op, args = ev["op"], ev["args"]

    def full(p: str) -> str:
        p = p.strip()
        return p if p.startswith("/") or not share_path else os.path.join(share_path, p)

    if op == "mkdirat":
        if os.path.basename(args.strip()).startswith(_TMPNAME):
            return None  # its rename into place says it
        return {"action": "mkdir", "path": full(args)}
    if op == "unlinkat":
        path = full(args)
        if recycle and path not in folders and not bin_skips(path):
            return {"action": "delete", "path": path, "detail": "to the Recycle Bin"}
        return {"action": "delete_permanent", "path": path}  # a folder, or a name the bin does not keep
    if op == "renameat":
        old, new = (full(p) for p in _paths(args))
        if os.path.basename(old).startswith(_TMPNAME):
            return {"action": "mkdir", "path": new}  # a new folder, made under a temporary name
        if os.path.dirname(old) == os.path.dirname(new):
            return {"action": "rename", "path": old, "target": new}
        same_name = os.path.basename(old) == os.path.basename(new)
        detail = "" if same_name else f"new name: {os.path.basename(new)}"
        return {"action": "move", "path": old, "target": os.path.dirname(new), "detail": detail}
    if op in ("pwrite", "pwrite_send"):
        return {"action": "write", "path": full(args)}
    if op in ("fchmod", "fchown", "fset_nt_acl"):
        path = re.sub(r"(\|-?\d+){1,2}$", "", args) if op != "fset_nt_acl" else args.split("|", 1)[0]
        return {"action": "permissions", "path": full(path)}
    if op == "create_file":
        bits = args.split("|", 3)
        if len(bits) < 4 or bits[1] != "file":
            return None
        try:
            access = int(bits[0], 16)
        except ValueError:
            return None
        if bits[2] == "create":
            return {"action": "create", "path": full(bits[3])}
        if bits[2] in _SAVED:
            return {"action": "write", "path": full(bits[3])}
        if access & READ_BITS and not access & WRITE_BITS:
            return {"action": "read", "path": full(bits[3])}
    return None


def record(events: list[dict[str, Any]], share_of: Callable[[str], tuple[str, bool] | None]) -> int:
    """Hands each change to share_activity.note; returns how many were queued. `share_of` gives a
    share's (path, whether deletes go to its Recycle Bin) by its name."""
    from backend.services import share_activity

    queued = 0
    for ev in events:
        share = share_of(ev["share"])
        root = share[0] if share else ""
        folder = folder_in(ev, root)
        if folder:
            _folders[folder] = None
            _folders.move_to_end(folder)
            while len(_folders) > _FOLDERS_KEPT:
                _folders.popitem(last=False)
        change = change_of(ev, root, bool(share and share[1]), _folders)
        if change and ev["op"] == "unlinkat":
            _folders.pop(change["path"], None)
        if not change:
            continue
        machine = ev["machine"] if ev["machine"] and ev["machine"] != ev["ip"] else ""
        queued += share_activity.note(
            "smb",
            change["action"],
            change["path"],
            ev["user"],
            ev["ip"],
            share=ev["share"],
            target=change.get("target", ""),
            device=machine,
            detail=change.get("detail", ""),
            ts=ev["ts"],
        )
    return queued


# --- where the lines are read from ------------------------------------------------------------


def _pos_file() -> str:
    return os.path.join(config.DATA_DIR, "share_activity_pos.json")


def _pos() -> dict[str, Any]:
    data = read_json(_pos_file(), {}) if os.path.exists(_pos_file()) else {}
    return data if isinstance(data, dict) else {}


def _save_pos(pos: dict[str, Any]) -> None:
    atomic_write_json(_pos_file(), pos)


def _read_from(path: str, off: int) -> tuple[list[str], int]:
    """The whole lines of a file from `off` (a line still being written waits), and where they end."""
    with open(path, "rb") as f:
        f.seek(off)
        chunk = f.read(MAX_READ)
    done = chunk.rfind(b"\n") + 1
    return chunk[:done].decode("utf-8", errors="replace").splitlines(), off + done


def _read_old(path: str, ino: Any, off: Any) -> tuple[list[str], Any, Any]:
    """What was added to the file Samba set aside as .old since `off`, while .old is still that
    same file `ino`; and where reading it stopped (None, None once it is another file or gone)."""
    if ino is None or not isinstance(off, int):
        return [], None, None
    try:
        if os.stat(path + ".old").st_ino != ino:
            return [], None, None  # set aside again: what was left in it is gone
        lines, off = _read_from(path + ".old", off)
    except FileNotFoundError:
        return [], None, None
    return lines, ino, off


def new_file_lines(path: str = FILES_LOG) -> list[str]:
    """The lines smbd added to its audit file since the last call. The first call notes where the
    file ends. When Samba starts a new file it keeps the old one as .old, and the smbd processes of
    other connections go on writing there until their own check, up to a minute later: so .old is
    read on from where it was left for as long as it is that same file. A file that is there but
    can't be read is said (problem), never taken for one with nothing new."""
    pos = _pos()
    try:
        st = os.stat(path)
        ino, off = pos.get("ino"), pos.get("off")
        if not isinstance(off, int) or ino is None:
            _save_pos({**pos, "ino": st.st_ino, "off": st.st_size})
            _trouble("")
            return []
        old_ino, old_off = pos.get("old_ino"), pos.get("old_off")
        if st.st_ino != ino or st.st_size < off:
            old_ino, old_off, off = ino, off, 0  # a new file: the old one is .old now
        lines, old_ino, old_off = _read_old(path, old_ino, old_off)
        more, off = _read_from(path, off)
    except FileNotFoundError:
        # smbd makes the file at its next reload; a missing folder is the door's to make
        _trouble("" if os.path.isdir(os.path.dirname(path)) else "no_log_folder", path)
        return []
    except OSError as e:
        _trouble("unreadable", e)
        return []
    _save_pos({**pos, "ino": st.st_ino, "off": off, "old_ino": old_ino, "old_off": old_off})
    _trouble("")
    return lines + more


def _demux(data: bytes) -> list[str]:
    """Docker's log stream for a container without a terminal: 8-byte headers, then the bytes."""
    out: list[str] = []
    i = 0
    while i + 8 <= len(data):
        size = struct.unpack(">I", data[i + 4 : i + 8])[0]
        out.append(data[i + 8 : i + 8 + size].decode("utf-8", errors="replace"))
        i += 8 + size
    return "".join(out).splitlines()


def new_container_lines(cid: str, sock: str) -> list[str]:
    """The Samba container's log lines since the last call, with Docker's own times. The first
    call starts from now."""
    import httpx

    pos = _pos()
    since = pos.get("since")
    now = time.time()
    if not isinstance(since, int | float):
        _save_pos({**pos, "since": now})
        return []
    url = f"http://localhost/containers/{cid}/logs?stdout=1&stderr=1&timestamps=1&since={since:.6f}"
    with httpx.Client(transport=httpx.HTTPTransport(uds=sock), timeout=10.0) as client:
        r = client.get(url)
    if r.status_code != 200:
        raise RuntimeError(f"the Samba container's log answered {r.status_code}")
    lines = _demux(r.content[:MAX_READ])
    seen = set(pos.get("seen") or [])
    fresh, last, at_last = [], float(since), []
    for line in lines:
        stamp = _DOCKER_TS.match(line)
        ts = _docker_ts(stamp) if stamp else last
        if ts == float(since) and line in seen:
            continue  # Docker gives the lines of the second it starts from again
        fresh.append(line)
        if ts > last:
            last, at_last = ts, []
        at_last.append(line)
    _save_pos({**pos, "since": last, "seen": at_last[-50:] if last != float(since) else [*seen, *at_last][-50:]})
    return fresh


def _reset_for_tests() -> None:
    _version.clear()
    _folders.clear()
    _problem["code"] = ""
