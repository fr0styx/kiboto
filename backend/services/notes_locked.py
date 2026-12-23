"""Locked notebooks in Notes: a person's own notebook, kept under a passphrase.

Off until a person locks one of their own notebooks; nothing changes for anyone else, and a
notebook nobody locked stays exactly as it was. Locking:

- makes a random 32-byte key for the notebook and seals it under the passphrase (Argon2id and
  AES-256-GCM, the key box of encrypted shared folders, with one slot and no recovery key);
- seals each note's title, text, tags and pin under that key (AES-256-GCM, bound to the notebook
  and the note) and takes it out of the plain store: its search words, links and earlier versions
  go, so search, links, Kib and exports of the plain notes never meet it. Only a note's id,
  notebook and times stay readable in notes.db.

Opening it with the passphrase keeps the key in this process's memory for OPEN_FOR_S, for that
sign-in only (the browser's session token, kept here as its SHA-256); then the notebook is locked
again. A restart locks every notebook. Only the owner can open it: an administrator can't, nor can
any other session of a helper or an app key. A lost passphrase means the notes are lost, which the
person is told before locking (with a copy to download first). Household notebooks can't be locked.

The passphrase is never stored, logged or sent back; a wrong one and a damaged box give the same
answer.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import secrets
import sqlite3
import threading
import time
import zipfile
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend import users_db
from backend.services import folder_keyslots as fk
from backend.services import notes_store as ns
from backend.services.calendar_store import Who

OPEN_FOR_S = 15 * 60
MIN_PASSPHRASE = 8
MAX_PASSPHRASE = 1024
_SEALED_V = "v1"
# (session hash, notebook id) -> (key, open until, owner_id)
_OPEN: dict[tuple[str, str], tuple[bytes, float, str]] = {}
_OPEN_LOCK = threading.Lock()
_now = time.time

Refused = ns.Refused
CLOSED = "This notebook is locked. Enter its passphrase to open it."


def session_of(token: str) -> str:
    """What a sign-in is known by here: the SHA-256 of its token, never the token."""
    if not token:
        raise Refused(403, "session_required", "Only a person signed in to Kiboto can open a locked notebook.")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _box_id(notebook_id: str) -> str:
    return f"notes-notebook:{notebook_id}"


def _aad(notebook_id: str, note_id: str) -> bytes:
    return f"kiboto-locked-note\x1f{_SEALED_V}\x1f{notebook_id}\x1f{note_id}".encode()


def _seal(key: bytes, notebook_id: str, note_id: str, content: dict[str, Any]) -> str:
    nonce = secrets.token_bytes(12)
    data = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sealed = AESGCM(key).encrypt(nonce, data, _aad(notebook_id, note_id))
    return f"{_SEALED_V}:{base64.b64encode(nonce + sealed).decode('ascii')}"


def _unseal(key: bytes, notebook_id: str, note_id: str, text: str) -> dict[str, Any]:
    try:
        version, _, b64 = str(text).partition(":")
        raw = base64.b64decode(b64, validate=True)
        if version != _SEALED_V or len(raw) < 29:
            raise ValueError("not a sealed note")
        content = json.loads(AESGCM(key).decrypt(raw[:12], raw[12:], _aad(notebook_id, note_id)))
    except (InvalidTag, ValueError, TypeError):
        raise Refused(500, "locked_note_damaged", "A note in this notebook can't be read: it is damaged.") from None
    return content if isinstance(content, dict) else {}


def _check_passphrase(passphrase: str) -> str:
    text = str(passphrase or "")
    if len(text) < MIN_PASSPHRASE:
        raise Refused(400, "passphrase_short", f"Choose a passphrase of at least {MIN_PASSPHRASE} characters.")
    if len(text) > MAX_PASSPHRASE:
        raise Refused(400, "passphrase_long", "That passphrase is too long.")
    return text


def _own_notebook(conn: sqlite3.Connection, who: Who, notebook_id: str) -> sqlite3.Row:
    """The caller's own personal notebook, or 404: an administrator is no owner of anyone else's."""
    row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
    if not row or not ns.can_read(who, str(row["scope"]), str(row["owner_id"])):
        raise Refused(404, "notebook_not_found", "Notebook not found.")
    if str(row["scope"]) != ns.MINE or str(row["owner_id"]) != who.uid:
        raise Refused(409, "notebook_shared", "Only your own notebooks under Mine can be locked, not shared ones.")
    return row


def _box(conn: sqlite3.Connection, notebook_id: str) -> str:
    row = conn.execute("SELECT box FROM notebook_locks WHERE notebook_id = ?", (notebook_id,)).fetchone()
    if not row:
        raise Refused(409, "notebook_not_locked", "This notebook is not locked.")
    return str(row["box"])


def _remember(session: str, notebook_id: str, key: bytes, owner_id: str = "") -> float:
    until = _now() + OPEN_FOR_S
    with _OPEN_LOCK:
        for k in [k for k, v in _OPEN.items() if v[1] <= _now()]:
            _OPEN.pop(k, None)
        _OPEN[(session, notebook_id)] = (key, until, owner_id)
    return until


def _forget_everywhere(notebook_id: str) -> None:
    with _OPEN_LOCK:
        for k in [k for k in _OPEN if k[1] == notebook_id]:
            _OPEN.pop(k, None)


def forget_session(session_hash_prefix: str) -> int:
    """Evicts open locked-notebook keys for a locked or revoked session (full hash or prefix)."""
    prefix = str(session_hash_prefix or "")
    if not prefix:
        return 0
    with _OPEN_LOCK:
        gone = [k for k in _OPEN if k[0].startswith(prefix)]
        for k in gone:
            _OPEN.pop(k, None)
    return len(gone)


def forget_user(user_id: str) -> int:
    """Evicts all open locked-notebook keys belonging to `user_id` (e.g. sign out everywhere)."""
    uid = str(user_id or "")
    if not uid:
        return 0
    with _OPEN_LOCK:
        gone = [k for k, v in _OPEN.items() if v[2] == uid]
        for k in gone:
            _OPEN.pop(k, None)
    return len(gone)


users_db.on_sessions_ended(forget_user)
users_db.on_session_closed(forget_session)
ns.on_notebook_deleted(_forget_everywhere)


def open_until(session: str, notebook_ids: list[str]) -> dict[str, float]:
    """When each of these notebooks locks again for this sign-in (only the open ones)."""
    now = _now()
    with _OPEN_LOCK:
        return {nb: t for nb in notebook_ids if (got := _OPEN.get((session, nb))) and (t := got[1]) > now}


def _key(who: Who, session: str, notebook_id: str) -> tuple[bytes, sqlite3.Row]:
    with ns.reading() as conn:
        nb = _own_notebook(conn, who, notebook_id)
        _box(conn, notebook_id)
    with _OPEN_LOCK:
        got = _OPEN.get((session, notebook_id))
        if got and got[1] <= _now():
            _OPEN.pop((session, notebook_id), None)
            got = None
    if not got:
        raise Refused(423, "notebook_closed", CLOSED)
    return got[0], nb


def _note_out(nb: sqlite3.Row, row: sqlite3.Row, content: dict[str, Any]) -> dict[str, Any]:
    body = str(content.get("body") or "")
    done, total = ns.checklist_stats(body)
    return {
        "id": str(row["id"]),
        "notebook_id": str(nb["id"]),
        "notebook_name": str(nb["name"]),
        "scope": ns.MINE,
        "title": str(content.get("title") or ""),
        "body": body,
        "excerpt": ns.excerpt(body),
        "tags": [str(t) for t in content.get("tags") or []],
        "pinned": bool(content.get("pinned")),
        "etag": str(row["etag"]),
        "checklist_done": done,
        "checklist_total": total,
        "can_edit": True,
        "created_by": str(content.get("created_by") or nb["owner_id"]),
        "updated_by": str(content.get("updated_by") or nb["owner_id"]),
        "created_at": float(row["created_at"]),
        "updated_at": float(row["updated_at"]),
        "deleted_at": None,
        "locked": True,
        "backlink_count": 0,
        "match_snippet": "",
    }


def _new_etag() -> str:
    """A note's version mark. Random, not a hash of what it says: nothing readable here hints at it."""
    return f'"{secrets.token_hex(12)}"'


# --- Locking, opening, closing, removing the lock ---------------------------------------------------


def lock(who: Who, session: str, notebook_id: str, passphrase: str) -> dict[str, Any]:
    """Locks one of the caller's own notebooks; it stays open in this sign-in for OPEN_FOR_S."""
    secret = _check_passphrase(passphrase)
    with ns.reading() as conn:
        nb = _own_notebook(conn, who, notebook_id)
        if notebook_id in ns.locked_notebook_ids(conn):
            raise Refused(409, "notebook_locked", "This notebook is already locked.")
    if int(nb["mirror_enabled"]):
        raise Refused(
            409, "notebook_mirrored", "This notebook is copied into a shared folder. Turn that copy off first."
        )
    key = fk.new_folder_key()
    box = fk.create_password_only(_box_id(notebook_id), key, secret)  # the slow part, before the write lock
    now = _now()
    with ns.writing() as conn:
        nb = _own_notebook(conn, who, notebook_id)
        locked = ns.locked_notebook_ids(conn)
        if notebook_id in locked:
            raise Refused(409, "notebook_locked", "This notebook is already locked.")
        if int(nb["mirror_enabled"]):
            raise Refused(
                409, "notebook_mirrored", "This notebook is copied into a shared folder. Turn that copy off first."
            )
        others = conn.execute(
            "SELECT id FROM notebooks WHERE scope = ? AND owner_id = ? AND id != ?", (ns.MINE, who.uid, notebook_id)
        ).fetchall()
        made = ""
        if not [r for r in others if str(r["id"]) not in locked]:
            made = ns.add_open_notebook(conn, who)  # new notes need an open notebook: an empty one, no helper to make
        taken = ns.take_out_notes(conn, notebook_id)
        for n in taken:
            content = {k: n[k] for k in ("title", "body", "tags", "pinned", "created_by", "updated_by")}
            conn.execute(
                """INSERT INTO locked_notes (id, notebook_id, owner_id, sealed, etag, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    n["id"],
                    notebook_id,
                    who.uid,
                    _seal(key, notebook_id, n["id"], content),
                    _new_etag(),
                    n["created_at"],
                    n["updated_at"],
                ),
            )
        conn.execute(
            "INSERT INTO notebook_locks (notebook_id, owner_id, box, locked_at) VALUES (?, ?, ?, ?)",
            (notebook_id, who.uid, box, now),
        )
    ns.scrub()  # the plain words are gone from the file too, not only from its tables
    for n in taken:  # anything that indexed the plain note lets it go
        ns.index_note_for_rag({"id": n["id"], "scope": ns.MINE, "owner_id": who.uid, "deleted_at": now})
    until = _remember(session, notebook_id, key, who.uid)
    return {"locked": True, "notes": len(taken), "open_until": until, "new_notebook_id": made or None}


def _unwrap(conn: sqlite3.Connection, notebook_id: str, passphrase: str) -> bytes:
    try:
        return fk.unwrap(_box(conn, notebook_id), _box_id(notebook_id), str(passphrase or ""))
    except (fk.WrongSecret, fk.BadBox):
        raise Refused(403, "wrong_passphrase", "That passphrase is wrong.") from None


def open_notebook(who: Who, session: str, notebook_id: str, passphrase: str) -> dict[str, Any]:
    with ns.reading() as conn:
        _own_notebook(conn, who, notebook_id)
        key = _unwrap(conn, notebook_id, passphrase)
    return {"open_until": _remember(session, notebook_id, key, who.uid)}


def close_notebook(who: Who, session: str, notebook_id: str) -> dict[str, Any]:
    with ns.reading() as conn:
        _own_notebook(conn, who, notebook_id)
    with _OPEN_LOCK:
        _OPEN.pop((session, notebook_id), None)
    return {"open_until": None}


def remove_lock(who: Who, session: str, notebook_id: str, passphrase: str) -> dict[str, Any]:
    """Takes the lock off with the passphrase: the notes are plain notes again, searchable and all."""
    with ns.reading() as conn:
        _own_notebook(conn, who, notebook_id)
        key = _unwrap(conn, notebook_id, passphrase)
    rag_restored: list[dict[str, Any]] = []
    with ns.writing() as conn:
        nb = _own_notebook(conn, who, notebook_id)
        rows = conn.execute("SELECT * FROM locked_notes WHERE notebook_id = ?", (notebook_id,)).fetchall()
        plain = []
        for r in rows:
            content = _unseal(key, notebook_id, str(r["id"]), str(r["sealed"]))
            plain.append({**content, "id": str(r["id"]), "created_at": r["created_at"], "updated_at": r["updated_at"]})
        ns.put_back_notes(conn, nb, plain)
        conn.execute("DELETE FROM locked_notes WHERE notebook_id = ?", (notebook_id,))
        conn.execute("DELETE FROM notebook_locks WHERE notebook_id = ?", (notebook_id,))
        nb_name = str(nb["name"])
        for r in conn.execute(
            "SELECT * FROM notes WHERE notebook_id = ? AND deleted_at IS NULL",
            (notebook_id,),
        ).fetchall():
            rag_restored.append(ns._note_dict(r, who, nb_name))
    _forget_everywhere(notebook_id)
    for note in rag_restored:
        ns.index_note_for_rag(note)
    return {"locked": False, "notes": len(plain)}


# --- The notes of an open notebook ------------------------------------------------------------------


def _row(conn: sqlite3.Connection, notebook_id: str, note_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM locked_notes WHERE id = ? AND notebook_id = ?", (note_id, notebook_id)).fetchone()
    if not row:
        raise Refused(404, "note_not_found", "Note not found.")
    return row


def list_notes(who: Who, session: str, notebook_id: str) -> dict[str, Any]:
    key, nb = _key(who, session, notebook_id)
    with ns.reading() as conn:
        rows = conn.execute("SELECT * FROM locked_notes WHERE notebook_id = ?", (notebook_id,)).fetchall()
    notes = [_note_out(nb, r, _unseal(key, notebook_id, str(r["id"]), str(r["sealed"]))) for r in rows]
    notes.sort(key=lambda n: (not n["pinned"], -n["updated_at"]))
    return {"notes": notes, "open_until": open_until(session, [notebook_id]).get(notebook_id)}


def get_note(who: Who, session: str, notebook_id: str, note_id: str) -> dict[str, Any]:
    key, nb = _key(who, session, notebook_id)
    with ns.reading() as conn:
        row = _row(conn, notebook_id, note_id)
    return _note_out(nb, row, _unseal(key, notebook_id, note_id, str(row["sealed"])))


def _content(title: str, body: str, tags: list[str] | None, pinned: bool, who: Who, made_by: str) -> dict[str, Any]:
    if len(body.encode("utf-8")) > ns.MAX_NOTE_BYTES:
        raise Refused(413, "note_too_large", "Note exceeds the 512 KB size limit.")
    return {
        "title": str(title or "").strip()[: ns.MAX_TITLE_LEN],
        "body": body,
        "tags": ns.normalize_tags(tags, body),
        "pinned": bool(pinned),
        "created_by": made_by,
        "updated_by": who.uid,
    }


def create_note(
    who: Who,
    session: str,
    notebook_id: str,
    *,
    title: str = "",
    body: str = "",
    tags: list[str] | None = None,
    pinned: bool = False,
) -> dict[str, Any]:
    key, nb = _key(who, session, notebook_id)
    content = _content(title, body, tags, pinned, who, who.uid)
    note_id, now = ns.new_id(), _now()
    with ns.writing() as conn:
        _box(conn, notebook_id)
        if ns.notes_created_by(conn, who.uid) >= ns.MAX_NOTES_PER_USER:
            raise Refused(507, "notes_quota_exceeded", "Note limit reached. Permanently delete old notes first.")
        conn.execute(
            """INSERT INTO locked_notes (id, notebook_id, owner_id, sealed, etag, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (note_id, notebook_id, who.uid, _seal(key, notebook_id, note_id, content), _new_etag(), now, now),
        )
        row = _row(conn, notebook_id, note_id)
    return _note_out(nb, row, content)


def _write(who: Who, session: str, notebook_id: str, note_id: str, change: Any, if_match: str = "") -> dict[str, Any]:
    """Opens one note, lets `change` make its new content, seals and stores that, all under the lock."""
    key, nb = _key(who, session, notebook_id)
    with ns.writing() as conn:
        _box(conn, notebook_id)
        row = _row(conn, notebook_id, note_id)
        if if_match and if_match != str(row["etag"]):
            raise Refused(409, "note_conflict", "This note was changed elsewhere. Reload and try again.")
        old = _unseal(key, notebook_id, note_id, str(row["sealed"]))
        new = change(old)
        if new != old:
            conn.execute(
                "UPDATE locked_notes SET sealed = ?, etag = ?, updated_at = ? WHERE id = ?",
                (_seal(key, notebook_id, note_id, new), _new_etag(), _now(), note_id),
            )
        row = _row(conn, notebook_id, note_id)
    return _note_out(nb, row, new)


def update_note(
    who: Who,
    session: str,
    notebook_id: str,
    note_id: str,
    *,
    title: str | None = None,
    body: str | None = None,
    tags: list[str] | None = None,
    pinned: bool | None = None,
    if_match: str = "",
) -> dict[str, Any]:
    def change(old: dict[str, Any]) -> dict[str, Any]:
        new_body = str(old.get("body") or "") if body is None else str(body)
        new_tags = (old.get("tags") or []) if tags is None else tags
        new = _content(
            str(old.get("title") or "") if title is None else str(title),
            new_body,
            [str(t) for t in new_tags],
            bool(old.get("pinned")) if pinned is None else bool(pinned),
            who,
            str(old.get("created_by") or who.uid),
        )
        return new if {**new, "updated_by": ""} != {**old, "updated_by": ""} else old

    return _write(who, session, notebook_id, note_id, change, if_match)


def toggle_checklist(
    who: Who, session: str, notebook_id: str, note_id: str, line_index: int, checked: bool | None = None
) -> dict[str, Any]:
    def change(old: dict[str, Any]) -> dict[str, Any]:
        body = ns.toggled_checklist_body(str(old.get("body") or ""), line_index, checked)
        return {**old, "body": body, "tags": ns.normalize_tags(old.get("tags") or [], body), "updated_by": who.uid}

    return _write(who, session, notebook_id, note_id, change)


def bulk_checklist(who: Who, session: str, notebook_id: str, note_id: str, action: str) -> dict[str, Any]:
    def change(old: dict[str, Any]) -> dict[str, Any]:
        body = ns.bulk_checklist_body(str(old.get("body") or ""), action)
        if body == str(old.get("body") or ""):
            return old
        return {**old, "body": body, "tags": ns.normalize_tags(old.get("tags") or [], body), "updated_by": who.uid}

    return _write(who, session, notebook_id, note_id, change)


def delete_note(who: Who, session: str, notebook_id: str, note_id: str) -> dict[str, str]:
    """Deletes a locked note for good: sealed, it can't wait in Recently Deleted with the plain ones."""
    _key(who, session, notebook_id)
    with ns.writing() as conn:
        _row(conn, notebook_id, note_id)
        conn.execute("DELETE FROM locked_notes WHERE id = ? AND notebook_id = ?", (note_id, notebook_id))
    return {"status": "ok"}


def export_zip(who: Who, session: str, notebook_id: str) -> tuple[bytes, str]:
    """The open notebook's notes as .md files in a .zip, as the plain notebooks export."""
    listing = list_notes(who, session, notebook_id)["notes"]
    name = listing[0]["notebook_name"] if listing else ""
    if not name:
        with ns.reading() as conn:
            name = str(_own_notebook(conn, who, notebook_id)["name"])
    buf = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for note in listing:
            arc = ns.safe_markdown_filename(note["title"], note["id"])
            if arc in used:
                arc = f"{arc[:-3]}-{secrets.token_hex(3)}.md"
            used.add(arc)
            zf.writestr(arc, ns.render_note_markdown(note).encode("utf-8"))
    return buf.getvalue(), "kiboto-notes-locked.zip"
