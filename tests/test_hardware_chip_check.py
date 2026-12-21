"""The graphics chip check on the hardware runner (scripts/hardware_chip_check.py): SKIP where PyAV has
no VA-API or no render node is passed in, FAIL when Quick Sync won't open or the test clip fails, PASS
with the codecs that went through the chip."""

import importlib.util
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "hardware_chip_check", os.path.join(ROOT, "scripts", "hardware_chip_check.py")
)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_it_says_why_it_skips():
    assert "plain av wheel" in check.why_skip(["videotoolbox"], ["/dev/dri/renderD128"])
    assert "plain av wheel" in check.why_skip(["vaapi"], ["/dev/dri/renderD128"])
    assert "render node" in check.why_skip(["vaapi", "qsv"], [])
    assert check.why_skip(["cuda", "vaapi", "qsv"], ["/dev/dri/renderD128"]) == ""


@pytest.fixture()
def chip(monkeypatch, tmp_path):
    """A PyAV with VA-API and a render node, Quick Sync answering as each test says."""
    state = {"opens": True, "test": {"codecs": ["h264", "hevc"], "detail": ""}}

    def device(kind):
        if not state["opens"]:
            raise MemoryError("Cannot allocate memory\nsecond line")
        assert kind == "qsv"

    hwaccel = types.SimpleNamespace(HWDevice=device, hwdevices_available=lambda: ["vaapi", "qsv"])
    monkeypatch.setitem(sys.modules, "av.codec.hwaccel", hwaccel)
    monkeypatch.setattr(check.glob, "glob", lambda pattern: ["/dev/dri/renderD128"])
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from backend.services import video_gpu

    monkeypatch.setattr(video_gpu, "run_test", lambda: state["test"])
    return state


def test_it_passes_with_the_codecs_that_went_through_the_chip(chip, capsys):
    assert check.main() == 0
    assert capsys.readouterr().out == "PASS chip (Quick Sync opens; the test clip passed for h264, hevc)\n"


def test_it_fails_when_quick_sync_will_not_open(chip, capsys):
    chip["opens"] = False
    assert check.main() == 1
    assert capsys.readouterr().out == "FAIL chip (Quick Sync did not open: Cannot allocate memory)\n"


def test_it_fails_when_the_test_clip_does_not_pass(chip, capsys):
    chip["test"] = {"codecs": [], "detail": "h264: the picture came out dark"}
    assert check.main() == 1
    assert "FAIL chip (the test clip did not pass: h264: the picture came out dark)" in capsys.readouterr().out


def test_it_skips_with_the_plain_wheel_or_no_render_node(monkeypatch, capsys):
    hwaccel = types.SimpleNamespace(HWDevice=None, hwdevices_available=lambda: ["videotoolbox"])
    monkeypatch.setitem(sys.modules, "av.codec.hwaccel", hwaccel)
    assert check.main() == 0
    assert capsys.readouterr().out.startswith("SKIP chip (this PyAV has no VA-API")
    monkeypatch.setitem(sys.modules, "av.codec.hwaccel", None)  # no PyAV at all
    assert check.main() == 0
    assert capsys.readouterr().out == "SKIP chip (no PyAV here)\n"
