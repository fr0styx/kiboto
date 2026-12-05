"""Share links go with the account that made them.

Every link in shared_links.json (a file or folder, a send-me-files folder, a Photos album) records
who made it (`created_by`, the username). When an account is deleted its links are deleted with it,
so a visitor of one gets the same "not found" as for any link that no longer exists, and a new
account that later takes the same name gets none of them back. Links kept from before this (they
stopped working when their maker's account went, but stayed in the file) are removed once at the
first start after the update (forget_orphans_once). Links saved before makers were recorded (no
`created_by`) are left alone: they belong to nobody that can be deleted.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

MARKER = ".share-links-of-deleted-people-removed"


def links_file() -> str:
    return os.path.join(config.DATA_DIR, "shared_links.json")


def _maker(link: Any) -> str:
    return str(link.get("created_by") or "").strip().lower() if isinstance(link, dict) else ""


def count_of(username: str) -> int:
    """How many links this person made (any state: working, ended or used up)."""
    name = str(username or "").strip().lower()
    links = read_json(links_file(), {}) or {}
    return sum(1 for link in links.values() if name and _maker(link) == name) if isinstance(links, dict) else 0


def _drop(keep_maker: Callable[[str], bool]) -> int:
    return _drop_where(lambda link: keep_maker(_maker(link)))


def _drop_where(keep: Callable[[Any], bool]) -> int:
    path = links_file()
    with locked_json(path):
        links = read_json(path, {}) or {}
        if not isinstance(links, dict):
            return 0
        kept = {token: link for token, link in links.items() if keep(link)}
        gone = len(links) - len(kept)
        if gone:
            atomic_write_json(path, kept)
    return gone


def delete_links_of(username: str) -> int:
    """Deletes every link the person made; returns how many went."""
    name = str(username or "").strip().lower()
    if not name:
        return 0
    return _drop(lambda maker: maker != name)


def delete_album_links(album_ids: list[str]) -> int:
    """Deletes every link to these Photos albums (whoever made it), as deleting an album does."""
    ids = {str(i) for i in album_ids if i}
    if not ids:
        return 0
    return _drop_where(
        lambda link: not (isinstance(link, dict) and link.get("kind") == "album" and link.get("album_id") in ids)
    )


def forget_orphans(known: set[str]) -> int:
    """Deletes the links whose maker is no longer an account (known: every username, lower case).
    An empty `known` (the accounts could not be read) deletes nothing."""
    if not known:
        return 0
    return _drop(lambda maker: not maker or maker in known)


def forget_orphans_once() -> int:
    """Once per install: the links of people deleted before their links went with them. Safe to run
    again (it only removes links whose maker has no account), the marker just skips the work."""
    marker = os.path.join(config.DATA_DIR, MARKER)
    if os.path.exists(marker):
        return 0
    from backend.users_db import list_users

    known = {str(u.get("username") or "").strip().lower() for u in list_users()} - {""}
    if not known:
        return 0  # no accounts read: try again at the next start rather than delete every link
    gone = forget_orphans(known)
    if gone:
        logger.info("[ShareLinks] removed %d share link(s) of accounts deleted earlier", gone)
    atomic_write_json(marker, {"at": time.time(), "removed": gone})
    return gone
