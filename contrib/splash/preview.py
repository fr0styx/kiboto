# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
Review previews made from the committed assets themselves; no browser needed.

Run from the repository root (needs Pillow):

    python3 -m contrib.splash.preview             contact sheets and two animated PNGs
    python3 -m contrib.splash.preview --frames    also every frame as a PNG
    python3 -m contrib.splash.preview --gif       also GitHub-friendly GIF previews

Output goes to contrib/splash/build/preview/ (ignored by git). Open the animated
PNGs in a web browser: startup.png (intro, two waiting loops, finale) and shutdown.png.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import kbsa

HERE = Path(__file__).resolve().parent
SEGMENTS = ("startup-intro", "startup-waiting", "startup-finale", "shutdown")


def load(name: str) -> tuple[list[Image.Image], float]:
    """The frames of one committed asset and its frame rate."""
    blob = kbsa.read(HERE / "assets" / f"{name}.kbsa")
    header = kbsa.validate(blob)
    size = (header.width, header.height)
    frames = [Image.frombytes("RGB", size, raw, "raw", "BGRX") for raw in kbsa.decode(blob)]
    return frames, header.fps_num / header.fps_den


def contact_sheet(frames: list[Image.Image], fps: float, target: Path) -> None:
    width, height = frames[0].size
    picks = list(range(0, len(frames), max(1, len(frames) // 23))) + [len(frames) - 1]
    cols, gap, label = 3, 8, 18
    rows = (len(picks) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * width + (cols + 1) * gap, rows * (height + label) + (rows + 1) * gap), "#45565a")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=14)
    for n, i in enumerate(picks):
        x, y = gap + (n % cols) * (width + gap), gap + (n // cols) * (height + label + gap)
        draw.text((x, y), f"frame {i}  t={i / fps:.2f}s", font=font, fill="white")
        sheet.paste(frames[i], (x, y + label))
    sheet.save(target, optimize=True)


def animation(frames: list[Image.Image], fps: float, hold_seconds: float, target: Path) -> None:
    durations = [1000 / fps] * len(frames)
    durations[-1] += 1000 * hold_seconds
    frames[0].save(target, format="PNG", save_all=True, append_images=frames[1:], duration=durations, loop=0)


def gif_animation(frames: list[Image.Image], fps: float, hold_seconds: float, target: Path) -> None:
    """A 15 fps preview with a shared palette and GIF's 10 ms timing precision."""
    # One palette across the clip avoids colours shifting between frames.
    samples = frames[:: max(1, len(frames) // 24)]
    width, height = frames[0].size
    sheet = Image.new("RGB", (width, height * len(samples)))
    for index, frame in enumerate(samples):
        sheet.paste(frame, (0, index * height))
    palette = sheet.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
    step = max(1, round(fps / 15))
    indices = list(range(0, len(frames), step))
    if indices[-1] != len(frames) - 1:
        indices.append(len(frames) - 1)
    boundaries = [round(i * 100 / fps) for i in indices]
    end = round((len(frames) / fps + hold_seconds) * 100)
    durations = [(b - a) * 10 for a, b in zip(boundaries, boundaries[1:] + [end], strict=True)]
    images = [frames[i].quantize(palette=palette, dither=Image.Dither.NONE) for i in indices]
    images[0].save(
        target,
        format="GIF",
        save_all=True,
        append_images=images[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=1,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python3 -m contrib.splash.preview", description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=HERE / "build" / "preview", help="output folder")
    parser.add_argument("--frames", action="store_true", help="also write every frame as a PNG")
    parser.add_argument("--gif", action="store_true", help="also create reduced-colour 15 fps GIF previews")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    loaded = {}
    for name in SEGMENTS:
        frames, fps = loaded[name] = load(name)
        contact_sheet(frames, fps, args.out / f"{name}-contact-sheet.png")
        if args.frames:
            folder = args.out / "frames" / name
            folder.mkdir(parents=True, exist_ok=True)
            for i, frame in enumerate(frames):
                frame.save(folder / f"frame_{i:04d}.png")
    intro, waiting, finale, night = (loaded[name][0] for name in SEGMENTS)
    fps = loaded["startup-intro"][1]
    animation(intro + waiting + waiting + finale, fps, 1.2, args.out / "startup.png")
    animation(night, loaded["shutdown"][1], 1.5, args.out / "shutdown.png")
    if args.gif:
        gif_animation(intro + waiting + waiting + finale, fps, 1.2, args.out / "startup.gif")
        gif_animation(night, loaded["shutdown"][1], 1.5, args.out / "shutdown.gif")
    print("previews written to", args.out)


if __name__ == "__main__":
    main()
