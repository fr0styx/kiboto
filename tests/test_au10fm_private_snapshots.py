"""A snapshot of a private folder is that private folder: an administrator gives their own password
for it in Files and search too, on btrfs (<pool>/@snapshots/homes.<person>@...) and ZFS
(<dataset>/.zfs/snapshot/<snap>/...) alike (FM-2)."""

import os
import shutil

import pytest

from backend import config
from backend.auth import AuthenticatedPrincipal, get_current_session
from backend.services import private_pass
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def snap():
    if not get_user_by_username("ps_cal"):
        create_user("ps_cal", "Cal", "Cal-Pass-123!", role_id="share_user")
    os.makedirs(os.path.join(config.POOL_PATH, "homes", "ps_cal"), exist_ok=True)
    snap = os.path.join(config.POOL_PATH, "@snapshots", "homes.ps_cal@auto-20261207-1200")
    os.makedirs(snap, exist_ok=True)
    with open(os.path.join(snap, "secret.txt"), "w", encoding="utf-8") as f:
        f.write("mine")
    yield snap
    shutil.rmtree(os.path.dirname(snap), ignore_errors=True)


def _admin(headers):
    return AuthenticatedPrincipal(get_current_session(headers["Authorization"].split(" ", 1)[1]))


def test_snapshot_paths_name_the_folders_owner(client, auth_headers, snap):
    admin = _admin(auth_headers)
    pool = os.path.realpath(config.POOL_PATH)
    homes = os.path.join(pool, "homes")
    for path in (
        f"{pool}/@snapshots/homes.ps_cal@auto-1/a/b.txt",
        f"{pool}/@snapshots/homes.ps_cal@auto-1",
        f"{homes}/.zfs/snapshot/auto-1/ps_cal/b.txt",
        f"{pool}/.zfs/snapshot/auto-1/homes/ps_cal",
        f"{pool}/@snapshots/homes@auto-1/ps_cal/b.txt",
    ):
        assert private_pass.others_owner(path, admin) == "ps_cal", path
        assert private_pass.shut_to(path, admin) == "ps_cal", path
    # the snapshot area itself holds everyone's folders: never ".zfs" as a person
    assert private_pass.others_owner(f"{homes}/.zfs/snapshot/auto-1", admin) == ""
    for whole in (f"{homes}/.zfs/snapshot/auto-1", f"{homes}/.zfs", f"{pool}/@snapshots", f"{pool}/.zfs/snapshot/s"):
        assert private_pass.holds_homes(whole), whole
    # the person's own snapshots and a share's stay open
    assert private_pass.others_owner(f"{pool}/@snapshots/homes.admin@auto-1/x", admin) == ""
    assert private_pass.others_owner(f"{pool}/@snapshots/Movies@auto-1/x.mkv", admin) == ""
    assert not private_pass.holds_homes(f"{pool}/@snapshots/Movies@auto-1")
    assert private_pass.live_paths("/mnt/pool/Movies/a.mkv", homes) == ["/mnt/pool/Movies/a.mkv"]


def test_files_and_search_ask_for_the_snapshot_of_a_private_folder(client, auth_headers, snap):
    from backend.services.path_access import indexed_path_checker

    secret = os.path.join(snap, "secret.txt")
    r = client.get("/api/browse", params={"path": snap}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["owner"] == "ps_cal", r.text
    r = client.get("/api/fs/download-zip", params={"paths": secret}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == private_pass.ERROR, r.text
    admin = _admin(auth_headers)
    assert not indexed_path_checker(admin)(secret)
    private_pass.grant(admin, "ps_cal")
    assert indexed_path_checker(admin)(secret)
    assert client.get("/api/browse", params={"path": snap}, headers=auth_headers).status_code == 200
