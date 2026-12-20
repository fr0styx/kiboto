"""Who may browse an encrypted folder through Kiboto while it is open: the people on its own list,
administrators included (owner decision, 20 Dec). An administrator who isn't on a folder's list
manages it (who may open it, removing it from the list) but does not read its files in Files or
the WebDAV page. Root on the shell still can; that is said in the design.

A folder without a list (FEAT-13 folders made before NSEC-5, or set so) is browsed as its share is.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend import encrypted_places


def _people_of(place: str) -> list[str] | None:
    """The folder's list, or None when it has none (everyone who may use its share)."""
    from backend.services import encrypted_index

    for name in encrypted_index.folders():
        if encrypted_index.plain_path(name) == place:
            return encrypted_index.people_of(name)
    info = encrypted_places.places().get(place)
    if info is None:  # registered under its resolved path
        info = next((v for v in encrypted_places.places().values() if v.get("real") == place), None)
    found = (info or {}).get("people")
    return [str(p) for p in found] if isinstance(found, list) else None


def may_browse_place(username: str, place: str) -> bool:
    """Whether this person is on the folder's list (always, when it has none)."""
    who = _people_of(place)
    return who is None or (username or "").lower() in {p.lower() for p in who}


def may_browse(username: str, path: str, resolve: bool = True) -> bool:
    """False when `path` is inside an encrypted folder whose list doesn't name this person."""
    place = encrypted_places.place_of(path, resolve)
    return place is None or may_browse_place(username, place)


def refuse_unlisted(principal: Any, path: str) -> None:
    """403 for a person, administrators too, who isn't on the list of the encrypted folder `path`
    is in."""
    if path and not may_browse(str(getattr(principal, "username", "") or ""), path):
        raise HTTPException(
            status_code=403,
            detail="This encrypted folder opens only for the people on its list.",
        )
