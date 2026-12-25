"""Video player rebuild: conversion choices (audio track, 5.1, quality, HDR to SDR), a seek that
replaces the viewer's own stream instead of failing busy, the real start of a copied stream,
/fs/stream ranges, HLS segments, seek previews and the thumbnail frame."""

import io
import os
import re
import shutil
import threading
import time
import uuid
from fractions import Fraction

import av
import pytest
from PIL import Image

from backend.services import hls, media_info, thumbs, trickplay, video_compat, video_pipeline
from tests.media_samples import make_mkv


@pytest.fixture()
def here(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setitem(video_compat._encoder_choice, "codec", "libx264")
    folder = os.path.join(os.environ["POOL_PATH"], f"vpc-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _streams(path_or_bytes):
    src = av.open(io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, bytes) else path_or_bytes)
    try:
        return [(s.type, s.codec_context.name, getattr(s.codec_context, "channels", None)) for s in src.streams]
    finally:
        src.close()


def test_the_chosen_audio_track_in_5_1(here):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=2)
    out = video_compat.convert_file(clip, video_pipeline.options("full", audio=2, channels=6))
    info = media_info.probe(out)
    assert info["audio"]["codec"] == "aac" and info["audio"]["channels"] == 6
    stereo = video_compat.convert_file(clip, video_pipeline.options("copy", audio=1))
    assert media_info.probe(stereo)["audio"]["channels"] == 2 and stereo != out
    with pytest.raises(LookupError):
        video_compat.convert_file(clip, video_pipeline.options("full", audio=7))


def test_options_and_quality_sizes():
    assert video_pipeline.options().key() == "full"  # kept copies made before keep their names
    assert video_pipeline.options("copy", burn=4).burn is None  # burning in needs a full conversion
    assert video_pipeline.scaled(3840, 2160, "1080") == (1920, 1080)
    assert video_pipeline.scaled(3840, 2160, "phone") == (854, 480)
    assert video_pipeline.scaled(3840, 2160, "original") == (3840, 2160)
    with pytest.raises(ValueError):
        video_pipeline.options(quality="8k")


def test_only_picture_subtitles_are_burned_in(here):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=1)
    with pytest.raises(LookupError):
        video_compat.convert_file(clip, video_pipeline.options("full", burn=3))  # track 3 is text


def test_a_picture_subtitle_is_drawn_into_the_frame():
    class Rect:
        x, y, width, height = 2, 2, 4, 2

        planes = [bytes([1] * 8), bytes([0, 0, 0, 0]) + bytes([0, 0, 255, 255]) + bytes(1016)]

    img = video_pipeline.bitmap_rgba(Rect())
    assert img.getpixel((0, 0)) == (255, 0, 0, 255)  # palette entry 1 is opaque red (B, G, R, A in memory)

    class Stream:
        codec_context = type("C", (), {"width": 8, "height": 8})()

        def decode(self, packet):
            return [Rect()]

    burner = video_pipeline.Burner(Stream(), 8, 8, 0.0)
    burner.packet(type("P", (), {"pts": 10, "time_base": Fraction(1, 10), "duration": 10})())
    frame = av.VideoFrame.from_image(Image.new("RGB", (8, 8), (0, 0, 0))).reformat(format="yuv420p")
    drawn = burner.draw(frame, 1.5, "yuv420p").to_image()
    assert drawn.getpixel((3, 2))[0] > 150  # red where the subtitle is
    assert burner.draw(frame, 2.5, "yuv420p") is frame  # over: the frame passes untouched


def test_hdr_is_tone_mapped_to_sdr(here):
    clip = make_mkv(os.path.join(here, "hdr.mkv"), seconds=1, hdr=True, chapters=False)
    out = video_compat.convert_file(clip, video_pipeline.options("full"))
    with av.open(out) as src:
        s = src.streams.video[0]
        assert s.codec_context.pix_fmt == "yuv420p" and sum(1 for _ in src.decode(s)) == 10
    lut = video_pipeline.lut_file("pq")
    with open(lut) as f:
        assert f.readline().strip() == "LUT_3D_SIZE 33"
    # the curve: black stays black, brighter in is brighter out, the peak stays under white
    tone = [video_pipeline._tone((v, v, v), "pq")[0] for v in (0.0, 0.3, 0.5, 0.75, 1.0)]
    assert tone[0] == 0 and tone == sorted(tone) and tone[-1] <= 1.0


def _waiting_convert(path, start, sink, mode, fragmented=True, on_origin=None):
    """A conversion that keeps its slot until its viewer leaves."""
    if on_origin:
        on_origin(start)
    while not sink.stop.is_set():
        try:
            sink.write(b"x")
        except BrokenPipeError:
            return
        time.sleep(0.01)


def test_a_seek_replaces_the_viewers_own_stream_instead_of_failing_busy(here, monkeypatch):
    monkeypatch.setattr(video_compat, "_convert", _waiting_convert)
    monkeypatch.setattr(video_compat, "SLOT_WAIT_S", 0.3)
    clip = os.path.join(here, "a.mkv")
    first = video_compat.open_stream(clip, 0, viewer="ann|x")
    other = video_compat.open_stream(clip, 0, viewer="bob|x")  # both slots taken now
    try:
        seek = video_compat.open_stream(clip, 30, viewer="ann|x")  # Ann seeks: her old stream makes way
        assert first.done.wait(2) and seek.wait_start(2) == 30
        again = video_compat.open_stream(clip, 60, viewer="ann|x")
        assert seek.done.wait(2)
        with pytest.raises(video_compat.Busy):
            video_compat.open_stream(clip, 0, viewer="cy|x")  # a third viewer: really busy
    finally:
        for live in (first, other, seek, again):
            live.halt()
        for live in (first, other, seek, again):
            live.done.wait(2)


def test_copy_mode_says_where_it_really_starts(client, auth_headers, here):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=3)  # one keyframe, at 0
    r = client.get("/api/fs/stream/compat", params={"path": clip, "mode": "copy", "start": 1.5}, headers=auth_headers)
    assert r.status_code == 200 and r.headers["x-kiboto-start"] == "0.000"
    r = client.get("/api/fs/stream/compat", params={"path": clip, "mode": "full", "start": 1.5}, headers=auth_headers)
    assert r.headers["x-kiboto-start"] == "1.500"
    r = client.get("/api/fs/stream/compat", params={"path": clip, "audio": 2, "channels": 6}, headers=auth_headers)
    assert ("audio", "aac", 6) in _streams(r.content)


def _keyframe_every_second(path, seconds=4, fps=10):
    with av.open(path, "w", format="matroska") as out:
        v = out.add_stream("libx264", rate=fps)
        codec = v.cctx
        codec.width, codec.height, codec.pix_fmt = 160, 120, "yuv420p"
        codec.options = {"g": str(fps), "keyint_min": str(fps), "sc_threshold": "0", "bf": "0"}
        for i in range(seconds * fps):
            f = av.VideoFrame.from_image(Image.new("RGB", (160, 120), ((i * 9) % 255, 80, 160)))
            f.pts, f.time_base = i, Fraction(1, fps)
            for p in v.encode(f):
                out.mux(p)
        for p in v.encode():
            out.mux(p)
    return path


def test_the_start_probe_finds_the_streams_start_without_converting(client, auth_headers, here, monkeypatch):
    clip = _keyframe_every_second(os.path.join(here, "keys.mkv"))
    ask = {"path": clip, "mode": "copy", "start": 2.5}
    streamed = client.get("/api/fs/stream/compat", params=ask, headers=auth_headers).headers["x-kiboto-start"]
    assert float(streamed) == pytest.approx(2.0)
    monkeypatch.setattr(video_compat, "open_stream", lambda *a, **k: pytest.fail("the probe must not convert"))
    r = client.get("/api/fs/stream/compat/start", params=ask, headers=auth_headers)
    assert r.status_code == 200 and r.json()["start"] == float(streamed)
    r = client.get("/api/fs/stream/compat/start", params={**ask, "mode": "full"}, headers=auth_headers)
    assert r.json() == {"start": 2.5}  # a converted picture starts where asked
    assert client.get("/api/fs/stream/compat/start", params={**ask, "start": 0}, headers=auth_headers).json() == {
        "start": 0.0
    }
    r = client.get("/api/fs/stream/compat/start", params={**ask, "mode": "nope"}, headers=auth_headers)
    assert r.status_code == 400


def test_busy_answers_503_with_retry_after(client, auth_headers, here, monkeypatch):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=1)

    def busy(*a, **k):
        raise video_compat.Busy("busy")

    monkeypatch.setattr(video_compat, "open_stream", busy)
    r = client.get("/api/fs/stream/compat", params={"path": clip}, headers=auth_headers)
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
    assert r.json()["text"]["msg_key"] == "srv.media_busy"


# --- /fs/stream ---------------------------------------------------------------------------------


def test_stream_ranges_etag_and_if_range(client, auth_headers, here):
    path = os.path.join(here, "clip.m4v")
    with open(path, "wb") as f:
        f.write(bytes(range(256)) * 4)
    r = client.get("/api/fs/stream", params={"path": path}, headers={**auth_headers, "Range": "bytes=-10"})
    assert r.status_code == 206 and r.content == (bytes(range(256)) * 4)[-10:]
    assert r.headers["content-range"] == "bytes 1014-1023/1024" and r.headers["content-type"] == "video/mp4"
    etag = r.headers["etag"]
    r = client.get(
        "/api/fs/stream", params={"path": path}, headers={**auth_headers, "Range": "bytes=10-19", "If-Range": etag}
    )
    assert r.status_code == 206 and len(r.content) == 10
    r = client.get(
        "/api/fs/stream", params={"path": path}, headers={**auth_headers, "Range": "bytes=10-19", "If-Range": '"old"'}
    )
    assert r.status_code == 200 and len(r.content) == 1024  # changed since: the whole new file
    assert (
        client.get("/api/fs/stream", params={"path": path}, headers={**auth_headers, "If-None-Match": etag}).status_code
        == 304
    )
    r = client.get("/api/fs/stream", params={"path": path}, headers={**auth_headers, "Range": "bytes=2000-"})
    assert r.status_code == 416 and r.headers["content-range"] == "bytes */1024"


def test_new_video_types_are_media_and_typescript_stays_text(client, auth_headers, here):
    ts_video = os.path.join(here, "rec.ts")
    with open(ts_video, "wb") as f:
        f.write((b"\x47" + bytes(187)) * 3)
    ts_code = os.path.join(here, "app.ts")
    with open(ts_code, "w") as f:
        f.write("export const x = 1;\n")
    for name in ("a.m2ts", "b.wmv", "c.mpg", "d.3gp", "e.ogv", "f.mts", "g.mpeg"):
        open(os.path.join(here, name), "wb").close()
        r = client.get("/api/fs/preview", params={"path": os.path.join(here, name)}, headers=auth_headers)
        assert r.json()["type"] == "media", name
    assert client.get("/api/fs/preview", params={"path": ts_video}, headers=auth_headers).json()["type"] == "media"
    assert client.get("/api/fs/preview", params={"path": ts_code}, headers=auth_headers).json()["type"] == "text"
    assert thumbs.kind(ts_video) == "video" and thumbs.kind(ts_code) is None


def test_preview_workers_limit_frame_decode_and_conversion(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    calls = []

    class Frame:
        time = 0.0

        def to_image(self, **kwargs):
            calls.append(kwargs)
            return Image.new("RGB", (160, 120))

    stream = SimpleNamespace(codec_context=SimpleNamespace(thread_count=0))
    container = SimpleNamespace(
        duration=None,
        start_time=None,
        streams=SimpleNamespace(video=[stream]),
        decode=lambda s: iter([Frame()]),
        seek=lambda *a, **k: None,
    )
    monkeypatch.setattr(av, "open", lambda path: nullcontext(container))
    assert thumbs._video_frame("preview.mp4").size == (160, 120)
    assert stream.codec_context.thread_count == 1
    stream.codec_context.thread_count = 0
    assert len(trickplay._tiles("preview.mp4", 1, 1)) == 1
    assert stream.codec_context.thread_count == 1
    assert calls == [{"threads": 1}, {"threads": 1}]


def test_the_thumbnail_is_a_tenth_of_the_way_in(here):
    path = os.path.join(here, "long.mp4")
    with av.open(path, "w") as out:
        v = out.add_stream("libx264", rate=10)
        codec = v.cctx
        codec.width, codec.height, codec.pix_fmt = 64, 48, "yuv420p"
        for i in range(300):  # 30 s; the colour says which second it is
            f = av.VideoFrame.from_image(Image.new("RGB", (64, 48), (min(255, (i // 10) * 8), 0, 0)))
            f.pts = i
            for p in v.encode(f):
                out.mux(p)
        for p in v.encode():
            out.mux(p)
    img = thumbs._video_frame(path)
    assert 18 <= img.getpixel((32, 24))[0] <= 30  # about 3 s (red 24), not the old 1 s (red 8)


# --- HLS ----------------------------------------------------------------------------------------


def test_hls_session_playlist_and_segments(client, auth_headers, here):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=14)
    r = client.post("/api/fs/hls", json={"path": clip, "audio": 1}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["segments"] == 3 and body["segment_seconds"] == 6.0
    pl = client.get(body["playlist_url"], headers=auth_headers)
    assert pl.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    # a keyed session's pieces come signed (ADR 0025): Safari fetches them without the page key header
    assert re.search(r"\n0\.ts\?kv=\d+\.[0-9a-f]{32}\n", pl.text)
    text = re.sub(r"\?kv=[\d.a-f]+", "", pl.text)
    assert (
        "#EXTINF:6.000,\n0.ts" in text
        and "#EXTINF:2.0" in text
        and "\n2.ts\n" in text
        and text.endswith("#EXT-X-ENDLIST\n")
    )
    base = body["playlist_url"].rsplit("/", 1)[0]
    for n, first in ((2, 12.0), (0, 0.0), (1, 6.0)):
        seg = client.get(f"{base}/{n}.ts", headers=auth_headers)
        assert seg.status_code == 200 and seg.headers["content-type"] == "video/mp2t"
        with av.open(io.BytesIO(seg.content)) as src:
            times = [f.time for f in src.decode(video=0)]
        assert abs(times[0] - first) < 0.01, (n, times[0])  # each segment starts on its own second
        with av.open(io.BytesIO(seg.content)) as src:
            assert any(True for _ in src.decode(audio=0))
    assert client.get(f"{base}/9.ts", headers=auth_headers).status_code == 404
    assert client.delete(f"/api/fs/hls/{body['session']}", headers=auth_headers).status_code == 200
    assert client.get(body["playlist_url"], headers=auth_headers).status_code == 404


def test_hls_sessions_belong_to_their_person_and_expire(here):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=2)
    s = hls.create(clip, "ann", video_pipeline.options())
    with pytest.raises(LookupError):
        hls.get(s.id, "bob")
    a2 = hls.create(clip, "ann", video_pipeline.options())
    hls.create(clip, "ann", video_pipeline.options())  # a third: Ann's oldest makes way
    with pytest.raises(LookupError):
        hls.get(s.id, "ann")
    assert hls.sweep(time.monotonic() + hls.IDLE_S + 1) >= 2
    with pytest.raises(LookupError):
        hls.get(a2.id, "ann")


# --- seek previews ------------------------------------------------------------------------------


def test_seek_previews_are_made_in_the_background_and_indexed(client, auth_headers, here, monkeypatch):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=6)
    monkeypatch.setattr(trickplay, "MIN_STEP_S", 1.0)
    monkeypatch.setattr(trickplay, "_asleep", lambda p: False)
    r = client.get("/api/fs/trickplay", params={"path": clip}, headers=auth_headers)
    assert r.status_code == 404  # being made
    deadline = time.time() + 20
    while trickplay.manifest(clip) is None and time.time() < deadline:
        time.sleep(0.05)
    r = client.get("/api/fs/trickplay", params={"path": clip}, headers=auth_headers)
    assert r.status_code == 200
    vtt = client.get(r.json()["vtt_url"], headers=auth_headers).text
    assert vtt.startswith("WEBVTT") and "#xywh=0,0,240,180" in vtt and "00:00:01.000 --> 00:00:02.000" in vtt
    sheet_url = [ln for ln in vtt.splitlines() if "#xywh=" in ln][0].split("#")[0]
    sheet = client.get(sheet_url, headers=auth_headers)
    assert sheet.status_code == 200 and sheet.headers["content-type"] == "image/webp"
    assert sheet.content[:4] == b"RIFF" and sheet.content[8:12] == b"WEBP"


def test_trickplay_legacy_jpeg_and_encoder_fallback(client, auth_headers, here, monkeypatch):
    clip = make_mkv(os.path.join(here, "legacy.mkv"), seconds=4)
    monkeypatch.setattr(trickplay, "MIN_STEP_S", 1.0)
    monkeypatch.setattr(trickplay, "_asleep", lambda p: False)
    # Encoder unavailable -> falls back cleanly to JPEG and serves image/jpeg
    monkeypatch.setattr(trickplay, "_webp_supported", lambda: False)
    assert trickplay.make(clip, asleep=lambda p: False) is True
    sheet_path = trickplay.sheet_file(clip, 0)
    assert sheet_path is not None and sheet_path.endswith(".jpg")
    r = client.get("/api/fs/trickplay/sheet", params={"path": clip, "n": 0}, headers=auth_headers)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.content[:3] == b"\xff\xd8\xff"
    # Even when WebP support is re-enabled, an existing legacy .jpg sheet on disk still serves cleanly
    monkeypatch.setattr(trickplay, "_webp_supported", lambda: True)
    r2 = client.get("/api/fs/trickplay/sheet", params={"path": clip, "n": 0}, headers=auth_headers)
    assert r2.status_code == 200 and r2.headers["content-type"] == "image/jpeg"


def test_seek_previews_wait_while_the_disk_sleeps(here):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=2)
    assert trickplay.make(clip, asleep=lambda p: True) is False and trickplay.manifest(clip) is None


def test_a_stopped_live_stream_frees_its_slot(here):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=2)
    lives = [video_compat.open_stream(clip, 0, viewer=f"v{i}") for i in range(video_compat.MAX_LIVE)]
    for live in lives:
        b"".join(live.chunks())
        assert live.done.wait(10)
    ok = threading.Event()
    nxt = video_compat.open_stream(clip, 0, viewer="next")
    ok.set()
    b"".join(nxt.chunks())
    assert ok.is_set()


def test_trickplay_unlinks_partial_webp_on_save_failure(client, auth_headers, here, monkeypatch):
    from PIL import Image

    clip = make_mkv(os.path.join(here, "partial_webp.mkv"), seconds=4)
    monkeypatch.setattr(trickplay, "MIN_STEP_S", 1.0)
    monkeypatch.setattr(trickplay, "_asleep", lambda p: False)
    monkeypatch.setattr(trickplay, "_webp_supported", lambda: True)

    orig_save = Image.Image.save

    def failing_webp_save(self, fp, format=None, **kwargs):
        if format == "WEBP":
            with open(fp, "wb") as f:
                f.write(b"")  # simulate truncated 0-byte .webp left on disk before error
            raise OSError("simulated webp encoder failure")
        return orig_save(self, fp, format=format, **kwargs)

    monkeypatch.setattr(Image.Image, "save", failing_webp_save)
    assert trickplay.make(clip, asleep=lambda p: False) is True
    sheet_path = trickplay.sheet_file(clip, 0)
    assert sheet_path is not None and sheet_path.endswith(".jpg")
    # Partial 0-byte .webp must have been unlinked so sheet_file() never serves it
    webp_path = sheet_path[:-4] + ".webp"
    assert not os.path.exists(webp_path)
    r = client.get("/api/fs/trickplay/sheet", params={"path": clip, "n": 0}, headers=auth_headers)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.content[:3] == b"\xff\xd8\xff"
