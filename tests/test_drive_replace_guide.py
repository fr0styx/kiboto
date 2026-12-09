"""The replacement guide's facts: the drive's bay and pool, what the pool's copies mean now, an empty
drive to take its place, and the pool's own replacement where Kiboto runs the pools."""

import types

import pytest

from backend.hardware.pal.base import PlatformType, PoolMember, StoragePool
from backend.services import drive_check as dc
from backend.services import drive_replace_guide as rg
from backend.services import drive_write_pass as wp
from backend.state import Z_STATE


def _pool(profile, kind="zfs_raid", n=3, gone=0, fs="zfs", **kw):
    members = [
        PoolMember(name=f"d{i}", device=f"sd{'abcdefgh'[i]}", status="MISSING" if i < gone else "ONLINE")
        for i in range(n)
    ]
    return StoragePool(id="tank", name="tank", pool_type=kind, fs_type=fs, fs_profile=profile, members=members, **kw)


@pytest.mark.parametrize(
    ("profile", "kind", "n", "expect"),
    [
        ("raidz1", "zfs_raid", 3, 1),
        ("raidz2", "zfs_raid", 4, 2),
        ("raidz3", "zfs_raid", 5, 3),
        ("mirror", "zfs_mirror", 2, 1),
        ("raid1", "btrfs_raid", 2, 1),
        ("raid1c3", "btrfs_raid", 3, 2),
        ("raid1+raid1c3", "btrfs_raid", 3, 1),  # data and metadata differ: the weaker counts
        ("raid6", "md_raid6", 5, 2),
        ("raid1", "md_raid1", 3, 2),  # every member of an mdadm mirror is a full copy
        ("parity-2", "unraid_array", 6, 2),
        ("jbod", "unraid_array", 3, 0),
        ("single", "single", 1, 0),
        ("raid0", "btrfs_raid", 2, 0),
        ("", "zfs_single", 1, 0),
    ],
)
def test_how_many_drives_a_pool_can_lose(profile, kind, n, expect):
    assert rg.can_lose(_pool(profile, kind, n)) == expect


def test_what_the_copies_mean_now():
    assert rg.redundancy(None)["key"] == "no_pool"
    assert rg.redundancy(_pool("single", "single", 1))["key"] == "no_copy"
    assert rg.redundancy(_pool("raidz1"))["key"] == "one_left"
    assert rg.redundancy(_pool("raidz2", n=4)) == {"key": "more_left", "can_lose": 2, "params": {"n": 2, "missing": 0}}
    assert rg.redundancy(_pool("raidz2", n=4, gone=1))["key"] == "one_left"
    gone = rg.redundancy(_pool("raidz1", gone=1))
    assert gone["key"] == "none_left" and gone["can_lose"] == 0 and gone["params"]["missing"] == 1


@pytest.fixture
def machine(tmp_path, monkeypatch):
    sys_block = tmp_path / "block"
    for name in ("sda", "sdb", "sdc", "sdd", "sde"):
        (sys_block / name / "holders").mkdir(parents=True)
        (sys_block / name / "size").write_text(str(4000 if name == "sde" else 2000))
    (sys_block / "sda" / "sda1").mkdir()
    monkeypatch.setattr(dc, "HOST_SYS", str(tmp_path))
    monkeypatch.setattr(dc, "HOST_PROC", str(tmp_path / "proc"))
    monkeypatch.setattr(
        Z_STATE, "cached_stats", {"disks": [{"dev": d, "role": "data"} for d in ("sda", "sdb", "sdc", "sdd", "sde")]}
    )
    monkeypatch.setattr(
        wp, "identities", lambda: {"sda": {"serial": "S-A", "model": "Old"}, "sde": {"serial": "S-E", "model": "New"}}
    )
    monkeypatch.setattr(Z_STATE.smart, "verdicts", {"sda": {"verdict": "soon"}, "sdb": {"verdict": "watch"}})
    pool = StoragePool(
        id="tank",
        name="tank",
        pool_type="zfs_raid",
        fs_type="zfs",
        fs_profile="raidz1",
        members=[PoolMember(name=n, device=d) for n, d in (("a", "sda1"), ("b", "sdb"), ("c", "sdc"))],
    )
    plans = []
    state = types.SimpleNamespace(managed=True, pool=pool, plans=plans)

    class Adapter:
        def get_capabilities(self):
            return types.SimpleNamespace(
                platform=PlatformType.GENERIC_LINUX if state.managed else PlatformType.UNRAID,
                can_destroy_pools=state.managed,
                is_observer_mode=not state.managed,
            )

        def list_pools(self):
            return [state.pool]

        def replace_plan(self, pool_id):
            plans.append(pool_id)
            return {
                "drives": [{"dev": "sde", "size_bytes": 4000 * 512}],
                "used": [{}],
                "progress": {"running": True, "percent": 40.0},
            }

    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", Adapter)
    monkeypatch.setattr(
        rg,
        "bay_of",
        lambda dev: {"kind": "bay", "slot": 3, "label": "", "mapped": True} if dev == "sda" else None,
    )
    return state


def test_where_kiboto_runs_the_pools_the_pools_own_replacement_is_offered(machine):
    guide = rg.build("sda")
    assert guide["pool"]["id"] == "tank" and guide["replaceable"] is True and machine.plans == ["tank"]
    assert guide["bay"]["slot"] == 3 and guide["verdict"] == "soon" and guide["serial"] == "S-A"
    assert guide["redundancy"]["key"] == "one_left" and guide["spares"][0]["dev"] == "sde"
    assert guide["progress"] == {"running": True, "percent": 40.0} and guide["used_drives"] == 1
    assert guide["managed"] is True and guide["platform"] == "generic_linux" and guide["system"] is False
    assert isinstance(guide["checked_at"], float)  # the guide watches for drives that come in after it


def test_beside_another_nas_system_the_steps_are_its_own_and_spares_are_free_drives(machine):
    machine.managed = False
    guide = rg.build("sda")
    assert guide["replaceable"] is False and machine.plans == [] and guide["platform"] == "unraid"
    assert [s["dev"] for s in guide["spares"]] == ["sdd", "sde"] and guide["spares"][1]["serial"] == "S-E"


def test_a_drive_in_no_pool_and_one_that_is_not_there(machine):
    guide = rg.build("sdd")
    assert guide["pool"] is None and guide["redundancy"]["key"] == "no_pool" and guide["replaceable"] is False
    with pytest.raises(LookupError):
        rg.build("sdz")
    with pytest.raises(LookupError):
        rg.build("../sda")


def test_a_read_only_pool_is_not_replaced_from_here(machine):
    machine.pool = machine.pool.model_copy(update={"read_only": True})
    assert rg.build("sda")["replaceable"] is False


def test_the_bay_comes_from_the_bay_map(monkeypatch):
    from backend.hardware.chassis import ChassisEngine

    monkeypatch.setattr(
        ChassisEngine,
        "get_chassis_status",
        classmethod(
            lambda cls: {
                "bays": [{"slot_index": 2, "custom_label": "Left", "mapped": False, "disk": {"dev": "sdb"}}],
                "nvme_slots": [{"slot_index": 1, "disk": {"dev": "nvme0n1"}}],
            }
        ),
    )
    assert rg.bay_of("sdb") == {"kind": "bay", "slot": 2, "label": "Left", "mapped": False}
    assert rg.bay_of("nvme0n1")["kind"] == "m2" and rg.bay_of("sdq") is None


def test_the_api(machine, client, auth_headers):
    got = client.get("/api/drives/sda/replace-guide", headers=auth_headers)
    assert got.status_code == 200 and got.json()["redundancy"]["key"] == "one_left"
    assert client.get("/api/drives/sdz/replace-guide", headers=auth_headers).status_code == 404
    assert client.get("/api/drives/..%2Fx/replace-guide", headers=auth_headers).status_code in (404, 422)


def test_the_guide_names_the_pools_other_drives_and_their_last_verdict(machine):
    """ "Check the others" before a swap: from the records, a sleeping drive is not read."""
    guide = rg.build("sda")
    assert guide["others"] == [
        {"dev": "sdb", "verdict": "watch", "bay": None},
        {"dev": "sdc", "verdict": "unknown", "bay": None},
    ]
    assert rg.build("sdd")["others"] == []
