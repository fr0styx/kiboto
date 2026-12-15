"""The media programs in Kiboto's image (IMGDEPS), and whether each one is here.

- Chromaprint's fpcalc (audio fingerprints) and Google's libultrahdr as one program, ultrahdr_app
  (HDR photos with a gain map): fetched or built when the image is built, each checked against the
  SHA-256 pinned in packaging/media/pin.env and run once there to say its version, then kept beside
  the code in packaging/bin like Kiboto's own rclone, so a machine of its own has them too. A
  checkout without them (a developer's) finds the ones on PATH.
- The VA-API video drivers from Debian (Intel's in every amd64 image, Mesa's in the full image) with
  vainfo. Only a GPU passed in as /dev/dri counts.
- LibRaw's dcraw_emu from Debian's libraw-bin (every image, and Kiboto OS's packages), which
  develops RAW photos (services/raw_develop.py).

available() answers for all four from the files alone: this module starts no program (ADR 0006).
A program counts when it is there and executable; its version is the one pin.env pins, which the
image build checked. VA-API counts when /dev/dri has a render node, a driver file is installed and
vainfo is there. Whether a driver really opens the GPU, and what a program says it is, is checked by
the batch that first uses them (GPU video, HDR photos, Skip intro), which runs them through the path
ADR 0006 allows. Nothing uses them yet."""

from __future__ import annotations

import glob
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWN_BIN = os.path.join(ROOT, "packaging", "bin")
PIN = os.path.join(ROOT, "packaging", "media", "pin.env")
DRI = "/dev/dri"
# where Debian puts VA-API drivers (iHD_drv_video.so, radeonsi_drv_video.so, …)
DRIVERS = "/usr/lib/*/dri/*_drv_video.so"


def program(name: str) -> str:
    """Kiboto's own copy of a program (packaging/bin), else the one on PATH, else ""."""
    own = os.path.join(OWN_BIN, name)
    if os.path.isfile(own) and os.access(own, os.X_OK):
        return own
    return shutil.which(name) or ""


def pinned() -> dict[str, str]:
    """The KEY=value lines of packaging/media/pin.env; empty when it can't be read."""
    try:
        with open(PIN, encoding="utf-8") as f:
            lines = [line.strip() for line in f]
    except OSError:
        return {}
    pairs = [line.split("=", 1) for line in lines if "=" in line and not line.startswith("#")]
    return {k: v for k, v in pairs}


def _version(name: str, key: str) -> str:
    return pinned().get(key, "").removeprefix("v") if program(name) else ""


def fpcalc_version() -> str:
    """The pinned fpcalc version ("1.6.2") when fpcalc is here, else ""."""
    return _version("fpcalc", "FPCALC_VERSION")


def ultrahdr_version() -> str:
    """The pinned libultrahdr version ("2.0.2") when ultrahdr_app is here, else ""."""
    return _version("ultrahdr_app", "ULTRAHDR_VERSION")


def libraw_version() -> str:
    """The upstream LibRaw version pin.env pins ("0.21.4") when dcraw_emu is here, else ""."""
    return _version("dcraw_emu", "LIBRAW_UPSTREAM")


def render_nodes() -> list[str]:
    """The GPU render nodes passed in (/dev/dri/renderD128, …)."""
    return sorted(glob.glob(os.path.join(DRI, "renderD*")))


def vaapi_drivers() -> list[str]:
    """The VA-API drivers installed, by name ("iHD", "radeonsi", …)."""
    names = {os.path.basename(p).removesuffix("_drv_video.so") for p in glob.glob(DRIVERS)}
    return sorted(names)


def vaapi_ready() -> bool:
    """A GPU is passed in, a VA-API driver is installed and vainfo is here to check it."""
    return bool(render_nodes() and vaapi_drivers() and program("vainfo"))


def available() -> dict[str, bool]:
    """Which media programs are here: fpcalc, VA-API on a GPU, ultrahdr_app, LibRaw's dcraw_emu."""
    return {
        "fpcalc": bool(fpcalc_version()),
        "vaapi": vaapi_ready(),
        "ultrahdr": bool(ultrahdr_version()),
        "libraw": bool(libraw_version()),
    }
