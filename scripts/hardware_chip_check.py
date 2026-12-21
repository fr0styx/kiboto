"""The graphics chip check on the hardware runner (hardware.yml, docs/HARDWARE_RUNNER.md).

    python scripts/hardware_chip_check.py

Where PyAV was built with VA-API (the amd64 image's, packaging/pyav) and an Intel render node is passed
in, it opens Quick Sync (HWDevice("qsv")) and runs "Use the graphics chip"'s own test clip
(video_gpu.run_test: decoded, resized and encoded on the chip, its brightness checked), and fails when
either does not work. Anywhere else it says SKIP and why, and passes: the plain av wheel (no VA-API), no
/dev/dri. Like the other hardware checks it prints PASS, FAIL or SKIP with the codecs, no timings."""

from __future__ import annotations

import glob
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def why_skip(devices: list[str], nodes: list[str]) -> str:
    if "vaapi" not in devices or "qsv" not in devices:
        return "this PyAV has no VA-API or Quick Sync (the plain av wheel; the amd64 image builds its own)"
    if not nodes:
        return "no /dev/dri render node is passed in"
    return ""


def main() -> int:
    try:
        from av.codec.hwaccel import HWDevice, hwdevices_available
    except ImportError:
        print("SKIP chip (no PyAV here)")
        return 0
    skip = why_skip(list(hwdevices_available()), sorted(glob.glob("/dev/dri/renderD*")))
    if skip:
        print(f"SKIP chip ({skip})")
        return 0
    try:
        HWDevice("qsv")
    except Exception as e:  # noqa: BLE001 - any refusal is the answer
        print(f"FAIL chip (Quick Sync did not open: {str(e).splitlines()[0] if str(e) else type(e).__name__})")
        return 1
    os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="kiboto-chip-check-"))
    sys.path.insert(0, ROOT)
    from backend.services import video_gpu

    result = video_gpu.run_test()
    if not result["codecs"]:
        print(f"FAIL chip (the test clip did not pass: {result['detail']})")
        return 1
    print(f"PASS chip (Quick Sync opens; the test clip passed for {', '.join(result['codecs'])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
