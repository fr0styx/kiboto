"""Photo settings: each person's own ("For me") and the household's ("Household", administrators).

For me: how Photos starts and sorts (Timeline or Folders, newest or oldest first, by day, month or
year) and the folder Folders showed last, People (shown or not, people this person hides),
Memories (On this day, year albums, dates to skip), the order of Albums (last added to, name or
newest photo), the map (shown or not, how fine its squares are), whether the person's own phone uploads
show, and the default end of a new album link (30 days unless they pick 7 days or never) and
whether it asks for a password (no by default), whether the timeline shows square tiles
instead of each photo in its own shape (no by default), whether the Library opens with a row of
Memories (yes by default: they come from the person's own photos in the index, nothing else),
whether a burst of photos shows as one tile in the Library (no by default, photo_bursts.py), and
whether the person's edits (stars, colour, title, keywords, crop and turn) are kept in a file beside
each photo in the fields other photo apps read, and read back from it ("sidecar", off by default:
photo_edits_beside.py).

Household: which extra kinds of photo Kib reads (RAW beyond DNG, off; JPEG XL, on for a new install
and off for an install that was set up before, which install_defaults writes down once; HEIF and
AVIF are always read), whether RAW photos are developed on this NAS with LibRaw (raw_develop: off on
a new install, on where RAW files were read before; install_defaults writes that down once) and how
much its developed pictures may keep (2 GB), whether Photos shows each person's Immich library (off), and whether the
folders photos arrive in (Phone uploads, an import's destination) are added to the folders Photos
reads by themselves: on for a new install, off for an install that was set up before this
existed (install_defaults writes that down once).

Look-alikes a person said are not look-alikes ("Not look-alikes" in Photos) stay hidden from them
alone, by the set's id: data/photo_not_alike.json ({username: [set ids, oldest first]}).

Files: data/photo_prefs.json ({username: prefs}) and data/photo_household.json.
"""

from __future__ import annotations

import os
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json, read_json_cached
from backend.services.photo_formats import RAW_EXTS

PHONE_UPLOADS = "Phone uploads"
CHOICES = {
    "start": ("timeline", "folders"),
    "order": ("newest", "oldest"),
    "group": ("day", "month", "year"),
    "map_detail": ("coarse", "normal", "fine"),
    "album_sort": ("added", "name", "newest"),  # Albums' order: last added to, by name, newest photo
}
SWITCHES = (
    "people",
    "on_this_day",
    "year_albums",
    "map",
    "my_uploads",
    "link_password",
    "square",
    "memories",
    "bursts",
    "sidecar",
)
LINK_DAYS = (0, 7, 30)  # 0: the link never ends (it then needs a password, as before)
CELLS = {"coarse": 5.0, "normal": 2.0, "fine": 0.5}
MAX_HIDDEN = 500
MAX_SKIPS = 366
MAX_FOLDER = 4096
MAX_NOT_ALIKE = 5000  # sets a person hid from Look-alikes; past this the oldest shows again
DEFAULTS: dict[str, Any] = {
    "start": "timeline",
    "order": "newest",
    "group": "day",
    "people": True,
    "hidden_people": [],
    "on_this_day": True,
    "year_albums": False,
    "skip_dates": [],
    "map": True,
    "map_detail": "normal",
    "my_uploads": True,
    "link_days": 30,
    "link_password": False,
    "square": False,  # the timeline's photos as square tiles instead of in their own shape
    "memories": True,  # the row of Memories over the Library (On this day, trips): from the index alone
    "bursts": False,  # a burst of photos as one tile in the Library (photo_bursts.py); off until turned on
    "folder": "",  # the folder Folders showed last ("" for the top); Photos checks it again on open
    "album_sort": "added",
    "sidecar": False,  # the person's edits also in the standard fields of the file beside each photo
}
HOUSE_SWITCHES = ("raw", "jxl", "immich", "auto_add", "develop")
DEVELOP_CACHE_MB = 2048  # the developed RAW pictures kept (raw_develop), oldest dropped first
DEVELOP_CACHE_CHOICES_MB = (512, 1024, 2048, 4096, 8192)
RAW_EXTRA = frozenset(RAW_EXTS - {".dng"})  # DNG is read anyway


def _prefs_file() -> str:
    return os.path.join(config.DATA_DIR, "photo_prefs.json")


def _house_file() -> str:
    return os.path.join(config.DATA_DIR, "photo_household.json")


def _day(text: Any) -> str | None:
    """A date to skip as MM-DD, or None when it isn't one."""
    s = str(text or "").strip()
    if len(s) != 5 or s[2] != "-" or not (s[:2] + s[3:]).isdigit():
        return None
    month, day = int(s[:2]), int(s[3:])
    return s if 1 <= month <= 12 and 1 <= day <= 31 else None


def _a_folder(path: str) -> bool:
    """Whether `path` can be the folder Folders showed last: "" (the top) or a full path. Whether
    the person may still open it is asked when Photos shows it, never here."""
    return path == "" or (path.startswith("/") and len(path) <= MAX_FOLDER and "\x00" not in path)


def clean_prefs(raw: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """The person's settings with every value checked; a value missing or not allowed stays as
    it is in `base` (the defaults unless given)."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS if base is None else base)
    for key, allowed in CHOICES.items():
        if raw.get(key) in allowed:
            out[key] = raw[key]
    for key in SWITCHES:
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    if raw.get("link_days") in LINK_DAYS and not isinstance(raw.get("link_days"), bool):
        out["link_days"] = int(raw["link_days"])
    hidden = raw.get("hidden_people")
    if isinstance(hidden, list):
        ids = [int(i) for i in hidden if isinstance(i, int) and not isinstance(i, bool) and i > 0]
        out["hidden_people"] = sorted(set(ids))[:MAX_HIDDEN]
    folder = raw.get("folder")
    if isinstance(folder, str) and _a_folder(folder):
        out["folder"] = folder
    skips = raw.get("skip_dates")
    if isinstance(skips, list):
        days = [d for d in (_day(s) for s in skips) if d]
        out["skip_dates"] = sorted(set(days))[:MAX_SKIPS]
    return out


def _all_prefs() -> dict[str, Any]:
    data = read_json(_prefs_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def prefs(username: str) -> dict[str, Any]:
    return clean_prefs(_all_prefs().get(str(username or "").lower()))


def anyone_keeps_sidecars() -> bool:
    """Whether any person turned on "Keep my edits in a file beside each photo": only then does Kib's
    index read the photos' sidecars (photo_edits_beside)."""
    data = read_json_cached(_prefs_file(), {}) or {}
    return isinstance(data, dict) and any(isinstance(v, dict) and v.get("sidecar") is True for v in data.values())


def save_prefs(username: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Changes some of the person's settings; the others stay."""
    who = str(username or "").lower()
    with locked_json(_prefs_file()):
        data = _all_prefs()
        mine = clean_prefs(changes, base=prefs(who))
        data[who] = {k: v for k, v in mine.items() if v != DEFAULTS[k]}
        atomic_write_json(_prefs_file(), data)
    return mine


def forget_person(username: str) -> None:
    """A deleted person's settings go, the look-alikes they hid too: a new account with the name
    starts from the defaults."""
    who = str(username or "").lower()
    for path, read in ((_prefs_file(), _all_prefs), (_not_alike_file(), _all_not_alike)):
        with locked_json(path):
            data = read()
            if data.pop(who, None) is not None:
                atomic_write_json(path, data)


def _not_alike_file() -> str:
    return os.path.join(config.DATA_DIR, "photo_not_alike.json")


def _all_not_alike() -> dict[str, Any]:
    data = read_json(_not_alike_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def not_alike(username: str) -> set[str]:
    """The ids of the look-alike sets this person said are not look-alikes."""
    mine = _all_not_alike().get(str(username or "").lower())
    return {i for i in mine if isinstance(i, str)} if isinstance(mine, list) else set()


def mark_not_alike(username: str, set_id: str, hidden: bool = True) -> int:
    """Hides a look-alike set from this person for good (or shows it again, the toast's Undo);
    answers how many they hide now."""
    who = str(username or "").lower()
    with locked_json(_not_alike_file()):
        data = _all_not_alike()
        old = data.get(who)
        mine = [i for i in old if isinstance(i, str) and i != set_id] if isinstance(old, list) else []
        if hidden:
            mine = (mine + [set_id])[-MAX_NOT_ALIKE:]
        if mine:
            data[who] = mine
        else:
            data.pop(who, None)
        atomic_write_json(_not_alike_file(), data)
    return len(mine)


def cell(p: dict[str, Any]) -> float:
    """The map's square in degrees for the person's level of detail."""
    return CELLS.get(str(p.get("map_detail")), 2.0)


# ---------- the household ----------


def _house_raw() -> dict[str, Any]:
    data = read_json(_house_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def household(data: dict[str, Any] | None = None) -> dict[str, Any]:
    data = _house_raw() if data is None else data
    return {
        "raw": data.get("raw") is True,
        "jxl": _jxl_on(data),
        "immich": data.get("immich") is True,
        # a missing value is a new install's: on (an earlier install had it written down as off)
        "auto_add": data.get("auto_add", True) is not False,
        "develop": data.get("develop") is True,  # off unless turned on (or written down by install_defaults)
        "develop_cache_mb": _cache_mb(data.get("develop_cache_mb")),
    }


def _jxl_on(data: dict[str, Any]) -> bool:
    """JPEG XL is read: a missing value is a new install's, on (an earlier install had it written
    down as off by install_defaults)."""
    return data.get("jxl", True) is not False


def _cache_mb(value: Any) -> int:
    ok = isinstance(value, int) and not isinstance(value, bool) and value in DEVELOP_CACHE_CHOICES_MB
    return int(value) if ok else DEVELOP_CACHE_MB


def save_household(changes: dict[str, Any]) -> dict[str, Any]:
    with locked_json(_house_file()):
        data = _house_raw()
        for key in HOUSE_SWITCHES:
            if isinstance(changes.get(key), bool):
                data[key] = changes[key]
        if "develop_cache_mb" in changes and _cache_mb(changes["develop_cache_mb"]) == changes["develop_cache_mb"]:
            data["develop_cache_mb"] = int(changes["develop_cache_mb"])
        atomic_write_json(_house_file(), data)
    return household(data)


def develop_follows_raw() -> None:
    """An install set up before RAW photos could be developed: developing starts on where the
    household already reads RAW files from other cameras, off elsewhere (install_defaults)."""
    with locked_json(_house_file()):
        data = _house_raw()
        if "develop" not in data:
            data["develop"] = data.get("raw") is True
            atomic_write_json(_house_file(), data)


def keep_auto_add_off() -> None:
    """An install set up before folders were added by themselves keeps adding none (install_defaults)."""
    with locked_json(_house_file()):
        data = _house_raw()
        if "auto_add" not in data:
            data["auto_add"] = False
            atomic_write_json(_house_file(), data)


def keep_jxl_off() -> None:
    """An install set up before JPEG XL was read on new installs keeps it off (install_defaults)."""
    with locked_json(_house_file()):
        data = _house_raw()
        if "jxl" not in data:
            data["jxl"] = False
            atomic_write_json(_house_file(), data)


def extra_image_exts() -> frozenset[str]:
    """The kinds of photo Kib reads besides its own list, as the household chose: RAW files through
    the preview the camera stored in them, JPEG XL only where this server can decode it."""
    data = read_json_cached(_house_file(), {}) or {}
    if not isinstance(data, dict):
        return frozenset()
    out: set[str] = set()
    if data.get("raw") is True:
        out |= RAW_EXTRA
    if _jxl_on(data):
        from backend.services.photo_formats import jxl_decoder

        if jxl_decoder():
            out.add(".jxl")
    return frozenset(out)


def mark_added(path: str) -> bool:
    """Records a folder photos arrive in as added by itself, once, when the household has that on.
    False when it is off or the folder was added before (an administrator may have taken it off
    again: it is never added back)."""
    norm = os.path.normpath(str(path or ""))
    if not norm or norm == ".":
        return False
    with locked_json(_house_file()):
        data = _house_raw()
        done = [str(p) for p in data.get("auto_added") or []]
        if not household(data)["auto_add"] or norm in done:
            return False
        data["auto_added"] = [*done, norm][-500:]
        atomic_write_json(_house_file(), data)
    return True


def unmark_added(path: str) -> None:
    """mark_added undone: the folder could not be added, so it is tried again (FM-22)."""
    norm = os.path.normpath(str(path or ""))
    with locked_json(_house_file()):
        data = _house_raw()
        done = [str(p) for p in data.get("auto_added") or []]
        if norm in done:
            data["auto_added"] = [p for p in done if p != norm]
            atomic_write_json(_house_file(), data)


def uploads_folder(username: str) -> str:
    """The person's own Phone uploads folder (it may not exist yet)."""
    from backend import places
    from backend.users_db import get_user_by_username

    rec = get_user_by_username(username) or {}
    home = rec.get("home_directory") or os.path.join(places.homes_root(), username)
    return os.path.join(home, PHONE_UPLOADS)
