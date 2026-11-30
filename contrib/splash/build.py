# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
Build entry point: renders the scenes, encodes the four assets and checks them. It
only writes files on the build computer; it installs and activates nothing.

Run from the repository root:

    python3 -m contrib.splash.build                       render to contrib/splash/build/ and compare
    python3 -m contrib.splash.build --require-identical   fail unless the assets match byte for byte
    python3 -m contrib.splash.build --write               replace the committed assets, manifest and stills

Needs Python 3.12+, Pillow and a headless Chromium (set CHROME= to choose one).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
from pathlib import Path

from . import kbsa, raster, scenes, storyboard

HERE = Path(__file__).resolve().parent
WIDTH, HEIGHT = 640, 172

# Frames that must match an approved storyboard drawing exactly: (segment, frame index, drawing)
STORYBOARD_MATCHES = [
    ("startup-waiting", 0, "start-4-waiting"),
    ("startup-finale", -1, "start-7-zero"),
    ("shutdown", -1, "stop-7-asleep"),
]

# Reference stills kept in stills/ for review: (segment, frame index)
STILLS = [
    ("startup-intro", 0), ("startup-intro", 66), ("startup-intro", 108),
    ("startup-waiting", 0),
    ("startup-finale", 30), ("startup-finale", 98), ("startup-finale", 185),
    ("shutdown", 0), ("shutdown", 60), ("shutdown", 108), ("shutdown", 144), ("shutdown", 209),
]  # fmt: skip

STARTUP_ORDER = [
    "startup-intro (once)",
    "startup-waiting (repeat until the dashboard is ready)",
    "startup-finale (once, then hand over to the dashboard)",
]


def still_name(segment: str, index: int) -> str:
    return f"stills/{segment}-{index:04d}.png"


def frame_svgs(segment: str) -> list[str]:
    draw, seconds, _loops, _settled = scenes.SEGMENTS[segment]
    return [draw(i / scenes.FPS) for i in range(round(seconds * scenes.FPS))]


def source_digest(svgs: list[str]) -> str:
    """Fingerprint of a segment's drawings, independent of any browser."""
    return hashlib.sha256("\n".join(svgs).encode()).hexdigest()


def storyboard_svg(name: str) -> str:
    return next(cell[3] for cell in storyboard.STARTUP + storyboard.SHUTDOWN if cell[0] == name)


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise SystemExit(f"check failed: {message}")


def render(out: Path, chrome: str) -> dict:
    """Writes assets/, stills/ and manifest.json under `out` after all checks pass."""
    segments, frames, blobs = {}, {}, {}
    for name, (_draw, seconds, loops, settled) in scenes.SEGMENTS.items():
        svgs = frame_svgs(name)
        images = raster.rasterize(svgs, WIDTH, HEIGHT, chrome)
        raw = [image.convert("RGBA").tobytes("raw", "BGRA") for image in images]
        blob = kbsa.encode(raw, WIDTH, HEIGHT, scenes.FPS, kbsa.FLAG_LOOP if loops else kbsa.FLAG_HOLD_LAST)
        _require(list(kbsa.decode(blob)) == raw, f"{name}: decoded frames differ from the rendered ones")
        if settled is not None:
            tail = raw[int(settled * scenes.FPS) + 1 :]
            _require(bool(tail) and all(f == raw[-1] for f in tail), f"{name}: final pose still moving")
        frames[name], blobs[name] = raw, blob
        segments[name] = {
            "frames": len(raw), "seconds": seconds, "loop": loops, "asset": f"assets/{name}.kbsa",
            "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(), "source_svg_sha256": source_digest(svgs),
        }  # fmt: skip
        print(f"{name}: {len(raw)} frames, {len(blob):,} bytes, decode verified")

    waiting = frames["startup-waiting"]
    base = waiting[0]
    _require(frames["startup-intro"][-1] == base, "the intro does not end on the waiting pose")
    _require(frames["startup-finale"][0] == base, "the finale does not start on the waiting pose")
    segments["startup-waiting"]["finale_can_start_after_frames"] = [i for i, f in enumerate(waiting) if f == base]
    for segment, index, drawing in STORYBOARD_MATCHES:
        approved = raster.rasterize([storyboard_svg(drawing)], WIDTH, HEIGHT, chrome)[0]
        _require(
            approved.convert("RGBA").tobytes("raw", "BGRA") == frames[segment][index],
            f"{segment}[{index}] differs from the storyboard drawing {drawing}",
        )

    manifest = {
        "format": "KBSA v1 (see FORMAT.md)",
        "width": WIDTH,
        "height": HEIGHT,
        "fps": scenes.FPS,
        "orientation": "landscape; rotation for any panel is not defined by these assets",
        "rendered_with": {"browser": raster.browser_version(chrome), "platform": f"{platform.system()} {platform.machine()}"},
        "segments": segments,
        "startup_order": STARTUP_ORDER,
    }  # fmt: skip
    _save(out, manifest, blobs, frames)
    return manifest


def _save(out: Path, manifest: dict, blobs: dict, frames: dict) -> None:
    from PIL import Image

    for folder in ("assets", "stills"):
        (out / folder).mkdir(parents=True, exist_ok=True)
    for name, blob in blobs.items():
        (out / "assets" / f"{name}.kbsa").write_bytes(blob)
    for segment, index in STILLS:
        image = Image.frombytes("RGB", (WIDTH, HEIGHT), frames[segment][index], "raw", "BGRX")
        image.save(out / still_name(segment, index), optimize=True)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _replace_committed(out: Path, manifest: dict) -> None:
    files = [s["asset"] for s in manifest["segments"].values()] + [still_name(*still) for still in STILLS]
    for stale in (HERE / "stills").glob("*.png"):
        stale.unlink()
    for name in [*files, "manifest.json"]:
        (HERE / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(out / name, HERE / name)


def compare(manifest: dict, committed: dict) -> list[str]:
    """Names of the segments whose assets differ from the committed ones."""
    old = committed.get("segments", {})
    return [n for n, s in manifest["segments"].items() if old.get(n, {}).get("sha256") != s["sha256"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m contrib.splash.build", description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=HERE / "build", help="output folder (default: %(default)s)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--require-identical", action="store_true", help="exit 1 if any asset differs")
    mode.add_argument("--write", action="store_true", help="replace the committed assets, manifest and stills")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if HERE.is_relative_to(out):
        parser.error("--out must not be, or contain, the source folder (use --write to replace the assets)")

    chrome = raster.find_chrome()
    print("browser:", raster.browser_version(chrome))
    manifest = render(out, chrome)
    committed = (
        json.loads((HERE / "manifest.json").read_text(encoding="utf-8")) if (HERE / "manifest.json").exists() else {}
    )
    differing = compare(manifest, committed)
    print("all checks passed; output in", out)
    if differing:
        print("assets that differ from the committed ones:", ", ".join(differing))
    else:
        print("all four assets are byte-identical to the committed ones")
    if args.write:
        _replace_committed(out, manifest)
        print("committed assets, manifest and stills replaced; update the pinned hashes in the tests")
    return 1 if args.require_identical and differing else 0


if __name__ == "__main__":
    raise SystemExit(main())
