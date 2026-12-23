"""Photo rules (Photo settings › Bursts and rules): simple "when … then …" rules each person makes for their
own new photos. Off until someone makes a rule; nothing is ever deleted.

When a new photo
- is a screenshot (its name says so in one of Kiboto's languages, or it is in a Screenshots folder),
- is in a folder (and the folders below it),
- came from a person's phone (their Phone uploads folder), or
- shows a person (People in photos; looked at again as faces are found),
then add it to a shared album, mark it as a favourite (the person's own list, as the viewer's star
keeps it; a full list is said, never made room in), or hide it from the Library (it stays in its
folder, albums and search; deleting the rule shows it again).

A rule acts only on photos Kib's index read after the rule was made (photo_rule_store `since`), only
on photos the person's library shows them, and on each photo once. The scheduler runs every
person's rules every RUN_EVERY_S while anyone has one (tick); everything is read from the index, so
no drive wakes for it. Each rule counts the photos it matched.
"""

from __future__ import annotations

import os
import re
from typing import Any

from backend.config import logger
from backend.services import photo_rule_store as store

RUN_EVERY_S = 300
MAX_A_RUN = 2000  # new photos one run looks at per person; the rest wait for the next run
_EXTRA = ", f.file_name, f.parent_dir"
SCREENSHOT = re.compile(
    r"screen ?shot|bildschirmfoto|captura de pantalla|capture d.(?:é|e)cran|截屏|屏幕截图|スクリーンショット",
    re.IGNORECASE,
)
SCREENSHOT_FOLDERS = {
    "screenshots",
    "screenshot",
    "bildschirmfotos",
    "capturas de pantalla",
    "captures d'écran",
    "截屏",
}


class Refused(ValueError):
    """A rule that can't be made, with the reason's code (rule_*)."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def is_screenshot(path: str) -> bool:
    folder = os.path.basename(os.path.dirname(path)).lower()
    return folder in SCREENSHOT_FOLDERS or bool(SCREENSHOT.search(os.path.basename(path)))


def _inside(path: str, folder: str) -> bool:
    top = folder.rstrip("/")
    return bool(top) and path.startswith(top + "/")


def _user(principal: Any) -> str:
    return str(getattr(principal, "username", "") or "").lower()


def principal_of(username: str) -> Any | None:
    """The person as Kiboto's rules see them (their role's rights), for a run without a request;
    None for an account that is gone or switched off."""
    from backend.services.jellyfin_tv import principal_of as as_rules_see
    from backend.users_db import get_user_by_username

    user = get_user_by_username(username)
    if not user or user.get("status", "active") != "active":
        return None
    return as_rules_see(user)


# --- making and listing ----------------------------------------------------------------------------
def make(principal: Any, when: str, value: str, then: str, target: str) -> dict[str, Any]:
    """Checks and keeps a new rule; it acts on photos read from now on."""
    from backend.services import photo_albums, photo_library

    if when not in store.WHEN or then not in store.THEN:
        raise Refused("Choose what the rule looks for and what it does.", "rule_bad")
    value, target = str(value or "").strip(), str(target or "").strip()
    if when == "folder":
        _check_folder(value, principal)
    elif when == "phone":
        from backend.users_db import get_user_by_username

        value = value.lower()
        if not value or not get_user_by_username(value):
            raise Refused("Choose whose phone.", "rule_bad")
    elif when == "person":
        if not value.isdigit() or int(value) <= 0:
            raise Refused("Choose a person.", "rule_bad")
    else:
        value = ""
    if then == "album":
        if not any(a.get("id") == target for a in photo_albums.mine(principal)):
            raise Refused("Choose one of your shared albums.", "rule_album")
    else:
        target = ""
    try:
        return store.add(_user(principal), when, value, then, target, photo_library.newest_id())
    except store.TooMany:
        raise Refused(f"You can keep up to {store.MAX_RULES} rules.", "rule_too_many") from None


def _check_folder(folder: str, principal: Any) -> None:
    from fastapi import HTTPException

    from backend.services import path_access

    if not folder.startswith("/") or "\x00" in folder or len(folder) > store.MAX_VALUE:
        raise Refused("Choose a folder you can open.", "rule_folder")
    try:
        path_access.check_user_path_access(folder, principal)
    except HTTPException:
        raise Refused("Choose a folder you can open.", "rule_folder") from None


def listed(principal: Any) -> list[dict[str, Any]]:
    """The person's rules as Settings shows them: each with what it matched, its album's and
    person's names (only those the person may see) and its note."""
    from backend.services import photo_albums, photo_faces

    rules = store.rules(_user(principal))
    albums = {a["id"]: a.get("title") or "" for a in photo_albums.mine(principal)} if rules else {}
    names: dict[str, str] = {}
    if any(r["when"] == "person" for r in rules):
        names = {str(p["person_id"]): p.get("name") or "" for p in photo_faces.people(principal)}
    out = []
    for r in rules:
        out.append(
            {
                "id": r["id"],
                "when": r["when"],
                "value": r["value"],
                "value_name": names.get(r["value"], "") if r["when"] == "person" else "",
                "then": r["then"],
                "target": r["target"],
                "target_name": albums.get(r["target"], "") if r["then"] == "album" else "",
                "matched": r["matched"],
                "note": "album_gone" if r["then"] == "album" and r["target"] not in albums else r["note"],
                "made": r["made"],
            }
        )
    return out


# --- running ---------------------------------------------------------------------------------------
def _matches(rule: dict[str, Any], path: str) -> bool:
    when = rule["when"]
    if when == "screenshot":
        return is_screenshot(path)
    if when == "folder":
        return _inside(path, rule["value"])
    if when == "phone":
        from backend.services import photo_settings

        return _inside(path, photo_settings.uploads_folder(rule["value"]))
    return False


def _candidates(principal: Any, rule: dict[str, Any]) -> tuple[list[tuple[int, str]], int | None]:
    """(file id, path) of the new photos to look at for this rule, oldest first, and the newest id
    looked at (None for a person rule, whose photos are found again as faces are)."""
    from backend.services import photo_faces, photo_library

    if rule["when"] == "person":
        ids = sorted(i for i in photo_faces.files_of(int(rule["value"]), principal) if i > rule["since"])
        have = set(rule["done"])
        ids = [i for i in ids if i not in have][:MAX_A_RUN]
        if not ids:
            return [], None
        rows = photo_library.mine(principal, "f.file_id IN (" + ",".join("?" for _ in ids) + ")", ids)
        return sorted((int(r["file_id"]), r["canonical_path"]) for r in rows), None
    rows = photo_library.mine(principal, "f.file_id > ?", [rule["seen"]], _EXTRA)
    found = sorted((int(r["file_id"]), r["canonical_path"]) for r in rows)[:MAX_A_RUN]
    return found, (found[-1][0] if found else None)


def _act(principal: Any, rule: dict[str, Any], hits: list[tuple[int, str]]) -> tuple[list[int], str]:
    """Does what the rule says to the photos it matched: (the ids done, a note)."""
    from backend.services import kib_favorites, photo_albums

    if rule["then"] == "hide":
        return [fid for fid, _p in hits], ""
    if rule["then"] == "album":
        added: list[int] = []
        for i in range(0, len(hits), photo_albums.MAX_ADD):  # the album takes MAX_ADD photos a call
            part = hits[i : i + photo_albums.MAX_ADD]
            try:
                photo_albums.add(rule["target"], principal, [p for _f, p in part])
            except photo_albums.Refused:
                return added, "album_gone"  # looked at again next time: the album may be shared again
            added += [fid for fid, _p in part]
        return added, ""
    done: list[int] = []
    have = kib_favorites.load(principal)
    for fid, path in hits:
        if path not in have:
            if len(have) >= kib_favorites.MAX:
                return done, "favourites_full"  # never pushes an older favourite out
            kib_favorites.set_to(principal, path, True)
            have = [path, *have]
        done.append(fid)
    return done, ""


def run_person(username: str) -> int:
    """Runs one person's rules on their new photos; answers how many photos the rules acted on."""
    rules = store.rules(username)
    if not rules:
        return 0
    principal = principal_of(username)
    if principal is None:
        return 0
    acted = 0
    for rule in rules:
        found, newest = _candidates(principal, rule)
        hits = [(fid, p) for fid, p in found if rule["when"] == "person" or _matches(rule, p)]
        done, note = _act(principal, rule, hits) if hits else ([], rule["note"] if rule["note"] != "album_gone" else "")
        seen = newest if not note else None  # a refused album or a full list: those photos are looked at again
        if done or seen is not None or note != rule["note"]:
            store.record(username, rule["id"], done, seen, note)
        acted += len(done)
    return acted


def tick() -> int:
    """Every person's rules, once (the scheduler, every RUN_EVERY_S while anyone has a rule)."""
    total = 0
    for username in store.people_with_rules():
        try:
            total += run_person(username)
        except (OSError, ValueError, KeyError, RuntimeError) as e:
            logger.warning("[Photos] a person's photo rules did not run: %s", type(e).__name__)
    return total
