"""Shared family albums for the Photos app: albums that everyone invited can add photos to.

An album is a title, the person who made it, the people and groups invited, and the photos in
it (paths, who added each and when), kept on the NAS in data/photo_albums.json. An album holds
no copies: a photo stays where it is.

- Anyone invited (and the maker) sees the album and adds photos they may open themselves.
- Each person sees only the album's photos that are in folders they may open; the others are
  counted, not shown (the app says how many).
- The maker (or an administrator) renames the album, changes who is invited and deletes it;
  a photo leaves it by the person who added it, the maker or an administrator.
- Outsiders: the maker may make a share link (today's share links, kind "album"); the link
  shows the photos its maker added themselves and may still change (a public link needs write
  there, as share links do: SEC-30), as screen-size copies without their metadata. Photos other
  invitees added were shared with the invitees, not with everyone holding the link.

Checks are made without touching a drive (the index's path rule), so a sleeping drive stays asleep.
The grid of a link's page shows the index's own small pictures (link_thumb), so opening the page
wakes nothing. The one exception is the photo a link's visitor opens: it is followed to its real
file and checked with the normal file-access rules first (a link never leads elsewhere, nor into an
encrypted folder).

When an account is deleted (forget_person) its albums go, its name leaves every invitation and the
photos it added elsewhere keep no name, so a new account with the same name inherits nothing.
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import posixpath
import secrets
import threading
import time
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import people_groups, photo_formats, photo_index, photo_library

MAX_ALBUMS = 500
MAX_ITEMS = 5000
MAX_TITLE = 80
MAX_ADD = 500
VIEW_KEY_S = 6 * 3600  # an album page's photo addresses work this long after the page was opened
MAX_VIEW_KEYS = 4  # per link: a page opened earlier keeps working while its own key lasts
_VIEW_KEYS: dict[str, list[tuple[str, float]]] = {}
_VIEW_LOCK = threading.Lock()


class Refused(Exception):
    """Something the person may not do, with the HTTP status and a plain reason."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def _file() -> str:
    return os.path.join(config.DATA_DIR, "photo_albums.json")


def _load() -> dict[str, dict[str, Any]]:
    data = read_json(_file(), {}) or {}
    albums = data.get("albums") if isinstance(data, dict) else None
    return albums if isinstance(albums, dict) else {}


def _save(albums: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(_file(), {"albums": albums})


def albums_file() -> str:
    """Where the albums are kept (Friends' Kiboto looks whether it changed)."""
    return _file()


def album(album_id: str) -> dict[str, Any] | None:
    """One album as kept, or None (read only: Friends' Kiboto, fed_albums)."""
    found = _load().get(album_id)
    return found if isinstance(found, dict) else None


@json_locked(lambda *a, **k: _file())
def add_friend_photo(album_id: str, item: dict[str, Any], room: tuple[int, int]) -> bool:
    """A photo a friend's box added (Friends' Kiboto F9), counted under the albums' lock: False when
    the album is gone or full, or that share's room (photos, bytes) would be passed."""
    albums = _load()
    found = albums.get(album_id)
    if found is None or len(found.get("items", [])) >= MAX_ITEMS:
        return False
    theirs = [i for i in found["items"] if i.get("added_by") == item["added_by"] and i.get("share") == item["share"]]
    if len(theirs) + 1 > room[0] or sum(int(i.get("size") or 0) for i in theirs) + int(item["size"]) > room[1]:
        return False
    found["items"].append(item)
    _save(albums)
    return True


@json_locked(lambda *a, **k: _file())
def drop_paths(album_id: str, paths: set[str]) -> int:
    """Takes these photos out of an album (their files are dealt with by the caller); how many."""
    albums = _load()
    found = albums.get(album_id)
    if found is None:
        return 0
    kept = [i for i in found.get("items", []) if i.get("path") not in paths]
    gone = len(found.get("items", [])) - len(kept)
    if gone:
        found["items"] = kept
        _save(albums)
    return gone


def _user(principal: Any) -> str:
    return str(getattr(principal, "username", "") or "").lower()


def is_admin(principal: Any) -> bool:
    has = getattr(principal, "has_scope", None)
    return bool(callable(has) and has("system:config"))


def invited(album: dict[str, Any], username: str) -> bool:
    if not username:
        return False
    if album.get("owner") == username or username in album.get("users", []):
        return True
    return bool(set(people_groups.groups_of(username)) & set(album.get("groups", [])))


def _manages(album: dict[str, Any], principal: Any) -> bool:
    return album.get("owner") == _user(principal) or is_admin(principal)


def _get(albums: dict[str, dict[str, Any]], album_id: str, principal: Any) -> dict[str, Any]:
    album = albums.get(album_id)
    if album is None or not (invited(album, _user(principal)) or is_admin(principal)):
        raise Refused(404, "album_not_found", "This album is not there, or you are not invited.")
    return album


def _title(title: str) -> str:
    title = " ".join((title or "").split())[:MAX_TITLE]
    if not title:
        raise Refused(400, "album_needs_title", "Give the album a name.")
    return title


def _who(users: list[str] | None, groups: list[str] | None, owner: str) -> tuple[list[str], list[str]]:
    """The invited people and groups that exist on this NAS (unknown names are left out)."""
    from backend.users_db import list_users

    known = {str(u["username"]).lower() for u in list_users() if u.get("status", "active") == "active"}
    all_groups = set(people_groups.list_groups())
    people = sorted({str(u).lower() for u in users or []} & known - {owner})
    return people, sorted({str(g).lower() for g in groups or []} & all_groups)


def summary(album: dict[str, Any], principal: Any) -> dict[str, Any]:
    readable = photo_index.readable(principal)
    items = album.get("items", [])
    shown = [i for i in items if readable(i["path"])]
    return {
        "id": album["id"],
        "title": album["title"],
        "owner": album["owner"],
        "users": album.get("users", []),
        "groups": album.get("groups", []),
        "created_at": album.get("created_at"),
        "count": len(shown),
        "hidden": len(items) - len(shown),
        "cover": shown[-1]["path"] if shown else None,
        "can_manage": _manages(album, principal),
        # when a photo was last added (Albums' "Last added to" order): the album's own record
        "added_at": max((i.get("added_at") or 0 for i in items), default=0) or album.get("created_at"),
    }


MOSAIC = 3  # pictures on an album's card: the last ones added


def mine(principal: Any) -> list[dict[str, Any]]:
    """The albums this person made or is invited to, newest first. Each card gets the index's own
    small pictures of the last photos added (`covers`, at most MOSAIC; `cover_id` is the first) and
    `newest`, when the newest photo in it was taken: all from the index, so no drive wakes."""
    me = _user(principal)
    readable = photo_index.readable(principal)
    albums = [a for a in _load().values() if invited(a, me)]
    found = [summary(a, principal) for a in albums]
    shown_paths = {a["id"]: [i["path"] for i in a.get("items", []) if readable(i["path"])] for a in albums}
    lights = photo_library.of_paths(principal, sorted({p for ps in shown_paths.values() for p in ps}))
    wanted = [lights[p][0] for ps in shown_paths.values() for p in ps[-MOSAIC * 4 :] if p in lights]
    shown = photo_library.details(sorted(set(wanted)), principal)
    for a in found:
        paths = shown_paths[a["id"]]
        taken = [t for p in paths if p in lights and (t := lights[p][2]) is not None]
        a["newest"] = max(taken) if taken else None
        covers = []
        for p in reversed(paths[-MOSAIC * 4 :]):  # the last added first; one without a picture is skipped
            it = shown.get(lights[p][0]) if p in lights else None
            if it and it["thumb"]:
                covers.append({"file_id": it["file_id"], "edge": int(it.get("thumb_edge") or 0)})
            if len(covers) == MOSAIC:
                break
        a["covers"] = covers
        a["cover_id"] = covers[0]["file_id"] if covers else None  # the index's picture: no drive wakes
        a["cover_edge"] = covers[0]["edge"] if covers else 0  # in its address
    found.sort(key=lambda a: -(a["created_at"] or 0))
    return found


def holding(path: str, principal: Any) -> list[dict[str, str]]:
    """The albums that hold one photo, of those the albums list shows this person (made or invited
    to: another person's album never shows, to an administrator neither), by title. Nothing for a
    photo the person may not open. Read from the albums file alone: no drive wakes."""
    p = _clean(path)
    if not p or not photo_index.readable(principal)(p):
        return []
    me = _user(principal)
    found = [
        {"id": a["id"], "title": a["title"]}
        for a in _load().values()
        if invited(a, me) and any(i.get("path") == p for i in a.get("items", []))
    ]
    return sorted(found, key=lambda a: a["title"].casefold())


@json_locked(lambda *a, **k: _file())
def create(principal: Any, title: str, users: list[str] | None, groups: list[str] | None) -> dict[str, Any]:
    if getattr(principal, "role_id", "") == "guest":
        raise Refused(403, "album_guest", "Guests can't make albums.")
    albums = _load()
    if len(albums) >= MAX_ALBUMS:
        raise Refused(409, "album_too_many", "This Kiboto has as many albums as it keeps. Delete one first.")
    me = _user(principal)
    people, teams = _who(users, groups, me)
    album_id = secrets.token_hex(8)
    albums[album_id] = {
        "id": album_id,
        "title": _title(title),
        "owner": me,
        "users": people,
        "groups": teams,
        "created_at": time.time(),
        "items": [],
    }
    _save(albums)
    return summary(albums[album_id], principal)


@json_locked(lambda *a, **k: _file())
def update(
    album_id: str, principal: Any, title: str | None, users: list[str] | None, groups: list[str] | None
) -> dict[str, Any]:
    albums = _load()
    album = _get(albums, album_id, principal)
    if not _manages(album, principal):
        raise Refused(403, "album_not_yours", "Only the person who made the album can change it.")
    if title is not None:
        album["title"] = _title(title)
    if users is not None or groups is not None:
        people, teams = _who(
            users if users is not None else album["users"],
            groups if groups is not None else album["groups"],
            album["owner"],
        )
        album["users"], album["groups"] = people, teams
    _save(albums)
    return summary(album, principal)


@json_locked(lambda *a, **k: _file())
def delete(album_id: str, principal: Any) -> None:
    albums = _load()
    album = _get(albums, album_id, principal)
    if not _manages(album, principal):
        raise Refused(403, "album_not_yours", "Only the person who made the album can delete it.")
    del albums[album_id]
    _save(albums)


def _clean(path: str) -> str:
    p = str(path or "")
    if not p.startswith("/") or "\x00" in p or posixpath.normpath(p) != p:
        return ""
    return p


@json_locked(lambda *a, **k: _file())
def add(album_id: str, principal: Any, paths: list[str]) -> dict[str, Any]:
    """Adds photos the person may open; the others are listed with the reason."""
    albums = _load()
    album = _get(albums, album_id, principal)
    readable = photo_index.readable(principal)
    have = {i["path"] for i in album["items"]}
    added, skipped = [], []
    for raw in list(dict.fromkeys(paths))[:MAX_ADD]:
        p = _clean(raw)
        if not p or not photo_formats.is_image(p):
            skipped.append({"path": raw, "why": "not_a_photo"})
        elif not readable(p):
            skipped.append({"path": raw, "why": "no_access"})
        elif p in have:
            skipped.append({"path": raw, "why": "already_there"})
        elif len(album["items"]) >= MAX_ITEMS:
            skipped.append({"path": raw, "why": "album_full"})
        else:
            album["items"].append({"path": p, "added_by": _user(principal), "added_at": time.time()})
            have.add(p)
            added.append(p)
    if added:
        _save(albums)
    return {"added": added, "skipped": skipped, **summary(album, principal)}


@json_locked(lambda *a, **k: _file())
def remove(album_id: str, principal: Any, paths: list[str]) -> dict[str, Any]:
    """Takes photos out (never deletes them): your own additions, or any when you made the album."""
    albums = _load()
    album = _get(albums, album_id, principal)
    me, manager, wanted = _user(principal), _manages(album, principal), set(paths)
    kept, removed = [], []
    for it in album["items"]:
        if it["path"] in wanted and (manager or it.get("added_by") == me):
            removed.append(it["path"])
        else:
            kept.append(it)
    if removed:
        album["items"] = kept
        _save(albums)
    return {"removed": removed, **summary(album, principal)}


def _bare(path: str, sleep: photo_library.Sleep) -> dict[str, Any]:
    """A photo Kib's index doesn't know yet: its name and folder only."""
    return {
        "path": path,
        "name": posixpath.basename(path),
        "file_id": None,
        "taken_at": None,
        "mtime": 0,
        "size": 0,
        "width": 0,
        "height": 0,
        "dominant": "",
        "thumb": False,
        "place": "",
        "asleep": sleep("", posixpath.dirname(path)),
    }


def photos(paths: list[str], principal: Any) -> list[dict[str, Any]]:
    """The photos at these paths as the app draws them, by the day they were taken, newest first."""
    lights = photo_library.of_paths(principal, paths)
    sleep = photo_library.Sleep()
    found = photo_library.details([lt[0] for lt in lights.values()], principal, sleep)
    rows = []
    for p in paths:
        lt = lights.get(p)
        it = found.get(lt[0]) if lt else None
        rows.append((lt[2] if lt else None, it or _bare(p, sleep)))
    rows.sort(key=lambda r: (r[0] is None, -(r[0] or 0.0), r[1]["path"]))
    days: list[dict[str, Any]] = []
    for ts, it in rows:
        day = photo_library._day(ts)
        if not days or days[-1]["date"] != day:
            days.append({"date": day, "count": 0, "items": []})
        days[-1]["items"].append(it)
        days[-1]["count"] += 1
    return days


def view(album_id: str, principal: Any) -> dict[str, Any]:
    """An album with the photos this person may open, by day."""
    album = _get(_load(), album_id, principal)
    readable = photo_index.readable(principal)
    paths = [i["path"] for i in album["items"] if readable(i["path"])]
    added_by = {i["path"]: i.get("added_by", "") for i in album["items"]}
    days = photos(paths, principal)
    for d in days:
        for it in d["items"]:
            it["added_by"] = added_by.get(it["path"], "")
    return {**summary(album, principal), "days": days}


def album_for_link(album_id: str, principal: Any) -> dict[str, Any]:
    """The album a share link is being made for: only its maker (or an administrator) makes one."""
    album = _get(_load(), album_id, principal)
    if not _manages(album, principal):
        raise Refused(403, "album_not_yours", "Only the person who made the album can share it with a link.")
    if getattr(principal, "role_id", "") in ("kid", "guest"):
        raise Refused(403, "album_link_role", "Kids and guests can't make links for outsiders.")
    return album


# ---------- the page an album's share link opens (under /api/fs/shared, no account needed) ----------


def link_creator(created_by: str) -> Any:
    """The person who made a link, while their account is active (None otherwise)."""
    from backend.auth import AuthenticatedPrincipal
    from backend.users_db import get_user_by_username

    user = get_user_by_username(created_by or "")
    if not user or user.get("status") != "active":
        return None
    return AuthenticatedPrincipal(
        {
            "user_id": user["id"],
            "username": user["username"],
            "role_id": user.get("role_id"),
            "scopes": user.get("scopes") or [],
        }
    )


def link_paths(link: dict[str, Any]) -> list[str]:
    """The photos an album link shows (newest added last): those its maker added themselves and
    may still open and change (SEC-30: a public link needs write, as share links do). Decided
    from the paths alone; link_photo() checks the one photo a visitor opens against its real file."""
    from backend.services.path_access import indexed_path_checker

    creator = link_creator(link.get("created_by", ""))
    album = _load().get(str(link.get("album_id") or ""))
    if creator is None or album is None or not invited(album, _user(creator)):
        return []
    me = _user(creator)
    readable = photo_index.readable(creator)
    writable = indexed_path_checker(creator, write=True)
    return [
        i["path"]
        for i in album["items"]
        if i.get("added_by") == me
        and readable(i["path"])
        and writable(i["path"])
        and not _others_private(i["path"], me)
    ]


def _others_private(path: str, maker: str) -> bool:
    """A photo in another person's private folder: never on a link's page, even when its maker is an
    administrator who could open that folder (FM-5). Decided from the path alone."""
    from backend.services.private_pass import link_owner

    return bool(link_owner(path, maker, resolve=False))


def link_reach(album: dict[str, Any], principal: Any) -> dict[str, int]:
    """How many of the album's photos a link `principal` makes would show (`count`), of how many
    (`album_count`), so the maker is told before sending it; a link that would show none is refused,
    since it opens an empty page."""
    maker = str(getattr(principal, "username", "") or "")
    count = len(link_paths({"created_by": maker, "album_id": album.get("id")}))
    me = maker.lower()
    if not count and any(i.get("added_by") == me and _others_private(i["path"], me) for i in album.get("items") or []):
        raise Refused(
            400,
            "album_link_private",
            "A link never shows photos from another person's private folder. Copy them to a shared folder, "
            "add them from there and make the link again.",
        )
    if not count:
        raise Refused(
            400,
            "album_link_empty",
            "A link shows only the photos you added yourself and may change, and this album has none of them.",
        )
    return {"count": count, "album_count": len(album.get("items") or [])}


def link_photo(link: dict[str, Any], n: int) -> str | None:
    """The real file of photo `n` of an album link, or None when it is not there or may not be
    shown: the path is followed to its file (a link in a share leads nowhere else), which must be
    a photo inside the browse folders, outside an encrypted folder, and pass the maker's normal
    file-access check with write (another person's own cloud is refused even to an admin)."""
    from fastapi import HTTPException

    from backend.fsutil import resolve_within
    from backend.services import photo_screen
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access

    paths = link_paths(link)
    creator = link_creator(link.get("created_by", ""))
    if creator is None or not 0 <= n < len(paths):
        return None
    real = resolve_within(paths[n], ALLOWED_BROWSE_ROOTS)
    if real is None or not photo_formats.is_image(real) or photo_screen.encrypted(real):
        return None
    from backend.services.private_pass import link_owner

    if link_owner(paths[n], _user(creator)):  # where the file really is, too (FM-5)
        return None
    try:
        for path in (paths[n], real):  # as stored and as found: either may name another person's cloud
            check_user_path_access(path, creator, write=True)
    except HTTPException:
        return None
    return real


def link_thumb(link: dict[str, Any], n: int) -> bytes | None:
    """The small picture of photo `n` of an album link, for the page's grid: the one Kib's index
    keeps (no metadata), so a page of them wakes no drive. The photo must be one link_paths()
    gives (the index's read and write rules for the maker), never in an encrypted folder nor in
    another person's own cloud; None when the index has no picture of it."""
    from backend.encrypted_places import inside_encrypted
    from backend.services.remote_meta import others_personal

    paths = link_paths(link)
    if not 0 <= n < len(paths):
        return None
    path = paths[n]
    if inside_encrypted(path, resolve=False) or others_personal(path, str(link.get("created_by") or "")):
        return None
    return photo_index.thumb_of(path)


@json_locked(lambda *a, **k: _file())
def forget_person(username: str) -> list[str]:
    """A deleted account: the albums it made are deleted (the caller deletes their links), its name
    leaves every album's invitations and the photos it added to other albums keep no name, so a new
    account with the same name gets none of it. Returns the ids of the albums deleted."""
    name = str(username or "").strip().lower()
    if not name:
        return []
    albums = _load()
    gone = [aid for aid, a in albums.items() if a.get("owner") == name]
    changed = bool(gone)
    for aid in gone:
        del albums[aid]
    for album in albums.values():
        if name in album.get("users", []):
            album["users"] = [u for u in album["users"] if u != name]
            changed = True
        for it in album.get("items", []):
            if it.get("added_by") == name:
                it["added_by"] = ""
                changed = True
    if changed:
        _save(albums)
    return gone


def mint_view_key(token: str) -> str:
    """A key the page's photo addresses carry, so a password link's photos need the opened page.
    A new key is made when the newest is half used; earlier ones stay good until they end, so a
    page someone opened before keeps showing its photos."""
    now = time.time()
    with _VIEW_LOCK:
        for t in list(_VIEW_KEYS):
            _VIEW_KEYS[t] = [(k, exp) for k, exp in _VIEW_KEYS[t] if exp > now]
            if not _VIEW_KEYS[t]:
                del _VIEW_KEYS[t]
        keys = _VIEW_KEYS.get(token, [])
        if keys and keys[-1][1] - now >= VIEW_KEY_S / 2:
            key = keys[-1][0]
            keys[-1] = (key, now + VIEW_KEY_S)
        else:
            key = secrets.token_urlsafe(18)
            keys.append((key, now + VIEW_KEY_S))
        _VIEW_KEYS[token] = keys[-MAX_VIEW_KEYS:]
    return key


def view_key_ok(token: str, key: str) -> bool:
    now = time.time()
    with _VIEW_LOCK:
        keys = list(_VIEW_KEYS.get(token, []))
    return bool(key) and any(exp > now and secrets.compare_digest(want, key) for want, exp in keys)


_STYLE = (
    "body{font-family:system-ui,sans-serif;background:#0b0f14;color:#e5e7eb;margin:0;padding:24px}"
    "h1{font-size:22px;margin:0 0 4px}p{color:#9ca3af;margin:0 0 18px;font-size:14px}"
    "ul{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}"
    "a{display:block;aspect-ratio:1;border-radius:8px;overflow:hidden;background:#111827}"
    "img{width:100%;height:100%;object-fit:cover;display:block}"
)
CSP = (
    f"default-src 'none'; img-src 'self'; style-src 'sha256-{base64.b64encode(hashlib.sha256(_STYLE.encode()).digest()).decode()}'; "
    "form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
)


def link_page(token: str, link: dict[str, Any]) -> str:
    """The album's page: a grid of its photos; each opens a screen-size copy. It is written in the
    language of the person who made the link (English for links made before that was kept)."""
    from backend import i18n

    lang = str(link.get("language") or "en")
    lang = lang if lang in i18n.LANGS else "en"
    paths = link_paths(link)
    key = mint_view_key(token)
    title = html.escape(str(link.get("label") or i18n.text("outside.photos_title", "Photos", None, lang)))
    cells = "".join(
        f'<li><a href="{token}/photo/{n}?k={key}" target="_blank" rel="noopener">'
        f'<img src="{token}/photo/{n}?k={key}&amp;thumb=1" alt="" loading="lazy"></a></li>'
        for n in range(len(paths))
    )
    count = html.escape(
        i18n.text("outside.photos_count", "{n, plural, one {# photo} other {# photos}}", {"n": len(paths)}, lang)
    )
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" '
        f'content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer">'
        f"<title>{title}</title><style>{_STYLE}</style></head><body><h1>{title}</h1><p>{count}</p>"
        f"<ul>{cells}</ul></body></html>"
    )


def link_info(token: str, link: dict[str, Any]) -> dict[str, Any]:
    """The documented fields of a link's info, for an album link."""
    return {
        "token": token,
        "kind": "album",
        "filename": link.get("label") or "",
        "label": link.get("label") or "",
        "is_dir": True,
        "size_bytes": 0,
        "download_count": link.get("download_count", 0),
        "max_downloads": link.get("max_downloads"),
        "has_password": bool(link.get("has_password")),
        "expires_at": link.get("expires_at"),
        "count": len(link_paths(link)),
    }
