# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Kiboto Authors
"""
The scene sources: self-contained, free of embedded or external material, and still the
drawings the committed assets were rendered from. No browser needed.
"""

import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from contrib.splash import build, scenes

HERE = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
SVG = "{http://www.w3.org/2000/svg}"
SHAPES = {"svg", "g", "path", "rect", "circle", "ellipse", "clipPath"}


@pytest.fixture(scope="module")
def drawings() -> dict[str, list[str]]:
    return {name: build.frame_svgs(name) for name in scenes.SEGMENTS}


def test_sources_import_from_a_copy_of_this_folder_alone(tmp_path):
    """
    No external source folder, import-path edit or third-party package: -S leaves out
    site-packages, and the only code on the path is the copied folder.
    """
    copy = tmp_path / "contrib" / "splash"
    shutil.copytree(HERE, copy, ignore=shutil.ignore_patterns("build", "__pycache__"))
    program = """
import sys
before = list(sys.path)
from contrib.splash import build, kbsa, raster, rig, scenes, storyboard
for name in scenes.SEGMENTS:
    build.frame_svgs(name)
for name, module in list(sys.modules.items()):
    file = getattr(module, "__file__", None) or ""
    if name.startswith("contrib"):
        assert all(p.startswith(sys.argv[1]) for p in getattr(module, "__path__", [file])), (name, file)
assert not {"animate", "storyboard", "rig", "scenes", "kbsa", "PIL"} & set(sys.modules), sorted(sys.modules)
assert sys.path == before
"""
    done = subprocess.run(
        [sys.executable, "-E", "-S", "-B", "-c", program, str(tmp_path.resolve())],
        cwd=tmp_path.resolve(), capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("name", scenes.SEGMENTS)
def test_drawings_are_the_ones_the_assets_were_made_from(drawings, name):
    entry = MANIFEST["segments"][name]
    assert len(drawings[name]) == entry["frames"]
    assert build.source_digest(drawings[name]) == entry["source_svg_sha256"], (
        "the scene sources changed: rebuild with python3 -m contrib.splash.build --write"
    )


def test_segment_timing_matches_the_manifest():
    for name, (_draw, seconds, loops, _settled) in scenes.SEGMENTS.items():
        assert (seconds, loops) == (MANIFEST["segments"][name]["seconds"], MANIFEST["segments"][name]["loop"])
    assert scenes.FPS == MANIFEST["fps"] == 30
    assert scenes.SEGMENTS["startup-finale"][1] == 6.2


def test_every_drawing_is_plain_self_contained_vector_art(drawings):
    """Only basic shapes: no images, fonts, text, scripts, links or outside references."""
    every = [svg for frames in drawings.values() for svg in frames]
    every += [cell[3] for cell in build.storyboard.STARTUP + build.storyboard.SHUTDOWN]
    assert len(every) == 642 + 14
    for svg in set(every):
        root = ET.fromstring(svg)
        assert (root.get("width"), root.get("height")) == ("640", "172")
        for element in root.iter():
            assert element.tag.removeprefix(SVG) in SHAPES, element.tag
            for key, value in element.attrib.items():
                assert "href" not in key and not key.startswith("on"), key
                assert "data:" not in value and "//" not in value, (key, value)
                assert "url(" not in value or value.startswith("url(#"), (key, value)


def test_storyboard_matches_name_real_drawings():
    for segment, _index, drawing in build.STORYBOARD_MATCHES:
        assert segment in scenes.SEGMENTS
        assert build.storyboard_svg(drawing).startswith("<svg ")


def test_build_refuses_to_render_over_the_sources(capsys):
    for out in (HERE, HERE.parent):
        with pytest.raises(SystemExit) as stop:
            build.main(["--out", str(out)])
        assert stop.value.code == 2
        assert "must not be" in capsys.readouterr().err
