"""
Converted playback as HLS: a playlist of six-second MPEG-TS segments made on demand.

The live MP4 stream (video_compat.py) restarts its conversion on every seek and its clock
starts wherever the restart landed. HLS gives the player the whole timeline at once: the
playlist lists every segment of the film, each one starts with a keyframe the encoder is told
to make at that exact time, and a segment is only converted when the player asks for it or
for one just before it. Seeking far away restarts the encoder at that segment; seeking back
to a segment already made serves the file.

All in-process with PyAV (one continuous H.264 + AAC encode, its packets split into one
MPEG-TS file per segment); segments live in data/cache/hls/<session> on the system disk, and
the ones far behind the player are removed as it moves on. A session lasts while it is used
and is removed after five idle minutes. The audio track, 5.1, a burned-in picture subtitle and
the quality are chosen when the session is made (another choice is another session). Text
subtitles are not part of the stream: the film's clock starts at 0, so /fs/subtitles fits it.

All audio tracks in one stream (the person's Videos setting, off unless turned on): a film with
two or more audio tracks gets a master playlist with each track as its own HLS audio rendition
(up to MAX_RENDITIONS). The picture is converted once, without sound; each track's segments are
made only when the player asks for them (AAC, copied when the track is AAC-LC already), so the
player switches the sound at once and only the track it plays costs anything.

A video inside an open encrypted folder gets no session (its segments would be readable on the
system disk; NSEC-3): the player streams it live instead. Segment folders no live session owns
(left by a restart mid-film) are removed by the scheduler's sweep.
"""

from __future__ import annotations

import io
import logging
import math
import os
import re
import secrets
import shutil
import threading
import time
from fractions import Fraction

from backend.services import media_info
from backend.services.video_pipeline import (
    AudioEncoder,
    Burner,
    Options,
    Picture,
    base_time,
    hdr_transfer,
    open_source,
    pick_audio,
    pick_burn,
    scaled,
)

logger = logging.getLogger("kiboto.hls")

SEGMENT_S = 6.0
AHEAD = 4  # segments made ahead of the newest one asked for
NEAR = 3  # a request this many segments past what is being made waits instead of restarting
KEEP_BEHIND = 15  # segments further behind the player than this are removed
IDLE_S = 300.0  # a session nobody asked anything of for this long is removed
PRODUCER_IDLE_S = 60.0  # the encoder stops (and frees its slot) when nothing was asked for this long
MAX_SESSIONS = 4
MAX_PER_PERSON = 2
SEGMENT_WAIT_S = 45.0
MAX_RENDITIONS = 8  # audio tracks a master playlist offers at most (all audio tracks in one stream)
VIDEO_PLAYLIST = "video.m3u8"

_sessions: dict[str, Session] = {}
_lock = threading.Lock()
_sweeper: list[threading.Thread] = []


class Busy(RuntimeError):
    retry_after = 5


def cache_dir() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "hls")


class Session:
    def __init__(self, owner: str, path: str, opts: Options, duration: float, tracks: list[dict] | None = None):
        self.id = secrets.token_urlsafe(12)
        self.owner, self.path, self.opts, self.duration = owner, path, opts, duration
        self.count = max(1, math.ceil(duration / SEGMENT_S - 1e-6))
        self.dir = os.path.join(cache_dir(), self.id)
        self.touched = time.monotonic()
        self.cond = threading.Condition()
        self.next_index = -1  # the segment the encoder is writing now (-1: not running)
        self.wanted = 0
        self.run_id = 0
        self.error: str | None = None
        # all audio tracks in one stream: the renditions offered (empty: the sound is in the segments)
        self.tracks = list(tracks or [])
        self.audio = {int(t["index"]): AudioRendition(self, t) for t in self.tracks}

    def rendition(self, index: int) -> AudioRendition:
        r = self.audio.get(index)
        if r is None:
            raise LookupError("no such audio track")
        r.touched = self.touched = time.monotonic()
        return r

    def seg_file(self, n: int) -> str:
        return os.path.join(self.dir, f"{n}.ts")

    def seg_length(self, n: int) -> float:
        return max(0.001, min(SEGMENT_S, self.duration - n * SEGMENT_S))

    def public(self) -> dict:
        return {
            "session": self.id,
            "duration": self.duration,
            "segment_seconds": SEGMENT_S,
            "segments": self.count,
            "audio_tracks": [int(t["index"]) for t in self.tracks],  # [] unless all tracks are in the stream
        }


class AudioRendition(Session):
    """One audio track of a session with all audio tracks in one stream: its own segments, in a
    folder of the session's, made by an encoder of its own only while the player asks for them."""

    def __init__(self, parent: Session, track: dict):
        self.parent, self.index = parent, int(track["index"])
        self.id = f"{parent.id}-a{self.index}"
        self.owner, self.path, self.opts, self.duration = parent.owner, parent.path, parent.opts, parent.duration
        self.count = parent.count
        self.dir = os.path.join(parent.dir, f"a{self.index}")
        self.touched = time.monotonic()
        self.cond = threading.Condition()
        self.next_index, self.wanted, self.run_id = -1, 0, 0
        self.error = None
        self.tracks, self.audio = [], {}


def playlist(session: Session, prefix: str = "") -> str:
    """A media playlist: every segment of the film (prefix: an audio rendition's, "a<track>-")."""
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        f"#EXT-X-TARGETDURATION:{math.ceil(SEGMENT_S)}",
        "#EXT-X-MEDIA-SEQUENCE:0",
    ]
    for n in range(session.count):
        lines += [f"#EXTINF:{session.seg_length(n):.3f},", f"{prefix}{n}.ts"]
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def audio_playlist(session: Session, index: int) -> str:
    session.rendition(index)  # LookupError: not one of the session's tracks
    return playlist(session, f"a{index}-")


# --- all audio tracks in one stream ----------------------------------------------------------

_LANG_TAG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*$")
_BITRATE = {"original": 8_000_000, "1080": 6_000_000, "720": 3_500_000, "phone": 1_500_000}


def renditions(streams: list[dict] | None, wanted: int | None) -> list[dict]:
    """The audio tracks a master playlist offers, in the file's order: all of them up to
    MAX_RENDITIONS; past that the chosen and the default track first, then the others, leaving out
    a track that only repeats an earlier one's language and title in another codec."""
    tracks = [t for t in streams or [] if isinstance(t, dict) and isinstance(t.get("index"), int)]
    if len(tracks) <= MAX_RENDITIONS:
        return tracks

    def same(t: dict) -> tuple:
        return (str(t.get("language") or "").lower(), str(t.get("title") or "").strip().lower())

    first = [t for t in tracks if t["index"] == wanted] + [t for t in tracks if t.get("default")]
    kept: list[dict] = []
    for t in first + tracks:
        if len(kept) >= MAX_RENDITIONS or t in kept:
            continue
        if t not in first and any(same(k) == same(t) for k in kept):
            continue  # the same sound in another codec (TrueHD and its AC-3 copy)
        kept.append(t)
    return sorted(kept, key=lambda t: t["index"])


def _attr(text: str) -> str:
    """A value fit for a quoted playlist attribute: no quotes, commas kept, no line breaks."""
    return re.sub(r"[\x00-\x1f\x7f\"]", "", text).strip()[:60]


def _names(tracks: list[dict]) -> list[str]:
    """Each rendition's NAME, unique in the group as the HLS rules ask: language and title."""
    names: list[str] = []
    for i, t in enumerate(tracks):
        lang = str(t.get("language") or "")
        lang = "" if lang.lower() in ("und", "zxx", "mis", "mul") else lang
        name = _attr(" · ".join(x for x in (lang, str(t.get("title") or "")) if x)) or f"Track {i + 1}"
        base, k = name, 2
        while name in names:
            name, k = f"{base} ({k})", k + 1
        names.append(name)
    return names


def default_rendition(tracks: list[dict], wanted: int | None) -> int | None:
    """The track the player starts with: the one asked for (the person's language), else the
    file's default, else the first."""
    indices = [t["index"] for t in tracks]
    if wanted in indices:
        return wanted
    return next((t["index"] for t in tracks if t.get("default")), indices[0] if indices else None)


def master(session: Session) -> str:
    """The master playlist of a session with all audio tracks in one stream: each audio track an
    EXT-X-MEDIA rendition of one group (DEFAULT=YES on the one the player starts with), and the
    picture without sound as the only variant."""
    tracks = session.tracks
    start = default_rendition(tracks, session.opts.audio)
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-INDEPENDENT-SEGMENTS"]
    for t, name in zip(tracks, _names(tracks), strict=True):
        on = "YES" if t["index"] == start else "NO"
        lang = str(t.get("language") or "")
        attrs = [
            "TYPE=AUDIO",
            'GROUP-ID="audio"',
            f'NAME="{name}"',
            *([f'LANGUAGE="{lang}"'] if _LANG_TAG.match(lang) and lang.lower() != "und" else []),
            f"DEFAULT={on}",
            f"AUTOSELECT={on}",
            f'CHANNELS="{_out_channels(t, session.opts)}"',
            f'URI="a{t["index"]}.m3u8"',
        ]
        lines.append("#EXT-X-MEDIA:" + ",".join(attrs))
    rate = _BITRATE.get(session.opts.quality, 3_500_000) + 160_000
    lines += [f'#EXT-X-STREAM-INF:BANDWIDTH={rate},AUDIO="audio"', VIDEO_PLAYLIST]
    return "\n".join(lines) + "\n"


def _out_channels(track: dict, opts: Options) -> int:
    """The channels a track's rendition has: 5.1 only when asked for and the track has six or more."""
    return 6 if opts.channels == 6 and int(track.get("channels") or 2) >= 6 else 2


# --- sessions --------------------------------------------------------------------------------


def offered(path: str) -> bool:
    """Whether HLS sessions are made for this file: not inside an encrypted folder."""
    from backend.encrypted_places import inside_encrypted

    return not inside_encrypted(path)


def create(path: str, owner: str, opts: Options, all_audio: bool = False) -> Session:
    """A new session; all_audio: every audio track as its own rendition (two or more tracks)."""
    if not offered(path):
        raise ValueError("not offered inside an encrypted folder")
    info = media_info.probe(path) or {}
    duration = float(info.get("duration") or 0)
    if not info.get("video") or duration <= 0:
        raise ValueError("not a video with a known length")
    tracks = renditions(info.get("audio_streams"), opts.audio) if all_audio else []
    sweep()
    with _lock:
        mine = sorted((s for s in _sessions.values() if s.owner == owner), key=lambda s: s.touched)
        while len(mine) >= MAX_PER_PERSON:  # a person's oldest session makes way for the new one
            _drop(mine.pop(0))
        if len(_sessions) >= MAX_SESSIONS:
            raise Busy("Too many videos are being played at once")
        s = Session(owner, path, opts, duration, tracks if len(tracks) >= 2 else None)
        _sessions[s.id] = s
    os.makedirs(s.dir, exist_ok=True)
    for r in s.audio.values():
        os.makedirs(r.dir, exist_ok=True)
    _start_sweeper()
    return s


def get(session_id: str, owner: str) -> Session:
    with _lock:
        s = _sessions.get(session_id)
    if s is None or s.owner != owner:
        raise LookupError("no such session")
    s.touched = time.monotonic()
    return s


def close(session_id: str, owner: str) -> None:
    s = get(session_id, owner)
    with _lock:
        _drop(s)


def _drop(s: Session) -> None:
    """Called with _lock held."""
    _sessions.pop(s.id, None)
    for x in (s, *s.audio.values()):
        with x.cond:
            x.run_id += 1  # the running encoder sees it is no longer wanted and stops
            x.cond.notify_all()
    shutil.rmtree(s.dir, ignore_errors=True)


def sweep(now: float | None = None) -> int:
    now = time.monotonic() if now is None else now
    with _lock:
        stale = [s for s in _sessions.values() if now - s.touched > IDLE_S]
        for s in stale:
            _drop(s)
    return len(stale)


def clear_leftovers() -> int:
    """Removes the segment folders no live session owns (a restart mid-film leaves them); returns
    how many went."""
    try:
        names = os.listdir(cache_dir())
    except OSError:
        return 0
    gone = 0
    with _lock:
        live = set(_sessions)
        for name in names:
            folder = os.path.join(cache_dir(), name)
            if name in live or os.path.islink(folder) or not os.path.isdir(folder):
                continue
            shutil.rmtree(folder, ignore_errors=True)
            gone += 1
    return gone


def _start_sweeper() -> None:
    with _lock:
        if _sweeper and _sweeper[0].is_alive():
            return

        def loop():
            while True:
                time.sleep(60)
                sweep()
                with _lock:
                    if not _sessions:
                        _sweeper.clear()
                        return

        t = threading.Thread(target=loop, name="hls-sweep", daemon=True)
        _sweeper[:] = [t]
        t.start()


# --- segments --------------------------------------------------------------------------------


def segment(s: Session, n: int, wait: float | None = None) -> str:
    """The file of segment n, converting it (and the ones after) when it isn't made yet."""
    wait = SEGMENT_WAIT_S if wait is None else wait
    if not 0 <= n < s.count:
        raise LookupError("no such segment")
    target = s.seg_file(n)
    deadline = time.monotonic() + wait
    with s.cond:
        s.wanted = n
        s.cond.notify_all()
        if not os.path.exists(target) and not (0 <= s.next_index <= n <= s.next_index + NEAR):
            _start(s, n)
        while not os.path.exists(target):
            if s.error:
                raise RuntimeError(s.error)
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("segment not ready")
            if s.next_index < 0 or s.next_index > n:
                _start(s, n)  # the encoder stopped, or ran past it without writing it
            s.cond.wait(min(left, 1.0))
    _trim(s, n)
    return target


def _trim(s: Session, playing: int) -> None:
    for name in os.listdir(s.dir):
        stem = name.split(".", 1)[0]
        if stem.isdigit() and int(stem) < playing - KEEP_BEHIND:
            try:
                os.remove(os.path.join(s.dir, name))
            except OSError:
                logger.debug("Could not remove an old segment", exc_info=True)


def _start(s: Session, n: int) -> None:
    """Starts the encoder at segment n (called with s.cond held); a running one is told to stop.
    An audio rendition's encoder takes no conversion slot: sound alone costs little."""
    from backend.services import video_compat

    sound = isinstance(s, AudioRendition)
    s.run_id += 1
    run = s.run_id
    s.next_index = n
    s.wanted = n
    s.error = None
    s.cond.notify_all()

    def work():
        if not sound and not video_compat.take_slot(f"hls:{s.id}"):
            with s.cond:
                if s.run_id == run:
                    s.error = "busy"
                    s.next_index = -1
                    s.cond.notify_all()
            return
        import av
        from av.error import FFmpegError

        try:
            (_AudioProducer if sound else _Producer)(s, run).run(n)
        except (FFmpegError, OSError, ValueError, LookupError, RuntimeError, TypeError) as e:
            logger.warning("HLS conversion failed for %s: %s", os.path.basename(s.path), e)
            with s.cond:
                if s.run_id == run:
                    s.error = "failed"
        finally:
            if not sound:
                video_compat.give_slot(f"hls:{s.id}")
            with s.cond:
                if s.run_id == run:
                    s.next_index = -1
                s.cond.notify_all()

    threading.Thread(target=work, name="hls-producer", daemon=True).start()


class _Producer:
    """One continuous encode from a segment on, split into a file per segment."""

    def __init__(self, s: Session, run: int):
        self.s, self.run_id = s, run
        self.seg: tuple | None = None  # (container, video stream, audio stream, index, tmp path)
        self.pending_audio: list = []
        self.idle_since = time.monotonic()

    def _alive(self) -> bool:
        return self.s.run_id == self.run_id

    def _pace(self, n: int) -> bool:
        """Waits while the encoder is far enough ahead of the player; False when it should stop."""
        s = self.s
        with s.cond:
            while self._alive() and n > s.wanted + AHEAD:
                if time.monotonic() - s.touched > PRODUCER_IDLE_S:
                    return False
                s.cond.wait(1.0)
            return self._alive()

    def _open_segment(self, n: int, vout, aout) -> None:
        import av

        self._close_segment()
        tmp = f"{self.s.seg_file(n)}.{self.run_id}.part"
        c = av.open(tmp, "w", format="mpegts")
        sv = c.add_stream_from_template(vout)
        sa = c.add_stream_from_template(aout) if aout is not None else None
        self.seg = (c, sv, sa, n, tmp)
        with self.s.cond:
            self.s.next_index = n
            self.s.cond.notify_all()

    def _close_segment(self) -> None:
        if self.seg is None:
            return
        c, _sv, _sa, n, tmp = self.seg
        c.close()
        os.replace(tmp, self.s.seg_file(n))
        self.seg = None
        with self.s.cond:
            self.s.cond.notify_all()

    def _mux_audio(self, packets, seg_end: float) -> None:
        # the encoder's priming packet sits before 0; MPEG-TS would shift the whole segment for it
        self.pending_audio.extend(p for p in packets if p.pts is None or p.pts >= 0)
        if self.seg is None:
            return
        c, _sv, sa, _n, _tmp = self.seg
        keep = []
        for p in self.pending_audio:
            if p.pts is not None and float(p.pts * p.time_base) >= seg_end:
                keep.append(p)
            else:
                p.stream = sa
                c.mux(p)
        self.pending_audio = keep

    def run(self, first: int) -> None:
        import av

        s = self.s
        with open_source(s.path) as src:
            vin = media_info.main_video(src)
            if vin is None:
                raise ValueError("no video stream")
            vin.codec_context.thread_type = "AUTO"
            ain = None if s.tracks else pick_audio(src, s.opts.audio)  # renditions carry the sound
            sub = pick_burn(src, s.opts.burn)
            base = base_time(src)
            t0 = first * SEGMENT_S
            if t0 > 0:
                src.seek(int((base + t0) * 1_000_000))
            holder = av.open(io.BytesIO(), "w", format="mpegts")  # holds the encoders; never written
            vout, picture, w, h = self._video_encoder(holder, vin)
            audio = AudioEncoder(holder, ain, s.opts.channels, s.opts.night) if ain is not None else None
            if audio is not None:
                audio.aout.codec_context.open()
            holder.start_encoding()  # fills in the streams' parameters that each segment copies
            burner = Burner(sub, w, h, base) if sub is not None else None
            state = {"n": first, "next_cut": t0, "last": -1}
            wanted = [vin] + ([ain] if ain is not None else []) + ([sub] if sub is not None else [])
            for packet in src.demux(*wanted):
                if not self._alive():
                    break
                # A demux flush packet can have stream_index 0 even for the audio stream.
                stream = packet.stream
                if stream is None:
                    continue
                if stream.index == vin.index:
                    if not self._video(packet, base, t0, picture, burner, vout, audio, state):
                        break
                elif burner is not None and sub is not None and stream.index == sub.index:
                    burner.packet(packet)
                elif audio is not None:
                    self._audio(packet, base, t0, audio, state)
            else:
                self._finish(vout, audio, state)
            if self.seg is not None:  # stopped part-way through a segment: it is not kept
                self.seg[0].close()
                os.remove(self.seg[4])
                self.seg = None
            holder.close()

    def _video_encoder(self, holder, vin):
        from backend.services import video_compat

        fps = vin.average_rate or Fraction(25, 1)
        w, h = scaled(vin.codec_context.width, vin.codec_context.height, self.s.opts.quality)
        codec = video_compat.pick_encoder()
        pix = "nv12" if codec == "h264_qsv" else "yuv420p"
        vout = holder.add_stream(codec, rate=fps)
        cc = vout.codec_context
        cc.width, cc.height, cc.pix_fmt = w, h, pix
        cc.time_base = Fraction(1, 90_000)
        gop = str(int(round(float(fps) * SEGMENT_S)))
        from backend.services.video_pipeline import QUALITY_CRF, QUALITY_QSV

        if codec == "h264_qsv":
            cc.options = {
                "preset": "veryfast",
                "global_quality": QUALITY_QSV[self.s.opts.quality],
                "g": gop,
                "bf": "0",
            }
        else:
            cc.options = {
                "preset": "veryfast",
                "crf": QUALITY_CRF[self.s.opts.quality],
                "g": gop,
                "bf": "0",
                "forced-idr": "1",
                "x264-params": "repeat-headers=1",
            }
        cc.open()
        return vout, Picture(w, h, pix, hdr_transfer(vin)), w, h

    def _video(self, packet, base, t0, picture, burner, vout, audio, state) -> bool:
        import av
        from av.video.frame import PictureType

        for frame in packet.decode():
            if not isinstance(frame, av.VideoFrame) or frame.time is None:
                continue
            t = frame.time - base
            if t < t0 - 1e-6:
                continue
            ready = picture.convert(frame)
            if burner is not None:
                ready = burner.draw(ready, t, picture.pix)
            pts = max(state["last"] + 1, int(round(t * 90_000)))
            state["last"] = pts
            ready.pts, ready.time_base = pts, Fraction(1, 90_000)
            if t >= state["next_cut"] - 1e-6:
                ready.pict_type = PictureType.I  # each segment starts on a keyframe
                state["next_cut"] += SEGMENT_S
            for p in vout.encode(ready):
                if not self._place_video(p, vout, audio, state):
                    return False
        return True

    def _place_video(self, p, vout, audio, state) -> bool:
        t = float(p.pts * p.time_base) if p.pts is not None else 0.0
        n = state["n"]
        if self.seg is None or (p.is_keyframe and t >= (self.seg[3] + 1) * SEGMENT_S - 1e-3):
            if self.seg is not None:
                n = self.seg[3] + 1
                self._mux_audio([], n * SEGMENT_S)  # the finished segment's audio, then it is ready
                self._close_segment()
            if n >= self.s.count or not self._pace(n):
                return False
            self._open_segment(n, vout, audio.aout if audio else None)
            state["n"] = n
            self._mux_audio([], (n + 1) * SEGMENT_S)
        c, sv, _sa, _n, _tmp = self.seg  # type: ignore[misc]
        p.stream = sv
        c.mux(p)
        return True

    def _audio(self, packet, base, t0, audio, state) -> None:
        import av

        for frame in packet.decode():
            if not isinstance(frame, av.AudioFrame) or frame.time is None or frame.time - base < t0:
                continue
            # the AAC clock is the film's own (from 0), so segments line up with the video
            packets = list(audio.frames(frame, base))
            seg_end = ((self.seg[3] if self.seg else state["n"]) + 1) * SEGMENT_S
            self._mux_audio(packets, seg_end)

    def _finish(self, vout, audio, state) -> None:
        for p in vout.encode():
            if not self._place_video(p, vout, audio, state):
                return
        if audio is not None:
            self._mux_audio(list(audio.flush()), float("inf"))
        self._mux_audio([], float("inf"))
        self._close_segment()


def copies_as_is(ain, opts: Options) -> bool:
    """Whether an audio rendition copies the track instead of converting it: AAC-LC already, with
    no more channels than asked for and night mode off (its filters need the sound decoded)."""
    cc = ain.codec_context
    channels = getattr(getattr(cc, "layout", None), "nb_channels", 0) or 0
    return (
        (cc.name or "") == "aac"
        and str(getattr(cc, "profile", "") or "") == "LC"
        and 0 < channels <= (6 if opts.channels == 6 else 2)
        and not opts.night
    )


class _AudioProducer(_Producer):
    """One audio rendition's segments from a segment on: the track alone, converted to AAC (or
    copied, copies_as_is), on the film's own clock like the sound of a whole segment, cut every
    SEGMENT_S seconds."""

    def run(self, first: int) -> None:
        import av

        r = self.s
        with open_source(r.path) as src:
            ain = pick_audio(src, getattr(r, "index", None))
            if ain is None:
                raise LookupError("no such audio track")
            base = base_time(src)
            t0 = first * SEGMENT_S
            if t0 > 0:
                src.seek(int((base + t0) * 1_000_000))
            holder = av.open(io.BytesIO(), "w", format="mpegts")  # holds the encoder; never written
            audio = None
            if copies_as_is(ain, r.opts):
                aout = holder.add_stream_from_template(ain)
            else:
                audio = AudioEncoder(holder, ain, r.opts.channels, r.opts.night)
                audio.aout.codec_context.open()
                aout = audio.aout
            holder.start_encoding()
            self.n = first
            for packet in src.demux(ain):
                if not self._alive():
                    break
                if not self._place_all(self._sound(packet, base, t0, audio), aout):
                    break
            else:
                tail = list(audio.flush()) if audio is not None else []
                if self._place_all(tail, aout):
                    self._close_rest(aout)
            if self.seg is not None:  # stopped part-way through a segment: it is not kept
                self.seg[0].close()
                os.remove(self.seg[4])
                self.seg = None
            holder.close()

    def _sound(self, packet, base: float, t0: float, audio) -> list:
        """The packets for one packet of the track: encoded from its frames, or the packet itself
        moved onto the film's clock."""
        import av

        if audio is not None:
            out = []
            for frame in packet.decode():
                if isinstance(frame, av.AudioFrame) and frame.time is not None and frame.time - base >= t0:
                    out += list(audio.frames(frame, base))
            return out
        if packet.pts is None or packet.time_base is None or not packet.size:
            return []
        shift = int(round(base / packet.time_base))
        if float((packet.pts - shift) * packet.time_base) < t0 - 1e-3:
            return []
        packet.pts -= shift
        if packet.dts is not None:
            packet.dts -= shift
        return [packet]

    def _place_all(self, packets, aout) -> bool:
        for p in packets:
            if p.pts is not None and p.pts < 0:
                continue  # the encoder's priming packet sits before 0 (see _mux_audio)
            t = float(p.pts * p.time_base) if p.pts is not None else 0.0
            n = self.n  # the segment this packet goes in, open or not yet
            while t >= (n + 1) * SEGMENT_S - 1e-3 and n + 1 < self.s.count:
                if self.seg is None and not self._open_audio(n, aout):
                    return False
                self._close_segment()  # a segment is ready once the next one's sound arrives
                n = self.n = n + 1
            if self.seg is None and not self._open_audio(n, aout):
                return False
            c, _sv, sa, _n, _tmp = self.seg  # type: ignore[misc]
            p.stream = sa
            c.mux(p)
        return True

    def _open_audio(self, n: int, aout) -> bool:
        import av

        if not self._pace(n):
            return False
        tmp = f"{self.s.seg_file(n)}.{self.run_id}.part"
        c = av.open(tmp, "w", format="mpegts")
        sa = c.add_stream_from_template(aout)
        self.seg = (c, None, sa, n, tmp)
        self.n = n
        with self.s.cond:
            self.s.next_index = n
            self.s.cond.notify_all()
        return True

    def _close_rest(self, aout) -> None:
        """The track ended: its last segment, and any after it (a track shorter than the film) as
        segments without sound, so the player never waits for them."""
        while self.n < self.s.count:
            if self.seg is None:
                if not self._open_audio(self.n, aout):
                    return
                self.seg[0].start_encoding()  # type: ignore[index]
            self._close_segment()
            self.n += 1
