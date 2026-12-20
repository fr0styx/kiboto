"""Night mode (P3-6): conversions add one cheap filter chain (a 5.1 track mixed down with its centre
lifted, a compressor and a limiter); the live stream, HLS and the person's settings carry the choice."""

import io
import os
import shutil
import uuid
from fractions import Fraction

import av
import pytest

from backend.services import hls, video_compat, video_pipeline
from tests.media_samples import make_mkv


@pytest.fixture()
def here(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setitem(video_compat._encoder_choice, "codec", "libx264")
    monkeypatch.setitem(video_pipeline._hw_state, "decode", "")
    folder = os.path.join(os.environ["POOL_PATH"], f"night-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def test_the_filter_chain_for_stereo_and_for_5_1():
    comp = "acompressor=threshold=0.0625:ratio=4:attack=10:release=250:makeup=2,alimiter=limit=0.95:level=false"
    assert video_pipeline.night_graph(2, "stereo") == comp
    assert video_pipeline.night_graph(1, "stereo") == comp
    # 5.1 mixed down: the centre (dialogue) lifted, the LFE (c3) left out
    assert video_pipeline.night_graph(6, "stereo") == (
        "pan=stereo|c0=0.5*c0+0.707*c2+0.5*c4|c1=0.5*c1+0.707*c2+0.5*c5," + comp
    )
    assert "c6" in video_pipeline.night_graph(8, "stereo") and "c3" not in video_pipeline.night_graph(8, "stereo")
    assert video_pipeline.night_graph(6, "5.1") == comp  # surround kept: compressed, not mixed down


def test_night_is_part_of_the_options_and_their_key():
    assert video_pipeline.options().night is False
    assert video_pipeline.options(night=True).night is True
    assert video_pipeline.options(night=True).key() == "full|n"
    assert video_pipeline.options("copy", channels=6, night=True).key() == "copy|c6|n"


def _audio_frames(layout: str, n: int = 6, level: float = 0.6):
    import struct

    channels = av.AudioLayout(layout).nb_channels
    for k in range(n):
        f = av.AudioFrame(format="fltp", layout=layout, samples=1024)
        for p in f.planes:
            p.update(struct.pack("<1024f", *([level if i % 2 else -level for i in range(1024)])))
        f.sample_rate, f.pts, f.time_base = 48000, k * 1024, Fraction(1, 48000)
        assert len(f.planes) == channels
        yield f


@pytest.mark.parametrize(
    ("layout", "channels", "out_layout"), [("stereo", 2, "stereo"), ("5.1", 6, "stereo"), ("5.1", 6, "5.1")]
)
def test_the_encoder_runs_the_chain(layout, channels, out_layout):
    class Ain:
        codec_context = type("C", (), {"layout": av.AudioLayout(layout)})()

    buf = io.BytesIO()
    with av.open(buf, "w", format="mp4") as out:
        enc = video_pipeline.AudioEncoder(out, Ain(), 6 if out_layout == "5.1" else 2, night=True)
        packets = [p for f in _audio_frames(layout) for p in enc.frames(f, 0.0)] + list(enc.flush())
        assert enc._graph is not None and enc.layout == out_layout
        for p in packets:
            out.mux(p)
    with av.open(io.BytesIO(buf.getvalue())) as src:
        a = src.streams.audio[0]
        assert a.codec_context.name == "aac" and a.codec_context.channels == (6 if out_layout == "5.1" else 2)
        assert sum(f.samples for f in src.decode(audio=0)) > 4000


def test_a_chain_that_cant_be_built_leaves_the_sound_as_it_was(monkeypatch):
    class Ain:
        codec_context = type("C", (), {"layout": av.AudioLayout("stereo")})()

    monkeypatch.setattr(video_pipeline, "night_filters", lambda *_a, **_kw: [("nosuchfilter", "x=1")])
    with av.open(io.BytesIO(), "w", format="mp4") as out:
        enc = video_pipeline.AudioEncoder(out, Ain(), 2, night=True)
        assert list(p for f in _audio_frames("stereo", 2) for p in enc.frames(f, 0.0)) is not None
        assert enc._graph is None and enc._graph_for is not None  # tried once, then plain resampling


def test_the_live_stream_and_hls_carry_night_mode(client, auth_headers, here, monkeypatch):
    clip = make_mkv(os.path.join(here, "film.mkv"), seconds=2)  # its default track is 5.1 AC-3
    built = []
    chain = video_pipeline.night_filters
    monkeypatch.setattr(video_pipeline, "night_filters", lambda *a, **kw: built.append(a) or chain(*a, **kw))
    r = client.get("/api/fs/stream/compat", params={"path": clip, "night": 1}, headers=auth_headers)
    assert r.status_code == 200 and built == [(6, "stereo")]
    with av.open(io.BytesIO(r.content)) as src:
        assert src.streams.audio[0].codec_context.channels == 2
        assert sum(f.samples for f in src.decode(audio=0)) > 0

    seen = []
    real = hls.create

    def create(path, owner, opts, **kw):
        seen.append(opts)
        return real(path, owner, opts, **kw)

    monkeypatch.setattr(hls, "create", create)
    r = client.post("/api/fs/hls", json={"path": clip, "night": True}, headers=auth_headers)
    assert r.status_code == 200 and seen[-1].night is True
    client.delete(f"/api/fs/hls/{r.json()['session']}", headers=auth_headers)
    r = client.post("/api/fs/hls", json={"path": clip}, headers=auth_headers)
    assert seen[-1].night is False
    client.delete(f"/api/fs/hls/{r.json()['session']}", headers=auth_headers)


def test_the_choice_is_kept_with_the_account(client, auth_headers):
    r = client.put("/api/auth/me/preferences", json={"player": {"night": True}}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["preferences"]["player"]["night"] is True
    r = client.put("/api/auth/me/preferences", json={"player": {"night": "loud"}}, headers=auth_headers)
    assert r.status_code == 422
    client.put("/api/auth/me/preferences", json={"player": {"night": False}}, headers=auth_headers)
