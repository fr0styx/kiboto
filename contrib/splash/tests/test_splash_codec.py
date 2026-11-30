# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""The KBSA codec: lossless round trips, and refusal of everything FORMAT.md forbids."""

import random
import struct
import zlib

import pytest

from contrib.splash import kbsa
from contrib.splash.tests import clips

WIDTH, HEIGHT = 200, 100  # 20 000 pixels: more than the longest single run


def random_pixels(rng: random.Random, count: int) -> bytearray:
    return bytearray(rng.randbytes(count * 4))


def delta_frames(rng: random.Random, width: int, height: int, count: int) -> list[bytes]:
    """Random pictures changed in patches, so frames mix unchanged, flat and varied runs."""
    total = width * height
    screen = random_pixels(rng, total)
    out = [bytes(screen)]
    for _ in range(count - 1):
        for _ in range(rng.randint(0, 12)):
            at = rng.randrange(total)
            n = min(total - at, rng.choice([1, 2, 3, 4, 17, 500]))
            patch = rng.randbytes(4) * n if rng.random() < 0.5 else bytes(random_pixels(rng, n))
            screen[at * 4 : (at + n) * 4] = patch
        out.append(bytes(screen))
    return out


def operations(blob: bytes) -> list[list[tuple[int, int]]]:
    """(kind, count) of every operation, frame by frame."""
    header = kbsa.validate(blob)
    frames, current = [], []
    for op in kbsa._operations(memoryview(blob)[32:], header):
        if op is None:
            frames.append(current)
            current = []
        else:
            current.append((op[0], op[2]))
    return frames


@pytest.mark.parametrize("seed", range(8))
def test_round_trip_of_random_delta_frames(seed):
    rng = random.Random(seed)
    width, height = rng.choice([(1, 1), (2, 3), (7, 1), (1, 9), (64, 48), (WIDTH, HEIGHT)])
    frames = delta_frames(rng, width, height, 6)
    blob = kbsa.encode(frames, width, height, 30)
    assert list(kbsa.decode(blob)) == frames
    assert kbsa.validate(blob)[:6] == (width, height, 30, 1, 6, kbsa.FLAG_HOLD_LAST)


@pytest.mark.parametrize("length", [1, 2, 3, kbsa.MAX_RUN - 1, kbsa.MAX_RUN, kbsa.MAX_RUN + 1, 19_999, 20_000])
def test_run_lengths_around_the_operation_limit(length):
    """A flat run and an unchanged run of each length, followed by varied pixels."""
    rng = random.Random(length)
    total = WIDTH * HEIGHT
    flat = bytes(clips.PIXEL * length) + bytes(random_pixels(rng, total - length))
    changed = flat[: length * 4] + bytes(random_pixels(rng, total - length))
    frames = [flat, changed, changed, flat]
    blob = kbsa.encode(frames, WIDTH, HEIGHT, 30, kbsa.FLAG_LOOP)
    assert list(kbsa.decode(blob)) == frames
    ops = operations(blob)
    assert {kind for kind, _ in ops[2]} == {kbsa.SKIP}  # an identical frame stores no pixels
    assert all(kind != kbsa.SKIP for kind, _ in ops[0])  # the first frame is complete
    assert all(1 <= n <= kbsa.MAX_RUN for frame in ops for _, n in frame)
    assert all(sum(n for _, n in frame) == total for frame in ops)


def test_all_three_operations_are_used():
    a = clips.PIXEL * 10 + bytes(range(40))
    b = a[:-4] + b"\x01\x02\x03\xff"
    ops = operations(kbsa.encode([a, b], 20, 1, 30))
    assert {kind for kind, _ in ops[0]} == {kbsa.FILL, kbsa.COPY}
    assert kbsa.SKIP in {kind for kind, _ in ops[1]}


def test_pixel_bytes_are_stored_in_memory_order():
    """B, G, R, X go in and come out unchanged on any host byte order; integers are little-endian."""
    pixels = bytes.fromhex("010203ff") + bytes.fromhex("040506ff")
    blob = kbsa.encode([pixels], 2, 1, 30)
    assert blob[:16] == b"KBSA" + bytes.fromhex("0100 2000 0200 0100 1e00 0100")
    assert blob[32:] == bytes.fromhex("0a000000 0180") + pixels
    assert list(kbsa.decode(blob)) == [pixels]


def test_the_unused_byte_is_carried_through():
    pixel = b"\x01\x02\x03\x04"
    assert next(kbsa.decode(kbsa.encode([pixel], 1, 1, 30))) == pixel


@pytest.mark.parametrize("kind", [bytes, bytearray, memoryview])
def test_decoder_accepts_any_byte_buffer(kind):
    blob = clips.valid(5, 4)
    assert list(kbsa.decode(kind(blob))) == [clips.PIXEL * 20] * 2


def test_changing_the_buffer_afterwards_has_no_effect():
    blob = bytearray(clips.valid(5, 4))
    frames = kbsa.decode(blob)
    blob[32:] = bytes(len(blob) - 32)
    assert list(frames) == [clips.PIXEL * 20] * 2


@pytest.mark.parametrize("geometry", [(5, 4), (640, 172)])
def test_the_positive_control_is_valid(geometry):
    assert len(list(kbsa.decode(clips.valid(*geometry)))) == 2


@pytest.mark.parametrize("geometry", [(5, 4), (640, 172)])
@pytest.mark.parametrize("name", list(clips.malformed(5, 4)))
def test_malformed_files_are_refused_before_any_frame(name, geometry):
    blob, reason, _ = clips.malformed(*geometry)[name]
    with pytest.raises(kbsa.KBSAError, match=reason):
        kbsa.validate(blob)
    with pytest.raises(kbsa.KBSAError, match=reason):
        kbsa.decode(blob)  # raises at the call, not on the first or second frame


def test_every_truncation_is_refused():
    blob = kbsa.encode(delta_frames(random.Random(1), 8, 5, 3), 8, 5, 30)
    for length in range(len(blob)):
        with pytest.raises(kbsa.KBSAError):
            kbsa.validate(blob[:length])
    # and again with the header made consistent, so the frame walk has to notice
    for length in range(32, len(blob)):
        body = blob[32:length]
        header = bytearray(blob[:32])
        struct.pack_into("<II", header, 24, len(body), zlib.crc32(body))
        with pytest.raises(kbsa.KBSAError):
            kbsa.validate(bytes(header) + body)


def test_random_damage_only_ever_raises_the_codec_error():
    rng = random.Random(20261130)
    blob = kbsa.encode(delta_frames(rng, 16, 9, 4), 16, 9, 30)
    for _ in range(3000):
        damaged = bytearray(blob)
        for _ in range(rng.randint(1, 4)):
            damaged[rng.randrange(8, len(damaged))] = rng.randrange(256)
        body = bytes(damaged[32:])
        struct.pack_into("<I", damaged, 28, zlib.crc32(body))  # get past the CRC check
        try:
            header = kbsa.validate(bytes(damaged))
        except kbsa.KBSAError:
            continue
        frames = list(kbsa.decode(bytes(damaged)))
        assert len(frames) == header.frames
        assert all(len(f) == header.width * header.height * 4 for f in frames)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (dict(width=0), "geometry"),
        (dict(height=-1), "geometry"),
        (dict(width=kbsa.MAX_DIMENSION + 1, height=1), "geometry"),
        (dict(width=4096, height=4096), "geometry"),
        (dict(fps=0), "frame rate"),
        (dict(fps=121), "frame rate"),
        (dict(flags=0), "flags"),
        (dict(flags=3), "flags"),
        (dict(frames_bgrx=[]), "frame count"),
        (dict(frames_bgrx=[b"\0" * 7]), "expected 8"),
        (dict(frames_bgrx=[b"\0" * 12]), "expected 8"),
    ],
)
def test_encoder_refuses_what_the_decoder_would(changes, message):
    arguments = dict(frames_bgrx=[b"\0" * 8], width=2, height=1, fps=30, flags=kbsa.FLAG_HOLD_LAST) | changes
    with pytest.raises(kbsa.KBSAError, match=message):
        kbsa.encode(**arguments)


def test_encoder_and_decoder_enforce_the_frame_limit(monkeypatch):
    monkeypatch.setattr(kbsa, "MAX_FRAMES", 2)
    with pytest.raises(kbsa.KBSAError, match="too many frames"):
        kbsa.encode([bytes(4)] * 3, 1, 1, 30)
    assert kbsa.validate(kbsa.encode([bytes(4)] * 2, 1, 1, 30)).frames == 2


def test_size_limits(monkeypatch, tmp_path):
    blob = clips.valid(5, 4)
    path = tmp_path / "clip.kbsa"
    path.write_bytes(blob)
    monkeypatch.setattr(kbsa, "MAX_BODY", len(blob) - 32)
    assert kbsa.read(path) == blob and kbsa.validate(blob)
    monkeypatch.setattr(kbsa, "MAX_BODY", len(blob) - 33)
    for refused in (lambda: kbsa.read(path), lambda: kbsa.validate(blob), lambda: kbsa.decode(blob)):
        with pytest.raises(kbsa.KBSAError, match="too large"):
            refused()
    with pytest.raises(kbsa.KBSAError, match="too large"):
        kbsa.encode([clips.PIXEL * 20] * 2, 5, 4, 30)
