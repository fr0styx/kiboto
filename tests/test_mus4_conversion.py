"""music-4: conversion v2 of Kiboto's own music server.

A conversion is written into a kept file (data/cache/music-conv, named by a hash) as fast as one core
allows, and the answer follows the file while it grows. Covered: the plan (the person's own format,
bit rates kept within 32–320 kbps and 510 for Opus, a missing encoder); a repeat play, and a player
asking for a range, get the kept file with ranges; two players asking for one song share one
conversion; timeOffset converts from a point on and keeps nothing; estimateContentLength gives an exact
length, padded at the end (an MP4 "free" box for M4A); a busy server makes a player wait for a slot or
a kept copy and only then sends the original; a conversion that fails before its first bytes sends the
original; each person has at most MAX_STREAMS answers at once; kept conversions are trimmed to their
cap (the administrator's choice), parts a stopped Kiboto left go, and turning the server off drops
them; the person's format and the administrator's cap through the API; slots by cores."""

from __future__ import annotations

import io
import math
import os
import struct
import threading
import time
import wave

import pytest

from backend.api import subsonic
from backend.services import music_phones, music_stream, share_access
from tests.test_mkts_music_server import (  # noqa: F401  (music: the fixture, by name)
    REAL_START_CONVERSION,
    _call,
    _json,
    _ok,
    _on,
    _password,
    _person,
    _phone,
    music,
)

SECONDS = 4.0


@pytest.fixture(autouse=True)
def _real_conversions(monkeypatch):
    monkeypatch.setattr(music_stream, "start_conversion", REAL_START_CONVERSION)
    monkeypatch.setattr(music_stream, "WAIT_S", 2.0)
    monkeypatch.setattr(music_stream, "POLL_S", 0.02)


def _wav(seconds: float) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        frames = (
            struct.pack("<hh", int(6000 * math.sin(i / 15)), int(4000 * math.sin(i / 7)))
            for i in range(int(44100 * seconds))
        )
        w.writeframes(b"".join(frames))
    return buf.getvalue()


def _flac(path, seconds=SECONDS):
    """A lossless song of a few seconds, as a player would want converted."""
    import av

    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(io.BytesIO(_wav(seconds)), "r") as src, av.open(str(path), "w", format="flac") as out:
        out.metadata.update(title="Long Tide", artist="Ana Moss", album="Tides", track="9")
        st = out.add_stream("flac", rate=44100)
        st.cctx.layout = "stereo"
        for frame in src.decode(src.streams.audio[0]):
            frame.pts = None
            for p in st.encode(frame):
                out.mux(p)
        for p in st.encode():
            out.mux(p)


@pytest.fixture
def ready(client, auth_headers, music):
    """The server on with a lossless song added; sam with a phone: (song, call(method, **args), headers
    of sam's own sign-in, sam)."""
    _flac(music / "Ana Moss" / "Tides" / "09 Long.flac")
    _on(client, auth_headers)
    user, h = _person(client)
    pw = _password(client, h)
    phone = _phone()

    def call(method, headers=None, **args):
        params = {"u": user["username"], "p": pw, "v": "1.16.1", "c": "test", "f": "json", **args}
        return phone.get(f"/rest/{method}", params=params, headers=headers or {})

    song = next(s for s in _ok(call("search3", query="long"))["searchResult3"]["song"])
    assert song["suffix"] == "flac"
    return song, call, h, user


def _kept():
    folder = music_stream.conv_dir()
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def _seconds(data: bytes) -> float:
    import av

    with av.open(io.BytesIO(data), "r") as c:
        return sum(float(f.samples) / f.sample_rate for f in c.decode(audio=0))


def _wait_kept(n=1):
    """Conversions still being written are done (their own event), and n are kept."""
    for job in list(music_stream._JOBS.values()):
        assert job.done.wait(10)
    names = [k for k in _kept() if not k.endswith(".part")]
    assert len(names) >= n, names


# --- the plan -------------------------------------------------------------------------------------


def test_plan_uses_the_persons_format_keeps_bit_rates_in_range_and_never_makes_a_song_bigger(monkeypatch):
    flac = {"suffix": "flac", "bitrate": 900}
    mp3 = {"suffix": "mp3", "bitrate": 128}
    assert music_stream.plan(flac, 128, "") == ("mp3", 128)
    assert music_stream.plan(flac, 128, "", "opus") == ("opus", 128)
    assert music_stream.plan(flac, 128, "", "nope") == ("mp3", 128)
    assert music_stream.plan(flac, 128, "aac", "opus") == ("aac", 128)  # the player's word wins
    assert music_stream.plan(flac, 0, "m4a") == ("m4a", 192)
    assert music_stream.plan(flac, 8, "mp3") == ("mp3", 32)
    assert music_stream.plan(flac, 9000, "mp3") == ("mp3", 320)
    assert music_stream.plan(flac, 9000, "opus") == ("opus", 510)
    assert music_stream.plan(mp3, 320, "", "opus") is None  # a lossy song is never made bigger
    assert music_stream.plan(mp3, 0, "", "opus") is None
    assert music_stream.plan({"suffix": "M4A", "bitrate": 128}, 0, "m4a") is None
    monkeypatch.setattr(music_stream, "_USABLE", {"opus": False, "mp3": True})
    assert music_stream.plan(flac, 96, "opus") == ("mp3", 96)
    assert "opus" in music_stream.missing_formats() and "mp3" not in music_stream.missing_formats()
    monkeypatch.setattr(music_stream, "_USABLE", {"opus": False, "mp3": False})
    assert music_stream.plan(flac, 96, "opus") is None
    monkeypatch.setattr(music_stream, "_USABLE", {})
    assert music_stream.usable("mp3") and music_stream.usable("m4a")
    assert music_stream.start_conversion("/etc/passwd", "mp3", 64) is None


def test_slots_follow_the_cores_and_the_extension_is_announced(ready):
    assert [music_stream.slots_for(n) for n in (1, 2, 4, 6, 8, 12, 64)] == [2, 2, 2, 3, 4, 6, 6]
    assert 2 <= music_stream.MAX_CONVERSIONS <= 6
    _song, call, _h, _user = ready
    names = {e["name"] for e in _ok(call("getOpenSubsonicExtensions"))["openSubsonicExtensions"]}
    assert "transcodeOffset" in names
    assert _json(call("stream", id=_song["id"], maxBitRate=64, timeOffset="soon"))["error"]["code"] == 0


# --- converted into a kept file -------------------------------------------------------------------


def test_a_conversion_is_kept_and_a_repeat_play_gets_it_with_ranges(ready):
    song, call, _h, _user = ready
    first = call("stream", id=song["id"], maxBitRate=96)
    assert first.status_code == 200 and first.headers["content-type"] == "audio/mpeg"
    assert first.content[:3] == b"ID3" and abs(_seconds(first.content) - SECONDS) < 0.2
    _wait_kept()
    names = _kept()
    assert len(names) == 1 and names[0].endswith(".mp3")
    assert "Long" not in names[0] and "Tide" not in names[0]  # hashes, never song names
    kept = os.path.join(music_stream.conv_dir(), names[0])
    again = call("stream", id=song["id"], maxBitRate=96)
    with open(kept, "rb") as f:
        assert again.status_code == 200 and again.content == f.read()
    assert again.headers["content-length"] == str(os.path.getsize(kept))
    part = call("stream", headers={"Range": "bytes=100-199"}, id=song["id"], maxBitRate=96)
    assert part.status_code == 206 and part.content == again.content[100:200]
    other = call("stream", id=song["id"], maxBitRate=64)  # another bit rate is another file
    assert other.status_code == 200
    _wait_kept(2)


def test_a_player_asking_for_a_range_gets_the_whole_conversion_kept(ready):
    song, call, _h, _user = ready
    r = call("stream", headers={"Range": "bytes=0-1"}, id=song["id"], format="m4a", maxBitRate=128)
    assert r.status_code == 206 and r.headers["content-type"] == "audio/mp4"
    assert r.headers["content-range"].startswith("bytes 0-1/") and len(r.content) == 2
    whole = call("stream", id=song["id"], format="m4a", maxBitRate=128)
    assert whole.content[4:8] == b"ftyp" and abs(_seconds(whole.content) - SECONDS) < 0.2
    assert [n.rsplit(".", 1)[1] for n in _kept()] == ["m4a"]


def test_two_players_asking_for_one_song_share_one_conversion(ready, monkeypatch):
    song, call, _h, _user = ready
    started, first_in, joined = [], threading.Event(), threading.Event()
    real, real_try = music_stream._convert, music_stream.Ticket._try
    gate = threading.Event()

    def slow(*a, **k):
        started.append(1)
        first_in.set()
        gate.wait(5)
        return real(*a, **k)

    def watching(self):
        got = real_try(self)
        if isinstance(got, music_stream.Converted) and got.job is not None and got.job.readers >= 2:
            joined.set()
        return got

    monkeypatch.setattr(music_stream, "_convert", slow)
    monkeypatch.setattr(music_stream.Ticket, "_try", watching)
    answers = []
    players = [
        threading.Thread(target=lambda: answers.append(call("stream", id=song["id"], format="opus"))) for _ in "ab"
    ]
    players[0].start()
    assert first_in.wait(10)
    players[1].start()
    assert joined.wait(10)  # the second player follows the first one's conversion
    gate.set()
    for p in players:
        p.join(20)
    assert len(started) == 1 and len(answers) == 2
    assert answers[0].content == answers[1].content and answers[0].content[:4] == b"OggS"


def test_time_offset_converts_from_a_point_and_keeps_nothing(ready):
    song, call, _h, _user = ready
    r = call("stream", id=song["id"], maxBitRate=128, timeOffset="2.5")
    assert r.status_code == 200 and abs(_seconds(r.content) - (SECONDS - 2.5)) < 0.3
    assert _kept() == []  # neither the conversion nor its part is left
    assert music_stream._JOBS == {}


def test_estimated_length_holds_padded_at_the_end_then_the_exact_one(ready):
    song, call, _h, _user = ready
    r = call("stream", id=song["id"], format="mp3", maxBitRate=128, estimateContentLength="true")
    want = music_stream.estimate(song["duration"], 128, "mp3")
    assert want and int(r.headers["content-length"]) == want == len(r.content)
    assert r.content.endswith(b"\0" * 64) and abs(_seconds(r.content.rstrip(b"\0")) - SECONDS) < 0.2
    _wait_kept()
    exact = call("stream", id=song["id"], format="mp3", maxBitRate=128, estimateContentLength="true")
    assert int(exact.headers["content-length"]) == len(exact.content) < want
    m4a = call("stream", id=song["id"], format="m4a", maxBitRate=96, estimateContentLength="true", timeOffset=1)
    want = music_stream.estimate(song["duration"] - 1, 96, "m4a")
    assert len(m4a.content) == want
    box = m4a.content.rfind(b"free")
    assert box > 0 and struct.unpack(">I", m4a.content[box - 4 : box])[0] == want - (box - 4)
    assert music_stream.estimate(0, 128) == 0
    assert music_stream._padding(4, "m4a") == [b"\0\0\0\0"]


def test_a_conversion_that_fails_before_its_first_bytes_sends_the_original(ready, music):
    song, call, _h, _user = ready

    def broken(*_a, **_k):
        raise IndexError("no sound track")

    with pytest.MonkeyPatch.context() as m:
        m.setattr(music_stream, "_convert", broken)
        r = call("stream", id=song["id"], maxBitRate=96)
    assert r.content == (music / song["path"]).read_bytes()
    assert _kept() == []


# --- a busy server --------------------------------------------------------------------------------


def _hold_slots():
    for _ in range(music_stream.MAX_CONVERSIONS):
        assert music_stream._SLOTS.acquire(blocking=False)


def _free_slots():
    for _ in range(music_stream.MAX_CONVERSIONS):
        music_stream._SLOTS.release()


def test_a_busy_server_makes_the_player_wait_for_a_slot(ready, music, monkeypatch):
    song, call, _h, _user = ready
    _hold_slots()
    threading.Timer(0.4, _free_slots).start()
    t = time.monotonic()
    r = call("stream", id=song["id"], maxBitRate=96)
    assert time.monotonic() - t >= 0.35
    assert r.content[:3] == b"ID3"  # converted once a slot came free
    monkeypatch.setattr(music_stream, "WAIT_S", 0.3)
    _wait_kept()
    _hold_slots()
    try:
        kept = call("stream", id=song["id"], maxBitRate=96)  # a kept copy needs no slot
        assert kept.content[:3] == b"ID3" and "content-length" in kept.headers
        t = time.monotonic()
        other = call("stream", id=song["id"], maxBitRate=48)  # nothing kept, nothing free: the original
        assert time.monotonic() - t >= 0.25
        assert other.content == (music / song["path"]).read_bytes()
    finally:
        _free_slots()


def test_each_person_has_at_most_four_streams_at_once(ready, client):
    song, call, _h, user = ready
    held = [music_stream.hold_stream(user["id"]) for _ in range(4)]
    assert all(held)
    body = _json(call("stream", id=song["id"]))
    assert body["error"]["code"] == 0 and "Too many players" in body["error"]["message"]
    held[0]()
    assert call("stream", id=song["id"]).status_code == 200  # given back after its answer
    assert call("stream", id=song["id"]).status_code == 200
    for give_back in held[1:]:
        give_back()
    assert music_stream._STREAMS == {}
    other = music_stream.hold_stream("someone-else")
    assert other is not None
    other()
    old = music_stream.hold_stream("x")
    long_ago = time.monotonic() - music_stream.HOLD_S - 60  # not 0.0: a runner up for under an hour
    music_stream._STREAMS["x"] = {n: long_ago for n in music_stream._STREAMS["x"]}  # held long ago: a lost answer
    assert all(music_stream.hold_stream("x") for _ in range(4))
    old()


# --- kept conversions: the cap, the trim, the switch ----------------------------------------------


def test_kept_conversions_are_trimmed_to_the_cap_and_dropped_with_the_switch(client, auth_headers, ready, monkeypatch):
    song, call, _h, _user = ready
    folder = music_stream.conv_dir()
    for n, kbps in enumerate((48, 64, 96)):
        call("stream", id=song["id"], maxBitRate=kbps)
        _wait_kept(n + 1)
    names = sorted(_kept(), key=lambda n: os.stat(os.path.join(folder, n)).st_mtime)
    old = os.path.join(folder, names[0])
    os.utime(old, (1, 1))
    stale = os.path.join(folder, "from-dead.part")
    open(stale, "wb").close()
    os.utime(stale, (1, 1))
    busy = music_stream._Job("k", os.path.join(folder, "busy.mp3.part"), "")
    open(busy.part, "wb").close()
    os.utime(busy.part, (1, 1))
    music_stream._JOBS["k"] = busy
    total = sum(os.path.getsize(os.path.join(folder, n)) for n in names)
    assert music_stream.trim_conversions(cap=total - 1) >= 2
    assert not os.path.exists(old) and not os.path.exists(stale) and os.path.exists(busy.part)
    assert music_stream.trim_conversions(cap=10**9) == 0
    del music_stream._JOBS["k"]
    assert music_stream.conv_cap() == music_stream.CONV_CAP
    music_phones.set_conv_cap_mb(256)
    assert music_stream.conv_cap() == 256 * 1024 * 1024
    _on(client, auth_headers, on=False)
    assert not os.path.exists(folder)


def test_the_scheduler_trims_kept_conversions_hourly(monkeypatch):
    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(music_phones, "due", lambda now: True)
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append((name, fn)))
    scheduler._run_music_accounts(time.time())
    assert ("Music conversions", music_stream.trim_conversions) in ran


# --- the person's format and the administrator's cap ----------------------------------------------


def test_the_persons_format_and_the_administrators_cap(client, auth_headers, ready):
    song, call, h, _user = ready
    state = client.get("/api/music/own", headers=h).json()
    assert state["format"] == "" and set(state["formats"]) >= {"mp3", "opus", "aac", "m4a"}
    assert state["conv_slots"] == 0 and state["missing_formats"] == []  # an administrator's only
    r = client.put("/api/music/own/format", json={"format": "opus"}, headers=h)
    assert r.status_code == 200 and r.json()["format"] == "opus"
    r = call("stream", id=song["id"], maxBitRate=96)
    assert r.headers["content-type"] == "audio/ogg" and r.content[:4] == b"OggS"
    assert client.put("/api/music/own/format", json={"format": "wav"}, headers=h).status_code == 422
    assert client.put("/api/music/own/format", json={"format": "mp3"}, headers=h).json()["format"] == ""
    assert music_phones.preferred_format(_user["id"]) == ""
    assert client.put("/api/music/own/conversions", json={"cap_mb": 512}, headers=h).status_code == 403
    admin = client.put("/api/music/own/conversions", json={"cap_mb": 512}, headers=auth_headers)
    assert admin.status_code == 200
    out = admin.json()
    assert out["conv_cap_mb"] == 512 and out["conv_caps_mb"] == [256, 512, 1024, 2048]
    assert out["conv_slots"] == music_stream.MAX_CONVERSIONS and out["conv_bytes"] > 0
    assert out["missing_formats"] == music_stream.missing_formats()
    bad = client.put("/api/music/own/conversions", json={"cap_mb": 4096}, headers=auth_headers)
    assert bad.status_code == 422  # never above the 2 GB default
    guest, gh = _person(client, role="guest")
    assert client.put("/api/music/own/format", json={"format": "opus"}, headers=gh).status_code == 403
    share_access.grant(guest["username"], {"Music": "none"})


def test_a_format_this_nas_cant_make_is_refused(client, ready, monkeypatch):
    _song, _call_, h, _user = ready
    monkeypatch.setattr(music_stream, "_USABLE", {"opus": False})
    r = client.put("/api/music/own/format", json={"format": "opus"}, headers=h)
    assert r.status_code == 422
    with pytest.raises(ValueError):
        music_phones.set_preferred_format("x", "wav")
    with pytest.raises(ValueError):
        music_phones.set_conv_cap_mb(100)
    assert "opus" not in client.get("/api/music/own", headers=h).json()["formats"]


def test_the_stream_answer_is_given_back_when_sending_fails(ready, monkeypatch):
    """The person's hold goes back even when the answer fails on its way (subsonic._Streamed)."""
    song, call, _h, user = ready

    async def bad(self):
        raise subsonic.Failed(subsonic.NOT_FOUND, "Song not found")

    monkeypatch.setattr(subsonic._Streamed, "_inner", bad)
    body = _json(call("stream", id=song["id"], maxBitRate=96))
    assert body["error"]["code"] == 70
    assert music_stream._STREAMS == {}
