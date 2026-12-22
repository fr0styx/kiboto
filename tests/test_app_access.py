"""Per-app access: home only (default), the private network, or a public link behind Kiboto's sign-in.

No app becomes public without the gate; the choice survives an update or a recreate; the firewall's
rules follow it; remote access gives home-only apps no address in the tailnet."""

import json
import os

import pytest

from backend.services import app_access as aa
from backend.services import app_access_store as store
from backend.services import app_gate, firewall, public_apps, public_links, remote_access

DNS = "nas.example-tailnet.ts.net"


def _app(name, port, state="running", proto="tcp", stack=None, **kw):
    return {
        "name": name,
        "state": state,
        "stack": stack,
        "ports": [{"public_port": port, "private_port": port, "type": proto, "ip": "0.0.0.0"}],
        "primary_port": port,
        "webui_url": f"http://[HOST]:{port}/",
        **kw,
    }


class _Gates:
    def __init__(self, calls):
        self.calls = calls
        self.on = {}
        self.fail = False

    def ensure(self, gate):
        if self.fail:
            raise OSError("port in use")
        self.calls.append(("gate", gate.app, gate.funnel_port))
        self.on[gate.funnel_port] = gate.app

    def stop(self, port):
        self.calls.append(("gate_stop", port))
        self.on.pop(port, None)

    def running(self, port):
        return self.on.get(port, "")


@pytest.fixture
def nas(tmp_path, monkeypatch):
    """A NAS with Tailscale connected and Funnel allowed, Kiboto on the host's network."""
    calls = []
    web, allow = {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8082"}}}}, {}
    box = {
        "containers": [_app("jellyfin", 8096), _app("postgres", 5432), _app("kiboto", 8082, kiboto_own=True)],
        "remote": {"state": "Running", "https": True, "name": DNS, "ips": ["100.64.0.5"], "addresses": {}},
        "netbird": {"state": "NotInstalled"},
        "funnel_fail": False,
        "calls": calls,
        "web": web,
        "allow": allow,
    }

    def ts(args, timeout=8.0):
        calls.append(args)
        if args[:2] == ["status", "--json"]:
            return 0, json.dumps(
                {"Self": {"DNSName": DNS + ".", "ID": "nTest1", "CapMap": {"funnel": None}}, "CertDomains": [DNS]}
            )
        if args[:3] == ["funnel", "status", "--json"]:
            return 0, json.dumps({"Web": web, "AllowFunnel": allow})
        if args[0] == "funnel" and args[-1].startswith("http://"):
            if box["funnel_fail"]:
                return 1, "funnel refused"
            host = f"{DNS}:{args[3].split('=')[1]}"
            web[host] = {"Handlers": {"/": {"Proxy": args[-1]}}}
            allow[host] = True
            return 0, ""
        if args[0] == "funnel" and args[-1] == "off":
            host = f"{DNS}:{args[1].split('=')[1]}"
            web.pop(host, None)
            allow.pop(host, None)
            return 0, ""
        return 1, "unexpected"

    monkeypatch.setattr(public_links, "_ts", ts)
    monkeypatch.setattr(public_links, "tailscale", ts)
    monkeypatch.setattr(store, "STATE_FILE", str(tmp_path / "app_access.json"))
    monkeypatch.setattr(firewall, "APPS_HOME_FILE", str(tmp_path / "firewall_apps_home.json"))
    monkeypatch.setattr(public_apps, "STATE_FILE", str(tmp_path / "public_apps.json"))
    monkeypatch.setattr(aa, "_containers", lambda: box["containers"])
    monkeypatch.setattr(aa, "_remote", lambda: box["remote"])
    monkeypatch.setattr(aa, "_netbird", lambda: box["netbird"])
    monkeypatch.setattr(aa, "probe", lambda port: "http")
    monkeypatch.setattr(aa, "on_host_network", lambda: True)
    monkeypatch.setattr(aa, "sync_tailnet", lambda: calls.append(["sync_tailnet"]) or "")
    monkeypatch.setattr(aa, "_audit", lambda *a: None)
    gates = _Gates(calls)
    monkeypatch.setattr(app_gate, "GATES", gates)
    aa._TARGETS.clear()
    aa._WHO.clear()
    box["gates"] = gates
    store.migrate([])  # an install that had its first look already (the migration has tests of its own)
    return box


def _first_start():
    os.remove(store.STATE_FILE)


def _funnel_targets(calls):
    return [c[-1] for c in calls if isinstance(c, list) and c and c[0] == "funnel" and c[-1].startswith("http")]


def test_every_app_starts_home_only(nas):
    v = aa.view("jellyfin")
    assert (
        v["mode"] == "home"
        and v["who"] == {"mode": "admins", "people": [], "groups": []}
        and v["url"] == "http://[HOST]:8096/"
    )
    assert v["sign_in_required"] is False and v["choices"]["public"]["ok"] is True
    assert _funnel_targets(nas["calls"]) == []


def test_a_public_link_only_ever_publishes_kibotos_sign_in_never_the_app(nas):
    v = aa.change("jellyfin", "public", "everyone", actor="admin")
    gate_port = app_gate.GATE_PORTS[10000]
    assert _funnel_targets(nas["calls"]) == [f"http://127.0.0.1:{gate_port}"]
    assert all(":8096" not in t for t in _funnel_targets(nas["calls"]))
    order = [
        c[0]
        for c in nas["calls"]
        if isinstance(c, tuple) or (isinstance(c, list) and c[:1] == ["funnel"] and c[-1].startswith("http"))
    ]
    assert order.index("gate") < order.index("funnel")  # the sign-in is up before anything is public
    assert v["mode"] == "public" and v["who"]["mode"] == "everyone" and v["sign_in_required"] is True
    assert v["url"] == f"https://{DNS}:10000/"
    assert store.record("jellyfin")["funnel_port"] == 10000


def test_no_gate_no_public_link(nas):
    nas["gates"].fail = True
    with pytest.raises(aa.AccessError) as e:
        aa.change("jellyfin", "public")
    assert e.value.code == "gate_failed"
    assert _funnel_targets(nas["calls"]) == [] and store.mode_of("jellyfin") == "home"


def test_a_refused_funnel_leaves_nothing_behind(nas):
    nas["funnel_fail"] = True
    with pytest.raises(aa.AccessError) as e:
        aa.change("jellyfin", "public")
    assert e.value.code == "tailscale_refused"
    assert nas["gates"].on == {} and store.mode_of("jellyfin") == "home"


@pytest.mark.parametrize(
    "setup,code",
    [
        (lambda nas, m: m.setattr(aa, "probe", lambda port: None), "not_http"),
        (lambda nas, m: nas["containers"].append(_app("mqtt", 1883)), "no_web_page"),
        (lambda nas, m: nas["remote"].update(state="Stopped"), "no_tailscale"),
        (lambda nas, m: m.setattr(aa, "on_host_network", lambda: False), "not_host_network"),
        (lambda nas, m: nas["containers"].__setitem__(0, _app("jellyfin", 8096, state="exited")), "not_running"),
    ],
)
def test_apps_that_cant_be_put_behind_the_sign_in_are_refused(nas, monkeypatch, setup, code):
    setup(nas, monkeypatch)
    name = "mqtt" if code == "no_web_page" else "jellyfin"
    with pytest.raises(aa.AccessError) as e:
        aa.change(name, "public")
    assert e.value.code == code
    assert _funnel_targets(nas["calls"]) == [] and nas["gates"].on == {}


def test_kibotos_own_parts_are_never_set(nas):
    with pytest.raises(aa.AccessError) as e:
        aa.change("kiboto", "public")
    assert e.value.code == "kiboto_itself" and _funnel_targets(nas["calls"]) == []


def test_funnel_not_allowed_yet_names_the_owners_steps(nas, monkeypatch):
    monkeypatch.setattr(
        public_links,
        "funnel_readiness",
        lambda: {"ready": False, "headscale": False, "dns_url": "https://d", "approve_url": "https://a"},
    )
    v = aa.view("jellyfin")
    assert v["choices"]["public"] == {
        "ok": False,
        "why": "funnel_not_ready",
        "dns_url": "https://d",
        "approve_url": "https://a",
    }
    with pytest.raises(aa.AccessError):
        aa.change("jellyfin", "public")
    assert _funnel_targets(nas["calls"]) == []


def test_a_port_remote_access_uses_is_never_taken(nas):
    aa.change("jellyfin", "public")
    nas["containers"].append(_app("immich", 2283))
    with pytest.raises(aa.AccessError) as e:
        aa.change("immich", "public")  # 10000 is jellyfin's, 443 serves Kiboto in the tailnet
    assert e.value.code == "no_free_port"


def test_leaving_public_takes_the_link_and_the_gate_away(nas):
    aa.change("jellyfin", "public")
    aa.change("jellyfin", "private")
    assert ["funnel", "--https=10000", "off"] in nas["calls"] and ("gate_stop", 10000) in nas["calls"]
    assert store.mode_of("jellyfin") == "private" and "funnel_port" not in store.record("jellyfin")


def test_the_choice_survives_an_update_that_recreates_the_container(nas):
    aa.change("jellyfin", "public")
    nas["containers"][0] = _app("jellyfin", 8097, id="new-container")  # recreated, another port
    aa._TARGETS.clear()
    assert aa.view("jellyfin")["mode"] == "public"
    assert aa.target("jellyfin").port == 8097  # the gate follows the new container
    aa.reconcile(now=1000.0)
    assert store.mode_of("jellyfin") == "public"


def test_an_app_gone_for_an_hour_loses_its_choice_and_its_link(nas):
    aa.change("jellyfin", "public")
    gone = [c for c in nas["containers"] if c["name"] != "jellyfin"]
    nas["containers"][:] = gone
    aa.reconcile(now=1000.0)
    assert store.mode_of("jellyfin") == "public" and store.record("jellyfin")["missing_since"] == 1000.0
    aa.reconcile(now=1000.0 + aa.MISSING_DROP_SECS / 2)  # an update in between: still there
    assert store.mode_of("jellyfin") == "public"
    aa.reconcile(now=1000.0 + aa.MISSING_DROP_SECS + 1)
    assert "jellyfin" not in store.records() and ["funnel", "--https=10000", "off"] in nas["calls"]


def test_after_a_restart_the_gate_starts_again(nas):
    aa.change("jellyfin", "public")
    nas["gates"].on.clear()  # Kiboto restarted: its threads are gone, Tailscale kept the address
    aa.reconcile(now=5.0)
    assert nas["gates"].on == {10000: "jellyfin"}


def test_a_stack_name_reaches_the_container_with_the_web_page(nas):
    nas["containers"].append(_app("immich_server", 2283, stack="immich"))
    nas["containers"].append({**_app("immich_redis", 6379, stack="immich"), "primary_port": None})
    assert aa.view("immich")["name"] == "immich_server"


def test_the_firewall_follows_the_choice(nas, monkeypatch):
    aa.sync_firewall(nas["containers"])
    assert firewall.home_only_app_ports() == (5432, 8096)  # Kiboto's own ports are not managed here
    rules = firewall.ruleset({"enabled": True, "outside": {}}, onlink=())
    assert "ct original proto-dst { 5432, 8096 } drop" in rules
    assert rules.index("proto-dst") < rules.index(f"ip saddr {firewall.MESH_V4} accept\n")
    loads = []
    monkeypatch.setattr(firewall, "keep_current", lambda: loads.append(1) or True)
    aa.change("jellyfin", "private")
    assert firewall.home_only_app_ports() == (5432,) and loads == [1]
    assert "{ 5432 } drop" in firewall.ruleset({"enabled": True, "outside": {}}, onlink=())
    aa.change("postgres", "private")
    assert "proto-dst" not in firewall.ruleset({"enabled": True, "outside": {}}, onlink=())


def test_an_install_with_a_private_network_keeps_its_apps_reachable_there(nas):
    _first_start()
    aa.ensure_migrated(nas["containers"])
    assert store.mode_of("jellyfin") == "private" and store.mode_of("postgres") == "private"
    assert "kiboto" not in store.records()
    nas["containers"].append(_app("newapp", 9999))
    assert store.mode_of("newapp") == "home"  # apps installed afterwards start home only


def test_an_install_without_one_starts_everything_home_only(nas):
    _first_start()
    nas["remote"]["state"] = "Stopped"
    aa.ensure_migrated(nas["containers"])
    assert store.migrated() and store.records() == {}


def test_remote_access_gives_home_only_apps_no_address_in_the_tailnet(nas, monkeypatch):
    rows = [{"name": "jellyfin", "state": "running", "webui_url": "http://[HOST]:8096/", "primary_port": 8096}]
    monkeypatch.setattr("backend.hardware.docker_stats.read_docker_containers", lambda: rows)
    monkeypatch.setattr(remote_access, "_app_port", lambda: 8082)
    monkeypatch.setattr(remote_access, "immich_port", lambda: None)
    _first_start()
    assert remote_access.web_apps() == [{"name": "jellyfin", "port": 8096}]  # before the first look: as before
    store.migrate([])
    assert remote_access.web_apps() == []
    store.put("jellyfin", "private")
    assert remote_access.web_apps() == [{"name": "jellyfin", "port": 8096}]


def test_an_address_without_a_sign_in_from_the_older_card_goes(nas, monkeypatch):
    with open(public_apps.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"10000": {"name": "jellyfin", "host_port": 8096}}, f)
    gone = []
    monkeypatch.setattr(public_apps, "unpublish", lambda port, actor="": gone.append(port))
    v = aa.view("jellyfin")
    assert v["sign_in_required"] is False and "public_without_sign_in" in [p["code"] for p in v["problems"]]
    aa.change("jellyfin", "home")
    assert gone == [10000]


def test_home_only_says_when_the_private_network_still_reaches_it(nas):
    codes = [p["code"] for p in aa.view("jellyfin")["problems"]]
    assert "home_not_enforced" in codes  # Tailscale is connected and the firewall is off


def test_the_gate_asks_kibotos_sign_in_and_reads_its_answer(monkeypatch):
    revoked = []
    monkeypatch.setattr(aa, "_revoke", revoked.append)
    assert aa.read_login(200, {"status": "mfa_required", "mfa_token": "m", "code": False, "passkey": True}) == {
        "status": "code",
        "mfa_token": "m",
        "passkey_only": True,
    }
    ok = aa.read_login(200, {"status": "ok", "token": "t", "user": {"id": "u1", "username": "a", "scopes": ["x"]}})
    user = {"id": "u1", "username": "a", "scopes": ["x"], "role": "", "groups": []}
    # what header sign-in would tell an app (sso-7): no such account here, so no name or e-mail
    user.update(name="", email="", role_group="kiboto-adults")
    assert ok == {"status": "ok", "token": "t", "user": user}
    unfinished = aa.read_login(200, {"status": "ok", "token": "t2", "user": {}, "must_change_password": True})
    assert unfinished["reason"] == "finish_at_home" and revoked == ["t2"]
    assert aa.read_login(429, {})["reason"] == "busy"
    assert aa.read_login(403, {"error": "outside_signin_hours"})["reason"] == "hours"
    assert aa.read_login(401, {"error": "invalid_credentials"})["reason"] == "wrong"


def test_admins_or_everyone(monkeypatch):
    assert aa.may_open({"scopes": ["system:config"]}, "admins")
    assert not aa.may_open({"scopes": ["files:read"]}, "admins")
    assert aa.may_open({"scopes": []}, "everyone")


def test_picked_people_and_groups_and_administrators_always():
    who = {"mode": "some", "people": ["u-ben"], "groups": ["family"]}
    assert aa.may_open({"id": "u-ben", "scopes": [], "groups": []}, who)
    assert aa.may_open({"id": "u-cara", "scopes": [], "groups": ["family"]}, who)
    assert not aa.may_open({"id": "u-dan", "scopes": [], "groups": ["office"]}, who)
    assert aa.may_open({"id": "u-admin", "scopes": ["*"], "groups": []}, who)


def test_an_older_who_string_reads_as_its_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "STATE_FILE", str(tmp_path / "a.json"))
    (tmp_path / "a.json").write_text(json.dumps({"apps": {"jf": {"mode": "public", "who": "everyone"}}}))
    assert store.record("jf")["who"] == {"mode": "everyone", "people": [], "groups": []}
    assert store.clean_who({"mode": "admins", "people": ["x"]}) == {"mode": "admins", "people": [], "groups": []}
    assert store.clean_who("nonsense")["mode"] == "admins"


def test_who_names_only_people_and_groups_that_exist(nas, monkeypatch):
    monkeypatch.setattr("backend.users_db.list_users", lambda: [{"id": "u-ben", "username": "ben"}])
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {"family": ["ben"]})
    who = {"mode": "some", "people": ["u-ben"], "groups": ["family"]}
    v = aa.change("jellyfin", "public", who)
    assert v["who"] == who and store.record("jellyfin")["who"] == who
    for bad, code in (({**who, "people": ["u-gone"]}, "unknown_person"), ({**who, "groups": ["x"]}, "unknown_group")):
        with pytest.raises(aa.AccessError) as e:
            aa.change("jellyfin", "public", bad)
        assert e.value.code == code
    with pytest.raises(aa.AccessError) as e:
        aa.change("jellyfin", "public", {"mode": "world"})
    assert e.value.code == "bad_who"


def test_the_people_list_is_only_for_those_who_may_read_it(nas, monkeypatch):
    monkeypatch.setattr(
        "backend.users_db.list_users",
        lambda: [
            {"id": "u-a", "username": "anna", "display_name": "Anna", "status": "active"},
            {"id": "u-b", "username": "ben", "display_name": "", "status": "active"},
            {"id": "u-c", "username": "old", "status": "disabled"},
        ],
    )
    monkeypatch.setattr(
        "backend.users_db.get_user_by_id", lambda uid: {"scopes": ["*"] if uid == "u-a" else ["shares:read"]}
    )
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {"family": ["anna", "ben"]})
    assert "people" not in aa.view("jellyfin")
    v = aa.view("jellyfin", with_people=True)
    assert v["people"] == [
        {"id": "u-a", "username": "anna", "name": "Anna", "admin": True},
        {"id": "u-b", "username": "ben", "name": "ben", "admin": False},
    ]
    assert v["groups"] == [{"id": "family", "name": "family", "members": 2}]


# --- the routes ------------------------------------------------------------------------------------


@pytest.mark.real_confirmations
def test_a_public_link_is_confirmed_first(client, auth_headers, nas):
    res = client.put("/api/docker/apps/jellyfin/access", json={"mode": "public"}, headers=auth_headers)
    assert res.status_code == 428 and res.json()["action"] == "apps.access_public"
    assert _funnel_targets(nas["calls"]) == []


def test_the_routes_read_and_set_it(client, auth_headers, nas):
    got = client.get("/api/docker/apps/jellyfin/access", headers=auth_headers)
    assert got.status_code == 200
    body = got.json()
    assert {"mode", "url", "sign_in_required", "problems"} <= set(body) and body["mode"] == "home"
    put = client.put("/api/docker/apps/jellyfin/access", json={"mode": "private"}, headers=auth_headers)
    assert put.status_code == 200 and put.json()["mode"] == "private"
    bad = client.put("/api/docker/apps/kiboto/access", json={"mode": "public"}, headers=auth_headers)
    assert bad.status_code == 400 and bad.json()["error"] == "app_access_kiboto_itself"
    assert client.get("/api/docker/apps/nope/access", headers=auth_headers).status_code == 404
    assert (
        client.put("/api/docker/apps/jellyfin/access", json={"mode": "world"}, headers=auth_headers).status_code == 422
    )


def test_the_gate_uses_kibotos_real_sign_in(client, monkeypatch):
    """The gate's sign-in goes through /api/auth/login itself: a right password gives a session that
    Kiboto's own session check knows, a wrong one gives nothing, and an empty name is never sent."""
    import httpx

    def post(url, json=None, headers=None, timeout=None):
        assert url.endswith("/api/auth/login")
        return client.post("/api/auth/login", json=json, headers=headers)

    monkeypatch.setattr(httpx, "post", post)
    wrong = aa.sign_in({"username": "admin", "password": "Dummy-Other-77", "ip": "198.51.100.7"})
    assert wrong == {"status": "refused", "reason": "wrong"}
    first = aa.sign_in({"username": "admin", "password": "admin", "ip": "198.51.100.7"})
    assert first == {"status": "refused", "reason": "finish_at_home"}  # a first password: set up at home first
    import sqlite3

    from backend import users_db

    with sqlite3.connect(users_db.USERS_DB_PATH) as conn:
        conn.execute("UPDATE users SET must_change_password = 0 WHERE username = 'admin'")
    monkeypatch.setattr("backend.api.auth.is_using_default_password", lambda: False)
    ok = aa.sign_in({"username": "admin", "password": "admin", "ip": "198.51.100.7", "agent": "phone"})
    assert ok["status"] == "ok" and ok["token"], ok
    user = aa._session_user(ok["token"])
    assert user and user["username"] == "admin" and aa.may_open(user, "admins")
    aa._revoke(ok["token"])
    assert aa._session_user(ok["token"]) is None


def test_family_sign_in_keeps_its_tailnet_address_after_the_first_look(nas, monkeypatch):
    """Kiboto's own Pocket ID counts as no app of the household's, so the migration gave it no
    choice and per-app access refuses one: it must still be served in the tailnet at :11411."""
    from backend.services import family_signin

    rows = [
        {"name": "jellyfin", "state": "running", "webui_url": "http://[HOST]:8096/", "primary_port": 8096},
        {"name": family_signin.CONTAINER, "state": "running", "webui_url": "http://[HOST]:1411/", "primary_port": 1411},
    ]
    monkeypatch.setattr("backend.hardware.docker_stats.read_docker_containers", lambda: rows)
    monkeypatch.setattr(remote_access, "_app_port", lambda: 8082)
    monkeypatch.setattr(remote_access, "immich_port", lambda: None)
    _first_start()
    store.migrate([])
    assert remote_access.web_apps() == [{"name": family_signin.CONTAINER, "port": 1411}]
    assert family_signin.CONTAINER in remote_access.ALWAYS_IN_TAILNET
    assert family_signin.PORT + remote_access.tailnet_ports.APP_OFFSET == family_signin.HTTPS_PORT
