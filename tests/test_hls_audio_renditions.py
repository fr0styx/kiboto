"""All audio tracks in one stream (the person's Videos setting, off unless turned on): a film with two
or more audio tracks gets a master playlist with each track as its own HLS audio rendition, the
picture's segments carry no sound and each track's segments are made only when asked for. With the
setting off, or one audio track, the session is the one it always was."""

import io
import json
import os
import re
import shutil
import subprocess
import uuid

import av
import pytest

from backend.services import hls, media_info, video_compat, video_pipeline
from tests.media_samples import make_mkv

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "hls_audio_streams.json")
with open(FIXTURES, encoding="utf-8") as _f:
    STREAMS = json.load(_f)


@pytest.fixture()
def data(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(hls, "_sessions", {})
    monkeypatch.setattr(hls, "_start_sweeper", lambda: None)
    return tmp_path


def _probed(monkeypatch, streams):
    info = {"duration": 20.0, "video": {"codec": "h264"}, "audio_streams": streams}
    monkeypatch.setattr(media_info, "probe", lambda _path: info)
    monkeypatch.setattr(hls, "offered", lambda _path: True)


def _media_lines(text):
    return [line for line in text.split("\n") if line.startswith("#EXT-X-MEDIA:")]


def test_one_audio_track_keeps_the_plain_playlist(data, monkeypatch):
    _probed(monkeypatch, STREAMS["one"])
    s = hls.create("/x/film.mkv", "ann", video_pipeline.options(), all_audio=True)
    assert s.tracks == [] and s.audio == {} and s.public()["audio_tracks"] == []
    assert "#EXT-X-MEDIA:" not in hls.playlist(s) and "\n0.ts\n" in hls.playlist(s)
    with pytest.raises(LookupError):
        hls.audio_playlist(s, 1)


def test_two_tracks_make_a_master_playlist_with_the_file_default_first_chosen(data, monkeypatch):
    _probed(monkeypatch, STREAMS["two"])
    s = hls.create("/x/film.mkv", "ann", video_pipeline.options(), all_audio=True)
    assert s.public()["audio_tracks"] == [1, 2]
    text = hls.master(s)
    eng, ger = _media_lines(text)
    assert eng == (
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="eng · Stereo",LANGUAGE="eng",DEFAULT=NO,'
        'AUTOSELECT=NO,CHANNELS="2",URI="a1.m3u8"'
    )
    assert 'NAME="ger",LANGUAGE="ger",DEFAULT=YES,AUTOSELECT=YES,CHANNELS="2",URI="a2.m3u8"' in ger
    assert re.search(r'#EXT-X-STREAM-INF:BANDWIDTH=\d+,AUDIO="audio"\nvideo\.m3u8\n$', text)
    # the track the person's language picked starts instead, and 5.1 is kept when asked for
    s2 = hls.create("/x/film.mkv", "ann", video_pipeline.options(audio=1, channels=6), all_audio=True)
    eng, ger = _media_lines(hls.master(s2))
    assert "DEFAULT=YES" in eng and "DEFAULT=NO" in ger and 'CHANNELS="6"' in ger
    assert hls.audio_playlist(s2, 2).count("\na2-") == s2.count and "#EXTINF:2.000,\na2-3.ts" in hls.audio_playlist(
        s2, 2
    )


def test_three_tracks_get_unique_names_and_no_unknown_language(data, monkeypatch):
    _probed(monkeypatch, STREAMS["three"])
    s = hls.create("/x/film.mkv", "ann", video_pipeline.options(), all_audio=True)
    lines = _media_lines(hls.master(s))
    assert [re.search(r'NAME="([^"]*)"', x).group(1) for x in lines] == [  # type: ignore[union-attr]
        "eng",
        "eng (2)",
        "Director's cut commentary",  # no quotes inside a quoted value
    ]
    assert "LANGUAGE" not in lines[2]  # "und" says nothing
    assert [("DEFAULT=YES" in x) for x in lines] == [True, False, False]


def test_the_setting_off_keeps_the_sound_in_the_segments(data, monkeypatch):
    _probed(monkeypatch, STREAMS["three"])
    s = hls.create("/x/film.mkv", "ann", video_pipeline.options())
    assert s.tracks == [] and s.public()["audio_tracks"] == []


def test_more_tracks_than_the_cap_keep_the_chosen_and_default_and_leave_out_codec_copies():
    many = [
        {"index": i, "language": "eng" if i < 6 else f"l{i}", "title": None, "default": i == 9} for i in range(1, 13)
    ]
    kept = hls.renditions(many, wanted=12)
    indices = [t["index"] for t in kept]
    assert len(kept) == hls.MAX_RENDITIONS and indices == sorted(indices)
    assert 12 in indices and 9 in indices  # asked for, and the file's default
    assert sum(1 for t in kept if t["language"] == "eng") == 1  # one English, not its other codecs
    assert hls.renditions(STREAMS["three"], None) == STREAMS["three"]  # under the cap: every track
    assert hls.default_rendition([], None) is None


# --- the API ------------------------------------------------------------------------------------


def _signed(line):
    return re.fullmatch(r"[\w.-]+\?kv=\d+\.[0-9a-f]{32}", line)


def test_the_api_serves_the_master_and_each_tracks_playlist_signed(client, auth_headers, data, monkeypatch):
    folder = os.path.join(os.environ["POOL_PATH"], f"har-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    asked = []
    monkeypatch.setattr(hls, "segment", lambda s, n, wait=None: asked.append((s.id, n)) or _ts(s, n))
    try:
        clip = make_mkv(os.path.join(folder, "film.mkv"), seconds=2)
        r = client.post("/api/fs/hls", json={"path": clip, "all_audio": True}, headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["audio_tracks"] == [1, 2]
        base = body["playlist_url"].rsplit("/", 1)[0]
        text = client.get(body["playlist_url"], headers=auth_headers).text
        uris = re.findall(r'URI="([^"]+)"', text)
        assert len(uris) == 2 and all(_signed(u) for u in uris)
        assert _signed(text.rstrip("\n").split("\n")[-1])  # video.m3u8, signed
        video = client.get(f"{base}/video.m3u8", headers=auth_headers)
        assert video.headers["content-type"].startswith("application/vnd.apple.mpegurl")
        assert _signed(next(x for x in video.text.split("\n") if x.startswith("0.ts")))
        sound = client.get(f"{base}/a2.m3u8", headers=auth_headers).text
        assert _signed(next(x for x in sound.split("\n") if x.startswith("a2-0.ts")))
        assert client.get(f"{base}/a7.m3u8", headers=auth_headers).status_code == 404
        assert client.get(f"{base}/a2-0.ts", headers=auth_headers).status_code == 200
        assert client.get(f"{base}/0.ts", headers=auth_headers).status_code == 200
        assert asked == [(f"{body['session']}-a2", 0), (body["session"], 0)]
        assert client.get(f"{base}/a7-0.ts", headers=auth_headers).status_code == 404

        plain = client.post("/api/fs/hls", json={"path": clip}, headers=auth_headers).json()
        assert plain["audio_tracks"] == []
        pbase = plain["playlist_url"].rsplit("/", 1)[0]
        assert "#EXT-X-MEDIA:" not in client.get(plain["playlist_url"], headers=auth_headers).text
        assert client.get(f"{pbase}/video.m3u8", headers=auth_headers).status_code == 404
        assert client.get(f"{pbase}/a1-0.ts", headers=auth_headers).status_code == 404
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _ts(s, n):
    os.makedirs(s.dir, exist_ok=True)
    f = s.seg_file(n)
    with open(f, "wb") as out:
        out.write(b"\x47" + bytes(187))
    return f


# --- real segments ------------------------------------------------------------------------------


@pytest.fixture()
def real(data, monkeypatch):
    monkeypatch.setitem(video_compat._encoder_choice, "codec", "libx264")
    monkeypatch.setitem(video_pipeline._hw_state, "decode", "")
    folder = os.path.join(os.environ["POOL_PATH"], f"har-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _streams(path):
    with av.open(path) as src:
        return [
            (s.type, s.codec_context.name, s.codec_context.layout.nb_channels if s.type == "audio" else 0)
            for s in src.streams
        ]


def _first_audio_time(path):
    with av.open(path) as src:
        return next(f.time for f in src.decode(audio=0))


def _check_split_session(clip, audio, copied, converted, copied_channels=2):
    """The picture's segments carry no sound; the copied and the converted track each start on
    their segment's own second."""
    s = hls.create(clip, "ann", video_pipeline.options(audio=audio), all_audio=True)
    try:
        assert [t["index"] for t in s.tracks] == [copied, converted]
        v1 = hls.segment(s, 1)
        assert [x[0] for x in _streams(v1)] == ["video"]
        with av.open(v1) as src:
            assert abs(next(f.time for f in src.decode(video=0)) - 6.0) < 0.01
        a = hls.segment(s.rendition(copied), 1)
        assert _streams(a) == [("audio", "aac", copied_channels)]  # copied as it is
        assert abs(_first_audio_time(a) - 6.0) < 0.1
        b = hls.segment(s.rendition(converted), 0)
        assert _streams(b) == [("audio", "aac", 2)]
        assert _first_audio_time(b) < 0.1
        last = hls.segment(s.rendition(converted), s.count - 1)  # the track's end, then its last segment
        assert os.path.getsize(last) > 0
        assert not os.path.exists(s.rendition(copied).seg_file(0))  # nobody asked for it: never made
    finally:
        hls.close(s.id, "ann")


def test_real_segments_split_picture_and_each_track(real):
    clip = make_mkv(os.path.join(real, "film.mkv"), seconds=14)  # 1: AAC stereo, 2: AC-3 5.1 (default)
    assert hls.copies_as_is(_stream(clip, 1), video_pipeline.options())
    assert not hls.copies_as_is(_stream(clip, 1), video_pipeline.options(night=True))
    assert not hls.copies_as_is(_stream(clip, 2), video_pipeline.options(channels=6))
    _check_split_session(clip, None, 1, 2)


def _stream(clip, index):
    src = av.open(clip)
    return next(s for s in src.streams.audio if s.index == index)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs the ffmpeg program (the image has none)")
def test_a_file_made_by_ffmpeg_with_two_tracks(real):
    clip = os.path.join(real, "two.mkv")
    lavfi = ["-f", "lavfi", "-i"]
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            *lavfi, "testsrc=size=160x120:rate=10:duration=13",
            *lavfi, "sine=frequency=440:sample_rate=48000:duration=13",
            *lavfi, "sine=frequency=880:sample_rate=44100:duration=13",
            "-map", "0", "-map", "1", "-map", "2",
            "-c:v", "libx264", "-g", "10", "-c:a:0", "aac", "-c:a:1", "mp2",
            "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fre",
            clip,
        ],
        check=True,
        timeout=120,
    )  # fmt: skip
    _check_split_session(clip, 2, 1, 2, copied_channels=1)  # a mono AAC track stays mono
