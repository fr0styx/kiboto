"""HDR copies of an iPhone's HEIC photos (services/photo_hdr.py): the gain map an iPhone keeps beside
the photo in the HEIC file is read with pillow-heif, turned into Ultra HDR's form from the headroom in
the photo's Apple maker note, and joined with the photo by the same tool as a JPEG's gain map. Only
on request (a screen that shows HDR); the photo itself is never changed. The tool and the parts of
pillow-heif that need a real iPhone file are stubbed."""

import io
import os
import struct
import sys
import types

import pytest
from PIL import Image

from backend.services import photo_hdr, thumbs
from tests.test_photo_hdr import tool  # noqa: F401 (fixture)

HEIC_HEAD = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic"


def apple_note(m33=1.2, m48=0.005, order=b"MM", kind=10, tags=(0x21, 0x30)) -> bytes:
    """An Apple maker note with HDRHeadroom (0x21) and HDRGain (0x30) as fractions at offsets."""
    end = ">" if order == b"MM" else "<"
    head = b"Apple iOS\x00\x00\x01" + order
    start = 14 + 2 + 12 * len(tags) + 4
    body, vals = struct.pack(end + "H", len(tags)), b""
    for tag, value in zip(tags, (m33, m48), strict=False):
        if kind == 11:
            body += struct.pack(end + "HHIf", tag, kind, 1, value)
            continue
        body += struct.pack(end + "HHII", tag, kind, 1, start + len(vals))
        vals += struct.pack(end + ("ii" if kind == 10 else "II"), round(value * 10000), 10000)
    return head + body + b"\x00\x00\x00\x00" + vals


def exif_with(note: bytes) -> bytes:
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif.get_ifd(0x8769)[0x927C] = note
    return b"Exif\x00\x00" + exif.tobytes()


class FakeHeif:
    """What pillow_heif.open_heif gives for an iPhone photo: the photo (upright), its EXIF and the
    gain map as an extra picture."""

    def __init__(self, size=(80, 60), gm_size=(40, 30), aux=True, exif=None):
        self.base = Image.new("RGB", size, (200, 120, 40))
        self.gm = Image.new("L", gm_size, 200)
        self.info = {
            "aux": {photo_hdr.APPLE_GAIN_MAP: [7]} if aux else {"urn:mpeg:hevc:2015:auxid:1": [3]},
            "exif": exif_with(apple_note()) if exif is None else exif,
        }
        self.asked: list[int] = []

    def to_pillow(self):
        return self.base

    def get_aux_image(self, aux_id):
        self.asked.append(aux_id)
        gm = self.gm
        return types.SimpleNamespace(to_pillow=lambda: gm)


@pytest.fixture
def heif(monkeypatch):
    """pillow_heif.open_heif answers with the FakeHeif in box["v"]."""
    import pillow_heif

    box = {"v": FakeHeif()}
    monkeypatch.setattr(pillow_heif, "open_heif", lambda fp, **_kw: box["v"])
    return box


def test_the_headroom_is_read_from_the_apple_maker_note():
    assert photo_hdr.apple_headroom(exif_with(apple_note(1.2, 0.005))) == pytest.approx(2 ** (3.0 - 0.35))
    assert photo_hdr.apple_headroom(exif_with(apple_note(1.2, 0.2))) == pytest.approx(2 ** (2.303 - 0.0606))
    assert photo_hdr.apple_headroom(exif_with(apple_note(0.5, 0.005))) == pytest.approx(2 ** (1.8 - 0.1))
    assert photo_hdr.apple_headroom(exif_with(apple_note(0.5, 0.2))) == pytest.approx(2 ** (1.601 - 0.0202))
    assert photo_hdr.apple_headroom(exif_with(apple_note(0.5, 30))) == 1.0  # never darker than the photo
    little = exif_with(apple_note(1.2, 0.005, order=b"II", kind=5))
    assert photo_hdr.apple_headroom(little) == pytest.approx(2**2.65)
    floats = exif_with(apple_note(1.2, 0.005, kind=11))
    assert photo_hdr.apple_headroom(floats) == pytest.approx(2**2.65, rel=1e-4)


def test_a_note_without_both_numbers_or_no_note_gives_no_headroom():
    assert photo_hdr.apple_headroom(None) == 0.0
    assert photo_hdr.apple_headroom(b"not exif at all") == 0.0
    assert photo_hdr.apple_headroom(exif_with(b"Nikon\x00" + b"\x00" * 40)) == 0.0
    assert photo_hdr.apple_headroom(exif_with(apple_note(tags=(0x21, 0x99)))) == 0.0
    assert photo_hdr.apple_headroom(b"Exif\x00\x00" + Image.Exif().tobytes()) == 0.0  # no maker note
    broken = bytearray(apple_note())
    broken[16 + 8 : 16 + 12] = struct.pack(">I", 10_000)  # its fraction points past the note's end
    assert photo_hdr._apple_tags(bytes(broken)) == {0x30: pytest.approx(0.005)}
    cut = apple_note()[:30]  # the list says two tags, the note ends inside the second
    assert photo_hdr._apple_tags(cut) == {}
    zero = bytearray(apple_note())
    zero[-4:] = b"\x00\x00\x00\x00"  # a fraction over 0
    assert 0x30 not in photo_hdr._apple_tags(bytes(zero))


def test_apples_gain_map_values_become_ultra_hdr_ones():
    lut = photo_hdr.apple_lut(4.0)
    assert len(lut) == 256 and lut[0] == 0 and lut[255] == 255
    assert lut == sorted(lut)  # brighter stays brighter
    # half of Apple's (sRGB-encoded) scale is a linear 0.216 of the extra: log2(1 + 3 * 0.216) / log2(4)
    assert lut[128] == 92
    cfg = photo_hdr.apple_config(4.0)
    assert cfg.splitlines() == [
        "--maxContentBoost 4.0000",
        "--minContentBoost 1",
        "--gamma 1",
        "--offsetSdr 0",
        "--offsetHdr 0",
        "--hdrCapacityMin 1",
        "--hdrCapacityMax 4.0000",
    ]


def test_the_parts_of_an_iphone_heic_are_made_smaller_alike(heif):
    base, gm, cfg = photo_hdr.heif_parts(HEIC_HEAD, 40)
    assert Image.open(io.BytesIO(base)).size == (40, 30)
    small = Image.open(io.BytesIO(gm))
    assert small.size == (20, 15) and small.mode == "L"  # the gain map keeps its share of the photo
    assert small.getpixel((5, 5)) == pytest.approx(photo_hdr.apple_lut(2**2.65)[200], abs=3)
    assert cfg.startswith("--maxContentBoost 6.2") and heif["v"].asked == [7]


def test_other_heic_files_give_no_parts(heif):
    heif["v"] = FakeHeif(aux=False)  # a depth map, no gain map
    assert photo_hdr.heif_parts(HEIC_HEAD, 40) is None
    heif["v"] = FakeHeif(exif=b"")  # a gain map but no headroom to show it with
    assert photo_hdr.heif_parts(HEIC_HEAD, 40) is None
    heif["v"] = FakeHeif(exif=exif_with(apple_note(0.5, 30)))  # no brighter than the photo
    assert photo_hdr.heif_parts(HEIC_HEAD, 40) is None
    heif["v"] = FakeHeif(gm_size=(30, 40))  # a gain map that stands the other way: left alone
    assert photo_hdr.heif_parts(HEIC_HEAD, 40) is None
    heif["v"] = FakeHeif(gm_size=(30, 30))  # square: nothing to tell, it is used
    assert photo_hdr.heif_parts(HEIC_HEAD, 40) is not None


def test_a_real_heic_without_a_gain_map_gives_no_parts():
    import pillow_heif

    pillow_heif.register_heif_opener()
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 20, 30)).save(buf, "HEIF", exif=exif_with(apple_note()))
    data = buf.getvalue()
    assert photo_hdr.is_heif(data) and not photo_hdr.is_heif(b"\xff\xd8\xff\xe0")
    assert photo_hdr.heif_parts(data, 32) is None


def test_an_iphone_heic_is_made_with_the_tool_and_no_probe(tool, heif):
    runs, run = tool
    assert photo_hdr.make(HEIC_HEAD, 40, run=run) == b"\xff\xd8made"
    (made,) = runs  # no probe: the numbers come from the maker note
    assert made["base"] == (40, 30) and made["gm"] == (20, 15)
    assert made["cfg"] == photo_hdr.apple_config(2**2.65)
    runs.clear()
    heif["v"] = FakeHeif(aux=False)
    assert photo_hdr.make(HEIC_HEAD, 40, run=run) is None and runs == []


def test_a_heic_without_the_tool_is_not_opened(tool, heif, monkeypatch):
    _runs, run = tool
    monkeypatch.setattr(photo_hdr, "program", lambda: "")
    monkeypatch.setattr(photo_hdr, "heif_parts", lambda *a: pytest.fail("no tool: not opened"))
    assert photo_hdr.make(HEIC_HEAD, 40, run=run) is None


def test_a_heic_picture_is_made_once_and_only_when_its_head_names_a_gain_map(tool, heif, tmp_path, monkeypatch):
    _runs, run = tool
    from backend.services import vm_tools

    monkeypatch.setattr(vm_tools, "run", run)
    photo = tmp_path / "IMG_0001.HEIC"
    data = HEIC_HEAD + b"meta" + photo_hdr.APPLE_GAIN_MAP.encode() + b"\x00" * 64
    photo.write_bytes(data)
    st = os.stat(photo)
    assert photo_hdr.picture(str(photo), st.st_size, st.st_mtime_ns, 512) == (b"\xff\xd8made", True)
    assert photo.read_bytes() == data and os.stat(photo).st_mtime_ns == st.st_mtime_ns  # only read
    plain = tmp_path / "IMG_0002.HEIC"
    plain.write_bytes(HEIC_HEAD + b"\x00" * 64)
    monkeypatch.setattr(photo_hdr, "heif_parts", lambda *a: pytest.fail("no gain map named: not decoded"))
    st = os.stat(plain)
    assert photo_hdr.picture(str(plain), st.st_size, st.st_mtime_ns, 512) == (None, True)
    assert os.path.exists(photo_hdr._paths(str(plain), st.st_size, st.st_mtime_ns, 512)[1])  # noted once


def test_a_heic_pillow_heif_cant_read_is_shown_as_before(tool, tmp_path, monkeypatch):
    import pillow_heif

    def broken(fp, **_kw):
        raise ValueError("Invalid input: no 'ftyp' box")

    monkeypatch.setattr(pillow_heif, "open_heif", broken)
    photo = tmp_path / "IMG_0003.heic"
    photo.write_bytes(HEIC_HEAD + photo_hdr.APPLE_GAIN_MAP.encode())
    st = os.stat(photo)
    assert photo_hdr.picture(str(photo), st.st_size, st.st_mtime_ns, 512) == (None, True)
    assert "pillow_heif" in sys.modules and thumbs.cache_dir()


def test_a_jpeg_named_heic_or_a_heic_named_jpeg_is_left_alone(tool, tmp_path, monkeypatch):
    from tests.test_photo_hdr import gain_map_jpeg

    monkeypatch.setattr(photo_hdr, "make", lambda *a, **k: pytest.fail("not the kind its name says"))
    odd = tmp_path / "a.heic"
    odd.write_bytes(gain_map_jpeg())
    st = os.stat(odd)
    assert photo_hdr.picture(str(odd), st.st_size, st.st_mtime_ns, 512) == (None, True)
    odd = tmp_path / "b.jpg"
    odd.write_bytes(HEIC_HEAD + photo_hdr.APPLE_GAIN_MAP.encode())
    st = os.stat(odd)
    assert photo_hdr.picture(str(odd), st.st_size, st.st_mtime_ns, 512) == (None, True)
