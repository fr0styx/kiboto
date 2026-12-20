"""
The pieces a video conversion is made of, shared by the live MP4 stream, the kept copy
(video_compat.py) and HLS (hls.py). All in-process with PyAV; the image has no ffmpeg program.

- Options: which audio track, stereo or 5.1, which picture subtitle to burn in, the quality.
- Source: the file opened with hardware decoding (VAAPI through PyAV) when Videos' "Use the
  graphics chip" is on and decoding passed its test clip (video_gpu.py), else on the CPU.
- Picture: decoded frames scaled for the encoder with one reused scaler, or resized on the GPU when
  "Scale on the graphics chip" is on and passed its test clip (video_gpu.scale_filters; the
  processor's scaler for a film that keeps its size, a pixel format the chip doesn't take, or after
  an error); an HDR film (PQ or HLG) is tone mapped to SDR on the way (BT.2020 to BT.709, Hable
  curve) through a 3D LUT on the processor, since the bundled ffmpeg has no zscale or libplacebo.
- Burner: Blu-ray/DVD picture subtitles drawn into the frames.
- Audio: AAC at 48 kHz, stereo, or 5.1 when asked for and the track has six channels.
- Night mode (asked for per person): loud scenes made quieter and voices clearer, in one cheap
  filter chain (night_filters): a 5.1 or 7.1 track mixed down to stereo with the centre channel,
  where the dialogue is, lifted and the LFE left out; then a compressor (acompressor) and a peak
  limiter (alimiter). No dynaudnorm or loudnorm: they look seconds ahead, which a live stream
  can't wait for, and loudnorm resamples to 192 kHz.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from backend.logging_config import one_line

logger = logging.getLogger("kiboto.video_pipeline")

COPY, FULL = "copy", "full"
# longest side for each quality; "original" keeps the film's size
QUALITY_LONG_SIDE = {"original": None, "1080": 1920, "720": 1280, "phone": 854}
QUALITY_CRF = {"original": "21", "1080": "22", "720": "23", "phone": "26"}
QUALITY_QSV = {"original": "22", "1080": "23", "720": "25", "phone": "28"}
DEFAULT_QUALITY = "720"
HDR_PEAK_NITS = 1000.0  # what most HDR10 films are mastered to; the curve maps it to SDR white
SDR_WHITE_NITS = 100.0
LUT_SIZE = 33
_lut_lock = threading.Lock()
_hw_state: dict[str, str] = {}  # tests only: {"decode": ""} keeps decoding on the CPU, {"scale": ""} resizing


@dataclass(frozen=True)
class Options:
    mode: str = FULL
    audio: int | None = None  # the audio stream's index in the file; None: the default track
    channels: int = 2  # 2 (stereo) or 6 (AAC 5.1 when the track has it)
    burn: int | None = None  # a picture subtitle's stream index, burned in (FULL only)
    quality: str = DEFAULT_QUALITY
    night: bool = False  # night mode: compressed sound, voices lifted

    def key(self) -> str:
        """Part of a kept copy's name: the default options keep the names copies had before."""
        extra = []
        if self.audio is not None:
            extra.append(f"a{self.audio}")
        if self.channels == 6:
            extra.append("c6")
        if self.burn is not None and self.mode == FULL:
            extra.append(f"b{self.burn}")
        if self.quality != DEFAULT_QUALITY and self.mode == FULL:
            extra.append(f"q{self.quality}")
        if self.night:
            extra.append("n")
        return "|".join([self.mode, *extra])


MAX_TRACK = 100  # sound or subtitle track numbers a file can have


def options(
    mode: str = FULL,
    audio: int | None = None,
    channels: int = 2,
    burn: int | None = None,
    quality: str | None = None,
    night: bool = False,
) -> Options:
    if mode not in (COPY, FULL):
        raise ValueError("mode is copy or full")
    q = quality or DEFAULT_QUALITY
    if q not in QUALITY_LONG_SIDE:
        raise ValueError("quality is original, 1080, 720 or phone")
    if any(n is not None and not 0 <= n < MAX_TRACK for n in (audio, burn)):
        raise ValueError(f"a track number is 0 to {MAX_TRACK - 1}")  # each new number was a new conversion (FM-17)
    return Options(mode, audio, 6 if channels == 6 else 2, burn if mode == FULL else None, q, bool(night))


# --- opening the source -------------------------------------------------------------------------


def hw_decoder() -> str | None:
    """ "vaapi" when Videos' "Use the graphics chip" is on and decoding passed its test clip
    (video_gpu.py), else None (CPU decoding). _hw_state["decode"] is a test's own choice."""
    if "decode" in _hw_state:
        return _hw_state["decode"] or None
    from backend.services import video_gpu

    return video_gpu.decoder() or None


def hw_scaler() -> tuple[str, bool]:
    """("vaapi", whether 10-bit frames too) when films made smaller are resized on the GPU
    (video_gpu.scaler), else ("", False). _hw_state["scale"] (and "scale10") is a test's own choice."""
    if "scale" in _hw_state:
        return _hw_state["scale"], bool(_hw_state.get("scale10"))
    from backend.services import video_gpu

    return video_gpu.scaler()


def open_source(path: str, decode_video: bool):
    """The file opened for reading; with hardware decoding when the video will be decoded and it can."""
    import av
    from av.error import FFmpegError

    device = hw_decoder() if decode_video else None
    if device:
        try:
            from av.codec.hwaccel import HWAccel

            return av.open(path, "r", hwaccel=HWAccel(device_type=device, allow_software_fallback=True))
        except (FFmpegError, TypeError, ValueError, OSError, RuntimeError) as e:
            # this file's codec isn't one the GPU decodes (or it can't now): this file on the CPU
            logger.info("Decoding %s on the CPU: %s", one_line(os.path.basename(path)), one_line(e))
    return av.open(path)


def pick_audio(container, index: int | None):
    from backend.services import media_info

    if index is not None:
        for s in container.streams.audio:
            if s.index == index:
                return s
        raise LookupError("no such audio track")
    return media_info.default_audio(container)


def pick_burn(container, index: int | None):
    from backend.services import media_info

    if index is None:
        return None
    for s in container.streams.subtitles:
        if s.index == index:
            if media_info.subtitle_kind(s.codec_context.name or "") != "image":
                raise LookupError("only picture subtitles are burned in")
            return s
    raise LookupError("no such subtitle track")


def base_time(container) -> float:
    """Where the file's clock starts (0 for most files; MPEG-TS starts anywhere)."""
    return (container.start_time or 0) / 1_000_000


def scaled(width: int, height: int, quality: str) -> tuple[int, int]:
    long_side = QUALITY_LONG_SIDE.get(quality)
    scale = 1.0 if not long_side else min(1.0, long_side / max(width, height))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


# --- HDR to SDR ----------------------------------------------------------------------------------


def _pq_to_nits(e: float) -> float:
    m1, m2, c1, c2, c3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875
    p = max(e, 0.0) ** (1 / m2)
    return 10000.0 * (max(p - c1, 0.0) / (c2 - c3 * p)) ** (1 / m1)


def _hlg_to_nits(e: float) -> float:
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    import math

    scene = e * e / 3 if e <= 0.5 else (math.exp((e - c) / a) + b) / 12
    return HDR_PEAK_NITS * scene


def _hable(x: float) -> float:
    a, b, c, d, e, f = 0.15, 0.50, 0.10, 0.20, 0.02, 0.30
    return ((x * (a * x + c * b) + d * e) / (x * (a * x + b) + d * f)) - e / f


_BT2020_TO_709 = (
    (1.6605, -0.5876, -0.0728),
    (-0.1246, 1.1329, -0.0083),
    (-0.0182, -0.1006, 1.1187),
)


def _tone(rgb: tuple[float, float, float], transfer: str) -> tuple[float, float, float]:
    to_nits = _pq_to_nits if transfer == "pq" else _hlg_to_nits
    lin = [to_nits(v) / SDR_WHITE_NITS for v in rgb]
    r, g, b = (max(0.0, sum(m * v for m, v in zip(row, lin, strict=True))) for row in _BT2020_TO_709)
    sig = max(r, g, b)
    if sig <= 0:
        return 0.0, 0.0, 0.0
    ratio = (_hable(sig) / _hable(HDR_PEAK_NITS / SDR_WHITE_NITS)) / sig
    return tuple(min(1.0, max(0.0, v * ratio)) ** (1 / 2.4) for v in (r, g, b))  # type: ignore[return-value]


def lut_file(transfer: str) -> str:
    """A 3D LUT (.cube) from PQ or HLG BT.2020 to SDR BT.709, made once in the cache."""
    from backend import config

    target = os.path.join(config.DATA_DIR, "cache", "video", f"hdr-{transfer}-v1.cube")
    with _lut_lock:
        if os.path.exists(target):
            return target
        n = LUT_SIZE
        lines = [f"LUT_3D_SIZE {n}"]
        for bi in range(n):
            for gi in range(n):
                for ri in range(n):
                    out = _tone((ri / (n - 1), gi / (n - 1), bi / (n - 1)), transfer)
                    lines.append(f"{out[0]:.5f} {out[1]:.5f} {out[2]:.5f}")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = f"{target}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="ascii") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, target)
    return target


def hdr_transfer(stream) -> str | None:
    trc = getattr(stream.codec_context, "color_trc", None)
    return "pq" if trc == 16 else ("hlg" if trc == 18 else None)


# --- frames for the encoder ----------------------------------------------------------------------


class Picture:
    """Decoded frames made ready for the encoder: scaled, tone mapped, subtitles burned in."""

    def __init__(self, width: int, height: int, pix: str, hdr: str | None):
        from av.video.reformatter import VideoReformatter

        self.w, self.h, self.pix, self.hdr = width, height, pix, hdr
        self._scaler = VideoReformatter()
        self._graph: Any = None
        self._graph_for: tuple | None = None
        # an HDR film is tone mapped (and resized) on the processor, as before
        self.gpu, self.gpu10 = ("", False) if hdr else hw_scaler()
        self._gpu: Any = None
        self._gpu_for: tuple | None = None

    def _hdr_graph(self, frame):
        import av.filter

        shape = (frame.width, frame.height, frame.format.name)
        if self._graph is not None and self._graph_for == shape:
            return self._graph
        g = av.filter.Graph()
        chain = [
            g.add_buffer(
                width=frame.width, height=frame.height, format=frame.format.name, time_base=Fraction(1, 90000)
            ),
            g.add("scale", f"w={self.w}:h={self.h}:in_color_matrix=bt2020:in_range=tv:flags=bilinear"),
            g.add("format", "rgb48le"),
            g.add("lut3d", f"file={lut_file(self.hdr or 'pq')}:interp=tetrahedral"),
            g.add("scale", "out_color_matrix=bt709:out_range=tv"),
            g.add("format", self.pix),
            g.add("buffersink"),
        ]
        for a, b in zip(chain, chain[1:], strict=False):
            a.link_to(b)
        g.configure()
        self._graph, self._graph_for = (g, chain[0], chain[-1]), shape
        return self._graph

    def _on_gpu(self, frame):
        """The frame resized on the GPU, or None when the processor resizes it (video_gpu.scale_filters)."""
        from backend.services import video_gpu

        shape = (frame.width, frame.height, frame.format.name)
        if self._gpu_for != shape:
            self._gpu, self._gpu_for = None, shape
            self._gpu = video_gpu.scale_graph(self.gpu, frame, (self.w, self.h), self.pix, self.gpu10)
        if self._gpu is None:
            return None
        _g, src, sink = self._gpu
        frame.pts = None
        src.push(frame)
        return sink.pull()

    def convert(self, frame):
        if self.hdr:
            _g, src, sink = self._hdr_graph(frame)
            frame.pts = None
            src.push(frame)
            return sink.pull()
        if self.gpu:
            from backend.services import video_gpu

            try:
                ready = self._on_gpu(frame)
            except video_gpu.gpu_errors() as e:  # the rest of this film, and the next ones, on the processor
                logger.info("Resizing on the processor: %s", one_line(e))
                video_gpu.stop_scaling_after_error(e)
                self.gpu, ready = "", None
            if ready is not None:
                return ready
        return self._scaler.reformat(frame, self.w, self.h, self.pix, interpolation="BILINEAR")


def bitmap_rgba(rect, colours: list | None = None) -> Any:
    """A picture subtitle's rectangle (palette indices + RGBA palette) as a PIL RGBA image. The
    palette is the rectangle's second plane when PyAV lists it, else `colours` (RGBA tuples, read
    from the track by picture_palette.py); without either the rectangle is transparent."""
    from PIL import Image

    w, h = int(rect.width), int(rect.height)
    planes = list(rect.planes)
    idx = bytes(planes[0])
    stride = len(idx) // h if h else w
    img = Image.frombytes("P", (w, h), idx, "raw", "P", stride, 1)
    if len(planes) > 1:
        pal = bytes(planes[1]).ljust(1024, b"\x00")[:1024]
        # ffmpeg keeps each colour as a native-endian 0xAARRGGBB word: B, G, R, A in memory
        rgba = b"".join(bytes((pal[i + 2], pal[i + 1], pal[i], pal[i + 3])) for i in range(0, 1024, 4))
    else:
        rgba = b"".join(bytes(c) for c in (list(colours or []) + [(0, 0, 0, 0)] * 256)[:256])
    img.putpalette(rgba, "RGBA")
    return img.convert("RGBA")


_VOBSUB_SIZE = re.compile(rb"size:\s*(\d+)\s*x\s*(\d+)", re.I)
_PGS = ("hdmv_pgs_subtitle", "pgssub")
_VOBSUB = ("dvd_subtitle", "dvdsub")


def picture_canvas(stream) -> tuple[int, int]:
    """The picture size a subtitle track's rectangles are placed in: the decoder's (older PyAV),
    a DVD (VobSub) track's "size:" line, else the film's own picture; (0, 0) when none is known.
    A Blu-ray track says its own with each display set (picture_palette.PgsPalettes.size)."""
    cc = stream.codec_context
    w, h = int(getattr(cc, "width", 0) or 0), int(getattr(cc, "height", 0) or 0)
    if w and h:
        return w, h
    m = _VOBSUB_SIZE.search(bytes(getattr(cc, "extradata", None) or b""))
    if m:
        return int(m.group(1)), int(m.group(2))
    from backend.services import media_info

    container = getattr(stream, "container", None)
    film = media_info.main_video(container) if container is not None else None
    if film is not None:
        return int(film.codec_context.width or 0), int(film.codec_context.height or 0)
    return 0, 0


class Burner:
    """Keeps the picture subtitle on screen and draws it into frames that fall inside its time."""

    def __init__(self, stream, out_w: int, out_h: int, base: float):
        from backend.services import picture_palette

        self.stream, self.base = stream, base
        self.src_w, self.src_h = picture_canvas(stream)
        codec = getattr(stream.codec_context, "name", "") or ""
        self.pgs = picture_palette.PgsPalettes() if codec in _PGS else None
        extradata = bytes(getattr(stream.codec_context, "extradata", None) or b"")
        self.dvd = picture_palette.vobsub_palette(extradata) if codec in _VOBSUB else None
        self.colours: list | None = None
        self.stop: float | None = None  # a DVD subtitle's own "off after" (seconds)
        self.out_w, self.out_h = out_w, out_h
        self.overlay: Any = None
        self.start = self.end = 0.0

    def _read_colours(self, data: bytes) -> None:
        from backend.services import picture_palette

        if self.pgs is not None:
            self.pgs.packet(data)
            if all(self.pgs.size):  # each display set says the picture it was made for (often 1920×1080)
                self.src_w, self.src_h = self.pgs.size
            self.colours = self.pgs.colours()
        elif self.dvd is not None:
            colours, self.stop = picture_palette.spu_info(data, self.dvd)
            self.colours = colours or self.colours

    def packet(self, packet) -> None:
        import av
        from av.error import FFmpegError

        if packet.pts is None:
            return
        if self.pgs is not None or self.dvd is not None:
            self._read_colours(bytes(packet))
        t = float(packet.pts * packet.time_base) - self.base
        try:
            rects = self.stream.decode(packet)
        except FFmpegError:
            logger.debug("Unreadable picture subtitle", exc_info=True)
            return
        rects = [r for r in rects if getattr(r, "width", 0) and getattr(r, "height", 0)]
        if not rects:
            self.end = t  # an empty display set clears the screen
            return
        self.overlay = self._layer(rects)
        self.start = t
        if packet.duration:
            self.end = t + float(packet.duration * packet.time_base)
        else:
            self.end = t + self.stop if self.stop else float("inf")

    def _layer(self, rects):
        """The rectangles on their canvas, fitted into the output picture with its shape kept (a
        1920×1080 subtitle canvas over a film cropped to 1920×800 shrinks to fit, centred)."""
        from PIL import Image

        canvas_w = max(self.src_w, *(int(r.x) + int(r.width) for r in rects))
        canvas_h = max(self.src_h, *(int(r.y) + int(r.height) for r in rects))
        layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        for r in rects:
            layer.alpha_composite(bitmap_rgba(r, self.colours), (int(r.x), int(r.y)))
        scale = min(self.out_w / canvas_w, self.out_h / canvas_h)
        w, h = max(1, round(canvas_w * scale)), max(1, round(canvas_h * scale))
        if (w, h) == (self.out_w, self.out_h):
            return layer.resize((w, h), Image.Resampling.BILINEAR)
        out = Image.new("RGBA", (self.out_w, self.out_h), (0, 0, 0, 0))
        out.alpha_composite(
            layer.resize((w, h), Image.Resampling.BILINEAR), ((self.out_w - w) // 2, (self.out_h - h) // 2)
        )
        return out

    def draw(self, frame, t: float, pix: str):
        if self.overlay is None or not (self.start <= t < self.end):
            return frame
        import av

        img = frame.to_image().convert("RGBA")
        img.alpha_composite(self.overlay)
        out = av.VideoFrame.from_image(img.convert("RGB")).reformat(format=pix)
        return out


# --- audio ---------------------------------------------------------------------------------------

# Night mode's compressor: above about -24 dBFS, 4:1, quick to catch a blast, slow to let go, then
# twice the level back (makeup); the limiter keeps peaks under 0.95.
NIGHT_COMPRESSOR = "threshold=0.0625:ratio=4:attack=10:release=250:makeup=2"
NIGHT_LIMITER = "limit=0.95:level=false"
# 5.1 to stereo with the centre (c2, the dialogue) lifted and the LFE (c3) left out; c4/c5 are the
# surrounds (BL/BR or SL/SR) and a 7.1 track's c6/c7 its sides
_NIGHT_PAN_6 = "stereo|c0=0.5*c0+0.707*c2+0.5*c4|c1=0.5*c1+0.707*c2+0.5*c5"
_NIGHT_PAN_8 = "stereo|c0=0.5*c0+0.707*c2+0.35*c4+0.35*c6|c1=0.5*c1+0.707*c2+0.35*c5+0.35*c7"


def night_filters(src_channels: int, layout: str) -> list[tuple[str, str]]:
    """Night mode's filters for a track of `src_channels` encoded as `layout` (stereo or 5.1)."""
    chain: list[tuple[str, str]] = []
    if layout == "stereo" and src_channels >= 6:
        chain.append(("pan", _NIGHT_PAN_8 if src_channels >= 8 else _NIGHT_PAN_6))
    chain += [("acompressor", NIGHT_COMPRESSOR), ("alimiter", NIGHT_LIMITER)]
    return chain


def night_graph(src_channels: int, layout: str) -> str:
    """The chain as ffmpeg writes it (-af), for the log and the tests."""
    return ",".join(f"{name}={args}" for name, args in night_filters(src_channels, layout))


class AudioEncoder:
    """AAC at 48 kHz from any audio track: stereo, or 5.1 when asked for and the track has it; with
    `night`, through night mode's filters."""

    def __init__(self, out, ain, channels: int, night: bool = False):
        import av

        src_ch = getattr(getattr(ain.codec_context, "layout", None), "nb_channels", 2) or 2
        self.layout = "5.1" if channels == 6 and src_ch >= 6 else "stereo"
        self.aout = out.add_stream("aac", rate=48000)
        self.aout.layout = self.layout
        self.aout.bit_rate = 384_000 if self.layout == "5.1" else 160_000
        self.resampler = av.AudioResampler(format="fltp", layout=self.layout, rate=48000)
        self.next_pts: int | None = None
        self.night = night
        self._graph: Any = None
        self._graph_for: tuple | None = None

    def _night_graph(self, frame):
        """Night mode's filter graph for frames shaped like this one (built again when that changes);
        None when it can't be built here, and the sound goes on without it."""
        import av.filter
        from av.error import FFmpegError

        shape = (frame.format.name, frame.layout.name, frame.sample_rate)
        if self._graph_for == shape:
            return self._graph
        self._graph_for, self._graph = shape, None
        try:
            g = av.filter.Graph()
            src = g.add_abuffer(
                format=frame.format.name,
                layout=frame.layout.name,
                sample_rate=frame.sample_rate,
                time_base=Fraction(1, frame.sample_rate),
            )
            chain = [src, *(g.add(name, args) for name, args in night_filters(frame.layout.nb_channels, self.layout))]
            chain += [
                g.add("aformat", f"sample_fmts=fltp:sample_rates=48000:channel_layouts={self.layout}"),
                g.add("abuffersink"),
            ]
            for a, b in zip(chain, chain[1:], strict=False):
                a.link_to(b)
            g.configure()
            self._graph = (src, chain[-1])
        except (FFmpegError, ValueError, TypeError) as e:
            logger.info("Night mode is off for this track: %s", one_line(e))
        return self._graph

    def _ready(self, frame):
        """The frame as the encoder takes it: resampled, or through night mode's filters."""
        from av.error import BlockingIOError as NothingYet
        from av.error import EOFError as NoMore

        graph = self._night_graph(frame) if self.night else None
        if graph is None:
            yield from self.resampler.resample(frame)
            return
        src, sink = graph
        src.push(frame)
        while True:
            try:
                yield sink.pull()
            except (NothingYet, NoMore):
                return

    def frames(self, frame, start_at: float):
        """Encoded packets for a decoded frame; `start_at` is the time the output's 0 stands for."""
        pts = self.next_pts
        if pts is None:
            pts = int(round(max(0.0, (frame.time or start_at) - start_at) * 48_000))
        self.next_pts = pts
        frame.pts = None
        for rf in self._ready(frame):
            rf.pts, rf.time_base = pts, Fraction(1, 48_000)
            pts += int(rf.samples)
            self.next_pts = pts
            yield from self.aout.encode(rf)

    def flush(self):
        yield from self.aout.encode()
