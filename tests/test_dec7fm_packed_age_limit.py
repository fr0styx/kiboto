"""FM-8: for a person with an age limit, an archive or disc image is judged by its own name, as a film
or episode file of that name would be, before it is listed, extracted, read or copied; a refused one
says why. Names that read as nothing of the kind are left to folder permissions, and people without
a limit are never asked."""

import os
import shutil
from types import SimpleNamespace

import pytest

from backend import config
from backend.api.files import media_player
from backend.errors import ApiError
from backend.services import video_catalog, video_meta, video_ratings

TEEN = SimpleNamespace(is_system=False, username="teen")
MUM = SimpleNamespace(is_system=False, username="mum")


@pytest.fixture
def limited(monkeypatch):
    held = {"teen", "admin"}
    monkeypatch.setattr(
        video_ratings,
        "limit_for",
        lambda u: {"country": "US", "max_age": 13, "unrated": True} if str(u).lower() in held else None,
    )
    monkeypatch.setattr(
        video_meta, "certs_for", lambda e: {"US": "R"} if "Grown-up" in str(e.get("title") or e.get("show")) else {}
    )
    monkeypatch.setattr(video_catalog, "by_path", lambda _p: None)
    monkeypatch.setattr(video_catalog, "folder_kinds", lambda: {})
    monkeypatch.setattr(video_catalog, "entries", lambda: [])
    return held


@pytest.mark.parametrize(
    "path, refused",
    [
        ("/s/Films/Grown-up (2016).iso", True),
        ("/s/Grown-up (2016).tar.gz", True),  # named like a film by its year, wherever it is
        ("/s/Films/Grown-up.zip", True),  # in a Films folder
        ("/s/Shows/Grown-up/Season 1/Grown-up S01E02.7z", True),
        ("/s/Films/Cartoon (2020).iso", False),
        ("/s/docs/Grown-up notes.zip", False),  # not named like a film: folder permissions decide
        ("/s/Films/Grown-up (2016).txt", False),  # neither an archive nor an image
    ],
)
def test_an_archive_or_image_is_judged_by_its_own_name(limited, path, refused):
    if refused:
        with pytest.raises(ApiError) as e:
            media_player.check_rating(path, TEEN)
        assert e.value.status_code == 403 and e.value.error == "video_rating_packed"
        assert e.value.text == {"msg_key": "srv.video_rating_packed", "params": {}}
        assert "age limit" in e.value.detail
    else:
        media_player.check_rating(path, TEEN)
    media_player.check_rating(path, MUM)  # no limit: never asked


def test_a_refused_archive_is_not_copied_or_renamed(limited):
    with pytest.raises(ApiError) as e:
        media_player.refuse_rated_copies(["/s/Films/Grown-up (2016).zip"], TEEN)
    assert e.value.error == "video_rating_limit_move"
    media_player.refuse_rated_copies(["/s/Films/Cartoon (2020).zip", "/s/docs/notes.zip"], TEEN)
    media_player.refuse_rated_copies(["/s/Films/Grown-up (2016).zip"], MUM)


def test_the_name_alone_decides_and_no_drive_is_read(limited):
    assert video_ratings.packed_video("/s/Films/Grown-up (2016).tar.gz") == "/s/Films/Grown-up (2016).mkv"
    assert video_ratings.packed_video("/s/x/.zip") is None
    assert video_ratings.packed_video("/s/x/holiday.iso") is None


@pytest.fixture
def rated_files():
    folder = os.path.join(config.POOL_PATH, "pl_media", "Films")
    os.makedirs(folder, exist_ok=True)
    paths = {}
    for name in ("Grown-up (2016).iso", "Grown-up (2016).zip"):
        paths[name] = os.path.join(folder, name)
        with open(paths[name], "wb") as f:
            f.write(b"\0" * 64)
    yield folder, paths
    shutil.rmtree(os.path.dirname(folder), ignore_errors=True)


def test_listing_extracting_and_reading_ask_first(client, auth_headers, limited, rated_files):
    folder, paths = rated_files
    iso, archive = paths["Grown-up (2016).iso"], paths["Grown-up (2016).zip"]
    answers = [
        client.get("/api/fs/image/browse", params={"image": iso}, headers=auth_headers),
        client.get("/api/fs/image/file", params={"image": iso, "inner": "/a.mkv"}, headers=auth_headers),
        client.post(
            "/api/fs/image/extract",
            json={"image": iso, "inner_paths": ["/a.mkv"], "destination_dir": folder},
            headers=auth_headers,
        ),
        client.post(
            "/api/fs/archive/extract", json={"archive_path": archive, "destination_dir": folder}, headers=auth_headers
        ),
        client.get("/api/fs/download", params={"path": archive}, headers=auth_headers),
    ]
    for r in answers:
        assert r.status_code == 403, r.text
        assert r.json()["error"] == "video_rating_packed"
    assert sorted(os.listdir(folder)) == ["Grown-up (2016).iso", "Grown-up (2016).zip"]
    limited.clear()  # without a limit the same download goes through
    assert client.get("/api/fs/download", params={"path": archive}, headers=auth_headers).status_code == 200
