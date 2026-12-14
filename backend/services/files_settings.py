"""Files' household settings (filesui-c): the one Recycle Bin rule for every drive, and what a new
share link starts with; since filescv-c also who may make links, whether Files' search reads inside
files, and the upload limits. Administrators change them in Files' own Settings; everyone reads them,
so the share sheet offers only what the server accepts. Kept in the data folder; read on each use (a
small file), so a change applies at once without anything to reset."""

import os
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json

FILE = "files_settings.json"
KEEP_DAYS = (7, 14, 30, 60, 90)  # how long the bin keeps an item
MAX_PERCENT = (5, 10, 20, 30)  # at most this share of a drive
LINK_DAYS = (1, 7, 30)  # how long a new link works; "no end" apart
UPLOAD_MB = (1024, 5 * 1024, 20 * 1024, 100 * 1024)  # how much an upload link takes in all
# who may make links for outsiders: kids and guests never (SEC-6); "adults" is the rule as before (where
# they can change files), "everyone" adds folders they can only look at, "admins" only administrators
LINK_WHO = ("admins", "adults", "everyone")
MAX_FILE_GB = (0, 1, 5, 20, 64, 100)  # the largest single file an upload takes; 0: no limit of its own
UNFINISHED_DAYS = (1, 3, 7, 14)  # an unfinished upload waits this long after its last piece

DEFAULTS: dict[str, dict[str, Any]] = {
    "bin": {"keep_days": 30, "max_percent": 10},
    "links": {
        "default_days": 7,
        "allow_no_end": True,
        "always_password": False,
        "upload_mb": 5 * 1024,
        "who": "adults",
    },
    "uploads": {"max_file_gb": 0, "unfinished_days": 3},
    # None: Files' search reads inside files whenever Kib reads a folder (as before); a choice wins
    "search": {"inside": None},
}


class Refused(ValueError):
    """A value Files' Settings does not offer."""


def _path() -> str:
    return os.path.join(config.DATA_DIR, FILE)


def _pick(value: Any, choices: tuple[int, ...], default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return n if n in choices else default


def _group(raw: dict[str, Any], name: str) -> dict[str, Any]:
    return raw[name] if isinstance(raw.get(name), dict) else {}


def load() -> dict[str, dict[str, Any]]:
    """The settings as they apply now: each value one the page offers, else its default."""
    raw = read_json(_path(), {})
    raw = raw if isinstance(raw, dict) else {}
    b, lk, up, se = (_group(raw, g) for g in ("bin", "links", "uploads", "search"))
    d_bin, d_links, d_up = DEFAULTS["bin"], DEFAULTS["links"], DEFAULTS["uploads"]
    return {
        "bin": {
            "keep_days": _pick(b.get("keep_days"), KEEP_DAYS, d_bin["keep_days"]),
            "max_percent": _pick(b.get("max_percent"), MAX_PERCENT, d_bin["max_percent"]),
        },
        "links": {
            "default_days": _pick(lk.get("default_days"), LINK_DAYS, d_links["default_days"]),
            "allow_no_end": lk.get("allow_no_end", d_links["allow_no_end"]) is not False,
            "always_password": lk.get("always_password", d_links["always_password"]) is True,
            "upload_mb": _pick(lk.get("upload_mb"), UPLOAD_MB, d_links["upload_mb"]),
            "who": lk["who"] if lk.get("who") in LINK_WHO else d_links["who"],
        },
        "uploads": {
            "max_file_gb": _pick(up.get("max_file_gb"), MAX_FILE_GB, d_up["max_file_gb"]),
            "unfinished_days": _pick(up.get("unfinished_days"), UNFINISHED_DAYS, d_up["unfinished_days"]),
        },
        "search": {"inside": se["inside"] if isinstance(se.get("inside"), bool) else None},
    }


def _check(group: str, key: str, value: Any) -> Any:
    choices = {
        ("bin", "keep_days"): KEEP_DAYS,
        ("bin", "max_percent"): MAX_PERCENT,
        ("links", "default_days"): LINK_DAYS,
        ("links", "upload_mb"): UPLOAD_MB,
        ("uploads", "max_file_gb"): MAX_FILE_GB,
        ("uploads", "unfinished_days"): UNFINISHED_DAYS,
    }.get((group, key))
    if choices is not None:
        if isinstance(value, bool) or not isinstance(value, int) or value not in choices:
            raise Refused(f"{group}.{key} must be one of {', '.join(map(str, choices))}")
        return value
    if (group, key) == ("links", "who"):
        if value not in LINK_WHO:
            raise Refused(f"links.who must be one of {', '.join(LINK_WHO)}")
        return value
    if (group, key) in (("links", "allow_no_end"), ("links", "always_password"), ("search", "inside")):
        if not isinstance(value, bool):
            raise Refused(f"{group}.{key} must be true or false")
        return value
    raise Refused(f"{group}.{key} is not a Files setting")


def save(changes: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Applies the values `changes` names (the others stay) and returns the whole settings."""
    now = load()
    for group, values in (changes or {}).items():
        if group not in DEFAULTS or not isinstance(values, dict):
            raise Refused(f"{group} is not a group of Files' settings")
        for key, value in values.items():
            now[group][key] = _check(group, key, value)
    atomic_write_json(_path(), now)
    logger.info("[Files] household settings changed: %s", sorted(changes or {}))
    return now


def keep_days() -> int:
    """How many days the bins keep an item."""
    return int(load()["bin"]["keep_days"])


def max_share() -> float:
    """At most this part of a drive (0.10 for 10 %) a bin may fill before its oldest items go."""
    return int(load()["bin"]["max_percent"]) / 100


def upload_cap_bytes() -> int | None:
    """The largest single file an upload takes, when an administrator chose one; None: no limit of
    its own (the quota and free space still hold every upload, as before)."""
    gb = load()["uploads"]["max_file_gb"]
    return int(gb) * 1024**3 if gb else None


def unfinished_secs() -> int:
    """How long an unfinished upload waits after its last piece."""
    return int(load()["uploads"]["unfinished_days"]) * 86400


def search_inside(kib_reads_folders: bool) -> bool:
    """Whether Files' search reads inside files: the household's choice, else whether Kib reads any
    folder at all (as before the choice existed)."""
    chosen = load()["search"]["inside"]
    return kib_reads_folders if chosen is None else bool(chosen)
