"""Picture viewer: one list of picture formats, and the embedded preview of every RAW kind."""

import io
import json
import os
import subprocess
import sys

import pytest
from PIL import Image

from backend.services import photo_formats, raw_preview, thumbs
from tests import photo_samples as ps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_the_list_names_every_format_the_viewer_promises():
    table = photo_formats.table()
    for ext in ["jpg", "jpeg", "png", "gif", "webp", "avif", "heic", "heif", "jxl", "tif", "tiff", "bmp", "svg", "ico"]:
        assert ext in table["image"], ext
    for ext in [
        "dng",
        "cr2",
        "cr3",
        "nef",
        "nrw",
        "arw",
        "srf",
        "sr2",
        "raf",
        "orf",
        "rw2",
        "pef",
        "srw",
        "x3f",
        "3fr",
        "iiq",
        "erf",
        "mrw",
    ]:
        assert table["formats"][ext]["group"] == "raw" and table["formats"][ext]["server_copy"], ext
    assert table["formats"]["jpg"] == {
        "group": "native",
        "mime": "image/jpeg",
        "server_copy": False,
        "thumbnail": True,
        "animated": False,
    }
    assert table["formats"]["gif"]["animated"] and table["formats"]["webp"]["animated"]
    assert table["formats"]["heic"]["server_copy"] and table["formats"]["tif"]["server_copy"]
    assert not table["formats"]["svg"]["thumbnail"]
    # JPEG XL needs libjxl (jxl_image.py; the image and Kiboto OS have it): no copy is promised without it
    assert table["formats"]["jxl"]["server_copy"] == photo_formats.jxl_decoder()


def test_thumbnails_and_the_viewer_share_the_list():
    assert {e for e in photo_formats.IMAGE_EXTS if thumbs.kind("a" + e) == "image"} == set(photo_formats.decodable())
    assert ".cr3" in thumbs.IMAGE_EXTS and ".svg" not in thumbs.IMAGE_EXTS
    assert photo_formats.server_copy("/a/b.NEF") and not photo_formats.server_copy("/a/b.jpg")


def test_the_page_gets_the_same_list(client, auth_headers):
    r = client.get("/api/fs/formats", headers=auth_headers)
    assert r.status_code == 200 and r.json() == photo_formats.table()


def test_the_generated_frontend_list_is_current():
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "photo_formats.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=60,
    )
    assert out.returncode == 0, out.stdout + out.stderr


def _write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_nef_takes_the_jpg_from_raw_measured_from_its_own_header(tmp_path):
    big, small = ps.jpeg(400, 300), ps.jpeg(160, 120)
    path = _write(tmp_path, "a.nef", ps.nef(big, small, orientation=6))
    data, orientation = raw_preview.preview_file(path, 256)
    assert data == big and orientation == 6
    assert raw_preview.dimensions(path) == (6000, 4000, 6)  # the sensor's size, from the RAW directory


def test_cr2_never_takes_the_lossless_sensor_data(tmp_path):
    big, small = ps.jpeg(400, 300), ps.jpeg(160, 120)
    path = _write(tmp_path, "a.cr2", ps.cr2(big, small))
    assert raw_preview.preview_file(path, 8000)[0] == big  # the largest Pillow can decode
    assert raw_preview.preview_file(path, 100) == (small, 8)


@pytest.mark.parametrize("name,maker", [("a.orf", ps.orf), ("a.rw2", ps.rw2), ("a.raf", ps.raf), ("a.x3f", ps.x3f)])
def test_other_makers_previews(tmp_path, name, maker):
    big = ps.jpeg(400, 300, (10, 200, 10))
    path = _write(tmp_path, name, maker(big))
    data, _orientation = raw_preview.preview_file(path, 256)
    assert data[:2] == b"\xff\xd8" and ps.size_of(data) == (400, 300)


def test_cr3_full_size_track_preview_and_thumbnail(tmp_path):
    full, mid, thumb = ps.jpeg(600, 400), ps.jpeg(300, 200), ps.jpeg(160, 120)
    path = _write(tmp_path, "a.cr3", ps.cr3(full, mid, thumb))
    assert ps.size_of(raw_preview.preview_file(path, 5000)[0]) == (600, 400)
    assert ps.size_of(raw_preview.preview_file(path, 250)[0]) == (300, 200)
    assert ps.size_of(raw_preview.preview_file(path, 100)[0]) == (160, 120)
    assert raw_preview.preview_file(path, 100)[1] == raw_preview.UNKNOWN_ORIENTATION


def test_an_unknown_layout_is_scanned_and_a_thumbnail_inside_a_jpeg_is_not_counted(tmp_path):
    big, small = ps.jpeg(400, 300), ps.jpeg(80, 60)
    path = _write(tmp_path, "a.mrw", ps.mrw(big, small))
    assert ps.size_of(raw_preview.preview_file(path, 1000)[0]) == (400, 300)
    assert ps.size_of(raw_preview.preview_file(path, 64)[0]) == (80, 60)
    with open(path, "rb") as f:
        spans = raw_preview._scan(f)
    assert len(spans) == 2  # the big one (with its nested thumbnail) and the loose small one


def test_a_raw_without_any_jpeg_has_no_preview(tmp_path):
    path = _write(tmp_path, "a.pef", b"II*\x00\x08\x00\x00\x00\x00\x00\x00\x00\x00\x00" + b"\x00" * 64)
    assert raw_preview.preview_file(path, 256) is None
    assert raw_preview.dimensions(path) is None
    assert thumbs.render(path, 256) is None


def test_raw_thumbnails_are_turned_by_the_jpegs_own_exif_when_the_file_doesnt_say(tmp_path):
    turned = ps.jpeg(400, 300, orientation=6)
    path = _write(tmp_path, "a.raf", ps.raf(turned))
    data = thumbs.render(path, 256)
    with Image.open(io.BytesIO(data)) as im:
        assert im.size == (192, 256)
    assert raw_preview.dimensions(path) == (400, 300, 6)


def test_jpeg_size_reads_frame_headers_only():
    assert raw_preview.jpeg_size(ps.jpeg(33, 22)) == (33, 22)
    assert raw_preview.jpeg_size(ps.lossless_jpeg()) is None
    assert raw_preview.jpeg_size(b"not a jpeg") is None
    assert json.dumps(photo_formats.table())  # plain JSON for the page
