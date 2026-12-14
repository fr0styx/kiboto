"""File Explorer rights (Files audit, 9 Dec): a person clears only their own finished transfers,
leaves Delete for good to an administrator (bincv-a), the folder list and transfer stream
need a files scope, a shared file's download counts once however many pieces a player asks for,
and one file over 20 GB can be uploaded in pieces."""

import os
import shutil
from unittest.mock import patch

import pytest

import backend.api.fs as fs_mod
from backend import config
from backend.api.files import operations, share_links, uploads
from backend.services import upload_sessions
from backend.services.fs_transfer import TransferTask, TransferTaskStatus, transfer_manager

ROLES = {
    "share_user": ["shares:read", "shares:user_write", "system:view", "ai:knowledge:read"],
    "kid": ["shares:read", "shares:user_write"],
    "storage_admin": ["storage:*", "shares:*", "system:view"],
    "app_operator": ["containers:*", "logs:read"],  # no files scope at all (an API token's narrow scopes)
}


@pytest.fixture
def as_role(monkeypatch):
    def use(role, username=None):
        monkeypatch.setattr(
            "backend.auth.get_current_session",
            lambda tok: {
                "user_id": f"u_{username or role}",
                "username": username or role,
                "role_id": role,
                "scopes": ROLES[role],
            },
        )
        return {"Authorization": "Bearer x"}

    return use


def _task(task_id, owner, status):
    t = TransferTask(task_id, "copy", ["/nowhere/a"], "/nowhere/b")
    t.owner = owner
    t.status = status
    return t


@pytest.fixture
def two_peoples_tasks(monkeypatch):
    tasks = {
        "a-done": _task("a-done", "alice", TransferTaskStatus.COMPLETED),
        "a-failed": _task("a-failed", "alice", TransferTaskStatus.FAILED),
        "a-running": _task("a-running", "alice", TransferTaskStatus.RUNNING),
        "b-done": _task("b-done", "bob", TransferTaskStatus.COMPLETED),
    }
    monkeypatch.setattr(transfer_manager, "_tasks", tasks)
    monkeypatch.setattr(transfer_manager, "_history", [])
    monkeypatch.setattr(transfer_manager, "_persist", lambda: None)
    return tasks


def test_a_person_clears_only_their_own_finished_transfers(client, as_role, two_peoples_tasks):
    r = client.delete("/api/fs/transfers/completed", headers=as_role("share_user", "alice"))
    assert r.status_code == 200, r.text
    assert r.json()["cleared_count"] == 2
    assert sorted(two_peoples_tasks) == ["a-running", "b-done"]  # bob's finished one stays in his list


def test_a_files_admin_still_clears_everyones(client, as_role, two_peoples_tasks):
    r = client.delete("/api/fs/transfers/completed", headers=as_role("storage_admin", "sam"))
    assert r.status_code == 200, r.text
    assert r.json()["cleared_count"] == 3
    assert sorted(two_peoples_tasks) == ["a-running"]


def test_clear_completed_with_no_owner_is_everyones(two_peoples_tasks):
    assert transfer_manager.clear_completed_tasks(owner="bob") == 1
    assert transfer_manager.clear_completed_tasks() == 2


def test_folder_list_and_transfer_stream_need_a_files_scope(client, as_role):
    outsider = as_role("app_operator", "otto")
    assert client.get("/api/browse", params={"path": config.POOL_PATH}, headers=outsider).status_code == 403
    assert client.get("/api/fs/transfers/stream", headers=outsider).status_code == 403


def test_a_kid_still_lists_folders(client, as_role):
    r = client.get("/api/browse", params={"path": config.POOL_PATH}, headers=as_role("kid", "kai"))
    assert r.status_code != 403, r.text


@pytest.fixture
def bins(monkeypatch):
    """A shared folder's bin and a person's own private folder's bin, each holding one item."""
    shared = os.path.join(config.POOL_PATH, "sf_family", ".RecycleBin", "files")
    own = os.path.join(config.POOL_PATH, "homes", "alice", ".RecycleBin", "files")
    other = os.path.join(config.POOL_PATH, "homes", "bob", ".RecycleBin", "files")
    for d in (shared, own, other):
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "old.txt"), "w", encoding="utf-8") as f:
            f.write("deleted")
    # the person may write in the shared folder, as a family member with write access does
    monkeypatch.setattr(operations, "check_user_path_access", lambda *a, **_kw: None)
    yield {"shared": shared, "own": own, "other": other}
    for top in ("sf_family", os.path.join("homes", "alice"), os.path.join("homes", "bob")):
        shutil.rmtree(os.path.join(config.POOL_PATH, top), ignore_errors=True)


def test_a_family_member_cannot_delete_from_a_shared_bin_for_good(client, as_role, bins):
    item = os.path.join(bins["shared"], "old.txt")
    r = client.post("/api/fs/delete", json={"path": item}, headers=as_role("share_user", "alice"))
    assert r.status_code == 403, r.text
    assert r.json()["error"] == "bin_admin_only"
    assert os.path.exists(item)
    # nor another person's private folder's bin, should a check above ever let the path through
    item = os.path.join(bins["other"], "old.txt")
    r = client.post("/api/fs/delete", json={"path": item}, headers=as_role("share_user", "alice"))
    assert r.status_code == 403 and os.path.exists(item)


def test_only_an_admin_deletes_for_good_even_in_ones_own_bin(client, as_role, bins):
    """The owner's decision (bincv-a): Delete for good is for administrators only; a person puts
    their own items back, and the bin lets them go after its days."""
    own = os.path.join(bins["own"], "old.txt")
    r = client.post("/api/fs/delete", json={"path": own}, headers=as_role("share_user", "alice"))
    assert r.status_code == 403 and r.json()["error"] == "bin_admin_only", r.text
    assert os.path.exists(own)
    shared = os.path.join(bins["shared"], "old.txt")
    r = client.post("/api/fs/delete", json={"path": shared}, headers=as_role("storage_admin", "sam"))
    assert r.status_code == 200, r.text
    assert not os.path.exists(shared)


@pytest.fixture
def one_link(client, auth_headers, tmp_path, pool_tree):
    with (
        patch.object(fs_mod, "SHARE_LINKS_FILE", str(tmp_path / "shared_links.json")),
        patch.object(fs_mod, "ALLOWED_BROWSE_ROOTS", [str(pool_tree)]),
    ):
        path = os.path.join(pool_tree, "media", "readme.txt")
        res = client.post("/api/fs/share-links", json={"path": path, "max_downloads": 1}, headers=auth_headers)
        assert res.status_code == 200, res.text
        yield res.json()["token"]


def _count(token):
    return share_links._load_share_links()[token]["download_count"]


def test_a_players_pieces_count_as_one_download(client, one_link):
    first = client.get(f"/api/fs/shared/{one_link}", headers={"Range": "bytes=0-1"})
    assert first.status_code == 206, first.text
    for piece in ("bytes=2-3", "bytes=0-", "bytes=4-"):
        r = client.get(f"/api/fs/shared/{one_link}", headers={"Range": piece})
        assert r.status_code == 206, (piece, r.text)
    assert _count(one_link) == 1
    # a whole new download is counted, and this link allows one
    assert client.get(f"/api/fs/shared/{one_link}").status_code == 410
    assert _count(one_link) == 1


def test_a_piece_after_a_long_pause_or_from_elsewhere_is_a_new_download(client, one_link, monkeypatch):
    assert client.get(f"/api/fs/shared/{one_link}", headers={"Range": "bytes=0-1"}).status_code == 206
    key = next(iter(share_links._DOWNLOADS))
    share_links._DOWNLOADS[key] -= share_links.DOWNLOAD_IDLE_S + 1  # the player was left for over half an hour
    assert client.get(f"/api/fs/shared/{one_link}", headers={"Range": "bytes=2-"}).status_code == 410
    share_links._DOWNLOADS[key] += share_links.DOWNLOAD_IDLE_S + 1
    monkeypatch.setattr(share_links, "_get_client_ip", lambda request: "198.51.100.7")
    assert client.get(f"/api/fs/shared/{one_link}", headers={"Range": "bytes=2-"}).status_code == 410


def test_finished_downloads_are_forgotten_when_the_list_grows(monkeypatch):
    monkeypatch.setattr(share_links, "_DOWNLOADS", {(f"t{i}", "192.0.2.1"): 0.0 for i in range(2001)})
    share_links._DOWNLOADS[("live", "192.0.2.1")] = 10_000.0

    class _Req:
        headers = {"range": "bytes=5-"}

    assert share_links._download_going_on("live", "192.0.2.1", _Req(), 10_001.0)  # type: ignore[arg-type]
    assert list(share_links._DOWNLOADS) == [("live", "192.0.2.1")]


def test_one_file_over_20_gb_may_upload_in_pieces(monkeypatch):
    big = upload_sessions.MAX_STAGED + 5 * 1024**3
    monkeypatch.setattr(upload_sessions, "open_for", lambda owner: (0, 0))
    uploads._per_person_limits("someone", big)  # alone: the quota and free space decide
    monkeypatch.setattr(upload_sessions, "open_for", lambda owner: (1, 1024))
    with pytest.raises(Exception) as e:  # beside another unfinished one: the per-person cap holds
        uploads._per_person_limits("someone", big)
    assert getattr(e.value, "error", "") == "too_much_staged"
