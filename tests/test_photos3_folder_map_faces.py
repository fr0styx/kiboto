"""A map of one folder (Photos' Folders view: Map), and the people in a photo for the Files picture
viewer's info panel. The folder's map is the library's map limited to the photos inside that folder
and the folders below it, read with the same rights; a folder that is not one of Photos' folders is
refused as the Folders view refuses it. The people come from the same answer as Photos' viewer, found
by the photo's path, with the same rules."""

import os

import pytest
from PIL import Image

from backend.services import photo_faces, photo_folders, photo_library, sleep_wait
from tests.test_photos_app import (  # noqa: F401 (fixtures)
    _login,
    _person,
    _run_all,
    lib,
    model,
    places,
    private_is_hidden,
)

SYSTEM = None


def _at(path, lat, lon, color=(200, 120, 40)):
    """A photo taken at lat, lon (north and east)."""
    img = Image.new("RGB", (64, 48), color)
    exif = Image.Exif()
    exif[0x0132] = "2024:05:02 10:00:00"
    exif.get_ifd(0x8769)[0x9003] = "2024:05:02 10:00:00"
    g = exif.get_ifd(0x8825)
    g[1], g[2], g[3], g[4] = "N", (float(int(lat)), 0.0, 0.0), "E", (float(int(lon)), 0.0, 0.0)
    img.save(path, "JPEG", exif=exif, quality=95)


@pytest.fixture
def trips(lib, monkeypatch):
    """Photos' folder is the library's root; trip/ holds a photo taken in Paris, secret/ one in Oslo."""
    engine, root = lib
    (root / "trip" / "day 2").mkdir(parents=True)
    _at(root / "trip" / "day 2" / "paris.jpg", 48, 2)
    _at(root / "secret" / "oslo.jpg", 59, 10, color=(10, 90, 250))
    (root / "trip_50%").mkdir()  # a folder whose name holds LIKE's marks
    _at(root / "trip_50%" / "lyon.jpg", 45, 4)
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    monkeypatch.setattr(engine, "get_config", lambda: {"watched_paths": [str(root)], "enabled": True})
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    return engine, root


def test_a_folders_map_holds_only_its_photos_and_those_below_it(trips):
    _engine, root = trips
    whole = photo_library.map_points(SYSTEM)
    assert whole["total"] == 5 and "folder" not in whole
    trip = photo_library.map_points(SYSTEM, folder=str(root / "trip"))
    assert trip["total"] == 1 and trip["folder"] == str(root / "trip")  # day 2 is below trip
    assert [p["count"] for p in trip["points"]] == [1]
    key = trip["points"][0]["key"]
    assert photo_library.album(SYSTEM, "cell", key, folder=str(root / "trip"))["total"] == 1
    assert photo_library.album(SYSTEM, "cell", key, folder=str(root / "secret"))["total"] == 0
    rome = photo_library.map_points(SYSTEM, folder=str(root))["total"]
    assert rome == 5
    # "trip" is not inside "trip_50%", and the marks in a folder's name are plain text
    assert photo_library.map_points(SYSTEM, folder=str(root / "trip_50%"))["total"] == 1
    assert photo_library.map_points(SYSTEM, folder=str(root / "trip_5"))["total"] == 0
    assert photo_library.in_folder("") == ("1=1", [])


def test_a_folders_map_follows_what_the_person_may_open(trips, private_is_hidden):
    _engine, root = trips
    secret = str(root / "secret")
    assert photo_library.map_points(_person("ann"), folder=secret)["total"] == 1
    assert photo_library.map_points(_person("ben"), folder=secret)["total"] == 0
    assert photo_library.map_points(_person("ben"))["total"] == 4  # the whole map leaves it out too


def test_only_a_folder_photos_reads_has_a_map(trips, monkeypatch):
    _engine, root = trips
    assert photo_folders.checked(SYSTEM, str(root / "trip") + "/") == str(root / "trip")
    with pytest.raises(photo_folders.NotAPhotoFolder):
        photo_folders.checked(SYSTEM, "/mnt/user/elsewhere")
    with pytest.raises(photo_folders.NotAPhotoFolder):
        photo_folders.checked(SYSTEM, str(root) + "-other")
    monkeypatch.setattr(photo_folders.photo_index, "readable", lambda principal: lambda path: False)
    with pytest.raises(photo_folders.NotAPhotoFolder):
        photo_folders.checked(SYSTEM, str(root / "trip"))


def test_the_map_routes_take_a_folder(client, auth_headers, trips):
    _engine, root = trips
    trip = str(root / "trip")
    got = client.get("/api/photos/map", params={"folder": trip}, headers=auth_headers).json()
    assert got["total"] == 1 and got["folder"] == trip
    key = got["points"][0]["key"]
    one = client.get("/api/photos/album", params={"kind": "cell", "key": key, "folder": trip}, headers=auth_headers)
    assert one.json()["total"] == 1
    for path in ("/api/photos/map", "/api/photos/album"):
        refused = client.get(path, params={"kind": "cell", "key": key, "folder": "/etc"}, headers=auth_headers)
        assert refused.status_code == 404 and refused.json()["error"] == "not_a_photo_folder"
    assert client.get("/api/photos/map", headers=auth_headers).json()["total"] == 5


# ---------- the people in a photo, by its path ----------


@pytest.fixture
def faces_on(lib, model, monkeypatch):
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    photo_faces.save_settings(True, None)
    _run_all(model)
    return lib


def test_the_people_in_a_photo_are_found_by_its_path_as_the_person_may_open_it(faces_on, private_is_hidden):
    _engine, root = faces_on
    diary = str(root / "secret" / "diary.jpg")
    file_id, found = photo_faces.in_photo_at(diary, _person("ann"))
    assert file_id and [(p["name"], p["box"]) for p in found] == [("", [0.25, 0.2, 0.5, 0.6])]
    assert photo_faces.in_photo(file_id, _person("ann")) == found  # the same answer as Photos' viewer
    assert photo_faces.in_photo_at(diary, _person("ben")) == (None, [])  # not a photo ben may open
    assert photo_faces.in_photo_at(str(root / "nothing.jpg"), _person("ann")) == (None, [])
    assert photo_faces.in_photo_at("", _person("ann")) == (None, [])
    link = root / "linked.jpg"
    os.symlink(diary, link)
    assert photo_faces.in_photo_at(str(link), _person("ann"))[0] == file_id  # a link finds its photo


def test_the_photo_people_route_by_path(client, auth_headers, lib, model, monkeypatch):
    _engine, root = lib
    rome = str(root / "rome.jpg")
    off = client.get("/api/photos/photo-people", params={"path": rome}, headers=auth_headers).json()
    assert off == {"enabled": False, "people": []}
    assert client.get("/api/photos/photo-people", headers=auth_headers).status_code == 422
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    client.put("/api/photos/faces", json={"enabled": True}, headers=auth_headers)
    _run_all(model)
    on = client.get("/api/photos/photo-people", params={"path": rome}, headers=auth_headers).json()
    assert on["enabled"] is True and on["file_id"] and len(on["people"]) == 1
    by_id = client.get("/api/photos/photo-people", params={"file_id": on["file_id"]}, headers=auth_headers).json()
    assert by_id["people"] == on["people"]
    pid = on["people"][0]["person_id"]
    client.put("/api/photos/settings/me", json={"hidden_people": [pid]}, headers=auth_headers)
    mine = client.get("/api/photos/photo-people", params={"path": rome}, headers=auth_headers).json()
    assert mine["people"] == []  # hidden from this person's People: not in either viewer
    unknown = client.get("/api/photos/photo-people", params={"path": "/etc/passwd"}, headers=auth_headers).json()
    assert unknown == {"enabled": True, "file_id": None, "people": []}
    client.post("/api/photos/faces/forget", headers=auth_headers)
