"""On a managed host the system disk holds no private folders either: a person added before any pool
has their folder made on the first pool, one made on the system disk earlier stays and says so, and
other hosts make folders where they always did."""

import os
import uuid

import pytest

from backend import config, runtime
from backend.hardware.pal import pool_registry, system_disk
from backend.services import pool_places, user_spaces
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def box(tmp_path, monkeypatch):
    mark = tmp_path / "managed"
    mark.write_text("x")
    monkeypatch.setattr(runtime, "CONTAINER_MARKS", (str(tmp_path / "none"),))
    monkeypatch.setattr(runtime, "MANAGED_MARK", str(mark))
    monkeypatch.setattr(runtime, "SETTINGS", type("S", (), {"containerized": False})())
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    main = tmp_path / "storage"
    tank = main / "tank"
    tank.mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(main))
    rows: list[dict] = []
    monkeypatch.setattr(pool_registry, "load", lambda: [dict(r) for r in rows])
    real = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda p: str(p) == str(tank) or real(p))
    # no btrfs, zfs or file server of this machine is asked (rule 21)
    monkeypatch.setattr(user_spaces, "_btrfs", lambda args, **_kw: False)
    monkeypatch.setattr(user_spaces.fs_quota, "zfs_child_dataset", lambda *a, **_kw: None)
    monkeypatch.setattr(user_spaces, "_serves_files", lambda: False)
    monkeypatch.setattr(user_spaces, "_through_door", lambda: False)
    monkeypatch.setattr(user_spaces.owned, "grant_web_user", lambda *a, **_kw: None)
    # the users table is shared by the test run: each test's people have names of their own, and only
    # they are "everyone" here
    tag = "hs" + uuid.uuid4().hex[:6]
    from backend import users_db

    real_list = users_db.list_users
    monkeypatch.setattr(
        users_db, "list_users", lambda *a, **kw: [u for u in real_list(*a, **kw) if u["username"].startswith(tag)]
    )
    return type("Box", (), {"main": str(main), "tank": str(tank), "rows": rows, "n": lambda self, x: tag + x})()


def test_before_any_pool_no_private_folder_is_made_on_the_system_disk(box):
    create_user(box.n("_sam"), "sam", "long-enough-pass-1", role_id="share_user")
    home = os.path.join(box.main, "homes", box.n("_sam"))
    assert system_disk.home_place(home) == "waits"
    with pytest.raises(user_spaces.HomeWaits) as e:
        user_spaces.ensure_home(box.n("_sam"))
    assert isinstance(e.value, OSError) and e.value.text["msg_key"] == "srv.home_waits_for_pool"
    with pytest.raises(user_spaces.HomeWaits):
        user_spaces.make_home(box.n("_sam"))  # the host door's side asks the same
    assert not os.path.exists(home)
    assert user_spaces.set_quota(box.n("_sam"), 5 * 2**30) is False  # the account keeps the limit
    assert not os.path.exists(home)


def test_the_first_pool_gets_the_folders_of_people_added_before_it(box):
    create_user(box.n("_sam"), "sam", "long-enough-pass-1", role_id="share_user")
    create_user(box.n("_ann"), "ann", "long-enough-pass-1", role_id="share_user")
    box.rows.append({"name": "tank", "mountpoint": box.tank, "ejected": False})
    out = pool_places.settle()
    new = os.path.join(box.tank, "homes")
    assert out["homes"] == new and {box.n("_sam"), box.n("_ann")} <= set(out["made"])
    for name in (box.n("_sam"), box.n("_ann")):
        assert get_user_by_username(name)["home_directory"] == os.path.join(new, name)
        assert os.path.isdir(os.path.join(new, name))
        assert system_disk.home_place(os.path.join(new, name)) == ""
    assert not os.path.exists(os.path.join(box.main, "homes", box.n("_sam")))
    # a person added now gets their folder on the pool straight away
    create_user(box.n("_zoe"), "zoe", "long-enough-pass-1", role_id="share_user")
    assert user_spaces.ensure_home(box.n("_zoe"))["home"] == os.path.join(new, box.n("_zoe"))


def test_a_folder_that_could_not_be_made_is_said_and_the_rest_are_made(box, monkeypatch):
    create_user(box.n("_sam"), "sam", "long-enough-pass-1", role_id="share_user")
    create_user(box.n("_ann"), "ann", "long-enough-pass-1", role_id="share_user")
    box.rows.append({"name": "tank", "mountpoint": box.tank, "ejected": False})
    real = user_spaces.ensure_home

    def flaky(name, quota_bytes=0, **_kw):
        if name == box.n("_sam"):
            raise RuntimeError("the door refused it")
        return real(name, quota_bytes)

    monkeypatch.setattr(user_spaces, "ensure_home", flaky)
    out = pool_places.settle()
    assert box.n("_ann") in out["made"] and box.n("_sam") not in out["made"]


def test_a_folder_made_on_the_system_disk_earlier_stays_and_is_named(box):
    create_user(box.n("_old"), "old", "long-enough-pass-1", role_id="share_user")
    home = os.path.join(box.main, "homes", box.n("_old"))
    os.makedirs(home)
    with open(os.path.join(home, "notes.txt"), "w") as f:
        f.write("mine")
    assert system_disk.home_place(home) == "system_disk"
    assert user_spaces.ensure_home(box.n("_old"))["home"] == home  # used as it is, never refused
    box.rows.append({"name": "tank", "mountpoint": box.tank, "ejected": False})
    pool_places.settle()
    assert os.path.isfile(os.path.join(home, "notes.txt"))  # it has files: it stays
    assert system_disk.home_place(home) == "system_disk"


def test_a_pool_folder_is_judged_by_its_words_alone(box, monkeypatch):
    box.rows.append({"name": "tank", "mountpoint": box.tank, "ejected": False})
    monkeypatch.setattr(os.path, "isdir", lambda p: pytest.fail(f"read {p}"))
    monkeypatch.setattr(os.path, "realpath", lambda p: pytest.fail(f"read {p}"))
    assert system_disk.home_place(os.path.join(box.tank, "homes", "sam")) == ""
    assert system_disk.home_place("") == ""


def test_other_hosts_make_folders_where_they_always_did(box, monkeypatch):
    monkeypatch.setattr(runtime, "MANAGED_MARK", os.path.join(box.main, "no-mark"))
    create_user(box.n("_deb"), "deb", "long-enough-pass-1", role_id="share_user")
    home = os.path.join(box.main, "homes", box.n("_deb"))
    assert system_disk.home_place(home) == ""
    assert user_spaces.ensure_home(box.n("_deb"))["home"] == home and os.path.isdir(home)


def test_the_people_list_says_where_each_folder_stands(box):
    from backend.api import auth

    create_user(box.n("_sam"), "sam", "long-enough-pass-1", role_id="share_user")
    rows = {u["username"]: u for u in auth.get_users_list(None)["users"]}
    assert rows[box.n("_sam")]["home_place"] == "waits"
    assert auth._home_place({"username": "", "home_directory": ""}) == ""
    box.rows.append({"name": "tank", "mountpoint": box.tank, "ejected": False})
    pool_places.settle()
    rows = {u["username"]: u for u in auth.get_users_list(None)["users"]}
    assert rows[box.n("_sam")]["home_place"] == ""


def test_adding_a_person_before_any_pool_is_not_a_failure(client, auth_headers, monkeypatch):
    import uuid

    from backend.api import auth

    seen: list[str] = []
    monkeypatch.setattr(auth.logger, "info", lambda msg, *a, **_kw: seen.append(msg % a))

    def waits(name, quota_bytes=0, **_kw):
        raise user_spaces.HomeWaits("/mnt/storage/homes/" + name)

    monkeypatch.setattr(user_spaces, "ensure_home", waits)
    name = "hs" + uuid.uuid4().hex[:8]
    body = {"username": name, "password": "Long-Enough-Pass-74", "role_id": "share_user"}
    r = client.post("/api/users", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert any(name in m and "first storage pool" in m for m in seen)
