# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
KBSA v1 ("Kiboto Boot Splash Animation"): encoder and decoder for the front screen's start-up and
delta/run-length frames. FORMAT.md is the specification. Pure standard library.

The decoder treats its input as untrusted: sizes are bounded before anything is
allocated, and the whole file is validated before the first frame is returned.
"""

from __future__ import annotations

import os
import struct
import zlib
from array import array
from collections.abc import Iterable, Iterator
from typing import NamedTuple

MAGIC = b"KBSA"
VERSION = 1
HEADER = struct.Struct("<4sHHHHHHIIII")
_U16 = struct.Struct("<H")
_U32 = struct.Struct("<I")

FLAG_HOLD_LAST = 1
FLAG_LOOP = 2
SKIP, FILL, COPY = 0, 1, 2
MAX_RUN = 1 << 14

# Limits of the format (FORMAT.md, "Limits").
MAX_DIMENSION = 4096
MAX_PIXELS = 1 << 22
MAX_FRAMES = 18_000
MAX_FPS = 120
MAX_BODY = 32 * 1024 * 1024
MAX_BYTES_PER_PIXEL = 6  # the largest useful payload: one operation (2) and one pixel (4) per pixel

# An unsigned 4-byte array type. Pixels are only compared for equality and copied back
# byte for byte, never read as numbers, so the host's byte order does not matter.
_WORD = next(code for code in "IL" if array(code).itemsize == 4)


class KBSAError(ValueError):
    """The data is not a valid KBSA v1 file, or cannot be written as one."""


class Header(NamedTuple):
    width: int
    height: int
    fps_num: int
    fps_den: int
    frames: int
    flags: int
    body_size: int
    crc: int


# ---------------------------------------------------------------- shared checks


def _check_shape(width: int, height: int, fps_num: int, fps_den: int, frames: int, flags: int) -> None:
    if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION and width * height <= MAX_PIXELS):
        raise KBSAError(f"unsupported geometry {width}x{height}")
    if fps_num <= 0 or fps_den <= 0 or fps_num > MAX_FPS * fps_den:
        raise KBSAError(f"unsupported frame rate {fps_num}/{fps_den}")
    if not 0 < frames <= MAX_FRAMES:
        raise KBSAError(f"unsupported frame count {frames}")
    if flags not in (FLAG_HOLD_LAST, FLAG_LOOP):
        raise KBSAError(f"unsupported flags {flags:#x}")


# ---------------------------------------------------------------- encoder


def _pixels(raw_bgrx: bytes) -> array:
    px = array(_WORD)
    px.frombytes(raw_bgrx)
    return px


def _encode_frame(cur: array, prev: array | None) -> bytes:
    total = len(cur)
    out = bytearray()

    def emit(kind: int, start: int, count: int) -> None:
        while count:
            n = min(count, MAX_RUN)
            out.extend(_U16.pack((kind << 14) | (n - 1)))
            if kind == FILL:
                out.extend(cur[start : start + 1].tobytes())
            elif kind == COPY:
                out.extend(cur[start : start + n].tobytes())
            start += n
            count -= n

    def same_run(i: int) -> int:
        if prev is None:
            return 0
        j = i
        while j < total and cur[j] == prev[j]:
            j += 1
        return j - i

    def fill_run(i: int) -> int:
        value, j = cur[i], i + 1
        while j < total and cur[j] == value:
            j += 1
        return j - i

    def worth_skipping(i: int) -> bool:
        return prev is not None and i + 1 < total and cur[i] == prev[i] and cur[i + 1] == prev[i + 1]

    def worth_filling(i: int) -> bool:
        return i + 2 < total and cur[i] == cur[i + 1] == cur[i + 2]

    i = 0
    while i < total:
        skip = same_run(i)
        if skip >= 2 or (skip and i + skip == total):
            emit(SKIP, i, skip)
            i += skip
            continue
        run = fill_run(i)
        if run >= 3:
            emit(FILL, i, run)
            i += run
            continue
        j = i + 1
        while j < total and not worth_skipping(j) and not worth_filling(j):
            j += 1
        emit(COPY, i, j - i)
        i = j
    return bytes(out)


def encode(frames_bgrx: Iterable[bytes], width: int, height: int, fps: int, flags: int = FLAG_HOLD_LAST) -> bytes:
    """
    Encodes frames of width*height*4 bytes (B, G, R, X; row-major) at a whole number of
    frames per second. Raises KBSAError for anything the decoder would refuse.
    """
    _check_shape(width, height, fps, 1, 1, flags)
    size = width * height * 4
    body = bytearray()
    prev = None
    count = 0
    for raw in frames_bgrx:
        if count == MAX_FRAMES:
            raise KBSAError("too many frames")
        if memoryview(raw).nbytes != size:
            raise KBSAError(f"frame {count} is {memoryview(raw).nbytes} bytes, expected {size}")
        cur = _pixels(raw)
        payload = _encode_frame(cur, prev)
        if len(body) + _U32.size + len(payload) > MAX_BODY:
            raise KBSAError("encoded body is too large")
        body.extend(_U32.pack(len(payload)))
        body.extend(payload)
        prev = cur
        count += 1
    _check_shape(width, height, fps, 1, count, flags)
    header = HEADER.pack(MAGIC, VERSION, HEADER.size, width, height, fps, 1, count, flags, len(body), zlib.crc32(body))
    return header + bytes(body)


# ---------------------------------------------------------------- decoder


def parse_header(blob: bytes) -> Header:
    """Checks the 32 header bytes and that the file has exactly the length they claim."""
    if len(blob) < HEADER.size:
        raise KBSAError("short header")
    magic, version, header_size, *fields = HEADER.unpack_from(blob)
    if magic != MAGIC:
        raise KBSAError("not a KBSA file")
    if version != VERSION or header_size != HEADER.size:
        raise KBSAError("unsupported version or header size")
    header = Header(*fields)
    _check_shape(header.width, header.height, header.fps_num, header.fps_den, header.frames, header.flags)
    if header.body_size > MAX_BODY:
        raise KBSAError("body is too large")
    if len(blob) - HEADER.size != header.body_size:
        raise KBSAError("body size does not match the file length")
    return header


def _operations(body: memoryview, header: Header) -> Iterator[tuple[int, int, int, int] | None]:
    """
    Walks the body and checks every bound. Yields (kind, first pixel, count, data offset)
    for each operation and None at the end of each frame.
    """
    total = header.width * header.height
    pos, size = 0, len(body)
    for index in range(header.frames):
        if size - pos < _U32.size:
            raise KBSAError(f"frame {index}: missing frame length")
        (length,) = _U32.unpack_from(body, pos)
        pos += _U32.size
        if length > total * MAX_BYTES_PER_PIXEL or length > size - pos:
            raise KBSAError(f"frame {index}: invalid frame length")
        end, at = pos + length, 0
        while pos < end:
            if end - pos < _U16.size:
                raise KBSAError(f"frame {index}: truncated operation")
            (op,) = _U16.unpack_from(body, pos)
            pos += _U16.size
            kind, n = op >> 14, (op & (MAX_RUN - 1)) + 1
            if kind == SKIP:
                if index == 0:
                    raise KBSAError("frame 0: SKIP without a previous frame")
                need = 0
            elif kind == FILL:
                need = 4
            elif kind == COPY:
                need = 4 * n
            else:
                raise KBSAError(f"frame {index}: reserved operation")
            if n > total - at:
                raise KBSAError(f"frame {index}: operation runs past the screen")
            if need > end - pos:
                raise KBSAError(f"frame {index}: truncated pixel data")
            yield kind, at, n, pos
            pos += need
            at += n
        if at != total:
            raise KBSAError(f"frame {index}: does not cover the screen")
        yield None
    if pos != size:
        raise KBSAError("trailing data after the last frame")


def _snapshot(blob: bytes) -> bytes:
    """An immutable copy, made only once the size is known to be acceptable."""
    if memoryview(blob).nbytes > HEADER.size + MAX_BODY:
        raise KBSAError("file is too large")
    return bytes(blob)


def _validate(blob: bytes) -> Header:
    header = parse_header(blob)
    body = memoryview(blob)[HEADER.size :]
    if zlib.crc32(body) != header.crc:
        raise KBSAError("CRC mismatch")
    for _ in _operations(body, header):
        pass
    return header


def validate(blob: bytes) -> Header:
    """Checks a whole file without decoding pixels. Returns its header or raises KBSAError."""
    return _validate(_snapshot(blob))


def _render(body: memoryview, header: Header) -> Iterator[bytes]:
    screen = bytearray(header.width * header.height * 4)
    for op in _operations(body, header):
        if op is None:
            yield bytes(screen)
            continue
        kind, at, n, pos = op
        if kind == FILL:
            screen[at * 4 : (at + n) * 4] = bytes(body[pos : pos + 4]) * n
        elif kind == COPY:
            screen[at * 4 : (at + n) * 4] = body[pos : pos + 4 * n]


def decode(blob: bytes) -> Iterator[bytes]:
    """
    Returns an iterator over the frames as BGRX bytes. The whole file is validated
    first: a malformed file raises KBSAError here and yields nothing.
    """
    blob = _snapshot(blob)
    header = _validate(blob)
    return _render(memoryview(blob)[HEADER.size :], header)


def read(path: str | os.PathLike) -> bytes:
    """Reads a file, never more than one byte beyond the largest acceptable size."""
    with open(path, "rb") as f:
        blob = f.read(HEADER.size + MAX_BODY + 1)
    if len(blob) > HEADER.size + MAX_BODY:
        raise KBSAError("file is too large")
    return blob
