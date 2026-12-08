"""The host door keeps its own record of the homes, apps and machines places (ADR 0006): it never
takes them from the files the web process writes, derives a person's home from that record and the
account name, and acts only on accounts and numbers that are Kiboto's people."""

import json
import os
import types

import pytest

from backend import config, door, door_places
from backend.services import host_door


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A storage root, a data folder the web process writes, and the door's own record, all in tmp."""
    store, data = tmp_path / "storage", tmp_path / "data"
    (store / "tank").mkdir(parents=True)
    (data / "storage").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(store))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(door_places, "FOLDER", str(tmp_path / "door"))
    monkeypatch.setattr(door_places, "PATH", str(tmp_path / "door" / "places.json"))
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    return types.SimpleNamespace(store=store, data=data, tmp=tmp_path)


def _web(m, places=None, apps=None):
    if places is not None:
        (m.data / "storage" / "places.json").write_text(json.dumps(places))
    if apps is not None:
        (m.data / "storage" / "apps_place.json").write_text(json.dumps({"root": apps}))


def _in_door(monkeypatch):
    monkeypatch.setenv(door.IN_DOOR, "1")


def test_the_first_start_takes_only_places_inside_the_storage_folders(machine, caplog):
    homes, outside = str(machine.store / "tank" / "homes"), str(machine.tmp / "system" / "units")
    _web(machine, {"homes": homes, "vms": outside}, apps=str(machine.store / "tank" / "appdata"))
    assert door_places.adopt_at_start() == {"homes": homes, "apps": str(machine.store / "tank" / "appdata")}
    assert "Refused the vms place" in caplog.text
    assert oct(os.stat(door_places.PATH).st_mode & 0o777) == "0o600"
    assert oct(os.stat(door_places.FOLDER).st_mode & 0o777) == "0o700"
    # afterwards the web process's files count for nothing
    _web(machine, {"homes": outside, "vms": outside}, apps=outside)
    assert door_places.adopt_at_start() is None
    assert door_places.recorded("homes") == homes and door_places.recorded("vms") == ""


def test_the_data_folders_own_machines_folder_may_be_taken(machine):
    _web(machine, {"vms": str(machine.data / "vms"), "homes": "relative/homes"}, apps=7)
    assert door_places.adopt_at_start() == {"vms": str(machine.data / "vms")}
    assert door_places.checked("nonsense", "/x") == "" and door_places.checked("homes", "/a\x00b") == ""


def test_a_record_that_cannot_be_read_holds_nothing(machine):
    os.makedirs(door_places.FOLDER)
    with open(door_places.PATH, "w") as f:
        f.write("{not json")
    assert door_places.recorded("homes") == "" and door_places.adopt_at_start() is None
    with open(door_places.PATH, "w") as f:
        f.write(json.dumps({"homes": "relative", "apps": 3, "vms": "/v", "other": "/x"}))
    assert door_places._load() == {"vms": "/v"}


def test_inside_the_door_the_places_come_from_its_record_alone(machine, monkeypatch):
    from backend import places
    from backend.services import apps_place, pool_places

    outside = str(machine.tmp / "system")
    _web(machine, {"homes": outside, "vms": outside}, apps=outside)
    assert places.homes_root() == outside  # the web process reads its own file
    _in_door(monkeypatch)
    assert places.homes_root() == os.path.join(str(machine.store), "homes")  # nothing recorded: the default
    assert apps_place.root() == (os.path.join(str(machine.store), "appdata"), False)  # never chosen there
    assert apps_place.roots() == [os.path.realpath(os.path.join(str(machine.store), "appdata"))]
    monkeypatch.setattr(pool_places.system_disk, "applies", lambda: True)
    monkeypatch.setattr(pool_places.system_disk, "first_pool", lambda: str(machine.store / "tank"))
    assert pool_places.vms_root(str(machine.data)) == str(machine.data / "vms")
    assert json.loads((machine.data / "storage" / "places.json").read_text())["vms"] == outside  # not written
    os.makedirs(door_places.FOLDER)
    with open(door_places.PATH, "w") as f:
        json.dump({"homes": str(machine.store / "tank" / "homes"), "vms": str(machine.store / "tank" / "vms")}, f)
    assert places.homes_root() == str(machine.store / "tank" / "homes")
    assert pool_places.vms_root(str(machine.data)) == str(machine.store / "tank" / "vms")


def test_a_home_in_the_door_is_the_records_root_and_the_name(machine, monkeypatch):
    from backend.services import user_spaces

    monkeypatch.setattr(
        "backend.users_db.get_user_by_username", lambda u: {"username": u, "home_directory": "/etc/sudoers.d"}
    )
    assert user_spaces.home_of("ana") == "/etc/sudoers.d"  # the web process keeps its hand-picked folder
    _in_door(monkeypatch)
    assert user_spaces.home_of("Ana") == os.path.join(str(machine.store), "homes", "ana")


def test_files_home_makes_the_folder_under_the_records_root(machine, monkeypatch):
    from backend.services import smb_accounts, user_spaces

    os.makedirs(door_places.FOLDER)
    with open(door_places.PATH, "w") as f:
        json.dump({"homes": str(machine.store / "tank" / "homes")}, f)
    _web(machine, {"homes": str(machine.tmp / "system")})
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda u: {"username": u, "home_directory": "/etc"})
    monkeypatch.setattr(user_spaces, "_btrfs", lambda args: False)
    monkeypatch.setattr(user_spaces.fs_quota, "zfs_child_dataset", lambda *a: None)
    monkeypatch.setattr(user_spaces.fs_quota, "apply", lambda home, n: {"enforced": False, "reason": "test"})
    monkeypatch.setattr(user_spaces, "_serves_files", lambda: True)
    given = []
    monkeypatch.setattr(user_spaces.owned, "to_person", lambda folder, uid: given.append((folder, uid)) or True)
    (machine.data / "smb_accounts.json").write_text(json.dumps({"uids": {"ana": 20001, "bob": 0}, "next": 20002}))
    _in_door(monkeypatch)

    def home(username):
        return host_door.handle(
            {"op": "files.home", "args": {"username": username, "quota_bytes": 0, "only_limit": False}}, 0
        )

    got = home("ana")
    assert got["ok"] and got["result"]["home"] == str(machine.store / "tank" / "homes" / "ana")
    assert (machine.store / "tank" / "homes" / "ana").is_dir() and not (machine.tmp / "system").exists()
    assert given == [(str(machine.store / "tank" / "homes" / "ana"), 20001)]
    # a number from the web process's file that is not Kiboto's is never handed a folder
    assert home("bob")["ok"] is False and len(given) == 1
    with pytest.raises(ValueError):
        smb_accounts.uid_of("bob")


def test_retire_home_acts_only_under_the_records_root(machine, monkeypatch):
    os.makedirs(door_places.FOLDER)
    with open(door_places.PATH, "w") as f:
        json.dump({"homes": str(machine.store / "tank" / "homes")}, f)
    planted = machine.tmp / "system" / "gone"
    planted.mkdir(parents=True)
    (machine.store / "tank" / "homes" / "gone").mkdir(parents=True)
    _web(machine, {"homes": str(machine.tmp / "system")})
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda u: None)
    monkeypatch.setattr("backend.services.user_spaces._btrfs", lambda args: False)
    monkeypatch.setattr("backend.services.user_spaces._own_dataset", lambda path: None)
    _in_door(monkeypatch)
    got = host_door.handle(
        {"op": "files.retire_home", "args": {"username": "gone", "files": "delete", "give_to": "", "aside": False}},
        0,
    )
    assert got == {"ok": True, "result": {"files": "deleted"}}
    assert planted.is_dir() and not (machine.store / "tank" / "homes" / "gone").exists()


def test_app_folders_in_the_door_are_only_under_its_own_apps_place(machine, monkeypatch):
    from backend.services import app_folders_root

    planted = machine.tmp / "system" / "app" / "vol"
    planted.mkdir(parents=True)
    _web(machine, apps=str(machine.tmp / "system"))
    _in_door(monkeypatch)
    got = host_door.handle({"op": "apps.chown_app_dir", "args": {"target": str(planted), "uid": 20001, "gid": 100}}, 0)
    assert got["ok"] is False
    os.makedirs(door_places.FOLDER)
    with open(door_places.PATH, "w") as f:
        json.dump({"apps": str(machine.store / "tank" / "appdata")}, f)
    inside = machine.store / "tank" / "appdata" / "app" / "vol"
    inside.mkdir(parents=True)
    assert app_folders_root.app_folder(str(inside), mounted=False) == os.path.realpath(str(inside))
    with pytest.raises(PermissionError):
        app_folders_root.app_folder(str(planted), mounted=False)


def test_samba_names_must_be_peoples_accounts(machine, monkeypatch):
    from backend.services import samba_host

    accounts = {"ana": 20001, "sshd": 104, "nobody": 65534, "Kib": 20002}
    monkeypatch.setattr(
        host_door.pwd,
        "getpwnam",
        lambda n: types.SimpleNamespace(pw_uid=accounts[n]) if n in accounts else (_ for _ in ()).throw(KeyError(n)),
    )
    done = []
    monkeypatch.setattr(samba_host, "remove", lambda name: done.append(("remove", name)) or True)
    monkeypatch.setattr(samba_host, "set_enabled", lambda name, enabled: done.append(("enabled", name)) or True)
    monkeypatch.setattr(
        samba_host, "set_password", lambda name, number, password: done.append(("password", name)) or True
    )

    def op(what, **args):
        return host_door.handle({"op": f"samba.{what}", "args": args}, 0)

    assert op("remove", name="ana")["ok"] and op("set_enabled", name="ana", enabled=False)["ok"]
    assert op("set_password", name="newcomer", number=20005, password="pw-for-test")["ok"]  # made with its number
    for what, args in (
        ("remove", {"name": "sshd"}),
        ("remove", {"name": "nobody"}),
        ("remove", {"name": "root"}),
        ("remove", {"name": "kiboto"}),
        ("remove", {"name": "kibadmin"}),
        ("remove", {"name": "nosuchperson"}),
        ("set_enabled", {"name": "sshd", "enabled": True}),
        ("set_enabled", {"name": "nosuchperson", "enabled": True}),
        ("set_password", {"name": "sshd", "number": 20003, "password": "pw-for-test"}),
        ("set_password", {"name": "KIBADMIN", "number": 20003, "password": "pw-for-test"}),
        ("set_password", {"name": "ana", "number": 104, "password": "pw-for-test"}),
    ):
        assert op(what, **args)["ok"] is False, (what, args)
    assert done == [("remove", "ana"), ("enabled", "ana"), ("password", "newcomer")]


def test_hand_back_gives_files_only_to_people_and_the_file_server(machine, monkeypatch):
    from backend import owned

    ids = {"kiboto": (990, 990), "nobody": (65534, 65534)}
    monkeypatch.setattr(
        host_door.pwd,
        "getpwnam",
        lambda n: (
            types.SimpleNamespace(pw_uid=ids[n][0], pw_gid=ids[n][1])
            if n in ids
            else (_ for _ in ()).throw(KeyError(n))
        ),
    )
    handed = []
    monkeypatch.setattr(owned, "_hand", lambda path, uid, gid, expect=None: handed.append((uid, gid)))
    inside = str(machine.store / "tank" / "f.txt")
    (machine.store / "tank" / "f.txt").write_text("made by Kiboto")

    def back(uid, gid):
        return host_door.handle({"op": "files.hand_back", "args": {"path": inside, "uid": uid, "gid": gid}}, 0)

    assert back(20001, 100)["ok"] and back(65534, 65534)["ok"] and back(20001, 990)["ok"]
    assert back(990, 990) == {"ok": True, "result": None}  # the web process's own: left as it is
    for uid, gid in ((0, 100), (20001, 0), (1000, 100), (104, 100), (20001, 4), (60000, 100)):
        assert back(uid, gid)["ok"] is False, (uid, gid)
    assert handed == [(20001, 100), (65534, 65534), (20001, 990)]


def test_live_pools_are_what_the_kernel_mounted_under_the_storage_root(machine):
    root = os.path.realpath(str(machine.store))
    info = machine.tmp / "mountinfo"
    lines = [
        f"30 1 0:40 / {root}/tank rw - zfs tank rw",
        f"31 30 0:41 / {root}/tank/homes rw - zfs tank/homes rw",
        f"32 1 8:17 / {root}/fast rw - btrfs /dev/sdb1 rw",
        f"33 32 8:33 / {root}/fast/inner rw - ext4 /dev/sdc1 rw",
        f"34 1 0:42 / {root}/merged rw - fuse.mergerfs merged rw",
        f"35 1 0:43 / {root}/elsewhere rw - zfs tank/elsewhere rw",
        "36 1 8:49 / /etc/kiboto rw - ext4 /dev/sdd1 rw",
        f"37 1 8:50 / {root} rw - ext4 /dev/sde1 rw",
        f"38 1 8:51 / {root}/my\\040pool rw - xfs /dev/sdf1 rw",
        "short line",
    ]
    info.write_text("\n".join(lines) + "\n")
    assert door_places.live_pools(str(info)) == [f"{root}/fast", f"{root}/my pool", f"{root}/tank"]
    assert door_places.live_pools(str(machine.tmp / "no-mountinfo")) == []


def test_a_pool_made_through_the_door_gets_the_places_not_recorded_yet(machine, monkeypatch):
    from backend.services import web_user

    pool = machine.store / "tank"
    tops = [[], [str(pool)]]
    monkeypatch.setattr(door_places, "live_pools", lambda: tops.pop(0))
    monkeypatch.setattr(door_places.os.path, "ismount", lambda p: p == os.path.realpath(str(pool)))
    monkeypatch.setattr(door_places.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(web_user, "let_into_pools", lambda *a, **k: 1)
    os.makedirs(door_places.FOLDER)
    with open(door_places.PATH, "w") as f:
        json.dump({"homes": str(machine.store / "old" / "homes")}, f)
    op = host_door._let_in_after(lambda **kw: {"status": "provisioned"})
    assert op(name="tank") == {"status": "provisioned"}
    real = os.path.realpath(str(pool))
    assert door_places._load() == {
        "homes": str(machine.store / "old" / "homes"),  # recorded before: it stays
        "apps": os.path.join(real, "appdata"),
        "vms": os.path.join(real, "vms"),
    }


def test_filling_from_a_pool_follows_the_web_processs_choices(machine, monkeypatch):
    pool = os.path.realpath(str(machine.store / "tank"))
    monkeypatch.setattr(door_places.os.path, "ismount", lambda p: p == pool)
    monkeypatch.setattr(door_places.runtime, "managed_host", lambda: False)
    assert door_places.fill_from_pool(str(machine.tmp)) == {}  # not inside the storage folders
    assert door_places.fill_from_pool(str(machine.store / "nothing-mounted")) == {}
    assert door_places.fill_from_pool(pool) == {"apps": os.path.join(pool, "appdata")}  # homes stay the default
    monkeypatch.setattr(door_places.runtime, "managed_host", lambda: True)
    (machine.data / "vms" / "vm-1").mkdir(parents=True)  # machines already in the data folder stay there
    assert door_places.fill_from_pool(pool) == {"homes": os.path.join(pool, "homes"), "vms": str(machine.data / "vms")}
    assert door_places.fill_from_pool(pool) == {}


def test_the_door_takes_the_places_at_its_start(machine, monkeypatch, caplog):
    from backend import runtime

    _web(machine, {"homes": str(machine.store / "tank" / "homes")})
    monkeypatch.setattr(runtime, "native", lambda: False)
    host_door._places_at_start()
    assert not os.path.exists(door_places.PATH)  # never in a container
    monkeypatch.setattr(runtime, "native", lambda: True)
    host_door._places_at_start()
    assert door_places.recorded("homes") == str(machine.store / "tank" / "homes")
    monkeypatch.setattr(door_places, "adopt_at_start", lambda: (_ for _ in ()).throw(OSError("read-only")))
    host_door._places_at_start()
    assert "was not made" in caplog.text
