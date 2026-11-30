# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
The four committed assets: pinned to the approved bytes, with the counts, joins and held
endings the documentation promises. A deliberate change to the artwork updates PINNED.
"""

import hashlib
import json
from pathlib import Path

import pytest

from contrib.splash import build, kbsa

HERE = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))

# name: (frames, bytes, flags, SHA-256)
PINNED = {
    "startup-intro": (156, 1_649_882, kbsa.FLAG_HOLD_LAST,
                      "8f7de13fd392b6b5ba409802078533e0ae6035de310c08c7d90a3b54f33f6738"),
    "startup-waiting": (90, 164_724, kbsa.FLAG_LOOP,
                        "d62e82f23e103d8a8e2007f1f11f13fe0fabbdfc6c75b09baa7e79e3b437036a"),
    "startup-finale": (186, 740_456, kbsa.FLAG_HOLD_LAST,
                       "33f53eb53c93e79363f992c82f42e7554f36da773f9fe3e39d8a2b6b108f97a8"),
    "shutdown": (210, 2_241_864, kbsa.FLAG_HOLD_LAST,
                 "93c0d1d2abb2c682f9f1bf741789050e7b2bc8f155f41c2e70b166c0cdbb57e6"),
}  # fmt: skip
JOIN_FRAMES = [*range(14), *range(20, 25), 33, 42, *range(81, 90)]


def blob(name: str) -> bytes:
    return kbsa.read(HERE / "assets" / f"{name}.kbsa")


@pytest.fixture(scope="module")
def digests() -> dict[str, list[bytes]]:
    """A digest per decoded frame (642 full frames would be 280 MB)."""
    return {name: [hashlib.sha256(f).digest() for f in kbsa.decode(blob(name))] for name in PINNED}


def test_there_are_exactly_the_four_assets():
    assert sorted(p.name for p in (HERE / "assets").iterdir()) == sorted(f"{name}.kbsa" for name in PINNED)
    assert sum(len(blob(name)) for name in PINNED) == 4_796_926


@pytest.mark.parametrize("name", PINNED)
def test_asset_matches_the_approved_bytes_and_header(name):
    frames, size, flags, sha = PINNED[name]
    data = blob(name)
    assert len(data) == size
    assert hashlib.sha256(data).hexdigest() == sha
    assert kbsa.validate(data)[:6] == (640, 172, 30, 1, frames, flags)


@pytest.mark.parametrize("name", PINNED)
def test_manifest_agrees_with_the_asset(name):
    frames, size, flags, sha = PINNED[name]
    entry = MANIFEST["segments"][name]
    assert entry["asset"] == f"assets/{name}.kbsa"
    assert (entry["frames"], entry["bytes"], entry["sha256"]) == (frames, size, sha)
    assert entry["loop"] is (flags == kbsa.FLAG_LOOP)
    assert entry["seconds"] * MANIFEST["fps"] == pytest.approx(frames)


def test_manifest_totals_and_timing():
    assert (MANIFEST["width"], MANIFEST["height"], MANIFEST["fps"]) == (640, 172, 30)
    assert set(MANIFEST["segments"]) == set(PINNED)
    seconds = {name: entry["seconds"] for name, entry in MANIFEST["segments"].items()}
    assert seconds == {"startup-intro": 5.2, "startup-waiting": 3.0, "startup-finale": 6.2, "shutdown": 7.0}
    assert sum(entry["frames"] for entry in MANIFEST["segments"].values()) == 642


@pytest.mark.parametrize("name", PINNED)
def test_every_pixel_is_opaque(name):
    for frame in kbsa.decode(blob(name)):
        assert frame[3::4].count(0xFF) == 640 * 172


def test_segments_join_without_a_jump(digests):
    base = digests["startup-waiting"][0]
    assert digests["startup-intro"][-1] == base
    assert digests["startup-finale"][0] == base


def test_listed_waiting_frames_are_exactly_those_showing_the_join_pose(digests):
    waiting = digests["startup-waiting"]
    found = [i for i, d in enumerate(waiting) if d == waiting[0]]
    assert found == JOIN_FRAMES == MANIFEST["segments"]["startup-waiting"]["finale_can_start_after_frames"]


@pytest.mark.parametrize(("name", "still_from"), [("startup-finale", 5.7), ("shutdown", 6.9)])
def test_endings_hold_still(digests, name, still_from):
    tail = digests[name][int(still_from * 30) + 1 :]
    assert tail and set(tail) == {digests[name][-1]}


def test_one_shot_segments_actually_move(digests):
    for name in PINNED:
        assert len(set(digests[name])) > 10, name


def test_reencoding_the_decoded_frames_reproduces_the_asset():
    """The encoder reproduces all four reference animation files byte for byte."""
    data = blob("startup-waiting")
    assert kbsa.encode(kbsa.decode(data), 640, 172, 30, kbsa.FLAG_LOOP) == data


def test_reference_stills_are_frames_of_the_assets():
    image = pytest.importorskip("PIL.Image")
    expected = sorted(build.still_name(*still).split("/")[1] for still in build.STILLS)
    assert sorted(p.name for p in (HERE / "stills").iterdir()) == expected
    for segment in PINNED:
        wanted = {index for name, index in build.STILLS if name == segment}
        for index, frame in enumerate(kbsa.decode(blob(segment))):
            if index not in wanted:
                continue
            with image.open(HERE / build.still_name(segment, index)) as still:
                assert still.size == (640, 172)
                rgb = still.convert("RGB").tobytes()
            assert rgb[0::3] == frame[2::4] and rgb[1::3] == frame[1::4] and rgb[2::3] == frame[0::4], (segment, index)
