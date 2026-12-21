"""Videos' "Scale on the graphics chip" (gpu-1): off by default; a film made smaller is resized on the
GPU only when the setting is on and the test clip, made smaller there, passed; 10-bit films only when
their part passed; HDR films, other pixel formats and films that keep their size stay on the
processor's scaler, and an error while resizing turns the option off and finishes on the processor.

There is no GPU here: the filter chain builder is checked as it is (pure), and where frames really go
through a graph, the GPU's chain is stood in for by the processor's own scale filter."""

import io
import os
import shutil
import uuid

import av
import pytest

from backend import config, media_tools
from backend.services import video_compat, video_gpu, video_pipeline

UP_DOWN = ("hwupload", "hwdownload")
CHAIN = video_gpu.scale_filters  # the real builder, also where a test stands the chip in


@pytest.fixture(autouse=True)
def _offered(monkeypatch):
    """These tests are about resizing as it works when offered; it is hidden in this version."""
    monkeypatch.setattr(video_gpu, "SCALE_OFFERED", True)


def _no_chip(device):
    raise av.error.ArgumentError(22, f"no {device} device in tests")


@pytest.fixture()
def gpu(monkeypatch, tmp_path):
    """A GPU passed in (no hardware is read or opened), the setting's file in a data folder of the
    test's own, and no test's choice of encoder, decoder or scaler left over."""
    import dataclasses
    import threading

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR)
    monkeypatch.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="auto"))
    monkeypatch.setattr(media_tools, "render_nodes", lambda: ["/dev/dri/renderD128"])
    monkeypatch.setattr(media_tools, "vaapi_drivers", lambda: ["iHD"])
    monkeypatch.setattr(video_compat, "_encoder_choice", {})
    monkeypatch.setattr(video_pipeline, "_hw_state", {})
    monkeypatch.setattr(video_gpu, "_testing", threading.Lock())
    monkeypatch.setattr(video_gpu, "_device", _no_chip)
    return monkeypatch


def _cpu_decoder(data, **_kw):
    return av.open(io.BytesIO(data))


# --- the filter chain, per kind of chip ----------------------------------------------------------


@pytest.mark.parametrize(("device", "scale"), [("vaapi", "scale_vaapi"), ("qsv", "scale_qsv"), ("cuda", "scale_cuda")])
@pytest.mark.parametrize(
    ("frame_format", "up"), [("yuv420p", "nv12"), ("nv12", "nv12"), ("yuv420p10le", "p010le"), ("p010le", "p010le")]
)
@pytest.mark.parametrize("pix", ["nv12", "yuv420p"])
def test_each_chip_resizes_8_and_10_bit_frames_up_there_and_back(device, scale, frame_format, up, pix):
    chain = video_gpu.scale_filters(device, frame_format, (3840, 2160), (1280, 720), pix, ten_bit=True)
    want = [("format", up), ("hwupload", ""), (scale, "w=1280:h=720:format=nv12"), ("hwdownload", "")]
    want.append(("format", "nv12"))
    if pix != "nv12":
        want.append(("format", pix))  # libx264 takes yuv420p; Quick Sync takes the chip's nv12 as it is
    assert chain == want


@pytest.mark.parametrize("device", ["vaapi", "qsv", "cuda"])
@pytest.mark.parametrize("frame_format", ["yuv420p", "yuv420p10le"])
def test_a_film_that_keeps_its_size_is_not_sent_to_the_chip(device, frame_format):
    assert video_gpu.scale_filters(device, frame_format, (1280, 720), (1280, 720), "nv12", ten_bit=True) is None


@pytest.mark.parametrize("device", ["vaapi", "qsv", "cuda"])
def test_10_bit_frames_stay_on_the_processor_unless_their_part_passed(device):
    for frame_format in ("yuv420p10le", "p010le"):
        assert video_gpu.scale_filters(device, frame_format, (3840, 2160), (1280, 720), "nv12", False) is None
    assert video_gpu.scale_filters(device, "yuv420p", (3840, 2160), (1280, 720), "nv12", False) is not None


@pytest.mark.parametrize("frame_format", ["yuv422p", "yuv444p", "yuv420p12le", "rgb24", "gray", "yuvj420p"])
def test_pixel_formats_the_chip_does_not_take_stay_on_the_processor(frame_format):
    for device in ("vaapi", "qsv", "cuda"):
        assert video_gpu.scale_filters(device, frame_format, (3840, 2160), (1280, 720), "nv12", True) is None


def test_a_chip_of_another_kind_stays_on_the_processor():
    assert video_gpu.scale_filters("videotoolbox", "yuv420p", (3840, 2160), (1280, 720), "nv12", True) is None
    assert video_gpu.scale_filters("", "yuv420p", (3840, 2160), (1280, 720), "nv12", True) is None


def test_kiboto_resizes_on_the_va_api_chip_it_finds():
    assert video_gpu.SCALE_DEVICE == "vaapi" and video_gpu.SCALE_DEVICE in video_gpu.SCALE_FILTERS


# --- frames through a graph, the GPU's chain stood in for by the processor's scale filter -------


def _cpu_chain(device, frame_format, frame_size, size, pix, ten_bit):
    """scale_filters' decisions, with the chip's part done by the processor's own scale filter."""
    chain = CHAIN(device, frame_format, frame_size, size, pix, ten_bit)
    if chain is None:
        return None
    cpu = [("scale", args.replace(":format=nv12", "")) if n.startswith("scale_") else (n, args) for n, args in chain]
    return [step for step in cpu if step[0] not in UP_DOWN]


def _stand_in(mp):
    """A chip whose resizing is the processor's scale filter: graphs build and frames really go through."""
    mp.setattr(video_gpu, "scale_filters", _cpu_chain)
    mp.setattr(video_gpu, "_device", lambda device: None)


@pytest.fixture()
def stand_in(gpu):
    _stand_in(gpu)
    return gpu


def _frame(w, h, fmt="yuv420p", level=120):
    f = av.VideoFrame(w, h, "yuv420p")
    f.planes[0].update(bytes([level]) * f.planes[0].buffer_size)
    for p in f.planes[1:]:
        p.update(bytes([128]) * p.buffer_size)
    return f if fmt == "yuv420p" else f.reformat(format=fmt)


def _graphs(mp):
    built = []
    real = video_gpu.scale_graph

    def counting(*a, **kw):
        nodes = real(*a, **kw)
        built.append(nodes is not None)
        return nodes

    mp.setattr(video_gpu, "scale_graph", counting)
    return built


def test_a_film_made_smaller_goes_through_the_chips_graph(stand_in):
    stand_in.setitem(video_pipeline._hw_state, "scale", "vaapi")
    built = _graphs(stand_in)
    pic = video_pipeline.Picture(640, 360, "nv12", None)
    out = pic.convert(_frame(1280, 720))
    assert (out.width, out.height, out.format.name) == (640, 360, "nv12") and built == [True]
    assert abs(video_gpu.brightness(out) - 120) <= video_gpu.LUMA_SLACK
    out = pic.convert(_frame(1280, 720))  # the graph is reused for frames of the same shape
    assert (out.width, out.height) == (640, 360) and built == [True]
    out = pic.convert(_frame(1920, 1080))  # a new shape mid-film: a new graph
    assert (out.width, out.height) == (640, 360) and built == [True, True]


def test_libx264_gets_its_yuv420p_from_the_chips_graph(stand_in):
    stand_in.setitem(video_pipeline._hw_state, "scale", "vaapi")
    out = video_pipeline.Picture(640, 360, "yuv420p", None).convert(_frame(1280, 720))
    assert (out.width, out.height, out.format.name) == (640, 360, "yuv420p")


def test_10_bit_frames_use_the_chip_only_when_their_part_passed(stand_in):
    built = _graphs(stand_in)
    stand_in.setitem(video_pipeline._hw_state, "scale", "vaapi")
    out = video_pipeline.Picture(640, 360, "nv12", None).convert(_frame(1280, 720, "yuv420p10le"))
    assert (out.width, out.height, out.format.name) == (640, 360, "nv12") and built == [False]
    stand_in.setitem(video_pipeline._hw_state, "scale10", "1")
    out = video_pipeline.Picture(640, 360, "nv12", None).convert(_frame(1280, 720, "yuv420p10le"))
    assert (out.width, out.height, out.format.name) == (640, 360, "nv12") and built == [False, True]
    assert abs(video_gpu.brightness(out) - 120) <= video_gpu.LUMA_SLACK


def test_a_film_that_keeps_its_size_or_an_hdr_film_stays_on_the_processor(stand_in):
    built = _graphs(stand_in)
    stand_in.setitem(video_pipeline._hw_state, "scale", "vaapi")
    out = video_pipeline.Picture(1280, 720, "nv12", None).convert(_frame(1280, 720))
    assert (out.width, out.height, out.format.name) == (1280, 720, "nv12") and built == [False]
    hdr = video_pipeline.Picture(640, 360, "nv12", "pq")
    assert hdr.gpu == "" and hdr.gpu10 is False  # tone mapped and resized on the processor, as before


def test_without_the_option_nothing_goes_to_the_chip(stand_in):
    built = _graphs(stand_in)
    stand_in.setitem(video_pipeline._hw_state, "scale", "")
    out = video_pipeline.Picture(640, 360, "nv12", None).convert(_frame(1280, 720))
    assert (out.width, out.height) == (640, 360) and built == []


def test_an_error_while_resizing_finishes_on_the_processor_and_turns_the_option_off(stand_in):
    stand_in.setitem(video_pipeline._hw_state, "scale", "vaapi")
    video_gpu._write(on=True, scale_on=True, scale_ok=True)

    def refused(*_a, **_kw):
        raise av.error.ArgumentError(22, "No hw context provided on input")

    stand_in.setattr(video_gpu, "scale_graph", refused)
    pic = video_pipeline.Picture(640, 360, "nv12", None)
    out = pic.convert(_frame(1280, 720))
    assert (out.width, out.height, out.format.name) == (640, 360, "nv12") and pic.gpu == ""
    o = video_gpu.overview()
    assert (o["scale"], o["scale_reason"]) == (False, "stopped") and "No hw context" in o["scale_detail"]
    assert o["on"] is True  # decoding and converting on the chip go on


def test_the_option_follows_the_setting_and_its_test(gpu):
    assert video_gpu.scaler() == ("", False) and video_pipeline.hw_scaler() == ("", False)  # off as built
    video_gpu._write(on=True, decode=True, scale_on=True, scale_ok=True, scale10_ok=False)
    assert video_pipeline.hw_scaler() == ("vaapi", False)
    video_gpu._write(scale10_ok=True)
    assert video_gpu.scaler() == ("vaapi", True)
    video_gpu._write(scale_ok=False)
    assert video_gpu.scaler() == ("", False)
    video_gpu._write(scale_ok=True)
    video_gpu.turn_off()
    assert video_gpu.scaler() == ("", False) and video_gpu.overview()["scale"] is False
    gpu.setattr(video_gpu.media_tools, "render_nodes", lambda: [])
    video_gpu._write(on=True)
    assert video_gpu.scaler() == ("", False)  # the chip was taken out of the container


def test_a_conversion_made_smaller_on_the_chip_plays(stand_in, tmp_path):
    from tests.media_samples import make_mkv

    stand_in.setitem(video_compat._encoder_choice, "codec", "libx264")
    stand_in.setitem(video_pipeline._hw_state, "decode", "")
    stand_in.setitem(video_pipeline._hw_state, "scale", "vaapi")
    built = _graphs(stand_in)
    stand_in.setattr(video_compat, "scaled", lambda w, h, q: (w // 4 * 2, h // 4 * 2))  # 160x120 to 80x60
    folder = os.path.join(os.environ["POOL_PATH"], f"gpu1-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    try:
        clip = make_mkv(os.path.join(folder, "film.mkv"), seconds=1)
        with av.open(clip) as src:
            size = (src.streams.video[0].codec_context.width, src.streams.video[0].codec_context.height)
        target = str(tmp_path / "out.mp4")
        video_compat._convert(clip, 0.0, target, video_pipeline.options(quality="phone"), fragmented=False)
        with av.open(target) as done:
            v = done.streams.video[0].codec_context
            assert v.name == "h264" and sum(1 for _ in done.decode(video=0)) > 0
            assert (v.width, v.height) == (size[0] // 2, size[1] // 2)
        assert built == [True]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# --- the test clip -------------------------------------------------------------------------------


def _works_and_scales(mp):
    mp.setattr(video_gpu, "_open_on_gpu", _cpu_decoder)
    mp.setattr(video_gpu, "ENCODER", "libx264")
    _stand_in(mp)


def test_the_test_clip_checks_resizing_too_and_the_option_stays_off_until_chosen(gpu):
    _works_and_scales(gpu)
    o = video_gpu.turn_on()
    assert (o["on"], o["scale"], o["scale10"], o["scale_reason"]) == (True, False, True, "")
    assert video_gpu._read()["scale_ok"] is True and video_gpu.scaler() == ("", False)


def test_turning_the_option_on_runs_the_resizing_part_and_off_again(gpu):
    _works_and_scales(gpu)
    video_gpu.turn_on()
    o = video_gpu.set_scale(True)
    assert (o["scale"], o["scale10"], o["scale_reason"], o["testing"]) == (True, True, "", False)
    assert video_gpu.scaler() == ("vaapi", True) and video_gpu._read()["testing_since"] is None
    o = video_gpu.set_scale(False)
    assert (o["scale"], o["on"]) == (False, True) and video_gpu.scaler() == ("", False)


def test_a_chip_that_cannot_resize_leaves_the_option_off_with_the_reason(gpu):
    gpu.setattr(video_gpu, "_open_on_gpu", _cpu_decoder)
    gpu.setattr(video_gpu, "ENCODER", "libx264")  # the fixture's _device has no chip: resizing fails
    o = video_gpu.turn_on()
    assert (o["on"], o["decode"], o["encode"], o["detail"]) == (True, True, True, "")  # the rest is as before
    o = video_gpu.set_scale(True)
    assert (o["scale"], o["scale_reason"]) == (False, "failed") and o["scale_detail"].startswith("resizing:")
    assert video_gpu.scaler() == ("", False)


def test_a_failed_10_bit_part_keeps_10_bit_films_on_the_processor(gpu):
    _works_and_scales(gpu)

    def no_10_bit(device, frame_format, *rest):
        return None if frame_format == "yuv420p10le" else _cpu_chain(device, frame_format, *rest)

    gpu.setattr(video_gpu, "scale_filters", no_10_bit)
    video_gpu.turn_on()
    o = video_gpu.set_scale(True)
    assert (o["scale"], o["scale10"], o["scale_reason"]) == (True, False, "")
    assert o["scale_detail"].startswith("resizing 10-bit:") and video_gpu.scaler() == ("vaapi", False)


def test_a_new_test_that_fails_resizing_turns_the_option_off(gpu):
    _works_and_scales(gpu)
    video_gpu.turn_on()
    video_gpu.set_scale(True)
    gpu.setattr(video_gpu, "scale_filters", lambda *_a: None)  # the driver changed: resizing now fails
    o = video_gpu.turn_on()
    assert (o["on"], o["scale"], o["scale_reason"]) == (True, False, "failed")


def test_a_slow_test_does_not_pass_resizing(gpu):
    _works_and_scales(gpu)
    video_gpu._write(scale_on=True)
    o = video_gpu.turn_on(limit=0.0)
    assert (o["on"], o["scale"]) == (False, False) and video_gpu._read()["scale_ok"] is False


def test_the_option_needs_the_chip_on_and_waits_for_a_running_test(gpu):
    with pytest.raises(video_gpu.NotOn):
        video_gpu.set_scale(True)
    assert video_gpu._testing.acquire(blocking=False)
    try:
        for want in (True, False):
            with pytest.raises(video_gpu.Testing):
                video_gpu.set_scale(want)
    finally:
        video_gpu._testing.release()


def test_a_resizing_test_that_ended_with_kiboto_leaves_everything_off(gpu):
    video_gpu._write(on=True, decode=True, scale_on=True, scale_ok=True, testing_since=1.0)
    o = video_gpu.overview()
    assert (o["on"], o["scale"], o["reason"]) == (False, False, "crashed")
    assert video_gpu._read()["scale_on"] is False


def test_without_a_clip_resizing_fails_plainly(gpu):
    def no_clip():
        raise RuntimeError("no libx264")

    gpu.setattr(video_gpu, "make_clip", no_clip)
    found = video_gpu._scale_parts()
    assert (found["scale_ok"], found["scale10_ok"], found["scale_reason"]) == (False, False, "failed")
    assert "no libx264" in found["scale_detail"]


def test_frames_of_the_wrong_size_fail_the_resizing_part(gpu):
    def wrong_size(device, frame_format, frame_size, size, pix, ten_bit):
        return [("scale", "w=320:h=180"), ("format", pix)]

    gpu.setattr(video_gpu, "scale_filters", wrong_size)
    gpu.setattr(video_gpu, "_device", lambda device: None)
    assert video_gpu._part(video_gpu._scale_test, video_gpu.make_clip()) == "a frame came out 320x180"


def test_stopping_after_an_error_writes_nothing_when_the_option_is_off(gpu):
    video_gpu.stop_scaling_after_error("not on")
    assert "scale_reason" not in video_gpu._read()


# --- the API -------------------------------------------------------------------------------------


def test_only_an_administrator_sets_it(client, auth_headers, gpu):
    from tests.test_videos_app import _login

    kid = _login(client, f"vs_{uuid.uuid4().hex[:6]}", "kid")
    assert client.put("/api/videos/gpu/scale", json={"on": True}, headers=kid).status_code == 403
    r = client.get("/api/videos/gpu", headers=auth_headers)
    assert r.status_code == 200 and (r.json()["scale"], r.json()["scale10"], r.json()["scale_reason"]) == (
        False,
        False,
        "",
    )


def test_the_api_turns_it_on_after_its_test_and_off_again(client, auth_headers, gpu):
    r = client.put("/api/videos/gpu/scale", json={"on": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "gpu_off"
    _works_and_scales(gpu)
    video_gpu.turn_on()
    r = client.put("/api/videos/gpu/scale", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200 and (r.json()["scale"], r.json()["scale10"]) == (True, True)
    r = client.put("/api/videos/gpu/scale", json={"on": False}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["scale"] is False and r.json()["on"] is True


def test_the_api_says_when_a_test_runs_already_or_takes_too_long(client, auth_headers, gpu):
    assert video_gpu._testing.acquire(blocking=False)
    try:
        r = client.put("/api/videos/gpu/scale", json={"on": True}, headers=auth_headers)
        assert r.status_code == 409 and r.json()["error"] == "already_running"
    finally:
        video_gpu._testing.release()

    def too_long(_want):
        raise TimeoutError

    gpu.setattr(video_gpu, "set_scale", too_long)
    r = client.put("/api/videos/gpu/scale", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["scale"] is False


def test_the_frames_left_from_the_chip_are_the_size_asked(stand_in):
    stand_in.setitem(video_pipeline._hw_state, "scale", "vaapi")
    data = video_gpu.make_clip()
    with av.open(io.BytesIO(data)) as src:
        frame = next(iter(src.decode(video=0)))
    assert (video_pipeline.Picture(320, 180, "nv12", None).convert(frame).width) == 320


def test_a_graph_that_gives_back_no_picture_fails_the_resizing_part(gpu):
    class Src:
        def push(self, frame):
            return None

    class Sink:
        def pull(self):
            return None

    gpu.setattr(video_gpu, "scale_graph", lambda *_a, **_kw: (None, Src(), Sink()))
    assert video_gpu._part(video_gpu._scale_test, video_gpu.make_clip()) == "the graph gave back no picture"


def test_hidden_in_this_version_nothing_resizes_on_the_gpu_and_turning_it_on_is_refused(gpu, monkeypatch):
    # hardware trial 20 Dec: the av wheel has no VA-API, so the switch could never turn on; hidden until an
    # all-on-chip path replaces it
    monkeypatch.setattr(video_gpu, "SCALE_OFFERED", False)
    video_gpu._write(on=True, encode=True, scale_on=True, scale_ok=True, scale10_ok=True)  # an older version's choice
    assert video_gpu.scaler() == ("", False) and video_pipeline.hw_scaler() == ("", False)
    shown = video_gpu.overview()
    assert shown["scale"] is False and shown["scale_offered"] is False
    with pytest.raises(video_gpu.NotOffered):
        video_gpu.set_scale(True)
    assert video_gpu.set_scale(False)["scale"] is False  # turning it off stays allowed


def test_the_api_refuses_turning_on_what_this_version_hides(client, auth_headers, gpu, monkeypatch):
    monkeypatch.setattr(video_gpu, "SCALE_OFFERED", False)
    r = client.put("/api/videos/gpu/scale", json={"on": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "scale_not_offered"
    r = client.get("/api/videos/gpu", headers=auth_headers)
    assert r.status_code == 200 and r.json()["scale_offered"] is False
