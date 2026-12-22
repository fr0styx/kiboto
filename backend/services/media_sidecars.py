"""
What lies next to a video: subtitle files, posters and fan art, a Kodi/Jellyfin .nfo, and the
next episode.

Only the video's own folder is listed (it is about to be read, so its disk is awake), plus a
Subs/ or Subtitles/ folder inside it and, for a "Season 2" folder, the show's folder above it.
Names are matched without regard to case. Listings are kept for a minute per folder version.

- Subtitles: name.srt, name.en.srt, name.English.forced.ass, Subs/name.*.srt, Subs/name/2_English.srt,
  and every file in Subs/ when the folder holds only this one video.
- Picture subtitles (picture_subtitles), found the same way: name.sup (Blu-ray PGS) and name.idx with
  its name.sub beside it (DVD VobSub; one entry per language the .idx lists).
- Art: name-poster.jpg, poster.jpg, folder.jpg, cover.jpg; name-fanart.jpg, fanart.jpg, backdrop.jpg;
  for an episode also the show's poster and fan art one folder up.
- Details: title, year, plot, season and episode from name.nfo / movie.nfo (tvshow.nfo above for the
  show), else read from the file name (media_organizer.parse_media_filename).
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any

from backend.logging_config import one_line
from backend.services import subtitles

logger = logging.getLogger("kiboto.media_sidecars")

VIDEO_EXTS = {
    ".mp4",
    ".m4v",
    ".mov",
    ".mkv",
    ".webm",
    ".avi",
    ".ts",
    ".m2ts",
    ".mts",
    ".wmv",
    ".mpg",
    ".mpeg",
    ".3gp",
    ".ogv",
}
ART_EXTS = (".jpg", ".jpeg", ".png", ".webp")
SUB_FOLDERS = {"subs", "subtitles", "sub"}
_SEASON_DIR = re.compile(r"^(season|staffel|saison|temporada|series)[ ._-]*\d+$|^s\d{1,2}$|^specials$", re.I)
_EPISODE = re.compile(r"[sS](\d{1,2})[ ._-]?[eE](\d{1,3})|(?<![a-z\d])(\d{1,2})x(\d{2,3})(?!\d)", re.I)
_TRAILING_YEAR = re.compile(r"^(.+?)(?:(?<![. _\-(\[])|(?<=^.))[. _\-(\[]++((?:19|20)\d\d)[)\]]?$")  # linear
_LIST_TTL = 60.0
_list_cache: dict[str, tuple[int, float, list[tuple[str, bool]]]] = {}
_list_lock = threading.Lock()

# a few names people put in subtitle file names, to the code browsers use for a track's language
LANG_NAMES = {
    "english": "en",
    "eng": "en",
    "german": "de",
    "deutsch": "de",
    "ger": "de",
    "deu": "de",
    "french": "fr",
    "francais": "fr",
    "fre": "fr",
    "fra": "fr",
    "spanish": "es",
    "espanol": "es",
    "spa": "es",
    "italian": "it",
    "ita": "it",
    "dutch": "nl",
    "nld": "nl",
    "dut": "nl",
    "portuguese": "pt",
    "por": "pt",
    "brazilian": "pt-BR",
    "russian": "ru",
    "rus": "ru",
    "japanese": "ja",
    "jpn": "ja",
    "chinese": "zh",
    "chi": "zh",
    "zho": "zh",
    "korean": "ko",
    "kor": "ko",
    "polish": "pl",
    "pol": "pl",
    "swedish": "sv",
    "swe": "sv",
    "danish": "da",
    "dan": "da",
    "norwegian": "no",
    "nor": "no",
    "finnish": "fi",
    "fin": "fi",
    "turkish": "tr",
    "tur": "tr",
    "arabic": "ar",
    "ara": "ar",
    "hebrew": "he",
    "heb": "he",
    "czech": "cs",
    "cze": "cs",
    "ces": "cs",
    "greek": "el",
    "gre": "el",
    "ell": "el",
    "hungarian": "hu",
    "hun": "hu",
}
_FLAGS = {"forced", "sdh", "cc", "hi", "default", "full", "signs"}


def listing(folder: str) -> list[tuple[str, bool]]:
    """(name, is_folder) for every entry of `folder`, kept for a minute per folder version."""
    try:
        version = os.stat(folder).st_mtime_ns
    except OSError:
        return []
    now = time.monotonic()
    with _list_lock:
        hit = _list_cache.get(folder)
        if hit and hit[0] == version and now - hit[1] < _LIST_TTL:
            return hit[2]
    try:
        with os.scandir(folder) as it:
            entries = [(e.name, e.is_dir(follow_symlinks=False)) for e in it if not e.name.startswith(".")]
    except OSError:
        logger.debug("Could not list %s", one_line(folder), exc_info=True)
        return []
    with _list_lock:
        if len(_list_cache) > 256:
            _list_cache.clear()
        _list_cache[folder] = (version, now, entries)
    return entries


def _files(folder: str) -> list[str]:
    return [n for n, is_dir in listing(folder) if not is_dir]


def _folders(folder: str) -> list[str]:
    return [n for n, is_dir in listing(folder) if is_dir]


def _videos(folder: str) -> list[str]:
    return [n for n in _files(folder) if os.path.splitext(n)[1].lower() in VIDEO_EXTS]


# --- subtitles --------------------------------------------------------------------------------


def _language_and_label(tokens: list[str]) -> tuple[str, str]:
    lang = ""
    for tok in tokens:
        low = tok.lower()
        if low in LANG_NAMES:
            lang = LANG_NAMES[low]
            break
        if re.fullmatch(r"[a-z]{2}([-_][a-z]{2})?", low) and low not in _FLAGS:
            lang = low.replace("_", "-")
            break
    label = " ".join(t for t in tokens if t).strip()
    return lang, label


def _sidecar(folder: str, name: str, tokens: list[str]) -> dict[str, Any]:
    lang, label = _language_and_label(tokens)
    return {
        "path": os.path.join(folder, name),
        "language": lang,
        "label": label,
        "format": subtitles.format_of(name),
        "forced": any(t.lower() == "forced" for t in tokens),
    }


def _tokens(stem: str) -> list[str]:
    stem = re.sub(r"^\d+[_ .-]+", "", stem)  # "2_English" -> "English"
    return [t for t in re.split(r"[._\s\-\[\]()]+", stem) if t]


def _beside(video: str, exts: Any) -> list[tuple[str, str, list[str]]]:
    """(folder, name, tokens) of each file with one of `exts` that belongs to the video: next to it
    and named after it, or in a Subs/ folder (every file there when the folder holds only this video)."""
    folder, name = os.path.split(video)
    base = os.path.splitext(name)[0].lower()
    found: list[tuple[str, str, list[str]]] = []

    def take(where: str, every: bool) -> None:
        for n in sorted(_files(where), key=str.lower):
            stem, ext = os.path.splitext(n)
            if ext.lower() not in exts:
                continue
            low = stem.lower()
            if low == base or low.startswith(base + "."):
                found.append((where, n, _tokens(stem[len(base) :])))
            elif every:
                found.append((where, n, _tokens(stem)))

    take(folder, False)
    only_video = len(_videos(folder)) == 1
    for sub in _folders(folder):
        if sub.lower() not in SUB_FOLDERS:
            continue
        inner = os.path.join(folder, sub)
        take(inner, only_video)
        for deeper in _folders(inner):
            if deeper.lower() == base:
                take(os.path.join(inner, deeper), True)
    return found


def sidecar_subtitles(video: str) -> list[dict[str, Any]]:
    return [_sidecar(where, n, tokens) for where, n, tokens in _beside(video, subtitles.FORMATS)]


# --- picture subtitles in files ---------------------------------------------------------------

PICTURE_FORMATS = {".sup": "pgs", ".idx": "vobsub"}
MAX_IDX_BYTES = 1024 * 1024  # an .idx is a short text: its header and one line per subtitle
_IDX_ID = re.compile(r"^id:\s*([A-Za-z]{2,3})?\s*,\s*index:\s*(\d+)", re.I)


def idx_tracks(path: str) -> list[tuple[int, str]]:
    """(stream, language) of each track of a VobSub .idx that holds subtitles: FFmpeg makes a stream
    of every "id:" line, in order, also of one without subtitles ("" for a track without a language);
    [] when the file can't be read."""
    try:
        with open(path, "rb") as f:
            text = f.read(MAX_IDX_BYTES).decode("latin-1")
    except OSError:
        logger.debug("Unreadable .idx %s", one_line(path), exc_info=True)
        return []
    tracks: list[tuple[str, int]] = []  # (language, subtitles)
    for line in text.splitlines():
        m = _IDX_ID.match(line.strip())
        if m:
            tracks.append(((m.group(1) or "").lower(), 0))
        elif tracks and line.startswith("timestamp:"):
            tracks[-1] = (tracks[-1][0], tracks[-1][1] + 1)
    return [(n, lang) for n, (lang, count) in enumerate(tracks) if count]


def picture_subtitles(video: str) -> list[dict[str, Any]]:
    """Picture subtitle files that belong to the video: {path, language, label, format (pgs or vobsub),
    forced, track}. A .idx counts only with its .sub beside it; each of its languages is an entry."""
    out: list[dict[str, Any]] = []
    for where, n, tokens in _beside(video, PICTURE_FORMATS):
        stem, ext = os.path.splitext(n)
        fmt = PICTURE_FORMATS[ext.lower()]
        lang, label = _language_and_label(tokens)
        entry = {
            "path": os.path.join(where, n),
            "language": lang,
            "label": label,
            "format": fmt,
            "forced": any(t.lower() == "forced" for t in tokens),
            "track": 0,
        }
        if fmt == "pgs":
            out.append(entry)
            continue
        if (stem + ".sub").lower() not in {f.lower() for f in _files(where)}:
            continue  # the pictures are in the .sub; an .idx alone shows nothing
        for track, own in idx_tracks(entry["path"]):
            code = LANG_NAMES.get(own, own) if own else ""
            # the .idx says each track's language; the file name only when it says none
            out.append({**entry, "track": track, "language": code or lang, "label": label})
    return out


# --- art and .nfo -----------------------------------------------------------------------------


def _pick(folder: str, stems: list[str]) -> str | None:
    by_lower = {n.lower(): n for n in _files(folder)}
    for stem in stems:
        for ext in ART_EXTS:
            hit = by_lower.get(stem.lower() + ext)
            if hit:
                return os.path.join(folder, hit)
    return None


def show_folder(folder: str) -> str | None:
    """The show's folder when the video sits in a season folder ("Season 2", "S02", "Specials")."""
    return os.path.dirname(folder) if _SEASON_DIR.match(os.path.basename(folder)) else None


def local_art(video: str) -> dict[str, str | None]:
    """{"poster": path or None, "backdrop": path or None} from picture files next to the video."""
    folder, name = os.path.split(video)
    base = os.path.splitext(name)[0]
    poster = _pick(folder, [f"{base}-poster", f"{base}-cover", "poster", "folder", "cover"])
    backdrop = _pick(folder, [f"{base}-fanart", f"{base}-backdrop", "fanart", "backdrop", "background"])
    show = show_folder(folder)
    if show:
        season = re.search(r"\d+", os.path.basename(folder))
        stems = ([f"season{int(season.group()):02d}-poster"] if season else []) + ["poster", "folder", "cover"]
        poster = poster or _pick(show, stems)
        backdrop = backdrop or _pick(show, ["fanart", "backdrop", "background"])
    return {"poster": poster, "backdrop": backdrop}


MAX_NFO_BYTES = 512 * 1024


def _nfo_fields(path: str) -> dict[str, Any]:
    import xml.etree.ElementTree as ET  # noqa: S405 (local files; entity expansion is limited by expat)

    try:
        if os.path.getsize(path) > MAX_NFO_BYTES:
            return {}
        with open(path, "rb") as f:
            raw = f.read()
        start = raw.find(b"<")
        root = ET.fromstring(raw[start:] if start > 0 else raw)  # noqa: S314
    except (OSError, ET.ParseError, ValueError):
        logger.debug("Unreadable .nfo %s", one_line(path), exc_info=True)
        return {}

    def text(tag: str) -> str:
        el = root.find(tag)
        return (el.text or "").strip() if el is not None and el.text else ""

    out: dict[str, Any] = {"kind": root.tag}
    for tag in ("title", "plot", "showtitle", "originaltitle"):
        if text(tag):
            out[tag] = text(tag)
    year = text("year") or text("premiered")[:4] or text("aired")[:4]
    if year.isdigit():
        out["year"] = int(year)
    for tag in ("season", "episode"):
        if text(tag).isdigit():
            out[tag] = int(text(tag))
    return out


def _nfo_for(video: str) -> dict[str, Any]:
    folder, name = os.path.split(video)
    base = os.path.splitext(name)[0].lower()
    by_lower = {n.lower(): n for n in _files(folder)}
    own = by_lower.get(base + ".nfo") or (by_lower.get("movie.nfo") if len(_videos(folder)) == 1 else None)
    fields = _nfo_fields(os.path.join(folder, own)) if own else {}
    show = show_folder(folder) or (folder if "tvshow.nfo" in by_lower else None)
    if show and "showtitle" not in fields:
        show_files = {n.lower(): n for n in _files(show)}
        if "tvshow.nfo" in show_files:
            title = _nfo_fields(os.path.join(show, show_files["tvshow.nfo"])).get("title")
            if title:
                fields["showtitle"] = title
    return fields


def parsed_name(video: str) -> dict[str, Any]:
    """Title, year, season and episode read from the file name."""
    from backend.services.media_organizer import parse_media_filename

    base = os.path.splitext(os.path.basename(video))[0]
    parsed = parse_media_filename(base + ".mkv")  # the parser only reads names it knows the type of
    out = {k: parsed.get(k) for k in ("title", "year", "season", "episode", "media_type")}
    if out["media_type"] == "movie" and not out["year"]:
        m = _TRAILING_YEAR.match(base)  # "Film.2019" or "Film (2019)": the year at the very end
        if m:
            from backend.services.media_organizer import clean_title

            out["title"], out["year"] = clean_title(m.group(1)), int(m.group(2))
    return out


def details(video: str) -> dict[str, Any]:
    """{title, year, plot, season, episode, show} from the .nfo, else from the file name."""
    nfo = _nfo_for(video)
    name = parsed_name(video)
    episode = nfo.get("episode") or name.get("episode")
    show = nfo.get("showtitle") or (name.get("title") if name.get("media_type") == "tv" else None)
    title = nfo.get("title") or (show if episode else name.get("title"))
    return {
        "title": title or os.path.splitext(os.path.basename(video))[0],
        "year": nfo.get("year") or name.get("year"),
        "plot": nfo.get("plot") or "",
        "season": nfo.get("season") or name.get("season"),
        "episode": episode,
        "show": show,
        "source": "nfo" if nfo.get("title") or nfo.get("plot") else "name",
    }


# --- what comes next --------------------------------------------------------------------------


def _natural(name: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def episode_of(name: str) -> tuple[int, int] | None:
    m = _EPISODE.search(name)
    if not m:
        return None
    s, e = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    return int(s), int(e)


def _season_folders(show: str) -> list[tuple[int, str]]:
    out = []
    for n in _folders(show):
        if _SEASON_DIR.match(n):
            num = re.search(r"\d+", n)
            out.append((int(num.group()) if num else 0, os.path.join(show, n)))
    return sorted(out)


def _first_episode(folder: str, season: int) -> str | None:
    eps = sorted((ep, n) for n in _videos(folder) if (ep := episode_of(n)) and ep[0] == season)
    return os.path.join(folder, eps[0][1]) if eps else None


def next_item(video: str) -> dict[str, Any] | None:
    """The next episode (SxxEyy, across season folders), else the next video in the folder by name."""
    folder, name = os.path.split(video)
    here = episode_of(name)
    if here:
        season, ep = here
        later = sorted(
            (e, n) for n in _videos(folder) if (e := episode_of(n)) and e[0] == season and e[1] > ep and n != name
        )
        if later:
            return {"path": os.path.join(folder, later[0][1]), "reason": "episode"}
        show = show_folder(folder)
        if show:
            for num, path in _season_folders(show):
                if num > season:
                    first = _first_episode(path, num)
                    if first:
                        return {"path": first, "reason": "season"}
        else:
            nxt = sorted((e, n) for n in _videos(folder) if (e := episode_of(n)) and e[0] == season + 1)
            if nxt:
                return {"path": os.path.join(folder, nxt[0][1]), "reason": "season"}
    names = sorted(_videos(folder), key=_natural)
    if name in names:
        i = names.index(name)
        if i + 1 < len(names):
            return {"path": os.path.join(folder, names[i + 1]), "reason": "folder"}
    return None
