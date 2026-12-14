"""HDR photos in Photos (services/photo_hdr.py): a JPEG with a gain map comes as an Ultra HDR picture
only when asked (a screen that shows HDR), made with ultrahdr_app from smaller copies of the photo
and its gain map; the photo itself is never changed, a sleeping drive is never read for it, and
every other photo comes as before. The tool is stubbed: no machine here needs it."""

import io
import os
import pathlib
import struct
from unittest.mock import patch

import pytest
from PIL import Image

from backend.services import photo_hdr, thumbs

XMP = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b'<rdf:Description xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" hdrgm:Version="1.0"/></rdf:RDF></x:xmpmeta>'
)
PROBE = (
    "Ultra HDR Image: Yes \nGainMap Metadata: \n--maxContentBoost 4.9\n--minContentBoost 1\n--gamma 1\n--x; rm -rf /\n"
)


def gain_map_jpeg(size=(64, 48), gm_size=(32, 24), turn=1, xmp=XMP) -> bytes:
    """A JPEG with a gain map as cameras write it: the photo, then the gain map, listed in MPF."""
    base = Image.new("RGB", size, (200, 120, 40))
    buf = io.BytesIO()
    extra = {"xmp": xmp} if xmp else {}
    base.save(buf, "MPO", save_all=True, append_images=[Image.new("L", gm_size, 128)], **extra)
    if turn == 1:
        return buf.getvalue()
    exif = Image.Exif()
    exif[0x0112] = turn
    return with_segment(buf.getvalue(), 0xE1, exif.tobytes())  # MPF counts from its own header: still right


def plain_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (1, 2, 3)).save(buf, "JPEG")
    return buf.getvalue()


def with_segment(data: bytes, marker: int, body: bytes) -> bytes:
    return data[:2] + bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body + data[2:]


@pytest.fixture
def tool(monkeypatch, tmp_path):
    """ultrahdr_app is "here"; its runs are recorded and answered like the real program."""
    monkeypatch.setattr(photo_hdr, "program", lambda: "/opt/kiboto/packaging/bin/ultrahdr_app")
    monkeypatch.setattr(thumbs, "cache_dir", lambda: str(tmp_path / "cache"))
    runs: list[dict] = []

    def run(argv, timeout=600.0, **_kw):
        assert timeout <= photo_hdr.RUN_SECS
        if "-P" in argv:
            runs.append({"probe": argv})
            return PROBE
        args = dict(zip(argv[1::2], argv[2::2], strict=False))
        seen = {
            "base": Image.open(args["-i"]).size,
            "gm": Image.open(args["-g"]).size,
            "cfg": pathlib.Path(args["-f"]).read_text(encoding="ascii"),
        }
        runs.append(seen)
        with open(args["-z"], "wb") as f:
            f.write(b"\xff\xd8made")
        return ""

    return runs, run


def test_a_gain_map_is_told_from_the_first_segments():
    assert photo_hdr.has_gain_map(gain_map_jpeg())
    assert not photo_hdr.has_gain_map(plain_jpeg())
    assert not photo_hdr.has_gain_map(gain_map_jpeg(xmp=None))  # a 3D camera's pair: no gain map
    iso = with_segment(gain_map_jpeg(xmp=None), 0xE2, b"urn:iso:std:iso:ts:21496:-1\x00\x00\x00")
    assert photo_hdr.has_gain_map(iso)  # as iPhones write it since iOS 18
    assert not photo_hdr.has_gain_map(b"not a jpeg")
    assert photo_hdr.gain_map_of(plain_jpeg()) is None
    gm = photo_hdr.gain_map_of(gain_map_jpeg())
    assert gm is not None and Image.open(io.BytesIO(gm)).size == (32, 24)


def test_the_parts_are_made_smaller_and_upright_and_put_together(tool):
    runs, run = tool
    assert photo_hdr.make(gain_map_jpeg(), 32, run=run) == b"\xff\xd8made"
    probe, made = runs
    assert probe["probe"][1:3] == ["-m", "1"]
    assert made["base"] == (32, 24) and made["gm"] == (16, 12)  # the gain map keeps its share of the photo
    assert made["cfg"] == "--maxContentBoost 4.9\n--minContentBoost 1\n--gamma 1\n"  # only the numbers
    runs.clear()
    photo_hdr.make(gain_map_jpeg(turn=6), 32, run=run)  # held sideways: both parts turned the same way
    assert runs[1]["base"] == (24, 32) and runs[1]["gm"] == (12, 16)


def test_nothing_is_made_without_the_tool_a_gain_map_or_a_yes(tool, monkeypatch):
    runs, run = tool
    assert photo_hdr.make(plain_jpeg(), 32, run=run) is None
    assert photo_hdr.make(gain_map_jpeg(xmp=None), 32, run=run) is None
    assert runs == []
    assert photo_hdr.make(gain_map_jpeg(), 32, run=lambda argv, **_kw: "Ultra HDR Image: No \n") is None
    monkeypatch.setattr(photo_hdr, "program", lambda: "")
    assert photo_hdr.make(gain_map_jpeg(), 32, run=run) is None


def test_the_tool_runs_through_the_shared_tools_runner(tool, monkeypatch):
    from backend.services import vm_tools

    runs, run = tool
    monkeypatch.setattr(vm_tools, "run", run)
    assert photo_hdr.make(gain_map_jpeg(), 32) == b"\xff\xd8made" and len(runs) == 2


def test_the_program_is_the_one_in_kibotos_image(monkeypatch):
    from backend import media_tools

    monkeypatch.setattr(media_tools, "ultrahdr_version", lambda: "")
    assert photo_hdr.program() == ""
    monkeypatch.setattr(media_tools, "ultrahdr_version", lambda: "2.0.2")
    monkeypatch.setattr(media_tools, "program", lambda name: f"/bin/{name}")
    assert photo_hdr.program() == "/bin/ultrahdr_app"


def _file(tmp_path, data: bytes, name="IMG_0001.JPG"):
    p = tmp_path / name
    p.write_bytes(data)
    st = os.stat(p)
    return str(p), st.st_size, st.st_mtime_ns


def test_a_picture_is_made_once_and_the_photo_never_changes(tool, tmp_path, monkeypatch):
    made = []

    def fake_make(data, limit, run=None):
        made.append(limit)
        return b"\xff\xd8hdr"

    monkeypatch.setattr(photo_hdr, "make", fake_make)
    data = gain_map_jpeg()
    path, size, mtime = _file(tmp_path, data)
    assert photo_hdr.picture(path, size, mtime, 512) == (b"\xff\xd8hdr", True)
    os.remove(path)  # a picture made is read without the photo
    assert photo_hdr.picture(path, size, mtime, 512, asleep=True) == (b"\xff\xd8hdr", True)
    assert made == [512]
    path, size, mtime = _file(tmp_path, data)
    assert pathlib.Path(path).read_bytes() == data and os.stat(path).st_mtime_ns == mtime


def test_a_photo_without_a_gain_map_is_looked_at_once(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(photo_hdr, "make", lambda *a, **k: pytest.fail("no gain map: nothing to make"))
    path, size, mtime = _file(tmp_path, plain_jpeg())
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)
    os.remove(path)
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)  # noted: not read again


def test_a_sleeping_drive_or_busy_slots_leave_the_photo_unread(tool, tmp_path, monkeypatch):
    path, size, mtime = _file(tmp_path, gain_map_jpeg())
    os.remove(path)  # any read would fail
    assert photo_hdr.picture(path, size, mtime, 512, asleep=True) == (None, False)

    class Busy:
        def acquire(self, timeout=None):
            return False

    monkeypatch.setattr(photo_hdr, "_slots", Busy())
    assert photo_hdr.picture(path, size, mtime, 512) == (None, False)


def test_a_photo_the_tool_cant_read_is_shown_as_before(tool, tmp_path, monkeypatch):
    from backend.services import vm_tools

    def broken(*_a, **_k):
        raise vm_tools.ToolError("bad gain map")

    monkeypatch.setattr(vm_tools, "run", broken)
    path, size, mtime = _file(tmp_path, gain_map_jpeg())
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)
    monkeypatch.setattr(vm_tools, "run", lambda *a, **k: pytest.fail("noted: not tried again"))
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)


def test_other_files_and_places_are_left_alone(tool, tmp_path, monkeypatch):
    from backend.services import remote_guard

    monkeypatch.setattr(photo_hdr, "make", lambda *a, **k: pytest.fail("left alone"))
    path, size, mtime = _file(tmp_path, gain_map_jpeg(), name="a.heic")
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)
    with patch("backend.fsutil.ENCRYPTED_ROOT", str(tmp_path)):
        path, size, mtime = _file(tmp_path, gain_map_jpeg())
        assert photo_hdr.picture(path, size, mtime, 512) == (None, True)
    monkeypatch.setattr(remote_guard, "under_remotes", lambda p: True)
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)
    monkeypatch.setattr(photo_hdr, "program", lambda: "")
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)


def test_a_photo_too_large_is_left_as_it_is(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(photo_hdr, "MAX_BYTES", 100)
    monkeypatch.setattr(photo_hdr, "make", lambda *a, **k: pytest.fail("too large"))
    path, size, mtime = _file(tmp_path, gain_map_jpeg())
    assert photo_hdr.picture(path, size, mtime, 512) == (None, True)


def test_the_index_picture_is_read_as_the_person(tool, monkeypatch):
    from backend.services import photo_index, photo_library

    asked = []
    row = {
        "canonical_path": "/mnt/pool/Photos/IMG_1.JPG",
        "size_bytes": 10,
        "mtime_ns": 20,
        "backing_dev": "sdb",
        "parent_dir": "/mnt/pool/Photos",
    }
    monkeypatch.setattr(photo_index, "_query", lambda sql, params, principal: [row] if principal == "ann" else [])
    monkeypatch.setattr(photo_library.Sleep, "_ask", staticmethod(lambda dev, folder: dev == "sdb"))
    monkeypatch.setattr(photo_hdr, "picture", lambda *a: asked.append(a) or (b"x", True))
    assert photo_hdr.index_picture(7, "ben") == (None, True)  # not theirs to open
    assert photo_hdr.index_picture(7, "ann") == (b"x", True)
    assert asked == [("/mnt/pool/Photos/IMG_1.JPG", 10, 20, photo_hdr.THUMB_EDGE, True)]
    monkeypatch.setattr(photo_hdr, "program", lambda: "")
    assert photo_hdr.index_picture(7, "ann") == (None, True)


def test_the_viewer_route_sends_the_hdr_picture_only_when_asked(client, auth_headers, tmp_path, tool, monkeypatch):
    root = tmp_path / "user"
    root.mkdir()
    (root / "IMG_2.JPG").write_bytes(gain_map_jpeg())
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **_kw: False)
    monkeypatch.setattr(photo_hdr, "make", lambda data, limit, run=None: b"\xff\xd8hdr")
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        q = {"path": str(root / "IMG_2.JPG"), "max_dim": 1024}
        plain = client.get("/api/fs/preview/image", params=q, headers=auth_headers)
        assert plain.headers["content-type"] == "image/webp"
        hdr = client.get("/api/fs/preview/image", params={**q, "hdr": 1}, headers=auth_headers)
        assert hdr.headers["content-type"] == "image/jpeg" and hdr.content == b"\xff\xd8hdr"
        assert hdr.headers["etag"] != plain.headers["etag"]
        again = client.get(
            "/api/fs/preview/image",
            params={**q, "hdr": 1},
            headers={**auth_headers, "If-None-Match": hdr.headers["etag"]},
        )
        assert again.status_code == 304
        monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **_kw: True)
        (root / "IMG_3.JPG").write_bytes(gain_map_jpeg())
        asleep = client.get(
            "/api/fs/preview/image", params={**q, "path": str(root / "IMG_3.JPG"), "hdr": 1}, headers=auth_headers
        )
        # the usual picture, kept a short while: the HDR one is made once the drive is awake
        assert (
            asleep.headers["content-type"] == "image/webp" and asleep.headers["cache-control"] == "private, max-age=300"
        )


def test_the_thumbnail_route_sends_the_hdr_picture_only_when_asked(client, auth_headers, monkeypatch):
    from backend.api import media

    class Rag:
        def get_thumbnail(self, file_id, principal=None):
            return b"RIFFwebp", "image/webp"

    monkeypatch.setattr(media, "get_rag_engine", lambda: Rag())
    answer = {"v": (b"\xff\xd8hdr", True)}
    monkeypatch.setattr(photo_hdr, "index_picture", lambda file_id, principal: answer["v"])
    plain = client.get("/api/media/thumbnail/5", headers=auth_headers)
    assert plain.content == b"RIFFwebp" and plain.headers["cache-control"] == "private, max-age=86400"
    hdr = client.get("/api/media/thumbnail/5", params={"hdr": 1}, headers=auth_headers)
    assert hdr.content == b"\xff\xd8hdr" and hdr.headers["content-type"] == "image/jpeg"
    answer["v"] = (None, False)  # the drive sleeps: the index's picture, asked again later
    later = client.get("/api/media/thumbnail/5", params={"hdr": 1}, headers=auth_headers)
    assert later.content == b"RIFFwebp" and later.headers["cache-control"] == "private, max-age=300"
    answer["v"] = (None, True)
    assert (
        client.get("/api/media/thumbnail/5", params={"hdr": 1}, headers=auth_headers).headers["cache-control"]
        == "private, max-age=86400"
    )
