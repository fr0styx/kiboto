"""Whether another device sends files now (a restart at night waits for it): counted on every port, never touched."""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend import incoming


@pytest.fixture
def clock(monkeypatch):
    now = {"at": 1000.0}
    monkeypatch.setattr(incoming, "_clock", lambda: now["at"])
    monkeypatch.setattr(incoming, "_open", {})
    monkeypatch.setattr(incoming, "_files", set())
    monkeypatch.setitem(incoming._last, "file", -incoming.QUIET_SECS)
    return now


@pytest.fixture
def client(clock):
    app, seen = FastAPI(), []

    @app.api_route("/x", methods=["GET", "POST", "PUT"])
    async def take(request: Request, wait: float = 0):
        body = await request.body()
        clock["at"] += wait
        seen.append(incoming.at_work())
        if request.query_params.get("break"):
            raise RuntimeError("gone")
        return len(body)

    app.add_middleware(incoming.Incoming)
    client = TestClient(app, raise_server_exceptions=False)
    client.seen = seen
    return client


def test_a_file_counts_while_it_comes_and_a_minute_after(client, clock):
    assert client.post("/x", content=b"a" * 70_000).json() == 70_000  # passed on whole
    assert client.seen == ["file"] and incoming.at_work() == "file"  # the next piece may follow
    clock["at"] += incoming.QUIET_SECS
    assert incoming.at_work() == ""


def test_a_file_without_a_size_counts_and_a_click_or_a_look_does_not(client):
    client.post("/x", json={"on": True})
    client.get("/x")
    assert client.seen == ["", ""] and incoming.at_work() == ""
    client.put("/x", content=iter([b"small"]))  # sent in chunks, as WebDAV programs do
    assert client.seen[-1] == "file"


def test_a_long_change_counts_until_it_ends_also_when_it_fails(client):
    assert client.post("/x?wait=5&break=1").status_code == 500
    assert client.seen == ["change"] and incoming.at_work() == ""


def test_every_port_kiboto_answers_itself_counts(monkeypatch):
    import uvicorn

    from backend import main
    from backend.services import peer_listener, webdav_engine, webdav_front

    assert incoming.Incoming in [m.cls for m in main.app.user_middleware]
    assert incoming.Incoming in [m.cls for m in peer_listener.app().user_middleware]
    made = []

    def config(app, **_kw):
        made.append(app)
        raise OSError("stop")

    monkeypatch.setattr(uvicorn, "Config", config)
    with pytest.raises(OSError, match="stop"):
        webdav_front.Front().start(0, 1, webdav_engine.gate(), host="127.0.0.1")
    assert isinstance(made[0], incoming.Incoming)
