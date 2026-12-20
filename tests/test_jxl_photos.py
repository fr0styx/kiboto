"""JPEG XL photos (backend/services/jxl_image.py): Debian's libjxl decodes them through ctypes into
Pillow, so Files draws thumbnails and screen copies, the viewer gets a picture every browser shows,
and Photos reads their size and EXIF date. Without libjxl nothing crashes: the file keeps its icon.

The files below were made with libjxl 0.11's own encoder: a 3 x 2 RGB picture (lossless, a bare
codestream), the same picture with alpha stored sideways (orientation 6) in a container with an
Exif box, and a lossy 8 x 8 orange. Tests that decode them need libjxl (the image, Kiboto OS and
CI's Debian 13 job have it; elsewhere they skip). The rest run a stand-in for the library."""

import copy
import ctypes
import io
import os
from unittest.mock import patch

import pytest
from PIL import Image

from backend.services import jxl_image, photo_formats, photo_import, photo_meta, photo_place, photo_thumb, thumbs
from backend.services.photo_timeline import exif_time

TINY = bytes.fromhex("ff0a084010090804010060004b188b15967e050f3895ba951449b840040005a068e27601")
TURNED = bytes.fromhex(
    "0000000c4a584c200d0a870a00000014667479706a786c20000000006a786c20000000136a786c7000000000ff0a08400bac09"
    "0000005845786966000000004d4d002a00000008000201120003000000010006000087690004000000010000002600000000"
    "000190030002000000140000003800000000323032343a30353a30312031303a32303a333000000000356a786c7080000001"
    "081010008c004b18938e83838413542f77582f200500f9af3fbffceb0f80fa91fffaf3f35c50cf5712"
)
LOSSY = bytes.fromhex(
    "ff0a41060013880200c000671328010050a132cab8c1cbb99e2f3f74584cdbb8ced056db169630269e71b09070061b17cd76"
    "73fcc6d57140022a01"
)
RED, GREEN, BLUE, WHITE, BLACK, GREY = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (0, 0, 0), (128,) * 3


@pytest.fixture
def pillow_registry(monkeypatch):
    """Pillow's format tables as copies, put back after the test, and the decoder cache cleared.
    Pillow loads all its plugins first: tables copied before that would drop them for later tests."""
    Image.init()
    for name in ("OPEN", "ID", "EXTENSION", "MIME"):
        monkeypatch.setattr(Image, name, copy.copy(getattr(Image, name)))
    yield
    photo_formats.jxl_decoder.cache_clear()


@pytest.fixture
def libjxl():
    """The real libjxl, registered with Pillow; skips where it is not installed."""
    if jxl_image.library() is None:
        if os.environ.get("KIBOTO_NEEDS_LIBJXL"):
            pytest.fail("libjxl0.11 is needed here and is not installed")
        pytest.skip("no libjxl here")
    assert jxl_image.register()
    return jxl_image.library()


def pixels(img):
    return [img.getpixel((x, y)) for y in range(img.size[1]) for x in range(img.size[0])]


# --- with the real library -----------------------------------------------------------------------


def test_a_tiny_jpeg_xl_decodes_to_its_pixels(libjxl):
    with Image.open(io.BytesIO(TINY)) as img:
        assert (img.format, img.mode, img.size) == ("JXL", "RGB", (3, 2))
        assert pixels(img) == [RED, GREEN, BLUE, WHITE, BLACK, GREY]
        assert img.info["icc_profile"]  # the pixels' profile (sRGB), for the info panel


def test_a_sideways_photo_comes_out_upright_with_its_exif_turn_reset(libjxl):
    with Image.open(io.BytesIO(TURNED)) as img:
        assert (img.mode, img.size) == ("RGBA", (2, 3))  # stored 3 x 2, shown turned a quarter right
        assert pixels(img)[:2] == [(*WHITE, 255), (*RED, 255)]
        exif = img.getexif()
        assert exif[0x0112] == 1  # libjxl turned it: nothing may turn it again
        assert exif.get_ifd(0x8769)[0x9003] == "2024:05:01 10:20:30"
        assert photo_thumb.upright(img)[1] == 1
        assert photo_meta.stored_size(img) == (2, 3, 1)


def test_a_lossy_picture_comes_out_in_srgb(libjxl):
    with Image.open(io.BytesIO(LOSSY)) as img:
        r, g, b = img.getpixel((4, 4))
    assert abs(r - 240) < 8 and abs(g - 120) < 8 and abs(b - 30) < 12


def test_files_makes_a_thumbnail_and_the_viewer_gets_webp(libjxl, client, auth_headers, tmp_path, monkeypatch):
    photo_formats.jxl_decoder.cache_clear()
    assert photo_formats.jxl_decoder() and ".jxl" in photo_formats.decodable()
    assert photo_formats.server_copy("/p/IMG_1.JXL") and thumbs.kind("/p/IMG_1.jxl") == "image"
    root = tmp_path / "user"
    root.mkdir()
    (root / "IMG_1.jxl").write_bytes(TURNED)
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **_kw: False)
    monkeypatch.setenv("KIBOTO_THUMB_CACHE_DIR", str(tmp_path / "thumbs"))
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        path = str(root / "IMG_1.jxl")
        for params in ({"thumb": 1}, {"max_dim": 1024}, {}):  # thumbnail, screen copy, the "original"
            r = client.get("/api/fs/preview/image", params={"path": path, **params}, headers=auth_headers)
            assert r.status_code == 200 and r.headers["content-type"] == "image/webp", params
            with Image.open(io.BytesIO(r.content)) as shown:
                assert shown.size == (2, 3)
        info = client.get("/api/fs/preview", params={"path": path}, headers=auth_headers).json()
    assert info["type"] == "image"
    table = client.get("/api/fs/formats", headers=auth_headers).json()["formats"]["jxl"]
    assert table["thumbnail"] and table["server_copy"] and table["group"] == "convert"


def test_photos_reads_its_size_and_date(libjxl, tmp_path):
    path = tmp_path / "IMG_2.jxl"
    path.write_bytes(TURNED)
    meta = photo_meta.extract_image_metadata(str(path))
    assert (meta["width"], meta["height"], meta["orientation"]["value"]) == (2, 3, 1)
    assert meta["exif"]["date_taken"] == "2024:05:01 10:20:30"
    small = thumbs.open_upright(str(path), 256)
    assert small.size == (2, 3)


# --- without the real library: a stand-in, and what happens when it is missing ----------------------


class FakeJxl:
    """libjxl's decoder calls as jxl_image makes them, for a 2 x 1 RGB picture (or what a test sets)."""

    def __init__(self, events=None, version=11002, **fields):
        self.version = version
        self.fields = {"xsize": 2, "ysize": 1, "num_color_channels": 3, "uses_original_profile": 1, **fields}
        self.events = list(events or [jxl_image.BASIC_INFO, jxl_image.COLOR_ENCODING])
        self.pixel_events = [jxl_image.NEED_IMAGE_OUT_BUFFER, jxl_image.FULL_IMAGE]
        self.answers: dict[str, int] = {}
        self.calls: list[str] = []
        self.out = 0
        self.picture = bytes([1, 2, 3, 4, 5, 6])
        self.buffer_size: int | None = None
        self.subscribed = 0
        self.step = 0

    def _say(self, name):
        self.calls.append(name)
        return self.answers.get(name, jxl_image.SUCCESS)

    def JxlDecoderVersion(self):
        return self.version

    def JxlDecoderCreate(self, _mm):
        self.step = 0  # each decoder reads the file from its start
        return self.answers.get("JxlDecoderCreate", 7)

    def JxlDecoderDestroy(self, dec):
        self.calls.append("destroy")

    def JxlDecoderSubscribeEvents(self, dec, events):
        self.subscribed = events
        return self._say("JxlDecoderSubscribeEvents")

    def JxlDecoderSetUnpremultiplyAlpha(self, dec, on):
        return self._say("JxlDecoderSetUnpremultiplyAlpha")

    def JxlDecoderSetParallelRunner(self, dec, func, pool):
        return self._say("JxlDecoderSetParallelRunner")

    def JxlDecoderSetInput(self, dec, data, size):
        return self._say("JxlDecoderSetInput")

    def JxlDecoderCloseInput(self, dec):
        self.calls.append("close")

    def JxlDecoderProcessInput(self, dec):
        queue = self.events + (self.pixel_events if self.subscribed & jxl_image.FULL_IMAGE else [])
        self.step += 1
        self.calls.append("process")
        return queue[self.step - 1] if self.step <= len(queue) else jxl_image.SUCCESS

    def JxlDecoderGetBasicInfo(self, dec, info):
        for k, v in self.fields.items():
            setattr(info.contents, k, v)
        return self._say("JxlDecoderGetBasicInfo")

    def JxlDecoderSetPreferredColorProfile(self, dec, enc):
        self.calls.append(f"srgb:{enc.contents.color_space}")
        return jxl_image.SUCCESS

    def JxlDecoderGetICCProfileSize(self, dec, *args):
        args[-1]._obj.value = 4
        self.calls.append(f"icc-args:{len(args)}")
        return self._say("JxlDecoderGetICCProfileSize")

    def JxlDecoderGetColorAsICCProfile(self, dec, *args):
        ctypes.memmove(args[-2], b"ICC!", 4)
        return self._say("JxlDecoderGetColorAsICCProfile")

    def JxlDecoderImageOutBufferSize(self, dec, fmt, size):
        size._obj.value = self.buffer_size if self.buffer_size is not None else len(self.picture)
        return self._say("JxlDecoderImageOutBufferSize")

    def JxlDecoderSetImageOutBuffer(self, dec, fmt, addr, size):
        self.out = addr
        status = self._say("JxlDecoderSetImageOutBuffer")
        if status == jxl_image.SUCCESS:
            ctypes.memmove(addr, self.picture, size)
        return status


class FakeThreads:
    def __init__(self):
        self.made, self.ended = [], []

    def JxlThreadParallelRunnerCreate(self, _mm, n):
        self.made.append(n)
        return 99

    def JxlThreadParallelRunnerDestroy(self, pool):
        self.ended.append(pool)


@pytest.fixture
def fake(monkeypatch):
    lib, threads = FakeJxl(), FakeThreads()
    monkeypatch.setattr(jxl_image, "library", lambda: lib)
    monkeypatch.setattr(jxl_image, "runner", lambda: (threads, 1234))
    lib.threads = threads
    return lib


def test_the_header_is_read_without_decoding_the_pixels(fake):
    found = jxl_image.decode(TINY, pixels=False)
    assert (found.size, found.mode, found.icc, found.pixels) == ((2, 1), "RGB", b"ICC!", None)
    assert fake.subscribed == jxl_image.BASIC_INFO | jxl_image.COLOR_ENCODING
    assert "close" in fake.calls and fake.calls[-1] == "destroy" and not fake.threads.made


def test_the_pixels_are_decoded_on_two_threads(fake):
    found = jxl_image.decode(TINY, pixels=True)
    assert bytes(found.pixels or b"") == fake.picture
    assert fake.threads.made == [jxl_image.THREADS] and fake.threads.ended == [99]


def test_a_plugin_image_opens_lazily_and_loads(fake):
    img = jxl_image.JxlImageFile(io.BytesIO(TURNED))
    assert (img.size, img.mode, img.info["icc_profile"]) == ((2, 1), "RGB", b"ICC!")
    assert img.info["exif"].startswith(b"Exif\x00\x00MM") and "process" in fake.calls
    img.load()
    assert pixels(img) == [(1, 2, 3), (4, 5, 6)]


def test_grey_alpha_turned_and_lossy_pictures(fake):
    fake.fields.update(num_color_channels=1, alpha_bits=8, orientation=8, uses_original_profile=0, xsize=1, ysize=2)
    fake.picture = bytes([10, 20, 30, 40])
    img = jxl_image.JxlImageFile(io.BytesIO(TINY))
    assert (img.mode, img.size) == ("LA", (2, 1))  # stored 1 x 2, shown turned
    assert "srgb:1" in fake.calls  # lossy grey: asked for in sRGB's grey
    img.load()
    assert pixels(img) == [(10, 20), (30, 40)]


def test_libjxl_before_0_9_gets_its_extra_argument(fake):
    fake.version = 8002
    jxl_image.decode(TINY, pixels=False)
    assert "icc-args:3" in fake.calls
    fake.version, fake.calls = 11002, []
    jxl_image.decode(TINY, pixels=False)
    assert "icc-args:2" in fake.calls


def test_no_colour_profile_is_no_icc(fake):
    fake.answers["JxlDecoderGetICCProfileSize"] = jxl_image.SUCCESS + 1
    assert jxl_image.decode(TINY, pixels=False).icc is None
    fake.answers = {"JxlDecoderGetColorAsICCProfile": 1}
    assert jxl_image.decode(TINY, pixels=False).icc is None


@pytest.mark.parametrize(
    "answer",
    [
        "JxlDecoderSubscribeEvents",
        "JxlDecoderGetBasicInfo",
        "JxlDecoderImageOutBufferSize",
        "JxlDecoderSetImageOutBuffer",
        "size",
        "error",
    ],
)
def test_what_libjxl_refuses_is_not_a_picture(fake, answer):
    if answer == "size":
        fake.buffer_size = 5
    elif answer == "error":
        fake.events = [jxl_image.BASIC_INFO, 1]  # JXL_DEC_ERROR
    else:
        fake.answers[answer] = 1
    with pytest.raises(SyntaxError):
        jxl_image.decode(TINY, pixels=True)
    assert fake.calls[-1] == "destroy" and fake.threads.ended == [99]


def test_a_broken_file_opens_or_loads_as_an_error_not_a_crash(fake):
    fake.answers["JxlDecoderGetBasicInfo"] = 1
    with pytest.raises(SyntaxError):
        jxl_image.JxlImageFile(io.BytesIO(TINY))
    fake.answers = {}
    img = jxl_image.JxlImageFile(io.BytesIO(TINY))
    fake.answers["JxlDecoderSetImageOutBuffer"] = 1
    with pytest.raises(OSError, match="cannot decode"):
        img.load()
    fake.answers = {}
    img = jxl_image.JxlImageFile(io.BytesIO(TINY))
    fake.fields["xsize"] = 3  # a second read that disagrees with the first
    fake.picture = bytes(9)
    with pytest.raises(OSError, match="differently"):
        img.load()


def test_no_decoder_and_a_huge_file_are_refused(fake, monkeypatch):
    fake.answers["JxlDecoderCreate"] = 0
    with pytest.raises(MemoryError):
        jxl_image.decode(TINY, pixels=False)
    with pytest.raises(SyntaxError):
        jxl_image.JxlImageFile(io.BytesIO(TINY))
    monkeypatch.setattr(jxl_image, "MAX_FILE", 8)
    with pytest.raises(SyntaxError, match="too large"):
        jxl_image.JxlImageFile(io.BytesIO(TINY))


def test_boxes_and_exif():
    assert jxl_image.boxes(TINY) == {}
    meta = jxl_image.boxes(TURNED)
    assert set(meta) == {b"Exif"}
    exif = jxl_image.upright_exif(meta[b"Exif"])
    assert exif is not None
    read = Image.Exif()
    read.load(exif)
    assert read[0x0112] == 1 and b"2024:05:01" in exif
    big = jxl_image.CONTAINER + (1).to_bytes(4, "big") + b"xml " + (20).to_bytes(8, "big") + b"<x/>"
    assert jxl_image.boxes(big) == {b"xml ": b"<x/>"}  # a box with a 64-bit size
    last = jxl_image.CONTAINER + (0).to_bytes(4, "big") + b"xml <y/>"
    assert jxl_image.boxes(last) == {b"xml ": b"<y/>"}  # a last box that runs to the end
    assert jxl_image.boxes(jxl_image.CONTAINER + (99).to_bytes(4, "big") + b"Exif") == {}  # cut short
    assert jxl_image.upright_exif(b"\x00") is None
    assert jxl_image.upright_exif(b"\x00\x00\x00\x00NOTTIFF!") is None
    little = b"\x00" * 4 + b"II*\x00" + (8).to_bytes(4, "little") + (0).to_bytes(2, "little")
    assert jxl_image.upright_exif(little) == b"Exif\x00\x00" + little[4:]
    cut = b"\x00" * 4 + b"MM\x00*" + (8).to_bytes(4, "big") + (3).to_bytes(2, "big") + b"\x01\x12"
    assert jxl_image.upright_exif(cut) == b"Exif\x00\x00" + cut[4:]  # entries past the end are left


def test_xmp_comes_from_its_box(fake):
    xmp = b"<x:xmpmeta/>"
    data = TURNED + (8 + len(xmp)).to_bytes(4, "big") + b"xml " + xmp
    assert jxl_image.JxlImageFile(io.BytesIO(data)).info["xmp"] == xmp


def test_the_signature_is_recognised():
    assert jxl_image._accept(TINY[:16]) and jxl_image._accept(TURNED[:16])
    assert not jxl_image._accept(b"\xff\xd8\xff\xe0")


class Lib:
    """What ctypes.CDLL gives for a library: its functions as attributes."""

    def __init__(self, names, version=11002):
        for name in names:
            func = (lambda *a: version) if name == "JxlDecoderVersion" else (lambda *a: 0)
            setattr(self, name, func)


def test_the_library_is_found_and_typed(monkeypatch):
    names = [*jxl_image._SIGNATURES, "JxlDecoderGetICCProfileSize", "JxlDecoderGetColorAsICCProfile"]
    tried = []

    def cdll(name):
        tried.append(name)
        if name != "libjxl.so.0.10":
            raise OSError(name)
        return Lib(names, version=8000)

    monkeypatch.setattr(ctypes, "CDLL", cdll)
    monkeypatch.setattr(ctypes.util, "find_library", lambda short: None)
    lib = jxl_image.library.__wrapped__()
    assert tried[:3] == ["libjxl.so.0.11", "libjxl.so.0.12", "libjxl.so.0.10"]
    assert len(lib.JxlDecoderGetICCProfileSize.argtypes) == 4  # 0.8: the extra pixel-format argument
    monkeypatch.setattr(ctypes, "CDLL", lambda name: Lib(names[:3]))
    assert jxl_image.library.__wrapped__() is None  # too old: functions missing


def test_no_library_means_no_jpeg_xl(monkeypatch, pillow_registry):
    def missing(name):
        raise OSError(name)

    monkeypatch.setattr(ctypes, "CDLL", missing)
    monkeypatch.setattr(ctypes.util, "find_library", lambda short: "libjxl.so")
    assert jxl_image.library.__wrapped__() is None and jxl_image.runner.__wrapped__() is None
    monkeypatch.setattr(jxl_image, "library", lambda: None)
    assert jxl_image.register() is False
    with pytest.raises(OSError, match="not installed"):
        jxl_image.decode(TINY, pixels=False)


def test_the_thread_runner_is_found(monkeypatch):
    class Threads:
        JxlThreadParallelRunnerCreate = staticmethod(lambda *a: 0)
        JxlThreadParallelRunnerDestroy = staticmethod(lambda *a: None)

    monkeypatch.setattr(jxl_image, "_load", lambda names, short: Threads())
    monkeypatch.setattr(ctypes, "cast", lambda f, t: type("P", (), {"value": 4321})())
    Threads.JxlThreadParallelRunner = staticmethod(lambda *a: 0)
    lib, func = jxl_image.runner.__wrapped__()
    assert func == 4321 and lib.JxlThreadParallelRunnerCreate.restype == ctypes.c_void_p
    del Threads.JxlThreadParallelRunner
    assert jxl_image.runner.__wrapped__() is None


def test_register_tells_pillow_about_jxl(fake, pillow_registry):
    assert jxl_image.register()
    assert Image.registered_extensions()[".jxl"] == "JXL" and Image.MIME["JXL"] == "image/jxl"
    with Image.open(io.BytesIO(TINY)) as img:
        assert img.format == "JXL" and img.size == (2, 1)


def test_without_libjxl_a_jpeg_xl_file_keeps_its_icon(monkeypatch, client, auth_headers, tmp_path):
    monkeypatch.setattr(photo_formats, "jxl_decoder", lambda: False)
    assert ".jxl" not in photo_formats.decodable() and not photo_formats.server_copy("/p/a.jxl")
    assert thumbs.kind("/p/a.jxl") is None
    assert photo_formats.table()["formats"]["jxl"]["thumbnail"] is False
    root = tmp_path / "user"
    root.mkdir()
    (root / "a.jxl").write_bytes(TINY)
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **_kw: False)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        thumb = client.get(
            "/api/fs/preview/image", params={"path": str(root / "a.jxl"), "thumb": 1}, headers=auth_headers
        )
        assert thumb.status_code == 415  # Files shows the picture icon instead
        plain = client.get("/api/fs/preview/image", params={"path": str(root / "a.jxl")}, headers=auth_headers)
        assert plain.status_code == 200 and plain.content == TINY  # the file itself, for Safari


def test_the_exif_date_and_import_need_no_decoder(tmp_path):
    path = tmp_path / "IMG_3.jxl"
    path.write_bytes(TURNED)
    assert exif_time(str(path)) is not None
    taken, _lat, _lon = photo_place.when_where(str(path))
    assert taken is not None
    assert photo_import.is_media("IMG_3.JXL") and ".jxl" in photo_place.EXIF_EXTENSIONS
