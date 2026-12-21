"""Small media files made with PyAV for the video player's tests (no files in the repository)."""

from fractions import Fraction

import av
from PIL import Image


def _audio_frames(stream, layout: str, upto: float, done: list):
    """Silent audio frames up to `upto` seconds, encoded into `stream`."""
    while done[0] < upto * 48000:
        fr = av.AudioFrame(format="fltp", layout=layout, samples=1024)
        for pl in fr.planes:
            pl.update(bytes(pl.buffer_size))
        fr.sample_rate, fr.pts, fr.time_base = 48000, done[0], Fraction(1, 48000)
        done[0] += 1024
        yield from stream.encode(fr)


def make_mkv(path, seconds=4.0, fps=10, cover: bytes | None = None, subs=None, chapters=True, hdr=False):
    """An MKV with H.264 video, a stereo AAC track (English, "Stereo"), a German 5.1 AC-3 track
    (default), an English SRT track and two chapters; video and audio interleaved like a real file."""
    subs = subs if subs is not None else [(0.5, 1.5, "Hello <i>there</i>"), (2.0, 3.0, "Second line")]
    with av.open(str(path), "w", format="matroska") as out:
        v = out.add_stream("libx264", rate=fps)
        codec = v.cctx
        codec.width, codec.height, codec.pix_fmt = 160, 120, "yuv420p10le" if hdr else "yuv420p"
        if hdr:
            codec.color_trc = 16  # PQ
            codec.color_primaries = 9
            codec.colorspace = 9
        a1 = out.add_stream("aac", rate=48000)
        a1.cctx.layout = "stereo"
        a1.metadata["language"], a1.metadata["title"] = "eng", "Stereo"
        a2 = out.add_stream("ac3", rate=48000)
        a2.cctx.layout = "5.1"
        a2.metadata["language"] = "ger"
        a2.disposition = av.stream.Disposition.default
        s = out.add_mux_stream("subrip")
        s.metadata["language"] = "eng"
        if cover:
            out.add_attachment("cover.jpg", "image/jpeg", cover)
        if chapters:
            half = int(seconds * 5)
            out.set_chapters(
                [
                    {"id": 1, "start": 0, "end": half, "time_base": Fraction(1, 10), "metadata": {"title": "Intro"}},
                    {
                        "id": 2,
                        "start": half,
                        "end": half * 2,
                        "time_base": Fraction(1, 10),
                        "metadata": {"title": "Main"},
                    },
                ]
            )
        done1, done2 = [0], [0]
        pending = sorted(subs)
        for i in range(int(seconds * fps)):
            t = i / fps
            f = av.VideoFrame.from_image(Image.new("RGB", (160, 120), ((i * 9) % 255, 80, 160)))
            if hdr:
                f = f.reformat(format="yuv420p10le")
            f.pts = i
            for p in v.encode(f):
                out.mux(p)
            for p in _audio_frames(a1, "stereo", t + 1 / fps, done1):
                out.mux(p)
            for p in _audio_frames(a2, "5.1", t + 1 / fps, done2):
                out.mux(p)
            while pending and pending[0][0] <= t:
                t0, t1, text = pending.pop(0)
                pkt = av.Packet(text.encode())
                pkt.stream, pkt.time_base = s, Fraction(1, 1000)
                pkt.pts = pkt.dts = int(t0 * 1000)
                pkt.duration = int((t1 - t0) * 1000)
                out.mux(pkt)
        for st in (v, a1, a2):
            for p in st.encode():
                out.mux(p)
    return str(path)


def make_mp3(path, seconds=1.0, cover: bytes | None = None, title="Song", artist="Band", album="Record"):
    """An MP3 with ID3 tags and, when given, a cover picture (APIC)."""
    with av.open(str(path), "w", format="mp3") as out:
        out.metadata.update({"title": title, "artist": artist, "album": album})
        a = out.add_stream("libmp3lame" if "libmp3lame" in av.codecs_available else "mp2", rate=44100)
        a.cctx.layout = "stereo"
        n = 0
        while n < seconds * 44100:
            fr = av.AudioFrame(format=a.codec_context.format.name, layout="stereo", samples=1152)
            for pl in fr.planes:
                pl.update(bytes(pl.buffer_size))
            fr.sample_rate, fr.pts, fr.time_base = 44100, n, Fraction(1, 44100)
            n += 1152
            for p in a.encode(fr):
                out.mux(p)
        for p in a.encode():
            out.mux(p)
    return str(path)


def jpeg(color=(200, 10, 10), size=(60, 90)) -> bytes:
    import io

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()
