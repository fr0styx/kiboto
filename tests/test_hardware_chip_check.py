"""The graphics chip check on the hardware runner (scripts/hardware_chip_check.py): the one-clip test
run where PyAV has Quick Sync, or in the image built for the commit (fetched without Docker and
started through its own loader); PASS/FAIL per codec in the log and nothing else, the numbers in the
results folder; SKIP when it can't run, FAIL with --require-chip when no render node is passed in."""

import importlib.util
import json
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

NUMBERS = {
    "opens": True,
    "codecs": {
        "h264": {"pass": True, "frames": 125, "expected_frames": 125, "bytes": 51234, "seconds": 1.5},
        "hevc": {"pass": True, "frames": 125, "expected_frames": 125, "bytes": 50111, "seconds": 1.7},
    },
}


def test_it_says_why_it_skips():
    assert "plain av wheel" in check.why_skip(["videotoolbox"], ["/dev/dri/renderD128"])
    assert "plain av wheel" in check.why_skip(["vaapi"], ["/dev/dri/renderD128"])
    assert "render node" in check.why_skip(["vaapi", "qsv"], [])
    assert check.why_skip(["cuda", "vaapi", "qsv"], ["/dev/dri/renderD128"]) == ""


def test_the_log_says_pass_or_fail_per_codec_and_nothing_else():
    assert check.verdict(NUMBERS) == (["PASS chip h264", "PASS chip hevc", "PASS chip"], 0)
    hevc_bad = {"opens": True, "codecs": {**NUMBERS["codecs"], "hevc": {"pass": False, "error": "MemoryError"}}}
    assert check.verdict(hevc_bad) == (["PASS chip h264", "FAIL chip hevc", "FAIL chip"], 1)
    assert check.verdict({"opens": False, "codecs": {}}) == (["FAIL chip (Quick Sync did not open)"], 1)
    assert check.verdict({"opens": True, "codecs": {}})[1] == 1  # no codec tried is no pass


@pytest.fixture()
def runner(monkeypatch, tmp_path):
    """The runner: the plain av wheel, a render node, an image for the commit and its Python's answer."""
    state = {"image": str(tmp_path / "img"), "answer": NUMBERS, "ran": [], "nodes": ["/dev/dri/renderD128"]}
    monkeypatch.setattr(check, "_local_devices", lambda: ["vaapi"])
    monkeypatch.setattr(check, "_render_nodes", lambda: state["nodes"])
    image_rootfs = types.SimpleNamespace(fetch=lambda commit, folder: state["ran"].append(commit) or state["image"])
    monkeypatch.setitem(sys.modules, "image_rootfs", image_rootfs)
    monkeypatch.setattr(check, "in_image", lambda root: state["answer"])
    monkeypatch.setenv("GITHUB_SHA", "8622c7071aa")
    return state


def test_it_runs_in_the_commits_image_and_keeps_the_numbers_on_the_machine(runner, tmp_path, capsys):
    assert check.main(["--require-chip", "--results", str(tmp_path / "results")]) == 0
    assert capsys.readouterr().out == "PASS chip h264\nPASS chip hevc\nPASS chip\n"
    assert runner["ran"] == ["8622c7071aa"]
    (saved,) = (tmp_path / "results" / "chip").iterdir()
    numbers = json.loads(saved.read_text())
    assert numbers["ran_in"] == "image" and numbers["codecs"]["hevc"]["bytes"] == 50111


def test_a_failed_codec_fails_the_run_without_saying_why_in_the_log(runner, tmp_path, capsys):
    runner["answer"] = {"opens": True, "codecs": {"h264": {"pass": False, "error": "ValueError", "frames": 3}}}
    assert check.main(["--require-chip", "--results", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert out == "FAIL chip h264\nFAIL chip\n" and "ValueError" not in out


def test_no_image_for_the_commit_yet_is_a_skip_with_a_warning(runner, capsys):
    runner["image"] = None
    assert check.main(["--require-chip", "--commit", "abcdef1234"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("SKIP chip (no image was published for this commit yet)") and "::warning" in out
    assert runner["ran"] == ["abcdef1234"]


def test_a_missing_render_node_fails_only_where_the_chip_is_required(runner, capsys):
    runner["nodes"] = []
    assert check.main(["--require-chip"]) == 1
    assert capsys.readouterr().out == "FAIL chip (no /dev/dri render node is passed in)\n"
    assert check.main([]) == 0
    assert capsys.readouterr().out == "SKIP chip (no /dev/dri render node is passed in)\n"
    assert runner["ran"] == []


def test_an_error_on_the_way_names_its_kind_only(runner, capsys, monkeypatch):
    def broken(commit, folder):
        raise OSError("connection to 192.0.2.7 refused")

    monkeypatch.setitem(sys.modules, "image_rootfs", types.SimpleNamespace(fetch=broken))
    assert check.main(["--require-chip"]) == 1
    assert capsys.readouterr().out == "FAIL chip (the test could not run: OSError)\n"


def test_the_image_runs_through_its_own_loader_python_and_drivers(tmp_path, monkeypatch):
    root = tmp_path / "img"
    (root / "usr/bin").mkdir(parents=True)
    for name in ("python3.13", "python3.13-config", "python3"):
        (root / "usr/bin" / name).write_text("")
    cmd, env = check.image_command(str(root))
    lib = str(root / "usr/lib/x86_64-linux-gnu")
    assert cmd[:4] == [
        os.path.join(lib, "ld-linux-x86-64.so.2"),
        "--library-path",
        f"{lib}:{root}/usr/lib",
        str(root / "usr/bin/python3.13"),
    ]
    assert cmd[-2:] == [os.path.abspath(check.__file__), "--inner"]
    assert env["PYTHONHOME"] == str(root / "usr")
    assert env["PYTHONPATH"].split(os.pathsep) == [str(root / check.SITE), check.ROOT]
    assert env["LIBVA_DRIVERS_PATH"] == os.path.join(lib, "dri") and env["ONEVPL_SEARCH_PATH"] == lib
    assert "GITHUB_TOKEN" not in env and "LD_LIBRARY_PATH" not in env


def test_the_images_answer_is_its_last_json_line(tmp_path, monkeypatch):
    (tmp_path / "usr/bin").mkdir(parents=True)
    (tmp_path / "usr/bin/python3.13").write_text("")
    said = types.SimpleNamespace(stdout='driver noise\n{"opens": true, "codecs": {}}\n', returncode=0)
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **k: said)
    assert check.in_image(str(tmp_path)) == {"opens": True, "codecs": {}}
    said.stdout, said.returncode = "Segmentation fault\n", -11
    assert check.in_image(str(tmp_path)) == {"opens": False, "codecs": {}, "error": "the image's Python ended with -11"}


@pytest.fixture()
def chip(monkeypatch, tmp_path):
    """Quick Sync here: PyAV with VA-API, a render node, the chip stood in by the processor."""
    from backend.services import video_chip

    stand_in = video_chip.Kit({"h264": "h264", "hevc": "hevc"}, False, "scale", "libx264", "yuv420p")
    state = {"opens": True}
    monkeypatch.setattr(check, "quick_sync_opens", lambda: state["opens"])
    monkeypatch.setattr(check, "_local_devices", lambda: ["vaapi", "qsv"])
    monkeypatch.setattr(check, "_render_nodes", lambda: ["/dev/dri/renderD128"])
    monkeypatch.setattr(video_chip, "KIT", stand_in)
    monkeypatch.setattr(video_chip, "CODECS", ("h264",))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return state


def test_where_pyav_has_quick_sync_the_clip_runs_here_and_is_measured(chip, tmp_path, capsys):
    assert check.main(["--results", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "PASS chip h264\nPASS chip\n"
    (saved,) = (tmp_path / "chip").iterdir()
    row = json.loads(saved.read_text())["codecs"]["h264"]
    assert row["pass"] and row["frames"] == row["expected_frames"] == 125
    assert (row["width"], row["height"]) == (640, 360) and row["bytes"] > 0
    assert row["brightness_off_max"] <= row["brightness_slack"]


def test_a_dark_picture_fails_with_its_numbers(chip, monkeypatch, tmp_path, capsys):
    from backend.services import video_gpu

    monkeypatch.setattr(video_gpu, "brightness", lambda frame: 0.0)  # every frame came out black
    row = check.measure_codec("h264")
    assert not row["pass"] and row["frames"] == 125 and row["brightness_off_max"] > row["brightness_slack"]


def test_a_driver_error_fails_the_codec_and_quick_sync_not_opening_fails_the_run(chip, monkeypatch, tmp_path, capsys):
    from backend.services import video_gpu

    def boom(data):
        raise RuntimeError("i915 at 192.0.2.7 said no")

    monkeypatch.setattr(video_gpu, "_through_chip", boom)
    row = check.measure_codec("h264")
    assert row["pass"] is False and row["error"] == "RuntimeError" and "192.0.2.7" not in json.dumps(row)
    chip["opens"] = False
    assert check.main(["--results", str(tmp_path)]) == 1
    assert capsys.readouterr().out == "FAIL chip (Quick Sync did not open)\n"


def test_the_inner_run_prints_its_numbers_as_one_json_line(chip, capsys):
    assert check.main(["--inner"]) == 0
    numbers = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert numbers["opens"] and numbers["codecs"]["h264"]["pass"]


def test_every_hardware_run_requires_the_chip_check():
    with open(os.path.join(ROOT, ".github", "workflows", "hardware.yml"), encoding="utf-8") as f:
        flow = f.read()
    job = flow.split("\n  chip:\n", 1)[1].split("\n  ai-eval:\n", 1)[0]
    assert "scripts/hardware_chip_check.py --require-chip" in job
    assert "--tmp /results/tmp-chip" in job
