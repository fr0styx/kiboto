"""NSEC-3: an encrypted folder's pictures and file names stay inside it."""

import os

import pytest

from backend import fsutil
from backend.services import file_activity, thumbs


def test_thumbnails_inside_are_not_cached(monkeypatch):
    rendered, stored = [], []
    monkeypatch.setattr(thumbs, "render", lambda p, limit: rendered.append(p) or b"webp")
    monkeypatch.setattr(thumbs, "_store", lambda target, data: stored.append(target))
    monkeypatch.setattr(os.path, "realpath", lambda p: p)
    assert thumbs.get("/mnt/encrypted/Taxes/scan.jpg", 256) == b"webp"
    assert rendered == ["/mnt/encrypted/Taxes/scan.jpg"] and stored == []


def test_the_activity_log_keeps_only_the_folder():
    p, t, d = file_activity._outside_encryption("/mnt/encrypted/Taxes/2021/return.pdf", "", "")
    assert p == "/mnt/encrypted/Taxes" and d == "inside an encrypted folder"
    p, t, d = file_activity._outside_encryption("/mnt/user/Family/a.txt", "/mnt/encrypted/Taxes/b.txt", "moved")
    assert p == "/mnt/user/Family/a.txt" and t == "/mnt/encrypted/Taxes" and d == "inside an encrypted folder"
    assert file_activity._outside_encryption("/mnt/user/x", "/mnt/user/y", "renamed") == (
        "/mnt/user/x",
        "/mnt/user/y",
        "renamed",
    )


def test_the_index_never_walks_into_one():
    import inspect

    from backend.services import rag_engine_indexing

    assert rag_engine_indexing.in_encrypted("/mnt/encrypted/Taxes/a.pdf")
    assert not rag_engine_indexing.in_encrypted("/mnt/user/Family/a.pdf")
    assert rag_engine_indexing.left_out("/mnt/encrypted/Taxes/a.pdf")  # the walk asks left_out, which asks it

    class Entry:  # an ordinary folder name, so only the path can make the walk pass it by
        name = "2021"

        def is_dir(self, follow_symlinks=True):
            return True

    assert rag_engine_indexing.not_read("/mnt/encrypted/Taxes/2021", Entry())
    assert not rag_engine_indexing.not_read("/mnt/user/Family/2021", Entry())
    assert "not_read(child_path, entry)" in inspect.getsource(rag_engine_indexing)


# --- FM-1: media caches keep nothing of a file inside an open encrypted folder ----------------


@pytest.fixture
def enc(tmp_path, monkeypatch):
    """An open encrypted folder (ENCRYPTED_ROOT moved into tmp) holding film.mkv and photo.jpg,
    an ordinary folder beside it, and a data folder of its own."""
    from backend import config

    base = os.path.realpath(tmp_path)
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", os.path.join(base, "encrypted"))
    monkeypatch.setattr(config, "DATA_DIR", os.path.join(base, "data"))
    inside = os.path.join(base, "encrypted", "Taxes", "2021")
    plain = os.path.join(base, "share")
    for folder in (inside, plain, config.DATA_DIR):
        os.makedirs(folder)
    for folder in (inside, plain):
        with open(os.path.join(folder, "film.mkv"), "wb") as f:
            f.write(bytes(i % 251 for i in range(200_000)))
    return {"inside": inside, "plain": plain, "data": config.DATA_DIR}


def _files_under(folder):
    return [os.path.join(r, n) for r, _d, names in os.walk(folder) for n in names]


def test_the_shared_helper_knows_an_encrypted_folder(enc):
    from backend.encrypted_places import inside_encrypted

    assert inside_encrypted(os.path.join(enc["inside"], "film.mkv"))
    assert not inside_encrypted(os.path.join(enc["plain"], "film.mkv"))
    assert not inside_encrypted(fsutil.ENCRYPTED_ROOT)  # the root itself holds no file


def test_seek_previews_are_never_made_inside(enc, monkeypatch):
    from backend.services import media_info, trickplay

    film = os.path.join(enc["inside"], "film.mkv")
    probed = []
    monkeypatch.setattr(media_info, "probe", lambda p: probed.append(p) or {})
    assert trickplay.offered(film) is False
    assert trickplay.queue(film) is False and film not in trickplay._queued
    assert trickplay.make(film, asleep=lambda p: False) is False and probed == []
    assert trickplay.offered(os.path.join(enc["plain"], "film.mkv"))
    assert _files_under(enc["data"]) == []


def test_the_seek_preview_route_says_none_for_a_film_inside(enc, monkeypatch):
    from backend.api.files import media_player
    from backend.services import trickplay

    film = os.path.join(enc["inside"], "film.mkv")
    monkeypatch.setattr(media_player, "_video_file", lambda path, principal: path)
    monkeypatch.setattr(trickplay, "queue", lambda p: pytest.fail("never asked for"))
    assert media_player.fs_trickplay(film, principal=None) == {"vtt_url": None}


def test_a_subtitle_track_inside_is_read_each_time_and_kept_nowhere(enc, monkeypatch):
    from backend.services import subtitles

    reads = []
    track = {"cues": [[1.0, 2.0, "0,0,Default,,0,0,0,,Hello"]], "header": ""}
    monkeypatch.setattr(subtitles, "_read_track", lambda p, i: reads.append(p) or track)
    film = os.path.join(enc["inside"], "film.mkv")
    assert subtitles.track(film, 3) == track and subtitles.track(film, 3) == track
    assert len(reads) == 2 and not os.path.exists(subtitles.cache_dir())
    plain = os.path.join(enc["plain"], "film.mkv")
    subtitles.track(plain, 3)
    subtitles.track(plain, 3)
    assert len(reads) == 3 and len(os.listdir(subtitles.cache_dir())) == 1  # outside: read once, kept


def test_no_hls_session_and_no_kept_copy_inside(enc, monkeypatch):
    from backend.services import hls, media_info, video_compat, video_pipeline

    film = os.path.join(enc["inside"], "film.mkv")
    monkeypatch.setattr(media_info, "probe", lambda p: {"video": {"codec": "h264"}, "duration": 60.0})
    with pytest.raises(ValueError):
        hls.create(film, "ann", video_pipeline.options())
    assert not hls.offered(film) and not video_compat.keeps(film)
    with pytest.raises(ValueError):
        video_compat.convert_file(film, "full")
    assert video_compat.prepare(film, "full", 30.0) is False
    assert _files_under(enc["data"]) == []


def test_hls_folders_left_by_a_restart_are_cleared_and_live_ones_stay(enc, monkeypatch):
    from backend.services import hls, media_info, video_pipeline

    monkeypatch.setattr(media_info, "probe", lambda p: {"video": {"codec": "h264"}, "duration": 60.0})
    monkeypatch.setattr(hls, "_start_sweeper", lambda: None)
    assert hls.clear_leftovers() == 0  # no folder yet
    live = hls.create(os.path.join(enc["plain"], "film.mkv"), "ann", video_pipeline.options())
    try:
        old = os.path.join(hls.cache_dir(), "from-before-the-restart")
        os.makedirs(old)
        with open(os.path.join(old, "0.ts"), "wb") as f:
            f.write(b"segment")
        with open(os.path.join(hls.cache_dir(), "stray.txt"), "w") as f:
            f.write("not a folder")
        assert hls.clear_leftovers() == 1
        assert not os.path.exists(old) and os.path.isdir(live.dir)
    finally:
        hls.close(live.id, "ann")


def test_the_player_is_told_to_stream_a_film_inside_live(enc, monkeypatch):
    from backend.api.files import preview

    film = os.path.join(enc["inside"], "film.mkv")
    monkeypatch.setattr(preview, "_video_target", lambda path, principal: path)
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        preview.fs_video_converted(film, principal=None)
    assert e.value.status_code == 409
    assert _files_under(enc["data"]) == []


def test_turning_a_photo_inside_keeps_no_undo_copy(enc):
    from backend.services import photo_rotate
    from tests import photo_samples as ps

    photo = os.path.join(enc["inside"], "photo.jpg")
    with open(photo, "wb") as f:
        f.write(ps.jpeg(orientation=1))
    assert photo_rotate.stash(photo, os.stat(photo)) is None
    from backend.api.files import photos

    out = photos._rotate(photo, 1, None, "ann")
    assert out["undo"] is None and out["orientation"]["value"] == 6
    assert _files_under(enc["data"]) == []


def test_watch_progress_inside_keeps_only_the_folder(enc):
    from backend.services import watch_progress

    film = os.path.join(enc["inside"], "film.mkv")
    folder = os.path.join(fsutil.ENCRYPTED_ROOT, "Taxes")
    out = watch_progress.put("ann", film, 120.0, 3600.0)
    assert out["path"] == film  # the answer names the file; the database does not
    assert [p["path"] for p in watch_progress.places("ann")] == []
    assert watch_progress.recent_unfinished("ann", lambda p: True) == []
    conn = watch_progress._conn()
    try:
        assert [r["path"] for r in conn.execute("SELECT path FROM progress")] == [folder]
    finally:
        conn.close()
    found = watch_progress.get("ann", film)  # resuming still works: known by its content
    assert found["position"] == 120.0 and found["path"] == film
    plain = os.path.join(enc["plain"], "film.mkv")
    with open(plain, "ab") as f:
        f.write(b"other")  # another fingerprint
    watch_progress.put("ann", plain, 60.0, 3600.0)
    assert [p["path"] for p in watch_progress.places("ann")] == [plain]
