"""Photos' On this day memory cards: read from Kib's index as the person (another person's private
folder never shows, for a household member or an administrator without the pass), and one year's
whole day for the viewer a card opens."""

import datetime
import os
import shutil

import pytest
from PIL import Image

from backend import config
from backend.auth import AuthenticatedPrincipal
from backend.services import photo_index, photo_library, rag_standby, sleep_wait
from backend.services.rag_engine import RagSearchEngine
from backend.services.rag_engine_search import SYSTEM_PRINCIPAL

DAY = datetime.date(2024, 6, 1)


def _photo(path, taken):
    img = Image.new("RGB", (64, 48), (60, 120, 200))
    exif = Image.Exif()
    exif[0x0132] = taken
    exif.get_ifd(0x8769)[0x9003] = taken
    img.save(path, "JPEG", exif=exif, quality=95)


@pytest.fixture
def index(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **_kw: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **_kw: False)
    homes = os.path.realpath(os.path.join(config.POOL_PATH, "homes"))
    shared = os.path.realpath(os.path.join(config.POOL_PATH, "otd_photos"))
    ann, sam = os.path.join(homes, "otd_ann"), os.path.join(homes, "otd_sam")
    for d in (ann, sam, shared):
        shutil.rmtree(d, ignore_errors=True)  # the run shares the pool: start from only these photos
        os.makedirs(d)
    _photo(os.path.join(ann, "diary.jpg"), "2020:06:01 09:00:00")  # Ann's private folder
    _photo(os.path.join(ann, "diary2.jpg"), "2022:06:01 08:00:00")
    _photo(os.path.join(sam, "mine.jpg"), "2021:06:01 09:00:00")  # Sam's own
    _photo(os.path.join(shared, "beach.jpg"), "2022:06:01 09:00:00")
    _photo(os.path.join(shared, "beach2.jpg"), "2022:06:01 10:00:00")
    _photo(os.path.join(shared, "later.jpg"), "2022:06:02 10:00:00")  # another day
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    for d in (ann, sam, shared):
        engine.index_directory(d, respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    yield engine
    engine.close()
    for d in (ann, sam, shared):
        shutil.rmtree(d, ignore_errors=True)


def _sam():
    return AuthenticatedPrincipal({"username": "otd_sam", "role_id": "share_user", "scopes": ["shares:read"]})


def _admin():
    return AuthenticatedPrincipal(
        {"username": "admin", "role_id": "superadmin", "scopes": ["*"], "user_id": "1", "created_at": 1000.5}
    )


def _names(otd):
    return sorted(os.path.basename(i["path"]) for y in otd["years"] for i in y["items"])


def test_another_persons_private_photo_never_shows_on_this_day(index):
    assert "diary.jpg" in _names(photo_library.on_this_day(SYSTEM_PRINCIPAL, DAY))  # it is in the index
    for who in (_sam(), _admin()):
        otd = photo_library.on_this_day(who, DAY)
        assert "diary.jpg" not in _names(otd) and "diary2.jpg" not in _names(otd)
        assert all(y["year"] != 2020 for y in otd["years"])
        assert all(y["count"] == len(y["items"]) for y in otd["years"])  # no hidden photo is counted
        # a card's one year read for the viewer keeps the same rule
        assert photo_library.on_this_day(who, DAY, 2020)["years"] == []
        assert "diary2.jpg" not in _names(photo_library.on_this_day(who, DAY, 2022))
    sam = photo_library.on_this_day(_sam(), DAY)
    assert "mine.jpg" in _names(sam)  # their own private folder is theirs
    years = [y["year"] for y in sam["years"]]
    assert years == sorted(years, reverse=True)  # newest year first, one card each


def test_one_year_holds_every_photo_of_that_day(index, monkeypatch):
    monkeypatch.setattr(photo_library, "MAX_YEAR_ITEMS", 1)  # the row's answer holds the first photo only
    row = photo_library.on_this_day(_admin(), DAY)
    y2022 = next(y for y in row["years"] if y["year"] == 2022)
    assert y2022["count"] == 2 and len(y2022["items"]) == 1
    one = photo_library.on_this_day(_admin(), DAY, 2022)
    assert [y["year"] for y in one["years"]] == [2022]
    assert _names(one) == ["beach.jpg", "beach2.jpg"]  # the next day's photo is not in it
    assert photo_library.on_this_day(_admin(), DAY, 2024)["years"] == []  # earlier years only


def test_the_route_reads_one_year_as_the_person(index, client, auth_headers):
    url = "/api/photos/on-this-day"
    one = client.get(url, params={"date": "2024-06-01", "year": 2022}, headers=auth_headers).json()
    assert [y["year"] for y in one["years"]] == [2022] and one["year_albums"] == []
    assert _names(one) == ["beach.jpg", "beach2.jpg"]  # not Ann's private photo of that day
    none = client.get(url, params={"date": "2024-06-01", "year": 2020}, headers=auth_headers).json()
    assert none["years"] == []
    assert client.get(url, params={"year": 0}, headers=auth_headers).status_code == 422
