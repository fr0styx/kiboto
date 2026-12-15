"""RAW + JPEG pairs as one photo, and turning a RAW file through its XMP sidecar (never the file)."""

import gzip
import os
import shutil

import pytest
from PIL import Image

from backend.services import (
    photo_faces,
    photo_index,
    photo_library,
    photo_lookalikes,
    photo_place,
    photo_raw_pairs,
    photo_rotate,
    photo_settings,
    photo_sidecar_turn,
    photo_xmp,
    rag_standby,
    sleep_wait,
    thumbs,
)
from backend.services.rag_engine import RagSearchEngine
from tests import photo_samples as ps

SYSTEM = None  # with search_as_system: Kiboto's own view of the index

# A sidecar as Lightroom and darktable leave it: a packet wrapper, foreign namespaces, both quote
# kinds, an entity, an element with children and odd spacing. A turn may change only the turn.
FOREIGN = (
    b'<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 7.0">\n'
    b' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
    b'  <rdf:Description rdf:about=""\n'
    b'    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"\n'
    b'    xmlns:darktable="http://darktable.sf.net/"\n'
    b"    xmlns:foo='urn:example:foo'\n"
    b'   crs:Exposure2012="+0.35"\n'
    b'   darktable:history_end="4"\n'
    b"   foo:Bar='x &amp; y'>\n"
    b'   <darktable:history><rdf:Seq><rdf:li darktable:operation="exposure"/></rdf:Seq></darktable:history>\n'
    b"  </rdf:Description>\n"
    b" </rdf:RDF>\n"
    b"</x:xmpmeta>\n"
    b'<?xpacket end="w"?>'
)


def _photo(path, color=(200, 120, 40), size=(64, 48), taken="2023:06:01 23:30:12"):
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[0x0132] = taken
    exif.get_ifd(0x8769)[0x9003] = taken
    img.save(path, "JPEG", exif=exif, quality=95)
    return str(path)


def _nef(path, orientation=1):
    big = ps.jpeg(96, 64, color=(30, 160, 60))
    with open(path, "wb") as f:
        f.write(ps.nef(big, None, orientation=orientation))
    return str(path)


# ---------- the name rules ----------


def test_a_pair_is_the_same_name_in_the_same_folder_and_the_jpeg_leads():
    paths = ["/p/a/IMG_1.JPG", "/p/a/img_1.nef", "/p/a/IMG_1.HEIC", "/p/a/solo.cr2", "/p/b/IMG_1.nef", "/p/a/x.png"]
    assert photo_raw_pairs.leads(paths)[("/p/a", "img_1")] == "/p/a/IMG_1.JPG"  # JPEG before HEIC
    assert photo_raw_pairs.paired_raws(paths) == {"/p/a/img_1.nef": "/p/a/IMG_1.JPG"}
    assert photo_raw_pairs.raws_of(paths) == {"/p/a/IMG_1.JPG": ["/p/a/img_1.nef"]}
    kept = photo_raw_pairs.without_paired_raws(paths)
    assert "/p/a/img_1.nef" not in kept and "/p/a/solo.cr2" in kept and "/p/b/IMG_1.nef" in kept
    assert photo_raw_pairs.kind("/p/a/IMG_1.HEIC") == "HEIC" and photo_raw_pairs.kind("/p/a/b.jpeg") == "JPEG"
    assert not photo_raw_pairs.is_lead("/p/a/x.png")


# ---------- the library shows a pair once ----------


@pytest.fixture
def places(tmp_path):
    p = tmp_path / "places.tsv.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write("Rome\tLazio\tItaly\t41.89193\t12.51133\n")
    photo_place.use_places(str(p))
    yield
    photo_place.use_places(None)


@pytest.fixture
def lib(tmp_path, monkeypatch, places, search_as_system):
    root = tmp_path / "photos"
    root.mkdir()
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    monkeypatch.setattr(photo_settings, "extra_image_exts", lambda **_kw: frozenset({".nef"}))
    _photo(root / "shot.JPG")
    _nef(root / "shot.NEF")
    _nef(root / "solo.nef")  # a RAW file with no JPEG beside it: a photo on its own
    _photo(root / "beach.jpg", color=(10, 90, 250), taken="2021:06:01 10:00:00")
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    yield engine, root
    engine.close()


def _items(answer):
    return [i for d in answer["days"] for i in d["items"]]


def _id(engine, path):
    conn = engine._get_conn(readonly=True)
    try:
        return int(conn.execute("SELECT file_id FROM indexed_files WHERE canonical_path = ?", (path,)).fetchone()[0])
    finally:
        conn.close()


def test_the_library_shows_a_pair_once_with_its_raw_named(lib):
    engine, root = lib
    shot, raw, solo = str(root / "shot.JPG"), str(root / "shot.NEF"), str(root / "solo.nef")
    assert _id(engine, raw)  # both files are in the index
    tl = photo_library.timeline(SYSTEM, 0, 50)
    paths = [i["path"] for i in _items(tl)]
    assert tl["total"] == 3 and raw not in paths and shot in paths and solo in paths
    lead = next(i for i in _items(tl) if i["path"] == shot)
    assert lead["raw"]["path"] == raw and lead["raw"]["name"] == "shot.NEF"
    assert lead["raw"]["size"] == os.path.getsize(raw) and lead["raw"]["file_id"] == _id(engine, raw)
    assert "raw" not in next(i for i in _items(tl) if i["path"] == solo)
    assert photo_library.overview(SYSTEM)["photos"] == 3
    found = [i["path"] for i in _items(photo_library.search(SYSTEM, "shot"))]
    assert shot in found and raw not in found
    # a person's photos found in the RAW file are its JPEG's
    assert [i["path"] for i in _items(photo_library.of_ids(SYSTEM, {_id(engine, raw)}))] == [shot]
    assert list(photo_library.of_paths(SYSTEM, [shot, raw])) == [shot]
    assert list(photo_library.of_paths(SYSTEM, [raw])) == [raw]  # an album with only the RAW shows it


def test_pair_of_comes_from_the_index_names_alone(lib, monkeypatch):
    _engine, root = lib
    shot, raw = str(root / "shot.JPG"), str(root / "shot.NEF")
    os.remove(raw)  # no folder is read: the index's names say what the pair is
    monkeypatch.setattr(os, "scandir", lambda *a, **k: pytest.fail("a folder was read"))
    assert photo_library.pair_of(SYSTEM, shot) == {"lead": shot, "raws": [raw]}
    assert photo_library.pair_of(SYSTEM, raw) == {"lead": shot, "raws": [raw]}
    assert photo_library.pair_of(SYSTEM, str(root / "solo.nef")) is None
    assert photo_library.pair_of(SYSTEM, str(root / "beach.jpg")) is None


def test_a_favourite_raw_shows_as_its_pair(lib, monkeypatch):
    from backend.services import kib_favorites

    _engine, root = lib
    monkeypatch.setattr(kib_favorites, "load", lambda _p: [str(root / "shot.NEF")])
    assert [r[1] for r in photo_library._favourite_rows(SYSTEM)] == [str(root / "shot.JPG")]


def test_people_count_a_pair_once(lib, monkeypatch):
    engine, root = lib
    ids = {_id(engine, str(root / "shot.JPG")), _id(engine, str(root / "shot.NEF"))}
    paths = {str(root / "shot.JPG"): min(ids), str(root / "shot.NEF"): max(ids)}
    shots = photo_faces._shots(SYSTEM, paths)
    assert shots == {_id(engine, str(root / "shot.NEF")): _id(engine, str(root / "shot.JPG"))}
    assert len({shots.get(f, f) for f in ids}) == 1


def test_lookalikes_and_duplicates_never_offer_half_a_pair():
    rows = [
        {"path": "/p/a.jpg", "name": "a.jpg"},
        {"path": "/p/a.nef", "name": "a.nef"},
        {"path": "/p/a.png", "name": "a.png"},
    ]
    kept = photo_lookalikes.without_pairs(rows)
    assert [r["path"] for r in kept] == ["/p/a.jpg", "/p/a.png"]
    # the JPEG stays offered only as the whole pair: it names its RAW, which goes with it (A11-QA-12)
    assert [r["raws"] for r in kept] == [["/p/a.nef"], []]


def test_duplicates_leave_out_a_raw_beside_its_jpeg(lib):
    engine, root = lib
    shot, raw = str(root / "shot.JPG"), str(root / "shot.NEF")
    with engine._write_lock:
        conn = engine._get_conn()
        same = conn.execute("SELECT phash_hex FROM photo_assets WHERE file_id = ?", (_id(engine, shot),)).fetchone()[0]
        conn.execute("UPDATE photo_assets SET phash_hex = ? WHERE file_id = ?", (same, _id(engine, raw)))
        conn.commit()
        conn.close()
    shutil.copy(root / "beach.jpg", root / "beach copy.jpg")
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    groups = engine.duplicates(kind="photo")["groups"]
    paths = [[f["path"] for f in g["files"]] for g in groups]
    assert paths and all(raw not in g for g in paths), paths  # one shot, not two copies
    assert any(str(root / "beach copy.jpg") in g for g in paths)


# ---------- the turn of a RAW file, in its sidecar ----------


def test_a_turn_changes_only_the_orientation_of_a_foreign_sidecar():
    once = photo_xmp.set_orientation(FOREIGN, 6)
    declared = b'<rdf:Description xmlns:tiff="http://ns.adobe.com/tiff/1.0/" tiff:Orientation="6" rdf:about=""'
    assert once == FOREIGN.replace(b'<rdf:Description rdf:about=""', declared)
    assert photo_xmp.orientation_in(once) == 6
    twice = photo_xmp.set_orientation(once, 3)
    assert twice == once.replace(b'tiff:Orientation="6"', b'tiff:Orientation="3"')
    gone = photo_xmp.set_orientation(twice, None)
    assert photo_xmp.orientation_in(gone) is None and b"darktable:history_end" in gone
    assert gone == FOREIGN.replace(
        b'<rdf:Description rdf:about=""', b'<rdf:Description xmlns:tiff="http://ns.adobe.com/tiff/1.0/" rdf:about=""'
    )


def test_an_orientation_element_or_another_prefix_is_changed_where_it_is():
    packet = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:t="http://ns.adobe.com/tiff/1.0/"><t:Orientation>1</t:Orientation>'
        b"</rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    assert photo_xmp.set_orientation(packet, 8) == packet.replace(b">1<", b">8<")
    taken = packet.replace(b'xmlns:t="http://ns.adobe.com/tiff/1.0/"', b'xmlns:tiff="urn:other"').replace(
        b"<t:Orientation>1</t:Orientation>", b""
    )
    added = photo_xmp.set_orientation(taken, 6)  # "tiff" means something else here
    assert b'xmlns:kbtiff="http://ns.adobe.com/tiff/1.0/" kbtiff:Orientation="6"' in added
    assert photo_xmp.orientation_in(added) == 6
    assert photo_xmp.orientation_in(photo_xmp.set_orientation(None, 5)) == 5


@pytest.mark.parametrize(
    "bad",
    [
        b"not xml",
        b'<!DOCTYPE x [<!ENTITY a "b">]><x/>',
        "<x:xmpmeta xmlns:x='adobe:ns:meta/'>é</x:xmpmeta>".encode("latin-1"),
    ],
)
def test_a_sidecar_that_cant_be_read_is_refused(bad):
    with pytest.raises(ValueError):
        photo_xmp.set_orientation(bad, 6)


@pytest.fixture
def raw_photo(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_rotate.config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(photo_sidecar_turn, "follow_in_index", lambda *a, **_kw: False)
    folder = tmp_path / "share"
    folder.mkdir()
    return _nef(folder / "IMG_7.NEF", orientation=6)


def test_a_raw_turn_goes_in_its_sidecar_and_undo_puts_it_back(raw_photo):
    raw_bytes = ps.read(raw_photo)
    stem = os.path.join(os.path.dirname(raw_photo), "IMG_7.xmp")
    with open(stem, "wb") as f:
        f.write(FOREIGN)
    done = photo_sidecar_turn.turn(raw_photo, 1, None, "ann")
    assert done["sidecar"] == stem and done["before"] == 6  # the camera's turn, then a quarter more
    assert done["orientation"] == photo_rotate.combine(6, 1, None) == photo_xmp.raw_orientation(raw_photo)
    assert ps.read(raw_photo) == raw_bytes  # the RAW file is never written
    with pytest.raises(photo_rotate.Refused):
        photo_sidecar_turn.undo(raw_photo, done["undo"]["token"], "ben")  # someone else's
    assert photo_sidecar_turn.undo(raw_photo, done["undo"]["token"], "ann") == 6
    assert ps.read(stem) == FOREIGN and ps.read(raw_photo) == raw_bytes
    with pytest.raises(photo_rotate.Refused):
        photo_sidecar_turn.undo(raw_photo, done["undo"]["token"], "ann")  # once only


def test_a_new_sidecar_is_made_and_undo_leaves_it_without_a_turn(raw_photo):
    own = raw_photo + ".xmp"
    with open(own, "wb") as f:
        f.write(FOREIGN)  # the file's own sidecar wins over <stem>.xmp: the turn goes there
    os.remove(own)
    done = photo_sidecar_turn.turn(raw_photo, 2, None, "ann")
    stem = os.path.join(os.path.dirname(raw_photo), "IMG_7.xmp")
    assert done["sidecar"] == stem and photo_xmp.raw_orientation(raw_photo) == photo_rotate.combine(6, 2, None)
    photo_sidecar_turn.undo(raw_photo, done["undo"]["token"], "ann")
    assert os.path.exists(stem) and photo_xmp.raw_orientation(raw_photo) is None  # nothing deleted


def test_the_files_own_sidecar_takes_the_turn_when_it_has_one(raw_photo):
    own = raw_photo + ".xmp"
    with open(own, "wb") as f:
        f.write(FOREIGN)
    done = photo_sidecar_turn.turn(raw_photo, 1, "h", "ann")
    assert done["sidecar"] == own and photo_xmp.raw_orientation(raw_photo) == photo_rotate.combine(6, 1, "h")


def test_undo_is_refused_when_the_sidecar_changed_since(raw_photo):
    done = photo_sidecar_turn.turn(raw_photo, 1, None, "ann")
    with open(done["sidecar"], "ab") as f:
        f.write(b"\n")
    with pytest.raises(photo_rotate.Refused) as e:
        photo_sidecar_turn.undo(raw_photo, done["undo"]["token"], "ann")
    assert e.value.key == "photo_undo_changed"


def test_a_sidecar_undo_token_never_puts_bytes_over_the_photo(raw_photo):
    done = photo_sidecar_turn.turn(raw_photo, 1, None, "ann")
    with pytest.raises(photo_rotate.Refused):
        photo_rotate.undo(raw_photo, done["undo"]["token"], "ann")
    assert photo_rotate.linked("nothing") == []


def test_a_link_as_sidecar_is_refused(raw_photo, tmp_path):
    target = tmp_path / "elsewhere.xmp"
    target.write_bytes(FOREIGN)
    os.symlink(target, raw_photo + ".xmp")
    with pytest.raises(ValueError):
        photo_xmp.write_orientation(raw_photo, 6)
    assert target.read_bytes() == FOREIGN


def test_between_turns_one_orientation_into_another():
    for a in range(1, 9):
        for b in range(1, 9):
            delta = photo_rotate.between(a, b)
            assert photo_rotate.combine(a, 0, None) == a
            assert (
                photo_rotate._mul(photo_rotate._MATRICES[delta], photo_rotate._MATRICES[a]) == photo_rotate._MATRICES[b]
            )


def test_thumbnails_and_copies_follow_the_sidecar_turn(raw_photo):
    assert thumbs.turn_of(raw_photo) == "" and thumbs.turn_of("/p/a.jpg") == ""
    st = os.stat(raw_photo)
    before = thumbs._key(raw_photo, st, 256)
    photo_xmp.write_orientation(raw_photo, 8)
    assert thumbs.turn_of(raw_photo) == "o8" and thumbs._key(raw_photo, st, 256) != before
    img = thumbs.open_upright(raw_photo, 256)
    assert img.size == (64, 96)  # the preview (96 x 64), stood up by the sidecar's 8


def test_kibs_index_source_follows_the_sidecar_turn(raw_photo):
    from backend.services import rag_engine_indexing

    photo_xmp.write_orientation(raw_photo, 6)
    data = rag_engine_indexing.photo_source(raw_photo)
    with Image.open(__import__("io").BytesIO(data)) as img:
        assert img.getexif().get(0x0112) == 6


def test_the_index_picture_follows_a_turn(lib, monkeypatch):
    engine, root = lib
    raw = str(root / "solo.nef")
    conn = engine._get_conn(readonly=True)
    row = conn.execute(
        "SELECT p.thumb_edge, p.width, p.height FROM photo_assets p JOIN indexed_files f USING (file_id) "
        "WHERE f.canonical_path = ?",
        (raw,),
    ).fetchone()
    conn.close()
    photo_xmp.write_orientation(raw, 6)
    assert photo_sidecar_turn.follow_in_index(raw, 6)
    conn = engine._get_conn(readonly=True)
    after = conn.execute(
        "SELECT p.thumb_edge, p.width, p.height FROM photo_assets p JOIN indexed_files f USING (file_id) "
        "WHERE f.canonical_path = ?",
        (raw,),
    ).fetchone()
    conn.close()
    assert (after["width"], after["height"]) == (row["height"], row["width"])
    assert after["thumb_edge"] != row["thumb_edge"]  # a new address for the grid's picture
    assert not photo_sidecar_turn.follow_in_index(raw, 1)
    assert not photo_sidecar_turn.follow_in_index(str(root / "missing.nef"), 6)


# ---------- the routes ----------


class TestRoutes:
    @pytest.fixture
    def folder(self, pool_tree):
        path = os.path.realpath(os.path.join(pool_tree, "media", "photos", "rawpair"))
        os.makedirs(path, exist_ok=True)
        yield path
        shutil.rmtree(path, ignore_errors=True)

    def test_a_raw_turns_in_its_sidecar_through_the_api(self, client, auth_headers, folder, monkeypatch):
        monkeypatch.setattr(photo_sidecar_turn, "follow_in_index", lambda *a, **_kw: False)
        raw = _nef(os.path.join(folder, "DSC_1.NEF"))
        original = ps.read(raw)
        r = client.post("/api/fs/image/rotate", json={"path": raw, "turns": 1}, headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["method"] == "sidecar" and body["orientation"]["value"] == 6 and body["undo"]["token"]
        assert ps.read(raw) == original and photo_xmp.raw_orientation(raw) == 6
        r = client.post(
            "/api/fs/image/rotate/undo", json={"path": raw, "token": body["undo"]["token"]}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
        assert photo_xmp.raw_orientation(raw) is None and ps.read(raw) == original

    def test_a_pair_turns_both_and_undo_puts_both_back(self, client, auth_headers, folder, monkeypatch):
        from backend.api.files import photos

        monkeypatch.setattr(photo_sidecar_turn, "follow_in_index", lambda *a, **_kw: False)
        jpg = os.path.join(folder, "DSC_2.JPG")
        with open(jpg, "wb") as f:
            f.write(ps.jpeg(64, 48, orientation=1))
        raw = _nef(os.path.join(folder, "DSC_2.NEF"))
        jpg_before, raw_before = ps.read(jpg), ps.read(raw)
        monkeypatch.setattr(photos.photo_library, "pair_of", lambda _p, path: {"lead": jpg, "raws": [raw]})
        r = client.post("/api/fs/image/rotate", json={"path": jpg, "turns": 1}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["method"] == "tag" and r.json()["raws"] == [raw]
        assert photo_xmp.raw_orientation(raw) == 6 and ps.read(raw) == raw_before
        r = client.post(
            "/api/fs/image/rotate/undo", json={"path": jpg, "token": r.json()["undo"]["token"]}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
        assert ps.read(jpg) == jpg_before and photo_xmp.raw_orientation(raw) is None

    def test_turning_the_raw_of_a_pair_turns_the_pair(self, client, auth_headers, folder, monkeypatch):
        from backend.api.files import photos

        monkeypatch.setattr(photo_sidecar_turn, "follow_in_index", lambda *a, **_kw: False)
        jpg = os.path.join(folder, "DSC_6.JPG")
        with open(jpg, "wb") as f:
            f.write(ps.jpeg(64, 48, orientation=1))
        raw = _nef(os.path.join(folder, "DSC_6.NEF"))
        raw_before = ps.read(raw)
        monkeypatch.setattr(photos.photo_library, "pair_of", lambda _p, path: {"lead": jpg, "raws": [raw]})
        r = client.post("/api/fs/image/rotate", json={"path": raw, "turns": 3}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["path"] == jpg and r.json()["orientation"]["value"] == 8
        assert photo_xmp.raw_orientation(raw) == 8 and ps.read(raw) == raw_before

    def test_a_pair_whose_raw_cant_be_written_is_not_turned(self, client, auth_headers, folder, monkeypatch):
        from fastapi import HTTPException

        from backend.api.files import photos

        jpg = os.path.join(folder, "DSC_3.JPG")
        with open(jpg, "wb") as f:
            f.write(ps.jpeg(64, 48, orientation=1))
        raw = _nef(os.path.join(folder, "DSC_3.NEF"))
        before = ps.read(jpg)
        monkeypatch.setattr(photos.photo_library, "pair_of", lambda _p, path: {"lead": jpg, "raws": [raw]})

        def check(path, principal, write=False):
            if write and path == raw:
                raise HTTPException(status_code=403, detail="You have read-only access to this folder.")

        monkeypatch.setattr(photos, "check_user_path_access", check)
        r = client.post("/api/fs/image/rotate", json={"path": jpg, "turns": 1}, headers=auth_headers)
        assert r.status_code == 403 and "read-only" in r.text
        assert ps.read(jpg) == before and not os.path.exists(os.path.join(folder, "DSC_3.xmp"))

    def test_a_sidecar_that_cant_be_written_or_read_is_refused_plainly(self, client, auth_headers, folder, monkeypatch):
        raw = _nef(os.path.join(folder, "DSC_4.NEF"))

        def no_write(*_a, **_kw):
            raise PermissionError("read-only")

        put_bytes = photo_xmp.put_bytes
        monkeypatch.setattr(photo_xmp, "put_bytes", no_write)
        r = client.post("/api/fs/image/rotate", json={"path": raw, "turns": 1}, headers=auth_headers)
        assert r.status_code == 403 and r.json()["text"]["msg_key"] == "srv.photo_folder_read_only"
        monkeypatch.setattr(photo_xmp, "put_bytes", put_bytes)
        with open(os.path.join(folder, "DSC_4.xmp"), "wb") as f:
            f.write(b"not xml")
        r = client.post("/api/fs/image/rotate", json={"path": raw, "turns": 1}, headers=auth_headers)
        assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.photo_sidecar_unreadable"
        assert ps.read(os.path.join(folder, "DSC_4.xmp")) == b"not xml"

    def test_a_pair_keeps_one_set_of_marks_in_the_shared_sidecar(self, client, auth_headers, folder, monkeypatch):
        from backend.api.files import photos

        jpg = os.path.join(folder, "DSC_5.JPG")
        with open(jpg, "wb") as f:
            f.write(ps.jpeg(64, 48))
        raw = _nef(os.path.join(folder, "DSC_5.NEF"))
        with open(raw + ".xmp", "wb") as f:  # darktable's own sidecar of the RAW file, with its stars
            f.write(
                FOREIGN.replace(
                    b'darktable:history_end="4"',
                    b'darktable:history_end="4" xmp:Rating="2" xmlns:xmp="http://ns.adobe.com/xap/1.0/"',
                )
            )
        monkeypatch.setattr(photos.photo_library, "pair_of", lambda _p, path: {"lead": jpg, "raws": [raw]})
        got = client.get("/api/fs/photo/meta", params={"path": jpg}, headers=auth_headers).json()
        assert got["rating"] == 2 and got["pair"] == {"lead": jpg, "raws": [raw]}
        r = client.put(
            "/api/fs/photo/meta",
            params={"path": raw},
            json={"rating": 4, "tags": ["Rome"], "favourite": True},
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        stem = os.path.join(folder, "DSC_5.xmp")
        assert photo_xmp.read(jpg)["rating"] == 4 and os.path.exists(stem)
        assert photo_xmp.read(raw)["rating"] == 4  # the RAW's own sidecar said stars: it says the same now
        assert b"darktable:history" in ps.read(raw + ".xmp")
        again = client.get("/api/fs/photo/meta", params={"path": raw}, headers=auth_headers).json()
        assert again["rating"] == 4 and again["tags"] == ["Rome"]
        assert not os.path.exists(jpg + ".xmp")
