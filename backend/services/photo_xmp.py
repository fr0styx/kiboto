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
- title: dc:title (x-default)
- favourite: kiboto:Favourite. No common XMP property means "favourite" (digiKam's pick label and
  Lightroom's flag are their own), so other apps don't show it; Kiboto's own namespace is
  https://kiboto.net/ns/photo/1.0/
- edit (crop, straighten, quarter turns): kiboto:Crop{X,Y,W,H}, kiboto:Straighten, kiboto:Rotate.
  Lightroom's crs: crop is not written: it is measured in another frame (and Lightroom ignores
  sidecars of JPEGs), so writing it could crop differently there. A person who turned on Photos'
  "Keep my edits in a file beside each photo" also gets the standard fields written for a photo that
  is not RAW (set_standard_edit): its quarter turns as tiff:Orientation (the file's own turn and the
  edit's together) and a crop without straightening as crs:HasCrop and crs:Crop{Top,Left,Bottom,Right},
  measured as the file stores the picture. A RAW file's turn and crop are those already (turn, adjust).

Everything else in an existing sidecar (darktable's history, Lightroom's develop settings, other
namespaces) is kept as it was. A sidecar with a DTD or an entity is not read at all (no entity is
ever expanded), the rest is parsed with the standard library, and at most MAX_BYTES are read.
"""

from __future__ import annotations

import os
import re
import stat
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
    title = _first(_value(root, "dc", "title"))
    if title is not None:
        out["title"] = title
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


EMPTY = {"favourite": False, "rating": 0, "label": None, "tags": [], "caption": "", "title": ""}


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


def sidecar_fields(path: str) -> dict[str, Any]:
    """What the photo's sidecars alone (`<stem>.xmp`, then `<file>.xmp`) say, merged field by field;
    the photo itself is not opened (Kib's index reads these while it walks a folder)."""
    out: dict[str, Any] = {}
    stem = stem_sidecar_path(path)
    for candidate in ((stem,) if stem != sidecar_path(path) else ()) + (sidecar_path(path),):
        root = _read_file(candidate)
        if root is not None:
            out.update(fields(root))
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
    for key, name in (("caption", "description"), ("title", "title")):
        if key in changes:
            _remove(root, q("dc", name))
            if changes[key]:
                _set_list(desc, q("dc", name), [changes[key]], "Alt")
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


# ---------- a RAW + JPEG pair: one set of marks in the shared <stem>.xmp ----------

MARKS = ("favourite", "rating", "label", "tags", "caption", "title")  # the fields a pair shares (not its edit)


def read_pair(lead: str, raws: list[str]) -> dict[str, Any]:
    """The marks of a RAW + JPEG pair: the leading file's fields (its embedded XMP, the shared
    `<stem>.xmp` and its own `<file>.xmp`), then what a RAW file's own sidecar says about a field
    none of those name (darktable's stars, for one)."""
    out = read(lead)
    for raw in raws:
        root = _read_file(sidecar_path(raw))
        extra = {k: v for k, v in (fields(root) if root is not None else {}).items() if k in MARKS}
        for k, v in extra.items():
            if k not in out["found"]:
                out[k] = v
                out["found"] = sorted({*out["found"], k})
    return out


def write_pair(lead: str, raws: list[str], changes: dict[str, Any]) -> dict[str, Any]:
    """Writes a pair's marks into the shared `<stem>.xmp` (Lightroom's name; made beside the photos
    when missing), and into each file's own `<file>.xmp` that names a changed field itself, so none
    of them says otherwise. Neither photo is touched. Returns the pair's marks afterwards."""
    from backend import owned
    from backend.fsutil import atomic_write_text

    marks = {k: v for k, v in changes.items() if k in MARKS}
    targets = [stem_sidecar_path(lead)]
    for member in (lead, *raws):
        own = sidecar_path(member)
        root = _read_file(own) if os.path.exists(own) else None
        if root is not None and set(fields(root)) & set(marks):
            targets.append(own)
    for target in targets:
        with lock_for(target):
            before = os.stat(target) if os.path.exists(target) else None
            base = _read_file(target) if before else ET.fromstring(_SKELETON)
            if base is None:
                raise ValueError(f"{os.path.basename(target)} can't be read")
            data = serialize(apply(base, marks)).decode("utf-8")
            atomic_write_text(target, data, mode=(before.st_mode & 0o7777) if before else 0o664)
            if before is None:
                owned.like_folder(target)
            else:
                owned.like_before(target, before)
    return read_pair(lead, raws)


# ---------- a RAW file's turn (tiff:Orientation), changed in place ----------

TIFF_URI = NS["tiff"]
_DECL = re.compile(rb"""xmlns:([A-Za-z_][\w.-]*)\s*=\s*(["'])(.*?)\2""")


def orientation_in(raw: bytes) -> int | None:
    """The tiff:Orientation (1-8) an XMP packet states; None when it states none."""
    root = parse(raw) if raw else None
    value = _number(_value(root, "tiff", "Orientation")) if root is not None else None
    return int(value) if value is not None and 1 <= int(value) <= 8 else None


def turn_sidecar(path: str) -> str:
    """The sidecar a RAW file's turn goes in: its own `<file>.xmp` when there is one (it is read
    last, so it wins), else `<stem>.xmp`, the name Lightroom reads."""
    own = sidecar_path(path)
    return own if os.path.lexists(own) else stem_sidecar_path(path)


def raw_orientation(path: str) -> int | None:
    """The turn a RAW file's sidecars give it (`<file>.xmp` over `<stem>.xmp`); None when neither
    states one (the camera's own turn holds). Only sidecars that exist are read."""
    for candidate in (sidecar_path(path), stem_sidecar_path(path)):
        if not os.path.isfile(candidate):
            continue
        try:
            fd = os.open(candidate, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            continue
        with os.fdopen(fd, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
        found = orientation_in(raw) if len(raw) <= MAX_BYTES else None
        if found is not None:
            return found
    return None


def _prefixes(raw: bytes, uri: str) -> set[bytes]:
    return {m.group(1) for m in _DECL.finditer(raw) if m.group(3) == uri.encode()}


def _set_found(raw: bytes, prefixes: set[bytes], value: int | None) -> tuple[bytes, int]:
    """Changes (or, for None, takes out) every tiff:Orientation the packet states, as an attribute
    or as an element; returns the packet and how many there were."""
    return _set_named(raw, prefixes, b"Orientation", str(value).encode() if value is not None else None)


def _set_named(raw: bytes, prefixes: set[bytes], field: bytes, value: bytes | None) -> tuple[bytes, int]:
    """Changes (or, for None, takes out) every <prefix>:<field> the packet states, as an attribute
    or as a simple element; returns the packet and how many there were."""
    count = 0
    text = value or b""
    for p in prefixes:
        name = re.escape(p) + rb":" + re.escape(field)
        attr = re.compile(rb"(\s+" + name + rb"\s*=\s*)([\"'])[^\"']*\2")
        elem = re.compile(rb"(<" + name + rb"(?:\s[^>]*)?>)[^<]*(</" + name + rb"\s*>)")
        if value is None:
            raw, n1 = attr.subn(b"", raw)
            raw, n2 = re.subn(rb"\s*" + elem.pattern, b"", raw)
        else:
            raw, n1 = attr.subn(lambda m: m.group(1) + m.group(2) + text + m.group(2), raw)
            raw, n2 = elem.subn(lambda m: m.group(1) + text + m.group(2), raw)
        count += n1 + n2
    return raw, count


def set_orientation(raw: bytes | None, value: int | None) -> bytes:
    """The sidecar `raw` (None: none yet) with its tiff:Orientation set to `value` (None: taken
    out). Only that is changed: every other byte stays as it was (Lightroom's, darktable's and
    any other program's fields, the layout, the packet wrapper). Raises ValueError for a sidecar
    that can't be read, or that this can't change safely."""
    if not raw:
        if value is None:
            raise ValueError("no sidecar to change")
        raw = _SKELETON.encode()
        prefixes: set[bytes] = set()
    else:
        if parse(raw) is None:
            raise ValueError("the sidecar can't be read")
        raw.decode("utf-8")  # UnicodeDecodeError is a ValueError: only UTF-8 sidecars are changed
        prefixes = _prefixes(raw, TIFF_URI)
    out, count = _set_found(raw, prefixes, value)
    if not count and value is not None:
        out = _insert(raw, value)
    if orientation_in(out) != value:
        raise ValueError("the sidecar's turn could not be changed safely")
    return out


def _insert(raw: bytes, value: int) -> bytes:
    """tiff:Orientation added to the packet's first rdf:Description, with the tiff namespace
    declared on it (under a prefix that means nothing else in the packet)."""
    return _insert_named(raw, TIFF_URI, b"tiff", [(b"Orientation", str(value).encode())])


def _insert_named(raw: bytes, uri: str, want: bytes, items: list[tuple[bytes, bytes]]) -> bytes:
    """Attributes <prefix>:<field>="<value>" added to the packet's first rdf:Description, with the
    namespace `uri` declared on it when it isn't (under `want`, or a prefix that means nothing else
    in the packet). Values are plain numbers and words: nothing in them needs escaping."""
    rdf = _prefixes(raw, NS["rdf"]) or {b"rdf"}
    starts = [m for p in rdf for m in [re.search(rb"<" + re.escape(p) + rb":Description(?=[\s/>])", raw)] if m]
    if not starts:
        raise ValueError("the sidecar has no description to add the turn to")
    at = min(starts, key=lambda m: m.start())
    tag_end = raw.index(b">", at.end())
    head = raw[at.start() : tag_end]
    mine = [m.group(1) for m in _DECL.finditer(head) if m.group(3) == uri.encode()]
    taken = {m.group(1) for m in _DECL.finditer(raw)}
    prefix = mine[0] if mine else (want if want not in taken else b"kb" + want)
    words = b"" if mine else b" xmlns:" + prefix + b'="' + uri.encode() + b'"'
    for field, value in items:
        words += b" " + prefix + b":" + field + b'="' + value + b'"'
    return raw[: at.end()] + words + raw[at.end() :]


def write_orientation(path: str, value: int | None) -> tuple[str, bytes | None, bytes]:
    """Sets the RAW file `path`'s turn in its sidecar (turn_sidecar), made beside it when missing;
    the RAW file is never written. Returns (sidecar, its bytes before or None, its bytes after)."""
    from backend import owned

    target = turn_sidecar(path)
    with lock_for(target):
        before, before_st = read_plain(target)
        after = set_orientation(before, value)
        put_bytes(target, after, before_st)
        if before_st is None:
            owned.like_folder(target)
    return target, before, after


def read_plain(target: str) -> tuple[bytes | None, os.stat_result | None]:
    """A sidecar's bytes and its stat, (None, None) when there is none. Read the way a file someone
    else may swap is read (A11-SEC-2): opened without following a link and without waiting on a
    FIFO, then checked on what was opened, so a link put in its place after a look is never read
    through. ValueError for anything but a plain file, or one larger than a sidecar should be."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    name = os.path.basename(target)
    try:
        fd = os.open(target, flags)
    except FileNotFoundError:
        return None, None
    except OSError as e:  # ELOOP: a link
        raise ValueError(f"{name} is not a plain file") from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{name} is not a plain file")
        data = b""
        while len(data) <= MAX_BYTES and (chunk := os.read(fd, MAX_BYTES + 1 - len(data))):
            data += chunk
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise ValueError(f"{name} is larger than an XMP sidecar should be")
    return data, st


def put_bytes(target: str, data: bytes, before: os.stat_result | None) -> None:
    """Writes a sidecar in one step (a new file, then renamed over it), with its owner and mode."""
    from backend import owned
    from backend.fsutil import atomic_write_text

    atomic_write_text(target, data.decode("utf-8"), mode=(before.st_mode & 0o7777) if before else 0o664)
    if before is not None:
        owned.like_before(target, before)


# ---------- a RAW file's adjustments (Camera Raw crs: fields), changed in place ----------

CRS_URI = NS["crs"]
WHITE_BALANCES = ("As Shot", "Auto", "Daylight", "Cloudy", "Shade", "Tungsten", "Fluorescent", "Flash", "Custom")
CROP_FIELDS = ("CropTop", "CropLeft", "CropBottom", "CropRight")
# what Kiboto writes, and what Reset takes out (ProcessVersion only when nothing else of crs: is left)
ADJUST_FIELDS = ("Exposure2012", "WhiteBalance", "Temperature", "Tint", "HasCrop", *CROP_FIELDS, "CropAngle")
PROCESS_VERSION = b"11.0"  # Lightroom Classic's current process: Exposure2012 is read in it


def adjustments_in(raw: bytes | None) -> dict[str, Any]:
    """The adjustments an XMP packet states: {exposure, white_balance, temperature, tint, crop}, each
    None when it states none; crop is {top, left, bottom, right} (fractions of the picture as the
    sensor stores it, before any turn) only with crs:HasCrop True."""
    out: dict[str, Any] = {"exposure": None, "white_balance": None, "temperature": None, "tint": None, "crop": None}
    root = parse(raw) if raw else None
    if root is None:
        return out
    exposure = _number(_value(root, "crs", "Exposure2012"))
    if exposure is not None and -5 <= exposure <= 5:
        out["exposure"] = round(exposure, 2)
    wb = _first(_value(root, "crs", "WhiteBalance"))
    out["white_balance"] = wb if wb in WHITE_BALANCES else None
    temperature = _number(_value(root, "crs", "Temperature"))
    out["temperature"] = int(temperature) if temperature is not None and 2000 <= temperature <= 50000 else None
    tint = _number(_value(root, "crs", "Tint"))
    out["tint"] = int(tint) if tint is not None and -150 <= tint <= 150 else None
    if str(_first(_value(root, "crs", "HasCrop")) or "").lower() == "true":
        top, left, bottom, right = (_number(_value(root, "crs", f)) for f in CROP_FIELDS)
        if None not in (top, left, bottom, right):
            box = {"top": float(top), "left": float(left), "bottom": float(bottom), "right": float(right)}  # type: ignore[arg-type]
            if 0 <= box["left"] < box["right"] <= 1 and 0 <= box["top"] < box["bottom"] <= 1:
                out["crop"] = box
    return out


def _signed(value: float, digits: int) -> bytes:
    return f"{value:+.{digits}f}".encode()


def crs_values(adjust: dict[str, Any]) -> dict[bytes, bytes | None]:
    """The crs: fields for the adjustments (None: the field taken out), as Lightroom writes them."""
    out: dict[bytes, bytes | None] = {f.encode(): None for f in ADJUST_FIELDS}
    exposure = adjust.get("exposure")
    if exposure is not None and abs(float(exposure)) >= 0.005:
        out[b"Exposure2012"] = _signed(float(exposure), 2)
    wb = adjust.get("white_balance")
    if wb in WHITE_BALANCES and wb != "As Shot":
        out[b"WhiteBalance"] = str(wb).encode()
        if wb != "Auto" and adjust.get("temperature") is not None:
            out[b"Temperature"] = str(int(adjust["temperature"])).encode()
            out[b"Tint"] = _signed(int(adjust.get("tint") or 0), 0)
    crop = adjust.get("crop")
    if crop:
        out[b"HasCrop"] = b"True"
        for field in CROP_FIELDS:
            out[field.encode()] = f"{float(crop[field[4:].lower()]):.6f}".encode()
        out[b"CropAngle"] = b"0"
    return out


def set_adjustments(raw: bytes | None, adjust: dict[str, Any] | None) -> bytes:
    """The sidecar `raw` (None: none yet) with its crs: adjustments set to `adjust` (None: all taken
    out, Reset). Only those fields change: every other byte stays as it was, other programs' develop
    settings included. Raises ValueError for a sidecar that can't be read or changed safely."""
    values = crs_values(adjust or {})
    wanted = {k: v for k, v in values.items() if v is not None}
    if not raw:
        if not wanted:
            raise ValueError("no sidecar to change")
        raw = _SKELETON.encode()
        prefixes: set[bytes] = set()
    else:
        if parse(raw) is None:
            raise ValueError("the sidecar can't be read")
        raw.decode("utf-8")  # only UTF-8 sidecars are changed
        prefixes = _prefixes(raw, CRS_URI)
    out = raw
    missing: list[tuple[bytes, bytes]] = []
    for field, value in values.items():
        out, count = _set_named(out, prefixes, field, value)
        if not count and value is not None:
            missing.append((field, value))
    if wanted and not _states(out, prefixes, b"ProcessVersion"):
        missing.insert(0, (b"ProcessVersion", PROCESS_VERSION))
    if missing:
        out = _insert_named(out, CRS_URI, b"crs", missing)
    elif not wanted and _only_process_version(out, prefixes):
        out, _ = _set_named(out, prefixes, b"ProcessVersion", None)
    if not _same(adjustments_in(out), adjust or {}):
        raise ValueError("the sidecar's adjustments could not be changed safely")
    return out


def _states(raw: bytes, prefixes: set[bytes], field: bytes) -> bool:
    return any(re.search(re.escape(p) + rb":" + re.escape(field) + rb"[\s=>]", raw) for p in prefixes)


def _only_process_version(raw: bytes, prefixes: set[bytes]) -> bool:
    """Whether the only crs: field left is ProcessVersion (Kiboto's own, once Reset took out the rest)."""
    found = {m.group(1) for p in prefixes for m in re.finditer(re.escape(p) + rb":([A-Za-z0-9]+)(?=[\s=>])", raw)}
    return found == {b"ProcessVersion"}


def _same(found: dict[str, Any], adjust: dict[str, Any]) -> bool:
    """Whether a packet read back states what was written (to the precision written)."""
    want = adjustments_in(set_check_packet(crs_values(adjust)))
    return found == want


def set_check_packet(values: dict[bytes, bytes | None]) -> bytes:
    """A packet stating only `values`: what reading the written fields back must give."""
    words = b"".join(b" crs:" + k + b'="' + v + b'"' for k, v in values.items() if v is not None)
    return (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description rdf:about="" xmlns:crs="' + CRS_URI.encode() + b'"' + words + b"/></rdf:RDF></x:xmpmeta>"
    )


def raw_adjustments(path: str) -> dict[str, Any]:
    """The adjustments of the RAW file `path`, from the sidecar its turn and adjustments go in
    (turn_sidecar); all None when it has none or it can't be read."""
    try:
        raw, _st = read_plain(turn_sidecar(path))
    except (OSError, ValueError):
        raw = None
    return adjustments_in(raw)


def write_adjustments(path: str, adjust: dict[str, Any] | None) -> tuple[str, bytes | None, bytes]:
    """Sets the RAW file `path`'s adjustments in its sidecar (turn_sidecar), made beside it when
    missing; the RAW file is never written. Returns (sidecar, its bytes before or None, after)."""
    from backend import owned

    target = turn_sidecar(path)
    with lock_for(target):
        before, before_st = read_plain(target)
        after = set_adjustments(before, adjust)
        put_bytes(target, after, before_st)
        if before_st is None:
            owned.like_folder(target)
    return target, before, after


# ---------- a photo's edit in the standard fields too (Photos' "Keep my edits in a file beside each photo") ----------

STD_CROP = ("HasCrop", *CROP_FIELDS, "CropAngle")


def stored_crop(crop: dict[str, float], orientation: int) -> dict[str, float]:
    """An edit's crop (x, y, w, h as parts of the picture as it is shown) as crs: measures one: top,
    left, bottom, right as parts of the picture as the file stores it, before `orientation` turns it."""
    from backend.services.photo_rotate import matrix

    m = matrix(orientation)
    corners = [(crop["x"], crop["y"]), (crop["x"] + crop["w"], crop["y"] + crop["h"])]
    # shown = M (stored - 1/2) + 1/2, and M's inverse is its transpose
    back = [
        (m[0][0] * (u - 0.5) + m[1][0] * (v - 0.5) + 0.5, m[0][1] * (u - 0.5) + m[1][1] * (v - 0.5) + 0.5)
        for u, v in corners
    ]
    xs, ys = sorted(min(1.0, max(0.0, p[0])) for p in back), sorted(min(1.0, max(0.0, p[1])) for p in back)
    return {"top": ys[0], "left": xs[0], "bottom": ys[1], "right": xs[1]}


def standard_values(edit: dict[str, Any] | None, before: dict[str, Any] | None, file_turn: int) -> dict[str, Any]:
    """What set_standard_edit writes for `edit` (the photo's edit now; `before` its edit before, whose
    standard fields Kiboto wrote, so they go when the edit no longer has them): {"orientation": 1-8 or
    None to take out, "crop": a crs: box or None to take out}; a key left out is left as it is."""
    from backend.services.photo_rotate import combine

    edit, before = edit or {}, before or {}
    out: dict[str, Any] = {}
    if edit.get("rotate"):
        out["orientation"] = combine(file_turn, (int(edit["rotate"]) // 90) % 4, None)
    elif before.get("rotate"):
        out["orientation"] = None
    turn = out.get("orientation") or file_turn
    if edit.get("crop") and not edit.get("straighten"):
        out["crop"] = stored_crop(edit["crop"], turn)
    elif before.get("crop"):
        out["crop"] = None  # a straightened crop is the kiboto: fields' alone: crs: measures it otherwise
    return out


def set_standard_edit(raw: bytes, values: dict[str, Any]) -> bytes:
    """The sidecar `raw` with tiff:Orientation and the crs: crop set as `values` says (standard_values);
    every other byte stays as it was. Raises ValueError for a sidecar this can't change safely."""
    out = raw
    if "orientation" in values:
        value = values["orientation"]
        out = set_orientation(out, value) if value is not None or orientation_in(out) is not None else out
    if "crop" in values:
        box = values["crop"]
        crop: dict[bytes, bytes | None] = {f.encode(): None for f in STD_CROP}
        if box:
            crop = {b"HasCrop": b"True", b"CropAngle": b"0"}
            crop.update({f.encode(): f"{float(box[f[4:].lower()]):.6f}".encode() for f in CROP_FIELDS})
        prefixes = _prefixes(out, CRS_URI)
        missing: list[tuple[bytes, bytes]] = []
        for field, value in crop.items():
            out, count = _set_named(out, prefixes, field, value)
            if not count and value is not None:
                missing.append((field, value))
        if missing:
            out = _insert_named(out, CRS_URI, b"crs", missing)
        if adjustments_in(out)["crop"] != (adjustments_in(set_check_packet(crop))["crop"] if box else None):
            raise ValueError("the sidecar's crop could not be changed safely")
    return out


def write_standard_edit(path: str, values: dict[str, Any]) -> None:
    """Writes the standard fields of `path`'s edit into its sidecar `<file>.xmp` (made by the edit's
    own write just before). The photo is never written."""
    if not values:
        return
    target = sidecar_path(path)
    with lock_for(target):
        before, before_st = read_plain(target)
        if before is None:
            return
        after = set_standard_edit(before, values)
        if after != before:
            put_bytes(target, after, before_st)
