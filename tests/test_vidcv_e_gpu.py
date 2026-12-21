"""Videos' "Use the graphics chip" (vidcv-e, gpuchip-1): off by default, on only after a 5-second
test clip passes on the GPU, decoded, made smaller and converted there as films are, and any GPU
error ends on the processor.

There is no GPU here: the chip's kit (video_chip.KIT) is stood in for by the processor (PyAV's own
decoders, the scale filter and libx264), so the whole test runs for real; a driver that fails is an
encoder name no FFmpeg has, or a chip that hands back the wrong frames."""

import io
import os
import shutil
import uuid

import av
import pytest

from backend import config, media_tools
from backend.services import video_chip, video_compat, video_gpu
from tests.media_samples import make_mkv

GPU = ["/dev/dri/renderD128"]
STAND_IN = video_chip.Kit({"h264": "h264", "hevc": "hevc"}, False, "scale", "libx264", "yuv420p")


@pytest.fixture()
def gpu(monkeypatch, tmp_path):
    """A GPU passed in (no hardware is read), the setting's file in a data folder of the test's own,
    no test's choice of encoder left over, and a small test clip (the checks are the same)."""
    import dataclasses

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR)
    monkeypatch.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="auto"))
    monkeypatch.setattr(media_tools, "render_nodes", lambda: list(GPU))
    monkeypatch.setattr(media_tools, "vaapi_drivers", lambda: ["iHD"])
    monkeypatch.setattr(video_compat, "_encoder_choice", {})
    monkeypatch.setattr(video_gpu, "_testing", __import__("threading").Lock())
    monkeypatch.setattr(video_gpu, "TEST_SIZE", (320, 180))
    monkeypatch.setattr(video_gpu, "TEST_OUT", (160, 90))
    monkeypatch.setattr(video_gpu, "TEST_FRAMES", 25)
    return monkeypatch


def _works(mp):
    """The GPU stood in for by the processor: every part of the test passes."""
    mp.setattr(video_chip, "KIT", STAND_IN)
    mp.setattr(video_gpu, "ENCODER", "libx264")


def _clip(level: int, size=(320, 180)) -> bytes:
    """An H.264 clip as long as the test's, every frame at one brightness."""
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp4") as out:
        v = out.add_stream("libx264", rate=video_gpu.TEST_FPS)
        codec = v.cctx
        codec.width, codec.height, codec.pix_fmt = size[0], size[1], "yuv420p"
        for i in range(video_gpu.TEST_FRAMES):
            f = av.VideoFrame(size[0], size[1], "yuv420p")
            f.planes[0].update(bytes([level]) * f.planes[0].buffer_size)
            for p in f.planes[1:]:
                p.update(bytes([128]) * p.buffer_size)
            f.pts = i
            for pk in v.encode(f):
                out.mux(pk)
        for pk in v.encode():
            out.mux(pk)
    return buf.getvalue()


def test_it_is_off_until_turned_on_and_conversions_stay_on_the_cpu(gpu):
    o = video_gpu.overview()
    assert (o["on"], o["decode"], o["encode"], o["codecs"], o["reason"], o["testing"]) == (
        False,
        False,
        False,
        [],
        "",
        False,
    )
    assert o["chip"] == {"present": True, "drivers": ["iHD"]} and o["forced_off"] is False
    assert video_compat.pick_encoder() == "libx264" and video_compat.chip_codecs() == []
    assert video_compat.capabilities() == {"encoder": "libx264", "decoder": "cpu", "tone_mapping": "lut3d-hable"}


def test_turning_it_on_runs_the_clip_through_the_chip_for_each_codec_and_uses_what_passed(gpu):
    _works(gpu)
    o = video_gpu.turn_on()
    assert (o["on"], o["decode"], o["encode"], o["codecs"], o["reason"], o["detail"]) == (
        True,
        True,
        True,
        ["h264", "hevc"],
        "",
        "",
    )
    assert o["tested_at"] and video_gpu._read().get("testing_since") is None
    assert video_gpu._read()["tested_version"] == video_gpu.TEST_VERSION
    assert video_gpu.encoder() == "libx264" and video_compat.chip_codecs() == ["h264", "hevc"]
    gpu.setattr(video_gpu, "ENCODER", "h264_qsv")
    assert video_compat.pick_encoder() == "h264_qsv"
    assert video_compat.capabilities()["decoder"] == "qsv"
    off = video_gpu.turn_off()
    assert off["on"] is False and off["codecs"] == [] and video_compat.pick_encoder() == "libx264"


def test_the_clip_is_five_seconds_of_changing_brightness_in_each_codec():
    for codec, name in (("h264", "h264"), ("hevc", "hevc")):
        data = video_gpu.make_clip(codec)
        with av.open(io.BytesIO(data)) as src:
            stream = src.streams.video[0]
            assert stream.codec_context.name == name
            assert (stream.codec_context.width, stream.codec_context.height) == video_gpu.TEST_SIZE
            assert video_gpu._check(src.decode(video=0)) == ""
    assert video_gpu.TEST_FRAMES == 5 * 25 and video_gpu.TEST_OUT == (640, 360)


def test_every_frame_is_checked_its_size_and_brightness(gpu):
    data = video_gpu.make_clip("h264")
    with av.open(io.BytesIO(data)) as src:
        frames = list(src.decode(video=0))
    assert video_gpu._check(frames) == ""
    assert video_gpu._check(frames[:-1]) == f"{video_gpu.TEST_FRAMES - 1} of {video_gpu.TEST_FRAMES} frames came out"
    assert video_gpu._check(frames, (160, 90)) == "a frame came out 320x180, not 160x90"


def test_a_chip_that_hands_back_wrong_frames_fails_and_it_stays_off(gpu):
    _works(gpu)
    gpu.setattr(video_gpu, "_through_chip", lambda data: _clip(16, video_gpu.TEST_OUT))
    o = video_gpu.turn_on()
    assert (o["on"], o["decode"], o["encode"], o["codecs"], o["reason"]) == (False, False, False, [], "failed")
    assert o["detail"].startswith("h264: frame 0 is wrong") and "; hevc: frame 0 is wrong" in o["detail"]
    assert video_compat.pick_encoder() == "libx264" and video_compat.chip_codecs() == []


def test_a_chip_without_its_encoder_fails_and_it_stays_off(gpu):
    import dataclasses

    _works(gpu)
    gpu.setattr(video_chip, "KIT", dataclasses.replace(STAND_IN, encoder="kiboto_no_such_encoder"))
    o = video_gpu.turn_on()
    assert (o["on"], o["reason"]) == (False, "failed") and "kiboto_no_such_encoder" in o["detail"]
    assert video_compat.pick_encoder() == "libx264" and video_compat.chip_codecs() == []


def test_frames_not_made_smaller_fail(gpu):
    _works(gpu)
    gpu.setattr(video_gpu, "_through_chip", lambda data: _clip(32))
    found = video_gpu.run_test()
    assert found["codecs"] == [] and "a frame came out 320x180, not 160x90" in found["detail"]


def test_frames_left_on_the_gpu_fail(gpu):
    class Format:
        name = "qsv"

    class Frame:
        format = Format()

    assert video_gpu._check([Frame()]) == "the frames stay on the graphics chip"


def test_only_h264_passing_keeps_hevc_films_off_the_chip(gpu):
    import dataclasses

    _works(gpu)
    gpu.setattr(video_chip, "KIT", dataclasses.replace(STAND_IN, decoders={"h264": "h264", "hevc": "no_such_dec"}))
    o = video_gpu.turn_on()
    assert (o["on"], o["codecs"], o["reason"]) == (True, ["h264"], "")
    assert o["detail"].startswith("hevc:")
    assert video_compat.chip_codecs() == ["h264"]


def test_without_a_gpu_or_when_forced_off_there_is_nothing_to_test(gpu):
    import dataclasses

    ran = []
    gpu.setattr(video_gpu, "run_test", lambda: ran.append(1))
    gpu.setattr(media_tools, "render_nodes", lambda: [])
    o = video_gpu.turn_on()
    assert (o["on"], o["reason"], o["chip"]["present"]) == (False, "no_chip", False)
    gpu.setattr(media_tools, "render_nodes", lambda: list(GPU))
    gpu.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="off"))
    o = video_gpu.turn_on()
    assert (o["on"], o["reason"], o["forced_off"]) == (False, "forced_off", True) and ran == []


def test_forced_off_wins_over_a_passed_test(gpu):
    import dataclasses

    _works(gpu)
    video_gpu.turn_on()
    gpu.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="off"))
    assert video_gpu.encoder() == "" and video_gpu.chip_codecs() == []
    gpu.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="auto"))
    gpu.setattr(media_tools, "render_nodes", lambda: [])  # the GPU was taken out of the container
    assert video_gpu.encoder() == "" and video_gpu.chip_codecs() == []


def test_a_test_slower_than_its_limit_has_not_passed(gpu):
    _works(gpu)
    o = video_gpu.turn_on(limit=0.0)
    assert (o["on"], o["codecs"], o["reason"]) == (False, [], "too_slow")


def test_a_test_that_ended_with_kiboto_leaves_it_off_and_says_so(gpu):
    video_gpu._write(on=True, codecs=["h264"], tested_version=video_gpu.TEST_VERSION, testing_since=1.0)
    o = video_gpu.overview()
    assert (o["on"], o["decode"], o["codecs"], o["reason"]) == (False, False, [], "crashed")
    assert video_gpu._read()["testing_since"] is None


def test_a_test_that_breaks_clears_its_mark(gpu):
    def broken():
        raise OSError("disk full")

    gpu.setattr(video_gpu, "run_test", broken)
    with pytest.raises(OSError):
        video_gpu.turn_on()
    assert video_gpu._read()["testing_since"] is None and video_gpu.overview()["reason"] != "crashed"


def test_without_a_clip_the_test_fails_plainly(gpu):
    def no_clip(codec="h264"):
        raise RuntimeError(f"no encoder for {codec}")

    gpu.setattr(video_gpu, "make_clip", no_clip)
    found = video_gpu.run_test()
    assert (found["codecs"], found["reason"]) == ([], "failed")
    assert found["detail"] == "h264: no encoder for h264; hevc: no encoder for hevc"


def test_one_test_at_a_time(gpu):
    assert video_gpu._testing.acquire(blocking=False)
    try:
        with pytest.raises(video_gpu.Testing):
            video_gpu.turn_on()
        assert video_gpu.overview()["testing"] is True
    finally:
        video_gpu._testing.release()


def test_an_error_in_use_turns_it_off_with_the_reason(gpu):
    video_gpu.stop_after_error("not on: nothing is written")
    assert "reason" not in video_gpu._read()
    _works(gpu)
    video_gpu.turn_on()
    video_gpu.stop_after_error(RuntimeError("MFX session lost"))
    o = video_gpu.overview()
    assert (o["on"], o["reason"], o["detail"]) == (False, "stopped", "MFX session lost")


# --- an answer kept by an older version: tested again on first use -------------------------------


def test_an_older_answer_runs_the_new_test_once_at_the_next_conversion(gpu):
    _works(gpu)
    video_gpu._write(on=True, decode=True, encode=True, reason="", tested_at=1.0)  # what the VA-API test kept
    o = video_gpu.overview()
    assert (o["on"], o["codecs"]) == (True, [])  # still on, waiting for the new test
    assert video_compat.capabilities()["decoder"] == "cpu"  # the support details never run it
    assert video_gpu.chip_codecs(run_old_test=False) == [] and "tested_version" not in video_gpu._read()
    assert video_compat.chip_codecs() == ["h264", "hevc"]  # the first conversion ran it
    assert video_gpu._read()["tested_version"] == video_gpu.TEST_VERSION


def test_an_older_answer_whose_new_test_fails_goes_off_and_stays_on_the_processor(gpu):
    _works(gpu)
    gpu.setattr(video_gpu, "_through_chip", lambda data: _clip(16, video_gpu.TEST_OUT))
    video_gpu._write(on=True, decode=True, encode=True)
    assert video_gpu.encoder() == "" and video_compat.pick_encoder() == "libx264"
    o = video_gpu.overview()
    assert (o["on"], o["reason"]) == (False, "failed")


def test_an_older_answer_while_a_test_runs_stays_on_the_processor(gpu):
    _works(gpu)
    video_gpu._write(on=True, decode=True, encode=True)
    assert video_gpu._testing.acquire(blocking=False)
    try:
        assert video_gpu.chip_codecs() == [] and video_gpu.encoder() == ""
    finally:
        video_gpu._testing.release()
    assert "tested_version" not in video_gpu._read()


def test_an_older_answer_that_was_off_stays_off_without_a_test(gpu):
    ran = []
    gpu.setattr(video_gpu, "run_test", lambda: ran.append(1))
    video_gpu._write(on=False, decode=True, encode=True)
    assert video_gpu.chip_codecs() == [] and ran == []


# --- conversions --------------------------------------------------------------------------------


@pytest.fixture()
def clip():
    folder = os.path.join(os.environ["POOL_PATH"], f"vgpu-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    yield make_mkv(os.path.join(folder, "film.mkv"), seconds=1)
    shutil.rmtree(folder, ignore_errors=True)


def _passed(codecs=("h264", "hevc")):
    video_gpu._write(on=True, codecs=list(codecs), tested_version=video_gpu.TEST_VERSION)


def test_a_gpu_encoder_that_will_not_open_converts_on_the_cpu_and_turns_the_gpu_off(gpu, clip, tmp_path):
    gpu.setattr(video_gpu, "ENCODER", "kiboto_no_such_encoder")
    _passed(["hevc"])  # an H.264 film: its frames on the processor, converted with Quick Sync
    assert video_compat.pick_encoder() == "kiboto_no_such_encoder"
    target = str(tmp_path / "out.mp4")
    video_compat._convert(clip, 0.0, target, video_compat.FULL, fragmented=False)
    with av.open(target) as done:
        assert done.streams.video[0].codec_context.name == "h264"
        assert sum(1 for _ in done.decode(video=0)) > 0
    o = video_gpu.overview()
    assert (o["on"], o["reason"]) == (False, "stopped") and video_compat.pick_encoder() == "libx264"


def test_a_gpu_error_while_converting_turns_the_gpu_off_and_ends_that_conversion(gpu):
    class Broken:
        def encode(self, frame):
            raise RuntimeError("device lost")

    _passed()
    out = object.__new__(video_compat._VideoOut)
    out.vout, out.out, out.codec, out.chip, out.wrote = Broken(), None, "h264_qsv", None, False
    with pytest.raises(RuntimeError, match="device lost"):
        out._encode(None)
    assert video_gpu.overview()["reason"] == "stopped"
    _passed()
    out.codec = "libx264"  # the CPU's own error is not the GPU's
    with pytest.raises(RuntimeError, match="device lost"):
        out._encode(None)
    assert video_gpu.overview()["on"] is True


def test_quick_sync_gets_the_options_the_test_used():
    opts = video_gpu.encoder_options("25", "48")
    assert opts == {"preset": "veryfast", "global_quality": "25", "look_ahead": "0", "g": "48", "bf": "0"}


# --- the API -------------------------------------------------------------------------------------


def test_only_an_administrator_sees_or_sets_it(client, auth_headers, gpu):
    from tests.test_videos_app import _login

    kid = _login(client, f"vg_{uuid.uuid4().hex[:6]}", "kid")
    assert client.get("/api/videos/gpu", headers=kid).status_code == 403
    assert client.put("/api/videos/gpu", json={"on": True}, headers=kid).status_code == 403
    r = client.get("/api/videos/gpu", headers=auth_headers)
    assert r.status_code == 200 and r.json()["on"] is False and r.json()["chip"]["present"] is True
    assert "scale" not in r.json() and "scale_offered" not in r.json()


def test_the_api_turns_it_on_after_the_test_and_off_again(client, auth_headers, gpu):
    _works(gpu)
    r = client.put("/api/videos/gpu", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200
    assert (r.json()["on"], r.json()["decode"], r.json()["encode"], r.json()["codecs"]) == (
        True,
        True,
        True,
        ["h264", "hevc"],
    )
    r = client.put("/api/videos/gpu", json={"on": False}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["on"] is False and r.json()["reason"] == ""


def test_the_api_says_when_a_test_runs_already_or_takes_too_long(client, auth_headers, gpu):
    assert video_gpu._testing.acquire(blocking=False)
    try:
        for on in (True, False):
            r = client.put("/api/videos/gpu", json={"on": on}, headers=auth_headers)
            assert r.status_code == 409 and r.json()["error"] == "already_running"
    finally:
        video_gpu._testing.release()

    from backend.api import videos_gpu as api

    async def too_long():
        raise TimeoutError

    gpu.setattr(api, "_tested", too_long)
    r = client.put("/api/videos/gpu", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["on"] is False


def test_scale_on_the_graphics_chip_is_gone(client, auth_headers, gpu):
    from tests.test_videos_app import _login

    r = client.put("/api/videos/gpu/scale", json={"on": True}, headers=auth_headers)
    assert r.status_code == 410 and r.json()["error"] == "removed"
    kid = _login(client, f"vg_{uuid.uuid4().hex[:6]}", "kid")
    assert client.put("/api/videos/gpu/scale", json={"on": True}, headers=kid).status_code == 403
    assert not os.path.exists(video_gpu._file())


# --- the first start after the update: a GPU that converted before is tested once ---------------


def _thread_runs_at_once(mp):
    """video_gpu's background thread, run in the test (tests/conftest.py otherwise never starts it)."""
    import types

    started = []

    class RunsAtOnce:
        def __init__(self, target, name="", daemon=False):
            self.target, self.name, self.daemon = target, name, daemon

        def start(self):
            started.append((self.name, self.daemon))
            self.target()

    mp.setattr(video_gpu, "threading", types.SimpleNamespace(Thread=RunsAtOnce))
    return started


def test_the_first_start_with_a_gpu_tests_it_once_in_the_background_and_turns_it_on(gpu):
    _works(gpu)
    started = _thread_runs_at_once(gpu)
    assert video_gpu.first_start() is True
    assert started == [("VideoGpuFirstTest", True)]
    o = video_gpu.overview()
    assert (o["on"], o["codecs"], o["reason"]) == (True, ["h264", "hevc"], "")
    assert video_gpu.first_start() is False and len(started) == 1  # never a second time
    video_gpu.turn_off()
    assert video_gpu.first_start() is False and len(started) == 1  # turned off by hand: stays off


def test_a_first_test_that_fails_leaves_it_off_with_the_reason_and_is_not_run_again(gpu):
    _works(gpu)
    gpu.setattr(video_gpu, "_through_chip", lambda data: _clip(16, video_gpu.TEST_OUT))
    started = _thread_runs_at_once(gpu)
    assert video_gpu.first_start() is True
    o = video_gpu.overview()
    assert (o["on"], o["reason"]) == (False, "failed")
    assert video_gpu.first_start() is False and len(started) == 1


def test_no_first_test_without_a_gpu_when_forced_off_or_once_the_file_is_there(gpu):
    import dataclasses

    started = _thread_runs_at_once(gpu)
    gpu.setattr(media_tools, "render_nodes", lambda: [])  # a machine without /dev/dri: off as built
    assert video_gpu.first_start() is False
    gpu.setattr(media_tools, "render_nodes", lambda: list(GPU))
    gpu.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="off"))
    assert video_gpu.first_start() is False
    gpu.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="auto"))
    video_gpu._write(on=False, reason="", detail="")  # an answer kept before (or turned off by hand)
    assert video_gpu.first_start() is False
    assert started == [] and not video_gpu.overview()["on"]


def test_a_first_test_that_ended_with_kiboto_is_not_run_again_and_says_so(gpu):
    started = _thread_runs_at_once(gpu)
    video_gpu._write(testing_since=1.0)  # what the first test wrote before the driver took Kiboto down
    assert video_gpu.first_start() is False and started == []
    assert video_gpu.overview()["reason"] == "crashed"


def test_a_first_test_while_one_runs_already_leaves_that_ones_answer(gpu):
    _thread_runs_at_once(gpu)
    tests_run = []
    gpu.setattr(video_gpu, "run_test", lambda: tests_run.append(1))
    assert video_gpu._testing.acquire(blocking=False)
    try:
        assert video_gpu.first_start() is True  # the thread finds the test running and leaves
    finally:
        video_gpu._testing.release()
    assert not tests_run and not os.path.exists(video_gpu._file())


def test_a_first_test_that_breaks_never_stops_kibotos_start(gpu):
    def broken():
        raise OSError("disk full")

    _thread_runs_at_once(gpu)
    gpu.setattr(video_gpu, "run_test", broken)
    assert video_gpu.first_start() is True
    assert video_gpu._read()["testing_since"] is None and not video_gpu.overview()["on"]


def test_tests_never_start_the_first_test_for_real(gpu):
    tests_run = []
    gpu.setattr(video_gpu, "run_test", lambda: tests_run.append(1))
    assert video_gpu.first_start() is True and not tests_run  # tests/conftest.py's stub: not started


def test_kibotos_start_runs_the_first_test_check():
    import inspect

    from backend import main

    assert "video_gpu.first_start()" in inspect.getsource(main.lifespan)
