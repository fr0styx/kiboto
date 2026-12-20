"""Videos' "Use the graphics chip" (vidcv-e): off by default, on only after a 5-second test clip
passes on the GPU, the part that passed is what conversions use, and any GPU error ends on the CPU.

There is no GPU here: the VA-API decoder is stood in for by PyAV's own (CPU) decoder and the Quick
Sync encoder by libx264, so the whole test runs for real; a driver that fails is an encoder name
no FFmpeg has, or a decoder that hands back the wrong frames."""

import io
import os
import shutil
import uuid

import av
import pytest

from backend import config, media_tools
from backend.services import video_compat, video_gpu, video_pipeline
from tests.media_samples import make_mkv

GPU = ["/dev/dri/renderD128"]


@pytest.fixture()
def gpu(monkeypatch, tmp_path):
    """A GPU passed in (no hardware is read), the setting's file in a data folder of the test's own,
    and no test's choice of encoder or decoder left over."""
    import dataclasses

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR)
    monkeypatch.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="auto"))
    monkeypatch.setattr(media_tools, "render_nodes", lambda: list(GPU))
    monkeypatch.setattr(media_tools, "vaapi_drivers", lambda: ["iHD"])
    monkeypatch.setattr(video_compat, "_encoder_choice", {})
    monkeypatch.setattr(video_pipeline, "_hw_state", {})
    monkeypatch.setattr(video_gpu, "_testing", __import__("threading").Lock())
    monkeypatch.setattr(video_gpu, "_device", _no_chip)  # the resizing part never opens a real chip
    return monkeypatch


def _no_chip(device):
    raise ValueError(f"no {device} device in tests")


def _cpu_decoder(data, **_kw):
    return av.open(io.BytesIO(data))


def _works(mp):
    """The GPU stood in for by the CPU: both parts of the test pass."""
    mp.setattr(video_gpu, "_open_on_gpu", _cpu_decoder)
    mp.setattr(video_gpu, "ENCODER", "libx264")


def _black_clip():
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp4") as out:
        v = out.add_stream("libx264", rate=video_gpu.TEST_FPS)
        v.width, v.height, v.pix_fmt = 64, 36, "yuv420p"
        for i in range(video_gpu.TEST_FRAMES):
            f = av.VideoFrame(64, 36, "yuv420p")
            f.planes[0].update(bytes([16]) * f.planes[0].buffer_size)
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
    assert (o["on"], o["decode"], o["encode"], o["reason"], o["testing"]) == (False, False, False, "", False)
    assert o["chip"] == {"present": True, "drivers": ["iHD"]} and o["forced_off"] is False
    assert video_compat.pick_encoder() == "libx264" and video_pipeline.hw_decoder() is None
    assert video_compat.capabilities()["encoder"] == "libx264"


def test_turning_it_on_runs_the_five_second_clip_and_uses_what_passed(gpu):
    _works(gpu)
    o = video_gpu.turn_on()
    assert (o["on"], o["decode"], o["encode"], o["reason"], o["detail"]) == (True, True, True, "", "")
    assert o["tested_at"] and video_gpu._read().get("testing_since") is None
    assert video_pipeline.hw_decoder() == "vaapi" and video_gpu.encoder() == "libx264"
    gpu.setattr(video_gpu, "ENCODER", "h264_qsv")
    assert video_compat.pick_encoder() == "h264_qsv"
    off = video_gpu.turn_off()
    assert off["on"] is False and video_compat.pick_encoder() == "libx264" and video_pipeline.hw_decoder() is None


def test_the_clip_is_five_seconds_and_every_frame_is_checked(gpu):
    data = video_gpu.make_clip()
    with av.open(io.BytesIO(data)) as src:
        stream = src.streams.video[0]
        assert (stream.codec_context.width, stream.codec_context.height) == video_gpu.TEST_SIZE
        assert video_gpu._check(src.decode(video=0)) == ""
    with av.open(io.BytesIO(data)) as src:  # one frame short
        frames = list(src.decode(video=0))[:-1]
    assert video_gpu._check(frames) == f"{video_gpu.TEST_FRAMES - 1} of {video_gpu.TEST_FRAMES} frames came out"


def test_a_driver_that_hands_back_wrong_frames_or_no_encoder_fails_and_it_stays_off(gpu):
    black = _black_clip()
    gpu.setattr(video_gpu, "_open_on_gpu", lambda data, **_kw: av.open(io.BytesIO(black)))
    gpu.setattr(video_gpu, "ENCODER", "kiboto_no_such_encoder")
    o = video_gpu.turn_on()
    assert (o["on"], o["decode"], o["encode"], o["reason"]) == (False, False, False, "failed")
    assert o["detail"].startswith("decoding: frame 0 is wrong") and "converting:" in o["detail"]
    assert video_compat.pick_encoder() == "libx264" and video_pipeline.hw_decoder() is None


def test_frames_left_on_the_gpu_fail_the_decoding_part(gpu):
    class Format:
        name = "vaapi"

    class Frame:
        format = Format()

    assert video_gpu._check([Frame()]) == "the frames stay on the graphics chip"


def test_only_decoding_passing_turns_it_on_for_decoding_alone(gpu):
    gpu.setattr(video_gpu, "_open_on_gpu", _cpu_decoder)
    gpu.setattr(video_gpu, "ENCODER", "kiboto_no_such_encoder")
    o = video_gpu.turn_on()
    assert (o["on"], o["decode"], o["encode"], o["reason"]) == (True, True, False, "")
    assert o["detail"].startswith("converting:")
    assert video_pipeline.hw_decoder() == "vaapi" and video_compat.pick_encoder() == "libx264"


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
    assert video_gpu.encoder() == "" and video_gpu.decoder() == ""
    gpu.setattr(config, "SETTINGS", dataclasses.replace(config.SETTINGS, video_hwenc="auto"))
    gpu.setattr(media_tools, "render_nodes", lambda: [])  # the GPU was taken out of the container
    assert video_gpu.encoder() == "" and video_gpu.decoder() == ""


def test_a_test_slower_than_its_limit_has_not_passed(gpu):
    _works(gpu)
    o = video_gpu.turn_on(limit=0.0)
    assert (o["on"], o["decode"], o["encode"], o["reason"]) == (False, False, False, "too_slow")


def test_a_test_that_ended_with_kiboto_leaves_it_off_and_says_so(gpu):
    video_gpu._write(on=True, decode=True, encode=True, testing_since=1.0)
    o = video_gpu.overview()
    assert (o["on"], o["decode"], o["reason"]) == (False, False, "crashed")
    assert video_gpu._read()["testing_since"] is None


def test_a_test_that_breaks_clears_its_mark(gpu):
    def broken():
        raise OSError("disk full")

    gpu.setattr(video_gpu, "run_test", broken)
    with pytest.raises(OSError):
        video_gpu.turn_on()
    assert video_gpu._read()["testing_since"] is None and video_gpu.overview()["reason"] != "crashed"


def test_without_libx264_the_test_fails_plainly(gpu):
    def no_clip():
        raise RuntimeError("no libx264")

    gpu.setattr(video_gpu, "make_clip", no_clip)
    found = video_gpu.run_test()
    assert (found["decode"], found["encode"], found["reason"]) == (False, False, "failed")
    assert "no libx264" in found["detail"]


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


@pytest.fixture()
def clip():
    folder = os.path.join(os.environ["POOL_PATH"], f"vgpu-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    yield make_mkv(os.path.join(folder, "film.mkv"), seconds=1)
    shutil.rmtree(folder, ignore_errors=True)


def test_a_gpu_encoder_that_will_not_open_converts_on_the_cpu_and_turns_the_gpu_off(gpu, clip, tmp_path):
    gpu.setattr(video_gpu, "ENCODER", "kiboto_no_such_encoder")
    video_gpu._write(on=True, decode=False, encode=True)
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

    video_gpu._write(on=True, encode=True)
    out = object.__new__(video_compat._VideoOut)
    out.vout, out.out, out.codec = Broken(), None, "h264_qsv"
    with pytest.raises(RuntimeError, match="device lost"):
        out._encode(None)
    assert video_gpu.overview()["reason"] == "stopped"
    video_gpu._write(on=True, reason="")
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


def test_the_api_turns_it_on_after_the_test_and_off_again(client, auth_headers, gpu):
    _works(gpu)
    r = client.put("/api/videos/gpu", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200 and (r.json()["on"], r.json()["decode"], r.json()["encode"]) == (True, True, True)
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
    assert (o["on"], o["decode"], o["encode"], o["reason"]) == (True, True, True, "")
    assert video_gpu.first_start() is False and len(started) == 1  # never a second time
    video_gpu.turn_off()
    assert video_gpu.first_start() is False and len(started) == 1  # turned off by hand: stays off


def test_the_first_start_uses_only_the_parts_that_passed(gpu):
    gpu.setattr(video_gpu, "_open_on_gpu", _cpu_decoder)
    gpu.setattr(video_gpu, "ENCODER", "kiboto_no_such_encoder")
    _thread_runs_at_once(gpu)
    assert video_gpu.first_start() is True
    assert video_pipeline.hw_decoder() == "vaapi" and video_compat.pick_encoder() == "libx264"


def test_a_first_test_that_fails_leaves_it_off_with_the_reason_and_is_not_run_again(gpu):
    gpu.setattr(video_gpu, "ENCODER", "kiboto_no_such_encoder")
    gpu.setattr(video_gpu, "_open_on_gpu", lambda data, **_kw: av.open(io.BytesIO(_black_clip())))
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
