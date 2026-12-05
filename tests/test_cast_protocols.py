"""Casting, the protocols: finding devices (multicast DNS, SSDP), Cast v2 (Chromecast), DLNA/UPnP
SOAP and the AirPlay video protocol, all against fake devices and sockets (nothing leaves this
machine), and the choice between sending a file as it is and converting it."""

import json
import plistlib
import socket
import struct
import threading

import pytest

from backend.services import cast_airplay, cast_chromecast, cast_dlna, cast_find, cast_plan, mdns_responder

# ---------------------------------------------------------------- finding devices


def _mdns_reply(service, instance, port, txt_items, qd=0):
    rec = mdns_responder.record
    answers = [
        rec(service, cast_find.PTR, 120, mdns_responder.encode_name(instance), flush=False),
        rec(instance, cast_find.SRV, 120, struct.pack("!HHH", 0, 0, port) + mdns_responder.encode_name("tv.local")),
        rec(instance, cast_find.TXT, 120, mdns_responder.txt(*txt_items)),
        rec("tv.local", cast_find.A, 120, socket.inet_aton("192.168.1.40")),
    ]
    question = mdns_responder.encode_name(service) + struct.pack("!HH", 12, 1) if qd else b""
    return struct.pack("!HHHHHH", 0, 0x8400, qd, len(answers), 0, 0) + question + b"".join(answers)


def test_the_question_asks_for_both_services_with_unicast_answers():
    q = cast_find.mdns_question((cast_find.CAST_SERVICE, cast_find.AIRPLAY_SERVICE))
    qid, questions = mdns_responder.parse_query(q)
    assert [n for n, _t, _c in questions] == [cast_find.CAST_SERVICE, cast_find.AIRPLAY_SERVICE]
    assert all(t == 12 and c == 0x8001 for _n, t, c in questions)


def test_a_chromecast_answer_is_read_with_its_name_model_and_capabilities():
    buf = _mdns_reply(
        cast_find.CAST_SERVICE,
        "Chromecast-abc._googlecast._tcp.local",
        8009,
        ["id=abc", "fn=Living Room TV", "md=Chromecast Ultra", "ca=201221", "secret=dropped"],
        qd=1,
    )
    (dev,) = cast_find.mdns_answer(buf, "192.168.1.40")
    assert dev["kind"] == "chromecast" and dev["port"] == 8009 and dev["ip"] == "192.168.1.40"
    assert dev["name"] == "Living Room TV" and dev["model"] == "Chromecast Ultra"
    assert dev["txt"] == {"id": "abc", "fn": "Living Room TV", "md": "Chromecast Ultra", "ca": "201221"}


def test_an_airplay_answer_without_a_friendly_name_uses_the_instance():
    buf = _mdns_reply(cast_find.AIRPLAY_SERVICE, "Bedroom._airplay._tcp.local", 7000, ["model=AppleTV6,2"])
    (dev,) = cast_find.mdns_answer(buf, "192.168.1.41")
    assert dev["kind"] == "airplay" and dev["name"] == "bedroom" and dev["model"] == "AppleTV6,2"


def test_broken_or_unrelated_packets_name_nothing():
    assert cast_find.mdns_answer(b"\x00\x01", "192.168.1.2") == []
    query = cast_find.mdns_question((cast_find.CAST_SERVICE,))
    assert cast_find.mdns_answer(query, "192.168.1.2") == []
    assert cast_find.parse_txt(b"\x03a=b\x05fn=TV") == {"fn": "TV"}


SSDP_OK = (
    "HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\nLOCATION: http://192.168.1.50:49152/desc.xml\r\n"
    "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\nUSN: uuid:tv-1::urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n"
)


def test_a_renderer_answer_counts_only_with_its_description_on_itself():
    dev = cast_find.ssdp_answer(SSDP_OK.encode(), "192.168.1.50")
    assert dev == {
        "kind": "dlna",
        "ip": "192.168.1.50",
        "port": 49152,
        "location": "http://192.168.1.50:49152/desc.xml",
        "usn": "uuid:tv-1::urn:schemas-upnp-org:device:MediaRenderer:1",
    }
    assert cast_find.ssdp_answer(SSDP_OK.encode(), "192.168.1.51") is None  # points at another host
    assert cast_find.ssdp_answer(SSDP_OK.replace("http://", "https://").encode(), "192.168.1.50") is None
    assert cast_find.ssdp_answer(SSDP_OK.replace("MediaRenderer", "MediaServer").encode(), "192.168.1.50") is None
    assert cast_find.ssdp_answer(b"NOTIFY * HTTP/1.1\r\n\r\n", "192.168.1.50") is None
    assert b"M-SEARCH" in cast_find.ssdp_question() and b"MediaRenderer:1" in cast_find.ssdp_question()


def test_only_home_addresses_count_and_each_device_once(monkeypatch):
    monkeypatch.setattr(cast_find, "via", lambda ip: "192.168.1.10")
    assert cast_find.home_address("192.168.1.4") and cast_find.home_address("fe80::1%eth0")
    assert cast_find.home_address("10.1.2.3") and cast_find.home_address("169.254.3.3")
    for ip in ("8.8.8.8", "203.0.113.9", "::1", "127.0.0.1", "100.100.1.1", "224.0.0.251", "0.0.0.0", "nonsense"):
        assert not cast_find.home_address(ip), ip
    cc = _mdns_reply(cast_find.CAST_SERVICE, "x._googlecast._tcp.local", 8009, ["fn=TV"])
    found = cast_find.merge(
        [
            ("mdns", cc, "192.168.1.40"),
            ("mdns", cc, "192.168.1.40"),  # the second answer to the repeated question
            ("mdns", cc, "8.8.8.8"),  # not the home network
            ("ssdp", SSDP_OK.encode(), "192.168.1.50"),
            ("ssdp", b"junk", "192.168.1.51"),
        ]
    )
    assert [(d["kind"], d["ip"]) for d in found] == [("chromecast", "192.168.1.40"), ("dlna", "192.168.1.50")]
    assert all(d["via"] == "192.168.1.10" for d in found)


def test_questions_go_out_twice_and_answers_are_gathered_from_a_fake_device(monkeypatch):
    """Real sockets on this machine's loopback only: a fake device answers the questions it hears."""
    monkeypatch.setattr(cast_find, "RESEND_S", 0.05)  # leaves ~2 s for loopback replies, even on a busy machine
    device = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    device.bind(("127.0.0.1", 0))
    device.settimeout(5)
    heard = []

    def answer():
        for _ in range(2):
            data, addr = device.recvfrom(9000)
            heard.append(data)
            device.sendto(b"reply", addr)

    t = threading.Thread(target=answer, daemon=True)
    t.start()
    asker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    asker.bind(("127.0.0.1", 0))
    asker.setblocking(False)
    try:
        got = cast_find._collect([(asker, b"question", device.getsockname(), "ssdp")], 2.0)
    finally:
        asker.close()
        t.join(5)
        device.close()
    assert heard == [b"question", b"question"]
    assert got == [("ssdp", b"reply", "127.0.0.1"), ("ssdp", b"reply", "127.0.0.1")]


def test_discover_asks_on_each_port_and_closes_its_sockets(monkeypatch):
    made = []

    class Sock:
        def __init__(self, ttl, iface):
            self.ttl, self.iface, self.closed = ttl, iface, False
            made.append(self)

        def close(self):
            self.closed = True

    def collect(socks, listen):
        assert {(s.ttl, d) for s, _q, d, _k in socks} == {(255, ("224.0.0.251", 5353)), (2, ("239.255.255.250", 1900))}
        return [("ssdp", SSDP_OK.encode(), "192.168.1.50")]

    monkeypatch.setattr(cast_find, "_collect", collect)
    monkeypatch.setattr(cast_find, "via", lambda ip: "192.168.1.10")
    found = cast_find.discover(opener=Sock, interfaces=["192.168.1.10"])
    assert [d["kind"] for d in found] == ["dlna"] and len(made) == 2 and all(s.closed for s in made)

    def refuse(ttl, iface):
        raise OSError("no multicast here")

    assert cast_find.discover(opener=refuse, interfaces=[""]) == []


def test_the_finder_prints_json(monkeypatch, capsys):
    monkeypatch.setattr(cast_find, "discover", lambda: [{"kind": "dlna", "ip": "192.168.1.50"}])
    assert cast_find.main() == 0
    assert json.loads(capsys.readouterr().out) == {"devices": [{"kind": "dlna", "ip": "192.168.1.50"}]}


# ---------------------------------------------------------------- Cast v2


class FakeCast:
    """A Chromecast on the other end of the TLS socket: answers like the real receiver."""

    def __init__(self, app=False, kind="video"):
        self.app, self.out, self.sent = app, b"", []
        self.state, self.time, self.level, self.muted = "PLAYING", 12.0, 0.4, False
        self.loaded = None
        self.fail_load = False

    # socket side
    def sendall(self, data):
        while data:
            n = struct.unpack(">I", data[:4])[0]
            msg = cast_chromecast.decode(data[4 : 4 + n])
            data = data[4 + n :]
            self.sent.append(msg)
            self._answer(msg)

    def recv(self, n):
        if not self.out:
            raise TimeoutError("nothing")
        chunk, self.out = self.out[:n], self.out[n:]
        return chunk

    def settimeout(self, t):
        pass

    def close(self):
        self.closed = True

    # receiver side
    def _push(self, ns, src, payload):
        self.out += cast_chromecast.encode(src, cast_chromecast.SENDER, ns, payload)

    def _receiver(self, rid):
        apps = [{"appId": cast_chromecast.APP_ID, "transportId": "web-7", "sessionId": "s-1"}] if self.app else []
        vol = {"level": self.level, "muted": self.muted}
        self._push(
            cast_chromecast.NS_RECEIVER,
            "receiver-0",
            {"type": "RECEIVER_STATUS", "requestId": rid, "status": {"applications": apps, "volume": vol}},
        )

    def _media(self, rid):
        entry = {"mediaSessionId": 3, "playerState": self.state, "currentTime": self.time, "media": {"duration": 600}}
        self._push(cast_chromecast.NS_MEDIA, "web-7", {"type": "MEDIA_STATUS", "requestId": rid, "status": [entry]})

    def _answer(self, msg):
        p, rid = msg["payload"], msg["payload"].get("requestId")
        kind = p.get("type")
        if msg["namespace"] == cast_chromecast.NS_RECEIVER:
            if kind == "LAUNCH":
                self._push(cast_chromecast.NS_HEARTBEAT, "receiver-0", {"type": "PING"})
                self.app = True
            elif kind == "SET_VOLUME":
                self.level = p["volume"].get("level", self.level)
                self.muted = p["volume"].get("muted", self.muted)
            elif kind == "STOP":
                self.app = False
            self._receiver(rid)
        elif msg["namespace"] == cast_chromecast.NS_MEDIA:
            if kind == "LOAD":
                if self.fail_load:
                    self._push(cast_chromecast.NS_MEDIA, "web-7", {"type": "LOAD_FAILED", "requestId": rid})
                    return
                self.loaded, self.time = p, p.get("currentTime", 0)
            elif kind == "PAUSE":
                self.state = "PAUSED"
            elif kind == "PLAY":
                self.state = "PLAYING"
            elif kind == "SEEK":
                self.time = p["currentTime"]
            self._media(rid)


@pytest.fixture
def chromecast(monkeypatch):
    dev = FakeCast()
    monkeypatch.setattr(cast_chromecast, "_tls", lambda ip, port, timeout: dev)
    return dev


def test_a_cast_message_round_trips():
    raw = cast_chromecast.encode("sender-0", "receiver-0", cast_chromecast.NS_RECEIVER, {"type": "GET_STATUS"})
    assert struct.unpack(">I", raw[:4])[0] == len(raw) - 4
    msg = cast_chromecast.decode(raw[4:])
    assert msg == {
        "source": "sender-0",
        "dest": "receiver-0",
        "namespace": cast_chromecast.NS_RECEIVER,
        "payload": {"type": "GET_STATUS"},
    }
    with pytest.raises(cast_chromecast.CastError):
        cast_chromecast.decode(b"\x0a\x09abc")  # a string longer than the message
    with pytest.raises(cast_chromecast.CastError):
        cast_chromecast.decode(b"\x0d\x00\x00\x00\x00")  # a fixed32 field the protocol never sends
    assert cast_chromecast._varint(300) == b"\xac\x02" and cast_chromecast._read_varint(b"\xac\x02", 0) == (300, 2)


def test_loading_starts_the_player_answers_pings_and_sends_the_address(chromecast):
    with cast_chromecast.Connection("192.168.1.40") as c:
        state = cast_chromecast.load(
            c, "http://192.168.1.10:8082/api/cast/media/t/film.mp4", "video/mp4", "Film", 30, False
        )
    kinds = [(m["namespace"].rsplit(".", 1)[-1], m["payload"].get("type")) for m in chromecast.sent]
    assert kinds[:3] == [("connection", "CONNECT"), ("receiver", "GET_STATUS"), ("receiver", "LAUNCH")]
    assert ("heartbeat", "PONG") in kinds and ("media", "LOAD") in kinds and kinds[-1] == ("connection", "CLOSE")
    media = chromecast.loaded["media"]
    assert media["contentId"].endswith("/film.mp4") and media["streamType"] == "BUFFERED"
    assert chromecast.loaded["currentTime"] == 30 and state["state"] == "playing" and state["media_session"] == 3


def test_commands_volume_and_quitting(chromecast):
    chromecast.app = True
    with cast_chromecast.Connection("192.168.1.40") as c:
        assert cast_chromecast.command(c, "pause")["state"] == "paused"
        assert cast_chromecast.command(c, "seek", 99)["position"] == 99
        assert cast_chromecast.volume(c, 0.8) == {"level": 0.8, "muted": False}
        assert cast_chromecast.volume(c, muted=True)["muted"] is True
        assert cast_chromecast.volume(c)["level"] == 0.8
        cast_chromecast.quit_player(c)
        assert cast_chromecast.media_status(c)[1]["state"] == "stopped"
        with pytest.raises(cast_chromecast.CastError, match="nothing is playing"):
            cast_chromecast.command(c, "play")


def test_a_refused_load_and_a_silent_device_are_errors(chromecast, monkeypatch):
    chromecast.app, chromecast.fail_load = True, True
    with cast_chromecast.Connection("192.168.1.40") as c, pytest.raises(cast_chromecast.CastError, match="LOAD_FAILED"):
        cast_chromecast.load(c, "http://x/y", "video/mp4", "t", 0, True)
    c = cast_chromecast.Connection("192.168.1.40", timeout=0.05)
    with pytest.raises(cast_chromecast.CastError, match="in time"):
        c.receive(deadline=0)

    def unreachable(ip, port, timeout):
        raise OSError("no route")

    monkeypatch.setattr(cast_chromecast, "_tls", unreachable)
    with pytest.raises(cast_chromecast.CastError, match="did not answer"):
        cast_chromecast.Connection("192.168.1.40")


def test_a_speaker_without_a_screen_is_told_apart():
    assert cast_chromecast.plays_video({"ca": "4101"}) and not cast_chromecast.plays_video({"ca": "2052"})
    assert cast_chromecast.plays_video({}) and cast_chromecast.plays_video({"ca": "x"})


# ---------------------------------------------------------------- DLNA

DESC = b"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><device>
<friendlyName>Kitchen TV</friendlyName><manufacturer>Acme</manufacturer><modelName>X1</modelName><UDN>uuid:tv-1</UDN>
<serviceList>
<service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType><controlURL>/AVTransport/control</controlURL></service>
<service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType><controlURL>http://192.168.1.50:49152/RC</controlURL></service>
<service><serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType><controlURL>http://8.8.8.8/CM</controlURL></service>
</serviceList></device></root>"""


def _soap_reply(action, **out):
    body = "".join(f"<{k}>{v}</{k}>" for k, v in out.items())
    return (
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
        f'<u:{action}Response xmlns:u="x">{body}</u:{action}Response></s:Body></s:Envelope>'
    ).encode()


class FakeRenderer:
    def __init__(self):
        self.calls = []
        self.fail = set()
        self.muted = False

    def __call__(self, url, body, headers):
        action = headers["SOAPACTION"].strip('"').split("#")[1]
        self.calls.append((url, action, body.decode()))
        if action in self.fail:
            fault = b"<s:Envelope xmlns:s='x'><s:Body><s:Fault><detail><UPnPError><errorCode>701</errorCode><errorDescription>Transition not available</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>"
            return 500, fault
        replies = {
            "GetTransportInfo": _soap_reply(action, CurrentTransportState="PAUSED_PLAYBACK"),
            "GetPositionInfo": _soap_reply(action, RelTime="0:01:05", TrackDuration="1:30:00"),
            "GetVolume": _soap_reply(action, CurrentVolume="35"),
            "GetMute": _soap_reply(action, CurrentMute="1" if self.muted else "0"),
            "GetProtocolInfo": _soap_reply(
                action, Source="", Sink="http-get:*:video/mp4:*,http-get:*:audio/mpeg:DLNA.ORG_PN=MP3,rtsp:*:x:*"
            ),
        }
        return 200, replies.get(action, _soap_reply(action))


def test_a_renderer_description_keeps_only_control_addresses_on_the_device():
    desc = cast_dlna.describe("http://192.168.1.50:49152/desc.xml", "192.168.1.50", fetch=lambda url: DESC)
    assert desc["name"] == "Kitchen TV" and desc["model"] == "Acme X1" and desc["udn"] == "uuid:tv-1"
    assert desc["services"] == {
        cast_dlna.AVT: "http://192.168.1.50:49152/AVTransport/control",
        cast_dlna.RC: "http://192.168.1.50:49152/RC",
    }  # the ConnectionManager on another host is not used
    evil = b'<!DOCTYPE x [<!ENTITY a "aaaa">]><root/>'
    with pytest.raises(cast_dlna.DlnaError, match="does not read"):
        cast_dlna.describe("http://192.168.1.50/d.xml", "192.168.1.50", fetch=lambda url: evil)
    with pytest.raises(cast_dlna.DlnaError, match="unreadable"):
        cast_dlna.describe("http://192.168.1.50/d.xml", "192.168.1.50", fetch=lambda url: b"<root")
    with pytest.raises(cast_dlna.DlnaError, match="too much"):
        cast_dlna._parse(b" " * (cast_dlna.MAX_BYTES + 1))


SERVICES = {
    cast_dlna.AVT: "http://192.168.1.50:49152/AVT",
    cast_dlna.RC: "http://192.168.1.50:49152/RC",
    cast_dlna.CM: "http://192.168.1.50:49152/CM",
}


def test_playing_on_a_renderer_sets_the_address_with_its_description_then_plays_and_seeks():
    tv = FakeRenderer()
    assert cast_dlna.play(
        SERVICES,
        "http://192.168.1.10:8082/api/cast/media/t/film.mkv?a=1&b=2",
        "Tom & Jerry",
        "video/x-matroska",
        75,
        False,
        post=tv,
    )
    actions = [a for _u, a, _b in tv.calls]
    assert actions == ["SetAVTransportURI", "Play", "Seek"]
    body = tv.calls[0][2]
    assert "a=1&amp;b=2" in body and "Tom &amp;amp; Jerry" in body and "DLNA.ORG_OP=01" in body
    assert "<Target>0:01:15</Target>" in tv.calls[2][2]
    live = FakeRenderer()
    cast_dlna.play(SERVICES, "http://h/x", "Live", "video/mp4", 75, True, post=live)
    assert [a for _u, a, _b in live.calls] == ["SetAVTransportURI", "Play"]  # a live stream starts where asked
    late = FakeRenderer()
    late.fail = {"Seek"}
    assert cast_dlna.play(SERVICES, "http://h/x", "t", "video/mp4", 75, False, post=late) is False


def test_renderer_controls_status_volume_and_formats():
    tv = FakeRenderer()
    for action, value in (("play", None), ("pause", None), ("seek", 3725), ("stop", None)):
        cast_dlna.command(SERVICES, action, value, post=tv)
    assert [a for _u, a, _b in tv.calls] == ["Play", "Pause", "Seek", "Stop"]
    assert "<Target>1:02:05</Target>" in tv.calls[2][2]
    with pytest.raises(cast_dlna.DlnaError):
        cast_dlna.command(SERVICES, "rewind", post=tv)
    assert cast_dlna.status(SERVICES, post=tv) == {"state": "paused", "position": 65, "duration": 5400}
    assert cast_dlna.volume(SERVICES, 0.6, post=tv) == {"level": 0.35, "muted": False}
    assert "<DesiredVolume>60</DesiredVolume>" in tv.calls[-3][2]
    cast_dlna.volume(SERVICES, muted=True, post=tv)
    assert any(a == "SetMute" and "<DesiredMute>1</DesiredMute>" in b for _u, a, b in tv.calls)
    assert cast_dlna.volume({cast_dlna.AVT: "x"}, 0.5, post=tv) is None
    assert cast_dlna.sink_types(SERVICES[cast_dlna.CM], post=tv) == ["video/mp4", "audio/mpeg"]
    tv.fail = {"Pause"}
    with pytest.raises(cast_dlna.DlnaError, match="701 Transition not available"):
        cast_dlna.command(SERVICES, "pause", post=tv)
    assert cast_dlna.seconds("nonsense") is None and cast_dlna.clock(-5) == "0:00:00"


def test_the_renderer_http_goes_through_httpx_without_proxies(monkeypatch):
    seen = {}
    real_client = cast_dlna.httpx.Client

    def handler(request):
        if "away" in str(request.url):
            raise cast_dlna.httpx.ConnectError("no route", request=request)
        if request.method == "POST":
            seen["post"] = (str(request.url), request.headers["SOAPACTION"])
            return cast_dlna.httpx.Response(200, content=_soap_reply("Play"))
        return cast_dlna.httpx.Response(200 if "ok" in str(request.url) else 404, content=DESC)

    def client(**kw):
        seen["kw"] = kw
        return real_client(**kw, transport=cast_dlna.httpx.MockTransport(handler))

    monkeypatch.setattr(cast_dlna.httpx, "Client", client)
    assert cast_dlna._get("http://192.168.1.50/ok") == DESC
    assert seen["kw"]["trust_env"] is False and seen["kw"]["follow_redirects"] is False
    with pytest.raises(cast_dlna.DlnaError, match="404"):
        cast_dlna._get("http://192.168.1.50/missing")
    with pytest.raises(cast_dlna.DlnaError, match="did not answer"):
        cast_dlna._get("http://192.168.1.50/away")
    cast_dlna.soap("http://192.168.1.50/AVT", cast_dlna.AVT, "Play", {"InstanceID": 0})
    assert seen["post"] == ("http://192.168.1.50/AVT", f'"{cast_dlna.AVT}#Play"')


def _streaming_device(monkeypatch, chunks):
    real_client = cast_dlna.httpx.Client

    def client(**kw):
        handler = lambda request: cast_dlna.httpx.Response(200, content=chunks())  # noqa: E731
        return real_client(**kw, transport=cast_dlna.httpx.MockTransport(handler))

    monkeypatch.setattr(cast_dlna.httpx, "Client", client)


def test_an_endless_answer_is_read_only_up_to_the_cap(monkeypatch):
    sent = []

    def endless():
        while True:
            sent.append(1)
            yield b"x" * 65536

    _streaming_device(monkeypatch, endless)
    body = cast_dlna._get("http://192.168.1.50/desc.xml")
    assert len(body) == cast_dlna.MAX_BYTES + 1  # _parse then refuses it as too much
    assert len(sent) <= cast_dlna.MAX_BYTES // 65536 + 2  # the rest was never asked for
    with pytest.raises(cast_dlna.DlnaError, match="too much"):
        cast_dlna.describe("http://192.168.1.50/desc.xml", "192.168.1.50")


def test_an_answer_that_drips_is_dropped_at_the_deadline(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(cast_dlna, "_now", lambda: clock["now"])
    sent = []

    def drip():  # one byte every 4 s, for ever
        while True:
            clock["now"] += 4.0
            sent.append(1)
            yield b"<"

    _streaming_device(monkeypatch, drip)
    with pytest.raises(cast_dlna.DlnaError, match="too long"):
        cast_dlna._get("http://192.168.1.50/desc.xml")
    assert len(sent) == int(cast_dlna.DEADLINE_S // 4) + 1
    with pytest.raises(cast_dlna.DlnaError, match="too long"):
        cast_dlna._post("http://192.168.1.50/AVT", b"<x/>", {})


# ---------------------------------------------------------------- AirPlay


class FakeAirPlay:
    def __init__(self, status=200, info=None):
        self.requests, self.status, self.closed = [], status, False
        self.info = (
            info if info is not None else {"duration": 600.0, "position": 42.5, "rate": 1.0, "readyToPlay": True}
        )

    def request(self, method, path, body=None, headers=None):
        self.requests.append((method, path, body, headers))

    def getresponse(self):
        conn = self

        class R:
            status = conn.status

            def read(self, n):
                path = conn.requests[-1][1]
                return plistlib.dumps(conn.info) if path == "/playback-info" else b""

        return R()

    def close(self):
        self.closed = True


def test_airplay_plays_controls_and_reads_where_it_is():
    conn = FakeAirPlay()
    s = cast_airplay.Session("192.168.1.41", conn=conn)
    s.play("http://192.168.1.10:8082/api/cast/media/t/film.mp4", 0.25)
    method, path, body, headers = conn.requests[0]
    assert (method, path) == ("POST", "/play") and headers["Content-Type"] == "text/parameters"
    assert body == b"Content-Location: http://192.168.1.10:8082/api/cast/media/t/film.mp4\nStart-Position: 0.250000\n"
    assert headers["X-Apple-Session-ID"] == s.session_id
    for action, value in (("pause", None), ("play", None), ("seek", 61), ("stop", None)):
        s.command(action, value)
    assert [p for _m, p, _b, _h in conn.requests[1:]] == [
        "/rate?value=0.000000",
        "/rate?value=1.000000",
        "/scrub?position=61.000000",
        "/stop",
    ]
    assert s.status() == {"state": "playing", "position": 42.5, "duration": 600.0}
    conn.info = {"rate": 0.0, "duration": 600.0, "position": 1}
    assert s.status()["state"] == "paused"
    conn.info = {"readyToPlay": False}
    assert s.status()["state"] == "buffering"
    with pytest.raises(cast_airplay.AirPlayError):
        s.command("rewind")
    s.close()
    assert conn.closed


def test_airplay_that_wants_pairing_says_so():
    s = cast_airplay.Session("192.168.1.41", conn=FakeAirPlay(status=403))
    with pytest.raises(cast_airplay.AirPlayError) as e:
        s.play("http://x/y")
    assert e.value.pairing
    with pytest.raises(cast_airplay.AirPlayError) as e:
        cast_airplay.Session("192.168.1.41", conn=FakeAirPlay(status=500)).command("stop")
    assert not e.value.pairing

    class Gone(FakeAirPlay):
        def request(self, *a, **k):
            raise OSError("reset")

    with pytest.raises(cast_airplay.AirPlayError, match="did not answer"):
        cast_airplay.Session("192.168.1.41", conn=Gone()).status()


def test_airplay_features_and_password():
    assert cast_airplay.features({"features": "0x5A7FFFF7,0x1E"}) == 0x5A7FFFF7 | 0x1E << 32
    assert cast_airplay.plays_video({"features": "0x5A7FFFF7"}) and not cast_airplay.plays_video({"features": "0x4"})
    assert cast_airplay.features({"features": "zz"}) == 0 and not cast_airplay.plays_video({})
    assert cast_airplay.needs_password({"pw": "true"}) and not cast_airplay.needs_password({"pw": "false"})


# ---------------------------------------------------------------- direct or converted


def _info(v="h264", a="aac", fmt=cast_plan.MP4_FORMAT, depth=8, hdr=False):
    return {
        "container": fmt,
        "video": {"codec": v, "bit_depth": depth} if v else None,
        "audio": {"codec": a} if a else None,
        "hdr": hdr,
    }


def test_chromecast_takes_mp4_and_webm_it_decodes_and_gets_the_rest_converted():
    cc = {"kind": "chromecast", "model": "Chromecast", "video": True}
    ultra = {**cc, "model": "Chromecast Ultra"}
    assert cast_plan.choose(cc, _info(), "a.mp4") == "direct"
    assert cast_plan.choose(cc, _info(fmt="matroska,webm"), "a.mkv") == "copy"  # MKV: remuxed
    assert cast_plan.choose(cc, _info(a="ac3"), "a.mp4") == "copy"  # Dolby sound: made AAC
    assert cast_plan.choose(cc, _info(v="hevc"), "a.mp4") == "full"
    assert cast_plan.choose(ultra, _info(v="hevc"), "a.mp4") == "direct"
    assert cast_plan.choose(cc, _info(depth=10), "a.mp4") == "full"
    assert (
        cast_plan.choose(cc, _info(hdr=True), "a.mp4") == "full"
        and cast_plan.choose(ultra, _info(v="hevc", hdr=True), "a.mp4") == "direct"
    )
    assert cast_plan.choose(cc, _info(v="vp9", a="opus", fmt="matroska,webm"), "a.webm") == "full"
    assert cast_plan.choose(ultra, _info(v="vp9", a="opus", fmt="matroska,webm"), "a.webm") == "direct"
    assert cast_plan.choose({**cc, "model": "Google TV Streamer"}, _info(v="av1"), "a.mp4") == "direct"
    assert cast_plan.choose(cc, _info(v="mpeg4"), "a.avi") == "full"
    speaker = {**cc, "video": False}
    assert cast_plan.choose(speaker, _info(), "a.mp4") is None
    assert cast_plan.choose(speaker, _info(v=None, a="mp3", fmt="mp3"), "song.mp3") == "direct"
    assert cast_plan.choose(speaker, _info(v=None, a="wmav2", fmt="asf"), "song.wma") is None


def test_dlna_goes_by_the_types_the_renderer_names():
    tv = {"kind": "dlna", "sink": ["video/mp4", "video/x-matroska", "audio/mpeg"]}
    assert cast_plan.choose(tv, _info(fmt="matroska,webm"), "a.mkv") == "direct"
    assert cast_plan.choose(tv, _info(v="mpeg4"), "a.avi") == "full"
    assert cast_plan.choose(tv, _info(fmt="avi"), "a.avi") == "copy"
    assert cast_plan.choose(tv, _info(v=None, a="flac"), "a.flac") is None
    assert cast_plan.choose({"kind": "dlna", "sink": ["*"]}, _info(), "a.wmv") == "direct"
    assert cast_plan.choose({"kind": "dlna", "sink": ["audio/mpeg"]}, _info(), "a.avi") is None
    assert cast_plan.choose({"kind": "dlna", "sink": []}, _info(v="hevc"), "a.ts") == "full"


def test_airplay_takes_mp4_with_apples_codecs():
    ap = {"kind": "airplay"}
    assert cast_plan.choose(ap, _info(v="hevc", a="eac3"), "a.mov") == "direct"
    assert cast_plan.choose(ap, _info(fmt="matroska,webm"), "a.mkv") == "copy"
    assert cast_plan.choose(ap, _info(a="dts"), "a.mp4") == "copy"
    assert cast_plan.choose(ap, _info(v="vp9"), "a.webm") == "full"
    assert cast_plan.choose(ap, _info(v=None, a="aac"), "a.m4a") == "direct"
    assert cast_plan.choose(ap, _info(v=None, a="flac"), "a.flac") is None
    assert cast_plan.choose({"kind": "other"}, _info(), "a.mp4") is None
    assert cast_plan.mime_of("a.mkv") == "video/x-matroska" and cast_plan.mime_of("a.bin") == "application/octet-stream"
    assert cast_plan.family({"container": "mpegts"}, "x.ts") == "ts"


# ---------------------------------------------------------------- odd answers (audit 8, L5)


def test_odd_chromecast_answers_are_device_errors_not_crashes():
    for field in (2, 3, 4, 6):  # a name or the payload sent as a number
        with pytest.raises(cast_chromecast.CastError, match="unexpected field"):
            cast_chromecast.decode(bytes([(field << 3) | 0, 5]))
    assert cast_chromecast.decode(bytes([(1 << 3) | 0, 0]))["payload"] == {}  # the version field is a number
    with pytest.raises(cast_chromecast.CastError, match="unreadable"):
        cast_chromecast._media_state({"status": [{"playerState": "PLAYING", "currentTime": "soon"}]})
    assert cast_chromecast._media_state({"status": ["odd"]})["state"] == "idle"
    assert cast_chromecast._media_state({"status": [{"media": "odd", "currentTime": 3}]})["duration"] is None
    assert cast_chromecast._player({"applications": ["odd", {"appId": cast_chromecast.APP_ID}]}) is None
    assert cast_chromecast._player(["odd"]) is None


def test_odd_airplay_numbers_are_device_errors_not_crashes():
    conn = FakeAirPlay(info={"rate": "fast", "duration": 600.0, "position": 1})
    s = cast_airplay.Session("192.168.1.41", conn=conn)
    with pytest.raises(cast_airplay.AirPlayError, match="unreadable"):
        s.status()
    conn.info = {"rate": 1.0, "duration": 600.0, "position": [1]}
    with pytest.raises(cast_airplay.AirPlayError, match="unreadable"):
        s.status()


def test_a_dlna_renderer_says_whether_it_is_muted():
    tv = FakeRenderer()
    assert cast_dlna.volume(SERVICES, post=tv)["muted"] is False
    tv.muted = True
    assert cast_dlna.volume(SERVICES, post=tv) == {"level": 0.35, "muted": True}  # a plain read
    tv.fail = {"GetMute"}  # a renderer without GetMute: what was just asked, else not muted
    assert cast_dlna.volume(SERVICES, muted=True, post=tv)["muted"] is True
    assert cast_dlna.volume(SERVICES, post=tv)["muted"] is False
