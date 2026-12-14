"""More Photos memories (services/photo_memories.py): a month with many photos at one place, a named
person's birthday (only when the household set it) and themed sets from Kib's labels, all read from
the index as the person: another person's private photo never counts or shows, and no file is read."""

import datetime
import gzip
import io
import os

import pytest
from PIL import Image

from backend.auth import AuthenticatedPrincipal
from backend.services import (
    face_model,
    photo_faces,
    photo_index,
    photo_memories,
    photo_place,
    rag_standby,
    sleep_wait,
)
from backend.services.rag_engine import RagSearchEngine

TODAY = datetime.date(2024, 12, 14)
RED = (200, 40, 40)  # Sam's face, as the stand-in model reads it


def _photo(path, taken, gps=False, color=(60, 160, 60)):
    img = Image.new("RGB", (32, 24), color)
    exif = Image.Exif()
    exif[0x0132] = taken
    exif.get_ifd(0x8769)[0x9003] = taken
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2], g[3], g[4] = "N", (41.0, 54.0, 7.2), "E", (12.0, 29.0, 0.0)
    img.save(path, "JPEG", exif=exif, quality=95)


class ColourModel:
    """One face per photo, its vector the photo's colour: photos of one colour are one person."""

    name = "test-colour"
    threshold = 0.999

    def faces(self, image):
        r, g, b = Image.open(io.BytesIO(image)).convert("RGB").resize((1, 1)).getpixel((0, 0))
        return [face_model.Face(box=(0.25, 0.2, 0.5, 0.6), score=0.9, vector=[r + 1.0, g + 1.0, b + 1.0])]


def _person(name):
    return AuthenticatedPrincipal({"username": name, "role_id": "share_user", "scopes": ["shares:read"]})


@pytest.fixture
def lib(tmp_path, monkeypatch, search_as_system):
    places = tmp_path / "places.tsv.gz"
    with gzip.open(places, "wt", encoding="utf-8") as fh:
        fh.write("Rome\tLazio\tItaly\t41.89193\t12.51133\n")
    photo_place.use_places(str(places))
    root = tmp_path / "photos"
    for d in ("garden", "walks", "winter", "party", "secret"):
        (root / d).mkdir(parents=True)
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    for n in range(20):  # a June at one place
        _photo(root / "garden" / f"g{n}.jpg", f"2024:06:{n + 1:02d} 10:00:00", gps=True)
    for n in range(8):  # labelled "outdoor" by their names, in a northern winter
        _photo(root / "walks" / f"outdoor_{n}.jpg", f"2022:01:{n + 1:02d} 10:00:00", color=(150, 150, 160))
    for n in range(8):
        _photo(root / "winter" / f"snow_{n}.jpg", f"2021:02:{n + 1:02d} 10:00:00", color=(240, 240, 250))
    for n in range(3):  # Sam's ninth birthday
        _photo(root / "party" / f"p{n}.jpg", f"2020:03:14 1{n}:00:00", color=RED)
    _photo(root / "party" / "later.jpg", "2020:03:20 10:00:00", color=RED)
    for n in range(25):  # only ann may open these: a July in Rome, and Sam's tenth birthday
        _photo(root / "secret" / f"s{n}.jpg", f"2023:07:{n + 1:02d} 10:00:00", gps=True, color=(30, 30, 200))
    for n in range(3):
        _photo(root / "secret" / f"b{n}.jpg", f"2021:03:14 1{n}:00:00", color=RED)
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    monkeypatch.setattr(type(engine), "_build_rbac_clause", staticmethod(lambda p, a="f": ("1=1", [])))

    def checker(principal):
        who = getattr(principal, "username", None)
        return lambda path: who in (None, "ann") or "/secret/" not in path

    monkeypatch.setattr(type(engine), "_post_rbac_checker", staticmethod(checker))
    yield engine, root
    engine.close()
    photo_place.use_places(None)


@pytest.fixture
def sam(lib, monkeypatch):
    """Faces read, and the red person named Sam by the household."""
    model = ColourModel()
    face_model.register(model)
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    while photo_faces.run_batch(model, limit=50):
        pass
    red = next(p for p in photo_faces.people(None) if p["count"] == 7)
    photo_faces.name_person(red["person_id"], "Sam", "ann")
    yield red["person_id"]
    face_model.register(None)


def _kinds(found):
    return [(m["kind"], m["key"], m["count"]) for m in found]


def test_the_memories_come_from_the_index_and_the_person_sees_only_theirs(lib, sam):
    _engine, root = lib
    photo_faces.set_birthday(sam, "2011-03-14")
    for d in ("garden", "walks", "winter", "party", "secret"):  # no photo is read for them
        for name in os.listdir(root / d):
            os.remove(root / d / name)
    ben = photo_memories.memories(_person("ben"), TODAY)
    assert _kinds(ben) == [
        ("place", "place:2024-06:Rome", 20),
        ("birthday", f"birthday:{sam}:2020", 3),
        ("theme", "theme:winter_walks:2022", 8),
        ("theme", "theme:snow_days:2021", 8),
    ]
    garden, birthday = ben[0], ben[1]
    assert (garden["place"], garden["month"], garden["year"]) == ("Rome", "2024-06", 2024)
    assert garden["cover"] and garden["edge"] == 32  # the small picture's long side (its address)
    assert (birthday["name"], birthday["age"], birthday["year"]) == ("Sam", 9, 2020)
    ann = photo_memories.memories(_person("ann"), TODAY)
    assert _kinds(ann)[:3] == [
        ("place", "place:2024-06:Rome", 20),
        ("place", "place:2023-07:Rome", 25),  # her own July: never ben's
        ("birthday", f"birthday:{sam}:2021", 3),
    ]
    assert ann[2]["age"] == 10


def test_a_memorys_photos_are_read_again_as_the_person(lib, sam):
    _engine, root = lib
    photo_faces.set_birthday(sam, "03-14")  # no year: "Sam's birthday"
    ben, ann = _person("ben"), _person("ann")
    page = photo_memories.photos(ben, "place:2024-06:Rome", TODAY, 0, 5)
    assert page["key"] == "place:2024-06:Rome" and page["total"] == 20 and page["next_offset"] == 5
    assert photo_memories.photos(ben, "place:2023-07:Rome", TODAY)["total"] == 0  # ann's private July
    assert photo_memories.photos(ann, "place:2023-07:Rome", TODAY)["total"] == 25
    assert photo_memories.photos(ben, f"birthday:{sam}:2021", TODAY)["total"] == 0
    days = photo_memories.photos(ben, f"birthday:{sam}:2020", TODAY)["days"]
    assert {i["path"] for d in days for i in d["items"]} == {str(root / "party" / f"p{n}.jpg") for n in range(3)}
    assert photo_memories.photos(ben, "theme:winter_walks:2022", TODAY)["total"] == 8
    assert photo_memories.photos(ben, "birthday:999:2020", TODAY)["total"] == 0
    assert photo_memories.memories(ben, TODAY)[1]["age"] is None
    for bad in ("", "place:June:Rome", "theme:parties:2020", "birthday:sam:2020", "trip:2024-06"):
        with pytest.raises(ValueError):
            photo_memories.photos(ben, bad, TODAY)


def test_a_birthday_memory_needs_a_name_and_a_birthday_and_follows_hiding(lib, sam):
    ben = _person("ben")
    assert [m["kind"] for m in photo_memories.memories(ben, TODAY)].count("birthday") == 0  # none set: none guessed
    photo_faces.set_birthday(sam, "2011-03-14")
    assert [m["kind"] for m in photo_memories.memories(ben, TODAY, {sam})].count("birthday") == 0  # hidden by ben
    photo_faces.hide_person(sam, True)  # hidden for the household
    assert [m["kind"] for m in photo_memories.memories(ben, TODAY)].count("birthday") == 0
    photo_faces.hide_person(sam, False)
    photo_faces.name_person(sam, "", "ann")  # no name: no birthday memory
    assert [m["kind"] for m in photo_memories.memories(ben, TODAY)].count("birthday") == 0
    photo_faces.name_person(sam, "Sam", "ann")
    photo_faces.save_settings(False, None)  # people in photos off
    assert [m["kind"] for m in photo_memories.memories(ben, TODAY)].count("birthday") == 0


def test_a_memory_is_of_the_past(lib):
    recent = photo_memories.memories(None, datetime.date(2024, 7, 10))
    assert "place:2024-06:Rome" not in [m["key"] for m in recent]  # its newest photo is ten days old
    assert "place:2024-06:Rome" in [m["key"] for m in photo_memories.memories(None, datetime.date(2024, 8, 1))]


def test_a_winter_follows_the_hemisphere_and_a_december_counts_for_the_new_year():
    def row(day, lat=None, tags='["outdoor"]'):
        ts = datetime.datetime(*day, 12, tzinfo=datetime.UTC).timestamp()
        return (1, ts, {"scene_tags_json": tags, "gps_lat": lat})

    year = photo_memories._theme_year
    assert year("winter_walks", row((2021, 12, 20))) == 2022
    assert year("winter_walks", row((2022, 2, 1))) == 2022
    assert year("winter_walks", row((2022, 7, 1))) is None
    assert year("winter_walks", row((2022, 7, 1), lat=-33.9)) == 2022  # a southern July
    assert year("winter_walks", row((2022, 1, 1), lat=-33.9)) is None
    assert year("winter_walks", row((2022, 1, 1), tags='["indoor"]')) is None
    assert year("sunsets", row((2022, 7, 1), tags='["sunset"]')) == 2022


def test_birthdays_are_real_days_and_follow_the_person(lib, sam):
    for good in ("2011-03-14", "03-14", "02-29", "2012-02-29", ""):
        assert photo_faces.birthday_of(good) == good
    for bad in ("2011-02-29", "2011-13-01", "1700-01-01", "14-03", "March 14", "2011-3-14", "abc-de-fg"):
        with pytest.raises(ValueError):
            photo_faces.birthday_of(bad)
    assert photo_faces.set_birthday(sam, "2011-03-14") == {
        "person_id": sam,
        "name": "Sam",
        "merged": False,
        "birthday": "2011-03-14",
    }
    assert {p["name"]: p["birthday"] for p in photo_faces.people(None)}["Sam"] == "2011-03-14"
    with pytest.raises(KeyError):
        photo_faces.set_birthday(9999, "03-14")
    other = next(p["person_id"] for p in photo_faces.people(None) if p["person_id"] != sam)
    photo_faces.set_birthday(other, "05-01")
    kept = photo_faces.name_person(other, "sam", "ben")  # put together: the first one's birthday stays
    assert kept["merged"] and photo_faces.birthdays() == {sam: "2011-03-14"}
    assert photo_faces.set_birthday(sam, "")["birthday"] == "" and photo_faces.birthdays() == {}
    photo_faces.set_birthday(sam, "03-14")
    photo_faces.forget_all()
    assert photo_faces.birthdays() == {}


def test_a_birthday_comes_along_when_the_other_had_none(lib, sam):
    other = next(p["person_id"] for p in photo_faces.people(None) if p["person_id"] != sam)
    photo_faces.set_birthday(other, "05-01")
    photo_faces.name_person(other, "Sam", "ben")
    assert photo_faces.birthdays() == {sam: "05-01"}


def test_no_index_or_no_faces_means_no_birthdays(tmp_path, monkeypatch, search_as_system):
    engine = RagSearchEngine(db_path=str(tmp_path / "none.db"))
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    assert photo_faces.birthdays() == {}
    assert photo_memories.memories(None, TODAY) == []


def _login(client, username, role_id):
    from backend.users_db import create_user

    create_user(username, username.title(), "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_the_memory_routes(client, auth_headers, lib, sam):
    found = client.get("/api/photos/memories", params={"date": "2024-12-14"}, headers=auth_headers).json()
    keys = [m["key"] for m in found["memories"]]
    assert "place:2024-06:Rome" in keys and "theme:snow_days:2021" in keys
    assert client.get("/api/photos/memories", params={"date": "June"}, headers=auth_headers).status_code == 400
    page = client.get(
        "/api/photos/memories/photos", params={"key": "theme:snow_days:2021", "limit": 3}, headers=auth_headers
    ).json()
    assert page["total"] == 8 and page["next_offset"] == 3
    bad = client.get("/api/photos/memories/photos", params={"key": "nothing"}, headers=auth_headers)
    assert bad.status_code == 400
    put = client.put(f"/api/photos/people/{sam}", json={"birthday": "2011-03-14"}, headers=auth_headers).json()
    assert put == {"person_id": sam, "name": "Sam", "merged": False, "birthday": "2011-03-14"}
    found = client.get("/api/photos/memories", params={"date": "2024-12-14"}, headers=auth_headers).json()
    assert any(m["key"] == f"birthday:{sam}:2020" for m in found["memories"])  # ann's folder is not theirs
    refused = client.put(
        f"/api/photos/people/{sam}", json={"name": "Bo", "birthday": "2011-02-30"}, headers=auth_headers
    )
    assert refused.status_code == 400 and photo_faces.people(None)[0]["name"] == "Sam"  # nothing changed
    kid = _login(client, "memkid", "kid")
    assert client.put(f"/api/photos/people/{sam}", json={"birthday": ""}, headers=kid).status_code == 403
    client.put("/api/photos/settings/me", json={"memories": False}, headers=auth_headers)
    assert client.get("/api/photos/memories", headers=auth_headers).json() == {"memories": []}
    client.put("/api/photos/settings/me", json={"memories": True}, headers=auth_headers)
