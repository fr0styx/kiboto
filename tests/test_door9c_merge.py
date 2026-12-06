"""The host door's merged folders (ADR 0006, OS9-DOOR-9): the slower pool only from what the kernel
has mounted, folders made, moved and given away on open handles, and nothing mounted or moved for a
merge whose folders no longer are where the door recorded them."""

import os
from types import SimpleNamespace

import pytest

from backend import door_places
from backend.hardware import pal_storage
from backend.services import host_basics, tier_merge


@pytest.fixture
def pools(tmp_path, monkeypatch):
    from backend import config

    root = tmp_path / "storage"
    (root / "fast" / "films").mkdir(parents=True)
    (root / "slow").mkdir()
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    monkeypatch.setattr(tier_merge, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(tier_merge, "DOOR_DIR", str(tmp_path / "door"))
    monkeypatch.setattr(tier_merge, "CONF_DIR", str(tmp_path / "conf"))
    rows = [SimpleNamespace(id="fast", mountpoint=str(root / "fast")), SimpleNamespace(id="slow", mountpoint="/etc")]
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(list_pools=lambda: rows))
    live = [str(root / "fast"), str(root / "slow")]
    monkeypatch.setattr(door_places, "live_pools", lambda mountinfo="": live)
    return root, rows, live


def _merge(root):
    return {
        "name": "films",
        "path": str(root / "fast" / "films"),
        "fast": str(root / "fast" / tier_merge.HIDDEN / "films"),
        "slow": str(root / "slow" / tier_merge.HIDDEN / "films"),
        "own": "folder",
    }


def test_the_slower_pool_is_one_the_kernel_has_mounted(pools, monkeypatch):
    root, rows, live = pools
    done = []
    monkeypatch.setattr(tier_merge, "add", lambda *a, **k: done.append(a) or {"path": a[1]})
    films = str(root / "fast" / "films")
    # the web process's pool list says "slow" is at /etc: it is not mounted there, so it is no pool
    with pytest.raises(ValueError, match="slower pool"):
        tier_merge.add_here("films", films, "/etc", "slow")
    rows[1].mountpoint = str(root / "slow")
    assert tier_merge.add_here("films", films, str(root / "slow") + "/", "slow") == {"path": films}
    assert done[-1][2] == str(root / "slow")  # as the kernel has it, never the string sent
    live.remove(str(root / "slow"))
    with pytest.raises(ValueError, match="slower pool"):
        tier_merge.add_here("films", films, str(root / "slow"), "slow")
    live[:] = [str(root / "slow")]
    with pytest.raises(ValueError, match="not on a pool that is mounted now"):
        tier_merge.add_here("films", films, str(root / "slow"), "slow")


def test_the_slow_side_never_keeps_set_user_id(tmp_path):
    share, slow = tmp_path / "share", tmp_path / "pool2" / tier_merge.HIDDEN / "share"
    share.mkdir()
    (tmp_path / "pool2").mkdir()
    os.chmod(share, 0o4775)
    tier_merge._slow_side(str(share), str(slow), os.stat(share))
    assert oct(os.stat(slow).st_mode & 0o7777) == "0o775"
    os.rmdir(slow)
    slow.symlink_to(tmp_path)  # a link where the slow side goes: never used
    with pytest.raises(tier_merge.MergeError):
        tier_merge._slow_side(str(share), str(slow), os.stat(share))


def test_a_link_on_the_way_is_never_renamed_through(tmp_path):
    (tmp_path / "pool" / "films").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "pool" / tier_merge.HIDDEN).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        tier_merge._move_away(
            {"own": "folder"}, str(tmp_path / "pool" / "films"), str(tmp_path / "pool" / tier_merge.HIDDEN / "films")
        )
    assert (tmp_path / "pool" / "films").is_dir() and os.listdir(tmp_path / "elsewhere") == []
    (tmp_path / "pool" / "link").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):  # the folder itself replaced by a link: not moved
        tier_merge._rename_here(str(tmp_path / "pool" / "link"), str(tmp_path / "pool" / "moved"))


def test_zfs_never_mounts_through_a_link(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(host_basics, "run", lambda cmd, timeout=20: seen.append(cmd) or (0, "local\n"))
    (tmp_path / "pool").mkdir()
    (tmp_path / "system").mkdir()
    (tmp_path / "pool" / "away").symlink_to(tmp_path / "system")
    merge = {"own": "dataset", "dataset": "tank/films", "mount_was": "local"}
    with pytest.raises(OSError):  # the folder the dataset goes back to now leads elsewhere
        tier_merge._move_back(merge, str(tmp_path / "pool" / "away" / "films"), str(tmp_path / "pool" / "f"))
    with pytest.raises(OSError):
        tier_merge._move_away(merge, str(tmp_path / "pool" / "films"), str(tmp_path / "pool" / "away" / "films"))
    assert not [c for c in seen if c[:2] == ["zfs", "set"]]
    (tmp_path / "pool" / "films").symlink_to(tmp_path / "system")
    with pytest.raises(OSError):  # a link in the folder's own place is not removed, nor mounted on
        tier_merge._move_back(merge, str(tmp_path / "pool" / "films"), str(tmp_path / "pool" / "f"))
    assert not [c for c in seen if c[:2] == ["zfs", "set"]] and (tmp_path / "pool" / "films").is_symlink()


def test_the_door_mounts_only_merges_still_where_it_recorded_them(pools, monkeypatch):
    root, _, live = pools
    monkeypatch.setattr(tier_merge.runtime, "managed_host", lambda: True)
    seen = []
    monkeypatch.setattr(tier_merge, "_unit", lambda *a: seen.append(a) or (0, "active" if a[1] == "is-active" else ""))
    merge = _merge(root)
    for key in ("path", "fast", "slow"):
        os.makedirs(merge[key], exist_ok=True)
    tier_merge._keep(dict(merge), True, tier_merge.DOOR_DIR)
    assert tier_merge.ensure_here() == ""
    with open(os.path.join(tier_merge.DOOR_DIR, tier_merge.CONF_NAME)) as f:
        text = f.read()
    assert f"merge {merge['fast']} {merge['slow']} {merge['path']}" in text
    assert 'readlink -f -- "$p"' in text  # at every start of the unit too, not only now
    assert "readlink -f" not in tier_merge.script([merge])  # Kiboto's own merges as before
    # the slow pool's hidden folder swapped for a link: the merge is left out, nothing mounted on it
    hidden = root / "slow" / tier_merge.HIDDEN
    os.rename(hidden, root / "slow" / "moved")
    hidden.symlink_to(root / "fast")
    assert tier_merge._as_recorded(merge) is False
    seen.clear()
    tier_merge.ensure_here()
    assert any(c[:2] == ("systemctl", "stop") for c in seen) and not any(c[0] == "systemd-run" for c in seen)
    assert tier_merge.remove_here(merge["path"]) is False  # nothing moved back through it either
    hidden.unlink()
    os.rename(root / "slow" / "moved", hidden)
    assert tier_merge._as_recorded(merge) is True
    live.remove(str(root / "slow"))
    assert tier_merge._as_recorded(merge) is False  # its slow pool is not mounted now
