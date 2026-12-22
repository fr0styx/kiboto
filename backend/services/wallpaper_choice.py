"""Each person's own wallpaper (3 Dec decision): which picture their desktop shows, and their own pictures.

The household default is the admin's choice (wallpaper_config.json, as before). A person's own
choice is one of their desktop settings (desktop_prefs: CHOICE_KEY), so it follows their account to
every browser and device like the dock and the glass do. Nobody has the setting at first, so
everyone starts on the household default and nobody's look changes on update.

The setting holds one of:
- absent: the household default;
- "none": the theme gradient (no picture);
- "preset:ID": one of the built-in wallpapers bundled under static/wallpapers/;
- "shared:NAME": a picture of the shared set everyone sees (WALLPAPERS_DIR);
- "mine:NAME": one of the person's own pictures.

A person's own pictures are kept in Kiboto's own data folder, in a folder per account under
WALLPAPERS_DIR/.people/; nobody else lists or opens them (the routes only ever look in the asking
person's folder), and the folder goes with the account. They go into settings backups on purpose
(backup_engine.OWN_WALLPAPERS), so each person keeps at most MAX_OWN_BYTES of them together.
"""

from __future__ import annotations

import os
import re
import shutil

import backend.config as config
from backend.config import logger

CHOICE_KEY = "kiboto_wallpaper_choice"  # gitleaks:allow (a settings name)
PEOPLE_FOLDER = ".people"
MAX_OWN = 50  # pictures one person may keep: the data folder is on the system disk
MAX_OWN_BYTES = 50 * 1024 * 1024  # and their size together: they go into settings backups
_ID_OK = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
KINDS = ("default", "none", "preset", "shared", "mine")

# Built-in wallpapers. The stored choice is always the stable preset ID.
BUILTIN_PRESET_IDS = frozenset(
    {
        "live-nordic-aurora",
        "live-tahoe-silk",
        "live-bio-tide",
        "live-carina-drift",
        "live-prism-refraction",
        "live-ember-horizon",
        "live-alabaster-mist",
        "live-midnight-rain",
        "gradient-lagoon-silk",
        "gradient-nordic-mist",
        "gradient-sunset-amber",
        "gradient-aurora-bloom",
        "scenic-collection-classic",
        "scenic-collection-paper",
        "scenic-collection-alloy",
        "scenic-collection-snow",
        "scenic-collection-bloom",
        "scenic-collection-tide",
        "scenic-collection-ember",
        "scenic-collection-iris",
        "scenic-collection-grove",
        "scenic-collection-eclipse",
        "scenic-collection-terracotta",
        "scenic-collection-fern",
        "scenic-collection-flax",
        "scenic-alpine-lake",
        "scenic-northern-aurora",
        "scenic-desert-dunes",
        "scenic-pine-fjord",
        "neon-cyber-grid",
        "neon-prism-wave",
        "neon-tokyo-dusk",
        "neon-synth-rings",
        "black-starfield",
        "black-obsidian-wave",
        "black-eclipse",
        "black-pure-oled",
    }
)


def preset_url(preset_id: str | None) -> str | None:
    """Public static URL for a built-in wallpaper preset id, or None if unknown."""
    if isinstance(preset_id, str) and preset_id in BUILTIN_PRESET_IDS:
        photo = preset_id.startswith(("live-", "scenic-")) or preset_id in (
            "black-eclipse",
            "black-starfield",
            "neon-tokyo-dusk",
        )
        suffix = "webp" if photo else "svg"
        return f"/wallpapers/{preset_id}.{suffix}"
    return None


def parse(choice: object) -> tuple[str, str | None]:
    """The kind of a stored choice and the picture's name; anything unknown is the household default."""
    if not isinstance(choice, str) or not choice:
        return ("default", None)
    if choice == "none":
        return ("none", None)
    kind, _, name = choice.partition(":")
    if kind == "preset" and name in BUILTIN_PRESET_IDS:
        return ("preset", name)
    if kind in ("shared", "mine") and name:
        return (kind, name)
    return ("default", None)


def choice_of(user: dict | None) -> str | None:
    """The person's stored choice, or None (the household default)."""
    prefs = (user or {}).get("preferences") or {}
    desktop = prefs.get("desktop") if isinstance(prefs, dict) else None
    value = desktop.get(CHOICE_KEY) if isinstance(desktop, dict) else None
    return value if isinstance(value, str) and value else None


def person_dir(user_id: str, base: str | None = None) -> str | None:
    """The folder of one account's own pictures, below `base` (the shared set's folder, read at call
    time when not given). None for an id that is not a plain account id, or when the folder is a link."""
    if not isinstance(user_id, str) or not _ID_OK.match(user_id):
        return None
    path = os.path.join(base or config.WALLPAPERS_DIR, PEOPLE_FOLDER, user_id)
    if os.path.islink(path) or os.path.islink(os.path.dirname(path)):
        return None
    return path


def forget_person(user_id: str) -> bool:
    """Removes an account's own pictures (the account was deleted). True when there was a folder."""
    path = person_dir(user_id)
    if not path or not os.path.isdir(path):
        return False
    try:
        shutil.rmtree(path)
    except OSError as e:
        logger.warning("[WALLPAPER] the pictures of a deleted account were not removed: %s", e)
        return False
    return True
