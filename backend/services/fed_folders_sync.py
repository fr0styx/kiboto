"""Friends' Kiboto F7 (ADR 0028): keep a friend's folder in step here.

A folder a friend's box shares with this one (F6) is one of this box's cloud folders. An administrator here
may keep it in step with a folder of this box ("Keep it in step here", off until asked): the existing
two-way sync (services/two_way_sync.py, FEAT-06) between that folder and the friend's cloud folder, over
the same relay and the friend's own folder server (no other way there, no new process kind, no new port):

- a dry run first, shown, and approved; a run only after that, every few hours or on *Run now*, each run
  a job in Jobs;
- a file changed on both boxes is kept twice: this box's version keeps its name on both boxes, the
  friend's version is kept beside it named after the friend's box, `report (Den's box, 2026-12-20).odt`
  (fetched here, then this box's version is put over the friend's, which goes to the friend's Recycle
  Bin there), so the sync then finds both sides the same and nothing is lost;
- the most a run may delete (a share of the files, as for every two-way sync), the ransomware guard's hold
  and a speed limit of its own (Sync Hub's limit applies too; the lower wins);
- a folder shared only to read is a one-way pull: this box's copy follows the friend's folder.

Stopping the share, making it read only (for a two-way sync), unpairing or blocking stop the sync at once:
its record says why (the card shows it), and the relay refuses its requests from then on, so a run in
progress ends within its next request. Turning Friends' Kiboto off, a friend's box that is away, or
writes held here make a run wait; nothing is lost and it catches up later. The copy here always stays.

Records: data/federation/folders_sync.json (this machine's alone, not in settings backups)."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import threading
import time
from datetime import datetime
from typing import Any

from backend import owned, rclone_bin
from backend.config import DATA_DIR, RCLONE_CONFIG_FILE, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.proc import run_bounded
from backend.services import dir_fds, fed_folders_in, fed_pairing, peer_link, two_way_sync
from backend.services.peer_link import LinkError

FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "folders_sync.json")
MAX_KEPT = 500  # files kept twice in one run; more wait for the next run (bisync's own copies keep them)
LIST_TIMEOUT = 1800
COPY_TIMEOUT = 3600
OUT_CAP = 64 * 1024 * 1024  # bytes of rclone's output kept from one run (a listing of some 400 000 files)
ERR_CAP = 1024 * 1024
TOO_MUCH = "Kiboto: more output than a run may take"
_ID = re.compile(r"^[a-f0-9]{16}$")
_TEXT = re.compile(r"[\x00-\x1f\x7f]")
_NAME_BAD = re.compile(r"[\x00-\x1f\x7f/\\]")
STOPS = ("unshared", "read_only", "unpaired", "blocked", "moved")
_running: set[str] = set()
_lock = threading.Lock()


def _spawn(target: Any, name: str, *args: Any) -> None:
    """A run in a thread of its own (tests/conftest.py keeps it from starting for real)."""
    threading.Thread(target=target, args=args, daemon=True, name=name).start()


# --- records --------------------------------------------------------------------------------------------------
def _read() -> list[dict[str, Any]]:
    data = read_json(FILE, {})
    found = data.get("syncs") if isinstance(data, dict) else None
    if not isinstance(found, list):
        return []
    return [s for s in found if isinstance(s, dict) and _ID.match(str(s.get("share") or ""))]


def _write(syncs: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(FILE), mode=0o700, exist_ok=True)
    atomic_write_json(FILE, {"syncs": syncs})


def of(sid: str) -> dict[str, Any] | None:
    return next((s for s in _read() if s.get("share") == sid), None)


def _change(sid: str, **fields: Any) -> dict[str, Any]:
    with locked_json(FILE):
        have = _read()
        found = next((s for s in have if s.get("share") == sid), None)
        if found is None:
            raise LinkError("not_found", "That folder is not kept in step here.")
        found.update(fields)
        _write(have)
        return dict(found)


def sync_id(sid: str) -> str:
    return f"friend-{sid}"


def pair_of(rec: dict[str, Any]) -> dict[str, Any]:
    """The record as two_way_sync runs it."""
    return {
        "id": sync_id(str(rec["share"])),
        "name": f"{rec.get('name')} ({rec.get('box')})",
        "local": rec["local"],
        "remote": rec["remote"],
        "direction": rec.get("direction") or "two-way",
        "conflict_policy": "keep_both",
        "ignore_filters": [],
        "max_delete": int(rec.get("max_delete") or 25),
        "limit_mb_s": float(rec.get("limit_mb_s") or 0),
        "baseline": bool(rec.get("baseline")),
        "friend": {"share": rec["share"], "peer": rec.get("peer"), "box": rec.get("box")},
    }


# --- where the copy lives here ----------------------------------------------------------------------------------
def targets() -> list[dict[str, Any]]:
    """The shared folders a friend's folder may be kept in step with (the same as may be shared: never the
    private folders, an encrypted folder, the system's or Kiboto's own)."""
    from backend.services import fed_folders

    return fed_folders.shareable()


def _target_path(name: str) -> str:
    from backend.services import fed_folders
    from backend.services.share_access import known_shares

    known = {str(s["name"]): str(s["path"]) for s in known_shares() if s.get("name") and s.get("path")}
    path = known.get(str(name or ""), "")
    if not path or fed_folders.refused_folder(name, path):
        raise LinkError("folder_refused", "Choose one of the shared folders here.")
    return path


def _sub(raw: str) -> list[str]:
    parts = [p.strip() for p in str(raw or "").replace("\\", "/").split("/") if p.strip()]
    if len(parts) > 4:
        raise LinkError("folder_bad", "Use at most four folders inside the shared folder.")
    for p in parts:
        if p in (".", "..") or _NAME_BAD.search(p) or len(p.encode()) > 200 or p.lower() in (".recyclebin", ".zfs"):
            raise LinkError("folder_bad", "That folder name can't be used.")
    return parts


def _where(fd: int, asked: str) -> str:
    """Where the folder held by `fd` is now, as the kernel says (Linux); `asked` elsewhere (tests)."""
    proc = f"/proc/self/fd/{fd}"
    return os.readlink(proc) if os.path.islink(proc) else asked


def _held(target: str, sub: str, create: bool = False) -> tuple[int, str]:
    """The folder here, held open (the caller closes it) with its path: from the shared folder down one
    folder at a time without following a link (what is missing made, when `create`), then checked by
    what is held: a folder inside a shared folder at the very place asked, which that path still
    reaches. A link or a rename on the way, before or after, never makes it another folder."""
    from backend.services.shared_folders import in_a_shared_folder

    root = os.path.realpath(_target_path(target))
    parts = _sub(sub)
    want = os.path.join(root, *parts)
    bad = LinkError("folder_bad", "That folder is a link, a file or not there; choose another.")
    try:
        top = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fd = dir_fds.open_dir_nofollow(top, "/".join(parts), create=create)
        finally:
            os.close(top)
    except OSError:
        raise bad from None
    if not in_a_shared_folder(want):
        os.close(fd)
        raise LinkError("folder_refused", "Choose one of the shared folders here.")
    try:  # last: the path still reaches the very folder held
        held, now = os.fstat(fd), os.stat(want)
        same = (held.st_dev, held.st_ino) == (now.st_dev, now.st_ino)
    except OSError:
        same = False
    if not same or _where(fd, want) != want:
        os.close(fd)
        raise bad
    return fd, want


def _local(target: str, sub: str) -> str:
    """The folder here, checked as _held checks it (it must be there)."""
    fd, where = _held(target, sub)
    os.close(fd)
    return where


def _overlaps(path: str, others: list[str]) -> bool:
    a = os.path.normpath(path).rstrip(os.sep) + os.sep
    return any(
        a.startswith(o) or o.startswith(a) for o in (os.path.normpath(x).rstrip(os.sep) + os.sep for x in others)
    )


def _make(root: str, parts: list[str]) -> None:
    """The folders of `parts` below the shared folder `root` that are not there, made one at a time
    without following a link, each like the folder it is in (owned.like_folder)."""
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        raise LinkError("folder_refused", "Choose one of the shared folders here.") from None
    try:
        for i, part in enumerate(parts):
            made = dir_fds.lstat_at(fd, part) is None
            nxt = dir_fds.open_dir_nofollow(fd, part, create=True)
            os.close(fd)
            fd = nxt
            if made:
                owned.like_folder(os.path.join(root, *parts[: i + 1]))
    except OSError:
        raise LinkError("folder_bad", "That folder is a link, a file or not there; choose another.") from None
    finally:
        os.close(fd)


# --- setting it up ------------------------------------------------------------------------------------------------
def _need_on() -> None:
    if not peer_link.friends_enabled():
        raise LinkError("off", "Friends' Kiboto is off.")


def _folder(sid: str) -> dict[str, Any]:
    found = fed_folders_in.by_share(sid)
    if found is None or not found.get("remote"):
        raise LinkError("not_found", "No friend's box shares that folder with this one.")
    return found


def _number(value: Any, low: float, high: float, default: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return default if n != n else max(low, min(high, n))


def setup(
    sid: str,
    target: str,
    sub: str = "",
    every_hours: int = 6,
    max_delete: int = 25,
    limit_mb_s: float = 0.0,
    actor: str = "",
) -> dict[str, Any]:
    """Keeps a friend's folder in step with a folder here (made when it is not there): a dry run comes next,
    nothing runs before it was seen. The same folder again changes how (a new place means a new dry run)."""
    _need_on()
    folder = _folder(sid)
    root = os.path.realpath(_target_path(target))
    local = os.path.join(root, *_sub(sub))
    with locked_json(FILE):
        have = _read()
        others = [str(s.get("local") or "") for s in have if s.get("share") != sid]
        if _overlaps(local, [o for o in others if o]):
            raise LinkError("folder_taken", "Another friend's folder is kept in step there; choose another folder.")
        _make(root, _sub(sub))
        local = _local(target, sub)
        old = next((s for s in have if s.get("share") == sid), None) or {}
        link = peer_link.link(str(folder.get("peer") or "")) or {}
        direction = "two-way" if folder.get("level") == "write" else "pull"
        same = old.get("local") == local and old.get("direction") == direction and not old.get("stopped")
        rec = {
            "share": sid,
            "peer": folder.get("peer"),
            "box_pub": str(link.get("box_pub") or ""),
            "box": folder.get("box"),
            "name": folder.get("name"),
            "remote": f"{folder['remote']}:",
            "target": str(target),
            "sub": "/".join(_sub(sub)),
            "local": local,
            "direction": direction,
            "every_hours": int(_number(every_hours, 1, 168, 6)),
            "max_delete": int(_number(max_delete, 1, 100, 25)),
            "limit_mb_s": round(_number(limit_mb_s, 0, 1000, 0), 2),
            "state": old.get("state", "new") if same else "new",
            "baseline": bool(old.get("baseline")) and same,
            "preview": old.get("preview") if same else None,
            "last_run": old.get("last_run") if same else None,
            "last_result": old.get("last_result", "") if same else "",
            "last_summary": old.get("last_summary") if same else None,
            "stopped": "",
            "at": old.get("at") or time.time(),
            "by": actor,
        }
        if rec["limit_mb_s"] and rec["limit_mb_s"] < 0.1:
            rec["limit_mb_s"] = 0.1
        _write([s for s in have if s.get("share") != sid] + [rec])
    fed_folders_in.resume(sync_id(sid))
    peer_link.audit("federation.folder_sync_on", f"{rec['name']} from {rec['box']} with {local}", actor)
    return shown_one(rec)


def stop(sid: str, actor: str = "") -> None:
    """No longer kept in step: the record goes, a run in progress ends; the copy here stays."""
    with locked_json(FILE):
        have = _read()
        found = next((s for s in have if s.get("share") == sid), None)
        if found is None:
            raise LinkError("not_found", "That folder is not kept in step here.")
        _write([s for s in have if s.get("share") != sid])
    fed_folders_in.halt(sync_id(sid))
    peer_link.audit("federation.folder_sync_off", f"{found.get('name')} from {found.get('box')}", actor)


def _stop_for(sid: str, why: str) -> None:
    """Stopped by the friend's box or by unpairing (`why` in STOPS): at once, and said in the card."""
    fed_folders_in.halt(sync_id(sid))
    try:
        rec = _change(sid, stopped=why, stopped_at=time.time(), state="stopped")
    except LinkError:
        return
    logger.info("[Federation] Keeping %s in step stopped: %s", rec.get("name"), why)


def on_folder(folder: dict[str, Any], what: str) -> None:
    """fed_folders_in.CHANGED: a friend's box stopped sharing a folder, or changed how."""
    sid = str(folder.get("id") or "")
    rec = of(sid)
    if rec is None or rec.get("stopped"):
        return
    if what == "gone":
        _stop_for(sid, "unshared")
    elif what == "level" and folder.get("level") != "write" and rec.get("direction") == "two-way":
        _stop_for(sid, "read_only")


def on_unpair(peer: str) -> None:
    """fed_pairing.ON_UNPAIR: unpairing or blocking stops every sync with that box at once."""
    for rec in _read():
        if rec.get("peer") == peer and not rec.get("stopped"):
            gone = "blocked" if peer_link.is_blocked(str(rec.get("box_pub") or "")) else "unpaired"
            _stop_for(str(rec["share"]), gone)


fed_folders_in.CHANGED.append(on_folder)
fed_pairing.ON_UNPAIR.append(on_unpair)


# --- why it can't run now --------------------------------------------------------------------------------------------
def why_not(rec: dict[str, Any]) -> str:
    """Why a sync may not run now ("" when it may): stopped, off, the friend's box away, the folder not
    shared like this any more, or this box's own reasons (writes held, a locked folder, a sleeping disk)."""
    if rec.get("stopped"):
        return "stopped"
    if not peer_link.friends_enabled():
        return "off"
    folder = fed_folders_in.by_share(str(rec.get("share") or ""))
    if folder is None:
        return "unshared"
    if folder.get("away_since"):
        return "away"
    if rec.get("direction") == "two-way" and folder.get("level") != "write":
        return "read_only"
    return ""


# --- keeping both ------------------------------------------------------------------------------------------------------
def _names(base: str, box: str, day: str) -> list[str]:
    """The names the friend's version of `base` may be kept under, the first one free is taken:
    `report (Den's box, 2026-12-20).odt`, then `, 2` and on."""
    stem, ext = os.path.splitext(base)
    if not stem:
        stem, ext = base, ""
    label = _NAME_BAD.sub("", str(box or "")).strip()[:40] or "friend's box"
    stem = stem.encode()[: max(16, 200 - len(label.encode()) - len(ext.encode()))].decode(errors="ignore")
    out = [f"{stem} ({label}, {day}{'' if n == 1 else f', {n}'}){ext}" for n in range(1, 100)]
    return [*out, f"{stem} ({label}, {day}, {int(time.time())}){ext}"]


def copy_name(root: str, rel: str, box: str, day: str) -> str:
    """The name the friend's version of a file changed on both boxes is kept under, beside this box's
    (for the dry run: the run itself takes the first name free in the folder it holds)."""
    head, base = os.path.split(rel)
    names = _names(base, box, day)
    return os.path.join(head, next((n for n in names if not os.path.lexists(os.path.join(root, head, n))), names[-1]))


def _rclone(pair: dict[str, Any], *args: str) -> list[str]:
    return [rclone_bin.path(), *args, "--config", RCLONE_CONFIG_FILE, *two_way_sync.pair_flags(pair)]


def _one(pair: dict[str, Any], *args: str) -> list[str]:
    """rclone for one named file of the friend's folder (cat, rcat, its listing): no filters (rclone
    refuses them for one file), the friend's flags, the speed limit."""
    cmd = [rclone_bin.path(), *args, "--config", RCLONE_CONFIG_FILE, *two_way_sync.pair_flags(pair, filters=False)]
    limit = two_way_sync.bwlimit_for(pair)
    return cmd + ([f"--bwlimit={limit}"] if limit else [])


class TooMuch(Exception):
    """rclone said more than a run may take (a friend's folder of more files than OUT_CAP holds)."""


def capped(base: Any, stop: bool = True) -> Any:
    """A runner like `base` whose output is read as it comes, never more than OUT_CAP of it (ERR_CAP of
    its errors): past it a listing or a dry run is ended (`stop`: its pipe closed, so rclone ends at its
    next write) and says TOO_MUCH; a real run goes on with the rest of its output left unread. Its
    answer is text, like capture_output=True, text=True."""

    def run(cmd: list[str], timeout: float, **kw: Any) -> subprocess.CompletedProcess:
        kw.pop("capture_output", None)
        kw.pop("text", None)
        got = {"out": bytearray(), "err": bytearray(), "much": False}
        pipes, readers = [], []

        def read(fd: int, key: str, cap: int, may_stop: bool) -> None:
            with os.fdopen(fd, "rb", buffering=0) as f:
                while chunk := f.read(65536):
                    room = cap - len(got[key])
                    got[key] += chunk[: max(room, 0)]
                    if len(chunk) > room:
                        got["much"] = got["much"] or key == "out"
                        if may_stop:
                            return

        for key, cap, may in (("out", OUT_CAP, stop), ("err", ERR_CAP, False)):
            if key == "out" and "stdout" in kw:
                continue
            r, w = os.pipe()
            pipes.append(w)
            kw["stdout" if key == "out" else "stderr"] = w
            readers.append(threading.Thread(target=read, args=(r, key, cap, may), daemon=True))
        for t in readers:
            t.start()
        try:
            res = base(cmd, timeout=timeout, **kw)
        finally:
            for w in pipes:
                os.close(w)
            for t in readers:
                t.join(timeout=60)
        out = res.stdout if isinstance(res.stdout, str) else got["out"].decode("utf-8", "replace")
        err = res.stderr if isinstance(res.stderr, str) else got["err"].decode("utf-8", "replace")
        code = res.returncode
        if got["much"] or len(out) > OUT_CAP:
            out = out[:OUT_CAP]
            if stop:
                code, err = code or 1, f"{err}\nERROR : {TOO_MUCH}"
        return subprocess.CompletedProcess(cmd, code, out, err)

    return run


def _listed(pair: dict[str, Any], where: str, runner: Any) -> dict[str, int] | None:
    """Every file of one side by its path and size (rclone lsjson), or None when it could not be read."""
    res = capped(runner)(_rclone(pair, "lsjson", "-R", "--files-only", "--no-mimetype", where), timeout=LIST_TIMEOUT)
    if TOO_MUCH in (res.stderr or ""):
        raise TooMuch
    if res.returncode != 0:
        return None
    try:
        items = json.loads(res.stdout or "[]")
    except ValueError:
        return None
    out = {}
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and isinstance(it.get("Path"), str) and not it.get("IsDir"):
            out[it["Path"]] = int(it.get("Size") or 0)
    return out


def differ_now(pair: dict[str, Any], runner: Any) -> list[str] | None:
    """Before the first run: the files on both boxes under the same name with another size (the first run
    takes the same name and size as the same file)."""
    here = _listed(pair, pair["local"], runner)
    there = _listed(pair, pair["remote"], runner)
    if here is None or there is None:
        return None
    return sorted(p for p, size in here.items() if p in there and there[p] != size)


def changed_on_both(pair: dict[str, Any], runner: Any) -> list[str]:
    """After the first run: the files the next run finds changed on both boxes (its dry run)."""
    res = capped(runner)(two_way_sync.command(pair, dry_run=True), timeout=LIST_TIMEOUT)
    if TOO_MUCH in (res.stderr or ""):
        raise TooMuch
    return two_way_sync.conflicts_in((res.stdout or "") + (res.stderr or ""))


def _safe(rel: str) -> bool:
    parts = rel.split("/")
    return bool(rel) and "\x00" not in rel and not rel.startswith("/") and ".." not in parts


def _said(res: Any) -> None:
    """What rclone said when a copy failed, for the log (its last lines; no secret is in a command or its output)."""
    lines = [line for line in str(getattr(res, "stderr", "") or "").splitlines() if line.strip()]
    logger.warning("[Federation] A copy kept twice failed: %s", " | ".join(lines[-3:])[:600] or "no output")


class _Failed(Exception):
    """A copy kept twice that did not work; its text says which and why."""


def _in(held: int, rel: str) -> tuple[int, str]:
    """The folder of `rel` inside the held folder, opened without following a link, and its name there."""
    head, base = os.path.split(rel)
    return dir_fds.open_dir_nofollow(held, head), base


def _new_file(dfd: int, base: str, box: str, day: str) -> tuple[str, int]:
    """A new file for the friend's version beside `base`, made in the held folder (never through a link,
    never over a file), like the files the folder's people make: its group and its right to write."""
    st = os.fstat(dfd)
    mode = 0o666 & ~(0o022 & ~stat.S_IMODE(st.st_mode))
    for name in _names(base, box, day):
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=dfd)
        except FileExistsError:
            continue
        os.fchmod(fd, mode)
        if os.geteuid() == 0:
            os.fchown(fd, -1, st.st_gid)
        return name, fd
    raise _Failed(f"{base}: no free name for the friend's version.")


def _fetch(pair: dict[str, Any], held: int, rel: str, box: str, day: str, runner: Any) -> str:
    """The friend's version of `rel` written here (rclone cat into a file this process made)."""
    try:
        dfd, base = _in(held, rel)
    except OSError:
        raise _Failed(f"{rel}: its folder here is a link or not there.") from None
    try:
        name, fd = _new_file(dfd, base, box, day)
        try:
            res = capped(runner)(_one(pair, "cat", f"{pair['remote']}{rel}"), timeout=COPY_TIMEOUT, stdout=fd)
        finally:
            os.close(fd)
        if res.returncode != 0:
            _said(res)
            dir_fds.unlink_in_dirfd(dfd, name)
            raise _Failed(f"{rel}: the friend's version could not be fetched.")
    finally:
        os.close(dfd)
    return os.path.join(os.path.dirname(rel), name)


def _mine(held: int, rel: str) -> int:
    """This box's version of `rel`, opened in the held folder without following a link (a file only)."""
    try:
        dfd, base = _in(held, rel)
    except OSError:
        raise _Failed(f"{rel}: its folder here is a link or not there.") from None
    try:
        fd = os.open(base, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    except OSError:
        raise _Failed(f"{rel}: this box's version is a link or not there.") from None
    finally:
        os.close(dfd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise _Failed(f"{rel}: this box's version is not a file.")
    return fd


def _send(pair: dict[str, Any], fd: int, rel: str, runner: Any) -> None:
    """This box's version of `rel` (held open by `fd`) sent over the friend's (rclone rcat), then given the
    time the friend's box gave its copy, so the sync finds them equal."""
    st = os.fstat(fd)
    cmd = _one(pair, "rcat", f"{pair['remote']}{rel}", f"--size={st.st_size}")
    res = capped(runner)(cmd, timeout=COPY_TIMEOUT, stdin=fd)
    if res.returncode != 0:
        _said(res)
        raise _Failed(f"{rel}: this box's version could not be sent.")
    _same_time(pair, rel, fd, st, runner)


def _same_time(pair: dict[str, Any], rel: str, fd: int, st: os.stat_result, runner: Any) -> None:
    res = capped(runner)(_one(pair, "lsjson", "--files-only", "--no-mimetype", f"{pair['remote']}{rel}"), timeout=600)
    try:
        items = json.loads(res.stdout or "[]") if res.returncode == 0 else []
        stamp = datetime.fromisoformat(str(items[0]["ModTime"]).replace("Z", "+00:00")).timestamp()
        os.utime(fd, ns=(st.st_atime_ns, int(stamp) * 1_000_000_000))
    except (ValueError, LookupError, TypeError, OSError):
        logger.info("[Federation] %s: its time could not be matched; the sync keeps both if it differs", rel)


def keep_both(
    rec: dict[str, Any], pair: dict[str, Any], runner: Any, day: str = "", held: int | None = None
) -> tuple[list[dict[str, str]], str]:
    """Each file changed on both boxes is kept twice before the sync runs: the friend's version fetched here
    under the box's name, then this box's version put over the friend's (which goes to the Recycle Bin
    there). Both copies go through the folder held open (`held`, or opened here), one folder at a time
    and never through a link, whatever is renamed meanwhile. What was kept, and why it stopped ("" when
    it did not)."""
    if pair.get("direction") != "two-way":
        return [], ""
    try:
        found = changed_on_both(pair, runner) if pair.get("baseline") else differ_now(pair, runner)
    except TooMuch:
        return [], "The friend's folder lists more than a run can take; nothing was changed."
    if found is None:
        return [], "The friend's folder could not be listed."
    day = day or time.strftime("%Y-%m-%d")
    box = str(rec.get("box") or "")
    kept: list[dict[str, str]] = []
    try:
        fd = held if held is not None else _held(str(rec.get("target") or ""), str(rec.get("sub") or ""))[0]
    except LinkError:
        return [], "The folder here was moved or is a link now."
    try:
        for rel in [r for r in found if _safe(r)][:MAX_KEPT]:
            if fed_folders_in.halted(pair["id"]):
                return kept, "stopped"
            mine = _mine(fd, rel)  # opened first: what is sent is the file checked now
            try:
                name = _fetch(pair, fd, rel, box, day, runner)
                _send(pair, mine, rel, runner)
            finally:
                os.close(mine)
            kept.append({"path": rel, "copy": name})
    except _Failed as e:
        return kept, str(e)
    finally:
        if held is None:
            os.close(fd)
    return kept, ""


def _planned(rec: dict[str, Any], pair: dict[str, Any], summary: dict[str, Any], runner: Any) -> list[dict[str, str]]:
    """The dry run's files changed on both boxes, with the names their friend's versions will be kept under."""
    if pair.get("direction") != "two-way":
        return []
    found = (summary.get("files") or {}).get("conflicts") or []
    if not pair.get("baseline"):
        found = differ_now(pair, runner) or []
        summary["conflicts"] = len(found)
    day = time.strftime("%Y-%m-%d")
    return [
        {"path": r, "copy": copy_name(pair["local"], r, str(rec.get("box") or ""), day)} for r in found[:20] if _safe(r)
    ]


def _files_here(path: str) -> int:
    n = 0
    for _root, _dirs, files in os.walk(path):
        n += len(files)
    return n


def _cap(rec: dict[str, Any], pair: dict[str, Any]) -> int | None:
    """A pull deletes here what the friend's box deleted: at most max_delete per cent of the files here."""
    if pair.get("direction") != "pull":
        return None
    return int(_files_here(pair["local"]) * int(rec.get("max_delete") or 25) / 100)


# --- the dry run, approving, running -------------------------------------------------------------------------------------
def _ready(sid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    rec = of(sid)
    if rec is None:
        raise LinkError("not_found", "That folder is not kept in step here.")
    why = why_not(rec)
    if why:
        raise LinkError(f"sync_{why}", _WHY_TEXT.get(why, "It can't run now."))
    return rec, pair_of(rec)


_WHY_TEXT = {
    "stopped": "This sync was stopped; set it up again.",
    "off": "Friends' Kiboto is off.",
    "unshared": "That box no longer shares this folder.",
    "away": "That box can't be reached just now.",
    "read_only": "That box shares this folder only to read now.",
    "moved": "The folder here was moved, replaced or made a link; set it up again.",
}


def _relay() -> None:
    from backend.services import fed_folders_relay

    fed_folders_relay.ensure()


def _place(rec: dict[str, Any]) -> int:
    """The folder here held open for a run (the caller closes it), checked again as at setup: one
    moved, replaced or made a link since stops the sync at once, and the card says so."""
    try:
        fd, where = _held(str(rec.get("target") or ""), str(rec.get("sub") or ""))
    except LinkError:
        fd, where = -1, ""
    if where and where == rec.get("local"):
        return fd
    if fd >= 0:
        os.close(fd)
    _stop_for(str(rec["share"]), "moved")
    logger.warning("[Federation] Keeping %s in step stopped: its folder here changed", rec.get("name"))
    raise LinkError("sync_moved", _WHY_TEXT["moved"])


def _still(rec: dict[str, Any], fd: int) -> bool:
    """The folder a run held is still the one at its path (else it was swapped while it ran)."""
    try:
        a, b = os.fstat(fd), os.lstat(str(rec.get("local") or ""))
    except OSError:
        return False
    return stat.S_ISDIR(b.st_mode) and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _bin_place(rec: dict[str, Any]) -> str:
    """Where a run puts what it deletes or replaces here (rclone --backup-dir): a folder of its own in
    the shared folder's Recycle Bin, `<time>_Holiday 2026 (kept in step with Den's box)`; "" when the
    folder has no bin there (then nothing is kept, as before)."""
    from backend.services import recycle_bin

    place = recycle_bin.bin_for(str(rec.get("local") or ""))
    if not place:
        return ""
    files = os.path.join(place, "files")
    try:
        owned.make_dirs(files)
    except OSError:
        return ""
    if not recycle_bin.plain_bin(place) or os.path.islink(files):
        return ""
    label = _NAME_BAD.sub("", f"{rec.get('name')} (kept in step with {rec.get('box')})")[:150]
    return os.path.join(files, f"{int(time.time())}_{label}")


def _bin_note(rec: dict[str, Any], place: str) -> None:
    """The bin's note for what a run put there (where it came from and when), when it put anything."""
    if not place or os.path.islink(place) or not os.path.isdir(place):
        return
    bin_dir = os.path.dirname(os.path.dirname(place))
    info = os.path.join(bin_dir, "info")
    try:
        owned.make_dirs(info)
        path = os.path.join(info, f"{os.path.basename(place)}.trashinfo")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            f.write(f"[Trash Info]\nPath={rec.get('local')}\nDeletionDate={stamp}\n")
    except OSError:
        logger.info("[Federation] The bin's note for %s could not be written", place)


def preview(sid: str, run: Any = None) -> dict[str, Any]:
    """The dry run: what the next run would copy each way, delete, and keep twice (with the names)."""
    rec, pair = _ready(sid)
    runner = run or run_bounded
    os.close(_place(rec))
    _relay()
    fed_folders_in.resume(pair["id"])
    started = time.time()
    summary = two_way_sync.execute(pair, True, capped(runner))
    try:
        summary["kept_both"] = _planned(rec, pair, summary, runner)
    except TooMuch:
        summary.update(kept_both=[], ok=False, error="The friend's folder lists more than a run can take.")
    cap = _cap(rec, pair)
    if cap is not None and summary.get("delete_local", 0) > cap:
        summary.update(
            ok=False, too_many_deletes=True, error=f"More than {rec['max_delete']}% of the files here would be deleted."
        )
    summary.update(at=time.time(), first_run=not pair["baseline"])
    status = "ok" if summary.get("ok") else ("too_many_deletes" if summary.get("too_many_deletes") else "error")
    two_way_sync.record_run(pair, "preview", status, started, summary)
    _change(sid, preview=summary, state="previewed" if summary.get("ok") else "new")
    return summary


def approve(sid: str, actor: str = "") -> dict[str, Any]:
    """Starts keeping it in step after its dry run was seen (a day at most before)."""
    rec = of(sid)
    if rec is None:
        raise LinkError("not_found", "That folder is not kept in step here.")
    p = rec.get("preview") or {}
    if rec.get("stopped") or rec.get("state") not in ("previewed", "active") or not p.get("ok"):
        raise LinkError("sync_preview", "Run the dry run first and check what it would do.")
    if time.time() - float(p.get("at") or 0) > two_way_sync.PREVIEW_VALID_SECS:
        raise LinkError("sync_preview", "The dry run is more than a day old; run it again.")
    rec = _change(sid, state="active")
    peer_link.audit("federation.folder_sync_started", f"{rec.get('name')} from {rec.get('box')}", actor)
    return shown_one(rec)


def run_now(sid: str, actor: str = "") -> dict[str, Any]:
    """A run of an approved sync, as a job; its id."""
    rec = of(sid)
    if rec is None:
        raise LinkError("not_found", "That folder is not kept in step here.")
    if rec.get("state") != "active":
        raise LinkError("sync_preview", "Run the dry run and start it before it runs.")
    return {"job_id": _start(rec, actor)}


def _start(rec: dict[str, Any], actor: str = "") -> str:
    from backend.services.jobs import job_manager

    sid = str(rec["share"])
    with _lock:
        if sid in _running:
            raise LinkError("sync_busy", "It is being kept in step right now.")
        _running.add(sid)
    fed_folders_in.resume(sync_id(sid))
    job = job_manager.register(
        "cloud_sync",
        f"Keep {rec.get('name')} in step with {rec.get('box')}",
        owner=actor or None,
        cancel=lambda: fed_folders_in.halt(sync_id(sid)),
        title_id="jobs.t.fedsync",
        title_params={"folder": rec.get("name"), "box": rec.get("box")},
    )
    _spawn(_job, f"fed-sync-{sid[:8]}", sid, job.id)
    return job.id


def _job(sid: str, job_id: str, run: Any = None) -> None:
    from backend.services.jobs import job_manager

    try:
        rec = run_once(sid, run)
    except (LinkError, OSError, ValueError, KeyError) as e:
        job_manager.finish(job_id, "error", str(e)[:300])
        return
    finally:
        with _lock:
            _running.discard(sid)
    if fed_folders_in.halted(sync_id(sid)) and rec.get("last_result") != "ok":
        job_manager.finish(job_id, "cancelled", rec.get("last_result") or None)
    elif rec.get("last_result") == "ok":
        job_manager.finish(job_id)
    else:
        job_manager.finish(job_id, "error", str(rec.get("last_result") or "failed")[:300])


def run_once(sid: str, run: Any = None) -> dict[str, Any]:
    """One real run: why it can't run now, then files changed on both boxes kept twice, then the sync."""
    rec, pair = _ready(sid)
    runner = run or run_bounded
    if fed_folders_in.halted(pair["id"]):  # its job was cancelled before it began
        return _change(sid, last_result="stopped")
    fd = _place(rec)
    try:
        _relay()
        started = time.time()
        held = two_way_sync.blocked(pair)
        if held:
            two_way_sync.record_run(pair, "run", "blocked", started, {"error": held})
            return _change(sid, last_result=held)
        kept, failed = keep_both(rec, pair, runner, held=fd)
        cap = _cap(rec, pair)
        if cap is not None:
            pair["delete_cap"] = cap
        place = pair["backup_here"] = _bin_place(rec)
        summary = {"ok": False, "error": failed} if failed else two_way_sync.execute(pair, False, capped(runner, False))
        _bin_note(rec, place)
        summary["kept_both"] = kept
        if not _still(rec, fd):  # swapped while it ran: stopped, said in the card
            _stop_for(sid, "moved")
            summary.update(ok=False, error=_WHY_TEXT["moved"])
    finally:
        os.close(fd)
    return _after(rec, pair, summary, started)


def _after(rec: dict[str, Any], pair: dict[str, Any], summary: dict[str, Any], started: float) -> dict[str, Any]:
    sid = str(rec["share"])
    now = of(sid)
    if now is None:  # no longer kept in step: the run ended because it was told to
        return {**rec, "last_result": "stopped"}
    fields: dict[str, Any] = {"last_run": time.time(), "last_summary": summary}
    status = "ok"
    if summary.get("ok"):
        fields.update(baseline=True, last_result="ok")
        two_way_sync.finished(pair)
    elif summary.get("too_many_deletes") or "max-delete" in str(summary.get("error") or "").lower():
        status = "too_many_deletes"
        fields.update(
            state="previewed",
            last_result=f"Stopped: more than {rec.get('max_delete')}% of the files would be deleted. Check the dry run.",
        )
        two_way_sync.stopped(pair, fields["last_result"])
    elif pair["direction"] == "two-way" and "--resync" in str(summary.get("error") or ""):
        status = "error"
        fields.update(
            baseline=False, state="new", last_result="The sync lost track of the last run; run the dry run again."
        )
        two_way_sync.stopped(pair, fields["last_result"])
    else:
        status = "error"
        fields["last_result"] = str(summary.get("error") or "failed")[:300]
    if now.get("stopped"):
        fields.pop("state", None)  # stopped while it ran: it stays stopped, with its reason
    two_way_sync.record_run(pair, "run", status, started, summary)
    logger.info("[Federation] Keeping %s in step: %s", rec.get("name"), fields["last_result"])
    return _change(sid, **fields)


def tick(now: float | None = None) -> list[str]:
    """Once a minute while Friends' Kiboto is on (scheduler): each sync that is due runs, as a job."""
    if not peer_link.friends_enabled():
        return []
    now = time.time() if now is None else now
    started = []
    for rec in _read():
        if rec.get("state") != "active" or why_not(rec) or str(rec["share"]) in _running:
            continue
        if now - float(rec.get("last_run") or 0) < int(rec.get("every_hours") or 6) * 3600:
            continue
        try:
            _start(rec)
        except LinkError:
            continue
        started.append(str(rec["share"]))
    return started


# --- what the card shows -------------------------------------------------------------------------------------------------
def _counts(summary: Any) -> dict[str, Any] | None:
    if not isinstance(summary, dict):
        return None
    keep = (
        "ok",
        "to_local",
        "to_remote",
        "delete_local",
        "delete_remote",
        "conflicts",
        "too_many_deletes",
        "first_run",
        "at",
    )
    out = {k: summary.get(k) for k in keep}
    out["error"] = _TEXT.sub("", str(summary.get("error") or ""))[:300]
    out["kept_both"] = [k for k in summary.get("kept_both") or [] if isinstance(k, dict)][:20]
    return out


def shown_one(rec: dict[str, Any]) -> dict[str, Any]:
    keep = ("share", "peer", "box", "name", "target", "sub", "direction", "every_hours", "max_delete", "limit_mb_s")
    out = {k: rec.get(k) for k in keep}
    out.update(
        state=rec.get("state"),
        stopped=rec.get("stopped") or "",
        stopped_at=rec.get("stopped_at"),
        waits=why_not(rec) if not rec.get("stopped") else "",
        running=str(rec.get("share")) in _running,
        last_run=rec.get("last_run"),
        last_result=_TEXT.sub("", str(rec.get("last_result") or ""))[:300],
        last=_counts(rec.get("last_summary")),
        preview=_counts(rec.get("preview")),
    )
    folder = fed_folders_in.by_share(str(rec.get("share") or "")) or {}
    out["can_two_way"] = rec.get("direction") == "pull" and folder.get("level") == "write"
    return out


def shown() -> list[dict[str, Any]]:
    return [shown_one(r) for r in _read()]
