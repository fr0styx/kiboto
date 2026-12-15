"""The Photos app: the library from Kib's index, people in photos (off by default, kids left out),
shared family albums and their share links."""

import datetime
import gzip
import io
import os
import shutil

import pytest
from PIL import Image

from backend.auth import AuthenticatedPrincipal
from backend.services import (
    face_model,
    photo_albums,
    photo_faces,
    photo_index,
    photo_library,
    photo_place,
    rag_standby,
    sleep_wait,
)
from backend.services.rag_engine import RagSearchEngine

SYSTEM = None  # with search_as_system: Kiboto's own view of the index


def _photo(path, taken="2023:06:01 23:30:12", gps=True, color=(200, 120, 40), size=(64, 48)):
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    if taken:
        exif[0x0132] = taken
        exif.get_ifd(0x8769)[0x9003] = taken
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2], g[3], g[4] = "N", (41.0, 54.0, 7.2), "E", (12.0, 29.0, 0.0)
    img.save(path, "JPEG", exif=exif, quality=95)
    return str(path)


@pytest.fixture
def places(tmp_path):
    p = tmp_path / "places.tsv.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write("Rome\tLazio\tItaly\t41.89193\t12.51133\n")
    photo_place.use_places(str(p))
    yield
    photo_place.use_places(None)


@pytest.fixture
def lib(tmp_path, monkeypatch, places, search_as_system):
    root = tmp_path / "photos"
    (root / "secret").mkdir(parents=True)
    (root / "kid").mkdir()
    # the drive-sleep answers are stubbed: this machine's own (a Mac calls temp folders asleep) must not count
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    _photo(root / "rome.jpg")
    shutil.copy(root / "rome.jpg", root / "rome copy.jpg")
    _photo(root / "beach.jpg", taken="2021:06:01 10:00:00", gps=False, color=(10, 90, 250))
    _photo(root / "secret" / "diary.jpg", taken="2020:06:01 09:00:00", gps=False, color=(200, 120, 40))
    _photo(root / "kid" / "party.jpg", taken="2019:01:05 12:00:00", gps=False, color=(200, 120, 40))
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    yield engine, root
    engine.close()


def _person(name, role="share_user", scopes=("shares:read",)):
    return AuthenticatedPrincipal({"username": name, "role_id": role, "scopes": list(scopes)})


@pytest.fixture
def private_is_hidden(lib, monkeypatch):
    """Everyone may open every photo except the secret folder, which only "ann" (and Kiboto) may."""
    engine, _root = lib
    monkeypatch.setattr(type(engine), "_build_rbac_clause", staticmethod(lambda p, a="f": ("1=1", [])))

    def checker(principal):
        who = getattr(principal, "username", None)
        return lambda path: who in (None, "ann") or "/secret/" not in path

    monkeypatch.setattr(type(engine), "_post_rbac_checker", staticmethod(checker))


def _paths(answer):
    return [i["path"] for d in answer["days"] for i in d["items"]]


# ---------- the library ----------


def test_the_library_answers_from_the_index_alone(lib):
    _engine, root = lib
    for name in ("rome.jpg", "beach.jpg"):
        os.remove(root / name)  # no file is read: the answers stay the same
    tl = photo_library.timeline(SYSTEM, 0, 2)
    assert tl["total"] == 5 and tl["next_offset"] == 2
    first = tl["days"][0]
    assert first["date"] == "2023-06-01" and first["count"] == 2
    it = first["items"][0]
    assert it["file_id"] and it["thumb"] and it["place"] == "Rome" and it["asleep"] is False
    assert it["taken_at"] == "2023-06-01T23:30:12" and it["width"] == 64
    rest = photo_library.timeline(SYSTEM, 2, 50)
    assert rest["next_offset"] is None and len(_paths(rest)) == 3

    otd = photo_library.on_this_day(SYSTEM, datetime.date(2024, 6, 1))
    assert [y["year"] for y in otd["years"]] == [2023, 2021, 2020] and otd["total"] == 4
    assert otd["years"][0]["years_ago"] == 1 and otd["years"][0]["count"] == 2
    assert photo_library.on_this_day(SYSTEM, datetime.date(2023, 6, 1))["total"] == 2  # earlier years only

    albums = photo_library.smart_albums(SYSTEM)
    rome = albums["places"][0]
    assert (rome["name"], rome["country"], rome["count"]) == ("Rome", "Italy", 2) and rome["cover"]["thumb"]
    assert _paths(photo_library.album(SYSTEM, "place", rome["key"])) == sorted(
        [str(root / "rome copy.jpg"), str(root / "rome.jpg")]
    )
    assert photo_library.album(SYSTEM, "year", "2021")["total"] == 1
    with pytest.raises(ValueError):
        photo_library.album(SYSTEM, "nothing", "x")

    pts = photo_library.map_points(SYSTEM)
    assert pts["total"] == 2 and len(pts["points"]) == 1
    point = pts["points"][0]
    assert point["count"] == 2 and point["place"] == "Rome" and round(point["lat"]) == 42
    assert photo_library.album(SYSTEM, "cell", point["key"])["total"] == 2

    assert photo_library.search(SYSTEM, "rome")["total"] == 2
    assert photo_library.search(SYSTEM, "rome beach")["total"] == 0  # every word must match
    assert photo_library.search(SYSTEM, "diary")["total"] == 1
    assert photo_library.search(SYSTEM, "   ")["total"] == 0
    assert photo_library.search(SYSTEM, "100%_")["total"] == 0  # LIKE marks are plain text

    assert photo_library.overview(SYSTEM) == {"index": True, "photos": 5}


def test_things_need_two_photos_with_the_tag(lib):
    engine, _root = lib
    conn = engine._get_conn()
    conn.execute('UPDATE photo_assets SET scene_tags_json = \'["Beach", "sea"]\'')
    conn.execute(
        "UPDATE photo_assets SET scene_tags_json = '[\"cake\"]' WHERE file_name = 'party.jpg'",
    )
    conn.commit()
    conn.close()
    things = {t["key"]: t["count"] for t in photo_library.smart_albums(SYSTEM)["things"]}
    assert things == {"beach": 4, "sea": 4}
    assert photo_library.album(SYSTEM, "thing", "Beach")["total"] == 4
    assert photo_library.tags_of("not json") == [] and photo_library.tags_of('{"a": 1}') == []


def test_photos_on_a_sleeping_drive_are_marked_asleep(lib, monkeypatch):
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: True)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: True)
    items = [i for d in photo_library.timeline(SYSTEM)["days"] for i in d["items"]]
    assert items and all(i["asleep"] for i in items)
    assert photo_library.Sleep()("", "/x") is True
    sleep = photo_library.Sleep()
    assert sleep("sdb", "/x") is True and sleep.memo == {"sdb": True}

    def broken(*a, **k):
        raise OSError("no")

    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", broken)
    assert photo_library.Sleep()("sdc", "/x") is False


def test_a_person_sees_only_photos_in_folders_they_may_open(lib, private_is_hidden):
    _engine, root = lib
    ben, ann = _person("ben"), _person("ann")
    diary = str(root / "secret" / "diary.jpg")
    assert diary not in _paths(photo_library.timeline(ben)) and diary in _paths(photo_library.timeline(ann))
    assert photo_library.search(ben, "diary")["total"] == 0
    assert all(y["year"] != 2020 for y in photo_library.on_this_day(ben, datetime.date(2024, 6, 1))["years"])
    assert photo_library.overview(ben)["photos"] == 4


def test_no_index_means_an_empty_library(tmp_path, monkeypatch, search_as_system):
    engine = RagSearchEngine(db_path=str(tmp_path / "none.db"))
    for name in os.listdir(tmp_path):
        if name.startswith("none.db"):
            os.remove(tmp_path / name)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    assert photo_library.overview(SYSTEM) == {"index": False, "photos": 0}
    assert photo_library.timeline(SYSTEM)["total"] == 0
    assert not os.path.exists(tmp_path / "none.db")


# ---------- people in photos ----------


class ColourModel:
    """A stand-in face model: one face per photo, its vector the photo's colour."""

    name = "test-colour"
    threshold = 0.99

    def __init__(self):
        self.read = 0

    def faces(self, image):
        self.read += 1
        if image == b"bad":
            raise ValueError("unreadable")
        img = Image.open(io.BytesIO(image)).convert("RGB")
        r, g, b = img.resize((1, 1)).getpixel((0, 0))
        return [face_model.Face(box=(0.25, 0.2, 0.5, 0.6), score=0.9, vector=[r + 1.0, g + 1.0, b + 1.0])]


@pytest.fixture
def model(monkeypatch):
    m = ColourModel()
    face_model.register(m)
    yield m
    face_model.register(None)


@pytest.fixture
def a_kid(lib, monkeypatch):
    _engine, root = lib
    monkeypatch.setattr(photo_faces, "kids", lambda: [{"username": "kiddo", "home": str(root / "kid")}])


def _run_all(m):
    while photo_faces.run_batch(m, limit=2):
        pass


def test_people_grouping_is_off_by_default_and_needs_a_model(lib):
    assert photo_faces.settings() == {"enabled": False, "kids_allowed": []}
    assert face_model.current() is None and photo_faces.start() is False
    st = photo_faces.status(admin=True)
    assert st["enabled"] is False and st["model"] is None and st["faces"] == 0
    assert photo_faces.run_batch(ColourModel()) == 0  # off: nothing is read
    assert photo_faces.people(SYSTEM) == []  # no face tables yet: nobody
    with pytest.raises(TypeError):
        face_model.register(object())


def test_faces_are_grouped_kids_left_out_and_names_belong_to_the_household(lib, model, a_kid, monkeypatch):
    _engine, root = lib
    monkeypatch.setattr(photo_faces, "start", lambda: False)  # batches are run here, not in a thread
    photo_faces.save_settings(True, None)
    _run_all(model)
    st = photo_faces.status(admin=True)
    assert st["scanned"] == 4 and st["faces"] == 4 and st["kids"] == ["kiddo"]  # the kid's photo is not read
    people = photo_faces.people(SYSTEM)
    assert len(people) == 1  # orange: rome, rome copy, diary; the single blue face is no person yet
    orange = people[0]
    assert orange["count"] == 3 and orange["cover"]["box"] == [0.25, 0.2, 0.5, 0.6] and orange["name"] == ""
    assert str(root / "kid" / "party.jpg") not in _paths(
        photo_library.of_ids(SYSTEM, photo_faces.files_of(orange["person_id"], SYSTEM))
    )

    photo_faces.save_settings(None, ["kiddo", "stranger"])  # an unknown name is left out
    assert photo_faces.settings()["kids_allowed"] == ["kiddo"]
    _run_all(model)
    assert photo_faces.people(SYSTEM)[0]["count"] == 4  # the kid's photo now, with their allowance
    photo_faces.save_settings(None, [])  # taken back: their faces are forgotten
    assert photo_faces.people(SYSTEM)[0]["count"] == 3

    blue = photo_faces.name_person(2, "Grandma", "ann")
    assert blue == {"person_id": 2, "name": "Grandma", "merged": False}
    named = {p["name"]: p for p in photo_faces.people(SYSTEM)}
    assert named["Grandma"]["count"] == 1  # a named person shows even with one face
    merged = photo_faces.name_person(orange["person_id"], "  grandma ", "ben")
    assert merged["merged"] and merged["person_id"] == 2
    assert [p["count"] for p in photo_faces.people(SYSTEM)] == [4]
    photo_faces.hide_person(2, True)
    assert photo_faces.people(SYSTEM) == [] and photo_faces.people(SYSTEM, hidden=True)[0]["name"] == "Grandma"
    with pytest.raises(KeyError):
        photo_faces.name_person(999, "x", "ann")
    with pytest.raises(KeyError):
        photo_faces.hide_person(999, True)

    photo_faces.forget_all()
    assert photo_faces.settings()["enabled"] is False
    assert photo_faces.status(admin=True)["faces"] == 0 and photo_faces.people(SYSTEM, hidden=True) == []


def test_people_follow_what_the_person_may_open(lib, model, private_is_hidden, monkeypatch):
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    _run_all(model)
    assert photo_faces.people(_person("ann"))[0]["count"] == 4  # no kid here: the party photo too
    assert photo_faces.people(_person("ben"))[0]["count"] == 3  # the diary is not theirs


def test_the_viewer_lists_the_people_in_one_photo_only_when_it_may_be_opened(
    lib, model, private_is_hidden, monkeypatch
):
    _engine, root = lib
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    _run_all(model)
    ids = {r["canonical_path"]: int(r["file_id"]) for r in photo_library.light(SYSTEM)}
    diary = ids[str(root / "secret" / "diary.jpg")]
    found = photo_faces.in_photo(diary, _person("ann"))
    assert [(p["name"], p["box"]) for p in found] == [("", [0.25, 0.2, 0.5, 0.6])]
    assert photo_faces.in_photo(diary, _person("ben")) == []  # not a photo ben may open
    pid = found[0]["person_id"]
    photo_faces.name_person(pid, "Sam", "ann")
    assert photo_faces.in_photo(diary, _person("ann"))[0]["name"] == "Sam"
    photo_faces.hide_person(pid, True)  # hidden for the household: not shown
    assert photo_faces.in_photo(diary, _person("ann")) == []


def test_the_photo_people_route(client, auth_headers, lib, model, monkeypatch):
    _engine, root = lib
    rome = next(int(r["file_id"]) for r in photo_library.light(SYSTEM) if r["canonical_path"].endswith("/rome.jpg"))
    off = client.get("/api/photos/photo-people", params={"file_id": rome}, headers=auth_headers).json()
    assert off == {"enabled": False, "people": []}
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    client.put("/api/photos/faces", json={"enabled": True}, headers=auth_headers)
    _run_all(model)
    on = client.get("/api/photos/photo-people", params={"file_id": rome}, headers=auth_headers).json()
    assert on["enabled"] is True and len(on["people"]) == 1 and on["people"][0]["name"] == ""
    pid = on["people"][0]["person_id"]
    client.put("/api/photos/settings/me", json={"hidden_people": [pid]}, headers=auth_headers)
    mine = client.get("/api/photos/photo-people", params={"file_id": rome}, headers=auth_headers).json()
    assert mine == {"enabled": True, "people": []}  # hidden from this person's People: not in the viewer
    client.post("/api/photos/faces/forget", headers=auth_headers)


def test_an_unreadable_photo_is_skipped_and_the_worker_stops_when_done(lib, model, monkeypatch):
    engine, _root = lib
    conn = engine._get_conn()
    conn.execute("UPDATE photo_assets SET thumb_webp = X'626164' WHERE file_name = 'beach.jpg'")  # b"bad"
    conn.commit()
    conn.close()
    monkeypatch.setattr(photo_faces, "PAUSE", 0)
    photo_faces.save_settings(True, None)  # starts the worker
    for t in list(photo_faces._RUN.values()):
        t.join(10)
    assert not photo_faces.running()
    st = photo_faces.status(admin=True)
    assert st["scanned"] == 5 and st["faces"] == 4  # the bad one is read once, with no face
    assert photo_faces.unpack(None) == [] and photo_faces.cosine([1.0], [1.0, 2.0]) == -1.0


# ---------- shared family albums ----------


@pytest.fixture
def family(lib, monkeypatch):
    from backend.services import people_groups

    monkeypatch.setattr(
        "backend.users_db.list_users",
        lambda: [{"username": n, "status": "active", "display_name": n.title()} for n in ("ann", "ben", "cat", "dan")],
    )
    monkeypatch.setattr(people_groups, "list_groups", lambda: {"kids": ["dan"]})
    monkeypatch.setattr(people_groups, "groups_of", lambda u, groups=None: ["kids"] if u == "dan" else [])
    return lib


def test_albums_everyone_invited_can_add_to(family, private_is_hidden):
    _engine, root = family
    ann, ben, cat, dan = (_person(n) for n in ("ann", "ben", "cat", "dan"))
    made = photo_albums.create(ann, "  Summer   2023 ", ["ben", "nobody", "ann"], ["kids", "ghosts"])
    assert made["title"] == "Summer 2023" and made["users"] == ["ben"] and made["groups"] == ["kids"]
    aid = made["id"]
    diary, rome = str(root / "secret" / "diary.jpg"), str(root / "rome.jpg")
    added = photo_albums.add(aid, ann, [diary, rome, rome, "/etc/../x.jpg", str(root / "notes.txt")])
    assert added["added"] == [diary, rome]
    assert [s["why"] for s in added["skipped"]] == ["not_a_photo", "not_a_photo"]
    by_ben = photo_albums.add(aid, ben, [diary, str(root / "beach.jpg"), rome])
    assert [s["why"] for s in by_ben["skipped"]] == ["no_access", "already_there"]

    seen = photo_albums.view(aid, ben)  # the diary is in ann's secret folder: counted, not shown
    assert seen["count"] == 2 and seen["hidden"] == 1 and diary not in _paths(seen)
    assert {i["added_by"] for d in seen["days"] for i in d["items"]} == {"ann", "ben"}
    assert photo_albums.view(aid, dan)["count"] == 2  # invited through the kids group
    assert [a["id"] for a in photo_albums.mine(dan)] == [aid] and photo_albums.mine(cat) == []
    with pytest.raises(photo_albums.Refused) as e:
        photo_albums.view(aid, cat)
    assert e.value.status == 404

    assert photo_albums.remove(aid, ben, [rome])["removed"] == []  # not ben's to take out
    assert photo_albums.remove(aid, ben, [str(root / "beach.jpg")])["removed"] == [str(root / "beach.jpg")]
    for fn, args in ((photo_albums.update, ("x", None, None)), (photo_albums.delete, ())):
        with pytest.raises(photo_albums.Refused) as e:
            fn(aid, ben, *args)
        assert e.value.status == 403
    changed = photo_albums.update(aid, ann, "Rome", None, [])
    assert changed["title"] == "Rome" and changed["groups"] == [] and changed["users"] == ["ben"]
    with pytest.raises(photo_albums.Refused):
        photo_albums.update(aid, ann, "   ", None, None)
    with pytest.raises(photo_albums.Refused) as e:
        photo_albums.create(_person("gus", role="guest"), "No", [], [])
    assert e.value.status == 403
    admin = _person("root", role="superadmin", scopes=["*"])
    photo_albums.update(aid, admin, None, ["ben", "cat"], None)  # an administrator may
    assert photo_albums.view(aid, cat)["title"] == "Rome"
    photo_albums.delete(aid, ann)
    assert photo_albums.mine(ann) == []


def test_an_album_shows_photos_the_index_has_not_read_yet(family, tmp_path):
    _engine, root = family
    ann = _person("ann", scopes=["*"])
    new = _photo(root / "new.jpg", taken="2024:01:01 10:00:00")
    aid = photo_albums.create(ann, "New", [], [])["id"]
    photo_albums.add(aid, ann, [new, str(root / "rome.jpg")])
    days = photo_albums.view(aid, ann)["days"]
    assert days[-1]["date"] == "" and days[-1]["items"][0]["file_id"] is None
    assert days[-1]["items"][0]["name"] == "new.jpg" and days[0]["date"] == "2023-06-01"
    assert days[-1]["items"][0]["asleep"] is False


def test_view_keys_expire(monkeypatch):
    key = photo_albums.mint_view_key("tok")
    assert photo_albums.view_key_ok("tok", key) and not photo_albums.view_key_ok("tok", "other")
    assert photo_albums.mint_view_key("tok") == key  # the same while it is fresh
    assert not photo_albums.view_key_ok("tok", "") and not photo_albums.view_key_ok("nope", key)
    now = photo_albums.time.time()
    monkeypatch.setattr(photo_albums.time, "time", lambda: now + photo_albums.VIEW_KEY_S + 1)
    assert not photo_albums.view_key_ok("tok", key)


# ---------- the routes ----------


def _login(client, username, role_id):
    from backend.users_db import create_user

    create_user(username, username.title(), "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_the_routes(client, auth_headers, lib, monkeypatch):
    _engine, root = lib
    ov = client.get("/api/photos/overview", headers=auth_headers).json()
    assert ov["photos"] == 5 and ov["is_admin"] and ov["can_link"] and ov["faces"]["enabled"] is False
    tl = client.get("/api/photos/timeline", params={"limit": 2}, headers=auth_headers).json()
    assert tl["total"] == 5 and tl["next_offset"] == 2
    otd = client.get("/api/photos/on-this-day", params={"date": "2024-06-01"}, headers=auth_headers).json()
    assert otd["total"] == 4
    assert client.get("/api/photos/on-this-day", params={"date": "June"}, headers=auth_headers).status_code == 400
    assert "date" in client.get("/api/photos/on-this-day", headers=auth_headers).json()
    places = client.get("/api/photos/albums", headers=auth_headers).json()["places"]
    one = client.get("/api/photos/album", params={"kind": "place", "key": places[0]["key"]}, headers=auth_headers)
    assert one.json()["total"] == 2
    bad = client.get("/api/photos/album", params={"kind": "x", "key": "y"}, headers=auth_headers)
    assert bad.status_code == 400
    assert client.get("/api/photos/map", headers=auth_headers).json()["total"] == 2
    assert client.get("/api/photos/search", params={"q": "rome"}, headers=auth_headers).json()["total"] == 2

    assert client.get("/api/photos/people", headers=auth_headers).json()["error"] == "faces_off"
    on = client.put("/api/photos/faces", json={"enabled": True}, headers=auth_headers).json()
    assert on["enabled"] is True and on["model"] is None and on["running"] is False
    assert client.get("/api/photos/people", headers=auth_headers).json() == {"people": []}
    assert client.get("/api/photos/people/1", headers=auth_headers).json()["total"] == 0
    res = client.put("/api/photos/people/1", json={"name": "X"}, headers=auth_headers)
    assert res.status_code == 404 and res.json()["error"] == "person_not_found"
    off = client.post("/api/photos/faces/forget", headers=auth_headers).json()
    assert off["enabled"] is False

    kid = _login(client, "phkid", "kid")
    assert client.put("/api/photos/faces", json={"enabled": True}, headers=kid).status_code == 403
    assert client.post("/api/photos/faces/forget", headers=kid).status_code == 403
    assert "kids" not in client.get("/api/photos/faces", headers=kid).json()
    kid_view = client.get("/api/photos/overview", headers=kid).json()
    assert kid_view["can_link"] is False and kid_view["can_name"] is False and kid_view["can_album"] is True
    guest = _login(client, "phguest0", "guest")
    assert client.get("/api/photos/invitees", headers=guest).status_code == 403  # names of every account: no
    assert client.get("/api/photos/overview", headers=guest).json()["can_album"] is False


def test_people_routes_name_and_hide(client, auth_headers, lib, model):
    client.put("/api/photos/faces", json={"enabled": True}, headers=auth_headers)
    for t in list(photo_faces._RUN.values()):
        t.join(10)
    people = client.get("/api/photos/people", headers=auth_headers).json()["people"]
    pid = people[0]["person_id"]
    res = client.put(f"/api/photos/people/{pid}", json={"name": "Mum", "hidden": True}, headers=auth_headers).json()
    assert res["name"] == "Mum" and res["hidden"] is True
    assert (
        client.get("/api/photos/people", params={"hidden": True}, headers=auth_headers).json()["people"][0]["name"]
        == "Mum"
    )
    photos = client.get(f"/api/photos/people/{pid}", headers=auth_headers).json()
    assert photos["total"] >= 2
    guest = _login(client, "phguest", "guest")
    assert client.put(f"/api/photos/people/{pid}", json={"name": "Y"}, headers=guest).status_code in (403, 404)
    kid = _login(client, "phkid3", "kid")
    for change in ({"name": "Not Mum"}, {"hidden": False}):
        refused = client.put(f"/api/photos/people/{pid}", json=change, headers=kid)
        assert refused.status_code == 403 and refused.json()["error"] == "faces_guest"
    assert client.get(f"/api/photos/people/{pid}", headers=auth_headers).json()["total"] >= 2
    client.post("/api/photos/faces/forget", headers=auth_headers)


def test_album_routes_and_the_share_link_page(client, auth_headers, lib, monkeypatch):
    from backend import config

    _engine, root = lib
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [os.path.realpath(root)])  # a link serves these only
    made = client.post("/api/photos/shared-albums", json={"title": "Trip"}, headers=auth_headers).json()
    aid = made["id"]
    rome = str(root / "rome.jpg")
    added = client.post(f"/api/photos/shared-albums/{aid}/photos", json={"paths": [rome]}, headers=auth_headers)
    assert added.json()["added"] == [rome]
    assert client.get("/api/photos/shared-albums", headers=auth_headers).json()["albums"][0]["count"] == 1
    assert client.get(f"/api/photos/shared-albums/{aid}", headers=auth_headers).json()["days"][0]["count"] == 1
    assert (
        client.put(f"/api/photos/shared-albums/{aid}", json={"title": "Rome"}, headers=auth_headers).json()["title"]
        == "Rome"
    )
    assert "users" in client.get("/api/photos/invitees", headers=auth_headers).json()
    missing = client.get("/api/photos/shared-albums/nope", headers=auth_headers)
    assert missing.status_code == 404 and missing.json()["error"] == "album_not_found"

    never = client.post(f"/api/photos/shared-albums/{aid}/link", json={"expires_hours": 0}, headers=auth_headers)
    assert never.status_code == 400
    link = client.post(f"/api/photos/shared-albums/{aid}/link", json={}, headers=auth_headers).json()
    assert link["kind"] == "album" and "password_hash" not in link and link["label"] == "Rome"
    assert link["count"] == 1 and link["album_count"] == 1  # R5-8: the maker is told what it shows
    token = link["token"]
    listed = client.get("/api/fs/share-links", headers=auth_headers).json()
    assert any(x["token"] == token and x["kind"] == "album" for x in listed)

    outsider = client.__class__(client.app)  # no session
    info = outsider.get(f"/api/fs/shared/{token}", params={"info": True}).json()
    assert info["kind"] == "album" and info["count"] == 1 and info["is_dir"] is True
    page = outsider.get(f"/api/fs/shared/{token}")
    assert (
        page.status_code == 200
        and "Rome" in page.text
        and "default-src 'none'" in page.headers["content-security-policy"]
    )
    key = page.text.split("?k=")[1].split('"')[0].split("&")[0]
    photo = outsider.get(f"/api/fs/shared/{token}/photo/0", params={"k": key})
    assert photo.status_code == 200 and photo.headers["content-type"].startswith("image/")
    thumb = outsider.get(f"/api/fs/shared/{token}/photo/0", params={"k": key, "thumb": True})
    assert thumb.status_code == 200
    assert outsider.get(f"/api/fs/shared/{token}/photo/0", params={"k": "wrong"}).status_code == 403
    assert outsider.get(f"/api/fs/shared/{token}/photo/5", params={"k": key}).status_code == 404
    assert outsider.get("/api/fs/shared/nope/photo/0", params={"k": key}).status_code == 404

    assert '<html lang="en">' in page.text and "1 photo<" in page.text
    # a link made in German writes the outsiders' page in German, with its plural
    de = client.post(f"/api/photos/shared-albums/{aid}/link", json={"language": "de"}, headers=auth_headers).json()
    de_page = outsider.get(f"/api/fs/shared/{de['token']}").text
    assert '<html lang="de">' in de_page and "1 Foto<" in de_page
    odd = client.post(f"/api/photos/shared-albums/{aid}/link", json={"language": "xx"}, headers=auth_headers).json()
    assert '<html lang="en">' in outsider.get(f"/api/fs/shared/{odd['token']}").text  # the household's (English)

    secret = client.post(
        f"/api/photos/shared-albums/{aid}/link",
        json={"expires_hours": 0, "password": "Dummy-Other-77"},
        headers=auth_headers,
    ).json()
    assert outsider.get(f"/api/fs/shared/{secret['token']}", params={"info": True}).status_code == 401

    removed = client.post(
        f"/api/photos/shared-albums/{aid}/photos/remove", json={"paths": [rome]}, headers=auth_headers
    )
    assert removed.json()["removed"] == [rome]
    assert client.delete(f"/api/photos/shared-albums/{aid}", headers=auth_headers).json() == {"deleted": aid}
    assert outsider.get(f"/api/fs/shared/{token}/photo/0", params={"k": key}).status_code == 404  # its links went
    assert not [x for x in client.get("/api/fs/share-links", headers=auth_headers).json() if x.get("kind") == "album"]
    empty = client.post("/api/photos/shared-albums", json={"title": "Empty"}, headers=auth_headers).json()
    refused = client.post(f"/api/photos/shared-albums/{empty['id']}/link", json={}, headers=auth_headers)
    assert refused.status_code == 400 and refused.json()["error"] == "album_link_empty"  # R5-8: no empty page
    assert not [x for x in client.get("/api/fs/share-links", headers=auth_headers).json() if x.get("kind") == "album"]
    kid = _login(client, "phkid2", "kid")
    mine = client.post("/api/photos/shared-albums", json={"title": "Kid"}, headers=kid).json()
    assert client.post(f"/api/photos/shared-albums/{mine['id']}/link", json={}, headers=kid).status_code == 403


# ---------- who may change people, and what an album link shows (4 Dec re-audit) ----------


def test_a_name_joins_only_a_person_the_namer_can_see(lib, model, monkeypatch):
    """FM-6: a name another person has merges the two only when the namer may see that person;
    otherwise it is a plain rename that tells nothing of the other."""
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    _run_all(model)
    orange = photo_faces.people(SYSTEM)[0]["person_id"]
    photo_faces.name_person(2, "Grandma", "ann")
    hidden_from_me = photo_faces.name_person(orange, "grandma", "ben", lambda other: False)
    assert hidden_from_me == {"person_id": orange, "name": "grandma", "merged": False}
    assert sorted(p["name"] for p in photo_faces.people(SYSTEM)) == ["Grandma", "grandma"]  # still two people
    seen = photo_faces.name_person(orange, "Grandma", "ann", lambda other: other == 2)
    assert seen["merged"] and seen["person_id"] == 2
    assert [p["name"] for p in photo_faces.people(SYSTEM)] == ["Grandma"]


def test_the_person_route_asks_whether_the_namer_sees_the_other(client, auth_headers, lib, model, monkeypatch):
    client.put("/api/photos/faces", json={"enabled": True}, headers=auth_headers)
    for t in list(photo_faces._RUN.values()):
        t.join(10)
    asked = []
    real = photo_faces.name_person

    def spy(pid, name, by, may_join=None):
        asked.append(may_join)
        return real(pid, name, by, may_join)

    monkeypatch.setattr(photo_faces, "name_person", spy)
    pid = client.get("/api/photos/people", headers=auth_headers).json()["people"][0]["person_id"]
    assert client.put(f"/api/photos/people/{pid}", json={"name": "Mum"}, headers=auth_headers).status_code == 200
    assert asked and callable(asked[0]) and asked[0](pid) is True and asked[0](9999) is False
    client.post("/api/photos/faces/forget", headers=auth_headers)


def test_the_write_rule_for_index_paths(monkeypatch):
    from backend import places
    from backend.services import path_access, share_access

    monkeypatch.setattr(places, "homes_root", lambda: "/mnt/user/homes")

    monkeypatch.setattr(
        share_access, "grants_for", lambda u: [("/mnt/user/Family", "read"), ("/mnt/user/Own", "write")]
    )
    ann = _person("ann")
    read, write = path_access.indexed_path_checker(ann), path_access.indexed_path_checker(ann, write=True)
    for path, may_read, may_write in (
        ("/mnt/user/Family/a.jpg", True, False),
        ("/mnt/user/Own/a.jpg", True, True),
        ("/mnt/user/homes/ann/a.jpg", True, True),
        ("/mnt/user/homes/bob/a.jpg", False, False),
        ("/mnt/user/Other/a.jpg", False, False),
    ):
        assert (read(path), write(path)) == (may_read, may_write), path
    limited = AuthenticatedPrincipal(
        {"username": "ann", "role_id": "share_user", "scopes": [], "folders": ["/mnt/user/Own"]}
    )
    assert path_access.indexed_path_checker(limited, write=True)("/mnt/user/Own/a.jpg")
    assert not path_access.indexed_path_checker(limited, write=True)("/mnt/user/homes/ann/a.jpg")


@pytest.fixture
def linked(family, private_is_hidden, monkeypatch):
    """An album ann made and ben was invited to, a link ann made for it, and who may change what."""
    from backend import config
    from backend.services import path_access

    _engine, root = family
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [os.path.realpath(root)])
    monkeypatch.setattr(photo_albums, "link_creator", lambda name: _person(name) if name else None)
    # ann may change everything but "rome copy.jpg" (in a folder she may only read)
    monkeypatch.setattr(
        path_access,
        "indexed_path_checker",
        lambda p, write=False: lambda path: not (write and "rome copy" in path),
    )
    checked = []

    def check(path, principal, write=False, allow_list=False):
        from fastapi import HTTPException

        checked.append((path, principal.username, write))
        if "/secret/" in path:
            raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(path_access, "check_user_path_access", check)
    aid = photo_albums.create(_person("ann"), "Trip", ["ben"], [])["id"]
    return root, aid, {"created_by": "ann", "album_id": aid}, checked


def test_an_album_link_shows_only_the_photos_its_maker_added_and_may_change(linked):
    """FM-3: SEC-30's rule for public links (write), and nothing other invitees added."""
    root, aid, link, _checked = linked
    rome, copy, beach = (str(root / n) for n in ("rome.jpg", "rome copy.jpg", "beach.jpg"))
    photo_albums.add(aid, _person("ann"), [rome, copy])
    photo_albums.add(aid, _person("ben"), [beach])
    assert photo_albums.link_paths(link) == [rome]
    assert photo_albums.link_info("tok", link)["count"] == 1
    assert photo_albums.link_paths({**link, "created_by": "ben"}) == [beach]  # a link by ben: only ben's own
    assert photo_albums.link_paths({**link, "created_by": "cat"}) == []  # not invited


def test_an_album_links_photo_is_its_real_file_checked_like_any_other(linked, tmp_path, monkeypatch):
    """SE-2: the photo a visitor opens is followed to its real file, checked with the normal
    file-access rule (write), and never comes from outside the folders or an encrypted folder."""
    from backend import fsutil

    root, aid, link, checked = linked
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    _photo(outside / "x.jpg")
    os.symlink(outside / "x.jpg", root / "escape.jpg")
    os.symlink(root / "secret" / "diary.jpg", root / "peek.jpg")
    (root / "vault").mkdir()
    _photo(root / "vault" / "v.jpg")
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", os.path.realpath(root / "vault"))
    rome = str(root / "rome.jpg")
    photo_albums.add(
        aid, _person("ann"), [rome, str(root / "escape.jpg"), str(root / "peek.jpg"), str(root / "vault" / "v.jpg")]
    )
    assert len(photo_albums.link_paths(link)) == 4
    assert photo_albums.link_photo(link, 0) == os.path.realpath(rome)
    assert checked[-1] == (os.path.realpath(rome), "ann", True)
    assert photo_albums.link_photo(link, 1) is None  # leads out of the folders
    assert photo_albums.link_photo(link, 2) is None  # leads into a folder the maker may not open
    assert checked[-1][0] == os.path.realpath(root / "secret" / "diary.jpg")
    assert photo_albums.link_photo(link, 3) is None  # an open encrypted folder
    assert photo_albums.link_photo(link, 4) is None and photo_albums.link_photo(link, -1) is None
    assert photo_albums.link_photo({**link, "created_by": ""}, 0) is None


def test_an_admins_link_never_opens_another_persons_own_cloud(family, private_is_hidden, monkeypatch):
    from backend import config
    from backend.services import remote_meta

    _engine, root = family
    bob_cloud = os.path.join(remote_meta.remotes_root(), remote_meta.PEOPLE, "bob", "Pictures", "b.jpg")
    os.makedirs(os.path.dirname(bob_cloud), exist_ok=True)
    try:
        _photo(bob_cloud)
        monkeypatch.setattr(
            config, "ALLOWED_BROWSE_ROOTS", [os.path.realpath(root), os.path.realpath(remote_meta.remotes_root())]
        )
        admin = _person("root", role="superadmin", scopes=["*"])
        monkeypatch.setattr(photo_albums, "link_creator", lambda name: admin)
        aid = photo_albums.create(admin, "Admin's", [], [])["id"]
        photo_albums.add(aid, admin, [str(root / "rome.jpg"), bob_cloud])
        link = {"created_by": "root", "album_id": aid}
        assert photo_albums.link_paths(link) == [str(root / "rome.jpg"), bob_cloud]
        assert photo_albums.link_photo(link, 0) == os.path.realpath(root / "rome.jpg")
        assert photo_albums.link_photo(link, 1) is None
    finally:
        shutil.rmtree(os.path.join(remote_meta.remotes_root(), remote_meta.PEOPLE, "bob"), ignore_errors=True)


def test_a_page_opened_earlier_keeps_its_photos_after_someone_else_opens_the_link(monkeypatch):
    """FM-10: a new key is made when the newest is half used, and earlier keys stay good until they end."""
    photo_albums._VIEW_KEYS.clear()
    now = [1_000_000.0]
    monkeypatch.setattr(photo_albums.time, "time", lambda: now[0])
    grandma = photo_albums.mint_view_key("tok")
    now[0] += photo_albums.VIEW_KEY_S / 2 + 60
    aunt = photo_albums.mint_view_key("tok")
    assert aunt != grandma
    assert photo_albums.view_key_ok("tok", grandma) and photo_albums.view_key_ok("tok", aunt)
    now[0] += photo_albums.VIEW_KEY_S / 2  # grandma's key ends 6 hours after her visit
    assert not photo_albums.view_key_ok("tok", grandma) and photo_albums.view_key_ok("tok", aunt)
    for _ in range(10):
        now[0] += photo_albums.VIEW_KEY_S / 2 + 1
        photo_albums.mint_view_key("tok")
    assert len(photo_albums._VIEW_KEYS["tok"]) <= photo_albums.MAX_VIEW_KEYS
    photo_albums._VIEW_KEYS.clear()


# ---------- 5 Dec audit: forgetting mid-batch, nothing loaded for nothing, link thumbnails, deleted accounts ----------


def _faces_in(engine, folder=None):
    conn = engine._get_conn()
    try:
        if folder is None:
            return conn.execute("SELECT COUNT(*) FROM photo_faces").fetchone()[0]
        return conn.execute(
            "SELECT COUNT(*) FROM photo_faces pf JOIN indexed_files f ON f.file_id = pf.file_id "
            "WHERE f.canonical_path LIKE ?",
            (str(folder) + "/%",),
        ).fetchone()[0]
    finally:
        conn.close()


def test_forget_everything_during_a_batch_keeps_no_face(lib, monkeypatch):
    engine, _root = lib
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)

    class Racy(ColourModel):
        def faces(self, image):
            if self.read == 1:
                photo_faces.forget_all()  # an administrator presses Forget everything meanwhile
            return super().faces(image)

    assert photo_faces.run_batch(Racy(), limit=16) == 5  # read, but nothing kept
    assert photo_faces.settings()["enabled"] is False and photo_faces.generation() == 1
    assert photo_faces._counts() == {"scanned": 0, "faces": 0, "people": 0}
    assert _faces_in(engine) == 0


def test_a_kid_taken_back_during_a_batch_keeps_no_kid_face(lib, a_kid, monkeypatch):
    engine, root = lib
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, ["kiddo"])

    class Racy(ColourModel):
        def faces(self, image):
            if self.read == 1:
                photo_faces.save_settings(None, [])  # the allowance is taken back meanwhile
            return super().faces(image)

    photo_faces.run_batch(Racy(), limit=16)
    assert _faces_in(engine, root / "kid") == 0
    assert photo_faces.settings() == {"enabled": True, "kids_allowed": []}
    _run_all(ColourModel())  # the next batches read the others again, never the kid's
    assert _faces_in(engine, root / "kid") == 0 and _faces_in(engine) == 4


def test_a_stopped_reader_after_forgetting_counts_nothing_kept(lib, monkeypatch):
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)

    class Stops(ColourModel):
        def faces(self, image):
            if self.read == 1:
                photo_faces.forget_all()
                self.read += 1
                raise face_model.ReaderGone("stopped")
            return super().faces(image)

    with pytest.raises(face_model.ReaderGone) as e:
        photo_faces.run_batch(Stops(), limit=16)
    assert e.value.stored == 0


def test_nothing_is_loaded_when_no_photo_waits(lib, model, monkeypatch):
    from backend.services import face_fetch

    real_start = photo_faces.start
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    monkeypatch.setattr(photo_faces, "start", real_start)
    assert photo_faces.pending(model.name)  # nothing was read yet
    assert not photo_faces.pending(None)
    _run_all(model)
    assert not photo_faces.pending(model.name)
    face_model.register(None)
    loads = []

    def fake_load():
        loads.append(1)
        m = ColourModel()
        face_model.register(m)
        return m

    monkeypatch.setattr(face_fetch, "model_name", lambda: ColourModel.name)
    monkeypatch.setattr(face_fetch, "load", fake_load)
    monkeypatch.setattr(face_fetch, "unload", lambda: face_model.register(None))
    photo_faces._worker("faces")
    photo_faces._worker("faces")
    assert loads == []  # no file hashed, no reader started
    assert photo_faces.start() is False and not photo_faces.running()  # no thread either

    engine, root = lib
    _photo(root / "new.jpg", taken="2024:01:01 10:00:00", gps=False, color=(30, 200, 30))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    assert photo_faces.pending(ColourModel.name)
    photo_faces._worker("faces")
    assert loads == [1]  # one photo waited: loaded once, then nothing waits
    assert not photo_faces.pending(ColourModel.name)


def test_pending_before_any_face_was_read_and_with_an_unreadable_index(lib, a_kid, monkeypatch):
    import sqlite3

    assert photo_faces.pending("never-ran")  # no face tables yet: every photo waits
    photo_faces.save_settings(None, [])
    assert photo_faces.pending("never-ran")  # the kid's photo is left out, the others wait

    class Broken:
        def execute(self, *a):
            raise sqlite3.OperationalError("busy")

        def close(self):
            pass

    monkeypatch.setattr(photo_index, "_conn", lambda engine: Broken())
    assert photo_faces.pending("never-ran") is False
    assert photo_index.thumb_of("/x.jpg") is None
    monkeypatch.setattr(photo_index, "_conn", lambda engine: None)
    assert photo_faces.pending("never-ran") is False
    assert photo_index.thumb_of("/x.jpg") is None


def test_an_album_links_grid_comes_from_the_index_and_wakes_no_drive(linked, monkeypatch):
    """The page's small pictures are the index's: no real file is resolved, stat'ed or decoded."""
    from backend import fsutil
    from backend.services import photo_screen

    root, aid, link, checked = linked
    rome = str(root / "rome.jpg")
    photo_albums.add(aid, _person("ann"), [rome, str(root / "secret" / "x.jpg")])

    def no_disk(*a, **k):
        raise AssertionError("a drive was touched")

    monkeypatch.setattr(photo_screen, "copy", no_disk)
    monkeypatch.setattr(fsutil, "resolve_within", no_disk)
    small = photo_albums.link_thumb(link, 0)
    assert small and small[:4] == b"RIFF" and checked == []
    assert photo_albums.link_thumb(link, 1) is None and photo_albums.link_thumb(link, -1) is None
    monkeypatch.setattr(photo_index, "thumb_of", lambda path: None)
    assert photo_albums.link_thumb(link, 0) is None  # the index has no picture of it


def test_an_album_links_grid_leaves_out_encrypted_folders_and_others_clouds(linked, monkeypatch):
    from backend import fsutil
    from backend.services import remote_meta

    root, aid, link, _checked = linked
    photo_albums.add(aid, _person("ann"), [str(root / "rome.jpg")])
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", str(root))
    assert photo_albums.link_thumb(link, 0) is None
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", "/nowhere")
    monkeypatch.setattr(remote_meta, "others_personal", lambda path, user: True)
    assert photo_albums.link_thumb(link, 0) is None


def test_the_link_photo_route_serves_the_index_thumbnail(client, auth_headers, lib, monkeypatch):
    from backend import config
    from backend.services import photo_screen

    _engine, root = lib
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [os.path.realpath(root)])
    aid = client.post("/api/photos/shared-albums", json={"title": "Trip"}, headers=auth_headers).json()["id"]
    client.post(
        f"/api/photos/shared-albums/{aid}/photos", json={"paths": [str(root / "rome.jpg")]}, headers=auth_headers
    )
    token = client.post(f"/api/photos/shared-albums/{aid}/link", json={}, headers=auth_headers).json()["token"]
    outsider = client.__class__(client.app)
    page = outsider.get(f"/api/fs/shared/{token}")
    key = page.text.split("?k=")[1].split('"')[0].split("&")[0]
    decoded = []
    monkeypatch.setattr(photo_screen, "copy", lambda *a, **k: decoded.append(a) or None)
    thumb = outsider.get(f"/api/fs/shared/{token}/photo/0", params={"k": key, "thumb": True})
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/webp" and decoded == []
    monkeypatch.setattr(photo_index, "thumb_of", lambda path: None)
    assert outsider.get(f"/api/fs/shared/{token}/photo/0", params={"k": key, "thumb": True}).status_code == 404
    monkeypatch.setattr(photo_index, "thumb_of", lambda path: b"\xff\xd8jpeg")
    old = outsider.get(f"/api/fs/shared/{token}/photo/0", params={"k": key, "thumb": True})
    assert old.status_code == 200 and old.headers["content-type"] == "image/jpeg"


def test_a_deleted_persons_albums_go_and_a_new_account_with_the_name_inherits_none(
    family, private_is_hidden, monkeypatch
):
    from backend.services import share_link_owners

    _engine, root = family
    ann, ben = _person("ann"), _person("ben")
    christmas = photo_albums.create(ben, "Christmas", ["ann"], [])["id"]
    summer = photo_albums.create(ann, "Summer", ["ben", "cat"], [])["id"]
    rome, beach = str(root / "rome.jpg"), str(root / "beach.jpg")
    photo_albums.add(christmas, ann, [rome])
    photo_albums.add(summer, ben, [beach])
    photo_albums.add(summer, ann, [rome])
    dropped = []
    monkeypatch.setattr(share_link_owners, "delete_album_links", lambda ids: dropped.append(list(ids)) or 0)
    from backend.api import auth as auth_api

    auth_api._forget_name_grants("Ben")
    assert dropped == [[christmas]]
    assert photo_albums.mine(ben) == []  # a new "ben" sees neither album
    with pytest.raises(photo_albums.Refused):
        photo_albums.view(christmas, ann)
    kept = photo_albums._load()[summer]
    assert kept["users"] == ["cat"]
    assert {i["path"]: i["added_by"] for i in kept["items"]} == {beach: "", rome: "ann"}
    with pytest.raises(photo_albums.Refused):
        photo_albums.remove(summer, ben, [beach])  # the new ben is not invited
    photo_albums.update(summer, ann, None, ["ben"], None)  # invited again by name: still not his photo
    assert photo_albums.remove(summer, ben, [beach])["removed"] == []
    assert photo_albums.link_paths({"created_by": "ben", "album_id": summer}) == []
    assert photo_albums.forget_person("ben") == [] and photo_albums.forget_person("") == []


def test_deleting_album_links_by_album(tmp_path, monkeypatch):
    import json

    from backend.services import share_link_owners

    path = tmp_path / "shared_links.json"
    path.write_text(
        json.dumps(
            {
                "a": {"kind": "album", "album_id": "x1", "created_by": "root"},
                "b": {"kind": "album", "album_id": "x2", "created_by": "root"},
                "c": {"kind": "download", "album_id": "x1", "path": "/tmp/f"},
            }
        )
    )
    monkeypatch.setattr(share_link_owners, "links_file", lambda: str(path))
    assert share_link_owners.delete_album_links([]) == 0
    assert share_link_owners.delete_album_links(["x1"]) == 1
    assert set(json.loads(path.read_text())) == {"b", "c"}


def test_faces_no_person_fits_once_full_are_not_compared_again(lib, monkeypatch):
    engine, root = lib
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    monkeypatch.setattr(photo_faces, "MAX_PEOPLE", 1)
    photo_faces.save_settings(True, None)
    _run_all(ColourModel())
    st = photo_faces.status(admin=True)
    assert st["people"] == 1 and st["faces"] == 5  # the blue face fits nobody and stays loose
    _photo(root / "new.jpg", taken="2024:01:01 10:00:00", gps=False, color=(200, 120, 40))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    unpacked = []
    real = photo_faces.unpack
    monkeypatch.setattr(photo_faces, "unpack", lambda blob: unpacked.append(1) or real(blob))
    assert photo_faces.run_batch(ColourModel(), limit=16) == 1
    assert len(unpacked) == 2  # the one person and the new face: the old loose face is not read again
    orange = photo_faces.people(SYSTEM)[0]
    assert orange["count"] == 5  # the new orange photo joined the person
    assert photo_faces._write(lambda c: photo_faces.group(c, ColourModel(), 10**9)) == 0


def test_a_map_square_of_zero_or_less_is_clamped(client, auth_headers, lib):
    for cell in (0.0, -1.0):
        assert photo_library.album(SYSTEM, "cell", "1:1", 0, 10, cell)["total"] == 0
    key = photo_library.map_points(SYSTEM, 0.1)["points"][0]["key"]
    assert photo_library.album(SYSTEM, "cell", key, 0, 10, 0.0)["total"] == 2  # as a 0.1 degree square
    res = client.get("/api/photos/album", params={"kind": "cell", "key": "1:1", "cell": 0}, headers=auth_headers)
    assert res.status_code == 200 and res.json()["total"] == 0


# ---------- the viewer's Details: the albums that hold a photo (polish-b) ----------


def test_a_photo_names_only_the_albums_its_viewer_sees(family, private_is_hidden):
    _engine, root = family
    ann, ben, cat, dan = (_person(n) for n in ("ann", "ben", "cat", "dan"))
    admin = _person("root", role="superadmin", scopes=["*"])
    rome, diary = str(root / "rome.jpg"), str(root / "secret" / "diary.jpg")
    zoo = photo_albums.create(ann, "zoo trip", ["ben"], [])["id"]
    autumn = photo_albums.create(ann, "Autumn", [], ["kids"])["id"]
    mine = photo_albums.create(cat, "Cat's own", [], [])["id"]
    for aid, who in ((zoo, ann), (autumn, ann), (mine, cat)):
        photo_albums.add(aid, who, [rome])
    photo_albums.add(zoo, ann, [diary])

    names = lambda who, p=rome: [a["title"] for a in photo_albums.holding(p, who)]  # noqa: E731
    assert names(ann) == ["Autumn", "zoo trip"]  # by title, whatever its case
    assert names(ben) == ["zoo trip"]  # invited to one only
    assert names(dan) == ["Autumn"]  # invited through the kids group
    assert names(cat) == ["Cat's own"]  # cat's private album shows to cat alone
    assert names(admin) == []  # an administrator sees no one's private albums here
    assert photo_albums.holding(rome, ann)[0] == {"id": autumn, "title": "Autumn"}
    assert names(ann, diary) == ["zoo trip"] and names(ben, diary) == []  # ben may not open the diary
    assert names(ann, str(root / "beach.jpg")) == []  # in no album
    assert names(ann, "/x/../" + os.path.basename(rome)) == [] and names(ann, "") == []  # not a clean path


def test_the_route_answers_for_the_person_asking(client, auth_headers, lib, monkeypatch):
    _engine, root = lib
    rome = str(root / "rome.jpg")
    aid = client.post("/api/photos/shared-albums", json={"title": "Trip"}, headers=auth_headers).json()["id"]
    client.post(f"/api/photos/shared-albums/{aid}/photos", json={"paths": [rome]}, headers=auth_headers)
    got = client.get("/api/photos/in-albums", params={"path": rome}, headers=auth_headers)
    assert got.status_code == 200 and got.json() == {"albums": [{"id": aid, "title": "Trip"}]}
    assert client.get(
        "/api/photos/in-albums", params={"path": str(root / "beach.jpg")}, headers=auth_headers
    ).json() == {"albums": []}
    assert client.get("/api/photos/in-albums", headers=auth_headers).status_code == 422


# ---------- A11-PERF-2 and -7: the library kept for its later pages; face reading's pass ----------


def test_later_pages_of_the_library_come_from_the_one_read_for_the_first(lib, monkeypatch):
    engine, root = lib
    sam = _person("sam", role="admin", scopes=("*",))
    reads = []
    real = photo_library.mine
    monkeypatch.setattr(photo_library, "mine", lambda principal, *a, **k: reads.append(1) or real(principal, *a, **k))
    first = photo_library.timeline(sam, 0, 2)
    assert first["total"] == 5 and len(reads) == 1
    rest = photo_library.timeline(sam, 2, 50)
    oldest = photo_library.timeline(sam, 2, 50, oldest=True)
    assert len(reads) == 1  # the later pages, either way round, read nothing again
    assert len(_paths(rest)) == 3 and set(_paths(rest)) | set(_paths(first)) == set(_paths(oldest)) | set(
        _paths(photo_library.timeline(sam, 0, 2, oldest=True))
    )
    assert len(reads) == 2  # a first page is always read afresh
    alex = _person("alex", role="admin", scopes=("*",))
    photo_library.timeline(alex, 2, 50)
    assert len(reads) == 3  # someone else has a library of their own
    _photo(root / "new.jpg", taken="2024:01:01 10:00:00", gps=False)
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    assert photo_library.timeline(sam, 2, 50)["total"] == 6 and len(reads) == 4  # the index changed
    photo_library.forget_snapshots()
    assert not photo_library._SNAPSHOTS


def test_a_face_pass_reads_on_below_the_batch_before(lib, model, monkeypatch):
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    walk = {"after": None, "tidied": False}
    tidied = []
    real_tidy = photo_faces._tidy
    monkeypatch.setattr(photo_faces, "_tidy", lambda conn: tidied.append(1) or real_tidy(conn))
    total = 0
    while read := photo_faces.run_batch(model, limit=2, walk=walk):
        total += read
        assert walk["after"] is not None
    assert total == 5 and len(tidied) == 1  # people tidied once for the pass, not per batch
    assert photo_faces.run_batch(model, limit=2) == 0 and not photo_faces.pending(model.name)


def test_the_photos_to_read_are_asked_through_the_write_lock_when_the_index_cannot(lib, model, monkeypatch):
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    monkeypatch.setattr(photo_index, "_conn", lambda engine: None)
    assert photo_faces.run_batch(model, limit=16) == 5
