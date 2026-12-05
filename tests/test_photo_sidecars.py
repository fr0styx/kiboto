"""A photo's XMP sidecars follow it through File Explorer's and the viewer's file operations:
rename, move, copy, the Recycle Bin and back. <file>.xmp always goes with its photo; <stem>.xmp
only when no other file shares the stem (beside a RAW+JPEG pair it belongs to both and stays)."""

import os
import shutil
import uuid

import pytest

from backend.services import fs_transfer, photo_sidecars, recycle_bin


def _write(path, data="x"):
    with open(path, "w") as f:
        f.write(data)
    return path


@pytest.fixture(autouse=True)
def _drives_awake(monkeypatch):
    """The bins here are on awake disks, whatever disk the test machine's temporary folder is on
    (all_bins asks before it looks: OS9-FILESMEDIA-12)."""
    monkeypatch.setattr(recycle_bin, "asleep", lambda _b: False)


@pytest.fixture
def album(pool_tree, request):
    d = os.path.join(pool_tree, "sc-" + uuid.uuid4().hex[:8])
    os.makedirs(os.path.join(d, "sub"))
    request.addfinalizer(lambda: shutil.rmtree(d, ignore_errors=True))
    _write(os.path.join(d, "IMG_1.jpg"))
    _write(os.path.join(d, "IMG_1.jpg.xmp"), "<x:xmpmeta/>")
    return d


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


# ---------- which sidecars belong to a photo ----------


def test_the_file_sidecar_and_a_stem_sidecar_of_its_own(tmp_path):
    photo = _write(tmp_path / "a.jpg")
    _write(tmp_path / "a.jpg.xmp")
    _write(tmp_path / "a.xmp")
    _write(tmp_path / "b.jpg.xmp")  # another photo's
    assert photo_sidecars.sidecars_of(str(photo)) == [
        (str(tmp_path / "a.jpg.xmp"), "file"),
        (str(tmp_path / "a.xmp"), "stem"),
    ]


def test_a_stem_sidecar_shared_by_a_raw_and_jpeg_pair_stays(tmp_path):
    jpg = _write(tmp_path / "IMG_2.JPG")
    _write(tmp_path / "IMG_2.CR2")
    _write(tmp_path / "IMG_2.xmp")
    assert photo_sidecars.sidecars_of(str(jpg)) == []


def test_only_photos_have_sidecars(tmp_path):
    doc = _write(tmp_path / "notes.txt")
    _write(tmp_path / "notes.txt.xmp")
    assert photo_sidecars.sidecars_of(str(doc)) == []


def test_carry_never_overwrites_a_sidecar_already_there(tmp_path):
    photo = _write(tmp_path / "a.jpg")
    _write(tmp_path / "a.jpg.xmp", "mine")
    (tmp_path / "d").mkdir()
    _write(tmp_path / "d" / "a.jpg.xmp", "someone else's")
    found = photo_sidecars.sidecars_of(str(photo))
    assert photo_sidecars.carry(found, str(tmp_path / "d" / "a.jpg")) == []
    assert (tmp_path / "a.jpg.xmp").read_text() == "mine"
    assert (tmp_path / "d" / "a.jpg.xmp").read_text() == "someone else's"


# ---------- the operations ----------


def test_rename_takes_the_sidecar_along(client, auth_headers, album):
    src = os.path.join(album, "IMG_1.jpg")
    ok(client.post("/api/fs/rename", json={"path": src, "new_name": "Beach.jpg"}, headers=auth_headers))
    assert os.path.exists(os.path.join(album, "Beach.jpg.xmp"))
    assert not os.path.exists(os.path.join(album, "IMG_1.jpg.xmp"))


def test_rename_takes_a_lightroom_sidecar_along(client, auth_headers, album):
    os.remove(os.path.join(album, "IMG_1.jpg.xmp"))
    _write(os.path.join(album, "IMG_1.xmp"))
    src = os.path.join(album, "IMG_1.jpg")
    ok(client.post("/api/fs/rename", json={"path": src, "new_name": "Beach.jpg"}, headers=auth_headers))
    assert os.path.exists(os.path.join(album, "Beach.xmp")) and not os.path.exists(os.path.join(album, "IMG_1.xmp"))


def test_move_and_copy_take_the_sidecar_along(client, auth_headers, album):
    src, sub = os.path.join(album, "IMG_1.jpg"), os.path.join(album, "sub")
    body = {"sources": [src], "destination_dir": sub, "action": "copy"}
    ok(client.post("/api/fs/transfer", json=body, headers=auth_headers))
    assert os.path.exists(os.path.join(sub, "IMG_1.jpg.xmp")) and os.path.exists(src + ".xmp")
    os.remove(os.path.join(sub, "IMG_1.jpg"))
    os.remove(os.path.join(sub, "IMG_1.jpg.xmp"))
    ok(client.post("/api/fs/transfer", json={**body, "action": "move"}, headers=auth_headers))
    assert os.path.exists(os.path.join(sub, "IMG_1.jpg.xmp")) and not os.path.exists(src + ".xmp")


def test_keep_both_gives_the_sidecar_the_photos_new_name(album):
    sub = os.path.join(album, "sub")
    _write(os.path.join(sub, "IMG_1.jpg"), "another photo")
    res = fs_transfer.execute_transfer([os.path.join(album, "IMG_1.jpg")], sub, "copy", "keep_both")
    assert res["transferred"] == 1
    made = sorted(n for n in os.listdir(sub) if n.endswith(".jpg") and n != "IMG_1.jpg")
    assert len(made) == 1 and os.path.exists(os.path.join(sub, made[0] + ".xmp"))
    assert not os.path.exists(os.path.join(sub, "IMG_1.jpg.xmp"))  # the other photo has none


def test_a_sidecar_moved_in_the_same_list_is_not_moved_twice(album):
    src = os.path.join(album, "IMG_1.jpg")
    res = fs_transfer.execute_transfer([src, src + ".xmp"], os.path.join(album, "sub"), "move", "merge")
    assert res["status"] == "ok" and res["transferred"] == 2
    assert os.path.exists(os.path.join(album, "sub", "IMG_1.jpg.xmp"))


def test_the_bin_and_restore_take_the_sidecar_along(client, auth_headers, album):
    src = os.path.join(album, "IMG_1.jpg")
    gone = ok(client.post("/api/fs/delete", json={"path": src}, headers=auth_headers))
    assert not os.path.exists(src) and not os.path.exists(src + ".xmp")
    back = ok(client.post("/api/fs/trash/restore", json={"item_id": gone["trash_id"]}, headers=auth_headers))
    assert os.path.realpath(back["path"]) == os.path.realpath(src)
    assert os.path.exists(src + ".xmp")
    bin_files = os.path.join(album, ".RecycleBin", "files")
    assert not os.path.isdir(bin_files) or not [n for n in os.listdir(bin_files) if n.endswith(".xmp")]


# ---------- the File Explorer's batch operations (FM-1) use the same single-item steps ----------


def test_a_batch_rename_and_its_undo_take_the_sidecar_along(client, auth_headers, album):
    src = os.path.join(album, "IMG_1.jpg")
    items = [{"path": src, "new_name": "Beach.jpg"}]
    body = ok(client.post("/api/fs/rename-batch", json={"items": items}, headers=auth_headers))
    assert body["ok"] is True
    assert os.path.exists(os.path.join(album, "Beach.jpg.xmp")) and not os.path.exists(src + ".xmp")
    ok(client.post("/api/fs/rename-batch/undo", json={"token": body["undo_token"]}, headers=auth_headers))
    assert os.path.exists(src + ".xmp") and not os.path.exists(os.path.join(album, "Beach.jpg.xmp"))


def test_a_sidecar_renamed_in_the_same_batch_has_its_own_turn(client, auth_headers, album):
    src = os.path.join(album, "IMG_1.jpg")
    items = [{"path": src, "new_name": "Beach.jpg"}, {"path": src + ".xmp", "new_name": "notes.xmp"}]
    body = ok(client.post("/api/fs/rename-batch", json={"items": items}, headers=auth_headers))
    assert body["ok"] is True, body
    assert sorted(n for n in os.listdir(album) if n != "sub") == ["Beach.jpg", "notes.xmp"]
    ok(client.post("/api/fs/rename-batch/undo", json={"token": body["undo_token"]}, headers=auth_headers))
    assert sorted(n for n in os.listdir(album) if n != "sub") == ["IMG_1.jpg", "IMG_1.jpg.xmp"]


def test_deleting_many_takes_the_sidecar_to_the_bin(client, auth_headers, album):
    src = os.path.join(album, "IMG_1.jpg")
    _write(os.path.join(album, "IMG_2.jpg"))
    _write(os.path.join(album, "IMG_2.jpg.xmp"))
    paths = [src, os.path.join(album, "IMG_2.jpg"), os.path.join(album, "IMG_2.jpg.xmp")]
    body = ok(client.post("/api/fs/delete", json={"paths": paths}, headers=auth_headers))
    assert body["status"] == "ok", body  # IMG_2's sidecar was listed: deleted on its own turn, not missing
    assert sorted(os.listdir(album)) == [".RecycleBin", "sub"]
    first = next(r for r in body["results"] if r["path"] == src)
    back = ok(client.post("/api/fs/trash/restore", json={"item_id": first["trash_id"]}, headers=auth_headers))
    assert os.path.realpath(back["path"]) == os.path.realpath(src) and os.path.exists(src + ".xmp")
