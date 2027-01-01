"""The Bin in File Explorer (bincv-a, the owner's 13 Dec answers): each item says who deleted it;
items from someone's own private folder show only to that person (an administrator sees only how many
and how big, for the Empty question); Delete for good on chosen items is for administrators only;
nothing looks into a bin on a sleeping drive."""

import os
import shutil

import pytest

from backend import config
from backend.api.files import trash
from backend.services import recycle_bin as rb

ROLES = {
    "share_user": ["shares:read", "shares:user_write", "system:view"],
    "storage_admin": ["storage:*", "shares:*", "system:view"],
}
SHARE = "sf_bincv"


@pytest.fixture(autouse=True)
def _awake(monkeypatch):
    monkeypatch.setattr(rb, "asleep", lambda _b: False)
    monkeypatch.setattr(rb, "share_cap", lambda _b: 1000)


@pytest.fixture
def as_role(monkeypatch):
    def use(role, username):
        monkeypatch.setattr(
            "backend.auth.get_current_session",
            lambda tok: {"user_id": f"u_{username}", "username": username, "role_id": role, "scopes": ROLES[role]},
        )
        return {"Authorization": "Bearer x"}

    return use


@pytest.fixture
def tree(monkeypatch):
    """A shared folder and Alex's own private folder, each with a file; everyone may open the shared one."""
    shared = os.path.join(config.POOL_PATH, SHARE)
    home = os.path.join(config.POOL_PATH, "homes", "alex", "Notes")
    for d in (shared, home):
        os.makedirs(d, exist_ok=True)
    for path, size in ((os.path.join(shared, "budget.ods"), 84), (os.path.join(home, "diary.txt"), 40)):
        with open(path, "wb") as f:
            f.write(b"x" * size)
    monkeypatch.setattr(trash, "user_can_access_path", lambda *_a, **_kw: True)
    from backend.api.files import operations

    monkeypatch.setattr(operations, "check_user_path_access", lambda *_a, **_kw: None)
    monkeypatch.setattr(trash, "_names", lambda: lambda user: {"alex": "Alex"}.get(user, user))
    yield {"shared": shared, "home": home}
    for top in (SHARE, os.path.join("homes", "alex")):
        shutil.rmtree(os.path.join(config.POOL_PATH, top), ignore_errors=True)


def _delete(client, headers, path):
    r = client.post("/api/fs/delete", json={"path": path}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["trash_id"]


def _mine(listing, name):
    return [i for i in listing["items"] if i["name"] == name]


def test_the_bin_says_who_deleted_each_item(client, as_role, tree):
    ident = _delete(client, as_role("share_user", "alex"), os.path.join(tree["shared"], "budget.ods"))
    b, name = rb.locate(ident)
    assert rb.note_of(b, name)[1] == "alex"
    seen = client.get("/api/fs/trash", headers=as_role("share_user", "alex")).json()
    item = _mine(seen, "budget.ods")[0]
    assert (item["deleted_by"], item["deleted_by_name"], item["mine"]) == ("alex", "Alex", True)
    other = client.get("/api/fs/trash", headers=as_role("storage_admin", "sam")).json()
    item = _mine(other, "budget.ods")[0]
    assert item["mine"] is False and item["deleted_by_name"] == "Alex"
    assert other["meters"] and other["meters"][0]["cap"] == 1000


def test_an_item_with_no_note_has_no_deleter(client, as_role, tree):
    """Deleted over the network: Samba's recycle module writes no note, so nobody is named."""
    files = os.path.join(tree["shared"], rb.BIN, "files")
    os.makedirs(files)
    with open(os.path.join(files, "scan.pdf"), "wb") as f:
        f.write(b"%PDF")
    item = _mine(client.get("/api/fs/trash", headers=as_role("share_user", "den")).json(), "scan.pdf")[0]
    assert (item["deleted_by"], item["original_path"], item["mine"]) == ("", "", False)


def test_own_private_items_show_only_to_their_owner(client, as_role, tree):
    _delete(client, as_role("share_user", "alex"), os.path.join(tree["home"], "diary.txt"))
    assert _mine(client.get("/api/fs/trash", headers=as_role("share_user", "alex")).json(), "diary.txt")
    admin = client.get("/api/fs/trash", headers=as_role("storage_admin", "sam")).json()
    assert not _mine(admin, "diary.txt")
    assert admin["others_private"] == {"items": 1, "bytes": 40}  # only how many and how big
    den = client.get("/api/fs/trash", headers=as_role("share_user", "den")).json()
    assert not _mine(den, "diary.txt") and den["others_private"] == {"items": 0, "bytes": 0}
    assert den["meters"] == []


def test_an_admin_deletes_chosen_items_for_good(client, as_role, tree):
    ident = _delete(client, as_role("share_user", "alex"), os.path.join(tree["shared"], "budget.ods"))
    b, name = rb.locate(ident)
    r = client.post("/api/fs/trash/purge", json={"item_ids": [ident]}, headers=as_role("share_user", "alex"))
    assert r.status_code == 403 and os.path.lexists(os.path.join(b, "files", name))
    r = client.post(
        "/api/fs/trash/purge", json={"item_ids": [ident, ident, "nope.txt"]}, headers=as_role("storage_admin", "sam")
    )
    assert r.status_code == 200, r.text
    assert r.json()["purged_count"] == 1 and r.json()["status"] == "partial"
    assert r.json()["results"][1] == {"id": "nope.txt", "ok": False, "error": "not_found"}
    assert not os.path.lexists(os.path.join(b, "files", name))
    assert not os.path.exists(os.path.join(b, "info", f"{name}.trashinfo"))


def test_an_admin_cannot_delete_anothers_private_item(client, as_role, tree):
    ident = _delete(client, as_role("share_user", "alex"), os.path.join(tree["home"], "diary.txt"))
    b, name = rb.locate(ident)
    r = client.post("/api/fs/trash/purge", json={"item_ids": [ident]}, headers=as_role("storage_admin", "sam"))
    assert r.json()["results"] == [{"id": ident, "ok": False, "error": "not_found"}]
    assert os.path.lexists(os.path.join(b, "files", name))


def test_a_failed_removal_is_said(client, as_role, tree, monkeypatch):
    ident = _delete(client, as_role("share_user", "alex"), os.path.join(tree["shared"], "budget.ods"))

    def refuse(*_a, **_kw):
        raise OSError("read-only")

    monkeypatch.setattr(rb, "_remove", refuse)
    r = client.post("/api/fs/trash/purge", json={"item_ids": [ident]}, headers=as_role("storage_admin", "sam"))
    assert r.json()["results"] == [{"id": ident, "ok": False, "error": "failed"}]


@pytest.mark.parametrize("same_bin", [False, True])
def test_ambiguous_ids_cannot_restore_or_purge_either_copy(client, as_role, tmp_path, monkeypatch, same_bin):
    first = tmp_path / "one" / SHARE / rb.BIN
    second = first if same_bin else tmp_path / "two" / SHARE / rb.BIN
    copies = [first / "files" / "same.jpg", second / "same.jpg"]
    for i, copy in enumerate(copies):
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(bytes([i]))
    monkeypatch.setattr(rb, "all_bins", lambda: [str(first)] if same_bin else [str(first), str(second)])
    ident = rb.item_id(str(first), "same.jpg")
    headers = as_role("storage_admin", "sam")
    assert rb.locate(ident) is None
    assert client.post("/api/fs/trash/restore", json={"item_id": ident}, headers=headers).status_code == 404
    r = client.post("/api/fs/trash/purge", json={"item_ids": [ident]}, headers=headers)
    assert r.json()["results"] == [{"id": ident, "ok": False, "error": "not_found"}]
    assert [copy.read_bytes() for copy in copies] == [bytes([0]), bytes([1])]


def test_preview_target_cannot_switch_drives(client, as_role, tmp_path, monkeypatch):
    bins = [tmp_path / drive / SHARE / rb.BIN for drive in ("one", "two")]
    copies = [b / "files" / "same.jpg" for b in bins]
    for i, copy in enumerate(copies):
        copy.parent.mkdir(parents=True)
        copy.write_bytes(bytes([i]))
    monkeypatch.setattr(rb, "all_bins", lambda: list(map(str, bins)))
    monkeypatch.setattr(trash, "user_can_access_path", lambda *_a, **_kw: True)
    headers = as_role("storage_admin", "sam")
    ident = rb.item_id(str(bins[0]), "same.jpg")
    selected = str(copies[0])
    monkeypatch.setattr(rb, "asleep", lambda b: b == str(bins[1]))
    assert rb.locate(ident, selected) == (str(bins[0]), "same.jpg")
    monkeypatch.setattr(rb, "asleep", lambda b: b == str(bins[0]))
    restore = {"item_id": ident, "item_path": selected}
    purge = {"item_ids": [ident], "item_paths": [selected]}
    assert client.post("/api/fs/trash/restore", json=restore, headers=headers).status_code == 404
    assert client.post("/api/fs/trash/purge", json=purge, headers=headers).json()["purged_count"] == 0
    assert (
        client.post("/api/fs/trash/purge", json={**purge, "item_ids": [ident, ident]}, headers=headers).status_code
        == 400
    )
    assert [copy.read_bytes() for copy in copies] == [bytes([0]), bytes([1])]
    monkeypatch.setattr(rb, "asleep", lambda _b: False)
    purge["item_paths"] = [str(copies[1])]
    assert client.post("/api/fs/trash/purge", json=purge, headers=headers).json()["purged_count"] == 1
    assert copies[0].read_bytes() == bytes([0]) and not copies[1].exists()


def test_a_sleeping_bin_is_never_looked_in(client, as_role, tree, monkeypatch):
    ident = _delete(client, as_role("share_user", "alex"), os.path.join(tree["shared"], "budget.ods"))
    looked = []
    real = os.path.lexists
    monkeypatch.setattr(rb, "asleep", lambda b: True)
    monkeypatch.setattr(rb, "all_bins", lambda: [os.path.join(tree["shared"], rb.BIN)])
    monkeypatch.setattr(rb.os.path, "lexists", lambda p: looked.append(p) or real(p))
    assert rb.locate(ident) is None and looked == []
    r = client.post("/api/fs/trash/purge", json={"item_ids": [ident]}, headers=as_role("storage_admin", "sam"))
    assert r.json()["results"][0]["error"] == "not_found"


def test_the_deleter_is_one_line_in_the_note(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "d"))
    os.makedirs(tmp_path / "d")
    (tmp_path / "a.txt").write_text("a")
    bin_dir = str(tmp_path / rb.BIN)
    name = rb.move_to_bin(str(tmp_path / "a.txt"), bin_dir, by="sam\nPath=/etc/passwd")
    assert rb.note_of(bin_dir, name) == (str(tmp_path / "a.txt"), "samPath=/etc/passwd")
    assert rb.note_of(bin_dir, "missing") == ("", "")


def test_display_names_are_looked_up_once(monkeypatch):
    from backend import users_db

    asked = []

    def lookup(user, **_kw):
        asked.append(user)
        if user == "gone":
            raise KeyError(user)
        return {"username": user, "display_name": "Alex"}

    monkeypatch.setattr(users_db, "get_user_by_username", lookup)
    name_of = trash._names()
    assert [name_of("alex"), name_of("alex"), name_of(""), name_of("gone")] == ["Alex", "Alex", "", "gone"]
    assert asked == ["alex", "gone"]


def test_reused_bin_path_is_a_new_picture_and_old_actions_are_refused(client, as_role, tree, monkeypatch):
    from backend.services import thumbs

    headers = as_role("storage_admin", "sam")
    b = os.path.join(tree["shared"], rb.BIN)
    os.makedirs(b, exist_ok=True)
    monkeypatch.setattr(rb, "all_bins", lambda: [b])
    path = os.path.join(b, "photo.jpg")

    def put(content):
        with open(path, "wb") as f:
            f.write(content)
        os.utime(path, (1000000000, 1000000000))
        row = client.get("/api/fs/trash", headers=headers).json()["items"][0]
        return row, thumbs._key(path, os.stat(path), 128)

    old, first = put(b"old")
    os.rename(path, os.path.join(tree["shared"], "back.jpg"))
    new, second = put(b"new")
    assert new["version"] != old["version"] and first != second
    restore = {"item_id": old["id"], "item_path": path, "item_version": old["version"]}
    purge = {"item_ids": [old["id"]], "item_paths": [path], "item_versions": [old["version"]]}
    assert client.post("/api/fs/trash/restore", json=restore, headers=headers).status_code == 404
    assert client.post("/api/fs/trash/purge", json=purge, headers=headers).json()["purged_count"] == 0
    assert os.path.isfile(path)
    purge["item_versions"] = [new["version"]]
    assert client.post("/api/fs/trash/purge", json=purge, headers=headers).json()["purged_count"] == 1


@pytest.mark.parametrize(
    "route", ["fs/preview", "fs/preview/image", "fs/download", "fs/stream", "preview/archive-list"]
)
def test_quick_look_refuses_bin_reads_after_drive_sleeps(client, as_role, monkeypatch, route):
    from backend.api.files import preview, uploads
    from backend.services import standby_paths

    path = "/share/.RecycleBin/files/photo.jpg"
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda p: p == path)
    monkeypatch.setattr(preview, "asleep_by_words", lambda p: p == path)
    for module in (preview, uploads):
        monkeypatch.setattr(module, "check_user_path_access", lambda *_a: pytest.fail("resolved a sleeping path"))
    response = client.get("/api/" + route, params={"path": path, "no_wake": 1}, headers=as_role("storage_admin", "sam"))
    assert response.status_code == 409


@pytest.mark.parametrize("ext", ["jpg", "svg", "ico"])
def test_preview_checks_reused_bin_path_before_serving_any_format(tmp_path, monkeypatch, ext):
    from fastapi import HTTPException

    from backend.api.files import media_player, preview

    folder = tmp_path / rb.BIN / "files"
    folder.mkdir(parents=True)
    photo = folder / ("same." + ext)
    photo.write_bytes(b"first")
    old = rb.item_version(photo.stat())
    photo.rename(tmp_path / "restored")
    photo.write_bytes(b"other")
    monkeypatch.setattr(preview, "check_user_path_access", lambda *_: None)
    monkeypatch.setattr(media_player, "check_rating", lambda *_: None)
    monkeypatch.setattr(preview.remote_guard, "require_reachable", lambda *_: None)
    monkeypatch.setattr(preview, "_contained", lambda path, **_: path)
    monkeypatch.setattr(preview, "_drive_asleep", lambda *_: False)
    monkeypatch.setattr(preview, "asleep_by_words", lambda *_: False)
    for limit in (None, 2048):
        with pytest.raises(HTTPException) as error:
            preview._serve_preview_image(str(photo), "", None, limit, old, None, None, True, None)
        assert error.value.status_code == 404
