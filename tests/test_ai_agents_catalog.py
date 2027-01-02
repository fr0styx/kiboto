"""AI agent apps in the catalog (Hermes Agent, Langflow, LibreChat): no power over the host,
their own folders only, secrets made by Kiboto in the form each app checks."""

import os

import pytest

from backend.services import app_catalog, catalog_trust
from backend.services.catalog_templates import CURATED_APP_CATALOG

AGENTS = ("hermes-agent", "langflow", "librechat")
APPS = {a["id"]: a for a in CURATED_APP_CATALOG if a["id"] in AGENTS}


class FakeDocker:
    def __init__(self):
        self.created = {}

    def __call__(self, method, path, body=None, timeout=15.0, headers=None):
        if method == "GET" and path.startswith("/images/"):
            return 200, {"Id": "cached-image"}
        if method == "GET" and path.startswith("/networks/"):
            return 404, {}
        if method == "POST" and path == "/networks/create":
            return 201, {"Id": "net1"}
        if method == "GET" and path.startswith("/containers/"):
            name = path.split("/")[2]
            if name not in self.created:
                return 404, {}
            health = {"Health": {"Status": "healthy"}} if self.created[name].get("Healthcheck") else {}
            return 200, {"State": {"Running": True, **health}}
        if method == "POST" and path.startswith("/containers/create"):
            name = path.split("name=")[1]
            self.created[name] = body
            return 201, {"Id": f"id-{name}"}
        return 204, {}


def _env(body):
    return dict(e.split("=", 1) for e in body["Env"])


def _deploy(app_id, tmp_path, monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(app_catalog, "_docker_request", fake)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **k: (True, None))
    monkeypatch.setattr(app_catalog, "_own_volumes", lambda app, app_dir: None)
    events = list(app_catalog.stream_deploy_catalog_app(app_id, storage_root=str(tmp_path), browser_host="192.0.2.5"))
    assert events[-1]["step"] == "success", events[-1]
    return fake


def test_all_three_are_in_the_ai_shelf_with_a_logo():
    assert set(APPS) == set(AGENTS)
    for app in APPS.values():
        assert app["category"] == "ai" and app["logo"].endswith(".png")
        assert "agent" in app["tags"]


@pytest.mark.parametrize("app_id", AGENTS)
def test_an_agent_gets_no_power_over_the_host(app_id):
    app = APPS[app_id]
    parts = [app, *(app.get("stack_services") or {}).values()]
    for part in parts:
        for key in ("privileged", "host_network", "network_mode", "cap_add", "devices", "pid", "security_opt"):
            assert not part.get(key), (app_id, key)
        # every folder is one of its own, made under its app folder: no host path, no Docker socket
        for target in (part.get("volumes") or {}).values():
            assert "docker.sock" not in target
        assert all(not k.startswith("/") and ".." not in k for k in (part.get("volumes") or {}))
    assert catalog_trust.privileges(app) == []
    assert not app.get("ask_env")  # model keys are typed in the app, never asked at install


@pytest.mark.parametrize("app_id", AGENTS)
def test_the_description_says_it_acts_on_what_it_is_given(app_id):
    text = APPS[app_id]["description"].lower()
    assert "key" in text and len(text) < 420


def test_new_secret_hex16_is_a_16_byte_hex_value():
    iv = app_catalog.new_secret("creds_iv_hex16")
    assert len(iv) == 32 and bytes.fromhex(iv)
    assert len(app_catalog.new_secret("creds_key_hex")) == 64


def test_librechat_gets_keys_of_the_right_length_and_its_own_address(tmp_path, monkeypatch):
    fake = _deploy("librechat", tmp_path, monkeypatch)
    assert set(fake.created) == {"librechat", "librechat_mongodb", "librechat_meilisearch"}
    env = _env(fake.created["librechat"])
    assert len(bytes.fromhex(env["CREDS_KEY"])) == 32 and len(bytes.fromhex(env["CREDS_IV"])) == 16
    assert env["JWT_SECRET"] != env["JWT_REFRESH_SECRET"]
    assert env["MEILI_MASTER_KEY"] == _env(fake.created["librechat_meilisearch"])["MEILI_MASTER_KEY"]
    assert env["DOMAIN_CLIENT"].startswith("http://192.0.2.5:")
    assert env["OPENAI_API_KEY"] == "user_provided"
    mongo = fake.created["librechat_mongodb"]
    assert mongo["Cmd"] == ["mongod", "--noauth"] and mongo["Healthcheck"]["Test"][0] == "CMD"
    assert "PortBindings" not in mongo["HostConfig"]  # the database is never published


def test_langflow_reaches_its_database_with_the_same_password(tmp_path, monkeypatch):
    fake = _deploy("langflow", tmp_path, monkeypatch)
    env, db = _env(fake.created["langflow"]), _env(fake.created["langflow_db"])
    assert env["LANGFLOW_DATABASE_URL"] == f"postgresql://langflow:{db['POSTGRES_PASSWORD']}@db:5432/langflow"
    assert env["LANGFLOW_AUTO_LOGIN"] == "false" and len(env["LANGFLOW_SUPERUSER_PASSWORD"]) >= 24
    assert fake.created["langflow_db"]["Healthcheck"]["Test"][1].startswith("pg_isready")


def test_hermes_gets_its_web_app_config_and_a_sign_in(tmp_path, monkeypatch):
    fake = _deploy("hermes-agent", tmp_path, monkeypatch)
    with open(os.path.join(tmp_path, "hermes-agent", "data", "config.yaml")) as f:
        config = f.read()
    assert "enabled: true" in config and "host: 0.0.0.0" in config and "port: 9120" in config
    env = _env(fake.created["hermes-agent"])
    assert env["HERMES_DASHBOARD_BASIC_AUTH_USERNAME"] == "admin"
    assert len(env["HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"]) >= 24
    assert fake.created["hermes-agent"]["Cmd"] == ["gateway", "run"]
