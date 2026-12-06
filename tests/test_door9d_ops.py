"""The host door, more operations (ADR 0006): the apps' names in the hosts file (OS9-DOOR-23), the
second sign-in step the password-gated operations check (OS9-DOOR-25), the smaller items of
OS9-DOOR-29 and the file server's checked settings at a reload. Root's actions are faked."""

import json
import os
import subprocess
import types
import uuid

import pytest

from backend import config, door, runtime, second_step_used, totp
from backend.hardware import usb_mount
from backend.hardware.pal import drive_replace, pool_live
from backend.passwords import hash_password
from backend.services import (
    admin_second_steps,
    app_hosts,
    as_data_owner,
    console_screen,
    copy_engine,
    host_door,
    kept_copies,
    samba_host,
    samba_trusted,
    ssh_admin,
)
from backend.services import admin_verifiers as av

LIVE_MEMBERS = pool_live.live_members  # conftest stubs it for every test; the real one is tested here
RIGHT = "Right-Pass-41"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
NEW_SECRET = "KRSXG5CTMVRXEZLUKRSXG5CTMVRXEZLU"
T = 1_800_000_000.0


def op(name, **args):
    return host_door.handle({"op": name, "args": args}, 0)


# --- hosts.apps (OS9-DOOR-23) --------------------------------------------------------------------
def test_only_plain_names_and_real_addresses_reach_the_hosts_file(tmp_path, monkeypatch):
    def box(name, ip):
        return {"State": "running", "Names": [name], "NetworkSettings": {"Networks": {"app": {"IPAddress": ip}}}}

    boxes = [
        box("/jellyfin", "172.18.0.5"),
        box("/v6app", "fd00::5"),
        box("/deb.debian.org", "172.18.0.6"),  # a dotted name would take that name over for root
        box("/sneaky\n", "172.18.0.7"),
        box("/two", "172.18.0.8 deb.debian.org"),  # a second word would be a second entry
        box("/zoned", "fe80::1%eth0 deb.debian.org"),
        box("/nothing", "not-an-address"),
    ]
    assert app_hosts.addresses(boxes) == {"jellyfin": "172.18.0.5", "v6app": "fd00::5"}
    hosts = tmp_path / "hosts"
    hosts.write_text("127.0.0.1\tlocalhost\n")
    monkeypatch.setattr(app_hosts.docker_client, "request", lambda *a, **k: (200, boxes))
    assert app_hosts._sync_here(str(hosts)) is True
    text = hosts.read_text()
    assert "jellyfin" in text and "debian" not in text and "sneaky" not in text and "two" not in text


# --- the second sign-in step (OS9-DOOR-25) -------------------------------------------------------
@pytest.fixture
def steps(tmp_path, monkeypatch):
    """Root's two copies in a folder of the test's own, the clock of the codes held still, and the
    account part of the root check (active, administrator) answering yes."""
    etc = tmp_path / "etc"
    etc.mkdir()
    monkeypatch.setattr(av, "PATH", str(etc / "admin-verifiers.json"))
    monkeypatch.setattr(av, "SEEDED", str(etc / "admin-verifiers.seeded"))
    (etc / "admin-verifiers.seeded").write_text("1\n")
    monkeypatch.setattr(admin_second_steps, "PATH", str(etc / "second-steps.json"))
    monkeypatch.setattr(admin_second_steps, "SEEDED", str(etc / "second-steps.seeded"))
    (etc / "second-steps.seeded").write_text("1\n")
    monkeypatch.setattr(totp, "time", types.SimpleNamespace(time=lambda: T))
    monkeypatch.setattr(totp, "_REPLAY_CACHE", {})
    monkeypatch.setattr(av, "_failures", {})
    db = {"answer": "yes\n", "people": {}, "asked": [], "ids": ["adm"]}

    def run(module, req):
        db["asked"].append((module, req))
        if module == "backend.services.admin_second_steps" and req.get("list") == "ids":
            return 0, json.dumps(db["ids"])
        if module == "backend.services.admin_second_steps":
            return 0, json.dumps(db["people"])
        return 0, db["answer"]

    monkeypatch.setattr(as_data_owner, "run", run)
    av.record_here("add", "adm", "admin", hash_password(RIGHT), "", "")  # the first administrator
    return db


def code(secret=SECRET, step=0):
    return totp.generate_totp_code(secret, for_time=T + step * 30)


def copy_of_steps():
    with open(admin_second_steps.PATH, encoding="utf-8") as f:
        return json.load(f)["people"]


def turn_on(user_id, secret=SECRET, **kw):
    args = {"secret": secret, "codes": [], "current_code": "", "password": "", "actor_id": ""}
    args.update(kw)
    args.setdefault("code", code(secret) if "code" not in kw else kw["code"])
    return op("accounts.second_step", change="on", user_id=user_id, **args)


def test_the_root_check_takes_the_code_from_roots_own_copy(steps):
    assert ssh_admin._reauth("adm", RIGHT, "") is True  # no step in the copy: the password alone
    assert turn_on("adm", password=RIGHT)["ok"]
    assert os.stat(admin_second_steps.PATH).st_mode & 0o777 == 0o600
    # the accounts database answers yes whatever it holds (a taken-over web process emptied it)
    assert ssh_admin._reauth("adm", RIGHT, "") is False
    assert ssh_admin._reauth("adm", RIGHT, "000000") is False
    assert ssh_admin._reauth("adm", RIGHT, code(step=1)) is True
    assert ssh_admin._reauth("adm", RIGHT, code(step=1)) is False  # the same code once only


def test_a_recovery_code_works_once_for_root_work(steps):
    hashes = [totp.hash_recovery_code("ABCD-EFGH-IJKL")]
    assert turn_on("adm", codes=hashes, password=RIGHT)["ok"]
    assert admin_second_steps.check_here("adm", "ABCD-EFGH-IJKL") is True
    assert copy_of_steps()["adm"]["codes"] == []
    assert admin_second_steps.check_here("adm", "ABCD-EFGH-IJKL") is False


def test_an_administrators_step_changes_only_with_their_password_and_code(steps):
    refused = turn_on("adm", password="wrong")
    assert refused["ok"] is False and "password" in refused["error"]
    assert turn_on("adm", code="123456", password=RIGHT)["ok"] is False  # not from the new authenticator
    assert turn_on("adm", secret="not base32!", code="123456", password=RIGHT)["ok"] is False
    assert turn_on("adm", codes=["short"], password=RIGHT)["ok"] is False
    assert not os.path.exists(admin_second_steps.PATH)
    assert turn_on("adm", password=RIGHT)["ok"]
    # replacing it (or putting the web process's own in its place) needs a code from the current one
    assert turn_on("adm", secret=NEW_SECRET, password=RIGHT)["ok"] is False
    assert copy_of_steps()["adm"]["secret"] == SECRET
    assert turn_on("adm", secret=NEW_SECRET, password=RIGHT, current_code=code(step=-1))["ok"]
    assert copy_of_steps()["adm"]["secret"] == NEW_SECRET


def test_turning_it_off_for_an_administrator(steps):
    assert turn_on("adm", password=RIGHT)["ok"]

    def off(**kw):
        args = {"secret": "", "codes": [], "code": "", "current_code": "", "password": "", "actor_id": ""}
        return op("accounts.second_step", change="off", user_id="adm", **{**args, **kw})

    assert off(password=RIGHT)["ok"] is False  # no code
    assert off(code=code(step=-1), password="wrong")["ok"] is False
    assert off(actor_id="someone", password=RIGHT)["ok"] is False  # not an administrator of root's copy
    assert "adm" in copy_of_steps()
    av.record_here("add", "adm2", "second", hash_password("Other-Pass-9"), "adm", RIGHT)
    assert off(actor_id="adm2", password="wrong")["ok"] is False
    assert off(actor_id="adm2", password="Other-Pass-9")["result"] == {"recorded": True}  # a lost phone
    assert "adm" not in copy_of_steps()
    assert off(code=code(), password=RIGHT)["result"] == {"recorded": False}  # nothing left to turn off


def test_a_person_who_is_no_administrator_gates_no_root_work(steps):
    assert turn_on("kid")["ok"]  # their own code is all that is asked
    assert turn_on("kid", secret=NEW_SECRET)["ok"]
    args = {"secret": "", "codes": [], "code": "", "current_code": "", "password": "", "actor_id": "x"}
    assert op("accounts.second_step", change="off", user_id="kid", **args)["result"] == {"recorded": True}
    assert op("accounts.second_step", change="sideways", user_id="kid", **args)["ok"] is False


def test_a_used_recovery_code_leaves_roots_copy(steps):
    hashes = [totp.hash_recovery_code("AAAA-BBBB-CCCC"), totp.hash_recovery_code("DDDD-EEEE-FFFF")]
    assert turn_on("adm", codes=hashes, password=RIGHT)["ok"]
    args = {"secret": "", "codes": [], "current_code": "", "password": "", "actor_id": ""}
    used = op("accounts.second_step", change="used", user_id="adm", code="AAAA-BBBB-CCCC", **args)
    assert used["result"] == {"recorded": True} and len(copy_of_steps()["adm"]["codes"]) == 1
    again = op("accounts.second_step", change="used", user_id="adm", code="AAAA-BBBB-CCCC", **args)
    assert again["result"] == {"recorded": False}
    nobody = op("accounts.second_step", change="used", user_id="kid", code="AAAA-BBBB-CCCC", **args)
    assert nobody["result"] == {"recorded": False}


def test_the_copy_is_filled_once_from_the_accounts_database(steps):
    os.remove(admin_second_steps.SEEDED)  # a machine from before the copy
    steps["people"] = {"adm": {"secret": SECRET, "codes": []}, "bad": {"secret": "nope", "codes": []}}
    assert admin_second_steps.seed_once_here() is True
    assert set(copy_of_steps()) == {"adm"}  # what is not a secret is left out
    assert admin_second_steps.seed_once_here() is False
    os.remove(admin_second_steps.PATH)  # gone later: never filled from the database again
    assert admin_second_steps.seed_once_here() is False
    assert admin_second_steps.check_here("adm", "") is True


def test_while_the_copy_cannot_be_filled_nothing_is_checked_or_changed(steps, monkeypatch):
    os.remove(admin_second_steps.SEEDED)
    monkeypatch.setattr(as_data_owner, "run", lambda module, req: (3, ""))
    with pytest.raises(PermissionError, match="not ready"):
        admin_second_steps.check_here("adm", "")
    with pytest.raises(PermissionError):
        ssh_admin._reauth("adm", RIGHT, "")
    assert turn_on("adm", password=RIGHT)["ok"] is False


def test_an_unreadable_copy_is_never_read_as_no_step(steps):
    with open(admin_second_steps.PATH, "w", encoding="utf-8") as f:
        f.write("{not json")
    with pytest.raises(RuntimeError):
        admin_second_steps.check_here("adm", "")
    with open(admin_second_steps.PATH, "w", encoding="utf-8") as f:
        f.write('{"people": []}')
    with pytest.raises(RuntimeError):
        admin_second_steps.check_here("adm", "")


def test_the_console_reset_copies_what_the_database_says(steps, tmp_path):
    assert turn_on("adm", password=RIGHT)["ok"]
    note = tmp_path / "note"
    note.write_text("adm")
    assert admin_second_steps.main(["console-sync", str(note)]) == 0  # --clear-2fa: gone from the database
    assert "adm" not in copy_of_steps()
    assert admin_second_steps.main(["console-sync", str(note)]) == 1  # nothing to change
    steps["people"] = {"adm": {"secret": NEW_SECRET, "codes": []}}
    assert admin_second_steps.console_sync_here("adm") is True and copy_of_steps()["adm"]["secret"] == NEW_SECRET
    assert admin_second_steps.main(["console-sync", str(tmp_path / "missing")]) == 1


def gone(user_id):
    blank = {"secret": "", "codes": [], "code": "", "current_code": "", "password": "", "actor_id": ""}
    return op("accounts.second_step", change="gone", user_id=user_id, **blank)


def test_a_deleted_accounts_step_leaves_roots_copy(steps):
    assert turn_on("kid1")["ok"]  # no administrator: the new code alone
    steps["ids"] = ["adm", "kid1"]
    refused = gone("kid1")
    assert refused["ok"] is False and "kid1" in copy_of_steps()  # still in the accounts database
    steps["ids"] = ["adm"]
    assert gone("kid1")["result"] == {"recorded": True}
    assert "kid1" not in copy_of_steps()
    assert gone("kid1")["result"] == {"recorded": False}


def test_an_administrators_step_stays_until_they_leave_roots_administrators(steps):
    assert turn_on("adm", password=RIGHT)["ok"]
    steps["ids"] = ["someone-else"]  # gone from the accounts database, but still root's administrator
    refused = gone("adm")
    assert refused["ok"] is False and "adm" in copy_of_steps()
    assert admin_second_steps.tidy_here() == 0 and "adm" in copy_of_steps()


def test_the_doors_start_tidies_steps_of_accounts_that_are_gone(steps, monkeypatch):
    assert turn_on("adm", password=RIGHT)["ok"]
    assert turn_on("kid1", secret=NEW_SECRET)["ok"]
    assert turn_on("kid2", secret=NEW_SECRET, code=code(NEW_SECRET, step=1))["ok"]
    steps["ids"] = ["adm", "kid2"]
    assert admin_second_steps.tidy_here() == 1
    assert set(copy_of_steps()) == {"adm", "kid2"}
    steps["ids"] = []  # an empty answer is never read as "everyone is gone"
    with pytest.raises(RuntimeError):
        admin_second_steps.tidy_here()
    assert set(copy_of_steps()) == {"adm", "kid2"}
    monkeypatch.setattr(av, "applies", lambda: True)
    host_door._admin_verifiers_at_start()  # said in the log, the door starts
    steps["ids"] = ["adm"]
    host_door._admin_verifiers_at_start()
    assert set(copy_of_steps()) == {"adm"}


def test_deleting_a_person_tells_root(client, monkeypatch):
    from backend.users_db import create_user, delete_user, get_user_by_username

    told = []
    monkeypatch.setattr(second_step_used, "call", lambda change, user_id, **kw: told.append((change, user_id)))
    name = f"gn{uuid.uuid4().hex[:8]}"
    user = get_user_by_username(name) or create_user(name, "Gone", "Gone-Pass-123!", role_id="kid")
    assert delete_user(user["id"]) is True
    assert told == []  # the Companion keeps no copy
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    user = create_user(name, "Gone", "Gone-Pass-123!", role_id="kid")
    assert delete_user(user["id"]) is True
    assert told == [("gone", user["id"])]

    def down(change, user_id, **kw):
        raise RuntimeError(door.DOWN)

    monkeypatch.setattr(second_step_used, "call", down)
    user = create_user(name, "Gone", "Gone-Pass-123!", role_id="kid")
    assert delete_user(user["id"]) is True  # said in the log; the door's next start tidies it


def test_the_database_side_lists_every_account(client, monkeypatch, capsys):
    from backend.users_db import create_user, get_user_by_username

    name = f"id{uuid.uuid4().hex[:8]}"
    user = get_user_by_username(name) or create_user(name, "Id", "Id-Pass-123!", role_id="kid")
    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(read=lambda n=-1: '{"list": "ids"}'))
    assert admin_second_steps.main([]) == 0
    assert user["id"] in json.loads(capsys.readouterr().out)


def test_the_database_side_lists_only_accounts_with_a_step(client, monkeypatch, capsys):
    from backend.users_db import create_user, disable_user_mfa, enable_user_mfa, get_user_by_username

    name = f"ss{uuid.uuid4().hex[:8]}"
    user = get_user_by_username(name) or create_user(name, "Step", "Step-Pass-123!", role_id="kid")
    enable_user_mfa(user["id"], SECRET, ["x" * 40])
    try:
        monkeypatch.setattr("sys.stdin", types.SimpleNamespace(read=lambda n=-1: json.dumps({"list": "second_steps"})))
        assert admin_second_steps.main([]) == 0
        listed = json.loads(capsys.readouterr().out)
        assert listed[user["id"]] == {"secret": SECRET, "codes": ["x" * 40]}
        monkeypatch.setattr(
            "sys.stdin",
            types.SimpleNamespace(read=lambda n=-1: json.dumps({"list": "second_steps", "one": "nobody"})),
        )
        assert admin_second_steps.main([]) == 0 and json.loads(capsys.readouterr().out) == {}
        monkeypatch.setattr("sys.stdin", types.SimpleNamespace(read=lambda n=-1: '{"list": "other"}'))
        assert admin_second_steps.main([]) == 2
    finally:
        disable_user_mfa(user["id"])


def test_the_web_process_records_a_change_before_it_makes_it(monkeypatch):
    calls = []
    assert admin_second_steps.record("on", "u1", secret=SECRET) is False  # the Companion keeps no copy
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    with pytest.raises(RuntimeError):
        admin_second_steps.record("on", "u1", secret=SECRET)
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(door, "call", lambda name, **a: calls.append((name, a)) or {"recorded": True})
    assert admin_second_steps.record("on", "u1", secret=SECRET, codes=["h" * 30], password=None) is True
    name, args = calls[0]
    assert name == "accounts.second_step" and args["codes"] == ["h" * 30] and args["password"] == ""
    host_door._checked({"op": name, "args": args})  # the operation takes exactly these

    def refuse(name, **a):
        raise door.DoorError("The password is not right.", kind="permission")

    monkeypatch.setattr(door, "call", refuse)
    with pytest.raises(PermissionError):
        admin_second_steps.record("off", "u1")
    second_step_used.note_used("u1", "AAAA-BBBB")  # said in the log, the sign-in goes on
    second_step_used.note_used("u1", "")


def test_a_recovery_code_used_to_sign_in_is_told_to_root(client, monkeypatch):
    from backend.users_db import consume_user_recovery_code, create_user, enable_user_mfa, get_user_by_username

    told = []
    monkeypatch.setattr(second_step_used, "note_used", lambda user_id, c, **_kw: told.append((user_id, c)))
    name = f"rc{uuid.uuid4().hex[:8]}"
    user = get_user_by_username(name) or create_user(name, "Code", "Code-Pass-123!", role_id="kid")
    enable_user_mfa(user["id"], SECRET, [totp.hash_recovery_code("GGGG-HHHH-IIII")])
    assert consume_user_recovery_code(user["id"], "wrong-code") is False and told == []
    assert consume_user_recovery_code(user["id"], "GGGG-HHHH-IIII") is True
    assert told == [(user["id"], "GGGG-HHHH-IIII")]


def test_two_step_changes_wait_for_roots_copy(client, auth_headers, monkeypatch):
    from backend.users_db import create_user, enable_user_mfa, get_user_by_username, get_user_mfa

    asked = []

    def refuse(change, user_id, **kw):
        asked.append((change, kw.get("actor_id", "")))
        raise PermissionError("Only another administrator's own password turns this off for them.")

    monkeypatch.setattr(admin_second_steps, "record", refuse)
    kid = get_user_by_username("d9d_kid") or create_user("d9d_kid", "Kid", "Kid-Pass-123!", role_id="kid")
    enable_user_mfa(kid["id"], SECRET, [])
    r = client.post(
        f"/api/users/{kid['id']}/lost-device",
        json={"current_password": "admin", "sign_out": False, "turn_off_two_step": True},
        headers=auth_headers,
    )
    assert r.status_code == 403 and r.json()["error"] == "invalid_credentials"
    assert get_user_mfa(kid["id"])["mfa_enabled"]  # nothing changed in the accounts database
    assert asked and asked[0][0] == "off" and asked[0][1]

    def down(change, user_id, **kw):
        raise RuntimeError("the root service is down")

    monkeypatch.setattr(admin_second_steps, "record", down)
    r = client.post(
        f"/api/users/{kid['id']}/lost-device",
        json={"current_password": "admin", "sign_out": False, "turn_off_two_step": True},
        headers=auth_headers,
    )
    assert r.status_code == 503 and r.json()["error"] == "door_refused"
    assert get_user_mfa(kid["id"])["mfa_enabled"]
    monkeypatch.setattr(admin_second_steps, "record", lambda change, user_id, **kw: True)
    r = client.post(
        f"/api/users/{kid['id']}/lost-device",
        json={"current_password": "admin", "sign_out": False, "turn_off_two_step": True},
        headers=auth_headers,
    )
    assert r.status_code == 200 and not get_user_mfa(kid["id"])["mfa_enabled"]


def test_turning_two_step_on_and_off_asks_roots_copy_first(client, auth_headers, monkeypatch):
    from backend.users_db import get_user_by_username, get_user_mfa

    seen = []
    monkeypatch.setattr(
        admin_second_steps, "record", lambda change, user_id, **kw: seen.append((change, sorted(kw))) or True
    )
    secret = totp.generate_totp_secret()
    r = client.post(
        "/api/auth/mfa/enable",
        json={"secret": secret, "code": totp.generate_totp_code(secret), "current_password": "admin"},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    admin = get_user_by_username("admin")
    try:
        assert seen[0] == ("on", ["code", "codes", "current_code", "password", "secret"])
        recovery = r.json()["recovery_codes"][0]

        def refuse(change, user_id, **kw):
            seen.append((change, sorted(kw)))
            raise PermissionError("Enter your password and a current code or a recovery code.")

        monkeypatch.setattr(admin_second_steps, "record", refuse)
        monkeypatch.setattr(second_step_used, "note_used", lambda *a, **k: None)
        r = client.post("/api/auth/mfa/disable", json={"password": "admin", "code": recovery}, headers=auth_headers)
        assert r.status_code == 403 and seen[-1] == ("off", ["code", "password"])
        assert get_user_mfa(admin["id"])["mfa_enabled"]
    finally:
        from backend.users_db import disable_user_mfa

        disable_user_mfa(admin["id"])


# --- copy.mount, usb.open/eject, cards.eject, erase_drive (OS9-DOOR-29) ---------------------------
def test_the_live_pools_are_what_the_kernel_says(monkeypatch):
    monkeypatch.setattr(pool_live, "live_members", LIVE_MEMBERS)
    monkeypatch.setattr(pool_live.door_places, "live_pools", lambda: ["/mnt/storage/tank"])
    monkeypatch.setattr(
        pool_live.door_places,
        "sources",
        lambda **kw: [("/mnt/storage/tank", "/dev/sdb1"), ("/mnt/storage/tank/inner", "/dev/sdz1")],
    )

    def run(cmd):
        if cmd[:2] == ["lsblk", "-nrpso"]:
            return 0, "/dev/sdb1 part\n/dev/sdb disk\n", ""
        if cmd[:2] == ["lsblk", "-nrpo"]:
            return 0, "/dev/sdb\n/dev/sdb1\n", ""
        if cmd[0] == "findmnt":
            return 0, "u-tank\n", ""
        raise AssertionError(cmd)

    devices, ids = pool_live.live_members(run)
    assert devices == {os.path.realpath("/dev/sdb"), os.path.realpath("/dev/sdb1")} and ids == {"u-tank"}
    assert pool_live.in_live_pool([{"path": "/dev/sdc1", "uuid": "u-tank"}], run) is True  # btrfs's other drive
    assert pool_live.in_live_pool([{"path": "/dev/sdb1"}], run) is True
    assert pool_live.in_live_pool([{"path": "/dev/sdd1", "uuid": "u-other"}, {}], run) is False


def test_a_card_is_opened_only_in_the_doors_folder_and_never_from_a_pool(monkeypatch):
    tree = {
        "blockdevices": [
            {
                "name": "sdc1",
                "path": "/dev/sdc1",
                "uuid": "u-pool",
                "mountpoints": [None],
                "children": [{"name": "sdc", "path": "/dev/sdc", "hotplug": True, "tran": "sata"}],
            }
        ]
    }
    monkeypatch.setattr(copy_engine.os.path, "realpath", lambda p: p)
    monkeypatch.setattr(copy_engine.os, "stat", lambda p: copy_engine.os.stat_result((0o060660,) + (0,) * 9))
    monkeypatch.setattr(
        copy_engine, "run_bounded", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, json.dumps(tree), "")
    )
    mounted = []
    monkeypatch.setattr(copy_engine, "_mount_card_here", lambda d, offset=0, **kw: mounted.append(kw) or kw["where"])
    monkeypatch.setattr(pool_live, "live_members", lambda run: (set(), {"u-pool"}))  # a hot-swap drive of a pool
    refused = op("copy.mount", device="/dev/sdc1", offset=0)
    assert refused["ok"] is False and "pool" in refused["error"] and mounted == []
    monkeypatch.setattr(pool_live, "live_members", lambda run: (set(), set()))
    assert op("copy.mount", device="/dev/sdc1", offset=0)["result"] == "/run/kiboto-door/card"
    assert mounted == [{"where": copy_engine.DOOR_CARD_MOUNT}]


def test_the_card_is_mounted_with_options_ended(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(
        copy_engine, "run_bounded", lambda cmd, **kw: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")
    )
    where = str(tmp_path / "door-card")
    assert copy_engine._mount_card_here("/dev/sdc1", 0, where=where) == where
    assert ran[0][-3:] == ["--", "/dev/sdc1", where] and os.path.isdir(where)


@pytest.fixture
def usb(tmp_path, monkeypatch):
    root = tmp_path / "disks"
    root.mkdir()
    monkeypatch.setattr(usb_mount, "ROOT", str(root))
    monkeypatch.setattr(usb_mount, "OPENED", str(tmp_path / "run" / "usb-opened.json"))
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [])
    tree = {
        "blockdevices": [
            {
                "name": "sda",
                "path": "/dev/sda",
                "tran": "usb",
                "type": "disk",
                "children": [
                    {"name": "sda1", "path": "/dev/sda1", "type": "part", "fstype": "exfat", "label": "STICK"},
                    {"name": "sda2", "path": "/dev/sda2", "type": "part", "fstype": "btrfs", "uuid": "u-pool"},
                ],
            }
        ]
    }
    mounted = set()
    real = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda p: str(p) in mounted or real(p))
    ran = []

    def do(cmd):
        ran.append(cmd)
        if cmd[0] == "lsblk":
            return 0, json.dumps(tree), ""
        if cmd[0] == "mount":
            mounted.add(cmd[-1])
        if cmd[0] == "umount":
            mounted.discard(cmd[-1])
        return 0, "", ""

    return types.SimpleNamespace(root=str(root), do=do, ran=ran, mounted=mounted)


def test_usb_disks_of_a_mounted_pool_are_never_offered(usb, monkeypatch):
    monkeypatch.setattr(pool_live, "live_members", lambda run: (set(), {"u-pool"}))
    assert [d["device"] for d in usb_mount.unmounted(usb.do)] == ["/dev/sda1"]
    monkeypatch.setattr(pool_live, "live_members", lambda run: ({os.path.realpath("/dev/sda1")}, set()))
    assert [d["device"] for d in usb_mount.unmounted(usb.do)] == ["/dev/sda2"]  # the pool list says nothing of it


def test_the_door_ejects_only_a_usb_disk_it_opened(usb, monkeypatch):
    stray = os.path.join(usb.root, "backup")  # mounted there by someone else
    os.makedirs(stray)
    usb.mounted.add(stray)
    monkeypatch.setenv(door.IN_DOOR, "1")
    where = usb_mount.open_disk("/dev/sda1", usb.do)
    assert usb_mount.opened() == {where}
    with pytest.raises(ValueError):
        usb_mount.eject(stray, usb.do)
    assert stray in usb.mounted
    usb_mount.eject(where, usb.do)
    assert usb.ran[-1] == ["umount", "--", where] and usb_mount.opened() == set()
    with pytest.raises(ValueError):
        usb_mount.eject(where, usb.do)
    monkeypatch.delenv(door.IN_DOOR)
    assert usb_mount.opened() == set()  # outside the door nothing is noted


def test_the_card_eject_unmounts_only_what_the_door_opened(monkeypatch):
    monkeypatch.setattr(
        copy_engine.glob, "glob", lambda pattern: ["/mnt/disks/sdcard"] if pattern.startswith("/mnt") else []
    )
    ran = []
    monkeypatch.setattr(copy_engine.subprocess, "run", lambda cmd, **kw: ran.append(cmd))
    monkeypatch.setenv(door.IN_DOOR, "1")
    monkeypatch.setattr(usb_mount, "opened", lambda: set())
    assert op("cards.eject", slot="sd")["ok"] and ran == []  # a disk the door did not open stays
    monkeypatch.setattr(usb_mount, "opened", lambda: {"/mnt/disks/sdcard"})
    assert op("cards.eject", slot="sd")["ok"]
    assert ran == [["sync", "-f", "/mnt/disks/sdcard"], ["umount", "--", "/mnt/disks/sdcard"]]


def test_a_drive_of_a_mounted_pool_is_never_offered_for_erasing(monkeypatch):
    tree = [
        {
            "name": "sdb",
            "path": "/dev/sdb",
            "type": "disk",
            "size": 10,
            "serial": "S1",
            "children": [{"name": "sdb1", "path": "/dev/sdb1", "type": "part", "fstype": "btrfs", "uuid": "u-x"}],
        }
    ]
    monkeypatch.setattr(drive_replace, "_tree", lambda run: tree)
    monkeypatch.setattr(drive_replace, "_in_use_names", lambda run: (set(), set()))
    monkeypatch.setattr("backend.hardware.pal.pool_registry.luks_uuids", lambda: set())
    monkeypatch.setattr("backend.hardware.pal.pool_registry.pool_uuids", lambda: set())
    assert [d["path"] for d in drive_replace.used_drives(lambda *a, **k: (0, "", ""))] == ["/dev/sdb"]
    monkeypatch.setattr(pool_live, "live_members", lambda run: (set(), {"u-x"}))
    assert drive_replace.used_drives(lambda *a, **k: (0, "", "")) == []
    monkeypatch.setattr(pool_live, "live_members", lambda run: ({os.path.realpath("/dev/sdb")}, set()))
    assert drive_replace.used_drives(lambda *a, **k: (0, "", "")) == []


# --- kept_copies.delete --------------------------------------------------------------------------
def test_a_kept_copy_is_deleted_through_open_folders(monkeypatch):
    pool = os.path.realpath(config.POOL_PATH)
    kept = os.path.join(pool, "docs.before-restore-20261205-101010")
    secret = os.path.join(pool, "d9d-outside")
    os.makedirs(os.path.join(kept, "sub"))
    os.makedirs(secret)
    with open(os.path.join(secret, "keep.txt"), "w") as f:
        f.write("x")
    with open(os.path.join(kept, "sub", "a.txt"), "w") as f:
        f.write("a")
    os.symlink(secret, os.path.join(kept, "link"))  # a link inside: removed, never followed
    try:
        assert op("kept_copies.delete", path=kept)["result"] == {"left": 0}
        assert not os.path.lexists(kept) and os.path.exists(os.path.join(secret, "keep.txt"))
        assert op("kept_copies.delete", path=os.path.join(pool, "d9d-outside"))["ok"] is False  # no kept copy's name
    finally:
        import shutil

        shutil.rmtree(secret, ignore_errors=True)
        shutil.rmtree(kept, ignore_errors=True)


def test_a_folder_swapped_for_a_link_after_the_check_is_not_followed(tmp_path):
    (tmp_path / "real" / "copy.before-restore-20261205-101010").mkdir(parents=True)
    (tmp_path / "real" / "copy.before-restore-20261205-101010" / "f").write_text("1")
    (tmp_path / "swapped").symlink_to(tmp_path / "real")
    target = str(tmp_path / "swapped" / "copy.before-restore-20261205-101010")
    assert kept_copies.remove_by_fds(target) == [target]
    assert (tmp_path / "real" / "copy.before-restore-20261205-101010" / "f").exists()
    stuck = tmp_path / "real" / "copy.before-restore-20261205-101010"
    assert kept_copies.remove_by_fds(str(stuck)) == [] and not stuck.exists()
    assert kept_copies.remove_by_fds(str(tmp_path / "real" / "gone")) == [str(tmp_path / "real" / "gone")]


def test_what_could_not_be_deleted_is_said(tmp_path, monkeypatch):
    top = tmp_path / "x.before-restore-20261205-101010"
    (top / "sub").mkdir(parents=True)
    (top / "sub" / "f").write_text("1")
    real_unlink = os.unlink

    def unlink(name, dir_fd=None):
        if name == "f":
            raise PermissionError(1, "denied")
        return real_unlink(name, dir_fd=dir_fd)

    monkeypatch.setattr(kept_copies.os, "unlink", unlink)
    left = kept_copies.remove_by_fds(str(top))
    assert left == [str(top / "sub" / "f"), str(top / "sub")] and top.exists()


# --- storage.share_folder / share_limit ----------------------------------------------------------
def test_a_share_folder_is_made_in_the_folder_that_was_checked(tmp_path, monkeypatch):
    from backend.hardware.pal import generic_linux as gl

    adapter = gl.GenericLinuxStorageAdapter(str(tmp_path))
    monkeypatch.setattr(gl, "fs_of", lambda path: "ext4")
    limits = []
    monkeypatch.setattr(gl.fs_quota, "apply", lambda p, n, **kw: limits.append(p) or {"enforced": True})
    made = adapter._share_folder_here(str(tmp_path / "pool" / "media"), 10)
    assert made["made"] == "folder" and (tmp_path / "pool" / "media").is_dir() and limits
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "linked").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):  # a link on the way: nothing is made through it
        adapter._share_folder_here(str(tmp_path / "linked" / "photos"), 10)
    assert not (tmp_path / "elsewhere" / "photos").exists()
    with pytest.raises(OSError):
        adapter._share_limit_here(str(tmp_path / "linked"), 10)
    assert len(limits) == 1
    assert adapter._share_limit_here(str(tmp_path / "gone"), 10) == {"enforced": True}  # missing: the limit says


def test_a_folder_that_is_another_one_by_now_gets_no_limit(tmp_path):
    from backend.hardware.pal import generic_linux as gl

    (tmp_path / "a" / "media").mkdir(parents=True)
    (tmp_path / "b" / "media").mkdir(parents=True)
    pfd = os.open(str(tmp_path / "a"), os.O_RDONLY)
    try:
        gl._still_in(pfd, str(tmp_path / "a" / "media"))
        gl._still_in(pfd, str(tmp_path / "b" / "missing"))  # not there: nothing to compare
        with pytest.raises(ValueError):
            gl._still_in(pfd, str(tmp_path / "b" / "media"))
    finally:
        os.close(pfd)


# --- the console's banner ------------------------------------------------------------------------
def test_names_from_the_web_process_reach_the_console_plain(tmp_path):
    rows = [{"name": "tank\x1b[2J\\4", "fs_type": "btrfs", "mountpoint": "", "ejected": True}]
    line = console_screen.pool_lines(lambda cmd: (0, "", ""), rows)[0]
    assert "\x1b[2J" not in line and "\\" not in line and line.startswith("tank?[2J?4")
    (tmp_path / console_screen.UPDATES_NOTE).write_text(
        json.dumps({"checked_at": T, "update_available": True, "latest": "9.9\x1b]0;x\x07"})
    )
    said = console_screen.updates_line(str(tmp_path), now=T)
    assert "\x07" not in said and "]0;x" in said and "\x1b]" not in said
    assert console_screen.plain(None) == "" and console_screen.plain("a" * 99) == "a" * 40


# --- samba.reload --------------------------------------------------------------------------------
def test_a_reload_through_the_door_writes_roots_checked_copy_again(monkeypatch):
    written, ran = [], []
    monkeypatch.setattr(
        samba_trusted, "write", lambda src, dest=None, global_lines=None, **_kw: written.append(src) or True
    )
    monkeypatch.setattr(samba_host, "ensure_log_dir", lambda: None)
    monkeypatch.setattr(samba_host, "ensure_accounts", lambda numbers, do, **_kw: None)
    monkeypatch.setattr(samba_host, "_runner", lambda do: lambda cmd, **kw: ran.append(cmd) or (0, "", ""))
    monkeypatch.setattr(samba_host, "running", lambda do: True)
    monkeypatch.setenv(door.IN_DOOR, "1")
    assert op("samba.reload", changed={"shares": ["media"]}, numbers={})["ok"]
    assert written == [os.path.join(config.DATA_DIR, "samba", "smb.conf")]
    assert ["smbcontrol", "all", "reload-config"] in ran
    monkeypatch.delenv(door.IN_DOOR)
    written.clear()
    samba_host.reload({"shares": []}, {}, do=lambda cmd, **kw: (0, "", ""))  # a test's own runner: no copy
    assert written == []
