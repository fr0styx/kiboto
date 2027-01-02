"""Moving an app from Pocket ID to Kiboto's own sign-in, one app at a time (sso-5): nothing moves by
itself; the look changes nothing and says who writes the settings, the addresses, who may sign in and
whose confirmed e-mail apps are told; the move goes only as it was shown; Pocket ID's client stays,
so the app can move back; an App Center app Kiboto sets up gets its own settings back; administrators
only; every step in the security log, never a secret."""

from __future__ import annotations

import json
import os
import secrets

import pytest
from fastapi.testclient import TestClient

from backend import config, rate_limit
from backend.services import (
    app_use,
    container_mutator,
    family_signin,
    sso_apps,
    sso_clients,
    sso_keys,
    sso_move,
    sso_store,
)
from backend.services import sso_provider as op
from backend.users_db import create_user, query_security_audit_logs

ISS = "https://nas.local:8082/sso"
ORIGIN = "https://nas.local:8082"
TAILNET = "attic.example-tailnet.ts.net"
POCKET_URL = f"https://{TAILNET}:11411"


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path):
    import backend.api.caldav as caldav
    from backend.services import nas_name, remote_access

    monkeypatch.setattr(op, "available", lambda: {"local": ISS})
    monkeypatch.setattr(caldav, "from_home_or_tailnet", lambda request: True)
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: "192.0.2.10")
    monkeypatch.setattr(nas_name, "answering_names", lambda cfg: ["nas"])
    monkeypatch.setattr(remote_access, "status", lambda: {"addresses": {}})
    monkeypatch.setattr(family_signin, "CONFIG_FILE", str(tmp_path / "family_signin.json"))
    monkeypatch.setattr(
        family_signin,
        "installed_apps",
        lambda remote=None: {
            "immich": f"https://{TAILNET}:12283/",
            "paperless": f"https://{TAILNET}:18000/",
            "jellyfin": f"http://{TAILNET}:8096/",
        },
    )
    names = {"immich": "immich", "paperless": "paperless-ngx", "jellyfin": "jellyfin"}
    monkeypatch.setattr(family_signin, "app_name", lambda key: names.get(key, ""))
    monkeypatch.setattr(sso_apps, "_pause", lambda secs: None)
    rate_limit.reset()
    sso_keys.forget()
    op.save(enabled=True, skip_adults=False, issuer="")
    _forget_moves()
    yield
    _forget_moves()
    for c in sso_clients.all_clients():
        sso_clients.remove(c["client_id"])
    rate_limit.reset()


def _forget_moves():
    path = os.path.join(config.DATA_DIR, "sso", "moves.json")
    if os.path.exists(path):
        os.remove(path)


def _pocket(**clients):
    """Pocket ID with these apps connected (key: its client id there)."""
    data = {"enabled": True, "app_url": POCKET_URL, "users": {}, "clients": clients, "modes": {}, "modes_marked": True}
    for key in clients:
        data["modes"][key] = family_signin.FAMILY if key == "immich" else family_signin.SHARED
    family_signin._save(data)


class FakeContainers:
    """inspect and recreate for the apps' containers; recreate keeps what it was given."""

    def __init__(self):
        self.info: dict[str, dict] = {}
        self.fail = False

    def add(self, name, image, env, binds, port, inner):
        self.info[name] = {
            "Config": {"Image": image, "Env": list(env)},
            "HostConfig": {"Binds": list(binds), "PortBindings": {f"{inner}/tcp": [{"HostPort": str(port)}]}},
        }

    def inspect(self, name):
        return json.loads(json.dumps(self.info[name])) if name in self.info else {}

    def request(self, method, path, body=None, timeout=15.0, headers=None):
        if method == "GET" and path.startswith("/containers/") and path.endswith("/json"):
            name = path[len("/containers/") : -len("/json")]
            info = self.inspect(name)
            return (200, info) if info else (404, {})
        return 404, {}

    def recreate(self, cid, env=None, binds=None, extra_hosts=None, **kw):
        if self.fail:
            raise RuntimeError("did not start")
        self.info[cid]["Config"]["Env"] = list(env)
        self.info[cid]["HostConfig"]["Binds"] = list(binds)
        self.info[cid]["HostConfig"]["ExtraHosts"] = list(extra_hosts) if extra_hosts else None
        return {"status": "success"}


POCKET_ENV = 'PAPERLESS_SOCIALACCOUNT_PROVIDERS={"openid_connect":{"APPS":[{"provider_id":"pocket"}]}}'


@pytest.fixture
def apps(monkeypatch, tmp_path):
    fake = FakeContainers()
    paperless = tmp_path / "apps" / "paperless-ngx"
    (paperless / "data").mkdir(parents=True)
    fake.add(
        "paperless-ngx",
        "ghcr.io/paperless-ngx/paperless-ngx:latest",
        [POCKET_ENV, "PATH=/usr/bin"],
        [f"{paperless}/data:/usr/src/paperless/data"],
        8010,
        8000,
    )
    immich = tmp_path / "apps" / "immich"
    (immich / "library").mkdir(parents=True)
    fake.add("immich", "ghcr.io/immich-app/immich-server:release", [], [f"{immich}/library:/data"], 2283, 2283)
    monkeypatch.setattr("backend.docker_client.request", fake.request)
    monkeypatch.setattr(container_mutator, "recreate_container", fake.recreate)
    return fake


def _people(monkeypatch, shared_with=()):
    """Two adults: one whose address an administrator entered, one who typed theirs in themselves."""
    told = create_user(f"mv{secrets.token_hex(3)}", "Sam Told", "GoodPass123!", email="sam@example.org", role_id="share_user")  # fmt: skip
    sso_store.note_email(str(told["id"]), "sam@example.org", "admin")
    untold = create_user(f"mv{secrets.token_hex(3)}", "Den Untold", "GoodPass123!", email="den@example.org", role_id="share_user")  # fmt: skip
    ok = {str(told["id"])} | set(shared_with)
    monkeypatch.setattr(app_use, "may", lambda who, name, need: who["id"] in ok)
    return told, untold


def _row(plan, user):
    return next(p for p in plan["people"] if p["id"] == str(user["id"]))


# --- the look ------------------------------------------------------------------------------------


def test_nothing_moves_by_itself():
    _pocket(immich="pid-immich")
    assert sso_move.status() == {} and sso_move.moves() == {}
    assert not os.path.exists(os.path.join(config.DATA_DIR, "sso", "moves.json"))


def test_the_look_at_an_app_set_up_by_hand_changes_nothing(apps, monkeypatch):
    _pocket(immich="pid-immich")
    told, untold = _people(monkeypatch)
    before = len(sso_clients.all_clients())
    p = sso_move.plan("immich", "nas.local")
    assert p["way"] == sso_move.STEPS and p["why_steps"] == "app_admin"  # Immich with an admin Kiboto did not make
    assert p["issuer"] == ISS and p["issuer_kind"] == "local" and p["discovery"] == ISS + "/.well-known/openid-configuration"  # fmt: skip
    assert p["redirect_uris"] == [
        f"https://{TAILNET}:12283/auth/login",
        f"https://{TAILNET}:12283/user-settings",
        "app.immich:///oauth-callback",
    ]
    assert p["pocket_client_id"] == "pid-immich" and p["lets_in_before"] == "family" and p["container"] == "immich"
    assert _row(p, told) == {"id": str(told["id"]), "name": "Sam Told", "may_open": True, "email_told": True}
    assert _row(p, untold)["may_open"] is False and _row(p, untold)["email_told"] is False  # typed in, not confirmed
    assert len(p["seen"]) == 16 and sso_move.plan("immich", "nas.local")["seen"] == p["seen"]
    assert len(sso_clients.all_clients()) == before and sso_move.moves() == {}


@pytest.mark.parametrize(
    "setup, key, code, status",
    [
        (lambda: _pocket(immich="pid"), "gitea", "unknown", 404),
        (lambda: _pocket(immich="pid"), "paperless", "not_connected", 409),
        (lambda: (_pocket(immich="pid"), op.save(enabled=False)), "immich", "sso_off", 409),
        (lambda: _pocket(nextcloud="pid"), "nextcloud", "not_here", 409),
        (lambda: _pocket(jellyfin="pid"), "jellyfin", "no_https", 409),  # only http in the tailnet yet
    ],
)
def test_the_look_says_why_not(apps, setup, key, code, status):
    setup()
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.plan(key)
    assert (e.value.code, e.value.status) == (code, status)


def test_no_look_without_an_issuer(apps, monkeypatch):
    _pocket(immich="pid")
    monkeypatch.setattr(op, "available", lambda: {})
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.plan("immich")
    assert e.value.code == "no_issuer"


def test_an_app_already_on_kibotos_sign_in_is_not_moved(apps, monkeypatch):
    _pocket(paperless="pid")
    monkeypatch.setattr(sso_apps, "record", lambda name: {"on": True})
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.plan("paperless")
    assert e.value.code == "moved"


# --- moving by hand, and back --------------------------------------------------------------------


def test_moving_an_app_set_up_by_hand_and_back(apps, monkeypatch):
    _pocket(immich="pid-immich")
    _people(monkeypatch)
    p = sso_move.plan("immich", "nas.local")
    got = sso_move.move("immich", "nas.local", p["seen"], by="admin")
    secret = got["client_secret"]
    client = sso_clients.get(got["client_id"])
    assert client is not None and client["source"] == "pocket_id" and client["preset"] == "immich"
    assert client["app"] == "immich" and client["issuer"] == ISS and client["public"] is False
    assert client["redirect_uris"] == p["redirect_uris"] == got["redirect_uris"]
    assert client["placeholder_email"] is True and client["role_claim"] == "immich_role"  # Immich's own rules
    assert "pkce" not in client  # set up by hand: Kiboto does not insist on what the app may not send
    assert sso_clients.secret_ok(client, secret) and "Immich" in got["where"] and got["issuer"] == ISS
    assert family_signin.config()["clients"] == {"immich": "pid-immich"}  # Pocket ID's client stays
    assert sso_move.status()["immich"]["way"] == "steps"
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.plan("immich")
    assert e.value.code == "moved"
    user = create_user(f"mv{secrets.token_hex(3)}", "Sam", "GoodPass123!", role_id="share_user")
    token = sso_store.put_refresh(got["client_id"], str(user["id"]), "openid", 1.0, "pwd")[0]
    back = sso_move.move_back("immich", by="admin")
    assert back == {
        "app": "immich",
        "name": "Immich",
        "way": "steps",
        "issuer": POCKET_URL,
        "client_id": "pid-immich",
        "where": family_signin.APPS["immich"]["where"],
    }
    assert sso_clients.get(got["client_id"]) is None and sso_store.take_refresh(token, 2.0)[0] != "ok"
    assert sso_move.moves() == {} and family_signin.config()["clients"] == {"immich": "pid-immich"}
    logs = query_security_audit_logs(limit=40)
    events = [r["event_type"] for r in logs]
    assert "sso.app.moved" in events and "sso.app.moved_back" in events
    assert secret not in json.dumps(logs)


def test_the_move_goes_only_as_it_was_shown(apps, monkeypatch):
    _pocket(immich="pid")
    p = sso_move.plan("immich")
    before = len(sso_clients.all_clients())
    for seen in ("", "0" * 16):
        with pytest.raises(sso_move.MoveError) as e:
            sso_move.move("immich", "", seen)
        assert e.value.code == "changed"
    monkeypatch.setattr(op, "available", lambda: {"local": ISS, "tailnet": f"https://{TAILNET}/sso"})
    with pytest.raises(sso_move.MoveError):
        sso_move.move("immich", "", p["seen"])  # the issuer would be another one now
    assert len(sso_clients.all_clients()) == before and sso_move.moves() == {}


def test_moving_back_needs_pocket_ids_client(apps):
    _pocket(immich="pid")
    got = sso_move.move("immich", "", sso_move.plan("immich")["seen"])
    _pocket()  # the administrator removed it at Pocket ID (Disconnect)
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.move_back("immich")
    assert e.value.code == "pocket_gone" and sso_clients.get(got["client_id"]) is not None
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.move_back("jellyfin")
    assert (e.value.code, e.value.status) == ("not_moved", 404)


def test_a_client_removed_elsewhere_is_no_move_any_more(apps):
    _pocket(immich="pid")
    got = sso_move.move("immich", "", sso_move.plan("immich")["seen"])
    sso_clients.remove(got["client_id"])  # Disconnect on Kiboto's own list of apps
    assert sso_move.moves() == {} and sso_move.plan("immich")["way"] == "steps"


def test_a_client_that_cannot_be_kept_is_said(apps, monkeypatch):
    _pocket(immich="pid")
    p = sso_move.plan("immich")

    def full(*a, **k):
        raise sso_clients.ClientError("Too many apps are connected already.")

    monkeypatch.setattr(sso_clients, "add_moved", full)
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.move("immich", "", p["seen"])
    assert e.value.code == "bad_client" and sso_move.moves() == {}


def test_add_moved_refuses_an_app_without_an_address():
    with pytest.raises(sso_clients.ClientError):
        sso_clients.add_moved("Jellyfin", "jellyfin", "jellyfin", ["javascript:alert(1)"], ISS)
    with pytest.raises(sso_clients.ClientError):
        sso_clients.add_moved("Jellyfin", "../x", "jellyfin", ["https://jf.local/cb"], ISS)


# --- an App Center app Kiboto sets up --------------------------------------------------------------


def test_moving_an_app_kiboto_sets_up_and_back_puts_its_settings_back(apps, monkeypatch, tmp_path):
    from backend.services import local_tls

    monkeypatch.setattr(
        local_tls, "ca_pem", lambda base="": b"-----BEGIN CERTIFICATE-----\nK\n-----END CERTIFICATE-----\n"
    )
    _pocket(paperless="pid-paperless")
    env_before = list(apps.info["paperless-ngx"]["Config"]["Env"])
    p = sso_move.plan("paperless", "nas.local")
    assert p["way"] == sso_move.APP and p["why_steps"] == "" and p["lets_in_before"] == "shared"
    assert p["redirect_uris"][0] == "http://nas.local:8010/accounts/oidc/kiboto/login/callback/"
    got = sso_move.move("paperless", "nas.local", p["seen"], by="admin")
    assert "client_secret" not in got and got["unfinished"] == [] and got["way"] == "app"
    env = dict(e.split("=", 1) for e in apps.info["paperless-ngx"]["Config"]["Env"])
    assert '"provider_id":"kiboto"' in env["PAPERLESS_SOCIALACCOUNT_PROVIDERS"]
    assert sso_clients.get(got["client_id"])["source"] == "catalog"
    assert sso_move.status()["paperless"]["client_id"] == got["client_id"]
    back = sso_move.move_back("paperless", by="admin")
    assert back["way"] == "app" and back["client_id"] == "pid-paperless"
    assert apps.info["paperless-ngx"]["Config"]["Env"] == env_before  # Pocket ID's settings, as they were
    assert sso_clients.get(got["client_id"]) is None and sso_move.moves() == {}


def test_an_app_that_does_not_restart_stays_with_pocket_id(apps, monkeypatch):
    from backend.services import local_tls

    monkeypatch.setattr(
        local_tls, "ca_pem", lambda base="": b"-----BEGIN CERTIFICATE-----\nK\n-----END CERTIFICATE-----\n"
    )
    _pocket(paperless="pid")
    p = sso_move.plan("paperless", "nas.local")
    apps.fail = True
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.move("paperless", "nas.local", p["seen"])
    assert e.value.code == "restart_failed" and sso_move.moves() == {}
    assert POCKET_ENV in apps.info["paperless-ngx"]["Config"]["Env"]


def test_moving_back_says_when_the_app_cannot_restart(apps, monkeypatch):
    _pocket(paperless="pid")
    monkeypatch.setattr(sso_move, "moves", lambda: {"paperless": {"way": "app", "client_id": "x", "container": "paperless-ngx"}})  # fmt: skip

    def stuck(name, by=""):
        raise sso_apps.AppSsoError("restart_failed", "The app could not be restarted with the change.", 409)

    monkeypatch.setattr(sso_apps, "turn_off", stuck)
    with pytest.raises(sso_move.MoveError) as e:
        sso_move.move_back("paperless")
    assert e.value.code == "restart_failed"


def test_preview_says_why_kiboto_cannot_write_the_settings(apps, monkeypatch, tmp_path):
    assert sso_apps.preview("gone")["why"] == "not_found"
    apps.add("jellyfin", "jellyfin/jellyfin:latest", [], [], 8096, 8096)
    assert sso_apps.preview("jellyfin") == {"writes": False, "why": "unsupported", "redirect_uris": [], "app_id": ""}
    immich_dir = str(tmp_path / "apps" / "immich")
    assert sso_apps.preview("immich")["why"] == "app_admin"
    sso_apps._write_secret(immich_dir, "admin_password", "made-by-kiboto")  # gitleaks:allow (test value)
    got = sso_apps.preview("immich", "nas.local")
    assert got["writes"] is True and "http://nas.local:2283/auth/login" in got["redirect_uris"]

    def no_folder(entry, info, name):
        raise sso_apps.AppSsoError("bad_name", "That is not an app's name.")

    monkeypatch.setattr(sso_apps, "_app_dir", no_folder)
    assert sso_apps.preview("immich")["why"] == "bad_name"


# --- the routes ----------------------------------------------------------------------------------


def _tc():
    from backend.main import app

    return TestClient(app, base_url=ORIGIN)


def _admin(tc):
    r = tc.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_routes_for_administrators_only(apps, monkeypatch):
    _pocket(immich="pid")
    monkeypatch.setattr(family_signin, "status", lambda: {"enabled": True, "apps": []})
    tc = _tc()
    admin = _admin(tc)
    assert tc.get("/api/family-signin", headers=admin).json()["moved"] == {}
    p = tc.get("/api/family-signin/apps/immich/move?host=nas.local", headers=admin).json()
    assert p["way"] == "steps" and p["seen"]
    r = tc.post("/api/family-signin/apps/immich/move", json={"host": "nas.local", "seen": "nope"}, headers=admin)
    assert r.status_code == 409 and r.json()["error"] == "changed"
    r = tc.post("/api/family-signin/apps/immich/move", json={"host": "nas.local", "seen": p["seen"]}, headers=admin)
    assert r.status_code == 200 and r.json()["client_secret"]
    assert tc.get("/api/family-signin", headers=admin).json()["moved"]["immich"]["way"] == "steps"
    assert tc.get("/api/family-signin/apps/immich/move", headers=admin).json()["error"] == "moved"
    r = tc.post("/api/family-signin/apps/immich/move-back", headers=admin)
    assert r.status_code == 200 and r.json()["client_id"] == "pid"
    r = tc.post("/api/family-signin/apps/immich/move-back", headers=admin)
    assert r.status_code == 404 and r.json()["error"] == "not_moved"
    name = f"mv{secrets.token_hex(3)}"
    create_user(name, "Sam", "GoodPass123!", role_id="share_user")
    login = tc.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"}).json()
    person = {"Authorization": f"Bearer {login['token']}"}
    assert tc.get("/api/family-signin/apps/immich/move", headers=person).status_code == 403
    assert tc.post("/api/family-signin/apps/immich/move", json={}, headers=person).status_code == 403
    assert tc.post("/api/family-signin/apps/immich/move-back", headers=person).status_code == 403
