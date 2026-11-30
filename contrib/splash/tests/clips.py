# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""Hand-built KBSA files, valid and broken, shared by the Python and C decoder tests."""

import struct
import zlib

from contrib.splash import kbsa

PIXEL = b"\x10\x20\x30\xff"


def op(kind: int, count: int, data: bytes = b"") -> bytes:
    return struct.pack("<H", (kind << 14) | (count - 1)) + data


def filled(total: int, pixel: bytes = PIXEL) -> bytes:
    """A payload that paints the whole screen one colour."""
    out = b""
    while total:
        n = min(total, kbsa.MAX_RUN)
        out += op(kbsa.FILL, n, pixel)
        total -= n
    return out


def framed(payloads: list[bytes]) -> bytes:
    return b"".join(struct.pack("<I", len(p)) + p for p in payloads)


def clip(width: int, height: int, body: bytes, /, **fields) -> bytes:
    """A file with a correct body size and CRC unless `fields` says otherwise."""
    header = dict(
        magic=b"KBSA", version=1, header_size=32, width=width, height=height, fps_num=30, fps_den=1,
        frames=2, flags=1, body_size=len(body), crc=zlib.crc32(body),
    )  # fmt: skip
    header.update(fields)
    return kbsa.HEADER.pack(*header.values()) + body


def valid(width: int, height: int) -> bytes:
    """Two frames: one colour, then unchanged."""
    total = width * height
    unchanged = b""
    left = total
    while left:
        n = min(left, kbsa.MAX_RUN)
        unchanged += op(kbsa.SKIP, n)
        left -= n
    return clip(width, height, framed([filled(total), unchanged]))


def malformed(width: int, height: int) -> dict[str, tuple[bytes, str, str]]:
    """
    name: (file, reason the Python decoder gives, reason the C checker gives). Each file
    breaks one rule. The reasons are asserted so that a check that stops working is
    noticed even when a later one would still refuse the file.
    """
    total = width * height
    good = valid(width, height)
    body = good[32:]
    full = filled(total)

    def with_header(**fields) -> bytes:
        return clip(width, height, body, **fields)

    def first(payload: bytes) -> bytes:
        return clip(width, height, framed([payload]), frames=1)

    def second(payload: bytes) -> bytes:
        return clip(width, height, framed([full, payload]))

    # all but the last pixel, so that the operation under test is the one that matters
    almost = filled(total - 1)
    flipped = bytearray(good)
    flipped[-1] ^= 1
    length = "body size does not match"
    large, geometry, rate = "body is too large", "geometry", "frame rate"
    count, flags, version = "frame count", "flags", "unsupported version or header size"
    frame_length, screen = "invalid frame length", "runs past the screen"
    cover, pixels = "does not cover the screen", "truncated pixel data"
    cut, header = "truncated input", "unsupported header"
    cases = [
        ("empty file", b"", "short header", cut),
        ("header cut short", good[:31], "short header", cut),
        ("header only", good[:32], length, cut),
        ("file cut short", good[:-1], length, cut),
        ("byte appended to the file", good + b"x", length, "trailing data"),
        ("bad magic", with_header(magic=b"KBSB"), "not a KBSA file", header),
        ("version 0", with_header(version=0), version, header),
        ("version 2", with_header(version=2), version, header),
        ("header size 31", with_header(header_size=31), version, header),
        ("header size 33", with_header(header_size=33), version, header),
        ("zero width", with_header(width=0), geometry, None),
        ("zero height", with_header(height=0), geometry, None),
        ("largest geometry", with_header(width=65535, height=65535), geometry, None),
        ("zero fps numerator", with_header(fps_num=0), rate, None),
        ("zero fps denominator", with_header(fps_den=0), rate, None),
        ("over 120 fps", with_header(fps_num=121), rate, None),
        ("no frames", with_header(frames=0), count, None),
        ("too many frames", with_header(frames=18_001), count, None),
        ("largest frame count", with_header(frames=0xFFFFFFFF), count, None),
        ("more frames than present", with_header(frames=3), "missing frame length", None),
        ("fewer frames than present", with_header(frames=1), "trailing data", None),
        ("flags 0", with_header(flags=0), flags, None),
        ("flags hold and loop", with_header(flags=3), flags, None),
        ("unknown flag", with_header(flags=5), flags, None),
        ("high flag", with_header(flags=0x80000001), flags, None),
        ("body size too small", with_header(body_size=len(body) - 1), length, frame_length),
        ("body size too large", with_header(body_size=len(body) + 1), length, "trailing data"),
        ("body size over the limit", with_header(body_size=kbsa.MAX_BODY + 1), large, None),
        ("largest body size", with_header(body_size=0xFFFFFFFF), large, None),
        ("wrong CRC", with_header(crc=zlib.crc32(body) ^ 1), "CRC mismatch", None),
        # the checker decodes as it reads, so it meets the damaged operation before the CRC
        ("flipped body bit", bytes(flipped), "CRC mismatch", "does not cover the screen"),
        ("trailing data in the body", clip(width, height, body + b"\0"), "trailing data", None),
        ("frame length cut short", clip(width, height, framed([full]) + b"\0\0\0"), "missing frame length", None),
        ("frame length past the end", clip(width, height, struct.pack("<I", len(full) + 1) + full, frames=1),
         frame_length, None),
        ("largest frame length", clip(width, height, b"\xff\xff\xff\xff" + full, frames=1), frame_length, None),
        ("frame length over six bytes a pixel", first(bytes(total * 6 + 1)), frame_length, None),
        ("empty first frame", first(b""), cover, None),
        ("half an operation", first(full + b"\0"), "truncated operation", None),
        ("reserved operation", first(almost + op(3, 1)), "reserved operation", None),
        ("SKIP in the first frame", first(almost + op(kbsa.SKIP, 1)), "SKIP without", "SKIP in the first frame"),
        ("FILL past the screen", first(almost + op(kbsa.FILL, 2, PIXEL)), screen, None),
        ("COPY past the screen", first(almost + op(kbsa.COPY, 2, PIXEL * 2)), screen, None),
        ("SKIP past the screen", second(op(kbsa.SKIP, kbsa.MAX_RUN) * (total // kbsa.MAX_RUN + 1)), screen, None),
        ("operation after the screen is full", first(full + op(kbsa.FILL, 1, PIXEL)), screen, None),
        ("FILL without its pixel", first(almost + op(kbsa.FILL, 1, PIXEL[:3])), pixels, None),
        ("COPY without all its pixels", first(filled(total - 2) + op(kbsa.COPY, 2, PIXEL)), pixels, None),
        ("first frame incomplete", first(almost), cover, None),
        ("second frame incomplete", second(almost), cover, None),
        ("second frame reserved operation", second(op(3, 1)), "reserved operation", None),
    ]  # fmt: skip
    return {name: (data, reason, c_reason or reason) for name, data, reason, c_reason in cases}
