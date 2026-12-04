"""Picture viewer: what Kib's index knows, photos that go together, the timeline and look-alikes."""

import gzip
import os
import shutil
import struct

import pytest
from PIL import Image

from backend.services import (
    photo_index,
    photo_lookalikes,
    photo_pairs,
    photo_place,
    photo_timeline,
    rag_standby,
    sleep_wait,
)
from backend.services.rag_engine import RagSearchEngine
from tests import photo_samples as ps

SYSTEM = None  # with search_as_system: the index's own rules for Kiboto's background work


def _photo(
    path, taken="2023:06:01 23:30:12", gps=True, size=(64, 48), color=(200, 120, 40), model="Pixel 9", top=False
):
    img = Image.new("RGB", size, color)
    for x in range(size[0] if top else size[0] // 2):  # a dark half: left, or the top for another scene
        for y in range(size[1] // 2 if top else size[1]):
            img.putpixel((x, y), (20, 20, 20))
    exif = Image.Exif()
    exif[0x0110] = model
    if taken:
        exif[0x0132] = taken
        exif.get_ifd(0x8769)[0x9003] = taken
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2], g[3], g[4] = "N", (41.0, 54.0, 7.2), "E", (12.0, 29.0, 0.0)
    img.save(path, "JPEG", exif=exif, quality=95)
    return str(path)


@pytest.fixture
def places(tmp_path):
    p = tmp_path / "places.tsv.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write("Rome\tLazio\tItaly\t41.89193\t12.51133\n")
    photo_place.use_places(str(p))
    yield
    photo_place.use_places(None)


@pytest.fixture
def library(tmp_path, monkeypatch, places, search_as_system):
    root = tmp_path / "photos"
    root.mkdir()
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)  # awake on any machine
    _photo(root / "rome.jpg")
    shutil.copy(root / "rome.jpg", root / "rome copy.jpg")
    _photo(root / "small.jpg", size=(32, 24))  # the same scene, smaller
    _photo(root / "other.jpg", taken="2022:01:02 08:00:00", gps=False, color=(10, 200, 250), size=(48, 48), top=True)
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    yield engine, root
    engine.close()


def test_insights_come_from_the_index_alone(library):
    _engine, root = library
    path = str(root / "rome.jpg")
    found = photo_index.insights(path, SYSTEM)
    assert found["indexed"] and found["taken_at"] == "2023-06-01T23:30:12"
    assert found["place"]["name"] == "Rome" and found["place"]["country"] == "Italy"
    assert round(found["place"]["lat"], 2) == 41.9 and "June 2023" in found["caption"]
    assert (
        found["duplicate_of"] == [str(root / "rome copy.jpg")] or str(root / "rome copy.jpg") in found["duplicate_of"]
    )
    assert found["palette"] and found["dominant"].startswith("#") and isinstance(found["tags"], list)
    os.remove(path)  # no file read: the answer stays the same with the photo gone
    assert photo_index.insights(path, SYSTEM)["taken_at"] == "2023-06-01T23:30:12"


def test_no_index_or_no_access_means_no_insights(library, tmp_path, monkeypatch):
    _engine, root = library
    assert photo_index.insights(str(root / "missing.jpg"), SYSTEM) is None
    empty = RagSearchEngine(db_path=str(tmp_path / "none.db"))
    for name in os.listdir(tmp_path):
        if name.startswith("none.db"):
            os.remove(tmp_path / name)
    monkeypatch.setattr(photo_index, "_engine", lambda: empty)
    assert photo_index.insights(str(root / "rome.jpg"), SYSTEM) is None
    assert not os.path.exists(tmp_path / "none.db")  # asking never makes an index


def test_lookalikes_suggest_the_largest_then_the_file_size(library):
    _engine, root = library
    found = photo_lookalikes.lookalikes(str(root), False, SYSTEM, awake=False)
    assert found["indexed"] == 4 and len(found["groups"]) == 1
    group = found["groups"][0]
    names = sorted(m["name"] for m in group["members"])
    assert names == ["rome copy.jpg", "rome.jpg", "small.jpg"]
    assert os.path.basename(group["keeper"]) in ("rome.jpg", "rome copy.jpg")
    assert group["reason"] == "looks_alike" and group["wasted_bytes"] > 0


def test_a_raw_and_its_jpeg_are_a_pair_not_copies():
    rows = [
        {"path": "/p/IMG_1.CR2", "name": "IMG_1.CR2"},
        {"path": "/p/IMG_1.JPG", "name": "IMG_1.JPG"},
        {"path": "/p/IMG_2.NEF", "name": "IMG_2.NEF"},
    ]
    assert [r["name"] for r in photo_lookalikes.without_pairs(rows)] == ["IMG_1.JPG", "IMG_2.NEF"]


def test_keeper_order_resolution_then_size_then_oldest():
    rows = [
        {"path": "b", "width": 10, "height": 10, "size": 5, "taken_at": 200.0},
        {"path": "a", "width": 10, "height": 10, "size": 5, "taken_at": 100.0},
        {"path": "c", "width": 10, "height": 10, "size": 9, "taken_at": None},
        {"path": "d", "width": 20, "height": 10, "size": 1, "taken_at": None},
    ]
    assert [r["path"] for r in sorted(rows, key=photo_lookalikes.keeper_order)] == ["d", "c", "a", "b"]


def test_unindexed_photos_are_compared_by_their_cached_thumbnails(tmp_path, monkeypatch):
    from backend.services import thumbs

    monkeypatch.setattr(photo_index, "_engine", lambda: RagSearchEngine(db_path=str(tmp_path / "none.db")))
    monkeypatch.setenv("KIBOTO_THUMB_CACHE_DIR", str(tmp_path / "thumbs"))
    folder = tmp_path / "f"
    folder.mkdir()
    a = _photo(folder / "a.jpg", size=(200, 150))
    b = _photo(folder / "b.jpg", size=(100, 75))
    _photo(folder / "c.jpg", color=(0, 0, 255), size=(80, 80), top=True)
    thumbs.get(a)
    thumbs.get(b)
    queued = []
    monkeypatch.setattr("backend.services.thumb_prefetch.queue_folder", lambda f: queued.append(f) or 1)
    found = photo_lookalikes.lookalikes(str(folder), False, SYSTEM, awake=True)
    assert found["pending"] == 1 and queued == [str(folder)]
    assert [g["keeper"] for g in found["groups"]] == [a]


def test_timeline_uses_the_index_while_asleep_and_scans_when_awake(library, monkeypatch):
    _engine, root = library
    _photo(root / "new.jpg", taken="2024:12:24 18:00:00")  # not indexed yet
    asleep = photo_timeline.timeline(str(root), False, SYSTEM, 0, 2, asleep=True)
    assert asleep["state"] == "asleep" and asleep["source"] == "index" and asleep["total"] == 4
    assert asleep["days"][0]["date"] == "2023-06-01" and asleep["days"][0]["count"] == 3
    assert asleep["next_offset"] == 2
    started = photo_timeline.timeline(str(root), False, SYSTEM, 0, 50, asleep=False)
    assert started["state"] == "scanning"
    for t in list(photo_timeline._SCANS.values()):
        t.join(10)
    ready = photo_timeline.timeline(str(root), False, SYSTEM, 0, 50, asleep=False)
    assert ready["state"] == "ready" and ready["source"] == "scan" and ready["total"] == 5
    first = ready["days"][0]
    assert first["date"] == "2024-12-24" and first["items"][0]["source"] == "exif"
    assert {i["source"] for d in ready["days"] for i in d["items"]} == {"index", "exif"}


def test_a_photo_without_a_date_falls_back_to_the_file_time(tmp_path):
    p = _photo(tmp_path / "nodate.jpg", taken=None)
    os.utime(p, (1_700_000_000, 1_700_000_000))
    items = photo_timeline.scan(str(tmp_path), False, {})
    assert items == [[p, photo_timeline.local_as_camera(1_700_000_000), "mtime"]]


# ---------- photos that go together ----------


def _mov(path, content_id=None):
    meta = b""
    if content_id:
        key = b"com.apple.quicktime.content.identifier"
        keys = ps.box(b"keys", b"\0\0\0\0" + struct.pack(">I", 1) + struct.pack(">I", 8 + len(key)) + b"mdta" + key)
        data = ps.box(b"data", b"\0\0\0\1\0\0\0\0" + content_id.encode())
        ilst = ps.box(b"ilst", struct.pack(">I", 8 + len(data)) + struct.pack(">I", 1) + data)
        meta = ps.box(b"meta", ps.box(b"hdlr", b"\0" * 24) + keys + ilst)
    with open(path, "wb") as f:
        f.write(ps.box(b"ftyp", b"qt  \0\0\0\0qt  ") + ps.box(b"mdat", b"\0" * 32) + ps.box(b"moov", meta))
    return str(path)


def _apple_still(path, content_id="", burst="", taken="2024:01:01 10:00:00"):
    note = b"Apple iOS\0\0\x01MM"
    entries, strings = [], b""
    for tag, value in ((0x000B, burst), (0x0011, content_id)):
        if value:
            raw = value.encode() + b"\0"
            entries.append((tag, raw))
    data_at = 2 + 12 * len(entries) + 4
    ifd = struct.pack(">H", len(entries))
    for tag, raw in entries:
        ifd += struct.pack(">HHII", tag, 2, len(raw), data_at + len(strings))
        strings += raw
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif[0x0110] = "iPhone 15"
    exif.get_ifd(0x8769)[0x9003] = taken
    exif.get_ifd(0x8769)[0x927C] = note + ifd + b"\0\0\0\0" + strings
    Image.new("RGB", (16, 16)).save(path, "JPEG", exif=exif)
    return str(path)


def _motion_photo(path, clip):
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description GCamera:MotionPhoto="1"><Container:Directory><rdf:Seq>'
        '<rdf:li><Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary"/></rdf:li>'
        f'<rdf:li><Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="{len(clip)}"/></rdf:li>'
        "</rdf:Seq></Container:Directory></rdf:Description></rdf:RDF></x:xmpmeta>"
    ).encode()
    seg = b"\xff\xe1" + struct.pack(">H", len(xmp) + 31) + b"http://ns.adobe.com/xap/1.0/\0" + xmp
    still = ps.jpeg(32, 24)
    with open(path, "wb") as f:
        f.write(still[:2] + seg + still[2:] + clip)
    return str(path)


CLIP = ps.box(b"ftyp", b"mp42\0\0\0\0mp42isom") + ps.box(b"mdat", b"\x07" * 100)


def test_pairs_raw_jpeg_live_motion_and_bursts(tmp_path):
    f = tmp_path
    (f / "IMG_1.JPG").write_bytes(ps.jpeg())
    (f / "IMG_1.CR2").write_bytes(b"II*\0")
    (f / "IMG_2.HEIC").write_bytes(b"heic")
    _mov(f / "IMG_2.MOV")
    _apple_still(f / "IMG_3.JPG", content_id="ABC-123")
    _mov(f / "clip_for_3.MOV", content_id="ABC-123")
    _motion_photo(f / "PXL_1.MP.jpg", CLIP)
    for i in range(3):
        _apple_still(f / f"B_{i}.JPG", taken="2024:02:02 12:00:00")
    _apple_still(f / "U_1.JPG", burst="BURST-1", taken="2024:03:03 09:00:00")
    _apple_still(f / "U_2.JPG", burst="BURST-1", taken="2024:03:03 09:00:01")
    (f / "lonely.jpg").write_bytes(ps.jpeg())
    groups = {g["kind"] + ":" + os.path.basename(g["primary"]): g for g in photo_pairs.pairs(str(f))["groups"]}
    assert groups["raw_jpeg:IMG_1.JPG"]["members"] == [str(f / "IMG_1.JPG"), str(f / "IMG_1.CR2")]
    assert groups["live:IMG_2.HEIC"]["video"] == str(f / "IMG_2.MOV")
    assert groups["live:IMG_3.JPG"]["video"] == str(f / "clip_for_3.MOV")
    assert groups["motion:PXL_1.MP.jpg"]["video"] == "embedded"
    assert [os.path.basename(m) for m in groups["burst:B_0.JPG"]["members"]] == ["B_0.JPG", "B_1.JPG", "B_2.JPG"]
    assert len(groups["burst:U_1.JPG"]["members"]) == 2
    assert not any("lonely" in k for k in groups)


def test_motion_source_finds_the_clip(tmp_path):
    p = _motion_photo(tmp_path / "m.jpg", CLIP)
    clip, start, length = photo_pairs.motion_source(p)
    with open(clip, "rb") as fh:
        fh.seek(start)
        assert fh.read(length) == CLIP
    samsung = tmp_path / "s.jpg"
    samsung.write_bytes(ps.jpeg() + b"MotionPhoto_Data" + CLIP + b"\0" * 8 + b"SEFT")
    clip, start, length = photo_pairs.motion_source(str(samsung))
    with open(clip, "rb") as fh:
        assert fh.read()[start : start + len(CLIP)] == CLIP
    plain = tmp_path / "p.jpg"
    plain.write_bytes(ps.jpeg())
    assert photo_pairs.motion_source(str(plain)) is None


class TestRoutes:
    def test_insights_pairs_motion_timeline_and_lookalikes(self, client, auth_headers, pool_tree, monkeypatch):
        folder = os.path.realpath(os.path.join(pool_tree, "media", "photos", "lib"))
        os.makedirs(folder, exist_ok=True)
        try:
            m = _motion_photo(os.path.join(folder, "PXL.MP.jpg"), CLIP)
            r = client.get("/api/fs/photo/insights", params={"path": m}, headers=auth_headers)
            assert r.status_code == 200 and r.json() == {"indexed": False, "path": m}
            pairs = client.get("/api/fs/photo/pairs", params={"folder": folder}, headers=auth_headers).json()
            assert pairs["groups"][0]["kind"] == "motion" and pairs["asleep"] is False
            clip = client.get("/api/fs/photo/motion", params={"path": m}, headers=auth_headers)
            assert clip.status_code == 200 and clip.content == CLIP and clip.headers["content-type"] == "video/mp4"
            part = client.get(
                "/api/fs/photo/motion", params={"path": m}, headers={**auth_headers, "Range": "bytes=4-7"}
            )
            assert part.status_code == 206 and part.content == b"ftyp"
            tl = client.get("/api/fs/photo/timeline", params={"folder": folder}, headers=auth_headers).json()
            assert tl["state"] in ("scanning", "ready") and "days" in tl
            la = client.get("/api/fs/photo/lookalikes", params={"folder": folder}, headers=auth_headers).json()
            assert la["groups"] == [] and la["folder"] == folder
            monkeypatch.setattr(sleep_wait, "path_asleep", lambda p: True)
            assert client.get("/api/fs/photo/pairs", params={"folder": folder}, headers=auth_headers).json()["asleep"]
            assert client.get("/api/fs/photo/pairs", params={"folder": m}, headers=auth_headers).status_code == 400
            assert client.get("/api/fs/photo/motion", params={"path": m + "x"}, headers=auth_headers).status_code == 404
        finally:
            for t in list(photo_timeline._SCANS.values()):
                t.join(10)
            shutil.rmtree(folder, ignore_errors=True)


def test_a_recursive_timeline_walks_subfolders_but_not_hidden_ones(tmp_path):
    (tmp_path / "trip" / "day2").mkdir(parents=True)
    (tmp_path / ".thumbs").mkdir()
    a = _photo(tmp_path / "trip" / "a.jpg", taken="2024:05:01 10:00:00")
    b = _photo(tmp_path / "trip" / "day2" / "b.jpg", taken="2024:05:02 10:00:00")
    _photo(tmp_path / ".thumbs" / "c.jpg")
    (tmp_path / "trip" / "notes.txt").write_text("x")
    items = photo_timeline.scan(str(tmp_path), True, {a: photo_timeline.camera_time("2024:05:01 09:00:00")})
    assert sorted((os.path.basename(i[0]), i[2]) for i in items) == [("a.jpg", "index"), ("b.jpg", "exif")]
    assert photo_timeline.camera_time("not a date") is None
    assert b in [i[0] for i in items]


def test_kib_favourites_follow_without_a_person_or_a_change(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from backend.services import kib_favorites

    monkeypatch.setattr(kib_favorites.config, "DATA_DIR", str(tmp_path))
    ann = SimpleNamespace(username="Ann")
    assert kib_favorites.set_to(SimpleNamespace(username=""), "/p/a.jpg", True) is False
    assert kib_favorites.set_to(ann, "/p/a.jpg", True) is True
    assert kib_favorites.set_to(ann, "/p/a.jpg", True) is False and kib_favorites.load(ann) == ["/p/a.jpg"]
    assert kib_favorites.set_to(ann, "/p/a.jpg", False) is True and kib_favorites.load(ann) == []
