"""OS9-FILESMEDIA-17: Kib's search and chat keep a person's age limit: a refused film and its
transcript are left out; people without a limit cost nothing extra."""

import pytest

from backend.auth import AuthenticatedPrincipal
from backend.services import index_age_limit, path_access, video_ratings
from backend.services.rag_engine_search import RagSearchMixin


@pytest.fixture
def limit(monkeypatch):
    held: set[str] = set()
    monkeypatch.setattr(video_ratings, "path_check", lambda u: (lambda p: "Grown-up" not in p) if u in held else None)
    monkeypatch.setattr(path_access, "indexed_path_checker", lambda p, write=False: lambda path: True)
    return held


def _teen():
    return AuthenticatedPrincipal({"username": "teen", "role_id": "kid", "scopes": ["shares:read"]})


def test_video_ratings_is_what_the_index_asks():
    assert index_age_limit.check_for is video_ratings.principal_check


def test_a_refused_film_is_left_out_for_a_person_with_a_limit(limit):
    limit.add("teen")
    ok = RagSearchMixin._post_rbac_checker(_teen())
    assert not ok("/s/films/Grown-up film (2016).mkv")
    assert ok("/s/films/Cartoon (2020).mkv") and ok("/s/docs/Grown-up notes.txt")  # not a video: kept
    assert not RagSearchMixin._check_post_rbac("/s/films/Grown-up film (2016).mp4", _teen())


def test_nobody_else_is_asked(limit):
    assert RagSearchMixin._age_checker(_teen()) is None
    assert RagSearchMixin._age_checker(None) is None
    system = AuthenticatedPrincipal({"username": "system", "is_system": True})
    limit.add("system")
    assert RagSearchMixin._age_checker(system) is None


def test_an_unreadable_limit_hides_videos(monkeypatch):
    def broken(_u):
        raise ValueError("settings unreadable")

    monkeypatch.setattr(video_ratings, "path_check", broken)
    check = RagSearchMixin._age_checker(_teen())
    assert not check("/s/a.mkv") and check("/s/a.txt")


def test_until_the_videos_are_loaded_nobody_has_a_limit():
    assert index_age_limit._nobody(_teen()) is None
