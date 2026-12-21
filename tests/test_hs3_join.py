"""Headscale H3: the NAS joins its own server's private network. A tagged single-use key handed to
Tailscale as a file (never in a command line, a log, the settings or an answer), the container made
again with the server's name on loopback, profiles kept so the NAS can go back to Tailscale in one
tap, what stops listed from the live state, and the routes."""

import json
import logging
import os

import pytest

from backend import docker_proxy
from backend.hardware.net import tailscale, tailscale_setup
from backend.services import (
    elevation_password,
    family_access,
    family_portal,
    fleet,
    headscale_api,
    headscale_join,
    headscale_server,
    headscale_state,
    nas_name,
    public_links,
    remote_access,
    tailnet_ports,
)

NAME = "home.duckdns.org"
URL = f"https://{NAME}"
SECRET = "hskey-auth-feedfacefeedfacefeedfacefeedface0001"  # a made-up auth key: must never be seen


def _container(state_dir, made=True, hosts=None, env=None, running=True):
    labels = {"app.name": headscale_join.KIBOTO_MADE} if made else {"app.name": "mine"}
    return {
        "State": {"Running": running},
        "Config": {
            "Image": "tailscale/tailscale:stable",
            "Env": env if env is not None else ["TS_STATE_DIR=/var/lib/tailscale", "TS_AUTHKEY=tskey-old-used"],
            "Labels": labels,
        },
        "HostConfig": {
            "NetworkMode": "host",
            "CapAdd": ["NET_ADMIN", "NET_RAW"],
            "Binds": [f"{state_dir}:/var/lib/tailscale"],
            "Devices": [{"PathOnHost": "/dev/net/tun", "PathInContainer": "/dev/net/tun", "CgroupPermissions": "rwm"}],
            "RestartPolicy": {"Name": "unless-stopped"},
            "ExtraHosts": hosts or [],
        },
        "Mounts": [{"Source": str(state_dir), "Destination": "/var/lib/tailscale"}],
    }


class FakeDocker:
    def __init__(self, info):
        self.info, self.calls = info, []

    def __call__(self, method, path, body=None, headers=None):
        self.calls.append((method, path, body, headers))
        if path == "/containers/tailscale/json":
            return (200, self.info) if self.info else (404, {})
        if path.startswith("/containers/create"):
            hc = body["HostConfig"]
            self.info = {
                "State": {"Running": False},
                "Config": {"Image": body["Image"], "Env": body["Env"], "Labels": body["Labels"]},
                "HostConfig": hc,
                "Mounts": self.info["Mounts"] if self.info else [],
            }
            return 201, {"Id": "new"}
        if path.endswith("/start"):
            if self.info:
                self.info["State"]["Running"] = True
            return 204, {}
        return 204, {}


class FakeTailscale:
    """`tailscale` inside the container: profiles, switch, login and up; records every argv."""

    def __init__(self, folder, profiles=None, login_ok=True):
        self.folder, self.argv, self.login_ok = folder, [], login_ok
        self.profiles = profiles if profiles is not None else []
        self.read_key = ""

    def __call__(self, args, timeout=10.0):
        self.argv.append(list(args))
        if args[:2] == ["switch", "--list"]:
            return 0, json.dumps(
                [
                    {"id": p["id"], "tailnet": p["tailnet"], "account": p["account"], "selected": p["current"]}
                    for p in self.profiles
                ]
            )
        if args[0] == "switch":
            for p in self.profiles:
                p["current"] = p["id"] == args[1]
            return 0, ""
        if args[0] in ("login", "up"):
            path = next(a for a in args if a.startswith("--auth-key=file:"))[len("--auth-key=file:") :]
            with open(os.path.join(self.folder, os.path.basename(path)), encoding="utf-8") as f:
                self.read_key = f.read()
            if not self.login_ok:
                return 1, "timeout waiting for Running"
            for p in self.profiles:
                p["current"] = False
            self.profiles.append(
                {"id": "c0de", "tailnet": "den.internal", "account": "tagged-devices", "current": True}
            )
            return 0, ""
        return 0, ""


class FakeApi:
    def __init__(self):
        self.made, self.expired = [], []

    def create_key(self, user_id="", tags=(), minutes=15):
        self.made.append((user_id, list(tags), minutes))
        return {"id": "42", "key": SECRET, "expires": 0.0}

    def expire_key(self, key_id):
        self.expired.append(key_id)

    def ping(self):
        return True


@pytest.fixture
def env(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    home = tmp_path / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    monkeypatch.setattr(tailscale, "SETTINGS_FILE", str(tmp_path / "remote_access.json"))
    monkeypatch.setattr(nas_name, "config", lambda: {"name": "den"})
    monkeypatch.setattr(elevation_password, "enforced", lambda: False)
    monkeypatch.setattr(headscale_join.runtime, "in_container", lambda: False)
    headscale_state.update(enabled=True, hostname=NAME)
    state_dir = tmp_path / "ts-state"
    state_dir.mkdir()
    docker = FakeDocker(_container(state_dir))
    monkeypatch.setattr(headscale_join, "_docker", docker)
    ts = FakeTailscale(
        str(state_dir), [{"id": "a1b2", "tailnet": "example.ts.net", "account": "sam@", "current": True}]
    )
    monkeypatch.setattr(tailscale, "run_cli", ts)
    api = FakeApi()
    monkeypatch.setattr(headscale_join.headscale_api, "adapter", lambda minor, socket_path="": api)
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "running"})
    monkeypatch.setattr(
        headscale_join, "what_stops", lambda: [{"id": s, "in_use": False} for s in headscale_join.STOPS]
    )
    audits = []
    monkeypatch.setattr(headscale_join, "_audit", lambda event, actor, ip, **d: audits.append((event, actor, d)))
    reapplied = []
    monkeypatch.setattr(tailscale, "reapply_kept", lambda: reapplied.append(1) or [])
    return {
        "docker": docker,
        "ts": ts,
        "api": api,
        "dir": state_dir,
        "audits": audits,
        "reapplied": reapplied,
        "tmp": tmp_path,
        "caplog": caplog,
    }


def _never_seen(env, *more):
    """The key is in no command line, file left behind, setting, log line or answer."""
    for argv in env["ts"].argv:
        assert not any(SECRET in a for a in argv)
    assert os.listdir(env["dir"]) == []
    assert SECRET not in (env["tmp"] / "remote_access.json").read_text()
    assert SECRET not in env["caplog"].text
    for thing in more:
        assert SECRET not in json.dumps(thing)


# ------------------------------------------------------------------------------- the state file
def test_the_own_server_and_its_names_only_while_it_is_on(env):
    assert headscale_state.own_url() == URL and headscale_state.is_own(URL + "/") and headscale_state.is_own(URL)
    assert not headscale_state.is_own("") and not headscale_state.is_own("https://other.example.com")
    assert headscale_state.own_domain() == "den.internal"
    headscale_state.update(enabled=False)
    assert headscale_state.own_url() == "" and not headscale_state.is_own(URL) and headscale_state.own_domain() == ""


def test_a_name_that_is_no_dns_label_gives_no_domain(env, monkeypatch):
    monkeypatch.setattr(nas_name, "config", lambda: {"name": "My NAS"})
    assert headscale_state.own_domain() == ""

    def broken():
        raise OSError("no")

    monkeypatch.setattr(nas_name, "config", broken)
    assert headscale_state.own_domain() == ""


# ---------------------------------------------------------------------------- the container shape
def test_the_container_again_reaches_the_server_on_loopback(env):
    info = _container(env["dir"], hosts=["other:192.0.2.5", "old.example.com:127.0.0.1"])
    assert not headscale_join.has_loopback(info, NAME)
    body = headscale_join.loopback_body(info, NAME, URL)
    hc = body["HostConfig"]
    assert hc["ExtraHosts"] == ["other:192.0.2.5", f"{NAME}:127.0.0.1"]
    assert hc["Binds"] == info["HostConfig"]["Binds"] and hc["Devices"] == info["HostConfig"]["Devices"]
    assert hc["NetworkMode"] == "host" and hc["CapAdd"] == ["NET_ADMIN", "NET_RAW"]
    assert "TS_AUTH_ONCE=true" in body["Env"] and f"TS_EXTRA_ARGS=--reset --login-server={URL}" in body["Env"]
    assert not any(e.startswith("TS_AUTHKEY=") for e in body["Env"])  # the old key is not carried along
    assert body["Labels"]["app.name"] == headscale_join.KIBOTO_MADE and body["Image"] == "tailscale/tailscale:stable"
    assert "NetworkMode=host" in docker_proxy.elevated_reasons("/containers/create", body)
    made = {**info, "Config": {**info["Config"], "Env": body["Env"]}, "HostConfig": hc}
    assert headscale_join.has_loopback(made, NAME)


def test_a_new_tailscale_container_gets_the_loopback_name(env, monkeypatch, tmp_path):
    calls = []

    def docker_request(method, path, body=None, headers=None, timeout=15.0):
        calls.append((method, path, body))
        if path == "/containers/tailscale/json":
            return 404, {}
        if path.startswith("/images/"):
            return 200, {}
        if path.startswith("/containers/create"):
            return 201, {"Id": "abcdef123456"}
        return 204, {}

    from backend import docker_client

    sock = tmp_path / "docker.sock"
    sock.write_text("")
    monkeypatch.setattr(docker_client, "docker_request", docker_request)
    monkeypatch.setattr(tailscale_setup.common, "docker_sock", lambda: str(sock))
    monkeypatch.setattr(tailscale_setup.time, "sleep", lambda s: None)
    monkeypatch.setattr(tailscale_setup, "execute_tailscale_up", lambda **kw: {"status": "needs_login"})
    allowed = []
    monkeypatch.setattr(elevation_password, "allow", lambda bodies, reauth: allowed.extend(bodies))
    monkeypatch.setattr(tailscale, "SETTINGS_FILE", str(tmp_path / "remote_access.json"))
    headscale_join._deploy(URL, NAME, None)
    body = next(b for m, p, b in calls if p.startswith("/containers/create"))
    assert allowed == [body]  # the password allows the very body Docker gets
    assert body["HostConfig"]["ExtraHosts"] == [f"{NAME}:127.0.0.1"] and body["Env"].count("TS_AUTH_ONCE=true") == 1
    assert f"--login-server={URL}" in next(e for e in body["Env"] if e.startswith("TS_EXTRA_ARGS="))
    assert tailscale.login_server() == URL
    calls.clear()
    tailscale_setup.deploy_tailscale_container(hostname="kiboto", state_dir=str(tmp_path / "st"))
    plain = next(b for m, p, b in calls if p.startswith("/containers/create"))
    assert "ExtraHosts" not in plain["HostConfig"] and "TS_AUTH_ONCE=true" not in plain["Env"]  # as before


def test_the_state_folder_as_kiboto_sees_it(env, monkeypatch):
    info = _container("/mnt/user/appdata/tailscale")
    assert headscale_join._state_dir(info) == "/mnt/user/appdata/tailscale"  # natively: the same path
    monkeypatch.setattr(headscale_join.runtime, "in_container", lambda: True)
    monkeypatch.setattr(headscale_join.runtime, "own_container_refs", lambda: ("kiboto",))
    me = {
        "Mounts": [
            {"Source": "/mnt/user", "Destination": "/mnt/user"},
            {"Source": "/mnt/user/appdata", "Destination": "/appdata"},
        ]
    }

    def docker(method, path, body=None, headers=None):
        return (200, me) if path == "/containers/kiboto/json" else (404, {})

    monkeypatch.setattr(headscale_join, "_docker", docker)
    assert headscale_join._state_dir(info) == "/appdata/tailscale"  # the longest mount that holds it
    me["Mounts"] = []
    assert headscale_join._state_dir(info) == ""
    assert headscale_join._state_dir({"Mounts": []}) == ""


# -------------------------------------------------------------------------------------- profiles
def test_profiles_from_json_and_from_an_older_table(env, monkeypatch):
    out = json.dumps(
        [
            {"id": "a1b2", "tailnet": "example.ts.net", "account": "sam@", "selected": True},
            {"id": "bad id!", "tailnet": "x", "account": "y", "selected": False},
            "junk",
        ]
    )
    monkeypatch.setattr(tailscale, "run_cli", lambda args, timeout=0: (0, out))
    assert headscale_join.profiles() == [
        {"id": "a1b2", "tailnet": "example.ts.net", "account": "sam@", "current": True}
    ]
    table = "ID    Tailnet          Account\na1b2  example.ts.net   sam@example.com*\nc0de  den.internal     tagged-devices\n"
    monkeypatch.setattr(
        tailscale, "run_cli", lambda args, timeout=0: (1, "unknown flag") if "--json" in args else (0, table)
    )
    rows = headscale_join.profiles()
    assert [r["id"] for r in rows] == ["a1b2", "c0de"] and rows[0]["current"] and not rows[1]["current"]
    assert rows[0]["account"] == "sam@example.com"
    monkeypatch.setattr(tailscale, "run_cli", lambda args, timeout=0: (0, "not json"))
    assert headscale_join.profiles() == []


# ------------------------------------------------------------------------------------------- join
def test_joining_keeps_tailscale_and_never_shows_the_key(env):
    st = headscale_join.join(actor="sam", ip="192.0.2.10", sleep=lambda s: None)
    docker, ts = env["docker"], env["ts"]
    made = [c for c in docker.calls if c[1].startswith("/containers/create")]
    assert len(made) == 1 and made[0][3] == {"X-Kiboto-Elevated": "1"}  # made again with the loopback name
    assert made[0][2]["HostConfig"]["ExtraHosts"] == [f"{NAME}:127.0.0.1"]
    login = next(a for a in ts.argv if a[0] == "login")  # a new profile: the Tailscale one is kept
    assert f"--login-server={URL}" in login and "--hostname=kiboto" in login and "--accept-dns=false" in login
    assert any(a.startswith("--auth-key=file:/var/lib/tailscale/.kiboto-join-") for a in login)
    assert ts.read_key == SECRET  # Tailscale read it from the file
    assert env["api"].made == [("", ["tag:nas"], 5)] and env["api"].expired == ["42"]
    assert tailscale.login_server() == URL
    kept = tailscale.settings()["own_server"]
    assert kept == {"back_profile": "a1b2", "back_login_server": "", "own_profile": "c0de"}
    assert st["joined"] is True and st["back"] == {"id": "a1b2", "tailnet": "example.ts.net", "login_server": ""}
    assert st["stops"] == [] and st["loopback"] is True
    assert env["audits"] == [("headscale.nas_joined", "sam", {"server": NAME, "kept_profile": True})]
    _never_seen(env, st)
    # again: nothing to do
    env["api"].made.clear()
    assert headscale_join.join(sleep=lambda s: None)["joined"] and env["api"].made == []


def test_going_back_and_joining_again_only_switch(env):
    headscale_join.join(sleep=lambda s: None)
    env["ts"].argv.clear()
    st = headscale_join.go_back(actor="sam", ip="192.0.2.10")
    assert ["switch", "a1b2"] in env["ts"].argv
    assert tailscale.login_server() == "" and env["reapplied"] == [1]
    assert st["joined"] is False and env["audits"][-1][0] == "headscale.nas_back"
    env["api"].made.clear()
    st = headscale_join.join(sleep=lambda s: None)
    assert ["switch", "c0de"] in env["ts"].argv and env["api"].made == []  # its profile, no new key
    assert st["joined"] is True and tailscale.login_server() == URL


def test_there_is_nothing_to_go_back_to_without_a_kept_profile(env):
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.go_back()
    assert e.value.code == "no_back"
    tailscale.update_settings(own_server={"back_profile": "gone"})
    with pytest.raises(headscale_join.JoinError):
        headscale_join.go_back()


def test_a_failed_sign_in_goes_back_and_says_nothing_secret(env):
    env["ts"].login_ok = False
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "login_failed" and SECRET not in str(e.value)
    assert ["switch", "a1b2"] in env["ts"].argv  # back on the Tailscale profile
    assert tailscale.login_server() == "" and env["api"].expired == ["42"]
    _never_seen(env)


def test_without_any_profile_it_signs_in_with_up(env):
    env["ts"].profiles = []
    headscale_join.join(sleep=lambda s: None)
    up = next(a for a in env["ts"].argv if a[0] == "up")
    assert up[1] == "--reset" and tailscale.settings()["own_server"] == {"own_profile": "c0de"}


def test_nothing_changes_until_the_password_is_given(env, monkeypatch):
    monkeypatch.setattr(elevation_password, "enforced", lambda: True)
    with pytest.raises(elevation_password.PasswordNeeded):
        headscale_join.join(sleep=lambda s: None)
    assert [c for c in env["docker"].calls if c[0] != "GET"] == [] and env["ts"].argv == []
    assert tailscale.login_server() == "" and env["api"].made == []


def test_a_container_someone_else_made_is_left_as_it_is(env):
    env["docker"].info = _container(env["dir"], made=False)
    st = headscale_join.status()
    assert st["kiboto_made"] is False and st["loopback"] is False
    headscale_join.join(sleep=lambda s: None)
    assert [c for c in env["docker"].calls if c[0] != "GET"] == []  # never stopped or made again


def test_a_stopped_container_is_started_first(env):
    env["docker"].info = _container(env["dir"], hosts=[f"{NAME}:127.0.0.1"], env=["TS_AUTH_ONCE=true"], running=False)
    headscale_join.join(sleep=lambda s: None)
    assert ("POST", "/containers/tailscale/start", None, None) in env["docker"].calls
    assert not [c for c in env["docker"].calls if c[1].startswith("/containers/create")]


def test_the_server_must_run_and_a_hosts_own_tailscale_is_left_alone(env, monkeypatch):
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "starting"})
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join()
    assert e.value.code == "server_off"
    monkeypatch.setattr(headscale_server, "status", lambda now=None: {"state": "running"})
    env["docker"].info = {}
    monkeypatch.setattr(tailscale, "installed", lambda: True)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join()
    assert e.value.code == "by_hand"
    st = headscale_join.status()
    assert st["tailscale"] == "host" and st["command"] == f"tailscale login --login-server={URL} --hostname=kiboto"
    assert env["ts"].argv == []


def test_no_tailscale_yet_puts_it_here_first(env, monkeypatch):
    env["docker"].info = {}
    monkeypatch.setattr(tailscale, "installed", lambda: False)
    asked = []

    def deploy(hostname=None, before_create=None, **kw):
        body = {"Env": ["TS_AUTH_ONCE=false"], "HostConfig": {"NetworkMode": "host"}}
        before_create(body)
        hosts = body["HostConfig"]["ExtraHosts"]
        asked.append((hostname, hosts, tailscale.login_server()))
        env["docker"].info = _container(env["dir"], hosts=hosts, env=body["Env"])
        return {"status": "success"}

    monkeypatch.setattr(tailscale_setup, "deploy_tailscale_container", deploy)
    env["ts"].profiles = []
    st = headscale_join.join(sleep=lambda s: None)
    assert asked == [("kiboto", [f"{NAME}:127.0.0.1"], URL)] and st["joined"] is True

    def broken(**kw):
        return {"status": "error", "message": "no docker"}

    tailscale.set_login_server("")
    env["docker"].info = {}
    monkeypatch.setattr(tailscale_setup, "deploy_tailscale_container", broken)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "deploy_failed" and tailscale.login_server() == ""  # put back


def test_no_tailscale_asks_the_password_before_anything(env, monkeypatch):
    env["docker"].info = {}
    monkeypatch.setattr(tailscale, "installed", lambda: False)
    monkeypatch.setattr(elevation_password, "enforced", lambda: True)
    monkeypatch.setattr(elevation_password, "needs", lambda bodies: ["NetworkMode=host"])
    with pytest.raises(elevation_password.PasswordNeeded):
        headscale_join.join()
    assert tailscale.login_server() == ""

    def refused(**kw):
        raise elevation_password.PasswordRefused("wrong")

    monkeypatch.setattr(tailscale_setup, "deploy_tailscale_container", refused)
    with pytest.raises(elevation_password.PasswordRefused):
        headscale_join.join(reauth=object())
    assert tailscale.login_server() == ""


def test_the_key_folder_must_be_reachable_and_a_refused_key_says_so(env, monkeypatch):
    monkeypatch.setattr(headscale_join, "_state_dir", lambda info: "")
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "no_state_dir"
    monkeypatch.setattr(headscale_join, "_state_dir", lambda info: str(env["dir"]))

    def no_key(**kw):
        raise headscale_api.HeadscaleApiError("Headscale refused preauthkeys create.")

    monkeypatch.setattr(env["api"], "create_key", no_key)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "no_key"


def test_turning_the_server_off_goes_back_when_there_is_a_way_back(env):
    assert headscale_join.after_server_off() is False  # never joined
    headscale_join.join(sleep=lambda s: None)
    assert headscale_join.after_server_off("sam") is True and tailscale.login_server() == ""
    assert headscale_join.after_server_off() is False  # already back


# --------------------------------------------------------------------------------- what stops
def test_what_stops_is_read_from_the_live_state(monkeypatch):
    monkeypatch.setattr(tailnet_ports, "public_now", lambda: [{"owner": "share_links"}, {"owner": "public_app"}])
    monkeypatch.setattr(family_portal, "is_on", lambda: True)
    monkeypatch.setattr(family_access, "status", lambda: {"has_key": False})
    monkeypatch.setattr(remote_access, "status", lambda: {"https": True})
    got = {r["id"]: r["in_use"] for r in headscale_join.what_stops()}
    assert got == {
        "share_links": True,
        "family_portal": True,
        "public_apps": True,
        "invites": False,
        "tsnet_https": True,
    }

    def broken():
        raise RuntimeError("tailscale is not here")

    monkeypatch.setattr(tailnet_ports, "public_now", broken)
    monkeypatch.setattr(remote_access, "status", broken)
    got = {r["id"]: r["in_use"] for r in headscale_join.what_stops()}
    assert got["share_links"] is False and got["tsnet_https"] is False and got["family_portal"] is True


def test_status_lists_what_stops_only_when_on_tailscales_own_service(env):
    st = headscale_join.status()
    assert (
        st["joined"] is False
        and st["tailscale"] == "container"
        and [s["id"] for s in st["stops"]] == list(headscale_join.STOPS)
    )
    tailscale.set_login_server("https://headscale.example.com")  # another Headscale: no Funnel there anyway
    assert headscale_join.status()["stops"] == []
    headscale_state.update(enabled=False)
    off = headscale_join.status()
    assert off["url"] == "" and off["tailscale"] == "none"


# ----------------------------------------------------------------------------- other places
def test_remote_access_family_access_and_funnel_know_the_own_server(env, monkeypatch):
    tailscale.set_login_server(URL)
    monkeypatch.setattr(remote_access, "_json", lambda args: (0, {}))
    monkeypatch.setattr(tailscale, "installed", lambda: True)
    assert remote_access.status()["own"] is True
    assert family_access._on_own_server() is True and public_links._on_own_server() is True
    monkeypatch.setattr(public_links, "_status_doc", lambda: {"Self": {"DNSName": "kiboto.den.internal."}})
    f = public_links.funnel_readiness()
    assert f["own_server"] is True and f["ready"] is False
    tailscale.set_login_server("https://headscale.example.com")
    assert remote_access.status()["own"] is False and public_links.funnel_readiness()["own_server"] is False


def test_fleet_accepts_the_own_networks_names_while_the_server_is_on(env):
    assert fleet.on_tailnet("http://kiboto-2.den.internal:8082")
    assert not fleet.on_tailnet("http://kiboto-2.other.internal:8082")
    assert not fleet.on_tailnet("http://den.internal.example.com")
    headscale_state.update(enabled=False)
    assert not fleet.on_tailnet("http://kiboto-2.den.internal:8082")
    assert fleet.on_tailnet("https://box.example.ts.net")


# ---------------------------------------------------------------------------------------- routes
def test_routes_join_and_go_back(client, auth_headers, monkeypatch):
    from backend.services import peer_listener

    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: False)
    monkeypatch.setattr(tailscale, "installed", lambda: True)
    monkeypatch.setattr(headscale_join, "status", lambda: {"joined": False})
    assert client.get("/api/network/headscale/join", headers=auth_headers).json() == {"joined": False}
    seen = []
    monkeypatch.setattr(headscale_join, "join", lambda reauth, actor, ip: seen.append(actor) or {"joined": True})
    r = client.post("/api/network/headscale/join", json={}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"joined": True} and seen

    def asks(reauth, actor, ip):
        raise elevation_password.PasswordNeeded(["NetworkMode=host"])

    monkeypatch.setattr(headscale_join, "join", asks)
    r = client.post("/api/network/headscale/join", json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == elevation_password.ERROR

    def refused(reauth, actor, ip):
        raise elevation_password.PasswordRefused("wrong")

    monkeypatch.setattr(headscale_join, "join", refused)
    assert client.post("/api/network/headscale/join", json={}, headers=auth_headers).status_code == 403
    for code, status in (("server_off", 409), ("login_failed", 400)):

        def fails(reauth, actor, ip, code=code):
            raise headscale_join.JoinError("no", code)

        monkeypatch.setattr(headscale_join, "join", fails)
        r = client.post("/api/network/headscale/join", json={}, headers=auth_headers)
        assert r.status_code == status and r.json()["error"] == code
    monkeypatch.setattr(headscale_join, "go_back", lambda actor, ip: {"joined": False})
    assert client.post("/api/network/headscale/back", json={}, headers=auth_headers).json() == {"joined": False}

    def no_back(actor, ip):
        raise headscale_join.JoinError("none", "no_back")

    monkeypatch.setattr(headscale_join, "go_back", no_back)
    r = client.post("/api/network/headscale/back", json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "no_back"


def test_switching_is_refused_over_a_private_network(client, auth_headers, monkeypatch):
    from backend.services import peer_listener

    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: True)
    monkeypatch.setattr(headscale_join, "join", lambda *a: pytest.fail("must not switch"))
    monkeypatch.setattr(headscale_join, "go_back", lambda *a: pytest.fail("must not switch"))
    for path in ("/api/network/headscale/join", "/api/network/headscale/back"):
        r = client.post(path, json={}, headers=auth_headers)
        assert r.status_code == 409 and r.json()["error"] == "from_tailnet"


@pytest.mark.real_confirmations
def test_putting_tailscale_here_asks_first(client, auth_headers, monkeypatch):
    from backend.services import peer_listener

    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: False)
    monkeypatch.setattr(tailscale, "installed", lambda: False)
    monkeypatch.setattr(headscale_join, "join", lambda reauth, actor, ip: {"joined": True})
    r = client.post("/api/network/headscale/join", json={}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "network.tailscale_install"


def test_turning_the_server_off_takes_the_nas_back(client, auth_headers, monkeypatch):
    went = []
    monkeypatch.setattr(headscale_server, "turn_off", lambda: {"state": "off"})
    monkeypatch.setattr(headscale_join, "after_server_off", lambda: went.append(1) or True)
    assert client.post("/api/network/headscale/off", headers=auth_headers).json() == {"state": "off"}
    assert went == [1]


def test_docker_and_the_security_log_failures_are_said_or_kept_quiet(monkeypatch, tmp_path):
    from backend import docker_client, users_db

    def down(method, path, body=None, headers=None, timeout=15.0):
        raise RuntimeError("socket gone")

    monkeypatch.setattr(docker_client, "docker_request", down)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join._inspect()
    assert e.value.code == "no_docker"
    logged = []
    monkeypatch.setattr(users_db, "log_security_event", lambda *a, **k: logged.append((a, k)))
    headscale_join._audit("headscale.nas_back", "sam", "192.0.2.10", profile="a1b2")
    assert logged[0][0] == ("headscale.nas_back", "success") and logged[0][1]["details"] == {"profile": "a1b2"}

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(users_db, "log_security_event", broken)
    headscale_join._audit("headscale.nas_back", "", "")  # logged quietly, never raised


def test_a_container_that_is_not_made_again_or_wont_start_says_so(env, monkeypatch):
    real = env["docker"]

    def no_create(method, path, body=None, headers=None):
        if path.startswith("/containers/create"):
            return 400, {"message": "conflict"}
        return real(method, path, body, headers)

    monkeypatch.setattr(headscale_join, "_docker", no_create)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "create_failed" and "conflict" in str(e.value)

    def no_start(method, path, body=None, headers=None):
        if path.endswith("/start"):
            return 500, {}
        return real(method, path, body, headers)

    monkeypatch.setattr(headscale_join, "_docker", no_start)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "start_failed"


def test_a_switch_tailscale_refuses_is_said(env, monkeypatch):
    headscale_join.join(sleep=lambda s: None)
    ts = env["ts"]

    def refusing(args, timeout=10.0):
        if args[0] == "switch" and args[1] != "--list":
            return 1, "no such profile"
        return ts(args, timeout)

    monkeypatch.setattr(tailscale, "run_cli", refusing)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.go_back()
    assert e.value.code == "switch_failed"
    assert headscale_join.after_server_off() is False  # logged, the NAS stays where it is
    monkeypatch.setattr(tailscale, "run_cli", ts)
    headscale_join.go_back()
    monkeypatch.setattr(tailscale, "run_cli", refusing)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "switch_failed"


def test_a_folder_kiboto_cant_write_is_said(env, monkeypatch):
    real_open = os.open

    def no_write(path, flags, mode=0o777):
        if ".kiboto-join-" in str(path):
            raise PermissionError("read-only")
        return real_open(path, flags, mode)

    monkeypatch.setattr(headscale_join.os, "open", no_write)
    with pytest.raises(headscale_join.JoinError) as e:
        headscale_join.join(sleep=lambda s: None)
    assert e.value.code == "no_state_dir" and env["api"].expired == ["42"]


def test_on_the_companion_a_mount_of_another_container_is_skipped(env, monkeypatch):
    monkeypatch.setattr(headscale_join.runtime, "in_container", lambda: True)
    monkeypatch.setattr(headscale_join.runtime, "own_container_refs", lambda: ("abc123", "kiboto"))
    me = {"Mounts": [{"Source": "/mnt/user/appdata", "Destination": "/appdata"}]}
    monkeypatch.setattr(
        headscale_join,
        "_docker",
        lambda m, p, body=None, headers=None: (200, me) if p == "/containers/kiboto/json" else (404, {}),
    )
    assert headscale_join._state_dir(_container("/mnt/user/appdata/tailscale")) == "/appdata/tailscale"
