"""Photos and Kib's index leave out folders other programs make beside the household's files: a media
server's scrub-preview sheets beside each video, a NAS's thumbnails, Plex bundles. A folder a person
named "metadata" is still read. Entries learned there before go on the next index pass, and Photos
never shows them in the meantime. No file is touched."""

import os
import sqlite3

import pytest
from PIL import Image

from backend.services import (
    generated_folders,
    photo_index,
    photo_library,
    photo_lookalikes,
    photo_timeline,
    rag_standby,
)
from backend.services.rag_engine import RagSearchEngine

SYSTEM = None  # with search_as_system: the index's own rules


def _sheet(path, shade=0):
    """A picture like a preview sheet: a grid of dark and light tiles."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = Image.new("RGB", (80, 80), (230, 230, 230))
    for x in range(80):
        for y in range(80):
            if (x // 20 + y // 20) % 2:
                img.putpixel((x, y), (20 + shade, 20, 20))
    img.save(path, "JPEG", quality=95)
    return str(path)


def _photo(path, color, top=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = Image.new("RGB", (64, 48), color)
    for x in range(64 if top else 32):  # a dark half: left, or the top for another scene
        for y in range(24 if top else 48):
            img.putpixel((x, y), (10, 10, 10))
    img.save(path, "JPEG", quality=95)
    return str(path)


@pytest.fixture
def tree(tmp_path, monkeypatch, search_as_system):
    root = tmp_path / "share"
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    made = [
        _sheet(root / "Video" / "Show" / "Show 01.trickplay" / "320 - 10x10" / "1.jpg"),
        _sheet(root / "Video" / "Show" / "Show 02.trickplay" / "320 - 10x10" / "1.jpg", shade=2),
        _sheet(root / "Photos" / "@eaDir" / "beach.jpg" / "SYNOPHOTO_THUMB_M.jpg", shade=4),
        _sheet(root / "Plex" / "Media" / "a1b2.bundle" / "Contents" / "thumb.jpg", shade=6),  # the only thing in Media
    ]
    (root / "Video" / "Show" / "Show 01.txt").write_text("Episode one: the notes of a show.\n")
    own = [
        _photo(root / "Photos" / "beach.jpg", (200, 120, 40)),
        _photo(root / "Photos" / "metadata" / "garden.jpg", (40, 160, 60), top=True),  # a person named it so
    ]
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    monkeypatch.setattr(photo_index, "_engine", lambda: engine)
    yield engine, root, made, own
    engine.close()


def _indexed(engine):
    conn = sqlite3.connect(engine.db_path)
    try:
        return {r[0] for r in conn.execute("SELECT canonical_path FROM indexed_files")}
    finally:
        conn.close()


def _real(paths):
    return {os.path.realpath(p) for p in paths}


def test_the_index_never_reads_folders_programs_made(tree):
    engine, root, made, own = tree
    engine.index_directory(str(root), respect_standby=False, max_files=0)
    found = _indexed(engine)
    assert _real(own) <= found  # "metadata" chosen by a person is read
    assert not found & _real(made)
    assert all(os.path.exists(p) for p in made)  # nothing was touched


def test_entries_learned_there_before_go_and_photos_never_shows_them(tree, monkeypatch):
    engine, root, made, own = tree
    with monkeypatch.context() as m:  # an index made before Kiboto knew these folders
        m.setattr(generated_folders, "generated", lambda _name: False)
        engine.index_directory(str(root), respect_standby=False, max_files=0)
    assert {p for p in _real(made) if "@eaDir" not in p} <= _indexed(engine)  # @eaDir was always left out

    # before the next pass: Look-alikes, the library and the timeline leave them out
    sets = photo_lookalikes.lookalikes(str(os.path.realpath(root)), True, SYSTEM, awake=False)
    assert sets["groups"] == [] and sets["indexed"] == len(own)
    shown = {r["canonical_path"] for r in photo_library.light(SYSTEM)}
    assert shown == _real(own)
    days = photo_timeline.timeline(str(os.path.realpath(root)), True, SYSTEM, 0, 50, asleep=True)["days"]
    assert {i["path"] for d in days for i in d["items"]} == _real(own)

    engine.index_directory(str(root), respect_standby=False, max_files=0)
    found = _indexed(engine)
    assert not found & _real(made) and _real(own) <= found
    assert all(os.path.exists(p) for p in made)  # only the index forgot them


def test_a_preview_folder_looked_at_itself_has_no_lookalikes(tree, monkeypatch):
    _engine, root, made, _own = tree
    folder = os.path.dirname(made[0])
    assert photo_lookalikes._unindexed(folder, set()) == ([], 0)
    walked = list(photo_timeline._walk(str(root), True))
    assert walked and not set(walked) & set(made)


@pytest.mark.parametrize(
    "path",
    [
        "/s/Video/Film (2001).trickplay/320 - 10x10/1.jpg",
        "/s/Photos/@eaDir/a.jpg/SYNOPHOTO_THUMB_XL.jpg",
        "/s/Plex/Metadata/Movies/1/abc.bundle/Contents/poster.jpg",
        "/s/Photos/#recycle/old.jpg",
        "/s/Photos/.@__thumb/a.jpg",
        "/s/Photos/.Trash-1000/files/a.jpg",
        "/s/lost+found/#1234",
        "/s/@snapshots/daily/Photos/a.jpg",
        "/s/jellyfin/metadata/library/4f/0123456789abcdef0123456789abcdef/poster.jpg",
    ],
)
def test_folders_programs_make(path):
    assert generated_folders.file_inside(path)


@pytest.mark.parametrize(
    "path",
    [
        "/s/Photos/metadata/garden.jpg",
        "/s/Photos/People/Sam/a.jpg",
        "/s/Photos/Thumbnails/a.jpg",
        "/s/Photos/library/2023/a.jpg",
        "/s/Photos/metadata/library/2023/a.jpg",  # not the 32-digit item id a media server makes
        "/s/Photos/holiday.bundle.jpg",  # a file's own name is not a folder
        "photo.jpg",
    ],
)
def test_folders_people_make(path):
    assert not generated_folders.file_inside(path)
