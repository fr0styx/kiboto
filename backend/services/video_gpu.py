"""Videos' "Use the graphics chip": converting videos on the GPU, off until a test clip passes.

Off by default, also where a GPU is passed in. An administrator turns it on in Video settings, and
Kiboto first runs a test (a machine that had a GPU passed in before this setting came, and so
converted on it, runs that test once by itself at its first start: first_start): a 5-second clip (1280x720, 25 frames a second, made in memory on the
processor with libx264; no file is read or written) goes through the two jobs the GPU can take over,
each on the GPU alone, with no quiet way back to the processor:

- decoding through VA-API (PyAV's hardware decoding), whose frames must come back readable by the
  processor's scaler, which sizes them and tone maps HDR films;
- converting to H.264 with Intel Quick Sync (h264_qsv), whose result is decoded again on the
  processor.

Each part passes when every frame comes out and each one's brightness matches what went in (a
driver that hands back black, green or missing frames fails). The setting turns on only when at
least one part passed, and conversions then use the part (or both) that did; the rest stays on the
processor. Everything runs in Kiboto's own process with PyAV, so the test starts no program (ADR
0006); vainfo stays in the image for a person checking the driver by hand.

The answer is kept in data/video_gpu.json. A test that is still marked as running when no test runs
ended with Kiboto itself (a driver that crashed the process): the setting stays off and says so. A
conversion whose GPU encoder fails turns the setting off with the error, and conversions go on on
the processor (video_compat retries one that had not started). KIBOTO_VIDEO_HWENC=off keeps every
conversion on the processor whatever the setting says.
"""

from __future__ import annotations

import io
import logging
import os
import threading
import time
from fractions import Fraction
from typing import Any

from backend import media_tools
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.logging_config import one_line

logger = logging.getLogger("kiboto.video_gpu")

DECODER = "vaapi"
ENCODER = "h264_qsv"
TEST_SECONDS = 5
TEST_FPS = 25
TEST_SIZE = (1280, 720)
TEST_FRAMES = TEST_SECONDS * TEST_FPS
TEST_LIMIT_S = 60.0  # a test that takes longer than this has not passed, whatever it finds
LUMA_SLACK = 12  # how far a frame's brightness may drift through a conversion (of 255)
_HW_FORMATS = {"vaapi", "qsv", "cuda", "vdpau", "drm_prime", "videotoolbox"}
_testing = threading.Lock()  # one test at a time


class Testing(RuntimeError):
    """A test is running already."""


def gpu_errors() -> tuple[type[BaseException], ...]:
    """What a GPU decoder or encoder raises when it fails: any of PyAV's errors (FFmpeg's, an
    unknown codec, a device that won't open) and the plain ones it raises beside them."""
    from av.error import FFmpegError

    return (FFmpegError, OSError, ValueError, TypeError, RuntimeError, LookupError)


def _file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "video_gpu.json")


def _read() -> dict[str, Any]:
    data = read_json(_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def _write(**changes: Any) -> dict[str, Any]:
    with locked_json(_file()):
        data = {**_read(), **changes}
        atomic_write_json(_file(), data)
    return data


def forced_off() -> bool:
    """KIBOTO_VIDEO_HWENC=off: conversions stay on the processor whatever the setting says."""
    from backend import config

    return config.SETTINGS.video_hwenc == "off"


def chip() -> dict[str, Any]:
    """Whether a GPU is passed in (a render node in /dev/dri) and which VA-API drivers are installed."""
    return {"present": bool(media_tools.render_nodes()), "drivers": media_tools.vaapi_drivers()}


def _state() -> dict[str, Any]:
    """The kept answer; a test marked as running while none runs here ended with Kiboto itself."""
    data = _read()
    if data.get("testing_since") and not _testing.locked():
        data = _write(on=False, decode=False, encode=False, testing_since=None, reason="crashed", detail="")
    return data


def active() -> bool:
    data = _state()
    return bool(data.get("on")) and not forced_off() and bool(media_tools.render_nodes())


def decoder() -> str:
    """ "vaapi" when conversions decode on the GPU (the setting is on and decoding passed), else ""."""
    return DECODER if active() and _read().get("decode") else ""


def encoder() -> str:
    """ "h264_qsv" when conversions encode on the GPU (the setting is on and encoding passed), else ""."""
    return ENCODER if active() and _read().get("encode") else ""


def overview() -> dict[str, Any]:
    """What Video settings shows: {on, decode, encode, reason, detail, tested_at, testing, chip, forced_off}."""
    data = _state()
    return {
        "on": bool(data.get("on")),
        "decode": bool(data.get("decode")),
        "encode": bool(data.get("encode")),
        "reason": str(data.get("reason") or ""),
        "detail": str(data.get("detail") or ""),
        "tested_at": data.get("tested_at"),
        "testing": _testing.locked(),
        "chip": chip(),
        "forced_off": forced_off(),
    }


def turn_off() -> dict[str, Any]:
    """Turns it off; raises Testing while a test runs, whose end would turn it on again."""
    if _testing.locked():
        raise Testing("A test is running")
    _write(on=False, reason="", detail="")
    return overview()


def stop_after_error(err: object) -> None:
    """A conversion's GPU encoder failed: the setting goes off with the error, so the next one runs
    on the processor and Video settings says why."""
    if _read().get("on"):
        logger.warning("Videos stop using the graphics chip after an error: %s", one_line(err))
        _write(on=False, reason="stopped", detail=one_line(err)[:200])


def turn_on(limit: float = TEST_LIMIT_S) -> dict[str, Any]:
    """Runs the test and turns the setting on when a part of it passed; raises Testing while one runs."""
    if not _testing.acquire(blocking=False):
        raise Testing("A test is running already")
    try:
        _test_and_keep(limit)
    finally:
        _testing.release()
    return overview()


def first_start() -> bool:
    """The first start after the update that brought this setting: a machine with a GPU passed in
    converted on it before (Quick Sync whenever /dev/dri was there), so the test clip runs once in
    the background, and the setting starts on only if a part passed, using only the parts that did.
    It runs only when there is no video_gpu.json yet, a render node is here and KIBOTO_VIDEO_HWENC is
    not off; the test writes the file as it starts (a crash during it leaves the crash mark), so it
    never runs a second time. A new install or a machine without /dev/dri starts off. True when the
    test was started."""
    try:
        if os.path.exists(_file()) or forced_off() or not media_tools.render_nodes():
            return False
    except OSError:
        return False
    threading.Thread(target=_first_test, name="VideoGpuFirstTest", daemon=True).start()
    return True


def _first_test() -> None:
    try:
        turn_on()
    except Testing:  # an administrator started one first: that one's answer counts
        return
    except gpu_errors():  # a background thread: what broke is logged, Kiboto starts on
        logger.warning("The first test of the graphics chip did not finish", exc_info=True)


def _test_and_keep(limit: float) -> None:
    if forced_off() or not media_tools.render_nodes():
        _write(on=False, reason="forced_off" if forced_off() else "no_chip", detail="")
        return
    _write(testing_since=time.time())
    try:
        found = run_test()
    finally:
        _write(testing_since=None)  # also when the test itself broke: only a crash leaves it
    if found["seconds"] > limit:
        found = {**found, "decode": False, "encode": False, "reason": "too_slow"}
    on = bool(found["decode"] or found["encode"])
    _write(
        on=on,
        decode=found["decode"],
        encode=found["encode"],
        reason="" if on else found["reason"] or "failed",
        detail=found["detail"][:200],
        tested_at=time.time(),
    )
    logger.info("Graphics chip test: decoding %s, converting %s", found["decode"], found["encode"])


# --- the test --------------------------------------------------------------------------------------


def _level(i: int) -> int:
    """The brightness frame i of the test clip has (16–235, video range), changing every frame."""
    return 32 + (i * 7) % 192


def _frame(i: int, pix: str = "yuv420p"):
    import av

    w, h = TEST_SIZE
    frame = av.VideoFrame(w, h, "yuv420p")
    frame.planes[0].update(bytes([_level(i)]) * frame.planes[0].buffer_size)
    for plane in frame.planes[1:]:
        plane.update(bytes([128]) * plane.buffer_size)
    frame = frame if pix == "yuv420p" else frame.reformat(format=pix)
    frame.pts = i
    return frame


def make_clip() -> bytes:
    """The 5-second test clip as an MP4 in memory, made on the processor."""
    import av

    buf = io.BytesIO()
    with av.open(buf, "w", format="mp4") as out:
        v = out.add_stream("libx264", rate=TEST_FPS)
        v.width, v.height, v.pix_fmt = TEST_SIZE[0], TEST_SIZE[1], "yuv420p"
        v.options = {"preset": "ultrafast"}
        for i in range(TEST_FRAMES):
            for p in v.encode(_frame(i)):
                out.mux(p)
        for p in v.encode():
            out.mux(p)
    return buf.getvalue()


def brightness(frame) -> float:
    """A frame's mean brightness (its Y plane, scaled down to 16x16)."""
    small = frame.reformat(16, 16, "yuv420p")
    plane = small.planes[0]
    raw = bytes(plane)
    values = [raw[r * plane.line_size + c] for r in range(16) for c in range(16)]
    return sum(values) / len(values)


def _check(frames) -> str:
    """'' when the frames are the test clip's (all there, each as bright as it went in), else what is wrong."""
    n = 0
    for frame in frames:
        if frame.format.name in _HW_FORMATS:
            return "the frames stay on the graphics chip"
        got = brightness(frame)
        if abs(got - _level(n)) > LUMA_SLACK:
            return f"frame {n} is wrong (brightness {got:.0f}, not {_level(n)})"
        n += 1
    return "" if n == TEST_FRAMES else f"{n} of {TEST_FRAMES} frames came out"


def _open_on_gpu(data: bytes):
    """The clip opened for decoding on the GPU only (no software fallback)."""
    import av
    from av.codec.hwaccel import HWAccel

    return av.open(io.BytesIO(data), "r", hwaccel=HWAccel(device_type=DECODER, allow_software_fallback=False))


def _decode_test(data: bytes) -> str:
    with _open_on_gpu(data) as src:
        return _check(src.decode(video=0))


def encoder_options(quality: str, gop: str) -> dict[str, object]:
    """Quick Sync's settings for a conversion (the test uses the same): no B-frames, whose reordered
    timestamps a complete MP4 refuses, and no look-ahead, which a live stream can't wait for."""
    return {"preset": "veryfast", "global_quality": quality, "look_ahead": "0", "g": gop, "bf": "0"}


def _encode_test(data: bytes) -> str:
    import av

    out_buf = io.BytesIO()
    with av.open(io.BytesIO(data), "r") as src, av.open(out_buf, "w", format="mp4") as out:
        v = out.add_stream(ENCODER, rate=TEST_FPS)
        v.width, v.height, v.pix_fmt = TEST_SIZE[0], TEST_SIZE[1], "nv12"
        v.codec_context.time_base = Fraction(1, TEST_FPS)
        v.options = encoder_options("23", str(TEST_FPS * 2))
        for i, frame in enumerate(src.decode(video=0)):
            ready = frame.reformat(format="nv12")
            ready.pts, ready.time_base = i, Fraction(1, TEST_FPS)
            for p in v.encode(ready):
                out.mux(p)
        for p in v.encode():
            out.mux(p)
    out_buf.seek(0)
    with av.open(out_buf, "r") as back:
        return _check(back.decode(video=0))


def _part(test, data: bytes) -> str:
    """'' when the part passed, else why not; any error a driver raises counts as failing."""
    try:
        return test(data)
    except gpu_errors() as e:  # each is a failed test, never an error of the page
        return one_line(e) or type(e).__name__


def run_test() -> dict[str, Any]:
    """{decode, encode, reason, detail, seconds} for the 5-second clip on this machine's GPU."""
    began = time.monotonic()
    try:
        data = make_clip()
    except gpu_errors() as e:  # PyAV without libx264 (never in the image): nothing to test with
        return {"decode": False, "encode": False, "reason": "failed", "detail": one_line(e), "seconds": 0.0}
    why_decode = _part(_decode_test, data)
    why_encode = _part(_encode_test, data)
    detail = "; ".join(f"{name}: {why}" for name, why in (("decoding", why_decode), ("converting", why_encode)) if why)
    return {
        "decode": not why_decode,
        "encode": not why_encode,
        "reason": "" if not (why_decode and why_encode) else "failed",
        "detail": detail,
        "seconds": time.monotonic() - began,
    }
