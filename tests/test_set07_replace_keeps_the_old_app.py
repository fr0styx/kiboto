"""SET-07: "Replace" on install took the old app away before the new one was downloaded. A failed
download, create or start left no app at all."""

from unittest.mock import patch

import pytest

from backend import fsutil
from backend.services import app_catalog

NAME = "uptime-kuma"
ASIDE = NAME + app_catalog.ASIDE_SUFFIX


@pytest.fixture
def prior_compose(tmp_path):
    path = tmp_path / NAME / "docker-compose.yml"
    path.parent.mkdir()
    path.write_bytes(b"working configuration\r\n")
    return path


class Docker:
    """A stand-in that remembers what was asked, in order."""

    def __init__(self, image_present=True, create=201, start=204, runs=True, rename=204):
        self.calls = []
        self.image_present, self.create, self.start, self.runs, self.rename = image_present, create, start, runs, rename

    def __call__(self, method, path, *args, **kwargs):
        self.calls.append(f"{method} {path}")
        if path.startswith(f"/containers/{ASIDE}/json"):
            return 404, {}
        if path.startswith(f"/containers/{NAME}/json"):
            return 200, {"Id": "old123456789", "State": {"Running": True}}
        if path.startswith("/images/"):
            return (200, {"Id": "cached-image"}) if self.image_present else (404, {})
        if "/rename" in path:
            return self.rename, {}
        if path.startswith("/containers/create"):
            return self.create, ({"Id": "new123456789abc"} if self.create == 201 else {"message": "no space"})
        if path.endswith("/start"):
            return (self.start, {}) if "new123456789abc" in path else (204, {})
        if path.startswith("/containers/new123456789abc/json"):
            return 200, {"State": {"Running": self.runs}}
        return 204, {}

    def asked(self, text):
        return [c for c in self.calls if text in c]


def _install(docker, tmp_path, **kw):
    with (
        patch.object(app_catalog, "_docker_request", side_effect=docker),
        patch.object(app_catalog, "check_port_available_detailed", return_value=(False, f"container '{NAME}'")),
        patch.object(app_catalog.time, "sleep"),
    ):
        return list(
            app_catalog.stream_deploy_catalog_app(
                NAME, host_port=3001, storage_root=str(tmp_path), container_name=NAME, replace_existing=True, **kw
            )
        )


def test_a_download_that_fails_leaves_the_old_app_untouched(tmp_path):
    docker = Docker(image_present=False)
    with (
        patch.object(app_catalog.os.path, "exists", side_effect=lambda p: not str(p).endswith("docker.sock")),
        # which folders are Kiboto's own is remembered: found with every file "there", it was wrong for later tests
        patch.object(fsutil, "_PROTECTED", None),
    ):
        events = _install(docker, tmp_path)
    assert events[-1]["step"] == "error"
    assert not docker.asked("DELETE"), docker.calls
    assert not docker.asked("/stop"), docker.calls
    assert not docker.asked("/rename"), docker.calls


def test_the_old_app_is_set_aside_after_the_download_and_removed_once_the_new_one_runs(tmp_path):
    docker = Docker()
    events = _install(docker, tmp_path)
    assert events[-1]["step"] == "success", events[-1]
    order = docker.calls
    image, rename = order.index(docker.asked("/images/")[0]), order.index(docker.asked("/rename")[0])
    create, gone = (
        order.index(docker.asked("/containers/create")[0]),
        order.index(docker.asked(f"DELETE /containers/{ASIDE}")[0]),
    )
    start = order.index("POST /containers/new123456789abc/start")
    assert image < rename < create < start < gone, order
    assert not docker.asked(f"DELETE /containers/{NAME}?"), order


@pytest.mark.parametrize("fault", [{"create": 500}, {"start": 500}, {"runs": False}])
def test_the_old_app_comes_back_when_the_new_one_does_not_start(prior_compose, tmp_path, fault):
    docker = Docker(**fault)
    events = _install(docker, tmp_path)
    assert events[-1]["step"] == "error"
    assert "previous app is back" in events[-1]["message"]
    assert f"POST /containers/{ASIDE}/rename?name={NAME}" in docker.calls
    assert docker.calls[-1] == f"POST /containers/{NAME}/start"
    assert not docker.asked(f"DELETE /containers/{ASIDE}"), docker.calls
    if "create" not in fault:
        assert docker.asked("DELETE /containers/new123456789abc"), docker.calls
    assert prior_compose.read_bytes() == b"working configuration\r\n"


@pytest.mark.parametrize("aside_status", [200, 500])
def test_an_existing_or_unknown_spare_name_leaves_both_apps_alone(prior_compose, tmp_path, aside_status):
    docker = Docker()

    def respond(method, path, *args, **kwargs):
        if path == f"/containers/{ASIDE}/json":
            return aside_status, {"Id": "previous"}
        return docker(method, path, *args, **kwargs)

    last = _install(respond, tmp_path)[-1]
    assert last["step"] == "error"
    assert not any(docker.asked(action) for action in ("DELETE", "/stop", "/rename", "/containers/create"))
    assert prior_compose.read_bytes() == b"working configuration\r\n"


def test_an_app_docker_will_not_rename_is_started_again_and_nothing_is_created(prior_compose, tmp_path):
    docker = Docker(rename=409)
    events = _install(docker, tmp_path)
    assert events[-1]["step"] == "error"
    assert not docker.asked("/containers/create"), docker.calls
    assert docker.calls[-1] == f"POST /containers/{NAME}/start"
    assert prior_compose.read_bytes() == b"working configuration\r\n"


def test_closing_the_window_between_create_and_start_brings_the_old_app_back(prior_compose, tmp_path):
    docker = Docker()
    with (
        patch.object(app_catalog, "_docker_request", side_effect=docker),
        patch.object(app_catalog, "check_port_available_detailed", return_value=(False, f"container '{NAME}'")),
        patch.object(app_catalog.time, "sleep"),
    ):
        stream = app_catalog.stream_deploy_catalog_app(
            NAME, host_port=3001, storage_root=str(tmp_path), container_name=NAME, replace_existing=True
        )
        for ev in stream:
            if ev.get("step") == "create" and ev.get("percent") == 88:
                break
        stream.close()
    assert docker.asked("DELETE /containers/new123456789abc"), docker.calls
    assert f"POST /containers/{ASIDE}/rename?name={NAME}" in docker.calls
    assert not docker.asked(f"DELETE /containers/{ASIDE}"), docker.calls
    assert prior_compose.read_bytes() == b"working configuration\r\n"


@pytest.mark.parametrize("runs", [False, True])
def test_a_fresh_install_only_reports_a_confirmed_start(prior_compose, tmp_path, runs):
    docker = Docker(runs=runs)

    def fresh(method, path, *args, **kwargs):
        if path.startswith(f"/containers/{NAME}/json"):
            return 404, {}
        return docker(method, path, *args, **kwargs)

    with (
        patch.object(app_catalog, "_docker_request", side_effect=fresh),
        patch.object(app_catalog, "check_port_available_detailed", return_value=(True, "")),
        patch.object(app_catalog.time, "sleep"),
    ):
        last = list(app_catalog.stream_deploy_catalog_app(NAME, host_port=3001, storage_root=str(tmp_path)))[-1]
    assert last["step"] == "success", last
    assert last["is_running"] is runs
    assert last["text"]["msg_key"] == ("install.done" if runs else "install.unverified")
    assert ("running" in last["message"]) is runs
    assert (prior_compose.read_bytes() != b"working configuration\r\n") is runs


@pytest.mark.parametrize(
    "inspect",
    [
        (500, {}),
        (404, None),
        (200, []),
        (200, {"State": {"Running": "false"}}),
        (200, {"State": {"Running": True, "Restarting": True}}),
        (200, {"State": {"Running": True, "Status": "restarting"}}),
        (200, {"State": {"Running": True, "Status": "running"}, "RestartCount": 1}),
        (200, {"State": {"Running": True, "Paused": True}}),
    ],
)
@pytest.mark.parametrize("restore", [True, False])
def test_no_replacement_without_a_confirmed_start(prior_compose, tmp_path, inspect, restore):
    docker = Docker()

    def respond(method, path, *args, **kwargs):
        if path == "/containers/new123456789abc/json":
            return inspect
        if not restore and path == f"/containers/{ASIDE}/rename?name={NAME}":
            return 409, {}
        return docker(method, path, *args, **kwargs)

    last = _install(respond, tmp_path)[-1]
    assert last["step"] == "error"
    assert last["text"]["msg_key"] == ("install.reverted" if restore else "install.check_previous")
    assert not docker.asked(f"DELETE /containers/{ASIDE}")
    assert docker.asked("DELETE /containers/new123456789abc?force=true&v=false")
    assert bool(docker.asked(f"POST /containers/{NAME}/start")) is restore
    assert prior_compose.read_bytes() == b"working configuration\r\n"


def test_refused_password_preserves_compose(prior_compose, tmp_path, monkeypatch):
    docker = Docker()
    refusal = app_catalog._err("No permission", "Password refused")
    monkeypatch.setattr(app_catalog, "_password_refusal", lambda *a: refusal)
    assert _install(docker, tmp_path)[-1]["step"] == "error"
    assert prior_compose.read_bytes() == b"working configuration\r\n"
    assert not docker.asked("/stop")


def test_compose_publication_failure_rolls_back_before_retiring_old_container(prior_compose, tmp_path, monkeypatch):
    docker = Docker()
    replace = app_catalog.os.replace

    def fail_publish(source, target):
        if str(target) == str(prior_compose):
            raise OSError("read only")
        return replace(source, target)

    monkeypatch.setattr(app_catalog.os, "replace", fail_publish)
    assert _install(docker, tmp_path)[-1]["step"] == "error"
    assert prior_compose.read_bytes() == b"working configuration\r\n"
    assert docker.asked("DELETE /containers/new123456789abc")
    assert not docker.asked(f"DELETE /containers/{ASIDE}")
    assert docker.calls[-1] == f"POST /containers/{NAME}/start"
