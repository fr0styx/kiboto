"""filescv-c: the Files Settings controls the board drew and the app lacked. Household: who may make
links, Files' own switch for search inside files with Choose folders, the largest upload and how long
an unfinished upload waits. For me: pictures "Always" (a thumbnail may wake its drive) and the rest of
the person's choices, each starting as Files was before."""

import os
import secrets
import shutil
import time
from unittest.mock import patch

import pytest

from backend.api.auth import FilesView, MyPreferences
from backend.api.files import content_index, preview, search, share_links, uploads
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import content_search as cs
from backend.services import files_settings, upload_sessions


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.config.DATA_DIR", str(tmp_path))
    return tmp_path


def _person(name="sam", role="share_user", scopes=("shares:read", "shares:user_write")):
    return AuthenticatedPrincipal(username=name, role_id=role, scopes=list(scopes), is_admin=False)


def _admin():
    return AuthenticatedPrincipal(username="admin", role_id="superadmin", scopes=["*"], is_admin=True)


# --- the household's new values --------------------------------------------------------------


def test_the_new_household_values_are_kept_and_others_refused(data):
    out = files_settings.save(
        {
            "links": {"who": "everyone"},
            "uploads": {"max_file_gb": 20, "unfinished_days": 7},
            "search": {"inside": False},
        }
    )
    assert out["links"]["who"] == "everyone" and out["uploads"] == {"max_file_gb": 20, "unfinished_days": 7}
    assert out["search"] == {"inside": False} and files_settings.load() == out
    for bad in (
        {"links": {"who": "kids"}},
        {"uploads": {"max_file_gb": 3}},
        {"uploads": {"unfinished_days": True}},
        {"search": {"inside": "yes"}},
        {"search": {"colour": 1}},
    ):
        with pytest.raises(files_settings.Refused):
            files_settings.save(bad)
    (data / files_settings.FILE).write_text('{"links": {"who": "x"}, "uploads": {"max_file_gb": 7}, "search": []}')
    now = files_settings.load()
    assert now["links"]["who"] == "adults" and now["uploads"]["max_file_gb"] == 0 and now["search"]["inside"] is None


def test_upload_limits_follow_the_household(data):
    assert files_settings.upload_cap_bytes() is None  # no limit of its own, as before
    assert upload_sessions.ttl_s() == upload_sessions.TTL_S == 3 * 86400
    files_settings.save({"uploads": {"max_file_gb": 1, "unfinished_days": 1}})
    assert files_settings.upload_cap_bytes() == 1024**3
    assert upload_sessions.ttl_s() == 86400
    uploads._largest_file(1024**3)  # at the limit: taken
    with pytest.raises(ApiError) as err:
        uploads._largest_file(1024**3 + 1)
    assert err.value.status_code == 413


def test_search_inside_follows_kib_until_chosen(data):
    assert files_settings.search_inside(True) is True and files_settings.search_inside(False) is False
    files_settings.save({"search": {"inside": False}})
    assert files_settings.search_inside(True) is False
    files_settings.save({"search": {"inside": True}})
    assert files_settings.search_inside(False) is True


def test_the_route_offers_and_takes_the_new_values(client, auth_headers, data, monkeypatch):
    monkeypatch.setattr(cs, "watched_folders", lambda: (["/mnt/user/family"], []))
    body = client.get("/api/fs/settings", headers=auth_headers).json()
    assert body["choices"]["link_who"] == ["admins", "adults", "everyone"]
    assert body["choices"]["max_file_gb"][0] == 0 and body["choices"]["unfinished_days"] == [1, 3, 7, 14]
    assert body["links"]["who"] == "adults" and body["uploads"]["max_file_gb"] == 0
    assert body["uploads"]["unfinished_days"] == 3 and isinstance(body["uploads"]["server_gb"], int)
    assert body["search"] == {"inside": None, "on": True}  # Kib reads a folder: on, as before
    r = client.put(
        "/api/fs/settings",
        headers=auth_headers,
        json={"links": {"who": "admins"}, "uploads": {"max_file_gb": 5}, "search": {"inside": False}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["links"]["who"] == "admins" and r.json()["uploads"]["max_file_gb"] == 5
    assert r.json()["search"] == {"inside": False, "on": False}
    assert client.put("/api/fs/settings", headers=auth_headers, json={"links": {"who": "kids"}}).status_code == 422


# --- who may make links ----------------------------------------------------------------------


def test_who_may_make_links(data):
    sam, admin = _person(), _admin()
    assert share_links._link_needs_write(sam, "download") is True  # adults: where they can change files
    files_settings.save({"links": {"who": "everyone"}})
    assert share_links._link_needs_write(sam, "download") is False  # also where they can only look
    assert share_links._link_needs_write(sam, "upload") is True  # a link that takes files in still needs write
    files_settings.save({"links": {"who": "admins"}})
    with pytest.raises(ApiError) as err:
        share_links._link_needs_write(sam, "download")
    assert err.value.status_code == 403 and err.value.error == "share_link_admins"
    assert share_links._link_needs_write(admin, "download") is True


def test_an_administrator_still_makes_links_when_only_administrators_may(
    client, auth_headers, data, tmp_path, monkeypatch
):
    from backend.api import fs as fs_api

    pool = tmp_path / "pool"
    (pool / "Docs").mkdir(parents=True)
    (pool / "Docs" / "a.txt").write_text("x")
    for mod in (fs_api, fs_api.common, fs_api.share_links):
        monkeypatch.setattr(mod, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr("backend.config.POOL_PATH", str(pool))
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "links.json"))
    files_settings.save({"links": {"who": "admins"}})
    r = client.post("/api/fs/share-links", headers=auth_headers, json={"path": str(pool / "Docs" / "a.txt")})
    assert r.status_code == 200, r.text


# --- an upload over the household's largest file ----------------------------------------------


@pytest.fixture
def updir(paths):
    d = os.path.join(paths["pool"], "cap-" + secrets.token_hex(3))
    os.makedirs(d)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_an_upload_over_the_largest_file_is_refused_before_it_starts(client, auth_headers, data, updir):
    files_settings.save({"uploads": {"max_file_gb": 1}})
    body = {"destination_dir": updir, "filename": "big.bin", "total_size": 1024**3 + 1}
    r = client.post("/api/fs/upload/init", json=body, headers=auth_headers)
    assert r.status_code == 413 and r.json()["error"] == "file_too_large"
    before = time.time()
    small = client.post("/api/fs/upload/init", json={**body, "total_size": 10}, headers=auth_headers)
    after = time.time()
    assert small.status_code == 200, small.text
    # bracketed by the clock read before and after the request, so a busy machine cannot make it differ
    assert before + 3 * 86400 <= small.json()["expires_at"] <= after + 3 * 86400


# --- pictures "Always" may wake a drive -------------------------------------------------------


def test_a_picture_wakes_a_drive_only_when_the_person_chose_always(client, auth_headers, paths, monkeypatch):
    target = os.path.join(paths["pool"], "notes-" + secrets.token_hex(3) + ".txt")
    with open(target, "w") as f:
        f.write("x")
    try:
        monkeypatch.setattr(preview, "_drive_asleep", lambda _p: True)
        url = f"/api/fs/preview/image?path={target}&thumb=1"
        assert client.get(url, headers=auth_headers).status_code == 409  # never woken by default
        assert client.get(url + "&wake=1", headers=auth_headers).status_code == 415  # read: a text has no picture
    finally:
        os.remove(target)
    assert FilesView().thumbs == "awake" and FilesView(thumbs="always").thumbs == "always"


def test_the_persons_new_choices_start_as_files_was():
    v = FilesView()
    assert (v.photo_grid, v.endings, v.dates, v.thumb_max_mb) == (True, True, "relative", 0)
    assert (v.folder_sizes, v.warn_ending, v.drag_other) == ("size", True, "copy")
    with pytest.raises(ValueError):
        FilesView(thumb_max_mb=7)
    with pytest.raises(ValueError):
        FilesView(drag_other="throw")


def test_photo_grid_and_the_ending_warning_start_on_and_an_explicit_off_stays_off():
    # a person with nothing saved gets both on, as the board draws them
    saved = MyPreferences(files={"view": "list"}).model_dump()["files"]
    assert (saved["photo_grid"], saved["warn_ending"]) == (True, True)
    nothing = MyPreferences(files={}).files
    assert nothing is not None and (nothing.photo_grid, nothing.warn_ending) == (True, True)
    # a person who turned them off keeps them off
    off = MyPreferences(files={"photo_grid": False, "warn_ending": False}).files
    assert off is not None and (off.photo_grid, off.warn_ending) == (False, False)


# --- search inside files: the switch and Choose folders ---------------------------------------


@pytest.fixture
def kib(monkeypatch):
    calls = []
    state = {"watched": ["/mnt/user/Photos"]}

    def fake_change(action, path):
        calls.append((action, path))
        if action == "remove":
            state["watched"] = [w for w in state["watched"] if w != path]
        elif path not in state["watched"]:
            state["watched"].append(path)
        return False

    from backend import places
    from backend.services import share_access

    monkeypatch.setattr(cs, "change_folder", fake_change)
    monkeypatch.setattr(cs, "watched_folders", lambda: (list(state["watched"]), []))
    monkeypatch.setattr(places, "homes_root", lambda: "/mnt/user/homes")
    shares = [
        {"name": "Photos", "path": "/mnt/user/Photos"},
        {"name": "documents", "path": "/mnt/user/documents"},
        {"name": "homes", "path": "/mnt/user/homes"},
        {"name": "Elsewhere", "path": "/srv/elsewhere"},
    ]
    monkeypatch.setattr(share_access, "known_shares", lambda: shares)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", ["/mnt/user"]):
        yield calls, state


def test_choose_folders_lists_the_shared_folders_and_takes_one_off(client, auth_headers, kib):
    calls, state = kib
    got = client.get("/api/fs/content-index", headers=auth_headers).json()
    assert got["folders"] == [
        {"name": "documents", "path": "/mnt/user/documents", "reads": False},
        {"name": "Photos", "path": "/mnt/user/Photos", "reads": True},
    ]  # everyone's own folders and folders outside storage are not on the list
    r = client.delete("/api/fs/content-index?path=/mnt/user/Photos/", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert calls == [("remove", "/mnt/user/Photos")] and state["watched"] == []
    assert client.delete("/api/fs/content-index?path=/srv/elsewhere", headers=auth_headers).status_code == 403
    assert content_index._shared_folders([], []) and not content_index._state(None, _person())["folders"]


def test_search_reads_inside_files_only_while_the_household_lets_it(data, monkeypatch):
    monkeypatch.setattr(cs, "watched_folders", lambda: (["/mnt/user/family"], []))
    asked = []
    monkeypatch.setattr(
        cs, "search", lambda roots, q, p: (asked.append(q) or [{"path": "/mnt/user/family/a.txt"}], "ready")
    )
    monkeypatch.setattr(cs, "encrypted_in", lambda roots, p: False)
    merged, extra = search._with_text(["/mnt/user/family"], "boiler", [], _admin(), "/mnt/user/family")
    assert extra["text_index"]["state"] == "ready" and len(merged) == 1 and asked == ["boiler"]
    files_settings.save({"search": {"inside": False}})
    merged, extra = search._with_text(["/mnt/user/family"], "boiler", [], _admin(), "/mnt/user/family")
    assert merged == [] and extra["text_index"]["state"] == "none" and extra["text_index"]["covered"] is False
    assert asked == ["boiler"]  # the index was not read
