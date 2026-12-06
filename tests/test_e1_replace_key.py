"""E1: "Replace the key everywhere" makes a new data key and a new recovery key. The key before stays
sealed beside the new one until everything moved: the pools' key boxes at once, the AI databases
and the pools' settings copies at Kiboto's next start. A file still under the key before opens
with it until then."""

import json

import pytest

from backend import db_crypto, machine_key
from backend.services import host_basics, key_replace
from tests.test_machine_key import box  # noqa: F401 - the fixture is used by name

OLD = "the data key of before, long enough 1"
NEW = "the data key of after, long enough 22"


def test_a_new_data_key_and_recovery_key_with_the_old_one_kept_beside(box, monkeypatch):  # noqa: F811
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [])
    machine_key.ensure(box)
    old = machine_key.key_text(box)
    machine_key.written_down()
    out = machine_key.replace_data_key(box)
    assert out == {"ok": True, "pools": {}}
    new = machine_key.key_text(box)
    assert new != old and len(new) == 64
    assert machine_key.previous_text(box) == old
    st = machine_key.status(box)
    assert st["replacing"] is True and st["to_write_down"] is True and st["replaced_at"]
    # the new recovery key opens the new key, not the old one
    shown = machine_key.recovery_key_to_write_down()
    assert machine_key.unwrap(json.loads(machine_key.wrapped_text()), shown) == new


def test_not_twice_before_the_first_finished(box, monkeypatch):  # noqa: F811
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [])
    machine_key.ensure(box)
    machine_key.replace_data_key(box)
    with pytest.raises(machine_key.MachineKeyError, match="already"):
        machine_key.replace_data_key(box)
    assert machine_key.drop_previous(box) is True
    assert machine_key.previous_text(box) == "" and machine_key.status(box)["replacing"] is False
    assert machine_key.drop_previous(box) is False


def test_the_previous_key_that_cannot_be_opened_is_none(box, monkeypatch):  # noqa: F811
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [])
    machine_key.ensure(box)
    machine_key.replace_data_key(box)
    box.board = "another board"
    assert machine_key.previous_text(box) == ""


def test_each_pools_box_takes_the_new_key(monkeypatch):
    from backend.hardware.pal import pool_keybox

    rk = "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ"
    mine = pool_keybox.make("pool-key-1", OLD, machine_key.wrap(OLD, rk))
    theirs = pool_keybox.make("pool-key-2", "someone else's data key, long", machine_key.wrap(OLD, rk))
    boxes = {"tank": mine, "other": theirs, "plain": ""}
    monkeypatch.setattr(
        "backend.hardware.pal.pool_registry.load",
        lambda: [{"name": "tank"}, {"name": "other"}, {"name": "plain"}, {"name": "gone", "ejected": True}],
    )
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: boxes[row["name"]])
    stored = []
    monkeypatch.setattr(pool_keybox, "store", lambda row, key, do: stored.append((row["name"], key)) or True)
    rows = [{"name": "tank"}, {"name": "other"}, {"name": "plain"}, {"name": "gone", "ejected": True}]
    out = pool_keybox.to_new_key(rows, OLD, lambda *a, **k: (0, "", ""))
    assert out == {"tank": "done", "other": "none", "plain": "none"}
    assert stored == [("tank", "pool-key-1")]


def test_a_box_that_cannot_be_read_is_told(monkeypatch):
    from backend.hardware.pal import pool_keybox

    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [{"name": "tank"}])

    def broken(row, do):
        raise OSError("zfs get failed")

    monkeypatch.setattr(pool_keybox, "from_pool", broken)
    assert pool_keybox.to_new_key([{"name": "tank"}], OLD, lambda *a, **k: (0, "", "")) == {"tank": "zfs get failed"}


# --- the AI databases move at the next start ------------------------------------------------------
def _encrypted_chats(path, monkeypatch):
    from backend.services import ai_conversations_db as conv

    monkeypatch.setenv(db_crypto.KEY_ENV, OLD)
    conv.init_conversations_db(str(path))
    db_crypto.prepare(str(path))
    with conv.get_conv_db_connection(str(path)) as c:
        c.execute(
            "INSERT INTO conversations (id, user_id, title, created_at, updated_at) VALUES ('c1', 'u1', 'Plans', 1, 1)"
        )
    return conv


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(db_crypto, "_salts", {})
    monkeypatch.setattr(db_crypto, "_on_previous", {})


@pytest.mark.skipif(not db_crypto.HAVE_SQLCIPHER, reason="needs SQLCipher")
def test_a_database_under_the_key_before_opens_and_moves(tmp_path, monkeypatch, fresh):
    path = tmp_path / "ai_conversations.db"
    conv = _encrypted_chats(path, monkeypatch)
    assert db_crypto.is_encrypted(str(path))
    monkeypatch.setattr(db_crypto, "_salts", {})
    monkeypatch.setenv(db_crypto.KEY_ENV, NEW)  # the key was replaced
    monkeypatch.setattr(db_crypto, "_previous_key", lambda: OLD)
    # before prepare() moves it, it still opens (with the key before)
    with conv.get_conv_db_connection(str(path)) as c:
        assert c.execute("SELECT title FROM conversations").fetchone()[0] == "Plans"
    assert db_crypto.on_previous_key(str(path))
    assert db_crypto.prepare(str(path)) == "converted"
    assert not db_crypto.on_previous_key(str(path))
    monkeypatch.setattr(db_crypto, "_previous_key", lambda: "")
    monkeypatch.setattr(db_crypto, "_salts", {})
    with conv.get_conv_db_connection(str(path)) as c:  # now under the new key alone
        assert c.execute("SELECT title FROM conversations").fetchone()[0] == "Plans"


@pytest.mark.skipif(not db_crypto.HAVE_SQLCIPHER, reason="needs SQLCipher")
def test_without_the_key_before_it_stays_closed(tmp_path, monkeypatch, fresh):
    path = tmp_path / "ai_conversations.db"
    _encrypted_chats(path, monkeypatch)
    monkeypatch.setattr(db_crypto, "_salts", {})
    monkeypatch.setenv(db_crypto.KEY_ENV, NEW)
    monkeypatch.setattr(db_crypto, "_previous_key", lambda: "")
    with pytest.raises(db_crypto.DataKeyError):
        db_crypto.prepare(str(path))


# --- finishing at the start ------------------------------------------------------------------------
@pytest.fixture
def finishing(monkeypatch):
    seen = {"copies": 0, "dropped": 0}
    monkeypatch.setattr(machine_key, "status", lambda: {"replacing": True})
    monkeypatch.setattr(machine_key, "drop_previous", lambda: seen.__setitem__("dropped", seen["dropped"] + 1))
    monkeypatch.setattr(
        "backend.services.pool_copy.copy_if_due",
        lambda force=False: seen.__setitem__("copies", seen["copies"] + 1) or {"tank": "copied"},
    )
    monkeypatch.setattr(db_crypto, "_on_previous", {})
    return seen


def test_once_the_databases_moved_the_copies_are_written_and_the_key_before_goes(finishing):
    out = key_replace.finish(["/d/a.db", "/d/b.db"], wait=lambda path, t: None)
    assert out == {"done": True, "copies": {"tank": "copied"}}
    assert finishing == {"copies": 1, "dropped": 1}


def test_a_database_that_did_not_move_keeps_the_key_before(finishing):
    def stuck(path, t):
        raise db_crypto.DataKeyError("does not open")

    assert key_replace.finish(["/d/a.db"], wait=stuck)["done"] is False
    db_crypto._on_previous["/d/a.db"] = OLD
    assert key_replace.finish(["/d/a.db"], wait=lambda p, t: None)["done"] is False
    assert finishing == {"copies": 0, "dropped": 0}


def test_nothing_to_finish(monkeypatch):
    monkeypatch.setattr(machine_key, "status", lambda: {"replacing": False})
    assert key_replace.finish(["/d/a.db"], wait=lambda p, t: None)["done"] is False
    started = []
    monkeypatch.setattr(key_replace.threading, "Thread", lambda **k: started.append(k))
    key_replace.finish_in_background(["/d/a.db"])
    assert started == []


def test_a_waiting_replacement_finishes_on_a_thread(monkeypatch):
    monkeypatch.setattr(machine_key, "status", lambda: {"replacing": True})

    class T:
        def __init__(self, **k):
            self.k = k

        def start(self):
            started.append(self.k["name"])

    started = []
    monkeypatch.setattr(key_replace.threading, "Thread", T)
    key_replace.finish_in_background(["/d/a.db"])
    assert started == ["key-replace"]


# --- the page --------------------------------------------------------------------------------------
@pytest.mark.real_confirmations
def test_replacing_is_asked_first_and_kiboto_starts_again(box, client, auth_headers, monkeypatch):  # noqa: F811
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [])
    machine_key.ensure()
    monkeypatch.setattr(host_basics, "host_name", lambda: "attic")
    restarts = []
    monkeypatch.setattr(host_basics, "restart_kiboto", lambda: restarts.append(1) or True)
    url = "/api/system/machine/key/replace"
    r = client.post(url, headers=auth_headers)  # Kiboto OS: your own password first, checked by the door
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed" and restarts == []
    mine = {"current_password": "mine"}
    r = client.post(url, headers=auth_headers, json=mine)
    assert r.status_code == 428 and r.json()["action"] == "system.replace_data_key" and restarts == []
    token = client.post(
        "/api/confirmations", headers=auth_headers, json={"action": "system.replace_data_key", "target": "attic"}
    ).json()["token"]
    r = client.post(url, headers={**auth_headers, "X-Confirm-Token": token}, json=mine)
    body = r.json()
    assert r.status_code == 200 and body["replacing"] is True and body["restarting"] is True and restarts == [1]
    assert body["to_write_down"] is True and "key" not in json.dumps({k: v for k, v in body.items() if k != "pools"})


def test_the_door_moves_the_boxes_with_the_key(box, monkeypatch):  # noqa: F811
    from backend.hardware.pal import pool_keybox
    from backend.services import host_door

    monkeypatch.setattr(machine_key, "run", box)
    machine_key.ensure(box)
    old = machine_key.key_text(box)
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [{"name": "tank"}])
    seen = []
    monkeypatch.setattr(pool_keybox, "to_new_key", lambda rows, key, do: seen.append((rows, key)) or {"tank": "done"})
    assert host_door._replace_key() == {"ok": True, "pools": {"tank": "done"}}
    assert seen == [([{"name": "tank"}], old)]


def test_the_door_knows_the_replacement():
    from backend.services import host_door

    for op in ("keys.previous", "keys.drop_previous"):
        assert host_door.OPERATIONS[op].args == {}
    assert set(host_door.OPERATIONS["keys.replace"].args) == {"user_id", "password"}  # an administrator's word
