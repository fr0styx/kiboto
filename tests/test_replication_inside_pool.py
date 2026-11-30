"""Replication names stay inside their pools: the door runs btrfs snapshot, receive and prune as root."""

import pytest

from backend.services import replication_engine as r


@pytest.mark.parametrize("key", ["source_dataset", "target_dataset", "source_pool", "target_pool"])
def test_absolute_names_are_refused(key):
    job = {"source_pool": "tank", "target_pool": "backup", key: "/etc"}
    with pytest.raises(ValueError):
        r.validate(job)


def test_a_remote_btrfs_target_may_be_a_path_there():
    r.validate(
        {
            "source_pool": "tank",
            "target_pool": "/srv/backup",
            "target_type": "ssh",
            "target_host": "other.local",
            "target_user": "kiboto",
        }
    )


def test_within(tmp_path):
    (tmp_path / "pool" / "a").mkdir(parents=True)
    (tmp_path / "pool" / "out").symlink_to("/etc")
    r._within(str(tmp_path / "pool" / "a"), str(tmp_path / "pool"))
    with pytest.raises(ValueError):
        r._within(str(tmp_path / "pool" / "out"), str(tmp_path / "pool"))
    with pytest.raises(ValueError):
        r._within("/etc", "/")
