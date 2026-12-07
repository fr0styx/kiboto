"""Copies and moves with a cloud end, done by rclone itself (ADR 0021).

When a transfer's source or destination is a cloud folder, the transfer manager hands it here:
rclone `copyto` / `moveto` from the remote's own spec (`name:path`) instead of reading through the
mount, so rclone's retries, checksums where the provider has them and server-side copies inside
one cloud apply. Conflicts follow the File Explorer's answers (skip, replace, keep both, merge),
decided before rclone starts. Progress comes from rclone's own running totals.

Not here: NFS servers (a kernel mount, copied like a local disk), and a copy between two remotes
kept in different settings files (one person's own account and a shared one), which rclone
cannot reach in one run: those go through the mounts as before."""

from __future__ import annotations

import json
import logging
import os
import subprocess
from typing import Any

from backend import owned, rclone_bin
from backend.services import remote_guard

logger = logging.getLogger("Kiboto.CloudCopy")


def _end(path: str) -> tuple[str, str] | None:
    """(rclone location, settings file) of one end; a local path is itself (no settings file)."""
    if remote_guard.is_remote(path):
        return remote_guard.rclone_spec(path)
    return path, ""


def applies(sources: list[str], destination_dir: str) -> bool:
    """Whether rclone does this transfer: some end is a cloud remote, every end is reachable by
    rclone, and the remotes share one settings file."""
    ends = [destination_dir, *sources]
    if not any(remote_guard.rclone_spec(p) for p in ends):
        return False
    found = [_end(p) for p in ends]
    if any(f is None for f in found):
        return False
    confs = {f[1] for f in found if f and f[1]}
    return len(confs) == 1


def _conf(sources: list[str], destination_dir: str) -> str:
    for p in (destination_dir, *sources):
        end = _end(p)
        if end and end[1]:
            return end[1]
    return ""


def _exists(path: str, conf: str, run: Any) -> bool:
    """Whether something is at `path` already (asked of rclone for a remote, of the disk here)."""
    end = _end(path)
    if end is None or not end[1]:
        return os.path.lexists(path)
    res = run(
        [rclone_bin.path(), "lsjson", "--stat", "--config", conf, "--", end[0]],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return res.returncode == 0


def free_name(path: str, conf: str, run: Any) -> str:
    """ "name (1).ext", "name (2).ext", … : the first that is free (Keep both)."""
    parent, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    for n in range(1, 1000):
        candidate = os.path.join(parent, f"{stem} ({n}){ext}")
        if not _exists(candidate, conf, run):
            return candidate
    raise RuntimeError("No free name for a copy")


def plan(src: str, target: str, policy: str, conf: str, run: Any) -> tuple[str, str] | None:
    """(rclone command, where it goes) for one item, or None to skip it."""
    is_dir = _is_dir(src, conf, run)
    if _exists(target, conf, run):
        if policy == "skip":
            return None
        if policy == "keep_both":
            target = free_name(target, conf, run)
    return ("copy" if is_dir else "copyto"), target


def _is_dir(path: str, conf: str, run: Any) -> bool:
    end = _end(path)
    if end is None or not end[1]:
        return os.path.isdir(path) and not os.path.islink(path)
    res = run(
        [rclone_bin.path(), "lsjson", "--stat", "--config", conf, "--", end[0]],
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        return bool(json.loads(res.stdout or "{}").get("IsDir"))
    except (ValueError, AttributeError):
        return False


def _follow(proc: Any, progress: Any, landed_in: str) -> None:
    """rclone's JSON log: running totals into the transfer's progress, files landed here handed
    to the folder's people."""
    done_bytes = done_files = 0
    seen: set[str] = set()
    for raw in iter(proc.stdout.readline, ""):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        progress.checkpoint()
        stats = data.get("stats") if isinstance(data, dict) else None
        if isinstance(stats, dict):
            b, f = int(stats.get("bytes") or 0), int(stats.get("transfers") or 0)
            if b > done_bytes:
                progress.add_bytes(b - done_bytes)
                done_bytes = b
            for _ in range(max(0, f - done_files)):
                progress.file_done()
            done_files = max(done_files, f)
        obj = data.get("object") if isinstance(data, dict) else None
        if landed_in and obj and "copied" in str(data.get("msg", "")).lower():
            owned.below(landed_in, os.path.join(landed_in, str(obj)), seen)


def run_one(verb: str, src: str, target: str, conf: str, progress: Any, popen: Any = subprocess.Popen) -> None:
    """One rclone copy (or move); TransferCancelled stops it."""
    a, b = _end(src), _end(target)
    if a is None or b is None:
        raise RuntimeError("This place can't be reached by the cloud copy")
    if verb in ("copy", "copyto") and getattr(progress, "moving", False):
        verb = "move" if verb == "copy" else "moveto"
    cmd = [
        rclone_bin.path(),
        verb,
        "--config",
        conf,
        "--use-json-log",
        "--stats",
        "1s",
        "--stats-log-level",
        "NOTICE",
        "-v",
    ]
    cmd += ["--retries", "3", *(["--delete-empty-src-dirs"] if verb == "move" else []), "--", a[0], b[0]]
    landed = "" if remote_guard.is_remote(target) else (target if verb in ("copy", "move") else os.path.dirname(target))
    if landed:
        owned.make_dirs(landed if verb in ("copy", "move") else os.path.dirname(target))
    proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    finished = False
    try:
        _follow(proc, progress, landed)
        finished = True
    finally:
        if not finished:  # cancelled (or the log could not be read): rclone stops too
            proc.kill()
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"rclone stopped with code {proc.returncode}")


class _Moving:
    """The progress hooks, saying the items are moved (rclone moveto) rather than copied."""

    moving = True

    def __init__(self, progress: Any) -> None:
        self._p = progress

    def __getattr__(self, name: str) -> Any:
        return getattr(self._p, name)


def transfer(
    sources: list[str],
    destination_dir: str,
    action: str,
    policy: str,
    progress: Any,
    target_names: list[str] | None = None,
    policies: dict[str, str] | None = None,
    run: Any = subprocess.run,
    popen: Any = subprocess.Popen,
) -> dict[str, Any]:
    """execute_transfer's answer for a transfer rclone does. `policies`: an item's own answer by its
    name in the destination, already in execute_transfer's words; `policy` for the others."""
    conf = _conf(sources, destination_dir)
    hooks = _Moving(progress) if action == "move" else progress
    summary: dict[str, Any] = {"transferred": 0, "skipped": 0, "merged_dirs": 0, "errors": []}
    for i, src in enumerate(sources):
        name = (target_names[i] if target_names else "") or os.path.basename(src.rstrip("/"))
        pol = (policies or {}).get(name) or policy
        progress.checkpoint()
        progress.current(src)
        remote_guard.touch(src)
        remote_guard.touch(destination_dir)
        try:
            step = plan(src, os.path.join(destination_dir, name), pol, conf, run)
            if step is None:
                summary["skipped"] += 1
                continue
            run_one(step[0], src, step[1], conf, hooks, popen)
            summary["transferred"] += 1
        except (RuntimeError, OSError, subprocess.SubprocessError) as err:
            logger.warning("[CloudCopy] %s -> %s failed: %s", src, destination_dir, err)
            summary["errors"].append({"path": src, "error": str(err)})
    return {
        "status": "ok" if not summary["errors"] else "partial",
        "action": action,
        "policy": policy,
        **summary,
    }
