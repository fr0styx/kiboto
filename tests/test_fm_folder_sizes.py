"""FM-1: folder sizes for the rows in view. Known sizes come at once, the rest are counted in the
background ("pending"), a folder on a sleeping disk is "asleep" and never counted, a huge one
says "too_big", and a folder the person may not open is "denied"."""

import os
from unittest.mock import patch

import pytest

from backend.api.files import details
from backend.auth import AuthenticatedPrincipal


class _Inline:
    """Runs the background count at once, so a test needs no waiting."""

    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    details._FOLDER_SIZE_CACHE.clear()
    details._TOO_BIG.clear()
    details._SIZE_PENDING.clear()
    monkeypatch.setattr(details, "_SIZE_POOL", _Inline())
    yield
    details._FOLDER_SIZE_CACHE.clear()
    details._TOO_BIG.clear()
    details._SIZE_PENDING.clear()


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "share"
    (root / "photos" / "2025").mkdir(parents=True)
    (root / "photos" / "a.jpg").write_bytes(b"a" * 100)
    (root / "photos" / "2025" / "b.jpg").write_bytes(b"b" * 50)
    (root / "empty").mkdir()
    return root


def _sizes(client, headers, root, paths, asleep=False):
    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]),
        patch("backend.services.rag_standby.is_backing_disk_in_standby", lambda *a, **k: asleep),
    ):
        res = client.post("/api/fs/folder-sizes", json={"paths": paths}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["sizes"]


def test_pending_then_counted(client, auth_headers, tree):
    paths = [str(tree / "photos"), str(tree / "empty")]
    first = _sizes(client, auth_headers, tree, paths)
    assert first[paths[0]] == {"bytes": None, "items": None, "state": "pending"}
    again = _sizes(client, auth_headers, tree, paths)
    assert again[paths[0]] == {"bytes": 150, "items": 3, "state": "ok"}  # two files and a folder
    assert again[paths[1]] == {"bytes": 0, "items": 0, "state": "ok"}


def test_a_sleeping_disk_is_never_counted(client, auth_headers, tree):
    def no_walk(_target):
        raise AssertionError("a sleeping disk was walked")

    with patch.object(details, "_walk_size", no_walk):
        got = _sizes(client, auth_headers, tree, [str(tree / "photos")], asleep=True)
    assert got[str(tree / "photos")]["state"] == "asleep"


def test_a_disk_that_falls_asleep_while_waiting_is_not_counted(tree):
    with patch.object(details, "_standby", lambda _t: True), patch.object(details, "_walk_size", None):
        details._SIZE_PENDING.add(str(tree))
        details._count_in_background(str(tree))
    assert str(tree) not in details._FOLDER_SIZE_CACHE and not details._SIZE_PENDING


def test_a_huge_folder_says_too_big(client, auth_headers, tree):
    with patch.object(details, "FOLDER_SIZE_MAX_ENTRIES", 1):
        _sizes(client, auth_headers, tree, [str(tree / "photos")])
        got = _sizes(client, auth_headers, tree, [str(tree / "photos")])[str(tree / "photos")]
    assert got["state"] == "too_big" and got["bytes"] is not None


def test_outside_or_not_allowed_is_denied(client, auth_headers, tree, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    got = _sizes(client, auth_headers, tree, [str(other), str(tree / "photos" / "a.jpg")])
    assert got[str(other)]["state"] == "denied"  # outside the storage folders
    assert got[str(tree / "photos" / "a.jpg")]["state"] == "denied"  # a file is not a folder
    homes = tree / "homes" / "ann"
    homes.mkdir(parents=True)
    bob = AuthenticatedPrincipal(username="bob", role_id="share_user", scopes=["shares:read"], is_admin=False)
    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree)]),
        patch("backend.services.rag_standby.is_backing_disk_in_standby", lambda *a, **k: False),
    ):
        res = details.fs_folder_sizes(details.FolderSizesRequest(paths=[str(homes)]), bob)
    assert res["sizes"][str(homes)]["state"] == "denied"


def test_at_most_200_folders_at_once(client, auth_headers, tree):
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree)]):
        res = client.post("/api/fs/folder-sizes", json={"paths": [str(tree)] * 201}, headers=auth_headers)
    assert res.status_code == 422


def test_a_folder_already_counting_is_queued_once(monkeypatch, tree):
    submitted = []
    monkeypatch.setattr(details, "_SIZE_POOL", type("P", (), {"submit": lambda self, fn, t: submitted.append(t)})())
    details._queue_count(str(tree))
    details._queue_count(str(tree))
    assert submitted == [str(tree)]


def test_remembered_sizes_are_bounded(monkeypatch):
    monkeypatch.setattr(details, "FOLDER_SIZE_CACHE_MAX", 2)
    for name in ("/a", "/b", "/c"):
        details._remember_size(name, (0.0, 0.0, 1, 1, 0))
    assert list(details._FOLDER_SIZE_CACHE) == ["/b", "/c"]


# --- FM-9: the remotes folder itself, and mounts of another store inside a share ---------------


def _admin():
    return AuthenticatedPrincipal(username="admin", role="admin", scopes=["*"], user_id="1", raw_data={})


def test_the_remotes_folder_itself_is_never_counted(tmp_path, monkeypatch):
    from backend import config

    remotes = tmp_path / "remotes"
    (remotes / "g").mkdir(parents=True)
    monkeypatch.setattr(config, "REMOTES_PATH", str(remotes))
    monkeypatch.setattr(details, "_queue_count", lambda target: pytest.fail("never walked"))
    monkeypatch.setattr(details, "_standby", lambda target: pytest.fail("never asked about its disk"))
    for p in (str(remotes), str(remotes) + "/", str(remotes / "g")):
        assert details._one_size(p, _admin()) == {"bytes": None, "items": None, "state": "too_big"}


def test_the_single_size_route_refuses_the_remotes_folder(client, auth_headers, tmp_path, monkeypatch):
    from backend import config

    remotes = tmp_path / "remotes"
    remotes.mkdir()
    monkeypatch.setattr(config, "REMOTES_PATH", str(remotes))
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tmp_path)]):
        res = client.post("/api/fs/folder-size", json={"path": str(remotes)}, headers=auth_headers)
    assert res.status_code == 400 and "cloud" in res.json()["detail"]


@pytest.fixture
def mounted(tmp_path, monkeypatch):
    """A share on pool tank with, inside it: a dataset of the same pool, another pool, an NFS
    server, a FUSE mount, a btrfs subvolume without a mount line, and the remotes folder."""
    from backend import config

    share = tmp_path / "share"
    sizes = {"own": 10, "dataset": 20, "otherpool": 400, "nfs": 800, "fuse": 1600, "subvol": 40}
    for name, size in sizes.items():
        (share / name).mkdir(parents=True)
        (share / name / "f.bin").write_bytes(b"x" * size)
    (share / "remotes" / "g").mkdir(parents=True)
    (share / "remotes" / "g" / "cloud.bin").write_bytes(b"x" * 3200)
    monkeypatch.setattr(config, "REMOTES_PATH", str(share / "remotes"))
    top = str(share)
    devs = {
        top: 1,
        f"{top}/dataset": 2,
        f"{top}/otherpool": 3,
        f"{top}/nfs": 4,
        f"{top}/fuse": 5,
        f"{top}/subvol": 6,
    }
    table = {
        top: ("tank/share", "zfs"),
        f"{top}/dataset": ("tank/share/dataset", "zfs"),
        f"{top}/otherpool": ("backup/stuff", "zfs"),
        f"{top}/nfs": ("server:/export", "nfs4"),
        f"{top}/fuse": ("rclone", "fuse.rclone"),
    }
    monkeypatch.setattr(details, "_dev", lambda p: devs.get(p, devs.get(os.path.dirname(p), 1)))
    monkeypatch.setattr(details, "_mount_table", lambda: table)
    return top


def test_a_size_walk_stays_on_the_folders_own_store(mounted):
    total, files, folders, capped = details._walk_size(mounted)
    # own + dataset (same pool) + subvol (no mount line): 10 + 20 + 40; never the other pool, the
    # NFS server, the FUSE mount or the cloud folders
    assert (total, files, folders, capped) == (70, 3, 3, False)


def test_a_walk_from_a_plain_disk_keeps_its_own_device_and_leaves_others(tmp_path, monkeypatch):
    share = tmp_path / "disk"
    for name in ("same", "other"):
        (share / name).mkdir(parents=True)
        (share / name / "f.bin").write_bytes(b"x" * (5 if name == "same" else 500))
    top = str(share)
    monkeypatch.setattr(details, "_dev", lambda p: {f"{top}/same": 2, f"{top}/other": 3}.get(p, 1))
    monkeypatch.setattr(
        details,
        "_mount_table",
        lambda: {
            "/": ("/dev/sda1", "ext4"),
            f"{top}/same": ("/dev/sdb1", "btrfs"),
            f"{top}/other": ("/dev/sdc1", "ext4"),
        },
    )
    # the top lies on / (sda1): a btrfs on sdb1 is another disk, as is sdc1
    assert details._walk_size(top)[:2] == (0, 0)
    monkeypatch.setattr(
        details,
        "_mount_table",
        lambda: {
            top: ("/dev/sdb1", "btrfs"),
            f"{top}/same": ("/dev/sdb1", "btrfs"),
            f"{top}/other": ("/dev/sdc1", "ext4"),
        },
    )
    assert details._walk_size(top)[:2] == (5, 1)  # a subvolume of the same disk mounted inside: counted


def test_an_unreadable_folder_is_not_walked_into(tmp_path, monkeypatch):
    (tmp_path / "gone").mkdir()

    def dev(p):
        if p.endswith("gone"):
            raise OSError("vanished")
        return 1

    monkeypatch.setattr(details, "_dev", dev)
    assert details._Bounds(str(tmp_path)).crosses(str(tmp_path / "gone")) is True


def test_the_mount_table_is_read_with_spaces_and_survives_no_proc(monkeypatch, tmp_path):
    import builtins

    lines = "tank/share /mnt/tank/share zfs rw 0 0\nserver:/x /mnt/tank/share/My\\040Server nfs4 rw 0 0\n"
    real_open = builtins.open

    def fake_open(path, *a, **k):
        if path == "/proc/self/mounts":
            import io

            return io.StringIO(lines)
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", fake_open)
    table = details._mount_table()
    assert table["/mnt/tank/share/My Server"] == ("server:/x", "nfs4")
    assert details._store(table["/mnt/tank/share"]) == "zfs:tank"

    def no_proc(path, *a, **k):
        if path == "/proc/self/mounts":
            raise OSError("no /proc")
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", no_proc)
    assert details._mount_table() == {}
