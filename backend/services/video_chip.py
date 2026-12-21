"""A film converted with its frames kept on the graphics chip (Intel Quick Sync): decoded there
(h264_qsv, hevc_qsv), resized there (vpp_qsv, which also tone maps an HDR10 film to SDR) and
converted to H.264 there (h264_qsv), with no frame copied to the processor and back.

Videos' "Use the graphics chip" (video_gpu.py) decides whether a conversion may use this path and
tests it on a 5-second clip first; video_compat.py runs it. A film takes this path only when the chip
can carry it the whole way (`why_not`): a codec whose part of the test clip passed, 4:2:0 frames in
8 or 10 bits, no HLG and no picture subtitle burned in (those need the frames on the processor).
Everything else is converted with the frames on the processor (video_pipeline.Picture).

The frames' chip memory goes from the decoder into the filter graph through PyAV's buffer source,
which hands it on only in the image's own PyAV build (packaging/pyav: FFmpeg with VA-API and a small
patch); with the plain PyAV wheel the decoder or the graph refuses, the test clip fails and nothing
here is used. The H.264 encoder takes its frames' chip memory from the first frame it is given, so it
is opened only then (video_compat holds the sound back until it is).

Tests stand the chip in with the processor (another Kit in KIT), so the same code runs for real.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from typing import Any


@dataclass(frozen=True)
class Kit:
    """What the chip path is made of."""

    decoders: dict[str, str]  # the film's codec -> the decoder that keeps its frames on the chip
    on_chip: bool  # frames stay in chip memory (decoder hwaccel, graph on the chip's device)
    scaler: str  # the filter that resizes (and turns to 8-bit nv12)
    encoder: str  # the H.264 encoder
    pix: str  # the pixel format the encoder takes


DEVICE = "qsv"
CHIP = Kit({"h264": "h264_qsv", "hevc": "hevc_qsv"}, True, "vpp_qsv", "h264_qsv", "qsv")
KIT = CHIP  # tests: a stand-in that runs on the processor
CODECS = tuple(CHIP.decoders)  # the codecs the test clip tries, in order
# 4:2:0 frames in 8 or 10 bits, as the processor's decoder names them: what the chip decodes
FORMATS = frozenset({"yuv420p", "yuvj420p", "nv12", "yuv420p10le", "p010le"})


def why_not(codec: str, pix_fmt: str, hdr: str | None, burn: bool, passed: list[str] | tuple[str, ...]) -> str:
    """'' when a film can be converted on the chip the whole way, else why not (for the log)."""
    if codec not in KIT.decoders or codec not in passed:
        return f"{codec or 'this codec'} is not decoded on the graphics chip"
    if pix_fmt not in FORMATS:
        return f"{pix_fmt or 'its pixel format'} frames are not decoded on the graphics chip"
    if hdr == "hlg":
        return "HLG films are tone mapped on the processor"
    if burn:
        return "picture subtitles are burned in on the processor"
    return ""


def scaler_args(w: int, h: int, tonemap: bool) -> str:
    """vpp_qsv's arguments: the new size in 8-bit nv12 (what h264_qsv takes), HDR10 tone mapped."""
    return f"w={w}:h={h}:format=nv12" + (":tonemap=1" if tonemap else "")


def decoder(stream) -> Any:
    """A decoder for the film's video stream that keeps its frames on the chip (no fallback to the
    processor: a film the chip refuses fails here, before anything is written)."""
    import av
    from av.codec.hwaccel import HWAccel
    from av.video.codeccontext import VideoCodecContext

    cc = stream.codec_context
    hw = HWAccel(DEVICE, allow_software_fallback=False, is_hw_owned=True) if KIT.on_chip else None
    dec = av.CodecContext.create(KIT.decoders[cc.name], "r", hwaccel=hw)
    if not isinstance(dec, VideoCodecContext):
        raise TypeError(f"{KIT.decoders[cc.name]} is not a video decoder")
    if cc.extradata:
        dec.extradata = cc.extradata
    dec.width, dec.height = cc.width, cc.height
    return dec


def add_encoder(out, rate, size: tuple[int, int], options: dict[str, object]):
    """The H.264 stream on the chip, not opened: it opens with the first frame it gets."""
    from av.video.stream import VideoStream

    vout = out.add_stream(KIT.encoder, rate=rate)
    if not isinstance(vout, VideoStream):
        raise TypeError(f"{KIT.encoder} is not a video encoder")
    vout.width, vout.height = size
    vout.pix_fmt = KIT.pix
    vout.codec_context.time_base = Fraction(1, 90_000)
    vout.options = dict(options)  # type: ignore[assignment]
    return vout


class ChipPicture:
    """Frames on the chip resized (and tone mapped) there; the graph is made from the first frame,
    whose chip memory it takes on. push() and flush() give back what came out, with the time each
    frame went in with."""

    def __init__(self, width: int, height: int, tonemap: bool):
        self.w, self.h, self.tonemap = width, height, tonemap
        self._nodes: Any = None
        self._times: deque[int] = deque()

    def _graph(self, frame):
        import av.filter

        g = av.filter.Graph(hw_device=_device()) if KIT.on_chip else av.filter.Graph()
        chain = [g.add_buffer(template=frame, time_base=Fraction(1, 90_000))]
        if KIT.on_chip:
            chain.append(g.add(KIT.scaler, scaler_args(self.w, self.h, self.tonemap)))
        else:  # the stand-in: resized and handed over as the encoder takes it, on the processor
            chain += [g.add(KIT.scaler, f"w={self.w}:h={self.h}"), g.add("format", KIT.pix)]
        chain.append(g.add("buffersink"))
        for a, b in zip(chain, chain[1:], strict=False):
            a.link_to(b)
        g.configure()
        return g, chain[0], chain[-1]

    def _out(self) -> list:
        from av.error import BlockingIOError as NothingYet
        from av.error import EOFError as NoMore

        done = []
        while True:
            try:
                frame = self._nodes[2].pull()
            except (NothingYet, NoMore):
                return done
            frame.pts = self._times.popleft() if self._times else None
            frame.time_base = Fraction(1, 90_000)
            done.append(frame)

    def push(self, frame, pts: int) -> list:
        """The frames that came out after this one went in at `pts` (1/90000 s)."""
        if self._nodes is None:
            self._nodes = self._graph(frame)
        self._times.append(pts)
        frame.pts = None
        self._nodes[1].push(frame)
        return self._out()

    def flush(self) -> list:
        """What the graph still holds, once the film has ended."""
        if self._nodes is None:
            return []
        self._nodes[1].push(None)
        return self._out()


def _device():
    """The chip a graph runs on (the default one of DEVICE's kind)."""
    from av.codec.hwaccel import HWDevice

    return HWDevice(DEVICE)
