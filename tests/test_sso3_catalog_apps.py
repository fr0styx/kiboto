"""Sign in with Kiboto for App Center apps, sso-3: the catalog's `sso` blocks, the install's box, an
installed app's switch with an exact way back, the way an app's server reaches the issuer, and the
app's addresses worked out again when a sign-in comes back to one not on its list. Secrets never
reach a command line, a log or an answer."""

from __future__ import annotations

import json
import logging
import os
import secrets
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import (
    app_after_start,
    app_catalog,
    app_sso,
    app_use,
    catalog_sso,
    container_mutator,
    sso_apps,
    sso_clients,
    sso_keys,
    sso_store,
)
from backend.services import sso_provider as op
from backend.services.catalog_templates import CURATED_APP_CATALOG
from backend.services.compose_synthesizer import mask_inline_secrets
from backend.users_db import query_security_audit_logs

ISS = "https://nas.local:8082/sso"
ORIGIN = "https://nas.local:8082"
FAKE_CA = b"-----BEGIN CERTIFICATE-----\nKIBOTO\n-----END CERTIFICATE-----\n"


@pytest.fixture(autouse=True)
def _provider(monkeypatch, tmp_path):
    import backend.api.caldav as caldav
    from backend.services import local_tls, nas_name, remote_access

    monkeypatch.setattr(op, "available", lambda: {"local": ISS})
    monkeypatch.setattr(caldav, "from_home_or_tailnet", lambda request: True)
    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: "192.0.2.10")
    monkeypatch.setattr(nas_name, "answering_names", lambda cfg: ["nas"])
    monkeypatch.setattr(remote_access, "status", lambda: {"addresses": {}})
    monkeypatch.setattr(local_tls, "ca_pem", lambda base="": FAKE_CA)
    monkeypatch.setattr(sso_apps, "_pause", lambda secs: None)
    monkeypatch.setattr(sso_apps, "_LAST_REFRESH", {})
    rate_limit.reset()
    sso_keys.forget()
    op.save(enabled=True, skip_adults=False, issuer="")
    yield
    rate_limit.reset()


def _drain(gen):
    events = []
    while True:
        try:
            events.append(next(gen))
        except StopIteration as stop:
            return events, stop.value


class FakeDocker:
    """Exec create/start/inspect for after_start steps: every command exits 0 with `out`."""

    def __init__(self, out='{"installed":true}'):
        self.ran: list[dict] = []
        self.out = out

    def request(self, method, path, body=None, timeout=15):
        if path.endswith("/exec"):
            self.ran.append(body)
            return 201, {"Id": str(len(self.ran))}
        if path.startswith("/exec/") and path.endswith("/json"):
            return 200, {"ExitCode": 0}
        if path.startswith("/containers/") and path.endswith("/json"):
            return 200, {"Name": "/kiboto"}
        return 404, {}

    def raw_request(self, method, path, body, timeout=0):
        out = self.out.encode()
        return 200, b"\x01\x00\x00\x00" + len(out).to_bytes(4, "big") + out


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr("backend.services.docker_client.request", fake.request)
    monkeypatch.setattr("backend.services.docker_client.raw_request", fake.raw_request)
    return fake


def _entry(app_id):
    return next(e for e in CURATED_APP_CATALOG if e["id"] == app_id)


# --- the catalog's blocks -----------------------------------------------------------------------


def test_every_block_is_well_formed_and_attached():
    apps = app_sso.catalog_apps()
    assert {"grafana", "open-webui", "mealie", "paperless-ngx", "nextcloud", "gitea", "forgejo"} <= set(apps)
    for app_id in apps:
        block = app_sso.catalog_block(app_id)
        assert app_sso.problems(block) == [], app_id
        assert block is catalog_sso.SSO_BLOCKS[app_id]
        assert block["keeps_local_login"] is True
    assert app_sso.catalog_block("jellyfin") is None and app_sso.catalog_block("nope") is None
    assert app_sso.catalog_block("Grafana ") is not None  # names are matched as the catalog writes them


def test_no_secret_in_any_command_line():
    for app_id in app_sso.catalog_apps():
        block = app_sso.catalog_block(app_id)
        for name in ("install_steps", "after_start", "undo"):
            for step in block.get(name) or []:
                text = json.dumps(step["cmd"])
                assert "{{sso:client_secret}}" not in text and "{{secret:" not in text, (app_id, step["label"])


def test_linking_by_email_or_name_is_off_where_the_app_has_a_setting():
    """R8: an adult who sets their own address to an app administrator's does not become them."""
    assert app_sso.catalog_block("gitea")["env"]["GITEA__oauth2_client__ACCOUNT_LINKING"] == "disabled"
    assert app_sso.catalog_block("forgejo")["env"]["FORGEJO__oauth2_client__ACCOUNT_LINKING"] == "disabled"
    assert app_sso.catalog_block("open-webui")["env"]["OAUTH_MERGE_ACCOUNTS_BY_EMAIL"] == "false"
    assert app_sso.catalog_block("mealie")["env"]["OIDC_USER_CLAIM"] == "sub"
    steps = json.dumps(app_sso.catalog_block("nextcloud")["after_start"])
    assert "--mapping-uid=sub" in steps and "soft_auto_provision" in steps and "--unique-uid=1" in steps
    assert "OAUTH_MERGE" not in json.dumps(app_sso.catalog_block("grafana"))  # Grafana looks people up by sub
    # only Kiboto's administrators become the app's (decision 6)
    assert "kiboto-admins" in app_sso.catalog_block("grafana")["env"]["GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH"]
    assert app_sso.catalog_block("open-webui")["env"]["OAUTH_ADMIN_ROLES"] == "kiboto-admins"
    assert app_sso.catalog_block("mealie")["env"]["OIDC_ADMIN_GROUP"] == "kiboto-admins"
    assert "--admin-group kiboto-admins" in json.dumps(app_sso.catalog_block("gitea")["after_start"])


def test_problems_are_found():
    bad = {
        "configure": "api",
        "api": "nope",
        "redirects": ["https://evil.example/cb", "x{base}/cb", "plainword"],
        "env": {"A": "{{sso:password}}"},
        "after_start": [{"label": "x", "cmd": ["sh", "-c", "{{sso:client_secret}}"], "when": "later", "odd": 1}, {}],
        "roles": {"admin": "admin"},
        "role_claim": "x",
        "keeps_local_login": False,
        "verified": "soon",
        "extra": 1,
    }
    found = " | ".join(app_sso.problems(bad))
    for part in ("unknown key extra", "api must name", "a fixed web address", "only at the start", "neither",
                 "unknown {{sso:password}}", "secret in its command line", "unknown when", "unknown keys",
                 "needs cmd and label", "roles must name", "keeps_local_login", "verified must be"):  # fmt: skip
        assert part in found, part
    assert app_sso.problems("x") == ["not a block"]
    assert "role_claim needs roles" in app_sso.problems({**catalog_sso.SSO_BLOCKS["grafana"], "role_claim": "r"})
    assert "configure must be" in " ".join(app_sso.problems({**catalog_sso.SSO_BLOCKS["grafana"], "configure": "x"}))
    assert "env must map" in " ".join(app_sso.problems({**catalog_sso.SSO_BLOCKS["grafana"], "env": {"A": 1}}))
    assert "not a list" in " ".join(app_sso.problems({**catalog_sso.SSO_BLOCKS["grafana"], "undo": "x"}))


def test_placeholders_addresses_and_the_way_back():
    ctx = app_sso.sso_context(ISS, "kiboto-x-abc123", "s3", "http://192.0.2.10:3005/", ca=True)
    assert ctx["base"] == "http://192.0.2.10:3005" and ctx["scheme"] == "http"
    assert ctx["discovery"] == ISS + "/.well-known/openid-configuration" and ctx["ca"] == "/kiboto-sso/ca.pem"
    assert app_sso.fill_sso("{{sso:token}} {{sso:nope}} {{host}}", ctx) == f"{ISS}/token  {{{{host}}}}"
    assert app_sso.sso_context(ISS, "c", "", "https://a", ca=False)["ca_bundle"] == ""
    assert app_sso.sso_context(ISS, "c", "", "https://a", ca=False)["scheme"] == "https"
    got = app_sso.expand(["{base}/cb", "app.x:///cb", "{base}/cb"], ["http://a:1", "http://b:1/"])
    assert got == ["http://a:1/cb", "http://b:1/cb", "app.x:///cb"]
    avail = {"tailnet": "https://nas.tail1.ts.net/sso", "home": "https://home.example.org:8443/sso", "local": ISS}
    assert [app_sso.issuer_kind(v, avail) for v in avail.values()] == ["tailnet", "home", "local"]
    assert app_sso.issuer_kind("https://x.tail2.ts.net/sso", {}) == "tailnet"
    assert app_sso.issuer_kind("https://nas2.local:8082/sso", {}) == "local"
    assert app_sso.issuer_kind("https://other.example:8443/sso", {}) == "home"
    assert app_sso.back_channel(ISS, "local") == ["nas.local:host-gateway"]
    assert app_sso.back_channel("https://home.example.org:8443/sso", "home") == ["home.example.org:host-gateway"]
    assert app_sso.back_channel("https://nas.tail1.ts.net/sso", "tailnet") == []


def test_secrets_inside_json_are_hidden_in_views():
    env = catalog_sso.SSO_BLOCKS["paperless-ngx"]["env"]["PAPERLESS_SOCIALACCOUNT_PROVIDERS"]
    shown = mask_inline_secrets(env.replace("{{sso:client_secret}}", "TOPSECRETvalue123"))
    assert "TOPSECRETvalue123" not in shown and '"secret":"••••••••"' in shown and '"client_id"' in shown
    assert json.loads(env.replace("{{sso:client_secret}}", "s").replace("{{sso:client_id}}", "c").replace("{{sso:issuer}}", ISS))  # fmt: skip


# --- clients for catalog apps -------------------------------------------------------------------


def test_catalog_clients_take_custom_schemes_only_from_the_catalog():
    uris = sso_clients.catalog_uris(
        ["app.immich:///oauth-callback", "audiobookshelf://oauth", "http://93.184.216.34:80/cb",
         "javascript://x", "http://192.0.2.10:2283/auth/login", "https://a.example/cb", "https://a.example/cb#x"]
    )  # fmt: skip
    assert uris == ["app.immich:///oauth-callback", "audiobookshelf://oauth", "http://192.0.2.10:2283/auth/login", "https://a.example/cb"]  # fmt: skip
    with pytest.raises(sso_clients.ClientError):  # a manual app still gets no custom scheme
        sso_clients.check_uri("app.immich:///oauth-callback")
    with pytest.raises(sso_clients.ClientError):
        sso_clients.add_catalog("X", "x", "x", ["http://93.184.216.34/cb"], ISS)
    client, secret = sso_clients.add_catalog(
        "Grafana", "grafana", "grafana", ["http://192.0.2.10:3005/login/generic_oauth"], ISS,
        extra={"pkce": True, "roles": {"admin": "a", "adult": "b", "kid": "b", "guest": None}, "role_claim": "r"},
    )  # fmt: skip
    assert client["source"] == "catalog" and client["pkce"] is True and client["role_claim"] == "r"
    assert sso_clients.secret_ok(client, secret) and "secret_sha256" not in sso_clients.shown(client)
    assert sso_clients.shown(client)["catalog_id"] == "grafana"
    assert sso_clients.set_redirects(client["client_id"], ["http://192.0.2.11:3005/login/generic_oauth"], []) is True
    assert sso_clients.set_redirects(client["client_id"], ["http://192.0.2.11:3005/login/generic_oauth"], []) is False
    assert sso_clients.get(client["client_id"])["redirect_uris"] == ["http://192.0.2.11:3005/login/generic_oauth"]
    manual, _ = sso_clients.add("Hand", "hand", ["https://h.example/cb"], ISS)
    assert sso_clients.set_redirects(manual["client_id"], ["https://h.example/other"], []) is False
    assert sso_clients.set_redirects("kiboto-gone-abcdef", ["https://h.example/other"], []) is False


def test_pkce_is_required_for_a_catalog_app_that_sends_it():
    client, _ = sso_clients.add_catalog("Mealie", "mealie", "mealie", ["http://192.0.2.10:9000/login"], ISS, extra={"pkce": True})  # fmt: skip
    q = {"client_id": client["client_id"], "redirect_uri": "http://192.0.2.10:9000/login", "response_type": "code",
         "scope": "openid", "state": "s", "nonce": "n"}  # fmt: skip
    with pytest.raises(op.Refused) as r:
        op.check_request(q, "nas.local:8082")
    assert r.value.reason == "pkce_required"


# --- where an app is reached --------------------------------------------------------------------


def test_bases_follow_every_address(monkeypatch):
    from backend.services import app_names, remote_access

    monkeypatch.setattr(app_names, "view", lambda n: {"on": True, "addresses": ["https://grafana-nas.local:8082/"]})
    monkeypatch.setattr(
        remote_access,
        "status",
        lambda: {
            "addresses": {
                "apps": [
                    {"name": "grafana", "url": "https://nas.t.ts.net:13005/"},
                    {"name": "x", "url": "https://other/"},
                ]
            }
        },  # fmt: skip
    )
    got = sso_apps.bases("grafana", 3005, "http", "nas.local")
    assert got == [
        "http://nas.local:3005",
        "http://192.0.2.10:3005",
        "https://grafana-nas.local:8082",
        "https://nas.t.ts.net:13005",
    ]
    assert sso_apps.bases("grafana", 3005, "http", "bad host/")[0] == "http://192.0.2.10:3005"

    def broken(*a, **k):
        raise OSError("no")

    monkeypatch.setattr(app_names, "view", broken)
    monkeypatch.setattr(remote_access, "status", broken)
    monkeypatch.setattr("backend.hardware.network.read_ip", broken)
    assert sso_apps.bases("grafana", 3005, "http", "") == []


# --- the install --------------------------------------------------------------------------------


def _install(tmp_path, app_id="grafana", name="grafana", port=3005, host="nas.local"):
    app = _entry(app_id)
    app_dir = str(tmp_path / name)
    os.makedirs(app_dir, exist_ok=True)
    secrets_map: dict[str, str] = {}
    plan = sso_apps.plan_install(app_id, host, by="admin")
    merged, more = app_catalog.with_sso(plan, app, app_dir, name, port, secrets_map)
    return plan, merged, more, secrets_map, app_dir


def test_an_install_with_it_gets_a_client_and_its_settings(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    plan, app, more, secrets_map, app_dir = _install(tmp_path)
    assert plan.name == "grafana"
    secret = secrets_map[sso_apps.SECRET_NAME]
    env = app["env"]
    assert env["GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET"] == "{{secret:sso_client_secret}}"  # filled by the install
    assert env["GF_SECURITY_ADMIN_PASSWORD"] == "{{secret:admin_password}}"  # the app's own admin stays
    assert (
        env["GF_AUTH_GENERIC_OAUTH_TOKEN_URL"] == ISS + "/token"
        and env["GF_SERVER_ROOT_URL"] == "http://nas.local:3005/"
    )
    assert env["SSL_CERT_FILE"] == "/kiboto-sso/ca-bundle.pem"
    assert not any("{{sso:" in v for v in env.values())
    filled = app_catalog._fill_secrets(env["GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET"], secrets_map)
    assert filled == secret
    rec = sso_apps.record("grafana")
    client = sso_clients.get(rec["client_id"])
    assert client["source"] == "catalog" and client["issuer"] == ISS and client["pkce"] is True
    assert sso_clients.secret_ok(client, secret)
    assert client["redirect_uris"] == [
        "http://nas.local:3005/login/generic_oauth",
        "http://192.0.2.10:3005/login/generic_oauth",
    ]
    assert more["hosts"] == ["nas.local:host-gateway"]
    assert more["binds"] == [f"{app_dir}/.kiboto-sso:/kiboto-sso:ro"]
    with open(os.path.join(app_dir, ".kiboto-sso", "ca-bundle.pem")) as f:
        bundle = f.read()
    assert bundle.endswith(FAKE_CA.decode()) and len(bundle) > len(FAKE_CA) * 3
    with open(os.path.join(app_dir, ".kiboto-sso", "ca.pem")) as f:
        assert f.read() == FAKE_CA.decode()
    body = {"HostConfig": {"Binds": ["/a:/b"]}}
    app_catalog.sso_host_config(body, more)
    assert body["HostConfig"] == {"Binds": ["/a:/b", f"{app_dir}/.kiboto-sso:/kiboto-sso:ro"], "ExtraHosts": ["nas.local:host-gateway"]}  # fmt: skip
    assert secret not in caplog.text
    events, _ = _drain(sso_apps.after_install("grafana", True))
    assert events[-1]["sso"] == {"on": True, "unfinished": []}
    assert sso_apps.record("grafana")["on"] is True and sso_apps.state("grafana")["on"] is True
    assert all(secret not in json.dumps(e) for e in events)


def test_no_install_hook_without_the_provider_or_an_issuer(tmp_path, monkeypatch):
    assert app_catalog.with_sso(None, {"env": {"A": "1"}}, "", "x", 1, {}) == ({"env": {"A": "1"}}, {})
    monkeypatch.setattr(op, "available", lambda: {})
    plan, app, more, secrets_map, _ = _install(tmp_path)
    assert more == {} and plan.name == "" and secrets_map == {} and sso_apps.record("grafana") is None
    assert app["env"] == _entry("grafana")["env"]
    op.save(enabled=False)
    assert sso_apps.offered("grafana") is False
    op.save(enabled=True)
    assert sso_apps.offered("grafana") is True and sso_apps.offered("jellyfin") is False


def test_a_failed_install_gives_its_client_back(tmp_path):
    _install(tmp_path)
    client_id = sso_apps.record("grafana")["client_id"]
    _drain(sso_apps.after_install("grafana", False))
    assert sso_apps.record("grafana") is None and sso_clients.get(client_id) is None
    _drain(sso_apps.after_install("grafana", True))  # nothing pending: nothing happens


def test_installed_again_over_itself_gets_a_new_client(tmp_path):
    _install(tmp_path)
    first = sso_apps.record("grafana")["client_id"]
    _drain(sso_apps.after_install("grafana", True))
    _install(tmp_path)
    assert sso_clients.get(first) is None and sso_apps.record("grafana")["client_id"] != first


def test_forge_installs_make_their_own_admin_and_pass_the_secret_in_env(tmp_path, docker):
    plan, app, more, secrets_map, app_dir = _install(tmp_path, "gitea", "gitea", 3000)
    assert app["env"]["GITEA__security__INSTALL_LOCK"] == "true" and app["env"]["GITEA__server__ROOT_URL"] == "http://nas.local:3000/"  # fmt: skip
    assert app["credentials"] == {"user": "kiboto-admin", "password": "{{secret:admin_password}}"}
    secrets_map["admin_password"] = "AdminPw-1"
    with open(os.path.join(app_dir, ".kiboto-secrets.json"), "w") as f:
        json.dump(secrets_map, f)
    events, _ = _drain(sso_apps.after_install("gitea", True))
    secret = secrets_map[sso_apps.SECRET_NAME]
    cmds = [json.dumps(b["Cmd"]) for b in docker.ran]
    assert len(docker.ran) == 3 and all(b.get("User") == "git" for b in docker.ran)
    assert "user create" in cmds[1] and "add-oauth" in cmds[2]
    assert all(secret not in c and "AdminPw-1" not in c for c in cmds)  # never in a command line
    assert f"KB_SECRET={secret}" in docker.ran[2]["Env"] and "KB_PASSWORD=AdminPw-1" in docker.ran[1]["Env"]
    assert f"KB_DISCOVERY={ISS}/.well-known/openid-configuration" in docker.ran[2]["Env"]
    assert all(secret not in json.dumps(e) for e in events)


def test_nextcloud_trusts_kiboto_ca_only_for_the_local_issuer(tmp_path, docker, monkeypatch):
    _install(tmp_path, "nextcloud", "nextcloud", 8443)
    _drain(sso_apps.after_install("nextcloud", True))
    labels = [json.dumps(b["Cmd"]) for b in docker.ran]
    assert any("security:certificates:import" in c for c in labels)
    assert all(b.get("User") == "abc" for b in docker.ran)
    tailnet = "https://nas.t.ts.net/sso"
    monkeypatch.setattr(op, "available", lambda: {"tailnet": tailnet})
    docker.ran.clear()
    _, app, more, _, _ = _install(tmp_path, "nextcloud", "nextcloud2", 8444)
    assert more["hosts"] == [] and more["binds"] == [] and "SSL_CERT_FILE" not in app["env"]
    _drain(sso_apps.after_install("nextcloud2", True))
    assert not any("security:certificates:import" in json.dumps(b["Cmd"]) for b in docker.ran)


def test_unfinished_steps_are_kept_and_tried_again(tmp_path, monkeypatch):
    docker = FakeDocker(out='{"installed":false}')
    monkeypatch.setattr("backend.services.docker_client.request", docker.request)
    monkeypatch.setattr("backend.services.docker_client.raw_request", docker.raw_request)
    _install(tmp_path, "nextcloud", "nextcloud", 8443)
    events, _ = _drain(sso_apps.after_install("nextcloud", True))
    assert events[-1]["sso"]["unfinished"]
    assert sso_apps.state("nextcloud")["unfinished"]
    docker.out = '{"installed":true}'
    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {})
    got = sso_apps.turn_on("nextcloud", "nas.local")
    assert got["unfinished"] == [] and got["on"] is True


def test_the_step_env_reaches_docker_exec(docker):
    code, _ = app_after_start.exec_in("x", ["true"], "git", 5, env=["A=1"])
    assert code == 0 and docker.ran[-1]["Env"] == ["A=1"] and docker.ran[-1]["User"] == "git"
    app_after_start.exec_in("x", ["true"])
    assert "Env" not in docker.ran[-1]


# --- an installed app's switch ------------------------------------------------------------------


class FakeContainers:
    """inspect and recreate for one container; recreate keeps what it was given."""

    def __init__(self, name, image, env, binds, port=3005, inner=3000):
        self.info = {
            "Config": {"Image": image, "Env": list(env)},
            "HostConfig": {"Binds": list(binds), "PortBindings": {f"{inner}/tcp": [{"HostPort": str(port)}]}},
        }
        self.name = name
        self.made: list[dict] = []
        self.fail = False

    def inspect(self, name):
        return json.loads(json.dumps(self.info)) if name == self.name else {}

    def recreate(self, cid, env=None, binds=None, extra_hosts=None, **kw):
        if self.fail:
            raise RuntimeError("did not start")
        self.made.append({"env": env, "binds": binds, "hosts": extra_hosts, **kw})
        self.info["Config"]["Env"] = list(env)
        self.info["HostConfig"]["Binds"] = list(binds)
        self.info["HostConfig"]["ExtraHosts"] = list(extra_hosts) if extra_hosts else None
        return {"status": "success"}


@pytest.fixture
def grafana(monkeypatch, tmp_path):
    folder = tmp_path / "apps" / "grafana"
    (folder / "data").mkdir(parents=True)
    env = [
        "GF_SECURITY_ADMIN_USER=admin",
        "GF_SECURITY_ADMIN_PASSWORD=pw",
        "SSL_CERT_FILE=/etc/own.pem",
        "PATH=/usr/bin",
    ]
    fake = FakeContainers("grafana", "grafana/grafana-oss:latest", env, [f"{folder}/data:/var/lib/grafana"])
    monkeypatch.setattr("backend.services.compose_synthesizer.fetch_container_raw_inspect", fake.inspect)
    monkeypatch.setattr(container_mutator, "recreate_container", fake.recreate)
    return fake


def test_turning_it_on_and_off_puts_the_app_back_byte_for_byte(grafana, tmp_path):
    before = list(grafana.info["Config"]["Env"])
    binds_before = list(grafana.info["HostConfig"]["Binds"])
    st = sso_apps.state("grafana")
    assert st["supported"] is True and st["on"] is False and st["app_name"] == "Grafana"
    got = sso_apps.turn_on("grafana", "nas.local", by="admin")
    assert got["on"] is True and got["redirect_uris"][0] == "http://nas.local:3005/login/generic_oauth"
    env = dict(e.split("=", 1) for e in grafana.info["Config"]["Env"])
    secret = sso_apps.read_secrets(str(tmp_path / "apps" / "grafana"))[sso_apps.SECRET_NAME]
    assert env["GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET"] == secret and env["GF_AUTH_GENERIC_OAUTH_ENABLED"] == "true"
    assert env["SSL_CERT_FILE"] == "/kiboto-sso/ca-bundle.pem"  # replaced in place, remembered
    assert grafana.info["HostConfig"]["ExtraHosts"] == ["nas.local:host-gateway"]
    assert grafana.made[0]["starting_ok"] is True
    client_id = got["client_id"]
    assert sso_clients.get(client_id)["app"] == "grafana"
    assert sso_apps.turn_on("grafana", "nas.local")["client_id"] == client_id  # already on: nothing changes
    from backend.users_db import create_user

    user = create_user(f"sso3{secrets.token_hex(3)}", "Sam", "GoodPass123!", role_id="share_user")
    token = sso_store.put_refresh(client_id, str(user["id"]), "openid", 1.0, "pwd")[0]
    off = sso_apps.turn_off("grafana", by="admin")
    assert off["on"] is False and sso_clients.get(client_id) is None
    assert sso_store.take_refresh(token, 2.0)[0] != "ok"
    assert grafana.info["Config"]["Env"] == before
    assert grafana.info["HostConfig"]["Binds"] == binds_before and not grafana.info["HostConfig"]["ExtraHosts"]
    assert sso_apps.SECRET_NAME not in sso_apps.read_secrets(str(tmp_path / "apps" / "grafana"))
    events = [r["event_type"] for r in query_security_audit_logs(limit=20)]
    assert "sso.app.on" in events and "sso.app.off" in events
    assert secret not in json.dumps(query_security_audit_logs(limit=20))
    assert sso_apps.turn_off("grafana")["on"] is False  # off again: nothing to do


@pytest.mark.parametrize("name", ["", ".", "..", "two/parts", "/absolute", "app\n"])
def test_sign_in_needs_one_complete_app_name(name):
    from backend.api.sso_provider import _installed

    assert not _installed(name)


def test_sign_in_uses_the_picked_pool_and_leaves_a_shared_library_alone(grafana, tmp_path, monkeypatch):
    from backend.services import apps_new_place

    own, pool = tmp_path / "first", tmp_path / "picked"
    app = pool / "grafana"
    app.mkdir(parents=True)
    library = tmp_path / "shared" / "library"
    library.mkdir(parents=True)
    monkeypatch.setattr(apps_new_place, "app_places", lambda own_root: [str(own), str(pool)])
    grafana.info["HostConfig"]["Binds"] = ["volume:/other", f"{library}:/var/lib/grafana:rw"]
    assert sso_apps.turn_on("grafana", "nas.local")["on"]
    assert (app / sso_apps.SECRETS_FILE).stat().st_mode & 0o777 == 0o600
    ca = app / sso_apps.CA_FOLDER
    assert ca.stat().st_mode & 0o777 == 0o711
    assert (ca / "ca.pem").read_bytes() == FAKE_CA
    assert (ca / "ca-bundle.pem").read_bytes().endswith(FAKE_CA)
    assert not own.exists() and list(library.parent.iterdir()) == [library]
    assert sso_apps.turn_off("grafana")["on"] is False


@pytest.mark.parametrize("leaf", [sso_apps.CA_FOLDER, sso_apps.SECRETS_FILE, sso_apps.legacy_names.OLD_APP_MADE_FILE])
def test_sign_in_refuses_linked_settings_before_registering_a_client(grafana, tmp_path, leaf):
    outside = tmp_path / "other"
    outside.mkdir(mode=0o700)
    (tmp_path / "apps" / "grafana" / leaf).symlink_to(outside)
    with pytest.raises(sso_apps.AppSsoError, match="own folder"):
        sso_apps.turn_on("grafana", "nas.local")
    assert outside.stat().st_mode & 0o777 == 0o700 and not list(outside.iterdir())
    assert not grafana.made and sso_apps.record("grafana") is None
    assert not [c for c in sso_clients.all_clients() if c["app"] == "grafana"]


def test_sign_in_rejects_a_link_in_the_fallback_place(grafana, monkeypatch, tmp_path):
    from backend.services import apps_new_place

    monkeypatch.setattr(apps_new_place, "app_places", lambda own: [str(tmp_path)])
    grafana.info["HostConfig"]["Binds"] = []
    (tmp_path / "grafana").symlink_to(tmp_path / "apps")
    with pytest.raises(sso_apps.AppSsoError, match="app's name"):
        sso_apps.turn_on("grafana", "nas.local")
    assert not grafana.made


def test_an_app_that_does_not_restart_is_left_as_it_was(grafana):
    grafana.fail = True
    with pytest.raises(sso_apps.AppSsoError) as e:
        sso_apps.turn_on("grafana", "nas.local")
    assert e.value.code == "restart_failed" and sso_apps.record("grafana") is None
    assert not [c for c in sso_clients.all_clients() if c["app"] == "grafana"]


def test_switch_refusals(grafana, monkeypatch):
    with pytest.raises(sso_apps.AppSsoError) as e:
        sso_apps.turn_on("gone", "nas.local")
    assert e.value.status == 404
    grafana.info["Config"]["Image"] = "jellyfin/jellyfin:latest"
    with pytest.raises(sso_apps.AppSsoError) as e:
        sso_apps.turn_on("grafana", "nas.local")
    assert e.value.code == "unsupported"
    grafana.info["Config"]["Image"] = "grafana/grafana-oss:11"
    monkeypatch.setattr(op, "available", lambda: {})
    with pytest.raises(sso_apps.AppSsoError) as e:
        sso_apps.turn_on("grafana", "nas.local")
    assert e.value.code == "no_issuer"
    op.save(enabled=False)
    with pytest.raises(sso_apps.AppSsoError) as e:
        sso_apps.turn_on("grafana", "nas.local")
    assert e.value.code == "sso_off"


def test_an_app_reached_at_a_new_address_is_let_back_in(grafana, monkeypatch):
    got = sso_apps.turn_on("grafana", "nas.local")
    client = sso_clients.get(got["client_id"])
    new = "http://192.0.2.77:3005/login/generic_oauth"
    assert new not in client["redirect_uris"]
    assert sso_apps.refresh(client) is False  # nothing moved
    monkeypatch.setattr(sso_apps, "_LAST_REFRESH", {})
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: "192.0.2.77")
    assert sso_apps.refresh(client, now=1000.0) is True
    assert new in sso_clients.get(got["client_id"])["redirect_uris"]
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: "192.0.2.78")
    assert sso_apps.refresh(client, now=1010.0) is False  # at most every 30 seconds
    assert sso_apps.refresh({**client, "source": "manual"}, now=5000.0) is False


# --- the routes ---------------------------------------------------------------------------------


def _tc():
    from backend.main import app

    return TestClient(app, base_url=ORIGIN)


def _admin(tc):
    r = tc.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_routes_for_the_install_box_and_the_switch(grafana):
    tc = _tc()
    admin = _admin(tc)
    assert tc.get("/api/sso-provider/catalog/grafana", headers=admin).json() == {"app_id": "grafana", "offered": True}
    assert tc.get("/api/sso-provider/catalog/jellyfin", headers=admin).json()["offered"] is False
    assert tc.get("/api/sso-provider/installed/grafana", headers=admin).json()["supported"] is True
    assert tc.get("/api/sso-provider/installed/..bad", headers=admin).status_code == 400
    r = tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=admin)
    assert r.status_code == 200 and r.json()["on"] is True
    client_id = r.json()["client_id"]
    assert "secret" not in r.text.lower().replace("client_secret", "")
    rk = tc.post(f"/api/sso-provider/clients/{client_id}/secret", headers=admin)
    assert rk.status_code == 409 and rk.json()["error"] == "catalog_client"
    listed = tc.get("/api/sso-provider/clients", headers=admin).json()["clients"]
    assert [c["source"] for c in listed if c["client_id"] == client_id] == ["catalog"]
    assert tc.delete(f"/api/sso-provider/clients/{client_id}", headers=admin).json() == {"ok": True}
    assert sso_apps.record("grafana") is None and "GF_AUTH_GENERIC_OAUTH_ENABLED=true" not in grafana.info["Config"]["Env"]  # fmt: skip
    r = tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=admin)
    assert tc.post("/api/sso-provider/installed/grafana/off", headers=admin).json()["on"] is False
    assert tc.post("/api/sso-provider/installed/gone/on", json={}, headers=admin).status_code == 404
    assert tc.post("/api/sso-provider/installed/..x/on", json={}, headers=admin).status_code == 400
    assert tc.post("/api/sso-provider/installed/..x/off", headers=admin).status_code == 400
    grafana.fail = True
    tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=admin)
    assert tc.get("/api/sso-provider/installed/grafana", headers=admin).json()["on"] is False


def test_off_route_answers_a_failed_restart(grafana):
    tc = _tc()
    admin = _admin(tc)
    tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=admin)
    client_id = sso_apps.record("grafana")["client_id"]
    grafana.fail = True
    r = tc.post("/api/sso-provider/installed/grafana/off", headers=admin)
    assert r.status_code == 409 and r.json()["error"] == "restart_failed"
    assert tc.delete(f"/api/sso-provider/clients/{client_id}", headers=admin).status_code == 409


def test_authorize_works_out_the_addresses_again_once(grafana, monkeypatch):
    tc = _tc()
    admin = _admin(tc)
    client_id = tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=admin).json()["client_id"]  # fmt: skip
    q = {"client_id": client_id, "redirect_uri": "http://192.0.2.88:3005/login/generic_oauth", "response_type": "code",
         "scope": "openid", "state": "s", "nonce": "n", "code_challenge": "a" * 43, "code_challenge_method": "S256"}  # fmt: skip
    r = tc.get("/sso/authorize?" + urllib.parse.urlencode(q), follow_redirects=False)
    assert r.status_code == 400  # not one of its addresses: an error page, never a redirect
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: "192.0.2.88")
    monkeypatch.setattr(sso_apps, "_LAST_REFRESH", {})
    r = tc.get("/sso/authorize?" + urllib.parse.urlencode(q), follow_redirects=False)
    assert r.status_code in (200, 303)  # now it is: the Continue page, or sign-in first
    q["redirect_uri"] = "http://93.184.216.35:3005/login/generic_oauth"
    monkeypatch.setattr(sso_apps, "_LAST_REFRESH", {})
    assert tc.get("/sso/authorize?" + urllib.parse.urlencode(q), follow_redirects=False).status_code == 400


def test_the_install_route_asks_for_it_only_for_administrators(monkeypatch):
    from types import SimpleNamespace

    from backend.api import catalog

    req = catalog.AppDeployRequest(sso=True, host="nas.local")
    admin = SimpleNamespace(has_scope=lambda s: True, username="admin")
    operator = SimpleNamespace(has_scope=lambda s: False, username="op")
    assert catalog._sso_plan("grafana", req, operator) is None
    assert catalog._sso_plan("grafana", catalog.AppDeployRequest(), admin) is None
    assert isinstance(catalog._sso_plan("grafana", req, admin), sso_apps.Plan)
    assert catalog._sso_plan("jellyfin", req, admin) is None
    plan = sso_apps.Plan(lambda *a: {})
    seen = []
    monkeypatch.setattr(sso_apps, "after_install", lambda name, ok: iter(seen.append((name, ok)) or []))
    events = [{"step": "x"}, {"step": "success", "done": True, "container_name": "g"}]
    assert list(catalog._with_sso_after(iter(events), None)) == events
    assert list(catalog._with_sso_after(iter(events), plan)) == events and seen == []
    plan.name = "g"
    list(catalog._with_sso_after(iter(events), plan))
    list(catalog._with_sso_after(iter([{"step": "error", "done": True}]), plan))
    assert seen == [("g", True), ("g", False)]


def test_recreate_can_set_extra_hosts():
    body = container_mutator._build_recreate_create_body(
        inspect_data={}, config={"Env": ["A=1"]}, host_config={"ExtraHosts": ["old:1.2.3.4"]}, env=None, binds=None,
        port_bindings=None, network_mode=None, restart_policy=None, target_image="img", extra_hosts=["nas.local:host-gateway"],
    )  # fmt: skip
    assert body["HostConfig"]["ExtraHosts"] == ["nas.local:host-gateway"]
    body = container_mutator._build_recreate_create_body(
        inspect_data={}, config={}, host_config={"ExtraHosts": ["old:1.2.3.4"]}, env=None, binds=None,
        port_bindings=None, network_mode=None, restart_policy=None, target_image="img", extra_hosts=[],
    )  # fmt: skip
    assert body["HostConfig"]["ExtraHosts"] is None
    kept = container_mutator._build_recreate_create_body(
        inspect_data={}, config={}, host_config={"ExtraHosts": ["old:1.2.3.4"]}, env=None, binds=None,
        port_bindings=None, network_mode=None, restart_policy=None, target_image="img",
    )  # fmt: skip
    assert kept["HostConfig"]["ExtraHosts"] == ["old:1.2.3.4"]


def test_the_secret_is_random_per_app(tmp_path):
    _, _, _, a, _ = _install(tmp_path, "grafana", "g1", 3005)
    _, _, _, b, _ = _install(tmp_path, "grafana", "g2", 3006)
    assert a[sso_apps.SECRET_NAME] != b[sso_apps.SECRET_NAME] and len(a[sso_apps.SECRET_NAME]) >= 40
    assert secrets.compare_digest(a[sso_apps.SECRET_NAME], a[sso_apps.SECRET_NAME])


# --- an app with no address, a removed app ------------------------------------------------------


def test_grafana_is_told_a_placeholder_when_the_person_has_no_address(tmp_path, monkeypatch):
    assert catalog_sso.SSO_BLOCKS["grafana"]["placeholder_email"] is True  # it refuses a sign-in without one
    _install(tmp_path)
    client = sso_clients.get(sso_apps.record("grafana")["client_id"])
    assert client["placeholder_email"] is True
    monkeypatch.setattr(sso_store, "email_record", lambda user_id: {})
    person = {"id": "u-1", "email": ""}
    assert op.email_claims(person, client) == {"email": "u-1@users.nas.home.arpa", "email_verified": False}
    # a Grafana client made before its block asked for one gets it too; other clients don't
    old = {**client, "placeholder_email": False}
    assert op.email_claims(person, old)["email"] == "u-1@users.nas.home.arpa"
    assert op.email_claims(person, {**old, "source": "manual"}) == {}
    assert op.email_claims(person, {**old, "catalog_id": "nextcloud"}) == {}


def test_a_client_left_by_a_removed_app_can_be_disconnected(grafana):
    tc = _tc()
    admin = _admin(tc)
    client_id = tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=admin).json()["client_id"]  # fmt: skip
    grafana.name = "gone"  # the app's container is not there any more: nothing to put back in it
    r = tc.delete(f"/api/sso-provider/clients/{client_id}", headers=admin)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert sso_clients.get(client_id) is None and sso_apps.record("grafana") is None
    assert tc.delete(f"/api/sso-provider/clients/{client_id}", headers=admin).status_code == 404


@pytest.fixture
def names(monkeypatch, tmp_path):
    from backend.services import app_names_store, nas_name

    monkeypatch.setattr(app_names_store, "STATE_FILE", str(tmp_path / "app_names.json"))
    app_names_store.write({"grafana": {"name": "grafana", "on": True}, "wiki": {"name": "wiki", "on": True}})
    told: list = []
    monkeypatch.setattr(nas_name, "ensure_soon", lambda: told.append("announce"))
    return told


def test_removing_the_app_removes_its_client_and_gives_its_name_back(grafana, names, monkeypatch):
    from backend.services import app_names_store, whole_app

    tc = _tc()
    client_id = tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=_admin(tc)).json()["client_id"]  # fmt: skip
    monkeypatch.setattr("backend.services.docker_stacks.app_details", lambda s: {"containers": [{"id": "c1", "name": "grafana"}]})  # fmt: skip
    monkeypatch.setattr("backend.services.docker_cleanup.destroy_container", lambda cid, **kw: None)
    monkeypatch.setattr(whole_app, "_compose_folders", lambda stack, parts: [])
    from backend.services import removed_app_records

    assert removed_app_records.after_app(whole_app.remove_app("grafana", keep_backup=False))["success"] is True
    assert sso_clients.get(client_id) is None and sso_apps.record("grafana") is None
    assert app_names_store.read() == {"wiki": {"name": "wiki", "on": True}} and names == ["announce"]
    assert any(r["event_type"] == "sso.app.off" for r in query_security_audit_logs(limit=50))


def test_a_part_that_stays_keeps_the_apps_records_and_a_failed_clean_up_is_only_logged(grafana, names, monkeypatch, caplog):  # fmt: skip
    import sqlite3

    from backend.services import app_names_store, removed_app_records, whole_app

    tc = _tc()
    tc.post("/api/sso-provider/installed/grafana/on", json={"host": "nas.local"}, headers=_admin(tc))

    def stays(cid, **kw):
        raise RuntimeError("busy")

    monkeypatch.setattr("backend.services.docker_stacks.app_details", lambda s: {"containers": [{"id": "c1", "name": "grafana"}]})  # fmt: skip
    monkeypatch.setattr("backend.services.docker_cleanup.destroy_container", stays)
    assert removed_app_records.after_app(whole_app.remove_app("grafana", keep_backup=False))["success"] is False
    assert sso_apps.record("grafana") is not None and "grafana" in app_names_store.read()

    def broken(name, by=""):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sso_apps, "app_removed", broken)
    removed_app_records.forget(["grafana", "grafana", ""])
    assert "its sign-in client of the removed app grafana stays" in caplog.text
    assert "grafana" not in app_names_store.read()  # the name is given back all the same


def test_the_app_route_forgets_the_parts_that_went_and_the_app_once_all_went(client, auth_headers, monkeypatch):
    from backend.services import removed_app_records, whole_app

    forgot: list = []
    monkeypatch.setattr(removed_app_records, "forget", forgot.append)
    done = {"success": True, "kept": False, "app": "shop", "removed": ["shop-web-1", "shop-db-1"]}
    monkeypatch.setattr(whole_app, "remove_app", lambda name, keep=True: done)
    assert client.delete("/api/docker/stacks/shop?keep_backup=false", headers=auth_headers).status_code == 200
    done.update(success=False, removed=["shop-web-1"])
    client.delete("/api/docker/stacks/shop?keep_backup=false", headers=auth_headers)
    assert forgot == [["shop-web-1", "shop-db-1", "shop"], ["shop-web-1"]]


def test_removing_one_container_forgets_what_was_kept_by_its_name(client, auth_headers, names, monkeypatch):
    from backend.services import app_names_store, docker_cleanup

    answer = {"success": True, "archived": False, "container_id": "c1", "image_ref": "grafana", "image_removed": False,
              "message": "ok", "name": "grafana", "removed": True, "volumes_removed": False}  # fmt: skip
    monkeypatch.setattr(docker_cleanup, "destroy_container", lambda cid, **kw: answer)
    assert client.delete("/api/docker/containers/grafana", headers=auth_headers).status_code == 200
    assert app_names_store.read() == {"wiki": {"name": "wiki", "on": True}}
