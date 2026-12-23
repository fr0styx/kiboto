"""Photos' bursts and photo rules: a camera's quick series stacked as one tile while the person
stacks bursts (off by default), and the simple "when … then …" rules each person makes for their own
new photos (none until made; they never delete). All read from Kib's index."""

import os

import pytest
from PIL import Image

from backend.services import (
    kib_favorites,
    photo_albums,
    photo_bursts,
    photo_faces,
    photo_index,
    photo_library,
    photo_rule_store,
    photo_rules,
    photo_settings,
    rag_standby,
    sleep_wait,
)
from backend.services.rag_engine import RagSearchEngine
from tests.test_photos_app import _person

SAM = _person("sam")


def _shot(path, taken, color, make="Pixel", model="8"):
    img = Image.new("RGB", (48, 32), color)
    exif = Image.Exif()
    if make:
        exif[0x010F], exif[0x0110] = make, model
    exif[0x0132] = taken
    exif.get_ifd(0x8769)[0x9003] = taken
    img.save(path, "JPEG", exif=exif, quality=90)
    return str(path)


def _index(root, tmp_path, monkeypatch):
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    photo_library.forget_snapshots()
    return engine


@pytest.fixture
def lib(tmp_path, monkeypatch, search_as_system):
    """A camera's series of four (and one shot ten seconds later), a phone's marked burst of two, a
    screenshot and a beach photo; everyone may open everything."""
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    root = tmp_path / "photos"
    (root / "Camera").mkdir(parents=True)
    (root / "Trips").mkdir()
    for i, sec in enumerate(("00", "00", "01", "02", "12")):
        _shot(root / "Camera" / f"IMG_{i}.jpg", f"2024:05:04 10:00:{sec}", (20 * i, 90, 40))
    for name, c in (
        ("IMG_20231010_BURST20231010123456789_COVER.jpg", 1),
        ("IMG_20231010_BURST20231010123456789.jpg", 2),
    ):
        _shot(root / "Camera" / name, "2023:10:10 12:34:56", (c, 200, 9), make="")
    _shot(root / "Camera" / "Screenshot_20240101-090000.jpg", "2024:01:01 09:00:00", (1, 1, 1), make="")
    _shot(root / "Trips" / "beach.jpg", "2022:07:01 15:00:00", (10, 90, 250), make="Canon", model="R6")
    engine = _index(root, tmp_path, monkeypatch)
    monkeypatch.setattr(type(engine), "_build_rbac_clause", staticmethod(lambda p, a="f": ("1=1", [])))
    monkeypatch.setattr(type(engine), "_post_rbac_checker", staticmethod(lambda principal: lambda path: True))
    yield engine, root
    engine.close()


def _names(answer):
    return [os.path.basename(i["path"]) for d in answer["days"] for i in d["items"]]


# ---------------------------------------------------------------- finding bursts


def _row(fid, name, at, folder="/p", make="Pixel", model="8"):
    return {
        "file_id": fid,
        "file_name": name,
        "parent_dir": folder,
        "camera_make": make,
        "camera_model": model,
        "taken_at": at,
    }


def test_bursts_are_a_phones_marked_series_or_quick_shots_of_one_camera():
    rows = [
        _row(1, "a.jpg", 100.0),
        _row(2, "b.jpg", 100.0),
        _row(3, "c.jpg", 101.0),
        _row(4, "d.jpg", 103.0),  # two seconds after: a new run of one
        _row(5, "e.jpg", 101.0, folder="/q"),  # another folder
        _row(6, "f.jpg", 100.5, make="Canon"),  # another camera
        _row(7, "IMG_BURST20231010123456789.jpg", 50.0, make=""),
        _row(8, "IMG_BURST20231010123456789_COVER.jpg", 49.0, make=""),
        _row(9, "IMG_BURST99999999.jpg", 50.0, make=""),  # alone: no burst
        _row(10, "x.jpg", None),  # no time
        _row(11, "y.jpg", 100.0, make="", model=""),  # no camera
    ]
    found = photo_bursts.find(rows)
    assert sorted(found.values()) == [[1, 2, 3], [8, 7]]
    assert all(photo_bursts.KEY.match(k) for k in found)
    assert found == photo_bursts.find(reversed(rows))  # the same keys whatever the order
    covers, behind = photo_bursts.stacks(found, hidden={2})
    assert covers == {1: {"key": next(k for k, v in found.items() if v[0] == 1), "count": 2}, 8: covers[8]}
    assert covers[8]["count"] == 2 and behind == {3, 7}
    assert photo_bursts.stacks(found, hidden={1, 2})[0].keys() == {8}  # one left: no stack
    long = [_row(i, f"{i}.jpg", float(i)) for i in range(photo_bursts.MAX_SHOTS + 1)]
    assert photo_bursts.find(long) == {}  # a time-lapse, not a burst


def test_stacking_bursts_is_off_until_the_person_turns_it_on(lib, client, auth_headers):
    assert photo_settings.prefs("sam")["bursts"] is False
    plain = photo_library.timeline(SAM, 0, 50)
    assert plain["total"] == 9 and not any("burst" in i for d in plain["days"] for i in d["items"])
    photo_settings.save_prefs("sam", {"bursts": True})
    stacked = photo_library.timeline(SAM, 0, 50)
    assert stacked["total"] == 5
    tiles = {os.path.basename(i["path"]): i.get("burst") for d in stacked["days"] for i in d["items"]}
    assert tiles["IMG_0.jpg"]["count"] == 4 and tiles["IMG_4.jpg"] is None
    assert tiles["IMG_20231010_BURST20231010123456789_COVER.jpg"]["count"] == 2
    assert "IMG_1.jpg" not in tiles and "IMG_20231010_BURST20231010123456789.jpg" not in tiles
    assert photo_library.timeline(SAM, 0, 50) == stacked  # the kept library says the same
    assert sum(m["count"] for m in photo_library.months(SAM)["months"]) == 5  # the scrubber's offsets match
    assert photo_library.timeline(_person("jo"), 0, 50)["total"] == 9  # each person's own switch

    key = tiles["IMG_0.jpg"]["key"]
    r = client.get(f"/api/photos/bursts/{key}", headers=auth_headers)
    assert r.status_code == 200 and [os.path.basename(i["path"]) for i in r.json()["items"]] == [
        "IMG_0.jpg",
        "IMG_1.jpg",
        "IMG_2.jpg",
        "IMG_3.jpg",
    ]
    assert client.get("/api/photos/bursts/0123456789abcdef", headers=auth_headers).status_code == 404
    assert client.get("/api/photos/bursts/not-a-key", headers=auth_headers).status_code == 404
    on = client.put("/api/photos/settings/me", json={"bursts": True}, headers=auth_headers)
    assert on.status_code == 200 and on.json()["me"]["bursts"] is True


# ---------------------------------------------------------------- photo rules


@pytest.fixture
def sam_user(monkeypatch, tmp_path):
    """sam's account (the rules run as them), with a home whose Phone uploads hold nothing yet."""
    from backend import users_db

    user = {
        "id": "u-sam",
        "username": "sam",
        "role_id": "share_user",
        "status": "active",
        "home_directory": str(tmp_path / "home"),
    }
    real = users_db.get_user_by_username
    monkeypatch.setattr(
        users_db, "get_user_by_username", lambda name, *a, **k: dict(user) if name == "sam" else real(name, *a, **k)
    )
    return user


def _add_photo(root, engine, name, taken="2025:01:01 08:00:00", folder="Camera"):
    _shot(root / folder / name, taken, (7, 7, 7), make="")
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    photo_library.forget_snapshots()


def test_a_rule_acts_on_new_photos_only_and_counts_them(lib, sam_user):
    engine, root = lib
    rule = photo_rules.make(SAM, "screenshot", "", "hide", "")
    assert rule["since"] == photo_library.newest_id() > 0 and photo_rule_store.people_with_rules() == ["sam"]
    assert photo_rules.tick() == 0  # the screenshot already there stays as it was
    _add_photo(root, engine, "Screenshot_20250101-080000.jpg")
    _add_photo(root, engine, "IMG_new.jpg")
    assert photo_rules.tick() == 1 and photo_rules.tick() == 0  # each photo once
    listed = photo_rules.listed(SAM)
    assert listed[0]["matched"] == 1 and listed[0]["when"] == "screenshot" and listed[0]["note"] == ""
    names = _names(photo_library.timeline(SAM, 0, 50))
    assert "Screenshot_20250101-080000.jpg" not in names and "IMG_new.jpg" in names
    assert "Screenshot_20240101-090000.jpg" in names  # older than the rule
    assert os.path.exists(root / "Camera" / "Screenshot_20250101-080000.jpg")  # hidden, never deleted
    assert photo_library.timeline(_person("jo"), 0, 50)["total"] == 11  # only sam's Timeline
    photo_rule_store.delete("sam", rule["id"])
    assert "Screenshot_20250101-080000.jpg" in _names(photo_library.timeline(SAM, 0, 50))  # shows again
    assert photo_rule_store.people_with_rules() == []


def test_folder_phone_and_person_rules_add_to_albums_and_favourites(lib, sam_user, monkeypatch):
    from backend import config
    from backend.services import path_access

    engine, root = lib
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(path_access, "check_user_path_access", lambda path, principal, **k: None)
    (root / "Phone").mkdir()
    monkeypatch.setattr(photo_settings, "uploads_folder", lambda who: str(root / "Phone") if who == "sam" else "/x")
    album = photo_albums.create(SAM, "Trips", [], [])
    trips = photo_rules.make(SAM, "folder", str(root / "Trips"), "album", album["id"])
    phone = photo_rules.make(SAM, "phone", "SAM", "favourite", "")
    person = photo_rules.make(SAM, "person", "7", "favourite", "")
    assert phone["value"] == "sam"
    face_ids: set[int] = set()
    monkeypatch.setattr(photo_faces, "files_of", lambda pid, principal: set(face_ids) if pid == 7 else set())
    _add_photo(root, engine, "lake.jpg", folder="Trips")
    _add_photo(root, engine, "PXL_1.jpg", folder="Phone")
    assert photo_rules.tick() == 2
    kept = {r["id"]: r for r in photo_rule_store.rules("sam")}
    assert kept[trips["id"]]["matched"] == 1 and kept[phone["id"]]["matched"] == 1
    assert [i["path"] for i in photo_albums.album(album["id"])["items"]] == [str(root / "Trips" / "lake.jpg")]
    assert kib_favorites.load(SAM) == [str(root / "Phone" / "PXL_1.jpg")]
    # a person's photos are found as faces are: one older than the rule stays as it was
    ids = {os.path.basename(r["canonical_path"]): int(r["file_id"]) for r in photo_library.mine(SAM)}
    face_ids.update({ids["beach.jpg"], ids["lake.jpg"]})
    assert photo_rules.tick() == 1
    assert {r["id"]: r for r in photo_rule_store.rules("sam")}[person["id"]]["done"] == [ids["lake.jpg"]]
    assert kib_favorites.load(SAM)[0] == str(root / "Trips" / "lake.jpg")
    shown = {r["id"]: r for r in photo_rules.listed(SAM)}
    assert shown[trips["id"]]["target_name"] == "Trips" and shown[person["id"]]["value_name"] == ""
    photo_albums.delete(album["id"], SAM)
    assert {r["id"]: r for r in photo_rules.listed(SAM)}[trips["id"]]["note"] == "album_gone"


def test_a_gone_album_and_a_full_favourites_list_are_said_not_forced(lib, sam_user, monkeypatch):
    engine, root = lib
    album = photo_albums.create(SAM, "Shots", [], [])
    to_album = photo_rules.make(SAM, "screenshot", "", "album", album["id"])
    fav = photo_rules.make(SAM, "screenshot", "", "favourite", "")
    monkeypatch.setattr(kib_favorites, "MAX", 0)
    monkeypatch.setattr(photo_albums, "MAX_ADD", 1)  # one photo a call: each part is added on its own
    real_add = photo_albums.add
    monkeypatch.setattr(photo_albums, "add", _gone)
    _add_photo(root, engine, "Screen Shot 2025-01-01.jpg")
    assert photo_rules.tick() == 0
    store = {r["id"]: r for r in photo_rule_store.rules("sam")}
    assert store[to_album["id"]]["note"] == "album_gone" and store[fav["id"]]["note"] == "favourites_full"
    assert store[to_album["id"]]["seen"] == store[to_album["id"]]["since"]  # looked at again next time
    assert kib_favorites.load(SAM) == []
    _add_photo(root, engine, "Screenshot_20250102-080000.jpg")
    monkeypatch.setattr(kib_favorites, "MAX", 200)
    monkeypatch.setattr(photo_albums, "add", real_add)
    assert photo_rules.tick() == 4  # both screenshots, by both rules
    store = {r["id"]: r for r in photo_rule_store.rules("sam")}
    assert store[fav["id"]]["matched"] == 2 and store[fav["id"]]["note"] == ""
    assert store[to_album["id"]]["matched"] == 2 and store[to_album["id"]]["note"] == ""
    assert len(photo_albums.album(album["id"])["items"]) == 2  # in two calls of one photo each


def _gone(album_id, principal, paths):
    raise photo_albums.Refused(404, "album_not_found", "gone")


def test_rules_are_checked_when_made(lib, sam_user, monkeypatch):
    _engine, root = lib
    for when, value, then, target, code in (
        ("screenshot", "", "album", "nope", "rule_album"),
        ("folder", "relative", "hide", "", "rule_folder"),
        ("phone", "nobody", "hide", "", "rule_bad"),
        ("person", "x", "hide", "", "rule_bad"),
        ("sky", "", "hide", "", "rule_bad"),
    ):
        with pytest.raises(photo_rules.Refused) as e:
            photo_rules.make(SAM, when, value, then, target)
        assert e.value.code == code

    from fastapi import HTTPException

    from backend.services import path_access

    def refused(path, principal, **k):
        raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(path_access, "check_user_path_access", refused)
    with pytest.raises(photo_rules.Refused):
        photo_rules.make(SAM, "folder", str(root / "Trips"), "hide", "")
    monkeypatch.setattr(photo_rule_store, "MAX_RULES", 1)
    photo_rules.make(SAM, "screenshot", "", "hide", "")
    with pytest.raises(photo_rules.Refused) as e:
        photo_rules.make(SAM, "screenshot", "", "favourite", "")
    assert e.value.code == "rule_too_many"


def test_screenshots_are_known_by_name_or_folder_in_each_language():
    for name in (
        "/p/Screenshot_20240101.png",
        "/p/Screen Shot 2024-01-01 at 10.00.jpg",
        "/p/Bildschirmfoto 2024-01-01.png",
        "/p/Captura de pantalla 2024.png",
        "/p/Capture d'écran 2024.png",
        "/p/截屏2024.png",
        "/p/Screenshots/IMG_1.png",
    ):
        assert photo_rules.is_screenshot(name), name
    assert not photo_rules.is_screenshot("/p/Screens/IMG_1.jpg")


def test_the_store_keeps_only_clean_rules_and_forgets_a_deleted_person(tmp_path):
    from backend import config
    from backend.fsutil import atomic_write_json

    atomic_write_json(
        os.path.join(config.DATA_DIR, "photo_rules.json"),
        {
            "sam": [
                {"id": "ok1", "when": "screenshot", "then": "hide", "done": [1, 2, "x", True], "note": "odd"},
                {"id": "../x", "when": "screenshot", "then": "hide"},
                "junk",
            ],
            "jo": "junk",
        },
    )
    kept = photo_rule_store.rules("SAM")
    assert [r["id"] for r in kept] == ["ok1"] and kept[0]["done"] == [1, 2] and kept[0]["note"] == ""
    assert photo_rule_store.hidden_ids("sam") == {1, 2} and photo_rule_store.rules("jo") == []
    photo_rule_store.record("sam", "ok1", [2, 3], seen=9, note="favourites_full")
    r = photo_rule_store.rules("sam")[0]
    assert r["done"] == [1, 2, 3] and r["matched"] == 3 and r["seen"] == 9 and r["note"] == "favourites_full"
    assert photo_rule_store.delete("sam", "nope") is False
    photo_rule_store.forget_person("sam")
    assert photo_rule_store.rules("sam") == [] and photo_rule_store.people_with_rules() == []


def test_the_api_lists_makes_and_deletes_rules(lib, client, auth_headers, sam_user):
    assert client.get("/api/photos/rules", headers=auth_headers).json() == {
        "rules": [],
        "max": photo_rule_store.MAX_RULES,
        "me": "admin",
    }
    r = client.post("/api/photos/rules", json={"when": "screenshot", "then": "hide"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["rules"][0]["matched"] == 0
    rid = r.json()["rules"][0]["id"]
    bad = client.post(
        "/api/photos/rules", json={"when": "screenshot", "then": "album", "target": "x"}, headers=auth_headers
    )
    assert bad.status_code == 400 and bad.json()["error"] == "rule_album"
    assert (
        client.post("/api/photos/rules", json={"when": "sky", "then": "hide"}, headers=auth_headers).status_code == 422
    )
    assert client.delete(f"/api/photos/rules/{rid}", headers=auth_headers).json()["rules"] == []
    assert client.delete(f"/api/photos/rules/{rid}", headers=auth_headers).status_code == 404


def test_the_scheduler_runs_rules_only_while_someone_has_one(monkeypatch):
    from backend.services import scheduler

    jobs = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: jobs.append(name))
    monkeypatch.setattr(scheduler, "_PHOTO_RULES", {"at": 0.0})
    scheduler._maybe_photo_rules(1000.0)
    assert jobs == []
    monkeypatch.setattr(photo_rule_store, "people_with_rules", lambda: ["sam"])
    scheduler._maybe_photo_rules(1100.0)  # within five minutes of the last look
    scheduler._maybe_photo_rules(1400.0)
    assert jobs == ["photo rules"]


def test_a_person_gone_or_a_failing_run_is_skipped(monkeypatch):
    monkeypatch.setattr(photo_rule_store, "people_with_rules", lambda: ["gone", "sam"])
    monkeypatch.setattr(photo_rule_store, "rules", lambda who: [{"id": "x"}])
    monkeypatch.setattr(photo_rules, "principal_of", lambda who: None if who == "gone" else _boom())
    assert photo_rules.tick() == 0


def _boom():
    raise OSError("the index went away")
