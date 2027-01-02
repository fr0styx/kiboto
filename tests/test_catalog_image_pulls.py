"""Catalog installs and companion pulls require Docker's complete reply and a local image."""

import io
from unittest.mock import Mock

import pytest

from backend.services import app_catalog
from tests.test_set07_replace_keeps_the_old_app import NAME, Docker, _install

IMAGE = "registry.example:5000/team/db:1@sha256:" + "a" * 64
COMPLETE = b'{"status":"Status: Downloaded newer image for registry.example:5000/team/db:1"}\n'
CACHED = b'{"status":"Status: Image is up to date for registry.example:5000/team/db:1"}\n'
LOCAL = (200, {"Id": "sha256:" + "b" * 64})


class PullDocker(Docker):
    def __init__(self, monkeypatch, stream, after, status=200):
        super().__init__()
        self.after = after
        response = io.BytesIO(stream)
        self.conn = Mock()
        self.conn.getresponse.return_value = Mock(status=status, readline=response.readline, read=response.read)
        monkeypatch.setattr(app_catalog, "UnixHTTPConnection", lambda *a, **kw: self.conn)
        monkeypatch.setattr(app_catalog, "docker_sock", lambda: __file__)
        monkeypatch.setattr(app_catalog, "_docker_request", self)

    def __call__(self, method, path, *args, **kwargs):
        if path.startswith("/images/"):
            self.calls.append(f"{method} {path}")
            return self.after if self.conn.request.called else (404, {})
        if path.startswith("/networks/"):
            return 200, {}
        return super().__call__(method, path, *args, **kwargs)


@pytest.mark.parametrize("main", [True, False])
@pytest.mark.parametrize(
    "stream, after",
    [
        (b"", LOCAL),
        (b'{"status":"Status: Image is up to date for "}\n', LOCAL),
        (COMPLETE + b"{}\n", LOCAL),
        (b'{"status":"Pull complete","id":"layer"}\n', LOCAL),
        (b'{"errorDetail":{"message":"private error"}}\n' + COMPLETE, LOCAL),
        (COMPLETE + b'{"error":"private error"}\n', LOCAL),
        (b"not json\n" + COMPLETE, LOCAL),
        (COMPLETE + b'{"status":', LOCAL),
        (b"[]\n" + COMPLETE, LOCAL),
        (COMPLETE, (404, {})),
        (COMPLETE, (200, {})),
        (CACHED, (200, {"Id": " "})),
        (CACHED, (200, [])),
    ],
)
def test_unconfirmed_image_never_replaces_an_app_or_dependency(tmp_path, monkeypatch, main, stream, after):
    docker = PullDocker(monkeypatch, stream, after)
    if main:
        events = _install(docker, tmp_path)
        assert events[-1]["step"] == "error" and events[-1]["done"]
        assert not any(e.get("text", {}).get("msg_key") == "install.pulled" for e in events)
    else:
        app = {"stack_services": {"db": {"image": IMAGE}}}
        events = list(app_catalog._deploy_companions(app, NAME, str(tmp_path), {}, True))
        assert "error" in events[-1]
    assert "private error" not in str(events)
    assert not any(docker.asked(action) for action in ("DELETE", "/stop", "/rename", "/containers/create"))
    docker.conn.close.assert_called_once()


@pytest.mark.parametrize("complete", [COMPLETE, CACHED])
def test_companion_is_pulled_by_digest_and_verified_by_exact_reference(monkeypatch, complete):
    docker = PullDocker(monkeypatch, complete, LOCAL)
    assert app_catalog.pull_image_blocking(IMAGE) == (True, "")
    assert docker.asked("/images/") == [f"GET /images/{IMAGE}/json"] * 2
    assert "fromImage=registry.example%3A5000/team/db&tag=sha256%3A" + "a" * 64 in docker.conn.request.call_args.args[1]
    docker.conn.close.assert_called_once()


def test_verified_image_precedes_replacement(tmp_path, monkeypatch):
    progress = b'{"status":"Downloading","id":"one","progressDetail":{"current":45,"total":90}}\n'
    docker = PullDocker(monkeypatch, progress + COMPLETE, LOCAL)
    clock = Mock(wraps=app_catalog.time)
    clock.monotonic.side_effect = iter([0, 1, 2])
    monkeypatch.setattr(app_catalog, "time", clock)
    events = _install(docker, tmp_path)
    assert events[-1]["step"] == "success"
    assert any(e.get("text", {}).get("msg_key") == "install.pulled" for e in events)
    assert any(e["percent"] == 51 and "Downloading" in e["message"] for e in events)
    first, second = docker.asked("/images/")
    verified = docker.calls.index(second, docker.calls.index(first) + 1)
    assert first == second and verified < docker.calls.index(docker.asked("/stop")[0])


def test_only_a_real_cached_image_can_skip_the_pull(monkeypatch):
    docker = PullDocker(monkeypatch, b"", LOCAL)
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a: LOCAL)
    assert app_catalog.pull_image_blocking(IMAGE) == (True, "")
    docker.conn.request.assert_not_called()
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a: (200, {}))
    assert not app_catalog.pull_image_blocking(IMAGE)[0]


def test_http_failure_never_reports_registry_details(monkeypatch):
    docker = PullDocker(monkeypatch, b"private error", LOCAL, status=403)
    ok, detail = app_catalog.pull_image_blocking(IMAGE)
    assert not ok and "403" in detail and "private error" not in detail
    docker.conn.close.assert_called_once()


def test_unreachable_cache_returns_an_install_error(tmp_path):
    docker = Docker()

    def unavailable(method, path, **kw):
        if path.startswith("/images/"):
            raise RuntimeError("Docker unavailable")
        return docker(method, path, **kw)

    events = _install(unavailable, tmp_path)
    assert events[-1]["step"] == "error" and not docker.asked("/stop")


@pytest.mark.parametrize("failed", [2, 3])
@pytest.mark.parametrize("replace", [True, False])
def test_later_immich_image_failure_leaves_every_container_alone(monkeypatch, tmp_path, failed, replace):
    from tests.test_m3_immich_stack import FakeDocker

    compose = tmp_path / "immich" / "docker-compose.yml"
    if replace:
        compose.parent.mkdir()
        compose.write_text("existing configuration")
    docker = FakeDocker()
    actions, pulls = [], []

    def request(method, path, **kw):
        if method != "GET":
            actions.append((method, path))
        if replace and method == "GET" and path.startswith("/containers/immich_"):
            return 200, {"State": {"Running": True}}
        return docker(method, path, **kw)

    def pull(image):
        pulls.append(image)
        return len(pulls) != failed, "Could not verify the downloaded image"

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    monkeypatch.setattr(app_catalog, "_pull_image_blocking", pull)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    events = list(app_catalog.stream_deploy_catalog_app("immich", storage_root=str(tmp_path), replace_existing=replace))
    assert events[-1]["step"] == "error" and len(pulls) == failed
    assert actions == [] and not docker.created
    if replace:
        assert compose.read_text() == "existing configuration"
    else:
        assert not compose.exists()


def test_all_generated_credentials_are_saved_before_the_first_dependency(monkeypatch, tmp_path):
    from tests.test_m3_immich_stack import FakeDocker

    docker = FakeDocker()
    app = {
        "env": {"APP_KEY": "{{secret:main_key}}"},
        "stack_services": {
            "db": {"image": "db:1", "env": {"PASSWORD": "{{secret:db_password}}"}},
            "worker": {"image": "worker:1", "env": {"KEY": "{{secret:worker_key}}"}},
        },
    }
    saved = []

    def request(method, path, **kw):
        if method == "POST" and path.startswith("/containers/create"):
            saved.append(app_catalog._stack_secrets(str(tmp_path)))
            if len(saved) == 2:
                return 500, {}
        return docker(method, path, **kw)

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    events = list(app_catalog._deploy_companions(app, NAME, str(tmp_path), {}, False))
    assert "error" in events[-1]
    assert set(saved[0]) == {"db_password", "worker_key", "main_key"}
    assert saved[0] == saved[1] == app_catalog._stack_secrets(str(tmp_path))
    assert docker.created[NAME + "_db"]["Env"] == ["PASSWORD=" + saved[0]["db_password"]]


def test_credential_write_failure_prevents_any_stack_mutation(monkeypatch, tmp_path):
    app = {"stack_services": {"db": {"image": "db:1", "env": {"PASSWORD": "{{secret:password}}"}}}}
    docker = Mock(return_value=LOCAL)
    monkeypatch.setattr(app_catalog, "_docker_request", docker)
    monkeypatch.setattr(app_catalog, "_save_stack_secrets", Mock(side_effect=OSError("no space")))
    events = list(app_catalog._deploy_companions(app, NAME, str(tmp_path), {}, True))
    assert "error" in events[-1] and all(call.args[0] == "GET" for call in docker.call_args_list)


@pytest.mark.parametrize("old", ["not json", "[]", '{"password": null}'])
def test_invalid_saved_credentials_are_not_replaced(tmp_path, monkeypatch, old):
    from tests.test_m3_immich_stack import FakeDocker

    path = tmp_path / "immich" / app_catalog.APP_MADE_FILE
    path.parent.mkdir()
    path.write_text(old)
    docker = FakeDocker()
    monkeypatch.setattr(app_catalog, "_docker_request", docker)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    events = list(app_catalog.stream_deploy_catalog_app("immich", storage_root=str(tmp_path)))
    assert events[-1]["error"] == "Credentials unavailable"
    assert not docker.created and path.read_text() == old


@pytest.mark.parametrize("app_id", ["immich", NAME])
@pytest.mark.parametrize("failure", ["credentials", "compose"])
def test_install_file_failure_preserves_existing_compose_and_all_containers(monkeypatch, tmp_path, app_id, failure):
    from tests.test_m3_immich_stack import FakeDocker

    compose = tmp_path / app_id / "docker-compose.yml"
    compose.parent.mkdir()
    compose.write_text("working compose")
    docker = FakeDocker()
    calls = []

    def request(method, path, **kw):
        calls.append(method)
        return docker(method, path, **kw)

    def fail(*args, **kw):
        assert compose.read_text() == "working compose"
        raise OSError("full")

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    if failure == "credentials":
        monkeypatch.setattr(app_catalog, "_save_stack_secrets", fail)
    else:
        monkeypatch.setattr("backend.fsutil.atomic_write_text", fail)
    events = list(app_catalog.stream_deploy_catalog_app(app_id, storage_root=str(tmp_path), replace_existing=True))
    assert events[-1]["step"] == "error" and compose.read_text() == "working compose"
    assert set(calls) == {"GET"}


def test_compose_is_staged_once_with_persisted_secrets_and_published_after_start(tmp_path, monkeypatch):
    from backend import fsutil
    from tests.test_m3_immich_stack import FakeDocker

    compose = tmp_path / "immich" / "docker-compose.yml"
    compose.parent.mkdir()
    compose.write_text("working compose")
    docker = FakeDocker()
    writes = []
    write = fsutil.atomic_write_text

    def publish(path, text, mode):
        assert compose.read_text() == "working compose"
        assert app_catalog._stack_secrets(str(compose.parent))["db_password"] in text
        assert "{{secret:" not in text and mode == 0o600
        writes.append(text)
        write(path, text, mode)

    def request(method, path, **kw):
        if method != "GET":
            assert len(writes) == 1 and compose.read_text() == "working compose"
        elif path == "/containers/id-immich/json":
            path = "/containers/immich/json"  # FakeDocker indexes containers by name
        return docker(method, path, **kw)

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    monkeypatch.setattr(fsutil, "atomic_write_text", publish)
    events = list(app_catalog.stream_deploy_catalog_app("immich", storage_root=str(tmp_path), replace_existing=True))
    assert events[-1]["step"] == "success" and events[-1]["is_running"]
    assert writes == [compose.read_text()]
    assert compose.stat().st_mode & 0o777 == 0o600


def test_sign_in_credentials_must_also_be_saved_before_compose_or_the_first_dependency(tmp_path, monkeypatch):
    from tests.test_m3_immich_stack import FakeDocker

    compose = tmp_path / "immich" / "docker-compose.yml"
    compose.parent.mkdir()
    compose.write_text("working compose")
    docker = FakeDocker()

    def sso(app, app_dir, name, port, secrets):
        secrets["client_secret"] = "generated"
        return {"env": {"CLIENT": "{{secret:client_secret}}"}}

    def save(app_dir, secrets):
        if "client_secret" in secrets:
            raise OSError("full")

    monkeypatch.setattr(app_catalog, "_docker_request", docker)
    monkeypatch.setattr(app_catalog, "_save_stack_secrets", save)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    events = list(
        app_catalog.stream_deploy_catalog_app("immich", storage_root=str(tmp_path), replace_existing=True, sso=sso)
    )
    assert events[-1]["step"] == "error" and compose.read_text() == "working compose"
    assert not docker.created and not docker.networks


@pytest.mark.parametrize("failure", ["network", "companion", "cancel"])
def test_dependency_failure_or_cancellation_leaves_prior_compose_untouched(tmp_path, monkeypatch, failure):
    from tests.test_m3_immich_stack import FakeDocker

    compose = tmp_path / "immich" / "docker-compose.yml"
    compose.parent.mkdir()
    compose.write_text("working compose")
    docker = FakeDocker()

    def request(method, path, **kw):
        if failure == "network" and path == "/networks/create":
            return 500, {}
        if failure == "companion" and path.startswith("/containers/create"):
            return 500, {}
        return docker(method, path, **kw)

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    monkeypatch.setattr(app_catalog, "check_port_available_detailed", lambda *a, **kw: (True, None))
    stream = app_catalog.stream_deploy_catalog_app("immich", storage_root=str(tmp_path), replace_existing=True)
    if failure == "cancel":
        next(e for e in stream if e.get("step") == "create")
        stream.close()
    else:
        assert list(stream)[-1]["step"] == "error"
    assert compose.read_text() == "working compose"
    assert not list(compose.parent.glob(".kiboto-install-*"))
