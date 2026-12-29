"""Root's own record of what a move off the system disk made on the pool (system_disk_move).

A copy that fails or is rolled back is removed again: only the btrfs subvolumes, ZFS datasets and
images the move itself put there, never a place that was there before. The note beside a copy can't
say which is which, as it lies where the web user may write; this record is in root's own folder
(door_places.FOLDER). Each place is written down by its id, a dataset's guid or a subvolume's number,
as soon as it is made. A machine's place is also written down right before, without an id: one cut off
in between goes only while it is empty and has no snapshots."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from backend.door_places import FOLDER
from backend.fsutil import atomic_write_json, read_small_file

PATH = os.path.join(FOLDER, "move-made.json")
_MOST = 4 << 20
PLAIN = "folder"  # the id of a folder that is neither a subvolume nor a dataset


@dataclass
class Made:
    """What one copy made. `was`: the owner, group and mode of a place that was there before."""

    place: str = PLAIN
    was: list[int] | None = None
    inside: dict[str, str] = field(default_factory=dict)  # a machine's folder in it -> its id ("" until it is made)
    images: list[str] = field(default_factory=list)


def _all() -> dict[str, Any]:
    raw = read_small_file(PATH, _MOST)
    if raw is None:
        return {}
    try:
        doc = json.loads(raw)
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def of(place: str) -> Made | None:
    """What is written down for the copy at `place`; a plain folder with nothing of its own in it when
    there is none (a subvolume or dataset found there is then not the move's). None when something is
    written down that can't be read: what the move made is not known, so nothing may be removed."""
    doc = _all()
    return _read(doc[place]) if place in doc else Made()


def _read(row: Any) -> Made | None:
    if not isinstance(row, dict) or not row.keys() <= Made.__dataclass_fields__.keys():
        return None
    made = Made(**row)
    was, inside, images = made.was, made.inside, made.images
    whole = (
        isinstance(made.place, str)
        and (was is None or (isinstance(was, list) and len(was) == 3 and all(type(n) is int for n in was)))
        and (isinstance(inside, dict) and all(isinstance(number, str) for number in inside.values()))
        and (isinstance(images, list) and all(isinstance(name, str) for name in images))
    )
    return made if whole else None


def keep(place: str, made: Made | None) -> None:
    """Writes it down for the copy at `place`; None forgets it."""
    doc = _all()
    if made is None:
        if doc.pop(place, None) is None:
            return
    else:
        doc[place] = asdict(made)
        os.makedirs(os.path.dirname(PATH), mode=0o700, exist_ok=True)
    atomic_write_json(PATH, doc)
