"""D6: earlier versions of files AND folders, for everyone who may write where they land.

A person who is not an administrator restores a copy of a file or a folder in a shared folder they
can write: it lands beside the original under a free name and never overwrites anything. "Replace
current" in a shared folder stays the administrators'; in a person's own private folder it stays
theirs. A read-only share, a guest, a whole shared folder: no restore. Someone who is not an
administrator of files never sees a snapshot's name. A restore counts against the person's space and
the pool's last free gigabyte."""

import os
import shutil
import uuid
from collections import namedtuple

import pytest

from backend import places
from backend.api.files import browse, uploads
from backend.config import POOL_PATH
from backend.fsutil import move_dir_to_free_name
from backend.services import file_versions, share_access, shared_folders, user_spaces
from backend.users_db import create_user

PW = "GoodPass123!"
LEVELS = {"sam": "write", "kim": "write", "rae": "read", "gus": "read"}  # in the shared folder
ROLES = {"sam": "share_user", "kim": "kid", "rae": "share_user", "gus": "guest"}


def _write(path, text, mtime):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.utime(path, (mtime, mtime))


def _read(path):
    with open(path) as f:
        return f.read()


def _snapshotted(top):
    """`top` with docs/plan.txt and the folder docs/trip, and a ZFS-style snapshot of each as they
    were before."""
    _write(os.path.join(top, "docs", "plan.txt"), "plan today", 3000)
    _write(os.path.join(top, "docs", "trip", "day1.txt"), "day one, today", 3000)
    snap = os.path.join(top, ".zfs", "snapshot", "auto-20261201-0100")
    _write(os.path.join(snap, "docs", "plan.txt"), "plan last week", 1000)
    _write(os.path.join(snap, "docs", "trip", "day1.txt"), "day one, last week", 1000)
    _write(os.path.join(snap, "docs", "trip", "day2.txt"), "day two, last week", 1000)
    os.utime(snap, (1500, 1500))
    return top


@pytest.fixture
def place(monkeypatch):
    """A shared folder under the pool, and sam's private folder, both with snapshots."""
    mark = uuid.uuid4().hex[:6]
    top = os.path.realpath(os.path.join(POOL_PATH, f"vf-{mark}"))
    names = {who: f"{who}{mark}" for who in LEVELS}  # people of this test only: accounts outlive it
    share = _snapshotted(os.path.join(top, "Family"))
    homes = os.path.join(top, "homes")
    home = _snapshotted(os.path.join(homes, names["sam"]))
    who_is = {v: k for k, v in names.items()}

    def level_for(user, path):
        if path == home or path.startswith(home + os.sep):
            return "write" if user == names["sam"] else "none"
        if path == share or path.startswith(share + os.sep):
            return LEVELS.get(who_is.get(user, ""), "none")
        return "list" if share.startswith(path.rstrip("/") + "/") else "none"

    monkeypatch.setattr(share_access, "level_for", level_for)
    monkeypatch.setattr(places, "homes_roots", lambda resolve=True: [homes])
    monkeypatch.setattr(shared_folders, "in_a_shared_folder", lambda p: os.path.realpath(p).startswith(share))
    monkeypatch.setattr(browse, "folder_asleep", lambda p: False)
    yield {"share": share, "home": home, "names": names}
    shutil.rmtree(top, ignore_errors=True)


def _login(client, place, who):
    username = place["names"][who]
    create_user(username, username, PW, role_id=ROLES[who])
    r = client.post("/api/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _list(client, headers, path):
    r = client.get("/api/fs/versions", params={"path": path}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _restore(client, headers, path, version, overwrite=False):
    body = {"path": path, "version": version, "overwrite": overwrite}
    return client.post("/api/fs/versions/restore", json=body, headers=headers)


def test_an_adult_restores_a_copy_of_a_file_but_never_replaces_it(client, auth_headers, place):
    sam = _login(client, place, "sam")
    plan = os.path.join(place["share"], "docs", "plan.txt")
    listed = _list(client, sam, plan)
    assert listed["can_copy"] is True and listed["can_replace"] is False and listed["folder"] is False
    (v,) = listed["versions"]
    assert "auto-" not in v["id"] and "zfs" not in v["id"] and v["label"] == ""  # no snapshot names
    r = _restore(client, sam, plan, v["id"])
    assert r.status_code == 200, r.text
    assert _read(r.json()["path"]) == "plan last week" and _read(plan) == "plan today"
    refused = _restore(client, sam, plan, v["id"], overwrite=True)
    assert refused.status_code == 403 and "administrator" in refused.json()["detail"]
    assert _read(plan) == "plan today"
    admin = _list(client, auth_headers, plan)
    assert admin["can_replace"] is True and admin["versions"][0]["id"] == "zfs:auto-20261201-0100"
    r = _restore(client, auth_headers, plan, admin["versions"][0]["id"], overwrite=True)
    assert r.status_code == 200, r.text
    assert _read(plan) == "plan last week"


def test_a_folder_comes_back_beside_itself_whole_and_never_on_another_copy(client, auth_headers, place):
    sam = _login(client, place, "sam")
    trip = os.path.join(place["share"], "docs", "trip")
    assert client.get("/api/fs/versions/available", params={"path": trip}, headers=sam).json()["available"] is True
    listed = _list(client, sam, trip)
    assert listed["folder"] is True and listed["can_copy"] is True and listed["can_replace"] is False
    vid = listed["versions"][0]["id"]
    first = _restore(client, sam, trip, vid)
    assert first.status_code == 200, first.text
    copy = first.json()["path"]
    assert os.path.basename(copy).startswith("trip (version ")
    assert sorted(os.listdir(copy)) == ["day1.txt", "day2.txt"]
    assert _read(os.path.join(copy, "day1.txt")) == "day one, last week"
    assert os.listdir(trip) == ["day1.txt"]  # the folder itself is as it was
    second = _restore(client, sam, trip, vid)
    assert second.status_code == 200 and second.json()["path"] == f"{copy} (2)"
    assert not [n for n in os.listdir(os.path.dirname(trip)) if n.startswith(".kiboto-restore-")]
    assert _restore(client, sam, trip, vid, overwrite=True).status_code == 403
    assert os.listdir(trip) == ["day1.txt"]
    r = _restore(client, auth_headers, trip, vid, overwrite=True)
    assert r.status_code == 200, r.text
    assert sorted(os.listdir(trip)) == ["day1.txt", "day2.txt"]
    dl = client.get("/api/fs/versions/download", params={"path": trip, "version": vid}, headers=auth_headers)
    assert dl.status_code == 400


def test_read_only_people_and_guests_restore_nothing(client, place):
    trip = os.path.join(place["share"], "docs", "trip")
    plan = os.path.join(place["share"], "docs", "plan.txt")
    for name in ("rae", "gus"):
        who = _login(client, place, name)
        listed = _list(client, who, plan)
        assert listed["can_copy"] is False and listed["can_replace"] is False, name
        assert _restore(client, who, plan, listed["versions"][0]["id"]).status_code == 403, name
        assert client.get("/api/fs/versions/available", params={"path": trip}, headers=who).json() == {
            "available": False,
            "count": 0,
            "state": "ok",
        }
    assert sorted(os.listdir(os.path.dirname(plan))) == ["plan.txt", "trip"]


def test_a_kid_copies_where_they_may_write_and_replaces_nothing(client, place):
    kim = _login(client, place, "kim")
    trip = os.path.join(place["share"], "docs", "trip")
    vid = _list(client, kim, trip)["versions"][0]["id"]
    assert _restore(client, kim, trip, vid).status_code == 200
    assert _restore(client, kim, trip, vid, overwrite=True).status_code == 403


def test_the_own_private_folder_keeps_both_actions_for_its_owner(client, place):
    sam = _login(client, place, "sam")
    plan = os.path.join(place["home"], "docs", "plan.txt")
    trip = os.path.join(place["home"], "docs", "trip")
    for item in (plan, trip):
        listed = _list(client, sam, item)
        assert listed["can_copy"] is True and listed["can_replace"] is True, item
        assert _restore(client, sam, item, listed["versions"][0]["id"], overwrite=True).status_code == 200, item
    assert _read(plan) == "plan last week"
    assert sorted(os.listdir(trip)) == ["day1.txt", "day2.txt"]


def test_a_whole_shared_or_private_folder_is_not_restored_here(client, auth_headers, place):
    sam = _login(client, place, "sam")
    for who, folder in ((auth_headers, place["share"]), (sam, place["home"])):
        assert (
            client.get("/api/fs/versions/available", params={"path": folder}, headers=who).json()["available"] is False
        )
        assert _restore(client, who, folder, "zfs:auto-20261201-0100").status_code == 403
        assert _restore(client, who, folder, "zfs:auto-20261201-0100", overwrite=True).status_code == 403
    assert sorted(os.listdir(os.path.dirname(place["share"]))) == ["Family", "homes"]


def test_a_restore_counts_against_the_persons_space_and_the_last_free_gigabyte(client, place, monkeypatch):
    sam = _login(client, place, "sam")
    trip = os.path.join(place["home"], "docs", "trip")
    vid = _list(client, sam, trip)["versions"][0]["id"]
    asked = []
    real_check = user_spaces.check_upload

    def full(username, target, incoming, key=""):
        asked.append((username, incoming))
        raise user_spaces.QuotaExceeded(10, 10, incoming)

    monkeypatch.setattr(user_spaces, "check_upload", full)
    r = _restore(client, sam, trip, vid)
    assert r.status_code == 507 and r.json()["error"] == "over_quota"
    assert asked == [(place["names"]["sam"], len("day one, last week") + len("day two, last week"))]
    monkeypatch.setattr(user_spaces, "check_upload", real_check)
    monkeypatch.setattr(uploads.shutil, "disk_usage", lambda p: namedtuple("du", "total used free")(1, 1, 10))
    r = _restore(client, sam, trip, vid)
    assert r.status_code == 507 and r.json()["error"] == "disk_full"
    assert sorted(os.listdir(os.path.dirname(trip))) == ["plan.txt", "trip"]  # nothing was written


def test_a_copy_of_a_file_takes_the_next_free_name(tmp_path, monkeypatch):
    live = tmp_path / "docs"
    live.mkdir()
    (live / "plan.txt").write_text("today")
    old = tmp_path / "old.txt"
    old.write_text("before")
    os.utime(old, (1000, 1000))
    monkeypatch.setattr(file_versions, "_find", lambda p, v, folder, **_kw: {"path": str(old), "created": 1000})
    monkeypatch.setattr("backend.services.path_access.ALLOWED_BROWSE_ROOTS", [str(tmp_path)])
    first = file_versions.restore_version(str(live / "plan.txt"), "v1")
    second = file_versions.restore_version(str(live / "plan.txt"), "v1")
    stem = first[: -len(".txt")]
    assert second == f"{stem} (2).txt" and _read(first) == "before" and _read(second) == "before"


def test_a_folder_name_is_claimed_before_the_copy_moves_onto_it(tmp_path):
    (tmp_path / "trip (version x)").mkdir()
    (tmp_path / "trip (version x)" / "theirs.txt").write_text("someone's")
    built = tmp_path / "built"
    built.mkdir()
    (built / "day1.txt").write_text("mine")
    dest = move_dir_to_free_name(str(built), str(tmp_path), "trip (version x)")
    assert dest == str(tmp_path / "trip (version x) (2)")
    assert os.listdir(dest) == ["day1.txt"] and os.listdir(tmp_path / "trip (version x)") == ["theirs.txt"]
    again = tmp_path / "again"
    again.mkdir()
    assert move_dir_to_free_name(str(again), str(tmp_path), "trip (version x)", tries=2) is None
    assert again.is_dir()  # nothing was moved, no claim is left
    assert sorted(os.listdir(tmp_path)) == ["again", "trip (version x)", "trip (version x) (2)"]
