"""Locked notebooks in Notes (later-notes): sealed at rest, open 15 minutes in one sign-in, the owner's alone."""

from __future__ import annotations

import io
import logging
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import pytest
from starlette.requests import Request

from backend.api import notes as api
from backend.api import notes_locked as lapi
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import folder_keyslots as fk
from backend.services import notes_locked as nl
from backend.services import notes_store as ns
from backend.services.calendar_store import Who

PASS = "correct horse battery"
SECRET_TITLE = "Bank letters Ostrich"
SECRET_BODY = "PIN hint: Zebra-crossing-77\n- [ ] call the bank\n#private"


def _person(uid: str, *, role: str = "share_user", scopes: list[str] | None = None) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
        }
    )


def _req(token: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/notes/locked/x",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
            "query_string": b"",
        }
    )


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(ns, "DB_PATH", str(tmp_path / "notes.db"))
    monkeypatch.setattr(ns, "_RAG_HOOKS", [])
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})  # quick stand-in settings for tests
    monkeypatch.setattr(nl, "_OPEN", {})
    return tmp_path


async def _setup(alice: AuthenticatedPrincipal) -> tuple[str, str]:
    """Alice's second notebook "Private" with one note in it; returns (notebook id, note id)."""
    await api.get_notes_overview(principal=alice)  # her first notebook, General, is made on first look
    nb = (await api.create_notebook(api.NotebookCreate(scope="personal", name="Private"), principal=alice))["notebook"]
    note = await api.create_note(
        api.NoteCreate(notebook_id=nb["id"], title=SECRET_TITLE, body=SECRET_BODY, tags=["bank"]), principal=alice
    )
    return nb["id"], note["note"]["id"]


async def _lock(alice: AuthenticatedPrincipal, nb_id: str, token: str = "tok-alice-1") -> dict[str, Any]:
    return await lapi.lock_notebook(nb_id, lapi.Passphrase(passphrase=PASS), _req(token), principal=alice)


@pytest.mark.asyncio
async def test_locking_seals_the_notes_and_hides_them_everywhere_else(isolated: Path, caplog):
    alice = _person("u-alice")
    nb_id, note_id = await _setup(alice)
    caplog.set_level(logging.DEBUG)
    done = await _lock(alice, nb_id)
    assert done["locked"] is True and done["notes"] == 1 and done["open_until"]

    ov = await api.get_notes_overview(principal=alice)
    assert all(n["id"] != note_id for n in ov["notes"])
    nb = next(n for n in ov["notebooks"] if n["id"] == nb_id)
    assert nb["locked"] is True and nb["note_count"] == 1
    assert not any(t["name"] == "bank" for t in ov["tags"])
    assert all(t["id"] != note_id for t in ov["link_targets"])
    assert (await api.get_notes_overview(q="Zebra", principal=alice))["notes"] == []
    assert (await api.get_notes_overview(q="Ostrich", principal=alice))["notes"] == []
    assert ns.notes_for_rag("u-alice") == [] and ns.notes_for_rag("u-alice", "Zebra") == []  # Kib never reads them
    with pytest.raises(Exception) as missing:
        await api.get_note(note_id, principal=alice)
    assert getattr(missing.value, "status_code", 0) == 404
    data, _ = ns.export_notes_zip(Who(uid="u-alice"))
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert not any("ostrich" in n.lower() for n in names)

    # at rest: neither the title, the text nor the passphrase is anywhere in the database
    for path in isolated.glob("notes.db*"):
        raw = path.read_bytes()
        for word in (b"Ostrich", b"Zebra-crossing", PASS.encode(), b"call the bank"):
            assert word not in raw, (path.name, word)
    with sqlite3.connect(isolated / "notes.db") as db:
        assert db.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM notes_fts").fetchone()[0] == 0
    assert PASS not in caplog.text


@pytest.mark.asyncio
async def test_open_for_this_sign_in_only_and_for_fifteen_minutes(isolated: Path, monkeypatch):
    alice = _person("u-alice")
    nb_id, note_id = await _setup(alice)
    await _lock(alice, nb_id, "tok-a")
    listed = await lapi.list_locked_notes(nb_id, _req("tok-a"), principal=alice)
    assert [n["title"] for n in listed["notes"]] == [SECRET_TITLE]
    assert listed["notes"][0]["locked"] is True and listed["notes"][0]["tags"] == ["bank", "private"]

    # another browser of the same person: still locked
    with pytest.raises(ApiError) as other:
        await lapi.list_locked_notes(nb_id, _req("tok-b"), principal=alice)
    assert other.value.status_code == 423

    # 15 minutes later this one is locked again
    real = nl._now
    monkeypatch.setattr(nl, "_now", lambda: real() + nl.OPEN_FOR_S + 1)
    with pytest.raises(ApiError) as later:
        await lapi.list_locked_notes(nb_id, _req("tok-a"), principal=alice)
    assert later.value.status_code == 423
    monkeypatch.setattr(nl, "_now", real)

    # the passphrase opens it again; Lock now closes it
    opened = await lapi.open_notebook(nb_id, lapi.Passphrase(passphrase=PASS), _req("tok-b"), principal=alice)
    assert opened["open_until"] > real()
    assert (await lapi.get_locked_note(nb_id, note_id, _req("tok-b"), principal=alice))["note"]["body"] == SECRET_BODY
    await lapi.close_notebook(nb_id, _req("tok-b"), principal=alice)
    with pytest.raises(ApiError) as closed:
        await lapi.get_locked_note(nb_id, note_id, _req("tok-b"), principal=alice)
    assert closed.value.status_code == 423


@pytest.mark.asyncio
async def test_a_wrong_passphrase_opens_nothing_and_is_never_repeated(isolated: Path, caplog):
    alice = _person("u-alice")
    nb_id, _ = await _setup(alice)
    await _lock(alice, nb_id)
    caplog.set_level(logging.DEBUG)
    wrong = "not-the-passphrase-123"
    with pytest.raises(ApiError) as bad:
        await lapi.open_notebook(nb_id, lapi.Passphrase(passphrase=wrong), _req("tok-z"), principal=alice)
    assert bad.value.status_code == 403
    assert wrong not in str(bad.value.detail) and PASS not in str(bad.value.detail)
    assert wrong not in caplog.text and PASS not in caplog.text
    with pytest.raises(ApiError):
        await lapi.remove_lock(nb_id, lapi.Passphrase(passphrase=wrong), _req("tok-z"), principal=alice)


@pytest.mark.asyncio
async def test_only_the_owner_and_never_an_administrator(isolated: Path):
    alice = _person("u-alice")
    admin = _person("u-admin", role="admin", scopes=["*"])
    nb_id, note_id = await _setup(alice)
    await _lock(alice, nb_id, "tok-a")
    for intruder, tok in ((admin, "tok-a"), (admin, "tok-adm"), (_person("u-bob"), "tok-bob")):
        with pytest.raises(ApiError) as no:
            await lapi.open_notebook(nb_id, lapi.Passphrase(passphrase=PASS), _req(tok), principal=intruder)
        assert no.value.status_code == 404
        with pytest.raises(ApiError) as no_list:
            await lapi.list_locked_notes(nb_id, _req(tok), principal=intruder)
        assert no_list.value.status_code == 404
        with pytest.raises(ApiError):
            await lapi.get_locked_note(nb_id, note_id, _req(tok), principal=intruder)


@pytest.mark.asyncio
async def test_household_and_mirrored_notebooks_cant_be_locked(isolated: Path, monkeypatch):
    alice = _person("u-alice")
    ov = await api.get_notes_overview(principal=alice)
    general = next(n for n in ov["notebooks"] if n["scope"] == "personal")
    household = next(n for n in ov["notebooks"] if n["scope"] == "household")
    with pytest.raises(ApiError) as shared:
        await _lock(alice, household["id"])
    assert shared.value.status_code == 409 and shared.value.detail and "shared" in str(shared.value.detail)
    with pytest.raises(ApiError) as short:
        await lapi.lock_notebook(general["id"], lapi.Passphrase(passphrase="short"), _req("t"), principal=alice)
    assert short.value.status_code == 400

    nb_id, _ = await _setup(alice)
    with ns.writing() as conn:
        conn.execute("UPDATE notebooks SET mirror_enabled = 1, mirror_path = '/x' WHERE id = ?", (nb_id,))
    with pytest.raises(ApiError) as mirrored:
        await _lock(alice, nb_id)
    assert mirrored.value.status_code == 409


@pytest.mark.asyncio
async def test_the_only_notebook_locks_without_a_helper_and_nothing_is_left_behind(isolated: Path):
    """Locking the last open notebook under Mine needs no second one made first: an empty open one
    comes with the lock, and every notebook can be deleted again afterwards (none is stuck)."""
    alice = _person("u-alice")
    ov = await api.get_notes_overview(principal=alice)
    general = next(n for n in ov["notebooks"] if n["scope"] == "personal")
    await api.create_note(api.NoteCreate(notebook_id=general["id"], title="Keys", body="spare key"), principal=alice)
    done = await _lock(alice, general["id"])
    assert done["locked"] is True and done["notes"] == 1 and done["new_notebook_id"]

    mine = [n for n in (await api.get_notes_overview(principal=alice))["notebooks"] if n["scope"] == "personal"]
    assert sorted((n["name"], n["locked"]) for n in mine) == [("General", True), ("General 2", False)]
    fresh = next(n for n in mine if not n["locked"])
    assert fresh["id"] == done["new_notebook_id"] and fresh["note_count"] == 0
    loose = (await api.create_note(api.NoteCreate(title="Loose"), principal=alice))["note"]
    assert loose["notebook_id"] == fresh["id"]  # new notes land in the open one
    # a second notebook that is still open is enough: no new one each time
    other = (await api.create_notebook(api.NotebookCreate(scope="personal", name="Spare"), principal=alice))["notebook"]
    assert (await _lock(alice, other["id"]))["new_notebook_id"] is None

    # the lock comes off and the notebook that came with it can go: none is stuck
    await lapi.remove_lock(general["id"], lapi.Passphrase(passphrase=PASS), _req("tok-alice-1"), principal=alice)
    await api.delete_note(loose["id"], principal=alice)
    assert (await api.delete_notebook(fresh["id"], principal=alice))["status"] == "ok"
    await api.delete_notebook(other["id"], principal=alice)
    mine = [n for n in (await api.get_notes_overview(principal=alice))["notebooks"] if n["scope"] == "personal"]
    assert [n["name"] for n in mine] == ["General"]


@pytest.mark.asyncio
async def test_no_word_of_a_locked_note_stays_anywhere_in_the_file(isolated: Path):
    """Not in the search index (it keeps words in lower case, in older segments and delete marks),
    nor in freed space inside pages, nor in the write-ahead log: the file's bytes are read."""
    alice = _person("u-alice")
    ov = await api.get_notes_overview(principal=alice)
    general = next(n for n in ov["notebooks"] if n["scope"] == "personal")
    for i in range(40):  # other notes around it, so pages are shared and reused
        await api.create_note(
            api.NoteCreate(notebook_id=general["id"], title=f"Groceries {i}", body="milk bread " * 30), principal=alice
        )
    nb = (await api.create_notebook(api.NotebookCreate(scope="personal", name="Vault"), principal=alice))["notebook"]
    note = (
        await api.create_note(
            api.NoteCreate(notebook_id=nb["id"], title="Quokkatitle", body="the safe code is wombatmarker 4711"),
            principal=alice,
        )
    )["note"]
    for i in range(3):  # earlier versions, and the index rewritten each time
        note = (
            await api.update_note(
                note["id"],
                api.NoteUpdate(body=f"wombatmarker draft {i} numbatword", if_match=note["etag"]),
                principal=alice,
            )
        )["note"]
    await _lock(alice, nb["id"])

    for path in isolated.glob("notes.db*"):
        raw = path.read_bytes().lower()
        for word in (b"quokkatitle", b"wombatmarker", b"numbatword", b"safe code"):
            assert word not in raw, (path.name, word)
    # the other notes are still found, and what is deleted from here on is overwritten too
    assert len((await api.get_notes_overview(q="groceries", principal=alice))["notes"]) == 40
    with ns.writing() as conn:
        assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1


@pytest.mark.asyncio
async def test_writing_in_an_open_locked_notebook(isolated: Path):
    alice = _person("u-alice")
    nb_id, note_id = await _setup(alice)
    r = _req("tok-a")
    await _lock(alice, nb_id, "tok-a")
    made = (
        await lapi.create_locked_note(
            nb_id, api.NoteCreate(title="Second", body="- [ ] one\n- [x] two", tags=["x"]), r, principal=alice
        )
    )["note"]
    assert made["checklist_total"] == 2 and made["locked"] is True
    ticked = (
        await lapi.toggle_locked_checklist(nb_id, made["id"], api.ChecklistToggle(line_index=0), r, principal=alice)
    )["note"]
    assert ticked["checklist_done"] == 2
    cleared = (
        await lapi.bulk_locked_checklist(
            nb_id, made["id"], api.ChecklistBulk(action="clear_completed"), r, principal=alice
        )
    )["note"]
    assert cleared["body"] == ""
    first = (await lapi.get_locked_note(nb_id, note_id, r, principal=alice))["note"]
    saved = (
        await lapi.update_locked_note(
            nb_id, note_id, api.NoteUpdate(title="Renamed", pinned=True, if_match=first["etag"]), r, principal=alice
        )
    )["note"]
    assert saved["etag"] != first["etag"]
    assert saved["title"] == "Renamed" and saved["pinned"] is True and saved["body"] == SECRET_BODY
    with pytest.raises(ApiError) as stale:
        await lapi.update_locked_note(nb_id, note_id, api.NoteUpdate(title="x", if_match='"old"'), r, principal=alice)
    assert stale.value.status_code == 409
    with pytest.raises(ApiError) as move:
        await lapi.update_locked_note(nb_id, note_id, api.NoteUpdate(notebook_id="elsewhere"), r, principal=alice)
    assert move.value.status_code == 409

    resp = await lapi.export_locked_notebook(nb_id, r, principal=alice)
    names = zipfile.ZipFile(io.BytesIO(resp.body)).namelist()
    assert len(names) == 2
    md = await lapi.export_locked_note(nb_id, note_id, r, principal=alice)
    assert b"Renamed" in md.body

    await lapi.delete_locked_note(nb_id, made["id"], r, principal=alice)
    assert len((await lapi.list_locked_notes(nb_id, r, principal=alice))["notes"]) == 1
    assert (await api.list_deleted_notes(principal=alice))["items"] == []

    # plain notes can't be moved, copied or imported into it
    ov = await api.get_notes_overview(principal=alice)
    general = next(n for n in ov["notebooks"] if n["scope"] == "personal" and not n["locked"])
    plain = (await api.create_note(api.NoteCreate(notebook_id=general["id"], title="Plain"), principal=alice))["note"]
    with pytest.raises(ApiError) as into:
        await api.update_note(plain["id"], api.NoteUpdate(notebook_id=nb_id), principal=alice)
    assert into.value.status_code == 409
    with pytest.raises(ApiError):
        await api.create_note(api.NoteCreate(notebook_id=nb_id, title="x"), principal=alice)
    # a new note with no notebook named lands in an open one, never the locked one
    loose = (await api.create_note(api.NoteCreate(title="Loose"), principal=alice))["note"]
    assert loose["notebook_id"] == general["id"]


@pytest.mark.asyncio
async def test_removing_the_lock_brings_back_plain_searchable_notes(isolated: Path):
    alice = _person("u-alice")
    nb_id, note_id = await _setup(alice)
    await _lock(alice, nb_id, "tok-a")
    gone = await lapi.remove_lock(nb_id, lapi.Passphrase(passphrase=PASS), _req("tok-c"), principal=alice)
    assert gone == {"locked": False, "notes": 1}
    found = (await api.get_notes_overview(q="Zebra", principal=alice))["notes"]
    assert [n["id"] for n in found] == [note_id]
    assert found[0]["title"] == SECRET_TITLE
    with pytest.raises(ApiError) as not_locked:
        await lapi.list_locked_notes(nb_id, _req("tok-a"), principal=alice)
    assert not_locked.value.status_code == 409


@pytest.mark.asyncio
async def test_deleting_a_locked_notebook_needs_no_passphrase_and_removes_its_notes(isolated: Path):
    alice = _person("u-alice")
    nb_id, _ = await _setup(alice)
    await _lock(alice, nb_id, "tok-a")
    nl._OPEN.clear()
    out = await api.delete_notebook(nb_id, principal=alice)
    assert out["removed_locked_notes"] == 1 and out["trashed_notes"] == 0
    with sqlite3.connect(isolated / "notes.db") as db:
        assert db.execute("SELECT COUNT(*) FROM locked_notes").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM notebook_locks").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_a_note_deleted_before_locking_comes_back_to_an_open_notebook(isolated: Path):
    alice = _person("u-alice")
    nb_id, _ = await _setup(alice)
    old = (await api.create_note(api.NoteCreate(notebook_id=nb_id, title="Old one"), principal=alice))["note"]
    await api.delete_note(old["id"], principal=alice)
    await _lock(alice, nb_id)
    back = (await api.restore_deleted_note(old["id"], principal=alice))["note"]
    assert back["notebook_id"] != nb_id


def test_a_damaged_sealed_note_says_so():
    key = fk.new_folder_key()
    sealed = nl._seal(key, "nb", "n1", {"title": "t"})
    assert nl._unseal(key, "nb", "n1", sealed) == {"title": "t"}
    for broken in (sealed[:-4] + "AAAA", "v9:" + sealed[3:], "rubbish"):
        with pytest.raises(ns.Refused) as bad:
            nl._unseal(key, "nb", "n1", broken)
        assert bad.value.code == "locked_note_damaged"
    with pytest.raises(ns.Refused):
        nl._unseal(key, "nb", "n2", sealed)  # bound to its own note: copied onto another, it opens nothing


def test_no_sign_in_token_no_session():
    with pytest.raises(ns.Refused):
        nl.session_of("")
    assert nl.session_of("abc") != "abc" and len(nl.session_of("abc")) == 64


def test_through_the_app_with_two_sign_ins_and_a_limit_on_wrong_passphrases(
    client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(ns, "DB_PATH", str(tmp_path / "notes.db"))
    monkeypatch.setattr(ns, "_RAG_HOOKS", [])
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})
    monkeypatch.setattr(nl, "_OPEN", {})
    from backend import rate_limit

    rate_limit.reset()
    tokens = [client.post("/api/auth/login", json={"password": "admin"}).json()["token"] for _ in range(2)]
    one, two = ({"Authorization": f"Bearer {t}"} for t in tokens)
    assert client.get("/api/notes/overview", headers=one).status_code == 200  # makes the first notebook
    nb = client.post("/api/notes/notebooks", json={"scope": "personal", "name": "Diary"}, headers=one).json()
    nb_id = nb["notebook"]["id"]
    assert client.post("/api/notes", json={"notebook_id": nb_id, "title": "Dear diary"}, headers=one).status_code == 201
    r = client.post(f"/api/notes/locked/{nb_id}/lock", json={"passphrase": PASS}, headers=one)
    assert r.status_code == 200, r.text
    assert PASS not in r.text
    assert client.get(f"/api/notes/locked/{nb_id}/notes", headers=one).status_code == 200
    assert client.get(f"/api/notes/locked/{nb_id}/notes", headers=two).status_code == 423
    for _ in range(10):
        bad = client.post(f"/api/notes/locked/{nb_id}/open", json={"passphrase": "wrong-wrong"}, headers=two)
        assert bad.status_code == 403 and "wrong-wrong" not in bad.text
    assert client.post(f"/api/notes/locked/{nb_id}/open", json={"passphrase": PASS}, headers=two).status_code == 429
    rate_limit.reset()
    assert client.post(f"/api/notes/locked/{nb_id}/open", json={"passphrase": PASS}, headers=two).status_code == 200
    assert client.get(f"/api/notes/locked/{nb_id}/notes", headers=two).json()["notes"][0]["title"] == "Dear diary"


@pytest.mark.asyncio
async def test_locked_notebook_keys_evict_on_desktop_lock_session_end_and_notebook_delete(isolated: Path):
    import secrets

    from backend import users_db

    u_alice = users_db.create_user(f"nla_{secrets.token_hex(4)}", "Alice", "GoodPass123!")
    u_bob = users_db.create_user(f"nlb_{secrets.token_hex(4)}", "Bob", "GoodPass123!")
    alice = _person(u_alice["id"])
    bob = _person(u_bob["id"])
    nb_a, _ = await _setup(alice)
    nb_b, _ = await _setup(bob)

    # Create real sessions in users_db for Alice (2 sessions) and Bob (1 session)
    tok_a1 = users_db.create_user_session(u_alice["id"], u_alice["username"], "127.0.0.1", "ua")
    tok_a2 = users_db.create_user_session(u_alice["id"], u_alice["username"], "127.0.0.1", "ua")
    tok_b1 = users_db.create_user_session(u_bob["id"], u_bob["username"], "127.0.0.1", "ua")
    await _lock(alice, nb_a, tok_a1)
    await lapi.open_notebook(nb_a, lapi.Passphrase(passphrase=PASS), _req(tok_a2), principal=alice)
    await _lock(bob, nb_b, tok_b1)

    # 1. Desktop lock evicts only tok_a1's key
    assert users_db.set_session_locked(tok_a1, True) is True
    with pytest.raises(ApiError) as locked_err:
        await lapi.list_locked_notes(nb_a, _req(tok_a1), principal=alice)
    assert locked_err.value.status_code == 423
    assert (await lapi.list_locked_notes(nb_a, _req(tok_a2), principal=alice))["notes"]

    # 2. Revoking single session evicts tok_a2's key
    users_db.revoke_user_session(tok_a2)
    with pytest.raises(ApiError) as rev_err:
        await lapi.list_locked_notes(nb_a, _req(tok_a2), principal=alice)
    assert rev_err.value.status_code == 423

    # 3. sessions_ended / revoke_all_sessions_for_user evicts Alice's keys, not Bob's
    tok_a3 = users_db.create_user_session(u_alice["id"], u_alice["username"], "127.0.0.1", "ua")
    await lapi.open_notebook(nb_a, lapi.Passphrase(passphrase=PASS), _req(tok_a3), principal=alice)
    users_db.revoke_all_sessions_for_user(u_alice["id"])
    with pytest.raises(ApiError) as all_err:
        await lapi.list_locked_notes(nb_a, _req(tok_a3), principal=alice)
    assert all_err.value.status_code == 423
    assert (await lapi.list_locked_notes(nb_b, _req(tok_b1), principal=bob))["notes"]

    # 4. Deleting a locked notebook evicts its key from _OPEN immediately
    assert (nl.session_of(tok_b1), nb_b) in nl._OPEN
    await api.delete_notebook(nb_b, principal=bob)
    assert all(k[1] != nb_b for k in nl._OPEN)


@pytest.mark.asyncio
async def test_locked_export_zip_423_rename_counts_mirror_rw_and_remove_lock_rag(isolated: Path):
    alice = _person("u-alice")
    tok = "sess-alice-reaudit"

    nb = (await api.create_notebook(api.NotebookCreate(scope="personal", name="Vault"), principal=alice))["notebook"]
    note = (
        await api.create_note(
            api.NoteCreate(notebook_id=nb["id"], scope="personal", title="Tax Pin", body="Quarterly tax details"),
            principal=alice,
        )
    )["note"]
    await _lock(alice, nb["id"], tok)

    # 1. Plain export.zip on a locked notebook returns HTTP 423 (never 200 empty ZIP)
    with pytest.raises(ApiError) as exc_zip:
        await api.export_notebook_zip(nb["id"], principal=alice)
    assert exc_zip.value.status_code == 423
    assert exc_zip.value.error == "notebook_locked"

    # 2. rename_notebook returns accurate locked=True and note_count from locked_notes
    renamed = (await api.rename_notebook(nb["id"], api.NotebookRename(name="Vault 2026"), principal=alice))["notebook"]
    assert renamed["locked"] is True
    assert renamed["note_count"] == 1

    # 3. configure_notebook_mirror rejects locked notebooks even inside _rw()
    with pytest.raises(ApiError) as exc_mirror:
        await api.configure_notebook_mirror(
            nb["id"],
            api.NotebookMirrorConfig(enabled=True, folder_path="/tmp/mirror"),
            principal=alice,
        )
    assert exc_mirror.value.status_code == 409

    # 4. remove_lock re-indexes restored plain notes into RAG
    indexed: list[dict[str, object]] = []
    ns.register_rag_hook(indexed.append)
    try:
        res = await lapi.remove_lock(nb["id"], lapi.Passphrase(passphrase=PASS), _req(tok), principal=alice)
        assert res["locked"] is False
        assert res["notes"] == 1
        assert any(n.get("id") == note["id"] and n.get("title") == "Tax Pin" for n in indexed)
    finally:
        ns.unregister_rag_hook(indexed.append)
