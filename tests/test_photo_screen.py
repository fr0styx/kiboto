"""Picture viewer: the preview's picture facts, server copies, edits drawn, HDR facts, deep zoom."""

import io
import os

import pytest
from PIL import Image

from backend.services import photo_meta, photo_screen, photo_tiles, sleep_wait
from tests import photo_samples as ps


def test_sizes_round_up_to_a_few_steps():
    assert photo_screen.bucket(None) == photo_screen.bucket("screen") == 2048
    assert photo_screen.bucket("full") == 0
    assert [photo_screen.bucket(str(n)) for n in (1, 1024, 1025, 2500, 3072, 3073)] == [1024, 1024, 2048, 3072, 3072, 0]
    for bad in ("-5", "0", "big"):
        with pytest.raises(ValueError):
            photo_screen.bucket(bad)


def test_shown_size_raw_size_and_orientation_in_words(tmp_path):
    p = tmp_path / "turned.jpg"
    p.write_bytes(ps.jpeg(64, 48, orientation=6))
    meta = photo_meta.extract_image_metadata(str(p))
    assert (meta["width"], meta["height"], meta["raw_width"], meta["raw_height"]) == (48, 64, 64, 48)
    assert meta["dimensions"] == "48 × 64"
    orientation = meta["orientation"]
    assert orientation["value"] == 6 and orientation["label"] == "Turned a quarter right"
    assert (
        orientation["text"]["params"] == {} and orientation["text"]["msg_key"] == "srv.photo_orient_" + "quarter_right"
    )
    t = tmp_path / "turned.tif"
    Image.new("RGB", (40, 30)).save(t, tiffinfo={274: 8})
    tm = photo_meta.extract_image_metadata(str(t))
    assert (tm["width"], tm["height"], tm["raw_width"], tm["orientation"]["value"]) == (30, 40, 40, 8)


def test_an_animation_says_so(tmp_path):
    p = tmp_path / "a.gif"
    frames = [Image.new("RGB", (8, 8), (i * 80, 0, 0)) for i in range(3)]
    frames[0].save(p, save_all=True, append_images=frames[1:])
    meta = photo_meta.extract_image_metadata(str(p))
    assert meta["animated"] is True and meta["frames"] == 3


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_screen.config, "DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


def test_a_heic_copy_is_upright_cached_apart_from_thumbnails(tmp_path, data_dir):
    from backend.services import photo_formats

    photo_formats.heif_decoder()
    p = tmp_path / "phone.heic"
    ex = Image.Exif()
    ex[0x0112] = 6
    Image.new("RGB", (400, 300), (0, 0, 255)).save(p, format="HEIF", exif=ex.tobytes())
    from backend.services import photo_edits_beside

    assert photo_edits_beside._file_turn(str(p)) == 1
    data, mime = photo_screen.copy(str(p), 1024)
    assert mime == "image/webp" and ps.size_of(data) == (300, 400)
    cached = [f for _r, _d, fs in os.walk(data_dir / "cache" / "photo") for f in fs]
    assert len(cached) == 1 and not os.path.exists(data_dir / "cache" / "thumbs")
    assert photo_screen.copy(str(p), 1024) == (data, mime)  # from the cache


def test_full_size_is_jpeg_and_capped(tmp_path, data_dir, monkeypatch):
    p = tmp_path / "big.tif"
    Image.new("RGB", (900, 600), (9, 9, 9)).save(p)
    monkeypatch.setattr(photo_screen, "FULL_CAP", 500)
    data, mime = photo_screen.copy(str(p), 0)
    assert mime == "image/jpeg" and ps.size_of(data) == (500, 333)
    assert photo_screen.capped(str(p))
    a = tmp_path / "alpha.tif"
    Image.new("RGBA", (30, 20), (1, 2, 3, 100)).save(a)
    assert photo_screen.copy(str(a), 0)[1] == "image/webp"  # transparency kept
    g = tmp_path / "scan16.tif"
    Image.new("I;16", (20, 10), 40000).save(g)
    with Image.open(io.BytesIO(photo_screen.copy(str(g), 0)[0])) as img:
        assert img.convert("L").getpixel((0, 0)) > 120  # scaled to 8 bits, not clipped to white or black


def test_an_encrypted_folders_picture_is_never_kept(tmp_path, data_dir, monkeypatch):
    from backend import fsutil

    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", str(tmp_path / "enc"))
    (tmp_path / "enc").mkdir()
    p = tmp_path / "enc" / "a.tif"
    Image.new("RGB", (20, 20)).save(p)
    assert photo_screen.copy(str(p), 1024)
    assert not os.path.exists(data_dir / "cache" / "photo")


def test_edits_turn_straighten_and_crop():
    img = Image.new("RGB", (200, 100), (10, 20, 30))
    assert photo_screen.apply_edit(img, {"rotate": 90}).size == (100, 200)
    assert photo_screen.apply_edit(img, {"rotate": 270, "crop": {"x": 0.5, "y": 0, "w": 0.5, "h": 0.25}}).size == (
        50,
        50,
    )
    straight = photo_screen.apply_edit(img, {"straighten": 10})
    scale = photo_screen.inscribed_scale(200, 100, 10)
    assert straight.size == (int(200 * scale), int(100 * scale)) and straight.getpixel((0, 0)) == (10, 20, 30)


def test_a_huge_picture_opens_up_to_the_viewers_own_limit(tmp_path, monkeypatch):
    p = tmp_path / "pano.png"
    Image.new("L", (300, 200)).save(p)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)  # stricter than the picture
    with photo_screen.open_large(str(p)) as img:
        assert img.size == (300, 200)
    assert Image.MAX_IMAGE_PIXELS == 1000  # put back
    monkeypatch.setattr(photo_screen, "LARGE_PIXELS", 50_000)
    with pytest.raises(photo_screen.TooLarge), photo_screen.open_large(str(p)):
        pass


def test_hdr_gain_maps_are_reported(tmp_path):
    ultra = tmp_path / "u.jpg"
    ultra.write_bytes(ps.jpeg()[:20] + b'<x:xmpmeta hdrgm:Version="1.0"/>' + ps.jpeg()[20:])
    assert photo_screen.hdr_info(str(ultra)) == {
        "kind": "ultra_hdr",
        "original_keeps_hdr": True,
        "copy_keeps_hdr": False,
    }
    apple = tmp_path / "a.heic"
    apple.write_bytes(b"\0\0\0\x18ftypheic" + b"urn:com:apple:photo:2020:aux:hdrgainmap")
    assert photo_screen.hdr_info(str(apple))["kind"] == "apple_gain_map"
    plain = tmp_path / "p.jpg"
    plain.write_bytes(ps.jpeg())
    assert photo_screen.hdr_info(str(plain)) is None


def test_deep_zoom_tiles(tmp_path, data_dir, monkeypatch):
    monkeypatch.setattr(photo_tiles, "MIN_PIXELS", 10_000)
    monkeypatch.setattr(photo_tiles, "TILE", 64)
    p = tmp_path / "pano.jpg"
    p.write_bytes(ps.jpeg(300, 130, orientation=6))  # shown 130 x 300
    d = photo_tiles.descriptor(str(p), "/tiles/")
    assert d["Image"]["Size"] == {"Width": "130", "Height": "300"} and d["max_level"] == 9 and not d["ready"]
    top = photo_tiles.tile(str(p), 9, 1, 4)
    assert ps.size_of(top) == (64, 44)  # the last row: 300 - 4*64
    assert ps.size_of(photo_tiles.tile(str(p), 0, 0, 0)) == (1, 1)
    assert photo_tiles.tile(str(p), 9, 3, 0) is None and photo_tiles.tile(str(p), 10, 0, 0) is None
    assert photo_tiles.descriptor(str(p), "/tiles/")["ready"]
    folder = photo_tiles.build(str(p))
    os.remove(os.path.join(folder, "9", "0_0.jpg"))  # trimmed by the cache: made again
    assert photo_tiles.tile(str(p), 9, 0, 0)
    small = tmp_path / "small.jpg"
    small.write_bytes(ps.jpeg(50, 50))
    assert photo_tiles.descriptor(str(small), "/tiles/") is None


class TestRoutes:
    def _put(self, pool_tree, name, data):
        p = os.path.realpath(os.path.join(pool_tree, "media", "photos", name))
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_preview_reads_facts_off_the_loop_and_not_while_asleep(self, client, auth_headers, pool_tree, monkeypatch):
        p = self._put(pool_tree, "pv.jpg", ps.jpeg(64, 48, orientation=8))
        try:
            body = client.get("/api/fs/preview", params={"path": p}, headers=auth_headers).json()
            assert body["type"] == "image" and (body["width"], body["height"]) == (48, 64)
            assert body["orientation"]["text"]["msg_key"] == "srv.photo_orient_quarter_left"
            assert body["server_copy"] is False and body["screen_url"].startswith("/api/fs/image?path=")
            monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: True)
            asleep = client.get("/api/fs/preview", params={"path": p}, headers=auth_headers).json()
            assert asleep["metadata_deferred"] is True and "width" not in asleep
        finally:
            os.remove(p)

    def test_image_sends_originals_as_they_are_and_copies_with_etags(self, client, auth_headers, pool_tree):
        jpg = self._put(pool_tree, "orig.jpg", ps.jpeg())
        tif = self._put(pool_tree, "scan.tif", b"")
        Image.new("RGB", (3000, 1000)).save(tif, format="TIFF")
        try:
            r = client.get("/api/fs/image", params={"path": jpg, "size": "1024"}, headers=auth_headers)
            assert r.status_code == 200 and r.content == ps.jpeg()
            r = client.get("/api/fs/image", params={"path": tif, "size": "1500"}, headers=auth_headers)
            assert r.headers["content-type"] == "image/webp" and ps.size_of(r.content) == (2048, 683)
            again = client.get(
                "/api/fs/image",
                params={"path": tif, "size": "1500"},
                headers={**auth_headers, "If-None-Match": r.headers["etag"]},
            )
            assert again.status_code == 304
            assert (
                client.get("/api/fs/image", params={"path": tif, "size": "x"}, headers=auth_headers).status_code == 400
            )
            txt = self._put(pool_tree, "notes.txt", b"hi")
            assert client.get("/api/fs/image", params={"path": txt}, headers=auth_headers).status_code == 415
            os.remove(txt)
            out = client.get("/api/fs/image", params={"path": "/etc/hosts"}, headers=auth_headers)
            assert out.status_code in (403, 404)
        finally:
            os.remove(jpg)
            os.remove(tif)

    def test_tiles_routes(self, client, auth_headers, pool_tree, monkeypatch):
        monkeypatch.setattr(photo_tiles, "MIN_PIXELS", 10_000)
        p = self._put(pool_tree, "tiles.jpg", ps.jpeg(200, 100))
        try:
            d = client.get("/api/fs/image/tiles", params={"path": p}, headers=auth_headers).json()
            assert d["tiles"] is True and d["tile_url"].startswith("/api/fs/image/tiles/{level}/{col}_{row}.jpg?path=")
            t = client.get(f"/api/fs/image/tiles/{d['max_level']}/0_0.jpg", params={"path": p}, headers=auth_headers)
            assert t.status_code == 200 and t.headers["content-type"] == "image/jpeg"
            assert (
                client.get("/api/fs/image/tiles/0/x.png", params={"path": p}, headers=auth_headers).status_code == 404
            )
            assert (
                client.get("/api/fs/image/tiles/30/0_0.jpg", params={"path": p}, headers=auth_headers).status_code
                == 404
            )
            monkeypatch.setattr(photo_tiles, "MIN_PIXELS", 10**9)
            assert client.get("/api/fs/image/tiles", params={"path": p}, headers=auth_headers).json() == {
                "tiles": False
            }
        finally:
            os.remove(p)


def test_every_server_sentence_of_the_viewer_is_in_five_languages():
    import glob
    import re

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = ""
    for p in glob.glob(os.path.join(root, "backend", "services", "photo_*.py")) + [
        os.path.join(root, "backend", "api", "files", "photos.py")
    ]:
        code += ps.read_text(p)
    used = set(re.findall(r'"(photo_(?:orient|rotate|undo|not|no|too|sidecar|folder)_[a-z_]+)"', code))
    used.discard("photo_rotate_refused")  # an error slug, not a sentence
    assert len(used) >= 20
    for lang in ("en", "de", "es", "fr", "zh"):
        text = ps.read_text(os.path.join(root, "frontend", "src", "locales", f"{lang}.js"))
        missing = [k for k in used if f'"srv.{k}"' not in text]
        assert not missing, (lang, missing)


def test_the_copy_cache_trims_the_least_recently_used(data_dir):
    folder = data_dir / "cache" / "photo" / "screen" / "ab"
    folder.mkdir(parents=True)
    for i in range(10):
        p = folder / f"{i}.webp"
        p.write_bytes(b"x" * 1000)
        os.utime(p, (1000 + i, 1000 + i))
    assert photo_screen.prune(limit=100_000) == 0
    freed = photo_screen.prune(limit=5000)
    assert freed == 6000 and sorted(os.listdir(folder)) == ["6.webp", "7.webp", "8.webp", "9.webp"]


def test_a_raw_files_full_size_cap_comes_from_its_sensor(tmp_path, monkeypatch):
    p = tmp_path / "a.nef"
    p.write_bytes(ps.nef(ps.jpeg(400, 300), ps.jpeg(160, 120)))
    assert not photo_screen.capped(str(p))  # 6000 px sensor, cap 12000
    monkeypatch.setattr(photo_screen, "FULL_CAP", 5000)
    assert photo_screen.capped(str(p))
