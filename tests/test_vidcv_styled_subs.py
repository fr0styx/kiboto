"""Styled and picture subtitles: the fonts an MKV carries for its ASS track (listed by
/fs/media/info, served one by one to the page that draws the track, refused to anyone who may not
open the film), the ASS track as written, and a Blu-ray (PGS) picture track drawn into the
converted picture. Every sample file is made here, with a font that is only bytes."""

import os
import shutil
import struct
import tempfile
import uuid
from fractions import Fraction

import av
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.services import media_info, video_compat, video_pipeline
from backend.users_db import create_user

FONT = b"\x00\x01\x00\x00" + b"sample font bytes" * 8
ASS_HEADER = (
    "[Script Info]\nScriptType: v4.00+\nPlayResX: 640\nPlayResY: 360\n\n[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
    "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
    "MarginR, MarginV, Encoding\nStyle: Sign,Sample Sans,40,&H0000FFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,"
    "100,100,0,0,1,3,0,8,10,10,20,1\n\n[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    "Dialogue: 0,0:00:00.50,0:00:02.00,Sign,,0,0,0,,{\\an8}A sign\n"
)


@pytest.fixture()
def here(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setitem(video_compat._encoder_choice, "codec", "libx264")
    monkeypatch.setattr(media_info, "_CACHE", type(media_info._CACHE)())
    folder = os.path.join(os.environ["POOL_PATH"], f"vsd-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


# --- a sample film --------------------------------------------------------------------------------


def _segment(kind: int, payload: bytes) -> bytes:
    return bytes([kind]) + struct.pack(">H", len(payload)) + payload


def pgs_show(x: int, y: int, w: int, h: int, size=(160, 120)) -> bytes:
    """One PGS display set (as Matroska keeps it): a w×h block of opaque red at x, y."""
    pcs = struct.pack(">HHBHBBBB", *size, 0x10, 0, 0x80, 0, 0, 1) + struct.pack(">HBBHH", 0, 0, 0, x, y)
    wds = bytes([1]) + struct.pack(">BHHHH", 0, x, y, w, h)
    pds = bytes([0, 0, 1, 81, 240, 90, 255])  # palette entry 1: red as Y, Cr, Cb, alpha
    rle = bytes([0x00, 0x80 | w, 0x01, 0x00, 0x00]) * h  # each line: w pixels of entry 1, then end of line
    ods = struct.pack(">HBB", 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, "big") + struct.pack(">HH", w, h) + rle
    return _segment(0x16, pcs) + _segment(0x17, wds) + _segment(0x14, pds) + _segment(0x15, ods) + _segment(0x80, b"")


def pgs_clear(size=(160, 120)) -> bytes:
    return _segment(0x16, struct.pack(">HHBHBBBB", *size, 0x10, 1, 0x00, 0, 0, 0)) + _segment(0x80, b"")


def make_film(path, fonts=(("Sample Sans.ttf", "application/x-truetype-font", FONT),), seconds=3.0):
    """An MKV: H.264 picture, a PGS track (red block from 0.5 s to 1.5 s), an ASS track with its
    styles, a cover picture and the given font attachments."""
    with tempfile.TemporaryDirectory() as scratch:
        script = os.path.join(scratch, "track.ass")
        with open(script, "w", encoding="utf-8") as f:
            f.write(ASS_HEADER)
        with av.open(script) as styled:
            track = styled.streams.subtitles[0]
            lines = [p for p in styled.demux(track) if p.size]
            _write_film(path, fonts, seconds, track, lines)
    return str(path)


def _write_film(path, fonts, seconds, track, lines):
    with av.open(str(path), "w", format="matroska") as out:
        v = out.add_stream("libx264", rate=10)
        codec = v.cctx
        codec.width, codec.height, codec.pix_fmt = 160, 120, "yuv420p"
        pgs = out.add_mux_stream("hdmv_pgs_subtitle")
        pgs.metadata["language"] = "eng"
        ass = out.add_stream_from_template(track)  # the header (styles) travels as the track's extradata
        ass.metadata["language"] = "eng"
        out.add_attachment("cover.jpg", "image/jpeg", b"\xff\xd8\xff\xe0 not a font")
        for name, mime, data in fonts:
            out.add_attachment(name, mime, data)
        pictures = [(0.5, pgs_show(40, 40, 40, 20)), (1.5, pgs_clear())]
        for i in range(int(seconds * 10)):
            t = i / 10
            f = av.VideoFrame.from_image(Image.new("RGB", (160, 120), (20, 80, 160)))
            f.pts = i
            for p in v.encode(f):
                out.mux(p)
            while pictures and pictures[0][0] <= t:
                at, data = pictures.pop(0)
                pkt = av.Packet(data)
                pkt.stream, pkt.time_base = pgs, Fraction(1, 1000)
                pkt.pts = pkt.dts = int(at * 1000)
                out.mux(pkt)
            while lines and float(lines[0].pts * lines[0].time_base) <= t:
                pkt = lines.pop(0)
                pkt.stream = ass
                out.mux(pkt)
        for p in v.encode():
            out.mux(p)


def _login(client, username, role_id="share_user", password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# --- fonts ----------------------------------------------------------------------------------------


def test_the_fonts_a_film_carries_are_listed_and_its_cover_is_not(here):
    film = make_film(
        os.path.join(here, "film.mkv"),
        fonts=[
            ("Sample Sans.ttf", "application/x-truetype-font", FONT),
            ("Sample Serif.otf", "application/octet-stream", FONT + b"x"),  # known by its name
            ("notes.txt", "text/plain", b"not a font"),
        ],
    )
    info = media_info.probe(film)
    assert [(f["name"], f["type"], f["size"]) for f in info["fonts"]] == [
        ("Sample Sans.ttf", "font/ttf", len(FONT)),
        ("Sample Serif.otf", "font/otf", len(FONT) + 1),
    ]
    # the decoder's name differs between ffmpeg builds (hdmv_pgs_subtitle or pgssub, ass or ssa)
    assert [s["kind"] for s in info["subtitle_streams"]] == ["image", "text"]
    data, mime = media_info.font_data(film, info["fonts"][1]["index"])
    assert data == FONT + b"x" and mime == "font/otf"
    with pytest.raises(LookupError):
        media_info.font_data(film, 3)  # the cover picture is no font
    with pytest.raises(LookupError):
        media_info.font_data(os.path.join(here, "missing.mkv"), 0)


def test_a_film_lists_no_more_fonts_than_the_limit(here, monkeypatch):
    monkeypatch.setattr(media_info, "MAX_FONTS", 2)
    film = make_film(
        os.path.join(here, "many.mkv"),
        fonts=[(f"Face {n}.ttf", "font/ttf", FONT) for n in range(3)],
        seconds=0.5,
    )
    assert [f["name"] for f in media_info.probe(film)["fonts"]] == ["Face 0.ttf", "Face 1.ttf"]


def test_the_player_gets_each_font_and_the_ass_track_as_written(client, auth_headers, here):
    film = make_film(os.path.join(here, "Sample.Film.mkv"))
    info = client.get("/api/fs/media/info", params={"path": film}, headers=auth_headers).json()
    (font,) = info["fonts"]
    assert font["url"].startswith("/api/fs/subtitles/font?") and font["name"] == "Sample Sans.ttf"
    r = client.get(font["url"], headers=auth_headers)
    assert r.status_code == 200 and r.content == FONT
    assert r.headers["content-type"] == "font/ttf" and r.headers["cache-control"].startswith("private")

    styled = next(s for s in info["subtitle_streams"] if s["kind"] == "text")
    raw = client.get(styled["raw_url"], headers=auth_headers)
    assert raw.headers["content-type"].startswith("text/x-ssa")
    assert "Style: Sign,Sample Sans,40" in raw.text and "Dialogue: 0,0:00:00.50,0:00:02.00,Sign" in raw.text
    picture = next(s for s in info["subtitle_streams"] if s["kind"] == "image")
    assert "url" not in picture and "raw_url" not in picture  # the NAS draws it in; there is nothing to fetch

    missing = client.get("/api/fs/subtitles/font", params={"path": film, "index": 0}, headers=auth_headers)
    assert missing.status_code == 404  # stream 0 is the picture, not a font


def test_a_font_too_large_is_refused(client, auth_headers, here, monkeypatch):
    from backend.api.files import media_player

    film = make_film(os.path.join(here, "film.mkv"), seconds=0.5)
    index = media_info.probe(film)["fonts"][0]["index"]
    monkeypatch.setattr(media_player, "MAX_FONT_BYTES", 10)
    r = client.get("/api/fs/subtitles/font", params={"path": film, "index": index}, headers=auth_headers)
    assert r.status_code == 413


def test_a_font_is_refused_to_anyone_who_may_not_open_the_film(client, auth_headers, here, monkeypatch):
    from fastapi import HTTPException

    from backend.api.files import media_player

    film = make_film(os.path.join(here, "film.mkv"), seconds=0.5)
    index = media_info.probe(film)["fonts"][0]["index"]
    params = {"path": film, "index": index}
    other = _login(client, f"den_{uuid.uuid4().hex[:6]}")

    def refuse(path, principal, **_kw):
        if principal.username != "admin":
            raise HTTPException(status_code=403, detail="No access")

    monkeypatch.setattr(media_player, "check_user_path_access", refuse)
    assert client.get("/api/fs/subtitles/font", params=params, headers=other).status_code == 403
    assert TestClient(client.app).get("/api/fs/subtitles/font", params=params).status_code in (401, 403)
    assert client.get("/api/fs/subtitles/font", params=params, headers=auth_headers).content == FONT


# --- picture subtitles ------------------------------------------------------------------------------


def _frame_at(path, second: float):
    with av.open(path) as src:
        for frame in src.decode(src.streams.video[0]):
            if frame.time is not None and frame.time >= second:
                return frame.to_image().convert("RGB")
    raise AssertionError("no frame at that time")


def test_a_blu_ray_picture_track_is_drawn_into_the_converted_picture(here):
    film = make_film(os.path.join(here, "film.mkv"))
    track = next(s["index"] for s in media_info.probe(film)["subtitle_streams"] if s["kind"] == "image")
    out = video_compat.convert_file(film, video_pipeline.options("full", burn=track))
    shown = _frame_at(out, 1.0)
    red, green, blue = shown.getpixel((60, 50))  # inside the block
    assert red > 180 and green < 90 and blue < 90
    assert shown.getpixel((10, 10))[2] > 120  # the picture around it is untouched (blue)
    cleared = _frame_at(out, 2.0).getpixel((60, 50))
    assert cleared[2] > 120 and cleared[0] < 90  # the empty display set took it off again


def spu(x: int, y: int, w: int, h: int, stop_ticks: int) -> bytes:
    """One DVD subtitle (SPU): a w×h block in pixel value 3, which picks colour 15 of the track's
    palette, fully opaque; it says to go off after stop_ticks × 1024/90000 s."""
    line = bytes([0x00, 0x03])  # nibbles 0 0 0 3: fill the rest of the line with value 3
    top = line * ((h + 1) // 2)
    bottom = line * (h // 2)
    x2, y2 = x + w - 1, y + h - 1
    area = bytes([x >> 4, (x & 15) << 4 | x2 >> 8, x2 & 255, y >> 4, (y & 15) << 4 | y2 >> 8, y2 & 255])
    first = 4 + len(top) + len(bottom)
    second = first + 4 + 3 + 3 + 7 + 5 + 1 + 1
    show = (
        (0).to_bytes(2, "big")
        + second.to_bytes(2, "big")
        + bytes([0x03, 0xF0, 0x00, 0x04, 0xF0, 0x00, 0x05])
        + area
        + bytes([0x06])
        + (4).to_bytes(2, "big")
        + (4 + len(top)).to_bytes(2, "big")
        + bytes([0x01, 0xFF])
    )
    hide = stop_ticks.to_bytes(2, "big") + second.to_bytes(2, "big") + bytes([0x02, 0xFF])
    body = top + bottom + show + hide
    return (len(body) + 4).to_bytes(2, "big") + first.to_bytes(2, "big") + body


def make_dvd_film(path, seconds=3.0):
    """An MKV with a DVD (VobSub) track: a white block from 0.5 s, off again after about a second."""
    with av.open(str(path), "w", format="matroska") as out:
        v = out.add_stream("libx264", rate=10)
        codec = v.cctx
        codec.width, codec.height, codec.pix_fmt = 160, 120, "yuv420p"
        dvd = out.add_mux_stream("dvd_subtitle")
        for i in range(int(seconds * 10)):
            f = av.VideoFrame.from_image(Image.new("RGB", (160, 120), (20, 80, 160)))
            f.pts = i
            for p in v.encode(f):
                out.mux(p)
            if i == 5:
                pkt = av.Packet(spu(40, 40, 40, 20, stop_ticks=88))
                pkt.stream, pkt.time_base = dvd, Fraction(1, 1000)
                pkt.pts = pkt.dts = 500
                out.mux(pkt)
        for p in v.encode():
            out.mux(p)
    return str(path)


def test_a_dvd_picture_track_is_drawn_in_and_goes_off_when_it_says(here):
    film = make_dvd_film(os.path.join(here, "dvd.mkv"))
    (track,) = media_info.probe(film)["subtitle_streams"]
    assert track["kind"] == "image"
    out = video_compat.convert_file(film, video_pipeline.options("full", burn=track["index"]))
    assert min(_frame_at(out, 1.0).getpixel((60, 50))) > 200  # white: colour 15 of the grey steps
    assert _frame_at(out, 2.0).getpixel((60, 50))[2] > 120  # off after about a second (blue again)


def test_picture_colours_and_sizes_read_from_the_track():
    from backend.services import picture_palette

    pal = picture_palette.vobsub_palette(b"size: 720x480\npalette: " + b", ".join([b"ff0000"] * 16) + b"\n")
    assert pal[0] == (255, 0, 0) and len(pal) == 16
    assert picture_palette.vobsub_palette(b"palette: 00ff00")[15] == (255, 255, 255)  # too short: grey steps
    colours, stop = picture_palette.spu_info(spu(0, 0, 4, 2, stop_ticks=176), pal)
    assert colours[3] == (255, 0, 0, 255) and colours[0][3] == 0 and stop == pytest.approx(2.0, abs=0.01)
    assert picture_palette.spu_info(b"\x00", pal) == (None, None)

    palettes = picture_palette.PgsPalettes()
    palettes.packet(pgs_show(0, 0, 4, 2, size=(1920, 1080)))
    assert palettes.size == (1920, 1080)
    red = palettes.colours()[1]
    assert red[0] > 200 and red[1] < 60 and red[3] == 255 and palettes.colours()[2] == (0, 0, 0, 0)
    sd = picture_palette.PgsPalettes()
    sd.packet(pgs_show(0, 0, 4, 2, size=(720, 576)))  # standard definition: BT.601
    assert sd.colours()[1] != red

    class Stream:
        codec_context = type("C", (), {"name": "dvd_subtitle", "extradata": b"size: 720x576\n"})()

    assert video_pipeline.picture_canvas(Stream()) == (720, 576)


def test_a_full_hd_canvas_over_a_cropped_film_keeps_its_shape():
    class Rect:
        x, y, width, height = 0, 0, 16, 9
        planes = [bytes([1] * 16 * 9)]

    class Stream:
        codec_context = type("C", (), {"name": "hdmv_pgs_subtitle", "width": 16, "height": 9})()

    burner = video_pipeline.Burner(Stream(), 16, 6, 0.0)  # the film was cropped: 16×6
    burner.colours = [(0, 0, 0, 0), (255, 0, 0, 255)] + [(0, 0, 0, 0)] * 254
    layer = burner._layer([Rect()])
    assert layer.size == (16, 6)
    assert layer.getpixel((8, 3))[3] == 255 and layer.getpixel((1, 3))[3] == 0  # shrunk to fit, centred
