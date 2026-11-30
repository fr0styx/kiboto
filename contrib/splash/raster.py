# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
Turns SVG drawings into pixels with a headless Chromium. Needed on a build computer
only, and only by build.py.
"""

from __future__ import annotations

import base64
import glob
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

BATCH = 120
_PLAYWRIGHT_CACHES = ("Library/Caches/ms-playwright", ".cache/ms-playwright")
_ON_PATH = ("chrome-headless-shell", "chromium", "chromium-browser", "google-chrome")


def _revision(path: str) -> int:
    found = re.search(r"chromium_headless_shell-(\d+)", path)
    return int(found.group(1)) if found else 0


def find_chrome() -> str:
    """$CHROME, else Playwright's newest headless shell, else a Chromium on PATH."""
    if os.environ.get("CHROME"):
        return os.environ["CHROME"]
    found: list[str] = []
    for cache in _PLAYWRIGHT_CACHES:
        found += glob.glob(str(Path.home() / cache / "chromium_headless_shell-*/*/chrome-headless-shell"))
    if found:
        return max(found, key=_revision)
    for name in _ON_PATH:
        if located := shutil.which(name):
            return located
    raise SystemExit("No headless Chromium found. Set CHROME=/path/to/chromium (see README.md).")


def browser_version(chrome: str) -> str:
    done = subprocess.run([chrome, "--version"], check=True, capture_output=True, text=True, timeout=60)
    return done.stdout.strip()


def rasterize(svgs: list[str], width: int, height: int, chrome: str) -> list[Image.Image]:
    """
    Draws each SVG on its own canvas at the origin, so identical drawings always give
    identical pixels. (Placing them side by side in one screenshot does not: edges shimmer.)
    """
    images = []
    for start in range(0, len(svgs), BATCH):
        images += _rasterize_batch(svgs[start : start + BATCH], width, height, chrome)
    return images


def _rasterize_batch(svgs: list[str], width: int, height: int, chrome: str) -> list[Image.Image]:
    from PIL import Image

    uris = ["data:image/svg+xml;base64," + base64.b64encode(s.encode()).decode() for s in svgs]
    page = """<!doctype html><body><pre id="out"></pre><script>
(async () => { const out = [];
 for (const uri of URIS) { const img = new Image(); img.src = uri; await img.decode();
  const canvas = document.createElement('canvas'); canvas.width = WIDTH; canvas.height = HEIGHT;
  canvas.getContext('2d', {willReadFrequently: true}).drawImage(img, 0, 0);
  out.push(canvas.toDataURL('image/png')); }
 document.getElementById('out').textContent = 'BEGIN' + out.join('|') + 'END'; })();
</script>"""
    page = page.replace("WIDTH", str(width)).replace("HEIGHT", str(height)).replace("URIS", json.dumps(uris))
    with tempfile.TemporaryDirectory(prefix="kib-") as tmp:
        html = Path(tmp, "frames.html")
        html.write_text(page, encoding="utf-8")
        result = subprocess.run(
            [chrome, "--headless", "--disable-gpu", "--force-color-profile=srgb", "--disable-background-networking",
             f"--user-data-dir={tmp}/profile", "--virtual-time-budget=120000", "--dump-dom", html.as_uri()],
            check=True, capture_output=True, text=True, timeout=300,
        )  # fmt: skip
    found = re.search(r"BEGIN(.*)END</pre>", result.stdout, re.S)
    data = found.group(1).split("|") if found else []
    if len(data) != len(svgs):
        raise SystemExit(f"Chromium returned {len(data)} of {len(svgs)} frames")
    return [Image.open(io.BytesIO(base64.b64decode(d.split(",", 1)[1]))).convert("RGB") for d in data]
