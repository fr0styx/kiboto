"""kibcv-d: Kib's Find sorts oldest first too, says whose Immich is connected, and asks a person's
Immich only while they keep it on."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from backend.api import media
from backend.api.auth import KibPrefs
from backend.services import immich_photos as im
from backend.services import kib_person, rag_engine_search
from backend.services.rag_engine_search import sort_results


class Resp:
    def __init__(self, status, data=None):
        self.status_code, self._data, self.content = status, data, b""
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("x", request=None, response=None)


KEY = "key-for-sam-0123456789abcdef"


def fake_get(url, headers=None, params=None, timeout=None):
    if (headers or {}).get("x-api-key") != KEY:
        return Resp(401)
    return Resp(200, {"name": "Sam"}) if url.endswith("/api/users/me") else Resp(404)


@pytest.fixture
def immich(tmp_path, monkeypatch):
    monkeypatch.setattr(im, "CONFIG_FILE", str(tmp_path / "immich.json"))
    monkeypatch.setattr(httpx, "get", fake_get)
    im.set_url("http://192.0.2.10:2283")
    return im


def test_status_says_whose_immich_is_connected_and_forgets_the_name(immich):
    assert immich.status("sam")["user"] == ""
    assert immich.connect("sam", KEY) == {"connected": True, "immich_user": "Sam"}
    assert immich.status("sam")["user"] == "Sam"
    assert immich.status("alex")["user"] == ""  # only your own
    assert immich.disconnect("sam") is True
    assert immich.status("sam")["user"] == ""
    assert immich._cfg().get("names", {}) == {}
    immich.connect("sam", KEY)
    assert immich.forget_person("sam") is True
    assert "sam" not in immich._cfg().get("names", {})
    assert immich.forget_person("sam") is False


def test_immich_search_is_on_unless_the_person_turned_it_off(monkeypatch):
    assert KibPrefs().immich_search is True
    people = {"sam": {"preferences": {"kib": {"immich_search": False}}}, "alex": {"preferences": {}}}
    monkeypatch.setattr(kib_person, "_person", lambda u: people.get(u))
    assert kib_person.searches_immich("sam") is False
    assert kib_person.searches_immich("alex") is True
    assert kib_person.searches_immich("") is False


def test_a_photo_search_asks_immich_only_while_the_person_keeps_it_on(monkeypatch):
    asked = []
    monkeypatch.setattr(im, "smart_search", lambda u, q, n: asked.append((u, q, n)) or [{"name": "x.jpg"}])
    on = {"sam": True, "alex": False}
    monkeypatch.setattr(kib_person, "searches_immich", lambda u: on.get(u, False))
    res = asyncio.run(media._with_immich({}, "beach", "all", SimpleNamespace(username="sam"), 48))
    assert res["immich_results"] == [{"name": "x.jpg"}] and asked == [("sam", "beach", 24)]
    res = asyncio.run(media._with_immich({}, "beach", "all", SimpleNamespace(username="alex"), 48))
    assert "immich_results" not in res and len(asked) == 1
    assert asyncio.run(media._with_immich({}, "beach", "documents", SimpleNamespace(username="sam"), 48)) == {}


def test_results_sort_newest_oldest_by_words_or_best_match(monkeypatch):
    items = [
        {"id": "a", "mtime": 200, "score": 0.5, "keyword_score": 0.1},
        {"id": "b", "mtime": 0, "score": 0.9, "keyword_score": 0.9},
        {"id": "c", "mtime": 100, "score": 0.2, "keyword_score": 0.5},
    ]
    ids = lambda xs: [x["id"] for x in xs]  # noqa: E731
    assert ids(sort_results(items, "mtime", "semantic", "q", 10, "m")) == ["a", "c", "b"]
    assert ids(sort_results(items, "oldest", "semantic", "q", 10, "m")) == ["c", "a", "b"]  # no date: last
    assert ids(sort_results(items, "keyword", "semantic", "q", 10, "m")) == ["b", "c", "a"]
    assert ids(sort_results(items, "relevance", "keyword", "q", 10, "m")) == ["b", "c", "a"]
    monkeypatch.setattr(rag_engine_search, "order_by_relevance", lambda q, xs, n, m: list(reversed(xs)))
    assert ids(sort_results(items, "relevance", "semantic", "q", 10, "m")) == ["c", "b", "a"]
