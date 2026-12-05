"""A photo's XMP sidecars go where the photo goes: renamed, moved, copied, to the Recycle Bin and back.

The viewer keeps favourites, stars, tags, captions and edits in `<file>.xmp` (photo_xmp.py), and
Lightroom-style apps write `<stem>.xmp`. Left behind by a move, a sidecar would lose the marks of
its photo and could be read as another photo's. So the file operations call here:

- `<file>.xmp` always belongs to its photo and follows it.
- `<stem>.xmp` follows only when no other file in the folder has that stem: beside a RAW+JPEG
  pair (IMG_1.CR2 + IMG_1.JPG + IMG_1.xmp) it belongs to both, so it stays.

Only the photo's own folder is looked at (one listing, and only when `<stem>.xmp` exists): the
drive is awake anyway, because the photo itself is being moved. A sidecar whose new name is taken
is left where it was (an existing file is never overwritten, unless the photo replaced its own
namesake there). A sidecar that can't follow is logged; the photo's operation still counts.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable

from backend import owned
from backend.config import logger
from backend.services import photo_formats, photo_xmp, recycle_bin

FILE, STEM = "file", "stem"


def _stem_shared(path: str, stem_sidecar: str) -> bool:
    """Whether another file in the photo's folder has the same stem (a RAW+JPEG pair)."""
    folder = os.path.dirname(path) or "."
    stem = os.path.splitext(os.path.basename(path))[0]
    mine = {os.path.basename(path), os.path.basename(stem_sidecar)}
    try:
        with os.scandir(folder) as entries:
            return any(e.name not in mine and os.path.splitext(e.name)[0] == stem for e in entries)
    except OSError:
        return True  # unsure: it stays


def sidecars_of(path: str, listed: Iterable[str] = ()) -> list[tuple[str, str]]:
    """The sidecars that belong to the photo `path` alone: [(sidecar path, FILE or STEM)].
    A sidecar that is itself among `listed` (the other items of a batch) is left to its own turn."""
    if not photo_formats.is_image(path) or os.path.isdir(path):
        return []
    found = _own_sidecars(path)
    if not found or not listed:
        return found
    others = {os.path.realpath(p) for p in listed}
    return [(p, kind) for p, kind in found if os.path.realpath(p) not in others]


def _own_sidecars(path: str) -> list[tuple[str, str]]:
    found = []
    own = photo_xmp.sidecar_path(path)
    if os.path.isfile(own) and not os.path.islink(own):
        found.append((own, FILE))
    stem = photo_xmp.stem_sidecar_path(path)
    if stem != own and os.path.isfile(stem) and not os.path.islink(stem) and not _stem_shared(path, stem):
        found.append((stem, STEM))
    return found


def name_for(photo: str, kind: str) -> str:
    """The sidecar's path beside the photo at `photo`."""
    return photo_xmp.sidecar_path(photo) if kind == FILE else photo_xmp.stem_sidecar_path(photo)


def carry(
    found: list[tuple[str, str]], new_photo: str, copy: bool = False, replace: bool = False
) -> list[tuple[str, str]]:
    """Moves (or copies) the sidecars found before the photo moved to sit beside it at `new_photo`.
    `replace`: the photo replaced a file of its name there, so that file's sidecar is replaced too.
    Returns [(old, new)] of the sidecars that followed."""
    done = []
    for old, kind in found:
        new = name_for(new_photo, kind)
        if os.path.normpath(new) == os.path.normpath(old):
            continue
        if os.path.lexists(new) and not (replace and os.path.isfile(new) and not os.path.islink(new)):
            logger.info("[Photos] %s stays: %s is taken", os.path.basename(old), os.path.basename(new))
            continue
        try:
            before = None if copy else os.lstat(old)
            if copy:
                shutil.copy2(old, new)
            else:
                shutil.move(old, new)
        except OSError as err:
            logger.warning("[Photos] The sidecar %s did not follow its photo: %s", os.path.basename(old), err)
            continue
        try:  # a copy is the folder's, as the photo's own copy is; a moved one keeps its owner
            owned.like_before(new, before)
        except (OSError, RuntimeError) as err:  # RuntimeError: the host door refused it
            logger.warning("[Photos] The sidecar %s keeps Kiboto's owner: %s", os.path.basename(new), err)
        done.append((old, new))
    return done


def bin_name(photo_bin_name: str, kind: str) -> str:
    """The sidecar's name in the Recycle Bin, made from the photo's there, so a restore finds it."""
    return name_for(photo_bin_name, kind)


def to_bin(found: list[tuple[str, str]], recycle_dir: str, photo_bin_name: str) -> int:
    """Sends the sidecars found before the photo went to the bin after it, as items of their own
    (each can be restored alone too). Returns how many went."""
    went = 0
    for side, kind in found:
        try:
            if recycle_bin.move_to_bin(side, recycle_dir, side, True, name=bin_name(photo_bin_name, kind)):
                went += 1
        except OSError as err:
            logger.warning("[Photos] The sidecar %s stayed out of the Recycle Bin: %s", os.path.basename(side), err)
    return went


def from_bin(recycle_dir: str, photo_bin_name: str, original: str, restored_to: str) -> list[str]:
    """Brings back the photo's sidecars that went to the bin with it, beside the restored photo.
    A bin item counts only when it was deleted from the place the photo's sidecar was."""
    back = []
    for kind in (FILE, STEM):
        name = bin_name(photo_bin_name, kind)
        if name == photo_bin_name:
            continue
        source = os.path.join(recycle_dir, "files", name)
        if not os.path.isfile(source) or recycle_bin.original_path(recycle_dir, name) != name_for(original, kind):
            continue
        dest = name_for(restored_to, kind)
        if os.path.lexists(dest):
            continue  # never over a file of that name
        try:
            shutil.move(source, dest)
        except OSError as err:
            logger.warning("[Photos] The sidecar %s stayed in the Recycle Bin: %s", name, err)
            continue
        info = os.path.join(recycle_dir, "info", f"{name}.trashinfo")
        if os.path.exists(info):
            os.remove(info)
        back.append(dest)
    return back
