"""OS9-FILESMEDIA-21: a subtitle a kid or a guest downloads is kept for them alone, not in the
household's list; the OpenSubtitles session is kept per key, account and password."""

import pytest

from backend import config
from backend.api.files import media_player
from backend.auth import AuthenticatedPrincipal
from backend.services import opensubtitles

FILM = "/s/films/Film (2020).mkv"


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(media_player, "os_creds", lambda p: {"key": "k"})
    monkeypatch.setattr(
        opensubtitles, "download", lambda file_id, creds: (b"1\n00:00:01,000 --> 00:00:02,000\nhi\n", {})
    )


def _person(name, role):
    return AuthenticatedPrincipal({"username": name, "role_id": role, "scopes": ["shares:read"]})


def test_a_guests_find_is_theirs_alone(downloads):
    got = media_player.download_shared(FILM, 1, "en", _person("gus", "guest"))
    assert got["saved"] == "Film (2020).en.srt"
    assert opensubtitles.shared_for(FILM) == []
    assert opensubtitles.saved_for("gus", FILM) == ["Film (2020).en.srt"]


def test_an_adults_find_is_the_households(downloads):
    media_player.download_shared(FILM, 1, "de", _person("mum", "share_user"))
    assert opensubtitles.shared_for(FILM) == ["Film (2020).de.srt"]
    assert opensubtitles.saved_for("mum", FILM) == []


def test_the_session_is_kept_per_key_account_and_password(monkeypatch):
    monkeypatch.setattr(opensubtitles, "_tokens", {})
    logins = []

    def call(method, path, creds, http, body=None, token=""):
        logins.append(body["password"])
        return {"token": f"t{len(logins)}"}

    monkeypatch.setattr(opensubtitles, "_call", call)
    creds = {"key": "k", "username": "ann", "password": "one"}
    assert opensubtitles._token(creds, None) == "t1"
    assert opensubtitles._token(dict(creds), None) == "t1"  # kept
    assert opensubtitles._token({**creds, "password": "two"}, None) == "t2"  # a new password signs in again
    assert opensubtitles._token({**creds, "key": "other"}, None) == "t3"
    assert all("one" not in k and "two" not in k for k in opensubtitles._tokens)
