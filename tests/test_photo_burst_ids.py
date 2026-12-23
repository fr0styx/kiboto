"""Bursts a camera marked with its own burst id (later-burst-ids): an iPhone's BurstUUID in Apple's maker
notes and a Pixel's GCamera:BurstID in the XMP are read when Kib reads the photo, kept in the index, and
the Library stacks the photos of one id in one folder whatever their names, the camera's chosen shot
first. Stacking stays off until the person turns it on, and finding bursts reads the index alone."""

import os
import sqlite3
import struct

import pytest
from PIL import Image

from backend import db_schema
from backend.services import photo_burst_ids, photo_bursts, photo_library, photo_settings, rag_standby, sleep_wait
from backend.services.rag_engine_indexing import kept_picture
from tests.test_photos_app import _person
from tests.test_photos_bursts_rules import _index, _row

SAM = _person("sam")
UUID = "6F8E2C3A-1B2D-4C5E-9F10-11223344AABB"
GCAMERA = "http://ns.google.com/photos/1.0/camera/"


def apple_note(uuid: str = UUID, base: int = 0, order: bytes = b"MM") -> bytes:
    """Apple's maker notes as an iPhone writes them: "Apple iOS\\0", version 1, the byte order, one IFD
    (MakerNoteVersion, then BurstUUID as ASCII elsewhere in the note), offsets counted from `base`."""
    end = ">" if order == b"MM" else "<"
    text = uuid.encode("ascii") + b"\x00"
    entries = [(0x0001, 9, 1, 14), (0x000B, 2, len(text), 14 + 2 + 2 * 12 + 4 - base)]
    ifd = struct.pack(end + "H", len(entries))
    for tag, kind, count, value in entries:
        ifd += struct.pack(end + "HHII", tag, kind, count, value)
    return b"Apple iOS\x00" + b"\x00\x01" + order + ifd + b"\x00" * 4 + text


def pixel_xmp(burst: str, primary: bool, element: bool = False) -> bytes:
    if element:
        inner = f"<GCamera:BurstID>{burst}</GCamera:BurstID>"
        inner += "<GCamera:BurstPrimary>1</GCamera:BurstPrimary>" if primary else ""
        desc = f'<rdf:Description xmlns:GCamera="{GCAMERA}">{inner}</rdf:Description>'
    else:
        pick = ' GCamera:BurstPrimary="1"' if primary else ""
        desc = f'<rdf:Description xmlns:GCamera="{GCAMERA}" GCamera:BurstID="{burst}"{pick}/>'
    rdf = f'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">{desc}</rdf:RDF>'
    return f'<x:xmpmeta xmlns:x="adobe:ns:meta/">{rdf}</x:xmpmeta>'.encode()


def shot(path, taken, color, make="", note=b"", xmp=b""):
    """A small JPEG with a capture time, and the maker notes or XMP a phone writes."""
    img = Image.new("RGB", (48, 32), color)
    exif = Image.Exif()
    if make:
        exif[0x010F], exif[0x0110] = make, "Phone"
    exif[0x0132] = taken
    exif.get_ifd(0x8769)[0x9003] = taken
    if note:
        exif.get_ifd(0x8769)[0x927C] = note
    extra = {"xmp": xmp} if xmp else {}
    img.save(path, "JPEG", exif=exif, quality=90, **extra)
    return str(path)


def info_of(path) -> dict:
    with Image.open(path) as img:
        return dict(img.info)


# ---------------------------------------------------------------- reading the id from a photo


def test_an_iphones_burst_uuid_is_read_from_apples_maker_notes():
    assert photo_burst_ids.apple_burst(apple_note()) == UUID
    assert photo_burst_ids.apple_burst(apple_note(UUID.lower(), order=b"II")) == UUID  # either byte order
    assert photo_burst_ids.apple_burst(apple_note(base=14)) == UUID  # offsets from after the head
    assert photo_burst_ids.apple_burst(apple_note("not-a-uuid")) == ""
    assert photo_burst_ids.apple_burst(b"Apple iOS\x00\x00\x01XX\x00\x01") == ""  # no byte order
    assert photo_burst_ids.apple_burst(apple_note()[:30]) == ""  # cut short
    assert photo_burst_ids.apple_burst(b"Nikon\x00" + apple_note()[6:]) == ""
    other_tag = apple_note().replace(b"\x00\x0b\x00\x02", b"\x00\x11\x00\x02")  # a Live Photo's id, not a burst
    assert photo_burst_ids.apple_burst(other_tag) == ""


def test_read_takes_the_id_from_the_photos_exif_or_xmp(tmp_path):
    iphone = shot(tmp_path / "a.jpg", "2024:05:04 10:00:00", (1, 2, 3), make="Apple", note=apple_note())
    assert photo_burst_ids.read(info_of(iphone)) == {"burst_id": f"apple:{UUID}", "burst_pick": 0}
    pixel = shot(tmp_path / "b.jpg", "2024:05:04 10:00:00", (1, 2, 3), xmp=pixel_xmp("B42", True))
    assert photo_burst_ids.read(info_of(pixel)) == {"burst_id": "google:B42", "burst_pick": 1}
    other = shot(tmp_path / "c.jpg", "2024:05:04 10:00:00", (1, 2, 3), xmp=pixel_xmp("B42", False, element=True))
    assert photo_burst_ids.read(info_of(other)) == {"burst_id": "google:B42", "burst_pick": 0}
    picked = photo_burst_ids.read({"xmp": pixel_xmp("B42", True, element=True).decode()})  # XMP kept as text
    assert picked == {"burst_id": "google:B42", "burst_pick": 1}
    # an Apple-looking note from another make, a plain photo, a broken EXIF block, an id that is no id
    not_apple = shot(tmp_path / "d.jpg", "2024:05:04 10:00:00", (1, 2, 3), make="Canon", note=apple_note())
    plain = shot(tmp_path / "e.jpg", "2024:05:04 10:00:00", (1, 2, 3), make="Apple")
    for info in (
        info_of(not_apple),
        info_of(plain),
        {"exif": b"Exif\x00\x00MM\x00*\x00\x00\xff\xff\xff\xff"},
        {"exif": "text"},
        {"xmp": b'GCamera:BurstID="<script>"'},
        {"xmp": 12},
        {},
    ):
        assert photo_burst_ids.read(info) == photo_burst_ids.none()


# ---------------------------------------------------------------- finding bursts by id


def _id_row(fid, name, at, burst, pick=0, folder="/p", make="Pixel"):
    return {**_row(fid, name, at, folder=folder, make=make), "burst_id": burst, "burst_pick": pick}


def test_photos_with_one_burst_id_in_one_folder_are_one_burst_whatever_their_names():
    rows = [
        _id_row(1, "PXL_1.jpg", 100.0, "google:B1"),
        _id_row(2, "PXL_2.jpg", 160.0, "google:B1", pick=1),  # the camera's choice leads
        _id_row(3, "holiday.jpg", 130.0, "google:B1"),
        _id_row(4, "IMG_BURST20231010123456789.jpg", 50.0, f"apple:{UUID}", make="Apple"),  # the id wins
        _id_row(5, "IMG_9.jpg", 49.0, f"apple:{UUID}", make="Apple"),
        _id_row(6, "copy.jpg", 100.0, "google:B1", folder="/q"),  # a copy elsewhere: alone there
        _row(7, "IMG_BURST20231010123456789_COVER.jpg", 49.0, make=""),  # alone by name now
        _id_row(8, "a.jpg", 300.0, "google:LONE"),  # a lone id joins the quick series by time
        _row(9, "b.jpg", 300.0),
        _row(10, "c.jpg", 301.0),
    ]
    found = photo_bursts.find(rows)
    assert sorted(found.values()) == [[2, 1, 3], [5, 4], [8, 9, 10]]
    assert found == photo_bursts.find(reversed(rows))  # the same keys whatever the order
    assert all(photo_bursts.KEY.match(k) for k in found)
    too_many = [_id_row(i, f"{i}.jpg", None, "google:TL") for i in range(photo_bursts.MAX_SHOTS + 1)]
    assert photo_bursts.find(too_many) == {}  # a time-lapse, not a burst
    # rows of a caller that did not ask for the ids are found as before
    assert photo_bursts.by_burst_id([_row(1, "a.jpg", 1.0)]) == ({}, [_row(1, "a.jpg", 1.0)])


def test_a_photo_read_again_from_its_small_picture_keeps_its_burst_id():
    row = {"thumb_webp": b"old", "thumb_edge": 512, "width": 4, "height": 3, "aspect_ratio": 1.3}
    got = kept_picture({"burst_id": "", "burst_pick": 0}, {**row, "burst_id": "google:B1", "burst_pick": 1})
    assert (got["burst_id"], got["burst_pick"]) == ("google:B1", 1)
    assert kept_picture({"burst_id": ""}, row)["burst_id"] == ""  # a row without the columns leaves it


def test_an_index_from_before_gets_the_columns_empty():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE photo_assets (file_id INTEGER PRIMARY KEY, file_name TEXT)")
    conn.execute("INSERT INTO photo_assets VALUES (1, 'a.jpg')")
    added = db_schema.ensure_columns(conn, "rag_index.db")
    assert {"photo_assets.burst_id", "photo_assets.burst_pick"} <= set(added)
    assert conn.execute("SELECT burst_id, burst_pick FROM photo_assets").fetchone() == ("", 0)


# ---------------------------------------------------------------- the Library


@pytest.fixture
def lib(tmp_path, monkeypatch, search_as_system):
    """A Pixel burst of three with unrelated names and minutes apart (its middle shot chosen), an iPhone
    burst of two, and a lone iPhone photo of another burst; everyone may open everything."""
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    root = tmp_path / "photos"
    (root / "Phone").mkdir(parents=True)
    for i, (name, minute) in enumerate((("PXL_a.jpg", "00"), ("dog.jpg", "05"), ("PXL_c.jpg", "09"))):
        xmp = pixel_xmp("PIX1", primary=i == 1)
        shot(root / "Phone" / name, f"2024:05:04 10:{minute}:00", (40 * i, 90, 40), xmp=xmp)
    for i, name in enumerate(("IMG_1.jpg", "IMG_2.jpg")):
        shot(root / "Phone" / name, f"2023:01:02 08:0{i}:00", (9, 40 * i, 9), make="Apple", note=apple_note())
    other = UUID.replace("6F", "7A")
    shot(root / "Phone" / "IMG_3.jpg", "2022:01:02 08:00:00", (9, 9, 90), make="Apple", note=apple_note(other))
    engine = _index(root, tmp_path, monkeypatch)
    monkeypatch.setattr(type(engine), "_build_rbac_clause", staticmethod(lambda p, a="f": ("1=1", [])))
    monkeypatch.setattr(type(engine), "_post_rbac_checker", staticmethod(lambda principal: lambda path: True))
    yield engine, root
    engine.close()


def test_the_library_stacks_a_cameras_burst_ids_once_the_person_turns_it_on(lib, client, auth_headers):
    engine, root = lib
    plain = photo_library.timeline(SAM, 0, 50)
    assert plain["total"] == 6 and not any("burst" in i for d in plain["days"] for i in d["items"])
    photo_settings.save_prefs("sam", {"bursts": True})
    # finding them reads the index alone: the files are gone and it still knows
    for name in os.listdir(root / "Phone"):
        os.remove(root / "Phone" / name)
    photo_library.forget_snapshots()
    stacked = photo_library.timeline(SAM, 0, 50)
    tiles = {os.path.basename(i["path"]): i.get("burst") for d in stacked["days"] for i in d["items"]}
    assert set(tiles) == {"dog.jpg", "IMG_1.jpg", "IMG_3.jpg"} and stacked["total"] == 3
    assert tiles["dog.jpg"]["count"] == 3 and tiles["IMG_1.jpg"]["count"] == 2 and tiles["IMG_3.jpg"] is None
    r = client.get(f"/api/photos/bursts/{tiles['dog.jpg']['key']}", headers=auth_headers)
    assert r.status_code == 200
    assert [os.path.basename(i["path"]) for i in r.json()["items"]] == ["dog.jpg", "PXL_a.jpg", "PXL_c.jpg"]
