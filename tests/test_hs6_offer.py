"""Headscale H6: the home network (subnet router) and the home internet (exit node) for administrators,
and the names devices have on the private network. Off by default and while the server is off; turned
on only by an administrator with the NAS on its network; granted to the admins' group only, offered
only by tag:nas; turning one off takes the offer, the grant and the approval away again."""

import json
import logging
import os

import pytest

from backend.hardware.net import tailscale
from backend.services import (
    headscale_api,
    headscale_devices,
    headscale_join,
    headscale_offer,
    headscale_policy,
    headscale_routes,
    headscale_server,
    headscale_state,
    nas_name,
)

NAME = "home.duckdns.org"
URL = f"https://{NAME}"
NOW = 1_800_000_000.0
HOME_NET = "192.0.2.0/24"
PORTS = {"web": ["tcp:443", "tcp:8082"], "apps": ["tcp:8096"], "files": ["tcp:445"]}
ADULT = {"id": "a-1", "username": "sam", "display_name": "Sam", "role_id": "share_user", "status": "active"}
KID = {"id": "k-1", "username": "den", "display_name": "Den", "role_id": "kid", "status": "active"}
ADMIN = {"id": "s-1", "username": "admin", "display_name": "Admin", "role_id": "superadmin", "status": "active"}


def _node(nid, user="", tags=(), name="", online=True, seen=NOW - 60, approved=(), announced=()):
    return {
        "id": str(nid),
        "name": name or f"dev{nid}",
        "hostname": f"host{nid}",
        "user": user,
        "user_id": "",
        "tags": list(tags),
        "ips": [f"100.64.0.{nid}"],
        "online": online,
        "last_seen": seen,
        "expiry": 0.0,
        "approved": list(approved),
        "announced": list(announced),
    }


class FakeApi:
    """The server's adapter: users, nodes, the policy check and route approvals; records calls."""

    def __init__(self):
        self.users_ = [{"id": "1", "name": "kb-s-1"}, {"id": "2", "name": "kb-a-1"}, {"id": "3", "name": "kb-k-1"}]
        self.nodes_ = [
            _node(1, tags=["tag:nas"], name="kiboto"),
            _node(2, "kb-a-1", name="sams-phone"),
            _node(3, "kb-k-1", name="dens-tablet"),
        ]
        self.approvals, self.check_said, self.refuse_approve = [], "", False

    def users(self):
        return [dict(u) for u in self.users_]

    def nodes(self):
        return [dict(n) for n in self.nodes_]

    def check_policy(self, path):
        return self.check_said

    def approve_routes(self, node_id, prefixes):
        if self.refuse_approve:
            raise headscale_api.HeadscaleApiError("Headscale refused nodes approve-routes.")
        wanted = headscale_api.routes(prefixes)
        self.approvals.append((node_id, wanted))
        for n in self.nodes_:
            if n["id"] == node_id:
                n["approved"] = wanted
                n["announced"] = wanted  # the NAS offers what Tailscale was told (FakeTailscale below)


class FakeTailscale:
    def __init__(self):
        self.argv, self.fail = [], ""

    def __call__(self, args, timeout=10.0):
        self.argv.append(list(args))
        return (1, f"error\n{self.fail}") if self.fail else (0, "")


@pytest.fixture
def env(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    home = tmp_path / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    monkeypatch.setattr(tailscale, "SETTINGS_FILE", str(tmp_path / "remote_access.json"))
    monkeypatch.setattr(nas_name, "config", lambda: {"name": "den"})
    headscale_state.update(enabled=True, hostname=NAME)
    os.makedirs(home / "etc", exist_ok=True)
    tailscale.set_login_server(URL)  # the NAS is on its own server's network
    tailscale.update_settings(kept_routes="198.51.100.0/24", kept_exit_node=True)  # Tailscale's own account
    api = FakeApi()
    monkeypatch.setattr(headscale_api, "adapter", lambda minor, socket_path="": api)
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "running"})
    monkeypatch.setattr(headscale_server, "reload", lambda: True)
    monkeypatch.setattr(headscale_policy, "ports", lambda: PORTS)
    monkeypatch.setattr(tailscale, "detect_local_subnets", lambda fallback=True: [HOME_NET, "100.100.0.0/16"])
    ts = FakeTailscale()
    monkeypatch.setattr(tailscale, "run_cli", ts)
    monkeypatch.setattr(tailscale, "_run_tailscale_cmd", ts)  # reapply_kept's way: never the machine's own
    audits = []
    monkeypatch.setattr(headscale_offer, "_audit", lambda event, actor, ip, **d: audits.append((event, actor, d)))
    from backend import users_db

    monkeypatch.setattr(users_db, "list_users", lambda db_path=None: [dict(ADMIN), dict(ADULT), dict(KID)])
    return {"api": api, "ts": ts, "audits": audits, "home": home, "caplog": caplog}


def _policy(env):
    text = (env["home"] / "etc" / "policy.hujson").read_text()
    return json.loads(text.split("\n", 1)[1])


def _sets(env):
    return [a for a in env["ts"].argv if a[0] == "set"]


# --------------------------------------------------------------------------------- the adapter
def test_routes_are_checked_and_read_in_both_shapes():
    assert headscale_api.routes(["192.0.2.0/24", "::/0", "0.0.0.0/0", "192.0.2.0/24"]) == [
        "0.0.0.0/0",
        "192.0.2.0/24",
        "::/0",
    ]
    for bad in (["--all"], ["192.0.2.1/24"], ["home"], [f"10.{i}.0.0/16" for i in range(40)]):
        with pytest.raises(ValueError):
            headscale_api.routes(bad)
    n29 = headscale_api.node({"id": 1, "available_routes": ["192.0.2.0/24", 7], "approved_routes": []})
    n30 = headscale_api.node({"id": 1, "hostname": "x", "availableRoutes": ["::/0"], "approvedRoutes": ["::/0"]})
    assert (n29["announced"], n29["approved"]) == (["192.0.2.0/24"], [])
    assert (n30["announced"], n30["approved"]) == (["::/0"], ["::/0"])
    assert headscale_api.node({"id": 1})["approved"] == []


def test_approving_routes_on_029_and_030():
    seen = []

    def run(argv):
        seen.append(argv)
        return 0, "{}"

    api = headscale_api.Exec029(run)
    api.approve_routes("12", ["192.0.2.0/24", "0.0.0.0/0"])
    api.approve_routes("12", [])
    assert seen == [
        ["headscale", "nodes", "approve-routes", "--identifier", "12", "--routes=0.0.0.0/0,192.0.2.0/24", "-o", "json"],
        ["headscale", "nodes", "approve-routes", "--identifier", "12", "--routes=", "-o", "json"],
    ]
    with pytest.raises(ValueError):
        api.approve_routes("12; x", [])
    calls = []
    sock = headscale_api.Socket030("/x", call=lambda m, p, b: calls.append((m, p, b)) or (200, {}))
    sock.approve_routes("12", ["::/0"])
    assert calls == [("POST", "/nodes/12/approve_routes", {"routes": ["::/0"]})]


# ---------------------------------------------------------------------------------- the switches
def test_off_by_default_and_the_home_networks_offered(env, monkeypatch):
    assert headscale_routes.switches() == {"home_routes": [], "exit_node": False, "url": ""}
    assert headscale_routes.wanted() == ([], False) and headscale_routes.approved_routes() == []
    assert headscale_routes.home_networks() == [HOME_NET]  # never the private network's own range
    monkeypatch.setattr(
        tailscale,
        "detect_local_subnets",
        lambda fallback=True: ["100.64.0.0/10", "8.8.8.0/24", "10.0.0.0/7", "bad", "fd00::/8", "10.1.0.0/16"],
    )
    assert headscale_routes.home_networks() == ["10.1.0.0/16"]  # private IPv4 only, not the tailnet's
    tailscale.update_settings(own_server={"home_routes": ["junk"], "exit_node": "yes"})
    assert headscale_routes.switches()["home_routes"] == [] and not headscale_routes.switches()["exit_node"]
    assert not headscale_routes.turn_both_off()


def test_the_nas_device_and_its_approvals(env):
    old = _node(7, tags=["tag:nas"], online=False, seen=NOW - 9000, approved=["0.0.0.0/0", "::/0"])
    nodes = [old, *env["api"].nodes_]
    assert headscale_routes.the_nas(nodes)["id"] == "1" and headscale_routes.the_nas([]) == {}
    api = env["api"]
    headscale_routes.keep([HOME_NET], True, URL)
    assert headscale_routes.reconcile(api, nodes) == 2
    assert sorted(api.approvals) == [("1", ["0.0.0.0/0", HOME_NET, "::/0"]), ("7", [])]
    api.approvals.clear()
    assert headscale_routes.reconcile(api, api.nodes()) == 0 and api.approvals == []  # already so
    assert headscale_routes.reconcile(object(), nodes) == 0  # an adapter that cannot approve
    api.refuse_approve = True
    headscale_routes.keep([], False, URL)
    assert headscale_routes.reconcile(api, api.nodes()) == 0
    assert "the NAS's routes were not set" in env["caplog"].text


# --------------------------------------------------------------------- Tailscale's start-up step
def test_tailscale_gets_this_servers_switches_on_its_profile(env):
    s = tailscale.settings()
    assert tailscale.own_server_args(s) is None  # nothing kept for the own server yet
    headscale_routes.keep([HOME_NET], False, URL)
    s = tailscale.settings()
    assert tailscale.own_server_args(s) == [f"--advertise-routes={HOME_NET}", "--advertise-exit-node=false"]
    assert tailscale.own_server_args({**s, "login_server": "https://other.example.net"}) is None
    bad = {**s, "own_server": {**s["own_server"], "home_routes": ["--x", HOME_NET], "exit_node": True}}
    assert tailscale.own_server_args(bad) == [f"--advertise-routes={HOME_NET}", "--advertise-exit-node=true"]
    # at start: this server's switches, never the ones kept for Tailscale's own account
    assert tailscale.reapply_kept() == [f"--advertise-routes={HOME_NET}", "--advertise-exit-node=false"]
    assert _sets(env) == [["set", f"--advertise-routes={HOME_NET}", "--advertise-exit-node=false"]]
    env["ts"].fail = "no"
    assert tailscale.reapply_kept() == []
    env["ts"].fail = ""
    tailscale.set_login_server("")  # back on Tailscale's account: its own kept switches
    env["ts"].argv.clear()
    assert tailscale.reapply_kept() == ["--advertise-routes=198.51.100.0/24", "--advertise-exit-node=true"]


def test_the_start_up_step_waits_for_the_own_servers_switches(env, monkeypatch):
    import time

    from backend import main

    slept = []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(tailscale, "installed", lambda: True)
    monkeypatch.setattr(tailscale, "reapply_kept", lambda: ["x"])
    s = {k: v for k, v in tailscale.settings().items() if k not in ("kept_routes", "kept_exit_node")}
    tailscale.atomic_write_json(tailscale.SETTINGS_FILE, s)
    main._reapply_tailscale_options()
    assert slept == []  # nothing kept anywhere: no polling
    headscale_routes.keep([], True, URL)
    main._reapply_tailscale_options()
    assert slept == [30]


# --------------------------------------------------------------------------- the access rules
def test_the_sync_grants_them_to_admins_and_approves_them_on_the_nas(env):
    api = env["api"]
    assert headscale_devices.sync(NOW, api)["rules"] == "ok"
    doc = _policy(env)
    assert doc["autoApprovers"] == {"routes": {}, "exitNode": []}  # off by default
    assert not any(g["dst"] in ([HOME_NET], ["autogroup:internet"]) for g in doc["grants"])
    assert api.approvals == []
    headscale_routes.keep([HOME_NET], True, URL)
    headscale_devices.sync(NOW, api)
    doc = _policy(env)
    extra = [g for g in doc["grants"] if g["dst"] in ([HOME_NET], ["autogroup:internet"])]
    assert len(extra) == 2 and all(g["src"] == ["group:admins"] for g in extra)  # nobody else
    assert doc["autoApprovers"] == {"routes": {HOME_NET: ["tag:nas"]}, "exitNode": ["tag:nas"]}
    assert api.approvals == [("1", ["0.0.0.0/0", HOME_NET, "::/0"])]


# --------------------------------------------------------------------------------- the card
def test_status_shows_the_names_and_the_switches(env, monkeypatch):
    st = headscale_offer.status()
    assert st["server"] == "running" and st["joined"] is True and st["domain"] == "den.internal"
    assert st["nas_name"] == "kiboto.den.internal"
    assert st["names"] == ["dens-tablet.den.internal", "sams-phone.den.internal"] and st["more"] == 0
    assert st["home"] == {"state": "off", "routes": []} and st["exit_node"] == {"state": "off"}
    assert st["offered"] == [HOME_NET]
    headscale_routes.keep([HOME_NET], True, URL)
    assert headscale_offer.status()["home"]["state"] == "waiting"  # not offered and approved yet
    env["api"].nodes_[0].update(announced=[HOME_NET, "0.0.0.0/0", "::/0"], approved=[HOME_NET, "0.0.0.0/0", "::/0"])
    st = headscale_offer.status()
    assert st["home"] == {"state": "on", "routes": [HOME_NET]} and st["exit_node"]["state"] == "on"
    env["api"].nodes_ += [_node(10 + i, "kb-a-1", name=f"laptop{i}") for i in range(9)]
    st = headscale_offer.status()
    assert len(st["names"]) == headscale_offer.NAMES_SHOWN and st["more"] == 3
    tailscale.set_login_server("")
    assert headscale_offer.status()["joined"] is False  # back on Tailscale's account


def test_status_while_the_server_is_off_or_does_not_answer(env, monkeypatch):
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "off"})
    st = headscale_offer.status()
    assert st["server"] == "off" and st["joined"] is False and st["names"] == []
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "running"})

    def down():
        raise headscale_api.HeadscaleApiError("The remote access server is not running.")

    env["api"].nodes = down
    assert headscale_offer.status()["error"] == "The remote access server is not running."


# ------------------------------------------------------------------------------- turning them
def test_turning_the_home_network_on_and_off(env):
    api = env["api"]
    st = headscale_offer.change(home=True, actor="admin", ip="192.0.2.10")
    assert headscale_routes.switches() == {"home_routes": [HOME_NET], "exit_node": False, "url": URL}
    assert _sets(env) == [["set", f"--advertise-routes={HOME_NET}", "--advertise-exit-node=false"]]
    assert api.approvals[-1] == ("1", [HOME_NET])
    assert _policy(env)["autoApprovers"]["routes"] == {HOME_NET: ["tag:nas"]}
    assert st["home"]["state"] == "on" and st["exit_node"]["state"] == "off"
    assert env["audits"] == [("headscale.home_network_on", "admin", {"networks": [HOME_NET]})]
    st = headscale_offer.change(home=False, actor="admin")
    assert _sets(env)[-1] == ["set", "--advertise-routes=", "--advertise-exit-node=false"]
    assert api.approvals[-1] == ("1", []) and _policy(env)["autoApprovers"]["routes"] == {}
    assert not any(g["dst"] == [HOME_NET] for g in _policy(env)["grants"])
    assert st["home"] == {"state": "off", "routes": []}
    assert env["audits"][-1] == ("headscale.home_network_off", "admin", {})


def test_turning_the_home_internet_on_and_off(env):
    api = env["api"]
    headscale_offer.change(exit_node=True, actor="admin")
    assert _sets(env) == [["set", "--advertise-routes=", "--advertise-exit-node=true"]]
    assert api.approvals[-1] == ("1", ["0.0.0.0/0", "::/0"])
    assert _policy(env)["autoApprovers"]["exitNode"] == ["tag:nas"]
    assert env["audits"] == [("headscale.exit_node_on", "admin", {})]
    headscale_offer.change(exit_node=False, actor="admin")
    assert api.approvals[-1] == ("1", []) and _policy(env)["autoApprovers"]["exitNode"] == []
    assert env["audits"][-1] == ("headscale.exit_node_off", "admin", {})
    headscale_offer.change(exit_node=False)
    assert len(env["audits"]) == 2  # nothing changed: nothing logged


def test_refused_without_the_server_the_nas_or_a_home_network(env, monkeypatch):
    tailscale.set_login_server("")
    with pytest.raises(headscale_offer.OfferError) as e:
        headscale_offer.change(home=True)
    assert e.value.code == "not_joined"
    tailscale.set_login_server(URL)
    monkeypatch.setattr(tailscale, "detect_local_subnets", lambda fallback=True: [])
    with pytest.raises(headscale_offer.OfferError) as e:
        headscale_offer.change(home=True)
    assert e.value.code == "no_home_network" and headscale_routes.switches()["home_routes"] == []

    def down():
        raise headscale_api.HeadscaleApiError("no")

    env["api"].nodes = down
    with pytest.raises(headscale_offer.OfferError) as e:
        headscale_offer.change(exit_node=True)
    assert e.value.code == "server_failed" and e.value.status == 502
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "stopped"})
    with pytest.raises(headscale_offer.OfferError) as e:
        headscale_offer.change(exit_node=True)
    assert e.value.code == "server_off"
    assert _sets(env) == [] and env["audits"] == []


def test_a_refused_step_puts_everything_back(env, monkeypatch):
    api = env["api"]
    env["ts"].fail = "permission denied"
    with pytest.raises(headscale_offer.OfferError) as e:
        headscale_offer.change(home=True)
    assert e.value.code == "tailscale_refused" and "permission denied" in str(e.value)
    assert headscale_routes.switches()["home_routes"] == []
    assert _policy(env)["autoApprovers"] == {"routes": {}, "exitNode": []}  # the grant went again
    assert api.approvals == [("1", [HOME_NET]), ("1", [])]
    env["ts"].fail = ""
    api.check_said = "grants: bad"
    with pytest.raises(headscale_offer.OfferError) as e:
        headscale_offer.change(exit_node=True)
    assert e.value.code == "rules_refused" and headscale_routes.switches()["exit_node"] is False
    assert env["audits"] == []
    # the NAS signs in elsewhere by the time Tailscale is told
    api.check_said = ""
    monkeypatch.setattr(tailscale, "own_server_args", lambda s: None)
    with pytest.raises(headscale_offer.OfferError) as e:
        headscale_offer.change(exit_node=True)
    assert e.value.code == "not_joined"


def test_turning_the_server_off_turns_both_off(env):
    headscale_offer.change(home=True, exit_node=True)
    env["ts"].argv.clear()
    headscale_offer.after_server_off()
    assert headscale_routes.switches() == {"home_routes": [], "exit_node": False, "url": URL}
    assert _sets(env) == [["set", "--advertise-routes=", "--advertise-exit-node=false"]]  # at once
    env["ts"].argv.clear()
    headscale_offer.after_server_off()
    assert _sets(env) == []  # both were off already
    headscale_routes.keep([HOME_NET], False, URL)
    env["ts"].fail = "down"
    tailscale.set_login_server("")  # went back already: nothing to tell this profile
    headscale_offer.after_server_off()
    assert _sets(env) == [] and headscale_routes.switches()["home_routes"] == []
    tailscale.set_login_server(URL)
    headscale_routes.keep([HOME_NET], False, URL)
    headscale_offer.after_server_off()
    assert "still offers the home network" in env["caplog"].text


def test_the_profiles_joining_keeps_stay_beside_the_switches(env):
    tailscale.update_settings(own_server={"own_profile": "c0de", "back_profile": "a1b2"})
    headscale_routes.keep([HOME_NET], False, URL)
    kept = tailscale.settings()["own_server"]
    assert kept["own_profile"] == "c0de" and kept["back_profile"] == "a1b2"
    assert headscale_routes.KEPT == headscale_join._KEPT


# ---------------------------------------------------------------------------------- the routes
def test_routes_offer(client, auth_headers, monkeypatch):
    monkeypatch.setattr(headscale_offer, "status", lambda: {"joined": True})
    assert client.get("/api/network/headscale/offer", headers=auth_headers).json() == {"joined": True}
    seen = []
    monkeypatch.setattr(
        headscale_offer, "change", lambda home, exit_node, actor, ip: seen.append((home, exit_node)) or {"ok": 1}
    )
    r = client.post("/api/network/headscale/offer", json={"exit_node": True}, headers=auth_headers)
    assert r.status_code == 200 and seen == [(None, True)]

    def refused(home, exit_node, actor, ip):
        raise headscale_offer.OfferError("Start the remote access server first.", "server_off")

    monkeypatch.setattr(headscale_offer, "change", refused)
    r = client.post("/api/network/headscale/offer", json={"home_network": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "server_off"


def test_tailscales_own_switches_wait_while_the_nas_is_on_its_own_server(client, auth_headers, monkeypatch):
    from backend.hardware import network

    monkeypatch.setattr(headscale_state, "is_own", lambda url: True)
    monkeypatch.setattr(network, "execute_tailscale_set_routes", lambda **k: pytest.fail("must not offer"))
    monkeypatch.setattr(network, "execute_tailscale_set_exit_node", lambda **k: pytest.fail("must not offer"))
    for path, body in (("set-routes", {"routes": HOME_NET}), ("set-exit-node", {"enabled": True})):
        r = client.post(f"/api/network/mesh-vpn/tailscale/{path}", json=body, headers=auth_headers)
        assert r.status_code == 409 and r.json()["error"] == "own_server"
    monkeypatch.setattr(headscale_state, "is_own", lambda url: False)
    monkeypatch.setattr(network, "execute_tailscale_set_exit_node", lambda enabled: {"status": "ok"})
    r = client.post("/api/network/mesh-vpn/tailscale/set-exit-node", json={"enabled": True}, headers=auth_headers)
    assert r.json() == {"status": "ok"}


def test_turning_the_server_off_turns_the_switches_off_before_going_back(client, auth_headers, monkeypatch):
    order = []
    monkeypatch.setattr(headscale_server, "turn_off", lambda: {"state": "off"})
    monkeypatch.setattr(headscale_offer, "after_server_off", lambda: order.append("offer"))
    monkeypatch.setattr(headscale_join, "after_server_off", lambda: order.append("back") or True)
    assert client.post("/api/network/headscale/off", headers=auth_headers).json() == {"state": "off"}
    assert order == ["offer", "back"]
