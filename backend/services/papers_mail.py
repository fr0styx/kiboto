"""Papers › From e-mail (later-papers): a person's own IMAP mailbox, looked at every few minutes, whose
PDF and picture attachments come into that person's Papers Inbox.

- Per person and off until a mailbox is added (at most MAX_PER_PERSON each; kids, guests and helpers
  add none). Nothing is read, made or sent before that: the tables are made with the first mailbox.
- Sign-in is a user name and an app password over TLS (port 993) or STARTTLS (port 143), with
  Python's own imaplib; no other sign-in pages. The password is sealed with the install's secret box
  (secret_box.seal; key_rotation re-seals it through reseal()), and is never sent back, logged or
  put in an error: the answers say has_password only.
- A look takes the unread mail of the chosen folder that came after the last look (by UID, so mail
  without an attachment is never fetched twice and never touched), at most MAX_MESSAGES each time.
  A PDF, PNG, JPEG or WebP attachment up to the mailbox's size cap goes through papers_store's own
  upload (its checks, duplicate refusal, rules), with the mail's sender and date where the file
  names none; it stays in the Inbox (no auto-filing from the background). Each taken paper keeps
  the mail's sender, subject and date (source_of). The mail is then marked read, or moved to a
  folder named Kiboto (copied and marked read where the server cannot move). Mail is never deleted.
- A mailbox whose look fails PAUSE_AFTER times in a row pauses, and its person is told once (their
  phones, and their own alert route or account e-mail). Check now looks at once and resumes it.
- Logs name a mailbox by its id and a problem by its code only: never a host, user, subject or file.
"""

from __future__ import annotations

import contextlib
import imaplib
import os
import re
import socket
import sqlite3
import ssl
import threading
import time
import uuid
from collections.abc import Iterator
from email import policy as email_policy
from email.message import Message
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

from backend import secret_box
from backend.config import logger
from backend.services import papers_store as store
from backend.services.calendar_store import Who

MAX_PER_PERSON = 3
EVERY_CHOICES = (5, 15, 30, 60)
DEFAULT_EVERY_MIN = 15
SIZE_CHOICES = (5, 10, 20, 25)
DEFAULT_MAX_MB = 20
PAUSE_AFTER = 5
MAX_MESSAGES = 50
MAX_MESSAGE_BYTES = 60 * 1024 * 1024
MAX_ATTACHMENTS_PER_MAIL = 20
MAX_FOLDERS = 200
TIMEOUT = 30.0
OWN_FOLDER = "Kiboto"
TAKEN_TYPES = (".pdf", ".png", ".jpg", ".jpeg", ".webp")
SECURITY = ("tls", "starttls")
AFTER = ("read", "move")
# why a look failed, as the page says it: the name is refused, no answer, the secure link failed,
# the sign-in was refused, the folder is gone, the server said no, Papers is full
PROBLEMS = ("host", "connect", "tls", "signin", "folder", "server", "full")

_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")
_LIST_LINE = re.compile(rb'^\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>.+)$')

SCHEMA: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS papers_mailboxes (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        host TEXT NOT NULL,
        port INTEGER NOT NULL,
        security TEXT NOT NULL,
        username TEXT NOT NULL,
        sealed TEXT NOT NULL,
        folder TEXT NOT NULL,
        after TEXT NOT NULL,
        every_min INTEGER NOT NULL,
        max_mb INTEGER NOT NULL,
        paused INTEGER NOT NULL DEFAULT 0,
        fails INTEGER NOT NULL DEFAULT 0,
        problem TEXT NOT NULL DEFAULT '',
        last_check_at REAL NOT NULL DEFAULT 0,
        last_ok_at REAL NOT NULL DEFAULT 0,
        uidvalidity INTEGER NOT NULL DEFAULT 0,
        last_uid INTEGER NOT NULL DEFAULT 0,
        taken INTEGER NOT NULL DEFAULT 0,
        last_taken INTEGER NOT NULL DEFAULT 0,
        last_skipped INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS papers_mailboxes_owner ON papers_mailboxes (owner_id, created_at)",
    """CREATE TABLE IF NOT EXISTS papers_mail_items (
        paper_id TEXT PRIMARY KEY,
        mailbox_id TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        mail_from TEXT NOT NULL,
        subject TEXT NOT NULL,
        mail_date TEXT NOT NULL,
        taken_at REAL NOT NULL
    )""",
)

_WRITE = threading.Lock()
_BUSY: set[str] = set()  # mailboxes being looked at now (the scheduler and Check now never overlap)
_REMOVING: set[str] = set()
_BUSY_LOCK = threading.Lock()


class MailRefused(Exception):
    """A request the page explains in the reader's words: an HTTP status, a code and English words."""

    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


class MailProblem(Exception):
    """Why a look at a mailbox failed: one of PROBLEMS."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --- the tables -----------------------------------------------------------------------------------


def _connect(write: bool) -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    conn: sqlite3.Connection = connect("papers", store.DB_PATH, readonly=not write)
    if write:
        for stmt in SCHEMA:
            conn.execute(stmt)
    return conn


@contextlib.contextmanager
def _writing() -> Iterator[sqlite3.Connection]:
    with _WRITE:
        conn = _connect(True)
        done = False
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
            done = True
        finally:
            if not done:
                conn.rollback()
            conn.close()


def _read(sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    """Rows of a read, or none while nobody has added a mailbox (no file, no table)."""
    if not os.path.exists(store.DB_PATH):
        return []
    conn = _connect(False)
    try:
        return conn.execute(sql, args).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            return []
        raise
    finally:
        conn.close()


def _public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "host": str(row["host"]),
        "port": int(row["port"]),
        "security": str(row["security"]),
        "username": str(row["username"]),
        "has_password": bool(row["sealed"]),
        "folder": str(row["folder"]),
        "folder_name": folder_name(str(row["folder"])),
        "after": str(row["after"]),
        "every_min": int(row["every_min"]),
        "max_mb": int(row["max_mb"]),
        "paused": bool(row["paused"]),
        "fails": int(row["fails"]),
        "problem": str(row["problem"]),
        "last_check_at": float(row["last_check_at"]),
        "last_ok_at": float(row["last_ok_at"]),
        "taken": int(row["taken"]),
        "last_taken": int(row["last_taken"]),
        "last_skipped": int(row["last_skipped"]),
    }


def _refuse_role(who: Who) -> None:
    if not who.uid or who.kind in ("guest", "kid"):
        raise MailRefused(403, "mail_not_for_you", "Taking in papers from e-mail is for adults.")


def limits() -> dict[str, Any]:
    return {
        "max_mailboxes": MAX_PER_PERSON,
        "every_choices": list(EVERY_CHOICES),
        "size_choices": list(SIZE_CHOICES),
        "default_every_min": DEFAULT_EVERY_MIN,
        "default_max_mb": DEFAULT_MAX_MB,
        "pause_after": PAUSE_AFTER,
        "own_folder": OWN_FOLDER,
    }


def mailboxes(who: Who) -> list[dict[str, Any]]:
    """The person's own mailboxes, oldest first. Nobody sees anyone else's."""
    if not who.uid or who.kind == "guest":
        return []
    rows = _read("SELECT * FROM papers_mailboxes WHERE owner_id = ? ORDER BY created_at", (who.uid,))
    return [_public(r) for r in rows]


def paused_count(uid: str) -> int:
    rows = _read("SELECT COUNT(*) AS n FROM papers_mailboxes WHERE owner_id = ? AND paused = 1", (uid,))
    return int(rows[0]["n"]) if rows else 0


def source_of(who: Who, paper_id: str) -> dict[str, str] | None:
    """The mail a paper came in, for its own person: sender, subject and date."""
    rows = _read(
        "SELECT mail_from, subject, mail_date FROM papers_mail_items WHERE paper_id = ? AND owner_id = ?",
        (paper_id, who.uid),
    )
    if not rows:
        return None
    return {"from": str(rows[0]["mail_from"]), "subject": str(rows[0]["subject"]), "date": str(rows[0]["mail_date"])}


# --- what a person sends ----------------------------------------------------------------------------


def _choice(value: Any, choices: tuple[Any, ...], default: Any, code: str, what: str) -> Any:
    if value is None or value == "":
        return default
    if value not in choices:
        raise MailRefused(400, code, f"{what} must be one of {', '.join(str(c) for c in choices)}.")
    return value


def _clean(data: dict[str, Any], old: sqlite3.Row | None = None) -> dict[str, Any]:
    """The mailbox's settings from what was sent, over the old ones; MailRefused names a bad field."""

    def pick(name: str) -> Any:
        value = data.get(name)
        return old[name] if value is None and old is not None else value

    host = str(pick("host") or "").strip().lower().rstrip(".")
    if not _HOST.match(host):
        raise MailRefused(400, "mail_host", "Type the mail server's name, such as imap.example.com.")
    try:
        _resolve_host(host)
    except MailProblem:
        raise MailRefused(
            400, "mail_host", "That mail server name points at this machine or a private service."
        ) from None
    security = _choice(pick("security"), SECURITY, "tls", "mail_security", "Security")
    port = pick("port")
    port = int(port) if port not in (None, "") else (993 if security == "tls" else 143)
    if not 1 <= port <= 65535:
        raise MailRefused(400, "mail_port", "The port must be between 1 and 65535.")
    username = str(pick("username") or "").strip()
    if not username or len(username) > 254 or any(c in username for c in "\r\n\0"):
        raise MailRefused(400, "mail_user", "Type the mailbox's user name, usually the e-mail address.")
    password = data.get("password")
    if password:
        password = str(password)
        if len(password) > 512 or any(c in password for c in "\r\n\0"):
            raise MailRefused(400, "mail_password", "That app password can't be used.")
    elif old is None:
        raise MailRefused(400, "mail_password", "Type the app password of the mailbox.")
    folder = str(pick("folder") or "INBOX").strip()
    if not folder or len(folder) > 200 or any(c in folder for c in "\r\n\0"):
        raise MailRefused(400, "mail_folder", "Pick the folder to watch.")
    return {
        "host": host,
        "port": port,
        "security": security,
        "username": username,
        "password": password or "",
        "folder": folder,
        "after": _choice(pick("after"), AFTER, "read", "mail_after", "After taking"),
        "every_min": _choice(_int_or_none(pick("every_min")), EVERY_CHOICES, DEFAULT_EVERY_MIN, "mail_every", "Every"),
        "max_mb": _choice(_int_or_none(pick("max_mb")), SIZE_CHOICES, DEFAULT_MAX_MB, "mail_size", "Largest file"),
    }


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _own(who: Who, box_id: str) -> sqlite3.Row:
    rows = _read("SELECT * FROM papers_mailboxes WHERE id = ? AND owner_id = ?", (box_id, who.uid))
    if not rows:
        raise MailRefused(404, "mail_not_found", "That mailbox is not there any more.")
    return rows[0]


def try_mailbox(who: Who, data: dict[str, Any], box_id: str = "") -> dict[str, Any]:
    """Signs in with what was typed (or the saved password of the person's mailbox `box_id`) and lists
    the folders, so the person picks one: {"folders": [{"folder", "name"}]}. Changes nothing."""
    _refuse_role(who)
    old = _own(who, box_id) if box_id else None
    cfg = _clean({**data, "folder": data.get("folder") or "INBOX"}, old)
    if not cfg["password"] and old is not None:
        cfg["password"] = _opened(old)
    try:
        conn = _sign_in(cfg)
    except MailProblem as e:
        raise _refusal(e.code) from None
    try:
        return {"folders": _folders(conn)}
    except MailProblem as e:
        raise _refusal(e.code) from None
    finally:
        _close(conn)


def _refusal(code: str) -> MailRefused:
    """A failed sign-in in words: why, never what the server said."""
    words = {
        "host": "That mail server name can't be used.",
        "connect": "The mail server did not answer. Check its name and port.",
        "tls": "A secure link to the mail server could not be made.",
        "signin": "The mail server refused the sign-in. Check the user name and the app password.",
        "folder": "That folder could not be opened.",
        "server": "The mail server refused the request.",
    }
    return MailRefused(400, f"mail_{code}", words.get(code, words["server"]))


def add_mailbox(who: Who, data: dict[str, Any]) -> dict[str, Any]:
    """Adds a mailbox after a sign-in that opens its folder; off until this is done."""
    _refuse_role(who)
    if len(mailboxes(who)) >= MAX_PER_PERSON:
        raise MailRefused(409, "mail_too_many", f"A person can take in from at most {MAX_PER_PERSON} mailboxes.")
    cfg = _clean(data)
    _check_sign_in(cfg)
    store.get_settings(who)  # Papers' own tables first, as an upload would make them
    now = time.time()
    box_id = uuid.uuid4().hex[:16]
    with _writing() as conn:
        count = conn.execute("SELECT COUNT(*) FROM papers_mailboxes WHERE owner_id = ?", (who.uid,)).fetchone()[0]
        if int(count) >= MAX_PER_PERSON:
            raise MailRefused(409, "mail_too_many", f"A person can take in from at most {MAX_PER_PERSON} mailboxes.")
        conn.execute(
            """INSERT INTO papers_mailboxes (id, owner_id, host, port, security, username, sealed, folder, after,
                   every_min, max_mb, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                box_id,
                who.uid,
                cfg["host"],
                cfg["port"],
                cfg["security"],
                cfg["username"],
                secret_box.seal(cfg["password"]),
                cfg["folder"],
                cfg["after"],
                cfg["every_min"],
                cfg["max_mb"],
                now,
                now,
            ),
        )
    logger.info("[Papers] mailbox %s added for taking in papers", box_id)
    return _public(_own(who, box_id))


def change_mailbox(who: Who, box_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Changes a mailbox's settings. A new server, user name, password or folder signs in again first."""
    _refuse_role(who)
    old = _own(who, box_id)
    cfg = _clean(data, old)
    signs_in = bool(cfg["password"]) or any(
        cfg[k] != old[k] for k in ("host", "port", "security", "username", "folder")
    )
    if signs_in:
        _check_sign_in({**cfg, "password": cfg["password"] or _opened(old)})
    sealed = secret_box.seal(cfg["password"]) if cfg["password"] else str(old["sealed"])
    moved = cfg["host"] != old["host"] or cfg["username"] != old["username"] or cfg["folder"] != old["folder"]
    with _writing() as conn:
        conn.execute(
            """UPDATE papers_mailboxes SET host = ?, port = ?, security = ?, username = ?, sealed = ?, folder = ?,
                   after = ?, every_min = ?, max_mb = ?, updated_at = ?,
                   uidvalidity = CASE WHEN ? THEN 0 ELSE uidvalidity END,
                   last_uid = CASE WHEN ? THEN 0 ELSE last_uid END
               WHERE id = ? AND owner_id = ?""",
            (
                cfg["host"],
                cfg["port"],
                cfg["security"],
                cfg["username"],
                sealed,
                cfg["folder"],
                cfg["after"],
                cfg["every_min"],
                cfg["max_mb"],
                time.time(),
                int(moved),
                int(moved),
                box_id,
                who.uid,
            ),
        )
    return _public(_own(who, box_id))


def remove_mailbox(who: Who, box_id: str) -> None:
    """Forgets a mailbox and its password; the papers it brought stay, without their mail note."""
    _own(who, box_id)
    with _BUSY_LOCK:
        _REMOVING.add(box_id)
    try:
        with _writing() as conn:
            conn.execute("DELETE FROM papers_mailboxes WHERE id = ? AND owner_id = ?", (box_id, who.uid))
            conn.execute("DELETE FROM papers_mail_items WHERE mailbox_id = ? AND owner_id = ?", (box_id, who.uid))
    finally:
        with _BUSY_LOCK:
            _REMOVING.discard(box_id)
    logger.info("[Papers] mailbox %s removed", box_id)


def _check_sign_in(cfg: dict[str, Any]) -> None:
    try:
        conn = _sign_in(cfg)
    except MailProblem as e:
        raise _refusal(e.code) from None
    try:
        _select(conn, cfg["folder"])
    except MailProblem as e:
        raise _refusal(e.code) from None
    finally:
        _close(conn)


def _opened(row: sqlite3.Row) -> str:
    try:
        return secret_box.unseal(str(row["sealed"]))
    except secret_box.SecretBoxError:
        return ""


# --- IMAP -----------------------------------------------------------------------------------------


def _tls() -> ssl.SSLContext:
    return ssl.create_default_context()


def _resolve_host(host: str) -> list[str]:
    """Resolves `host` once and validates every IP against loopback, metadata, this machine's own
    addresses, and container/VM bridge subnets; raises MailProblem('host') if refused."""
    from backend.services import ssrf_guard

    if not ssrf_guard.validate_mail_host(host)[0]:
        raise MailProblem("host")
    ips, why = ssrf_guard.resolve_away_from_here(host)
    if why or not ips:
        raise MailProblem("host")
    return ips


class _PinnedIMAP4(imaplib.IMAP4):
    """IMAP4 connecting to a pre-validated IP while keeping `self.host` for STARTTLS SNI/cert checks."""

    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float | None = None) -> None:
        self._pinned_ip = pinned_ip
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        address = (self._pinned_ip, self.port)
        if timeout is not None:
            return socket.create_connection(address, timeout)
        return socket.create_connection(address)


class _PinnedIMAP4_SSL(imaplib.IMAP4_SSL):
    """IMAP4_SSL connecting to a pre-validated IP while keeping `self.host` for TLS SNI/cert checks."""

    def __init__(
        self,
        host: str,
        port: int,
        pinned_ip: str,
        ssl_context: ssl.SSLContext | None = None,
        timeout: float | None = None,
    ) -> None:
        self._pinned_ip = pinned_ip
        super().__init__(host, port, ssl_context=ssl_context, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> ssl.SSLSocket:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        address = (self._pinned_ip, self.port)
        sock = socket.create_connection(address, timeout) if timeout is not None else socket.create_connection(address)
        wrapped = False
        try:
            tls_sock = self.ssl_context.wrap_socket(sock, server_hostname=self.host)
            wrapped = True
            return tls_sock
        finally:
            if not wrapped:
                sock.close()


def _connect_pinned(host: str, port: int, security: str, ips: list[str]) -> imaplib.IMAP4:
    """Connects to the first reachable pinned IP over TLS or STARTTLS, verifying TLS against `host`."""
    last_err: Exception | None = None
    for pinned_ip in ips:
        try:
            if security == "tls":
                return _PinnedIMAP4_SSL(host, port, pinned_ip, ssl_context=_tls(), timeout=TIMEOUT)
            conn: imaplib.IMAP4 = _PinnedIMAP4(host, port, pinned_ip, timeout=TIMEOUT)
            try:
                conn.starttls(ssl_context=_tls())
            except (imaplib.IMAP4.error, ssl.SSLError, OSError):
                _close(conn)
                raise MailProblem("tls") from None
            return conn
        except ssl.SSLError:
            raise MailProblem("tls") from None
        except MailProblem:
            raise
        except (OSError, imaplib.IMAP4.error, EOFError) as exc:
            last_err = exc
    raise MailProblem("connect") from last_err


def _sign_in(cfg: dict[str, Any]) -> imaplib.IMAP4:
    """A signed-in connection, over TLS or STARTTLS only; MailProblem says why not."""
    host, port = str(cfg["host"]), int(cfg["port"])
    ips = _resolve_host(host)
    conn = _connect_pinned(host, port, str(cfg["security"]), ips)
    user, password = str(cfg["username"]), str(cfg["password"])
    try:
        if user.isascii() and password.isascii():
            conn.login(_quoted(user), password)
        else:  # LOGIN carries ASCII only; PLAIN carries UTF-8
            conn.authenticate("PLAIN", lambda _challenge: f"\0{user}\0{password}".encode())
    except (imaplib.IMAP4.error, ValueError):
        _close(conn)
        raise MailProblem("signin") from None
    except (OSError, EOFError):
        _close(conn)
        raise MailProblem("connect") from None
    return conn


def _close(conn: imaplib.IMAP4) -> None:
    with contextlib.suppress(imaplib.IMAP4.error, OSError, EOFError):  # leaving: nothing more to say
        conn.logout()


def _quoted(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def folder_name(folder: str) -> str:
    """A folder's name as people read it: IMAP's modified UTF-7 (RFC 3501 5.1.3) decoded."""
    import base64

    out, i = [], 0
    while i < len(folder):
        if folder[i] != "&":
            out.append(folder[i])
            i += 1
            continue
        end = folder.find("-", i)
        if end < 0:
            out.append(folder[i:])
            break
        chunk = folder[i + 1 : end]
        if not chunk:
            out.append("&")
        else:
            raw = chunk.replace(",", "/")
            try:
                out.append(base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-16-be"))
            except (ValueError, UnicodeDecodeError):
                out.append(folder[i : end + 1])
        i = end + 1
    return "".join(out)


def _folders(conn: imaplib.IMAP4) -> list[dict[str, str]]:
    try:
        typ, data = conn.list()
    except (imaplib.IMAP4.error, OSError, EOFError):
        raise MailProblem("server") from None
    if typ != "OK":
        raise MailProblem("server")
    found: list[str] = []
    for item in data or []:
        line, name = (item[0], item[1]) if isinstance(item, tuple) else (item, None)
        if not isinstance(line, bytes):
            continue
        m = _LIST_LINE.match(line.strip())
        if not m or b"\\noselect" in m.group("flags").lower():
            continue
        raw = name if isinstance(name, bytes) else m.group("name")
        text = raw.decode("utf-8", "replace").strip()
        if text.startswith('"') and text.endswith('"') and len(text) >= 2:
            text = text[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if text and text not in found:
            found.append(text)
    found.sort(key=lambda f: (f.upper() != "INBOX", folder_name(f).lower()))
    return [{"folder": f, "name": folder_name(f)} for f in found[:MAX_FOLDERS]]


def _select(conn: imaplib.IMAP4, folder: str) -> int:
    """Opens the folder for changes; its UIDVALIDITY."""
    try:
        typ, _data = conn.select(_quoted(folder))
        if typ != "OK":
            raise MailProblem("folder")
        _typ, valid = conn.response("UIDVALIDITY")
    except (imaplib.IMAP4.error, OSError, EOFError):
        raise MailProblem("folder") from None
    try:
        return int((valid or [b"0"])[0] or 0)
    except (TypeError, ValueError):
        return 0


def _uid(conn: imaplib.IMAP4, *args: str) -> list[Any]:
    try:
        typ, data = conn.uid(*args)
    except (imaplib.IMAP4.error, OSError, EOFError):
        raise MailProblem("server") from None
    if typ != "OK":
        raise MailProblem("server")
    return list(data or [])


def _new_unread(conn: imaplib.IMAP4, after_uid: int) -> list[int]:
    data = _uid(conn, "SEARCH", "UID", f"{after_uid + 1}:*", "UNSEEN")
    words = b" ".join(d for d in data if isinstance(d, bytes)).split()
    return sorted({int(w) for w in words if w.isdigit() and int(w) > after_uid})[:MAX_MESSAGES]


def _size(conn: imaplib.IMAP4, uid: int) -> int:
    for item in _uid(conn, "FETCH", str(uid), "(RFC822.SIZE)"):
        line = item[0] if isinstance(item, tuple) else item
        m = re.search(rb"RFC822\.SIZE (\d+)", line) if isinstance(line, bytes) else None
        if m:
            return int(m.group(1))
    return 0


def _message(conn: imaplib.IMAP4, uid: int) -> bytes:
    for item in _uid(conn, "FETCH", str(uid), f"(BODY.PEEK[]<0.{MAX_MESSAGE_BYTES + 1}>)"):
        if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], bytes):
            return item[1]
    return b""


def _done_with(conn: imaplib.IMAP4, uid: int, after: str, own_folder_ready: list[bool]) -> None:
    """Marks the mail read, or moves it to the Kiboto folder (copies it there and marks it read when
    the server can't move). Never deletes it."""
    if after != "move":
        _uid(conn, "STORE", str(uid), "+FLAGS", "(\\Seen)")
        return
    if not own_folder_ready[0]:
        names = {f["folder"] for f in _folders(conn)}
        if OWN_FOLDER not in names:
            with contextlib.suppress(imaplib.IMAP4.error):  # made meanwhile: the move below still says
                conn.create(_quoted(OWN_FOLDER))
        own_folder_ready[0] = True
    caps = {str(c).upper() for c in getattr(conn, "capabilities", ())}
    if "MOVE" in caps:
        _uid(conn, "MOVE", str(uid), _quoted(OWN_FOLDER))
    else:
        _uid(conn, "COPY", str(uid), _quoted(OWN_FOLDER))
        _uid(conn, "STORE", str(uid), "+FLAGS", "(\\Seen)")


# --- one mail -------------------------------------------------------------------------------------


def _header(msg: Message, name: str) -> str:
    try:
        return " ".join(str(msg.get(name, "") or "").split())
    except (ValueError, TypeError, IndexError, LookupError, AttributeError):
        return ""


def _mail_note(msg: Message) -> dict[str, str]:
    display, address = parseaddr(_header(msg, "From"))
    date = ""
    raw_date = _header(msg, "Date")
    if raw_date:
        try:
            date = parsedate_to_datetime(raw_date).date().isoformat()
        except (ValueError, TypeError, IndexError, OverflowError):
            date = ""
    return {
        "from_name": display.strip()[:120],
        "from": (f"{display.strip()} <{address}>" if display.strip() else address)[:200],
        "subject": _header(msg, "Subject")[:200],
        "date": date,
    }


def _attachments(msg: Message) -> list[tuple[str, str, Message]]:
    """(file name, content type, part) of each PDF or picture attachment."""
    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        try:
            name = str(part.get_filename() or "").strip()
        except (ValueError, TypeError, IndexError, LookupError, AttributeError):
            continue
        if name and os.path.splitext(name.replace("\\", "/"))[1].lower() in TAKEN_TYPES:
            out.append((name, str(part.get_content_type() or ""), part))
    return out


def take_mail(who: Who, box_id: str, raw: bytes, max_bytes: int) -> dict[str, int]:
    """Takes one mail's attachments into the person's Inbox: {"taken", "skipped", "found"}.
    MailProblem("full") when Papers has no room."""
    counts = {"taken": 0, "skipped": 0, "found": 0}
    try:
        msg = BytesParser(policy=email_policy.default).parsebytes(raw)
    except (ValueError, TypeError, IndexError, LookupError, AttributeError):
        return counts
    note = _mail_note(msg)
    hints = {"sender": note["from_name"] or note["from"], "doc_date": note["date"]}
    attachments = _attachments(msg)
    if len(attachments) > MAX_ATTACHMENTS_PER_MAIL:
        excess = len(attachments) - MAX_ATTACHMENTS_PER_MAIL
        counts["found"] += excess
        counts["skipped"] += excess
        attachments = attachments[:MAX_ATTACHMENTS_PER_MAIL]
    for name, ctype, part in attachments:
        counts["found"] += 1
        try:
            payload = part.get_payload(decode=True)
        except (ValueError, TypeError, IndexError, LookupError, AttributeError):
            payload = None
        if not isinstance(payload, bytes) or not payload or len(payload) > max_bytes:
            counts["skipped"] += 1
            continue
        try:
            paper, _filed = store.upload_paper(
                who,
                filename=name,
                content=payload,
                content_type=ctype,
                scope="personal",
                hints=hints,
                auto_file=False,
            )
        except store.PapersError as e:
            if e.status == 507:
                raise MailProblem("full") from None
            if e.status != 409:  # the same file is already in Papers: nothing to take
                counts["skipped"] += 1
            continue
        _remember(who, box_id, str(paper.get("id") or ""), note)
        counts["taken"] += 1
    return counts


def _remember(who: Who, box_id: str, paper_id: str, note: dict[str, str]) -> None:
    if not paper_id:
        return
    with _BUSY_LOCK:
        if box_id in _REMOVING:
            return
    with _writing() as conn:
        exists = conn.execute(
            "SELECT 1 FROM papers_mailboxes WHERE id = ? AND owner_id = ?", (box_id, who.uid)
        ).fetchone()
        if not exists:
            return
        conn.execute(
            """INSERT OR REPLACE INTO papers_mail_items (paper_id, mailbox_id, owner_id, mail_from, subject, mail_date,
                   taken_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (paper_id, box_id, who.uid, note["from"], note["subject"], note["date"], time.time()),
        )


# --- a look ---------------------------------------------------------------------------------------


def _look(who: Who, row: sqlite3.Row) -> dict[str, int]:
    """Signs in, takes what is new, and keeps the place it got to after each mail."""
    box_id = str(row["id"])
    password = _opened(row)
    if not password:
        raise MailProblem("signin")
    conn = _sign_in({**dict(row), "password": password})
    counts = {"taken": 0, "skipped": 0}
    try:
        valid = _select(conn, str(row["folder"]))
        after_uid = int(row["last_uid"]) if valid and valid == int(row["uidvalidity"]) else 0
        ready = [False]
        for uid in _new_unread(conn, after_uid):
            size = _size(conn, uid)
            if size <= 0 or size > MAX_MESSAGE_BYTES:
                counts["skipped"] += 1
            else:
                raw = _message(conn, uid)
                if not raw or len(raw) > MAX_MESSAGE_BYTES:
                    counts["skipped"] += 1
                else:
                    got = take_mail(who, box_id, raw, int(row["max_mb"]) * 1024 * 1024)
                    counts["taken"] += got["taken"]
                    counts["skipped"] += got["skipped"]
                    if got["found"] and got["found"] > got["skipped"]:
                        _done_with(conn, uid, str(row["after"]), ready)
            with _writing() as db:
                db.execute(
                    "UPDATE papers_mailboxes SET uidvalidity = ?, last_uid = ? WHERE id = ?", (valid, uid, box_id)
                )
    finally:
        _close(conn)
    return counts


def _person(owner_id: str) -> tuple[Who | None, str, bool]:
    """(who, username, gone) for a mailbox's owner: no Who when they may not take in mail now."""
    from backend import helper_access
    from backend.users_db import get_user_by_id

    user = get_user_by_id(owner_id)
    if user is None:
        return None, "", True
    role = str(user.get("role_id") or "")
    if user.get("status") != "active" or role in ("guest", "kid", helper_access.ROLE):
        return None, "", False
    scopes = user.get("scopes") or []
    admin = "*" in scopes or "system:config" in scopes
    return Who(owner_id, "admin" if admin else "adult", admin), str(user.get("username") or ""), False


def check(box_id: str, who: Who | None = None, now: float | None = None) -> dict[str, Any]:
    """Looks at one mailbox now (the scheduler, or its person's Check now, which resumes a paused one).
    Returns the mailbox as the page shows it, with "busy" when a look is already running."""
    with _BUSY_LOCK:
        if box_id in _BUSY or box_id in _REMOVING:
            return {"busy": True}
        _BUSY.add(box_id)
    try:
        return _check(box_id, who, time.time() if now is None else now)
    finally:
        with _BUSY_LOCK:
            _BUSY.discard(box_id)


def _check(box_id: str, who: Who | None, now: float) -> dict[str, Any]:
    rows = _read("SELECT * FROM papers_mailboxes WHERE id = ?", (box_id,))
    if not rows or (who is not None and str(rows[0]["owner_id"]) != who.uid):
        raise MailRefused(404, "mail_not_found", "That mailbox is not there any more.")
    row = rows[0]
    owner, username, gone = _person(str(row["owner_id"]))
    if gone:
        _forget_owner(str(row["owner_id"]))
        return {"busy": False}
    if owner is None:
        if who is not None:
            raise MailRefused(403, "mail_not_for_you", "Taking in papers from e-mail is for adults.")
        return {"busy": False}
    try:
        counts = _look(owner, row)
    except MailProblem as e:
        _failed(row, e.code, now, username)
    else:
        with _writing() as conn:
            conn.execute(
                """UPDATE papers_mailboxes SET paused = 0, fails = 0, problem = '', last_check_at = ?, last_ok_at = ?,
                       taken = taken + ?, last_taken = ?, last_skipped = ? WHERE id = ?""",
                (now, now, counts["taken"], counts["taken"], counts["skipped"], box_id),
            )
    after = _read("SELECT * FROM papers_mailboxes WHERE id = ?", (box_id,))
    return {"busy": False, "mailbox": _public(after[0]) if after else None}


def _failed(row: sqlite3.Row, code: str, now: float, username: str) -> None:
    fails = int(row["fails"]) + 1
    pauses = fails >= PAUSE_AFTER and not bool(row["paused"])
    with _writing() as conn:
        cur = conn.execute(
            "UPDATE papers_mailboxes SET fails = ?, problem = ?, last_check_at = ?, paused = ? WHERE id = ?",
            (fails, code, now, int(fails >= PAUSE_AFTER), str(row["id"])),
        )
        updated = cur.rowcount > 0
    logger.info("[Papers] mailbox %s: look failed (%s), %d in a row", str(row["id"]), code, fails)
    if pauses and updated:
        tell_paused(username, str(row["username"]))


def tell_paused(username: str, mailbox: str) -> bool:
    """Tells the person once that a mailbox paused: their phones, and their own route or account e-mail."""
    from backend.services import notifications, web_push

    if not username:
        return False
    text = {
        "title_key": "alert.papers_mail.paused_title",  # gitleaks:allow (a text key)
        "msg_key": "alert.papers_mail.paused_msg",  # gitleaks:allow (a text key)
        "params": {"mailbox": mailbox, "count": PAUSE_AFTER},
    }
    title_en = "Papers stopped taking in e-mail"
    msg_en = f"Papers paused {mailbox} after {PAUSE_AFTER} failed looks. Open Papers › From e-mail to check it."
    title, message = notifications.in_language(title_en, msg_en, text, notifications.person_language(username))
    sent = False
    try:
        results = web_push.notify(title, message, level="warning", url="/#/papers", users=[username])
        sent = any(200 <= s < 300 for s in results.values())
    except (OSError, ValueError, RuntimeError):
        logger.warning("[Papers] the push about a paused mailbox failed")
    return notifications.notify_person(username, title_en, msg_en, level="warning", text=text) or sent


def _forget_owner(owner_id: str) -> None:
    """A deleted account's mailboxes go, with their passwords."""
    with _writing() as conn:
        conn.execute("DELETE FROM papers_mailboxes WHERE owner_id = ?", (owner_id,))
        conn.execute("DELETE FROM papers_mail_items WHERE owner_id = ?", (owner_id,))


def due(now: float) -> list[str]:
    """Mailboxes whose next look is due: not paused, last looked at `every_min` minutes ago or more."""
    rows = _read("SELECT id, every_min, last_check_at FROM papers_mailboxes WHERE paused = 0 ORDER BY last_check_at")
    return [str(r["id"]) for r in rows if now - float(r["last_check_at"]) >= int(r["every_min"]) * 60 - 5]


def tick(now: float | None = None) -> int:
    """The scheduler's minute: looks at each due mailbox, one after another. How many were looked at."""
    now = time.time() if now is None else now
    looked = 0
    for box_id in due(now):
        try:
            check(box_id, now=now)
        except (MailRefused, OSError, sqlite3.Error, ValueError) as e:
            logger.warning("[Papers] mailbox %s could not be looked at: %s", box_id, type(e).__name__)
            continue
        looked += 1
    return looked


def reseal() -> int:
    """key_rotation: every mailbox password sealed again with the current key."""
    rows = _read("SELECT id, sealed FROM papers_mailboxes")
    count = 0
    for row in rows:
        value = str(row["sealed"])
        if not secret_box.is_sealed(value):
            continue
        try:
            plain = secret_box.unseal(value)
        except secret_box.SecretBoxError:
            continue
        with _writing() as conn:
            conn.execute("UPDATE papers_mailboxes SET sealed = ? WHERE id = ?", (secret_box.seal(plain), row["id"]))
        count += 1
    return count
