# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""Browser previews keep the sequence's timing and final pose."""

import pytest
from PIL import Image, ImageSequence

from contrib.splash.preview import gif_animation


@pytest.mark.parametrize(("fps", "expected_ms"), [(30, 1470), (15, 1730)])
def test_gif_preserves_timing_endpoints_and_loop(tmp_path, fps, expected_ms):
    frames = [Image.new("RGB", (24, 8), (i * 30, 10, 220 - i * 20)) for i in range(8)]
    target = tmp_path / "preview.gif"
    gif_animation(frames, fps, 1.2, target)
    with Image.open(target) as gif:
        assert gif.format == "GIF" and gif.info["loop"] == 0
        assert gif.size == (24, 8) and gif.n_frames > 1
        assert gif.convert("RGB").getpixel((0, 0)) == frames[0].getpixel((0, 0))
        durations = [frame.info["duration"] for frame in ImageSequence.Iterator(gif)]
        assert sum(durations) == expected_ms
        assert durations[-1] >= 1200
        gif.seek(gif.n_frames - 1)
        assert gif.convert("RGB").getpixel((0, 0)) == frames[-1].getpixel((0, 0))
