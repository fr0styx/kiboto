"""Picture subtitle files beside a film (Blu-ray .sup, DVD .idx+.sub) for the player to draw in the page,
and the short-lived link the browser's own cast pickers (AirPlay in Safari, Remote Playback) play.

The DVD files are made here byte by byte (an MPEG program stream holding DVD subtitle packets, and its
.idx), read back with the real FFmpeg (PyAV), made PGS, and the PGS read again with FFmpeg's own PGS
decoder."""

import os
import shutil
import struct
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.services import cast, cast_session, media_sidecars, picture_subs, video_compat
from tests.media_samples import make_mkv

av = pytest.importorskip("av")

# --- making DVD subtitles ----------------------------------------------------------------------


def _spu(w, h, colour=1, stop=2.0, x=10, y=20):
    """One DVD subtitle packet: a w×h block of `colour`, shown at (x, y), taken off after `stop` s."""
    line = bytes([0x00, colour & 3])  # "this colour to the end of the line"
    top, bottom = line * ((h + 1) // 2), line * (h // 2)
    pix = top + bottom
    ctrl1 = 4 + len(pix)
    x2, y2 = x + w - 1, y + h - 1
    c1 = bytearray(struct.pack(">HH", 0, 0)) + bytes([0x01, 0x03, 0x01, 0x23, 0x04, 0xFF, 0xF0, 0x05])
    c1 += bytes([x >> 4, ((x & 15) << 4) | (x2 >> 8), x2 & 255, y >> 4, ((y & 15) << 4) | (y2 >> 8), y2 & 255])
    c1 += bytes([0x06]) + struct.pack(">HH", 4, 4 + len(top)) + bytes([0xFF])
    ctrl2 = ctrl1 + len(c1)
    c1[2:4] = struct.pack(">H", ctrl2)
    c2 = struct.pack(">HH", int(stop * 90000 / 1024), ctrl2) + bytes([0x02, 0xFF])
    body = pix + bytes(c1) + c2
    return struct.pack(">HH", 4 + len(body), ctrl1) + body


def _pes(payload, pts, track=0):
    stamp = bytes(
        [
            ((pts >> 29) & 0x0E) | 0x21,
            (pts >> 22) & 0xFF,
            ((pts >> 14) & 0xFE) | 1,
            (pts >> 7) & 0xFF,
            ((pts << 1) & 0xFE) | 1,
        ]
    )
    data = bytes([0x81, 0x80, 0x05]) + stamp + bytes([0x20 + track]) + payload  # a DVD's subtitle track n is 0x20+n
    return b"\x00\x00\x01\xbd" + struct.pack(">H", len(data)) + data


PACK = b"\x00\x00\x01\xba" + bytes([0x44, 0x00, 0x04, 0x00, 0x04, 0x01, 0x01, 0x89, 0xC3, 0xF8])


def make_vobsub(folder, stem, subs, tracks=("en",), size=(720, 576)):
    """stem.idx + stem.sub with `subs` [(start s, w, h, colour)] in every listed track."""
    sub = bytearray()
    palette = ", ".join(["000000", "ffffff", "808080", "ff0000"] + ["000000"] * 12)
    idx = f"# VobSub index file, v7\nsize: {size[0]}x{size[1]}\norg: 0, 0\npalette: {palette}\n\n"
    for n, lang in enumerate(tracks):
        idx += f"id: {lang}, index: {n}\n"
        for start, w, h, colour in subs if lang else ():  # a track without a language holds nothing here
            pos = len(sub)
            pkt = PACK + _pes(_spu(w, h, colour), int(start * 90000), n)
            pad = (-len(pkt)) % 2048
            sub += pkt + b"\x00\x00\x01\xbe" + struct.pack(">H", pad - 6) + b"\xff" * (pad - 6)
            ms = int(start * 1000)
            idx += f"timestamp: 00:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}:{ms % 1000:03d}, filepos: {pos:09x}\n"
    with open(os.path.join(folder, stem + ".sub"), "wb") as f:
        f.write(bytes(sub))
    with open(os.path.join(folder, stem + ".idx"), "w", encoding="utf-8") as f:
        f.write(idx)
    return os.path.join(folder, stem + ".idx")


def read_pgs(data, tmp_path):
    """[(seconds, [(x, y, w, h, set of indices)])] of every display set, read by FFmpeg's PGS decoder."""
    sup = tmp_path / f"{uuid.uuid4().hex}.sup"
    sup.write_bytes(data)
    out = []
    with av.open(str(sup)) as c:
        s = c.streams[0]
        assert s.codec_context.name == "pgssub"
        for p in c.demux(s):
            if p.pts is None:
                continue
            rects = [(r.x, r.y, r.width, r.height, set(bytes(r.planes[0]))) for r in s.decode(p)]
            if rects:
                out.append((float(p.pts * p.time_base), rects))
    return out


@pytest.fixture()
def here(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    folder = os.path.join(os.environ["POOL_PATH"], f"v1-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    media_sidecars._list_cache.clear()
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


# --- which files belong to the film -----------------------------------------------------------


def test_picture_subtitle_files_beside_the_film_are_listed_with_their_languages(here):
    video = _write(os.path.join(here, "Film.2020.mkv"))
    _write(os.path.join(here, "Film.2020.German.forced.sup"))
    _write(os.path.join(here, "Other.sup"))  # another film's
    make_vobsub(here, "Film.2020", [(1.0, 8, 4, 1)], tracks=("en", "", "fr"))  # the second lists no subtitles
    make_vobsub(here, "Film.2020.lonely", [(1.0, 8, 4, 1)])
    os.remove(os.path.join(here, "Film.2020.lonely.sub"))  # an .idx without its pictures shows nothing
    _write(os.path.join(here, "Subs", "Film.2020.es.sup"))
    found = [
        (os.path.relpath(s["path"], here), s["format"], s["language"], s["track"], s["forced"])
        for s in media_sidecars.picture_subtitles(video)
    ]
    assert found == [
        ("Film.2020.German.forced.sup", "pgs", "de", 0, True),
        ("Film.2020.idx", "vobsub", "en", 0, False),
        ("Film.2020.idx", "vobsub", "fr", 2, False),
        ("Subs/Film.2020.es.sup", "pgs", "es", 0, False),
    ]
    # the text subtitle list stays as it was
    assert media_sidecars.sidecar_subtitles(video) == []


def test_an_unreadable_idx_lists_no_track(here, monkeypatch):
    assert media_sidecars.idx_tracks(os.path.join(here, "missing.idx")) == []


# --- PGS as libpgs reads it ---------------------------------------------------------------------


def test_runs_are_written_in_pgs_codes():
    assert picture_subs.rle_row(b"\x01") == b"\x01\x00\x00"  # one plain pixel
    assert picture_subs.rle_row(b"\x00" * 5) == b"\x00\x05\x00\x00"
    assert picture_subs.rle_row(b"\x00" * 300) == b"\x00\x41\x2c\x00\x00"
    assert picture_subs.rle_row(b"\x02" * 10) == b"\x00\x8a\x02\x00\x00"
    assert picture_subs.rle_row(b"\x03" * 200) == b"\x00\xc0\xc8\x03\x00\x00"
    long = picture_subs.rle_row(b"\x01" * (0x3FFF + 2))  # past the longest run: one more code
    assert long == b"\x00\xff\xff\x01" + b"\x01\x01" + b"\x00\x00"


def test_colours_go_the_way_libpgs_turns_them_back():
    def back(y, cr, cb, a):  # libpgs's paletteDefinitionSegment.ts
        cr, cb = cr - 128, cb - 128
        clip = lambda v: max(0, min(255, round(v)))  # noqa: E731
        return clip(y + 1.402 * cr), clip(y - 0.34414 * cb - 0.71414 * cr), clip(y + 1.772 * cb), a

    for rgba in [(255, 255, 255, 255), (0, 0, 0, 255), (255, 0, 0, 128), (20, 200, 90, 0)]:
        assert all(abs(a - b) <= 2 for a, b in zip(back(*picture_subs.ycrcb(rgba)), rgba, strict=True))


def test_a_large_picture_is_split_over_several_object_segments(tmp_path):
    w, h = 1920, 200
    noise = bytes((i * 7 + y) % 3 + 1 for y in range(h) for i in range(w))  # no runs: one byte a pixel
    pic = {
        "x": 0,
        "y": 800,
        "w": w,
        "h": h,
        "indices": noise,
        "stride": w,
        "colours": [(0, 0, 0, 0)] + [(255,) * 4] * 3,
    }
    data = picture_subs.display_set(90000, 0, (1920, 1080), pic)
    assert data.count(b"PG") >= 1 and len(data) > 0xFFFF
    kinds = []
    pos = 0
    while pos < len(data):
        assert data[pos : pos + 2] == b"PG"
        kind, size = data[pos + 10], int.from_bytes(data[pos + 11 : pos + 13], "big")
        kinds.append((kind, data[pos + 16] if kind == 0x15 else None))
        pos += 13 + size
    ods = [flags for kind, flags in kinds if kind == 0x15]
    assert len(ods) >= 6 and ods[0] == 0x80 and ods[-1] == 0x40 and set(ods[1:-1]) == {0}
    full = data + picture_subs.display_set(180000, 1, (1920, 1080), None)
    ((at, ((x, y, rw, rh, seen),)),) = read_pgs(full, tmp_path)
    assert (at, x, y, rw, rh, seen) == (1.0, 0, 800, w, h, {1, 2, 3})


# --- DVD subtitles made PGS ----------------------------------------------------------------------


def test_dvd_subtitles_become_pgs_that_ffmpeg_reads_back(tmp_path):
    idx = make_vobsub(str(tmp_path), "Film", [(1.0, 40, 12, 1), (5.0, 60, 8, 3), (5.5, 30, 6, 2)])
    data = picture_subs.vobsub_to_pgs(idx)
    shown = read_pgs(data, tmp_path)
    assert shown == [
        (1.0, [(10, 20, 40, 12, {1})]),
        (5.0, [(10, 20, 60, 8, {3})]),
        (5.5, [(10, 20, 30, 6, {2})]),
    ]
    # each one is taken off when the DVD says (about 2 s), or when the next one comes
    stamps = []
    pos = 0
    while pos < len(data):
        kind, size = data[pos + 10], int.from_bytes(data[pos + 11 : pos + 13], "big")
        if kind == 0x16:
            stamps.append((int.from_bytes(data[pos + 2 : pos + 6], "big") / 90000, data[pos + 13 + 10]))
        pos += 13 + size
    assert [round(t, 2) for t, _n in stamps] == [1.0, 2.99, 5.0, 5.5, 5.5, 7.49]
    assert [n for _t, n in stamps] == [1, 0, 1, 0, 1, 0]  # objects: one, then none


def test_a_second_track_and_refusals(tmp_path, monkeypatch):
    idx = make_vobsub(str(tmp_path), "Two", [(2.0, 16, 4, 2)], tracks=("en", "de"))
    assert read_pgs(picture_subs.vobsub_to_pgs(idx, 1), tmp_path) == [(2.0, [(10, 20, 16, 4, {2})])]
    with pytest.raises(picture_subs.Unreadable):
        picture_subs.vobsub_to_pgs(idx, 5)
    junk = tmp_path / "Junk.idx"
    junk.write_text("not an index")
    (tmp_path / "Junk.sub").write_bytes(b"\x00" * 10)
    with pytest.raises(picture_subs.Unreadable):
        picture_subs.vobsub_to_pgs(str(junk))
    (tmp_path / "Alone.idx").write_text("x")
    with pytest.raises(picture_subs.Unreadable):
        picture_subs.vobsub_to_pgs(str(tmp_path / "Alone.idx"))
    monkeypatch.setattr(picture_subs, "MAX_SUB_BYTES", 10)
    with pytest.raises(picture_subs.Unreadable):
        picture_subs.vobsub_to_pgs(idx)


def test_at_most_so_many_subtitles_are_read(tmp_path, monkeypatch):
    idx = make_vobsub(str(tmp_path), "Many", [(1.0, 8, 4, 1), (3.0, 8, 4, 1), (6.0, 8, 4, 1)])
    monkeypatch.setattr(picture_subs, "MAX_SUBTITLES", 2)
    assert [at for at, _r in read_pgs(picture_subs.vobsub_to_pgs(idx), tmp_path)] == [1.0, 3.0]


def test_a_rectangle_with_its_own_palette_uses_it():
    class Rect:
        planes = [b"\x00\x01", bytes([3, 2, 1, 255] + [0] * 1020)]  # B, G, R, A words

    assert picture_subs._colours(Rect(), None)[0] == (1, 2, 3, 255)
    Rect.planes = [b"\x00"]
    assert picture_subs._colours(Rect(), None)[1] == (255, 255, 255, 255)  # nothing said: white on clear
    assert picture_subs._colours(Rect(), [(9, 9, 9, 9)]) == [(9, 9, 9, 9)]


def test_a_subtitle_that_ends_where_it_starts_is_left_out():
    pic = {"x": 0, "y": 0, "w": 1, "h": 1, "indices": b"\x01", "stride": 1, "colours": [(0, 0, 0, 0)] * 2}
    second = {**pic, "start": 2.0, "end": 3.0}
    out = picture_subs.write_pgs([{**pic, "start": 2.0, "end": 4.0}, second], (720, 576))
    assert out == picture_subs.write_pgs([second], (720, 576))  # the first is gone as soon as it comes
    assert picture_subs.write_pgs([{**pic, "start": 2.0, "end": 2.0}], (720, 576)) == b""


# --- the routes ----------------------------------------------------------------------------------


def test_the_player_is_told_of_the_files_and_gets_their_pictures(client, auth_headers, here, tmp_path):
    video = make_mkv(os.path.join(here, "Some.Film.mkv"))
    sup = _write(os.path.join(here, "Some.Film.en.sup"), b"PG" + b"\x00" * 11)
    make_vobsub(here, "Some.Film", [(1.0, 12, 4, 1)], tracks=("de",))
    info = client.get("/api/fs/media/info", params={"path": video}, headers=auth_headers).json()
    pics = [s for s in info["sidecar_subtitles"] if s.get("picture")]
    assert [(s["format"], s["language"], s["track"]) for s in pics] == [("pgs", "en", 0), ("vobsub", "de", 0)]
    assert all(s["picture_url"].startswith("/api/fs/subtitles/picture?") and "url" not in s for s in pics)
    r = client.get(pics[0]["picture_url"], headers=auth_headers)
    assert r.status_code == 200 and r.content == b"PG" + b"\x00" * 11
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["x-content-type-options"] == "nosniff"
    r = client.get(pics[1]["picture_url"], headers=auth_headers)
    assert r.status_code == 200 and read_pgs(r.content, tmp_path) == [(1.0, [(10, 20, 12, 4, {1})])]
    # only the files that belong to this film, by this film's address
    other = _write(os.path.join(here, "Elsewhere", "Some.Film.en.sup"))
    for params in (
        {"path": video, "file": other, "track": 0},
        {"path": video, "file": sup, "track": 1},
        {"path": video, "file": os.path.join(here, "Some.Film.mkv"), "track": 0},
    ):
        assert client.get("/api/fs/subtitles/picture", params=params, headers=auth_headers).status_code == 404
    outside = client.get("/api/fs/subtitles/picture", params={"path": "/etc/passwd", "file": sup}, headers=auth_headers)
    assert outside.status_code in (403, 404)
    import app as app_module

    stranger = TestClient(app_module.app)  # no sign-in (the test client keeps the admin's cookie)
    assert stranger.get("/api/fs/subtitles/picture", params={"path": video, "file": sup}).status_code == 401


def test_dvd_subtitles_that_cant_be_read_are_said(client, auth_headers, here, monkeypatch):
    video = make_mkv(os.path.join(here, "Broken.mkv"))
    idx = make_vobsub(here, "Broken", [(1.0, 12, 4, 1)])

    def unreadable(path, track):
        raise picture_subs.Unreadable("no")

    monkeypatch.setattr(picture_subs, "vobsub_to_pgs", unreadable)
    r = client.get("/api/fs/subtitles/picture", params={"path": video, "file": idx}, headers=auth_headers)
    assert r.status_code == 415


# --- the browser's pickers -----------------------------------------------------------------------

MP4 = {
    "container": "mov,mp4,m4a,3gp,3g2,mj2",
    "duration": 600.0,
    "video": {"codec": "h264", "bit_depth": 8},
    "audio": {"codec": "aac"},
    "hdr": False,
}


@pytest.fixture()
def casting(monkeypatch):
    from backend.services import console_shares, mdns_responder

    monkeypatch.setattr(cast_session, "_sessions", {})
    monkeypatch.setattr(mdns_responder, "lan_ips", lambda *a, **k: ["192.168.1.10"])
    monkeypatch.setattr(console_shares, "on_app_bridge", lambda ip: False)
    monkeypatch.setattr(cast_session.media_info, "probe", lambda path: dict(MP4))
    cast.save(True)
    yield
    cast.save(False)


def test_a_link_for_the_browsers_picker_plays_the_film_as_it_is(casting, tmp_path, caplog):
    import logging

    import app as app_module

    caplog.set_level(logging.DEBUG)

    film = tmp_path / "Holiday.mp4"
    film.write_bytes(b"0123456789" * 10)
    assert cast_session.browser_link("airplay", str(film), "Holiday.mp4", "sam", check=True) == {"mode": "direct"}
    assert cast_session._sessions == {}  # asking makes no link
    first = cast_session.browser_link("remote", str(film), "Holiday.mp4", "sam", "/films/Holiday.mp4")
    link = cast_session.browser_link("airplay", str(film), "Holiday.mp4", "sam", "/films/Holiday.mp4")
    assert link["url"].startswith("/api/cast/media/") and link["url"].endswith("/film.mp4")
    assert link["mode"] == "direct" and link["mime"] == "video/mp4"
    token = link["url"].split("/")[4]
    assert len(token) > 20 and token not in caplog.text  # the link's key is never logged
    assert "made a link for the browser's airplay picker" in caplog.text
    assert list(cast_session._sessions) == [link["id"]]  # one link a person: the first one ended
    assert first["id"] not in cast_session._sessions
    assert cast_session.mine("sam", True) == []  # not a cast Play on a TV or speaker shows
    tv = TestClient(app_module.app, client=("192.168.1.41", 40000))
    r = tv.get(link["url"], headers={"Range": "bytes=0-3"})
    assert r.status_code == 206 and r.content == b"0123"
    assert cast_session.stop(link["id"], "sam", False)["stopped"]
    assert tv.get(link["url"]).status_code == 404


def test_a_link_is_refused_where_the_device_would_need_a_conversion(casting, tmp_path, monkeypatch):
    film = tmp_path / "Old.avi"
    film.write_bytes(b"x")
    monkeypatch.setattr(cast_session.media_info, "probe", lambda p: {**MP4, "video": {"codec": "mpeg4"}})
    monkeypatch.setattr(video_compat, "cached", lambda target, opts: None)
    with pytest.raises(cast.SaidError) as e:
        cast_session.browser_link("remote", str(film), "Old.avi", "sam")
    assert e.value.text["msg_key"] == "srv.cast_cant_play"
    kept = tmp_path / "kept.mp4"
    kept.write_bytes(b"k")
    monkeypatch.setattr(video_compat, "cached", lambda target, opts: str(kept))  # a converted copy is kept
    assert cast_session.browser_link("remote", str(film), "Old.avi", "sam")["url"].endswith("/film.mp4")
    monkeypatch.setattr(cast_session.media_info, "probe", lambda p: None)
    with pytest.raises(cast.SaidError):
        cast_session.browser_link("airplay", str(film), "Old.avi", "sam")
    with pytest.raises(cast.SaidError):
        cast_session.browser_link("eject", str(film), "Old.avi", "sam")
    cast.save(False)
    with pytest.raises(cast.SaidError) as e:
        cast_session.browser_link("airplay", str(film), "Old.avi", "sam")
    assert e.value.text["msg_key"] == "srv.cast_off"


def test_the_link_route_answers_at_home_only(client, auth_headers, casting, tmp_path, monkeypatch):
    import app as app_module
    from backend import config

    root = tmp_path / "films"
    root.mkdir()
    (root / "Holiday.mp4").write_bytes(b"0123456789")
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    body = {"path": str(root / "Holiday.mp4"), "picker": "airplay"}
    away = client.post("/api/cast/link", json=body, headers=auth_headers)
    assert away.status_code == 409  # the test client has no home address
    phone = TestClient(app_module.app, client=("192.168.1.30", 40000))
    assert phone.post("/api/cast/link", json={**body, "check": True}, headers=auth_headers).json() == {"mode": "direct"}
    link = phone.post("/api/cast/link", json=body, headers=auth_headers).json()
    assert link["url"].startswith("/api/cast/media/")
    assert phone.post("/api/cast/link", json={**body, "picker": "x"}, headers=auth_headers).status_code == 422
    outside = phone.post("/api/cast/link", json={**body, "path": "/etc/passwd"}, headers=auth_headers)
    assert outside.status_code in (403, 404)
    cast.save(False)
    off = phone.post("/api/cast/link", json=body, headers=auth_headers)
    assert off.status_code == 409 and off.json()["error"] == "cast_off"
