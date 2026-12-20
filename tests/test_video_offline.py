"""Copies to watch offline (Videos P3-5): off until an administrator gives them room, a background
job that waits while the film's drive sleeps and can be cancelled, a household cap that refuses
in plain words, rights and age limits on the copy too, and copies that go with their film."""

import os
import shutil
import threading
import uuid

import av
import pytest

from backend.services import jobs, video_catalog, video_compat, video_library, video_offline, video_pipeline
from tests.media_samples import make_mkv

REAL_ENSURE_WORKER = video_offline._ensure_worker  # conftest stubs it: the tests run the queue


def _entry(path, size=1, mtime_ns=1):
    """An entry of Kib's index as the catalogue makes it (video_catalog._entry)."""
    from backend.services import video_names

    e = {
        "path": path,
        "folder": os.path.dirname(path),
        "name": os.path.basename(path),
        "size": size,
        "mtime_ns": mtime_ns,
        "mtime": mtime_ns / 1e9,
        "read": None,
        "ok": True,
        "seen": 1.0,
        "left_out": False,
        "indexed": True,
    }
    e.update(video_names.classify(path, {}, set(), e["mtime"]))
    return e


@pytest.fixture()
def film(monkeypatch, tmp_path):
    """A two-second film Kib's index knows, in a folder of the pool; its drive awake."""
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    monkeypatch.setitem(video_compat._encoder_choice, "codec", "libx264")
    monkeypatch.setitem(video_pipeline._hw_state, "decode", "")
    folder = os.path.realpath(os.path.join(os.environ["POOL_PATH"], f"voff-{uuid.uuid4().hex[:8]}"))
    os.makedirs(folder)
    path = make_mkv(os.path.join(folder, "Film (1999).mkv"), seconds=2)
    st = os.stat(path)
    index = {path: _entry(path, st.st_size, st.st_mtime_ns)}
    monkeypatch.setattr(video_catalog, "by_path", lambda p: index.get(p))
    monkeypatch.setattr(video_catalog, "entries", lambda: list(index.values()))
    monkeypatch.setattr(video_library, "asleep", lambda p: False)
    yield path, index
    shutil.rmtree(folder, ignore_errors=True)


def _on(mb=2048):
    video_offline.set_cap(mb)


def test_off_by_default_and_hidden(client, auth_headers, film):
    path, _index = film
    overview = client.get("/api/videos/offline", headers=auth_headers).json()
    assert overview["enabled"] is False and overview["cap_bytes"] == 0 and overview["copies"] == []
    r = client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    assert r.status_code == 404 and r.json()["error"] == "offline_off"
    assert client.get("/api/videos/item", params={"path": path}, headers=auth_headers).json()["offline"] is None
    assert video_offline.jobs_of("admin") == []


def test_only_an_administrator_sets_the_cap_and_only_to_an_offered_size(client, auth_headers, film):
    from tests.test_videos_app import _login

    kid = _login(client, f"vo_{uuid.uuid4().hex[:6]}", "kid")
    assert client.put("/api/videos/offline/settings", json={"cap_mb": 2048}, headers=kid).status_code == 403
    assert client.put("/api/videos/offline/settings", json={"cap_mb": 777}, headers=auth_headers).status_code == 422
    r = client.put("/api/videos/offline/settings", json={"cap_mb": 2048}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["cap_bytes"] == 2048 * 1024 * 1024
    assert r.json()["can_set"] is True and 0 in r.json()["choices_mb"]
    assert client.get("/api/videos/offline", headers=kid).json()["can_set"] is False


def test_a_copy_is_made_in_the_background_and_downloaded_by_the_films_name(client, auth_headers, film):
    path, _index = film
    _on()
    r = client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    assert r.status_code == 202, r.text
    assert r.json()["job"]["status"] == "queued" and r.json()["copy"] is None
    job_id = r.json()["job"]["id"]
    assert any(j["id"] == job_id and j["kind"] == "video" for j in jobs.job_manager.list("admin")["active"])
    again = client.post("/api/videos/offline", json={"path": path}, headers=auth_headers).json()
    assert again["job"]["id"] == job_id  # the same job, not a second one
    assert video_offline.run_next() is True
    state = client.get("/api/videos/offline/item", params={"path": path}, headers=auth_headers).json()
    assert state["job"]["status"] == "done" and state["copy"]["name"] == "Film (1999).mkv"
    assert state["copy"]["bytes"] > 0
    assert video_offline.run_next() is False
    item = client.get("/api/videos/item", params={"path": path}, headers=auth_headers).json()
    assert item["offline"]["copy"]["bytes"] == state["copy"]["bytes"]
    got = client.get("/api/videos/offline/file", params={"path": path}, headers=auth_headers)
    assert got.status_code == 200 and got.headers["content-type"] == "video/mp4"
    assert got.headers["content-disposition"] == "attachment; filename*=utf-8''Film%20%281999%29%20%28phone%29.mp4"
    assert "no-store" in got.headers["cache-control"]
    tmp = os.path.join(os.path.dirname(video_offline.root()), "dl.mp4")
    with open(tmp, "wb") as f:
        f.write(got.content)
    with av.open(tmp) as src:
        v, a = src.streams.video[0], src.streams.audio[0]
        assert v.codec_context.name == "h264" and a.codec_context.name == "aac" and a.codec_context.channels == 2
    # kept in Kiboto's data folder, never next to the film; no answer names where
    assert os.listdir(os.path.dirname(path)) == ["Film (1999).mkv"]
    overview = client.get("/api/videos/offline", headers=auth_headers)
    assert [c["path"] for c in overview.json()["copies"]] == [path]
    assert overview.json()["used_bytes"] >= state["copy"]["bytes"]
    for answer in (overview.text, client.get("/api/videos/item", params={"path": path}, headers=auth_headers).text):
        assert "cache" not in answer and video_offline.root() not in answer
    assert client.delete("/api/videos/offline", params={"path": path}, headers=auth_headers).json()["copy"] is None
    assert client.get("/api/videos/offline/file", params={"path": path}, headers=auth_headers).status_code == 404
    assert client.delete("/api/videos/offline", params={"path": path}, headers=auth_headers).status_code == 404


def test_it_waits_while_the_drive_sleeps_and_never_reads_it(client, auth_headers, film, monkeypatch):
    path, _index = film
    _on()
    monkeypatch.setattr(video_library, "asleep", lambda p: True)
    monkeypatch.setattr(video_offline, "make", lambda job: pytest.fail("a sleeping drive was read"))
    job_id = client.post("/api/videos/offline", json={"path": path}, headers=auth_headers).json()["job"]["id"]
    assert video_offline.run_next() is False
    state = client.get("/api/videos/offline/item", params={"path": path}, headers=auth_headers).json()
    assert state["job"]["status"] == "queued" and state["job"]["waiting"] == "disk"
    listed = next(j for j in jobs.job_manager.list("admin")["active"] if j["id"] == job_id)
    assert listed["detail"] == "Waiting for the disk to wake up" and listed["detail_id"] == "jobs.d.offline_disk"


def test_a_job_is_cancelled_waiting_or_while_it_converts(client, auth_headers, film, monkeypatch):
    path, _index = film
    _on()
    client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    r = client.delete("/api/videos/offline", params={"path": path}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["job"]["status"] == "cancelled"
    assert video_offline.run_next() is False
    # cancelled from the Jobs centre while it converts: the half-made copy is removed
    job_id = client.post("/api/videos/offline", json={"path": path}, headers=auth_headers).json()["job"]["id"]
    real = video_compat.convert_offline

    def convert(src, part, opts, stop):
        assert jobs.job_manager.cancel(job_id, owner="admin") is True
        assert stop.is_set() is True
        return real(src, part, opts, stop)

    monkeypatch.setattr(video_compat, "convert_offline", convert)
    assert video_offline.run_next() is True
    state = video_offline.state("admin", path)
    assert state["job"]["status"] == "cancelled" and state["copy"] is None
    assert [n for n in os.listdir(os.path.dirname(video_offline._base("admin", path)))] == []


def test_the_cap_refuses_in_plain_words(client, auth_headers, film, monkeypatch):
    path, _index = film
    _on()
    monkeypatch.setattr(video_offline, "used_bytes", lambda: video_offline.cap_bytes())
    r = client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    assert r.status_code == 507 and r.json()["error"] == "offline_full"
    assert "full" in r.json()["detail"] and "Delete a copy" in r.json()["detail"]


def test_a_copy_that_would_pass_the_cap_stops_and_goes(client, auth_headers, film, monkeypatch):
    path, _index = film
    _on()
    monkeypatch.setattr(video_offline, "SIZE_CHECK_S", 0.0)
    monkeypatch.setattr(video_offline, "cap_bytes", lambda: 1000)  # room for 1000 bytes only
    client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    assert video_offline.run_next() is True
    state = video_offline.state("admin", path)
    assert state["job"]["status"] == "error" and state["job"]["error_key"] == "offline_too_big"
    assert "would not fit" in state["job"]["error"] and state["copy"] is None
    assert not os.path.exists(video_offline._base("admin", path) + ".part")


def test_rights_and_age_limits_apply_to_the_copy(client, auth_headers, film, monkeypatch):
    from backend.api import videos_online
    from backend.services import video_ratings

    path, _index = film
    _on()
    client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    video_offline.run_next()
    assert video_offline.copy_file("admin", path)
    # an age limit set later: the film is refused, and its copy goes when the person's list is read
    monkeypatch.setattr(video_ratings, "gate", lambda user: lambda item: False)
    assert client.get("/api/videos/offline/file", params={"path": path}, headers=auth_headers).status_code == 404
    assert client.post("/api/videos/offline", json={"path": path}, headers=auth_headers).status_code == 404
    assert client.get("/api/videos/offline", headers=auth_headers).json()["copies"] == []
    assert video_offline.copy_file("admin", path) is None
    monkeypatch.setattr(video_ratings, "gate", lambda user: None)
    # a folder the person may not open, and a film Kib's index doesn't know, have no copy
    monkeypatch.setattr(videos_online, "indexed_path_checker", lambda p: lambda q: False)
    assert client.post("/api/videos/offline", json={"path": path}, headers=auth_headers).status_code == 404


def test_another_persons_copy_is_theirs_alone(client, auth_headers, film):
    from tests.test_videos_app import _login

    path, _index = film
    _on()
    client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    video_offline.run_next()
    other = _login(client, f"vo_{uuid.uuid4().hex[:6]}", "admin")
    assert client.get("/api/videos/offline/file", params={"path": path}, headers=other).status_code == 404
    assert client.get("/api/videos/offline", headers=other).json()["copies"] == []
    assert client.delete("/api/videos/offline", params={"path": path}, headers=other).status_code == 404
    assert video_offline.copy_file("admin", path)


def test_a_copy_goes_when_its_film_changes_or_is_deleted(client, auth_headers, film):
    path, index = film
    _on()
    client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    video_offline.run_next()
    index[path] = {**index[path], "mtime_ns": index[path]["mtime_ns"] + 1}  # the index saw a new version
    page = client.get("/api/videos/item", params={"path": path}, headers=auth_headers).json()
    assert page["offline"]["copy"] is None  # the page offers no stale copy
    assert client.get("/api/videos/offline/file", params={"path": path}, headers=auth_headers).status_code == 404
    assert video_offline.copy_file("admin", path) is None
    index[path] = {**index[path], "mtime_ns": index[path]["mtime_ns"] - 1}
    client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    video_offline.run_next()
    other = os.path.join(os.path.dirname(path), "Other.mkv")
    index[other] = _entry(other)
    del index[path]  # deleted: gone from the index
    assert client.get("/api/videos/offline", headers=auth_headers).json()["copies"] == []
    assert video_offline.copy_file("admin", path) is None


def test_turning_it_off_stops_jobs_and_removes_every_copy(client, auth_headers, film):
    path, _index = film
    _on()
    client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    video_offline.run_next()
    other = os.path.join(os.path.dirname(path), "Other.mkv")
    _index[other] = _entry(other)
    waiting = client.post("/api/videos/offline", json={"path": other}, headers=auth_headers).json()["job"]
    assert waiting["status"] == "queued"
    client.put("/api/videos/offline/settings", json={"cap_mb": 0}, headers=auth_headers)
    assert video_offline.copy_file("admin", path) is None and video_offline.used_bytes() == 0
    assert video_offline.state("admin", other)["job"]["status"] == "cancelled"


def test_three_at_a_time_per_person_and_no_encrypted_folders(client, auth_headers, film, monkeypatch):
    from backend.api import videos_offline

    path, index = film
    _on()
    folder = os.path.dirname(path)
    for n in range(4):
        p = os.path.join(folder, f"F{n}.mkv")
        index[p] = _entry(p)
        r = client.post("/api/videos/offline", json={"path": p}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "offline_busy"
    monkeypatch.setattr(videos_offline, "inside_encrypted", lambda p, resolve=True: p.startswith(folder + "/"))
    r = client.post("/api/videos/offline", json={"path": path}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "offline_encrypted"


def test_an_encrypted_film_found_at_conversion_and_a_failure_end_the_job(film, monkeypatch):
    path, _index = film
    _on()
    video_offline.start("admin", path)
    monkeypatch.setattr(video_compat, "keeps", lambda p: False)
    video_offline.run_next()
    assert video_offline.state("admin", path)["job"]["error_key"] == "offline_encrypted"
    monkeypatch.setattr(video_compat, "keeps", lambda p: True)
    video_offline.start("admin", path)
    monkeypatch.setattr(video_compat, "convert_offline", lambda *a, **_kw: (_ for _ in ()).throw(OSError("bad")))
    assert video_offline.run_next() is True
    assert video_offline.state("admin", path)["job"]["error_key"] == "offline_failed"


def test_the_worker_runs_the_queue_and_ends_when_it_is_empty(film, monkeypatch):
    path, _index = film
    _on()
    made = threading.Event()
    monkeypatch.setattr(video_offline, "make", lambda job: (video_offline._finish(job, "done"), made.set()))
    monkeypatch.setattr(video_offline, "_lowest_priority", lambda: None)
    video_offline.start("admin", path)
    REAL_ENSURE_WORKER()
    assert made.wait(10)
    thread = video_offline._worker["thread"]
    if thread is not None:
        thread.join(10)
    assert video_offline._worker["thread"] is None


def test_the_lowest_priority_is_asked_only_on_linux(monkeypatch):
    asked = []
    monkeypatch.setattr(os, "setpriority", lambda *a: asked.append(a), raising=False)
    monkeypatch.setattr(video_offline.sys, "platform", "darwin")
    video_offline._lowest_priority()
    assert not asked  # elsewhere a thread's id could name another process
    monkeypatch.setattr(video_offline.sys, "platform", "linux")
    video_offline._lowest_priority()
    assert asked and asked[0][2] == 19
