"""One answer to "is this path inside an encrypted folder?" (backend/encrypted_places.py), and every
indexer asking it: Photos, Videos, Music, Kib, search, thumbnails and the other caches never read an
encrypted folder, open or locked, whether it opens below /mnt/encrypted or is a whole shared folder."""

import os
import pathlib
import re

import pytest

from backend import config, encrypted_places, fsutil

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def shares(tmp_path, monkeypatch):
    """Two shared folders: Secret registered as encrypted as a whole (as the ZFS engine will), Family
    not; and FEAT-13's root moved into tmp with Taxes open in it."""
    base = os.path.realpath(tmp_path)
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", os.path.join(base, "places.json"))
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", os.path.join(base, "encrypted"))
    pool = os.path.join(base, "pool")
    found = {
        "secret": os.path.join(pool, "Secret"),
        "family": os.path.join(pool, "Family"),
        "taxes": os.path.join(base, "encrypted", "Taxes"),
        "pool": pool,
        "base": base,
    }
    for k in ("secret", "family", "taxes"):
        os.makedirs(os.path.join(found[k], "Album"))
    encrypted_places.register(found["secret"], "zfs", "secret-1", ["sam"])
    return found


# --- the helper ---------------------------------------------------------------------------------


def test_both_kinds_of_place_are_known(shares):
    s, f, t = shares["secret"], shares["family"], shares["taxes"]
    for inside in (s, os.path.join(s, "Album", "a.jpg"), os.path.join(t, "Album", "b.jpg"), t):
        assert encrypted_places.inside_encrypted(inside), inside
        assert encrypted_places.inside_encrypted(inside, resolve=False), inside
    for outside in (f, os.path.join(f, "a.jpg"), shares["pool"], fsutil.ENCRYPTED_ROOT, s + "-old", "", "/"):
        assert not encrypted_places.inside_encrypted(outside), outside
    assert encrypted_places.place_of(os.path.join(s, "Album", "a.jpg")) == s
    assert encrypted_places.place_of(os.path.join(t, "Album"), resolve=False) == t
    assert encrypted_places.roots() == [fsutil.ENCRYPTED_ROOT + "/", s + "/"]
    assert encrypted_places.places()[s] == {"engine": "zfs", "id": "secret-1", "real": s, "people": ["sam"]}


def test_a_link_into_a_place_is_seen_through_unless_told_not_to_touch_the_disk(shares):
    link = os.path.join(shares["base"], "shortcut")
    os.symlink(shares["secret"], link)
    assert encrypted_places.inside_encrypted(os.path.join(link, "Album"))
    assert not encrypted_places.inside_encrypted(os.path.join(link, "Album"), resolve=False)


def test_a_place_registered_by_another_name_is_known_by_both(shares):
    alias = os.path.join(shares["base"], "alias")
    os.symlink(shares["family"], alias)
    encrypted_places.register(alias, "gocryptfs", "fam")
    assert encrypted_places.inside_encrypted(os.path.join(shares["family"], "x"), resolve=False)
    assert encrypted_places.inside_encrypted(os.path.join(alias, "x"), resolve=False)


def test_registering_checks_what_it_is_given(shares):
    for path, engine, ident in (
        ("relative/x", "zfs", "a"),
        ("/", "zfs", "a"),
        (os.path.dirname(fsutil.ENCRYPTED_ROOT), "zfs", "a"),  # would swallow every FEAT-13 folder
        (shares["family"], "luks", "a"),
        (shares["family"], "zfs", "../x"),
        (shares["family"], "zfs", ""),
    ):
        with pytest.raises(ValueError):
            encrypted_places.register(path, engine, ident)
    with pytest.raises(KeyError):
        encrypted_places.set_people(shares["family"], ["sam"])


def test_people_unregistering_and_an_engines_whole_list(shares):
    s, f = shares["secret"], shares["family"]
    encrypted_places.set_people(s, ["sam", "kim"])
    encrypted_places.register(f, "gocryptfs", "fam")
    encrypted_places.sync_engine("zfs", {s: "secret-1", os.path.join(shares["pool"], "New"): "new-1"})
    got = encrypted_places.places()
    assert got[s]["people"] == ["sam", "kim"]  # kept for a folder that stays
    assert got[f]["engine"] == "gocryptfs"  # another engine's are left alone
    assert got[os.path.join(shares["pool"], "New")]["people"] is None
    encrypted_places.sync_engine("zfs", {})
    assert list(encrypted_places.places()) == [f]
    assert encrypted_places.unregister(f) and not encrypted_places.unregister(f)
    assert not encrypted_places.inside_encrypted(os.path.join(f, "x"))


def test_a_damaged_or_missing_register_means_only_feat13s_root(shares):
    with open(encrypted_places.PLACES_FILE, "w") as fh:
        fh.write('{"places": {"relative": {}, "/ok": "not a dict"}}')
    fsutil.clear_json_cache()
    assert encrypted_places.places() == {}
    assert encrypted_places.inside_encrypted(os.path.join(shares["taxes"], "x"))


# --- the ratchet: nobody compares a path with the encrypted roots by hand -------------------------

RAW = re.compile(r"ENCRYPTED_ROOT|/mnt/encrypted|\b(?:ei|encrypted_index)\.ROOT\b")
# the mechanics of FEAT-13's own mount points (mounting, the guard in resolve_within) and the helper
ALLOWED = {
    "backend/encrypted_places.py": 3,
    "backend/fsutil.py": 8,
    "backend/services/encrypted_index.py": 2,
    "backend/services/encrypted_folders.py": 5,
}


def test_encrypted_folders_are_found_through_the_helper_only():
    over = []
    for path in sorted((ROOT / "backend").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        n = len(RAW.findall(path.read_text(encoding="utf-8")))
        if n > ALLOWED.get(rel, 0):
            over.append(f"{rel}: {n} (allowed {ALLOWED.get(rel, 0)})")
    assert not over, (
        "Ask backend.encrypted_places.inside_encrypted() / place_of() / roots() instead of comparing "
        "paths with the encrypted roots: " + ", ".join(over)
    )


def test_the_ratchet_sees_a_raw_check():
    assert RAW.search('if path.startswith(ENCRYPTED_ROOT + "/"):')
    assert RAW.search("p.startswith('/mnt/encrypted/')")
    assert RAW.search("real.startswith(ei.ROOT)")
    assert not RAW.search("inside_encrypted(path)")


# --- every indexer and cache asks it ------------------------------------------------------------


def _inside_and_out(shares, name="a.jpg"):
    return os.path.join(shares["secret"], "Album", name), os.path.join(shares["family"], "Album", name)


def test_kib_never_walks_into_a_registered_folder(shares):
    from backend.services import rag_engine_indexing as rag

    inside, outside = _inside_and_out(shares, "a.pdf")
    assert rag.left_out(inside) and not rag.left_out(outside)

    class Entry:
        name = "Album"

        def is_dir(self, follow_symlinks=True):
            return True

    assert rag.not_read(os.path.join(shares["secret"], "Album"), Entry())
    assert not rag.not_read(os.path.join(shares["family"], "Album"), Entry())


def test_videos_leave_out_a_registered_folder(shares):
    from backend.services import video_library

    inside, outside = _inside_and_out(shares, "film.mkv")
    assert video_library._left_out(inside) and not video_library._left_out(outside)


def test_music_never_reads_a_registered_folder(shares):
    from backend.services import music_library

    for folder in (shares["secret"], shares["family"]):
        with open(os.path.join(folder, "Album", "song.mp3"), "wb") as fh:
            fh.write(b"x")
    found = [p for p, _st, _c in music_library._walk(shares["pool"])]
    assert found == [os.path.join(shares["family"], "Album", "song.mp3")]
    assert list(music_library._walk(shares["secret"])) == []


def test_duplicates_never_read_a_registered_folder(shares):
    import threading

    from backend.services import dup_finder

    for folder in (shares["secret"], shares["family"]):
        for n in ("a.bin", "b.bin"):
            with open(os.path.join(folder, "Album", n), "wb") as fh:
                fh.write(b"y" * 5000)
    walked = dup_finder.walk([shares["pool"]], lambda p: True, lambda p: True, threading.Event(), min_size=1)
    paths = [f.path for files in walked.by_size.values() for f in files]
    assert paths and all(p.startswith(shares["family"]) for p in paths)


def test_a_photo_timeline_inside_is_read_and_never_kept(shares, monkeypatch):
    from backend.services import photo_index, photo_timeline

    monkeypatch.setattr(config, "DATA_DIR", os.path.join(shares["base"], "data"))
    monkeypatch.setattr(photo_index, "readable", lambda principal: lambda p: True)
    monkeypatch.setattr(photo_index, "folder_rows", lambda folder, recursive, principal: [])
    monkeypatch.setattr(photo_timeline, "start_scan", lambda *a: pytest.fail("a kept scan was started"))
    photo = os.path.join(shares["secret"], "Album", "a.jpg")
    with open(photo, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    got = photo_timeline.timeline(shares["secret"], True, None, 0, 10, asleep=False)
    assert got["state"] == "ready" and got["total"] == 1
    assert not os.path.exists(photo_timeline._cache_file(shares["secret"], True))


def test_thumbnails_of_a_registered_folder_are_made_and_never_kept(shares, monkeypatch):
    from backend.services import thumbs

    inside, _outside = _inside_and_out(shares)
    rendered, stored = [], []
    monkeypatch.setattr(thumbs, "render", lambda p, limit: rendered.append(p) or b"webp")
    monkeypatch.setattr(thumbs, "_store", lambda target, data: stored.append(target))
    assert thumbs.get(inside, 256) == b"webp" and rendered == [inside] and stored == []


@pytest.mark.parametrize(
    "check",
    [
        "backend.services.thumb_prefetch._encrypted",
        "backend.services.photo_screen.encrypted",
        "backend.services.media_art._encrypted",
        "backend.api.files.uploads._hidden_names",
        "backend.services.photo_thumb_redo._left_alone",
    ],
)
def test_each_cache_knows_a_registered_folder(shares, check):
    import importlib

    module, name = check.rsplit(".", 1)
    fn = getattr(importlib.import_module(module), name)
    inside, outside = _inside_and_out(shares)
    assert fn(inside) is True and fn(outside) is False


@pytest.mark.parametrize(
    "check",
    [
        "backend.services.trickplay.offered",
        "backend.services.hls.offered",
        "backend.services.video_compat.keeps",
    ],
)
def test_videos_inside_get_no_previews_streams_or_copies(shares, check):
    import importlib

    module, name = check.rsplit(".", 1)
    fn = getattr(importlib.import_module(module), name)
    inside, outside = _inside_and_out(shares, "film.mkv")
    assert fn(inside) is False and fn(outside) is True


def test_hdr_photos_inside_are_left_alone(shares, monkeypatch):
    from backend.services import photo_hdr, remote_guard

    monkeypatch.setattr(remote_guard, "under_remotes", lambda p: False)
    inside, outside = _inside_and_out(shares, "a.jpg")
    assert photo_hdr._left_alone(inside) and not photo_hdr._left_alone(outside)


def test_tvs_never_see_a_registered_folder(shares):
    from backend.services import dlna_content

    inside, outside = _inside_and_out(shares, "film.mkv")
    assert dlna_content.left_out(inside, private=lambda p: False)
    assert not dlna_content.left_out(outside, private=lambda p: False)


def test_the_activity_log_keeps_only_a_registered_folders_name(shares):
    from backend.services import file_activity

    inside, outside = _inside_and_out(shares, "plan.pdf")
    p, t, d = file_activity._outside_encryption(inside, outside, "copied")
    assert (p, t, d) == (shares["secret"], outside, "inside an encrypted folder")


def test_watch_progress_keeps_only_the_folder(shares):
    from backend.services import watch_progress

    inside, outside = _inside_and_out(shares, "film.mkv")
    assert watch_progress._kept_path(inside) == shares["secret"]
    assert watch_progress._kept_path(outside) == outside
    assert watch_progress._hidden(shares["secret"]) and not watch_progress._hidden(outside)


def test_files_bound_for_a_plain_cloud_are_flagged(shares, monkeypatch):
    from backend.services import remote_guard

    monkeypatch.setattr(remote_guard, "is_remote", lambda p: True)
    monkeypatch.setattr(remote_guard, "describe", lambda p: {"crypt": False})
    inside, outside = _inside_and_out(shares)
    assert remote_guard.leaves_encryption([outside, inside], "/mnt/remotes/drive")
    assert not remote_guard.leaves_encryption([outside], "/mnt/remotes/drive")


def test_content_search_says_when_a_folder_this_person_may_open_was_left_out(shares):
    from backend.services import content_search

    assert content_search.encrypted_in([shares["pool"]], type("P", (), {"username": "sam"})())
    assert not content_search.encrypted_in([shares["pool"]], type("P", (), {"username": "kim"})())


def test_an_offline_copy_of_a_film_inside_is_refused_by_name(shares, client, auth_headers, monkeypatch):
    from backend.api import videos_offline

    inside, _outside = _inside_and_out(shares, "film.mkv")
    monkeypatch.setattr(videos_offline, "_on", lambda: None)
    monkeypatch.setattr(videos_offline, "_film", lambda path, principal: path)
    r = client.post("/api/videos/offline", json={"path": inside}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "offline_encrypted"
