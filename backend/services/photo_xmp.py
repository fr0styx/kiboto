"""A photo's favourite, stars, colour label, tags, caption and edits, in an XMP sidecar beside it.

The photo itself is never written to. Kiboto writes `<file>.xmp` (photo.jpg -> photo.jpg.xmp),
the name darktable and digiKam use, so a RAW+JPEG pair keeps two sidecars. It reads, and merges
in this order (a later one wins field by field): the XMP embedded in the photo, `<stem>.xmp`
(Lightroom's and Capture One's name), then `<file>.xmp`. When Kiboto first writes a sidecar and
only `<stem>.xmp` exists, that one's content is carried over, so nothing in it is lost.

Fields and the XMP properties written (read by digiKam, darktable and Lightroom unless noted):

- rating 0-5: xmp:Rating
- label: xmp:Label as Lightroom/Bridge write it (Red, Yellow, Green, Blue, Purple); darktable's own
  darktable:colorlabels is read when there is no xmp:Label
- tags: dc:subject (a bag of keywords)
- caption: dc:description (x-default)
- favourite: kiboto:Favourite. No common XMP property means "favourite" (digiKam's pick label and
  Lightroom's flag are their own), so other apps don't show it; Kiboto's own namespace is
  https://kiboto.net/ns/photo/1.0/
- edit (crop, straighten, quarter turns): kiboto:Crop{X,Y,W,H}, kiboto:Straighten, kiboto:Rotate.
  Lightroom's crs: crop is not written: it is measured in another frame (and Lightroom ignores
  sidecars of JPEGs), so writing it could crop differently there.

Everything else in an existing sidecar (darktable's history, Lightroom's develop settings, other
namespaces) is kept as it was. A sidecar with a DTD or an entity is not read at all (no entity is
ever expanded), the rest is parsed with the standard library, and at most MAX_BYTES are read.
"""

from __future__ import annotations

import os
import re
import threading
import xml.etree.ElementTree as ET
from typing import Any

from backend.config import logger

MAX_BYTES = 4 * 1024 * 1024
NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "kiboto": "https://kiboto.net/ns/photo/1.0/",
    "darktable": "http://darktable.sf.net/",
    "tiff": "http://ns.adobe.com/tiff/1.0/",
    "exif": "http://ns.adobe.com/exif/1.0/",
    "lr": "http://ns.adobe.com/lightroom/1.0/",
    "digiKam": "http://www.digikam.org/ns/1.0/",
    "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
}
LABELS = ("red", "yellow", "green", "blue", "purple")  # the five every one of these apps knows
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
for _prefix, _uri in NS.items():
    ET.register_namespace(_prefix, _uri)


def q(prefix: str, name: str) -> str:
    return f"{{{NS[prefix]}}}{name}"


def sidecar_path(path: str) -> str:
    return path + ".xmp"


def stem_sidecar_path(path: str) -> str:
    return os.path.splitext(path)[0] + ".xmp"


def lock_for(path: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(path, threading.Lock())


# ---------- parsing ----------


def _has_dtd(raw: bytes) -> bool:
    """A DOCTYPE or an entity declaration anywhere: such a sidecar is not parsed (entity bombs)."""
    head = raw.upper()
    return b"<!DOCTYPE" in head or b"<!ENTITY" in head


def _register_file_prefixes(raw: bytes) -> None:
    """Keeps the prefixes a sidecar uses for namespaces Kiboto doesn't know, so writing it back
    doesn't rename them ns0, ns1 (only prefixes and namespaces not already taken)."""
    import io

    known_uris = set(NS.values())
    if _has_dtd(raw):
        return
    try:
        for _event, (prefix, uri) in ET.iterparse(io.BytesIO(raw), events=("start-ns",)):
            if prefix and uri not in known_uris and prefix not in NS and not re.fullmatch(r"ns\d+", prefix):
                ET.register_namespace(prefix, uri)
                known_uris.add(uri)
    except (ET.ParseError, ValueError):
        logger.debug("[Photos] sidecar prefixes not read", exc_info=True)


def parse(raw: bytes) -> ET.Element | None:
    """The x:xmpmeta (or rdf:RDF) element of an XMP packet; None when it isn't one."""
    if _has_dtd(raw):
        logger.info("[Photos] An XMP block with a DTD is not read; it is left as it is")
        return None
    start = raw.find(b"<x:xmpmeta")
    if start < 0:
        start = raw.find(b"<rdf:RDF")
    if start < 0:
        return None
    end_tag = b"</x:xmpmeta>" if raw[start:].startswith(b"<x:xmpmeta") else b"</rdf:RDF>"
    end = raw.find(end_tag, start)
    if end < 0:
        return None
    body = raw[start : end + len(end_tag)]
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, ValueError):
        logger.info("[Photos] An XMP block could not be read; it is left as it is")
        return None
    _register_file_prefixes(body)
    return root


def _read_file(path: str) -> ET.Element | None:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))  # a sidecar that is a link isn't followed
    except FileNotFoundError:
        return None
    except OSError:
        logger.info("[Photos] %s is not a plain file; it is not read", path)
        return None
    with os.fdopen(fd, "rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        logger.info("[Photos] %s is larger than an XMP sidecar should be; it is not read", path)
        return None
    return parse(raw)


def _embedded(path: str) -> ET.Element | None:
    try:
        with open(path, "rb") as f:
            head = f.read(512 * 1024)
    except OSError:
        return None
    return parse(head) if b"<x:xmpmeta" in head else None


def _descriptions(root: ET.Element) -> list[ET.Element]:
    return list(root.iter(q("rdf", "Description")))


def _value(root: ET.Element, prefix: str, name: str) -> str | list[str] | None:
    """A property as text (attribute or element), or as the items of its bag, seq or alt."""
    qname = q(prefix, name)
    for d in _descriptions(root):
        if qname in d.attrib:
            return d.attrib[qname]
        el = d.find(qname)
        if el is None:
            continue
        items = [li for kind in ("Bag", "Seq", "Alt") for li in el.findall(f"{q('rdf', kind)}/{q('rdf', 'li')}")]
        if items:
            default = [li for li in items if li.get(XML_LANG) == "x-default"]
            return [(li.text or "").strip() for li in (default or items)]
        return (el.text or "").strip()
    return None


def _first(v: str | list[str] | None) -> str | None:
    if isinstance(v, list):
        return v[0] if v else None
    return v


def _number(v: str | list[str] | None) -> float | None:
    try:
        return float(_first(v) or "")
    except ValueError:
        return None


def fields(root: ET.Element) -> dict[str, Any]:
    """The fields this XMP block says something about (absent ones are left out)."""
    out: dict[str, Any] = {}
    rating = _number(_value(root, "xmp", "Rating"))
    if rating is not None:
        out["rating"] = max(0, min(5, int(rating)))
    label = (_first(_value(root, "xmp", "Label")) or "").strip().lower()
    if label in LABELS:
        out["label"] = label
    elif (dt := _value(root, "darktable", "colorlabels")) is not None:
        first = _number(dt)
        if first is not None and 0 <= int(first) < len(LABELS):
            out["label"] = LABELS[int(first)]
    tags = _value(root, "dc", "subject")
    if tags is not None:
        out["tags"] = [t for t in (tags if isinstance(tags, list) else [tags]) if t]
    caption = _first(_value(root, "dc", "description"))
    if caption is not None:
        out["caption"] = caption
    fav = _first(_value(root, "kiboto", "Favourite"))
    if fav is not None:
        out["favourite"] = fav.strip().lower() in ("true", "1", "yes")
    edit = _edit_fields(root)
    if edit:
        out["edit"] = edit
    return out


def _edit_fields(root: ET.Element) -> dict[str, Any]:
    edit: dict[str, Any] = {}
    crop = [_number(_value(root, "kiboto", f"Crop{k}")) for k in "XYWH"]
    if all(v is not None for v in crop):
        edit["crop"] = dict(zip(("x", "y", "w", "h"), crop, strict=True))
    straighten = _number(_value(root, "kiboto", "Straighten"))
    if straighten:
        edit["straighten"] = straighten
    rotate = _number(_value(root, "kiboto", "Rotate"))
    if rotate:
        edit["rotate"] = int(rotate) % 360
    return edit


EMPTY = {"favourite": False, "rating": 0, "label": None, "tags": [], "caption": ""}


def read(path: str) -> dict[str, Any]:
    """The photo's fields merged from its embedded XMP, `<stem>.xmp` and `<file>.xmp`, and where
    they came from (`sources`)."""
    out: dict[str, Any] = {**EMPTY, "tags": [], "edit": None, "sources": [], "found": [], "sidecar": sidecar_path(path)}
    stem = stem_sidecar_path(path)
    for source, root in (
        ("embedded", _embedded(path)),
        ("stem_sidecar", _read_file(stem) if stem != sidecar_path(path) else None),
        ("sidecar", _read_file(sidecar_path(path))),
    ):
        if root is None:
            continue
        found = fields(root)
        if found:
            out.update(found)
            out["sources"].append(source)
            out["found"] = sorted(set(out["found"]) | set(found))
    return out


# ---------- writing ----------

_SKELETON = (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description rdf:about=""/></rdf:RDF></x:xmpmeta>'
)


def _remove(root: ET.Element, qname: str) -> None:
    for d in _descriptions(root):
        d.attrib.pop(qname, None)
        for child in d.findall(qname):
            d.remove(child)


def _set_text(desc: ET.Element, qname: str, value: str) -> None:
    desc.set(qname, value)


def _set_list(desc: ET.Element, qname: str, items: list[str], kind: str) -> None:
    holder = ET.SubElement(ET.SubElement(desc, qname), q("rdf", kind))
    for item in items:
        li = ET.SubElement(holder, q("rdf", "li"))
        li.text = item
        if kind == "Alt":
            li.set(XML_LANG, "x-default")


def apply(root: ET.Element, changes: dict[str, Any]) -> ET.Element:
    """Writes the given fields into the block (a None label, empty tags or caption remove them)."""
    descs = _descriptions(root)
    if not descs:
        rdf = root if root.tag == q("rdf", "RDF") else root.find(q("rdf", "RDF"))
        if rdf is None:
            rdf = ET.SubElement(root, q("rdf", "RDF"))
        desc = ET.SubElement(rdf, q("rdf", "Description"), {q("rdf", "about"): ""})
    else:
        desc = descs[0]
    simple = {
        "rating": (q("xmp", "Rating"), lambda v: str(int(v))),
        "label": (q("xmp", "Label"), lambda v: v.capitalize() if v else ""),
        "favourite": (q("kiboto", "Favourite"), lambda v: "True" if v else "False"),
    }
    for key, (qname, fmt) in simple.items():
        if key in changes:
            _remove(root, qname)
            if key == "label" and changes[key]:
                _remove(root, q("darktable", "colorlabels"))  # one label: Kiboto's choice wins
            text = fmt(changes[key])
            if text:
                _set_text(desc, qname, text)
    if "tags" in changes:
        _remove(root, q("dc", "subject"))
        if changes["tags"]:
            _set_list(desc, q("dc", "subject"), list(changes["tags"]), "Bag")
    if "caption" in changes:
        _remove(root, q("dc", "description"))
        if changes["caption"]:
            _set_list(desc, q("dc", "description"), [changes["caption"]], "Alt")
    if "edit" in changes:
        _apply_edit(root, desc, changes["edit"] or {})
    return root


def _apply_edit(root: ET.Element, desc: ET.Element, edit: dict[str, Any]) -> None:
    for name in ("CropX", "CropY", "CropW", "CropH", "Straighten", "Rotate"):
        _remove(root, q("kiboto", name))
    crop = edit.get("crop")
    if crop:
        for k in "xywh":
            _set_text(desc, q("kiboto", f"Crop{k.upper()}"), f"{float(crop[k]):.6f}")
    if edit.get("straighten"):
        _set_text(desc, q("kiboto", "Straighten"), f"{float(edit['straighten']):.3f}")
    if edit.get("rotate"):
        _set_text(desc, q("kiboto", "Rotate"), str(int(edit["rotate"]) % 360))


def serialize(root: ET.Element) -> bytes:
    if root.tag == q("rdf", "RDF"):  # a bare rdf:RDF is wrapped as a proper packet
        meta = ET.Element(q("x", "xmpmeta"))
        meta.append(root)
        root = meta
    body = ET.tostring(root, encoding="unicode")
    packet = '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n' + body + '\n<?xpacket end="w"?>\n'
    return packet.encode("utf-8")


def base_for_write(path: str) -> ET.Element:
    """What a write starts from: the sidecar, else a copy of `<stem>.xmp`, else an empty packet."""
    for candidate in (sidecar_path(path), stem_sidecar_path(path)):
        if os.path.exists(candidate):
            root = _read_file(candidate)
            if root is None:
                raise ValueError(f"{os.path.basename(candidate)} can't be read")
            return root
    return ET.fromstring(_SKELETON)


def write(path: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Writes the changes into `<file>.xmp` (made beside the photo when missing) and returns the
    photo's fields afterwards. The photo is not touched."""
    from backend import owned
    from backend.fsutil import atomic_write_text

    target = sidecar_path(path)
    with lock_for(target):
        before = os.stat(target) if os.path.exists(target) else None
        data = serialize(apply(base_for_write(path), changes)).decode("utf-8")
        atomic_write_text(target, data, mode=(before.st_mode & 0o7777) if before else 0o664)
        if before is None:
            owned.like_folder(target)
        else:
            owned.like_before(target, before)
    return read(path)
