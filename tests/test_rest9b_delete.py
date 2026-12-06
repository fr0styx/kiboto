"""Kiboto OS: deleting a person while the root service is down is refused before anything changes;
what a deletion still could not finish is said; the root service takes a deleted person's
left-over machine account out at its next start."""

import io
import json
import logging
import os
import types

import pytest

from backend import config, door, runtime, users_db
from backend.services import admin_second_steps, host_door, machine_accounts, person_delete, samba_host, user_spaces
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def pool(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "pool"))
    monkeypatch.setattr(user_spaces.fs_quota, "mount_for", lambda path, mounts=None, **_kw: None)
    return tmp_path / "pool"


@pytest.fixture
def kiboto_os(monkeypatch):
    """The web process without root (Kiboto OS); the door answers or not as `up["now"]` says."""
    up = {"now": False}
    pings = []
    monkeypatch.setattr(runtime, "without_root", lambda: True)
    monkeypatch.setattr(door, "answers", lambda sock=None, **_kw: pings.append(1) or up["now"])
    return types.SimpleNamespace(up=up, pings=pings)


def _person(name):
    user = get_user_by_username(name) or create_user(name, name.title(), "Some-Pass-12345", role_id="kid")
    home = user_spaces.ensure_home(name)["home"]
    with open(os.path.join(home, "essay.txt"), "w") as f:
        f.write("photosynthesis")
    return user, home


def test_door_down_refuses_and_nothing_changes(client, auth_headers, pool, kiboto_os, monkeypatch):
    removed = []
    monkeypatch.setattr(samba_host, "remove", lambda name, do=None, **_kw: removed.append(name) or True)
    user, home = _person("r9b_lea")
    r = client.delete(f"/api/users/{user['id']}", params={"files": "keep"}, headers=auth_headers)
    assert r.status_code == 503, r.text
    body = r.json()
    assert body["error"] == "root_service_down" and "Try again in a moment" in body["detail"]
    assert body["text"] == {"msg_key": "srv.person_delete_door_down", "params": {}}  # gitleaks:allow (a text key)
    assert get_user_by_username("r9b_lea") and os.path.isfile(os.path.join(home, "essay.txt"))
    assert removed == [] and kiboto_os.pings == [1]


def test_door_up_deletes_as_before(client, auth_headers, pool, kiboto_os):
    kiboto_os.up["now"] = True
    user, home = _person("r9b_tom")
    r = client.delete(f"/api/users/{user['id']}", params={"files": "keep"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["files"]["files"] == "kept"
    assert "machine_account" not in r.json().get("unfinished", [])  # the test database has no chat tables
    assert get_user_by_username("r9b_tom") is None and not os.path.exists(home)


def test_a_missing_person_is_not_found_without_asking_the_door(client, auth_headers, kiboto_os):
    r = client.delete("/api/users/no-such-id", params={"files": "keep"}, headers=auth_headers)
    assert r.status_code == 404 and kiboto_os.pings == []


def test_off_kiboto_os_the_door_is_not_asked(monkeypatch):
    monkeypatch.setattr(runtime, "without_root", lambda: False)
    monkeypatch.setattr(door, "answers", lambda sock=None, **_kw: pytest.fail("asked the door"))
    assert person_delete.refused() is None


def test_what_could_not_be_erased_is_said_and_logged(client, auth_headers, pool, kiboto_os, monkeypatch):
    kiboto_os.up["now"] = True
    from backend.services import ai_conversations_db

    def stopped(*_a, **_kw):
        raise RuntimeError("file is not a database")

    monkeypatch.setattr(ai_conversations_db, "clear_all_conversations", stopped)
    events = []
    import backend.api.auth as auth_api

    real = auth_api.log_security_event
    monkeypatch.setattr(
        auth_api, "log_security_event", lambda kind, *a, **kw: events.append((kind, kw)) or real(kind, *a, **kw)
    )
    user, _home = _person("r9b_ida")
    r = client.delete(f"/api/users/{user['id']}", params={"files": "keep"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert "chats" in r.json()["unfinished"]
    deleted = [kw for kind, kw in events if kind == "user.deleted"]
    assert deleted and "chats" in deleted[0]["details"]["unfinished"]
    assert get_user_by_username("r9b_ida") is None


def test_unfinished_names_a_machine_account_left_on_kiboto_os(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(samba_host, "account_left", lambda name, lookup=None, **_kw: name == "lea")
    erased = {"chats": {"error": "x"}, "index": {"removed": 2}, "ai_log": 3}
    assert person_delete.unfinished("lea", erased) == ["chats", "machine_account"]
    assert person_delete.unfinished("tom", {}) == []
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert person_delete.unfinished("lea", None) == []


def _pw(name, uid, gecos="", gid=100, shell="/usr/sbin/nologin"):
    return types.SimpleNamespace(pw_name=name, pw_uid=uid, pw_gecos=gecos, pw_gid=gid, pw_shell=shell)


def test_account_left_reads_only_persons_numbers():
    mark = machine_accounts.MARK
    accounts = {
        "lea": _pw("lea", 20003, mark),
        "sshd": _pw("sshd", 105, mark),
        "big": _pw("big", 65534, mark),
        "bob": _pw("bob", 25000, "Bob"),  # made by hand: never "left"
    }

    def lookup(name):
        return accounts[name]

    assert samba_host.account_left("Lea", lookup) is True
    assert samba_host.account_left("sshd", lookup) is False
    assert samba_host.account_left("big", lookup) is False
    assert samba_host.account_left("bob", lookup) is False
    assert samba_host.account_left("gone", lookup) is False  # no account: nothing left
    assert samba_host.account_left("kibadmin", lookup) is False
    assert samba_host.account_left("-rf", lookup) is False


class Tools:
    """The account tools, recorded; `fail` names commands that fail ("userdel stuck")."""

    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def __call__(self, cmd, feed=None, timeout=20, **_kw):
        self.calls.append(cmd)
        if " ".join(cmd[:2]) in self.fail or cmd[0] in self.fail:
            return 1, "", "busy"
        if cmd[:2] == ["id", "-u"]:
            return 1, "", "no such user"
        return 0, "", ""


def test_accounts_kiboto_makes_and_removes_are_recorded():
    tools = Tools()
    samba_host.ensure_accounts({"ana": 20001}, tools)
    made = [c for c in tools.calls if c[0] == "useradd"]
    assert made and made[0][-3:] == ["-c", machine_accounts.MARK, "ana"]
    assert machine_accounts.listed() == {"ana": 20001}

    def with_ana(cmd, *a, **_kw):
        if cmd == ["getent", "passwd", "ana"]:
            return 0, f"ana:x:20001:100:{machine_accounts.MARK}:/:/usr/sbin/nologin", ""
        return tools(cmd)

    samba_host.remove("ana", with_ana)
    assert ["userdel", "ana"] in tools.calls and machine_accounts.listed() == {}
    samba_host.ensure_accounts({"bo": 20002}, Tools(fail=("useradd",)))
    assert machine_accounts.listed() == {}  # not made: not recorded
    machine_accounts.made("root", 0)  # never a number outside the range
    assert machine_accounts.listed() == {}


def _adopted():
    with open(machine_accounts.ADOPTED, "w") as f:
        f.write("1\n")


def test_the_door_removes_only_what_kiboto_made(caplog):
    _adopted()
    mark = machine_accounts.MARK
    for name, uid in (("lea", 20001), ("ben", 20003), ("eve", 20004), ("gone", 20005), ("stuck", 20006)):
        machine_accounts.made(name, uid)
    accounts = [
        _pw("root", 0),
        _pw("kiboto", 20000),
        _pw("lea", 20001, mark),  # still a person
        _pw("ben", 20003, mark),  # deleted while the root service was down
        _pw("eve", 20004, "Eve by hand"),  # the record's name, but not Kiboto's account any more
        _pw("stuck", 20006, mark),
        _pw("bob", 25000, "bob", 1000, "/bin/bash"),  # made by hand in the same range
        _pw("old", 20007, mark),  # a leftover from before the record: logged, never removed
    ]
    tools = Tools(fail=("userdel stuck",))
    with caplog.at_level(logging.WARNING, logger=samba_host.logger.name):
        gone = samba_host.tidy_accounts_here({"lea", "admin"}, accounts=accounts, do=tools)
    assert gone == ["ben"]
    said = caplog.text
    assert "old has a number in Kiboto's range" in said and "bob has a number in Kiboto's range" in said
    assert [c for c in tools.calls if c[0] in ("userdel", "smbpasswd")] == [
        ["smbpasswd", "-x", "ben"],
        ["userdel", "ben"],
        ["smbpasswd", "-x", "stuck"],
        ["userdel", "stuck"],
    ]
    assert machine_accounts.listed() == {"lea": 20001, "stuck": 20006}  # eve and gone are no longer Kiboto's
    with pytest.raises(ValueError):
        samba_host.tidy_accounts_here(set(), accounts=accounts, do=tools)


def test_a_record_that_cannot_be_read_removes_nothing(monkeypatch):
    _adopted()
    with open(machine_accounts.PATH, "w") as f:
        f.write("{not json")
    tools = Tools()
    with pytest.raises(RuntimeError):
        samba_host.tidy_accounts_here({"lea"}, accounts=[_pw("ben", 20003, machine_accounts.MARK)], do=tools)
    assert not [c for c in tools.calls if c[0] == "userdel"]


def test_existing_peoples_accounts_are_adopted_once():
    accounts = [
        _pw("lea", 20001),  # a person, made the way Kiboto makes them
        _pw("max", 20002, shell="/bin/bash"),  # a person, but with a sign-in shell: not adopted
        _pw("ida", 20003, gid=1000),  # a person, other group: not adopted
        _pw("old", 20004),  # no person any more: not adopted
        _pw("sam", 20005),  # a person, but marking fails
        _pw("bob", 25000, "bob", 1000, "/bin/bash"),
    ]
    tools = Tools()

    def do(cmd, *a, **_kw):
        tools.calls.append(cmd)
        return (1, "", "locked") if cmd[-1] == "sam" else (0, "", "")

    people = {"lea", "max", "ida", "sam", "admin"}
    assert machine_accounts.adopt_once_here(people, do, accounts) == 1
    assert machine_accounts.listed() == {"lea": 20001}
    assert ["usermod", "-c", machine_accounts.MARK, "lea"] in tools.calls
    assert machine_accounts.adopt_once_here(people, do, accounts) == 0  # once
    with pytest.raises(ValueError):
        os.remove(machine_accounts.ADOPTED)
        machine_accounts.adopt_once_here(set(), do, accounts)


def test_adoption_waits_when_the_record_cannot_be_written(monkeypatch):
    monkeypatch.setattr(machine_accounts, "_save", lambda accounts, **_kw: (_ for _ in ()).throw(OSError("ro")))
    assert machine_accounts.adopt_once_here({"lea"}, lambda cmd, *a, **_kw: (0, "", ""), [_pw("lea", 20001)]) == 0
    assert not os.path.exists(machine_accounts.ADOPTED)  # tried again at the next start


def test_ours_needs_the_number_and_the_marker():
    entries = {"lea": _pw("lea", 20001, machine_accounts.MARK + ",,,"), "eve": _pw("eve", 20002, "Eve")}
    assert machine_accounts.ours("lea", 20001, entries.__getitem__) is True
    assert machine_accounts.ours("lea", 20009, entries.__getitem__) is False
    assert machine_accounts.ours("eve", 20002, entries.__getitem__) is False
    assert machine_accounts.ours("nobody", 20003, entries.__getitem__) is False


def test_a_record_in_the_wrong_form_is_not_read_as_empty():
    with open(machine_accounts.PATH, "w") as f:
        f.write('{"accounts": []}')
    with pytest.raises(RuntimeError):
        machine_accounts.listed()


def test_the_door_runs_the_tidy_at_start(monkeypatch):
    tidied = []
    monkeypatch.setattr(samba_host, "active", lambda: False)
    monkeypatch.setattr(samba_host, "tidy_accounts_here", lambda people, **_kw: tidied.append(people) or ["ben"])
    assert host_door.people_accounts_at_start() == [] and tidied == []
    monkeypatch.setattr(samba_host, "active", lambda: True)
    monkeypatch.setattr(admin_second_steps, "names_in_database", lambda: {"lea"})
    assert host_door.people_accounts_at_start() == ["ben"] and tidied == [{"lea"}]

    def unreadable():
        raise RuntimeError("The accounts database could not be read (code 1).")

    monkeypatch.setattr(admin_second_steps, "names_in_database", unreadable)
    assert host_door.people_accounts_at_start() == [] and len(tidied) == 1  # nothing removed blind


def test_names_come_from_the_database_as_its_owner(monkeypatch):
    from backend.services import as_data_owner

    answers = {"now": (0, json.dumps(["Lea", "tom"]))}
    asked = []
    monkeypatch.setattr(as_data_owner, "run", lambda module, req, **_kw: asked.append(req) or answers["now"])
    assert admin_second_steps.names_in_database() == {"lea", "tom"}
    assert asked == [{"list": "names"}]
    for bad in ((1, ""), (0, "[]"), (0, "{}")):
        answers["now"] = bad
        with pytest.raises(RuntimeError):
            admin_second_steps.names_in_database()


def test_the_owner_side_lists_every_username(monkeypatch, capsys):
    create_user("r9b_ann", "Ann", "Some-Pass-12345", role_id="kid")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"list": "names"})))
    assert admin_second_steps.main([]) == 0
    assert "r9b_ann" in json.loads(capsys.readouterr().out)


def test_a_hand_made_account_of_the_same_name_survives_a_person_delete(client, auth_headers, pool, monkeypatch):
    """A person who got no machine account (one of that name was made by hand): deleting them in
    Kiboto leaves that account and its Samba entry alone, and the delete still succeeds."""
    calls = []

    def machine(cmd, feed=None, timeout=20, **_kw):
        calls.append(cmd)
        if cmd == ["getent", "passwd", "r9b_kai"]:
            return 0, "r9b_kai:x:25000:1000:Kai:/home/r9b_kai:/bin/bash", ""
        if cmd[:2] == ["id", "-u"]:
            return (0, "25000", "") if cmd[2] == "r9b_kai" else (1, "", "no such user")
        return 0, "", ""

    user, _home = _person("r9b_kai")
    # the file server engine on Kiboto OS takes a person out with samba_host.remove; nothing else of
    # the machine's file server is touched here
    engine = types.SimpleNamespace(
        sync_samba_user=lambda username, delete=False, **_kw: samba_host.remove(username, machine)
    )
    monkeypatch.setattr(users_db, "_SAMBA_ENGINE_GETTER", lambda: engine)
    monkeypatch.setattr(users_db, "_SAMBA_REFRESH_HOOK", None)
    r = client.delete(f"/api/users/{user['id']}", params={"files": "keep"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert "machine_account" not in r.json().get("unfinished", [])
    assert ["getent", "passwd", "r9b_kai"] in calls  # the delete did ask about the machine's account
    assert not [c for c in calls if c[0] == "userdel" or c[:2] == ["smbpasswd", "-x"]]
    assert get_user_by_username("r9b_kai") is None
