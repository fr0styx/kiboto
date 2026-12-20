"""Text inside files for the File Explorer's search (ADR 0020), from Kib's keyword index.

"Names and text inside" looks up the words in the index Kib already keeps of the folders it reads
(rag_chunks_fts), with the same access filter as Kib's own search and the per-file check after it,
so a person finds only files they may open. Nothing is read from the disks: a sleeping disk stays
asleep, and a file's place, size and time come from the index. Encrypted folders are never in
the index; when the search covers one the answer says so. Cloud folders and other servers (ADR
0021) are never in it either: they can't be added, the index is not asked about them, and a
search inside one says so. Guests do not search text.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from backend.config import logger
from backend.db_crypto import sqlite3 as index_sqlite
from backend.encrypted_places import roots as encrypted_roots
from backend.services.remote_guard import under_remotes

HIT_START = "\x02"
HIT_END = "\x03"
MAX_WORDS = 8
MAX_FILES = 500
RESERVED = {"and", "or", "not", "near"}  # FTS5 operators, never words to look for
# what opening or reading Kib's index may raise: the index's own driver (SQLCipher when the index
# is encrypted) and the standard one, a locked or missing file, an index being encrypted
INDEX_ERRORS = (index_sqlite.Error, sqlite3.Error, OSError, RuntimeError, ValueError, TypeError, KeyError)


def allowed(principal: Any) -> bool:
    """Everyone but guests, kids too (only what they may open is found)."""
    return principal is not None and str(getattr(principal, "role_id", "") or "").lower() != "guest"


def all_words_query(raw: str) -> str:
    """An FTS5 query that needs every word (each with its simple plural or as a prefix), safe
    for any input."""
    from backend.services.rag_text import build_safe_fts5_query, text_tokens

    words: list[str] = []
    for tok in text_tokens((raw or "").lower()):
        if tok not in RESERVED and tok not in words and len(tok) <= 64:
            words.append(tok)
    groups = [build_safe_fts5_query(w, remove_stopwords=False) for w in words[:MAX_WORDS]]
    return " AND ".join(f"({g})" for g in groups if g)


def snippet_parts(snippet: str) -> list[dict[str, Any]]:
    """The snippet as pieces, the matched words marked: [{"text": "...", "hit": bool}]."""
    parts: list[dict[str, Any]] = []
    for i, chunk in enumerate((snippet or "").split(HIT_START)):
        if i == 0:
            hit, rest = "", chunk
        else:
            hit, _, rest = chunk.partition(HIT_END)
        if hit:
            parts.append({"text": hit, "hit": True})
        if rest:
            parts.append({"text": rest.replace(HIT_END, ""), "hit": False})
    return parts


def _subtrees(roots: list[str]) -> tuple[str, list[Any]]:
    from backend.services.rag_engine_search import RagSearchMixin

    clauses = [RagSearchMixin._build_subtree_clause(r, "f") for r in roots]
    if not clauses or any(sql == "1=1" for sql, _ in clauses):
        return "1=1", []
    return "(" + " OR ".join(sql for sql, _ in clauses) + ")", [a for _, args in clauses for a in args]


def find(conn: Any, roots: list[str], raw_query: str, principal: Any, limit: int = MAX_FILES) -> list[dict[str, Any]]:
    """Files under `roots` whose text (or name) holds every word, best first, one row per file."""
    from backend.services.rag_engine_search import RagSearchMixin

    match = all_words_query(raw_query)
    roots = [r for r in roots if not under_remotes(r)]  # never in the index (ADR 0021)
    if not match or not roots:
        return []
    rbac_sql, rbac_args = RagSearchMixin._build_rbac_clause(principal, "f")
    sub_sql, sub_args = _subtrees(roots)
    enc = encrypted_roots()  # never in the index; as if one had slipped in
    not_enc = " ".join("AND substr(f.canonical_path, 1, ?) != ?" for _ in enc)
    sql = (
        "SELECT f.canonical_path, f.file_name, f.size_bytes, f.mtime_ns, "
        "snippet(rag_chunks_fts, 2, ?, ?, '…', 16) AS snip "
        "FROM rag_chunks_fts JOIN document_chunks c ON c.chunk_id = rag_chunks_fts.rowid "
        "JOIN indexed_files f ON f.file_id = c.file_id "
        f"WHERE rag_chunks_fts MATCH ? AND f.parse_status = 'ok' AND {rbac_sql} AND {sub_sql} {not_enc} "
        "ORDER BY bm25(rag_chunks_fts, 5.0, 3.0, 1.0, 2.0) LIMIT ?"
    )
    enc_args = [a for prefix in enc for a in (len(prefix), prefix)]
    args = [HIT_START, HIT_END, match, *rbac_args, *sub_args, *enc_args, max(1, limit) * 4]
    rows = conn.execute(sql, args).fetchall()
    may_open = RagSearchMixin._post_rbac_checker(principal)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path, name, size, mtime_ns, snip in rows:
        if path in seen or not _shown(path, roots) or not may_open(path):
            continue
        seen.add(path)
        out.append(
            {
                "name": name,
                "path": path,
                "is_dir": False,
                "size": int(size or 0),
                "mtime": (mtime_ns or 0) / 1e9,
                "found_by": "text",
                "snippet": (snip or "").replace(HIT_START, "").replace(HIT_END, ""),
                "snippet_parts": snippet_parts(snip or ""),
            }
        )
        if len(out) >= limit:
            break
    return out


def _shown(path: str, roots: list[str]) -> bool:
    """Not inside a hidden folder below the folder searched, as the name search leaves them out."""
    from backend.fsutil import is_protected

    if is_protected(path) or under_remotes(path):
        return False
    for root in roots:
        base = root.rstrip("/") or "/"
        if path.startswith(base + "/") or base == "/":
            rel = path[len(base) :].lstrip("/")
            return not any(part.startswith(".") for part in rel.split("/"))
    return True


def open_index() -> Any:
    """A read connection to Kib's index, or None when there is no index yet."""
    try:
        from backend.services import rag_engine

        if not os.path.exists(rag_engine.RAG_DB_PATH) and rag_engine._RAG_ENGINE is None:
            return None
        engine = rag_engine.get_rag_engine()
        if not os.path.exists(engine.db_path):
            return None
        return engine._search_conn()
    except INDEX_ERRORS:  # an index being encrypted, or one that can't be opened: names only
        logger.info("text search: Kib's index could not be opened", exc_info=True)
        return None


def search(roots: list[str], raw_query: str, principal: Any) -> tuple[list[dict[str, Any]], str]:
    """The text hits and the index's state: "ready" or "none" (no index, or it can't be read)."""
    conn = open_index()
    if conn is None:
        return [], "none"
    try:
        return find(conn, roots, raw_query, principal), "ready"
    except INDEX_ERRORS:  # a damaged index answers names only, never an error page
        logger.warning("text search failed; showing name matches only", exc_info=True)
        return [], "none"
    finally:
        conn.close()


def watched_folders() -> tuple[list[str], list[str]]:
    """The folders Kib reads, and those it was told to forget."""
    try:
        from backend.services.rag_engine import get_rag_engine

        cfg = get_rag_engine().get_config()
    except INDEX_ERRORS:
        logger.debug("text search: Kib's settings could not be read", exc_info=True)
        return [], []
    return list(cfg.get("watched_paths") or []), list(cfg.get("excluded_paths") or [])


def covered(path: str | None, watched: list[str], excluded: list[str]) -> bool:
    """Whether the text of files in `path` is in the index (a folder Kib reads, not forgotten).
    Without a path (every storage folder): whether Kib reads any folder at all."""
    from backend.services.rag_engine_indexing import folder_inside, in_encrypted

    if not path:
        return bool(watched)
    norm = os.path.normpath(path)
    if in_encrypted(norm + os.sep) or under_remotes(norm) or folder_inside(norm, excluded):
        return False
    return bool(folder_inside(norm, watched))


def encrypted_in(roots: list[str], principal: Any) -> bool:
    """Whether an encrypted folder this person may open lies in (or holds) the folders searched:
    its files are never in the index, so the results say so."""
    from backend import encrypted_places
    from backend.services import encrypted_index
    from backend.services.encrypted_access import may_browse_place

    username = str(getattr(principal, "username", "") or "")
    tops = [encrypted_index.plain_path(n) for n in encrypted_index.folders() if encrypted_index.may_open(n, username)]
    tops += [p for p in encrypted_places.places() if may_browse_place(username, p)]
    for plain in tops:
        for root in roots:
            r = os.path.normpath(root)
            if r == plain or plain.startswith(r.rstrip("/") + "/") or r.startswith(plain + "/"):
                return True
    return False


def homes_in_index(watched: list[str]) -> bool:
    """The admin option "index everyone's home folder": whether Kib reads the folder of homes."""
    from backend import places

    homes = os.path.normpath(places.homes_root())
    return any(os.path.normpath(w) == homes for w in watched)


class FolderRefused(ValueError):
    """A folder that can't go into the text index, with the reason a person reads."""


def change_folder(action: str, path: str) -> bool:
    """Adds a folder to the folders Kib reads ("add") or takes it off ("remove"), as Kib's own
    folder settings do: a folder Kib was told to forget comes off that list when added again, one
    inside a forgotten folder is refused (so is a cloud folder or server), and a folder on a
    sleeping disk waits in Kib's queue until the disk is awake anyway. Returns whether it waits."""
    from backend.services.rag_engine import get_rag_engine
    from backend.services.rag_engine_indexing import folder_inside
    from backend.services.rag_standby import is_backing_disk_in_standby

    if action != "remove" and under_remotes(path):
        raise FolderRefused(
            "Cloud folders and other servers stay out of the text index: they would be downloaded whole."
        )
    rag = get_rag_engine()
    cfg = rag.get_config()
    watched = [os.path.normpath(str(p)) for p in (cfg.get("watched_paths") or []) if str(p).strip()]
    excluded = [os.path.normpath(str(p)) for p in (cfg.get("excluded_paths") or []) if str(p).strip()]
    if action == "remove":
        from backend.services import media_folders

        rag.update_config({"watched_paths": [w for w in watched if w != path]})
        rag.remove_deferred_path(path)
        media_folders.forget(path)  # added again later, it starts at both apps (FM-22)
        return False
    parent = folder_inside(path, [e for e in excluded if e != path])
    if parent:
        raise FolderRefused(f"Kib was told to forget {parent}, which holds this folder. Add {parent} again first.")
    cfg = rag.update_config(
        {
            "watched_paths": watched if path in watched else [*watched, path],
            "excluded_paths": [e for e in excluded if e != path],
        }
    )
    if is_backing_disk_in_standby(path):
        rag.enqueue_deferred_path(path, reason="disk_standby", priority=1)
        return True
    _read_soon(rag, cfg, path)
    return False


def excluded(path: str) -> bool:
    """Kib was told to forget this folder or one that holds it."""
    from backend.services.rag_engine import get_rag_engine

    norm = os.path.normpath(str(path or "").strip())
    told = [
        os.path.normpath(str(p)) for p in (get_rag_engine().get_config().get("excluded_paths") or []) if str(p).strip()
    ]
    return any(norm == e or norm.startswith(e.rstrip(os.sep) + os.sep) for e in told)


def forget_home(home: str) -> int:
    """A removed person's home folder, and folders inside it, leave the folders Kib reads and the
    ones it was told to forget, and its queue. How many entries went."""
    from backend.services.rag_engine import get_rag_engine

    top = os.path.normpath(str(home or "").strip())
    if not top or top == os.sep:
        return 0
    rag = get_rag_engine()
    cfg = rag.get_config()
    changes: dict[str, list[str]] = {}
    gone = 0
    from backend.services import media_folders

    for key in ("watched_paths", "excluded_paths"):
        now = [os.path.normpath(str(p)) for p in (cfg.get(key) or []) if str(p).strip()]
        kept = [p for p in now if p != top and not p.startswith(top + os.sep)]
        if len(kept) != len(now):
            changes[key] = kept
            gone += len(now) - len(kept)
        if key == "watched_paths":
            for p in set(now) - set(kept):
                media_folders.forget(p)
    if changes:
        rag.update_config(changes)
    rag.remove_deferred_path(top)
    return gone


def _read_soon(rag: Any, cfg: dict[str, Any], path: str) -> None:
    """Kib reads the folder now when it may (switched on, within its hours); never in tests."""
    from backend.settings import test_mode

    if test_mode() or not cfg.get("enabled", True) or not cfg.get("auto_learn_on_spinup", True):
        return
    if rag.is_within_learning_schedule()[0]:
        rag.start_background_sync(
            paths=[path], respect_standby=bool(cfg.get("respect_standby", True)), force_wake=False
        )
