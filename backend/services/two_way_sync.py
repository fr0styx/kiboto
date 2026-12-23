"""Cloud folder sync between a NAS folder and a cloud folder, with a dry run first (FEAT-06).

Supports three honest sync directions:
- ``two-way`` (rclone bisync): keeps both sides the same; a file changed on both sides since
  the last run is handled per the pair's conflict policy (default ``keep_both``, producing
  ``name.path1`` for this NAS and ``name.path2`` for the cloud so nothing is lost silently).
- ``push`` (rclone sync local -> remote): mirrors the NAS folder up to the cloud folder.
- ``pull`` (rclone sync remote -> local): mirrors the cloud folder down to the NAS folder.

Nothing runs until someone has seen what it would do: a new or changed pair is first run with
--dry-run and the planned copies, deletions and conflicts are shown; only after that is approved
does it run for real. The first real two-way run (--resync) only copies, never deletes. Every
two-way run stops when more than max_delete percent of the files would be deleted (rclone's
--max-delete), skips while the ransomware guard has frozen writes, and waits when the folder's
disk is asleep.
"""

from __future__ import annotations

import math
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from backend import owned, rclone_bin
from backend.config import DATA_DIR, RCLONE_CONFIG_FILE, logger
from backend.fsutil import atomic_write_json, json_locked, protected_rclone_excludes, read_json, resolve_within
from backend.proc import run_bounded
from backend.services import held_folder, sync_speed

PAIRS_FILE = os.path.join(DATA_DIR, "two_way_sync.json")
WORKDIR = os.path.join(DATA_DIR, "bisync")
PREVIEW_VALID_SECS = 24 * 3600
RUN_TIMEOUT = 6 * 3600
BLOCKED_COOLDOWN_SECS = 15 * 60
HISTORY_MAX = 150
MAX_IGNORE_FILTERS = 50
MAX_IGNORE_LEN = 128

VALID_DIRECTIONS = ("two-way", "push", "pull")
VALID_CONFLICT_POLICIES = ("keep_both", "newer", "keep_nas", "keep_remote")

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_TIME_HHMM = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_RUNNING: set[str] = set()
_LOCK = threading.Lock()
FOLDER_MOVED = "folder_moved"
WAITING_DRIVE = "waiting_drive"
FOLDER_LOCKED = "folder_locked"
WRITES_FROZEN = "writes_frozen"
BLOCKED_CODES = frozenset({WAITING_DRIVE, FOLDER_LOCKED, WRITES_FROZEN})
MOVED_TEXT = (
    "The folder on this Kiboto was moved, replaced or made a link, so this sync stopped. "
    "Put the folder back or choose it again, then preview it again."
)


class FolderMoved(ValueError):
    """The pair's folder here is not the folder it was set up with (HTTP 409): nothing ran."""


class SyncBlocked(ValueError):
    """The pair cannot run right now (sleeping disk, locked encrypted folder, or frozen writes)."""


def _state_file() -> str:
    return os.path.join(os.path.dirname(PAIRS_FILE), "sync_hub_state.json")


def _history_file() -> str:
    return os.path.join(os.path.dirname(PAIRS_FILE), "sync_history.json")


def _pairs() -> dict[str, dict[str, Any]]:
    return (read_json(PAIRS_FILE, {}) or {}).get("pairs") or {}


def _save(pairs: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(PAIRS_FILE, {"pairs": pairs})


def list_pairs() -> list[dict[str, Any]]:
    return [{**p, "running": p["id"] in _RUNNING} for p in _pairs().values()]


def get_pair(pair_id: str) -> dict[str, Any]:
    p = _pairs().get(pair_id)
    if not p:
        raise KeyError("No such sync.")
    return p


def is_paused(pair_id: str) -> bool:
    """Whether Sync Hub has paused this pair (reads system-disk state without import cycle)."""
    raw = read_json(_state_file(), {})
    if not isinstance(raw, dict):
        return False
    paused = raw.get("paused_pairs")
    return bool(isinstance(paused, dict) and paused.get(pair_id))


def normalize_ignore_filters(raw: Any) -> list[str]:
    """Validate and normalize rclone --exclude patterns (max 50 rules, 1..128 chars, no leading '-')."""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError("Ignore filters must be a list of patterns.")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("Each ignore pattern must be a string.")
        if _CTRL_RE.search(item):
            raise ValueError("Ignore patterns must not contain control characters or newlines.")
        pat = item.strip()
        if not pat:
            continue
        if len(pat) > MAX_IGNORE_LEN:
            raise ValueError(f"Ignore pattern is too long (maximum {MAX_IGNORE_LEN} characters).")
        if pat.startswith("-"):
            raise ValueError("Ignore patterns must not start with '-'.")
        if pat not in seen:
            seen.add(pat)
            out.append(pat)
            if len(out) > MAX_IGNORE_FILTERS:
                raise ValueError(f"At most {MAX_IGNORE_FILTERS} ignore patterns are allowed.")
    return out


def validate_bandwidth_policy(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate global bandwidth speed limit & quiet-hours timetable policy."""
    if raw is None:
        return {"limit_mb_s": 0.0, "quiet_enabled": False, "quiet_start": "08:00", "quiet_end": "22:00"}
    if not isinstance(raw, dict):
        raise ValueError("Bandwidth policy must be an object.")
    raw_limit = raw.get("limit_mb_s", 0.0)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, (int, float)):
        raise ValueError("Speed limit must be a number (MB/s).")
    limit = float(raw_limit)
    if not math.isfinite(limit):
        raise ValueError("Speed limit must be a finite number.")
    if limit != 0.0 and not (0.1 <= limit <= 1000.0):
        raise ValueError("Speed limit must be 0 (unlimited) or between 0.1 and 1000 MB/s.")
    limit = 0.0 if limit == 0.0 else round(limit, 2)

    quiet_enabled = bool(raw.get("quiet_enabled", False))
    quiet_start = str(raw.get("quiet_start") or "08:00").strip()
    quiet_end = str(raw.get("quiet_end") or "22:00").strip()
    if not _TIME_HHMM.match(quiet_start) or not _TIME_HHMM.match(quiet_end):
        raise ValueError("Quiet hours must use 24-hour HH:MM format (00:00–23:59).")
    if quiet_enabled and limit > 0.0 and quiet_start == quiet_end:
        raise ValueError("Quiet hours start and end times must be different.")
    return {
        "limit_mb_s": limit,
        "quiet_enabled": quiet_enabled,
        "quiet_start": quiet_start,
        "quiet_end": quiet_end,
    }


def format_bwlimit_spec(policy: dict[str, Any] | None) -> str:
    """Convert a bandwidth policy into an rclone --bwlimit value (`Nk` or `HH:MM,Nk HH:MM,off`)."""
    clean = validate_bandwidth_policy(policy)
    limit = float(clean["limit_mb_s"])
    if limit <= 0.0:
        return ""
    kb = max(1, int(round(limit * 1024)))
    if clean["quiet_enabled"] and clean["quiet_start"] != clean["quiet_end"]:
        return f"{clean['quiet_start']},{kb}k {clean['quiet_end']},off"
    return f"{kb}k"


def current_bwlimit_spec() -> str:
    """Read the persisted global --bwlimit spec without waking storage disks."""
    raw = read_json(_state_file(), {})
    if not isinstance(raw, dict):
        return ""
    bw = raw.get("bandwidth")
    if not isinstance(bw, dict):
        return ""
    try:
        return format_bwlimit_spec(bw)
    except ValueError:
        return ""


def list_history() -> list[dict[str, Any]]:
    """Read bounded sync run history (newest first) from system disk."""
    raw = read_json(_history_file(), {})
    if not isinstance(raw, dict):
        return []
    runs = raw.get("runs")
    if not isinstance(runs, list):
        return []
    return [r for r in runs if isinstance(r, dict)]


@json_locked(lambda *a, **k: _history_file())
def append_history(entry: dict[str, Any]) -> dict[str, Any]:
    """Prepend one run/preview history entry to the bounded ring buffer (max 150, 0o600).

    Repeated identical blocked entries for the same pair are coalesced in place so a sleeping
    disk or locked encrypted folder never floods sync_history.json.
    """
    runs = list_history()
    if (
        entry.get("status") == "blocked"
        and runs
        and runs[0].get("status") == "blocked"
        and runs[0].get("pair_id") == entry.get("pair_id")
        and runs[0].get("kind") == entry.get("kind")
        and runs[0].get("error") == entry.get("error")
    ):
        top = runs[0]
        top["finished_at"] = float(entry["finished_at"])
        top["duration_s"] = round(max(0.0, top["finished_at"] - float(top.get("started_at") or top["finished_at"])), 2)
        atomic_write_json(_history_file(), {"runs": runs})
        return top
    runs.insert(0, entry)
    if len(runs) > HISTORY_MAX:
        runs = runs[:HISTORY_MAX]
    atomic_write_json(_history_file(), {"runs": runs})
    return entry


def _record_history(
    pair: dict[str, Any],
    *,
    kind: str,
    status: str,
    started_at: float,
    finished_at: float,
    summary: dict[str, Any] | None = None,
    error: str = "",
    speed: dict[str, Any] | None = None,
) -> dict[str, Any]:
    s = summary or {}
    files_val = s.get("files")
    raw_files: dict[str, Any] = files_val if isinstance(files_val, dict) else {}
    clean_files = {str(k): [str(x) for x in v[:20]] for k, v in raw_files.items() if isinstance(v, list) and v}
    entry = {
        "id": f"run-{uuid.uuid4().hex[:12]}",
        "pair_id": str(pair.get("id") or ""),
        "pair_name": str(pair.get("name") or pair.get("id") or ""),
        "local_path": str(pair.get("local") or ""),
        "remote_path": str(pair.get("remote") or ""),
        "direction": str(pair.get("direction") or "two-way"),
        "kind": "preview" if kind == "preview" else "run",
        "status": status,
        "started_at": float(started_at),
        "finished_at": float(finished_at),
        "duration_s": round(max(0.0, float(finished_at) - float(started_at)), 2),
        "to_remote": int(s.get("to_remote") or 0),
        "to_local": int(s.get("to_local") or 0),
        "delete_remote": int(s.get("delete_remote") or 0),
        "delete_local": int(s.get("delete_local") or 0),
        "conflicts": int(s.get("conflicts") or 0),
        "bytes_transferred": int(s.get("bytes_transferred") or 0),
        "error": str(error or s.get("error") or "")[:300],
        "files": clean_files,
    }
    if speed:
        entry["speed"] = speed  # how fast it went (later-sync): at most sync_speed.MAX_POINTS samples
    return append_history(entry)


@json_locked(lambda *a, **k: PAIRS_FILE)
def _update(pair_id: str, **fields: Any) -> dict[str, Any]:
    pairs = _pairs()
    if pair_id not in pairs:
        raise KeyError("No such sync.")
    pairs[pair_id].update(fields)
    _save(pairs)
    return pairs[pair_id]


@json_locked(lambda *a, **k: PAIRS_FILE)
def save_pair(
    pair_id: str,
    name: str,
    local: str,
    remote: str,
    every_hours: int = 6,
    max_delete: int = 25,
    check: Callable[[str], str] | None = None,
    new: bool = False,
    *,
    direction: str | None = None,
    conflict_policy: str | None = None,
    ignore_filters: list[str] | None = None,
) -> dict[str, Any]:
    """Adds or changes a pair. New places, direction changes, or two-way ignore-filter changes
    require a fresh dry run and first run. A new pair whose id is taken gets a free one
    (sync-2, sync-3, ...): it never replaces another (NUX-6)."""
    if not _ID.match(pair_id or ""):
        raise ValueError("Use lowercase letters, digits and dashes for the id.")
    if check is None:
        from backend.services.rclone_engine import get_rclone_engine

        check = get_rclone_engine().checked_location
    local_ok, remote_ok = check(local), check(remote)
    if not local_ok.startswith("/"):
        raise ValueError("The first side is a folder on this NAS.")
    if remote_ok.startswith("/"):
        raise ValueError("The second side is a cloud folder (remote:path).")

    pairs = _pairs()
    if new:
        base, n = pair_id[:36], 2
        while pair_id in pairs:
            pair_id, n = f"{base}-{n}", n + 1
    old = pairs.get(pair_id, {})

    old_dir = str(old.get("direction") or "two-way")
    if old_dir not in VALID_DIRECTIONS:
        old_dir = "two-way"
    dir_ok = old_dir if direction is None else str(direction).strip()
    if dir_ok not in VALID_DIRECTIONS:
        raise ValueError("Sync direction must be two-way, push, or pull.")

    old_policy = str(old.get("conflict_policy") or "keep_both")
    if old_policy not in VALID_CONFLICT_POLICIES:
        old_policy = "keep_both"
    policy_ok = old_policy if conflict_policy is None else str(conflict_policy).strip()
    if policy_ok not in VALID_CONFLICT_POLICIES:
        raise ValueError("Conflict policy must be keep_both, newer, keep_nas, or keep_remote.")

    old_filters = list(old.get("ignore_filters") or [])
    filters_ok = old_filters if ignore_filters is None else normalize_ignore_filters(ignore_filters)

    filters_changed_two_way = dir_ok == "two-way" and old_filters != filters_ok
    same = (
        old.get("local") == local_ok
        and old.get("remote") == remote_ok
        and old_dir == dir_ok
        and not filters_changed_two_way
    )
    pairs[pair_id] = {
        "id": pair_id,
        "name": name or pair_id,
        "local": local_ok,
        "remote": remote_ok,
        "direction": dir_ok,
        "conflict_policy": policy_ok,
        "ignore_filters": filters_ok,
        "every_hours": max(1, min(int(every_hours or 6), 168)),
        "max_delete": max(1, min(int(max_delete or 25), 100)),
        "state": old.get("state", "new") if same else "new",
        "baseline": bool(old.get("baseline")) and same,
        "preview": old.get("preview") if same else None,
        "last_summary": old.get("last_summary") if same else None,
        "last_run": old.get("last_run") if same else None,
        "last_result": old.get("last_result", "") if same else "",
        "last_result_code": old.get("last_result_code", "") if same else "",
        "created_at": old.get("created_at") or time.time(),
    }
    _save(pairs)
    return pairs[pair_id]


@json_locked(lambda *a, **k: PAIRS_FILE)
def delete_pair(pair_id: str) -> bool:
    pairs = _pairs()
    found = pairs.pop(pair_id, None) is not None
    if found:
        _save(pairs)
    return found


CONFLICT_FLAGS_SINCE = (1, 66, 0)  # the rclone that has --conflict-resolve, --conflict-loser and --conflict-suffix


def _exclude_flags(pair: dict[str, Any]) -> list[str]:
    from backend import encrypted_places

    flags = list(protected_rclone_excludes(str(pair.get("local") or ""), encrypted_places.roots()))
    for pat in normalize_ignore_filters(pair.get("ignore_filters") or []):
        flags.append(f"--exclude={pat}")
    return flags


def _friend_flags(pair: dict[str, Any]) -> list[str]:
    """A friend's folder kept in step here (ADR 0028 F7): its folder server keeps the times rclone sends
    (X-OC-Mtime, the "rclone" WebDAV vendor), so a change there is seen by its time as well as its size;
    each request names the sync, so the relay can end it at once when the share stops. Its first run
    takes a file of the same name and size on both boxes as the same file (the boxes' times differ for
    copies made apart); a file of the same name and another size was kept twice before it."""
    if not isinstance(pair.get("friend"), dict):
        return []
    flags = ["--webdav-vendor=rclone", f"--header=X-Kiboto-Sync: {pair['id']}"]
    if str(pair.get("direction") or "two-way") == "two-way" and not pair.get("baseline"):
        flags.append("--size-only")
    return flags


def pair_flags(pair: dict[str, Any], filters: bool = True) -> list[str]:
    """The filters and, for a friend's folder, its own flags: for every rclone run of a pair. Without the
    filters for a copy of one named file (rclone refuses filters there). A friend's folder never carries
    a Recycle Bin across (one kept in step at a shared folder's top holds that folder's bin)."""
    if not filters:
        return _friend_flags(pair)
    from backend.services.recycle_bin import BIN

    friend = ["--exclude", f"/{BIN}/**"] if isinstance(pair.get("friend"), dict) else []
    return _exclude_flags(pair) + friend + _friend_flags(pair)


def _backup_flag(pair: dict[str, Any], flag: str) -> list[str]:
    """What a run deletes or replaces here kept in this folder's Recycle Bin (a friend's folder, F7)."""
    place = str(pair.get("backup_here") or "")
    return [f"{flag}={place}"] if place else []


def _lower_rate(value: str, kb: int) -> str:
    if value == "off":
        return f"{kb}k"
    try:
        return f"{min(int(value.rstrip('k')), kb)}k"
    except ValueError:
        return f"{kb}k"


def bwlimit_for(pair: dict[str, Any]) -> str:
    """The --bwlimit of a pair: Sync Hub's limit, and the pair's own where it has one (the lower wins)."""
    spec = current_bwlimit_spec()
    try:
        own = float(pair.get("limit_mb_s") or 0)
    except (TypeError, ValueError):
        own = 0.0
    if not math.isfinite(own) or own <= 0:
        return spec
    kb = max(1, int(round(min(own, 1000.0) * 1024)))
    if not spec:
        return f"{kb}k"
    out = []
    for part in spec.split(" "):
        at, sep, value = part.rpartition(",")
        out.append(f"{at}{sep}{_lower_rate(value, kb)}")
    return " ".join(out)


def command(pair: dict[str, Any], dry_run: bool) -> list[str]:
    direction = str(pair.get("direction") or "two-way")
    if direction not in VALID_DIRECTIONS:
        direction = "two-way"
    conflict_policy = str(pair.get("conflict_policy") or "keep_both")
    if conflict_policy not in VALID_CONFLICT_POLICIES:
        conflict_policy = "keep_both"

    binary = rclone_bin.path()
    if direction == "two-way":
        cmd = [
            binary,
            "bisync",
            pair["local"],
            pair["remote"],
            "--config",
            RCLONE_CONFIG_FILE,
            "--workdir",
            WORKDIR,
            "--max-delete",
            str(pair.get("max_delete") or 25),
            "-v",
        ]
        ver = rclone_bin.version(binary) or (0, 0, 0)
        if conflict_policy != "keep_both" and ver < CONFLICT_FLAGS_SINCE:
            raise ValueError("Conflict resolution policies other than keep_both require rclone 1.66 or newer.")
        if ver >= CONFLICT_FLAGS_SINCE:
            if conflict_policy == "keep_both":
                # Keep both copies as name.path1 (NAS) and name.path2 (cloud).
                cmd += ["--conflict-resolve", "none", "--conflict-loser", "pathname", "--conflict-suffix", "path"]
            elif conflict_policy == "newer":
                cmd += ["--conflict-resolve", "newer", "--conflict-loser", "delete"]
            elif conflict_policy == "keep_nas":
                cmd += ["--conflict-resolve", "path1", "--conflict-loser", "delete"]
            elif conflict_policy == "keep_remote":
                cmd += ["--conflict-resolve", "path2", "--conflict-loser", "delete"]
        if not pair.get("baseline"):
            cmd.append("--resync")  # the first run: _newer_wins has made both sides equal before it
        cmd += _backup_flag(pair, "--backup-dir1")
    elif direction == "push":
        cmd = [binary, "sync", pair["local"], pair["remote"], "--config", RCLONE_CONFIG_FILE, "-v"]
    else:
        cmd = [binary, "sync", pair["remote"], pair["local"], "--config", RCLONE_CONFIG_FILE, "-v"]
        cmd += _backup_flag(pair, "--backup-dir")

    cmd += pair_flags(pair)
    cap = pair.get("delete_cap")
    if direction != "two-way" and isinstance(cap, int) and not isinstance(cap, bool) and cap >= 0:
        cmd.append(f"--max-delete={cap}")  # a one-way run of a friend's folder: at most this many deletes
    if not dry_run:
        bw = bwlimit_for(pair)
        if bw:
            cmd.append(f"--bwlimit={bw}")
    if dry_run:
        cmd.append("--dry-run")
    return cmd


_COUNT = {
    "to_remote": re.compile(r"Queue copy to Path2\s+-\s+(.+)$"),
    "to_local": re.compile(r"Queue copy to Path1\s+-\s+(.+)$"),
    "delete_remote": re.compile(r"-\s+Path2\s+Queue delete\s+-\s+(.+)$"),
    "delete_local": re.compile(r"-\s+Path1\s+Queue delete\s+-\s+(.+)$"),
    "conflicts": re.compile(r"New or changed in both paths\s+-\s+(.+)$"),
}
# rclone 1.60 said "Skipped copy" or "Skipped update modification time"; 1.66 and later (Kiboto's own
# rclone, SFTP-1) say "Skipped copy (or update modification time)"
_SKIPPED = re.compile(
    r"NOTICE:\s*(.+?): Skipped (?:copy|update modification time|copy \(or update modification time\)) as --dry-run is set"
)
_SKIPPED_DELETE = re.compile(r"NOTICE:\s*(.+?): Skipped delete as --dry-run is set")
_SYNC_COPIED = re.compile(
    r"INFO\s*:\s*(.+?): (?:Copied \(new\)|Copied \(replaced existing\)|Updated modification time)"
)
_SYNC_DELETED = re.compile(r"INFO\s*:\s*(.+?): Deleted\s*$")
# a --resync from 1.66 on: "- Path2  Resync is copying files to  - Path1", then the same from Path1
_RESYNC_PHASE = re.compile(r"-\s+Path([12])\s+Resync is copying files to\s+-\s+Path[12]")
_TRANSFERRED_BYTES = re.compile(
    r"Transferred:\s+([0-9]+(?:\.[0-9]+)?)\s*(Bytes|B|KiB|MiB|GiB|TiB|PiB|kB|KB|MB|GB|TB|K|M|G|T)\b"
)
_UNIT_MULT = {
    "B": 1,
    "Bytes": 1,
    "KiB": 1024,
    "MiB": 1024**2,
    "GiB": 1024**3,
    "TiB": 1024**4,
    "PiB": 1024**5,
    "kB": 1000,
    "KB": 1000,
    "MB": 1000**2,
    "GB": 1000**3,
    "TB": 1000**4,
    "K": 1024,
    "M": 1024**2,
    "G": 1024**3,
    "T": 1024**4,
}

# rclone 1.76 colours parts of its log lines ("- \x1b[34mPath2\x1b[0m  Resync is copying files to ...")
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


def _parse_transferred_bytes(line: str) -> int | None:
    m = _TRANSFERRED_BYTES.search(line)
    if not m:
        return None
    val = float(m.group(1))
    mult = _UNIT_MULT.get(m.group(2), 1)
    return max(0, int(round(val * mult)))


def parse(text: str, direction: str = "two-way") -> dict[str, Any]:
    """Counts, transferred bytes, and sample files from bisync or one-way sync -v output."""
    out: dict[str, Any] = {k: [] for k in _COUNT}
    phase = None
    bytes_transferred = 0
    one_way = direction in ("push", "pull")
    copy_bucket = "to_remote" if direction == "push" else "to_local"
    del_bucket = "delete_remote" if direction == "push" else "delete_local"

    for raw in (text or "").splitlines():
        line = _COLOUR.sub("", raw).strip()
        tb = _parse_transferred_bytes(line)
        if tb is not None:
            bytes_transferred = tb
        if one_way:
            m = _SKIPPED.search(line) or _SYNC_COPIED.search(line)
            if m:
                out[copy_bucket].append(m.group(1).strip())
                continue
            m = _SKIPPED_DELETE.search(line) or _SYNC_DELETED.search(line)
            if m:
                out[del_bucket].append(m.group(1).strip())
                continue
            continue

        resync = _RESYNC_PHASE.search(line)
        if "Copying unique Path2 files to Path1" in line or resync and resync.group(1) == "2":
            phase = "to_local"
        elif "Resynching Path1 to Path2" in line or resync and resync.group(1) == "1":
            phase = "to_remote"
        m = _SKIPPED.search(line)
        if m and phase:
            out[phase].append(m.group(1).strip())
            continue
        for key, rx in _COUNT.items():
            m = rx.search(line)
            if m:
                out[key].append(m.group(1).strip().removeprefix("{path1/}").removeprefix("{path2/}"))
                break
    summary: dict[str, Any] = {k: len(v) for k, v in out.items()}
    summary["files"] = {k: v[:20] for k, v in out.items() if v}
    if out["conflicts"]:
        summary["_all_conflicts"] = list(out["conflicts"])
    summary["bytes_transferred"] = bytes_transferred
    summary["too_many_deletes"] = "too many deletes" in (text or "").lower() or "safety abort" in (text or "").lower()
    return summary


def conflicts_in(text: str) -> list[str]:
    """Every file a bisync run (or dry run) says changed on both sides, by its path in the pair."""
    out = []
    for raw in (text or "").splitlines():
        m = _COUNT["conflicts"].search(_COLOUR.sub("", raw).strip())
        if m:
            out.append(m.group(1).strip().removeprefix("{path1/}").removeprefix("{path2/}"))
    return out


def _blocked(pair: dict[str, Any]) -> str | None:
    from backend.services.encrypted_share_state import locked_place

    if locked_place(str(pair.get("local") or "")):  # its empty place is not "every file deleted"
        return "The folder is an encrypted folder and is locked; the sync waits until it is unlocked"
    from backend.services import folder_zfs_state

    if folder_zfs_state.locked(str(pair.get("local") or "")):  # on ZFS: its dataset is not mounted
        return "The folder is an encrypted folder and is locked; the sync waits until it is unlocked"
    try:
        from backend.services.ransomware_guard import writes_frozen

        if writes_frozen():
            return "Writes are frozen by the ransomware guard"
    except ImportError:
        logger.debug("two_way_sync: no ransomware guard", exc_info=True)
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        if is_backing_disk_in_standby(pair["local"]):
            return "The folder's disk is asleep; the sync waits until it wakes"
    except (ImportError, OSError, ValueError):
        logger.debug("two_way_sync: standby check failed", exc_info=True)
    return None


def _blocked_code(why: str) -> str:
    low = (why or "").lower()
    if "encrypted folder" in low or "locked" in low:
        return FOLDER_LOCKED
    if "ransomware" in low or "frozen" in low:
        return WRITES_FROZEN
    return WAITING_DRIVE


def _blocked_info(pair: dict[str, Any]) -> tuple[str, str] | None:
    why = _blocked(pair)
    return (_blocked_code(why), why) if why else None


def _newer_wins(pair: dict[str, Any], run: Callable, extra_flags: list[str] | None = None) -> str | None:
    """Before a first two-way run (or one after bisync lost track): each side's newer files are
    copied to the other, nothing is deleted. bisync --resync then finds them equal, so it can't
    overwrite edits made in the cloud with this NAS's older copy, which it would otherwise do
    (NREL-12). Returns why it failed, or None."""
    excludes = pair_flags(pair)
    bw = bwlimit_for(pair)
    extra = [*excludes, *([f"--bwlimit={bw}"] if bw else []), *(extra_flags or [])]
    for src, dst in ((pair["local"], pair["remote"]), (pair["remote"], pair["local"])):
        cmd = [rclone_bin.path(), "copy", src, dst, "--update", "--config", RCLONE_CONFIG_FILE, "-v", *extra]
        cmd += _backup_flag(pair, "--backup-dir") if dst == pair["local"] else []
        res = run(cmd, timeout=RUN_TIMEOUT, capture_output=True, text=True, **_as_the_folder(pair))
        if res.returncode != 0:
            text = (res.stdout or "") + (res.stderr or "")
            tail = [line for line in text.splitlines() if "ERROR" in line]
            return (tail[-1] if tail else f"rclone copy exited with {res.returncode}")[-300:]
    return None


def _as_the_folder(pair: dict[str, Any]) -> dict[str, Any]:
    """How rclone is started for a pair: with the local folder's group and its right to write, so
    what the sync brings here can be changed by the folder's people over the network share. rclone
    makes its files as root (see backend/owned.py)."""
    return dict(owned.for_helper(pair["local"], ours=False))


def _to_the_folders_people(pair: dict[str, Any]) -> None:
    """On Kiboto OS rclone runs as Kiboto's own user and only the umask can be chosen, so what the
    sync brought kept that user's own group: the folder's people could only read it. After each run
    the root service hands what Kiboto made in the local folder to that folder, as uploads are."""
    from backend import runtime

    if runtime.without_root():
        from backend.fsutil import prune_protected

        owned.give_back(pair["local"], prune_protected)


def run_rclone_probe(args: list[str], timeout: int = 12, run: Callable | None = None) -> Any:
    """Run a bounded read-only rclone probe (used by Sync Hub remote verification)."""
    runner = run or run_bounded
    cmd = [rclone_bin.path(), *args]
    return runner(cmd, timeout=timeout, capture_output=True, text=True)


def _has_symlink_component(root: str, candidate: str) -> bool:
    root_norm = os.path.normpath(root)
    cand_norm = os.path.normpath(candidate)
    if os.path.islink(cand_norm):
        return True
    try:
        rel = os.path.relpath(cand_norm, root_norm)
    except ValueError:
        return True
    if rel.startswith(".."):
        return True
    cur = root_norm
    for part in rel.split(os.sep):
        if not part or part == ".":
            continue
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return True
    return False


_CONFLICT_RECORDER: Callable[..., Any] | None = None


def register_conflict_recorder(fn: Callable[..., Any]) -> None:
    """Register Sync Hub's conflict recorder callback without creating an upward import cycle."""
    global _CONFLICT_RECORDER
    _CONFLICT_RECORDER = fn


def _conflicts_file() -> str:
    return os.path.join(os.path.dirname(PAIRS_FILE), "sync_conflicts.json")


@json_locked(lambda *a, **k: _conflicts_file())
def _record_conflict_direct(
    pair_id: str,
    pair_name: str,
    nas_path: str,
    other_path: str,
    *,
    source: str = "cloud",
    source_label: str = "Cloud",
    nas_size: int = 0,
    nas_mtime: float = 0.0,
    other_size: int = 0,
    other_mtime: float = 0.0,
) -> dict[str, Any]:
    raw = read_json(_conflicts_file(), {})
    raw_items = raw.get("conflicts") if isinstance(raw, dict) else None
    items: list[Any] = raw_items if isinstance(raw_items, list) else []
    conflicts_list = [c for c in items if isinstance(c, dict)]
    for existing in conflicts_list:
        if str(existing.get("status") or "pending") != "pending":
            continue
        e_nas = str((existing.get("nas_version") or {}).get("path") or existing.get("path") or "")
        e_other = str((existing.get("other_version") or {}).get("path") or "")
        if str(existing.get("pair_id") or "") == pair_id and e_nas == nas_path and e_other == other_path:
            existing["nas_version"] = {"path": nas_path, "size": nas_size, "mtime": nas_mtime, "label": "NAS"}
            existing["other_version"] = {
                "path": other_path,
                "size": other_size,
                "mtime": other_mtime,
                "label": source_label,
            }
            existing["detected_at"] = time.time()
            atomic_write_json(_conflicts_file(), {"conflicts": conflicts_list})
            return existing
    entry = {
        "id": f"conf-{uuid.uuid4().hex[:12]}",
        "pair_id": pair_id,
        "pair_name": pair_name or pair_id,
        "path": nas_path,
        "filename": os.path.basename(nas_path) or "conflict",
        "source": source,
        "source_label": source_label,
        "nas_version": {"path": nas_path, "size": nas_size, "mtime": nas_mtime, "label": "NAS"},
        "other_version": {"path": other_path, "size": other_size, "mtime": other_mtime, "label": source_label},
        "detected_at": time.time(),
        "status": "pending",
    }
    conflicts_list.append(entry)
    atomic_write_json(_conflicts_file(), {"conflicts": conflicts_list})
    return entry


def _ingest_conflicts(pair: dict[str, Any], conflicts: list[str]) -> int:
    """Record bisync .path1/.path2 (or ..path1/..path2) conflict siblings into Sync Hub."""
    local_root = str(pair.get("local") or "")
    if not local_root or not conflicts:
        return 0
    recorder = _CONFLICT_RECORDER
    recorded = 0
    for rel in conflicts:
        rel_clean = str(rel or "").strip().lstrip("/")
        if not rel_clean or "\x00" in rel_clean or ".." in rel_clean.replace("\\", "/").split("/"):
            continue
        base = os.path.join(local_root, rel_clean)
        stem, ext = os.path.splitext(base)
        candidates = [
            (f"{base}.path1", f"{base}.path2"),
            (f"{base}..path1", f"{base}..path2"),
        ]
        if ext:
            candidates.append((f"{stem}.path1{ext}", f"{stem}.path2{ext}"))

        for nas_cand, other_cand in candidates:
            if _has_symlink_component(local_root, nas_cand) or _has_symlink_component(local_root, other_cand):
                continue
            nas_real = resolve_within(nas_cand, [local_root])
            other_real = resolve_within(other_cand, [local_root])
            if not nas_real or not other_real:
                continue
            if not os.path.isfile(nas_real) or not os.path.isfile(other_real):
                continue
            try:
                nas_st = os.stat(nas_real)
                other_st = os.stat(other_real)
                if recorder is not None:
                    recorder(
                        pair,
                        nas_real,
                        other_real,
                        nas_size=int(nas_st.st_size),
                        nas_mtime=float(nas_st.st_mtime),
                        other_size=int(other_st.st_size),
                        other_mtime=float(other_st.st_mtime),
                    )
                else:
                    _record_conflict_direct(
                        str(pair.get("id") or ""),
                        str(pair.get("name") or pair.get("id") or ""),
                        nas_real,
                        other_real,
                        source="cloud",
                        source_label="Cloud",
                        nas_size=int(nas_st.st_size),
                        nas_mtime=float(nas_st.st_mtime),
                        other_size=int(other_st.st_size),
                        other_mtime=float(other_st.st_mtime),
                    )
                recorded += 1
            except (OSError, ValueError):
                logger.debug("two_way_sync: failed to ingest conflict for %s", rel_clean, exc_info=True)
            break
    return recorded


def _run(
    pair: dict[str, Any], dry_run: bool, run: Callable | None = None, held: int | None = None, speed: bool = False
) -> dict[str, Any]:
    """One rclone run of the pair. `held`: its folder here held open (_hold); a run that finds the
    folder swapped for another meanwhile hands nothing over afterwards and says so ("moved").
    `speed`: rclone's log with its stats goes to a file of its own while it runs, so Sync can show how
    fast it goes (sync_speed); the summary gets the run's "speed"."""
    if speed and not dry_run:
        log = sync_speed.start(str(pair["id"]), os.path.dirname(PAIRS_FILE))
        try:
            summary = _run_rclone(pair, dry_run, run, held, sync_speed.rclone_flags(log))
        finally:
            logged, measured = sync_speed.finish(str(pair["id"]))
        printed = str(summary.pop("_text", ""))
        code = int(summary.pop("_code", 0))
        if logged:
            summary = _with_log(summary, printed, code, logged, pair)
        summary["speed"] = measured
        return summary
    return _run_rclone(pair, dry_run, run, held, [])


def _with_log(summary: dict[str, Any], printed: str, code: int, logged: str, pair: dict[str, Any]) -> dict[str, Any]:
    """The run's summary read again with rclone's log, which went to its file and not to its output."""
    direction = str(pair.get("direction") or "two-way")
    if direction not in VALID_DIRECTIONS:
        direction = "two-way"
    text = f"{printed}\n{logged}" if printed else logged
    again = parse(text, direction=direction)
    again["ok"] = summary["ok"]
    for key in ("moved", "error"):
        if key in summary:
            again[key] = summary[key]
    if not summary["ok"] and not summary.get("moved"):
        again["error"] = _error_line(code, direction, text)
    return again


def _error_line(code: int, direction: str, text: str) -> str:
    subcmd = "bisync" if direction == "two-way" else "sync"
    tail = [
        line
        for line in text.splitlines()
        if "ERROR" in line or "Bisync critical error" in line or "aborted" in line.lower()
    ]
    return (tail[-1] if tail else f"rclone {subcmd} exited with {code}")[-300:]


def _run_rclone(
    pair: dict[str, Any], dry_run: bool, run: Callable | None, held: int | None, extra: list[str]
) -> dict[str, Any]:
    runner = run or run_bounded
    direction = str(pair.get("direction") or "two-way")
    if direction not in VALID_DIRECTIONS:
        direction = "two-way"
    if direction == "two-way":
        os.makedirs(WORKDIR, exist_ok=True)
        os.chmod(WORKDIR, 0o700)  # rclone's own notes on the pair: nobody else's, whatever its umask
        if not dry_run and not pair.get("baseline"):
            failed = _newer_wins(pair, runner, extra)
            if failed:
                return {**parse("", direction=direction), "ok": False, "error": failed}
    how = {} if dry_run else _as_the_folder(pair)
    res = runner(
        command(pair, dry_run) + extra,
        timeout=RUN_TIMEOUT if not dry_run else 1800,
        capture_output=True,
        text=True,
        **how,
    )
    moved = held is not None and not held_folder.still(held, str(pair["local"]))
    if not dry_run and not moved:
        _to_the_folders_people(pair)
    text = (res.stdout or "") + (res.stderr or "")
    summary = parse(text, direction=direction)
    summary["ok"] = res.returncode == 0
    if moved:
        summary.update(ok=False, moved=True, error=MOVED_TEXT)
        return summary
    if res.returncode != 0:
        summary["error"] = _error_line(res.returncode, direction, text)
    if extra:  # read again with rclone's log (_with_log); kept off the pair's record
        summary["_text"] = text
        summary["_code"] = res.returncode
    return summary


# --- for a pair kept outside this file (a friend's folder, fed_folders_sync) ---------------------------------
def blocked(pair: dict[str, Any]) -> str | None:
    """Why a pair may not run now (a locked folder, writes held, a sleeping disk), or None."""
    return _blocked(pair)


def blocked_info(pair: dict[str, Any]) -> tuple[str, str] | None:
    """Returns (code, message) when a pair cannot run right now, or None."""
    return _blocked_info(pair)


def record_blocked(pair: dict[str, Any], code: str, why: str, *, kind: str = "run") -> dict[str, Any]:
    """Record a coalesced blocked run/preview without waking disks or resetting pair state."""
    now = time.time()
    _record_history(
        pair,
        kind=kind,
        status="blocked",
        started_at=now,
        finished_at=now,
        error=why,
    )
    return _update(str(pair["id"]), last_result=why, last_result_code=code, last_blocked_at=now)


def execute(pair: dict[str, Any], dry_run: bool, run: Callable | None = None) -> dict[str, Any]:
    """One run (or dry run) of a pair as given; its summary. The caller keeps the pair's record."""
    return _run(pair, dry_run, run)


def record_run(pair: dict[str, Any], kind: str, status: str, started_at: float, summary: dict[str, Any]) -> None:
    """A run or dry run of a pair in Sync Hub's history."""
    _record_history(
        pair,
        kind=kind,
        status=status,
        started_at=started_at,
        finished_at=time.time(),
        summary=summary,
        error=str(summary.get("error") or ""),
    )


def as_the_folder(pair: dict[str, Any]) -> dict[str, Any]:
    """How rclone is started when it writes into the pair's folder (its group and umask)."""
    return _as_the_folder(pair)


def stopped(pair: dict[str, Any], message: str) -> None:
    """Tells the administrators a pair stopped (a mass delete held back, a lost listing)."""
    _notify(pair, message)


def finished(pair: dict[str, Any]) -> None:
    """A finished run in the event log."""
    _log_finished(pair)


def preview(pair_id: str, run: Callable | None = None) -> dict[str, Any]:
    """The dry run: what the next real run would copy, delete and keep twice."""
    pair = get_pair(pair_id)
    started_at = time.time()
    blocked_hit = _blocked_info(pair)
    if blocked_hit:
        code, why = blocked_hit
        record_blocked(pair, code, why, kind="preview")
        raise SyncBlocked(why)
    fd = _hold(pair, "preview")
    try:
        summary = {**_run(pair, True, run, held=fd), "at": time.time(), "first_run": not pair.get("baseline")}
    finally:
        os.close(fd)
    summary.pop("_all_conflicts", None)
    if summary.get("moved"):
        _stop_moved(pair, "preview", started_at)
        raise FolderMoved(MOVED_TEXT)
    finished_at = time.time()
    prev_code = str(pair.get("last_result_code") or "")
    again: dict[str, Any] = (
        {"last_result": "", "last_result_code": "", "last_blocked_at": 0}
        if prev_code == FOLDER_MOVED or prev_code in BLOCKED_CODES
        else {"last_blocked_at": 0}
    )
    _update(pair_id, preview=summary, state="previewed" if summary["ok"] else "new", **again)
    status = "ok" if summary["ok"] else ("too_many_deletes" if summary.get("too_many_deletes") else "error")
    _record_history(
        pair,
        kind="preview",
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        summary=summary,
        error=str(summary.get("error") or ""),
    )
    return summary


def approve(pair_id: str) -> dict[str, Any]:
    """Turns a pair on after its dry run was seen; a stale or failed dry run must be redone."""
    pair = get_pair(pair_id)
    p = pair.get("preview") or {}
    if pair.get("state") not in ("previewed", "active") or not p.get("ok"):
        raise ValueError("Run the preview first and check what it would do.")
    if time.time() - float(p.get("at") or 0) > PREVIEW_VALID_SECS:
        raise ValueError("The preview is more than a day old; run it again.")
    return _update(pair_id, state="active")


def run_now(pair_id: str, run: Callable | None = None) -> dict[str, Any]:
    """One real run of an approved pair."""
    pair = get_pair(pair_id)
    if pair.get("last_result_code") == FOLDER_MOVED:
        raise FolderMoved(MOVED_TEXT)
    if pair.get("state") != "active":
        raise ValueError("Preview and approve this sync before it runs.")
    if is_paused(pair_id):
        raise ValueError("This sync is paused; resume it before running.")
    started_at = time.time()
    blocked_hit = _blocked_info(pair)
    if blocked_hit:
        code, why = blocked_hit
        now = time.time()
        _record_history(
            pair,
            kind="run",
            status="blocked",
            started_at=started_at,
            finished_at=now,
            error=why,
        )
        return _update(pair_id, last_result=why, last_result_code=code, last_blocked_at=now)
    fd = _hold(pair, "run")
    try:
        with _LOCK:
            if pair_id in _RUNNING:
                raise ValueError("This sync is already running.")
            _RUNNING.add(pair_id)
        try:
            summary = _run(pair, False, run, held=fd, speed=True)
        finally:
            with _LOCK:
                _RUNNING.discard(pair_id)
    finally:
        os.close(fd)
    speed = summary.pop("speed", None)  # in the run's history, not in the pair's record
    if summary.get("moved"):  # swapped while it ran: stopped, said in Sync Hub
        return _stop_moved(pair, "run", started_at, summary)
    finished_at = time.time()

    direction = str(pair.get("direction") or "two-way")
    conflict_policy = str(pair.get("conflict_policy") or "keep_both")
    all_conflicts = summary.pop("_all_conflicts", None)
    raw_conflicts = (
        all_conflicts if isinstance(all_conflicts, list) else ((summary.get("files") or {}).get("conflicts") or [])
    )
    if raw_conflicts and direction == "two-way" and conflict_policy == "keep_both":
        _ingest_conflicts(pair, list(raw_conflicts))

    fields: dict[str, Any] = {
        "last_run": finished_at,
        "last_summary": summary,
        "last_result_code": "",
        "last_blocked_at": 0,
    }
    hist_status = "ok"
    if summary["ok"]:
        fields.update(baseline=True, last_result="ok")
        _log_finished(pair)
    elif summary["too_many_deletes"]:
        # a sudden mass delete on one side: stop and ask, never pass it on (FEAT-06)
        hist_status = "too_many_deletes"
        fields.update(
            state="previewed",
            last_result=f"Stopped: more than {pair['max_delete']}% of the files would be deleted. Check the preview.",
        )
        _notify(pair, fields["last_result"])
    elif direction == "two-way" and "--resync" in (summary.get("error") or ""):
        # bisync lost its listings (interrupted run): a new preview and first run (copies only)
        hist_status = "error"
        fields.update(baseline=False, state="new", last_result="The sync lost track of the last run; preview it again.")
        _notify(pair, fields["last_result"])
    else:
        hist_status = "error"
        fields.update(last_result=summary.get("error") or "failed")
    _record_history(
        pair,
        kind="run",
        status=hist_status,
        started_at=started_at,
        finished_at=finished_at,
        summary=summary,
        error="" if hist_status == "ok" else str(fields.get("last_result") or ""),
        speed=speed,
    )
    logger.info("[Sync] %s: %s", pair["name"], fields.get("last_result"))
    return _update(pair_id, **fields)


def _hold(pair: dict[str, Any], kind: str) -> int:
    """The pair's folder here held open for a run or dry run (the caller closes it): from its shared
    folder's top down one folder at a time without following a link, at the very path it was set up
    with, still inside a shared folder (held_folder). One moved, replaced or made a link since, or a
    folder above it, stops the pair before rclone starts: FolderMoved."""
    local = str(pair.get("local") or "")
    try:
        fd, where = held_folder.hold_shared(local)
    except held_folder.NotHeld:
        fd, where = -1, ""
    if where and where == local:
        return fd
    if fd >= 0:
        os.close(fd)
    _stop_moved(pair, kind, time.time())
    raise FolderMoved(MOVED_TEXT)


def _stop_moved(
    pair: dict[str, Any], kind: str, started_at: float, summary: dict[str, Any] | None = None
) -> dict[str, Any]:
    """A pair whose folder here moved stops: a new dry run and first run (copies only) after the
    folder is back or chosen again; Sync Hub says why, the administrators are told once."""
    first = pair.get("last_result_code") != FOLDER_MOVED
    try:
        out = _update(
            str(pair["id"]),
            state="new",
            baseline=False,
            preview=None,
            last_result=MOVED_TEXT,
            last_result_code=FOLDER_MOVED,
        )
    except KeyError:  # forgotten meanwhile
        out = {**pair, "last_result": MOVED_TEXT, "last_result_code": FOLDER_MOVED}
    _record_history(
        pair,
        kind=kind,
        status="error",
        started_at=started_at,
        finished_at=time.time(),
        summary=summary,
        error=MOVED_TEXT,
    )
    logger.warning("[Sync] %s stopped: its folder here was moved, replaced or made a link", pair.get("name"))
    if first:
        _notify(pair, MOVED_TEXT)
    return out


def check_folder(pair_id: str) -> None:
    """Before a run is started in the background: FolderMoved (and the pair stopped) when its folder
    here is not the one it was set up with."""
    pair = get_pair(pair_id)
    if pair.get("last_result_code") == FOLDER_MOVED:
        raise FolderMoved(MOVED_TEXT)
    os.close(_hold(pair, "run"))


def _log_finished(pair: dict[str, Any]) -> None:
    """A finished sync as an entry in the event log; nothing is sent. Runs within the hour are
    counted on one entry (SET-13)."""
    try:
        from backend.services.notifications import alert_text, send_notification

        name = str(pair.get("name") or "")
        send_notification(
            f"Sync finished: {name}",
            f"Both sides of “{name}” hold the same files again.",
            level="info",
            event_type="sync",
            text=alert_text("sync_ok", name=name),
            deliver=False,
        )
    except (ImportError, OSError, ValueError, RuntimeError, TypeError):
        logger.debug("two_way_sync: the finished sync was not logged", exc_info=True)


def _notify(pair: dict[str, Any], message: str) -> None:
    try:
        from backend.services.notifications import alert_text, send_notification

        send_notification(
            {
                "type": "backup",
                "title": f"Sync {pair['name']} stopped",
                "message": message,
                "level": "warning",
                "text": alert_text("sync_stopped", name=pair["name"], why=message),
            }
        )
    except (ImportError, OSError, ValueError):
        logger.debug("two_way_sync: notification failed", exc_info=True)


def run_due(now: float | None = None, start: Callable[[str], Any] | None = None) -> list[str]:
    """Starts every active pair whose interval has passed (called once a minute)."""
    now = now or time.time()
    started = []
    for p in _pairs().values():
        if p.get("state") != "active" or p["id"] in _RUNNING or is_paused(p["id"]):
            continue
        blocked_at = float(p.get("last_blocked_at") or 0)
        if blocked_at and now - blocked_at < BLOCKED_COOLDOWN_SECS:
            continue
        if now - float(p.get("last_run") or 0) < p.get("every_hours", 6) * 3600:
            continue
        started.append(p["id"])
        if start:
            start(p["id"])
        else:
            threading.Thread(target=_safe_run, args=(p["id"],), daemon=True, name=f"Sync-{p['id']}").start()
    return started


def _safe_run(pair_id: str) -> None:
    try:
        run_now(pair_id)
    except (KeyError, ValueError, OSError) as e:
        logger.warning("[Sync] %s: %s", pair_id, e)
