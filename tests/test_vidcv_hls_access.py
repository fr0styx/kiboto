"""HLS pieces belong to the person who started the playback: anyone else (signed in or not, with or
without a signed piece address) is refused, and nothing is converted for them. The encoder is a
fake here: no piece is ever made."""

import os
import shutil
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.services import hls
from backend.users_db import create_user
from tests.media_samples import make_mkv


@pytest.fixture()
def here(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(hls, "_sessions", {})
    monkeypatch.setattr(hls, "_start_sweeper", lambda: None)
    started: list = []
    monkeypatch.setattr(hls, "_start", lambda s, n, **_kw: started.append((s.id, n)))
    folder = os.path.join(os.environ["POOL_PATH"], f"vhl-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    yield folder, started
    shutil.rmtree(folder, ignore_errors=True)


def _login(client, username, role_id="share_user", password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_a_piece_is_refused_to_anyone_but_the_person_who_started_it(client, auth_headers, here):
    folder, started = here
    clip = make_mkv(os.path.join(folder, "film.mkv"), seconds=2)
    r = client.post("/api/fs/hls", json={"path": clip}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    base = body["playlist_url"].rsplit("/", 1)[0]
    signed_piece = next(
        line
        for line in client.get(body["playlist_url"], headers=auth_headers).text.split("\n")
        if line.startswith("0.ts")
    )

    other = _login(client, f"den_{uuid.uuid4().hex[:6]}")
    assert client.get(body["playlist_url"], headers=other).status_code == 404
    assert client.get(f"{base}/0.ts", headers=other).status_code == 404
    assert client.get(f"{base}/{signed_piece}", headers=other).status_code == 404  # another's signature opens nothing
    # ending someone else's playback ends nothing
    assert client.delete(f"/api/fs/hls/{body['session']}", headers=other).status_code == 200
    assert hls.get(body["session"], "admin").id == body["session"]

    # signed out, even with the owner's signed address
    stranger = TestClient(client.app)
    assert stranger.get(f"{base}/{signed_piece}").status_code in (401, 403)
    assert stranger.get(body["playlist_url"]).status_code in (401, 403)
    assert started == []  # nothing was converted for any of them

    # the owner's own request is what starts the encoder (here a fake that makes nothing)
    s = hls.get(body["session"], "admin")
    with pytest.raises(TimeoutError):
        hls.segment(s, 0, wait=0.01)
    assert started and set(started) == {(body["session"], 0)}


def test_a_person_who_may_not_open_the_film_gets_no_session(client, here, monkeypatch):
    from fastapi import HTTPException

    from backend.api.files import media_player

    folder, started = here
    clip = make_mkv(os.path.join(folder, "film.mkv"), seconds=2)
    other = _login(client, f"den_{uuid.uuid4().hex[:6]}")

    def refuse(path, principal, **_kw):
        if principal.username != "admin":
            raise HTTPException(status_code=403, detail="No access")

    monkeypatch.setattr(media_player, "check_user_path_access", refuse)
    r = client.post("/api/fs/hls", json={"path": clip}, headers=other)
    assert r.status_code == 403
    assert hls._sessions == {} and started == []
    assert not os.path.isdir(hls.cache_dir()) or os.listdir(hls.cache_dir()) == []
