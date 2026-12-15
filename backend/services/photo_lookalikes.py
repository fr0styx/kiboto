"""Photos in a folder that are the same picture, with the one to keep suggested.

Two photos go together when their content is the same (same checksum) or their perceptual hashes
differ in at most NEAR_BITS of 64 bits (a re-saved, resized or lightly edited copy). The hash is
the one Kib's photo index computes (8 x 8 average hash, rag_engine.analyze_photo_asset); a photo
the index hasn't seen is hashed the same way from its cached thumbnail, and one without a cached
thumbnail is counted as `pending` (its thumbnail is queued, so asking again later finds more).

A RAW file with a JPEG of the same name beside it is a pair, not a copy, and is left out.

The suggested keeper: the largest picture (pixels), then the largest file, then the oldest
capture date, then the name. Nothing is deleted here.
"""

from __future__ import annotations

import io
import os
from typing import Any

from backend.config import logger
from backend.services import generated_folders, photo_formats, photo_index, photo_raw_pairs

NEAR_BITS = 5
PAIRWISE_LIMIT = 1500  # above this many photos only exact hash matches are grouped


def average_hash(data: bytes) -> str:
    """The index's perceptual hash of a picture's bytes (an 8 x 8 average hash as 16 hex digits)."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        small = img.convert("RGB").resize((8, 8), Image.Resampling.BILINEAR).convert("L")
        pixels = list(getattr(small, "get_flattened_data", small.getdata)())  # pyright: ignore[reportArgumentType]
    avg = sum(pixels) / 64.0
    bits = 0
    for px in pixels:
        bits = (bits << 1) | (1 if px >= avg else 0)
    return f"{bits:016x}"


def _size_of(path: str) -> tuple[int, int]:
    from backend.services import photo_screen, raw_preview

    try:
        if photo_formats.is_raw(path):
            dims = raw_preview.dimensions(path)
            return (dims[0], dims[1]) if dims else (0, 0)
        with photo_screen.open_large(path) as img:
            return img.size
    except (OSError, ValueError):
        return 0, 0


def _unindexed(folder: str, known: set[str]) -> tuple[list[dict[str, Any]], int]:
    """Rows for the folder's photos the index doesn't know, from cached thumbnails; and how many
    have no thumbnail yet."""
    from backend.services import photo_timeline, thumbs

    rows, pending = [], 0
    if generated_folders.inside(folder):
        return rows, pending  # a media server's preview sheets are not copies of photos
    with os.scandir(folder) as it:
        paths = sorted(e.path for e in it if e.is_file(follow_symlinks=False) and not e.name.startswith("."))
    for path in paths:
        if path in known or thumbs.kind(path) != "image":
            continue
        try:
            if not thumbs.cached(path):
                pending += 1
                continue
            data = thumbs.get(path)
        except OSError:
            continue
        if not data:
            continue
        w, h = _size_of(path)
        rows.append(
            {
                "path": path,
                "name": os.path.basename(path),
                "size": os.path.getsize(path),
                "taken_at": photo_timeline.exif_time(path),
                "width": w,
                "height": h,
                "phash": average_hash(data),
                "sha": "",
            }
        )
    return rows, pending


class _Groups:
    """Union-find over row indexes."""

    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, a: int, b: int) -> None:
        self.parent[self.find(a)] = self.find(b)


def _bits(phash: str) -> int:
    try:
        return int(phash, 16)
    except ValueError:
        return -1


def keeper_order(row: dict[str, Any]) -> tuple[Any, ...]:
    taken = row.get("taken_at")
    pair = 0 if row.get("raws") else 1  # a pair is kept before a loose copy (A11-QA-12)
    return (
        pair,
        -(row["width"] * row["height"]),
        -row["size"],
        taken if taken is not None else float("inf"),
        row["path"],
    )


def group(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    g = _Groups(len(rows))
    for key in ("sha", "phash"):
        first: dict[str, int] = {}
        for i, r in enumerate(rows):
            if r[key]:
                g.join(i, first.setdefault(r[key], i))
    if len(rows) <= PAIRWISE_LIMIT:
        hashes = [(i, _bits(r["phash"])) for i, r in enumerate(rows) if r["phash"]]
        for n, (i, a) in enumerate(hashes):
            for j, b in hashes[n + 1 :]:
                if (a ^ b).bit_count() <= NEAR_BITS:
                    g.join(i, j)
    sets: dict[int, list[dict[str, Any]]] = {}
    for i, r in enumerate(rows):
        sets.setdefault(g.find(i), []).append(r)
    out = []
    for members in sets.values():
        if len(members) < 2:
            continue
        members.sort(key=keeper_order)
        same = len({m["sha"] for m in members}) == 1 and members[0]["sha"]
        out.append(
            {
                "keeper": members[0]["path"],
                "reason": "same_file" if same else "looks_alike",
                "wasted_bytes": sum(m["size"] for m in members[1:]),
                "members": [
                    {
                        **{
                            k: (photo_index.iso(m[k]) if k == "taken_at" else m[k])
                            for k in ("path", "name", "width", "height", "size", "taken_at")
                        },
                        "raws": m.get("raws") or [],
                    }
                    for m in members
                ],
            }
        )
    out.sort(key=lambda grp: (-grp["wasted_bytes"], grp["keeper"]))
    return out


def without_pairs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A RAW file beside a JPEG or HEIC of the same name is a pair (photo_raw_pairs), not a copy: it
    is left out as a look-alike, and the JPEG or HEIC that leads it names it (`raws`), so the pair is
    kept before a loose copy and moves to the Recycle Bin as one, never half of it (A11-QA-12)."""
    paths = [r["path"] for r in rows]
    kept = set(photo_raw_pairs.without_paired_raws(paths))
    raws = photo_raw_pairs.raws_of(paths)
    return [{**r, "raws": raws.get(r["path"], [])} for r in rows if r["path"] in kept]


def lookalikes(folder: str, recursive: bool, principal: Any, awake: bool) -> dict[str, Any]:
    """{groups: [{keeper, reason, wasted_bytes, members}], indexed, pending}."""
    from backend.services import thumb_prefetch

    rows = photo_index.folder_rows(folder, recursive, principal)
    indexed = len(rows)
    pending = 0
    if awake and not recursive:
        extra, pending = _unindexed(folder, {r["path"] for r in rows})
        rows += extra
        if pending:
            try:
                thumb_prefetch.queue_folder(folder)
            except OSError:
                logger.debug("[Photos] thumbnails for %s not queued", folder, exc_info=True)
    groups = group(without_pairs(rows))
    return {"groups": groups, "photos": len(rows), "indexed": indexed, "pending": pending}
