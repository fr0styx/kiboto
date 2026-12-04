"""AirPlay 2 on newer Apple TVs through pyatv: pairing once with the PIN the TV shows (credentials
kept sealed, "Forget this device"), pyatv asked about the one home-network address only, a paired TV
sent the same short-lived address, its controls, and casting as before without pyatv. A fake pyatv
stands in (no network); one test reads the real library where it is installed (CI, the image)."""

import asyncio
import inspect
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

from backend import config
from backend.services import cast, cast_appletv, cast_find, cast_session
from tests.test_cast_service import AP_RAW, MP4

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TV_ID = "AA:BB:CC:DD:EE:01"
PIN = "4321"
CREDS = "Dummy-Pairing-77"
PAIRED_AP = {**AP_RAW, "txt": {"features": "0x5A7FFFF7,0x1E", "deviceid": TV_ID.lower(), "pw": "1"}}


class Err(Exception):
    pass


class Refused(Exception):
    pass


class NotSupported(Exception):
    pass


class Service:
    def __init__(self, props):
        self.properties = props
        self.credentials = None


class Conf:
    def __init__(self, address="192.168.1.41", deviceid=TV_ID):
        self.address = address
        self.service = Service({"deviceid": deviceid, "features": "0x5A7FFFF7,0x1E"})
        self.creds = {}

    def get_service(self, proto):
        return self.service if proto == "airplay" else None

    def set_credentials(self, proto, creds):
        self.creds[proto] = creds
        return True


class Handler:
    def __init__(self, conf, tv):
        self.service, self.tv = conf.service, tv
        self.has_paired = self.began = self.closed = False
        self.code = ""

    async def begin(self):
        if self.tv.fail_begin:
            raise Err("the TV said no")
        self.began = True

    def pin(self, code):
        self.code = str(code).zfill(4)

    async def finish(self):
        if self.code != PIN:
            raise Err("wrong PIN")
        self.service.credentials = CREDS
        self.has_paired = True

    async def close(self):
        self.closed = True


class FakeTV:
    """The parts of pyatv Kiboto uses, as one Apple TV at 192.168.1.41 would answer them."""

    def __init__(self):
        self.answers = [Conf()]
        self.scanned, self.handlers, self.played, self.calls = [], [], [], []
        self.fail_begin = False
        self.refuse_play = None  # an exception play_url raises at once
        self.ends_at_once = False
        self.refuse_connect = None
        self.no_remote = self.no_metadata = False
        self.connected_with = None
        self.closed = 0
        self.stopping = None

    async def scan(self, loop, timeout, hosts, protocol):
        self.scanned.append((list(hosts), protocol))
        return self.answers

    async def pair(self, conf, proto, loop, name):
        handler = Handler(conf, self)
        handler.shown_as = name
        self.handlers.append(handler)
        return handler

    async def connect(self, conf, loop):
        if self.refuse_connect:
            raise self.refuse_connect
        self.connected_with = dict(conf.creds)
        tv = self

        class Stream:
            async def play_url(self, url, position=0):
                tv.played.append((url, position))
                if tv.refuse_play:
                    raise tv.refuse_play
                if tv.ends_at_once:
                    return
                tv.stopping = asyncio.Event()
                await tv.stopping.wait()

        class Remote:
            async def _do(self, what, *args):
                if tv.no_remote and what != "stop":
                    raise NotSupported(what)
                tv.calls.append((what, *args))
                if what == "stop" and tv.stopping:
                    tv.stopping.set()

            async def play(self):
                await self._do("play")

            async def pause(self):
                await self._do("pause")

            async def set_position(self, pos):
                await self._do("seek", pos)

            async def stop(self):
                await self._do("stop")

        class Metadata:
            async def playing(self):
                if tv.no_metadata:
                    raise NotSupported("metadata")
                return SimpleNamespace(device_state=SimpleNamespace(name="Paused"), position=42, total_time=600)

        def close():
            tv.closed += 1
            return set()

        return SimpleNamespace(stream=Stream(), remote_control=Remote(), metadata=Metadata(), close=close)

    def lib(self):
        return SimpleNamespace(
            scan=self.scan,
            pair=self.pair,
            connect=self.connect,
            airplay="airplay",
            errors=(Err, Refused, NotSupported, OSError),
            refused=(Refused,),
            not_supported=NotSupported,
        )


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(cast, "_found", {"at": 0.0, "devices": {}})
    monkeypatch.setattr(cast_session, "_sessions", {})
    monkeypatch.setattr(cast_appletv, "_pairings", {})
    monkeypatch.setattr(cast_session, "_web_port", lambda: 8082)
    monkeypatch.setattr(cast_session.runtime, "native", lambda: True)
    path = os.path.join(config.DATA_DIR, cast_appletv.PAIRED_FILE)
    if os.path.exists(path):
        os.remove(path)
    yield
    if os.path.exists(path):
        os.remove(path)


@pytest.fixture
def tv(monkeypatch):
    """Casting on, pyatv there (a fake), and one Apple TV on the home network that asks to be paired."""
    cast.save(True)
    fake = FakeTV()
    monkeypatch.setattr(cast_appletv, "_lib", fake.lib)
    monkeypatch.setattr(cast_appletv, "available", lambda: True)
    monkeypatch.setattr(cast_appletv, "PLAY_CHECK_S", 0.05)
    monkeypatch.setattr(cast_find, "discover", lambda: [dict(PAIRED_AP)])
    monkeypatch.setattr(cast_session.media_info, "probe", lambda path: dict(MP4))
    return fake


def _apple():
    return cast.devices(refresh=True)["devices"][0]


def _pair(fake):
    dev = cast.device(_apple()["id"])
    started = cast_appletv.begin_pairing(dev, "admin")
    return cast_appletv.finish_pairing(started["pairing"], PIN, "admin")


# ---------------------------------------------------------------- the library is there, and only used by casting


def test_pyatv_is_in_the_image_deps_and_offers_what_kiboto_calls():
    for lock in ("requirements.lock", "requirements-dev.lock"):
        with open(os.path.join(ROOT, lock), encoding="utf-8") as f:
            text = f.read()
        for name in ("pyatv", "aiohttp", "zeroconf"):
            block = re.search(rf"^{name}==[^\n]+\n((?:    --hash=sha256:[0-9a-f]{{64}}[ \\]*\n)+)", text, re.M)
            assert block, f"{name} is not hash-locked in {lock}"
    with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as f:
        asked = f.read()
    assert re.search(r"^pyatv==", asked, re.M) and re.search(r"^aiohttp>=", asked, re.M)
    pyatv = pytest.importorskip("pyatv")  # installed from the lock in CI and in the image
    lib = cast_appletv._lib()
    assert lib.scan is pyatv.scan and str(lib.airplay) == "Protocol.AirPlay"
    assert {"hosts", "protocol", "timeout"} <= set(inspect.signature(pyatv.scan).parameters)
    assert "kwargs" in inspect.signature(pyatv.pair).parameters  # name= reaches the pairing handler
    from pyatv import interface
    from pyatv.protocols.airplay.pairing import AirPlayPairingHandler

    for method in ("begin", "finish", "pin", "close"):
        assert callable(getattr(AirPlayPairingHandler, method))
    assert isinstance(AirPlayPairingHandler.has_paired, property)
    for method in ("play", "pause", "set_position", "stop"):
        assert inspect.iscoroutinefunction(getattr(interface.RemoteControl, method))
    assert inspect.iscoroutinefunction(interface.Stream.play_url)
    assert inspect.iscoroutinefunction(interface.Metadata.playing)
    refused = sorted(e.__name__ for e in lib.refused)
    assert refused == ["AuthenticationError", "InvalidCredentialsError", "NoCredentialsError"]  # gitleaks:allow (names)


def test_the_app_starts_without_importing_pyatv(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    path = os.pathsep.join(p for p in (ROOT, os.environ.get("PYTHONPATH", "")) if p)
    env = {**os.environ, "DATA_DIR": str(data), "PYTHONPATH": path, "USERS_DB_PATH": str(data / "users.db")}
    code = (
        "import importlib.util, sys, backend.main, backend.api.cast;"
        "print(importlib.util.find_spec('pyatv') is not None, file=sys.stderr);"
        "print([m for m in ('pyatv', 'zeroconf') if m in sys.modules])"
    )
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip().splitlines()[-1] == "[]"


def test_without_the_library_it_is_said_and_never_imported_at_load(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyatv", None)
    with pytest.raises(cast_appletv.AppleTVError, match="not installed"):
        cast_appletv._lib()
    cast_appletv._installed.cache_clear()
    try:
        assert cast_appletv.available() is False
    finally:
        cast_appletv._installed.cache_clear()


# ---------------------------------------------------------------- pairing


def test_an_admin_pairs_once_with_the_pin_and_the_credentials_are_kept_sealed(tv):
    dev = _apple()
    assert dev["password"] and dev["pairable"] and not dev["paired"]
    started = cast_appletv.begin_pairing(cast.device(dev["id"]), "admin")
    assert started["name"] == "Bedroom" and started["expires_in"] == 120
    assert tv.scanned == [(["192.168.1.41"], "airplay")]  # the one address, AirPlay only
    handler = tv.handlers[0]
    assert handler.began and handler.shown_as == "Kiboto"
    with pytest.raises(cast.SaidError) as e:  # a wrong PIN ends that pairing
        cast_appletv.finish_pairing(started["pairing"], "0000", "admin")
    assert e.value.text["msg_key"] == "srv.cast_pair_pin" and handler.closed
    with pytest.raises(cast.SaidError) as e:
        cast_appletv.finish_pairing(started["pairing"], PIN, "admin")
    assert e.value.text["msg_key"] == "srv.cast_pair_gone"

    done = _pair(tv)
    assert done == {"paired": True, "id": TV_ID, "name": "Bedroom"} and tv.handlers[-1].closed
    with open(os.path.join(config.DATA_DIR, cast_appletv.PAIRED_FILE), encoding="utf-8") as f:
        raw = f.read()
    assert CREDS not in raw and json.loads(raw)["devices"][TV_ID]["secret"].startswith("enc2:")
    assert cast_appletv.credentials(TV_ID) == CREDS
    listed = cast_appletv.paired()
    assert [(p["id"], p["name"]) for p in listed] == [(TV_ID, "Bedroom")] and "secret" not in listed[0]
    assert _apple()["paired"] is True

    assert cast_appletv.forget(TV_ID) is True and cast_appletv.forget(TV_ID) is False
    assert cast_appletv.credentials(TV_ID) == "" and _apple()["paired"] is False


def test_pairing_is_refused_for_other_devices_addresses_and_answers(tv, monkeypatch):
    dev = cast.device(_apple()["id"])
    for other in ({**dev, "kind": "chromecast"}, {**dev, "pair_id": ""}):
        with pytest.raises(cast.SaidError) as e:
            cast_appletv.begin_pairing(other, "admin")
        assert e.value.text["msg_key"] == "srv.cast_pair_unavailable"
    for answers in ([], [Conf(address="192.168.1.99")], [Conf(deviceid="AA:BB:CC:DD:EE:99")]):
        tv.answers = answers  # nothing, another address, another device
        with pytest.raises(cast.SaidError) as e:
            cast_appletv.begin_pairing(dev, "admin")
        assert e.value.text["msg_key"] == "srv.cast_pair_failed"
    tv.answers = [Conf()]
    for ip in ("8.8.8.8", "fe80::1", "127.0.0.1"):  # never the internet, IPv6 or this machine
        with pytest.raises(cast.SaidError):
            cast_appletv.begin_pairing({**dev, "ip": ip}, "admin")
    assert all(hosts == ["192.168.1.41"] for hosts, _p in tv.scanned)
    tv.fail_begin = True
    with pytest.raises(cast.SaidError) as e:
        cast_appletv.begin_pairing(dev, "admin")
    assert e.value.text["msg_key"] == "srv.cast_pair_failed" and tv.handlers[-1].closed
    tv.fail_begin = False
    monkeypatch.setattr(cast_appletv, "available", lambda: False)
    with pytest.raises(cast.SaidError) as e:
        cast_appletv.begin_pairing(dev, "admin")
    assert e.value.text["msg_key"] == "srv.cast_pair_unavailable"


def test_pairings_wait_a_while_are_counted_and_end_when_casting_goes_off(tv, monkeypatch):
    dev = cast.device(_apple()["id"])
    monkeypatch.setattr(cast_appletv, "MAX_PAIRINGS", 1)
    first = cast_appletv.begin_pairing(dev, "admin")
    with pytest.raises(cast.SaidError) as e:
        cast_appletv.begin_pairing(dev, "admin")
    assert e.value.text["msg_key"] == "srv.cast_pair_busy"
    cast_appletv._pairings[first["pairing"]].expires = 0  # waited too long: gone, and room again
    second = cast_appletv.begin_pairing(dev, "admin")
    assert tv.handlers[0].closed and first["pairing"] not in cast_appletv._pairings
    assert cast_appletv.cancel_pairing(second["pairing"]) and not cast_appletv.cancel_pairing(second["pairing"])
    third = cast_appletv.begin_pairing(dev, "admin")
    cast_appletv._pairings[third["pairing"]].expires = 0
    with pytest.raises(cast.SaidError) as e:
        cast_appletv.finish_pairing(third["pairing"], PIN, "admin")
    assert e.value.text["msg_key"] == "srv.cast_pair_gone" and tv.handlers[2].closed

    def full_meanwhile(handler):  # another pairing took the last place while this one started
        cast_appletv._pairings["other"] = cast_appletv._Pairing(None, dev, "admin", 9e12)
        return handler

    real_begin = cast_appletv._begin

    async def racing(d):
        return full_meanwhile(await real_begin(d))

    monkeypatch.setattr(cast_appletv, "_begin", racing)
    with pytest.raises(cast.SaidError) as e:
        cast_appletv.begin_pairing(dev, "admin")
    assert e.value.text["msg_key"] == "srv.cast_pair_busy" and tv.handlers[-1].closed
    cast_appletv._pairings.clear()
    monkeypatch.setattr(cast_appletv, "_begin", real_begin)
    cast_appletv.begin_pairing(dev, "admin")
    cast.save(False)
    assert not cast_appletv._pairings and tv.handlers[-1].closed


# ---------------------------------------------------------------- a film on a paired Apple TV


def test_a_paired_apple_tv_takes_the_same_short_lived_address_and_is_controlled(tv, tmp_path):
    _pair(tv)
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    s = cast_session.start(_apple()["id"], str(film), "a.mp4", "kid", 150)
    c = cast_session._sessions[s["id"]]
    assert isinstance(c.airplay, cast_appletv.Session) and tv.connected_with == {"airplay": CREDS}
    url, position = tv.played[0]
    assert url == f"http://192.168.1.10:8082/api/cast/media/{c.token}/film.mp4" and position == 150
    assert cast_session.by_token(c.token) is c
    st = cast_session.status(s["id"], "kid", False)
    assert (st["state"], st["position"], st["duration"]) == ("paused", 42, 600)
    for action, value in (("play", None), ("pause", None), ("seek", 61)):
        cast_session.control(s["id"], "kid", False, action, value)
    assert tv.calls == [("play",), ("pause",), ("seek", 61)]
    with pytest.raises(cast.SaidError) as e:
        cast_session.control(s["id"], "kid", False, "volume", 0.5)
    assert e.value.text["msg_key"] == "srv.cast_no_volume"
    assert cast_session.stop(s["id"], "kid", False)["stopped"]
    assert tv.calls[-1] == ("stop",) and tv.closed == 1 and c.airplay is None


def test_a_live_conversion_starts_again_where_asked_on_a_paired_tv(tv, tmp_path, monkeypatch):
    _pair(tv)
    monkeypatch.setattr(cast_session.media_info, "probe", lambda p: {**MP4, "video": {"codec": "vp9"}})
    monkeypatch.setattr(cast_session.video_compat, "cached", lambda target, opts: None)
    film = tmp_path / "a.mkv"
    film.write_bytes(b"x")
    s = cast_session.start(_apple()["id"], str(film), "a.mkv", "kid", 0)
    assert s["mode"] == "full" and tv.played[0][1] == 0
    first = tv.stopping
    cast_session.control(s["id"], "kid", False, "seek", 300)
    assert first.is_set() and ("stop",) in tv.calls  # the old play ended first
    url, position = tv.played[1]
    assert url.endswith("/film.mp4?start=300.000") and position == 0
    cast_session.stop(s["id"], "kid", False)


def test_what_a_paired_tv_refuses_is_said(tv, tmp_path):
    _pair(tv)
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    dev_id = _apple()["id"]
    for refusal, key in (
        ({"refuse_play": Refused("403")}, "srv.cast_pair_again"),
        ({"refuse_connect": Refused("bad pairing")}, "srv.cast_pair_again"),
        ({"refuse_play": Err("500")}, "srv.cast_device_failed"),
        ({"ends_at_once": True}, "srv.cast_device_failed"),
    ):
        for k, v in refusal.items():
            setattr(tv, k, v)
        with pytest.raises(cast.SaidError) as e:
            cast_session.start(dev_id, str(film), "a.mp4", "kid")
        assert e.value.text["msg_key"] == key and not cast_session._sessions
        tv.refuse_play = tv.refuse_connect = None
        tv.ends_at_once = False
    tv.no_remote = tv.no_metadata = True
    s = cast_session.start(dev_id, str(film), "a.mp4", "kid", 30)
    with pytest.raises(cast.SaidError) as e:
        cast_session.control(s["id"], "kid", False, "pause")
    assert e.value.text["msg_key"] == "srv.cast_only_stop"
    st = cast_session.status(s["id"], "kid", False)
    assert st["state"] == "playing" and st["position"] == 30  # no metadata: where it was sent from
    cast_appletv._event_loop().call_soon_threadsafe(tv.stopping.set)  # the TV ended the film by itself
    assert cast_session.status(s["id"], "kid", False)["state"] == "ended"
    cast_session.stop(s["id"], "kid", False)
    with pytest.raises(cast_appletv.AppleTVError):
        cast_appletv.Session({}, CREDS).play("/etc/passwd")  # an address only, never a local path


def test_without_pyatv_casting_goes_the_legacy_way_as_before(tv, tmp_path, monkeypatch):
    from tests.test_cast_protocols import FakeAirPlay

    _pair(tv)
    monkeypatch.setattr(cast_appletv, "available", lambda: False)
    apple = FakeAirPlay()
    monkeypatch.setattr(cast_session.cast_airplay.http.client, "HTTPConnection", lambda ip, port, timeout: apple)
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    dev = _apple()
    assert dev["pairable"] is False
    monkeypatch.setitem(cast._found["devices"][dev["id"]], "password", False)
    s = cast_session.start(dev["id"], str(film), "a.mp4", "kid")
    assert apple.requests[0][1] == "/play" and not tv.played
    cast_session.stop(s["id"], "kid", False)
    cast_appletv.forget(TV_ID)
    monkeypatch.setitem(cast._found["devices"][dev["id"]], "password", True)
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(dev["id"], str(film), "a.mp4", "kid")
    assert e.value.text["msg_key"] == "srv.cast_pairing"
    monkeypatch.setattr(cast_appletv, "available", lambda: True)
    with pytest.raises(cast.SaidError) as e:  # with pyatv: pair it once first
        cast_session.start(dev["id"], str(film), "a.mp4", "kid")
    assert e.value.text["msg_key"] == "srv.cast_pair_first"
    monkeypatch.setitem(cast._found["devices"][dev["id"]], "password", False)
    apple.status = 470  # it asked to be paired only when the film came
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(dev["id"], str(film), "a.mp4", "kid")
    assert e.value.text["msg_key"] == "srv.cast_pair_first"


# AirPlay 2 video only: features bit 4 (HLS) and bit 49 (video v2), no bit 0. Made-up model names.
V2_ONLY = {**AP_RAW, "name": "Den", "model": "ExampleTV1,1", "txt": {"features": "0x10,0x20000", "deviceid": TV_ID}}


def test_a_tv_that_plays_video_over_airplay_2_only_is_listed_to_pair_first(tv, monkeypatch):
    monkeypatch.setattr(cast_find, "discover", lambda: [dict(V2_ONLY)])
    dev = _apple()
    assert dev["video"] is True and dev["password"] is True and dev["paired"] is False and dev["pairable"] is True
    monkeypatch.setattr(cast_appletv, "available", lambda: False)  # nothing could pair it: not listed
    assert cast.devices(refresh=True)["devices"] == []
    monkeypatch.setattr(cast_find, "discover", lambda: [{**V2_ONLY, "txt": {"features": "0x10,0x20000"}}])
    monkeypatch.setattr(cast_appletv, "available", lambda: True)
    assert cast.devices(refresh=True)["devices"] == []  # no device id to keep a pairing by
    monkeypatch.setattr(cast_find, "discover", lambda: [{**V2_ONLY, "txt": {"features": "0x4", "deviceid": TV_ID}}])
    assert cast.devices(refresh=True)["devices"] == []  # a speaker stays out


def test_pair_first_names_an_apple_tv_only_when_it_is_one(tv, tmp_path, monkeypatch):
    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    monkeypatch.setattr(cast_find, "discover", lambda: [dict(V2_ONLY)])
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(_apple()["id"], str(film), "a.mp4", "kid")
    assert e.value.text["msg_key"] == "srv.cast_pair_first_receiver"
    assert "AirPlay receiver" in str(e.value) and "Apple TV" not in str(e.value)
    monkeypatch.setattr(cast_find, "discover", lambda: [{**V2_ONLY, "model": "AppleTV99,9"}])
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(_apple()["id"], str(film), "a.mp4", "kid")
    assert e.value.text["msg_key"] == "srv.cast_pair_first"


def test_a_receiver_that_refused_a_film_for_pairing_is_listed_to_pair_first(tv, tmp_path, monkeypatch):
    from tests.test_cast_protocols import FakeAirPlay

    film = tmp_path / "a.mp4"
    film.write_bytes(b"x")
    plain = {**AP_RAW, "model": "ExampleTV2,1", "txt": {"features": "0x5A7FFFF7,0x1E", "deviceid": TV_ID}}
    monkeypatch.setattr(cast_find, "discover", lambda: [dict(plain)])
    apple = FakeAirPlay()
    apple.status = 403  # it asks to be paired only when the film comes
    monkeypatch.setattr(cast_session.cast_airplay.http.client, "HTTPConnection", lambda ip, port, timeout: apple)
    dev = _apple()
    assert dev["password"] is False
    with pytest.raises(cast.SaidError) as e:
        cast_session.start(dev["id"], str(film), "a.mp4", "kid")
    assert e.value.text["msg_key"] == "srv.cast_pair_first_receiver"
    assert cast.devices()["devices"][0]["password"] is True  # the list says "Asks to be paired" now
    assert cast.devices(refresh=True)["devices"][0]["password"] is True  # and after looking again
    sent = len(apple.requests)
    with pytest.raises(cast.SaidError):
        cast_session.start(dev["id"], str(film), "a.mp4", "kid")
    assert len(apple.requests) == sent  # asked first, nothing more is sent to it


def test_a_sealed_pairing_that_cant_be_opened_is_not_used(tv, monkeypatch):
    _pair(tv)

    def broken(value):
        raise cast_appletv.secret_box.SecretBoxError("key changed")

    monkeypatch.setattr(cast_appletv.secret_box, "unseal", broken)
    assert cast_appletv.credentials(TV_ID) == ""
    assert isinstance(cast_session._airplay_for(cast.device(_apple()["id"])), cast_session.cast_airplay.Session)


# ---------------------------------------------------------------- the API


def test_the_api_pairs_lists_and_forgets(client, auth_headers, tv):
    dev = client.get("/api/cast/devices?refresh=true", headers=auth_headers).json()["devices"][0]
    assert dev["pairable"] and not dev["paired"]
    started = client.post("/api/cast/pairing", json={"device": dev["id"]}, headers=auth_headers).json()
    assert started["name"] == "Bedroom"
    bad = client.post(f"/api/cast/pairing/{started['pairing']}", json={"pin": "12a4"}, headers=auth_headers)
    assert bad.status_code == 422
    ok = client.post(f"/api/cast/pairing/{started['pairing']}", json={"pin": PIN}, headers=auth_headers)
    assert ok.json() == {"paired": True, "id": TV_ID, "name": "Bedroom"}
    listed = client.get("/api/cast/paired", headers=auth_headers).json()
    assert listed["available"] is True and [p["id"] for p in listed["paired"]] == [TV_ID]
    assert CREDS not in json.dumps(listed)
    gone = client.post(f"/api/cast/pairing/{started['pairing']}", json={"pin": PIN}, headers=auth_headers)
    assert gone.status_code == 409 and gone.json()["error"] == "cast_pair_gone"
    assert client.delete("/api/cast/pairing/nope", headers=auth_headers).json() == {"cancelled": False}
    assert client.delete(f"/api/cast/paired/{TV_ID}", headers=auth_headers).json() == {"forgotten": True}
    assert client.delete("/api/cast/paired/not-an-id", headers=auth_headers).status_code == 404
    missing = client.post("/api/cast/pairing", json={"device": "ai-gone"}, headers=auth_headers)
    assert missing.status_code == 409 and missing.json()["error"] == "cast_no_device"
    cast.save(False)
    off = client.post("/api/cast/pairing", json={"device": dev["id"]}, headers=auth_headers)
    assert off.status_code == 409 and off.json()["error"] == "cast_off"
