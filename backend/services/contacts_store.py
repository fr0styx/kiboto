"""Contacts that phones and computers sync with Kiboto (CardDAV, mkt-c), beside Calendar's store.

Two address books per person, with Calendar's rules (owner's CalDAV answers, 8 and 14 Dec):

    contacts    "My contacts": the person's own. Nobody else reads it, administrators included.
    household   "Household": one book everyone at home shares. Adults change it; kids only look;
                guests have no contacts.

Everything lives in contacts.db in Kiboto's data folder (the system disk, never a pool, so syncing
never wakes a drive), a SQLite file rather than one JSON file like the calendar's, because contact
photos make cards large and a phone's sync then reads and writes one row, not the whole store:

    cards       each card as the exact vCard text a client sent (services/vcard.py), its UID, its
                strong ETag (a digest of that text), who made it and its size
    deleted     cards deleted from a phone, kept 30 days (as Calendar's Recently deleted), then gone
    journal     the change journal phones sync from (RFC 6578): which card of which book changed or
                went, numbered; the last SYNC_KEEP changes
    books       the number of each book's last change (its ctag)
    meta        the journal's epoch, its number and the oldest number it still answers from

A person may make at most MAX_CARDS cards and MAX_BYTES of them (counted by who made them, in both
books), so a phone or a script that keeps adding can't fill the disk; deleting is never refused.

How far phones' sync went on this machine is kept beside the file (SYNC_MARK_NAME, kept out of
every backup and snapshot, as the calendar's, A11-REL-12): a file put back from a backup is seen to
be behind it, and phones then read every card again instead of trusting a list of changes from
another timeline. The household switch "Let phones sync contacts" is kept with Calendar's switches
(calendar_store's household).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json
from backend.services import vcard
from backend.services.calendar_store import Who

DB_PATH = os.path.join(DATA_DIR, "contacts.db")
SYNC_MARK_NAME = "contacts_sync.mark"
MINE, HOUSEHOLD = "contacts", "household"
BOOKS = (MINE, HOUSEHOLD)
MAX_CARDS = 20_000
MAX_BYTES = 100 * 1024 * 1024
KEEP_DELETED_S = 30 * 86400
MAX_DELETED = 5_000  # per person who made them: deletes and adds in a loop can't grow the file
SYNC_KEEP = 4000
SYNC_NS = "https://kiboto.net/ns/sync/contacts/"
FULL = "At most 20,000 contacts and 100 MB of them each. Delete some you no longer need first."
PHOTO = "A contact photo may be at most 512 KB. Choose a smaller photo."

_WRITE = threading.Lock()
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS cards (book TEXT NOT NULL, name TEXT NOT NULL, uid TEXT NOT NULL,
       text TEXT NOT NULL, etag TEXT NOT NULL, made_by TEXT NOT NULL, size INTEGER NOT NULL,
       changed REAL NOT NULL, PRIMARY KEY (book, name))""",
    "CREATE UNIQUE INDEX IF NOT EXISTS cards_uid ON cards (book, uid)",
    "CREATE INDEX IF NOT EXISTS cards_by ON cards (made_by)",
    """CREATE TABLE IF NOT EXISTS deleted (book TEXT NOT NULL, name TEXT NOT NULL, uid TEXT NOT NULL,
       text TEXT NOT NULL, made_by TEXT NOT NULL, deleted_by TEXT NOT NULL, at REAL NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS journal (seq INTEGER PRIMARY KEY, book TEXT NOT NULL, name TEXT NOT NULL, went INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS books (book TEXT PRIMARY KEY, seq INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS favorites (uid TEXT NOT NULL, book TEXT NOT NULL, name TEXT NOT NULL,
       PRIMARY KEY (uid, book, name))""",
    "CREATE INDEX IF NOT EXISTS favorites_card ON favorites (book, name)",
    "CREATE INDEX IF NOT EXISTS deleted_book_at ON deleted (book, at)",
    "CREATE INDEX IF NOT EXISTS deleted_by_at ON deleted (deleted_by, at)",
    "CREATE INDEX IF NOT EXISTS journal_book_seq ON journal (book, seq)",
)
_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY: set[tuple[str, int]] = set()


class Refused(Exception):
    """A change the store refuses: the HTTP status, the precondition it names, and the reason in
    the person's words (a locale key and its English) when there is one."""

    def __init__(self, status: int, name: str = "", said: tuple[str, str] = ("", "")):
        super().__init__(f"{status} {name}")
        self.status, self.name, self.said = status, name, said


@dataclass(frozen=True)
class Saved:
    status: int  # 201 made, 204 changed
    etag: str


def contacts_on(store: dict[str, Any]) -> bool:
    """The household switch "Let phones sync contacts" (Calendar's household settings): off until
    an administrator turns it on."""
    return bool((store.get("household") or {}).get("contacts"))


# --- the file -------------------------------------------------------------------------------------


def _file_key(path: str) -> tuple[str, int]:
    abs_p = os.path.abspath(path)
    try:
        ino = os.stat(abs_p).st_ino
    except OSError:
        ino = 0
    return (abs_p, ino)


def _ensure_schema(path: str) -> None:
    key = _file_key(path)
    if key[1] != 0 and key in _SCHEMA_READY:
        return
    from backend.sqlite_conn import connect

    with _SCHEMA_LOCK:
        key = _file_key(path)
        if key[1] != 0 and key in _SCHEMA_READY:
            return
        fresh = key[1] == 0
        conn = connect("contacts", path, readonly=False)
        try:
            if fresh:
                with contextlib.suppress(OSError):  # people's contacts: Kiboto's own user reads the file, nobody else
                    os.chmod(path, 0o600)
            for statement in SCHEMA:
                conn.execute(statement)
            conn.commit()
        finally:
            conn.close()
        new_key = _file_key(path)
        if new_key[1] != 0:
            _SCHEMA_READY.add(new_key)


def _open(write: bool) -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    if not write and not os.path.exists(DB_PATH):
        # reading before anything was ever kept makes no file: an empty book is read from memory
        conn = connect("contacts", ":memory:")
        for statement in SCHEMA:
            conn.execute(statement)
        return conn
    _ensure_schema(DB_PATH)
    return connect("contacts", DB_PATH, readonly=not write)


@contextlib.contextmanager
def _db(write: bool = False) -> Iterator[sqlite3.Connection]:
    """A connection; a write one holds the file's write lock until it commits (or rolls back on
    any error). A read of a file that needs a new sync start makes that start first."""
    conn = _open(write)
    if not write and _stale(conn):
        conn.close()
        with _WRITE, _db(write=True):
            pass
        conn = _open(write)
    done = False
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
            _settle(conn)
        yield conn
        done = True
    finally:
        if write and done:
            conn.commit()
            _keep_mark(conn)
        elif write:
            conn.rollback()
        conn.close()


def _meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def _set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(value)))


def _mark_path() -> str:
    return os.path.join(os.path.dirname(DB_PATH) or ".", SYNC_MARK_NAME)


def _stale(conn: sqlite3.Connection) -> bool:
    """The file is behind what this machine told phones (put back from a backup or a snapshot), or
    there is no mark of that to compare with. A file never synced is not."""
    epoch = _meta(conn, "epoch")
    if not epoch:
        return False  # never synced: the first change starts it
    mark = read_json(_mark_path(), None)
    if not isinstance(mark, dict) or mark.get("epoch") != epoch:
        return True
    return int(mark.get("seq") or 0) > int(_meta(conn, "seq", "0"))


def _settle(conn: sqlite3.Connection) -> None:
    """A new sync start where the file is stale: every phone's token is then too old, so each
    reads its books again instead of trusting a list of changes from another timeline."""
    if not _stale(conn):
        return
    _set_meta(conn, "epoch", uuid.uuid4().hex[:10])
    _set_meta(conn, "floor", int(_meta(conn, "seq", "0")))
    conn.execute("DELETE FROM journal")
    logger.info("[Contacts] Phones read the contacts again: the file is behind their sync")


def _keep_mark(conn: sqlite3.Connection) -> None:
    """After a write: how far phones' sync went here, beside the file (written under _WRITE)."""
    now = {"epoch": _meta(conn, "epoch"), "seq": int(_meta(conn, "seq", "0"))}
    if not now["epoch"]:
        return
    try:
        atomic_write_json(_mark_path(), now)
    except OSError as e:  # the next change writes it; until then phones may read all again once
        logger.warning("[Contacts] The sync mark was not written: %s", e)


# --- who may use which book -----------------------------------------------------------------------


def key_of(who: Who, book: str) -> str | None:
    """The store's key for one of the person's books, or None when they have none (guests)."""
    if not who.uid or who.kind == "guest" or book not in BOOKS:
        return None
    return f"p:{who.uid}" if book == MINE else HOUSEHOLD


def can_change(who: Who, book: str) -> bool:
    """Everyone changes their own; adults change Household, kids only look at it."""
    return key_of(who, book) is not None and (book == MINE or who.kind != "kid")


def etag_of(text: str) -> str:
    return '"' + hashlib.sha256(text.encode("utf-8")).hexdigest()[:32] + '"'


# --- reading --------------------------------------------------------------------------------------


def listing(key: str) -> list[dict[str, Any]]:
    """The book's cards: name, ETag and size (no text)."""
    with _db() as conn:
        rows = conn.execute("SELECT name, etag, size FROM cards WHERE book = ? ORDER BY name", (key,)).fetchall()
    return [dict(r) for r in rows]


def cards(key: str, names: list[str] | None = None) -> list[dict[str, Any]]:
    """The book's cards with their text: all of them, or those named."""
    with _db() as conn:
        rows = conn.execute("SELECT name, etag, text FROM cards WHERE book = ? ORDER BY name", (key,)).fetchall()
    wanted = set(names) if names is not None else None
    return [dict(r) for r in rows if wanted is None or r["name"] in wanted]


def card(key: str, name: str) -> dict[str, Any] | None:
    with _db() as conn:
        row = conn.execute("SELECT name, etag, text FROM cards WHERE book = ? AND name = ?", (key, name)).fetchone()
    return dict(row) if row else None


def ctag(key: str) -> str:
    with _db() as conn:
        row = conn.execute("SELECT seq FROM books WHERE book = ?", (key,)).fetchone()
        return f"{_meta(conn, 'epoch', 'new')}-{int(row['seq']) if row else 0}"


def sync_token() -> str:
    with _db() as conn:
        return f"{SYNC_NS}{_meta(conn, 'epoch', 'new')}-{int(_meta(conn, 'seq', '0'))}"


def changes(key: str, token: str) -> tuple[list[str], list[str]] | None:
    """(changed, gone): the names of the book's cards that changed or went since the token; None
    when the token is not one of this file's or older than the journal remembers (the phone then
    reads the whole book again)."""
    if not token.startswith(SYNC_NS):
        return None
    epoch, _, seq_text = token[len(SYNC_NS) :].rpartition("-")
    with _db() as conn:
        # "new-0": read before the first change ever, when every change since counts
        if (
            epoch not in (_meta(conn, "epoch", "new"), "new")
            or not seq_text.isdigit()
            or (epoch == "new" and seq_text != "0")
        ):
            return None
        seq = int(seq_text)
        if seq > int(_meta(conn, "seq", "0")) or seq < int(_meta(conn, "floor", "0")):
            return None
        rows = conn.execute("SELECT name FROM journal WHERE book = ? AND seq > ? ORDER BY seq", (key, seq)).fetchall()
        names = list(dict.fromkeys(r["name"] for r in rows))
        here = {r["name"] for r in conn.execute("SELECT name FROM cards WHERE book = ?", (key,)).fetchall()}
    return sorted(n for n in names if n in here), sorted(n for n in names if n not in here)


def used_by(conn: sqlite3.Connection, uid: str) -> tuple[int, int]:
    row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS b FROM cards WHERE made_by = ?", (uid,)
    ).fetchone()
    return int(row["n"]), int(row["b"])


# --- changing -------------------------------------------------------------------------------------


def _journal(conn: sqlite3.Connection, key: str, name: str, went: bool) -> None:
    if not _meta(conn, "epoch"):
        _set_meta(conn, "epoch", uuid.uuid4().hex[:10])
    seq = int(_meta(conn, "seq", "0")) + 1
    _set_meta(conn, "seq", seq)
    conn.execute("INSERT INTO journal (seq, book, name, went) VALUES (?, ?, ?, ?)", (seq, key, name, int(went)))
    conn.execute("INSERT OR REPLACE INTO books (book, seq) VALUES (?, ?)", (key, seq))
    if seq > SYNC_KEEP:
        conn.execute("DELETE FROM journal WHERE seq <= ?", (seq - SYNC_KEEP,))
        _set_meta(conn, "floor", max(int(_meta(conn, "floor", "0")), seq - SYNC_KEEP))


def _matches(row: sqlite3.Row | None, if_match: str, if_none_match: str) -> None:
    """RFC 7232 preconditions: If-None-Match: * only for a new card, If-Match only for the card
    as the client last read it."""
    if if_none_match == "*" and row is not None:
        raise Refused(412)
    if if_match and (row is None or (if_match != "*" and if_match != row["etag"])):
        raise Refused(412)


def put(who: Who, book: str, name: str, body: bytes, if_match: str = "", if_none_match: str = "") -> Saved:
    """Makes or changes one card. A card made counts for its maker's MAX_CARDS and MAX_BYTES; a
    change is refused only when it would grow the maker past MAX_BYTES."""
    key = key_of(who, book)
    if key is None:
        raise Refused(404)
    if not can_change(who, book):
        raise Refused(403, "need-privileges")
    try:
        parsed = vcard.parse(body)
    except vcard.VCardError as e:
        if e.size:
            raise Refused(403, "max-resource-size", ("calx.contacts_photo", PHOTO)) from e
        raise Refused(403, "valid-address-data") from e
    tag, size = etag_of(parsed.text), len(parsed.text.encode("utf-8"))
    with _WRITE, _db(write=True) as conn:
        row = conn.execute("SELECT etag, made_by, size FROM cards WHERE book = ? AND name = ?", (key, name)).fetchone()
        _matches(row, if_match, if_none_match)
        same = conn.execute("SELECT name FROM cards WHERE book = ? AND uid = ?", (key, parsed.uid)).fetchone()
        if same is not None and same["name"] != name:
            raise Refused(403, "no-uid-conflict")
        maker = str(row["made_by"]) if row else who.uid
        count, used = used_by(conn, maker)
        grows = size - (int(row["size"]) if row else 0)
        if (row is None and count >= MAX_CARDS) or (grows > 0 and used + grows > MAX_BYTES):
            raise Refused(507, "quota-not-exceeded", ("calx.contacts_full", FULL))
        conn.execute(
            "INSERT OR REPLACE INTO cards (book, name, uid, text, etag, made_by, size, changed) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (key, name, parsed.uid, parsed.text, tag, maker, size, time.time()),
        )
        _journal(conn, key, name, False)
    return Saved(204 if row else 201, tag)


def delete(who: Who, book: str, name: str, if_match: str = "") -> None:
    """Deletes one card; it is kept 30 days in `deleted` (no client reads it there)."""
    key = key_of(who, book)
    if key is None:
        raise Refused(404)
    with _WRITE, _db(write=True) as conn:
        row = conn.execute("SELECT * FROM cards WHERE book = ? AND name = ?", (key, name)).fetchone()
        if row is None:
            raise Refused(404)
        if not can_change(who, book):
            raise Refused(403, "need-privileges")
        _matches(row, if_match, "")
        now = time.time()
        conn.execute(
            "INSERT INTO deleted (book, name, uid, text, made_by, deleted_by, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (key, name, row["uid"], row["text"], row["made_by"], who.uid, now),
        )
        conn.execute("DELETE FROM cards WHERE book = ? AND name = ?", (key, name))
        conn.execute("DELETE FROM favorites WHERE book = ? AND name = ?", (key, name))
        _journal(conn, key, name, True)
        _purge(conn, str(row["made_by"]), now)


def _purge(conn: sqlite3.Connection, maker: str, now: float) -> None:
    conn.execute("DELETE FROM deleted WHERE at < ?", (now - KEEP_DELETED_S,))
    conn.execute(
        "DELETE FROM deleted WHERE made_by = ? AND rowid NOT IN "
        "(SELECT rowid FROM deleted WHERE made_by = ? ORDER BY at DESC LIMIT ?)",
        (maker, maker, MAX_DELETED),
    )


# --- Recently deleted (30-day recovery for Contacts app) ------------------------------------------


def merge_cards(
    who: Who,
    book: str,
    primary_name: str,
    primary_body: bytes,
    primary_if_match: str,
    secondary_name: str,
    secondary_if_match: str,
) -> Saved:
    """Atomically updates `primary_name` and soft-deletes `secondary_name` in one transaction."""
    key = key_of(who, book)
    if key is None:
        raise Refused(404)
    if not can_change(who, book):
        raise Refused(403, "need-privileges")
    try:
        parsed = vcard.parse(primary_body)
    except vcard.VCardError as e:
        if e.size:
            raise Refused(403, "max-resource-size", ("calx.contacts_photo", PHOTO)) from e
        raise Refused(403, "valid-address-data") from e
    tag, size = etag_of(parsed.text), len(parsed.text.encode("utf-8"))
    with _WRITE, _db(write=True) as conn:
        p_row = conn.execute(
            "SELECT etag, made_by, size FROM cards WHERE book = ? AND name = ?", (key, primary_name)
        ).fetchone()
        s_row = conn.execute("SELECT * FROM cards WHERE book = ? AND name = ?", (key, secondary_name)).fetchone()
        if p_row is None or s_row is None:
            raise Refused(404)
        _matches(p_row, primary_if_match, "")
        _matches(s_row, secondary_if_match, "")
        same = conn.execute("SELECT name FROM cards WHERE book = ? AND uid = ?", (key, parsed.uid)).fetchone()
        if same is not None and same["name"] not in (primary_name, secondary_name):
            raise Refused(403, "no-uid-conflict")
        maker = str(p_row["made_by"])
        count, used = used_by(conn, maker)
        grows = size - int(p_row["size"])
        if grows > 0 and used + grows > MAX_BYTES:
            raise Refused(507, "quota-not-exceeded", ("calx.contacts_full", FULL))
        now = time.time()
        conn.execute(
            "INSERT INTO deleted (book, name, uid, text, made_by, deleted_by, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (key, secondary_name, s_row["uid"], s_row["text"], s_row["made_by"], who.uid, now),
        )
        conn.execute("DELETE FROM cards WHERE book = ? AND name = ?", (key, secondary_name))
        conn.execute(
            "INSERT OR IGNORE INTO favorites (uid, book, name) "
            "SELECT uid, book, ? FROM favorites WHERE book = ? AND name = ?",
            (primary_name, key, secondary_name),
        )
        conn.execute("DELETE FROM favorites WHERE book = ? AND name = ?", (key, secondary_name))
        conn.execute(
            "INSERT OR REPLACE INTO cards (book, name, uid, text, etag, made_by, size, changed) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (key, primary_name, parsed.uid, parsed.text, tag, maker, size, now),
        )
        _journal(conn, key, secondary_name, True)
        _journal(conn, key, primary_name, False)
        _purge(conn, str(s_row["made_by"]), now)
    return Saved(204, tag)


def deleted_items(who: Who, book: str) -> list[dict[str, Any]]:
    """Soft-deleted cards kept in `deleted` for up to 30 days (newest first)."""
    key = key_of(who, book)
    if key is None or not can_change(who, book):
        raise Refused(403, "need-privileges")
    cutoff = time.time() - KEEP_DELETED_S
    with _db() as conn:
        rows = conn.execute(
            "SELECT rowid AS id, name, uid, text, deleted_by, at FROM deleted "
            "WHERE book = ? AND at >= ? ORDER BY at DESC",
            (key, cutoff),
        ).fetchall()
    return [dict(r) for r in rows]


def restore_deleted(who: Who, book: str, deleted_id: int) -> Saved:
    """Restores one card from `deleted` back into `cards` and records it in the CardDAV sync journal."""
    key = key_of(who, book)
    if key is None:
        raise Refused(404)
    if not can_change(who, book):
        raise Refused(403, "need-privileges")
    with _WRITE, _db(write=True) as conn:
        row = conn.execute(
            "SELECT rowid AS id, name, uid, text, made_by FROM deleted WHERE book = ? AND rowid = ?",
            (key, int(deleted_id)),
        ).fetchone()
        if row is None:
            raise Refused(404)
        name = str(row["name"])
        uid = str(row["uid"])
        text = str(row["text"])
        maker = str(row["made_by"]) or who.uid
        exists = conn.execute(
            "SELECT name FROM cards WHERE book = ? AND (name = ? OR uid = ?)", (key, name, uid)
        ).fetchone()
        if exists is not None:
            raise Refused(409, "already-exists")
        tag = etag_of(text)
        size = len(text.encode("utf-8"))
        count, used = used_by(conn, maker)
        if count >= MAX_CARDS or used + size > MAX_BYTES:
            raise Refused(507, "quota-not-exceeded", ("calx.contacts_full", FULL))
        conn.execute(
            "INSERT INTO cards (book, name, uid, text, etag, made_by, size, changed) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (key, name, uid, text, tag, maker, size, time.time()),
        )
        conn.execute("DELETE FROM deleted WHERE book = ? AND rowid = ?", (key, int(deleted_id)))
        _journal(conn, key, name, False)
    return Saved(201, tag)


def purge_deleted(who: Who, book: str, deleted_id: int | None = None) -> int:
    """Permanently removes one deleted card (or all deleted cards in `book` when deleted_id is None)."""
    key = key_of(who, book)
    if key is None:
        raise Refused(404)
    if not can_change(who, book):
        raise Refused(403, "need-privileges")
    with _WRITE, _db(write=True) as conn:
        if deleted_id is None:
            cur = conn.execute("DELETE FROM deleted WHERE book = ?", (key,))
        else:
            cur = conn.execute("DELETE FROM deleted WHERE book = ? AND rowid = ?", (key, int(deleted_id)))
    return int(cur.rowcount or 0)


# --- one person's data (My data, deleting an account) ---------------------------------------------


def export_of(uid: str) -> dict[str, Any]:
    """Their own contacts, and the Household cards they made, as vCard text."""
    with _db() as conn:
        own = conn.execute("SELECT text FROM cards WHERE book = ? ORDER BY name", (f"p:{uid}",)).fetchall()
        made = conn.execute(
            "SELECT text FROM cards WHERE book = ? AND made_by = ? ORDER BY name", (HOUSEHOLD, uid)
        ).fetchall()
    return {"my_contacts": [r["text"] for r in own], "household_made": [r["text"] for r in made]}


def forget(uid: str) -> int:
    """Deletes their own address book, its kept deleted cards with it; Household keeps what they
    made there (the household's). Returns how many cards went."""
    if not uid or not os.path.exists(DB_PATH):
        return 0
    key = f"p:{uid}"
    with _WRITE, _db(write=True) as conn:
        gone = conn.execute("DELETE FROM cards WHERE book = ?", (key,)).rowcount or 0
        conn.execute("DELETE FROM deleted WHERE book = ?", (key,))
        conn.execute("DELETE FROM journal WHERE book = ?", (key,))
        conn.execute("DELETE FROM books WHERE book = ?", (key,))
        conn.execute("DELETE FROM favorites WHERE uid = ? OR book = ?", (uid, key))
    return int(gone)


# --- per-user favorites (synced across devices in contacts.db) -----------------------------------


def favorites_of(who: Who) -> set[tuple[str, str]]:
    """Returns `(logical_book, name)` pairs starred by `who` across personal and Household books."""
    if not who.uid or who.kind == "guest":
        return set()
    own_key = f"p:{who.uid}"
    with _db() as conn:
        rows = conn.execute(
            "SELECT book, name FROM favorites WHERE uid = ? AND book IN (?, ?)",
            (who.uid, own_key, HOUSEHOLD),
        ).fetchall()
    return {(MINE if str(r["book"]) == own_key else HOUSEHOLD, str(r["name"])) for r in rows}


def is_favorite(who: Who, book: str, name: str) -> bool:
    """Returns True if `who` has starred `(book, name)`."""
    key = key_of(who, book)
    if key is None:
        return False
    with _db() as conn:
        row = conn.execute(
            "SELECT 1 FROM favorites WHERE uid = ? AND book = ? AND name = ?",
            (who.uid, key, name),
        ).fetchone()
    return row is not None


def set_favorite(who: Who, book: str, name: str, favorite: bool) -> bool:
    """Stars or unstars a readable contact for `who` (kids may privately star Household contacts)."""
    key = key_of(who, book)
    if key is None:
        raise Refused(404)
    with _WRITE, _db(write=True) as conn:
        exists = conn.execute("SELECT 1 FROM cards WHERE book = ? AND name = ?", (key, name)).fetchone()
        if exists is None:
            raise Refused(404)
        if favorite:
            conn.execute(
                "INSERT OR IGNORE INTO favorites (uid, book, name) VALUES (?, ?, ?)",
                (who.uid, key, name),
            )
        else:
            conn.execute(
                "DELETE FROM favorites WHERE uid = ? AND book = ? AND name = ?",
                (who.uid, key, name),
            )
    return bool(favorite)
