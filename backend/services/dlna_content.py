"""Kiboto's DLNA media server: what it shows (ContentDirectory:1, as DIDL-Lite).

Only the folders an administrator picked, never anything in a person's private folder (FM-15),
and in them only the videos Kib's file index already holds (indexed_files, modality "video"): no folder is listed and no file is opened to browse, so a
TV going through the folders never wakes a sleeping drive. Only playing a film reads its drive.

Objects: "0" is the top, one folder per picked folder ("d<n>", in the order they were picked), a
folder below one of them ("d<n>.<its path below the picked folder, base64>") and a video
("v<the index's file id>"). Every id is checked when it comes back: a folder must lie inside its
picked folder (no "..", no "/" at the start), and a video must be an indexed video inside a
picked folder that is not hidden, an app folder or encrypted. Streaming resolves the real path
again (symbolic links included) before a byte is read: see dlna_server.

The length of a film is shown once Kiboto has read it (it reads the headers when the film is first
played, or when someone opened it in Kiboto's own player); nothing is read to find it.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.config import logger
from backend.services.dlna_xml import DIDL_CLOSE, DIDL_OPEN, attr, text

MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".m2ts": "video/vnd.dlna.mpeg-tts",
    ".mts": "video/vnd.dlna.mpeg-tts",
    ".ts": "video/vnd.dlna.mpeg-tts",
    ".wmv": "video/x-ms-wmv",
    ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg",
    ".3gp": "video/3gpp",
    ".ogv": "video/ogg",
}
# streaming transfer, background transfer, connection stall, DLNA 1.5 (DLNA guidelines 7.4.1.3.24)
DLNA_FLAGS = "01700000000000000000000000000000"
FEATURES = f"DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS={DLNA_FLAGS}"  # OP=01: byte ranges work
MAX_ROWS = 20000  # videos read below one folder at a time
MAX_PAGE = 2000  # objects in one answer when a TV asks for "all" (RequestedCount 0)
MAX_FOLDERS = 32
_FOLDER_ID = re.compile(r"^d([0-9]{1,2})(?:\.([A-Za-z0-9_-]{1,2800}))?$")
_VIDEO_ID = re.compile(r"^v([0-9]{1,12})$")
_COLS = "file_id, canonical_path, parent_dir, file_name, size_bytes, mtime_ns"

Rows = Callable[[str, tuple], list[tuple]]
Duration = Callable[[str, int, int], float | None]


class NoSuchObject(LookupError):
    """An id that names nothing Kiboto shows (UPnP error 701)."""


def protocol_info(mime: str) -> str:
    return f"http-get:*:{mime}:{FEATURES}"


def source_protocols() -> str:
    """Everything the server sends, for ConnectionManager's GetProtocolInfo."""
    return ",".join(protocol_info(m) for m in sorted(set(MIME.values())))


def mime_of(path: str) -> str | None:
    return MIME.get(os.path.splitext(path)[1].lower())


def index_rows(sql: str, params: tuple) -> list[tuple]:
    """Rows of Kib's index through a read-only connection, when the index is open; [] otherwise
    (the index is never started from here)."""
    try:
        from backend.services import rag_engine

        engine = rag_engine._RAG_ENGINE
        if engine is None or not os.path.exists(engine.db_path):
            return []
        conn = engine._get_conn(readonly=True)
    except (sqlite3.Error, OSError, AttributeError) as e:
        logger.info("[DLNA] Kib's index could not be opened: %s", e)
        return []
    try:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error as e:
        logger.info("[DLNA] Kib's index could not be read: %s", e)
        return []
    finally:
        conn.close()


def cached_duration(path: str, size: int, mtime_ns: int) -> float | None:
    from backend.services import media_info

    info = media_info.cached(path, size, mtime_ns)
    value = (info or {}).get("duration")
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


def left_out(path: str, private: Callable[[str], bool] | None = None) -> bool:
    """Hidden files and folders, app folders, Recycle Bins and encrypted folders are never shown, nor
    anything in a person's private folder, whatever folder was picked (FM-15: a TV or a guest's phone
    signs in to nothing and keeps no age limit). `private`: file_activity.private_check, made once."""
    from backend import places
    from backend.encrypted_places import inside_encrypted
    from backend.fsutil import ENCRYPTED_HIDDEN_NAMES, is_protected

    parts = [p for p in path.split("/") if p]
    if any(p.startswith(".") for p in parts) or set(ENCRYPTED_HIDDEN_NAMES) & set(parts):
        return True
    if any(path == r or path.startswith(r.rstrip("/") + "/") for r in places.homes_roots(resolve=False)):
        return True  # read from the recorded place, not the disk: a TV browsing wakes no drive
    if inside_encrypted(path, resolve=False) or is_protected(path):
        return True
    if private is None:
        from backend.services.file_activity import private_check

        private = private_check()
    return private(path)


def inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def duration_text(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600}:{whole % 3600 // 60:02d}:{whole % 60:02d}.{int((seconds - whole) * 1000):03d}"


def natural(name: str) -> list[Any]:
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", name)]


@dataclass(frozen=True)
class Video:
    file_id: int
    path: str
    parent: str
    name: str
    size: int
    mtime_ns: int

    @property
    def title(self) -> str:
        return os.path.splitext(self.name)[0] or self.name

    @property
    def ext(self) -> str:
        return os.path.splitext(self.name)[1].lower()


class Library:
    """The picked folders as a TV sees them, read from the index. `base` is the address the TV
    reached the server on (http://<address>:<port>), written into the links."""

    def __init__(self, folders: list[str], rows: Rows = index_rows, duration: Duration = cached_duration):
        picked = []
        for f in folders[:MAX_FOLDERS]:
            norm = os.path.normpath(str(f))
            if norm.startswith("/") and norm != "/" and norm not in picked:
                picked.append(norm)
        self.folders = picked
        self.rows = rows
        self.duration = duration
        self._private: Callable[[str], bool] | None = None

    def left_out(self, path: str) -> bool:
        if self._private is None:
            from backend.services.file_activity import private_check

            self._private = private_check()
        return left_out(path, self._private)

    # --- ids ------------------------------------------------------------------------------------------
    def folder_id(self, n: int, path: str) -> str:
        rel = path[len(self.folders[n]) :].strip("/")
        if not rel:
            return f"d{n}"
        return f"d{n}." + base64.urlsafe_b64encode(rel.encode()).decode().rstrip("=")

    def folder_of(self, oid: str) -> tuple[int, str]:
        """(picked folder number, path) of a folder id. Raises NoSuchObject for anything else."""
        m = _FOLDER_ID.match(oid or "")
        if not m or int(m.group(1)) >= len(self.folders):
            raise NoSuchObject(oid)
        n, base = int(m.group(1)), self.folders[int(m.group(1))]
        if not m.group(2):
            return n, base
        try:
            raw = m.group(2)
            rel = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
        except (binascii.Error, ValueError) as e:
            raise NoSuchObject(oid) from e
        parts = rel.split("/")
        if not rel or "\x00" in rel or any(p in ("", ".", "..") for p in parts) or os.path.normpath(rel) != rel:
            raise NoSuchObject(oid)
        path = f"{base}/{rel}"
        if self.left_out(path):
            raise NoSuchObject(oid)
        return n, path

    def root_of(self, path: str) -> int | None:
        """The picked folder holding `path`: the most specific one when picked folders nest."""
        best = None
        for n, f in enumerate(self.folders):
            if inside(path, f) and (best is None or len(f) > len(self.folders[best])):
                best = n
        return best

    # --- the index ---------------------------------------------------------------------------------
    def _usable(self, row: tuple) -> Video | None:
        file_id, path, parent, name, size, mtime_ns = row
        path, parent = str(path), str(parent)
        if self.left_out(path) or mime_of(path) is None or self.root_of(path) is None:
            return None
        return Video(int(file_id), path, parent.rstrip("/") or "/", str(name), int(size or 0), int(mtime_ns or 0))

    def videos_below(self, folder: str) -> list[Video]:
        rows = self.rows(
            f"SELECT {_COLS} FROM indexed_files WHERE modality = 'video'"
            " AND (parent_dir = ? OR substr(parent_dir, 1, ?) = ?) LIMIT ?",
            (folder, len(folder) + 1, folder + "/", MAX_ROWS),
        )
        return [v for v in (self._usable(r) for r in rows) if v]

    def video(self, file_id: int) -> Video | None:
        """An indexed video inside a picked folder, by the index's id; None otherwise."""
        rows = self.rows(
            f"SELECT {_COLS} FROM indexed_files WHERE file_id = ? AND modality = 'video' LIMIT 1", (int(file_id),)
        )
        return self._usable(rows[0]) if rows else None

    # --- DIDL-Lite -----------------------------------------------------------------------------------
    @staticmethod
    def _shape(folder: str, videos: list[Video]) -> tuple[list[Video], dict[str, set[str]]]:
        """The videos right in `folder`, and each folder right below it with what is right in that."""
        here, below = [], {}
        cut = len(folder.rstrip("/")) + 1
        for v in videos:
            if v.parent == folder:
                here.append(v)
                continue
            rest = v.parent[cut:].split("/")
            kids = below.setdefault(rest[0], set())
            kids.add(rest[1] if len(rest) > 1 else f"\0{v.file_id}")
        return here, below

    @staticmethod
    def _container(oid: str, parent: str, title: str, count: int) -> str:
        return (
            f'<container id={attr(oid)} parentID={attr(parent)} restricted="1" searchable="0"'
            f' childCount="{count}"><dc:title>{text(title)}</dc:title>'
            "<upnp:class>object.container.storageFolder</upnp:class></container>"
        )

    def _item(self, v: Video, base: str) -> str:
        n = self.root_of(v.path)
        parent = self.folder_id(n, v.parent) if n is not None else "0"
        mime = mime_of(v.path) or "video/mpeg"
        length = self.duration(v.path, v.size, v.mtime_ns)
        dur = f" duration={attr(duration_text(length))}" if length else ""
        date = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(v.mtime_ns / 1e9)) if v.mtime_ns else ""
        return (
            f'<item id="v{v.file_id}" parentID={attr(parent)} restricted="1">'
            f"<dc:title>{text(v.title)}</dc:title><upnp:class>object.item.videoItem</upnp:class>"
            + (f"<dc:date>{date}</dc:date>" if date else "")
            + f'<upnp:albumArtURI dlna:profileID="JPEG_TN">{text(base)}/dlna/art/v{v.file_id}.jpg</upnp:albumArtURI>'
            + f'<res protocolInfo={attr(protocol_info(mime))} size="{v.size}"{dur}>'
            f"{text(base)}/dlna/media/v{v.file_id}{text(v.ext)}</res></item>"
        )

    def _titles(self) -> list[str]:
        """Each picked folder's name; two with the same name also show the folder they are in."""
        names = [os.path.basename(f) or f for f in self.folders]
        return [
            f"{name} ({os.path.basename(os.path.dirname(f)) or '/'})" if names.count(name) > 1 else name
            for name, f in zip(names, self.folders, strict=True)
        ]

    def _top(self) -> list[tuple[tuple, str]]:
        out = []
        for n, (folder, title) in enumerate(zip(self.folders, self._titles(), strict=True)):
            here, below = self._shape(folder, self.videos_below(folder))
            out.append(((0, natural(title)), self._container(f"d{n}", "0", title, len(here) + len(below))))
        return out

    def children(self, oid: str, base: str) -> list[str]:
        """The objects right in `oid`, folders first, each list in natural name order."""
        if oid == "0":
            return [xml for _key, xml in sorted(self._top(), key=lambda e: e[0])]
        n, folder = self.folder_of(oid)
        here, below = self._shape(folder, self.videos_below(folder))
        listed: list[tuple[tuple, str]] = []
        for name, kids in below.items():
            path = f"{folder}/{name}"
            if self.left_out(path):
                continue
            listed.append(((0, natural(name)), self._container(self.folder_id(n, path), oid, name, len(kids))))
        listed += [((1, natural(v.name)), self._item(v, base)) for v in here]
        return [xml for _key, xml in sorted(listed, key=lambda e: e[0])]

    def metadata(self, oid: str, base: str, top_title: str) -> str:
        """The object `oid` itself."""
        if oid == "0":
            return self._container("0", "-1", top_title, len(self.folders))
        m = _VIDEO_ID.match(oid or "")
        if m:
            v = self.video(int(m.group(1)))
            if not v:
                raise NoSuchObject(oid)
            return self._item(v, base)
        n, folder = self.folder_of(oid)
        here, below = self._shape(folder, self.videos_below(folder))
        if folder == self.folders[n]:
            return self._container(oid, "0", self._titles()[n], len(here) + len(below))
        parent = self.folder_id(n, os.path.dirname(folder))
        return self._container(oid, parent, os.path.basename(folder), len(here) + len(below))

    def browse(
        self, oid: str, flag: str, start: int, count: int, base: str, top_title: str = "Kiboto"
    ) -> tuple[str, int, int]:
        """(DIDL-Lite, number returned, total) for a Browse. Raises NoSuchObject or ValueError."""
        if start < 0 or count < 0:
            raise ValueError("negative index")
        if flag == "BrowseMetadata":
            return DIDL_OPEN + self.metadata(oid, base, top_title) + DIDL_CLOSE, 1, 1
        if flag != "BrowseDirectChildren":
            raise ValueError("unknown browse flag")
        everything = self.children(oid, base)
        page = everything[start : start + (min(count, MAX_PAGE) if count else MAX_PAGE)]
        return DIDL_OPEN + "".join(page) + DIDL_CLOSE, len(page), len(everything)

    def suggested(self, watched: list[str], limit: int = 40) -> list[dict[str, Any]]:
        """Folders worth offering in the picker: Kib's folders, then folders holding videos (index only)."""
        rows = self.rows(
            "SELECT parent_dir, COUNT(*) FROM indexed_files WHERE modality = 'video'"
            " GROUP BY parent_dir ORDER BY COUNT(*) DESC LIMIT ?",
            (400,),
        )
        counts: dict[str, int] = {}
        for parent, count in rows:
            parent = str(parent)
            if self.left_out(parent):
                continue
            for w in watched:
                if inside(parent, w):
                    counts[w] = counts.get(w, 0) + int(count)
        out = [{"path": w, "name": os.path.basename(w) or w, "videos": counts.get(w, 0)} for w in watched]
        for parent, count in rows:
            parent = str(parent)
            if len(out) >= limit:
                break
            if self.left_out(parent) or any(o["path"] == parent for o in out):
                continue
            out.append({"path": parent, "name": os.path.basename(parent) or parent, "videos": int(count)})
        return out[:limit]
