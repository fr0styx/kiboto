"""Who may open an encrypted shared folder, and its people's own passwords (owner, 20 Dec).

- **The list of people.** Changing it needs the folder's password or its recovery key: being an
  administrator is not enough. The secret is checked here by opening the folder's key box
  (folder_keyslots), with no mounting; only the folder password's slot and the recovery key's
  count, never a person's own password. Someone taken off the list loses it at once: Kiboto stops
  serving them (encrypted_places' list, read by Files, WebDAV and search), Samba gets its settings
  again and their open SMB sessions end, and any own password of theirs for the folder is taken out
  of its key box.
- **Own passwords.** A person on the list may add a password of their own (a "person" slot), given
  the folder's password or its recovery key once. Their own password then opens the folder, and
  they change it (with it, or with the folder's password) or remove it themselves. An administrator
  removes anyone's, with the folder's password or recovery key, from the list editor.
- Wrong secrets count toward a limit per folder, as the unlock route's do; every change is written
  to the security log (by the routes), never with a secret.

Own passwords work on both engines. A gocryptfs folder's box sits beside its files (with a copy in
the engine's record) and the web process writes it. A ZFS folder's box is a property of its dataset,
which only root writes: its person slots are set and taken out by the host door's fenc.slots, which
checks the secret again itself and writes the box only while it is still the one read here; the
names of the people with one are kept in the engine's record for the listing.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any

from backend import encrypted_places
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json
from backend.services import encrypted_share_state as st
from backend.services import folder_keyslots as fk
from backend.services import folder_zfs, folder_zfs_shares, folder_zfs_state
from backend.services.encrypted_shares import GUESS_LIMIT, GUESS_WINDOW, EncryptedShareError, check_password

FOLDER_SLOTS = ("password", "recovery")  # what may change the list: never a person's own password
WRONG = "That is not this folder's password or recovery key."
TOO_MANY = "Too many wrong tries for this folder. Try again in {wait} minutes."
_wrong: dict[str, list[float]] = {}


@dataclass
class Folder:
    """An encrypted shared folder, whichever engine keeps it."""

    name: str
    engine: str  # "gocryptfs" or "zfs"
    path: str
    folder_id: str
    people: list[str] | None
    dataset: str = ""
    kept_box: str = ""  # gocryptfs: the record's copy of the key box (no drive is read for it)
    held: list[str] | None = None  # ZFS: who has an own password, as fenc.slots last said


def find(name: str) -> Folder:
    """The encrypted shared folder called `name`; KeyError when there is none."""
    path = folder_zfs_shares.path_of(name)
    if path:
        info = folder_zfs_state.folders().get(path) or {}
        return Folder(
            name,
            "zfs",
            path,
            str(info.get("id") or ""),
            folder_zfs_state.people_in(info),
            dataset=str(info.get("dataset") or ""),
            held=[str(p) for p in info.get("with_passwords") or [] if isinstance(p, str)],
        )
    r = st.record().get(name)
    if not r or r.get("making") or not r.get("path"):
        raise KeyError(name)
    people = r.get("people")
    return Folder(
        name,
        "gocryptfs",
        os.path.normpath(str(r["path"])),
        str(r.get("id") or ""),
        [str(p) for p in people] if isinstance(people, list) else None,
        kept_box=str(r.get("box") or ""),
    )


def own_offered(f: Folder) -> bool:
    """Own passwords: on both engines (ZFS through the door's fenc.slots)."""
    return f.engine in ("gocryptfs", "zfs")


def person_slot(username: str) -> str:
    """The id of a person's own slot, as folder_keyslots names it."""
    return f"person:{str(username).lower()}"


def on_list(f: Folder, username: str) -> str:
    """The person's name as the folder's list has it; "" when they are not on it."""
    me = str(username or "").lower()
    return next((p for p in f.people or [] if me and p.lower() == me), "")


# --- the key box -----------------------------------------------------------------------------------
def _zfs_box(f: Folder) -> tuple[str, str]:
    """(box, folder id) read from the dataset's own properties (zfs get needs no root)."""
    props = f"{folder_zfs.BOX_PROP},{folder_zfs.ID_PROP}"
    code, out, _err = folder_zfs.run(["zfs", "get", "-H", "-p", "-o", "property,value", props, f.dataset])
    found: dict[str, str] = {}
    for line in out.splitlines() if code == 0 else []:
        key, _, value = line.partition("\t")
        found[key.strip()] = value
    box, folder_id = found.get(folder_zfs.BOX_PROP, "-").strip(), found.get(folder_zfs.ID_PROP, "-").strip()
    if box in ("", "-") or folder_id != f.folder_id:
        raise EncryptedShareError("This folder's key box could not be read.", "no_box")
    return box, folder_id


def read_box(f: Folder) -> str:
    """The folder's key box as it is now: beside its files (gocryptfs; Kiboto's copy when that one
    is gone) or on its dataset (ZFS)."""
    if f.engine == "zfs":
        return _zfs_box(f)[0]
    try:
        return fk.read_box(st.box_path(f.path))
    except OSError:
        if f.kept_box:
            return f.kept_box
        raise EncryptedShareError("This folder's key box is missing.", "no_box") from None


def _write_box(f: Folder, box: str) -> None:
    """A gocryptfs folder's new box, beside its files and in the record's copy."""
    fk.write_box(st.box_path(f.path), box)
    _set_record(f.name, box=box)


def _zfs_slots(f: Folder, box: str, action: str, people: list[str], secret: str = "", new_password: str = "") -> bool:
    """A ZFS folder's person slots changed by the host door (fenc.slots), from the box read here
    (`box`): the door checks the secret and the folder id again and refuses a box that changed
    meanwhile. The record then says who has an own password. True when the box changed."""
    pool, _, dataset_name = f.dataset.partition("/")
    try:
        done = folder_zfs.slots(
            pool, dataset_name, f.folder_id, action, people, secret, new_password, folder_zfs.box_digest(box)
        )
    except ValueError as e:
        if str(e) != folder_zfs.WRONG:
            raise
        _wrong.setdefault(f.path, []).append(time.time())
        raise EncryptedShareError(WRONG, "wrong_secret") from None
    except (RuntimeError, LookupError) as e:  # LookupError: the dataset went meanwhile
        raise EncryptedShareError(str(e), "changed" if str(e) == folder_zfs.CHANGED else "failed") from None
    _set_held(f, [str(p) for p in done.get("people") or []])
    return bool(done.get("changed"))


def _set_held(f: Folder, held: list[str]) -> None:
    with locked_json(folder_zfs_state.record_path()):
        found = folder_zfs_state.folders()
        if f.path in found:
            found[f.path] = {**found[f.path], "with_passwords": held}
            folder_zfs_state.save(found)


def _set_record(name: str, **fields: Any) -> None:
    with locked_json(st.RECORD_FILE):
        shares = st.record()
        if name in shares:
            shares[name].update(fields)
            atomic_write_json(st.RECORD_FILE, {"version": 1, "shares": shares})


def _guarded(f: Folder) -> None:
    now = time.time()
    recent = [t for t in _wrong.get(f.path, []) if now - t < GUESS_WINDOW]
    _wrong[f.path] = recent
    if len(recent) >= GUESS_LIMIT:
        wait = int(GUESS_WINDOW - (now - recent[0])) // 60 + 1
        raise EncryptedShareError(TOO_MANY.format(wait=wait), "rate_limited")


def check_secret(f: Folder, secret: str, allowed: tuple[str, ...]) -> str:
    """The folder's key box, when `secret` opens one of the slots `allowed`; a wrong secret, or one
    that opens another slot, is counted and refused with the same words."""
    _guarded(f)
    if f.engine == "zfs":
        box, folder_id = _zfs_box(f)
    else:
        box, folder_id = read_box(f), f.folder_id
    try:
        _key, slot = fk.unwrap_slot(box, folder_id, secret)
    except fk.WrongSecret:
        slot = ""
    except fk.BadBox as e:
        raise EncryptedShareError(str(e), "no_box") from None
    if slot not in allowed:
        _wrong.setdefault(f.path, []).append(time.time())
        raise EncryptedShareError(WRONG, "wrong_secret")
    _wrong.pop(f.path, None)
    return box


# --- the list of people -------------------------------------------------------------------------------
def accounts(people: list[str]) -> list[str]:
    """The accounts named, as their names are written; ValueError for one that does not exist."""
    from backend.users_db import list_users

    known = {str(u.get("username") or "").lower(): str(u.get("username")) for u in list_users()}
    chosen: list[str] = []
    for p in people:
        found = known.get(str(p).strip().lower())
        if not found:
            raise ValueError(f"There is no account called {p}.")
        if found not in chosen:
            chosen.append(found)
    if not chosen:
        raise ValueError("Choose at least one person who may open the folder.")
    return chosen


def set_people(name: str, people: list[str], secret: str, forget_passwords: list[str] | None = None) -> dict[str, Any]:
    """The folder's new list, given its password or recovery key. People taken off it, and those named
    in `forget_passwords`, lose their own passwords for it."""
    f = find(name)
    chosen = accounts(people)
    box = check_secret(f, secret, FOLDER_SLOTS)
    low = {c.lower() for c in chosen}
    old = f.people or []
    removed = [p for p in old if p.lower() not in low]
    added = [c for c in chosen if c.lower() not in {p.lower() for p in old}]
    drop = {p.lower() for p in [*removed, *added, *(forget_passwords or [])]}  # a new name never inherits one
    held = [s["person"] for s in fk.slots(box) if s["kind"] == "person"]
    gone = [p for p in held if p.lower() in drop or p.lower() not in low]
    if gone and f.engine == "zfs":
        _zfs_slots(f, box, "remove", gone)
    elif gone:
        _write_box(f, fk.forget_people(box, gone))
    if removed or added:
        _save_people(f, chosen)
        serve(f, removed)
    logger.info("[Encrypted shares] %s: who may open it changed", name)
    return {"name": name, "people": chosen, "added": added, "removed": removed, "passwords_removed": gone}


def _save_people(f: Folder, people: list[str]) -> None:
    """The engine's record and encrypted_places' list: Files, WebDAV, search and Samba read the latter."""
    if f.engine == "zfs":
        with locked_json(folder_zfs_state.record_path()):
            found = folder_zfs_state.folders()
            if f.path in found:
                found[f.path] = {**found[f.path], "people": people}
                folder_zfs_state.save(found)
    else:
        _set_record(f.name, people=people)
    encrypted_places.set_people(f.path, people)


def serve(f: Folder, removed: list[str]) -> None:
    """Samba (and NFS, for a folder on ZFS) written again; the open SMB sessions of the people taken
    off end, so a mapped drive does not keep the folder open for them."""
    from backend.services import smb_sessions
    from backend.services.samba_engine import refresh_access

    refresh_access()
    for person in removed:
        smb_sessions.close_person(person)
    if f.engine != "zfs":
        return
    try:
        from backend.services.nfs_engine import get_nfs_engine

        engine = get_nfs_engine()
        if any(os.path.normpath(r.path) == f.path for r in engine.list_exports()):
            engine.apply_exports()
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Encrypted shares] NFS was not told about %s: %s", f.name, e)


# --- own passwords ---------------------------------------------------------------------------------
def set_own(name: str, username: str, secret: str, new_password: str) -> dict[str, Any]:
    """A password of the person's own for the folder, given its password or recovery key (or, to
    change it, their own password as it is now)."""
    f = find(name)
    me = on_list(f, username)
    if not me:
        raise PermissionError("Only the people on this folder's list have passwords of their own for it.")
    check_password(new_password)
    if f.engine == "zfs":  # the door checks the secret (counted here when wrong): no key is opened here
        _guarded(f)
        box = read_box(f)
        had = any(s["id"] == person_slot(me) for s in fk.slots(box))
        _zfs_slots(f, box, "set", [me], secret, new_password)
        _wrong.pop(f.path, None)
        return {"name": name, "person": me, "own_password": True, "changed": had}
    box = check_secret(f, secret, (*FOLDER_SLOTS, person_slot(me)))
    had = any(s["id"] == person_slot(me) for s in fk.slots(box))
    _write_box(f, fk.add_slot(box, f.folder_id, secret, "person", new_password, person=me))
    return {"name": name, "person": me, "own_password": True, "changed": had}


def remove_own(name: str, username: str) -> dict[str, Any]:
    """The person's own password for the folder taken away (it only takes their own way in away, so
    no secret is asked)."""
    f = find(name)
    box = read_box(f)
    me = str(username or "")
    if not any(s["id"] == person_slot(me) for s in fk.slots(box)):
        raise LookupError("You have no password of your own for this folder.")
    if f.engine == "zfs":
        _zfs_slots(f, box, "remove", [me])
    else:
        _write_box(f, fk.forget_people(box, [me]))
    return {"name": name, "person": me, "own_password": False}


def forget_account(username: str) -> list[str]:
    """A deleted account leaves every gocryptfs folder's list and loses its own passwords on both
    engines (the ZFS engine's lists: folder_zfs_shares.forget_person, called before). A list it was
    alone on stays empty: nobody opens that folder until an administrator chooses. Returns the
    folders changed."""
    gone = str(username or "").lower()
    changed = _forget_zfs_slots(gone)
    for name in list(st.record()):
        try:
            f = find(name)
            people = [p for p in f.people or [] if p.lower() != gone]
            if f.people is not None and people != f.people:
                _save_people(f, people)
                changed.append(name)
            box = read_box(f)
            if any(s["id"] == person_slot(gone) for s in fk.slots(box)):
                _write_box(f, fk.forget_people(box, [gone]))
                changed.append(name)
        except (KeyError, OSError, ValueError, EncryptedShareError) as e:
            logger.warning("[Encrypted shares] %s was not taken off %s: %s", username, name, e)
    return list(dict.fromkeys(changed))


def _forget_zfs_slots(gone: str) -> list[str]:
    """The deleted account's own slots taken out of every ZFS folder's box (fenc.slots, no secret)."""
    changed = []
    for info in folder_zfs_state.folders().values():
        name = str(info.get("share") or info.get("name") or "")
        try:
            f = find(name)
            box = read_box(f)
            if any(s["id"] == person_slot(gone) for s in fk.slots(box)) and _zfs_slots(f, box, "remove", [gone]):
                changed.append(name)
        except (KeyError, OSError, ValueError, RuntimeError, EncryptedShareError) as e:
            logger.warning("[Encrypted shares] the own password of %s was not taken off %s: %s", gone, name, e)
    return changed


# --- what a person sees ----------------------------------------------------------------------------
def _held_in(box: str) -> list[str]:
    """Who has an own password in a box Kiboto keeps a copy of (gocryptfs); [] for none or a damaged one."""
    try:
        return [s["person"] for s in fk.slots(box) if s["kind"] == "person"] if box else []
    except ValueError:
        return []


def listing(username: str, manager: bool) -> list[dict[str, Any]]:
    """The encrypted shared folders this person may open or manage, with what Files and the editor
    show: open or locked, whether they are on its list, and their own password. Reads no drive."""
    from backend.services import encrypted_shares

    out = []
    states = {**encrypted_shares.states(), **folder_zfs_shares.states()}
    for name, state in sorted(states.items()):
        try:
            f = find(name)
        except KeyError:
            continue
        member = bool(on_list(f, username))
        if not (member or manager):
            continue
        held = list(f.held or []) if f.engine == "zfs" else _held_in(f.kept_box)
        item: dict[str, Any] = {
            "name": name,
            "path": f.path,
            "engine": f.engine,
            "unlocked": bool(state.get("unlocked")),
            "reason": str(state.get("reason") or ""),
            "member": member,
            "manage": manager,
            "own_passwords": own_offered(f),
            "own_password": any(p.lower() == str(username or "").lower() for p in held),
        }
        if manager:
            item["people"] = f.people
            item["people_with_passwords"] = held
        out.append(item)
    return out
