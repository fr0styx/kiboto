"""One run of SnapRAID for a media pool (mkt-v): started by the host door as a unit of its own at idle
priority, so it outlives a restart of Kiboto or of the door, and the web process reads how far it is
from the state file this writes.

    python3 snapraid_runner.py <config> <state file> <action> <drive> <force 0|1> <group id>

Only the host door starts it, as root, with arguments it has checked (snapraid_pool_door.run_here).
It needs nothing of Kiboto's but the Python standard library.

Actions:
  sync   `snapraid diff` first. When more than HOLD_FILES files, or more than HOLD_SHARE of the files the
         safety copy holds, would be removed, the sync is HELD and nothing is changed: a mass delete
         (or ransomware) must not reach the safety copy before an administrator has looked. With
         force (an administrator's "Sync anyway"), the sync runs whatever the diff says. SnapRAID's
         own refusal of a drive whose files are all gone is never overridden here.
  diff   only looks: how many files changed since the last sync (the "not protected yet" count).
  scrub  checks a small share of the safety copy against the drives (8 % of blocks, older than 10 days).
  fix    rebuilds one drive (after "Replace a drive"), then checks it.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any

HOLD_FILES = 50  # more removed files than this holds the sync
HOLD_SHARE = 0.05  # ... or more than this share of the files the safety copy holds
SAMPLE = 100  # removed files named in the state, for "Look first"
BEAT_SECS = 10.0
SCRUB_ARGS = ("-p", "8", "-o", "10")
COUNTS = ("equal", "added", "removed", "updated", "moved", "copied", "restored")
ACTIONS = ("sync", "diff", "scrub", "fix")
SNAPRAID = "snapraid"
_COUNT = re.compile(r"^\s*(\d+)\s+(" + "|".join(COUNTS) + r")\s*$")
_PROGRESS = re.compile(r"(\d{1,3})%(?:,| completed,)\s*(\d+) MB")
_ETA = re.compile(r"(\d+):(\d\d) ETA")
_FIXED = re.compile(r"^\s*(\d+)\s+(errors|recovered errors|unrecoverable errors)\s*$")
_EMPTY = re.compile(r"All the files previously present in disk '([^']{1,64})'")


# --- reading what SnapRAID says --------------------------------------------------------------------
def progress(chunk: str) -> dict[str, Any] | None:
    """The last progress figure in a piece of SnapRAID's output ("57%, 1234 MB, 80 MB/s, ... 0:12 ETA",
    or "100% completed, 210 MB accessed in 0:00"): {"percent", "mb", "eta_s"}; None when there is none."""
    found = list(_PROGRESS.finditer(chunk))
    if not found:
        return None
    last = found[-1]
    tail = chunk[last.end() : last.end() + 120].split("\n")[0].split("\r")[0]
    eta = _ETA.search(tail)
    return {
        "percent": float(min(100, int(last.group(1)))),
        "mb": int(last.group(2)),
        "eta_s": int(eta.group(1)) * 3600 + int(eta.group(2)) * 60 if eta else None,
    }


def diff_counts(text: str) -> dict[str, int] | None:
    """The summary of `snapraid diff`: {equal, added, removed, ...}; None when it has none (a failure)."""
    counts: dict[str, int] = {}
    for line in text.splitlines():
        m = _COUNT.match(line)
        if m:
            counts[m.group(2)] = int(m.group(1))
    return counts if set(counts) == set(COUNTS) else None


def removed_files(text: str, limit: int = SAMPLE) -> list[str]:
    """The first files `snapraid diff` says would be removed, as it names them (inside their drive)."""
    out = []
    for line in text.splitlines():
        if line.startswith("remove "):
            out.append(line[len("remove ") :][:512])
            if len(out) >= limit:
                break
    return out


def held(counts: dict[str, int], force: bool = False) -> bool:
    """Whether a sync must wait for an administrator: too many files would be removed from the safety
    copy at once. The files it holds are those the diff found again, changed, moved or gone."""
    if force:
        return False
    removed = int(counts.get("removed", 0))
    total = sum(int(counts.get(k, 0)) for k in ("equal", "removed", "updated", "moved", "copied", "restored"))
    return removed > HOLD_FILES or (total > 0 and removed > HOLD_SHARE * total)


def changed(counts: dict[str, int]) -> int:
    """Files not protected yet: everything the diff found added, removed, changed, moved or copied."""
    return sum(int(counts.get(k, 0)) for k in COUNTS if k != "equal")


def fixed(text: str) -> dict[str, int]:
    """The summary of a fix or check: errors, recovered errors and unrecoverable errors (0 when unsaid)."""
    out = {"errors": 0, "recovered": 0, "unrecoverable": 0}
    names = {"errors": "errors", "recovered errors": "recovered", "unrecoverable errors": "unrecoverable"}
    for line in text.splitlines():
        m = _FIXED.match(line)
        if m:
            out[names[m.group(2)]] = int(m.group(1))
    return out


def why_failed(text: str) -> str:
    """A short code for a run that did not finish well: "empty_drive" when SnapRAID refused because a
    drive's files are all gone (a drive not mounted, or replaced without its files), else "failed"."""
    return "empty_drive" if _EMPTY.search(text) else "failed"


# --- the state file the web process reads ----------------------------------------------------------
def read_state(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(path: str, state: dict[str, Any], gid: int = -1) -> None:
    """Written whole and replaced at once, readable by root and Kiboto's own group (not by others:
    it names files)."""
    tmp = f"{path}.new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o640)
    try:
        if gid >= 0:
            os.fchown(fd, -1, gid)
        os.write(fd, json.dumps(state, sort_keys=True).encode())
    finally:
        os.close(fd)
    os.replace(tmp, path)


class Run:
    """One run: SnapRAID's output read as it comes, the state written as it goes."""

    def __init__(self, conf: str, state_path: str, gid: int, now: Any = time.time):
        self.conf, self.path, self.gid, self.now = conf, state_path, gid, now
        self.state = read_state(state_path)
        self.lock = threading.Lock()

    def save(self, **fields: Any) -> None:
        with self.lock:
            self.state.update(fields, beat_at=self.now())
            write_state(self.path, self.state, self.gid)

    def snapraid(self, *args: str, phase: str) -> tuple[int, str]:
        """SnapRAID with these arguments; its output, the progress in the state every BEAT_SECS."""
        self.save(phase=phase, percent=None)
        proc = subprocess.Popen(  # noqa: S603 - a fixed program, arguments the door checked
            [SNAPRAID, "-c", self.conf, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        said: list[str] = []
        stream = proc.stdout
        if stream is None:  # never: stdout is a pipe
            raise OSError("snapraid's output could not be read")

        def read() -> None:
            for raw in iter(lambda: os.read(stream.fileno(), 65536), b""):
                said.append(raw.decode("utf-8", "replace"))

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        seen = 0
        while reader.is_alive():
            reader.join(BEAT_SECS)
            fresh = "".join(said[seen:])
            seen = len(said)
            step = progress(fresh)
            self.save(**({"percent": step["percent"], "eta_s": step["eta_s"]} if step else {}))
        code = proc.wait()
        return code, "".join(said)


def _sync(run: Run, force: bool) -> dict[str, Any]:
    code, text = run.snapraid("diff", phase="diff")
    counts = diff_counts(text)
    if code not in (0, 2) or counts is None:
        return {"status": "error", "reason": why_failed(text)}
    run.save(last_diff={"at": run.now(), "changed": changed(counts), "counts": counts})
    if held(counts, force):
        return {"status": "held", "reason": "mass_delete", "counts": counts, "removed": removed_files(text)}
    if code == 0:  # nothing changed: the safety copy already matches the drives
        return {"status": "done", "last_sync_ok_at": run.now()}
    code, text = run.snapraid("sync", phase="sync")
    if code != 0:
        return {"status": "error", "reason": why_failed(text)}
    return {"status": "done", "last_sync_ok_at": run.now(), "last_diff": {"at": run.now(), "changed": 0}}


def _diff(run: Run) -> dict[str, Any]:
    code, text = run.snapraid("diff", phase="diff")
    counts = diff_counts(text)
    if code not in (0, 2) or counts is None:
        return {"status": "error", "reason": why_failed(text)}
    out: dict[str, Any] = {
        "status": "done",
        "last_diff": {"at": run.now(), "changed": changed(counts), "counts": counts},
    }
    if code == 0:
        out["last_sync_ok_at"] = run.now()  # nothing to do: everything is in the safety copy
    return out


def _scrub(run: Run) -> dict[str, Any]:
    code, text = run.snapraid("scrub", *SCRUB_ARGS, phase="scrub")
    errors = fixed(text)
    if code != 0:
        return {"status": "error", "reason": why_failed(text), "result": errors}
    return {"status": "done", "last_scrub_at": run.now(), "result": errors}


def _fix(run: Run, disk: str) -> dict[str, Any]:
    code, text = run.snapraid("fix", "-d", disk, phase="fix")
    result = fixed(text)
    if code != 0:
        return {"status": "error", "reason": why_failed(text), "result": result}
    code, text = run.snapraid("check", "-d", disk, phase="check")
    checked = fixed(text)
    if code != 0 or checked["errors"] or result["unrecoverable"]:
        return {"status": "error", "reason": "not_whole", "result": {**result, "check_errors": checked["errors"]}}
    return {"status": "done", "result": result}


def main(argv: list[str]) -> int:
    if len(argv) != 7 or argv[3] not in ACTIONS:
        print("usage: snapraid_runner.py <config> <state> <action> <drive> <force 0|1> <group id>", file=sys.stderr)
        return 2
    conf, state_path, action, disk, force, gid = argv[1], argv[2], argv[3], argv[4], argv[5] == "1", int(argv[6])
    lock = os.open(state_path + ".lock", os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock)
        return 75  # another run of this pool has it
    try:
        return _main(conf, state_path, action, disk, force, gid)
    finally:
        os.close(lock)


def _main(conf: str, state_path: str, action: str, disk: str, force: bool, gid: int) -> int:
    run = Run(conf, state_path, gid)
    for gone in ("counts", "removed", "result", "reason", "eta_s", "finished_at", "said"):
        run.state.pop(gone, None)
    run.save(action=action, disk=disk, status="running", started_at=run.now(), percent=None)
    try:
        if action == "sync":
            end = _sync(run, force)
        elif action == "diff":
            end = _diff(run)
        elif action == "scrub":
            end = _scrub(run)
        else:
            end = _fix(run, disk)
    except OSError as e:
        end = {"status": "error", "reason": "failed", "said": str(e)[:200]}
    run.save(**end, phase="", percent=100.0 if end["status"] == "done" else None, finished_at=run.now())
    return 0 if end["status"] in ("done", "held") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
