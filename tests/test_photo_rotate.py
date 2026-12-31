"""Picture viewer: turning a photo in its file without losing quality, and undoing it."""

import io
import os
import struct
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from backend.services import photo_rotate as pr
from tests import photo_samples as ps


def _picture_data(jpeg):
    """The compressed picture of a JPEG (from its first SOS on): what a lossless turn leaves alone."""
    i = 2
    while jpeg[i + 1] != 0xDA:
        i += 2 + struct.unpack(">H", jpeg[i + 2 : i + 4])[0]
    return jpeg[i:]


def _orientation(data):
    with Image.open(io.BytesIO(data)) as img:
        return img.getexif().get(0x0112)


def _shown(data):
    from PIL import ImageOps

    with Image.open(io.BytesIO(data)) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def test_turns_and_mirrors_combine_like_the_picture_does():
    assert pr.combine(1, 1, None) == 6 and pr.combine(6, 1, None) == 3 and pr.combine(3, 1, None) == 8
    assert pr.combine(8, 1, None) == 1 and pr.combine(1, 4, None) == 1
    assert pr.combine(1, 0, "h") == 2 and pr.combine(2, 0, "h") == 1 and pr.combine(1, 0, "v") == 4
    for o in range(1, 9):  # four quarter turns, or two mirrors, change nothing
        assert pr.combine(pr.combine(o, 2, None), 2, None) == o
        assert pr.combine(pr.combine(o, 0, "v"), 0, "v") == o


@pytest.mark.parametrize("start", [None, 1, 6, 8])
def test_a_jpeg_is_turned_by_its_tag_and_its_picture_data_is_untouched(start):
    data = ps.jpeg(64, 48, orientation=start)
    before = _shown(data)
    out, value = pr.rotate_jpeg(data, 1, None)
    assert _picture_data(out) == _picture_data(data)
    assert _orientation(out) == value == pr.combine(start or 1, 1, None)
    expected = before.transpose(Image.Transpose.ROTATE_270)
    assert ImageChops.difference(_shown(out), expected).getbbox() is None


def test_exif_without_an_orientation_tag_gets_one_and_keeps_everything_else():
    exif = Image.Exif()
    exif[0x010F] = "Camera Maker"
    exif.get_ifd(0x8769)[0x9003] = "2024:05:01 10:20:30"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (48.0, 51.0, 30.0)
    data = ps.jpeg(64, 48, exif=exif)
    assert _orientation(data) is None
    out, value = pr.rotate_jpeg(data, 3, "h")
    assert value == pr.combine(1, 3, "h") and _orientation(out) == value
    with Image.open(io.BytesIO(out)) as img:
        ex = img.getexif()
        assert ex[0x010F] == "Camera Maker"
        assert ex.get_ifd(0x8769)[0x9003] == "2024:05:01 10:20:30"
        assert ex.get_ifd(0x8825)[1] == "N"
    assert _picture_data(out) == _picture_data(data)


def test_the_embedded_xmp_orientation_follows():
    data = ps.jpeg(32, 32, orientation=1)
    xmp = b'http://ns.adobe.com/xap/1.0/\0<x:xmpmeta><rdf:Description tiff:Orientation="1"/></x:xmpmeta>'
    seg = b"\xff\xe1" + struct.pack(">H", len(xmp) + 2) + xmp
    out, value = pr.rotate_jpeg(data[:2] + seg + data[2:], 1, None)
    assert value == 6 and b'tiff:Orientation="6"' in out


def test_a_tiff_is_turned_by_its_tag(tmp_path):
    p = tmp_path / "scan.tif"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(p, format="TIFF")
    out, value = pr.rotate_tiff(p.read_bytes(), 1, None)
    assert value == 6
    with Image.open(io.BytesIO(out)) as img:
        assert img.getexif()[0x0112] == 6
        img.load()
    tagged = tmp_path / "tagged.tif"
    Image.new("RGB", (40, 30)).save(tagged, format="TIFF", tiffinfo={274: 6})
    out2, value2 = pr.rotate_tiff(tagged.read_bytes(), 1, None)
    assert value2 == 3 and len(out2) == tagged.stat().st_size  # patched in place


@pytest.mark.parametrize(
    "fmt,ext,kw", [("PNG", ".png", {}), ("WEBP", ".webp", {"lossless": True}), ("BMP", ".bmp", {})]
)
def test_lossless_formats_are_written_again_pixel_for_pixel(tmp_path, fmt, ext, kw):
    img = Image.new("RGB", (30, 20))
    for x in range(30):
        for y in range(20):
            img.putpixel((x, y), (x * 8, y * 12, (x * y) % 256))
    p = tmp_path / f"pic{ext}"
    img.save(p, format=fmt, **kw)
    assert pr.method_for(str(p)) == "pixels"
    out, orientation, method = pr.new_bytes(str(p), 1, "v")
    assert orientation is None and method == "pixels"
    with Image.open(io.BytesIO(out)) as turned:
        want = img.transpose(Image.Transpose.ROTATE_270).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        assert turned.format == fmt and ImageChops.difference(turned.convert("RGB"), want).getbbox() is None


def test_png_text_and_colour_profile_are_kept(tmp_path):
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "beach day")
    p = tmp_path / "t.png"
    Image.new("RGBA", (10, 6), (5, 6, 7, 128)).save(p, pnginfo=info, icc_profile=b"fake-icc-profile")
    out, _o, _m = pr.new_bytes(str(p), 1, None)
    with Image.open(io.BytesIO(out)) as img:
        assert img.size == (6, 10) and img.text.get("Comment") == "beach day"
        assert img.info.get("icc_profile") == b"fake-icc-profile"


@pytest.mark.parametrize(
    "name,maker,key,edit",
    [
        ("lossy.webp", lambda p: Image.new("RGB", (8, 8)).save(p, "WEBP", quality=80), "photo_rotate_lossy", True),
        ("a.heic", lambda p: Image.new("RGB", (8, 8)).save(p, "HEIF"), "photo_rotate_kept", True),
        ("a.cr2", lambda p: Path(p).write_bytes(b"II*\0"), "photo_rotate_kept", True),
        ("a.svg", lambda p: Path(p).write_text("<svg/>"), "photo_rotate_not_picture", False),
    ],
)
def test_formats_that_would_lose_something_are_refused(tmp_path, name, maker, key, edit):
    from backend.services import photo_formats

    photo_formats.heif_decoder()
    p = tmp_path / name
    maker(str(p))
    with pytest.raises(pr.Refused) as e:
        pr.method_for(str(p))
    assert e.value.key == key and e.value.edit_instead is edit


def test_animations_are_refused(tmp_path):
    p = tmp_path / "anim.gif"
    frames = [Image.new("RGB", (8, 8), (i * 90, 0, 0)) for i in range(3)]
    frames[0].save(p, save_all=True, append_images=frames[1:])
    with pytest.raises(pr.Refused) as e:
        pr.new_bytes(str(p), 1, None)
    assert e.value.key == "photo_rotate_animated"


def test_the_file_is_replaced_with_its_permissions_and_a_newer_time(tmp_path):
    p = tmp_path / "a.jpg"
    p.write_bytes(ps.jpeg())
    os.chmod(p, 0o640)
    before = os.stat(p)
    os.utime(p, ns=(before.st_atime_ns, before.st_mtime_ns + 10**12))  # a time in the future
    before = os.stat(p)
    after = pr.replace_file(str(p), ps.jpeg(orientation=6), before)
    assert after.st_mtime_ns > before.st_mtime_ns and (after.st_mode & 0o777) == 0o640
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".tmp")]


@pytest.fixture
def photo(tmp_path, monkeypatch):
    monkeypatch.setattr(pr.config, "DATA_DIR", str(tmp_path / "data"))
    p = tmp_path / "share" / "a.jpg"
    p.parent.mkdir()
    p.write_bytes(ps.jpeg(orientation=1))
    return p


def _turn(p, user="ann"):
    before = os.stat(p)
    original = p.read_bytes()
    data, _o, _m = pr.new_bytes(str(p), 1, None)
    token = pr.stash(str(p), before)
    after = pr.replace_file(str(p), data, before)
    return original, pr.keep_undo(token, str(p), after, user)


def test_undo_puts_the_original_bytes_back(photo):
    original, undo = _turn(photo)
    assert photo.read_bytes() != original
    pr.undo(str(photo), undo["token"], "ann")
    assert photo.read_bytes() == original
    with pytest.raises(pr.Refused) as e:  # once only
        pr.undo(str(photo), undo["token"], "ann")
    assert e.value.status == 404


def test_undo_refuses_someone_else_a_changed_file_and_an_old_token(photo, monkeypatch):
    _original, undo = _turn(photo)
    with pytest.raises(pr.Refused):
        pr.undo(str(photo), undo["token"], "bob")
    with pytest.raises(pr.Refused):
        pr.undo(str(photo) + "x", undo["token"], "ann")
    photo.write_bytes(photo.read_bytes() + b"\0")  # changed since
    with pytest.raises(pr.Refused) as e:
        pr.undo(str(photo), undo["token"], "ann")
    assert e.value.status == 409 and e.value.key == "photo_undo_changed"
    _original, undo2 = _turn(photo)
    real_time = pr.time.time
    monkeypatch.setattr(pr.time, "time", lambda: real_time() + pr.UNDO_SECONDS + 5)
    with pytest.raises(pr.Refused) as e:
        pr.undo(str(photo), undo2["token"], "ann")
    assert e.value.key == "photo_undo_gone"
    assert not [n for n in os.listdir(pr._undo_dir()) if n.endswith(".bin")]  # expired copies are deleted


def _blobs():
    return sorted(n for n in os.listdir(pr._undo_dir()) if n.endswith(".bin"))


def test_an_expired_copy_goes_without_another_turn(photo, monkeypatch):
    """FM-2: the sweep removes copies past their time even when nobody turns or undoes again."""
    _original, undo = _turn(photo)
    assert _blobs() == [f"{undo['token']}.bin"]
    assert pr.sweep(force=True) == 0 and _blobs()  # still within its ten minutes
    later = pr.time.time() + pr.UNDO_SECONDS + 5
    assert pr.sweep(later, force=True) == 1
    assert _blobs() == [] and pr._load() == {}


def test_a_copy_the_index_does_not_name_goes_after_its_time(photo):
    before = os.stat(photo)
    token = pr.stash(str(photo), before)  # a turn stopped half-way: never named in the index
    assert _blobs() == [f"{token}.bin"]
    assert pr.sweep(pr.time.time() + 5, force=True) == 0 and _blobs()
    assert pr.sweep(pr.time.time() + pr.UNDO_SECONDS + 5, force=True) == 1 and _blobs() == []


def test_the_sweep_runs_at_most_every_few_minutes_and_without_a_folder(photo):
    pr._last_sweep[0] = 0.0
    assert pr.sweep(1000.0) == 0  # no undo folder yet: nothing to do
    _original, _undo = _turn(photo)
    assert pr.sweep(1000.0 + pr.SWEEP_EVERY_S / 2) == 0  # too soon: not even looked at
    assert pr.sweep(pr.time.time() + pr.UNDO_SECONDS + 5) == 1


def test_a_large_photo_gets_no_copy_and_the_copy_is_streamed(photo, monkeypatch):
    monkeypatch.setattr(pr, "MAX_UNDO_BYTES", 10)
    assert pr.stash(str(photo), os.stat(photo)) is None
    assert not os.path.isdir(pr._undo_dir())
    monkeypatch.undo()
    assert pr.MAX_UNDO_BYTES == 64 * 1024 * 1024
    copied = []
    real = pr.shutil.copyfile
    monkeypatch.setattr(pr.shutil, "copyfile", lambda a, b: copied.append(a) or real(a, b))
    monkeypatch.setattr(pr.config, "DATA_DIR", str(photo.parent.parent / "data"))
    assert pr.stash(str(photo), os.stat(photo)) and copied == [str(photo)]


def test_a_failed_copy_leaves_nothing(photo, monkeypatch):
    def broken(a, b):
        with open(b, "wb") as f:
            f.write(b"half")
        raise OSError("disk full")

    monkeypatch.setattr(pr.shutil, "copyfile", broken)
    with pytest.raises(OSError):
        pr.stash(str(photo), os.stat(photo))
    assert _blobs() == []
    pr.drop_stash(None)  # nothing to drop


def test_the_undo_folder_stays_out_of_settings_backups():
    from backend.services import backup_engine

    assert not backup_engine._wanted(os.path.join("photo_undo", "abc.bin"), 10)
    assert not backup_engine._wanted(os.path.join("photo_undo", "index.json"), 10)


class TestRoutes:
    def test_turn_and_undo_through_the_api(self, client, auth_headers, pool_tree):
        p = os.path.join(pool_tree, "media", "photos", "turn.jpg")
        with open(p, "wb") as f:
            f.write(ps.jpeg(64, 48, orientation=1))
        original = ps.read(p)
        try:
            r = client.post("/api/fs/image/rotate", json={"path": p, "turns": 1}, headers=auth_headers)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["method"] == "tag" and body["orientation"]["value"] == 6
            assert (body["width"], body["height"]) == (48, 64) and body["undo"]["token"]
            r = client.post(
                "/api/fs/image/rotate/undo", json={"path": p, "token": body["undo"]["token"]}, headers=auth_headers
            )
            assert r.status_code == 200 and ps.read(p) == original
        finally:
            os.remove(p)

    def test_refusals_say_why(self, client, auth_headers, pool_tree):
        p = os.path.join(pool_tree, "media", "photos", "lossy.webp")
        Image.new("RGB", (8, 8)).save(p, "WEBP", quality=70)
        try:
            r = client.post("/api/fs/image/rotate", json={"path": p, "turns": 2}, headers=auth_headers)
            assert r.status_code == 415
            assert r.json()["error"] == "photo_edit_instead"
            assert r.json()["text"]["msg_key"] == "srv.photo_rotate_lossy"
            r = client.post("/api/fs/image/rotate", json={"path": p, "turns": 0}, headers=auth_headers)
            assert r.status_code == 422
        finally:
            os.remove(p)

    def test_turning_needs_write_access(self, client, auth_headers, pool_tree, monkeypatch):
        from fastapi import HTTPException

        from backend.api.files import photos

        p = os.path.join(pool_tree, "media", "photos", "ro.jpg")
        with open(p, "wb") as f:
            f.write(ps.jpeg())

        def check(path, principal, write=False):
            if write:
                raise HTTPException(status_code=403, detail="You may only read this folder.")

        monkeypatch.setattr(photos, "check_user_path_access", check)
        try:
            r = client.post("/api/fs/image/rotate", json={"path": p, "turns": 1}, headers=auth_headers)
            assert r.status_code == 403 and ps.read(p) == ps.jpeg()
        finally:
            os.remove(p)


# What the viewer sends for a turn shown on screen (frontend/src/components/image-viewer/photo-api.js
# rotateRequest; frontend/src/__tests__/image_viewer_parts.test.js checks the same table): the
# screen mirrors first and then turns clockwise, the server turns first and then mirrors.
SCREEN_TO_REQUEST = {
    (0, True): (0, "h"),
    (1, True): (3, "h"),
    (2, True): (2, "h"),
    (3, True): (1, "h"),
    (1, False): (1, None),
    (2, False): (2, None),
    (3, False): (3, None),
}


def _quadrants(w=32, h=16):
    """A picture whose four corners differ, so every turn and mirror looks different."""
    img = Image.new("RGB", (w, h))
    for x in range(w):
        for y in range(h):
            img.putpixel((x, y), ((x < w // 2) * 250, (y < h // 2) * 250, 120))
    return img


def _as_screen(img, turns, mirrored):
    """What the viewer showed: CSS rotate(turns * 90deg) scaleX(-1) mirrors first, then turns."""
    if mirrored:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    for _ in range(turns):
        img = img.transpose(Image.Transpose.ROTATE_270)  # a quarter turn clockwise
    return img


def _corners(img):
    w, h = img.size
    return [img.getpixel((x, y)) for x, y in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3))]


def _close(a, b):
    return all(abs(p - q) <= 40 for pa, pb in zip(a, b, strict=True) for p, q in zip(pa, pb, strict=True))


@pytest.mark.parametrize(("screen", "request_args"), sorted(SCREEN_TO_REQUEST.items()))
def test_the_saved_photo_is_what_the_screen_showed(tmp_path, screen, request_args):
    turns, mirrored = screen
    original = _quadrants()
    expected = _as_screen(original, turns, mirrored)
    png, jpg = tmp_path / "a.png", tmp_path / "a.jpg"
    original.save(png)
    original.save(jpg, quality=95)
    out, _value, _method = pr.new_bytes(str(png), *request_args)  # re-written without loss
    with Image.open(io.BytesIO(out)) as saved:
        assert ImageChops.difference(saved.convert("RGB"), expected).getbbox() is None
    out, _value, _method = pr.new_bytes(str(jpg), *request_args)  # the orientation tag
    shown = _shown(out)
    assert shown.size == expected.size and _close(_corners(shown), _corners(expected))


def test_a_turn_that_fails_to_write_drops_its_copy(photo, monkeypatch):
    from backend.api.files import photos

    def broken(path, data, before):
        raise OSError("read-only")

    monkeypatch.setattr(pr, "replace_file", broken)
    with pytest.raises(OSError):
        photos._rotate(str(photo), 1, None, "ann")
    assert _blobs() == [] and pr._load() == {}


def test_the_scheduler_sweeps_undo_copies_and_hls_leftovers(monkeypatch, caplog):
    from backend.services import hls, scheduler

    calls = []
    monkeypatch.setattr(pr, "sweep", lambda now: calls.append(("undo", now)) or 0)
    monkeypatch.setattr(hls, "clear_leftovers", lambda: calls.append(("hls", None)) or 0)
    scheduler._run_media_sweep(42.0)
    assert calls == [("undo", 42.0), ("hls", None)]

    def broken(now):
        raise OSError("data folder gone")

    monkeypatch.setattr(pr, "sweep", broken)
    with caplog.at_level("WARNING"):
        scheduler._run_media_sweep(43.0)  # logged, not raised
    assert "Media clean-up failed" in caplog.text
