"""Photos' Look-alikes (D3): the index's photos that look the same, as sets a page at a time.

Each set comes from Kib's index (rag_engine_search.duplicates, kind "photo": the same perceptual
hash), without the sets this person said are not look-alikes (photo_settings.not_alike). Each
photo of a page also says what the Photos grid knows of it (pixel size, camera date, its small
picture, whether its drive sleeps) and whether this person may move it to the Recycle Bin; each
set names the one Kiboto suggests to keep: a RAW + JPEG pair before a loose copy (a pair is one
photo, A11-QA-12: its JPEG is never suggested to go on its own), then the most pixels, then the
oldest (camera date, else the file's time), then the largest file. A pair's JPEG names its RAW file
(`raw`), which goes with it to the Recycle Bin. Nothing here reads a drive or changes a file.
"""

from __future__ import annotations

from typing import Any

from backend.services import photo_library, photo_settings
from backend.services.path_access import indexed_path_checker


def _when(f: dict[str, Any]) -> tuple[int, str, int]:
    """Earlier first: a camera date before none, then the file's time."""
    taken = f.get("taken_at") or ""
    return (0 if taken else 1, taken, int(f.get("mtime_ns") or 0))


def suggested(files: list[dict[str, Any]]) -> str:
    """The path Kiboto suggests to keep: a pair, then the most pixels, then the oldest, then the largest file."""
    best = min(
        files,
        key=lambda f: (
            0 if f.get("raw") else 1,
            -int(f.get("width") or 0) * int(f.get("height") or 0),
            _when(f),
            -int(f["size"]),
            f["path"],
        ),
    )
    return best["path"]


def page(engine: Any, principal: Any, offset: int = 0, limit: int = 200) -> dict[str, Any]:
    """A page of the person's look-alike sets, the most space to free first, with the totals of
    all their sets (those they hid left out) and how many they hid."""
    hidden = photo_settings.not_alike(getattr(principal, "username", "") or "")
    found = engine.duplicates(principal, limit, kind="photo", offset=offset, skip=hidden)
    part = found["groups"]
    seen = photo_library.details([f["file_id"] for g in part for f in g["files"]], principal)
    may_write = indexed_path_checker(principal, write=True)
    for g in part:
        for f in g["files"]:
            item = seen.get(f["file_id"], {})
            f.update(
                width=item.get("width", 0),
                height=item.get("height", 0),
                taken_at=item.get("taken_at"),
                thumb=item.get("thumb", False),
                thumb_edge=item.get("thumb_edge", 0),
                asleep=item.get("asleep", False),
                may_move=bool(may_write(f["path"])),
            )
            if item.get("raw"):
                f["raw"] = item["raw"]  # the pair's RAW file, moved with it (A11-QA-12)
        g["keep"] = suggested(g["files"])
    return {**found, "offset": offset}
