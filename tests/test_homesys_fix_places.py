"""Erasing the only pool leaves no record pointing at it.

A trial erased the only pool: the homes, apps and machines places (the web process's files and the
host door's own record) still named it, people's home folder records stayed on it, people added
afterwards were given folders on it, and an admin's record from an earlier erase was never repaired
by the next pool. places_gone clears all of that right after an erase and at every start."""

from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from types import SimpleNamespace

import pytest

from backend import config, door, door_places, places, runtime
from backend.hardware.pal import pool_registry, system_disk
from backend.services import apps_place, places_gone, pool_places, user_spaces
from backend.users_db import create_user, get_user_by_username, users_db_session


@pytest.fixture
def box(tmp_path, monkeypatch):
    mark = tmp_path / "managed"
    mark.write_text("x")
    monkeypatch.setattr(runtime, "CONTAINER_MARKS", (str(tmp_path / "none"),))
    monkeypatch.setattr(runtime, "MANAGED_MARK", str(mark))
    monkeypatch.setattr(runtime, "SETTINGS", type("S", (), {"containerized": False})())
    data = tmp_path / "data"
    (data / "storage").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(apps_place, "DATA_DIR", str(data))
    main = tmp_path / "storage"
    tank = main / "tank"
    (tank / "homes").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(main))
    pools = data / "storage" / "pools.json"
    monkeypatch.setattr(pool_registry, "_file", lambda: str(pools))
    mounted: set[str] = {str(tank)}
    real = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda p: str(p) in mounted or real(p))
    # no btrfs, zfs, door or file server of this machine is asked (rule 21)
    monkeypatch.setattr(user_spaces, "_btrfs", lambda args, **_kw: False)
    monkeypatch.setattr(user_spaces.fs_quota, "zfs_child_dataset", lambda *a, **_kw: None)
    monkeypatch.setattr(user_spaces, "_serves_files", lambda: False)
    monkeypatch.setattr(user_spaces, "_through_door", lambda: False)
    monkeypatch.setattr(user_spaces.owned, "grant_web_user", lambda *a, **_kw: None)
    monkeypatch.setattr(door, "inside", lambda: False)
    monkeypatch.setattr(door_places, "PATH", str(tmp_path / "etc" / "places.json"))
    monkeypatch.setattr(door_places, "FOLDER", str(tmp_path / "etc"))
    # the users table is shared by the test run: only this test's people are "everyone" here
    tag = "hf" + uuid.uuid4().hex[:6]
    from backend import users_db

    real_list = users_db.list_users
    monkeypatch.setattr(
        users_db, "list_users", lambda *a, **kw: [u for u in real_list(*a, **kw) if u["username"].startswith(tag)]
    )

    def pools_are(*rows: dict) -> None:
        pools.write_text(json.dumps(list(rows)), encoding="utf-8")

    def row(name: str, mp: str, **kw) -> dict:
        return {"name": name, "fs_type": "btrfs", "mountpoint": mp, **kw}

    def erase(folder) -> None:
        """What erasing the pool leaves: no row, nothing mounted, its folder gone."""
        mounted.discard(str(folder))
        shutil.rmtree(folder)

    pools_are(row("tank", str(tank)))
    return SimpleNamespace(
        main=str(main),
        tank=str(tank),
        data=data,
        mounted=mounted,
        pools_are=pools_are,
        row=row,
        erase=erase,
        n=lambda x: tag + x,
    )


def _settled_on_tank(box) -> str:
    """The first pool chosen for homes, apps and machines, and a person with a folder on it."""
    places.record("homes", os.path.join(box.tank, "homes"))
    places.record("vms", os.path.join(box.tank, "vms"))
    (box.data / "storage" / "apps_place.json").write_text(json.dumps({"root": box.tank + "/appdata"}))
    sam = box.n("_sam")
    create_user(sam, "sam", "long-enough-pass-1", role_id="share_user")
    assert get_user_by_username(sam)["home_directory"] == os.path.join(box.tank, "homes", sam)
    return sam


def test_erasing_the_only_pool_clears_what_named_it(box, caplog):
    sam = _settled_on_tank(box)
    box.erase(box.tank)
    box.pools_are()
    with caplog.at_level(logging.WARNING):
        done = places_gone.repair("erase")
    assert sorted(done["places"]) == ["apps", "homes", "vms"] and done["homes"] == [sam]
    assert places.recorded("homes") == places.recorded("vms") == "" and apps_place.recorded() == ""
    # their folder comes with the next pool, as anyone's added before there was one: never an empty record
    assert get_user_by_username(sam)["home_directory"] == os.path.join(box.main, "homes", sam)
    assert system_disk.home_place(user_spaces.home_of(sam)) == "waits"
    assert "Put right after a pool was erased" in caplog.text
    # said once: the next run finds nothing
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        assert not any(places_gone.repair().values())
    assert "Put right" not in caplog.text


def test_people_added_after_the_erase_wait_for_the_next_pool_and_delete_says_no_files(box):
    _settled_on_tank(box)
    box.erase(box.tank)
    box.pools_are()
    places_gone.repair("erase")
    zoe = box.n("_zoe")
    create_user(zoe, "zoe", "long-enough-pass-1", role_id="share_user")
    home = get_user_by_username(zoe)["home_directory"]
    assert home == os.path.join(box.main, "homes", zoe)  # not the gone pool
    with pytest.raises(user_spaces.HomeWaits):
        user_spaces.ensure_home(zoe)
    assert user_spaces.retire_home(zoe, "delete") == {"files": "none"}


def test_the_next_pool_makes_the_folder_and_the_record_names_it(box):
    """A trial erased the only pool and made a new one: the record stayed empty, neither "waits" nor
    the new pool."""
    sam = _settled_on_tank(box)
    box.erase(box.tank)
    box.pools_are()
    places_gone.repair("erase")
    tank2 = os.path.join(box.main, "tank2")
    os.makedirs(tank2)
    box.mounted.add(tank2)
    box.pools_are(box.row("tank2", tank2))
    out = pool_places.settle()  # when the new pool is made
    assert sam in out["made"]
    assert get_user_by_username(sam)["home_directory"] == os.path.join(tank2, "homes", sam)
    assert os.path.isdir(os.path.join(tank2, "homes", sam))
    assert system_disk.home_place(user_spaces.home_of(sam)) == ""  # on a pool
    assert pool_places.settle() == {}  # nothing left to do at the next start


def test_an_empty_record_on_a_settled_pool_names_it_and_gets_its_folder(box):
    """What an erase by an earlier version left behind once the next pool was made: the folder may be
    there, the record is empty. The next start writes the pool's path and makes a missing folder."""
    sam = _settled_on_tank(box)
    with users_db_session() as conn:
        conn.execute("UPDATE users SET home_directory = '' WHERE username = ?", (sam,))
    out = pool_places.settle()
    assert out == {"made": [sam]}
    assert get_user_by_username(sam)["home_directory"] == os.path.join(box.tank, "homes", sam)
    assert os.path.isdir(os.path.join(box.tank, "homes", sam))
    assert pool_places.settle() == {}


def test_a_record_left_by_an_earlier_erase_gets_its_folder_on_the_next_pool(box):
    sam = _settled_on_tank(box)
    box.erase(box.tank)
    box.pools_are()  # erased by a version before this: nothing was put right then
    tank2 = os.path.join(box.main, "tank2")
    os.makedirs(tank2)
    box.mounted.add(tank2)
    box.pools_are(box.row("tank2", tank2))
    out = pool_places.settle()  # at the start, or when the new pool is made
    assert out["homes"] == os.path.join(tank2, "homes") and sam in out["made"]
    assert os.path.isdir(os.path.join(tank2, "homes", sam))
    assert user_spaces.home_of(sam) == os.path.join(tank2, "homes", sam)
    assert get_user_by_username(sam)["home_directory"] == os.path.join(tank2, "homes", sam)
    assert system_disk.home_place(user_spaces.home_of(sam)) == ""


def test_a_pool_that_is_away_keeps_its_places_and_nothing_there_is_forgotten(box):
    sam = _settled_on_tank(box)
    box.mounted.discard(box.tank)
    shutil.rmtree(os.path.join(box.tank, "homes"))
    box.pools_are(box.row("tank", box.tank, ejected=True))  # ejected or failed to come up: still a pool
    assert not any(places_gone.repair().values())
    assert places.recorded("homes") == os.path.join(box.tank, "homes")
    # a pool not in the record, but whose folder is there: never forgotten
    box.pools_are()
    os.makedirs(os.path.join(box.tank, "homes", sam))
    os.makedirs(os.path.join(box.tank, "vms"))
    os.makedirs(os.path.join(box.tank, "appdata"))
    assert not any(places_gone.repair().values())
    assert get_user_by_username(sam)["home_directory"] == os.path.join(box.tank, "homes", sam)


def test_nothing_changes_when_the_record_of_pools_cannot_be_told(box, tmp_path, monkeypatch):
    sam = _settled_on_tank(box)
    box.erase(box.tank)
    (box.data / "storage" / "pools.json").write_text("{not json", encoding="utf-8")
    assert places_gone.repair() == {}
    box.pools_are({"name": "z", "fs_type": "zfs"})  # a pool without its folder
    assert places_gone.repair() == {}
    assert places.recorded("homes") and get_user_by_username(sam)["home_directory"]
    # nor on a host that is not set up for Kiboto
    box.pools_are()
    monkeypatch.setattr(runtime, "MANAGED_MARK", str(tmp_path / "not-there"))
    assert places_gone.repair() == {}
    assert places.recorded("homes")


def test_the_data_folder_and_the_first_homes_are_never_gone(box):
    gone = places_gone.gone_test([])
    assert not gone(os.path.join(str(box.data), "vms"))  # every machine's default
    assert not gone("") and not gone("relative/path")
    assert gone(os.path.join(box.main, "gone", "homes"))
    assert not gone("/elsewhere/homes") and not gone(box.main)  # only inside the storage folder
    sam = box.n("_ann")
    create_user(sam, "ann", "long-enough-pass-1", role_id="share_user")
    with users_db_session() as conn:  # a record from before any pool: it waits for the first pool already
        conn.execute(
            "UPDATE users SET home_directory = ? WHERE username = ?", (os.path.join(box.main, "homes", sam), sam)
        )
    box.erase(box.tank)
    box.pools_are()
    assert places_gone.repair().get("homes") == []
    assert get_user_by_username(sam)["home_directory"] == os.path.join(box.main, "homes", sam)


def test_the_door_clears_its_own_record(box, monkeypatch):
    monkeypatch.setattr(door, "inside", lambda: True)
    os.makedirs(os.path.dirname(door_places.PATH))
    with open(door_places.PATH, "w", encoding="utf-8") as f:
        json.dump({"homes": box.tank + "/homes", "apps": box.tank + "/appdata", "vms": str(box.data / "vms")}, f)
    places.record("homes", box.tank + "/homes")  # the web process's file: not the door's to change
    box.erase(box.tank)
    box.pools_are()
    done = places_gone.repair("erase")
    assert sorted(done["places"]) == ["apps", "homes"] and "homes" not in done
    with open(door_places.PATH, encoding="utf-8") as f:
        assert json.load(f) == {"vms": str(box.data / "vms")}
    monkeypatch.setattr(door, "inside", lambda: False)
    assert places.recorded("homes") == box.tank + "/homes"
    assert door_places.drop(["homes"]) == []  # nothing left to drop


def test_the_door_puts_it_right_at_its_start(monkeypatch):
    from backend.services import host_door

    ran = []
    monkeypatch.setattr(runtime, "native", lambda: True)
    monkeypatch.setattr(door_places, "adopt_at_start", lambda: None)
    monkeypatch.setattr(places_gone, "repair", lambda why="start": ran.append(why) or {})
    host_door._places_at_start()
    assert ran == ["start"]

    def broken(why="start"):
        raise OSError("disk full")

    monkeypatch.setattr(places_gone, "repair", broken)
    host_door._places_at_start()  # said in the log, tried again at the next start


def test_the_erase_puts_it_right_here_and_in_the_door(monkeypatch):
    from backend.api import storage
    from backend.services import host_door

    ran = []
    monkeypatch.setattr(places_gone, "repair", lambda why="start": ran.append(why) or {})
    erased = {"status": "erased", "pool_id": "tank"}
    adapter = SimpleNamespace(erase_pool=lambda pool_id: dict(erased))
    monkeypatch.setattr(storage, "_erase_guard", lambda *a, **_kw: adapter)
    req = storage.PoolEraseRequest(confirm_name="tank", current_password="x")
    assert storage.erase_storage_pool("tank", req, SimpleNamespace(username="a")) == erased
    assert ran == ["erase"]  # the web process's files and the accounts
    # the door's operation clears the door's own record after the erase it ran
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter, raising=False)
    from backend.hardware import pal_storage

    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: adapter)
    assert host_door.OPERATIONS["storage.erase_pool"].run(pool_id="tank") == erased
    assert ran == ["erase", "erase"]

    def refused(pool_id):
        raise RuntimeError("busy")

    adapter.erase_pool = refused
    with pytest.raises(RuntimeError):
        host_door.OPERATIONS["storage.erase_pool"].run(pool_id="tank")
    assert ran == ["erase", "erase"]  # nothing was erased: nothing is put right


def test_a_failure_never_becomes_the_erases_answer(box, monkeypatch):
    _settled_on_tank(box)
    box.erase(box.tank)
    box.pools_are()

    def locked(kinds):
        raise OSError("read-only file system")

    monkeypatch.setattr(places, "forget", locked)
    assert places_gone.repair("erase") == {}
