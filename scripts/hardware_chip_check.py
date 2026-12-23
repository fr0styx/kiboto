"""The graphics chip check on the hardware runner (hardware.yml, docs/HARDWARE_RUNNER.md).

    python scripts/hardware_chip_check.py --require-chip            # the runner, every hardware run
    python scripts/hardware_chip_check.py                           # anywhere: SKIP where it can't run

It runs "Use the graphics chip"'s own one-clip test (video_gpu: a 5-second clip, once as H.264 and
once as HEVC, decoded on the chip with *_qsv, resized there with vpp_qsv and encoded there with
h264_qsv) and checks each codec's result the way the app does: every frame there, at the new size,
each one as bright as it went in. It needs PyAV and FFmpeg built with VA-API, which only the amd64
image has (packaging/pyav), and an Intel render node. Where this Python's PyAV has them (inside the
image) the test runs here. Elsewhere the amd64 image built for this commit (GITHUB_SHA, or --commit)
is fetched from the registry without Docker (image_rootfs.py) and the test runs in the image's own
Python, FFmpeg and PyAV, started through the image's dynamic loader; this checkout's code is used,
which is the image's code for that commit.

The public log says PASS or FAIL per codec and nothing about the machine; the numbers (frames,
size, bytes, brightness, seconds) go to --results/chip/<date>.json on the machine. Any codec that
fails, or Quick Sync not opening, fails the run. SKIP (and pass) when no image was published for the
commit yet; with --require-chip a missing render node fails, without it it is a SKIP too."""

from __future__ import annotations

import argparse
import glob
import io
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
SITE = "opt/kiboto/venv/lib/python3.13/site-packages"
LIBDIR = "usr/lib/x86_64-linux-gnu"
INNER_TIMEOUT = 600  # seconds for both codecs' clips in the image's Python


def why_skip(devices: list[str], nodes: list[str]) -> str:
    if "vaapi" not in devices or "qsv" not in devices:
        return "this PyAV has no VA-API or Quick Sync (the plain av wheel; the amd64 image builds its own)"
    if not nodes:
        return "no /dev/dri render node is passed in"
    return ""


def _render_nodes() -> list[str]:
    return sorted(glob.glob("/dev/dri/renderD*"))


def _local_devices() -> list[str] | None:
    try:
        from av.codec.hwaccel import hwdevices_available
    except ImportError:
        return None
    return list(hwdevices_available())


# --- the test, run where PyAV has Quick Sync ------------------------------------------------------


def measure_codec(codec: str) -> dict:
    """One codec's part of the test clip, as numbers: did it pass, and what came out."""
    import av

    from backend.services import video_gpu

    began = time.monotonic()
    row: dict = {"pass": False, "frames": 0, "expected_frames": video_gpu.TEST_FRAMES, "bytes": 0}
    try:
        data = video_gpu._through_chip(video_gpu.make_clip(codec))
        row["bytes"] = len(data)
        with av.open(io.BytesIO(data), "r") as back:
            frames = list(back.decode(video=0))
        row["frames"] = len(frames)
        if frames:
            row["width"], row["height"] = frames[0].width, frames[0].height
        row["pass"] = video_gpu._check(frames, video_gpu.TEST_OUT) == ""
        offs = [abs(video_gpu.brightness(f) - video_gpu._level(i)) for i, f in enumerate(frames)]
        row["brightness_off_max"] = round(max(offs), 2) if offs else None
        row["brightness_slack"] = video_gpu.LUMA_SLACK
    except Exception as e:  # noqa: BLE001 - any error a driver raises is a failed part
        row["error"] = type(e).__name__
    row["seconds"] = round(time.monotonic() - began, 2)
    return row


def quick_sync_opens() -> bool:
    from av.codec.hwaccel import HWDevice

    try:
        HWDevice("qsv")
    except Exception:  # noqa: BLE001 - any refusal is the answer
        return False
    return True


def measure() -> dict:
    """{"opens", "codecs": {codec: numbers}} on this machine's chip."""
    if not quick_sync_opens():
        return {"opens": False, "codecs": {}}
    os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="kiboto-chip-check-"))
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from backend.services import video_chip

    return {"opens": True, "codecs": {codec: measure_codec(codec) for codec in video_chip.CODECS}}


# --- the image's Python, started on the runner ----------------------------------------------------


def image_command(root: str) -> tuple[list[str], dict[str, str]]:
    """The command and environment that run this script's test in the unpacked image at root."""
    lib = os.path.join(root, LIBDIR)
    pythons = sorted(glob.glob(os.path.join(root, "usr/bin/python3.[0-9]*")))
    pythons = [p for p in pythons if os.path.basename(p).replace(".", "").replace("python", "").isdigit()]
    if not pythons:
        raise FileNotFoundError("the image has no Python")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": tempfile.gettempdir(),
        "PYTHONHOME": os.path.join(root, "usr"),
        "PYTHONPATH": os.pathsep.join([os.path.join(root, SITE), ROOT]),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LIBVA_DRIVERS_PATH": os.path.join(lib, "dri"),
        "LIBVA_DRIVER_NAME": "iHD",
        "ONEVPL_SEARCH_PATH": lib,
        "DATA_DIR": tempfile.mkdtemp(prefix="kiboto-chip-check-"),
    }
    loader = os.path.join(lib, "ld-linux-x86-64.so.2")
    paths = os.pathsep.join([lib, os.path.join(root, "usr/lib")])
    return [loader, "--library-path", paths, pythons[-1], os.path.abspath(__file__), "--inner"], env


def in_image(root: str) -> dict:
    cmd, env = image_command(root)
    done = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=INNER_TIMEOUT, check=False)
    for line in reversed(done.stdout.splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    return {"opens": False, "codecs": {}, "error": f"the image's Python ended with {done.returncode}"}


# --- the verdict ----------------------------------------------------------------------------------


def verdict(found: dict) -> tuple[list[str], int]:
    """The public lines (PASS/FAIL per codec, nothing else) and the exit code."""
    if not found.get("opens"):
        return ["FAIL chip (Quick Sync did not open)"], 1
    codecs = found.get("codecs") or {}
    lines = [f"{'PASS' if row.get('pass') else 'FAIL'} chip {codec}" for codec, row in codecs.items()]
    ok = bool(codecs) and all(row.get("pass") for row in codecs.values())
    return lines + [f"{'PASS' if ok else 'FAIL'} chip"], 0 if ok else 1


def save(results: str, found: dict, how: str) -> None:
    try:
        out = os.path.join(results, "chip")
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, time.strftime("%Y-%m-%d-%H%M") + ".json"), "w", encoding="utf-8") as f:
            json.dump({"ran_in": how, **found}, f, indent=1)
    except OSError as e:
        print(f"results not saved: {e.strerror}")


def run(args) -> tuple[dict | None, str, str]:
    """(numbers, where it ran, why skipped). Skips only when the test can't run here."""
    devices = _local_devices()
    nodes = _render_nodes()
    if not nodes:
        return None, "", "no /dev/dri render node is passed in"
    if devices is not None and not why_skip(devices, nodes):
        return measure(), "here", ""
    commit = args.commit or os.environ.get("GITHUB_SHA", "")
    if not commit:
        return None, "", "this PyAV has no VA-API or Quick Sync and no commit names an image"
    sys.path.insert(0, HERE)
    import image_rootfs

    root = image_rootfs.fetch(commit, args.tmp)
    if root is None:
        return None, "", "no image was published for this commit yet"
    return in_image(root), "image", ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--inner", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--commit", default="", help="the commit whose image to test (default GITHUB_SHA)")
    ap.add_argument("--tmp", default=os.path.join(tempfile.gettempdir(), "kiboto-chip-image"))
    ap.add_argument("--results", default=os.environ.get("HW_RESULTS_DIR", "/results"))
    ap.add_argument("--require-chip", action="store_true", help="a missing render node fails the run")
    args = ap.parse_args(argv)
    if args.inner:  # in the image's Python: the numbers as one JSON line
        print(json.dumps(measure()))
        return 0
    try:
        found, how, skip = run(args)
    except Exception as e:  # noqa: BLE001 - the log names the kind of error only
        print(f"FAIL chip (the test could not run: {type(e).__name__})")
        return 1
    if found is None:
        if args.require_chip and skip.startswith("no /dev/dri"):
            print(f"FAIL chip ({skip})")
            return 1
        print(f"SKIP chip ({skip})")
        if "no image" in skip:
            print("::warning title=Graphics chip::no image was published for this commit yet; the check did not run")
        return 0
    lines, code = verdict(found)
    print("\n".join(lines))
    save(args.results, found, how)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
