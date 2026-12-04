"""The DLNA media server's protocol pieces: SSDP answers and announcements (a fake socket, never
real multicast), the device and service descriptions, SOAP Browse with DIDL-Lite (escaping,
paging, ids that try to leave the picked folders), byte-range streaming and the relay's first line.
Kib's index is an in-memory SQLite table with the columns the server reads."""

import base64
import contextlib
import os
import socket
import sqlite3
import threading
import xml.etree.ElementTree as ET

import pytest

from backend.services import dlna_content, dlna_relay, dlna_server, dlna_ssdp, dlna_xml
from backend.services.dlna_content import Library, NoSuchObject

UUID = "11111111-2222-3333-4444-555555555555"
BASE = "http://192.168.1.10:8202"
HOME = dlna_ssdp.home_check(dlna_ssdp.HOME_NETS)
NS = {
    "d": "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "upnp": "urn:schemas-upnp-org:metadata-1-0/upnp/",
}


# --------------------------------------------------------------------------------------- SSDP
class FakeLink:
    def __init__(self, packets=()):
        self.sent = []
        self.packets = list(packets)
        self.stop = None

    def sendto(self, data, addr):
        self.sent.append((data, addr))
        return len(data)

    def recvfrom(self, size):
        if self.packets:
            return self.packets.pop(0)
        self.stop.set()
        raise TimeoutError

    def settimeout(self, value):
        self.timeout = value


def search(st, man='"ssdp:discover"', mx="2"):
    return (f"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: {man}\r\nMX: {mx}\r\nST: {st}\r\n\r\n").encode()


def test_a_search_is_read_and_anything_else_is_not():
    assert dlna_ssdp.parse_search(search("ssdp:all")) == {"st": "ssdp:all", "mx": 2}
    assert dlna_ssdp.parse_search(search("upnp:rootdevice", mx="99"))["mx"] == 5
    assert dlna_ssdp.parse_search(search("ssdp:all", man='"ssdp:other"')) is None
    assert dlna_ssdp.parse_search(b"NOTIFY * HTTP/1.1\r\nNT: x\r\n\r\n") is None
    assert dlna_ssdp.parse_search(b"\xff\xfe not text") is None
    assert dlna_ssdp.parse_search(search("")) is None
    lower = b"m-search * http/1.1\nman: ssdp:discover\nst: ssdp:all\nmx: x\n\n"
    assert dlna_ssdp.parse_search(lower) == {"st": "ssdp:all", "mx": 1}


@pytest.mark.parametrize(
    ("st", "count"),
    [
        ("ssdp:all", 6),
        ("upnp:rootdevice", 1),
        (f"uuid:{UUID}", 1),
        ("urn:schemas-upnp-org:device:MediaServer:1", 1),
        ("urn:schemas-upnp-org:service:ContentDirectory:1", 1),
        ("urn:schemas-upnp-org:service:ConnectionManager:1", 1),
        ("urn:schemas-upnp-org:device:MediaRenderer:1", 0),
        ("urn:schemas-upnp-org:device:MediaServer:2", 0),
    ],
)
def test_searches_are_answered_with_what_they_ask_for(st, count):
    link = FakeLink()
    asked = []
    a = dlna_ssdp.Announcer("192.168.1.10", UUID, link, HOME, on_ask=asked.append)
    assert a.handle(search(st), ("192.168.1.50", 50000)) == count
    assert len(link.sent) == count and asked == (["192.168.1.50"] if count else [])
    for data, addr in link.sent:
        assert addr == ("192.168.1.50", 50000)
        text = data.decode()
        assert text.startswith("HTTP/1.1 200 OK\r\n")
        assert "LOCATION: http://192.168.1.10:8202/dlna/description.xml\r\n" in text
        assert f"USN: uuid:{UUID}" in text and "CACHE-CONTROL: max-age=1800" in text and "\r\nEXT:\r\n" in text


@pytest.mark.parametrize("src", ["8.8.8.8", "100.101.102.103", "127.0.0.1", "203.0.113.5", "not-an-address"])
def test_a_search_from_outside_the_home_gets_no_answer(src):
    link = FakeLink()
    a = dlna_ssdp.Announcer("192.168.1.10", UUID, link, HOME)
    assert a.handle(search("ssdp:all"), (src, 1900)) == 0 and link.sent == []


def test_the_home_test_takes_the_firewalls_extra_networks():
    at_home = dlna_ssdp.home_check(["10.0.0.0/8", "100.70.0.0/16", "fc00::/7", "not a net"])
    assert at_home("100.70.1.2") and at_home("10.1.2.3") and at_home("::ffff:10.1.2.3")
    assert not at_home("100.71.1.2") and not at_home("192.168.1.2") and not at_home("fc00::1")


def test_it_announces_answers_and_says_goodbye():
    stop = threading.Event()
    link = FakeLink([(search("ssdp:all"), ("192.168.1.60", 1900)), (b"junk", ("192.168.1.60", 1900))])
    link.stop = stop
    clock = iter([0.0, 1e9, 1e9, 2e9, 2e9, 3e9, 3e9])
    a = dlna_ssdp.Announcer("192.168.1.10", UUID, link, HOME, clock=lambda: next(clock))
    a.serve(stop)
    group = [d.decode() for d, addr in link.sent if addr == (dlna_ssdp.GROUP, dlna_ssdp.PORT)]
    alive = [g for g in group if "NTS: ssdp:alive" in g]
    bye = [g for g in group if "NTS: ssdp:byebye" in g]
    assert len(alive) >= 12 and len(bye) == 6  # twice at the start, again when the round came
    assert all("LOCATION" not in b for b in bye)
    assert sum(1 for _d, addr in link.sent if addr == ("192.168.1.60", 1900)) == 6


def test_a_lost_port_stops_the_announcing_quietly():
    class Broken(FakeLink):
        def sendto(self, data, addr):
            raise OSError("network is down")

    a = dlna_ssdp.Announcer("192.168.1.10", UUID, Broken(), HOME)
    a.announce()
    assert a.handle(search("ssdp:all"), ("192.168.1.60", 1900)) == 0


def test_the_helper_needs_its_secret(monkeypatch):
    monkeypatch.delenv(dlna_ssdp.RELAY_ENV, raising=False)
    assert dlna_ssdp.main(["--uuid", UUID, "--relay-to", "172.17.0.2:8202"]) == 2


def test_the_helper_announces_on_each_home_port_and_relays(monkeypatch):
    monkeypatch.setenv(dlna_ssdp.RELAY_ENV, "s" * 32)
    monkeypatch.setattr(dlna_ssdp, "lan_ips", lambda: ["192.168.1.10"])
    made = []

    class FakeRelay:
        def __init__(self, ip, port, to, secret, allowed):
            made.append((ip, port, to, secret, allowed("192.168.1.5"), allowed("8.8.8.8")))

        def serve(self, stop):
            stop.wait()

    monkeypatch.setattr(dlna_relay, "Relay", FakeRelay)
    link = FakeLink()
    link.stop = threading.Event()
    monkeypatch.setattr(dlna_ssdp, "Link", lambda ip: link)
    monkeypatch.setattr(dlna_ssdp.signal, "signal", lambda *a: None)
    monkeypatch.setattr(dlna_ssdp.time, "sleep", lambda s: None)
    calls = iter([["192.168.1.10"], ["192.168.1.11"]])
    monkeypatch.setattr(dlna_ssdp, "lan_ips", lambda: next(calls))
    monkeypatch.setattr(dlna_ssdp, "CHECK_PORTS_S", 0.0)
    code = dlna_ssdp.main(["--uuid", UUID, "--relay-to", "172.17.0.2:8202", "--home", "192.168.0.0/16"])
    assert code == dlna_ssdp.PORTS_CHANGED
    assert made == [("192.168.1.10", 8202, ("172.17.0.2", 8202), "s" * 32, True, False)]


# --------------------------------------------------------------------------------------- the relay
def test_the_relays_first_line_is_checked():
    line = dlna_relay.preface("s" * 32, "192.168.1.5", "192.168.1.10")
    assert dlna_relay.read_preface(line, "s" * 32) == ("192.168.1.5", "192.168.1.10")
    assert dlna_relay.read_preface(line, "t" * 32) is None
    assert dlna_relay.read_preface(b"GET / HTTP/1.1\r\n", "s" * 32) is None
    assert dlna_relay.read_preface(line, "") is None


class FakeConn:
    def __init__(self):
        self.sent = b""
        self.closed = False

    def sendall(self, data):
        self.sent += data

    def close(self):
        self.closed = True


def test_the_relay_refuses_outside_and_passes_home_on():
    listener = type("L", (), {"close": lambda self: None})()
    passed = []
    reached = threading.Event()

    def connect(to, timeout):
        a, b = socket.socketpair()
        passed.append((to, b))
        reached.set()
        return a

    r = dlna_relay.Relay("192.168.1.10", 8202, ("172.17.0.2", 8202), "s" * 32, HOME, listener, connect)
    out = FakeConn()
    assert r.take(out, ("8.8.8.8", 5000)) is False
    assert out.sent.startswith(b"HTTP/1.1 403") and out.closed
    tv, here = socket.socketpair()
    assert r.take(here, ("192.168.1.5", 5000)) is True
    tv.sendall(b"GET /dlna/description.xml HTTP/1.1\r\n\r\n")
    tv.shutdown(socket.SHUT_WR)
    assert reached.wait(30) and passed[0][0] == ("172.17.0.2", 8202)
    app_side = passed[0][1]
    got = b""
    app_side.settimeout(5)
    while not got.endswith(b"\r\n\r\n"):
        chunk = app_side.recv(4096)
        if not chunk:
            break
        got += chunk
    assert got == dlna_relay.preface("s" * 32, "192.168.1.5", "192.168.1.10") + (
        b"GET /dlna/description.xml HTTP/1.1\r\n\r\n"
    )
    app_side.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
    app_side.close()
    tv.settimeout(5)
    assert tv.recv(100).startswith(b"HTTP/1.1 200 OK")
    tv.close()


# --------------------------------------------------------------------------------------- the XML
def test_the_device_description_names_the_server_and_its_services():
    root = ET.fromstring(dlna_xml.description("Kiboto (Den & <Co>)", UUID))
    ns = {"u": "urn:schemas-upnp-org:device-1-0"}
    dev = root.find("u:device", ns)
    assert dev.find("u:friendlyName", ns).text == "Kiboto (Den & <Co>)"
    assert dev.find("u:deviceType", ns).text == "urn:schemas-upnp-org:device:MediaServer:1"
    assert dev.find("u:UDN", ns).text == f"uuid:{UUID}"
    types = [s.find("u:serviceType", ns).text for s in dev.find("u:serviceList", ns)]
    assert types == list(dlna_ssdp.SERVICES)
    controls = [s.find("u:controlURL", ns).text for s in dev.find("u:serviceList", ns)]
    assert controls[0] == "/dlna/control/ContentDirectory"


@pytest.mark.parametrize("service", ["ContentDirectory", "ConnectionManager", "X_MS_MediaReceiverRegistrar"])
def test_each_service_description_is_whole(service):
    root = ET.fromstring(dlna_xml.scpd(service))
    ns = {"s": "urn:schemas-upnp-org:service-1-0"}
    variables = {v.find("s:name", ns).text for v in root.find("s:serviceStateTable", ns)}
    for action in root.find("s:actionList", ns):
        for arg in action.find("s:argumentList", ns):
            assert arg.find("s:relatedStateVariable", ns).text in variables
    assert dlna_xml.scpd("Nope") is None


def test_text_that_xml_cannot_carry_is_left_out():
    assert dlna_xml.text("a\x01b & <c>") == "ab &amp; &lt;c&gt;"
    assert dlna_xml.attr('say "hi"') in ("'say \"hi\"'", '"say &quot;hi&quot;"')


def test_a_soap_request_is_read_and_a_doctype_is_refused():
    body = soap("Browse", ObjectID="0", BrowseFlag="BrowseDirectChildren")
    assert dlna_xml.read_action(body) == ("Browse", {"ObjectID": "0", "BrowseFlag": "BrowseDirectChildren"})
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
    for bad in (bomb, b"not xml", b"<a/>", b"x" * (dlna_xml.MAX_REQUEST + 1)):
        with pytest.raises(dlna_xml.SoapError):
            dlna_xml.read_action(bad)


# --------------------------------------------------------------------------------------- the content
@pytest.fixture
def index():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, parent_dir TEXT,"
        " file_name TEXT, size_bytes INTEGER, mtime_ns INTEGER, modality TEXT)"
    )
    lock = threading.Lock()

    def add(path, size=1000, modality="video"):
        parent, name = path.rsplit("/", 1)
        with lock:
            cur = db.execute(
                "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, size_bytes, mtime_ns, modality)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (path, parent, name, size, 1_700_000_000 * 10**9, modality),
            )
            return cur.lastrowid

    def rows(sql, params):
        with lock:
            return db.execute(sql, params).fetchall()

    add.rows = rows
    return add


def didl(result):
    return ET.fromstring(result)


def soap(action, **args):
    inner = "".join(f"<{k}>{v}</{k}>" for k, v in args.items())
    return (
        '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
        f'<u:{action} xmlns:u="urn:schemas-upnp-org:service:ContentDirectory:1">{inner}</u:{action}>'
        "</s:Body></s:Envelope>"
    ).encode()


def test_the_top_shows_the_picked_folders_only(index):
    index("/mnt/user/Films/Heat (1995).mkv")
    index("/mnt/user/Films/Kids/Cars.mp4")
    index("/mnt/user/Private/Secret.mp4")
    index("/mnt/user/Films/notes.txt", modality="text")
    lib = Library(["/mnt/user/Films", "/mnt/user/Films/", "relative"], rows=index.rows, duration=lambda *a: None)
    assert lib.folders == ["/mnt/user/Films"]
    result, returned, total = lib.browse("0", "BrowseDirectChildren", 0, 0, BASE)
    root = didl(result)
    assert (returned, total) == (1, 1)
    c = root.find("d:container", NS)
    assert c.get("id") == "d0" and c.get("parentID") == "0" and c.get("childCount") == "2"
    assert c.find("dc:title", NS).text == "Films"
    assert "Private" not in result and "Secret" not in result


def test_a_folder_lists_its_folders_then_its_films_in_natural_order(index):
    for name in ("Film 10.mp4", "Film 2.mp4", "film 1.MP4"):
        index(f"/mnt/user/Films/{name}")
    index("/mnt/user/Films/Show/Season 1/S01E01.mkv")
    index("/mnt/user/Films/Show/Season 1/S01E02.mkv")
    index("/mnt/user/Films/Show/extra.mp4")
    index("/mnt/user/Films/.hidden/x.mp4")
    index("/mnt/user/Films/odd.xyz")
    lib = Library(["/mnt/user/Films"], rows=index.rows, duration=lambda *a: 5425.5)
    root = didl(lib.browse("d0", "BrowseDirectChildren", 0, 0, BASE)[0])
    kids = list(root)
    assert [k.tag.rsplit("}", 1)[1] for k in kids] == ["container", "item", "item", "item"]
    assert [k.find("dc:title", NS).text for k in kids] == ["Show", "film 1", "Film 2", "Film 10"]
    show = kids[0]
    assert show.get("childCount") == "2" and show.get("parentID") == "d0"
    res = kids[1].find("d:res", NS)
    assert res.get("duration") == "1:30:25.500" and res.get("size") == "1000"
    assert res.get("protocolInfo").startswith("http-get:*:video/mp4:DLNA.ORG_OP=01")
    assert res.text.startswith(f"{BASE}/dlna/media/v") and res.text.endswith(".mp4")
    assert kids[1].find("upnp:class", NS).text == "object.item.videoItem"
    season = didl(lib.browse(show.get("id"), "BrowseDirectChildren", 0, 0, BASE)[0])
    assert [k.find("dc:title", NS).text for k in season] == ["Season 1", "extra"]
    eps = didl(lib.browse(list(season)[0].get("id"), "BrowseDirectChildren", 0, 0, BASE)[0])
    assert [k.find("dc:title", NS).text for k in eps] == ["S01E01", "S01E02"]
    meta = didl(lib.browse(list(season)[0].get("id"), "BrowseMetadata", 0, 0, BASE)[0])
    assert meta[0].get("parentID") == show.get("id") and meta[0].find("dc:title", NS).text == "Season 1"


def test_names_with_ampersands_angles_and_unicode_come_through(index):
    index("/mnt/user/Films/Tom & Jerry <1>/Ça & 映画 \x07.mkv")
    lib = Library(["/mnt/user/Films"], rows=index.rows, duration=lambda *a: None)
    folder = didl(lib.browse("d0", "BrowseDirectChildren", 0, 0, BASE)[0])[0]
    assert folder.find("dc:title", NS).text == "Tom & Jerry <1>"
    item = didl(lib.browse(folder.get("id"), "BrowseDirectChildren", 0, 0, BASE)[0])[0]
    assert item.find("dc:title", NS).text == "Ça & 映画 "
    assert item.find("d:res", NS).get("duration") is None


def test_paging_follows_the_starting_index_and_count(index):
    for n in range(1, 26):
        index(f"/mnt/user/Films/Clip {n}.mp4")
    lib = Library(["/mnt/user/Films"], rows=index.rows, duration=lambda *a: None)
    result, returned, total = lib.browse("d0", "BrowseDirectChildren", 10, 5, BASE)
    assert (returned, total) == (5, 25)
    assert [k.find("dc:title", NS).text for k in didl(result)] == [f"Clip {n}" for n in range(11, 16)]
    assert lib.browse("d0", "BrowseDirectChildren", 40, 5, BASE)[1:] == (0, 25)
    assert lib.browse("d0", "BrowseDirectChildren", 0, 0, BASE)[1] == 25
    with pytest.raises(ValueError):
        lib.browse("d0", "BrowseDirectChildren", -1, 5, BASE)
    with pytest.raises(ValueError):
        lib.browse("d0", "BrowseSideways", 0, 5, BASE)


def _id(n, rel):
    return f"d{n}." + base64.urlsafe_b64encode(rel.encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "oid",
    [
        "d1",
        "d0x",
        "x0",
        "",
        "d0.!!!",
        _id(0, "../Private"),
        _id(0, "/etc"),
        _id(0, "a/../../b"),
        _id(0, "./a"),
        _id(0, "a//b"),
        _id(0, ".hidden"),
        _id(0, "a\x00b"),
        "v999",
        "v12abc",
    ],
)
def test_ids_that_leave_the_picked_folders_name_nothing(index, oid):
    index("/mnt/user/Films/a.mp4")
    index("/mnt/user/Private/b.mp4")
    lib = Library(["/mnt/user/Films"], rows=index.rows, duration=lambda *a: None)
    with pytest.raises((NoSuchObject, ValueError)):
        lib.browse(oid, "BrowseMetadata", 0, 0, BASE)


def test_a_video_outside_the_picked_folders_is_never_served(index):
    inside_id = index("/mnt/user/Films/a.mp4")
    outside_id = index("/mnt/user/Private/b.mp4")
    trash_id = index("/mnt/user/Films/.Trash/c.mp4")
    lib = Library(["/mnt/user/Films"], rows=index.rows, duration=lambda *a: None)
    assert lib.video(inside_id).name == "a.mp4"
    assert lib.video(outside_id) is None and lib.video(trash_id) is None
    meta = didl(lib.browse(f"v{inside_id}", "BrowseMetadata", 0, 0, BASE)[0])[0]
    assert meta.get("parentID") == "d0"


def test_nested_picks_and_same_names_are_told_apart(index):
    index("/mnt/a/Films/x.mp4")
    index("/mnt/b/Films/y.mp4")
    index("/mnt/b/Films/Kids/z.mp4")
    lib = Library(["/mnt/a/Films", "/mnt/b/Films", "/mnt/b/Films/Kids"], rows=index.rows, duration=lambda *a: None)
    titles = [c.find("dc:title", NS).text for c in didl(lib.browse("0", "BrowseDirectChildren", 0, 0, BASE)[0])]
    assert titles == ["Films (a)", "Films (b)", "Kids"]
    zid = [r[0] for r in index.rows("SELECT file_id FROM indexed_files WHERE file_name = 'z.mp4'", ())][0]
    assert didl(lib.browse(f"v{zid}", "BrowseMetadata", 0, 0, BASE)[0])[0].get("parentID") == "d2"


def test_the_picker_offers_kibs_folders_then_folders_with_videos(index):
    index("/mnt/user/Films/a.mp4")
    index("/mnt/user/Films/b.mp4")
    index("/mnt/user/Phone/c.mp4")
    index("/mnt/user/.cache/d.mp4")
    out = Library([], rows=index.rows).suggested(["/mnt/user"])
    assert out[0] == {"path": "/mnt/user", "name": "user", "videos": 3}
    assert [o["path"] for o in out[1:]] == ["/mnt/user/Films", "/mnt/user/Phone"]


def test_lengths_come_from_what_kiboto_already_read(monkeypatch):
    from backend.services import media_info

    monkeypatch.setattr(media_info, "_CACHE", type(media_info._CACHE)())
    assert dlna_content.cached_duration("/x.mp4", 10, 20) is None
    media_info._CACHE[("/x.mp4", 10, 20)] = {"duration": 61.25}
    assert dlna_content.cached_duration("/x.mp4", 10, 20) == 61.25
    assert dlna_content.duration_text(3661.5) == "1:01:01.500"


def test_the_index_is_never_started_from_here(monkeypatch):
    from backend.services import rag_engine

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)
    assert dlna_content.index_rows("SELECT 1", ()) == []


# --------------------------------------------------------------------------------------- the server
@pytest.fixture
def films(tmp_path, index):
    root = tmp_path / "Films"
    root.mkdir()
    film = root / "Holiday.mp4"
    film.write_bytes(bytes(range(256)) * 4)
    fid = index(str(film), size=1024)
    return {"root": str(root), "film": str(film), "id": fid, "rows": index.rows}


def make_app(films, saw=None, played=None):
    cur = dlna_server.Current("Kiboto (ark)", UUID, [films["root"]], 7)
    return dlna_server.App(
        lambda: cur,
        HOME,
        saw,
        library=lambda folders: Library(folders, rows=films["rows"], duration=lambda *a: None),
        after_play=(played.append if played is not None else (lambda p: None)),
        poster=lambda path, size, mtime: b"\xff\xd8jpeg" if path.endswith("Holiday.mp4") else None,
    )


def test_byte_ranges():
    assert dlna_server.byte_range(None, 100) is None
    assert dlna_server.byte_range("bytes=0-9", 100) == (0, 9)
    assert dlna_server.byte_range("bytes=90-", 100) == (90, 99)
    assert dlna_server.byte_range("bytes=50-500", 100) == (50, 99)
    assert dlna_server.byte_range("bytes=-10", 100) == (90, 99)
    assert dlna_server.byte_range("bytes=-500", 100) == (0, 99)
    assert dlna_server.byte_range("bytes=0-1,5-6", 100) is None
    assert dlna_server.byte_range("items=0-9", 100) is None
    for bad in ("bytes=100-", "bytes=9-3", "bytes=x-", "bytes=-0", "bytes=5", "bytes=-x"):
        assert dlna_server.byte_range(bad, 100) == dlna_server.INVALID, bad
    assert dlna_server.byte_range("bytes=0-", 0) == dlna_server.INVALID


def test_streaming_a_range_an_open_range_the_whole_file_and_a_bad_range(films):
    played = []
    app = make_app(films, played=played)
    path = f"/dlna/media/v{films['id']}.mp4"
    r = app.respond("GET", path, {"range": "bytes=10-19"}, b"", BASE)
    assert r.status == 206 and r.file == (os.path.realpath(films["film"]), 10, 10)
    h = dict(r.headers)
    assert h["Content-Range"] == "bytes 10-19/1024" and h["Accept-Ranges"] == "bytes"
    assert h["transferMode.dlna.org"] == "Streaming" and h["contentFeatures.dlna.org"].startswith("DLNA.ORG_OP=01")
    assert h["Content-Type"] == "video/mp4"
    r = app.respond("GET", path, {"range": "bytes=1000-"}, b"", BASE)
    assert r.status == 206 and r.file[1:] == (1000, 24)
    r = app.respond("GET", path, {}, b"", BASE)
    assert r.status == 200 and r.file[1:] == (0, 1024)
    r = app.respond("GET", path, {"range": "bytes=5000-"}, b"", BASE)
    assert r.status == 416 and dict(r.headers)["Content-Range"] == "bytes */1024" and r.file is None
    assert played == [os.path.realpath(films["film"])] * 3


def test_head_answers_from_the_index_without_touching_the_file(films):
    def no_disk(path, folders):
        raise AssertionError("HEAD must not read the drive")

    app = make_app(films)
    app.resolver = no_disk
    r = app.respond("HEAD", f"/dlna/media/v{films['id']}.mp4", {}, b"", BASE)
    assert r.status == 200 and dict(r.headers)["Content-Length"] == "1024" and r.file is None


def test_a_symbolic_link_out_of_the_picked_folder_is_not_streamed(films, tmp_path, index):
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"secret")
    link = os.path.join(films["root"], "Link.mp4")
    os.symlink(secret, link)
    fid = index(link, size=6)
    app = make_app(films)
    assert app.respond("GET", f"/dlna/media/v{fid}.mp4", {}, b"", BASE).status == 404
    assert app.respond("GET", "/dlna/media/v999999.mp4", {}, b"", BASE).status == 404


def test_descriptions_posters_events_and_unknown_paths(films):
    app = make_app(films)
    r = app.respond("GET", "/dlna/description.xml", {}, b"", BASE)
    assert r.status == 200 and b"<friendlyName>Kiboto (ark)</friendlyName>" in r.body
    assert app.respond("GET", "/dlna/ContentDirectory.xml", {}, b"", BASE).status == 200
    assert app.respond("GET", "/dlna/Nope.xml", {}, b"", BASE).status == 404
    art = app.respond("GET", f"/dlna/art/v{films['id']}.jpg", {}, b"", BASE)
    assert art.status == 200 and art.body.startswith(b"\xff\xd8")
    assert app.respond("GET", "/dlna/art/v999.jpg", {}, b"", BASE).status == 404
    sub = app.respond("SUBSCRIBE", "/dlna/event/ContentDirectory", {}, b"", BASE)
    assert sub.status == 200 and dict(sub.headers)["SID"].startswith("uuid:")
    assert app.respond("UNSUBSCRIBE", "/dlna/event/ContentDirectory", {}, b"", BASE).status == 200
    assert app.respond("SUBSCRIBE", "/dlna/event/Nope", {}, b"", BASE).status == 404
    assert app.respond("GET", "/other", {}, b"", BASE).status == 404
    assert app.respond("DELETE", "/dlna/description.xml", {}, b"", BASE).status == 405


def test_soap_browse_and_the_other_actions(films):
    app = make_app(films)
    r = app.respond(
        "POST",
        "/dlna/control/ContentDirectory",
        {},
        soap("Browse", ObjectID="d0", BrowseFlag="BrowseDirectChildren", StartingIndex="0", RequestedCount="10"),
        BASE,
    )
    assert r.status == 200
    body = ET.fromstring(r.body)[0][0]
    values = {el.tag: el.text for el in body}
    assert values["NumberReturned"] == "1" and values["TotalMatches"] == "1" and values["UpdateID"] == "7"
    item = didl(values["Result"])[0]
    assert item.find("dc:title", NS).text == "Holiday"
    for action, field in (
        ("GetSystemUpdateID", "Id"),
        ("GetSearchCapabilities", "SearchCaps"),
        ("GetSortCapabilities", "SortCaps"),
    ):
        r = app.respond("POST", "/dlna/control/ContentDirectory", {}, soap(action), BASE)
        assert r.status == 200 and f"<{field}>".encode() in r.body
    r = app.respond("POST", "/dlna/control/ConnectionManager", {}, soap("GetProtocolInfo"), BASE)
    assert b"http-get:*:video/x-matroska:DLNA.ORG_OP=01" in r.body
    assert (
        app.respond("POST", "/dlna/control/ConnectionManager", {}, soap("GetCurrentConnectionInfo"), BASE).status == 200
    )
    r = app.respond("POST", "/dlna/control/X_MS_MediaReceiverRegistrar", {}, soap("IsAuthorized"), BASE)
    assert b"<Result>1</Result>" in r.body


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (soap("Browse", ObjectID="d9", BrowseFlag="BrowseDirectChildren"), b"701"),
        (soap("Browse", ObjectID="d0", BrowseFlag="BrowseDirectChildren", StartingIndex="x"), b"402"),
        (soap("Search", ContainerID="0"), b"401"),
        (b"<not soap", b"401"),
    ],
)
def test_soap_faults(films, body, code):
    r = make_app(films).respond("POST", "/dlna/control/ContentDirectory", {}, body, BASE)
    assert r.status == 500 and b"<errorCode>" + code + b"</errorCode>" in r.body


def test_soap_to_an_unknown_service_is_not_found(films):
    assert make_app(films).respond("POST", "/dlna/control/Nope", {}, soap("Browse"), BASE).status == 404


# --------------------------------------------------------------------------------------- over a socket
def _get(port, raw, preface=b""):
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(preface + raw)
        data = b""
        # the server may answer and close before all of it is read: the end of the answer is the end
        with contextlib.suppress(OSError):  # ENOTCONN or a reset once it closed
            s.shutdown(socket.SHUT_WR)
            while chunk := s.recv(65536):
                data += chunk
    return data


@pytest.fixture
def served(films):
    seen = []
    app = make_app(films, saw=seen.append)
    app.allowed = lambda ip: ip in ("127.0.0.1", "192.168.1.5")
    servers = []

    def start(secret=""):
        server = dlna_server.Server(("127.0.0.1", 0), app, secret=secret, public_port=8202)
        servers.append(server)
        dlna_server.serve(server)
        return server.server_address[1]

    yield start, seen
    for s in servers:
        dlna_server.close(s)


def test_a_range_is_streamed_over_the_socket(served, films):
    start, seen = served
    port = start()
    got = _get(
        port,
        f"GET /dlna/media/v{films['id']}.mp4 HTTP/1.1\r\nRange: bytes=256-263\r\nConnection: close\r\n\r\n".encode(),
    )
    head, _, body = got.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 206") and b"Content-Range: bytes 256-263/1024" in head
    assert body == bytes(range(8)) and seen == ["127.0.0.1"]
    head = _get(port, f"HEAD /dlna/media/v{films['id']}.mp4 HTTP/1.1\r\nConnection: close\r\n\r\n".encode())
    assert b"Content-Length: 1024" in head and head.endswith(b"\r\n\r\n")


def test_behind_the_relay_only_its_first_line_lets_a_home_device_in(served, films):
    start, _seen = served
    port = start(secret="s" * 32)
    req = b"GET /dlna/ContentDirectory.xml HTTP/1.1\r\nConnection: close\r\n\r\n"
    assert _get(port, req) == b""  # no first line: nothing
    assert _get(port, req, dlna_relay.preface("t" * 32, "192.168.1.5", "192.168.1.10")) == b""
    # refused right after the first line, so the request is not sent (it would race the server's close)
    assert _get(port, b"", dlna_relay.preface("s" * 32, "8.8.8.8", "192.168.1.10")) == dlna_server.REFUSED
    body = soap("Browse", ObjectID="d0", BrowseFlag="BrowseDirectChildren")
    post = b"POST /dlna/control/ContentDirectory HTTP/1.1\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(
        body
    )
    ok = _get(port, post + body, dlna_relay.preface("s" * 32, "192.168.1.5", "192.168.1.10"))
    assert ok.startswith(b"HTTP/1.1 200") and b"http://192.168.1.10:8202/dlna/media/v" in ok


def test_an_outside_address_gets_403_before_its_request_is_read(films):
    app = make_app(films)
    app.allowed = lambda ip: False  # 127.0.0.1 is not a home address
    server = dlna_server.Server(("127.0.0.1", 0), app)
    dlna_server.serve(server)
    try:
        # nothing is sent: the refusal comes on connecting (sending first would race the server's close)
        with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=10) as s:
            data = b""
            while chunk := s.recv(65536):
                data += chunk
        assert data == dlna_server.REFUSED
    finally:
        dlna_server.close(server)


def test_too_long_a_request_body_is_refused(served):
    start, _seen = served
    port = start()
    got = _get(port, b"POST /dlna/control/ContentDirectory HTTP/1.1\r\nContent-Length: 999999\r\n\r\n")
    assert got.startswith(b"HTTP/1.1 413")
