"""Headscale H4: people and their devices on the NAS's own private network. Access rules by role with
their own tests (a kid never reaches SMB or SSH), checked before they replace the live ones; people
synced from Kiboto (removed, turned off, guests); Add a device with a key seen only once; a pasted web
sign-in link; Remove; the 90-day mark; the routes."""

import json
import logging
import os

import pytest

from backend.services import (
    firewall,
    headscale_api,
    headscale_devices,
    headscale_policy,
    headscale_server,
    headscale_state,
    remote_access,
    scheduler,
)

NAME = "home.duckdns.org"
SECRET = "hskey-auth-c0ffeec0ffeec0ffeec0ffeec0ffee0042"  # a made-up device key: must be seen once only
NOW = 1_800_000_000.0
DAY = 86400
PORTS = {
    "web": ["tcp:443", "tcp:8082", "tcp:8443"],
    "apps": ["tcp:8096", "tcp:11411"],
    "files": ["tcp:139", "tcp:445", "tcp:2049", "tcp:2222", "udp:2049"],
}
ADULT = {"id": "a-1", "username": "sam", "display_name": "Sam", "role_id": "share_user", "status": "active"}
KID = {"id": "k-1", "username": "den", "display_name": "Den", "role_id": "kid", "status": "active"}
ADMIN = {"id": "s-1", "username": "admin", "display_name": "Admin", "role_id": "superadmin", "status": "active"}
GUEST = {"id": "g-1", "username": "gus", "display_name": "Gus", "role_id": "guest", "status": "active"}


def _node(nid, user, seen=NOW - 60, online=False, tags=(), expiry=0.0, host=""):
    return {
        "id": str(nid),
        "name": f"dev{nid}",
        "hostname": host or f"host{nid}",
        "user": user,
        "user_id": "",
        "tags": list(tags),
        "ips": ["fd7a:115c:a1e0::9", f"100.64.0.{nid}"],
        "online": online,
        "last_seen": seen,
        "expiry": expiry,
    }


class FakeApi:
    """The server's adapter: users, nodes, keys, register, policy check; records every call."""

    def __init__(self):
        self.users_ = [{"id": "1", "name": "kb-s-1", "display_name": "Admin"}]
        self.nodes_ = [_node(1, "", tags=["tag:nas"])]
        self.calls, self.check_said = [], ""
        self.checked = []

    def users(self):
        return [dict(u) for u in self.users_]

    def create_user(self, name, display_name=""):
        self.calls.append(("create_user", name, display_name))
        if display_name.startswith("-"):
            raise ValueError("Not a valid display name.")
        u = {"id": str(len(self.users_) + 10), "name": name, "display_name": display_name}
        self.users_.append(u)
        return dict(u)

    def delete_user(self, user_id):
        self.calls.append(("delete_user", user_id))
        self.users_ = [u for u in self.users_ if u["id"] != user_id]

    def nodes(self):
        return [dict(n) for n in self.nodes_]

    def create_key(self, user_id="", tags=(), minutes=15):
        self.calls.append(("create_key", user_id, minutes))
        return {"id": "77", "key": SECRET, "expires": NOW + 900}

    def expire_key(self, key_id):
        self.calls.append(("expire_key", key_id))

    def expire_node(self, node_id):
        self.calls.append(("expire_node", node_id))
        for n in self.nodes_:
            if n["id"] == node_id:
                n["expiry"] = NOW - 1

    def delete_node(self, node_id):
        self.calls.append(("delete_node", node_id))
        self.nodes_ = [n for n in self.nodes_ if n["id"] != node_id]

    def register(self, auth_id, user):
        self.calls.append(("register", auth_id, user))
        if auth_id == "StaleCode0001":
            raise headscale_api.HeadscaleApiError("Headscale refused auth register: not found")
        n = _node(50, user, host="iphone")
        self.nodes_.append(n)
        return dict(n)

    def check_policy(self, path):
        self.checked.append(path)
        return self.check_said

    def named(self, what):
        return [c for c in self.calls if c[0] == what]


@pytest.fixture
def env(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    home = tmp_path / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    headscale_state.update(enabled=True, hostname=NAME)
    os.makedirs(home / "etc", exist_ok=True)
    api = FakeApi()
    monkeypatch.setattr(headscale_devices.headscale_api, "adapter", lambda minor, socket_path="": api)
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "running"})
    reloads = []
    monkeypatch.setattr(headscale_server, "reload", lambda: reloads.append(1) or True)
    monkeypatch.setattr(headscale_policy, "ports", lambda: PORTS)
    audits = []
    monkeypatch.setattr(headscale_devices, "_audit", lambda event, actor, ip, **d: audits.append((event, actor, d)))
    people = [dict(ADMIN), dict(ADULT), dict(KID), dict(GUEST)]
    from backend import users_db

    monkeypatch.setattr(users_db, "list_users", lambda db_path=None: [dict(p) for p in people])
    return {"api": api, "audits": audits, "reloads": reloads, "people": people, "home": home, "caplog": caplog}


def _policy(env):
    text = (env["home"] / "etc" / "policy.hujson").read_text()
    assert text.startswith("//")
    return json.loads(text.split("\n", 1)[1])


def _never_seen(env, *more):
    """The key is in no log line, kept file, security-log entry or other answer."""
    assert SECRET not in env["caplog"].text
    for root, _dirs, files in os.walk(env["home"]):
        for f in files:
            with open(os.path.join(root, f), encoding="utf-8") as fh:
                assert SECRET not in fh.read()
    assert SECRET not in json.dumps(env["audits"])
    for thing in more:
        assert SECRET not in json.dumps(thing)


# ------------------------------------------------------------------------------------- policy
def test_names_and_groups():
    assert headscale_devices.hs_name("3f2a-B9") == "kb-3f2a-b9"
    odd = headscale_devices.hs_name("Sam's id/1")
    assert odd.startswith("kb-h") and len(odd) == 28 and odd == headscale_devices.hs_name("Sam's id/1")
    assert headscale_api._USER.fullmatch(headscale_devices.hs_name("6f1c2d3e-0000-4000-8000-123456789abc"))
    words = {r: headscale_policy.group_of(r) for r in ("superadmin", "admin", "share_user", "auditor", "kid")}
    assert words == {
        "superadmin": "admins",
        "admin": "admins",
        "share_user": "adults",
        "auditor": "adults",
        "kid": "kids",
    }
    assert headscale_policy.group_of("storage_admin") == "adults"  # it manages storage, not the network
    assert (
        headscale_policy.group_of("guest") == headscale_policy.group_of("helper") == headscale_policy.group_of("") == ""
    )
    assert headscale_policy.group_of("something-new") == "kids"  # the least reach for a role Kiboto doesn't know
    assert headscale_devices.group({**ADULT, "status": "disabled"}) == "" and headscale_devices.group(None) == ""
    assert headscale_devices.may_add_own(ADULT) and headscale_devices.may_add_own(ADMIN)
    assert not headscale_devices.may_add_own(KID) and not headscale_devices.may_add_own(GUEST)


def test_the_rules_by_role():
    doc = headscale_policy.build({"admins": ["kb-s-1"], "adults": ["kb-a-1"], "kids": ["kb-k-1"]}, PORTS)
    assert doc["groups"] == {
        "group:admins": ["kb-s-1@"],
        "group:adults": ["kb-a-1@"],
        "group:kids": ["kb-k-1@"],
    }
    assert doc["tagOwners"] == {"tag:nas": ["group:admins"]}
    grants = {(g["src"][0], g["dst"][0]): g["ip"] for g in doc["grants"]}
    assert grants[("group:admins", "*")] == ["*"]
    adults = grants[("group:adults", "tag:nas")]
    kids = grants[("group:kids", "tag:nas")]
    assert "tcp:445" in adults and "udp:2049" in adults and "tcp:8096" in adults and "tcp:22" not in adults
    assert kids == ["tcp:443", "tcp:8082", "tcp:8443", "tcp:8096", "tcp:11411"]  # web and apps, no files
    assert grants[("group:adults", "autogroup:self")] == ["*"]
    assert not any(g["src"] == ["group:kids"] and g["dst"] != ["tag:nas"] for g in doc["grants"])  # not each other
    assert not any("tag:nas" in g["src"] for g in doc["grants"])  # the NAS reaches nothing
    assert doc["autoApprovers"] == {"routes": {}, "exitNode": []}  # home network and exit node off
    assert "tests" not in doc  # nobody to test with yet
    assert not any("autogroup:internet" in g["dst"] for g in doc["grants"])


def test_home_network_and_exit_node_are_for_admins_only():
    doc = headscale_policy.build({}, PORTS, routes=["192.0.2.0/24"], exit_node=True)
    extra = [g for g in doc["grants"] if g["dst"] in (["192.0.2.0/24"], ["autogroup:internet"])]
    assert len(extra) == 2 and all(g["src"] == ["group:admins"] for g in extra)
    assert doc["autoApprovers"] == {"routes": {"192.0.2.0/24": ["tag:nas"]}, "exitNode": ["tag:nas"]}


def test_the_rules_carry_their_own_tests():
    tested = {"admins": "kb-s-1", "adults": "kb-a-1", "kids": "kb-k-1"}
    doc = headscale_policy.build({"admins": ["kb-s-1"], "adults": ["kb-a-1"], "kids": ["kb-k-1"]}, PORTS, tested)
    tests = {t["src"]: t for t in doc["tests"]}
    assert tests["kb-k-1@"] == {"src": "kb-k-1@", "accept": ["tag:nas:8082"], "deny": ["tag:nas:445", "tag:nas:22"]}
    assert tests["kb-a-1@"] == {"src": "kb-a-1@", "accept": ["tag:nas:8082", "tag:nas:445"], "deny": ["tag:nas:22"]}
    assert tests["kb-s-1@"] == {"src": "kb-s-1@", "accept": ["tag:nas:8082", "tag:nas:445", "tag:nas:22"]}
    # an app on port 22 would be reached by kids: the test never asks the opposite of the grants
    odd = {**PORTS, "apps": ["tcp:22"]}
    kid = headscale_policy.build({"kids": ["kb-k-1"]}, odd, {"kids": "kb-k-1"})["tests"][0]
    assert kid["deny"] == ["tag:nas:445"]
    text = headscale_policy.render(doc)
    assert json.loads(text.split("\n", 1)[1]) == doc


def test_ports_come_from_what_the_nas_serves(monkeypatch):
    monkeypatch.setattr(
        firewall,
        "services",
        lambda: {
            "web": ((8082, 8443), ()),
            "smb": ((139, 445), ()),
            "nfs": ((111, 2049), (111, 2049)),
            "webdav": ((8084,), ()),
            "sftp": ((2222,), ()),
        },
    )
    apps = [{"name": "jellyfin", "port": 8096}, {"name": "notes", "port": 3000, "local": 13000}]
    monkeypatch.setattr(remote_access, "web_apps", lambda: apps)
    monkeypatch.setattr(remote_access, "immich_port", lambda: 2283)
    got = headscale_policy.ports()
    assert got["web"] == ["tcp:443", "tcp:8082", "tcp:8443"]
    assert got["apps"] == ["tcp:2283", "tcp:8096", "tcp:13000"]  # an app behind Kiboto's sign-in: its gate
    assert got["files"] == ["tcp:111", "tcp:139", "tcp:445", "tcp:2049", "tcp:2222", "tcp:8084", "udp:111", "udp:2049"]

    def down():
        raise RuntimeError("docker is down")

    monkeypatch.setattr(remote_access, "web_apps", down)
    monkeypatch.setattr(remote_access, "immich_port", lambda: None)
    assert headscale_policy.ports()["apps"] == []


def test_new_rules_are_checked_before_they_replace_the_live_ones(env):
    api = env["api"]
    live = env["home"] / "etc" / "policy.hujson"
    live.write_text("old rules")
    doc = headscale_policy.build({"kids": ["kb-k-1"]}, PORTS)
    api.check_said = "test failed: kb-k-1@ can reach tag:nas:445"
    why = headscale_policy.apply(doc, api, NOW)
    assert "tag:nas:445" in why and live.read_text() == "old rules"  # the old rules stay in force
    assert api.checked == ["/etc/headscale/policy.next.hujson"]
    assert not (env["home"] / "etc" / "policy.next.hujson").exists() and env["reloads"] == []
    assert headscale_state.state()["policy_error"].startswith("test failed")
    api.check_said = ""
    assert headscale_policy.apply(doc, api, NOW) == ""
    assert live.read_text() == headscale_policy.render(doc) and env["reloads"] == [1]
    assert headscale_state.state()["policy_error"] == "" and headscale_state.state()["policy_at"] == NOW
    assert oct(live.stat().st_mode & 0o777) == "0o640"
    assert headscale_policy.apply(doc, api, NOW) == "" and len(api.checked) == 2  # the same rules: nothing to do


def test_rules_are_not_written_without_a_check(env):
    class NoCheck:
        pass

    assert "can't check" in headscale_policy.apply(headscale_policy.build({}, PORTS), NoCheck(), NOW)

    class Broken:
        def check_policy(self, path):
            raise headscale_api.HeadscaleApiError("The remote access server is not running.")

    assert "not running" in headscale_policy.apply(headscale_policy.build({}, PORTS), Broken(), NOW)
    assert not (env["home"] / "etc" / "policy.hujson").exists() and env["reloads"] == []


# --------------------------------------------------------------------------------------- sync
def test_sync_writes_the_rules_from_peoples_roles(env):
    api = env["api"]
    api.users_ += [{"id": "2", "name": "kb-a-1"}, {"id": "3", "name": "kb-k-1"}, {"id": "4", "name": "someone"}]
    api.nodes_ += [_node(2, "kb-a-1"), _node(3, "kb-k-1")]
    assert headscale_devices.sync(NOW, api) == {"touched": 0, "rules": "ok"}
    doc = _policy(env)
    assert doc["groups"] == {"group:admins": ["kb-s-1@"], "group:adults": ["kb-a-1@"], "group:kids": ["kb-k-1@"]}
    assert {t["src"] for t in doc["tests"]} == {"kb-a-1@", "kb-k-1@"}  # the admin has no device: no test
    assert api.named("delete_user") == [] and api.named("expire_node") == []  # "someone" is not Kiboto's


def test_no_tests_until_the_nas_is_on_its_network(env):
    api = env["api"]
    api.nodes_ = [_node(3, "kb-k-1")]
    api.users_ += [{"id": "3", "name": "kb-k-1"}]
    headscale_devices.sync(NOW, api)
    assert "tests" not in _policy(env)


def test_a_person_removed_from_kiboto_loses_devices_and_account(env):
    api = env["api"]
    api.users_ += [{"id": "9", "name": "kb-gone"}]
    api.nodes_ += [_node(7, "kb-gone"), _node(8, "kb-gone")]
    assert headscale_devices.sync(NOW, api)["touched"] == 2
    assert api.named("delete_node") == [("delete_node", "7"), ("delete_node", "8")]
    assert api.named("delete_user") == [("delete_user", "9")]
    assert env["audits"][-1][0] == "headscale.person_removed"


def test_a_person_turned_off_or_made_a_guest_is_signed_out_once(env):
    api = env["api"]
    api.users_ += [{"id": "2", "name": "kb-a-1"}, {"id": "5", "name": "kb-g-1"}]
    api.nodes_ += [_node(2, "kb-a-1"), _node(4, "kb-g-1"), _node(6, "kb-g-1", expiry=NOW - 10)]
    env["people"][1]["status"] = "disabled"
    assert headscale_devices.sync(NOW, api)["touched"] == 2
    assert sorted(api.named("expire_node")) == [("expire_node", "2"), ("expire_node", "4")]
    assert "kb-a-1@" not in json.dumps(_policy(env)["groups"])
    assert [a[0] for a in env["audits"]].count("headscale.devices_signed_out") == 2
    assert headscale_devices.sync(NOW, api)["touched"] == 0  # already signed out: nothing again


def test_one_person_the_server_refuses_does_not_stop_the_others(env):
    api = env["api"]
    api.users_ += [{"id": "9", "name": "kb-gone"}, {"id": "2", "name": "kb-a-1"}]

    def refuse(user_id):
        raise headscale_api.HeadscaleApiError("Headscale refused users destroy.")

    api.delete_user = refuse
    assert headscale_devices.sync(NOW, api)["rules"] == "ok"
    assert "kb-a-1@" in json.dumps(_policy(env)["groups"])


def test_sync_waits_while_the_server_is_off_or_down(env, monkeypatch):
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "stopped"})
    assert headscale_devices.sync(NOW) == {"skipped": True}
    headscale_state.update(enabled=False)
    headscale_devices.follow_people()
    headscale_devices.follow_status({"id": "x"}, False)
    assert env["api"].calls == []


def test_hooks_and_the_scheduler_sync_quietly(env, monkeypatch):
    def broken(*a, **k):
        raise headscale_api.HeadscaleApiError("The remote access server is not running.")

    monkeypatch.setattr(env["api"], "users", broken)
    headscale_devices.follow_status(ADULT, True)  # said in the log, never raised
    assert "were not brought in line" in env["caplog"].text
    ran = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append(name))
    monkeypatch.setattr(scheduler, "_HEADSCALE", {"at": 0.0})
    scheduler._maybe_sync_headscale(NOW)
    scheduler._maybe_sync_headscale(NOW + 60)  # within 15 minutes: not again
    assert ran == ["remote access server people"]
    headscale_state.update(enabled=False)
    scheduler._maybe_sync_headscale(NOW + 3600)
    assert ran == ["remote access server people"]


# ----------------------------------------------------------------------------- add a device
def test_add_a_device_opens_a_window_with_a_key_seen_once(env):
    api = env["api"]
    got = headscale_devices.open_window(ADULT, "sam", "192.0.2.5", NOW)
    assert got == {"key": SECRET, "until": NOW + 900, "url": f"https://{NAME}"}
    assert api.named("create_user") == [("create_user", "kb-a-1", "Sam")]
    assert api.named("create_key") == [("create_key", "11", 15)]
    assert "kb-a-1@" in json.dumps(_policy(env)["groups"])  # in their group before the device joins
    kept = json.loads((env["home"] / "windows.json").read_text())
    assert kept["a-1"]["key_id"] == "77" and kept["a-1"]["until"] == NOW + 900
    assert env["audits"][-1] == ("headscale.device_window", "sam", {"person": "sam", "minutes": 15})
    _never_seen(env, headscale_devices.view(ADULT, NOW))
    again = headscale_devices.open_window(ADULT, "sam", "", NOW + 10)  # one window: the older key stops
    assert api.named("expire_key") == [("expire_key", "77")] and again["until"] == NOW + 910
    assert len(api.named("create_user")) == 1  # the same account


def test_the_window_closes_unused_and_at_its_end(env):
    api = env["api"]
    headscale_devices.open_window(ADULT, now=NOW)
    assert headscale_devices.view(ADULT, NOW + 60)["window"] == {"until": NOW + 900}
    assert headscale_devices.close_window("a-1") is True and api.named("expire_key") == [("expire_key", "77")]
    assert headscale_devices.close_window("a-1") is False
    headscale_devices.open_window(ADULT, now=NOW)
    assert headscale_devices.view(ADULT, NOW + 901)["window"] is None
    assert len(api.named("expire_key")) == 2


def test_a_device_that_joins_closes_the_window(env):
    api = env["api"]
    api.users_ += [{"id": "2", "name": "kb-a-1"}]
    api.nodes_ += [_node(2, "kb-a-1")]
    headscale_devices.open_window(ADULT, now=NOW)
    api.nodes_ += [_node(3, "kb-a-1", host="pixel")]
    st = headscale_devices.view(ADULT, NOW + 30)
    assert st["added"] == ["dev3"] and st["window"] is None
    assert [d["id"] for d in st["devices"]] == ["2", "3"]
    assert env["audits"][-1][0] == "headscale.device_joined"
    assert not json.loads((env["home"] / "windows.json").read_text())


def test_who_may_have_devices(env, monkeypatch):
    for nobody in (GUEST, {**ADULT, "status": "disabled"}, {**ADULT, "role_id": "helper"}):
        with pytest.raises(headscale_devices.DeviceError) as e:
            headscale_devices.open_window(nobody, now=NOW)
        assert e.value.code == "no_devices" and e.value.status == 403
    headscale_state.update(enabled=False)
    with pytest.raises(headscale_devices.DeviceError, match="off"):
        headscale_devices.open_window(ADULT, now=NOW)
    headscale_state.update(enabled=True)
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "starting"})
    with pytest.raises(headscale_devices.DeviceError, match="not running"):
        headscale_devices.open_window(ADULT, now=NOW)
    assert env["api"].calls == []


def test_a_name_headscale_cannot_show_and_a_refused_key(env, monkeypatch):
    api = env["api"]
    headscale_devices.open_window({**ADULT, "display_name": "-x"}, now=NOW)
    assert api.named("create_user")[-1] == ("create_user", "kb-a-1", "")

    def refused(**kw):
        raise headscale_api.HeadscaleApiError("Headscale refused preauthkeys create.")

    monkeypatch.setattr(api, "create_key", refused)
    with pytest.raises(headscale_devices.DeviceError) as e:
        headscale_devices.open_window(KID, now=NOW)
    assert e.value.code == "server_refused" and e.value.status == 502


def test_a_user_the_server_does_not_make(env, monkeypatch):
    monkeypatch.setattr(env["api"], "create_user", lambda name, display_name="": {"id": ""})
    with pytest.raises(headscale_devices.DeviceError, match="did not make"):
        headscale_devices.open_window(ADULT, now=NOW)


# ------------------------------------------------------------------------------ web sign-in
@pytest.mark.parametrize(
    "text,code",
    [
        (f"https://{NAME}/register/AbCdEf123456", "AbCdEf123456"),
        (f"  https://{NAME}/register/AbCdEf123456?x=1 ", "AbCdEf123456"),
        ("headscale auth register --auth-id AbCdEf123456 --user USERNAME", "AbCdEf123456"),
        ("headscale nodes register --key=AbCdEf123456", "AbCdEf123456"),
        ("AbCdEf123456", "AbCdEf123456"),
        ("short", ""),
        ("rm -rf / AbCdEf123456", ""),
        ("", ""),
    ],
)
def test_the_code_in_a_pasted_link(text, code):
    assert headscale_devices.auth_id_from(text) == code


def test_a_pasted_sign_in_link_adds_the_device(env):
    api = env["api"]
    with pytest.raises(headscale_devices.DeviceError) as e:
        headscale_devices.register(ADULT, f"https://{NAME}/register/AbCdEf123456", now=NOW)
    assert e.value.code == "no_window" and api.named("register") == []
    headscale_devices.open_window(ADULT, now=NOW)
    with pytest.raises(headscale_devices.DeviceError, match="another server"):
        headscale_devices.register(ADULT, "https://login.example.com/register/AbCdEf123456", now=NOW)
    with pytest.raises(headscale_devices.DeviceError, match="isn't a sign-in link"):
        headscale_devices.register(ADULT, f"https://{NAME}/apple", now=NOW)
    with pytest.raises(headscale_devices.DeviceError, match="Sign in on it again"):
        headscale_devices.register(ADULT, "StaleCode0001", now=NOW)
    added = headscale_devices.register(ADULT, f"https://{NAME}/register/AbCdEf123456", "sam", "192.0.2.5", NOW)
    assert added["hostname"] == "iphone" and added["ip"] == "100.64.0.50"
    assert api.named("register")[-1] == ("register", "AbCdEf123456", "kb-a-1")  # 0.29: by its user name
    assert env["audits"][-1] == ("headscale.device_added", "sam", {"person": "sam", "device": "dev50"})
    assert headscale_devices.window("a-1", NOW) == {}  # done: the window is closed
    with pytest.raises(headscale_devices.DeviceError):
        headscale_devices.register(GUEST, "AbCdEf123456", now=NOW)


def test_030_registers_by_user_id(env, monkeypatch):
    monkeypatch.setattr(headscale_server, "MINOR", "0.30")
    headscale_devices.open_window(ADULT, now=NOW)
    headscale_devices.register(ADULT, "AbCdEf123456", now=NOW)
    assert env["api"].named("register")[-1] == ("register", "AbCdEf123456", "11")


# ------------------------------------------------------------------------- list and remove
def test_the_list_says_when_each_device_was_last_seen(env):
    api = env["api"]
    api.nodes_ += [
        _node(2, "kb-a-1", seen=NOW - 91 * DAY),
        _node(3, "kb-a-1", seen=NOW - 89 * DAY),
        _node(4, "kb-a-1", seen=NOW - 120 * DAY, online=True),
        _node(5, "kb-a-1", seen=-62135596800.0),
        _node(6, "kb-a-1", expiry=NOW - 5),
        _node(7, "kb-k-1"),
    ]
    st = headscale_devices.view(ADULT, NOW)
    rows = {d["id"]: d for d in st["devices"]}
    assert set(rows) == {"2", "3", "4", "5", "6"}  # theirs only, never the NAS's own
    assert rows["2"]["unseen"] and not rows["3"]["unseen"] and not rows["4"]["unseen"]
    assert rows["5"]["last_seen"] == 0 and not rows["5"]["unseen"]
    assert rows["6"]["expired"] and not rows["2"]["expired"]
    assert st["on"] and st["running"] and st["url"] == f"https://{NAME}" and st["group"] == "adults"


def test_the_list_while_the_server_is_off(env, monkeypatch):
    headscale_state.update(enabled=False)
    assert headscale_devices.view(ADULT, NOW) == {
        "on": False,
        "running": False,
        "url": "",
        "group": "adults",
        "devices": [],
        "window": None,
        "added": [],
    }
    assert env["api"].calls == []


def test_remove_one_or_all(env):
    api = env["api"]
    api.users_ += [{"id": "2", "name": "kb-a-1"}]
    api.nodes_ += [_node(2, "kb-a-1"), _node(3, "kb-a-1"), _node(4, "kb-k-1")]
    with pytest.raises(headscale_devices.DeviceError) as e:
        headscale_devices.remove(ADULT, "4")  # the kid's, not Sam's
    assert e.value.status == 404
    assert headscale_devices.remove(ADULT, "2", "sam", "192.0.2.5") == 1
    assert env["audits"][-1] == ("headscale.device_removed", "sam", {"person": "sam", "devices": ["dev2"]})
    assert headscale_devices.remove(ADULT, "", "admin") == 1
    assert [c[1] for c in api.named("delete_node")] == ["2", "3"]
    assert headscale_devices.remove(ADULT, "") == 0


def test_a_removal_the_server_refuses(env, monkeypatch):
    env["api"].nodes_ += [_node(2, "kb-a-1")]

    def refuse(node_id):
        raise headscale_api.HeadscaleApiError("Headscale refused nodes delete.")

    monkeypatch.setattr(env["api"], "delete_node", refuse)
    with pytest.raises(headscale_devices.DeviceError) as e:
        headscale_devices.remove(ADULT, "2")
    assert e.value.code == "server_refused"


# ------------------------------------------------------------------------- adapter and server
def test_the_adapter_removes_users_and_reads_expiry():
    calls = []

    def run(argv):
        calls.append(argv)
        return 0, "{}"

    headscale_api.Exec029(run).delete_user("9")
    assert calls == [["headscale", "users", "destroy", "--identifier", "9", "--force", "-o", "json"]]
    with pytest.raises(ValueError):
        headscale_api.Exec029(run).delete_user("--all")
    said = []
    api = headscale_api.Socket030("/x.sock", call=lambda m, p, b: said.append((m, p)) or (204, None))
    api.delete_user("9")
    assert said == [("DELETE", "/users/9")]
    assert headscale_api.node({"id": 1, "expiry": {"seconds": 1700}})["expiry"] == 1700.0
    assert headscale_api.node({"id": 1, "expiry": {"seconds": -62135596800}})["expiry"] == 0.0
    assert headscale_api.node({"id": 1, "hostname": "x", "expiry": "0001-01-01T00:00:00Z"})["expiry"] == 0.0


def test_the_server_reads_its_rules_again_on_sighup(monkeypatch):
    sent = []
    monkeypatch.setattr(
        headscale_server, "_docker", lambda m, p, body=None, headers=None: sent.append(p) or (204, None)
    )
    assert headscale_server.reload() is True
    assert sent == [f"/containers/{headscale_server.CONTAINER}/kill?signal=SIGHUP"]

    def down(*a, **k):
        raise headscale_server.HeadscaleError("Docker can't be reached", "no_docker")

    monkeypatch.setattr(headscale_server, "_docker", down)
    assert headscale_server.reload() is False


# ----------------------------------------------------------------------------------- routes
def _sign_in_as(client, auth_headers, name, role):
    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": name, "display_name": name, "password": "P@ssword123!", "role_id": role},
    )
    assert made.status_code == 200, made.text
    tok = client.post("/api/auth/login", json={"username": name, "password": "P@ssword123!"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}, made.json().get("id") or made.json().get("user", {}).get("id")


@pytest.fixture
def routes(env, monkeypatch):
    monkeypatch.setattr(headscale_devices, "sync_quietly", lambda api=None: None)
    return env


def test_routes_own_devices_and_the_key_once(client, auth_headers, routes):
    st = client.get("/api/network/headscale/devices", headers=auth_headers)
    assert st.status_code == 200 and st.json()["can_add"] is True and st.json()["group"] == "admins"
    r = client.post("/api/network/headscale/devices/add", json={}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["key"] == SECRET
    assert r.headers["cache-control"] == "no-store"
    st = client.get("/api/network/headscale/devices", headers=auth_headers)
    assert st.json()["window"]["until"] > 0 and SECRET not in st.text
    assert client.post("/api/network/headscale/devices/close", json={}, headers=auth_headers).json() == {"closed": True}
    _never_seen(routes)


def test_routes_kids_guests_and_other_people(client, auth_headers, routes):
    kid, kid_id = _sign_in_as(client, auth_headers, "denhs4", "kid")
    guest, _ = _sign_in_as(client, auth_headers, "gushs4", "guest")
    st = client.get("/api/network/headscale/devices", headers=kid).json()
    assert st["group"] == "kids" and st["can_add"] is False
    r = client.post("/api/network/headscale/devices/add", json={}, headers=kid)
    assert r.status_code == 403 and r.json()["error"] == "ask_an_admin"
    assert client.get("/api/network/headscale/devices", headers=guest).json()["can_add"] is False
    assert client.post("/api/network/headscale/devices/add", json={}, headers=guest).status_code == 403
    # another person's devices: administrators only
    r = client.post("/api/network/headscale/devices/remove", json={"user_id": "s-1", "every": True}, headers=kid)
    assert r.status_code == 403
    assert client.get(f"/api/network/headscale/devices/people/{kid_id}", headers=kid).status_code == 403
    # an administrator adds the kid's device
    r = client.post("/api/network/headscale/devices/add", json={"user_id": kid_id}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["key"] == SECRET
    person = client.get(f"/api/network/headscale/devices/people/{kid_id}", headers=auth_headers).json()
    assert person["group"] == "kids" and person["can_add"] is True and person["rules_error"] == ""
    assert person["window"] and SECRET not in json.dumps(person)
    r = client.post("/api/network/headscale/devices/add", json={"user_id": "nobody-here"}, headers=auth_headers)
    assert r.status_code == 404


def test_routes_register_and_remove(client, auth_headers, routes):
    me = client.get("/api/auth/me", headers=auth_headers).json()
    uid = me.get("id") or me.get("user_id") or me.get("user", {}).get("id")
    routes["api"].nodes_ += [_node(2, headscale_devices.hs_name(uid))]
    r = client.post("/api/network/headscale/devices/register", json={"code": "AbCdEf123456"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "no_window"
    client.post("/api/network/headscale/devices/add", json={}, headers=auth_headers)
    r = client.post("/api/network/headscale/devices/register", json={"code": "AbCdEf123456"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["device"]["hostname"] == "iphone"
    assert client.post("/api/network/headscale/devices/remove", json={}, headers=auth_headers).status_code == 400
    r = client.post("/api/network/headscale/devices/remove", json={"device_id": "2"}, headers=auth_headers)
    assert r.json() == {"removed": 1}
    r = client.post("/api/network/headscale/devices/remove", json={"every": True}, headers=auth_headers)
    assert r.json() == {"removed": 1}


def test_routes_when_the_server_is_off_or_refuses(client, auth_headers, routes, monkeypatch):
    def refused():
        raise headscale_api.HeadscaleApiError("Headscale refused nodes list.")

    monkeypatch.setattr(routes["api"], "nodes", refused)
    r = client.get("/api/network/headscale/devices", headers=auth_headers)
    assert r.status_code == 502 and r.json()["error"] == "server_refused"
    headscale_state.update(enabled=False)
    assert client.get("/api/network/headscale/devices", headers=auth_headers).json()["on"] is False
    r = client.post("/api/network/headscale/devices/add", json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "server_off"


def test_routes_refuse_an_api_token_for_a_key(client, routes):
    from backend.users_db import create_scoped_api_token, create_user

    user = create_user("samhs4tok", "Sam", "GoodPass123!", role_id="share_user")
    raw, _ = create_scoped_api_token(user["id"], "hs4", ["system:view"])
    r = client.post("/api/network/headscale/devices/add", json={}, headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 403 and r.json()["error"] == "session_only"


def test_the_security_log_lines_and_the_hooks(monkeypatch):
    import sqlite3

    from backend import main, users_db

    said = []
    monkeypatch.setattr(users_db, "log_security_event", lambda event, status, **kw: said.append((event, kw)))
    headscale_devices._audit("headscale.device_removed", "sam", "192.0.2.5", devices=["dev2"])
    assert said == [
        (
            "headscale.device_removed",
            {"actor_username": "sam", "actor_ip": "192.0.2.5", "details": {"devices": ["dev2"]}},
        )
    ]

    def broken(*a, **k):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(users_db, "log_security_event", broken)
    headscale_devices._audit("headscale.device_window", "", "")  # never stops the work
    monkeypatch.setattr(users_db, "_PEOPLE_HOOKS", [])
    monkeypatch.setattr(users_db, "_STATUS_HOOKS", [])
    main._headscale_people_followed()
    assert [headscale_devices.follow_people] == users_db._PEOPLE_HOOKS
    assert [headscale_devices.follow_status] == users_db._STATUS_HOOKS
