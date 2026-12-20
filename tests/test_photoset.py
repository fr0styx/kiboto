"""Photo settings (For me and Household), the Folders view, which app shows each folder, the
extra kinds of photo, folders photos arrive in, and album links' default end."""

import json
import os

import pytest

from backend.services import (
    install_defaults,
    media_folders,
    photo_folders,
    photo_library,
    photo_settings,
    rag_engine_indexing,
    rag_text,
    sleep_wait,
)
from tests.test_photos_app import _login, _paths, _person, family, lib, places, private_is_hidden  # noqa: F401 (fixtures)

SYSTEM = None
REAL_ADD = photo_folders._add  # tests/conftest.py stands in for it in every test


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    """Each test starts with no settings written."""
    monkeypatch.setattr(photo_settings, "_prefs_file", lambda: str(tmp_path / "photo_prefs.json"))
    monkeypatch.setattr(photo_settings, "_house_file", lambda: str(tmp_path / "photo_household.json"))
    monkeypatch.setattr(media_folders, "_file", lambda: str(tmp_path / "media_folder_apps.json"))
    yield tmp_path


@pytest.fixture
def watched(lib, monkeypatch):
    """Kib reads the photos folder (and nothing else)."""
    engine, root = lib
    monkeypatch.setattr(engine, "get_config", lambda: {"watched_paths": [str(root)], "enabled": True})
    return engine, root


# ---------- For me ----------


def test_a_persons_settings_start_from_the_defaults_and_keep_only_known_values():
    p = photo_settings.prefs("ann")
    assert p["start"] == "timeline" and p["order"] == "newest" and p["group"] == "day"
    assert p["link_days"] == 30 and p["link_password"] is False and p["people"] is True
    saved = photo_settings.save_prefs(
        "Ann",
        {
            "start": "folders",
            "group": "month",
            "order": "sideways",  # not a choice: stays
            "link_days": 7,
            "skip_dates": ["12-25", "12-25", "13-01", "x", 5],
            "hidden_people": [3, 3, -1, True, "7"],
            "map_detail": "fine",
            "my_uploads": "no",
        },
    )
    assert saved["start"] == "folders" and saved["group"] == "month" and saved["order"] == "newest"
    assert saved["link_days"] == 7 and saved["skip_dates"] == ["12-25"] and saved["hidden_people"] == [3]
    assert saved["my_uploads"] is True and photo_settings.cell(saved) == 0.5
    assert photo_settings.prefs("ann") == saved  # names are kept in lower case
    assert photo_settings.save_prefs("ann", {"link_days": 0})["link_days"] == 0
    assert photo_settings.save_prefs("ann", {"link_days": 9})["link_days"] == 0  # 9 is no choice
    assert photo_settings.save_prefs("ann", {"link_days": True})["link_days"] == 0
    photo_settings.forget_person("ANN")
    assert photo_settings.prefs("ann") == photo_settings.DEFAULTS
    photo_settings.forget_person("nobody")  # nothing to forget: nothing written
    assert photo_settings.clean_prefs("junk") == photo_settings.DEFAULTS


# ---------- the household ----------


def test_folders_are_added_by_themselves_on_a_new_install_only(files, monkeypatch):
    assert photo_settings.household() == {
        "raw": False,
        "jxl": True,  # a new install's too (test_jxl_default)
        "immich": False,
        "auto_add": True,
        "develop": False,
        "develop_cache_mb": 2048,
    }
    assert photo_settings.mark_added("/mnt/user/Photos/") is True
    assert photo_settings.mark_added("/mnt/user/Photos") is False  # once only
    assert photo_settings.mark_added("") is False
    os.remove(files / "photo_household.json")
    photo_settings.keep_auto_add_off()  # an install set up before keeps adding none
    assert photo_settings.household()["auto_add"] is False
    photo_settings.save_household({"auto_add": True})
    photo_settings.keep_auto_add_off()  # an administrator's choice is never changed by it
    assert photo_settings.household()["auto_add"] is True
    photo_settings.save_household({"auto_add": False})
    assert photo_settings.mark_added("/mnt/user/Other") is False
    assert photo_settings.save_household({"auto_add": True, "raw": "yes"})["auto_add"] is True


def test_the_install_step_marks_an_earlier_install_only(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(install_defaults, "STEPS", {"photos_auto_add": install_defaults.STEPS["photos_auto_add"]})
    install_defaults.apply_once(existing_install=False)
    assert install_defaults.apply_steps() == ["photos_auto_add"]
    assert photo_settings.household()["auto_add"] is True  # a new install: on
    os.remove(install_defaults._marker())
    install_defaults.apply_once(existing_install=True)
    assert install_defaults.apply_steps() == ["photos_auto_add"]
    assert photo_settings.household()["auto_add"] is False  # an earlier install: off
    assert install_defaults.apply_steps() == []  # once


def test_auto_add_puts_the_folder_on_the_list_once(monkeypatch):
    from backend.services import content_search

    added = []

    def change(action, path, **_kw):
        if path.endswith("refused"):
            raise content_search.FolderRefused("no")
        added.append((action, path))
        return False

    monkeypatch.setattr(content_search, "change_folder", change)
    monkeypatch.setattr(photo_folders, "_add", REAL_ADD)
    assert photo_folders.auto_add("/mnt/user/homes/sam/Phone uploads") is True
    assert photo_folders.auto_add("/mnt/user/homes/sam/Phone uploads") is False
    assert photo_folders.auto_add("/mnt/user/refused") is False
    assert added == [("add", "/mnt/user/homes/sam/Phone uploads")]
    photo_settings.save_household({"auto_add": False})
    assert photo_folders.auto_add("/mnt/user/Imports") is False and len(added) == 1


def test_auto_add_skips_forgotten_folders_and_tries_a_failed_add_again(monkeypatch):
    """FM-22: a folder an administrator told Kib to forget (or one inside it) is never put back, and
    one whose add failed is not marked done, so the next visit tries again."""
    from backend.services import content_search

    monkeypatch.setattr(content_search, "excluded", lambda p: p.startswith("/mnt/user/homes/ben"))
    tries = []
    monkeypatch.setattr(photo_folders, "_add", lambda p: tries.append(p) or len(tries) > 1)
    assert photo_folders.auto_add("/mnt/user/homes/ben/Phone uploads") is False and tries == []
    assert photo_folders.auto_add("/mnt/user/homes/ivy/Phone uploads") is False  # the add failed
    assert photo_folders.auto_add("/mnt/user/homes/ivy/Phone uploads") is True  # tried again
    assert photo_folders.auto_add("/mnt/user/homes/ivy/Phone uploads") is False and len(tries) == 2


def test_a_folder_leaving_kibs_list_loses_its_app_tick(monkeypatch):
    from backend.services import content_search

    class Rag:
        cfg = {
            "watched_paths": ["/mnt/user/Clips", "/mnt/user/homes/sam/Phone uploads"],
            "excluded_paths": ["/mnt/user/Old"],
        }

        def get_config(self):
            return self.cfg

        def update_config(self, changes):
            self.cfg = {**self.cfg, **changes}
            return self.cfg

        def remove_deferred_path(self, path):
            return None

    rag = Rag()
    monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", lambda: rag)
    media_folders.set_apps("/mnt/user/Clips", "photos")
    media_folders.set_apps("/mnt/user/homes/sam/Phone uploads", "videos")
    content_search.change_folder("remove", "/mnt/user/Clips")
    content_search.forget_home("/mnt/user/homes/sam")
    left = media_folders.table()
    assert "/mnt/user/Clips" not in left and "/mnt/user/homes/sam/Phone uploads" not in left
    assert content_search.excluded("/mnt/user/Old/a") and not content_search.excluded("/mnt/user/Older")


# ---------- one list, an app tick per folder ----------


def test_every_folder_shows_in_both_apps_until_ticked_otherwise():
    assert media_folders.apps_of("/mnt/user/Photos") == "both"
    assert media_folders.shows_in("/mnt/user/Photos", "photos") and media_folders.shows_in("/mnt/user/Photos", "videos")
    media_folders.set_apps("/mnt/user/Films/", "videos")
    assert media_folders.apps_of("/mnt/user/Films") == "videos"
    assert media_folders.left_out("photos") == ["/mnt/user/Films"] and media_folders.left_out("videos") == []
    media_folders.set_apps("/mnt/user/Films", "both")
    left = media_folders.table()
    assert "/mnt/user/Clips" not in left and "/mnt/user/homes/sam/Phone uploads" not in left
    with pytest.raises(ValueError):
        media_folders.set_apps("/mnt/user/Films", "music")
    with pytest.raises(ValueError):
        media_folders.set_apps("", "photos")
    media_folders.set_apps("/mnt/user/Scans", "photos")
    media_folders.forget("/mnt/user/Scans/")
    left = media_folders.table()
    assert "/mnt/user/Clips" not in left and "/mnt/user/homes/sam/Phone uploads" not in left


def test_a_folder_for_videos_only_leaves_photos(lib):
    _engine, root = lib
    media_folders.set_apps(str(root / "secret"), "videos")
    assert str(root / "secret" / "diary.jpg") not in _paths(photo_library.timeline(SYSTEM))
    assert photo_library.timeline(SYSTEM)["total"] == 4
    assert photo_library.search(SYSTEM, "diary")["total"] == 0


def test_my_phone_uploads_can_stay_out_of_my_photos(lib, monkeypatch):
    _engine, root = lib
    monkeypatch.setattr(photo_settings, "uploads_folder", lambda who: str(root / "kid"))
    ann = _person("ann")
    monkeypatch.setattr(type(_engine), "_build_rbac_clause", staticmethod(lambda p, a="f": ("1=1", [])))
    monkeypatch.setattr(type(_engine), "_post_rbac_checker", staticmethod(lambda p: lambda path: True))
    assert photo_library.timeline(ann)["total"] == 5
    photo_settings.save_prefs("ann", {"my_uploads": False})
    assert photo_library.timeline(ann)["total"] == 4
    assert photo_library.timeline(_person("ben"))["total"] == 5  # only her own choice


def test_uploads_folder_is_in_the_persons_home(monkeypatch):
    from backend import places as places_mod
    from backend import users_db

    monkeypatch.setattr(users_db, "get_user_by_username", lambda name: {"home_directory": "/h/sam"})
    assert photo_settings.uploads_folder("sam") == "/h/sam/Phone uploads"
    monkeypatch.setattr(users_db, "get_user_by_username", lambda name: None)
    monkeypatch.setattr(places_mod, "homes_root", lambda: "/mnt/user/homes")
    assert photo_settings.uploads_folder("sam") == "/mnt/user/homes/sam/Phone uploads"


# ---------- grouping and order ----------


def test_the_timeline_by_month_or_year_and_oldest_first(lib):
    by_month = photo_library.timeline(SYSTEM, group="month")
    assert by_month["group"] == "month" and by_month["days"][0]["date"] == "2023-06"
    by_year = photo_library.timeline(SYSTEM, group="year", oldest=True)
    assert [d["date"] for d in by_year["days"]] == ["2019", "2020", "2021", "2023"]
    assert photo_library.timeline(SYSTEM, group="decade")["group"] == "day"
    years = photo_library.years(SYSTEM)
    assert [(y["year"], y["count"]) for y in years] == [(2023, 2), (2021, 1), (2020, 1), (2019, 1)]
    assert all(y["cover"]["thumb"] and y["cover"]["file_id"] for y in years) and "asleep" not in years[0]


# ---------- the kinds of photo Kib reads ----------


def test_heif_and_avif_are_read_raw_and_jpeg_xl_only_when_turned_on(monkeypatch):
    from backend.services import photo_formats

    assert {".heif", ".avif", ".heic", ".dng"} <= rag_text.IMAGE_EXTENSIONS
    assert ".cr3" not in rag_engine_indexing.image_extensions()
    photo_settings.save_household({"raw": True, "jxl": True})
    monkeypatch.setattr(photo_settings, "read_json_cached", lambda path, default=None: photo_settings._house_raw())
    monkeypatch.setattr(photo_formats, "jxl_decoder", lambda: False)  # not in the image today
    exts = rag_engine_indexing.image_extensions()
    assert {".cr3", ".nef", ".raf"} <= exts and ".jxl" not in exts
    monkeypatch.setattr(photo_formats, "jxl_decoder", lambda: True)
    assert ".jxl" in photo_settings.extra_image_exts()
    photo_settings.save_household({"raw": False, "jxl": False})
    assert photo_settings.extra_image_exts() == frozenset()
    monkeypatch.setattr(photo_settings, "read_json_cached", lambda path, default=None: ["junk"])
    assert photo_settings.extra_image_exts() == frozenset()


def test_a_raw_file_is_read_through_its_preview(monkeypatch, tmp_path):
    from backend.services import raw_preview

    monkeypatch.setattr(raw_preview, "preview_file", lambda path, limit, **_kw: (b"JPEG", 1))
    assert rag_engine_indexing.photo_source("/p/a.CR3") == b"JPEG"
    assert rag_engine_indexing.photo_source("/p/a.dng") == "/p/a.dng"
    assert rag_engine_indexing.photo_source("/p/a.jpg") == "/p/a.jpg"
    monkeypatch.setattr(raw_preview, "preview_file", lambda path, limit, **_kw: None)
    with pytest.raises(ValueError):
        rag_engine_indexing.photo_source("/p/a.nef")


# ---------- the Folders view ----------


def test_the_folders_view_from_the_index_alone(watched, monkeypatch):
    _engine, root = watched
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    top = photo_folders.folder(SYSTEM)
    assert top["crumbs"] == [] and [f["path"] for f in top["folders"]] == [str(root)]
    assert top["folders"][0]["count"] == 5 and top["folders"][0]["cover"]["thumb"]
    inside = photo_folders.folder(SYSTEM, str(root))
    assert [f["name"] for f in inside["folders"]] == ["kid", "secret"]
    assert inside["total"] == 3 and inside["state"] == "ready" and inside["found"] == 5
    assert inside["crumbs"] == [{"name": root.name, "path": str(root)}]
    kid = photo_folders.folder(SYSTEM, str(root / "kid"))
    assert kid["crumbs"][-1] == {"name": "kid", "path": str(root / "kid")} and kid["total"] == 1
    assert kid["days"][0]["items"][0]["file_id"]  # the small copy Kib keeps: a tile on a sleeping drive
    with pytest.raises(photo_folders.NotAPhotoFolder):
        photo_folders.folder(SYSTEM, "/mnt/user/elsewhere")
    media_folders.set_apps(str(root), "videos")
    assert photo_folders.folder(SYSTEM)["folders"] == []


def test_a_folder_on_a_sleeping_drive_or_still_being_read(watched, monkeypatch):
    from backend.services import rag_engine

    _engine, root = watched
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: True)
    asleep = photo_folders.folder(SYSTEM, str(root))
    assert asleep["state"] == "asleep" and asleep["days"][0]["items"][0]["asleep"] is True
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)

    class Kib:
        def __init__(self, state, queue=()):
            self.state, self.queue = state, list(queue)

        def get_sync_progress(self):
            return {"state": self.state, "current_path": str(root / "kid"), "indexed_files": 12}

        def get_deferred_queue(self):
            return [{"path": p} for p in self.queue]

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Kib("running"))
    reading = photo_folders.folder(SYSTEM, str(root))
    assert reading["state"] == "scanning" and reading["found"] == 5
    assert photo_folders.indexing(SYSTEM)["state"] == "reading"
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Kib("idle", [str(root)]))
    assert photo_folders.folder(SYSTEM, str(root))["state"] == "waiting"
    assert photo_folders.indexing(SYSTEM) | {"finished_at": None} == {
        "state": "waiting",
        "files": 12,
        "waiting": 1,
        "photos": 5,
        "finished_at": None,
        "sharper": 0,  # this stand-in Kib has no index to count in
    }
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)
    assert photo_folders.folder(SYSTEM, str(root))["state"] == "ready"
    assert photo_folders.indexing(SYSTEM)["state"] == "idle"


def test_scan_now_wakes_no_drive(watched, monkeypatch):
    from backend.services import rag_engine, rag_standby
    from backend.settings import test_mode

    engine, root = watched
    calls = []
    monkeypatch.setattr(engine, "enqueue_deferred_path", lambda path, **kw: calls.append(("wait", path)))
    monkeypatch.setattr(
        engine,
        "start_background_sync",
        lambda paths, **kw: calls.append(("read", paths, kw["respect_standby"], kw["force_wake"])) or {},
    )
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: engine)
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: True)
    assert photo_folders.scan_now(SYSTEM) == {"reading": [], "waiting": [str(root)], "started": False}
    assert calls == [("wait", str(root))]
    calls.clear()
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda *a, **k: False)
    assert test_mode()
    assert photo_folders.scan_now(SYSTEM)["started"] is False and calls == []  # never in tests
    monkeypatch.setattr("backend.settings.test_mode", lambda: False)
    assert photo_folders.scan_now(SYSTEM)["started"] is True
    assert calls == [("read", [str(root)], True, False)]


# ---------- the routes ----------


def test_the_settings_routes(client, auth_headers, watched, monkeypatch):
    _engine, root = watched
    got = client.get("/api/photos/settings", headers=auth_headers).json()
    assert got["is_admin"] and got["me"]["start"] == "timeline" and got["immich"] == {"on": False, "connected": False}
    house = got["household"]
    assert house["auto_add"] is True and house["raw"] is False and "jxl_decoder" in house
    assert [(f["path"], f["apps"], f["count"], f["state"]) for f in house["folders"]] == [(str(root), "both", 5, "ok")]
    assert house["folders"][0]["last_read"] and house["indexing"]["photos"] == 5
    me = client.put("/api/photos/settings/me", json={"album_sort": "name"}, headers=auth_headers).json()
    assert me["me"]["album_sort"] == "name"
    me = client.put("/api/photos/settings/me", json={"group": "year", "link_days": 7}, headers=auth_headers).json()
    assert me["me"]["group"] == "year" and me["me"]["link_days"] == 7
    assert client.get("/api/photos/timeline", headers=auth_headers).json()["group"] == "year"
    assert client.get("/api/photos/overview", headers=auth_headers).json()["prefs"]["link_days"] == 7
    changed = client.put("/api/photos/settings/household", json={"raw": True}, headers=auth_headers).json()
    assert changed["raw"] is True and changed["folders"]
    scan = client.post("/api/photos/settings/scan", headers=auth_headers).json()
    assert scan["started"] is False and "indexing" in scan

    kid = _login(client, "psetkid", "kid")
    mine = client.get("/api/photos/settings", headers=kid).json()
    assert mine["household"] is None and mine["is_admin"] is False
    assert client.put("/api/photos/settings/me", json={"map": False}, headers=kid).json()["me"]["map"] is False
    assert client.put("/api/photos/settings/household", json={"raw": False}, headers=kid).status_code == 403
    assert client.post("/api/photos/settings/scan", headers=kid).status_code == 403


def test_the_folder_shown_last_is_kept_with_the_person(client, auth_headers):
    """Folders remembers its folder in the person's own settings, so any device opens there."""
    assert photo_settings.prefs("ann")["folder"] == ""
    assert photo_settings.save_prefs("ann", {"folder": "/mnt/user/Photos/2024"})["folder"] == "/mnt/user/Photos/2024"
    for bad in ("relative/path", "/x\x00y", "/" + "a" * 5000, 7, None):
        assert photo_settings.save_prefs("ann", {"folder": bad})["folder"] == "/mnt/user/Photos/2024"
    assert photo_settings.save_prefs("ann", {"folder": ""})["folder"] == ""
    assert "folder" not in photo_settings._all_prefs()["ann"]  # the default is not written
    put = client.put("/api/photos/settings/me", json={"folder": "/mnt/user/Photos/Trips"}, headers=auth_headers)
    assert put.status_code == 200 and put.json()["me"]["folder"] == "/mnt/user/Photos/Trips"
    assert (
        client.get("/api/photos/overview", headers=auth_headers).json()["prefs"]["folder"] == "/mnt/user/Photos/Trips"
    )


def test_the_folders_route_and_memories(client, auth_headers, watched, monkeypatch):
    _engine, root = watched
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda *a, **k: False)
    top = client.get("/api/photos/folders", headers=auth_headers).json()
    assert top["folders"][0]["path"] == str(root)
    inside = client.get("/api/photos/folders", params={"path": str(root)}, headers=auth_headers).json()
    assert inside["total"] == 3
    gone = client.get("/api/photos/folders", params={"path": "/mnt/user/x"}, headers=auth_headers)
    assert gone.status_code == 404 and gone.json()["error"] == "not_a_photo_folder"

    client.put(
        "/api/photos/settings/me",
        json={"skip_dates": ["06-01"], "year_albums": True, "map_detail": "coarse"},
        headers=auth_headers,
    )
    otd = client.get("/api/photos/on-this-day", params={"date": "2024-06-01"}, headers=auth_headers).json()
    assert (
        otd["skipped"] is True
        and otd["years"] == []
        and (otd["year_albums"][0]["year"], otd["year_albums"][0]["count"]) == (2023, 2)
    )
    client.put("/api/photos/settings/me", json={"skip_dates": [], "on_this_day": False}, headers=auth_headers)
    assert client.get("/api/photos/on-this-day", params={"date": "2024-06-01"}, headers=auth_headers).json()["skipped"]
    assert client.get("/api/photos/map", headers=auth_headers).json()["cell"] == 5.0
    key = client.get("/api/photos/map", headers=auth_headers).json()["points"][0]["key"]
    assert client.get("/api/photos/album", params={"kind": "cell", "key": key}, headers=auth_headers).json()["total"]


def test_search_shows_immich_only_with_the_household_switch(client, auth_headers, watched, monkeypatch):
    from backend.services import immich_photos

    monkeypatch.setattr(immich_photos, "smart_search", lambda who, q, limit=24: [{"id": "a1", "source": "immich"}])
    assert "immich" not in client.get("/api/photos/search", params={"q": "rome"}, headers=auth_headers).json()
    client.put("/api/photos/settings/household", json={"immich": True}, headers=auth_headers)
    found = client.get("/api/photos/search", params={"q": "rome"}, headers=auth_headers).json()
    assert found["immich"] == [{"id": "a1", "source": "immich"}] and found["total"] == 2


def test_the_shared_list_route_carries_each_folders_apps(client, auth_headers, tmp_path, monkeypatch):
    from backend.services import rag_engine

    cfg = {"watched_paths": [], "excluded_paths": []}

    class Kib:
        def get_config(self):
            return dict(cfg)

        def update_config(self, upd):
            cfg.update(upd)
            return dict(cfg)

        def discover_available_folders(self):
            return []

        def remove_deferred_path(self, p):
            return None

        def get_deferred_queue(self):
            return []

        def get_sync_progress(self):
            return {}

    from backend.api import media

    monkeypatch.setattr(media, "get_rag_engine", lambda: Kib())
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: Kib())
    monkeypatch.setattr(media, "_validate_media_path", lambda p, principal, must_exist=False: os.path.normpath(p))
    monkeypatch.setattr(media, "_unforget", lambda rag, c, vp: vp)
    monkeypatch.setattr(media, "is_backing_disk_in_standby", lambda *a, **k: False)
    added = client.post(
        "/api/ai/folders", json={"action": "add", "path": "/mnt/user/Films", "apps": "videos"}, headers=auth_headers
    ).json()
    assert added["folder_apps"] == {"/mnt/user/Films": "videos"}
    ticked = client.post(
        "/api/ai/folders", json={"action": "apps", "path": "/mnt/user/Films", "apps": "both"}, headers=auth_headers
    ).json()
    assert ticked["folder_apps"] == {}
    bad = client.post(
        "/api/ai/folders", json={"action": "apps", "path": "/mnt/user/x", "apps": "photos"}, headers=auth_headers
    )
    assert bad.status_code == 400
    client.post(
        "/api/ai/folders", json={"action": "apps", "path": "/mnt/user/Films", "apps": "photos"}, headers=auth_headers
    )
    client.post("/api/ai/folders", json={"action": "remove", "path": "/mnt/user/Films"}, headers=auth_headers)
    assert media_folders.table() == {}  # off the list: its tick goes too


def test_a_new_album_link_ends_after_the_households_default(client, auth_headers, lib, monkeypatch):
    """As a Files link (A11-QA-1): the household's default end, 7 days unless Files' Settings says
    otherwise; the Photos page sends the person's own choice (30 days unless they chose)."""
    from backend import config

    _engine, root = lib
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [os.path.realpath(root)])
    aid = client.post("/api/photos/shared-albums", json={"title": "Trip"}, headers=auth_headers).json()["id"]
    client.post(
        f"/api/photos/shared-albums/{aid}/photos", json={"paths": [str(root / "rome.jpg")]}, headers=auth_headers
    )
    from types import SimpleNamespace

    from backend.api import photos_app

    monkeypatch.setattr(photos_app, "time", SimpleNamespace(time=lambda: 1_800_000_000.0))  # a fixed now
    link = client.post(f"/api/photos/shared-albums/{aid}/link", json={}, headers=auth_headers).json()
    assert link["has_password"] is False
    assert link["expires_at"] == 1_800_000_000.0 + 7 * 86400


def test_an_install_set_up_after_b11_keeps_adding_no_folders_on_the_upgrade(tmp_path, monkeypatch):
    """FM-4: only the start that made users.db is a new install; a later start with the step missing
    is an install set up before it (marker existing: false, users.db there)."""
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(install_defaults, "STEPS", {"photos_auto_add": install_defaults.STEPS["photos_auto_add"]})
    install_defaults.apply_once(existing_install=False)
    with open(install_defaults._marker(), "w", encoding="utf-8") as f:
        json.dump({"existing": False, "at": 1.0, "steps": ["ai_search"]}, f)
    assert install_defaults.apply_steps(existing_install=True) == ["photos_auto_add"]
    assert photo_settings.household()["auto_add"] is False
    assert install_defaults.apply_steps(existing_install=True) == []  # once


# ---------- Albums, Map and Photo settings as the boards draw them ----------


def test_a_year_without_a_small_picture_has_no_cover_and_says_whether_its_drive_sleeps(lib, monkeypatch):
    engine, _root = lib
    conn = engine._get_conn()
    conn.execute("UPDATE photo_assets SET thumb_webp = NULL WHERE file_name IN ('party.jpg', 'beach.jpg')")
    conn.commit()
    conn.close()
    from backend.services import rag_standby

    asked = []
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda folder, *a, **k: asked.append(folder) or True)
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda dev, **k: asked.append(dev) or True)
    years = {y["year"]: y for y in photo_library.years(SYSTEM)}
    assert years[2019]["cover"] is None and years[2019]["asleep"] is True
    assert years[2021]["cover"] is None and years[2021]["asleep"] is True
    assert years[2023]["cover"]["thumb"] and "asleep" not in years[2023]
    assert len(asked) == len(set(asked))  # one question per folder (the memo), and only for those without


def test_the_map_names_each_places_country_months_and_a_cover(lib):
    point = photo_library.map_points(SYSTEM)["points"][0]
    assert point["country"] == "Italy" and point["place"] == "Rome"
    assert point["months"] == ["2023-06"] and point["first"] == "2023-06"
    assert point["cover"]["thumb"] and point["cover"]["file_id"]
    # pins joined on the screen open as one: the keys, comma-joined (and capped)
    joined = ",".join([point["key"], "0:0", "bad"] + ["1:1"] * 100)
    assert photo_library.album(SYSTEM, "cell", joined)["total"] == 2


def test_album_cards_carry_their_newest_photos_and_when_one_was_last_added(family, private_is_hidden):
    from backend.services import photo_albums

    _engine, root = family
    ann = _person("ann")
    aid = photo_albums.create(ann, "Trip", [], [])["id"]
    empty = photo_albums.create(ann, "Empty", [], [])["id"]
    photo_albums.add(aid, ann, [str(root / "beach.jpg"), str(root / "rome.jpg"), str(root / "kid" / "party.jpg")])
    cards = {a["id"]: a for a in photo_albums.mine(ann)}
    trip = cards[aid]
    assert len(trip["covers"]) == photo_albums.MOSAIC and trip["cover_id"] == trip["covers"][0]["file_id"]
    assert trip["newest"] and trip["added_at"] >= trip["created_at"]
    assert cards[empty]["covers"] == [] and cards[empty]["cover_id"] is None and cards[empty]["newest"] is None
    assert cards[empty]["added_at"] == cards[empty]["created_at"]


def test_album_cards_show_a_live_link_to_their_maker_only(monkeypatch):
    from backend.api import photos_app
    from backend.api.files import share_links

    links = {
        "t1": {"kind": "album", "album_id": "a", "created_at": 1, "expires_at": 500, "has_password": False},
        "t2": {"kind": "album", "album_id": "a", "created_at": 2, "expires_at": None, "has_password": True},
        "t3": {"kind": "album", "album_id": "b", "created_at": 3, "expires_at": 50},  # ended
        "t4": {"kind": "file", "album_id": "a", "created_at": 9},
        "t5": {"kind": "album", "album_id": "c", "created_at": 1, "created_by": "gone"},  # stopped
    }
    monkeypatch.setattr(share_links, "_load_share_links", lambda: links)
    monkeypatch.setattr(share_links, "_stopped", lambda link, users=None: link.get("created_by") == "gone")
    cards = [
        {"id": "a", "can_manage": True},
        {"id": "b", "can_manage": True},
        {"id": "c", "can_manage": True},
        {"id": "a2", "can_manage": False},
    ]
    out = {a["id"]: a["link"] for a in photos_app._with_links(cards, now=100)}
    assert out == {"a": {"expires_at": None, "password": True}, "b": None, "c": None, "a2": None}
    seen = []
    monkeypatch.setattr(share_links, "_load_share_links", lambda: seen.append(1) or {})
    assert photos_app._with_links([{"id": "x", "can_manage": False}], now=1)[0]["link"] is None
    assert seen == []  # nobody here may share: the links file is not read


def test_each_folder_says_its_state_from_the_index(watched, monkeypatch):
    from backend.services import rag_engine

    _engine, root = watched
    states = photo_folders.folder_states(SYSTEM, [str(root), str(root / "kid"), "/mnt/user/none"])
    assert states[str(root)]["count"] == 5 and states[str(root)]["state"] == "ok" and states[str(root)]["last_read"]
    assert states[str(root / "kid")]["count"] == 1
    assert states["/mnt/user/none"] == {"count": 0, "last_read": None, "state": "ok"}

    class Kib:
        def get_sync_progress(self):
            return {"state": "running", "current_path": str(root / "kid" / "party.jpg")}

        def get_deferred_queue(self):
            return [{"path": "/mnt/user/none"}, "junk"]

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Kib())
    states = photo_folders.folder_states(SYSTEM, [str(root / "kid"), "/mnt/user/none"])
    assert states[str(root / "kid")]["state"] == "reading" and states["/mnt/user/none"]["state"] == "waiting"


def test_the_album_order_is_kept_with_the_person():
    assert photo_settings.prefs("ann")["album_sort"] == "added"
    assert photo_settings.save_prefs("ann", {"album_sort": "newest"})["album_sort"] == "newest"
    assert photo_settings.save_prefs("ann", {"album_sort": "sideways"})["album_sort"] == "newest"
