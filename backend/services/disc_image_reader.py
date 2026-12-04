"""Reads the directory of a disc image (.iso) with pycdlib and prints it as JSON (ADR 0022).

Run as its own process by backend/services/disc_image.py, with a time limit set there and a
memory and CPU limit set here, so a crafted image can neither hang nor fill the web process.
It only reads: no mount, no root, nothing written. For every file it gives where its bytes lie in
the image (the extents: offset and length), so the web process can serve a file inside the image
as plain byte ranges of the .iso, with no copy.

Which names: UDF when the image has it (Windows installers keep everything there), else Rock
Ridge, else Joliet, else plain ISO 9660 names without their ";1".

This file imports nothing from Kiboto: it runs with `python -I`, outside the app.
"""

from __future__ import annotations

import calendar
import importlib
import json
import os
import struct
import sys
from typing import Any

MAX_ENTRIES = 50_000
MAX_DEPTH = 32
MEMORY_LIMIT = 768 * 1024 * 1024
CPU_SECONDS = 40
BLOCK = 2048
# Files may share their bytes (an installer keeps a file that is the same in many places once), but
# a crafted image could point 50,000 files at its whole data and turn a copy-out into terabytes:
# the files together may hold at most SHARED_MAX times the image, plus SHARED_SLACK.
SHARED_MAX = 2
SHARED_SLACK = 64 * 1024 * 1024
_KW = {"udf": "udf_path", "rr": "rr_path", "joliet": "joliet_path", "iso9660": "iso_path"}


class TooComplex(Exception):
    """Too many entries or folders nested too deep (or a folder that loops)."""


class NotAnImage(Exception):
    """pycdlib could not read it as a disc image."""


class Overclaimed(Exception):
    """The files claim far more bytes than the image holds (their extents overlap again and again)."""


def check_claims(dirs: dict[str, list[dict[str, Any]]], image_size: int) -> None:
    """Overclaimed when the readable files add up to more than SHARED_MAX times the image."""
    claimed = sum(int(row.get("size") or 0) for rows in dirs.values() for row in rows if row.get("extents") is not None)
    if claimed > image_size * SHARED_MAX + SHARED_SLACK:
        raise Overclaimed(f"files claim {claimed} bytes of a {image_size}-byte image")


def limit_resources() -> None:
    """At most MEMORY_LIMIT of memory and CPU_SECONDS of processor time for this process."""
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    except (ImportError, ValueError, OSError) as e:  # macOS refuses RLIMIT_AS; the time limit still holds
        sys.stderr.write(f"limits not set: {e}\n")


def _call(obj: Any, name: str, default: Any = None) -> Any:
    method = getattr(obj, name, None)
    return method() if callable(method) else default


def namespace(iso: Any) -> str:
    if _call(iso, "has_udf"):
        return "udf"
    if _call(iso, "has_rock_ridge"):
        return "rr"
    if _call(iso, "has_joliet"):
        return "joliet"
    return "iso9660"


def _text(raw: Any, utf16: bool = False) -> str:
    if isinstance(raw, str):
        return raw
    data = bytes(raw or b"")
    if utf16:
        return data.decode("utf-16-be", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def entry_name(entry: Any, ns: str) -> str:
    """The name to show; "" for the "." and ".." records."""
    if _call(entry, "is_dot") or _call(entry, "is_dotdot"):
        return ""
    if ns == "rr":
        rr = getattr(entry, "rock_ridge", None)
        rr_name = _call(rr, "name") if rr is not None else None
        if rr_name:
            return _text(rr_name)
    raw = _call(entry, "file_identifier", b"")
    if raw in (b"\x00", b"\x01", "\x00", "\x01"):
        return ""
    if ns == "udf":
        enc = getattr(getattr(entry, "file_ident", None), "encoding", "")
        if enc in ("utf-16_be", "latin-1") and isinstance(raw, bytes):
            return raw.decode(enc, "replace")
    name = _text(raw, utf16=ns == "joliet")
    if ns in ("iso9660", "rr"):
        name = name.split(";", 1)[0]
        if name.endswith(".") and not _call(entry, "is_dir"):
            name = name[:-1]
    return name


def children(iso: Any, ns: str, entry: Any, path: str) -> list[Any]:
    """The entries of one folder. UDF entries carry theirs; Rock Ridge asks pycdlib by path, which
    follows directories moved for depth (relocated); ISO 9660 and Joliet records carry theirs,
    where a file over 4 GB is several records of one name: only its first is kept."""
    if entry is not None and ns == "udf" and getattr(entry, "fi_descs", None) is not None:
        descs = entry.fi_descs.values() if isinstance(entry.fi_descs, dict) else entry.fi_descs
        return [
            fi.file_entry for fi in descs if not _call(fi, "is_parent") and getattr(fi, "file_entry", None) is not None
        ]
    if entry is not None and ns in ("iso9660", "joliet") and getattr(entry, "children", None) is not None:
        out, last = [], None
        for kid in entry.children:
            ident = _call(kid, "file_identifier")
            if ident != last:
                out.append(kid)
            last = ident
        return out
    return [c for c in iso.list_children(**{_KW[ns]: path}) if c is not None]


def _udf_extents(entry: Any, block: int, size: int) -> list[list[int]] | None:
    ino = getattr(entry, "inode", None)
    start = _call(ino, "extent_location") if ino is not None else None
    ads = list(getattr(entry, "alloc_descs", None) or [])
    if start is None or not ads or any(type(ad).__name__ == "UDFInlineAD" for ad in ads):
        return None  # a small file kept inside its own entry: not a range of the image
    base = int(start) - int(ads[0].log_block_num)  # pycdlib placed the first piece: the partition's start
    out, left = [], size
    for ad in ads:
        n = min(left, int(ad.extent_length) & 0x3FFFFFFF)  # the top two bits are the extent's kind
        if n <= 0:
            break
        out.append([(base + int(ad.log_block_num)) * block, n])
        left -= n
    return None if left else out


def _iso_extents(entry: Any, block: int) -> list[list[int]]:
    """A record and the records that continue it (a file over 4 GB): each says where its part is."""
    out: list[list[int]] = []
    rec, hops = entry, 0
    while rec is not None and hops < 64:
        n = int(_call(rec, "get_data_length", 0) or 0)
        if n > 0:
            out.append([int(rec.extent_location()) * block, n])
        rec, hops = getattr(rec, "data_continuation", None), hops + 1
    return out


def file_extents(entry: Any, ns: str, block: int, size: int, image_size: int) -> list[list[int]] | None:
    """[[offset, length], ...] of a file's bytes in the image; None when they can't be told
    (then the file is listed but can't be opened)."""
    if size <= 0:
        return []
    out = _udf_extents(entry, block, size) if ns == "udf" else _iso_extents(entry, block)
    if out is None or any(off < 0 or off + n > image_size for off, n in out):
        return None
    return out


def entry_time(entry: Any, ns: str) -> float | None:
    try:
        if ns == "udf":
            ts = getattr(entry, "mod_time", None) or getattr(entry, "access_time", None)
            if ts is None:
                return None
            return float(calendar.timegm((ts.year, ts.month, ts.day, ts.hour, ts.minute, ts.second, 0, 0, 0)))
        d = getattr(entry, "date", None)
        if d is None:
            return None
        utc = calendar.timegm((1900 + d.years_since_1900, d.month, d.day_of_month, d.hour, d.minute, d.second, 0, 0, 0))
        return float(utc - int(getattr(d, "gmtoffset", 0) or 0) * 15 * 60)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def describe(entry: Any, ns: str, name: str, block: int, image_size: int) -> dict[str, Any]:
    is_dir = bool(_call(entry, "is_dir"))
    row: dict[str, Any] = {"name": name, "is_dir": is_dir, "size": 0, "mtime": entry_time(entry, ns)}
    if not is_dir:
        if ns == "udf":
            row["size"] = int(_call(entry, "get_data_length", 0) or 0)
            row["extents"] = file_extents(entry, ns, block, row["size"], image_size)
        else:
            parts = _iso_extents(entry, block)
            row["size"] = sum(n for _, n in parts)
            row["extents"] = file_extents(entry, ns, block, row["size"], image_size)
    return row


def _join(folder: str, name: str) -> str:
    return f"{folder.rstrip('/')}/{name}"


def _folder(iso: Any, ns: str, entry: Any, inner: str, block: int, image_size: int) -> list[tuple[dict, Any]]:
    rows: list[tuple[dict, Any]] = []
    for kid in children(iso, ns, entry, inner):
        name = entry_name(kid, ns)
        if name and "/" not in name and name not in (".", ".."):
            rows.append((describe(kid, ns, name, block, image_size), kid))
    return rows


def walk(iso: Any, ns: str, root: Any, block: int, image_size: int) -> dict[str, list[dict[str, Any]]]:
    """Every folder of the image: {inner path: [entries]}, within MAX_ENTRIES and MAX_DEPTH."""
    dirs: dict[str, list[dict[str, Any]]] = {}
    count = 0
    stack = [("/", root, 0)]
    while stack:
        inner, entry, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise TooComplex("folders nested too deep")
        rows = _folder(iso, ns, entry, inner, block, image_size)
        count += len(rows)
        if count > MAX_ENTRIES:
            raise TooComplex("too many entries")
        dirs[inner] = [row for row, _ in rows]
        stack.extend((_join(inner, row["name"]), kid, depth + 1) for row, kid in rows if row["is_dir"])
    return dirs


def volume_label(iso: Any) -> str:
    pvd = getattr(iso, "pvd", None)
    raw = getattr(pvd, "volume_identifier", b"") if pvd is not None else b""
    return _text(raw).strip(" \x00")


def has_partition_table(path: str) -> bool:
    """A hybrid image (a Linux live image that is also a disk): only its ISO 9660 part is listed."""
    with open(path, "rb") as f:
        head = f.read(1024)
    mbr = head[510:512] == b"\x55\xaa" and any(head[446:510])
    return mbr or head[512:520] == b"EFI PART"


def lib_errors(lib: Any) -> tuple[type[BaseException], ...]:
    """What reading a broken image raises: pycdlib's own error and what its parsing trips on."""
    own = getattr(getattr(lib, "pycdlibexception", None), "PyCdlibException", None)
    found: tuple[type[BaseException], ...] = (OSError, ValueError, IndexError, KeyError, TypeError, struct.error)
    return (own, *found) if isinstance(own, type) else found


def _root(iso: Any, ns: str, errors: tuple[type[BaseException], ...]) -> Any:
    try:
        return iso.get_record(**{_KW[ns]: "/"})
    except errors as e:  # then the folder is asked for by its path
        sys.stderr.write(f"no root record: {e}\n")
        return None


def read_image(path: str, module: Any = None) -> dict[str, Any]:
    lib = module or importlib.import_module("pycdlib")
    errors = lib_errors(lib)
    iso = lib.PyCdlib()
    try:
        iso.open(path)
    except errors as e:
        raise NotAnImage(str(e)) from None
    try:
        ns = namespace(iso)
        block = int(getattr(iso, "logical_block_size", 0) or BLOCK)
        image_size = os.path.getsize(path)
        dirs = walk(iso, ns, _root(iso, ns, errors), block, image_size)
        check_claims(dirs, image_size)
        return {
            "format": "udf" if ns == "udf" else "iso9660",
            "names": ns,
            "label": volume_label(iso),
            "hybrid": has_partition_table(path),
            "dirs": dirs,
        }
    finally:
        iso.close()


def main(argv: list[str]) -> int:
    limit_resources()
    try:
        result = read_image(argv[1])
    except TooComplex as e:
        print(json.dumps({"error": "too_complex", "detail": str(e)}))
        return 3
    except NotAnImage as e:
        print(json.dumps({"error": "not_an_image", "detail": str(e)[:300]}))
        return 4
    except Overclaimed as e:
        print(json.dumps({"error": "overclaimed", "detail": str(e)}))
        return 6
    except ImportError:
        print(json.dumps({"error": "no_reader"}))
        return 5
    except (MemoryError, RecursionError):
        print(json.dumps({"error": "too_complex", "detail": "too large to read"}))
        return 3
    sys.stdout.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
