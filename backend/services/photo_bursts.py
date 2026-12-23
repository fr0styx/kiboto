"""Bursts: photos a camera took in a quick series, found from what Kib's index already knows (file
names, folders, cameras and capture times), so no drive is read for it.

A burst is either
- the photos one burst of a phone marked in their names (BURST and its number, as Android phones
  write them: IMG_..._BURST20231010123456789_COVER.jpg), in one folder; or
- MIN_SHOTS or more photos of one camera in one folder, each taken at most GAP_S after the one
  before it (the index keeps capture times to the second, so a whole second apart still counts).

With the person's "Stack bursts" on (photo_settings, off by default), the Library shows each burst as
its first photo with the count (photo_library.timeline); opening it shows them all, and Keep only this
one moves the others to the Recycle Bin of their folder (Photos' own Move to Trash).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from typing import Any

MARK = re.compile(r"BURST(\d{8,20})", re.IGNORECASE)
GAP_S = 1.0
MIN_SHOTS = 3
MAX_SHOTS = 500  # a series longer than this is left as photos (a time-lapse, not a burst)
KEY = re.compile(r"^[0-9a-f]{16}$")


def _key(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:16]


def _camera(row: Any) -> str:
    return " ".join(str(row[k] or "").strip() for k in ("camera_make", "camera_model")).strip().lower()


def find(rows: Iterable[Any]) -> dict[str, list[int]]:
    """{key: file ids in the order they were taken (a phone's chosen cover first)} for every burst among the rows (index rows with
    file_id, file_name, parent_dir, camera_make, camera_model and taken_at)."""
    marked: dict[tuple[str, str], list[tuple[float, str, int]]] = {}
    timed: dict[tuple[str, str], list[tuple[float, str, int]]] = {}
    for r in rows:
        fid, name, folder = int(r["file_id"]), str(r["file_name"] or ""), str(r["parent_dir"] or "")
        at = r["taken_at"]
        when = float(at) if at is not None else 0.0
        mark = MARK.search(name)
        if mark:
            marked.setdefault((folder, mark.group(1)), []).append((when, name, fid))
            continue
        camera = _camera(r)
        if at is not None and camera:
            timed.setdefault((folder, camera), []).append((when, name, fid))
    out: dict[str, list[int]] = {}
    for (folder, number), shots in marked.items():
        if 2 <= len(shots) <= MAX_SHOTS:
            # the photo the phone chose (_COVER in its name) first, then the rest as they were taken
            ordered = sorted(shots, key=lambda x: ("COVER" not in x[1].upper(), x))
            out[_key("mark", folder, number)] = [fid for _w, _n, fid in ordered]
    for (folder, camera), shots in timed.items():
        shots.sort()
        run: list[tuple[float, str, int]] = []
        for shot in [*shots, None]:
            if shot is not None and run and shot[0] - run[-1][0] <= GAP_S:
                run.append(shot)
                continue
            if MIN_SHOTS <= len(run) <= MAX_SHOTS:
                out[_key("time", folder, camera, run[0][0], run[0][2])] = [fid for _w, _n, fid in run]
            run = [shot] if shot is not None else []
    return out


def stacks(found: dict[str, list[int]], hidden: set[int]) -> tuple[dict[int, dict[str, Any]], set[int]]:
    """({first photo's id: {key, count}}, the ids the Library leaves out) for the bursts found,
    without photos `hidden` (a burst of fewer than two shown photos is no stack)."""
    covers: dict[int, dict[str, Any]] = {}
    behind: set[int] = set()
    for key, ids in found.items():
        shown = [i for i in ids if i not in hidden]
        if len(shown) < 2:
            continue
        covers[shown[0]] = {"key": key, "count": len(shown)}
        behind.update(shown[1:])
    return covers, behind
