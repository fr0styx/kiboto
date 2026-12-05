"""OS9-FILESMEDIA-8: a converted stream whose viewer left before it started still stops and frees
its conversion slot, and a stream nobody reads gives up after a while."""

import queue
import threading

import pytest

from backend.api.files import preview
from backend.services import video_compat


class FakeLive:
    def __init__(self):
        self.halted = 0

    def wait_start(self):
        return 0.0

    def chunks(self):
        yield b"never sent"

    def halt(self):
        self.halted += 1


async def test_a_viewer_gone_before_the_body_starts_halts_the_conversion(monkeypatch):
    live = FakeLive()
    monkeypatch.setattr(video_compat, "open_stream", lambda *a, **k: live)
    res = preview.compat_response("/x/film.mkv", 0.0, video_compat.options(video_compat.FULL), "ann|film")
    sent = []

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message["type"])

    scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "GET", "headers": []}
    await res(scope, receive, send)
    assert live.halted >= 1


def test_a_stream_nobody_reads_gives_up(monkeypatch):
    monkeypatch.setattr(video_compat, "SINK_IDLE_S", 0.0)
    q: queue.Queue = queue.Queue(maxsize=1)
    q.put(b"full")
    sink = video_compat._Sink(q, threading.Event())
    with pytest.raises(BrokenPipeError):
        sink.write(b"more")


def test_a_read_stream_takes_the_chunk():
    q: queue.Queue = queue.Queue(maxsize=1)
    assert video_compat._Sink(q, threading.Event()).write(b"abc") == 3 and q.get_nowait() == b"abc"
