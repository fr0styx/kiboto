"""Tests for backend.services.notes_store and backend.api.notes (Wave 2 Notes app)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from backend import helper_access, owned
from backend.api import notes as api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import notes_store as ns


def _person(
    uid: str, *, role: str = "share_user", scopes: list[str] | None = None, **extra: Any
) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
            **extra,
        }
    )


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(ns, "DB_PATH", str(tmp_path / "notes.db"))
    monkeypatch.setattr(ns, "_RAG_HOOKS", [])
    return tmp_path


def test_helper_access_blocks_notes():
    assert "/api/notes" in helper_access.NEVER


@pytest.mark.asyncio
async def test_privacy_isolation_guests_kids_and_admins(isolated: Path):
    alice = _person("u-alice")
    bob = _person("u-bob")
    admin = _person("u-admin", role="admin", scopes=["*"])
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])
    guest = _person("u-guest", role="guest", scopes=["shares:read"])

    # Guest & ALL non-person tokens are refused with 403
    with pytest.raises(HTTPException) as exc_g:
        await api.get_notes_overview(principal=guest)
    assert exc_g.value.status_code == 403

    for flag in ("is_api_token", "is_stream_ticket", "is_console_ticket", "is_system"):
        non_person = _person("u-alice", **{flag: True})
        with pytest.raises(ApiError) as exc_tok:
            await api.get_notes_overview(principal=non_person)
        assert exc_tok.value.status_code == 403

    # Invalid scope filter rejected
    with pytest.raises(HTTPException) as exc_sc:
        await api.get_notes_overview(scope="bogus", principal=alice)
    assert exc_sc.value.status_code == 400

    # Alice creates a private personal note -> Bob AND Admin MUST NEVER see or access it
    created = await api.create_note(
        api.NoteCreate(
            scope="personal",
            title="Alice Secret Plan",
            body="Private ideas #secret\n- [ ] Hidden task",
            tags=["diary"],
            pinned=True,
        ),
        principal=alice,
    )
    note = created["note"]
    assert note["scope"] == "personal"
    assert note["pinned"] is True
    assert "secret" in note["tags"] and "diary" in note["tags"]
    assert note["checklist_done"] == 0 and note["checklist_total"] == 1

    for intruder in (bob, admin, kid):
        ov = await api.get_notes_overview(principal=intruder)
        assert all(n["id"] != note["id"] for n in ov["notes"])
        with pytest.raises(HTTPException) as exc_get:
            await api.get_note(note["id"], principal=intruder)
        assert exc_get.value.status_code == 404
        with pytest.raises(HTTPException) as exc_upd:
            await api.update_note(note["id"], api.NoteUpdate(title="Hacked"), principal=intruder)
        assert exc_upd.value.status_code == 404
        with pytest.raises(HTTPException) as exc_del:
            await api.delete_note(note["id"], principal=intruder)
        assert exc_del.value.status_code == 404
        with pytest.raises(HTTPException) as exc_rev:
            await api.get_note_revisions(note["id"], principal=intruder)
        assert exc_rev.value.status_code == 404
        with pytest.raises(HTTPException) as exc_exp:
            await api.export_note_markdown(note["id"], principal=intruder)
        assert exc_exp.value.status_code == 404

    # Household note: adult & admin can edit, kid is strictly read-only
    hh = await api.create_note(
        api.NoteCreate(
            scope="household",
            title="Grocery List",
            body="- [ ] Milk\n- [x] Bread\n#groceries",
        ),
        principal=alice,
    )
    hh_id = hh["note"]["id"]
    assert hh["note"]["checklist_done"] == 1 and hh["note"]["checklist_total"] == 2

    # Kid can read household note & overview, and create own personal note
    kid_ov = await api.get_notes_overview(principal=kid)
    assert any(n["id"] == hh_id and n["can_edit"] is False for n in kid_ov["notes"])
    assert kid_ov["me"]["can_edit_household"] is False
    kid_read = await api.get_note(hh_id, principal=kid)
    assert kid_read["note"]["title"] == "Grocery List"

    kid_own = await api.create_note(api.NoteCreate(scope="personal", title="Homework", body="Math p.12"), principal=kid)
    assert kid_own["note"]["can_edit"] is True

    # Kid cannot create Household notebook or note, or modify/delete/toggle Household note
    with pytest.raises(HTTPException) as exc_knb:
        await api.create_notebook(api.NotebookCreate(scope="household", name="Kids Room"), principal=kid)
    assert exc_knb.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kn:
        await api.create_note(api.NoteCreate(scope="household", title="Nope"), principal=kid)
    assert exc_kn.value.status_code == 403

    with pytest.raises(HTTPException) as exc_ku:
        await api.update_note(hh_id, api.NoteUpdate(title="Candy"), principal=kid)
    assert exc_ku.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kc:
        await api.toggle_note_checklist(hh_id, api.ChecklistToggle(line_index=0), principal=kid)
    assert exc_kc.value.status_code == 403

    with pytest.raises(HTTPException) as exc_kd:
        await api.delete_note(hh_id, principal=kid)
    assert exc_kd.value.status_code == 403

    # Admin can edit Household note
    edited = await api.update_note(hh_id, api.NoteUpdate(body="- [x] Milk\n- [x] Bread\n- [ ] Apples"), principal=admin)
    assert edited["note"]["checklist_done"] == 2 and edited["note"]["checklist_total"] == 3


@pytest.mark.asyncio
async def test_notebooks_crud_and_moving_notes(isolated: Path):
    alice = _person("u-alice")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])

    ov = await api.get_notes_overview(principal=alice)
    assert len(ov["notebooks"]) == 2  # default General (personal) + Household

    # Cannot delete the last notebook in a scope
    default_personal = next(nb for nb in ov["notebooks"] if nb["scope"] == "personal")
    with pytest.raises(HTTPException) as exc_last:
        await api.delete_notebook(default_personal["id"], principal=alice)
    assert exc_last.value.status_code == 400

    # Create a new personal notebook, duplicate rejected with 409
    nb_res = await api.create_notebook(api.NotebookCreate(scope="personal", name="Recipes"), principal=alice)
    nb_id = nb_res["notebook"]["id"]
    with pytest.raises(ApiError) as exc_dup:
        await api.create_notebook(api.NotebookCreate(scope="personal", name="recipes"), principal=alice)
    assert exc_dup.value.status_code == 409

    # Rename notebook & reject duplicate rename
    renamed = await api.rename_notebook(nb_id, api.NotebookRename(name="Cooking"), principal=alice)
    assert renamed["notebook"]["name"] == "Cooking"
    with pytest.raises(ApiError) as exc_rdup:
        await api.rename_notebook(nb_id, api.NotebookRename(name="General"), principal=alice)
    assert exc_rdup.value.status_code == 409

    # Kid cannot rename or delete Household notebook
    hh_nb = next(nb for nb in ov["notebooks"] if nb["scope"] == "household")
    with pytest.raises(HTTPException) as exc_kr:
        await api.rename_notebook(hh_nb["id"], api.NotebookRename(name="Nope"), principal=kid)
    assert exc_kr.value.status_code == 403
    with pytest.raises(HTTPException) as exc_kdel:
        await api.delete_notebook(hh_nb["id"], principal=kid)
    assert exc_kdel.value.status_code == 403

    # Create note in Cooking, delete Cooking -> note soft-deleted, restore falls back to default personal notebook
    n = (await api.create_note(api.NoteCreate(notebook_id=nb_id, title="Pasta", body="Boil water"), principal=alice))[
        "note"
    ]
    del_res = await api.delete_notebook(nb_id, principal=alice)
    assert del_res["trashed_notes"] == 1

    deleted = (await api.list_deleted_notes(principal=alice))["items"]
    assert any(x["id"] == n["id"] for x in deleted)

    restored = (await api.restore_deleted_note(n["id"], principal=alice))["note"]
    assert restored["notebook_id"] == default_personal["id"]
    assert restored["deleted_at"] is None


@pytest.mark.asyncio
async def test_checklists_fts5_search_revisions_and_export(isolated: Path):
    alice = _person("u-alice")
    created = await api.create_note(
        api.NoteCreate(
            title="Weekend Trip",
            body="Pack gear:\n- [ ] Tent\n- [ ] Lantern\n```bash\n#notatag\n```\n#outdoors",
            tags=["travel"],
        ),
        principal=alice,
    )
    nid = created["note"]["id"]
    assert "notatag" not in created["note"]["tags"]
    assert "outdoors" in created["note"]["tags"] and "travel" in created["note"]["tags"]

    # Toggle checklist line directly
    toggled = (await api.toggle_note_checklist(nid, api.ChecklistToggle(line_index=1), principal=alice))["note"]
    assert "- [x] Tent" in toggled["body"]
    assert toggled["checklist_done"] == 1 and toggled["checklist_total"] == 2

    toggled_off = (
        await api.toggle_note_checklist(nid, api.ChecklistToggle(line_index=1, checked=False), principal=alice)
    )["note"]
    assert "- [ ] Tent" in toggled_off["body"]

    # Invalid checklist line errors
    with pytest.raises(HTTPException) as exc_not_cl:
        await api.toggle_note_checklist(nid, api.ChecklistToggle(line_index=0), principal=alice)
    assert exc_not_cl.value.status_code == 400
    with pytest.raises(HTTPException) as exc_oob:
        await api.toggle_note_checklist(nid, api.ChecklistToggle(line_index=99), principal=alice)
    assert exc_oob.value.status_code == 400

    # ETag optimistic locking conflict
    with pytest.raises(ApiError) as exc_etag:
        await api.update_note(nid, api.NoteUpdate(title="Conflict", if_match='"stale"'), principal=alice)
    assert exc_etag.value.status_code == 409

    # Revision history capped at 20 + 1-click restore
    for i in range(25):
        await api.update_note(nid, api.NoteUpdate(body=f"Revision content #{i}\n- [ ] Lantern"), principal=alice)
    revs = (await api.get_note_revisions(nid, principal=alice))["revisions"]
    assert len(revs) == ns.MAX_REVISIONS

    target_rev = revs[-1]
    restored = (await api.restore_note_revision(nid, target_rev["id"], principal=alice))["note"]
    assert restored["body"] == target_rev["body"]

    with pytest.raises(HTTPException) as exc_r404:
        await api.restore_note_revision(nid, 999999, principal=alice)
    assert exc_r404.value.status_code == 404

    # FTS5 search by title, body, tag, and filters
    res_title = await api.get_notes_overview(q="Weekend", principal=alice)
    assert len(res_title["notes"]) == 1 and res_title["notes"][0]["id"] == nid
    res_tag = await api.get_notes_overview(tag="travel", principal=alice)
    assert len(res_tag["notes"]) == 1
    res_sym = await api.get_notes_overview(q="---", principal=alice)  # fallback path
    assert isinstance(res_sym["notes"], list)

    # Export single note as .md download
    exp = await api.export_note_markdown(nid, principal=alice)
    assert exp.status_code == 200
    assert exp.headers["x-content-type-options"] == "nosniff"
    assert "attachment; filename=" in exp.headers["content-disposition"]
    assert ".md" in exp.headers["content-disposition"]
    body_text = bytes(exp.body).decode("utf-8")
    assert 'title: "Weekend Trip"' in body_text
    assert "# Weekend Trip" in body_text


@pytest.mark.asyncio
async def test_30_day_trash_restore_purge_and_autoprune(isolated: Path):
    alice = _person("u-alice")
    n1 = (await api.create_note(api.NoteCreate(title="Keep Me", body="Important"), principal=alice))["note"]
    n2 = (await api.create_note(api.NoteCreate(title="Purge Me", body="Temp"), principal=alice))["note"]
    n3 = (await api.create_note(api.NoteCreate(title="Old Trash", body="Expired"), principal=alice))["note"]

    await api.delete_note(n1["id"], principal=alice)
    await api.delete_note(n2["id"], principal=alice)
    await api.delete_note(n3["id"], principal=alice)

    # Soft-deleted notes excluded from active overview and FTS5 search
    ov = await api.get_notes_overview(q="Important", principal=alice)
    assert ov["notes"] == []
    assert ov["counts"]["deleted"] == 3

    # Age n3 past 30 days directly in SQLite to verify auto-pruning
    expired_ts = time.time() - ns.KEEP_DELETED_S - 120
    with ns._rw() as conn:
        conn.execute("UPDATE notes SET deleted_at = ? WHERE id = ?", (expired_ts, n3["id"]))

    deleted = (await api.list_deleted_notes(principal=alice))["items"]
    ids = {x["id"] for x in deleted}
    assert ids == {n1["id"], n2["id"]}
    assert n3["id"] not in ids

    # Restore n1 -> back in active list & searchable again
    await api.restore_deleted_note(n1["id"], principal=alice)
    ov_after = await api.get_notes_overview(q="Important", principal=alice)
    assert len(ov_after["notes"]) == 1 and ov_after["notes"][0]["id"] == n1["id"]

    # Purge n2 permanently
    purged = await api.purge_one_deleted_note(n2["id"], principal=alice)
    assert purged["removed"] == 1
    assert (await api.list_deleted_notes(principal=alice))["items"] == []

    # Empty trash endpoint
    await api.delete_note(n1["id"], principal=alice)
    emptied = await api.empty_deleted_notes(principal=alice)
    assert emptied["removed"] == 1
    assert (await api.list_deleted_notes(principal=alice))["items"] == []


@pytest.mark.asyncio
async def test_markdown_mirror_security_and_atomic_sync(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")
    ro_user = _person("u-ro", scopes=["shares:read"])

    share_root = isolated / "shares"
    mirror_dir = share_root / "notes_mirror"
    outside_dir = isolated / "outside"
    mirror_dir.mkdir(parents=True)
    outside_dir.mkdir(parents=True)
    symlink_dir = share_root / "link_mirror"
    symlink_dir.symlink_to(mirror_dir)

    monkeypatch.setattr(ns, "ALLOWED_BROWSE_ROOTS", [str(share_root)])
    monkeypatch.setattr(ns, "check_user_path_access", lambda p, pr, write=False: None)
    monkeypatch.setattr(ns, "refuse_encrypted_mount", lambda p: None)
    monkeypatch.setattr(ns, "refuse_system_folder", lambda p: None)
    monkeypatch.setattr(ns, "refuse_private_inside", lambda p, pr: None)
    monkeypatch.setattr(ns.remote_guard, "require_reachable", lambda p: None)
    like_calls: list[str] = []
    monkeypatch.setattr(owned, "like_folder", lambda p: like_calls.append(p) or True)

    ov = await api.get_notes_overview(principal=alice)
    nb_id = next(nb["id"] for nb in ov["notebooks"] if nb["scope"] == "personal")

    # Path traversal, outside root, null byte, symlink, and non-writable principal MUST be rejected
    for bad_path in (
        "",
        str(mirror_dir) + "/../outside",
        str(outside_dir),
        str(mirror_dir) + "\x00bad",
        str(symlink_dir),
        str(share_root / "does_not_exist"),
    ):
        with pytest.raises(HTTPException) as exc_bad:
            await api.configure_notebook_mirror(
                nb_id,
                api.NotebookMirrorConfig(enabled=True, folder_path=bad_path),
                principal=alice,
            )
        assert exc_bad.value.status_code in (400, 403)

    # Read-only principal refused by _principal_can_write_path
    with pytest.raises(ns.Refused) as exc_ro:
        ns.validate_mirror_folder(str(mirror_dir), ro_user)
    assert exc_ro.value.status == 403

    # Note created BEFORE enabling mirror does NOT write to disk (zero HDD wakes!)
    note = (
        await api.create_note(api.NoteCreate(notebook_id=nb_id, title="Zero Wake", body="On SSD"), principal=alice)
    )["note"]
    assert list(mirror_dir.iterdir()) == []

    # Sync fails when mirror disabled
    with pytest.raises(HTTPException) as exc_dis:
        await api.sync_notebook_mirror(nb_id, principal=alice)
    assert exc_dis.value.status_code == 400

    # Enable mirror -> syncs existing note atomically & applies owned.like_folder
    cfg = await api.configure_notebook_mirror(
        nb_id,
        api.NotebookMirrorConfig(enabled=True, folder_path=str(mirror_dir)),
        principal=alice,
    )
    assert cfg["notebook"]["mirror_enabled"] is True
    assert cfg["notebook"]["synced"] == 1
    md_files = list(mirror_dir.glob("*.md"))
    assert len(md_files) == 1
    assert "Zero Wake" in md_files[0].read_text(encoding="utf-8")
    assert len(like_calls) == 1

    # Updating title replaces old mirrored file with new sanitized filename
    old_file = md_files[0]
    await api.update_note(note["id"], api.NoteUpdate(title="Renamed / Safe: Title", body="Updated"), principal=alice)
    assert not old_file.exists()
    new_files = list(mirror_dir.glob("*.md"))
    assert len(new_files) == 1
    assert "renamed-safe-title-" in new_files[0].name
    assert "Updated" in new_files[0].read_text(encoding="utf-8")

    # Explicit manual sync succeeds
    sync_res = await api.sync_notebook_mirror(nb_id, principal=alice)
    assert sync_res["synced"] == 1

    # Soft-deleting note removes mirrored .md file
    await api.delete_note(note["id"], principal=alice)
    assert list(mirror_dir.glob("*.md")) == []

    # Disable mirror cleanly
    off = await api.configure_notebook_mirror(
        nb_id,
        api.NotebookMirrorConfig(enabled=False, folder_path=""),
        principal=alice,
    )
    assert off["notebook"]["mirror_enabled"] is False


@pytest.mark.asyncio
async def test_rag_hooks_and_strict_per_user_isolation(isolated: Path):
    alice = _person("u-alice")
    bob = _person("u-bob")
    admin = _person("u-admin", role="admin", scopes=["*"])

    seen: list[dict[str, Any]] = []

    def _ok_hook(payload: dict[str, Any]) -> None:
        seen.append(payload)

    def _broken_hook(_payload: dict[str, Any]) -> None:
        raise RuntimeError("RAG unavailable")

    ns.register_rag_hook(_ok_hook)
    ns.register_rag_hook(_broken_hook)

    a_note = (
        await api.create_note(
            api.NoteCreate(scope="personal", title="Alice Quantum Key", body="Super secret photons"),
            principal=alice,
        )
    )["note"]
    h_note = (
        await api.create_note(
            api.NoteCreate(scope="household", title="WiFi Router Guide", body="Photons fiber modem"),
            principal=alice,
        )
    )["note"]

    # Hook received both events and broken hook never blocked note creation
    assert len(seen) == 2
    assert seen[0]["owner_id"] == "u-alice" and seen[0]["scope"] == "personal"
    assert seen[1]["owner_id"] == "" and seen[1]["scope"] == "household"

    # notes_for_rag strictly isolates Alice's personal note from Bob and Admin
    alice_hits = ns.notes_for_rag("u-alice", query="photons")
    assert {h["id"] for h in alice_hits} == {a_note["id"], h_note["id"]}

    bob_hits = ns.notes_for_rag("u-bob", query="photons")
    assert [h["id"] for h in bob_hits] == [h_note["id"]]

    admin_hits = ns.notes_for_rag("u-admin", query="photons")
    assert [h["id"] for h in admin_hits] == [h_note["id"]]

    # Unfiltered notes_for_rag also isolates cleanly and omits deleted notes
    await api.delete_note(h_note["id"], principal=alice)
    assert [h["id"] for h in ns.notes_for_rag("u-alice")] == [a_note["id"]]
    assert ns.notes_for_rag("u-bob") == []
    assert ns.notes_for_rag("") == []

    ns.unregister_rag_hook(_ok_hook)
    ns.unregister_rag_hook(_broken_hook)


@pytest.mark.asyncio
async def test_edge_cases_moves_filters_quotas_and_mirror_lifecycle(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])

    # Read on fresh DB before any write exercises _ro() initialization
    with pytest.raises(HTTPException) as exc_fresh:
        await api.get_note("missing-id", principal=alice)
    assert exc_fresh.value.status_code == 404

    ov = await api.get_notes_overview(principal=alice)
    p_nb = next(nb["id"] for nb in ov["notebooks"] if nb["scope"] == "personal")
    h_nb = next(nb["id"] for nb in ov["notebooks"] if nb["scope"] == "household")

    # Notebook name validation & missing notebook errors
    with pytest.raises(HTTPException):
        await api.create_notebook(api.NotebookCreate(scope="personal", name="   "), principal=alice)
    with pytest.raises(HTTPException):
        await api.rename_notebook(p_nb, api.NotebookRename(name="   "), principal=alice)
    with pytest.raises(HTTPException):
        await api.rename_notebook("no-such-nb", api.NotebookRename(name="Valid"), principal=alice)
    with pytest.raises(HTTPException):
        await api.delete_notebook("no-such-nb", principal=alice)
    with pytest.raises(HTTPException):
        await api.configure_notebook_mirror("no-such-nb", api.NotebookMirrorConfig(enabled=False), principal=alice)
    with pytest.raises(HTTPException):
        await api.sync_notebook_mirror("no-such-nb", principal=alice)

    # Kid refused on household mirror/sync/restore/purge
    with pytest.raises(HTTPException) as exc_km:
        await api.configure_notebook_mirror(h_nb, api.NotebookMirrorConfig(enabled=False), principal=kid)
    assert exc_km.value.status_code == 403
    with pytest.raises(HTTPException) as exc_ks:
        await api.sync_notebook_mirror(h_nb, principal=kid)
    assert exc_ks.value.status_code == 403

    # Create household note, update once for revision, then verify kid cannot restore revision or deleted household note
    h_note = (await api.create_note(api.NoteCreate(notebook_id=h_nb, title="Chores", body="Sweep"), principal=alice))[
        "note"
    ]
    await api.update_note(h_note["id"], api.NoteUpdate(body="Sweep & mop"), principal=alice)
    h_revs = (await api.get_note_revisions(h_note["id"], principal=alice))["revisions"]
    assert len(h_revs) == 1
    with pytest.raises(HTTPException) as exc_krev:
        await api.restore_note_revision(h_note["id"], h_revs[0]["id"], principal=kid)
    assert exc_krev.value.status_code == 403

    await api.delete_note(h_note["id"], principal=alice)
    with pytest.raises(HTTPException) as exc_krest:
        await api.restore_deleted_note(h_note["id"], principal=kid)
    assert exc_krest.value.status_code == 403
    with pytest.raises(HTTPException) as exc_kpurge:
        await api.purge_one_deleted_note(h_note["id"], principal=kid)
    assert exc_kpurge.value.status_code == 403

    # Kid's own personal deleted list & empty trash works
    k_note = (await api.create_note(api.NoteCreate(scope="personal", title="Kid Note", body="Hi"), principal=kid))[
        "note"
    ]
    await api.delete_note(k_note["id"], principal=kid)
    assert len((await api.list_deleted_notes(principal=kid))["items"]) == 1
    assert (await api.empty_deleted_notes(principal=kid))["removed"] == 1
    with pytest.raises(HTTPException):
        await api.restore_deleted_note("missing", principal=kid)
    with pytest.raises(HTTPException):
        await api.purge_one_deleted_note("missing", principal=kid)

    # Set up mirror folders & test create, move out of mirrored notebook, restore into mirrored notebook, delete mirrored notebook
    share_root = isolated / "shares2"
    m1 = share_root / "nb1"
    m2 = share_root / "nb2"
    m1.mkdir(parents=True)
    m2.mkdir(parents=True)
    monkeypatch.setattr(ns, "ALLOWED_BROWSE_ROOTS", [str(share_root)])
    monkeypatch.setattr(ns, "check_user_path_access", lambda p, pr, write=False: None)
    monkeypatch.setattr(ns, "refuse_encrypted_mount", lambda p: None)
    monkeypatch.setattr(ns, "refuse_system_folder", lambda p: None)
    monkeypatch.setattr(ns, "refuse_private_inside", lambda p, pr: None)
    monkeypatch.setattr(ns.remote_guard, "require_reachable", lambda p: None)
    monkeypatch.setattr(owned, "like_folder", lambda p: True)

    nb_a = (await api.create_notebook(api.NotebookCreate(scope="personal", name="Mirror A"), principal=alice))[
        "notebook"
    ]["id"]
    nb_b = (await api.create_notebook(api.NotebookCreate(scope="personal", name="Mirror B"), principal=alice))[
        "notebook"
    ]["id"]
    await api.configure_notebook_mirror(
        nb_a, api.NotebookMirrorConfig(enabled=True, folder_path=str(m1)), principal=alice
    )
    await api.configure_notebook_mirror(
        nb_b, api.NotebookMirrorConfig(enabled=True, folder_path=str(m2)), principal=alice
    )

    # Create directly in mirrored notebook A (already starts with `# ` and has empty title slug test)
    n_move = (
        await api.create_note(
            api.NoteCreate(notebook_id=nb_a, title="!!!", body="# Heading Already\nBody line", pinned=True),
            principal=alice,
        )
    )["note"]
    assert len(list(m1.glob("*.md"))) == 1
    assert ns.safe_markdown_filename("!!!", n_move["id"]).startswith("note-")

    # Overview filters: scope, notebook_id, pinned, non-matching tag
    ov_f = await api.get_notes_overview(scope="personal", notebook_id=nb_a, pinned=True, principal=alice)
    assert [x["id"] for x in ov_f["notes"]] == [n_move["id"]]
    ov_empty = await api.get_notes_overview(tag="no-such-tag", principal=alice)
    assert ov_empty["notes"] == []

    # Move note from mirrored nb_a -> mirrored nb_b: cleans m1, writes m2
    await api.update_note(n_move["id"], api.NoteUpdate(notebook_id=nb_b), principal=alice)
    assert list(m1.glob("*.md")) == []
    assert len(list(m2.glob("*.md"))) == 1

    # Soft-delete and restore into mirrored nb_b -> removes then re-writes m2
    await api.delete_note(n_move["id"], principal=alice)
    assert list(m2.glob("*.md")) == []
    await api.restore_deleted_note(n_move["id"], principal=alice)
    assert len(list(m2.glob("*.md"))) == 1

    # Delete mirrored notebook nb_b -> cleans m2 and trashes note
    await api.delete_notebook(nb_b, principal=alice)
    assert list(m2.glob("*.md")) == []

    # Note size & quota guards
    monkeypatch.setattr(ns, "MAX_NOTE_BYTES", 32)
    with pytest.raises(ApiError) as exc_big:
        await api.create_note(api.NoteCreate(title="Big", body="x" * 64), principal=alice)
    assert exc_big.value.status_code == 413
    monkeypatch.setattr(ns, "MAX_NOTE_BYTES", 512 * 1024)

    monkeypatch.setattr(ns, "MAX_NOTES_PER_USER", 1)
    with pytest.raises(ApiError) as exc_q:
        await api.create_note(api.NoteCreate(title="Over Quota", body="y"), principal=alice)
    assert exc_q.value.status_code == 507

    monkeypatch.setattr(ns, "MAX_NOTEBOOKS_PER_SCOPE", 1)
    with pytest.raises(ApiError) as exc_nbq:
        await api.create_notebook(api.NotebookCreate(scope="personal", name="Too Many"), principal=alice)
    assert exc_nbq.value.status_code == 507


@pytest.mark.asyncio
async def test_round2_mirror_homes_symlinks_zero_wake_fences_and_concurrency(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
):
    from concurrent.futures import ThreadPoolExecutor

    from backend import places
    from backend.services import calendar_store as cs

    alice = _person("u-alice")
    bob = _person("u-bob")
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])

    share_root = isolated / "shares3"
    homes_dir = share_root / "homes"
    alice_home = homes_dir / "alice"
    shared_dir = share_root / "shared_notes"
    real_parent = share_root / "real_parent"
    real_child = real_parent / "sub"
    alice_home.mkdir(parents=True)
    shared_dir.mkdir(parents=True)
    real_child.mkdir(parents=True)
    link_parent = share_root / "link_parent"
    link_parent.symlink_to(real_parent)
    link_leaf = share_root / "link_leaf"
    link_leaf.symlink_to(shared_dir)

    monkeypatch.setattr(ns, "ALLOWED_BROWSE_ROOTS", [str(share_root)])
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [str(homes_dir)])
    monkeypatch.setattr(ns, "check_user_path_access", lambda p, pr, write=False: None)
    monkeypatch.setattr(ns, "refuse_encrypted_mount", lambda p: None)
    monkeypatch.setattr(ns, "refuse_system_folder", lambda p: None)
    monkeypatch.setattr(ns, "refuse_private_inside", lambda p, pr: None)
    monkeypatch.setattr(ns.remote_guard, "require_reachable", lambda p: None)
    monkeypatch.setattr(owned, "like_folder", lambda p: True)

    ov = await api.get_notes_overview(principal=alice)
    hh_nb = next(nb["id"] for nb in ov["notebooks"] if nb["scope"] == "household")
    p_nb = next(nb["id"] for nb in ov["notebooks"] if nb["scope"] == "personal")

    # 1. Household notebook CANNOT mirror into a private home folder
    with pytest.raises(HTTPException) as exc_home:
        await api.configure_notebook_mirror(
            hh_nb, api.NotebookMirrorConfig(enabled=True, folder_path=str(alice_home)), principal=alice
        )
    assert exc_home.value.status_code == 403

    # Personal notebook CAN mirror into user's own home folder
    p_ok = await api.configure_notebook_mirror(
        p_nb, api.NotebookMirrorConfig(enabled=True, folder_path=str(alice_home)), principal=alice
    )
    assert p_ok["notebook"]["mirror_enabled"] is True

    # 2. Intermediate symlink AND trailing-slash leaf symlink both rejected via no_link_below
    for bad_sym in (str(link_parent / "sub"), str(link_leaf) + "/"):
        with pytest.raises(HTTPException) as exc_sym:
            await api.configure_notebook_mirror(
                hh_nb, api.NotebookMirrorConfig(enabled=True, folder_path=bad_sym), principal=alice
            )
        assert exc_sym.value.status_code == 403

    # 3. Authorize BEFORE disk I/O: kid & bogus notebook fail without touching validate_mirror_folder
    def _boom(*_a: Any, **_kw: Any) -> str:
        raise AssertionError("validate_mirror_folder must not run before authorization!")

    monkeypatch.setattr(ns, "validate_mirror_folder", _boom)
    with pytest.raises(HTTPException) as exc_kid:
        await api.configure_notebook_mirror(
            hh_nb, api.NotebookMirrorConfig(enabled=True, folder_path=str(shared_dir)), principal=kid
        )
    assert exc_kid.value.status_code == 403
    with pytest.raises(HTTPException) as exc_missing:
        await api.configure_notebook_mirror(
            "no-such-nb", api.NotebookMirrorConfig(enabled=True, folder_path=str(shared_dir)), principal=alice
        )
    assert exc_missing.value.status_code == 404

    # 4. Checklist fence tracking + CRLF & U+2028 line-splitting parity
    tricky_body = "Line0\u2028same\r\n   ```md\r\n- [ ] Fake in indented fence\r\n   ```\r\n- [ ] Real task A\r\n- [ ] Real task B\r\n"
    n_cl = (
        await api.create_note(
            api.NoteCreate(notebook_id=hh_nb, title="Fence\rTest", body=tricky_body),
            principal=alice,
        )
    )["note"]
    assert n_cl["checklist_done"] == 0 and n_cl["checklist_total"] == 2

    # Line 2 is inside the indented fence -> MUST refuse with 400
    with pytest.raises(HTTPException) as exc_fence:
        await api.toggle_note_checklist(n_cl["id"], api.ChecklistToggle(line_index=2), principal=alice)
    assert exc_fence.value.status_code == 400

    # Concurrent household toggles on line 4 and line 5 -> BOTH preserved (atomic under _rw)
    who_a = cs.who_of(alice)
    who_b = cs.who_of(bob)
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(ns.toggle_checklist, who_a, n_cl["id"], 4, checked=True)
        f2 = pool.submit(ns.toggle_checklist, who_b, n_cl["id"], 5, checked=True)
        f1.result()
        f2.result()

    after = (await api.get_note(n_cl["id"], principal=alice))["note"]
    assert "- [x] Real task A" in after["body"]
    assert "- [x] Real task B" in after["body"]
    assert after["checklist_done"] == 2 and after["checklist_total"] == 2

    # 5. _yaml_escape strips \r and notes_for_rag enforces guest & include_household guards
    md = ns.render_note_markdown(after)
    assert "\r" not in md.split("---")[1]
    assert ns.notes_for_rag("u-guest", query="Real", role="guest") == []
    assert ns.notes_for_rag("u-alice", query="Real", include_household=False) == []
    assert len(ns.notes_for_rag("u-alice", query="Real", include_household=True)) == 1
