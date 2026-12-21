"""Films converted with their frames on the graphics chip (gpuchip-1, video_chip.py): which films take
that path, the H.264 encoder opened with its first frame while the sound waits, the graph flushed at
the end, and every way back to the processor.

There is no chip here: video_chip.KIT is a stand-in on the processor (PyAV's own decoders, the scale
filter, libx264), so conversions run for real through the same code."""

import io
import os
import shutil
import uuid

import av
import pytest

from backend import config, media_tools
from backend.services import video_chip, video_compat, video_gpu, video_pipeline
from tests.media_samples import make_mkv

STAND_IN = video_chip.Kit({"h264": "h264", "hevc": "hevc"}, False, "scale", "libx264", "yuv420p")


@pytest.fixture()
def chip(monkeypatch, tmp_path):
    """Films of both codecs on the stand-in chip, the setting's file in the test's own folder."""
    import dataclasses

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR)
    monkeypatch.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="auto"))
    monkeypatch.setattr(media_tools, "render_nodes", lambda: ["/dev/dri/renderD128"])
    monkeypatch.setattr(video_chip, "KIT", STAND_IN)
    monkeypatch.setattr(video_compat, "_encoder_choice", {"chip": ["h264", "hevc"]})
    monkeypatch.setattr(video_gpu, "ENCODER", "libx264")  # Quick Sync for the processor's frames
    return monkeypatch


@pytest.fixture()
def folder():
    path = os.path.join(os.environ["POOL_PATH"], f"gchip-{uuid.uuid4().hex[:8]}")
    os.makedirs(path)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _film(folder, name="film.mkv", **kw):
    return make_mkv(os.path.join(folder, name), seconds=kw.pop("seconds", 1), **kw)


def _played(path):
    """(codecs, frames, width, height) of a converted file."""
    with av.open(path) as done:
        v = done.streams.video[0]
        frames = sum(1 for _ in done.decode(video=0))
        return sorted(s.codec_context.name for s in done.streams), frames, v.codec_context.width, v.codec_context.height


def _spy_decoder(mp):
    made = []
    real = video_chip.decoder

    def decoder(stream):
        made.append(stream.codec_context.name)
        return real(stream)

    mp.setattr(video_chip, "decoder", decoder)
    return made


def _444(folder):
    path = os.path.join(folder, "full-colour.mp4")
    with av.open(path, "w", format="mp4") as out:
        v = out.add_stream("libx264", rate=10)
        codec = v.cctx
        codec.width, codec.height, codec.pix_fmt = 64, 48, "yuv444p"
        for i in range(10):
            f = av.VideoFrame(64, 48, "yuv444p")
            for p in f.planes:
                p.update(bytes([60 + i]) * p.buffer_size)
            f.pts = i
            for pk in v.encode(f):
                out.mux(pk)
        for pk in v.encode():
            out.mux(pk)
    return path


# --- which films take the chip's path -------------------------------------------------------------


@pytest.mark.parametrize(
    "codec,pix,hdr,burn,why",
    [
        ("h264", "yuv420p", None, False, ""),
        ("h264", "yuvj420p", None, False, ""),
        ("hevc", "yuv420p10le", "pq", False, ""),  # HDR10: tone mapped on the chip
        ("hevc", "yuv420p", None, False, ""),
        ("vp9", "yuv420p", None, False, "vp9 is not decoded on the graphics chip"),
        ("av1", "yuv420p", None, False, "av1 is not decoded on the graphics chip"),
        ("h264", "yuv422p", None, False, "yuv422p frames are not decoded on the graphics chip"),
        ("hevc", "yuv444p", None, False, "yuv444p frames are not decoded on the graphics chip"),
        ("hevc", "yuv420p12le", None, False, "yuv420p12le frames are not decoded on the graphics chip"),
        ("hevc", "yuv420p10le", "hlg", False, "HLG films are tone mapped on the processor"),
        ("h264", "yuv420p", None, True, "picture subtitles are burned in on the processor"),
    ],
)
def test_which_films_stay_on_the_chip(codec, pix, hdr, burn, why):
    assert video_chip.why_not(codec, pix, hdr, burn, ["h264", "hevc"]) == why


def test_a_codec_whose_part_of_the_test_failed_stays_on_the_processor():
    assert video_chip.why_not("hevc", "yuv420p", None, False, ["h264"]) == "hevc is not decoded on the graphics chip"
    assert video_chip.why_not("", "", None, False, []) == "this codec is not decoded on the graphics chip"
    assert video_chip.why_not("h264", "", None, False, ["h264"]) == (
        "its pixel format frames are not decoded on the graphics chip"
    )


def test_the_chip_resizes_to_nv12_and_tone_maps_hdr10():
    assert video_chip.scaler_args(1920, 1080, False) == "w=1920:h=1080:format=nv12"
    assert video_chip.scaler_args(1280, 720, True) == "w=1280:h=720:format=nv12:tonemap=1"
    assert (
        video_chip.Kit({"h264": "h264_qsv", "hevc": "hevc_qsv"}, True, "vpp_qsv", "h264_qsv", "qsv") == video_chip.CHIP
    )
    assert video_chip.CODECS == ("h264", "hevc") and video_chip.DEVICE == "qsv"


# --- a conversion on the chip -------------------------------------------------------------------


def test_a_film_the_chip_carries_is_converted_there_with_its_sound(chip, folder, tmp_path):
    made = _spy_decoder(chip)
    target = str(tmp_path / "out.mp4")
    video_compat._convert(_film(folder, seconds=2), 0.0, target, video_pipeline.options("full", quality="phone"))
    assert made == ["h264"]
    assert _played(target) == (["aac", "h264"], 20, 160, 120)


def test_a_live_stream_on_the_chip_plays_from_where_it_was_asked(chip, folder):
    made = _spy_decoder(chip)
    film = _film(folder, seconds=3)
    data = b"".join(video_compat.stream(film, start=1.0)[0])
    assert made == ["h264"]
    with av.open(io.BytesIO(data)) as done:
        assert sum(1 for _ in done.decode(video=0)) == 20
    with av.open(io.BytesIO(data)) as done:
        assert sum(1 for _ in done.decode(audio=0)) > 0


def test_an_hdr10_film_is_tone_mapped_on_the_chip(chip, folder):
    film = _film(folder, hdr=True)
    with av.open(film) as src, av.open(io.BytesIO(), "w", format="mp4") as out:
        video = video_compat._VideoOut(out, src.streams.video[0], film, video_pipeline.options(), chip_ok=True)
        assert video.chip is not None and video.picture.tonemap is True


def test_films_the_chip_does_not_take_stay_on_the_processor(chip, folder, tmp_path):
    made = _spy_decoder(chip)
    for film in (_444(folder),):
        target = str(tmp_path / "out.mp4")
        video_compat._convert(film, 0.0, target, video_pipeline.options("full"))
        assert _played(target)[1] == 10
    film = _film(folder)
    with av.open(film) as src, av.open(io.BytesIO(), "w", format="mp4") as out:
        burned = video_compat._VideoOut(out, src.streams.video[0], film, video_pipeline.options(burn=3), chip_ok=True)
        assert burned.chip is None and isinstance(burned.picture, video_pipeline.Picture)
    chip.setattr(video_compat, "_encoder_choice", {"chip": []})  # the setting off, or no codec passed
    video_compat._convert(film, 0.0, str(tmp_path / "off.mp4"), video_pipeline.options("full"))
    assert made == []


def test_the_sound_waits_until_the_chip_s_encoder_has_its_first_frame(chip, folder):
    film = _film(folder)
    with av.open(film) as src, av.open(io.BytesIO(), "w", format="mp4") as out:
        video = video_compat._VideoOut(out, src.streams.video[0], film, video_pipeline.options(), chip_ok=True)
        audio = video_compat._AudioOut(video, src.streams.audio[0])
        assert video.ready() is False  # opened with its first frame, not before
        packets = list(src.demux(src.streams.video[0], src.streams.audio[0]))
        for p in [p for p in packets if p.stream.type == "audio" and p.size][:3]:
            audio.packet(p, 0.0)
        assert audio.held and video.wrote is False
        for p in [p for p in packets if p.stream.type == "video"]:
            video.packet(p, 0.0)
            if video.ready():
                break
        audio.flush()
        assert audio.held == [] and video.wrote is True


def test_sound_held_too_long_without_a_picture_starts_again_on_the_processor(chip, folder):
    chip.setattr(video_compat, "MAX_HELD", 2)
    film = _film(folder)
    with av.open(film) as src, av.open(io.BytesIO(), "w", format="mp4") as out:
        video = video_compat._VideoOut(out, src.streams.video[0], film, video_pipeline.options(), chip_ok=True)
        audio = video_compat._AudioOut(video, src.streams.audio[0])
        with pytest.raises(video_compat.ChipFailed, match="did not start"):
            for p in src.demux(src.streams.audio[0]):
                audio.packet(p, 0.0)


def test_the_graph_is_flushed_at_the_end():
    pic = video_chip.ChipPicture(32, 24, tonemap=False)
    assert pic.flush() == []  # nothing went in: no graph
    frame = av.VideoFrame(64, 48, "yuv420p")
    kit = video_chip.KIT
    try:
        video_chip.KIT = STAND_IN
        out = pic.push(frame, 9000) + pic.flush()
    finally:
        video_chip.KIT = kit
    assert [(f.width, f.height, f.pts, f.format.name) for f in out] == [(32, 24, 9000, "yuv420p")]


def test_the_last_frames_still_in_the_graph_reach_the_file(chip, folder, tmp_path):
    held = []
    real_push, real_flush = video_chip.ChipPicture.push, video_chip.ChipPicture.flush

    def late_push(self, frame, pts):  # a graph that hands each frame back one later
        held.extend(real_push(self, frame, pts))
        return [held.pop(0)] if len(held) > 1 else []

    def late_flush(self):
        rest = held + real_flush(self)
        held.clear()
        return rest

    chip.setattr(video_chip.ChipPicture, "push", late_push)
    chip.setattr(video_chip.ChipPicture, "flush", late_flush)
    target = str(tmp_path / "out.mp4")
    video_compat._convert(_film(folder, seconds=2), 0.0, target, video_pipeline.options("full"))
    assert _played(target)[1] == 20


# --- the ways back to the processor -----------------------------------------------------------


def test_a_chip_decoder_that_will_not_open_starts_that_film_again_on_the_processor(chip, folder, tmp_path):
    def refused(stream):
        raise RuntimeError("no qsv device")

    video_gpu._write(on=True, codecs=["h264"], tested_version=video_gpu.TEST_VERSION)
    chip.setattr(video_chip, "decoder", refused)
    target = str(tmp_path / "out.mp4")
    video_compat._convert(_film(folder), 0.0, target, video_pipeline.options("full"))
    assert _played(target)[1] == 10
    assert video_gpu.overview()["on"] is True  # one film refused: the setting stays


def test_an_error_on_the_chip_before_anything_is_written_starts_again_on_the_processor(chip, folder, tmp_path):
    def broken(self, frame, pts):
        raise OSError("vpp_qsv: device failed")

    tries = []
    real = video_compat._convert_once

    def once(*a, **kw):
        tries.append(a[-1] if len(a) > 7 else kw.get("chip_ok"))
        return real(*a, **kw)

    chip.setattr(video_compat, "_convert_once", once)
    chip.setattr(video_chip.ChipPicture, "push", broken)
    video_gpu._write(on=True, codecs=["h264"], tested_version=video_gpu.TEST_VERSION)
    target = str(tmp_path / "out.mp4")
    video_compat._convert(_film(folder), 0.0, target, video_pipeline.options("full"))
    assert tries == [True, False] and _played(target)[1] == 10
    assert video_gpu.overview()["on"] is True


def test_an_error_on_the_chip_part_way_turns_the_setting_off_and_ends_that_conversion(chip, folder, tmp_path):
    real = video_chip.ChipPicture.push
    pushed = []

    def breaks_later(self, frame, pts):
        pushed.append(pts)
        if len(pushed) > 5:
            raise OSError("MFX session lost")
        return real(self, frame, pts)

    chip.setattr(video_chip.ChipPicture, "push", breaks_later)
    video_gpu._write(on=True, codecs=["h264"], tested_version=video_gpu.TEST_VERSION)
    with pytest.raises(OSError, match="MFX session lost"):
        video_compat._convert(_film(folder), 0.0, str(tmp_path / "out.mp4"), video_pipeline.options("full"))
    o = video_gpu.overview()
    assert (o["on"], o["reason"]) == (False, "stopped") and "MFX session lost" in o["detail"]


def test_a_damaged_packet_part_way_is_skipped_but_one_at_the_start_goes_back(chip, folder):
    class Dec:
        def __init__(self, error):
            self.error = error

        def decode(self, packet):
            raise self.error

    film = _film(folder)
    with av.open(film) as src, av.open(io.BytesIO(), "w", format="mp4") as out:
        video = video_compat._VideoOut(out, src.streams.video[0], film, video_pipeline.options(), chip_ok=True)
        video.chip = Dec(av.error.InvalidDataError(1094995529, "damaged"))
        with pytest.raises(video_compat.ChipFailed, match="damaged"):
            video._decode(None)
        video.wrote = True
        assert video._decode(None) == []
        video.chip = Dec(OSError("device lost"))
        video_gpu._write(on=True)
        with pytest.raises(OSError):
            video._decode(None)
        assert video_gpu.overview()["reason"] == "stopped"


def test_no_picture_from_the_chip_at_all_goes_back_to_the_processor(chip, folder, tmp_path):
    chip.setattr(video_chip.ChipPicture, "push", lambda self, frame, pts: [])
    chip.setattr(video_chip.ChipPicture, "flush", lambda self: [])
    target = str(tmp_path / "out.mp4")
    video_compat._convert(_film(folder), 0.0, target, video_pipeline.options("full"))
    assert _played(target)[1] == 10


def test_a_chip_encoder_that_fails_after_the_film_falls_back_twice_to_the_cpu(chip, folder, tmp_path):
    """The chip path fails, then Quick Sync won't open for the processor's frames either: the
    setting goes off and the film is converted with libx264."""
    import dataclasses

    video_gpu._write(on=True, codecs=["h264"], tested_version=video_gpu.TEST_VERSION)
    chip.setattr(video_compat, "_encoder_choice", {})
    chip.setattr(video_gpu, "ENCODER", "kiboto_no_such_encoder")
    chip.setattr(video_chip, "KIT", dataclasses.replace(STAND_IN, encoder="kiboto_no_such_encoder"))
    target = str(tmp_path / "out.mp4")
    video_compat._convert(_film(folder), 0.0, target, video_pipeline.options("full"))
    assert _played(target)[1] == 10
    assert video_gpu.overview()["reason"] == "stopped" and video_compat.pick_encoder() == "libx264"


def test_a_copied_video_never_touches_the_chip(chip, folder, tmp_path):
    made = _spy_decoder(chip)
    target = str(tmp_path / "out.mp4")
    video_compat._convert(_film(folder), 0.0, target, video_pipeline.options("copy"))
    assert made == [] and _played(target)[0] == ["aac", "h264"]


def test_the_chip_s_decoder_keeps_the_film_s_size_and_codec_data(folder):
    film = _film(folder)
    kit = video_chip.KIT
    try:
        video_chip.KIT = STAND_IN
        with av.open(film) as src:
            dec = video_chip.decoder(src.streams.video[0])
            assert (dec.name, dec.width, dec.height) == ("h264", 160, 120)
            assert bytes(dec.extradata or b"") == bytes(src.streams.video[0].codec_context.extradata or b"")
    finally:
        video_chip.KIT = kit
