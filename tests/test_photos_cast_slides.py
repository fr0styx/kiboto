"""Photos' Play on TV: a slideshow of an album's or a selection's photos on a TV casting found. Only
photos the person may open, each a JPEG made for the TV, Next/Previous/Pause/Play/interval/Stop, one
thing per TV, and the photo's address that answers the home network only. Fake devices only."""

import io
import threading

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from backend.services import cast, cast_chromecast, cast_dlna, cast_session, cast_slides, path_access, photo_library
from tests.test_cast_service import _clean, _ids, home  # noqa: F401  (fixtures: fake TVs on the home network)


class Who:
    def __init__(self, username="sam", role="user"):
        self.username, self.role_id, self.user_id = username, role, "1"


@pytest.fixture
def photos(tmp_path, monkeypatch):
    """Three photos (one sideways, one PNG with transparency) the person may open, and a fourth
    they may not; the index answers for the first three only, as its rights would."""
    made = []
    for name, size, mode in (
        ("a.jpg", (4000, 3000), "RGB"),
        ("b.jpg", (1200, 3000), "RGB"),
        ("c.png", (800, 600), "RGBA"),
    ):
        p = tmp_path / name
        Image.new(mode, size, (30, 120, 90, 255) if mode == "RGBA" else (30, 120, 90)).save(p)
        made.append(str(p))
    secret = tmp_path / "secret.jpg"
    Image.new("RGB", (64, 64)).save(secret)
    open_to = set(made)

    def light(principal, where="1=1", params=(), extra="", leave=()):
        return [{"canonical_path": p} for p in params if p in open_to]

    monkeypatch.setattr(photo_library, "light", light)
    monkeypatch.setattr(path_access, "check_user_path_access", lambda path, principal, **k: None)
    return made + [str(secret)]


def _start(home, photos, kind="chromecast", **kw):
    show = cast_slides.start(_ids()[kind], Who(), photos, **kw)
    return cast_slides._shows[show["id"]]


# ---------------------------------------------------------------- which TVs show photos


def test_each_kind_of_tv_says_whether_it_shows_photos(home):
    found = {d["kind"]: d for d in cast.devices()["devices"]}
    assert found["chromecast"]["photos"] is True and found["airplay"]["photos"] is True
    assert found["dlna"]["photos"] is False  # its renderer lists video and sound only
    assert cast.shows_photos({"kind": "dlna", "sink": []}) is True  # says nothing: tried
    assert cast.shows_photos({"kind": "dlna", "sink": ["image/jpeg"]}) is True
    assert cast.shows_photos({"kind": "chromecast", "video": False}) is False  # a speaker
    assert cast.shows_photos({"kind": "airplay", "password": True}) is False  # pairing: films only
    assert cast.shows_photos({"kind": "other"}) is False


def test_a_speaker_or_a_tv_without_pictures_is_refused(home, photos):
    with pytest.raises(cast.SaidError) as e:
        cast_slides.start(_ids()["dlna"], Who(), photos)
    assert e.value.text["msg_key"] == "srv.cast_no_photos"
    cast.save(False)
    with pytest.raises(cast.SaidError) as e:
        cast_slides.start("cc-x", Who(), photos)
    assert e.value.text["msg_key"] == "srv.cast_off"


# ---------------------------------------------------------------- a slideshow


def test_only_photos_the_person_may_open_are_shown_in_their_order(home, photos):
    s = _start(home, list(reversed(photos)) + ["relative.jpg", photos[0]], interval=20, title="Holiday")
    assert s.paths == list(reversed(photos[:3])) and s.order == [0, 1, 2] and s.interval == 20
    with pytest.raises(cast.SaidError) as e:
        cast_slides.start(_ids()["chromecast"], Who(), [photos[3]])
    assert e.value.text["msg_key"] == "srv.cast_slides_none"
    odd = cast_slides.start(_ids()["chromecast"], Who(), photos, interval=7, shuffle=True)
    assert odd["interval"] == 10 and sorted(cast_slides._shows[odd["id"]].order) == [0, 1, 2] and odd["shuffle"]


def test_a_chromecast_shows_each_photo_as_a_jpeg_from_its_own_address(home, photos):
    s = _start(home, photos, title="Holiday")
    tv = home["tv"]
    assert cast_slides.show_next(s, 0)
    media = tv.loaded["media"]
    assert media["contentType"] == "image/jpeg" and media["metadata"]["title"] == "a"
    assert media["contentId"] == f"http://192.168.1.10:8082/api/cast/media/photo/{s.token}/1.jpg"
    first = Image.open(io.BytesIO(s.served[1]))
    assert first.format == "JPEG" and first.size == (1440, 1080)  # fits 1920 × 1080, upright
    assert cast_slides.show_next(s, 1) and cast_slides.show_next(s, 1)
    assert Image.open(io.BytesIO(s.served[3])).mode == "RGB"  # the PNG's transparency is flattened
    assert sorted(s.served) == [2, 3]  # the photo shown and the one before it
    assert cast_slides.show_next(s, 1) and s.pos == 0  # round again
    assert cast_slides.show_next(s, -1) and s.pos == 2
    st = cast_slides.view(s, "sam")
    assert st["state"] == "showing" and st["position"] == 3 and st["total"] == 3 and st["name"] == "c.png"
    assert st["title"] == "Holiday" and st["mine"] and st["device"]["name"] == "Living Room TV"
    assert cast_slides.view(s, "admin")["name"] == "" and cast_slides.view(s, "admin")["title"] == ""


def test_photos_that_cant_be_shown_are_skipped_and_an_all_bad_show_ends(home, photos, monkeypatch):
    s = _start(home, photos)
    monkeypatch.setattr(cast_slides, "picture", lambda path: None if path.endswith("a.jpg") else b"jpeg")
    assert cast_slides.show_next(s, 0) and s.pos == 1 and s.skipped == 1

    def refused(path, principal, **k):
        raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(path_access, "check_user_path_access", refused)
    assert not cast_slides.show_next(s, 1)
    assert s.state == "ended" and s.served == {} and s.skipped == 4
    with pytest.raises(cast.SaidError) as e:
        cast_slides.control(s.id, "sam", False, "next")
    assert e.value.text["msg_key"] == "srv.cast_slides_ended"


def test_an_unreadable_file_makes_no_picture(tmp_path):
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"not a picture")
    assert cast_slides.picture(str(bad)) is None
    assert cast_slides.picture(str(tmp_path / "gone.jpg")) is None


def test_controls_belong_to_who_started_it_and_administrators(home, photos):
    s = _start(home, photos)
    cast_slides.show_next(s, 0)
    assert cast_slides.control(s.id, "sam", False, "pause")["state"] == "paused"
    assert cast_slides.status(s.id, "sam", False)["paused"] is True
    assert cast_slides.control(s.id, "sam", False, "play")["state"] == "showing"
    assert cast_slides.control(s.id, "sam", False, "next") and s.jump == 1
    assert cast_slides.control(s.id, "sam", False, "previous") and s.jump == -1
    assert cast_slides.control(s.id, "sam", False, "interval", 30)["interval"] == 30
    for action, value in (("interval", 7), ("interval", True), ("rewind", None)):
        with pytest.raises(cast.SaidError):
            cast_slides.control(s.id, "sam", False, action, value)
    with pytest.raises(KeyError):
        cast_slides.status(s.id, "jo", False)
    assert cast_slides.mine("jo", False) == [] and len(cast_slides.mine("jo", True)) == 1
    assert cast_slides.status(s.id, "jo", True)["id"] == s.id
    assert cast_slides.stop(s.id, "sam", False) == {"stopped": True, "position": 1, "total": 3}
    assert not home["tv"].app and cast_slides.by_token(s.token) is None  # the TV went back home
    with pytest.raises(KeyError):
        cast_slides.stop(s.id, "sam", False)


def test_the_show_waits_its_interval_and_moves_on_at_next(home, photos, monkeypatch):
    s = _start(home, photos)
    s.interval = 0.05
    sent = []
    monkeypatch.setattr(cast_slides, "_send", lambda show, n, jpeg, title: sent.append(title))
    t = threading.Thread(target=cast_slides.run, args=(s,), daemon=True)
    t.start()
    for _ in range(200):
        if len(sent) >= 4:
            break
        threading.Event().wait(0.02)
    cast_slides.control(s.id, "sam", False, "pause")
    with s.cond:
        s.interval = 60
    cast_slides.control(s.id, "sam", False, "next")  # moves on while paused
    cast_slides._forget(s, tell_device=False)
    t.join(5)
    assert not t.is_alive() and sent[:4] == ["a", "b", "c", "a"]


def test_a_show_that_runs_out_or_loses_its_tv_ends(home, photos, monkeypatch):
    s = _start(home, photos)
    monkeypatch.setattr(cast_slides, "_send", _refuse)
    cast_slides.run(s)
    assert s.state == "lost" and cast_slides.status(s.id, "sam", False)["state"] == "lost"
    s2 = _start(home, photos)
    s2.expires = 0
    cast_slides.run(s2)
    assert s2.state == "ended"


def _refuse(show, n, jpeg, title):
    raise cast_chromecast.CastError("the TV went away")


def test_dlna_tvs_that_take_pictures_and_apple_tvs(home, photos, monkeypatch):
    real = cast._complete

    def with_pictures(dev):
        out = real(dev)
        if out and out["kind"] == "dlna":
            out["sink"] = [*out["sink"], "image/jpeg"]
        return out

    monkeypatch.setattr(cast, "_complete", with_pictures)
    s = _start(home, photos, kind="dlna")
    assert cast_slides.show_next(s, 0)
    url, action, body = home["renderer"].calls[-2]
    assert action == "SetAVTransportURI" and "object.item.imageItem.photo" in body and "image/jpeg" in body
    assert home["renderer"].calls[-1][1] == "Play"
    cast_slides.stop(s.id, "sam", False)
    assert home["renderer"].calls[-1][1] == "Stop"

    a = _start(home, photos, kind="airplay")
    assert cast_slides.show_next(a, 0)
    method, path, body, headers = home["apple"].requests[-1]
    assert (method, path) == ("PUT", "/photo") and body == a.served[1] and headers["X-Apple-Transition"] == "Dissolve"
    cast_slides.stop(a.id, "sam", False)
    assert home["apple"].requests[-1][1] == "/stop" and home["apple"].closed


def test_one_thing_per_tv_a_film_ends_the_slideshow_and_back(home, photos, tmp_path):
    s = _start(home, photos)
    cast_slides.show_next(s, 0)
    film = tmp_path / "Holiday.mp4"
    film.write_bytes(b"x" * 100)
    c = cast_session.start(_ids()["chromecast"], str(film), "Holiday.mp4", "sam")
    assert s.halt and cast_slides.mine("sam", False) == []
    s2 = _start(home, photos)
    assert cast_session.mine("sam", False) == [] and c["id"] not in cast_session._sessions
    s3 = _start(home, photos)  # a new slideshow on the same TV replaces the old one
    assert s2.halt and [x["id"] for x in cast_slides.mine("sam", False)] == [s3.id]
    cast.save(False)  # turning casting off stops every slideshow
    assert s3.halt and cast_slides.mine("sam", True) == []


def test_at_most_four_slideshows_and_old_ones_go(home, photos, monkeypatch):
    ids = _ids()
    for i in range(cast_slides.MAX_SHOWS):
        dev = dict(cast.device(ids["chromecast"]), id=f"cc-{i}")
        cast._found["devices"][dev["id"]] = dev
        cast_slides.start(dev["id"], Who(), photos)
    with pytest.raises(cast.SaidError) as e:
        cast_slides.start(ids["airplay"], Who(), photos)
    assert e.value.text["msg_key"] == "srv.cast_slides_busy"
    for s in list(cast_slides._shows.values()):
        s.ended_at = 1.0
    assert cast_slides.mine("sam", True) == []  # ended long ago: forgotten
    s = _start(home, photos, kind="airplay")
    s.expires = 0
    assert cast_slides.by_token(s.token) is None


# ---------------------------------------------------------------- the photo's address and the API


def test_the_photo_address_answers_the_tv_on_the_home_network_only(home, photos):
    import app as app_module

    s = _start(home, photos)
    cast_slides.show_next(s, 0)
    url = f"/api/cast/media/photo/{s.token}/1.jpg"
    tv = TestClient(app_module.app, client=("192.168.1.40", 40000))
    r = tv.get(url)
    assert r.status_code == 200 and r.content == s.served[1] and r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "no-store" and r.headers["transferMode.dlna.org"] == "Interactive"
    head = tv.head(url)
    assert head.status_code == 200 and head.headers["content-length"] == str(len(s.served[1]))
    for wrong in ("2.jpg", "1.png", "x.jpg", "1"):
        assert tv.get(f"/api/cast/media/photo/{s.token}/{wrong}").status_code == 404
    assert tv.get("/api/cast/media/photo/wrong/1.jpg").status_code == 404
    assert tv.get(url, headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 403
    assert TestClient(app_module.app, client=("8.8.4.4", 40000)).get(url).status_code == 403
    assert TestClient(app_module.app, client=("192.168.1.10", 40000)).get(url).status_code == 403  # this NAS
    cast_slides.stop(s.id, "sam", False)
    assert tv.get(url).status_code == 404


def test_the_api_starts_controls_lists_and_stops_a_slideshow(client, auth_headers, home, photos):
    devs = client.get("/api/cast/devices", headers=auth_headers).json()["devices"]
    tv = next(d for d in devs if d["kind"] == "chromecast")
    body = {"device": tv["id"], "paths": photos, "interval": 5, "shuffle": False, "title": "Holiday"}
    s = client.post("/api/cast/slideshows", json=body, headers=auth_headers).json()
    assert s["total"] == 3 and s["interval"] == 5 and s["state"] == "starting" and s["title"] == "Holiday"
    r = client.post(f"/api/cast/slideshows/{s['id']}/control", json={"action": "pause"}, headers=auth_headers)
    assert r.json()["paused"] is True
    bad = client.post(f"/api/cast/slideshows/{s['id']}/control", json={"action": "eject"}, headers=auth_headers)
    assert bad.status_code == 422
    odd = client.post(
        f"/api/cast/slideshows/{s['id']}/control", json={"action": "interval", "value": 7}, headers=auth_headers
    )
    assert odd.status_code == 409
    assert client.get(f"/api/cast/slideshows/{s['id']}", headers=auth_headers).json()["id"] == s["id"]
    assert [x["id"] for x in client.get("/api/cast/slideshows", headers=auth_headers).json()["slideshows"]] == [s["id"]]
    for missing in (
        client.get("/api/cast/slideshows/nope", headers=auth_headers),
        client.post("/api/cast/slideshows/nope/control", json={"action": "next"}, headers=auth_headers),
    ):
        assert missing.status_code == 404
    refused = client.post("/api/cast/slideshows", json={**body, "device": "cc-gone"}, headers=auth_headers)
    assert refused.status_code == 409 and refused.json()["error"] == "cast_no_device"
    assert client.delete(f"/api/cast/slideshows/{s['id']}", headers=auth_headers).json()["stopped"]
    assert client.delete(f"/api/cast/slideshows/{s['id']}", headers=auth_headers).status_code == 404
    assert client.post("/api/cast/slideshows", json={**body, "paths": []}, headers=auth_headers).status_code == 422


def test_photos_overview_says_whether_play_on_tv_is_offered(client, auth_headers):
    assert client.get("/api/photos/overview", headers=auth_headers).json()["cast"] is False
    cast.save(True)
    assert client.get("/api/photos/overview", headers=auth_headers).json()["cast"] is True
    cast.save(False)


def test_dlna_describes_a_photo_as_a_picture():
    meta = cast_dlna.didl("http://192.168.1.10:8082/api/cast/media/photo/t/1.jpg", "Beach", "image/jpeg", False)
    assert "object.item.imageItem.photo" in meta and "DLNA.ORG_PN=JPEG_LRG" in meta
    assert "object.item.videoItem" in cast_dlna.didl("http://x/film.mp4", "Film", "video/mp4", False)
