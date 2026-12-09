"""Photos' small pictures in Kib's index: upright and 512 px on the long side, and the older 224 px
(maybe sideways) ones made again in the background, only on drives that are awake."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import threading

import pytest
from PIL import Image, features

from backend.services import photo_folders, photo_library, photo_thumb, photo_thumb_redo, rag_schema

RED, BLUE = (230, 20, 20), (20, 20, 230)


def _sideways_jpeg(path, size=(300, 200), turn=6):
    """A JPEG stored landscape with a red block in its top-left corner, whose EXIF says how it stands."""
    img = Image.new("RGB", size, BLUE)
    img.paste(RED, (0, 0, size[0] // 4, size[1] // 4))
    exif = Image.Exif()
    exif[0x0112] = turn
    img.save(path, "JPEG", quality=95, exif=exif.tobytes())
    return path


def _decoded(blob: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(blob))
    img.load()
    return img.convert("RGB")


def _is_red(px) -> bool:
    return px[0] > 150 and px[1] < 90 and px[2] < 90


# --- making the picture ----------------------------------------------------------------------------


def test_a_sideways_jpeg_is_turned_upright_with_its_size(tmp_path):
    from backend.services import rag_engine

    path = _sideways_jpeg(tmp_path / "portrait.jpg")
    data = rag_engine.analyze_photo_asset(str(path), "portrait.jpg")
    assert (data["width"], data["height"]) == (200, 300)  # as the photo is seen, not as it is stored
    assert data["aspect_ratio"] == round(200 / 300, 3)
    thumb = _decoded(data["thumb_webp"])
    assert thumb.size == (200, 300) and data["thumb_edge"] == 300
    # turned a quarter clockwise: the stored top-left corner is now top-right
    assert _is_red(thumb.getpixel((thumb.width - 5, 5))) and not _is_red(thumb.getpixel((5, 5)))


def test_a_big_photo_gets_a_512_px_webp(tmp_path):
    from backend.services import rag_engine

    path = tmp_path / "big.jpg"
    Image.new("RGB", (2000, 1500), BLUE).save(path, "JPEG")
    data = rag_engine.analyze_photo_asset(str(path), "big.jpg")
    assert data["thumb_webp"][:4] == b"RIFF" and data["thumb_webp"][8:12] == b"WEBP"
    assert _decoded(data["thumb_webp"]).size == (512, 384) and data["thumb_edge"] == photo_thumb.EDGE == 512
    assert (data["width"], data["height"]) == (2000, 1500)


class _Heif:
    """What pillow-heif hands back: already upright, its EXIF may still name a turn."""

    format = "HEIF"

    def getexif(self):
        return {0x0112: 6}


def test_heic_is_not_turned_twice():
    img = _Heif()
    assert photo_thumb.orientation_of(img) == 1
    assert photo_thumb.upright(img) == (img, 1)


class _Avif(_Heif):
    """What Pillow's own AVIF reader hands back: the pixels as stored, the turn as EXIF orientation."""

    format = "AVIF"


def test_avif_is_turned_by_the_orientation_its_reader_reports():
    assert photo_thumb.orientation_of(_Avif()) == 6


@pytest.mark.skipif(not features.check("avif"), reason="this Pillow has no AVIF encoder")
def test_a_sideways_avif_comes_out_upright(tmp_path):
    from backend.services import rag_engine

    img = Image.new("RGB", (300, 200), BLUE)
    img.paste(RED, (0, 0, 75, 50))
    exif = Image.Exif()
    exif[0x0112] = 6
    path = tmp_path / "portrait.avif"
    img.save(path, "AVIF", exif=exif.tobytes(), quality=90)
    with Image.open(path) as stored:
        assert (stored.format, stored.size, stored.getexif().get(0x0112)) == ("AVIF", (300, 200), 6)
    data = rag_engine.analyze_photo_asset(str(path), "portrait.avif")
    assert (data["width"], data["height"], data["thumb_edge"]) == (200, 300, 300)
    thumb = _decoded(data["thumb_webp"])
    assert _is_red(thumb.getpixel((thumb.width - 5, 5)))
    new = photo_thumb_redo.remake(str(path))
    assert new is not None and (new["width"], new["height"], new["turn"]) == (200, 300, 6)


def test_an_odd_orientation_value_counts_as_none(tmp_path):
    path = _sideways_jpeg(tmp_path / "odd.jpg", turn=9)
    with Image.open(path) as img:
        assert photo_thumb.orientation_of(img) == 1
        assert photo_thumb.upright(img)[1] == 1


TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


@pytest.mark.parametrize("turn", range(1, 9))
def test_a_face_box_turns_with_its_photo(turn):
    w, h = 200, 100
    box = [0.1, 0.2, 0.25, 0.3]  # left, top, width, height
    img = Image.new("L", (w, h), 0)
    img.paste(255, (int(box[0] * w), int(box[1] * h), int((box[0] + box[2]) * w), int((box[1] + box[3]) * h)))
    seen = img.transpose(TRANSPOSE[turn]) if turn in TRANSPOSE else img
    x1, y1, x2, y2 = seen.getbbox()
    sw, sh = seen.size
    want = [x1 / sw, y1 / sh, (x2 - x1) / sw, (y2 - y1) / sh]
    assert photo_thumb.turn_box(box, turn) == pytest.approx(want, abs=0.011)


def test_a_box_that_is_not_four_numbers_is_left_as_it_is():
    assert photo_thumb.turn_box([0.1, 0.2], 6) == [0.1, 0.2]


def test_the_picture_falls_back_to_jpeg_without_webp(monkeypatch):
    real_save = Image.Image.save

    def no_webp(self, fp, format=None, **kw):  # noqa: A002 (Pillow's own name)
        if format == "WEBP":
            raise OSError("no WebP encoder")
        return real_save(self, fp, format=format, **kw)

    monkeypatch.setattr(Image.Image, "save", no_webp)
    data, edge = photo_thumb.encode(Image.new("RGB", (1024, 512), BLUE))
    assert data[:2] == b"\xff\xd8" and edge == 512


# --- the index -------------------------------------------------------------------------------------


def _index(path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(rag_schema.INDEX)
    conn.executescript(rag_schema.FACES)
    conn.executescript(rag_schema.PHOTO_SEMANTIC)
    return conn


def _old_thumb(path) -> bytes:
    """The picture the index kept before: 224 px, straight from the stored pixels (sideways)."""
    with Image.open(path) as img:
        small = img.convert("RGB")
    small.thumbnail((224, 224))
    buf = io.BytesIO()
    small.save(buf, "WEBP", quality=70)
    return buf.getvalue()


def _add(conn, file_id, path, dev="sdb", width=300, height=200, edge=None, status="ok"):
    conn.execute(
        "INSERT INTO indexed_files (file_id, canonical_path, parent_dir, file_name, file_ext, modality, size_bytes,"
        " mtime_ns, sha256_hash, backing_dev, parse_status, indexed_at, last_verified_at)"
        " VALUES (?, ?, ?, ?, '.jpg', 'image', 1, 1, ?, ?, ?, 1, 1)",
        (file_id, str(path), os.path.dirname(str(path)), os.path.basename(str(path)), f"h{file_id}", dev, status),
    )
    thumb = _old_thumb(path) if str(path).endswith(("portrait.jpg", "landscape.jpg")) else b"RIFF....WEBP"
    conn.execute(
        "INSERT INTO photo_assets (file_id, file_name, width, height, aspect_ratio, phash_hex, vision_embedding_f32,"
        " thumb_webp, thumb_edge) VALUES (?, ?, ?, ?, ?, 'old', x'00', ?, ?)",
        (file_id, os.path.basename(str(path)), width, height, round(width / height, 3), thumb, edge),
    )


class _Engine:
    def __init__(self, path):
        self.path = path
        self._write_lock = threading.Lock()
        self._is_indexing = False
        self.cfg: dict = {}
        self.in_hours = True

    def get_config(self):
        return self.cfg

    def is_within_learning_schedule(self):
        return (self.in_hours, "")

    def _get_conn(self, readonly=False):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


@pytest.fixture
def library(tmp_path):
    """Four photos with older pictures: a sideways portrait (with a face and a meaning vector), a
    landscape, one on a drive that sleeps, one that is no picture at all; and one already done."""
    db = str(tmp_path / "rag.db")
    conn = _index(db)
    portrait = _sideways_jpeg(tmp_path / "portrait.jpg")
    landscape = tmp_path / "landscape.jpg"
    Image.new("RGB", (1600, 1200), BLUE).save(landscape, "JPEG")
    asleep = _sideways_jpeg(tmp_path / "asleep.jpg")
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not a picture")
    done = _sideways_jpeg(tmp_path / "done.jpg")
    _add(conn, 1, portrait)
    _add(conn, 2, landscape, width=1600, height=1200)
    _add(conn, 3, asleep, dev="sdc")
    _add(conn, 4, broken)
    _add(conn, 5, done, width=200, height=300, edge=300)
    conn.execute(
        "INSERT INTO photo_faces (file_id, model, box_json, vec) VALUES (1, 'm', ?, x'00')",
        (json.dumps([0.0, 0.0, 0.25, 0.25]),),
    )
    conn.execute("INSERT INTO photo_semantic (file_id, model, vec) VALUES (1, 'siglip2', x'00')")
    conn.execute("INSERT INTO photo_semantic (file_id, model, vec) VALUES (2, 'siglip2', x'00')")
    conn.commit()
    conn.close()
    return _Engine(db)


def _row(engine, file_id):
    conn = engine._get_conn()
    try:
        return conn.execute("SELECT * FROM photo_assets WHERE file_id = ?", (file_id,)).fetchone()
    finally:
        conn.close()


def _redo(engine, read=photo_thumb_redo.remake, idle=lambda: True):
    return photo_thumb_redo.Redo(engine, idle, asleep=lambda dev, path: dev == "sdc", read=read)


def test_older_pictures_are_made_again_upright_on_awake_drives_only(library):
    seen = []

    def read(path):
        seen.append(os.path.basename(path))
        return photo_thumb_redo.remake(path)

    redo = _redo(library, read=read)
    assert redo.step() == "done"
    assert seen == ["portrait.jpg", "landscape.jpg", "broken.jpg"]  # not the sleeping one, not the done one
    assert redo.made == 2 and redo.waiting == 1

    portrait = _row(library, 1)
    assert (portrait["width"], portrait["height"], portrait["thumb_edge"]) == (200, 300, 300)
    assert portrait["aspect_ratio"] == round(200 / 300, 3) and portrait["phash_hex"] != "old"
    thumb = _decoded(portrait["thumb_webp"])
    assert thumb.size == (200, 300) and _is_red(thumb.getpixel((thumb.width - 5, 5)))

    landscape = _row(library, 2)
    assert landscape["thumb_edge"] == 512 and _decoded(landscape["thumb_webp"]).size == (512, 384)
    assert landscape["phash_hex"] == "old"  # not turned: its look-alike hash stays

    assert _row(library, 3)["thumb_edge"] is None  # its drive sleeps: waits for a later pass
    assert _row(library, 4)["thumb_edge"] == 0  # no picture: keeps the old one, never tried again
    assert _row(library, 5)["thumb_edge"] == 300

    conn = library._get_conn()
    try:
        box = json.loads(conn.execute("SELECT box_json FROM photo_faces WHERE file_id = 1").fetchone()[0])
        vectors = [r[0] for r in conn.execute("SELECT file_id FROM photo_semantic ORDER BY file_id")]
    finally:
        conn.close()
    assert box == pytest.approx([0.75, 0.0, 0.25, 0.25])  # the face is where the upright picture has it
    assert vectors == [2]  # the turned photo's meaning vector is made again from the upright picture

    assert redo.step() == "pass"  # the end: one photo still waits for its drive
    assert redo.cursor == 0
    assert photo_thumb_redo.pending(library._get_conn()) == 1


def test_a_new_pass_after_a_restart_picks_up_what_is_left(library):
    first = _redo(library)
    first.rows = lambda: [r for r in photo_thumb_redo.Redo.rows(first) if r[0] == 1]  # stopped after one
    first.step()
    assert _row(library, 1)["thumb_edge"] == 300 and _row(library, 2)["thumb_edge"] is None

    again = photo_thumb_redo.Redo(library, lambda: True, asleep=lambda d, p: False)  # after a restart
    assert [r[0] for r in again.rows()] == [2, 3, 4]  # only photos still with an older picture
    again.step()
    assert again.step() == "empty"
    assert photo_thumb_redo.pending(library._get_conn()) == 0


def test_nothing_runs_while_kib_reads_outside_its_hours_when_busy_or_off(library):
    def never(path):
        raise AssertionError("no photo may be read")

    redo = _redo(library, read=never)
    library._is_indexing = True
    assert redo.step() == "busy"
    library._is_indexing = False
    library.in_hours = False
    assert redo.step() == "outside-schedule"
    library.in_hours = True
    assert _redo(library, read=never, idle=lambda: False).step() == "busy"
    library.cfg = {"photo_thumb_redo": "off"}
    assert redo.step() == "disabled"
    library.cfg = {"enabled": False}
    assert redo.step() == "disabled"
    assert _row(library, 1)["thumb_edge"] is None


def test_a_busy_nas_stops_a_batch_after_the_photo_in_hand(library):
    calls = iter([True, False])
    redo = _redo(library, idle=lambda: next(calls, False))
    assert redo.step() == "done"
    assert _row(library, 1)["thumb_edge"] == 300 and _row(library, 2)["thumb_edge"] is None


def test_photos_in_an_encrypted_or_cloud_folder_keep_their_picture(library, monkeypatch):
    monkeypatch.setattr(photo_thumb_redo, "_left_alone", lambda path: path.endswith("portrait.jpg"))
    _redo(library).step()
    assert _row(library, 1)["thumb_edge"] == 0 and _row(library, 2)["thumb_edge"] == 512


def test_a_missing_file_waits_for_the_indexer_and_the_pass_comes_back_soon(library, tmp_path):
    os.remove(tmp_path / "portrait.jpg")
    redo = _redo(library)
    assert redo.step() == "done"
    assert _row(library, 1)["thumb_edge"] is None and redo.waiting == 2  # the missing file and the sleeping one
    # the count still holds it, so the pass ends as one with photos left (an hour), not as done (6 h)
    assert redo.step() == "pass"
    assert photo_thumb_redo.pending(library._get_conn()) == 2


def test_nothing_on_a_sleeping_drive_is_touched(library, monkeypatch):
    """The pass asks only the standby check about a photo whose drive sleeps: no realpath, stat,
    lstat, isfile or open of its path (each would spin the drive up)."""
    conn = library._get_conn()
    try:
        asleep = [str(r[0]) for r in conn.execute("SELECT canonical_path FROM indexed_files")]
    finally:
        conn.close()
    touched: list[str] = []

    def watch(fn):
        def inner(path, *a, **k):
            touched.append(os.fspath(path) if isinstance(path, str | os.PathLike) else str(path))
            return fn(path, *a, **k)

        return inner

    import builtins

    for mod, name in ((os.path, "realpath"), (os.path, "isfile"), (os.path, "exists"), (os, "stat"), (os, "lstat")):
        monkeypatch.setattr(mod, name, watch(getattr(mod, name)))
    monkeypatch.setattr(builtins, "open", watch(builtins.open))

    def never(path):
        raise AssertionError("no photo may be read")

    redo = photo_thumb_redo.Redo(library, lambda: True, asleep=lambda dev, path: True, read=never)
    assert redo.step() == "more" and redo.waiting == 4
    assert [p for p in touched if p in asleep] == []


def test_a_photo_read_again_meanwhile_is_left_alone(library):
    conn = library._get_conn()
    try:
        conn.execute("UPDATE photo_assets SET thumb_edge = 512 WHERE file_id = 1")
        assert (
            photo_thumb_redo.apply(conn, 1, {"webp": b"x", "edge": 1, "width": 1, "height": 1, "turn": 6, "phash": ""})
            is False
        )
        assert photo_thumb_redo.apply(conn, 1, None) is False
    finally:
        conn.close()


def test_the_left_alone_rule_names_encrypted_and_cloud_folders(monkeypatch):
    from backend.services import remote_meta

    monkeypatch.setattr(remote_meta, "remotes_root", lambda: "/mnt/remotes")
    assert photo_thumb_redo._left_alone("/mnt/encrypted/box/a.jpg")
    assert photo_thumb_redo._left_alone("/mnt/remotes/drive/a.jpg")
    assert not photo_thumb_redo._left_alone("/mnt/user/photos/a.jpg")


def test_the_count_is_zero_for_an_index_from_before():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE photo_assets (file_id INTEGER PRIMARY KEY)")
    assert photo_thumb_redo.pending(conn) == 0


def test_the_daemon_loop_reports_and_waits(library, monkeypatch):
    lowered, notes, waits = [], [], []
    monkeypatch.setattr(photo_thumb_redo, "_lower_priority", lambda: lowered.append(True))

    class Report:
        def note(self, state, progress, **_kw):
            notes.append((state, progress()))

    class Stop(Exception):
        pass

    def sleep(s):
        waits.append(s)
        if len(waits) == 4:
            raise Stop

    redo = photo_thumb_redo.Redo(library, lambda: True, asleep=lambda d, p: d == "sdc", report=Report())
    states = iter(["done", "more", "pass"])
    real = redo.step
    redo.step = lambda: next(states, None) or real()
    with pytest.raises(Stop):
        redo.run_forever(sleep=sleep)
    assert lowered == [True]
    # a pass that ends with photos left keeps its row paused (not done) and comes back in an hour
    assert [n[0] for n in notes] == ["done", "standby", "standby", "done"]
    assert notes[0][1] == ("4 photos still to make sharper", None)
    assert waits == [photo_thumb_redo.STEP_PAUSE_S] * 2 + [photo_thumb_redo.PASS_PAUSE_S, photo_thumb_redo.STEP_PAUSE_S]


def test_a_database_error_pauses_the_loop(library, monkeypatch):
    monkeypatch.setattr(photo_thumb_redo, "_lower_priority", lambda: None)
    waits = []

    class Stop(Exception):
        pass

    def sleep(s):
        waits.append(s)
        raise Stop

    redo = _redo(library)

    def broken():
        raise sqlite3.OperationalError("database is locked")

    redo.step = broken
    with pytest.raises(Stop):
        redo.run_forever(sleep=sleep)
    assert waits == [photo_thumb_redo.BUSY_PAUSE_S]


def test_the_daemon_waits_for_startup_then_runs_with_its_jobs_row(monkeypatch):
    from backend.services import rag_engine

    seen = []
    engine = object()
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: engine)

    def run(self, sleep):
        seen.append((self.engine is engine, self.report.kind, self.report.title_id, sleep == waits.append))

    monkeypatch.setattr(photo_thumb_redo.Redo, "run_forever", run)
    waits: list = []
    photo_thumb_redo.daemon(waits.append)
    assert waits == [240] and seen == [(True, "photo_thumbs", "jobs.t.photo_thumbs", True)]


def test_only_the_pass_thread_gets_a_low_priority(monkeypatch):
    calls = []
    monkeypatch.setattr(os, "setpriority", lambda *a: calls.append(a), raising=False)
    photo_thumb_redo._lower_priority()
    assert calls == [(os.PRIO_PROCESS, threading.get_native_id(), photo_thumb_redo.LOW_PRIORITY)]

    def refused(*_a):
        raise PermissionError("not allowed")

    monkeypatch.setattr(os, "setpriority", refused)
    photo_thumb_redo._lower_priority()  # logged, not raised


def test_a_raw_file_without_a_preview_cannot_be_remade(monkeypatch):
    from backend.services import rag_engine_indexing

    def no_preview(path):
        raise ValueError("this RAW file holds no preview")

    monkeypatch.setattr(rag_engine_indexing, "photo_source", no_preview)
    assert photo_thumb_redo.remake("/p/a.nef") is None


def test_a_raw_preview_is_remade_from_its_bytes(monkeypatch):
    from backend.services import rag_engine_indexing

    buf = io.BytesIO()
    Image.new("RGB", (1200, 800), BLUE).save(buf, "JPEG")
    monkeypatch.setattr(rag_engine_indexing, "photo_source", lambda path: buf.getvalue())
    new = photo_thumb_redo.remake("/p/a.nef")
    assert new is not None and (new["width"], new["height"], new["edge"], new["turn"]) == (1200, 800, 512, 1)


# --- where it shows -------------------------------------------------------------------------------


def test_photo_settings_count_the_photos_still_to_redo(library, monkeypatch):
    from backend.services import rag_engine

    class Kib(_Engine):
        def get_sync_progress(self):
            return {"state": "idle"}

        def get_deferred_queue(self):
            return []

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Kib(library.path))
    monkeypatch.setattr(photo_library, "overview", lambda principal: {"photos": 5})
    assert photo_folders.indexing(None)["sharper"] == 4
    assert photo_folders._sharper_left(None) == 0

    class Shut:
        def _get_conn(self, readonly=False):
            raise sqlite3.OperationalError("unable to open database file")

    assert photo_folders._sharper_left(Shut()) == 0


def test_a_photo_item_says_its_picture_edge():
    row = {
        "location_label": "",
        "canonical_path": "/p/a.jpg",
        "file_name": "a.jpg",
        "file_id": 7,
        "taken_at": None,
        "mtime_ns": 0,
        "size_bytes": 1,
        "width": 200,
        "height": 300,
        "dominant_hex": "",
        "has_thumb": 1,
        "thumb_edge": 512,
    }
    assert photo_library.item(row, False)["thumb_edge"] == 512
    assert photo_library.item({**row, "thumb_edge": None}, False)["thumb_edge"] == 0
    assert photo_library.item({**row, "has_thumb": 0}, False)["thumb_edge"] == 0


def test_a_photo_read_again_while_its_drive_sleeps_keeps_its_picture_and_size():
    from backend.services.rag_engine_indexing import kept_picture

    row = {"thumb_webp": b"old", "thumb_edge": 512, "width": 4032, "height": 3024, "aspect_ratio": 1.333}
    got = kept_picture({"thumb_webp": b"new", "thumb_edge": 300, "width": 300, "height": 224, "aspect_ratio": 1.3}, row)
    assert (got["thumb_webp"], got["thumb_edge"], got["width"], got["height"], got["aspect_ratio"]) == (
        b"old",
        512,
        4032,
        3024,
        1.333,
    )
    unsized = kept_picture({"thumb_webp": b"new", "thumb_edge": 300, "width": 300, "height": 224}, {**row, "width": 0})
    assert unsized["width"] == 300 and unsized["thumb_edge"] == 512


def test_the_indexer_stores_the_edge(tmp_path, monkeypatch):
    from backend.services import rag_standby
    from backend.services.rag_engine import RagSearchEngine

    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    root = tmp_path / "photos"
    root.mkdir()
    _sideways_jpeg(root / "portrait.jpg", size=(1200, 900))
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    try:
        engine.index_directory(str(root), respect_standby=False, max_files=0)
        conn = sqlite3.connect(tmp_path / "rag.db")
        try:
            row = conn.execute("SELECT width, height, thumb_edge FROM photo_assets").fetchone()
        finally:
            conn.close()
        # read again while its drive sleeps: from the index's own picture, keeping the photo's size
        monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: True)
        os.utime(root / "portrait.jpg", ns=(1, 1))
        engine.index_directory(str(root), respect_standby=False, max_files=0)
        conn = sqlite3.connect(tmp_path / "rag.db")
        try:
            again = conn.execute("SELECT width, height, thumb_edge, length(thumb_webp) FROM photo_assets").fetchone()
            first = conn.execute("SELECT mtime_ns FROM indexed_files").fetchone()
        finally:
            conn.close()
    finally:
        engine.close()
    assert row == (900, 1200, 512)
    assert first == (1,) and again[:3] == (900, 1200, 512) and again[3] > 0


# --- covers, the Jobs centre, the switch ---------------------------------------------------------


def test_covers_carry_their_picture_edge(monkeypatch):
    from backend.services import photo_index

    monkeypatch.setattr(photo_index, "edges", lambda ids: {7: 512, 8: 0})
    cards = photo_library.with_edges([{"cover": {"file_id": 7}}, {"cover": {"file_id": 8}}, {"cover": None}])
    assert [c["cover"] and c["cover"]["edge"] for c in cards] == [512, 0, None]


def test_picture_edges_come_from_the_index_by_id(library, monkeypatch):
    from backend.services import photo_index

    library.db_path = library.path
    monkeypatch.setattr(photo_index, "_engine", lambda: library)
    assert photo_index.edges([5, 1, 5]) == {1: 0, 5: 300}
    assert photo_index.edges([]) == {}
    monkeypatch.setattr(photo_index, "_conn", lambda engine: None)
    assert photo_index.edges([5]) == {}


def test_the_months_say_each_covers_edge(monkeypatch):
    from backend.services import photo_index

    rows = [
        {"file_id": i, "canonical_path": f"/p/{i}.jpg", "taken_at": 1.7e9 + i, "mtime_ns": 0, "location_label": ""}
        | {"has_thumb": 1}
        for i in (1, 2)
    ]
    monkeypatch.setattr(photo_library, "mine", lambda principal, extra="": rows)
    monkeypatch.setattr(photo_index, "edges", lambda ids: {1: 512})
    (month,) = photo_library.months(None)["months"]
    assert sorted(zip(month["covers"], month["edges"], strict=True)) == [(1, 512), (2, 0)]


def test_a_pass_row_ends_with_the_final_count_and_turned_off_ends_it_as_stopped(monkeypatch, tmp_path):
    from backend.services import jobs
    from backend.services.jobs import PassReport, job_manager

    monkeypatch.setattr(jobs, "HISTORY_FILE", str(tmp_path / "jobs_history.json"))
    monkeypatch.setattr(job_manager, "_history", [])
    monkeypatch.setattr(job_manager, "_history_loaded", True)
    monkeypatch.setattr(job_manager, "_jobs", {})
    count = {"n": 22}

    def progress():
        return f"{count['n']} photos still to make sharper", None

    r = PassReport("photo_thumbs", "Making the small pictures of photos sharper", "jobs.t.photo_thumbs")
    r.note("done", progress)
    count["n"] = 0  # all made since the row last asked (it asks at most once a minute while working)
    r.note("empty", progress)

    # Only this pass's rows: other tests in the same worker can leave jobs of their own finishing in the background.
    def mine():
        return [h for h in job_manager.list(everyone=True)["history"] if h["kind"] == "photo_thumbs"]

    (h,) = mine()
    assert (h["status"], h["detail"]) == ("done", "0 photos still to make sharper")

    count["n"] = 23
    r.note("done", progress)
    r.note("disabled", progress)
    first = mine()[0]
    assert (first["status"], first["detail"]) == ("cancelled", "Turned off: 23 photos still to make sharper")


def test_the_pass_can_be_turned_off_through_the_settings(client, auth_headers):
    from backend.services.rag_engine import get_rag_engine

    rag = get_rag_engine()
    try:
        assert rag.update_config({"photo_thumb_redo": "off"})["photo_thumb_redo"] == "off"
        assert rag.update_config({"photo_thumb_redo": "sometimes"})["photo_thumb_redo"] == "on"
        bad = client.put("/api/media/config", json={"photo_thumb_redo": "sometimes"}, headers=auth_headers)
        assert bad.status_code == 422
        ok = client.put("/api/media/config", json={"photo_thumb_redo": "off"}, headers=auth_headers)
        assert ok.status_code == 200 and ok.json()["photo_thumb_redo"] == "off"
    finally:
        rag.update_config({"photo_thumb_redo": "on"})
