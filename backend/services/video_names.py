"""What a video is, read from its path alone: a film, a TV episode or a home video, with its title,
year, show, season and episode (Videos sections, P1-2).

Pure: nothing is opened or listed, so it can run over every row of Kib's index in memory without
waking a drive. The order of the guess:

1. a folder override an administrator set ("This folder holds films / TV shows / home videos");
2. an episode: S01E02 or 1x02 in the name, or a "Season 2" / "Specials" folder;
3. a home video: phone and camera names (VID_20240512_…, PXL_…, IMG_1234.MOV, GOPR…), a date as
   the name, or a DCIM / Camera / Home videos folder;
4. a film: "Title (2019)" or "Title.2019.1080p", a .nfo next to it in Kib's index (movie.nfo or
   the video's own name), or a Movies / Films folder; a year alone ("Emma birthday 2019") is not
   enough (FM-10);
5. anything else is a home video (camera clips and the like rarely carry a year).

A home video also says why it is one (`home_by`): "folder" (an administrator marked its folder as
home videos), "homedir" (it is under a DCIM / Camera / Home videos folder) or "guess" (a camera
name, a date in the name, or nothing else fitted). Only the first two are the household's own word:
age limits (video_ratings.py) treat a guessed home video like any other video.

A tvshow.nfo in the index beside the video or one folder up makes it an episode too.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection
from typing import Any

KINDS = ("film", "episode", "home")
HOME_SURE = ("folder", "homedir")  # home videos the household itself marked (not a name guess)
OVERRIDES = {"films": "film", "shows": "episode", "home": "home"}  # the admin's words -> a kind

_FILM_DIRS = {"movies", "movie", "films", "film", "filme", "kino", "películas", "peliculas", "cine", "cinema", "电影"}
_HOME_DIRS = {
    "dcim",
    "camera",
    "camera roll",
    "home videos",
    "home video",
    "homevideos",
    "family videos",
    "heimvideos",
    "familienvideos",
    "vidéos perso",
    "videos caseros",
    "家庭视频",
    "phone uploads",  # photo_settings.PHONE_UPLOADS: Kiboto's own uploader is a person's camera folder (FM-9)
}
_SHOW_DIRS = {"tv", "tv shows", "shows", "series", "serien", "séries", "电视剧"}
_CAMERA_NAME = re.compile(
    r"^(?:vid|pxl|img|mvi|mov|dsc|dji|gopr|gh\d{2}|gx\d{2}|mah|m2u|mvc|c\d{4}|screen[ _-]?recording|signal)[ _-]?\d",
    re.I,
)
_DATE_NAME = re.compile(r"(?<!\d)((?:19|20)\d\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)")
# the season folders media_sidecars knows (its next-episode search walks the same ones)
_SEASON_DIR = re.compile(r"^(season|staffel|saison|temporada|series)[ ._-]*\d+$|^s\d{1,2}$|^specials$", re.I)
_CAMERA_EXTS = {".mts", ".m2ts", ".3gp", ".mod", ".tod"}
_BRACKET_YEAR = re.compile(r"[(\[](?:19|20)\d\d[)\]]")
# Names come from requests too, so no pattern here may take quadratic time on a long one: a
# separator run is entered only at its start ((?<!...)) and never given back (*+, ++).
_DOTTED_YEAR = re.compile(r"^(?:\.[^\s_.]*|[^\s_.]+)\.[^\s_]*(?:19|20)\d\d(?:\.|$)")  # up to its first dot
_FOLDER_YEAR = re.compile(r"^(.*?)(?<![ ._-])[ ._-]*+[(\[]((?:19|20)\d\d)[)\]]\s*$")
_EP_REST = re.compile(r"(?:[sS]\d{1,2}[ ._-]?[eE]\d{1,3}(?:[-eE]+\d{1,3})?|(?<![a-z\d])\d{1,2}x\d{2,3})(.*)$", re.I)
_LEADING_NUMBER = re.compile(r"^(?:e|ep|episode)?[ ._-]*(\d{1,3})(?![\dx])[ ._-]*(.*)$", re.I)
_QUALITY = re.compile(
    r"\b(2160p|1080p|720p|480p|4k|uhd|x264|x265|h\.?26[45]|hevc|av1|bluray|remux|web-?dl|webrip|hdtv|aac|ac3|dts)\b.*",
    re.I,
)


def _parts(path: str) -> list[str]:
    return [p for p in str(path or "").split("/") if p]


def _clean(title: str) -> str:
    from backend.services.media_organizer import clean_title

    return clean_title(title)


def show_key(name: str) -> str:
    """The key that merges a show's episodes across folders and name spellings."""
    return re.sub(r"[\W_]+", "", str(name or "").lower())


def folder_title(name: str) -> tuple[str, int | None]:
    """A show or film folder's name without its year: "Show (2019)" -> ("Show", 2019)."""
    m = _FOLDER_YEAR.match(name or "")
    if m and m.group(1).strip():
        return _clean(m.group(1)), int(m.group(2))
    return _clean(name or ""), None


def _season_dir(name: str) -> int | None:
    """The season of a "Season 2" / "Staffel 2" / "S02" folder (0 for Specials), else None."""
    if not _SEASON_DIR.match(name or ""):
        return None
    if name.lower() == "specials":
        return 0
    num = re.search(r"\d+", name)
    return int(num.group()) if num else None


def _episode_title(stem: str) -> str:
    m = _EP_REST.search(stem)
    if not m:
        return ""
    rest = _QUALITY.sub("", m.group(1)).strip(" ._-[]()")
    rest = _clean(rest) if rest else ""
    return "" if len(rest) <= 2 or rest.isdigit() else rest


def home_date(name: str) -> tuple[int, int] | None:
    """(year, month) from a phone or camera name such as VID_20240512_101500.mp4, else None."""
    m = _DATE_NAME.search(name or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


_TIME_AFTER = re.compile(r"^[ _.T-]?([01]\d|2[0-3])[-_.]?([0-5]\d)(?:[-_.]?[0-5]\d)?(?!\d)")


def home_taken(name: str, mtime: float | None = None) -> str:
    """When a home video was taken, as an ISO day ("2024-05-12") or minute ("2024-05-12T10:15"):
    the date and time in a phone or camera name, else the file's date (UTC); '' when neither."""
    stem = os.path.splitext(name or "")[0]
    m = _DATE_NAME.search(stem)
    if m:
        day = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        at = _TIME_AFTER.match(stem[m.end() :])
        return f"{day}T{at.group(1)}:{at.group(2)}" if at else day
    if not mtime:
        return ""
    import time

    return time.strftime("%Y-%m-%d", time.gmtime(mtime))


def machine_named(name: str) -> bool:
    """Whether a file name is one a phone or camera made up (VID_…, PXL_…, a bare date), not a
    title a person gave: such a home video is called by its date instead."""
    stem = os.path.splitext(name or "")[0]
    if _CAMERA_NAME.match(stem):
        return True
    m = _DATE_NAME.search(stem)
    return bool(m) and len(re.sub(r"[\W\d_]", "", stem.replace(m.group(0), ""))) <= 3


def _override_for(parts: list[str], overrides: dict[str, str] | None) -> str | None:
    """The nearest folder override above the video (its own folder first)."""
    if not overrides:
        return None
    for i in range(len(parts) - 1, 0, -1):
        hit = overrides.get("/" + "/".join(parts[:i]))
        if hit in OVERRIDES:
            return OVERRIDES[hit]
    return None


def _episode(parts: list[str], stem: str, forced: bool = False) -> dict[str, Any] | None:
    from backend.services.media_sidecars import episode_of

    folder = parts[-2] if len(parts) >= 2 else ""
    season_dir = _season_dir(folder)
    numbers = episode_of(stem)
    if not numbers and season_dir is None and not forced:
        return None
    if season_dir is not None and len(parts) >= 3:
        show, year = folder_title(parts[-3])
    else:
        from backend.services.media_sidecars import parsed_name

        parsed = parsed_name("/x/" + stem + ".mkv")
        named = parsed.get("title") if parsed.get("media_type") == "tv" else ""
        show, year = (named, parsed.get("year")) if named and named != "Unknown TV Show" else folder_title(folder)
    season = numbers[0] if numbers else (season_dir if season_dir is not None else 1)
    episode, title = (numbers[1], _episode_title(stem)) if numbers else (None, "")
    lead = None if numbers else _LEADING_NUMBER.match(stem)  # "01 - Pilot" in a season folder
    if lead:
        episode, title = int(lead.group(1)), _clean(lead.group(2)) if lead.group(2).strip() else ""
    return {
        "kind": "episode",
        "show": show or folder,
        "show_key": show_key(show or folder),
        "year": year,
        "season": season,
        "episode": episode,
        "title": title,
    }


def _under(parts: list[str], names: set[str]) -> bool:
    return any(p.lower() in names for p in parts[:-1])


def _film(parts: list[str], stem: str) -> dict[str, Any]:
    from backend.services.media_sidecars import parsed_name

    parsed = parsed_name("/x/" + stem + ".mkv")
    title, year = parsed.get("title") or stem, parsed.get("year")
    if not year and len(parts) >= 2:  # "Film (2019)/film.mkv": the folder carries the year
        folder, folder_year = folder_title(parts[-2])
        if folder_year and show_key(folder) and show_key(folder) in show_key(title) + show_key(stem):
            title, year = folder, folder_year
    return {"kind": "film", "title": title, "year": year}


def _film_named(parts: list[str], stem: str, year: int) -> bool:
    """More than a year in the name says film (FM-10): the year in brackets ("Title (2019)"), a
    release tag ("1080p", "BluRay"), a release-style name with dots ("Title.2019"), or a folder
    named with the same year ("Title (2019)/title.mkv"). A year alone, as in "Emma birthday 2019",
    is a home video's name as often as a film's."""
    if _BRACKET_YEAR.search(stem) or _QUALITY.search(stem) or _DOTTED_YEAR.search(stem):
        return True
    return len(parts) >= 2 and folder_title(parts[-2])[1] == year


def classify(
    path: str, overrides: dict[str, str] | None = None, nfo: Collection[str] | None = None, mtime: float | None = None
) -> dict[str, Any]:
    """{kind, title, year, show, show_key, season, episode, month, home_by} for one video path.

    `overrides` maps folder paths to "films" / "shows" / "home"; `nfo` holds the paths of the .nfo
    files Kib's index knows (lower case); `mtime` dates a home video that has no date in its name."""
    parts = _parts(path)
    name = parts[-1] if parts else ""
    stem, ext = os.path.splitext(name)
    nfo = nfo or ()
    folder = "/" + "/".join(parts[:-1])
    forced = _override_for(parts, overrides)
    out: dict[str, Any] | None = None
    if forced == "episode":
        out = _episode(parts, stem, forced=True)
    elif forced == "film":
        out = _film(parts, stem)
    elif forced is None:
        tvshow = f"{folder}/tvshow.nfo".lower() in nfo or f"{os.path.dirname(folder)}/tvshow.nfo".lower() in nfo
        out = _episode(parts, stem, forced=tvshow)
        if out is None and not (_CAMERA_NAME.match(stem) or home_date(stem) or _under(parts, _HOME_DIRS)):
            own_nfo = f"{folder}/{stem}.nfo".lower() in nfo or f"{folder}/movie.nfo".lower() in nfo
            film = _film(parts, stem)
            named = bool(film["year"]) and _film_named(parts, stem, film["year"])
            if named or own_nfo or (_under(parts, _FILM_DIRS) and ext.lower() not in _CAMERA_EXTS):
                out = film
            elif _under(parts, _SHOW_DIRS) and len(parts) >= 3:
                out = _episode(parts, stem, forced=True)
    if out is None:
        home_by = "folder" if forced == "home" else "homedir" if _under(parts, _HOME_DIRS) else "guess"
        out = {"kind": "home", "title": stem or name, "home_by": home_by}
        when = home_date(stem)
        if when is None and mtime:
            import time

            t = time.gmtime(mtime)
            when = (t.tm_year, t.tm_mon)
        out["month"] = f"{when[0]:04d}-{when[1]:02d}" if when else ""
    return out
