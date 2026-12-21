"""Videos' "Use the graphics chip": converting videos on the GPU, off until a test clip passes.

Off by default, also where a GPU is passed in. An administrator turns it on in Video settings, and
Kiboto first runs a test (a machine that had a GPU passed in before this setting came, and so
converted on it, runs that test once by itself at its first start: first_start). The test is the
path conversions take (video_chip.py): a 5-second clip (1280x720, 25 frames a second, made in memory
on the processor; no file is read or written), once as H.264 and once as HEVC, is decoded on the
chip with Intel Quick Sync, made smaller there (vpp_qsv, to 640x360) and converted to H.264 there
(h264_qsv), with the frames on the chip the whole way and no quiet way back to the processor. The
result is decoded again on the processor: a codec's part passes when every frame comes out, at the
new size, each one as bright as it went in (a driver that hands back black, green or missing frames
fails).

The setting turns on when at least one codec's part passed. A film of a codec that passed, with
4:2:0 frames in 8 or 10 bits, no HLG and no picture subtitle burned in, is then decoded, resized and
converted on the chip (an HDR10 film is tone mapped there too); every other film is decoded and
resized on the processor and converted with Quick Sync, which every part of the test went through.

Everything runs in Kiboto's own process with PyAV, so the test starts no program (ADR 0006); vainfo
stays in the image for a person checking the driver by hand. The chip path needs the image's own
PyAV build (packaging/pyav: FFmpeg with VA-API); with the plain PyAV wheel (a development machine)
the test fails and the setting stays off.

The answer is kept in data/video_gpu.json. A test that is still marked as running when no test runs
ended with Kiboto itself (a driver that crashed the process): the setting stays off and says so. An
answer from before this test (tested_version older than TEST_VERSION, kept on by an earlier version)
counts only once the new test passed: the first conversion that wants the chip runs it, and that
film and the ones after stay on the processor when it fails. A conversion whose chip path fails
before anything is written starts again on the processor (video_compat); one that fails part-way,
or whose Quick Sync encoder won't open, turns the setting off with the error. KIBOTO_VIDEO_HWENC=off
keeps every conversion on the processor whatever the setting says.
"""

from __future__ import annotations

import io
import logging
import os
import threading
import time
from typing import Any

from backend import media_tools
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.logging_config import one_line
from backend.services import video_chip

logger = logging.getLogger("kiboto.video_gpu")

ENCODER = "h264_qsv"  # films the chip doesn't carry the whole way are still converted with Quick Sync
TEST_VERSION = 2  # 2: the whole path on the chip (decode, resize, encode); 1 tested VA-API decoding
TEST_SECONDS = 5
TEST_FPS = 25
TEST_SIZE = (1280, 720)
TEST_OUT = (640, 360)  # the clip is made smaller on the chip, as a film for a smaller quality is
TEST_FRAMES = TEST_SECONDS * TEST_FPS
TEST_LIMIT_S = 60.0  # a test that takes longer than this has not passed, whatever it finds
LUMA_SLACK = 12  # how far a frame's brightness may drift through a conversion (of 255)
_HW_FORMATS = {"vaapi", "qsv", "cuda", "vdpau", "drm_prime", "videotoolbox"}
# the processor's encoder each codec's test clip is made with
CLIP_ENCODERS = {"h264": ("libx264", {"preset": "ultrafast"}), "hevc": ("libx265", {"preset": "ultrafast"})}
_testing = threading.Lock()  # one test at a time


class Testing(RuntimeError):
    """A test is running already."""


def gpu_errors() -> tuple[type[BaseException], ...]:
    """What a GPU decoder, filter or encoder raises when it fails: any of PyAV's errors (FFmpeg's, an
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
        data = _write(on=False, codecs=[], testing_since=None, reason="crashed", detail="")
    return data


def active() -> bool:
    data = _state()
    return bool(data.get("on")) and not forced_off() and bool(media_tools.render_nodes())


def _current(data: dict[str, Any]) -> bool:
    """Whether the kept answer is this version's test (an older one is tested again before use)."""
    return data.get("tested_version") == TEST_VERSION


def chip_codecs(run_old_test: bool = True) -> list[str]:
    """The codecs whose films are converted on the chip the whole way: those whose part of the test
    clip passed, while the setting is on; [] when it is off. An answer from an older test runs the new
    one first (once; a conversion that finds a test running stays on the processor), or counts as []
    without `run_old_test`."""
    if not active():
        return []
    if not _current(_read()):
        if not run_old_test:
            return []
        try:
            turn_on()
        except Testing:
            return []
        if not active():
            return []
    codecs = _read().get("codecs")
    return [str(c) for c in codecs if c in video_chip.CODECS] if isinstance(codecs, list) else []


def encoder() -> str:
    """ "h264_qsv" when conversions encode on the GPU (the setting is on and the test clip passed), else ""."""
    return ENCODER if chip_codecs() else ""


def overview() -> dict[str, Any]:
    """What Video settings shows: {on, decode, encode, codecs, reason, detail, tested_at, testing,
    chip, forced_off}. decode and encode are both whether the chip carries films (decoding and
    resizing them, and converting); codecs are the ones whose part passed. An answer from an older
    test shows as on, with no codecs, until the next conversion has run the new one."""
    data = _state()
    on = bool(data.get("on"))
    codecs = data.get("codecs") if _current(data) else []
    return {
        "on": on,
        "decode": on,
        "encode": on,
        "codecs": [str(c) for c in codecs] if on and isinstance(codecs, list) else [],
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
    """A conversion's GPU path failed part-way (or its encoder would not open): the setting goes off
    with the error, so the next one runs on the processor and Video settings says why."""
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
    the background, and the setting starts on only if a part passed. It runs only when there is no
    video_gpu.json yet, a render node is here and KIBOTO_VIDEO_HWENC is not off; the test writes the
    file as it starts (a crash during it leaves the crash mark), so it never runs a second time. A new
    install or a machine without /dev/dri starts off. True when the test was started."""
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
        found = {**found, "codecs": [], "reason": "too_slow"}
    on = bool(found["codecs"])
    _write(
        on=on,
        codecs=found["codecs"],
        reason="" if on else found["reason"] or "failed",
        detail=found["detail"][:200],
        tested_at=time.time(),
        tested_version=TEST_VERSION,
    )
    logger.info("Graphics chip test: films on the chip %s", ", ".join(found["codecs"]) or "none")


# --- the test --------------------------------------------------------------------------------------


def _level(i: int) -> int:
    """The brightness frame i of the test clip has (16–235, video range), changing every frame."""
    return 32 + (i * 7) % 192


def _frame(i: int):
    import av

    w, h = TEST_SIZE
    frame = av.VideoFrame(w, h, "yuv420p")
    frame.planes[0].update(bytes([_level(i)]) * frame.planes[0].buffer_size)
    for plane in frame.planes[1:]:
        plane.update(bytes([128]) * plane.buffer_size)
    frame.pts = i
    return frame


def make_clip(codec: str = "h264") -> bytes:
    """The 5-second test clip as an MP4 in memory, made on the processor (H.264 or HEVC)."""
    import av
    from av.video.stream import VideoStream

    name, options = CLIP_ENCODERS[codec]
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp4") as out:
        v = out.add_stream(name, rate=TEST_FPS)
        assert isinstance(v, VideoStream)  # CLIP_ENCODERS are video encoders
        cc = v.codec_context
        cc.width, cc.height, cc.pix_fmt = TEST_SIZE[0], TEST_SIZE[1], "yuv420p"
        cc.options = {**options, "x265-params": "log-level=none"} if name == "libx265" else dict(options)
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


def _check(frames, size: tuple[int, int] | None = None) -> str:
    """'' when the frames are the test clip's (all there, at `size`, each as bright as it went in),
    else what is wrong."""
    n = 0
    for frame in frames:
        if frame.format.name in _HW_FORMATS:
            return "the frames stay on the graphics chip"
        if size and (frame.width, frame.height) != tuple(size):
            return f"a frame came out {frame.width}x{frame.height}, not {size[0]}x{size[1]}"
        got = brightness(frame)
        if abs(got - _level(n)) > LUMA_SLACK:
            return f"frame {n} is wrong (brightness {got:.0f}, not {_level(n)})"
        n += 1
    return "" if n == TEST_FRAMES else f"{n} of {TEST_FRAMES} frames came out"


def encoder_options(quality: str, gop: str) -> dict[str, str]:
    """Quick Sync's settings for a conversion (the test uses the same): no B-frames, whose reordered
    timestamps a complete MP4 refuses, and no look-ahead, which a live stream can't wait for."""
    return {"preset": "veryfast", "global_quality": quality, "look_ahead": "0", "g": gop, "bf": "0"}


def _through_chip(data: bytes) -> bytes:
    """The clip decoded, made smaller and converted on the chip, as conversions do it (video_chip)."""
    import av

    out_buf = io.BytesIO()
    with av.open(io.BytesIO(data), "r") as src, av.open(out_buf, "w", format="mp4") as out:
        vin = src.streams.video[0]
        dec = video_chip.decoder(vin)
        picture = video_chip.ChipPicture(*TEST_OUT, tonemap=False)
        vout = video_chip.add_encoder(out, TEST_FPS, TEST_OUT, encoder_options("23", str(TEST_FPS * 2)))
        step = 90_000 // TEST_FPS
        n = 0
        for packet in src.demux(vin):
            for frame in dec.decode(packet):
                for ready in picture.push(frame, n * step):
                    for p in vout.encode(ready):
                        out.mux(p)
                n += 1
        for ready in picture.flush():
            for p in vout.encode(ready):
                out.mux(p)
        for p in vout.encode(None):
            out.mux(p)
    return out_buf.getvalue()


def _chip_test(data: bytes) -> str:
    import av

    with av.open(io.BytesIO(_through_chip(data)), "r") as back:
        return _check(back.decode(video=0), TEST_OUT)


def _part(codec: str) -> str:
    """'' when the codec's part passed, else why not; any error a driver raises counts as failing."""
    try:
        return _chip_test(make_clip(codec))
    except gpu_errors() as e:  # each is a failed test, never an error of the page
        return one_line(e) or type(e).__name__


def run_test() -> dict[str, Any]:
    """{codecs, reason, detail, seconds}: the codecs whose clip went through this machine's chip."""
    began = time.monotonic()
    why = {codec: _part(codec) for codec in video_chip.CODECS}
    passed = [codec for codec, said in why.items() if not said]
    return {
        "codecs": passed,
        "reason": "" if passed else "failed",
        "detail": "; ".join(f"{codec}: {said}" for codec, said in why.items() if said),
        "seconds": time.monotonic() - began,
    }
