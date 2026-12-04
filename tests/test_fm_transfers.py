"""FM-1: zips of many items, copies in the same folder, per-item clash details and choices,
deleting many items in one request, and the folders each change touched."""

import asyncio
import io
import time
import zipfile
from unittest.mock import patch

import pytest

from backend.api.files import common
from backend.services import listing_cache
from backend.services.fs_transfer import TransferTask, TransferTaskStatus, transfer_manager


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "share"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a,b.txt").write_text("comma")
    (root / "docs" / "c.txt").write_text("c")
    (root / "docs" / "report.pdf").write_text("pdf")
    (root / "docs" / "album").mkdir()
    (root / "docs" / "album" / "1.jpg").write_text("1")
    return root


@pytest.fixture
def roots(tree):
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree)]):
        yield tree


def _zip_names(res):
    assert res.status_code == 200, res.text
    return sorted(zipfile.ZipFile(io.BytesIO(res.content)).namelist())


def test_zip_with_repeated_paths_keeps_names_with_commas(client, auth_headers, roots):
    docs = roots / "docs"
    res = client.get(
        "/api/fs/download-zip",
        params=[("paths", str(docs / "a,b.txt")), ("paths", str(docs / "c.txt"))],
        headers=auth_headers,
    )
    assert _zip_names(res) == ["a,b.txt", "c.txt"]
    one = client.get("/api/fs/download-zip", params={"paths": str(docs / "a,b.txt")}, headers=auth_headers)
    assert _zip_names(one) == ["a,b.txt"]  # one value naming an item with a comma
    legacy = client.get(
        "/api/fs/download-zip", params={"paths": f"{docs / 'c.txt'},{docs / 'report.pdf'}"}, headers=auth_headers
    )
    assert _zip_names(legacy) == ["c.txt", "report.pdf"]  # the older comma-separated form


def test_zip_from_a_post_body_or_a_form(client, auth_headers, roots):
    docs = roots / "docs"
    paths = [str(docs / "a,b.txt"), str(docs / "album")]
    assert _zip_names(client.post("/api/fs/download-zip", json={"paths": paths}, headers=auth_headers)) == [
        "a,b.txt",
        "album/1.jpg",
    ]
    form = client.post(
        "/api/fs/download-zip",
        content=f"paths={docs / 'c.txt'}".encode(),
        headers={**auth_headers, "Content-Type": "application/x-www-form-urlencoded"},
    )
    assert _zip_names(form) == ["c.txt"]
    assert client.post("/api/fs/download-zip", json={"paths": "nope"}, headers=auth_headers).status_code == 422
    bad_json = client.post(
        "/api/fs/download-zip", content=b"{", headers={**auth_headers, "Content-Type": "application/json"}
    )
    assert bad_json.status_code == 400
    with patch("backend.api.files.preview.ZIP_BODY_MAX", 3):
        assert client.post("/api/fs/download-zip", json={"paths": paths}, headers=auth_headers).status_code == 413


def test_copy_into_the_same_folder_makes_copies(client, auth_headers, roots):
    docs = roots / "docs"
    check = client.post(
        "/api/fs/conflict-check",
        json={"sources": [str(docs / "c.txt")], "destination_dir": str(docs)},
        headers=auth_headers,
    ).json()
    assert check["has_conflict"] is False  # an item never clashes with itself
    for _ in range(2):
        res = client.post(
            "/api/fs/transfer",
            json={
                "sources": [str(docs / "c.txt"), str(docs / "album")],
                "destination_dir": str(docs),
                "action": "copy",
            },
            headers=auth_headers,
        )
        assert res.status_code == 200 and res.json()["errors"] == [], res.text
    names = sorted(p.name for p in docs.iterdir())
    assert {"c (copy).txt", "c (copy 2).txt", "album (copy)", "album (copy 2)"} <= set(names)
    assert (docs / "album (copy)" / "1.jpg").read_text() == "1"
    assert str(docs) in res.json()["dirs"]


def _wait(task_id):
    for _ in range(250):
        task = transfer_manager.get_task(task_id)
        if task and task["status"] not in ("pending", "running"):
            return task
        time.sleep(0.02)
    raise AssertionError("the transfer did not finish")


def test_a_background_copy_in_the_same_folder_is_named_before_it_starts(roots):
    docs = roots / "docs"
    task = transfer_manager.submit_transfer([str(docs / "report.pdf")], str(docs), "copy", "merge", owner="admin")
    assert task.target_names == ["report (copy).pdf"] and task.existed == [False]  # undo bins the copy, not the file
    done = _wait(task.id)
    assert done["status"] == "completed" and (docs / "report (copy).pdf").read_text() == "pdf"
    assert done["dirs"] == [str(docs)]


def test_each_clash_says_both_sides(client, auth_headers, roots):
    dest = roots / "out"
    dest.mkdir()
    (dest / "c.txt").write_text("older and longer")
    (dest / "album").mkdir()
    res = client.post(
        "/api/fs/conflict-check",
        json={"sources": [str(roots / "docs" / "c.txt"), str(roots / "docs" / "album")], "destination_dir": str(dest)},
        headers=auth_headers,
    ).json()
    by = {c["name"]: c for c in res["conflicts"]}
    assert by["c.txt"]["source"] == str(roots / "docs" / "c.txt")  # the path, as before
    assert by["c.txt"]["source_info"]["size"] == 1 and by["c.txt"]["dest_info"]["size"] == 16
    assert by["c.txt"]["dest_info"]["mtime"] and by["c.txt"]["dest_info"]["is_dir"] is False
    assert by["album"]["source_info"]["is_dir"] is True and by["album"]["dest_info"]["size"] is None


def test_each_item_can_have_its_own_choice(client, auth_headers, roots):
    src, dest = roots / "src", roots / "dest"
    src.mkdir()
    dest.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (src / name).write_text("new " + name)
        (dest / name).write_text("old " + name)
    res = client.post(
        "/api/fs/transfer",
        json={
            "sources": [str(src / n) for n in ("a.txt", "b.txt", "c.txt")],
            "destination_dir": str(dest),
            "action": "copy",
            "collision_policy": "keep_both",
            "policies": {"a.txt": "skip", "b.txt": "replace"},
        },
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    assert (dest / "a.txt").read_text() == "old a.txt"
    assert (dest / "b.txt").read_text() == "new b.txt"
    assert (dest / "c.txt").read_text() == "old c.txt" and (dest / "c (1).txt").read_text() == "new c.txt"
    bad = client.post(
        "/api/fs/transfer/async",
        json={"sources": [str(src / "a.txt")], "destination_dir": str(dest), "policies": {"a.txt": "explode"}},
        headers=auth_headers,
    )
    assert bad.status_code == 422


def test_a_background_transfer_keeps_the_choices(client, auth_headers, roots):
    src, dest = roots / "src2", roots / "dest2"
    src.mkdir()
    dest.mkdir()
    (src / "a.txt").write_text("new")
    (dest / "a.txt").write_text("old")
    res = client.post(
        "/api/fs/transfer/async",
        json={
            "sources": [str(src / "a.txt")],
            "destination_dir": str(dest),
            "collision_policy": "overwrite",
            "policies": {"a.txt": "skip"},
        },
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    _wait(res.json()["task_id"])
    assert (dest / "a.txt").read_text() == "old"
    task = TransferTask("t2", "copy", [str(src / "a.txt")], str(dest))
    task.policies = {"a.txt": "skip"}
    assert TransferTask.from_record(task.record()).policies == {"a.txt": "skip"}


def test_many_deletes_in_one_request(client, auth_headers, roots):
    docs = roots / "docs"
    res = client.post(
        "/api/fs/delete",
        json={"paths": [str(docs / "c.txt"), str(docs / "album"), str(docs / "gone.txt")]},
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "partial" and body["deleted"] == 2
    assert [r["ok"] for r in body["results"]] == [True, True, False]
    assert body["results"][2]["code"] == 404 and body["results"][2]["error"] == "not_found"
    assert body["dirs"] == [str(docs)]
    assert not (docs / "c.txt").exists() and not (docs / "album").exists()
    one = client.post("/api/fs/delete", json={"path": str(docs / "report.pdf")}, headers=auth_headers).json()
    assert one["status"] == "ok" and one["trash_id"] and one["dirs"] == [str(docs)]  # the single form stays
    none = client.post("/api/fs/delete", json={"paths": [str(docs / "nothing")]}, headers=auth_headers).json()
    assert none["status"] == "failed" and none["dirs"] == []


def test_changes_tell_the_windows_which_folders(client, auth_headers, roots):
    loop = asyncio.new_event_loop()
    queue: asyncio.Queue = asyncio.Queue()
    transfer_manager.register_listener(queue, loop)
    try:
        res = client.post(
            "/api/fs/rename", json={"path": str(roots / "docs" / "c.txt"), "new_name": "d.txt"}, headers=auth_headers
        )
        event = loop.run_until_complete(asyncio.wait_for(queue.get(), 2))
    finally:
        transfer_manager.unregister_listener(queue)
        loop.close()
    assert event == {"event": "fs_change", "dirs": [str(roots / "docs")], "owner": "admin"}
    assert res.json()["path"] == str(roots / "docs" / "d.txt")


def test_a_new_folder_names_its_folder(client, auth_headers, roots):
    res = client.post("/api/mkdir", json={"path": str(roots / "docs" / "new")}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["dirs"] == [str(roots / "docs")]


def test_a_finished_task_names_its_folders_and_drops_their_listings(tmp_path):
    task = TransferTask("t1", "move", [str(tmp_path / "a" / "x.txt")], str(tmp_path / "b"))
    assert task.to_dict()["dirs"] == sorted([str(tmp_path / "a"), str(tmp_path / "b")])
    listing_cache.put(("admin", "", str(tmp_path / "b"), False), 1, {"dirs": []})
    task.status = TransferTaskStatus.COMPLETED
    transfer_manager._notify_update(task)
    assert listing_cache.get(("admin", "", str(tmp_path / "b"), False), 1) is None


def test_changed_names_the_folders_once(monkeypatch):
    sent = []
    monkeypatch.setattr(transfer_manager, "notify_dirs", lambda dirs, owner: sent.append((dirs, owner)))
    who = type("P", (), {"username": "Ann"})()
    assert common.changed(["/a/b/", "/a/b", "", "/c"], who) == ["/a/b", "/c"]
    assert sent == [(["/a/b", "/c"], "ann")]


def test_a_photos_sidecar_follows_a_same_folder_copy_and_a_multi_delete(client, auth_headers, roots):
    docs = roots / "docs"
    (docs / "IMG_1.jpg").write_text("p")
    (docs / "IMG_1.jpg.xmp").write_text("<x:xmpmeta/>")
    res = client.post(
        "/api/fs/transfer",
        json={"sources": [str(docs / "IMG_1.jpg")], "destination_dir": str(docs), "action": "copy"},
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    assert (docs / "IMG_1 (copy).jpg.xmp").exists()
    gone = client.post("/api/fs/delete", json={"paths": [str(docs / "IMG_1.jpg")]}, headers=auth_headers).json()
    assert gone["status"] == "ok"
    assert not (docs / "IMG_1.jpg.xmp").exists()  # into the bin with its photo
