"""Root's own record of what a move off the system disk made on the pool (system_disk_move).

A copy that fails or is rolled back is removed again: only the btrfs subvolumes, ZFS datasets and
images the move itself put there, never a place that was there before. The note beside a copy can't
say which is which, as it lies where the web user may write; this record is in root's own folder
(door_places.FOLDER). Each place is written down by its id, a dataset's guid or a subvolume's number,
as soon as it is made: one cut off before that is not known to be the move's, so it stays."""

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
    inside: dict[str, str] = field(default_factory=dict)  # a machine's folder in it -> its id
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


def of(place: str) -> Made:
    """What is written down for the copy at `place`; a plain folder with nothing of its own in it when
    there is none (a subvolume or dataset found there is then not the move's)."""
    row = _all().get(place)
    return Made(**row) if isinstance(row, dict) else Made()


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
