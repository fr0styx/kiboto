"""
Videos converted for browsers that can't play the original.

iPhones record HEVC (H.265), which Safari and some Chrome/Edge builds play but
Firefox and many Windows and Linux browsers don't; MKV/AVI files and AC-3/DTS/PCM
audio have the same problem. When the browser plays the video but not the audio or
the container, the video is copied as it is and only the audio becomes AAC (COPY);
otherwise the video becomes H.264 too (FULL), at the chosen quality (720p unless asked),
with Intel Quick Sync when Videos' "Use the graphics chip" is on and its test clip passed
(video_gpu.py), else libx264 "veryfast"; a Quick Sync error turns that setting off and the
conversion goes on on the CPU. With the setting on, a film the chip can carry the whole way is
decoded, resized and converted there with its frames never leaving it (video_chip.py): the H.264
encoder then opens with the first frame, so the sound is held back until it has, and a failure
before anything is written starts that film again with its frames on the processor.
The pieces (audio track choice, 5.1, HDR tone mapping, burned-in picture subtitles,
hardware decoding) are in video_pipeline.py.

A clip is converted once into data/cache/video as a complete MP4, which the browser
buffers and seeks like any file: clips up to two minutes on the spot, longer ones in
the background while the first viewing streams live as fragmented MP4 (the viewer
restarts that stream to seek). A video inside an open encrypted folder is never kept: it
always streams live, so no readable copy is left on the system disk (NSEC-3).

At most two live conversions run at once, and kept copies made in the background have a
slot of their own. A viewer that seeks replaces its own stream: the old one is stopped
and its slot handed over, so a seek never finds the server busy with the stream it leaves.
A group of viewers (the host and guests of one Watch together session) has one live conversion
at most: the one viewer holding it keeps it while it runs, and the others are told it is taken
(Taken), so a session never takes both slots from the household. The host's own stream leads:
it takes the group's conversion over from a guest.
"""

import logging
import os
import queue
import threading
import time
from collections.abc import Callable, Iterator
from fractions import Fraction
from typing import Any

from backend.logging_config import one_line
from backend.services import media_info, video_chip, video_gpu
from backend.services.video_pipeline import (
    COPY,
    FULL,
    QUALITY_CRF,
    QUALITY_QSV,
    AudioEncoder,
    Burner,
    Options,
    Picture,
    base_time,
    hdr_transfer,
    open_source,
    options,
    pick_audio,
    pick_burn,
    scaled,
)

logger = logging.getLogger("kiboto.video_compat")

__all__ = ["COPY", "FULL", "Busy", "Options", "Taken", "options"]

MAX_LIVE = 2
_slots = threading.BoundedSemaphore(MAX_LIVE)  # live streams and conversions someone waits for
_background = threading.BoundedSemaphore(1)  # kept copies made in the background
# tests only: {"codec": "libx264"} keeps encoding on the CPU (and the picture there); {"chip": ["h264"]}
# the codecs a test sends through video_chip's path (with its stand-in kit)
_encoder_choice: dict[str, Any] = {}
SLOT_WAIT_S = 2.0  # a new stream waits this long for a slot before the server says it is busy
HANDOVER_WAIT_S = 6.0  # how long a viewer's new stream waits for its old one to stop
RETRY_AFTER_S = 5
SINK_IDLE_S = 1800.0  # a stream nobody reads for this long stops and frees its slot
MAX_HELD = 2048  # sound packets (about 40 s) held back while the chip's encoder waits for its first frame
_viewers: dict[str, "LiveStream"] = {}
_viewers_lock = threading.Lock()
_groups: dict[str, "LiveStream"] = {}  # a group's one live conversion, while it runs


def pick_encoder() -> str:
    """h264_qsv (Intel Quick Sync) when Videos' "Use the graphics chip" is on and converting passed
    its test clip (video_gpu.py), else libx264. _encoder_choice["codec"] is a test's own choice.

    Quick Sync converted a 1080p iPhone clip at about 11x real time against 5x for libx264, and
    leaves the CPU free. KIBOTO_VIDEO_HWENC=off keeps it on the CPU whatever the setting says.
    """
    if "codec" in _encoder_choice:
        return _encoder_choice["codec"]
    from backend.services import video_gpu

    return video_gpu.encoder() or "libx264"


def chip_codecs(run_old_test: bool = True) -> list[str]:
    """The codecs whose films are converted on the chip the whole way (video_gpu.chip_codecs); a test
    that picks the encoder keeps the picture on the processor, and _encoder_choice["chip"] is a test's
    own list."""
    if "chip" in _encoder_choice:
        return list(_encoder_choice["chip"])
    if "codec" in _encoder_choice:
        return []
    return video_gpu.chip_codecs(run_old_test)


class GpuEncoderFailed(RuntimeError):
    """The GPU encoder would not open: the conversion starts again on the CPU."""


class ChipFailed(RuntimeError):
    """The chip path failed before anything was written: the film starts again on the processor."""


def capabilities() -> dict[str, object]:
    """What this machine's conversions can use, for the viewer and the support bundle (it never runs
    the graphics chip's test)."""
    on_chip = chip_codecs(run_old_test=False)
    encoder = _encoder_choice.get("codec") or (video_gpu.ENCODER if on_chip else "libx264")
    return {"encoder": encoder, "decoder": "qsv" if on_chip else "cpu", "tone_mapping": "lut3d-hable"}


class Busy(RuntimeError):
    retry_after = RETRY_AFTER_S


class Taken(RuntimeError):
    """Another viewer of the same group holds the group's one live conversion."""


class _Sink:
    """File-like object the MP4 muxer writes into; hands chunks to the HTTP response."""

    def __init__(self, q: "queue.Queue[bytes | None]", stop: threading.Event):
        self.q = q
        self.stop = stop

    def write(self, data) -> int:
        chunk = bytes(data)
        give_up = time.monotonic() + SINK_IDLE_S
        while True:
            if self.stop.is_set():
                raise BrokenPipeError("client went away")
            try:
                self.q.put(chunk, timeout=0.5)
                return len(data)
            except queue.Full:
                if time.monotonic() >= give_up:  # nobody reads it: a response that never started
                    raise BrokenPipeError("nobody reads the stream") from None

    def flush(self) -> None:
        return None


class _VideoOut:
    """The video track: copied packet by packet (COPY) or re-encoded to H.264 (FULL), with the frames
    on the processor or, for a film the graphics chip carries the whole way, on the chip (chip_ok)."""

    def __init__(
        self,
        out,
        vin,
        path: str,
        opts: Options,
        on_origin: Callable[[float], None] | None = None,
        chip_ok: bool = False,
    ):
        self.out, self.vin, self.mode = out, vin, opts.mode
        self.origin: float | None = None  # COPY: the source time the output starts at
        self.on_origin = on_origin
        self.last_pts = -1
        self.wrote = False  # anything muxed: from then on the output can't start again
        self.chip: Any = None  # the chip's decoder, while this film's picture stays on the chip
        if self.mode == COPY:
            self.vout = out.add_stream_from_template(vin)  # codec and its side data (rotation) kept
            if vin.codec_context.name == "hevc":
                self.vout.codec_tag = "hvc1"  # the tag browsers want for HEVC in MP4
            return
        fps = vin.average_rate or Fraction(30, 1)
        self.w, self.h = scaled(vin.codec_context.width, vin.codec_context.height, opts.quality)
        self.burner: Burner | None = None
        gop = str(max(12, int(round(float(fps)) * 2)))
        if chip_ok and self._on_chip(vin, opts):
            self.codec, self.pix = video_chip.KIT.encoder, video_chip.KIT.pix
            self.picture: Any = video_chip.ChipPicture(self.w, self.h, tonemap=hdr_transfer(vin) == "pq")
            options = video_gpu.encoder_options(QUALITY_QSV[opts.quality], gop)
            try:
                self.vout = video_chip.add_encoder(out, fps, (self.w, self.h), options)
            except video_gpu.gpu_errors() as e:
                raise ChipFailed(one_line(e)) from e
            self._keep_rotation(path)  # opened with its first frame
            return
        codec = self.codec = pick_encoder()
        self.pix = "nv12" if codec == "h264_qsv" else "yuv420p"
        self.picture = Picture(self.w, self.h, self.pix, hdr_transfer(vin))
        try:
            self.vout = self._encoder(out, codec, fps, gop, path, opts)
        except video_gpu.gpu_errors() as e:
            if codec == "libx264":
                raise
            _gpu_failed(e)
            raise GpuEncoderFailed(str(e)) from e

    def _on_chip(self, vin, opts: Options) -> bool:
        """Whether this film's picture stays on the chip: its decoder when the chip carries it."""
        codecs = chip_codecs()
        if not codecs:
            return False
        cc = vin.codec_context
        why = video_chip.why_not(cc.name, cc.pix_fmt or "", hdr_transfer(vin), opts.burn is not None, codecs)
        if why:
            logger.info("This film's frames stay on the processor: %s", why)
            return False
        try:
            self.chip = video_chip.decoder(vin)
        except video_gpu.gpu_errors() as e:
            raise ChipFailed(one_line(e)) from e
        return True

    def _encoder(self, out, codec: str, fps, gop: str, path: str, opts: Options):
        from av.video.stream import VideoStream

        vout = out.add_stream(codec, rate=fps)
        if not isinstance(vout, VideoStream):
            raise TypeError(f"{codec} is not a video encoder")
        cc = vout.codec_context
        cc.width, cc.height, cc.pix_fmt = self.w, self.h, self.pix
        cc.time_base = Fraction(1, 90_000)
        self.vout = vout
        self._keep_rotation(path)
        if codec == "h264_qsv":
            cc.options = dict(video_gpu.encoder_options(QUALITY_QSV[opts.quality], gop))
        else:
            cc.options = {"preset": "veryfast", "crf": QUALITY_CRF[opts.quality], "g": gop}
        # opened now, before any packet: the audio may be written first, and a complete MP4's
        # header needs the video encoder's settings by then
        cc.open()
        return vout

    def _keep_rotation(self, path: str) -> None:
        # Keep the display rotation (iPhone portrait clips). It must be set before the
        # first packet is written, which may be audio, so take it from the file's details.
        rot = int((((media_info.probe(path) or {}).get("video") or {}).get("rotation")) or 0)
        if rot:
            try:
                self.vout.set_display_rotation(rot)
            except Exception:
                logger.debug("Could not keep the rotation", exc_info=True)

    def mux(self, packet) -> None:
        """Writes a packet (the video's or the sound's) into the output."""
        self.wrote = True
        self.out.mux(packet)

    def ready(self) -> bool:
        """Whether sound may be written: the chip's encoder opens with its first frame, and the
        output's header needs it open (the processor's is open from the start)."""
        return self.chip is None or self.vout.codec_context.is_open

    def _chip_failed(self, err: BaseException) -> None:
        """An error on the chip: before anything is written the film starts again on the processor
        (ChipFailed); part-way the setting turns off with the error and the caller raises it."""
        if not self.wrote:
            raise ChipFailed(one_line(err) or type(err).__name__) from err
        _gpu_failed(err)

    def _encode(self, frame) -> None:
        """Encodes a frame (None: the rest) into the file; a GPU encoder's error turns the GPU off."""
        try:
            packets = self.vout.encode(frame)
        except video_gpu.gpu_errors() as e:
            if self.chip is not None:
                self._chip_failed(e)
            elif self.codec != "libx264":
                _gpu_failed(e)
            raise
        for p in packets:
            self.mux(p)

    def _decode(self, packet) -> list:
        """The packet's frames: from the chip's decoder (a damaged packet part-way is skipped, as the
        processor's decoder hides one), else the processor's."""
        if self.chip is None:
            return packet.decode()
        from av.error import InvalidDataError

        try:
            return self.chip.decode(packet)
        except InvalidDataError as e:
            if not self.wrote:
                self._chip_failed(e)
            logger.debug("A damaged packet was skipped: %s", one_line(e))
            return []
        except video_gpu.gpu_errors() as e:
            self._chip_failed(e)
            raise

    def _on_the_chip(self, step: Callable[[], list]) -> None:
        """Encodes what a step of the chip's picture gives back (an error there as _chip_failed says)."""
        try:
            frames = step()
        except video_gpu.gpu_errors() as e:
            self._chip_failed(e)
            raise
        for ready in frames:
            self._encode(ready)

    def packet(self, packet, start: float) -> None:
        """`start`: the source time (on the file's own clock) the output begins at."""
        if self.mode == COPY:
            self._copy(packet, start)
            return
        import av

        for frame in self._decode(packet):
            if not isinstance(frame, av.VideoFrame) or (frame.time is not None and frame.time < start):
                continue
            t = (frame.time or start) - start
            # Timestamps from the stream's start point, always increasing
            self.last_pts = pts = max(self.last_pts + 1, int(round(max(0.0, t) * 90_000)))
            if self.chip is not None:
                self._on_the_chip(lambda f=frame, at=pts: self.picture.push(f, at))
                continue
            ready = self.picture.convert(frame)
            if self.burner is not None:
                ready = self.burner.draw(ready, t + start - self.burner.base, self.pix)
            ready.pts, ready.time_base = pts, Fraction(1, 90_000)
            self._encode(ready)

    def _copy(self, packet, start: float) -> None:
        stamp = packet.dts if packet.dts is not None else packet.pts
        if stamp is None:
            return  # the demuxer's flush packet
        if self.origin is None:
            self.origin = float(stamp * packet.time_base)  # the keyframe a seek landed on
            if self.on_origin:
                self.on_origin(self.origin)
        shift = int(round(self.origin / packet.time_base))
        packet.pts = None if packet.pts is None else packet.pts - shift
        packet.dts = None if packet.dts is None else packet.dts - shift
        packet.stream = self.vout
        self.mux(packet)

    def start_time(self, start: float) -> float | None:
        """Where the audio is measured from: the requested second (FULL) or the keyframe (COPY)."""
        return start if self.mode == FULL else self.origin

    def flush(self) -> None:
        if self.mode != FULL:
            return
        if self.chip is not None:
            self._on_the_chip(self.picture.flush)  # what the graph still holds
            if not self.ready():  # no picture came from the chip at all
                self._chip_failed(RuntimeError("no picture came from the graphics chip"))
        self._encode(None)


class _AudioOut:
    """The audio track as AAC (PCM, AC-3, DTS and the like don't play in browsers); its packets wait
    while the video can't be written yet (the chip's encoder before its first frame)."""

    def __init__(self, video: _VideoOut, ain, channels: int = 2, night: bool = False):
        self.video = video
        self.encoder = AudioEncoder(video.out, ain, channels, night)
        self.held: list = []

    def _mux(self, packet) -> None:
        self.held.append(packet)
        if not self._release() and len(self.held) > MAX_HELD:
            raise ChipFailed("the picture did not start on the graphics chip")

    def _release(self) -> bool:
        """Writes the packets held back once the video can be written; False while it can't."""
        if not self.video.ready():
            return False
        held, self.held = self.held, []
        for p in held:
            self.video.mux(p)
        return True

    def packet(self, packet, origin: float | None) -> None:
        import av

        if origin is None:
            return  # COPY: not until the video's first keyframe says where the output starts
        for frame in packet.decode():
            if not isinstance(frame, av.AudioFrame) or (frame.time is not None and frame.time < origin):
                continue
            for p in self.encoder.frames(frame, origin):
                self._mux(p)

    def flush(self) -> None:
        for p in self.encoder.flush():
            self._mux(p)
        self._release()


def _convert(
    path: str,
    start: float,
    sink,
    mode: str | Options = FULL,
    fragmented: bool = True,
    on_origin: Callable[[float], None] | None = None,
    stop: Any = None,
) -> None:
    """Writes the converted video to `sink`: a _Sink for a live fragmented stream from `start`,
    or a file name for a complete MP4 with its index at the front (the cache). `on_origin` hears
    where the output really starts, in seconds from the file's start (COPY lands on a keyframe).
    The conversion ends early once `stop.is_set()` (a live sink's own stop, unless one is given).
    When the chip's path fails or the GPU encoder won't open, nothing is written yet: it starts
    again with the frames on the processor (and, after the encoder, on the CPU's encoder)."""
    opts = mode if isinstance(mode, Options) else options(mode)
    name = one_line(os.path.basename(path))
    for chip_ok in (True, False):
        try:
            _convert_once(path, start, sink, opts, fragmented, on_origin, stop, chip_ok)
            return
        except ChipFailed as e:
            logger.info("Converting %s with its frames on the processor: %s", name, one_line(e))
        except GpuEncoderFailed as e:
            logger.info("Converting %s on the CPU: %s", name, one_line(e))
    _convert_once(path, start, sink, opts, fragmented, on_origin, stop, False)


def _gpu_failed(err: object) -> None:
    video_gpu.stop_after_error(err)


def _convert_once(
    path: str,
    start: float,
    sink,
    opts: Options,
    fragmented: bool,
    on_origin: Callable[[float], None] | None,
    stop: Any,
    chip_ok: bool = False,
) -> None:
    import av

    with open_source(path) as src:
        vin = media_info.main_video(src)
        if vin is None:
            raise ValueError("no video stream")
        vin.codec_context.thread_type = "AUTO"
        ain = pick_audio(src, opts.audio)
        sub = pick_burn(src, opts.burn)
        base = base_time(src)
        begin = base + max(0.0, start)
        if start > 0:
            src.seek(int(begin * 1_000_000))  # nearest keyframe before; earlier frames are dropped below
        flags = "frag_keyframe+empty_moov+default_base_moof" if fragmented else "+faststart"
        with av.open(sink, "w", format="mp4", options={"movflags": flags}) as out:
            origin = (lambda o: on_origin(o - base)) if on_origin else None
            video = _VideoOut(out, vin, path, opts, origin, chip_ok and opts.mode == FULL)
            if opts.mode == FULL:
                if on_origin:
                    on_origin(max(0.0, start))
                if sub is not None:
                    video.burner = Burner(sub, video.w, video.h, base)
            audio = _AudioOut(video, ain, opts.channels, opts.night) if ain is not None else None
            stop = stop if stop is not None else getattr(sink, "stop", None)
            wanted = [vin] + ([ain] if ain is not None else []) + ([sub] if sub is not None else [])
            for packet in src.demux(*wanted):
                if stop is not None and stop.is_set():
                    break
                # A demux flush packet can have stream_index 0 even for the audio stream.
                stream = packet.stream
                if stream is None:
                    continue
                if stream.index == vin.index:
                    video.packet(packet, begin)
                elif sub is not None and stream.index == sub.index:
                    if video.burner is not None:
                        video.burner.packet(packet)
                elif audio is not None:
                    audio.packet(packet, video.start_time(begin))
            video.flush()
            if audio is not None:
                audio.flush()


class LiveStream:
    """One viewer's live conversion: its chunks, where it really starts, and how to stop it."""

    def __init__(self, viewer: str | None):
        self.viewer = viewer
        self.q: queue.Queue[bytes | None] = queue.Queue(maxsize=64)
        self.stop = threading.Event()
        self.done = threading.Event()
        self._started = threading.Event()
        self.start_at: float | None = None

    def _origin(self, at: float) -> None:
        self.start_at = round(max(0.0, at), 3)
        self._started.set()

    def wait_start(self, timeout: float = 15.0) -> float | None:
        """Seconds into the file the stream's first frame stands for (None if not known in time)."""
        self._started.wait(timeout)
        return self.start_at

    def halt(self) -> None:
        self.stop.set()
        while True:  # unblock the worker so it notices the stop
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def chunks(self) -> Iterator[bytes]:
        try:
            while True:
                item = self.q.get()
                if item is None:
                    return
                yield item
        finally:
            self.halt()


def _hand_over(viewer: str | None) -> None:
    """The viewer's previous stream (a seek leaves it) stops and frees its slot first."""
    if not viewer:
        return
    with _viewers_lock:
        old = _viewers.pop(viewer, None)
    if old is not None:
        old.halt()
        if not old.done.wait(HANDOVER_WAIT_S):
            logger.info("A replaced video stream is slow to stop")


def _claim(group: str | None, live: "LiveStream", lead: bool = False) -> None:
    """Gives the group's one live conversion to this stream, unless another viewer's is running; a
    leading stream (the host's) takes it over: the other one stops and frees its slot first."""
    if not group:
        return
    with _viewers_lock:
        held = _groups.get(group)
        taken = held is not None and held.viewer != live.viewer and not held.done.is_set()
        if taken and not lead:
            raise Taken("This group's conversion is in use")
        _groups[group] = live
    if taken and held is not None:
        held.halt()
        if not held.done.wait(HANDOVER_WAIT_S):
            logger.info("A guest's video stream is slow to make way for the host's")


def _unclaim(group: str | None, live: "LiveStream") -> None:
    if not group:
        return
    with _viewers_lock:
        if _groups.get(group) is live:
            del _groups[group]


def open_stream(
    path: str,
    start: float = 0.0,
    opts: Options | None = None,
    viewer: str | None = None,
    group: str | None = None,
    lead: bool = False,
) -> LiveStream:
    """Starts a live conversion; raises Busy when both slots are taken by other viewers, and Taken
    when another viewer of `group` already has that group's one conversion (unless `lead`)."""
    opts = opts or options()
    live = LiveStream(viewer)
    _claim(group, live, lead)
    _hand_over(viewer)
    if not _slots.acquire(timeout=SLOT_WAIT_S):
        _unclaim(group, live)
        raise Busy("Two videos are already being converted")
    if viewer:
        with _viewers_lock:
            _viewers[viewer] = live

    def worker():
        try:
            _convert(path, max(0.0, start), _Sink(live.q, live.stop), opts, on_origin=live._origin)
        except BrokenPipeError:
            logger.debug("Viewer closed the converted stream of %s", path)
        except Exception as e:
            logger.warning("Video conversion failed for %s: %s", path, e)
        finally:
            _slots.release()
            live.done.set()
            live._started.set()
            _unclaim(group, live)
            with _viewers_lock:
                if viewer and _viewers.get(viewer) is live:
                    _viewers.pop(viewer, None)
            live.q.put(None)

    threading.Thread(target=worker, name="video-compat", daemon=True).start()
    return live


def halt_viewer(viewer: str) -> bool:
    """Stops a viewer's live conversion now, which frees its slot: a cast stopped, turned off or run
    out, a Watch together guest removed or their session ended (FM-14). Its address is checked only
    when a stream starts, so a TV that ignores Stop would otherwise keep pulling it for hours."""
    with _viewers_lock:
        live = _viewers.pop(viewer, None)
    if live is None:
        return False
    live.halt()
    return True


def stream_start(path: str, start: float, mode: str = FULL) -> float:
    """Where a live stream asked for at `start` really begins, found without converting or taking
    a slot: the asked second (FULL), or the keyframe before it a copied stream lands on (COPY),
    read the same way _convert reads it (the first video packet after the seek)."""
    start = max(0.0, start)
    if mode != COPY or start <= 0:
        return round(start, 3)
    with open_source(path) as src:
        vin = media_info.main_video(src)
        if vin is None:
            raise ValueError("no video stream")
        base = base_time(src)
        src.seek(int((base + start) * 1_000_000))
        for packet in src.demux(vin):
            stamp = packet.dts if packet.dts is not None else packet.pts
            if stamp is not None:
                return round(max(0.0, float(stamp * packet.time_base) - base), 3)
    return round(start, 3)


def take_slot(viewer: str, timeout: float | None = None) -> bool:
    """A conversion slot for work that is not a LiveStream (HLS segments); give_slot() frees it.
    It waits long enough for the session's previous encoder to stop."""
    return _slots.acquire(timeout=HANDOVER_WAIT_S + SLOT_WAIT_S if timeout is None else timeout)


def give_slot(viewer: str) -> None:
    _slots.release()


def stream(
    path: str, start: float = 0.0, mode: str = FULL, opts: Options | None = None, viewer: str | None = None
) -> tuple[Iterator[bytes], threading.Event]:
    """(chunks, stop): iterate the chunks; set stop when the client disconnects."""
    live = open_stream(path, start, opts or options(mode), viewer)
    return live.chunks(), live.stop


# --- converted clips kept on disk (NVID-1) ---------------------------------------------------
# A clip converted once is kept as a complete MP4 with its index at the front, so the browser
# buffers, seeks and replays it like any video file instead of restarting a live conversion.
SHORT_S = 120.0  # clips up to two minutes are converted on the spot (about a second) before playing
CACHE_MAX_S = 20 * 60.0  # longer ones stream live, and up to this length are kept for next time
_VERSION = "1"
_preparing: dict[str, str] = {}  # conversion key -> who asked ("" for Kiboto's own)
MAX_PREPARING = 4  # background conversions at once, everyone's (FM-17)
MAX_PREPARING_EACH = 1  # and for one person
_prep_lock = threading.Lock()


def cache_dir() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "video")


def cache_limit_bytes() -> int:
    from backend import config

    return max(64, config.SETTINGS.video_cache_mb) * 1024 * 1024


def _opts(mode: str | Options) -> Options:
    return mode if isinstance(mode, Options) else options(mode)


def _cache_file(path: str, mode: str | Options) -> str:
    import hashlib

    st = os.stat(path)
    raw = f"{_VERSION}|{path}|{st.st_size}|{st.st_mtime_ns}|{_opts(mode).key()}"
    return os.path.join(cache_dir(), hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest() + ".mp4")


def cached(path: str, mode: str | Options) -> str | None:
    """The kept conversion of this version of the file, or None."""
    target = _cache_file(path, mode)
    if not os.path.exists(target):
        return None
    try:
        if time.time() - os.stat(target).st_mtime > 86400:
            os.utime(target)  # recently watched: trimmed last
    except OSError:
        logger.debug("Could not touch %s", target, exc_info=True)
    return target


def ready(path: str) -> dict[str, bool]:
    """Which conversions of the file are kept, for the viewer to pick."""
    return {mode: cached(path, mode) is not None for mode in (COPY, FULL)}


def keeps(path: str) -> bool:
    """Whether a converted copy of this file may be kept: not inside an encrypted folder."""
    from backend.encrypted_places import inside_encrypted

    return not inside_encrypted(path)


def convert_file(path: str, mode: str | Options, background: bool = False) -> str:
    """Converts the clip into the cache (waiting for a free slot) and returns the file. Raises
    ValueError for a file inside an encrypted folder (never kept)."""
    if not keeps(path):
        raise ValueError("no kept copies inside an encrypted folder")
    done = cached(path, mode)
    if done:
        return done
    target = _cache_file(path, mode)
    os.makedirs(cache_dir(), exist_ok=True)
    tmp = f"{target}.{os.getpid()}.{threading.get_ident()}.tmp"
    slot = _background if background else _slots
    if not slot.acquire(timeout=3600 if background else 120):
        raise Busy("Two videos are already being converted")
    try:
        _convert(path, 0.0, tmp, _opts(mode), fragmented=False)
        os.replace(tmp, target)
    finally:
        slot.release()
        if os.path.exists(tmp):
            os.remove(tmp)
    prune()
    return target


def convert_offline(path: str, part: str, opts: Options, stop: Any) -> bool:
    """A copy to watch offline (video_offline.py) converted into `part` as a complete MP4, on the
    background slot: it waits behind kept copies and never takes a viewer's slot. False when
    `stop.is_set()` before the slot came free; once converting, `stop` ends it early too."""
    while not _background.acquire(timeout=1.0):
        if stop.is_set():
            return False
    try:
        _convert(path, 0.0, part, opts, fragmented=False, stop=stop)
    finally:
        _background.release()
    return True


def prepare(path: str, mode: str | Options, duration: float | None, who: str = "") -> bool:
    """Converts a clip into the cache in the background, shown in the Jobs centre; False when it
    is kept already, being prepared, too long to keep, or inside an encrypted folder, and when
    MAX_PREPARING are under way, or MAX_PREPARING_EACH for this person (FM-17): the viewer then
    streams it live, which has its own two slots."""
    if not keeps(path) or (duration or 0) > CACHE_MAX_S or cached(path, mode):
        return False
    key = f"{_opts(mode).key()}|{path}"
    who = (who or "").lower()
    with _prep_lock:
        if key in _preparing or len(_preparing) >= MAX_PREPARING:
            return False
        if who and sum(1 for w in _preparing.values() if w == who) >= MAX_PREPARING_EACH:
            return False
        _preparing[key] = who

    def work():
        from backend.services.jobs import job_manager

        job = job_manager.register(
            "video", "Converting a video for this browser", title_id="jobs.t.video", title_params={}
        )
        job_manager.update(job.id, detail=os.path.basename(path))
        try:
            convert_file(path, mode, background=True)
            job_manager.finish(job.id)
        except (OSError, ValueError, LookupError, Busy) as e:
            logger.warning("Could not keep a converted copy of %s: %s", path, e)
            job_manager.finish(job.id, "error", str(e))
        finally:
            with _prep_lock:
                _preparing.pop(key, None)

    threading.Thread(target=work, name="video-prepare", daemon=True).start()
    return True


def prune(limit: int | None = None) -> int:
    """Removes the least recently watched conversions until the cache is under its limit."""
    limit = cache_limit_bytes() if limit is None else limit
    try:
        names = [os.path.join(cache_dir(), n) for n in os.listdir(cache_dir()) if n.endswith(".mp4")]
    except FileNotFoundError:
        return 0
    entries = []
    for p in names:
        try:
            st = os.stat(p)
        except OSError:
            continue
        entries.append((st.st_mtime, st.st_size, p))
    total = sum(e[1] for e in entries)
    freed = 0
    for _mtime, size, p in sorted(entries):
        if total - freed <= limit:
            break
        try:
            os.remove(p)
            freed += size
        except OSError:
            logger.debug("Could not remove %s", p, exc_info=True)
    return freed
