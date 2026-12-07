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


def test_a_films_subtitles_and_details_are_judged_as_the_film(limit, monkeypatch):
    """FM-20: a subtitle or .nfo beside a refused film is refused with it, in Kib's search and in
    Files; one beside an allowed film, or with no film known, stays."""
    from backend.api.files.media_player import check_rating
    from backend.errors import ApiError
    from backend.services import video_catalog

    films = ["/s/films/Grown-up film (2016).mkv", "/s/films/Cartoon (2020).mkv", "/s/one/Grown-up (2001).mp4"]
    monkeypatch.setattr(video_catalog, "entries", lambda: [{"path": p} for p in films])
    monkeypatch.setattr(video_ratings, "limit_for", lambda u: {"country": "US", "max_age": 13} if u == "teen" else None)
    limit.add("teen")
    ok = RagSearchMixin._post_rbac_checker(_teen())
    assert not ok("/s/films/Grown-up film (2016).en.srt") and not ok("/s/films/Grown-up film (2016).nfo")
    assert not ok("/s/one/movie.nfo")  # the folder's one film
    assert ok("/s/films/Cartoon (2020).de.vtt") and ok("/s/films/Unknown.srt") and ok("/s/films/notes.txt")
    with pytest.raises(ApiError):
        check_rating("/s/films/Grown-up film (2016).en.srt", _teen())
    check_rating("/s/films/Cartoon (2020).srt", _teen())
    adult = AuthenticatedPrincipal({"username": "mum", "scopes": ["shares:read"]})
    check_rating("/s/films/Grown-up film (2016).en.srt", adult)


def test_ask_kib_about_a_refused_film_is_denied(limit, monkeypatch):
    """FM-20: "Ask Kib about this" on a film the age limit hides answers nothing from its text."""
    from backend.services import chat_nas_tools

    limit.add("teen")
    monkeypatch.setattr(path_access, "user_can_access_path", lambda *a, **_kw: True)
    out = chat_nas_tools.tool_search_nas_knowledge(
        "what happens", principal=_teen(), folder_path="/s/films/Grown-up film (2016).mkv"
    )
    assert out["status"] == "denied" and out["citations"] == []
