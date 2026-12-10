"""B14: a shared folder's size limit can be changed after it was made."""

from types import SimpleNamespace

import pytest

from backend.api import storage as storage_api
from backend.services import share_limits


@pytest.fixture
def share(tmp_path, monkeypatch):
    folder = tmp_path / "photos"
    folder.mkdir()
    applied = []
    fake = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False),
        get_platform_type=lambda: SimpleNamespace(value="generic"),
        list_shares=lambda: [SimpleNamespace(name="photos", mountpoint=str(folder))],
        set_share_limit=lambda path, quota_bytes: (
            applied.append((path, quota_bytes)) or {"enforced": quota_bytes > 0, "method": "btrfs-qgroup", "reason": ""}
        ),
    )
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: fake)
    return SimpleNamespace(folder=str(folder), applied=applied, fake=fake)


def test_a_limit_is_set_in_the_filesystem_and_remembered(client, auth_headers, share):
    res = client.put("/api/storage/shares/photos/limit", json={"limit_gb": 200}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["enforced"] is True and res.json()["limit_gb"] == 200
    assert share.applied == [(share.folder, 200 * share_limits.GB)]
    assert client.get("/api/storage/shares/photos/limit", headers=auth_headers).json()["limit_gb"] == 200
    client.put("/api/storage/shares/photos/limit", json={"limit_gb": 0}, headers=auth_headers)
    assert share.applied[-1] == (share.folder, 0) and share_limits.limit_gb("photos") == 0


def test_refused_where_the_host_manages_folders_and_for_unknown_shares(client, auth_headers, share):
    assert client.put("/api/storage/shares/nope/limit", json={"limit_gb": 1}, headers=auth_headers).status_code == 404
    assert (
        client.put("/api/storage/shares/photos/limit", json={"limit_gb": -1}, headers=auth_headers).status_code == 422
    )
    share.fake.get_capabilities = lambda: SimpleNamespace(is_observer_mode=True)
    res = client.put("/api/storage/shares/photos/limit", json={"limit_gb": 5}, headers=auth_headers)
    assert res.status_code == 403 and share.applied == []


def test_the_store_and_forgetting_a_share():
    share_limits.remember("music", 50)
    assert share_limits.limits() == {"music": 50}
    share_limits.forget("music")
    assert share_limits.limit_gb("music") == 0
    with pytest.raises(ValueError):
        share_limits.remember("music", share_limits.MAX_GB + 1)


def test_the_door_checks_the_folder_as_for_a_new_share():
    from backend.services import host_door

    op = host_door.OPERATIONS["storage.share_limit"]
    assert set(op.args) == {"path", "quota_bytes"}


def test_a_share_inside_a_larger_zfs_dataset_is_not_limited_through_its_owner(tmp_path):
    """Review of B14: that branch is for a person's own folder; for a share it would set the owner's
    quota on the whole dataset."""
    from backend.hardware import fs_quota

    folder = tmp_path / "photos"
    folder.mkdir()
    mounts = [{"mountpoint": str(tmp_path), "fstype": "zfs", "device": "tank", "options": "rw"}]
    ran = []
    res = fs_quota.apply(
        str(folder), 100 * 1024**3, run=lambda *a, **k: ran.append(a), mounts=mounts, person_quota=False
    )
    assert res["enforced"] is False and "ZFS limits whole datasets" in res["reason"] and ran == []
