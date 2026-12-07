"""Name search inside one cloud folder or server (ADR 0021): asked of rclone, with a time limit.

Walking a cloud through its mount reads every folder over the network, one request each, and a
remote that stops answering would hang the walk. rclone lists the folder tree with the provider's
own listing calls instead (`lsjson --recursive` with a name filter), in a process that is stopped
after SEARCH_SECS: what came back by then is the answer, said to be partial."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from typing import Any

from backend import rclone_bin
from backend.services import remote_guard

SEARCH_SECS = 20
MAX_RESULTS = 2000
MAX_DEPTH = 8
_GLOB = set("\\*?[]{}")


def glob_escape(text: str) -> str:
    return "".join(f"\\{c}" if c in _GLOB else c for c in text)


def _when(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def command(root: str, query: str, recursive: bool) -> list[str]:
    """The rclone listing for a search below `root` (a cloud remote by its spec, a server by its
    folder)."""
    spec = remote_guard.rclone_spec(root)
    where, conf = spec if spec else (root, "")
    cmd = [rclone_bin.path(), "lsjson", *(["--config", conf] if conf else []), "--no-mimetype", "--ignore-case"]
    cmd += ["--recursive", "--max-depth", str(MAX_DEPTH)] if recursive else ["--max-depth", "1"]
    cmd += ["--include", f"*{glob_escape(query)}*", "--fast-list", "--", where]
    return cmd


def search(root: str, query: str, recursive: bool, run: Any = None) -> tuple[list[dict], str | None]:
    """[{name, path, is_dir, size, mtime}] of the items below `root` whose names hold `query`, and
    "capped" when the time limit or the result limit cut the answer short."""
    remote_guard.touch(root)
    partial = None
    try:
        runner = run or subprocess.run
        res = runner(command(root, query, recursive), capture_output=True, text=True, timeout=SEARCH_SECS)
        text = res.stdout or ""
        if res.returncode != 0 and not text.strip().startswith("["):
            return [], "remote"
    except subprocess.TimeoutExpired as e:
        text = (e.stdout.decode() if isinstance(e.stdout, bytes) else e.stdout) or ""
        partial = "capped"
    except (OSError, ValueError):  # ValueError: a person's own remote that points at this machine now
        return [], "remote"
    try:
        items = json.loads(text) if text.strip() else []
    except ValueError:
        return [], partial or "capped"  # cut off mid-answer: nothing readable
    needle = query.lower()
    out = []
    for item in items if isinstance(items, list) else []:
        name = str(item.get("Name") or "")
        if needle not in name.lower():
            continue
        is_dir = bool(item.get("IsDir"))
        out.append(
            {
                "name": name,
                "path": os.path.join(root, str(item.get("Path") or name)),
                "is_dir": is_dir,
                "size": 0 if is_dir else max(0, int(item.get("Size") or 0)),
                "mtime": _when(item.get("ModTime")),
            }
        )
        if len(out) >= MAX_RESULTS:
            return out, "capped"
    return out, partial
