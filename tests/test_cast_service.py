"""Casting, the service and API: off until an administrator turns it on (asked first), devices
found by Kiboto itself or by a helper on the host's network, a film sent as it is or converted,
its controls, and the film's address, which answers the home network only. Fake devices only."""

import ipaddress
import json
import threading

import pytest
from fastapi.testclient import TestClient

from backend import docker_client, runtime
from backend.services import (
    cast,
    cast_airplay,
    cast_appletv,
    cast_chromecast,
    cast_dlna,
    cast_find,
    cast_session,
    console_shares,
    mdns_responder,
    ssrf_guard,
    video_compat,
)
from tests.test_cast_protocols import DESC, SSDP_OK, FakeAirPlay, FakeCast, FakeRenderer

CC_RAW = {
    "kind": "chromecast",
    "ip": "192.168.1.40",
    "port": 8009,
    "name": "Living Room TV",
    "model": "Chromecast",
    "txt": {"ca": "4101"},
    "via": "192.168.1.10",
}
AP_RAW = {
    "kind": "airplay",
    "ip": "192.168.1.41",
    "port": 7000,
    "name": "Bedroom",
    "model": "AppleTV6,2",
    "txt": {"features": "0x5A7FFFF7,0x1E"},
    "via": "192.168.1.10",
}
DLNA_RAW = {
    "kind": "dlna",
    "ip": "192.168.1.50",
    "port": 49152,
    "location": "http://192.168.1.50:49152/desc.xml",
    "usn": "uuid:tv-1",
    "via": "192.168.1.10",
}
MP4 = {
    "container": "mov,mp4,m4a,3gp,3g2,mj2",
    "duration": 600.0,
    "video": {"codec": "h264", "bit_depth": 8},
    "audio": {"codec": "aac"},
    "hdr": False,
}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(cast, "_found", {"at": 0.0, "devices": {}})
    monkeypatch.setattr(cast_session, "_sessions", {})
    monkeypatch.setattr(runtime, "native", lambda: True)
    monkeypatch.setattr(cast_session, "_web_port", lambda: 8082)
    # this machine's own addresses and its container bridges, never the real ones
    monkeypatch.setattr(mdns_responder, "lan_ips", lambda *a, **k: ["192.168.1.10"])
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [ipaddress.ip_network("172.17.0.0/16")])
    # the legacy AirPlay path, whether or not pyatv is installed here (test_cast_appletv.py has the other)
    monkeypatch.setattr(cast_appletv, "available", lambda: False)
    yield


@pytest.fixture
def home(monkeypatch):
    """Casting on, and three devices on the home network: a Chromecast, an Apple TV, a DLNA TV."""
    cast.save(True)
    tv, renderer = FakeCast(), FakeRenderer()
    monkeypatch.setattr(cast_chromecast, "_tls", lambda ip, port, timeout: tv)
    monkeypatch.setattr(cast_find, "discover", lambda: [dict(CC_RAW), dict(AP_RAW), dict(DLNA_RAW)])
    monkeypatch.setattr(cast_dlna, "_get", lambda url: DESC.replace(b"http://8.8.8.8/CM", b"/CM"))
    monkeypatch.setattr(cast_dlna, "_post", renderer)
    apple = FakeAirPlay()
    monkeypatch.setattr(cast_airplay.http.client, "HTTPConnection", lambda ip, port, timeout: apple)
    monkeypatch.setattr(cast_session.media_info, "probe", lambda path: dict(MP4))
    return {"tv": tv, "renderer": renderer, "apple": apple}


def _ids():
    return {d["kind"]: d["id"] for d in cast.devices()["devices"]}


# ---------------------------------------------------------------- the setting and the list


def test_off_by_default_and_the_list_needs_it_on():
    assert cast.settings() == {"enabled": False}
    with pytest.raises(cast.SaidError) as e:
        cast.devices()
    assert e.value.text["msg_key"] == "srv.cast_off"


def test_the_list_holds_the_three_kinds_with_what_each_can_do(home):
    found = cast.devices()["devices"]
    by_kind = {d["kind"]: d for d in found}
    assert by_kind["chromecast"] == {
        "id": by_kind["chromecast"]["id"],
        "name": "Living Room TV",
        "kind": "chromecast",
        "model": "Chromecast",
        "video": True,
        "volume": True,
        "password": False,
        "paired": False,
        "pairable": False,
        "photos": True,
    }
    assert by_kind["airplay"]["volume"] is False and by_kind["dlna"]["name"] == "Kitchen TV"
    assert by_kind["dlna"]["volume"] is True and by_kind["dlna"]["model"] == "Acme X1"
    kept = cast.device(by_kind["dlna"]["id"])
    assert kept["sink"] == ["video/mp4", "audio/mpeg"] and "ip" not in by_kind["dlna"]  # addresses stay inside


def test_the_list_is_kept_a_minute_and_asked_again_on_refresh(home, monkeypatch):
    asked = []
    monkeypatch.setattr(cast, "ask", lambda: asked.append(1) or [dict(CC_RAW)])
    assert cast.devices(look=False)["devices"] == [] and not asked  # only what is kept
    cast.devices()
    cast.devices()
    assert len(asked) == 1
    cast.devices(refresh=True)
    assert len(asked) == 2


def _in_thread(fn):
    out = {}
    th = threading.Thread(target=lambda: out.update(result=fn()), daemon=True)
    th.start()
    return th, out


def test_a_look_in_progress_never_holds_the_kept_list(home, monkeypatch):
    asking, answer = threading.Event(), threading.Event()

    def slow_ask():
        asking.set()
        assert answer.wait(30)
        return [dict(CC_RAW)]

    monkeypatch.setattr(cast, "ask", slow_ask)
    looker, out = _in_thread(lambda: cast.devices(refresh=True))
    assert asking.wait(30)
    # what the player asks when it opens, and finding a device, answer while the look goes on
    reader, kept = _in_thread(lambda: cast.devices(look=False))
    reader.join(30)
    assert not reader.is_alive() and kept["result"]["devices"] == []
    with pytest.raises(cast.SaidError):
        cast.device("cc-nothing")
    answer.set()
    looker.join(30)
    assert [d["kind"] for d in out["result"]["devices"]] == ["chromecast"]


def test_turning_casting_off_during_a_look_drops_what_it_found(home, monkeypatch):
    asking, answer = threading.Event(), threading.Event()
    monkeypatch.setattr(cast, "ask", lambda: (asking.set(), answer.wait(30), [dict(CC_RAW)])[2])
    looker, _out = _in_thread(lambda: cast.devices(refresh=True))
    assert asking.wait(30)
    cast.save(False)  # does not wait for the look
    answer.set()
    looker.join(30)
    assert cast._found["devices"] == {} and cast.status()["found"] == 0


def test_a_second_look_waits_for_the_first_and_uses_its_list(home, monkeypatch):
    asked = []
    monkeypatch.setattr(cast, "ask", lambda: asked.append(1) or [dict(CC_RAW)])
    seen_at = cast._found["at"]
    cast._look(seen_at)
    cast._look(seen_at)  # waited behind the first: the list is new, so it is not asked again
    assert len(asked) == 1


def test_a_renderer_that_does_not_finish_is_left_out_of_the_list(home, monkeypatch):
    slow_started, release = threading.Event(), threading.Event()
    real_complete = cast._complete

    def complete(raw):
        if raw["kind"] == "dlna":
            slow_started.set()
            release.wait(30)
        return real_complete(raw)

    def wait(futures, timeout):  # the deadline passes once the quick ones are done
        assert timeout == cast.DESCRIBE_S and slow_started.wait(30)
        for _ in range(3000):
            done = {f for f in futures if f.done()}
            if len(done) == len(futures) - 1:
                return done, set(futures) - done
            threading.Event().wait(0.01)
        raise AssertionError("the quick devices did not finish")

    monkeypatch.setattr(cast, "_complete", complete)
    monkeypatch.setattr(cast, "wait", wait)
    try:
        kinds = sorted(d["kind"] for d in cast.devices()["devices"])
    finally:
        release.set()
    assert kinds == ["airplay", "chromecast"]
    assert cast._completed([]) == []


def test_devices_that_cant_be_used_are_left_out(home, monkeypatch):
    raws = [
        {**CC_RAW, "ip": "8.8.8.8"},  # not the home network
        {**CC_RAW, "port": "8009"},
        {**AP_RAW, "txt": {"features": "0x4"}},  # an AirPlay speaker: sound only
        {**DLNA_RAW, "location": "http://192.168.1.50/broken"},
        {"kind": "telnet", "ip": "192.168.1.60", "port": 23},
    ]
    monkeypatch.setattr(cast_find, "discover", lambda: raws)

    def get(url):
        if "broken" in url:
            raise cast_dlna.DlnaError("the device answered 500")
        return DESC

    monkeypatch.setattr(cast_dlna, "_get", get)
    assert cast.devices()["devices"] == []
    no_avt = DESC.replace(b"AVTransport:1", b"Other:1")
    monkeypatch.setattr(cast_find, "discover", lambda: [dict(DLNA_RAW)])
    monkeypatch.setattr(cast_dlna, "_get", lambda url: no_avt)
    assert cast.devices(refresh=True)["devices"] == []
    with pytest.raises(cast.SaidError):
        cast.device("cc-nothing")


def test_in_dockers_own_network_a_helper_on_the_hosts_network_asks(home, monkeypatch):
    monkeypatch.setattr(runtime, "native", lambda: False)
    monkeypatch.setattr(cast, "_self", lambda: {"Config": {"Image": "ghcr.io/fr0styx/kiboto:2.1.2"}, "HostConfig": {}})
    calls = []
    out = json.dumps({"devices": [CC_RAW]}).encode() + b"\n"
    framed = b"\x02\0\0\0" + (5).to_bytes(4, "big") + b"note\n" + b"\x01\0\0\0" + len(out).to_bytes(4, "big") + out

    def request(method, path, body=None, timeout=15.0, headers=None):
        calls.append((method, path.split("?")[0], body, headers))
        if path.startswith("/containers/create"):
            return 201, {"Id": "abc"}
        if path.endswith("/start"):
            return 204, None
        return 200, {"StatusCode": 0}

    monkeypatch.setattr(docker_client, "request", request)
    monkeypatch.setattr(docker_client, "raw_request", lambda m, p, **k: (200, framed))
    assert cast.status()["how"] == "helper"
    (dev,) = cast.devices()["devices"]
    assert dev["name"] == "Living Room TV"
    create = calls[0]
    spec = create[2]
    assert create[3] == {"X-Kiboto-Elevated": "1"} and spec["Image"] == "ghcr.io/fr0styx/kiboto:2.1.2"
    assert spec["Cmd"] == [cast.FINDER] and spec["User"] == "65534:65534"
    hc = spec["HostConfig"]
    assert hc["NetworkMode"] == "host" and hc["ReadonlyRootfs"] and hc["CapDrop"] == ["ALL"] and "Binds" not in hc
    assert [c[0] for c in calls][-1] == "DELETE"  # removed when done


def test_a_helper_that_cant_be_made_or_docker_away_is_said(home, monkeypatch):
    monkeypatch.setattr(runtime, "native", lambda: False)
    monkeypatch.setattr(cast, "_self", lambda: {})
    monkeypatch.setattr(docker_client, "request", lambda *a, **k: (403, {"message": "refused"}))
    with pytest.raises(cast.SaidError) as e:
        cast.devices()
    assert e.value.text["msg_key"] == "srv.cast_find_failed"

    def away(*a, **k):
        raise docker_client.DockerUnavailable(503, "no socket", "/containers/create")

    monkeypatch.setattr(docker_client, "request", away)
    with pytest.raises(cast.SaidError):
        cast.devices(refresh=True)
    assert cast._unframe(b"plain output") == b"plain output"


def test_on_the_hosts_network_kiboto_asks_itself(monkeypatch):
    monkeypatch.setattr(runtime, "native", lambda: False)
    monkeypatch.setattr(cast, "_self", lambda: {"HostConfig": {"NetworkMode": "host"}})
    monkeypatch.setattr(cast_find, "discover", lambda: [{"kind": "x"}])
    assert cast.ask() == [{"kind": "x"}]


# ---------------------------------------------------------------- a film on a device


def test_a_chromecast_plays_an_mp4_as_it_is_and_is_controlled(home, tmp_path):
    film = tmp_path / "Holiday.mp4"
    film.write_bytes(b"x" * 100)
    s = cast_session.start(_ids()["chromecast"], str(film), "Holiday.mp4", "admin", 30)
    tv = home["tv"]
    assert s["mode"] == "direct" and not s["converted"] and s["device"]["name"] == "Living Room TV"
    url = tv.loaded["media"]["contentId"]
    c = cast_session._sessions[s["id"]]
    assert url == f"http://192.168.1.10:8082/api/cast/media/{c.token}/film.mp4" and tv.loaded["currentTime"] == 30
    assert cast_session.by_token(c.token) is c and cast_session.by_token("other") is None
    st = cast_session.control(s["id"], "admin", False, "pause")
    assert st["state"] == "paused" and st["volume"] == {"level": 0.4, "muted": False}
    assert cast_session.control(s["id"], "admin", False, "seek", 120)["position"] == 120
    assert cast_session.control(s["id"], "admin", False, "volume", 0.7)["volume"]["level"] == 0.7
    with pytest.raises(KeyError):
        cast_session.status(s["id"], "someone-else", False)
    assert cast_session.mine("someone-else", False) == [] and len(cast_session.mine("someone-else", True)) == 1
    assert cast_session.status(s["id"], "someone-else", True)["id"] == s["id"]  # an administrator may
    with pytest.raises(cast.SaidError):
        cast_session.control(s["id"], "admin", False, "rewind")
    assert cast_session.stop(s["id"], "admin", False) == {"stopped": True, "position": 120.0}
    assert cast_session.by_token(c.token) is None and not tv.app  # the TV went back to its home screen


def test_a_converted_film_streams_live_and_a_seek_starts_it_again(home, tmp_path, monkeypatch):
    monkeypatch.setattr(
        cast_session.media_info, "probe", lambda p: {**MP4, "video": {"codec": "hevc", "bit_depth": 10}}
    )
    monkeypatch.setattr(video_compat, "cached", lambda target, opts: None)
    film = tmp_path / "Film.mkv"
    film.write_bytes(b"x")
    s = cast_session.start(_ids()["chromecast"], str(film), "Film.mkv", "admin", 95)
    tv = home["tv"]
    c = cast_session._sessions[s["id"]]
    assert s["mode"] == "full" and c.live and c.offset == 95
    assert tv.loaded["media"]["contentId"].endswith("/film.mp4?start=95.000") and tv.loaded["currentTime"] == 0
    assert tv.loaded["media"]["streamType"] == "LIVE"
    tv.time = 10
    assert cast_session.status(s["id"], "admin", False)["position"] == 105  # the stream's clock plus where it began
    cast_session.control(s["id"], "admin", False, "seek", 300)
    assert c.offset == 300 and tv.loaded["media"]["contentId"].endswith("?start=300.000")
    assert cast_session.options(c).quality == "1080"


def test_a_converted_copy_already_kept_is_served_as_a_file(home, tmp_path, monkeypatch):
    kept = tmp_path / "kept.mp4"
    kept.write_bytes(b"k")
    monkeypatch.setattr(cast_session.media_info, "probe", lambda p: {**MP4, "video": {"codec": "mpeg4"}})
    monkeypatch.setattr(video_compat, "cached", lambda target, opts: str(kept))
    s = cast_session.start(_ids()["chromecast"], str(tmp_path / "a.avi"), "a.avi", "admin")
    c = cast_session._sessions[s["id"]]
    assert c.kept == str(kept) and not c.live and "start=" not in home["tv"].loaded["media"]["contentId"]


def test_a_dlna_tv_and_an_apple_tv(home, tmp_path):
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    ids = _ids()
    s = cast_session.start(ids["dlna"], str(film), "a.mp4", "kid", 65)
    actions = [a for _u, a, _b in home["renderer"].calls]
    assert actions[-3:] == ["SetAVTransportURI", "Play", "Seek"]
    st = cast_session.control(s["id"], "kid", False, "pause")
    assert st["state"] == "paused" and st["position"] == 65 and st["volume"]["level"] == 0.35
    cast_session.control(s["id"], "kid", False, "mute", True)
    assert cast_session.stop(s["id"], "kid", False)["stopped"]
    assert [a for _u, a, _b in home["renderer"].calls][-1] == "Stop"

    a = cast_session.start(ids["airplay"], str(film), "a.mp4", "kid", 150)
    apple = home["apple"]
    assert apple.requests[0][1] == "/play" and b"Start-Position: 0.250000" in apple.requests[0][2]
    assert cast_session.status(a["id"], "kid", False)["position"] == 42.5
    with pytest.raises(cast.SaidError) as e:
        cast_session.control(a["id"], "kid", False, "volume", 0.5)
    assert e.value.text["msg_key"] == "srv.cast_no_volume"
    cast_session.control(a["id"], "kid", False, "pause")
    cast_session.stop(a["id"], "kid", False)
    assert apple.requests[-1][1] == "/stop" and apple.closed


def test_refusals_cant_play_pairing_device_errors_and_a_full_house(home, tmp_path, monkeypatch):
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    ids = _ids()
    monkeypatch.setattr(cast_session.media_info, "probe", lambda p: None)
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(ids["chromecast"], str(film), "a.mp4", "admin")
    assert e.value.text["msg_key"] == "srv.cast_cant_play"
    monkeypatch.setattr(cast_session.media_info, "probe", lambda p: dict(MP4))
    home["apple"].status = 470
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(ids["airplay"], str(film), "a.mp4", "admin")
    assert e.value.text["msg_key"] == "srv.cast_pairing"
    cast._found["devices"][ids["airplay"]]["password"] = True
    with pytest.raises(cast.SaidError):
        cast_session.start(ids["airplay"], str(film), "a.mp4", "admin")
    home["tv"].fail_load = True
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(ids["chromecast"], str(film), "a.mp4", "admin")
    assert e.value.text["msg_key"] == "srv.cast_device_failed" and not cast_session._sessions
    home["tv"].fail_load = False
    monkeypatch.setattr(cast_session, "MAX_SESSIONS", 1)
    cast_session.start(ids["chromecast"], str(film), "a.mp4", "admin")
    cast_session.start(ids["chromecast"], str(film), "a.mp4", "admin")  # the same TV: replaces
    assert len(cast_session._sessions) == 1
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(ids["dlna"], str(film), "a.mp4", "admin")
    assert e.value.text["msg_key"] == "srv.cast_busy"


def test_a_lost_device_turning_off_and_expiry_end_casts(home, tmp_path, monkeypatch):
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    s = cast_session.start(_ids()["chromecast"], str(film), "a.mp4", "admin")

    def gone(ip, port, timeout):
        raise OSError("unreachable")

    monkeypatch.setattr(cast_chromecast, "_tls", gone)
    assert cast_session.status(s["id"], "admin", False)["state"] == "lost"
    assert cast_session.stop(s["id"], "admin", False)["stopped"]  # the stop is kept even so
    monkeypatch.setattr(cast_chromecast, "_tls", lambda ip, port, timeout: home["tv"])
    s = cast_session.start(_ids()["chromecast"], str(film), "a.mp4", "admin")
    cast_session._sessions[s["id"]].expires = 0
    with pytest.raises(KeyError):
        cast_session.status(s["id"], "admin", False)
    s = cast_session.start(_ids()["chromecast"], str(film), "a.mp4", "admin")
    cast.save(False)
    assert not cast_session._sessions and cast._found["devices"] == {}


def test_every_end_of_a_cast_stops_its_live_conversion(home, tmp_path, monkeypatch):
    """FM-14: stop, expiry and casting off each stop the cast's live conversion, so a TV that ignores
    Stop no longer holds a conversion slot."""
    from backend.services import video_compat

    halted = []
    monkeypatch.setattr(video_compat, "halt_viewer", lambda viewer, **_kw: halted.append(viewer) or True)
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    s = cast_session.start(_ids()["chromecast"], str(film), "a.mp4", "admin")
    cast_session.stop(s["id"], "admin", False)
    assert halted == [f"cast|{s['id']}"]
    s = cast_session.start(_ids()["chromecast"], str(film), "a.mp4", "admin")
    cast_session._sessions[s["id"]].expires = 0
    with pytest.raises(KeyError):
        cast_session.status(s["id"], "admin", False)
    assert halted[-1] == f"cast|{s['id']}"
    s = cast_session.start(_ids()["chromecast"], str(film), "a.mp4", "admin")
    cast.save(False)
    assert halted[-1] == f"cast|{s['id']}" and len(halted) == 3


def test_no_address_of_its_own_is_said(home, tmp_path, monkeypatch):
    monkeypatch.setitem(CC_RAW, "via", "")
    monkeypatch.setattr(cast_find, "via", lambda ip: "")
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    cast.devices(refresh=True)
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(_ids()["chromecast"], str(film), "a.mp4", "admin")
    assert e.value.text["msg_key"] == "srv.cast_no_address"


# ---------------------------------------------------------------- the API


@pytest.mark.real_confirmations
def test_turning_casting_on_asks_first(client, auth_headers):
    assert client.get("/api/cast/settings", headers=auth_headers).json()["enabled"] is False
    assert client.get("/api/cast/devices", headers=auth_headers).json() == {
        "enabled": False,
        "devices": [],
        "looked_at": 0,
    }
    r = client.put("/api/cast/settings", json={"enabled": True}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "network.cast"
    tok = client.post("/api/confirmations", json={"action": "network.cast", "target": ""}, headers=auth_headers)
    ok = client.put(
        "/api/cast/settings", json={"enabled": True}, headers={**auth_headers, "X-Confirm-Token": tok.json()["token"]}
    )
    assert ok.status_code == 200 and ok.json()["enabled"] is True
    assert client.put("/api/cast/settings", json={"enabled": False}, headers=auth_headers).json()["enabled"] is False


def test_the_api_lists_sends_controls_and_stops(client, auth_headers, home, tmp_path, monkeypatch):
    from backend import config

    root = tmp_path / "films"
    root.mkdir()
    (root / "Holiday.mp4").write_bytes(b"0123456789" * 10)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    devs = client.get("/api/cast/devices", headers=auth_headers).json()
    assert devs["enabled"] and len(devs["devices"]) == 3
    dev = next(d for d in devs["devices"] if d["kind"] == "chromecast")
    body = {"device": dev["id"], "path": str(root / "Holiday.mp4"), "start": 5}
    s = client.post("/api/cast/sessions", json=body, headers=auth_headers).json()
    assert s["mode"] == "direct" and s["state"] == "buffering"
    r = client.post(f"/api/cast/sessions/{s['id']}/control", json={"action": "pause"}, headers=auth_headers)
    assert r.json()["state"] == "paused"
    bad = client.post(f"/api/cast/sessions/{s['id']}/control", json={"action": "eject"}, headers=auth_headers)
    assert bad.status_code == 422
    assert client.get(f"/api/cast/sessions/{s['id']}", headers=auth_headers).json()["id"] == s["id"]
    listed = client.get("/api/cast/sessions", headers=auth_headers).json()["sessions"]
    assert [x["path"] for x in listed] == [str(root / "Holiday.mp4")]
    assert client.get("/api/cast/devices?look=false", headers=auth_headers).json()["enabled"] is True
    assert client.get("/api/cast/sessions/nope", headers=auth_headers).status_code == 404
    assert (
        client.post("/api/cast/sessions/nope/control", json={"action": "play"}, headers=auth_headers).status_code == 404
    )
    gone = client.post("/api/cast/sessions", json={**body, "device": "cc-gone"}, headers=auth_headers)
    assert gone.status_code == 409 and gone.json()["error"] == "cast_no_device"
    assert client.delete(f"/api/cast/sessions/{s['id']}", headers=auth_headers).json()["stopped"]
    assert client.delete(f"/api/cast/sessions/{s['id']}", headers=auth_headers).status_code == 404
    outside = client.post("/api/cast/sessions", json={**body, "path": "/etc/passwd"}, headers=auth_headers)
    assert outside.status_code in (403, 404)


def test_a_failed_look_is_said_by_the_api(client, auth_headers, monkeypatch):
    cast.save(True)

    def fail():
        raise cast.SaidError("Kiboto could not look on the home network.", "cast_find_failed")

    monkeypatch.setattr(cast, "ask", fail)
    r = client.get("/api/cast/devices?refresh=true", headers=auth_headers)
    assert r.status_code == 503 and r.json()["error"] == "cast_find_failed"


def _film_cast(home, tmp_path, name="Holiday.mp4"):
    film = tmp_path / name
    film.write_bytes(b"0123456789" * 10)
    s = cast_session.start(_ids()["chromecast"], str(film), name, "admin")
    return cast_session._sessions[s["id"]]


def test_the_film_address_answers_the_home_network_only_with_ranges(home, tmp_path):
    import app as app_module

    c = _film_cast(home, tmp_path)
    url = f"/api/cast/media/{c.token}/film.mp4"
    tv = TestClient(app_module.app, client=("192.168.1.40", 40000))
    r = tv.get(url, headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == b"0123456789" and r.headers["content-type"] == "video/mp4"
    assert r.headers["transferMode.dlna.org"] == "Streaming"
    assert tv.head(url).status_code == 200
    assert tv.get(f"/api/v1/cast/media/{c.token}/film.mp4").status_code == 200
    assert tv.get("/api/cast/media/wrong/film.mp4").status_code == 404
    assert tv.get(url, headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 403  # through a proxy
    assert tv.get(url, headers={"Cf-Ray": "abc"}).status_code == 403  # through a tunnel
    assert TestClient(app_module.app, client=("8.8.4.4", 40000)).get(url).status_code == 403
    assert TestClient(app_module.app, client=("127.0.0.1", 40000)).get(url).status_code == 403
    assert TestClient(app_module.app).get(url).status_code == 403  # not an address at all
    cast_session.stop(c.id, "admin", False)
    assert tv.get(url).status_code == 404  # the address ends with the cast


def test_a_live_film_address_starts_a_conversion_where_asked(home, tmp_path, monkeypatch):
    import app as app_module

    monkeypatch.setattr(cast_session.media_info, "probe", lambda p: {**MP4, "video": {"codec": "mpeg4"}})
    monkeypatch.setattr(video_compat, "cached", lambda target, opts: None)
    c = _film_cast(home, tmp_path, "Old.avi")
    opened = []

    class Live:
        halted = 0

        def chunks(self):
            yield b"moof"

        def halt(self):  # the response stops the conversion when it ends (OS9-FILESMEDIA-8)
            Live.halted += 1

    def open_stream(target, start, opts, viewer):
        opened.append((target, start, opts.mode, viewer))
        return Live()

    monkeypatch.setattr(video_compat, "open_stream", open_stream)
    tv = TestClient(app_module.app, client=("192.168.1.40", 40000))
    url = f"/api/cast/media/{c.token}/film.mp4"
    assert tv.head(url).status_code == 200 and not opened
    r = tv.get(url + "?start=42")
    assert r.status_code == 200 and r.content == b"moof" and Live.halted == 1
    assert opened == [(c.target, 42.0, "full", f"cast|{c.id}")]

    def busy(*a):
        raise video_compat.Busy("two already")

    monkeypatch.setattr(video_compat, "open_stream", busy)
    assert tv.get(url).status_code == 503


def test_the_film_address_needs_no_sign_in_and_stays_plain_http():
    from backend import auth, web_front

    assert auth.is_public_path("/api/cast/media/t/film.mp4") and auth.is_public_path("/api/v1/cast/media/t/x")
    assert not auth.is_public_path("/api/cast/sessions")
    scope = {
        "type": "http",
        "scheme": "http",
        "path": "/api/cast/media/t/film.mp4",
        "client": ("192.168.1.40", 4000),
        "headers": [(b"host", b"192.168.1.10:8082")],
        "query_string": b"",
    }
    assert web_front.redirect_target(scope) == ""


# ---------------------------------------------------------------- audit 8 (L1, L5, L6, L7)


def test_the_film_address_refuses_this_machine_and_its_container_bridges(home, tmp_path, monkeypatch):
    import app as app_module

    c = _film_cast(home, tmp_path)
    url = f"/api/cast/media/{c.token}/film.mp4"
    # a plain TCP tunnel in a container, or Docker's proxy: every visitor arrives from the bridge
    assert TestClient(app_module.app, client=("172.17.0.1", 40000)).get(url).status_code == 403
    # something on this machine itself (a tunnel on the host's network)
    assert TestClient(app_module.app, client=("192.168.1.10", 40000)).get(url).status_code == 403
    tv = TestClient(app_module.app, client=("192.168.1.40", 40000))
    assert tv.get(url).status_code == 200 and c.home_peers == {"192.168.1.40"}
    asked = []
    monkeypatch.setattr(mdns_responder, "lan_ips", lambda *a, **k: asked.append(1) or [])
    assert tv.get(url, headers={"Range": "bytes=0-1"}).status_code == 206 and not asked  # checked once
    assert console_shares.on_app_bridge("172.17.0.9") and not console_shares.on_app_bridge("192.168.1.40")


def test_a_volume_without_a_number_is_refused_not_a_crash(home, tmp_path, client, auth_headers):
    c = _film_cast(home, tmp_path)
    with pytest.raises(cast.SaidError) as e:
        cast_session.control(c.id, "admin", True, "volume", None)
    assert e.value.text["msg_key"] == "srv.cast_bad_value"
    with pytest.raises(cast.SaidError):
        cast_session.control(c.id, "admin", True, "volume", True)
    r = client.post(
        f"/api/cast/sessions/{c.id}/control", json={"action": "volume", "value": None}, headers=auth_headers
    )
    assert r.status_code == 409 and r.json()["error"] == "cast_bad_value"
    assert cast_session.control(c.id, "admin", True, "volume", 0.5)["volume"]["level"] == 0.5


class _OneAtATime:
    """A receiver connection that breaks when two requests overlap (http.client's is like that)."""

    def __init__(self):
        self.busy, self.overlap, self.commands = False, False, []
        self.polling, self.answer = threading.Event(), threading.Event()

    def status(self):
        self.busy = True
        self.polling.set()
        assert self.answer.wait(30)
        self.busy = False
        return {"state": "playing", "position": 5.0, "duration": 600.0}

    def command(self, action, value=None):
        self.overlap = self.overlap or self.busy
        self.commands.append(action)

    def close(self):
        pass


def test_a_control_waits_for_the_poll_on_the_same_receiver(home, tmp_path):
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    s = cast_session.start(_ids()["airplay"], str(film), "a.mp4", "admin")
    conn = _OneAtATime()
    cast_session._sessions[s["id"]].airplay = conn
    poll, _ = _in_thread(lambda: cast_session.status(s["id"], "admin", False))
    assert conn.polling.wait(30)
    press, done = _in_thread(lambda: cast_session.control(s["id"], "admin", False, "pause"))
    press.join(0.2)
    assert press.is_alive() and not conn.commands  # waits for the poll's answer
    conn.answer.set()
    poll.join(30)
    press.join(30)
    assert conn.commands == ["pause"] and not conn.overlap and done["result"]["state"] == "playing"
    stopper, stopped = _in_thread(lambda: cast_session.stop(s["id"], "admin", False))
    stopper.join(30)
    assert stopped["result"]["stopped"] and conn.commands == ["pause", "stop"]


def test_two_films_sent_at_once_to_one_device_keep_one_cast(home, tmp_path, monkeypatch):
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    dev = _ids()["chromecast"]
    sending, go = threading.Event(), threading.Event()
    real_send = cast_session._send

    def slow_send(c, at):
        sending.set()
        assert go.wait(30)
        real_send(c, at)

    monkeypatch.setattr(cast_session, "_send", slow_send)
    first, out = _in_thread(lambda: cast_session.start(dev, str(film), "a.mp4", "sam"))
    assert sending.wait(30)
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(dev, str(film), "a.mp4", "alex")
    assert e.value.text["msg_key"] == "srv.cast_sending"
    monkeypatch.setattr(cast_session, "MAX_SESSIONS", 1)
    with pytest.raises(cast.SaidError) as e:  # the one being sent counts toward the limit
        cast_session.start(_ids()["dlna"], str(film), "a.mp4", "alex")
    assert e.value.text["msg_key"] == "srv.cast_busy"
    go.set()
    first.join(30)
    assert list(cast_session._sessions) == [out["result"]["id"]] and not cast_session._starting
