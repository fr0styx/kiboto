"""Sure (personal finance) in the catalog: web app, background worker, PostgreSQL and Redis, with the
install waiting for the database's health check the way Compose's `service_healthy` does."""

import json
import os

import pytest

from backend.services import app_catalog
from backend.services.catalog_templates import CURATED_APP_CATALOG


class FakeDocker:
    """Docker API double: companions with a health check start as "starting" and turn healthy on
    the second look, as a database does once it accepts connections."""

    def __init__(self, health_after=1, end_state="healthy"):
        self.created = {}
        self.looks = {}
        self.health_after = health_after
        self.end_state = end_state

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
            state = {"Running": True}
            if self.created[name].get("Healthcheck"):
                n = self.looks[name] = self.looks.get(name, 0) + 1
                state["Health"] = {"Status": self.end_state if n > self.health_after else "starting"}
            return 200, {"State": state}
        if method == "POST" and path.startswith("/containers/create"):
            name = path.split("name=")[1]
            self.created[name] = body
            return 201, {"Id": f"id-{name}"}
        return 204, {}


def _env(body):
    return dict(e.split("=", 1) for e in body["Env"])


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(app_catalog.time, "sleep", lambda s: None)


def test_template_follows_the_upstream_compose_without_its_extras():
    app = next(a for a in CURATED_APP_CATALOG if a["id"] == "sure")
    assert app["image"] == "ghcr.io/we-promise/sure:stable" and app["default_port"] == 3000
    assert app["category"] == "productivity" and app["logo"].endswith("/png/sure.png")
    assert app["volume_owner"] == "1000:1000"  # the image runs as rails (1000)
    svc = app["stack_services"]
    assert set(svc) == {"worker", "db", "redis"}
    assert svc["worker"]["image"] == app["image"] and svc["worker"]["command"] == ["bundle", "exec", "sidekiq"]
    assert svc["worker"]["env"] == app["env"]
    assert svc["worker"]["app_volumes"] == {"storage": "/rails/storage"} == app["volumes"]
    assert svc["db"]["image"] == "postgres:18" and svc["db"]["volumes"] == {"pgdata": "/var/lib/postgresql"}
    env = app["env"]
    assert env["SELF_HOSTED"] == "true" and env["RAILS_FORCE_SSL"] == env["RAILS_ASSUME_SSL"] == "false"
    assert env["SECRET_KEY_BASE"] == "{{secret:secret_key_base_hex}}"
    assert env["POSTGRES_PASSWORD"] == svc["db"]["env"]["POSTGRES_PASSWORD"] == "{{secret:db_password}}"
    assert not any(k.startswith(("OPENAI", "AI_", "LLM")) for k in env)  # AI stays off until set up in it
    assert "dns" not in app and all("dns" not in s for s in svc.values())
    assert "sso" not in app  # it links sign-ins by e-mail; see the catalog_sso rules


def test_install_starts_the_stack_and_waits_for_the_database(tmp_path, monkeypatch, no_sleep):
    fake = FakeDocker()
    monkeypatch.setattr(app_catalog, "_docker_request", fake)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **k: (True, None))
    monkeypatch.setattr(app_catalog, "_own_volumes", lambda app, app_dir: None)
    events = list(app_catalog.stream_deploy_catalog_app("sure", storage_root=str(tmp_path)))
    assert events[-1]["step"] == "success", events[-1]
    assert set(fake.created) == {"sure", "sure_worker", "sure_db", "sure_redis"}
    web, worker, db = fake.created["sure"], fake.created["sure_worker"], fake.created["sure_db"]
    # the worker runs the same image on the same uploads folder as the app
    storage = os.path.join(tmp_path, "sure", "storage")
    assert f"{storage}:/rails/storage:rw" in web["HostConfig"]["Binds"]
    assert worker["HostConfig"]["Binds"] == [f"{storage}:/rails/storage:rw"]
    assert worker["Cmd"] == ["bundle", "exec", "sidekiq"]
    # one secret key and one database password for all three, made once and kept
    key, pw = _env(web)["SECRET_KEY_BASE"], _env(web)["POSTGRES_PASSWORD"]
    assert len(key) == 64 and int(key, 16) >= 0 and "{{" not in pw
    assert _env(worker)["SECRET_KEY_BASE"] == key and _env(worker)["POSTGRES_PASSWORD"] == pw
    assert _env(db)["POSTGRES_PASSWORD"] == pw
    with open(os.path.join(tmp_path, "sure", ".kiboto-secrets.json")) as f:
        assert json.load(f)["secret_key_base_hex"] == key
    # Docker's health check, in nanoseconds; the install looked until both were healthy
    assert db["Healthcheck"] == {
        "Test": ["CMD-SHELL", "pg_isready -U sure -d sure"],
        "Interval": 5_000_000_000,
        "Timeout": 5_000_000_000,
        "Retries": 5,
    }
    assert fake.looks["sure_db"] >= 2 and fake.looks["sure_redis"] >= 2
    assert "Healthcheck" not in worker
    assert any("Waiting for db" in (e.get("message") or "") for e in events)
    # the compose file kept beside it says the same
    with open(os.path.join(tmp_path, "sure", "docker-compose.yml")) as f:
        compose = f.read()
    assert 'command: ["bundle", "exec", "sidekiq"]' in compose
    assert f"{tmp_path}/sure/storage:/rails/storage" in compose
    assert 'test: ["CMD-SHELL", "pg_isready -U sure -d sure"]' in compose
    # a reinstall keeps the key: the data it encrypted stays readable
    fake2 = FakeDocker()
    monkeypatch.setattr(app_catalog, "_docker_request", fake2)
    list(app_catalog.stream_deploy_catalog_app("sure", storage_root=str(tmp_path), replace_existing=True))
    assert _env(fake2.created["sure"])["SECRET_KEY_BASE"] == key


def test_a_database_that_never_gets_ready_does_not_stop_the_install(tmp_path, monkeypatch, no_sleep):
    fake = FakeDocker(health_after=10**6)
    monkeypatch.setattr(app_catalog, "_docker_request", fake)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **k: (True, None))
    monkeypatch.setattr(app_catalog, "_own_volumes", lambda app, app_dir: None)
    monkeypatch.setattr(app_catalog, "COMPANION_READY_SECONDS", 0)
    events = list(app_catalog.stream_deploy_catalog_app("sure", storage_root=str(tmp_path)))
    assert events[-1]["step"] == "success", events[-1]  # it starts anyway; Docker restarts it until it connects
    assert "sure" in fake.created


@pytest.mark.parametrize(
    "answer, ready",
    [
        ((200, {"State": {"Running": True}}), True),  # no health check: nothing to wait for
        ((200, {"State": {"Running": True, "Health": {"Status": "healthy"}}}), True),
        ((200, {"State": {"Running": True, "Health": {"Status": "unhealthy"}}}), False),
        ((200, {"State": {"Running": False, "Health": {"Status": "starting"}}}), False),  # it stopped
        ((404, {}), False),
    ],
)
def test_wait_healthy(monkeypatch, answer, ready):
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a, **k: answer)
    assert app_catalog._wait_healthy("x", 5) is ready


def test_wait_healthy_gives_up_after_its_time(monkeypatch, no_sleep):
    clock = iter(range(0, 1000, 10))
    monkeypatch.setattr(app_catalog.time, "monotonic", lambda: next(clock))
    starting = (200, {"State": {"Running": True, "Health": {"Status": "starting"}}})
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a, **k: starting)
    assert app_catalog._wait_healthy("x", 30) is False


def test_a_companion_shares_only_the_apps_own_folders(tmp_path):
    app = {"volumes": {"storage": "/data"}}
    s_def = {"app_volumes": {"storage": "/rails/storage", "../etc": "/etc", "other": "/o"}}
    assert app_catalog._shared_app_binds(app, s_def, str(tmp_path)) == [f"{tmp_path}/storage:/rails/storage:rw"]
    assert not os.path.exists(tmp_path / "other")
    # the compose file, which a request may add companions to, follows the same rule
    compose, lines = {"services": {}}, []
    extra = {"w": s_def}
    app_catalog._compose_with_companions(compose, extra, "/r", "app", lines, app["volumes"])
    assert compose["services"]["w"]["volumes"] == ["/r/app/storage:/rails/storage"]
    assert extra["w"] is s_def and "volumes" not in s_def  # the template itself is untouched


def test_docker_healthcheck_takes_seconds_and_leaves_out_what_is_not_set():
    out = app_catalog._docker_healthcheck({"test": ["CMD", "redis-cli", "ping"], "start_period": 30})
    assert out == {"Test": ["CMD", "redis-cli", "ping"], "StartPeriod": 30_000_000_000}
