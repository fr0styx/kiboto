"""A RAW file and the JPEG or HEIC of the same shot, shown as one photo.

A pair is a RAW file and a JPEG or HEIC with the same name in the same folder (IMG_0001.CR3 +
IMG_0001.JPG), the rule the viewer's photo_pairs already uses. Photos' library, People, Memories,
search and Look-alikes show a pair once: the JPEG or HEIC leads (the camera's finished look, and
the quickest to load) and the RAW is one switch away in the viewer. A RAW with no JPEG or HEIC
beside it is a photo on its own.

Pairs are found from names alone (the index's names, or a list of paths): no folder is listed and
no file is opened, so no drive wakes for it.
"""

from __future__ import annotations

import os
from collections.abc import Iterable

from backend.services import photo_formats

LEAD_EXTS = (".jpg", ".jpeg", ".heic", ".heif")  # in this order: a JPEG leads before a HEIC


def key(path: str) -> tuple[str, str]:
    """The shot a file belongs to: its folder and its name without the extension, in lower case."""
    folder, name = os.path.split(path)
    return folder, os.path.splitext(name)[0].lower()


def is_lead(path: str) -> bool:
    return photo_formats.ext_of(path) in LEAD_EXTS


def kind(path: str) -> str:
    """What the leading file is called in the app: "HEIC" or "JPEG"."""
    return "HEIC" if photo_formats.ext_of(path) in (".heic", ".heif") else "JPEG"


def _rank(path: str) -> tuple[int, str]:
    return LEAD_EXTS.index(photo_formats.ext_of(path)), path


def leads(paths: Iterable[str]) -> dict[tuple[str, str], str]:
    """{shot: the file that leads it} for every shot among `paths` that has a JPEG or HEIC."""
    out: dict[tuple[str, str], str] = {}
    for p in paths:
        if is_lead(p):
            k = key(p)
            if k not in out or _rank(p) < _rank(out[k]):
                out[k] = p
    return out


def paired_raws(paths: Iterable[str]) -> dict[str, str]:
    """{RAW file: the JPEG or HEIC that leads its shot} for the RAW files among `paths` that have one
    among `paths` too."""
    paths = list(paths)
    found = leads(paths)
    return {p: found[key(p)] for p in paths if photo_formats.is_raw(p) and key(p) in found}


def raws_of(paths: Iterable[str]) -> dict[str, list[str]]:
    """{leading file: its RAW files, sorted} for the shots among `paths` that are pairs."""
    out: dict[str, list[str]] = {}
    for raw, lead in paired_raws(paths).items():
        out.setdefault(lead, []).append(raw)
    return {lead: sorted(raws) for lead, raws in out.items()}


def without_paired_raws(paths: Iterable[str]) -> list[str]:
    """`paths` without the RAW files whose JPEG or HEIC is among them too, in their order."""
    paths = list(paths)
    hidden = paired_raws(paths)
    return [p for p in paths if p not in hidden]
