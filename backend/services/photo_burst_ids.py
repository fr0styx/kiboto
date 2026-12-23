"""A burst's id as the camera wrote it into each of its photos, read when Kib reads the photo, so the
Library finds the burst from the index alone (photo_bursts.py) whatever the files are called:

- an iPhone's BurstUUID: tag 0x000B of Apple's maker notes, inside the photo's EXIF;
- a Pixel's GCamera:BurstID in the photo's XMP, with GCamera:BurstPrimary="1" on the shot the camera
  chose as the burst's best, which then leads the burst.

Only what Pillow already holds for the open picture (its info: the EXIF block and the XMP packet) is
looked at, so no extra read of the file. An iPhone keeps no chosen shot in the file, so its burst leads
with the first one taken. Samsung phones keep their series in a trailer after the picture, which is not
read here: their bursts are still found by their names or times.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Mapping
from typing import Any

from PIL import Image

APPLE = b"Apple iOS\x00"
UUID = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
_ID = rb"([A-Za-z0-9_.:-]{1,64})"
XMP_ID = re.compile(rb"GCamera:BurstID\s*=\s*[\"']" + _ID + rb"[\"']|<GCamera:BurstID>\s*" + _ID + rb"\s*<")
XMP_PICK = re.compile(rb"GCamera:BurstPrimary\s*=\s*[\"']\s*1\s*[\"']|<GCamera:BurstPrimary>\s*1\s*<")
XMP_MOST = 256 * 1024  # a photo's XMP packet is a few kB; a larger one is read only this far
_BAD_EXIF = (OSError, ValueError, KeyError, IndexError, TypeError, SyntaxError, struct.error)


def none() -> dict[str, Any]:
    """A photo with no burst id."""
    return {"burst_id": "", "burst_pick": 0}


def apple_burst(note: bytes) -> str:
    """The BurstUUID in Apple's maker notes ("Apple iOS\\0", a version, the byte order, then one IFD), or "".
    Its offsets count from the start of the maker notes; one written from after their 14-byte head is
    taken too. Only a well-formed UUID counts."""
    if not note.startswith(APPLE) or len(note) < 16:
        return ""
    end = {b"MM": ">", b"II": "<"}.get(note[12:14])
    if not end:
        return ""
    try:
        (count,) = struct.unpack_from(end + "H", note, 14)
        for i in range(min(count, 512)):
            tag, kind, size, where = struct.unpack_from(end + "HHII", note, 16 + 12 * i)
            if tag != 0x000B or kind != 2 or not 4 < size <= 64:  # ASCII, longer than the 4 bytes kept in place
                continue
            for base in (0, 14):
                text = note[base + where : base + where + size].split(b"\x00", 1)[0].decode("ascii", "replace")
                if UUID.match(text):
                    return text.upper()
    except struct.error:
        return ""  # an entry past the end: nothing more to find
    return ""


def _maker_note(exif_block: Any) -> bytes:
    """The raw maker notes of an Apple photo's EXIF block (as Pillow keeps it in info["exif"]), or b""."""
    if not isinstance(exif_block, (bytes, bytearray)) or len(exif_block) < 8:
        return b""
    exif = Image.Exif()
    exif.load(bytes(exif_block))
    if str(exif.get(0x010F) or "").strip(" \x00").lower() != "apple":
        return b""
    note = exif.get_ifd(0x8769).get(0x927C)
    return bytes(note) if isinstance(note, (bytes, bytearray)) else b""


def _xmp(info: Mapping[Any, Any]) -> bytes:
    raw = info.get("xmp") or info.get("XML:com.adobe.xmp") or b""
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "replace")
    return bytes(raw[:XMP_MOST]) if isinstance(raw, (bytes, bytearray)) else b""


def read(info: Mapping[Any, Any]) -> dict[str, Any]:
    """{burst_id, burst_pick} of a photo from its open picture's info (Pillow's img.info): burst_id is
    "apple:<uuid>" or "google:<id>" ("" when the photo carries none), burst_pick 1 on the shot the
    camera chose. The XMP is searched, never parsed as XML."""
    try:
        uuid = apple_burst(_maker_note(info.get("exif")))
    except _BAD_EXIF:
        uuid = ""  # a damaged EXIF block holds no burst
    if uuid:
        return {"burst_id": f"apple:{uuid}", "burst_pick": 0}
    xmp = _xmp(info)
    found = XMP_ID.search(xmp)
    if not found:
        return none()
    bid = (found.group(1) or found.group(2)).decode("ascii")
    return {"burst_id": f"google:{bid}", "burst_pick": 1 if XMP_PICK.search(xmp) else 0}
