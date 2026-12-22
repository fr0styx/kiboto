"""Age limits per person for Videos (Videos P2), on top of folder permissions, which stay the main
control. An administrator gives a person a limit: a country's rating system and the highest rating
they may watch ("PG-13" in the United States, "12" in Germany). Nobody has a limit until then.

A film's or show's rating comes from TMDb (video_meta.py, with the household key); an episode has
its show's. Home videos always show: they have no rating to judge (TMDb is asked only about films
and episodes) and folder permissions decide who sees them. Only home videos the household itself
marked count: in Kib's index, and in a folder an administrator marked as home videos or a DCIM /
Camera / Home videos folder (video_names `home_by`). A home video guessed from the file name alone
(a camera name, a date, or nothing else fitted) is judged like any other video. Any video with no
known rating (no key, no match, or not in Kib's index) is hidden from a person with a limit, unless
the administrator ticked "allow videos without a rating" for them. The check
runs on the server for everything Videos lists or plays: sections, Home's rows, search, a show's
page, lists, Continue watching, a detail page, the next episode, and the player's routes.

Kept in data/videos_ratings.json: {"people": {name: {"country", "max_age", "unrated"}}}.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from typing import Any

from backend.fsutil import atomic_write_json, locked_json, read_json, read_json_cached
from backend.services import index_age_limit

# Each country's ratings with the youngest age they suit; the film ratings are the choices an
# administrator picks from, the TV ones are only read.
FILM: dict[str, list[tuple[str, int]]] = {
    "US": [("G", 0), ("PG", 8), ("PG-13", 13), ("R", 17), ("NC-17", 18)],
    "GB": [("U", 0), ("PG", 8), ("12A", 12), ("15", 15), ("18", 18)],
    "DE": [("0", 0), ("6", 6), ("12", 12), ("16", 16), ("18", 18)],
    "FR": [("U", 0), ("10", 10), ("12", 12), ("16", 16), ("18", 18)],
    "ES": [("A", 0), ("7", 7), ("12", 12), ("16", 16), ("18", 18)],
}
TV: dict[str, list[tuple[str, int]]] = {
    "US": [("TV-Y", 0), ("TV-G", 0), ("TV-Y7", 7), ("TV-Y7-FV", 7), ("TV-PG", 10), ("TV-14", 14), ("TV-MA", 17)],
    "GB": [("R18", 18), ("12", 12)],
    "FR": [("TP", 0), ("U", 0)],
    "ES": [("APTA", 0), ("TP", 0), ("AI", 0), ("10", 10), ("13", 13)],
}
COUNTRIES = tuple(FILM)
_LEADING_AGE = re.compile(r"^(\d{1,2})(?!\d)")
_UNRATED = {"", "NR", "UR", "UNRATED", "NOT RATED", "N/A", "-"}


def _file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "videos_ratings.json")


def choices() -> dict[str, list[dict[str, Any]]]:
    """The ratings an administrator can pick from, per country: [{rating, age}]."""
    return {c: [{"rating": r, "age": a} for r, a in FILM[c]] for c in COUNTRIES}


def age_of(cert: str, country: str) -> int | None:
    """The youngest age a rating suits (None for "not rated" or one Kiboto doesn't know)."""
    c = str(cert or "").strip().upper()
    if c in _UNRATED:
        return None
    for table in (FILM, TV):
        for rating, age in table.get(country.upper(), []):
            if rating.upper() == c:
                return age
    m = _LEADING_AGE.match(c.lstrip("+"))
    return int(m.group(1)) if m and int(m.group(1)) <= 21 else None


def age_for(certs: dict[str, str], country: str) -> int | None:
    """A title's age for a person's country; when that country has no rating for it, the strictest
    of the other countries' ratings Kiboto knows. None when no rating is known."""
    own = age_of(certs.get(country, ""), country) if certs.get(country) else None
    if own is not None:
        return own
    ages = [a for c, cert in certs.items() if (a := age_of(cert, c)) is not None]
    return max(ages) if ages else None


def shown(certs: dict[str, str], country: str) -> str | None:
    """The rating a card shows: the chosen country's, else the United States', else none."""
    for c in (country, "US"):
        if certs.get(c) and age_of(certs[c], c) is not None:
            return certs[c]
    return None


def _all() -> dict[str, dict[str, Any]]:
    data = read_json_cached(_file(), {}) or {}
    people = data.get("people") if isinstance(data, dict) else None
    return people if isinstance(people, dict) else {}


def limit_for(username: str) -> dict[str, Any] | None:
    """A person's limit {country, max_age, unrated}, or None for no limit."""
    lim = _all().get(str(username or "").lower())
    if not isinstance(lim, dict) or lim.get("country") not in COUNTRIES or not isinstance(lim.get("max_age"), int):
        return None
    return {"country": lim["country"], "max_age": lim["max_age"], "unrated": bool(lim.get("unrated"))}


def own_limit(username: str) -> dict[str, Any] | None:
    """A person's own limit as their Video settings show it: {country, max_age, rating, unrated}, the
    rating being the country's film rating for that age ("PG-13"); None for no limit."""
    lim = limit_for(username)
    if lim is None:
        return None
    names = [r for r, a in FILM.get(lim["country"], []) if a == lim["max_age"]]
    return {**lim, "rating": names[0] if names else f"{lim['max_age']}+"}


def limits() -> dict[str, dict[str, Any]]:
    return {name: lim for name in _all() if (lim := limit_for(name))}


def set_limit(username: str, country: str | None, max_age: int | None, unrated: bool = False) -> dict[str, Any] | None:
    """Sets a person's limit; country or max_age None removes it. Returns the limit now in force."""
    name = str(username or "").lower()
    if country is not None and (country not in COUNTRIES or max_age not in {a for _r, a in FILM[country]}):
        raise ValueError("Not a rating of that country")
    with locked_json(_file()):
        data = read_json(_file(), {}) or {}
        saved = data.get("people") if isinstance(data, dict) else None
        people: dict[str, Any] = dict(saved) if isinstance(saved, dict) else {}
        if country is None or max_age is None:
            people.pop(name, None)
        else:
            people[name] = {"country": country, "max_age": int(max_age), "unrated": bool(unrated)}
        atomic_write_json(_file(), {"people": people})
    return limit_for(name)


def forget_person(username: str) -> None:
    """A deleted account's limit goes with it."""
    if str(username or "").lower() in _all():
        set_limit(username, None, None)


def gate(username: str) -> Callable[[dict[str, Any]], bool] | None:
    """For a person with a limit, a check of an entry or item (True: they may see it); None for
    everyone else, so their lists cost nothing more."""
    lim = limit_for(username)
    if lim is None:
        return None
    from backend.services import video_meta, video_names

    def ok(e: dict[str, Any]) -> bool:
        if e.get("kind") == "home" and e.get("home_by") in video_names.HOME_SURE and e.get("indexed") is True:
            return True  # a home video the household marked, in the index: folder permissions decide
        return _fits(lim, video_meta.certs_for(e))

    return ok


def _fits(lim: dict[str, Any], certs: dict[str, str]) -> bool:
    age = age_for(certs, lim["country"])
    return lim["unrated"] if age is None else age <= lim["max_age"]


def path_check(username: str) -> Callable[[str], bool] | None:
    """For a person with a limit, a check of a video path (True: they may play it); None for
    everyone else. Decided from Kib's index alone, so no drive is read or woken. Videos not in the
    index have no rating, so they follow "allow videos without a rating"."""
    check = gate(username)
    if check is None:
        return None
    from backend.services import video_catalog, video_names

    def ok(path: str) -> bool:
        entry = video_catalog.by_path(path) or {
            "path": path,
            "name": os.path.basename(path),
            **video_names.classify(path, video_catalog.folder_kinds()),
            "indexed": False,  # a guess from the file name alone never counts as a home video
        }
        return check(entry)

    return ok


def allows_path(username: str, path: str) -> bool:
    """Whether a person may play this video (the player's routes and the Files downloads)."""
    check = path_check(username)
    return check is None or check(path)


def allows_title(username: str, tid: str) -> bool:
    """Whether a person may see the pictures TMDb gave for a title (by its id in Kiboto's cache)."""
    lim = limit_for(username)
    if lim is None:
        return True
    from backend.services import video_meta

    return _fits(lim, video_meta.certs_by_id(tid))


SIDECAR_EXTS = (".srt", ".vtt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".nfo")  # a video's subtitles and details


def videos_by_folder() -> dict[str, list[str]]:
    """The videos of Kib's index, by folder (no drive is read)."""
    from backend.services import video_catalog

    out: dict[str, list[str]] = {}
    for e in video_catalog.entries():
        out.setdefault(os.path.dirname(e["path"]), []).append(e["path"])
    return out


def sidecar_video(path: str, by_folder: dict[str, list[str]] | None = None) -> str | None:
    """The video a subtitle or .nfo file belongs to, judged as that video (FM-20): in the same folder,
    the video's name the start of its own ("Film.en.srt" is "Film.mkv"'s), or a folder's one video
    for its movie.nfo. None when it is no sidecar or no such video is in the index."""
    stem, ext = os.path.splitext(os.path.basename(path))
    if ext.lower() not in SIDECAR_EXTS:
        return None
    videos = (videos_by_folder() if by_folder is None else by_folder).get(os.path.dirname(path), [])
    named = [v for v in videos if stem == (vs := os.path.splitext(os.path.basename(v))[0]) or stem.startswith(vs + ".")]
    if named:
        return max(named, key=len)
    return videos[0] if stem.lower() == "movie" and len(videos) == 1 else None


# archives and disc images (longest first, so "x.tar.gz" loses ".tar.gz", not ".gz")
PACKED_EXTS = tuple(
    sorted(
        (".zip", ".rar", ".7z", ".tar", ".tgz", ".tbz2", ".txz", ".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst")
        + (".gz", ".bz2", ".xz", ".zst", ".iso", ".img", ".nrg", ".mdf"),
        key=len,
        reverse=True,
    )
)


def packed_video(path: str) -> str | None:
    """For an archive or disc image whose own name reads as a film or an episode ("Film (2010).iso",
    one in a Films folder), the video path that name stands for, to judge it as that video (FM-8);
    None for any other file. No drive is read: only the name and the folder's kind decide, so an
    archive named like anything else is left to folder permissions."""
    name = os.path.basename(str(path or ""))
    ext = next((e for e in PACKED_EXTS if name.lower().endswith(e)), "")
    if not ext or len(name) == len(ext):
        return None
    from backend.services import video_catalog, video_names

    stand_in = os.path.join(os.path.dirname(path), name[: -len(ext)] + ".mkv")
    kind = video_names.classify(stand_in, video_catalog.folder_kinds()).get("kind")
    return stand_in if kind in ("film", "episode") else None


def principal_check(principal: Any) -> Callable[[str], bool] | None:
    """Kib's search and chat (OS9-FILESMEDIA-17): for a person with a limit, path -> whether they may
    see it, a video as the player decides and anything else always; None for everyone else. A limit
    that can't be read hides videos rather than showing them."""
    if principal is None or getattr(principal, "is_system", False):
        return None
    from backend.services import video_library

    try:
        check = path_check(getattr(principal, "username", "") or "")
    except (OSError, ValueError, KeyError, TypeError):
        logging.getLogger("kiboto.video_ratings").debug("age limit unreadable", exc_info=True)
        return lambda path: not video_library.is_video(path)
    if check is None:
        return None
    folders: list[dict[str, list[str]]] = []  # read once, at the first sidecar

    def ok(path: str) -> bool:
        if video_library.is_video(path):
            return check(path)
        if os.path.splitext(path)[1].lower() not in SIDECAR_EXTS:
            return True
        if not folders:
            folders.append(videos_by_folder())
        video = sidecar_video(path, folders[0])
        return video is None or check(video)

    return ok


index_age_limit.check_for = principal_check
