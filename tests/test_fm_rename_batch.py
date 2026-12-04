"""FM-1: renaming many items at once (a trial run, all or none, an undo) and new empty files."""

import asyncio
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from backend import db
from backend.api.files import batch
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import file_activity


@pytest.fixture
def roots(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    for name in ("1.txt", "2.txt", "a.txt", "b.txt", "keep.txt"):
        (root / name).write_text(name)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        yield root


def _batch(client, headers, items, dry_run=False):
    res = client.post("/api/fs/rename-batch", json={"items": items, "dry_run": dry_run}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def _names(root):
    return sorted(p.name for p in root.iterdir())


def test_a_trial_run_changes_nothing(client, auth_headers, roots):
    body = _batch(client, auth_headers, [{"path": str(roots / "a.txt"), "new_name": "x.txt"}], dry_run=True)
    assert body["ok"] is True and body["dry_run"] is True
    assert body["results"][0]["new_path"] == str(roots / "x.txt")
    assert "x.txt" not in _names(roots) and "undo_token" not in body


def test_renames_and_undo(client, auth_headers, roots):
    body = _batch(
        client,
        auth_headers,
        [{"path": str(roots / "a.txt"), "new_name": "x.txt"}, {"path": str(roots / "b.txt"), "new_name": "y.txt"}],
    )
    assert body["ok"] is True and body["renamed"] == 2 and body["dirs"] == [str(roots)]
    assert {"x.txt", "y.txt"} <= set(_names(roots)) and "a.txt" not in _names(roots)
    undo = client.post("/api/fs/rename-batch/undo", json={"token": body["undo_token"]}, headers=auth_headers)
    assert undo.status_code == 200 and undo.json()["ok"] is True
    assert {"a.txt", "b.txt"} <= set(_names(roots)) and "x.txt" not in _names(roots)
    again = client.post("/api/fs/rename-batch/undo", json={"token": body["undo_token"]}, headers=auth_headers)
    assert again.status_code == 404  # one use


def test_an_undo_that_meets_a_taken_name_says_so(client, auth_headers, roots):
    body = _batch(client, auth_headers, [{"path": str(roots / "a.txt"), "new_name": "x.txt"}])
    (roots / "a.txt").write_text("someone else's")  # made meanwhile, over the network
    undo = client.post("/api/fs/rename-batch/undo", json={"token": body["undo_token"]}, headers=auth_headers).json()
    assert undo["ok"] is False and undo["results"][0]["error"] == "name_taken"


def test_an_unchanged_name_is_fine_and_renames_nothing(client, auth_headers, roots):
    body = _batch(client, auth_headers, [{"path": str(roots / "a.txt"), "new_name": "a.txt"}])
    assert body["ok"] is True and body["renamed"] == 0 and body["undo_token"] is None


def test_a_shift_runs_in_an_order_that_frees_each_name(client, auth_headers, roots):
    body = _batch(
        client,
        auth_headers,
        [{"path": str(roots / "1.txt"), "new_name": "2.txt"}, {"path": str(roots / "2.txt"), "new_name": "3.txt"}],
    )
    assert body["ok"] is True
    assert (roots / "2.txt").read_text() == "1.txt" and (roots / "3.txt").read_text() == "2.txt"


@pytest.mark.parametrize(
    ("items", "error"),
    [
        ([("a.txt", "same.txt"), ("b.txt", "same.txt")], "clash"),
        ([("a.txt", "keep.txt")], "name_taken"),
        ([("a.txt", "b.txt"), ("b.txt", "a.txt")], "loop"),
        ([("a.txt", "bad/name")], "bad_name"),
        ([("a.txt", "x.txt"), ("a.txt", "z.txt")], "clash"),
    ],
)
def test_refused_whole(client, auth_headers, roots, items, error):
    before = _names(roots)
    body = _batch(client, auth_headers, [{"path": str(roots / p), "new_name": n} for p, n in items])
    assert body["ok"] is False
    assert error in {r.get("error") for r in body["results"]}
    assert _names(roots) == before
    refused = next(r for r in body["results"] if r.get("error") == error)
    assert refused["text"]["msg_key"].startswith("srv.fm_")


def test_a_missing_item_is_not_found(client, auth_headers, roots):
    body = _batch(client, auth_headers, [{"path": str(roots / "nope.txt"), "new_name": "x.txt"}])
    assert body["results"][0]["error"] == "not_found"


def test_a_failure_halfway_puts_back_what_was_done(client, auth_headers, roots):
    real = batch.rename_item
    failed = []

    async def flaky(req, principal, listed=()):
        if req.path.endswith("b.txt") and not failed:
            failed.append(1)
            raise ApiError(400, "Destination already exists", "name_taken")  # taken meanwhile, over SMB
        return await real(req, principal, listed)

    with patch.object(batch, "rename_item", flaky):
        body = _batch(
            client,
            auth_headers,
            [{"path": str(roots / "a.txt"), "new_name": "x.txt"}, {"path": str(roots / "b.txt"), "new_name": "y.txt"}],
        )
    assert body["ok"] is False and body["rolled_back"] is True
    assert body["results"][1]["error"] == "name_taken"
    assert {"a.txt", "b.txt"} <= set(_names(roots)) and "x.txt" not in _names(roots)


def test_a_photos_sidecar_follows_the_batch_and_its_undo(client, auth_headers, roots):
    (roots / "IMG_1.jpg").write_text("p")
    (roots / "IMG_1.jpg.xmp").write_text("<x:xmpmeta/>")
    body = _batch(client, auth_headers, [{"path": str(roots / "IMG_1.jpg"), "new_name": "Beach.jpg"}])
    assert (roots / "Beach.jpg.xmp").exists() and not (roots / "IMG_1.jpg.xmp").exists()
    client.post("/api/fs/rename-batch/undo", json={"token": body["undo_token"]}, headers=auth_headers)
    assert (roots / "IMG_1.jpg.xmp").exists() and not (roots / "Beach.jpg.xmp").exists()


def _person(name, scopes=("shares:read", "shares:user_write")):
    return AuthenticatedPrincipal(username=name, role_id="share_user", scopes=list(scopes), is_admin=False)


def test_undo_is_only_for_who_renamed(roots):
    token = batch._keep_undo("ann", [(str(roots / "x.txt"), "a.txt")])
    with pytest.raises(HTTPException) as e:
        asyncio.run(batch.fs_rename_batch_undo(batch.RenameUndoRequest(token=token), _person("bob")))
    assert e.value.status_code == 404


def test_undo_tokens_are_bounded(monkeypatch):
    monkeypatch.setattr(batch, "UNDO_KEPT", 2)
    batch._UNDO.clear()
    for i in range(3):
        batch._keep_undo("ann", [(f"/x/{i}", "a")])
    assert len(batch._UNDO) == 2


def test_read_only_items_are_refused(roots):
    shared = roots / "family"
    shared.mkdir()
    (shared / "photo.jpg").write_text("p")
    req = batch.RenameBatchRequest(items=[batch.RenameBatchItem(path=str(shared / "photo.jpg"), new_name="p.jpg")])
    with patch("backend.services.share_access.grants_for", lambda _u: [(str(shared), "read")]):
        body = asyncio.run(batch.fs_rename_batch(req, _person("bob")))
    assert body["ok"] is False and body["results"][0]["error"] == "refused"
    assert (shared / "photo.jpg").exists()


def test_the_top_of_homes_is_not_renamed_by_its_person(roots):
    (roots / "homes" / "bob").mkdir(parents=True)
    row = batch._plan_one(str(roots / "homes" / "bob"), "robert", _person("bob"))
    assert row["ok"] is False and row["error"] == "refused"


def test_a_new_empty_file(client, auth_headers, roots):
    db.init_db()
    res = client.post("/api/fs/new-file", json={"dir": str(roots), "name": "notes.txt"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["path"] == str(roots / "notes.txt") and (roots / "notes.txt").read_text() == ""
    taken = client.post("/api/fs/new-file", json={"dir": str(roots), "name": "notes.txt"}, headers=auth_headers)
    assert taken.status_code == 409 and taken.json()["error"] == "name_taken"
    bad = client.post("/api/fs/new-file", json={"dir": str(roots), "name": "../x"}, headers=auth_headers)
    assert bad.status_code == 400
    not_dir = client.post("/api/fs/new-file", json={"dir": str(roots / "keep.txt"), "name": "x"}, headers=auth_headers)
    assert not_dir.status_code == 400
    assert any(i["action"] == "new_file" for i in file_activity.search(q="notes.txt"))


def test_a_new_file_needs_write_access(roots):
    shared = roots / "family"
    shared.mkdir()
    with (
        patch("backend.services.share_access.grants_for", lambda _u: [(str(shared), "read")]),
        pytest.raises(HTTPException) as e,
    ):
        asyncio.run(batch.fs_new_file(batch.NewFileRequest(dir=str(shared), name="x.txt"), _person("bob")))
    assert e.value.status_code == 403 and not (shared / "x.txt").exists()
