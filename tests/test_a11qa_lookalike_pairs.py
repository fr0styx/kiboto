"""A11-QA-12: Look-alikes never move half of a RAW + JPEG pair to the Recycle Bin. A pair is one
photo: the suggestion keeps a pair over a loose copy, and a pair's JPEG chosen to go takes its RAW
file with it (both to the Bin, where they can be restored)."""

import os

from backend.services import photo_alike, photo_library, photo_lookalikes
from tests.test_dupfree_bin import KB, _bin, films  # noqa: F401 (the fixture)


def test_the_suggestion_keeps_a_pair_over_a_loose_copy():
    pair = {"path": "/p/IMG_1.JPG", "size": 100, "width": 10, "height": 10, "raw": {"path": "/p/IMG_1.CR3"}}
    # the loose copy is older and larger: on its own it would be the one to keep
    loose = {"path": "/p/old/IMG_1.JPG", "size": 200, "width": 10, "height": 10, "taken_at": "2020-01-01"}
    assert photo_alike.suggested([pair, loose]) == "/p/IMG_1.JPG"


def test_the_page_says_which_photo_is_a_pair(monkeypatch):
    class Engine:
        def duplicates(self, principal, limit, **_kw):
            files = [{"file_id": 1, "path": "/p/IMG_1.JPG", "size": 5}, {"file_id": 2, "path": "/p/c.jpg", "size": 9}]
            return {"groups": [{"id": "g", "files": files}], "total_groups": 1}

    raw = {"path": "/p/IMG_1.CR3", "name": "IMG_1.CR3", "size": 30}
    monkeypatch.setattr(photo_library, "details", lambda ids, principal, **_kw: {1: {"raw": raw}, 2: {}})
    monkeypatch.setattr(photo_alike.photo_settings, "not_alike", lambda *_a, **_kw: [])
    monkeypatch.setattr(photo_alike, "indexed_path_checker", lambda *_a, **_kw: lambda _p: True)
    got = photo_alike.page(Engine(), None)["groups"][0]
    assert got["files"][0]["raw"] == raw and "raw" not in got["files"][1]
    assert got["keep"] == "/p/IMG_1.JPG"


def test_files_lookalikes_keep_the_pair_and_name_its_raw():
    def row(path, size):
        return {
            "path": path,
            "name": os.path.basename(path),
            "size": size,
            "width": 8,
            "height": 8,
            "taken_at": None,
            "phash": "ff00ff00ff00ff00",
            "sha": "",
        }

    rows = [row("/p/a.jpg", 10), row("/p/a.nef", 90), row("/p/b.jpg", 50)]
    (grp,) = photo_lookalikes.group(photo_lookalikes.without_pairs(rows))
    assert grp["keeper"] == "/p/a.jpg"  # the pair stays, though the loose copy is larger
    lead = next(m for m in grp["members"] if m["path"] == "/p/a.jpg")
    assert lead["raws"] == ["/p/a.nef"] and all(m["path"] != "/p/a.nef" for m in grp["members"])


def test_a_pairs_jpeg_moved_from_look_alikes_takes_its_raw_along(client, auth_headers, films, monkeypatch):  # noqa: F811
    root = os.path.dirname(films["s1"])
    keep, lead, raw = films["s1"], os.path.join(root, "IMG_1.JPG"), os.path.join(root, "IMG_1.NEF")
    for p, data in ((lead, b"j" * 9 * KB), (raw, b"r" * 20 * KB)):
        with open(p, "wb") as f:
            f.write(data)
    groups = [
        {
            "kind": "photo",
            "id": "p1",
            "files": [
                {"path": keep, "size": 9 * KB, "mtime_ns": os.lstat(keep).st_mtime_ns},
                {"path": lead, "size": 9 * KB, "mtime_ns": os.lstat(lead).st_mtime_ns},
            ],
        }
    ]

    class Engine:
        def duplicates(self, principal, limit, kind=None, **_kw):
            return {"groups": groups, "total_groups": 1, "wasted_bytes": 9 * KB}

        def forget_paths(self, paths, **_kw):
            return len(paths)

    engine = Engine()
    monkeypatch.setattr("backend.services.rag_engine._RAG_ENGINE", engine)
    monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", lambda: engine)
    monkeypatch.setattr(
        photo_library, "pair_of", lambda _pr, p, **_kw: {"lead": lead, "raws": [raw]} if p == lead else None
    )
    r = _bin(client, auth_headers, [{"keep": keep, "move": [lead]}], source="photos")
    body = r.json()
    assert body["status"] == "ok", body
    assert not os.path.exists(lead) and not os.path.exists(raw)  # the pair went as one, to the Bin
    assert os.path.exists(keep)
    assert body["moved"] == 2 and body["freed_bytes"] == 29 * KB
