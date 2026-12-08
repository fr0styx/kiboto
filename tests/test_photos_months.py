"""The Photos timeline's months: counts, places and covers for the Years and Months zooms and the date
scrubber, in the timeline's own order, so each month loads at the sum of the counts before it. Also
the Days zoom's group and the person's Square tiles switch."""

import pytest

from backend.services import photo_library, photo_settings
from tests.test_photos_app import _paths, lib, places  # noqa: F401 (fixtures)

SYSTEM = None


@pytest.fixture(autouse=True)
def prefs_file(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_settings, "_prefs_file", lambda: str(tmp_path / "photo_prefs.json"))


def test_months_count_every_photo_in_the_timelines_order(lib):
    _engine, root = lib
    found = photo_library.months(SYSTEM)
    assert found["total"] == 5 and found["order"] == "newest"
    months = found["months"]
    assert [(m["month"], m["count"]) for m in months] == [
        ("2023-06", 2),
        ("2021-06", 1),
        ("2020-06", 1),
        ("2019-01", 1),
    ]
    assert months[0]["places"] == ["Rome"] and months[1]["places"] == []
    assert len(months[0]["covers"]) == 2 and all(isinstance(i, int) for i in months[0]["covers"])
    # a month starts at the sum of the counts before it: the second month's first photo is the beach
    assert _paths(photo_library.timeline(SYSTEM, 2, 1)) == [str(root / "beach.jpg")]
    oldest = photo_library.months(SYSTEM, oldest=True)
    assert [m["month"] for m in oldest["months"]] == ["2019-01", "2020-06", "2021-06", "2023-06"]
    assert oldest["order"] == "oldest"
    assert _paths(photo_library.timeline(SYSTEM, 0, 1, oldest=True)) == [str(root / "kid" / "party.jpg")]


def test_a_mosaic_spreads_its_covers_over_the_month():
    assert photo_library._spread([1, 2, 3], 5) == [1, 2, 3]
    assert photo_library._spread(list(range(1, 13)), 5) == [1, 4, 7, 9, 12]


def test_a_photo_without_a_thumbnail_is_counted_but_never_a_cover(lib, monkeypatch):
    real = photo_library.mine

    def no_thumbs(principal, where="1=1", params=(), extra="", **_kw):
        rows = real(principal, where, params, extra)
        return [{**dict(r), "has_thumb": 0} for r in rows] if extra else rows

    monkeypatch.setattr(photo_library, "mine", no_thumbs)
    months = photo_library.months(SYSTEM)["months"]
    assert sum(m["count"] for m in months) == 5 and all(m["covers"] == [] for m in months)


def test_the_routes_give_months_days_and_keep_square_tiles(client, auth_headers, lib):
    months = client.get("/api/photos/timeline/months", headers=auth_headers).json()
    assert months["total"] == 5 and months["months"][0]["month"] == "2023-06"
    client.put("/api/photos/settings/me", json={"group": "year"}, headers=auth_headers)
    by_year = client.get("/api/photos/timeline", headers=auth_headers).json()
    assert by_year["group"] == "year" and by_year["days"][0]["date"] == "2023"
    by_day = client.get("/api/photos/timeline", params={"group": "day"}, headers=auth_headers).json()
    assert by_day["group"] == "day" and by_day["days"][0]["date"] == "2023-06-01"
    odd = client.get("/api/photos/timeline", params={"group": "week"}, headers=auth_headers).json()
    assert odd["group"] == "year"  # not a group: the person's own choice
    me = client.put("/api/photos/settings/me", json={"square": True}, headers=auth_headers).json()["me"]
    assert me["square"] is True and me["group"] == "year"
    assert client.get("/api/photos/overview", headers=auth_headers).json()["prefs"]["square"] is True
    client.put("/api/photos/settings/me", json={"order": "oldest"}, headers=auth_headers)
    again = client.get("/api/photos/timeline/months", headers=auth_headers).json()
    assert again["order"] == "oldest" and again["months"][0]["month"] == "2019-01"
    assert photo_settings.clean_prefs({"square": "yes"})["square"] is False
