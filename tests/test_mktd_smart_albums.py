"""Photos' smart albums (mkt-d): saved searches that fill themselves. The rules are read against the
asking person's own library each time (only photos they may open), nothing is copied or kept but the
rules, and deleting an album never touches a photo."""

import gzip
import os

import pytest
from PIL import Image

from backend.auth import AuthenticatedPrincipal
from backend.services import (
    index_stamp,
    kib_favorites,
    people_groups,
    photo_faces,
    photo_index,
    photo_library,
    photo_place,
    photo_smart_albums,
    rag_standby,
    sleep_wait,
)
from backend.services.rag_engine import RagSearchEngine

sa = photo_smart_albums


def _photo(path, taken, gps=False, color=(200, 120, 40)):
    img = Image.new("RGB", (64, 48), color)
    exif = Image.Exif()
    exif[0x0132] = taken
    exif.get_ifd(0x8769)[0x9003] = taken
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2], g[3], g[4] = "N", (41.0, 54.0, 7.2), "E", (12.0, 29.0, 0.0)
    img.save(path, "JPEG", exif=exif, quality=90)
    return str(path)


@pytest.fixture
def lib(tmp_path, monkeypatch, search_as_system):
    places = tmp_path / "places.tsv.gz"
    with gzip.open(places, "wt", encoding="utf-8") as fh:
        fh.write("Rome\tLazio\tItaly\t41.89193\t12.51133\n")
    photo_place.use_places(str(places))
    root = tmp_path / "photos"
    (root / "secret").mkdir(parents=True)
    (root / "trip").mkdir()
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    _photo(root / "trip" / "rome.jpg", "2025:06:01 10:00:00", gps=True)
    _photo(root / "trip" / "forum.jpg", "2025:06:02 10:00:00", gps=True, color=(20, 120, 40))
    _photo(root / "beach.jpg", "2024:08:01 10:00:00", color=(10, 90, 250))
    _photo(root / "secret" / "diary.jpg", "2025:03:01 09:00:00", color=(90, 20, 40))
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    conn = engine._get_conn()
    conn.execute(
        "UPDATE photo_assets SET scene_tags_json = '[\"Dog\"]', camera_make = 'Canon', camera_model = 'EOS R6' "
        "WHERE file_id IN (SELECT file_id FROM indexed_files WHERE file_name IN ('beach.jpg', 'diary.jpg'))"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    # everyone may open every photo but the secret folder, which only ann (and Kiboto) may
    monkeypatch.setattr(type(engine), "_build_rbac_clause", staticmethod(lambda p, a="f": ("1=1", [])))
    monkeypatch.setattr(
        type(engine),
        "_post_rbac_checker",
        staticmethod(lambda p: lambda path: getattr(p, "username", None) in (None, "ann") or "/secret/" not in path),
    )
    monkeypatch.setattr(
        "backend.users_db.list_users",
        lambda: [{"username": n, "status": "active", "display_name": n.title()} for n in ("ann", "ben", "kim")],
    )
    monkeypatch.setattr(people_groups, "list_groups", lambda: {"kids": ["kim"]})
    monkeypatch.setattr(people_groups, "groups_of", lambda u, groups=None: ["kids"] if u == "kim" else [])
    monkeypatch.setattr(kib_favorites, "load", lambda principal: [])
    sa.forget_cards()
    photo_library.forget_snapshots()
    yield engine, root
    photo_place.use_places(None)
    engine.close()


def _person(name, role="share_user"):
    return AuthenticatedPrincipal({"username": name, "role_id": role, "scopes": ["shares:read", "shares:user_write"]})


def _names(answer):
    return sorted(os.path.basename(i["path"]) for d in answer["days"] for i in d["items"])


ANN, BEN, KIM = _person("ann"), _person("ben"), _person("kim", "kid")


# ---------- rules ----------


def test_rules_are_checked_and_kept_in_one_shape():
    how, rules = sa.parse(
        "any",
        [
            {"kind": "thing", "key": "  Dog "},
            {"kind": "thing", "key": "dog"},  # the same rule once
            {"kind": "date", "from": "2025-01-01", "to": "2025-12-31", "extra": 1},
            {"kind": "folder", "path": "/mnt/user/photos/trip/"},
            {"kind": "format", "key": "raw"},
            {"kind": "favourite", "key": "x"},
            {"kind": "words", "q": "  red   car "},
            {"kind": "person", "id": 4},
            {"kind": "camera", "key": "Canon EOS R6"},
            {"kind": "place", "key": "Rome, Italy"},
        ],
    )
    assert how == "any"
    assert rules == [
        {"kind": "thing", "key": "dog"},
        {"kind": "date", "from": "2025-01-01", "to": "2025-12-31"},
        {"kind": "folder", "path": "/mnt/user/photos/trip"},
        {"kind": "format", "key": "raw"},
        {"kind": "favourite"},
        {"kind": "words", "q": "red car"},
        {"kind": "person", "id": 4},
        {"kind": "camera", "key": "Canon EOS R6"},
        {"kind": "place", "key": "Rome, Italy"},
    ]


@pytest.mark.parametrize(
    "match, rules",
    [
        ("some", [{"kind": "favourite"}]),
        ("all", []),
        ("all", "favourite"),
        ("all", [{"kind": "colour"}]),
        ("all", ["favourite"]),
        ("all", [{"kind": "person", "id": True}]),
        ("all", [{"kind": "person", "id": "3"}]),
        ("all", [{"kind": "place", "key": "   "}]),
        ("all", [{"kind": "date"}]),
        ("all", [{"kind": "date", "from": "2025-02-30"}]),
        ("all", [{"kind": "date", "from": "2025-02-01", "to": "2024-01-01"}]),
        ("all", [{"kind": "format", "key": "video"}]),
        ("all", [{"kind": "words", "q": ""}]),
        ("all", [{"kind": "folder", "path": "photos/trip"}]),
        ("all", [{"kind": "folder", "path": "/mnt/../etc"}]),
        ("all", [{"kind": "favourite"}, *({"kind": "words", "q": str(i)} for i in range(sa.MAX_RULES))]),
    ],
)
def test_rules_photos_cannot_search_by_are_refused(match, rules):
    with pytest.raises(sa.Refused) as e:
        sa.parse(match, rules)
    assert e.value.status == 400 and e.value.code == "smart_bad_rule"


# ---------- the album fills itself, as the person asking may see it ----------


def test_each_kind_of_rule_finds_its_photos(lib, monkeypatch):
    _engine, root = lib
    monkeypatch.setattr(kib_favorites, "load", lambda principal: [str(root / "beach.jpg")])
    monkeypatch.setattr(photo_faces, "settings", lambda data=None: {"enabled": True, "kids_allowed": []})
    beach_id = next(r[0] for r in photo_library.of_paths(ANN, [str(root / "beach.jpg")]).values())
    monkeypatch.setattr(photo_faces, "files_and_name", lambda pid, p: ({beach_id}, "Sam") if pid == 7 else (set(), ""))
    lib_ = sa.Library(ANN)

    def took(*rules, match="all"):
        return sorted(os.path.basename(r["canonical_path"]) for r in lib_.matching({"match": match, "rules": rules}))

    assert took({"kind": "thing", "key": "dog"}) == ["beach.jpg", "diary.jpg"]
    assert took({"kind": "camera", "key": "canon eos r6"}) == ["beach.jpg", "diary.jpg"]
    assert took({"kind": "date", "from": "2025-01-01", "to": "2025-12-31"}) == ["diary.jpg", "forum.jpg", "rome.jpg"]
    assert took({"kind": "date", "from": "2025-06-02", "to": ""}) == ["forum.jpg"]
    assert took({"kind": "place", "key": "Rome, Italy"}) == ["forum.jpg", "rome.jpg"]
    assert took({"kind": "folder", "path": str(root / "trip")}) == ["forum.jpg", "rome.jpg"]
    assert took({"kind": "favourite"}) == ["beach.jpg"]
    assert took({"kind": "words", "q": "forum"}) == ["forum.jpg"]
    assert took({"kind": "person", "id": 7}) == ["beach.jpg"] and took({"kind": "person", "id": 8}) == []
    assert took({"kind": "format", "key": "raw"}) == []
    assert len(took({"kind": "format", "key": "plain"})) == 4
    both = ({"kind": "thing", "key": "dog"}, {"kind": "date", "from": "2025-01-01", "to": "2025-12-31"})
    assert took(*both) == ["diary.jpg"]
    assert took(*both, match="any") == ["beach.jpg", "diary.jpg", "forum.jpg", "rome.jpg"]
    assert lib_.people[7][1] == "Sam"


def test_people_in_photos_off_means_a_person_rule_finds_nothing(lib, monkeypatch):
    monkeypatch.setattr(photo_faces, "settings", lambda data=None: {"enabled": False, "kids_allowed": []})
    monkeypatch.setattr(photo_faces, "files_and_name", lambda *a, **k: pytest.fail("faces are off"))
    assert sa.Library(ANN).matching({"match": "all", "rules": [{"kind": "person", "id": 1}]}) == []


def test_a_raw_pair_counts_as_raw(lib):
    lib_ = sa.Library(ANN)
    lib_.leads = {int(lib_.rows[0]["file_id"])}  # as if the newest photo had its RAW file beside it
    raw = lib_.test({"kind": "format", "key": "raw"})
    assert [raw(r) for r in lib_.rows] == [True, False, False, False]
    assert lib_.test({"kind": "format", "key": "plain"})(lib_.rows[0]) is False
    assert raw({"file_id": 999, "canonical_path": "/x/IMG_1.CR3"}) is True


def test_an_invited_person_sees_only_photos_they_may_open(lib):
    _engine, root = lib
    made = sa.create(
        ANN,
        "  Dogs  and 2025 ",
        "any",
        [{"kind": "thing", "key": "dog"}, {"kind": "folder", "path": str(root / "secret")}],
        ["ben", "nobody"],
        [],
    )
    assert made["title"] == "Dogs and 2025" and made["users"] == ["ben"] and made["smart"] is True
    assert made["count"] == 2 and made["can_manage"] is True and len(made["covers"]) <= 3
    assert made["rules"][1] == {"kind": "folder", "path": str(root / "secret"), "label": "secret"}

    seen = sa.view(made["id"], BEN)
    assert _names(seen) == ["beach.jpg"] and seen["total"] == 1  # the diary is in ann's secret folder
    assert seen["can_manage"] is False
    assert seen["rules"][1] == {"kind": "folder", "label": ""}  # neither its name nor its path
    assert [a["count"] for a in sa.mine(BEN)] == [1]
    assert "hidden" not in sa.mine(BEN)[0]  # nor how many others the maker sees
    assert sa.mine(KIM) == []
    with pytest.raises(sa.Refused) as e:
        sa.view(made["id"], KIM)
    assert e.value.status == 404
    for fn, args in ((sa.update, ({"title": "x"},)), (sa.delete, ())):
        with pytest.raises(sa.Refused) as e:
            fn(made["id"], BEN, *args)
        assert e.value.status == 403


def test_a_kid_makes_their_own_and_sees_only_what_they_may_open(lib):
    _engine, root = lib
    mine = sa.create(KIM, "Mine", "all", [{"kind": "date", "from": "2025-01-01"}], [], ["kids"])
    assert mine["owner"] == "kim" and mine["groups"] == ["kids"] and mine["count"] == 2  # not the diary
    assert [a["id"] for a in sa.mine(KIM)] == [mine["id"]]
    with pytest.raises(sa.Refused) as e:
        sa.create(_person("gus", "guest"), "No", "all", [{"kind": "favourite"}], [], [])
    assert e.value.status == 403


def test_pages_of_an_album(lib):
    aid = sa.create(ANN, "All", "any", [{"kind": "date", "from": "2000-01-01"}], [], [])["id"]
    first = sa.view(aid, ANN, 0, 2)
    assert first["total"] == 4 and first["next_offset"] == 2 and _names(first) == ["forum.jpg", "rome.jpg"]
    rest = sa.view(aid, ANN, 2, 2)
    assert rest["next_offset"] is None and _names(rest) == ["beach.jpg", "diary.jpg"]


def test_an_album_with_nothing_yet_is_empty_and_fills_itself(lib):
    _engine, root = lib
    aid = sa.create(ANN, "Snow", "all", [{"kind": "words", "q": "snow"}], [], [])
    assert aid["count"] == 0 and aid["covers"] == [] and aid["cover_id"] is None and aid["newest"] is None
    assert sa.view(aid["id"], ANN)["days"] == []
    engine, _root = lib
    _photo(root / "snow.jpg", "2025:12:01 10:00:00")
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    sa.forget_cards()
    assert sa.mine(ANN)[0]["count"] == 1 and _names(sa.view(aid["id"], ANN)) == ["snow.jpg"]


def test_deleting_a_smart_album_never_touches_a_photo(lib):
    _engine, root = lib
    before = sorted(str(p) for p in root.rglob("*.jpg"))
    aid = sa.create(ANN, "Trip", "all", [{"kind": "folder", "path": str(root / "trip")}], [], [])["id"]
    sa.delete(aid, ANN)
    assert sa.mine(ANN) == []
    assert sorted(str(p) for p in root.rglob("*.jpg")) == before
    assert photo_library.overview(ANN)["photos"] == 4


def test_change_rules_name_and_people(lib):
    aid = sa.create(ANN, "Dogs", "all", [{"kind": "thing", "key": "dog"}], [], [])["id"]
    out = sa.update(aid, ANN, {"title": "Rome", "rules": [{"kind": "place", "key": "Rome, Italy"}], "users": ["ben"]})
    assert out["title"] == "Rome" and out["count"] == 2 and out["users"] == ["ben"] and out["match"] == "all"
    assert sa.update(aid, ANN, {"match": "any"})["rules"][0]["label"] == "Rome"
    admin = AuthenticatedPrincipal({"username": "root", "role_id": "superadmin", "scopes": ["*"]})
    assert sa.update(aid, admin, {"groups": ["kids"]})["groups"] == ["kids"]  # an administrator may
    with pytest.raises(sa.Refused):
        sa.update(aid, ANN, {"rules": [{"kind": "nope"}]})


def test_a_cards_count_is_kept_until_something_it_depends_on_changes(lib, monkeypatch):
    _engine, root = lib
    monkeypatch.setattr(index_stamp, "settled", lambda stamp, now: True)
    aid = sa.create(ANN, "Favs", "all", [{"kind": "favourite"}], [], [])["id"]
    sa.mine(ANN)  # the first read of the index may tidy its log (a new stamp): kept from here on
    reads = []
    real = sa.Library.__init__

    def counting(self, principal):
        reads.append(1)
        real(self, principal)

    monkeypatch.setattr(sa.Library, "__init__", counting)
    assert sa.mine(ANN)[0]["count"] == 0 and len(reads) == 0  # kept
    monkeypatch.setattr(kib_favorites, "load", lambda principal: [str(root / "beach.jpg")])
    assert sa.mine(ANN)[0]["count"] == 1 and len(reads) == 1  # the favourites changed
    assert sa.mine(ANN)[0]["count"] == 1 and len(reads) == 1
    monkeypatch.setattr(index_stamp, "settled", lambda stamp, now: False)  # a write just landed
    assert sa.mine(ANN)[0]["count"] == 1 and len(reads) == 2
    assert sa.mine(ANN, bare=True)[0]["id"] == aid and len(reads) == 2  # the sidebar's count reads nothing


def test_choices_come_from_the_persons_own_library(lib, monkeypatch):
    _engine, root = lib
    monkeypatch.setattr(photo_faces, "settings", lambda data=None: {"enabled": True, "kids_allowed": []})
    monkeypatch.setattr(
        photo_faces,
        "people",
        lambda p, hidden=False: [{"person_id": 3, "name": "Sam", "count": 2}, {"person_id": 4, "name": "", "count": 9}],
    )
    ben = sa.choices(BEN)
    assert ben["people"] == [{"id": 3, "name": "Sam", "count": 2}]
    assert ben["cameras"] == [{"key": "Canon EOS R6", "count": 1}]  # not the diary's: ben can't open it
    assert {f["name"] for f in ben["folders"]} == {"photos", "trip"}
    assert ben["places"][0]["name"] == "Rome"
    monkeypatch.setattr(photo_faces, "settings", lambda data=None: {"enabled": False, "kids_allowed": []})
    assert sa.choices(ANN)["people"] == []


def test_a_deleted_persons_smart_albums_go_and_their_invitations_with_them(lib):
    mine = sa.create(ANN, "Ann's", "all", [{"kind": "favourite"}], ["ben"], [])["id"]
    bens = sa.create(BEN, "Ben's", "all", [{"kind": "favourite"}], ["ann"], [])["id"]
    assert sa.forget_person("ANN") == [mine]
    assert sa.forget_person("") == [] and sa.forget_person("nobody") == []
    assert sa._load()[bens]["users"] == []


# ---------- the routes ----------


def _login(client, username, role_id):
    from backend.users_db import create_user

    create_user(username, username.title(), "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_the_routes(client, auth_headers, lib):
    _engine, root = lib
    body = {
        "title": "Rome 2025",
        "match": "all",
        "rules": [{"kind": "place", "key": "Rome, Italy"}, {"kind": "date", "from": "2025-01-01", "to": "2025-12-31"}],
    }
    made = client.post("/api/photos/smart-albums", json=body, headers=auth_headers)
    assert made.status_code == 200, made.text
    aid = made.json()["id"]
    assert made.json()["rules"][1] == {"kind": "date", "from": "2025-01-01", "to": "2025-12-31"}
    listed = client.get("/api/photos/smart-albums", headers=auth_headers).json()["albums"]
    assert [(a["id"], a["count"]) for a in listed] == [(aid, 2)]
    assert "count" not in client.get("/api/photos/smart-albums?bare=true", headers=auth_headers).json()["albums"][0]
    page = client.get(f"/api/photos/smart-albums/{aid}", params={"limit": 1}, headers=auth_headers).json()
    assert page["total"] == 2 and page["next_offset"] == 1
    bad = client.post("/api/photos/smart-albums", json={**body, "rules": [{"kind": "x"}]}, headers=auth_headers)
    assert bad.status_code == 400 and bad.json()["error"] == "smart_bad_rule"
    changed = client.put(f"/api/photos/smart-albums/{aid}", json={"title": "Rome"}, headers=auth_headers).json()
    assert changed["title"] == "Rome" and len(changed["rules"]) == 2
    choices = client.get("/api/photos/smart-albums/choices", headers=auth_headers).json()
    assert set(choices) == {"people", "places", "things", "cameras", "folders"}

    kid = _login(client, "smkid", "kid")
    assert client.get(f"/api/photos/smart-albums/{aid}", headers=kid).status_code == 404  # not invited
    assert client.post("/api/photos/smart-albums", json=body, headers=kid).status_code == 200
    guest = _login(client, "smguest", "guest")
    assert client.post("/api/photos/smart-albums", json=body, headers=guest).status_code == 403
    assert client.delete(f"/api/photos/smart-albums/{aid}", headers=kid).status_code == 404
    gone = client.delete(f"/api/photos/smart-albums/{aid}", headers=auth_headers)
    assert gone.json() == {"deleted": aid}
    assert os.path.exists(root / "trip" / "rome.jpg")
