"""The 4 Dec review of the files and media fixes (R5-FILESMEDIA-2, -5, -8, -10): each test failed
before its fix."""

import logging
import os
import sqlite3
import time
import zipfile

import pytest

from backend import config, fsutil
from backend.services import backup_engine, encrypted_traces, fs_transfer, photo_albums, watch_progress


@pytest.fixture(autouse=True)
def _awake(monkeypatch):
    """No disk sleeps unless a test says so (on a Mac every temporary folder would count as asleep)."""
    monkeypatch.setattr(fs_transfer, "_disk_asleep", lambda path: False, raising=False)


def _files(folder, names):
    os.makedirs(folder, exist_ok=True)
    for name in names:
        with open(os.path.join(folder, name), "w") as f:
            f.write("x")


class _CountingScandir:
    """os.scandir that counts the entries it hands out (and still works as a context manager)."""

    def __init__(self, real):
        self.real = real
        self.handed = 0

    def __call__(self, path):
        outer = self
        it = self.real(path)

        class _It:
            def __iter__(self):
                for entry in it:
                    outer.handed += 1
                    yield entry

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                it.close()

        return _It()


# ---------- R5-2: the conflict check's merge listing ----------


def test_a_cloud_folder_is_never_read_to_list_what_a_merge_replaces(tmp_path, monkeypatch):
    from backend.services import remote_meta

    remotes = tmp_path / "remotes"
    monkeypatch.setattr(remote_meta, "remotes_root", lambda: str(remotes))
    cloud = remotes / "gdrive" / "Photos"
    _files(cloud, ["a.jpg"])
    share = tmp_path / "share"
    _files(share / "Photos", ["a.jpg"])

    def no_reading(path):
        raise AssertionError(f"read {path}")

    monkeypatch.setattr(os, "scandir", no_reading)
    maybe = {"files": [], "more": True}
    assert fs_transfer.merge_replaces(str(cloud), str(share / "Photos")) == maybe
    assert fs_transfer.merge_replaces(str(share / "Photos"), str(cloud)) == maybe
    res = fs_transfer.check_transfer_conflicts([str(cloud)], str(share))
    assert res["conflicts"][0]["replaced"] == maybe  # the dialog says "Merge may replace files …"


def test_a_huge_folder_is_read_as_it_comes_and_the_look_stops_at_the_budget(tmp_path, monkeypatch):
    src, dst = tmp_path / "s", tmp_path / "d"
    names = [f"IMG_{i:05}.jpg" for i in range(6000)]
    _files(src, names)
    os.makedirs(dst)
    counting = _CountingScandir(os.scandir)
    monkeypatch.setattr(os, "scandir", counting)
    got = fs_transfer.merge_replaces(str(src), str(dst))
    assert got == {"files": [], "more": True}
    assert counting.handed <= fs_transfer.MERGE_LOOK_MAX + 1  # not all 6000, and nothing sorted whole


def test_one_budget_for_every_clashing_folder_of_a_check(tmp_path, monkeypatch):
    monkeypatch.setattr(fs_transfer, "MERGE_LOOK_MAX", 20)
    src, dst = tmp_path / "s", tmp_path / "d"
    for folder in ("one", "two"):
        names = [f"{folder}{i:02}.txt" for i in range(15)]
        _files(src / folder, names)
        _files(dst / folder, names)
    res = fs_transfer.check_transfer_conflicts([str(src / "one"), str(src / "two")], str(dst))
    first, second = (c["replaced"] for c in res["conflicts"])
    assert len(first["files"]) == 15 and first["more"] is False
    assert len(second["files"]) == 5 and second["more"] is True  # what was left of the 20


def test_the_look_stops_when_its_time_is_up(tmp_path, monkeypatch):
    monkeypatch.setattr(fs_transfer, "MERGE_LOOK_S", 0.0)
    _files(tmp_path / "s", ["a.txt"])
    _files(tmp_path / "d", ["a.txt"])
    assert fs_transfer.merge_replaces(str(tmp_path / "s"), str(tmp_path / "d")) == {"files": [], "more": True}


def test_a_sleeping_disk_is_not_woken_to_list_a_merge(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(fs_transfer, "_disk_asleep", lambda path: asked.append(path) or "d" in os.path.basename(path))
    src, dst = tmp_path / "s" / "Photos", tmp_path / "d" / "Photos"
    _files(src, ["a.jpg"])
    _files(dst, ["a.jpg"])
    _files(tmp_path / "s" / "Music", ["b.mp3"])
    _files(tmp_path / "d" / "Music", ["b.mp3"])

    def no_reading(path):
        raise AssertionError(f"read {path}")

    monkeypatch.setattr(os, "scandir", no_reading)
    res = fs_transfer.check_transfer_conflicts([str(src), str(tmp_path / "s" / "Music")], str(tmp_path / "d"))
    assert [c["replaced"] for c in res["conflicts"]] == [{"files": [], "more": True}] * 2
    assert sorted(set(asked)) == [str(tmp_path / "d"), str(tmp_path / "s")]  # each disk asked once per check


def test_a_disk_whose_sleep_cant_be_told_counts_as_asleep(monkeypatch):
    from backend.services import rag_standby

    monkeypatch.undo()  # the real helper, not the fixture's stub

    def broken(path):
        raise OSError("no smartctl")

    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", broken)
    assert fs_transfer._disk_asleep("/mnt/disk1/Photos") is True
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda path: False)
    assert fs_transfer._disk_asleep("/mnt/disk1/Photos") is False


# ---------- R5-5: names inside encrypted folders kept before the fix ----------


@pytest.fixture
def data(tmp_path, monkeypatch):
    base = os.path.realpath(tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", os.path.join(base, "data"))
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", os.path.join(base, "encrypted"))
    monkeypatch.setattr(encrypted_traces, "_done", [])
    os.makedirs(config.DATA_DIR)
    return base


def _seed_progress(rows):
    conn = watch_progress._conn()
    try:
        for user, fid, path in rows:
            conn.execute(
                "INSERT INTO progress (user, file_id, path, position, duration, finished, updated) "
                "VALUES (?, ?, ?, 600, 5400, 0, ?)",
                (user, fid, path, time.time()),
            )
        conn.commit()
    finally:
        conn.close()


def _paths():
    conn = sqlite3.connect(watch_progress.db_path())
    try:
        return dict(conn.execute("SELECT file_id, path FROM progress").fetchall())
    finally:
        conn.close()


def test_the_upgrade_forgets_names_inside_encrypted_folders_once(data, caplog):
    enc = fsutil.ENCRYPTED_ROOT
    _seed_progress(
        [
            ("ann", "c1:a", f"{enc}/Taxes/2021/Secret-Film-Name.mkv"),
            ("ann", "c1:b", f"{enc}/Taxes"),  # written by today's code: the folder only
            ("ben", "c1:c", "/mnt/user/Films/Open.mkv"),
        ]
    )
    caches = {}
    for name in encrypted_traces.CACHES:
        folder = os.path.join(config.DATA_DIR, "cache", name)
        os.makedirs(os.path.join(folder, "0" * 64))
        _files(folder, ["old-" + name])
        caches[name] = folder
    thumbs = os.path.join(config.DATA_DIR, "cache", "thumbs")
    _files(thumbs, ["kept.webp"])
    before = time.time() + 1  # everything above is from before this start
    later = os.path.join(caches["video"], "being-made.mp4.tmp")
    _files(caches["video"], ["being-made.mp4.tmp"])
    os.utime(later, (before + 5, before + 5))  # a copy being made now stays

    with caplog.at_level(logging.INFO):
        done = encrypted_traces.forget_once(before)
    assert done == {"places": 1, "cache_entries": 6}
    assert _paths() == {"c1:a": f"{enc}/Taxes", "c1:b": f"{enc}/Taxes", "c1:c": "/mnt/user/Films/Open.mkv"}
    for name, folder in caches.items():
        assert os.listdir(folder) == (["being-made.mp4.tmp"] if name == "video" else [])
    assert os.listdir(thumbs) == ["kept.webp"]
    said = " ".join(r.getMessage() for r in caplog.records)
    assert "1 watch places" in said and "6 cache entries" in said and "Secret-Film-Name" not in said
    for suffix in ("", "-wal"):  # the old name is gone from the database file's free pages too
        p = watch_progress.db_path() + suffix
        if os.path.exists(p):
            with open(p, "rb") as f:
                assert b"Secret-Film-Name" not in f.read()

    assert encrypted_traces.forget_once(before) is None  # the marker says it ran
    encrypted_traces._done.clear()
    assert encrypted_traces.forget_once(before) is None
    os.remove(os.path.join(config.DATA_DIR, encrypted_traces.MARKER))
    encrypted_traces._done.clear()
    assert encrypted_traces.forget_once(before) == {"places": 0, "cache_entries": 0}  # safe to run twice


def test_no_database_yet_and_the_caches_are_the_modules_own(data):
    from backend.services import subtitles, trickplay, video_compat

    assert watch_progress.forget_encrypted_names() == 0
    assert not os.path.exists(watch_progress.db_path())
    assert encrypted_traces.cache_dirs() == [trickplay.cache_dir(), subtitles.cache_dir(), video_compat.cache_dir()]


def test_a_locked_database_is_tried_again_at_the_next_sweep(data, monkeypatch):
    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(watch_progress, "forget_encrypted_names", locked)
    assert encrypted_traces.forget_once(time.time()) is None
    assert not os.path.exists(os.path.join(config.DATA_DIR, encrypted_traces.MARKER))
    assert encrypted_traces._done == []


def test_the_media_sweep_runs_it(monkeypatch):
    from backend.services import hls, photo_rotate, scheduler

    ran = []
    monkeypatch.setattr(photo_rotate, "sweep", lambda now: None)
    monkeypatch.setattr(hls, "clear_leftovers", lambda: None)
    monkeypatch.setattr(encrypted_traces, "forget_once", lambda: ran.append(True))
    scheduler._run_media_sweep(time.time())
    assert ran == [True]


# ---------- R5-8: an album link says how many photos it shows ----------


def test_an_album_link_says_how_many_photos_it_shows_and_refuses_none(monkeypatch):
    from backend.auth import AuthenticatedPrincipal

    ann = AuthenticatedPrincipal({"user_id": "1", "username": "ann", "role_id": "share_user", "scopes": []})
    album = {"id": "a1", "items": [{"path": f"/p/{i}.jpg"} for i in range(5)]}
    seen = []
    monkeypatch.setattr(photo_albums, "link_paths", lambda link: seen.append(link) or ["/p/0.jpg", "/p/3.jpg"])
    assert photo_albums.link_reach(album, ann) == {"count": 2, "album_count": 5}
    assert seen == [{"created_by": "ann", "album_id": "a1"}]  # what the link will be made with
    monkeypatch.setattr(photo_albums, "link_paths", lambda link: [])
    with pytest.raises(photo_albums.Refused) as e:
        photo_albums.link_reach(album, ann)
    assert e.value.status == 400 and e.value.code == "album_link_empty"


# ---------- R5-10: own wallpapers never push a settings backup past the restore's file limit ----------


def test_own_wallpapers_fill_only_the_room_the_restore_takes(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(data_dir))
    _files(data_dir / "stacks", [f"app{i:03}.yml" for i in range(900)])
    _files(data_dir / "wallpapers" / ".people" / "ann", [f"w{i:03}.jpg" for i in range(200)])
    stream = backup_engine.generate_backup_zip_stream()
    with zipfile.ZipFile(stream) as z:
        names = z.namelist()
    assert len(names) == backup_engine.MAX_MEMBER_COUNT  # the restore takes it (it refuses more)
    assert sum(n.startswith("stacks/") for n in names) == 900  # the settings are all there
    assert sum(n.startswith("wallpapers/.people/") for n in names) == backup_engine.MAX_MEMBER_COUNT - 901
    stream.seek(0)
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(tmp_path / "restored"))
    assert backup_engine.restore_backup_archive(stream, snapshot=False, staged=True)["restored"] == 999
