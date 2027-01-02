"""Sign in with Kiboto for apps set up through their own API (sso-4): Immich and Audiobookshelf against
stand-ins, their settings put back as they were, and each app's own role claim (Immich's immich_role,
Audiobookshelf's abs_role list); a kind of account an app has no place for is refused."""

from __future__ import annotations

import json
import logging
import os

import httpx
import pytest

from backend import rate_limit
from backend.services import (
    app_catalog,
    app_sso,
    app_use,
    container_mutator,
    sso_app_api,
    sso_apps,
    sso_clients,
    sso_keys,
)
from backend.services import sso_provider as op
from backend.services.catalog_templates import CURATED_APP_CATALOG

ISS = "https://nas.local:8082/sso"


@pytest.fixture(autouse=True)
def _provider(monkeypatch):
    from backend.services import local_tls, nas_name, remote_access

    monkeypatch.setattr(op, "available", lambda: {"local": ISS})
    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: "192.0.2.10")
    monkeypatch.setattr(nas_name, "answering_names", lambda cfg: ["nas"])
    monkeypatch.setattr(remote_access, "status", lambda: {"addresses": {}})
    monkeypatch.setattr(
        local_tls, "ca_pem", lambda base="": b"-----BEGIN CERTIFICATE-----\nK\n-----END CERTIFICATE-----\n"
    )
    monkeypatch.setattr(sso_apps, "_pause", lambda secs: None)
    monkeypatch.setattr(sso_app_api, "_pause", lambda secs: None)
    rate_limit.reset()
    sso_keys.forget()
    op.save(enabled=True, skip_adults=False, issuer="")


class FakeImmich:
    def __init__(self, initialized=False, ready_after=0):
        self.initialized = initialized
        self.ready_after = ready_after
        self.admin: dict | None = None
        self.config = {"oauth": {"enabled": False, "clientId": "old", "clientSecret": "OLDSECRET", "buttonText": "Login with OAuth"}, "other": {"x": 1}}  # fmt: skip
        self.seen: list[tuple[str, str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.seen.append((request.method, request.url.path, body))
        path = request.url.path
        if path == "/api/server/ping":
            if self.ready_after > 0:
                self.ready_after -= 1
                return httpx.Response(502)
            return httpx.Response(200, json={"res": "pong"})
        if path == "/api/server/config":
            return httpx.Response(200, json={"isInitialized": self.initialized})
        if path == "/api/auth/admin-sign-up":
            self.initialized, self.admin = True, body
            return httpx.Response(201, json={})
        if path == "/api/auth/login":
            ok = self.admin and body == {"email": self.admin["email"], "password": self.admin["password"]}
            return httpx.Response(201, json={"accessToken": "tok"}) if ok else httpx.Response(401)
        if request.headers.get("Authorization") != "Bearer tok":
            return httpx.Response(401)
        if path == "/api/system-config" and request.method == "GET":
            return httpx.Response(200, json=json.loads(json.dumps(self.config)))
        if path == "/api/system-config" and request.method == "PUT":
            self.config = body
            return httpx.Response(200, json=body)
        return httpx.Response(404)


class FakeAbs:
    def __init__(self, init=False):
        self.init = init
        self.root: dict | None = None
        self.settings = {"authActiveAuthMethods": ["local"], "authOpenIDClientSecret": None, "authOpenIDMatchExistingBy": "email"}  # fmt: skip
        self.seen: list[tuple[str, str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.seen.append((request.method, request.url.path, body))
        path = request.url.path
        if path == "/healthcheck":
            return httpx.Response(200, text="OK")
        if path == "/status":
            return httpx.Response(200, json={"isInit": self.init})
        if path == "/init":
            self.init, self.root = True, body["newRoot"]
            return httpx.Response(200)
        if path == "/login":
            ok = self.root and body == self.root
            return httpx.Response(200, json={"user": {"accessToken": "abs"}}) if ok else httpx.Response(401)
        if request.headers.get("Authorization") != "Bearer abs":
            return httpx.Response(401)
        if path == "/api/auth-settings" and request.method == "GET":
            return httpx.Response(200, json=dict(self.settings))
        if path == "/api/auth-settings" and request.method == "PATCH":
            self.settings.update(body)
            return httpx.Response(200, json={"updated": True})
        return httpx.Response(404)


def _use(monkeypatch, fake):
    monkeypatch.setattr(sso_app_api, "_transport", httpx.MockTransport(fake))


def _install(tmp_path, app_id, port):
    app = next(e for e in CURATED_APP_CATALOG if e["id"] == app_id)
    app_dir = str(tmp_path / app_id)
    os.makedirs(app_dir, exist_ok=True)
    secrets_map: dict[str, str] = {}
    plan = sso_apps.plan_install(app_id, "nas.local", by="admin")
    merged, more = app_catalog.with_sso(plan, app, app_dir, app_id, port, secrets_map)
    if not plan.previous:
        plan.commit()  # simulate publication of the first install before setup
    creds = {k: app_catalog._fill_secrets(str(v), secrets_map) for k, v in (merged.get("credentials") or {}).items()}
    app_catalog._save_stack_secrets(app_dir, secrets_map)
    return plan, merged, more, secrets_map, creds, app_dir


def _drain(gen):
    events = []
    while True:
        try:
            events.append(next(gen))
        except StopIteration as stop:
            return events, stop.value


def test_the_two_blocks_are_well_formed():
    for app_id in ("immich", "audiobookshelf"):
        block = app_sso.catalog_block(app_id)
        assert app_sso.problems(block) == [], app_id
        assert block["configure"] == "api" and block["api"] in sso_app_api.APPS
    assert app_sso.catalog_block("immich")["roles"]["guest"] is None


def test_immich_installed_with_it_is_set_up_through_its_api(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    fake = FakeImmich(ready_after=2)
    _use(monkeypatch, fake)
    plan, app, more, secrets_map, creds, app_dir = _install(tmp_path, "immich", 2283)
    assert (
        app["env"]["NODE_EXTRA_CA_CERTS"] == "/kiboto-sso/ca.pem"
        and app["env"]["DB_PASSWORD"] == "{{secret:db_password}}"
    )
    assert creds["user"] == sso_app_api.ADMIN_EMAIL and creds["password"] == secrets_map["admin_password"]
    rec = sso_apps.record("immich")
    client = sso_clients.get(rec["client_id"])
    assert "app.immich:///oauth-callback" in client["redirect_uris"]
    assert "http://nas.local:2283/auth/login" in client["redirect_uris"] and client["role_claim"] == "immich_role"
    events, _ = _drain(sso_apps.after_install(plan, True))
    assert events[-1]["sso"] == {"on": True, "unfinished": []}
    assert fake.admin == {"email": sso_app_api.ADMIN_EMAIL, "password": secrets_map["admin_password"], "name": "Kiboto"}
    oauth = fake.config["oauth"]
    secret = secrets_map[sso_apps.SECRET_NAME]
    assert oauth["enabled"] is True and oauth["issuerUrl"] == ISS and oauth["clientId"] == rec["client_id"]
    assert oauth["clientSecret"] == secret and oauth["roleClaim"] == "immich_role" and oauth["autoRegister"] is True
    assert oauth["buttonText"] == "Sign in with Kiboto" and oauth["mobileOverrideEnabled"] is False
    assert fake.config["other"] == {"x": 1}  # the rest of Immich's settings stay
    assert secret not in caplog.text and secrets_map["admin_password"] not in caplog.text
    assert all(secret not in json.dumps(e) for e in events)
    kept = sso_apps.read_secrets(app_dir)[sso_app_api.BEFORE]
    assert json.loads(kept)["clientSecret"] == "OLDSECRET"
    # turned off: Immich's sign-in settings go back exactly as they were
    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {"Config": {"Env": []}, "HostConfig": {}})
    sso_apps.turn_off("immich")
    assert fake.config["oauth"] == {"enabled": False, "clientId": "old", "clientSecret": "OLDSECRET", "buttonText": "Login with OAuth"}  # fmt: skip
    assert sso_app_api.BEFORE not in sso_apps.read_secrets(app_dir) and sso_clients.get(rec["client_id"]) is None


def test_late_immich_setup_cannot_write_a_revoked_client_into_its_replacement(tmp_path, monkeypatch):
    fake = FakeImmich(ready_after=1)
    _use(monkeypatch, fake)
    first, _, _, _, _, folder = _install(tmp_path, "immich", 2283)
    waiting = sso_apps.after_install(first, True)
    assert next(waiting)["message"] == "Waiting for Immich..."

    # A replacement reuses the same administrator but gets a different sign-in client.
    app = next(e for e in CURATED_APP_CATALOG if e["id"] == "immich")
    saved = app_catalog._stack_secrets(folder)
    replacement = sso_apps.plan_install("immich", "nas.local", by="admin")
    app_catalog.with_sso(replacement, app, folder, "immich", 2283, saved)
    app_catalog._save_stack_secrets(folder, saved)
    replacement.commit()
    replacement.finish()
    events, _ = _drain(sso_apps.after_install(replacement, True))
    assert events[-1]["sso"]["unfinished"] == []
    assert sso_clients.get(first.client_id) is None

    assert list(waiting) == []
    oauth = fake.config["oauth"]
    assert oauth["clientId"] == replacement.client_id
    assert oauth["clientSecret"] == saved[sso_apps.SECRET_NAME]
    assert [path for method, path, _ in fake.seen if method == "PUT"] == ["/api/system-config"]
    assert json.loads(sso_apps.read_secrets(folder)[sso_app_api.BEFORE])["clientId"] == "old"


@pytest.mark.parametrize("outcome", ["success", "provider_off", "cancel", "publish"])
def test_swap_without_sso_ends_pending_setup_only_on_success(tmp_path, monkeypatch, outcome):
    from tests.test_m3_immich_stack import FakeDocker

    fake = FakeImmich(ready_after=1)
    _use(monkeypatch, fake)
    first, _, _, saved, _, folder = _install(tmp_path, "immich", 2283)
    waiting = sso_apps.after_install(first, True)
    assert next(waiting)["message"] == "Waiting for Immich..."
    compose = tmp_path / "immich" / "docker-compose.yml"
    compose.write_text("working compose")
    docker = FakeDocker()
    docker.created["immich"] = {}

    def request(method, path, **kw):
        if path == "/containers/id-immich/json":
            return 200, {"State": {"Running": True}}
        return docker(method, path, **kw)

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    monkeypatch.setattr(app_catalog.time, "sleep", lambda seconds: None)
    plan = None
    if outcome == "provider_off":
        plan = sso_apps.plan_install("immich", "nas.local")
        monkeypatch.setattr(op, "enabled", lambda: False)
    events = app_catalog.stream_deploy_catalog_app(
        "immich", storage_root=str(tmp_path), replace_existing=True, sso=plan
    )
    next(e for e in events if e["step"] == "start")
    assert sso_clients.get(first.client_id) and sso_apps.record("immich")["installing"]
    if outcome == "cancel":
        events.close()
    elif outcome == "publish":

        def full(*args):
            raise OSError("full")

        with monkeypatch.context() as m:
            m.setattr("backend.services.sso_install.put", full)
            assert list(events)[-1]["step"] == "error"
    else:
        assert list(events)[-1]["step"] == "success"
        assert list(waiting) == []
        assert not fake.initialized and not fake.config["oauth"]["enabled"]
        assert sso_apps.record("immich") is None and sso_clients.get(first.client_id) is None
        assert sso_apps.SECRET_NAME not in sso_apps.read_secrets(folder)
        return
    assert compose.read_text() == "working compose"
    assert list(waiting)[-1]["sso"]["on"]
    assert fake.config["oauth"]["clientId"] == first.client_id
    assert fake.config["oauth"]["clientSecret"] == saved[sso_apps.SECRET_NAME]


@pytest.mark.parametrize("provider_off", [False, True])
def test_configured_immich_requires_disconnect_before_replacing_without_sso(tmp_path, monkeypatch, provider_off):
    from tests.test_m3_immich_stack import FakeDocker

    fake = FakeImmich()
    original = dict(fake.config["oauth"])
    _use(monkeypatch, fake)
    plan, _, _, _, _, folder = _install(tmp_path, "immich", 2283)
    assert list(sso_apps.after_install(plan, True))[-1]["sso"]["unfinished"] == []
    connected = dict(fake.config["oauth"])
    saved = sso_apps.read_secrets(folder)
    compose = tmp_path / "immich" / "docker-compose.yml"
    compose.write_text("working compose")
    docker = FakeDocker()
    docker.created["immich"] = {}

    def request(method, path, **kw):
        if path == "/containers/id-immich/json":
            return 200, {"State": {"Running": True}}
        return docker(method, path, **kw)

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    monkeypatch.setattr(app_catalog.time, "sleep", lambda seconds: None)
    replacement = None
    if provider_off:
        replacement = sso_apps.plan_install("immich", "nas.local")
        monkeypatch.setattr(op, "enabled", lambda: False)

    def swap():
        events = app_catalog.stream_deploy_catalog_app(
            "immich", storage_root=str(tmp_path), replace_existing=True, sso=replacement
        )
        return list(events)[-1]

    result = swap()
    assert result["step"] == "error" and "Turn off Sign in with Kiboto" in result["message"]
    assert docker.created == {"immich": {}} and compose.read_text() == "working compose"
    assert fake.config["oauth"] == connected and sso_apps.read_secrets(folder) == saved
    assert sso_apps.record("immich")["client_id"] == plan.client_id and sso_clients.get(plan.client_id)

    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {"Config": {"Env": []}, "HostConfig": {}})
    sso_apps.turn_off("immich")
    assert fake.config["oauth"] == original and sso_clients.get(plan.client_id) is None
    assert swap()["step"] == "success"
    assert fake.config["oauth"] == original and sso_apps.record("immich") is None


def test_closed_setup_retries_with_its_original_client(tmp_path, monkeypatch):
    fake = FakeImmich(ready_after=1)
    _use(monkeypatch, fake)
    first, _, _, saved, _, folder = _install(tmp_path, "immich", 2283)
    waiting = sso_apps.after_install(first, True)
    assert next(waiting)["message"] == "Waiting for Immich..."
    waiting.close()
    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {})
    result = sso_apps.turn_on("immich", "nas.local")
    assert result["on"] and not result["unfinished"] and result["client_id"] == first.client_id
    assert fake.config["oauth"]["clientId"] == first.client_id
    assert fake.config["oauth"]["clientSecret"] == saved[sso_apps.SECRET_NAME]
    assert sso_apps.read_secrets(folder)[sso_apps.SECRET_NAME] == saved[sso_apps.SECRET_NAME]


def test_closed_setup_leaves_a_new_pending_owner_alone(tmp_path, monkeypatch):
    _use(monkeypatch, FakeImmich(ready_after=1))
    first, *_ = _install(tmp_path, "immich", 2283)
    waiting = sso_apps.after_install(first, True)
    assert next(waiting)["step"] == "sso"
    second, *_ = _install(tmp_path, "immich", 2283)
    second.commit()
    second.finish()
    waiting.close()
    rec = sso_apps.record("immich")
    assert rec["installing"] and rec["client_id"] == second.client_id


@pytest.mark.parametrize("when", ["pause", "read"])
def test_removal_during_retry_prevents_external_oauth_write(tmp_path, monkeypatch, when):
    fake = FakeImmich(ready_after=10_000)
    _use(monkeypatch, fake)
    first, _, _, _, _, folder = _install(tmp_path, "immich", 2283)
    assert list(sso_apps.after_install(first, True))[-1]["sso"]["unfinished"]
    fake.ready_after = 1

    def respond(request):
        response = fake(request)
        if when == "read" and request.url.path == "/api/system-config" and request.method == "GET":
            sso_apps.app_removed("immich")
        return response

    _use(monkeypatch, respond)
    if when == "pause":
        monkeypatch.setattr(sso_app_api, "_pause", lambda seconds: sso_apps.app_removed("immich"))
    with pytest.raises(sso_apps.AppSsoError) as error:
        sso_apps.turn_on("immich", "nas.local")
    assert error.value.status == 409 and sso_apps.record("immich") is None
    assert not [m for m, _, _ in fake.seen if m == "PUT"]
    assert not fake.config["oauth"]["enabled"] and sso_app_api.BEFORE not in sso_apps.read_secrets(folder)
    if when == "pause":
        assert not fake.initialized


def test_retry_excludes_swaps_until_immich_settings_and_record_are_saved(tmp_path, monkeypatch):
    from tests.test_m3_immich_stack import FakeDocker

    fake = FakeImmich(ready_after=10_000)
    _use(monkeypatch, fake)
    first, *_ = _install(tmp_path, "immich", 2283)
    assert list(sso_apps.after_install(first, True))[-1]["sso"]["unfinished"]
    fake.ready_after = 1
    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {})
    monkeypatch.setattr(app_catalog, "_docker_request", FakeDocker())
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    monkeypatch.setattr(app_catalog.time, "sleep", lambda seconds: None)
    attempts = []

    def replace(seconds):
        replacement = sso_apps.plan_install("immich", "nas.local")
        events = app_catalog.stream_deploy_catalog_app(
            "immich", storage_root=str(tmp_path), replace_existing=True, sso=replacement
        )
        attempts.append(list(events)[-1])

    monkeypatch.setattr(sso_app_api, "_pause", replace)
    result = sso_apps.turn_on("immich", "nas.local")
    assert sso_clients.get(fake.config["oauth"]["clientId"]) is not None
    assert attempts[0].get("error") == "Install in progress"
    assert result["on"] and result["client_id"] == first.client_id and not result["unfinished"]


def test_retry_rejects_a_revoked_client_before_contacting_immich(tmp_path, monkeypatch):
    fake = FakeImmich(ready_after=10_000)
    _use(monkeypatch, fake)
    first, *_ = _install(tmp_path, "immich", 2283)
    assert list(sso_apps.after_install(first, True))[-1]["sso"]["unfinished"]
    fake.ready_after = 0
    fake.seen.clear()
    sso_clients.remove(first.client_id)
    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {})
    with pytest.raises(sso_apps.AppSsoError) as error:
        sso_apps.turn_on("immich", "nas.local")
    assert error.value.status == 409 and not fake.seen


@pytest.mark.parametrize("when", ["waiting", "finished"])
def test_retry_losing_ownership_cannot_continue_or_restore_its_record(tmp_path, monkeypatch, when):
    fake = FakeImmich(ready_after=10_000)
    _use(monkeypatch, fake)
    first, *_ = _install(tmp_path, "immich", 2283)
    assert list(sso_apps.after_install(first, True))[-1]["sso"]["unfinished"]
    fake.ready_after = 0
    connect = sso_apps._connect

    def interrupted(*args, **kwargs):
        if when == "waiting":
            sso_apps.app_removed("immich")
            yield {"step": "sso"}
        result = yield from connect(*args, **kwargs)
        if when == "finished":
            sso_apps.app_removed("immich")
        return result

    monkeypatch.setattr(sso_apps, "_connect", interrupted)
    with pytest.raises(sso_apps.AppSsoError) as error:
        sso_apps.turn_on("immich", "nas.local")
    assert error.value.status == 409 and sso_apps.record("immich") is None
    assert fake.initialized == (when == "finished")


def test_interrupted_immich_setup_resumes_if_the_replacement_is_cancelled(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from tests.test_m3_immich_stack import FakeDocker

    fake = FakeImmich(ready_after=1)
    _use(monkeypatch, fake)
    first, *_ = _install(tmp_path, "immich", 2283)
    waiting = sso_apps.after_install(first, True)
    assert next(waiting)["step"] == "sso"
    monkeypatch.setattr(app_catalog, "_docker_request", FakeDocker())
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    replacement = sso_apps.plan_install("immich", "nas.local", by="admin")
    events = app_catalog.stream_deploy_catalog_app(
        "immich", storage_root=str(tmp_path), replace_existing=True, sso=replacement
    )
    next(e for e in events if e["step"] == "create")
    assert not next(waiting)["done"] and not fake.initialized
    # Streaming responses can close on another worker.
    with ThreadPoolExecutor(max_workers=1) as worker:
        worker.submit(events.close).result(timeout=5)
    assert list(waiting)[-1]["sso"]["unfinished"] == []
    assert fake.config["oauth"]["clientId"] == first.client_id


def test_replacement_cannot_swap_immich_during_an_oauth_write(tmp_path, monkeypatch):
    from tests.test_m3_immich_stack import FakeDocker

    fake = FakeImmich()
    docker = FakeDocker()
    monkeypatch.setattr(app_catalog, "_docker_request", docker)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    first, *_ = _install(tmp_path, "immich", 2283)

    def during_setup(request):
        if request.method == "PUT":
            plan = sso_apps.plan_install("immich", "nas.local", by="admin")
            events = app_catalog.stream_deploy_catalog_app(
                "immich", storage_root=str(tmp_path), replace_existing=True, sso=plan
            )
            assert list(events)[-1]["error"] == "Install in progress"
            assert not docker.created and not plan.client_id
        return fake(request)

    _use(monkeypatch, during_setup)
    _drain(sso_apps.after_install(first, True))
    assert fake.config["oauth"]["clientId"] == first.client_id


def test_an_immich_with_its_own_administrator_is_left_alone(tmp_path, monkeypatch):
    fake = FakeImmich(initialized=True)
    _use(monkeypatch, fake)
    plan, *_ = _install(tmp_path, "immich", 2283)
    events, _ = _drain(sso_apps.after_install(plan, True))
    assert "administrator Kiboto did not make" in events[-1]["sso"]["unfinished"][0]
    assert fake.config["oauth"]["clientSecret"] == "OLDSECRET"
    assert not [m for m, p, _ in fake.seen if m == "PUT"]


def test_an_installed_immich_with_its_own_administrator_is_refused_and_put_back(tmp_path, monkeypatch):
    fake = FakeImmich(initialized=True)
    _use(monkeypatch, fake)
    folder = tmp_path / "apps" / "immich"
    (folder / "data").mkdir(parents=True)
    info = {
        "Config": {"Image": "ghcr.io/immich-app/immich-server:release", "Env": ["DB_HOSTNAME=database"]},
        "HostConfig": {"Binds": [f"{folder}/data:/data"], "PortBindings": {"2283/tcp": [{"HostPort": "2283"}]}},
    }
    made = []

    def recreate(cid, env=None, binds=None, extra_hosts=None, **kw):
        made.append(env)
        info["Config"]["Env"], info["HostConfig"]["Binds"] = list(env), list(binds)
        info["HostConfig"]["ExtraHosts"] = extra_hosts
        return {}

    monkeypatch.setattr("backend.docker_client.request", lambda method, path, *a, **kw: (200, json.loads(json.dumps(info))))  # fmt: skip
    monkeypatch.setattr(container_mutator, "recreate_container", recreate)
    with pytest.raises(sso_apps.AppSsoError) as e:
        sso_apps.turn_on("immich", "nas.local")
    assert e.value.code == "app_admin" and e.value.status == 409
    assert info["Config"]["Env"] == ["DB_HOSTNAME=database"] and sso_apps.record("immich") is None
    assert not [c for c in sso_clients.all_clients() if c["app"] == "immich"]


def test_immich_that_never_answers_is_marked_unfinished(tmp_path, monkeypatch):
    _use(monkeypatch, FakeImmich(ready_after=10_000))
    plan, *_ = _install(tmp_path, "immich", 2283)
    events, _ = _drain(sso_apps.after_install(plan, True))
    assert events[-1]["sso"]["unfinished"] == ["Waiting for Immich"]
    assert any(e.get("message") == "Waiting for Immich..." for e in events)


def test_audiobookshelf_installed_with_it(tmp_path, monkeypatch):
    fake = FakeAbs()
    _use(monkeypatch, fake)
    plan, app, more, secrets_map, creds, app_dir = _install(tmp_path, "audiobookshelf", 13378)
    assert creds == {"user": "kiboto-admin", "password": secrets_map["admin_password"]}
    rec = sso_apps.record("audiobookshelf")
    client = sso_clients.get(rec["client_id"])
    assert "audiobookshelf://oauth" in client["redirect_uris"] and client["role_claim_list"] is True
    events, _ = _drain(sso_apps.after_install(plan, True))
    assert events[-1]["sso"]["unfinished"] == []
    s = fake.settings
    assert s["authActiveAuthMethods"] == ["local", "openid"] and s["authOpenIDMatchExistingBy"] is None
    assert s["authOpenIDClientSecret"] == secrets_map[sso_apps.SECRET_NAME] and s["authOpenIDGroupClaim"] == "abs_role"
    assert s["authOpenIDTokenURL"] == ISS + "/token" and s["authOpenIDJwksURL"].startswith(ISS)
    assert s["authOpenIDMobileRedirectURIs"] == ["audiobookshelf://oauth"]
    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {"Config": {"Env": []}, "HostConfig": {}})
    sso_apps.turn_off("audiobookshelf")
    assert s["authActiveAuthMethods"] == ["local"] and s["authOpenIDClientSecret"] is None
    assert s["authOpenIDMatchExistingBy"] == "email"  # as it was


@pytest.mark.parametrize("fault", ["500", "unavailable", "404"])
def test_disconnect_client_inspects_before_mutating_immich(tmp_path, monkeypatch, fault):
    from backend import docker_client

    fake = FakeImmich()
    _use(monkeypatch, fake)
    plan, *_ = _install(tmp_path, "immich", 2283)
    assert list(sso_apps.after_install(plan, True))[-1]["sso"]["unfinished"] == []
    connected = dict(fake.config["oauth"])
    client_id = plan.client_id
    fake.seen.clear()

    def inspect_req(method, path, **kw):
        if fault == "unavailable":
            raise docker_client.DockerUnavailable(503, "socket unreachable", path)
        return (404, {"message": "not found"}) if fault == "404" else (500, {"message": "daemon error"})

    monkeypatch.setattr("backend.docker_client.request", inspect_req)
    if fault == "404":
        sso_apps.disconnect_client(client_id, "admin")
        assert sso_clients.get(client_id) is None and sso_apps.record("immich") is None
    else:
        with pytest.raises(sso_apps.AppSsoError) as exc:
            sso_apps.disconnect_client(client_id, "admin")
        assert exc.value.code == "docker_unavailable" and exc.value.status == 503
        assert sso_clients.get(client_id) is not None and sso_apps.record("immich")["client_id"] == client_id
    assert fake.seen == [] and fake.config["oauth"] == connected


def test_an_app_gone_when_turned_off_still_loses_its_client(tmp_path, monkeypatch):
    _use(monkeypatch, FakeAbs())
    plan, *_ = _install(tmp_path, "audiobookshelf", 13378)
    _drain(sso_apps.after_install(plan, True))
    client_id = sso_apps.record("audiobookshelf")["client_id"]

    def gone(request):
        raise httpx.ConnectError("down")

    _use(monkeypatch, gone)
    monkeypatch.setattr(sso_apps, "_inspect", lambda name: {"Config": {"Env": []}, "HostConfig": {}})
    sso_apps.turn_off("audiobookshelf")
    assert sso_clients.get(client_id) is None


def test_abs_with_its_own_root_and_odd_answers(monkeypatch):
    fake = FakeAbs(init=True)
    _use(monkeypatch, fake)
    kept = {}
    gen = sso_app_api.connect("audiobookshelf", "abs", {"port": 1}, app_sso.sso_context(ISS, "c", "s", "http://a", False), {}, {}, kept.__setitem__)  # fmt: skip
    with pytest.raises(sso_app_api.AppApiError) as e:
        _drain(gen)
    assert e.value.code == "app_admin" and "admin_password" in kept

    def broken(request):
        return httpx.Response(200, text="not json") if request.url.path != "/healthcheck" else httpx.Response(200)

    _use(monkeypatch, broken)
    gen = sso_app_api.connect("audiobookshelf", "abs", {"port": 1}, app_sso.sso_context(ISS, "c", "s", "http://a", False), {"admin_password": "p"}, {}, kept.__setitem__)  # fmt: skip
    assert _drain(gen)[1] == ["Waiting for Audiobookshelf"]
    monkeypatch.setattr("backend.hardware.network.read_ip", lambda: (_ for _ in ()).throw(OSError()))
    assert sso_app_api.app_url({"port": 5}) == "http://127.0.0.1:5"


def test_refused_settings_and_missing_before(monkeypatch):
    fake = FakeImmich()

    def refuse_put(request):
        if request.method == "PUT":
            return httpx.Response(400)
        return fake(request)

    _use(monkeypatch, refuse_put)
    kept: dict = {}
    ctx = app_sso.sso_context(ISS, "c", "s", "http://a", False)
    with pytest.raises(sso_app_api.AppApiError) as e:
        _drain(sso_app_api.connect("immich", "immich", {"port": 1}, ctx, kept, {}, kept.__setitem__))
    assert e.value.code == "app_refused"
    assert json.loads(kept[sso_app_api.BEFORE])["clientSecret"] == "OLDSECRET"  # kept before writing
    _use(monkeypatch, fake)
    fake.config["oauth"] = {"enabled": True, "clientSecret": "NEW"}
    sso_app_api.disconnect("immich", "immich", {"port": 1}, dict(kept), kept.__setitem__)
    assert fake.config["oauth"]["clientSecret"] == "OLDSECRET" and kept[sso_app_api.BEFORE] == ""
    fake.config["oauth"] = {"enabled": True, "clientSecret": "NEW"}
    sso_app_api.disconnect(
        "immich", "immich", {"port": 1}, {"admin_password": kept["admin_password"]}, kept.__setitem__
    )
    assert fake.config["oauth"] == {"enabled": False, "clientSecret": ""}  # nothing kept: just turned off
    abs_ = FakeAbs()
    _use(monkeypatch, abs_)
    sso_app_api.disconnect("audiobookshelf", "abs", {"port": 1}, {"admin_password": "p"}, kept.__setitem__)
    abs_.root = {"username": "kiboto-admin", "password": "p"}
    sso_app_api.disconnect("audiobookshelf", "abs", {"port": 1}, {"admin_password": "p", "sso_settings_before": "{bad"}, kept.__setitem__)  # fmt: skip
    assert abs_.settings["authActiveAuthMethods"] == ["local"] and abs_.settings["authOpenIDClientID"] == ""


# --- each app's own role claim ---------------------------------------------------------------------


def _user(role):
    return {"id": 7, "username": "sam", "display_name": "Sam", "role_id": role, "status": "active"}


def test_role_claims_follow_the_kind_of_account(monkeypatch):
    immich = {"app": "immich", "roles": app_sso.catalog_block("immich")["roles"], "role_claim": "immich_role"}
    abs_ = {"app": "abs", **{k: app_sso.catalog_block("audiobookshelf")[k] for k in ("roles", "role_claim", "role_claim_list")}}  # fmt: skip
    roles = {"admin": "superadmin", "adult": "share_user", "kid": "kid", "guest": "guest"}
    monkeypatch.setattr(op, "email_claims", lambda u, c: {})
    assert op.claims_for(_user(roles["admin"]), immich, "openid")["immich_role"] == "admin"
    assert op.claims_for(_user(roles["kid"]), immich, "openid")["immich_role"] == "user"
    assert "immich_role" not in op.claims_for(_user(roles["guest"]), immich, "openid")
    assert op.claims_for(_user(roles["kid"]), abs_, "openid profile")["abs_role"] == ["guest"]
    assert op.claims_for(_user(roles["adult"]), abs_, "openid")["abs_role"] == ["user"]
    assert "abs_role" not in op.claims_for(_user(roles["admin"]), {"app": "x"}, "openid groups")
    monkeypatch.setattr("backend.signin_hours.account_allowed", lambda u: True)
    monkeypatch.setattr("backend.mfa_policy.account_needs_setup", lambda u: False)
    assert op.refusal(_user(roles["guest"]), immich) == "role"
    assert op.refusal(_user(roles["guest"]), abs_) == ""
    assert op.refusal(_user(roles["guest"]), {"app": "x"}) == ""


def test_the_refusal_page_says_why():
    from backend.api import sso_provider as api
    from backend.services import sso_words

    assert "why_role" in api._REASONS
    assert all("{app}" in sso_words.WORDS["why_role"][lang] for lang in sso_words.LANGS)
