"""STORAGE-3: a ZFS pool taken in from another system never mounts over a folder of the system's.
Opened for reading, its file systems land inside its own folder in the storage folder (-R) unless
they all mount there already; made one of this system's pools, a file system that would mount
outside that folder is moved there only after the person agreed. zpool and zfs are fakes here."""

from unittest.mock import MagicMock, patch

import pytest

from backend.hardware.pal import generic_linux as gl
from backend.hardware.pal import pool_registry as reg
from backend.hardware.pal.base import StoragePool
from backend.hardware.pal_storage import GenericLinuxStorageAdapter


class Tools:
    """zpool/zfs as a pool with these file systems would answer: `systems` maps a dataset to the
    mount point it has on disk; `alt` is the altroot it was imported with."""

    def __init__(self, systems):
        self.systems, self.alt, self.ran = dict(systems), "", []

    def __call__(self, cmd):
        self.ran.append(cmd)
        line = " ".join(cmd)
        if cmd[:2] == ["zpool", "import"]:
            self.alt = cmd[cmd.index("-R") + 1] if "-R" in cmd else ""
        if line.startswith("zpool get -H -o value altroot"):
            return 0, (self.alt or "-") + "\n", ""
        if line.startswith("zfs list -H -o name,mountpoint"):
            rows = [f"{d}\t{self.alt + m if m.startswith('/') and self.alt else m}" for d, m in self.systems.items()]
            return 0, "\n".join(rows) + "\n", ""
        if line.startswith("zfs list -H -o name,canmount"):
            return 0, "".join(f"{d}\ton\n" for d in self.systems), ""
        if cmd[:2] == ["zfs", "set"] and cmd[2].startswith("mountpoint="):
            self.systems[cmd[3]] = cmd[2].split("=", 1)[1]
        if cmd[:3] == ["zfs", "inherit", "mountpoint"]:
            parent = cmd[3].rsplit("/", 1)[0]
            self.systems[cmd[3]] = self.systems[parent].rstrip("/") + "/" + cmd[3].rsplit("/", 1)[1]
        if line.startswith("zpool get -Hp -o value guid"):
            return 0, "4711\n", ""
        return 0, "", ""

    def did(self, start):
        return [c for c in self.ran if " ".join(c).startswith(start)]


@pytest.fixture
def pools(tmp_path):
    return str(tmp_path / "pools")


def _nas(pools, tools):
    adapter = GenericLinuxStorageAdapter(pool_path=pools)
    adapter._run_cmd = tools
    adapter._discover_hal_disks = lambda: []
    return adapter


LOOK = ["zpool", "import", "-o", "readonly=on", "-o", "cachefile=none"]


def test_a_pool_that_mounts_on_system_folders_is_opened_inside_its_own_folder(pools, monkeypatch):
    monkeypatch.setattr(gl, "_BUSY_WAIT_SECS", 0)
    tools = Tools({"tank": "/tank", "tank/db": "/var/lib/db"})
    res = _nas(pools, tools).import_pool("tank", fs_type="zfs", guid="4711")
    assert res["read_only"] is True
    assert tools.did("zpool import") == [
        [*LOOK, "-N", "4711"],  # nothing mounted while its places are read
        [*LOOK, "-o", "nosuid,nodev", "-R", f"{pools}/tank", "4711"],
    ]
    assert tools.did("zpool export") == [["zpool", "export", "tank"]]
    assert not tools.did("zfs mount")


def test_a_pool_kiboto_made_elsewhere_mounts_where_it_always_did(pools):
    tools = Tools({"tank": f"{pools}/tank", "tank/media": f"{pools}/tank/media", "tank/off": "none"})
    _nas(pools, tools).import_pool("tank", fs_type="zfs", guid="4711", force=True)
    assert tools.did("zpool import") == [[*LOOK, "-N", "-f", "4711"]]
    assert not tools.did("zpool export")
    assert tools.did("zfs mount") == [
        ["zfs", "mount", "-o", "nosuid,nodev", d] for d in ("tank", "tank/media", "tank/off")
    ]


def test_the_places_outside_are_read_without_the_altroot(pools):
    tools = Tools({"tank": "/tank", "tank/in": f"{pools}/tank/in", "tank/legacy": "legacy"})
    tools.alt = f"{pools}/tank"
    assert gl.zfs_mounts_outside("tank", f"{pools}/tank", tools) == [{"dataset": "tank", "mountpoint": "/tank"}]


def _looked_at(nas):
    pool = StoragePool(id="tank", name="tank", pool_type="zfs_mirror", fs_type="zfs", read_only=True)
    nas.resolve_pool = lambda pid: pool


def test_allowing_changes_asks_before_any_mount_point_is_rewritten(pools):
    tools = Tools({"tank": "/tank", "tank/db": "/var/lib/db", "tank/a": "/tank/a"})
    tools.alt = f"{pools}/tank"
    nas = _nas(pools, tools)
    _looked_at(nas)
    got = nas.allow_changes("tank")
    assert got["status"] == "asks" and got["folder"] == f"{pools}/tank"
    assert got["outside"] == [
        {"dataset": "tank", "mountpoint": "/tank"},
        {"dataset": "tank/db", "mountpoint": "/var/lib/db"},
        {"dataset": "tank/a", "mountpoint": "/tank/a"},
    ]
    assert not tools.did("zpool export") and not tools.did("zfs set") and reg.find("tank") is None


def test_once_agreed_they_move_under_the_pools_folder_before_anything_mounts(pools, monkeypatch):
    tools = Tools({"tank": "/tank", "tank/db": "/var/lib/db"})
    tools.alt = f"{pools}/tank"
    nas = _nas(pools, tools)
    _looked_at(nas)
    monkeypatch.setattr(reg, "make_safe", lambda *a, **_kw: None)
    monkeypatch.setattr(reg, "protect_zfs", lambda *a, **_kw: None)
    assert nas.allow_changes("tank", rewrite=True) == {"status": "writable", "pool_id": "tank"}
    order = [
        c for c in tools.ran if c[0] in ("zpool", "zfs") and c[1] in ("export", "import", "set", "inherit", "mount")
    ]
    assert order == [
        ["zpool", "export", "tank"],
        ["zpool", "import", "-N", "4711"],
        ["zfs", "set", f"mountpoint={pools}/tank", "tank"],
        ["zfs", "inherit", "mountpoint", "tank/db"],
        ["zfs", "mount", "tank"],
        ["zfs", "mount", "tank/db"],
    ]
    assert tools.systems == {"tank": f"{pools}/tank", "tank/db": f"{pools}/tank/db"}


def test_a_pool_already_inside_its_folder_is_opened_as_before(pools):
    tools = Tools({"tank": f"{pools}/tank"})
    nas = _nas(pools, tools)
    _looked_at(nas)
    with patch.object(reg, "make_safe"), patch.object(reg, "protect_zfs"):
        assert nas.allow_changes("tank")["status"] == "writable"
    assert tools.did("zpool import") == [["zpool", "import", "4711"]]


def test_the_page_is_told_what_would_move(client, auth_headers):
    platform = MagicMock()
    platform.get_capabilities.return_value.is_observer_mode = False
    outside = [{"dataset": "tank", "mountpoint": "/tank"}]
    platform.allow_changes.return_value = {"status": "asks", "folder": "/mnt/storage/tank", "outside": outside}
    with patch("backend.api.storage.get_storage_platform", return_value=platform):
        res = client.post("/api/storage/pools/tank/allow-changes", json={}, headers=auth_headers)
        assert res.status_code == 409
        body = res.json()
        assert body["error"] == "mountpoints_outside" and body["outside"] == outside
        assert body["folder"] == "/mnt/storage/tank"
        platform.allow_changes.assert_called_with("tank", rewrite=False)
        platform.allow_changes.return_value = {"status": "writable", "pool_id": "tank"}
        res = client.post(
            "/api/storage/pools/tank/allow-changes", json={"rewrite_mountpoints": True}, headers=auth_headers
        )
        assert res.status_code == 200
        platform.allow_changes.assert_called_with("tank", rewrite=True)
