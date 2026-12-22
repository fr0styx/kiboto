"""App updates (re-audit, 3 Dec 2026).

- An app that needs an administrator's password (full control of the machine on Kiboto OS) made
  the daily run stop, killed a whole-app update's thread (job "running" for ever, parts left on
  their new versions) and gave the Update button a bare 500.
- An update copied the old image's own settings (PATH, entrypoint) into the new version and left
  Compose's healthcheck behind; volumes Docker made for the image's VOLUMEs came back empty.
- Two updates of one app at the same time stopped and renamed the same containers."""

import threading

import pytest

from backend.services import app_updates as au
from backend.services import container_mutator as cm
from backend.services import docker_updates, elevation_password, whole_app
from tests.test_e2e3_app_updates import LISTED, _daily


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(au, "ANNOUNCED_FILE", str(tmp_path / "announced.json"))
    return tmp_path


def test_daily_skips_an_app_that_needs_an_admin_and_tells_it_instead(files, monkeypatch):
    entries = {
        "kuma": {"name": "kuma", "has_update": True, "update_policy": "auto", "remote_digest": "sha:k"},
        "quiet": {"name": "quiet", "has_update": True, "update_policy": "auto", "remote_digest": "sha:q"},
    }
    sent, installed = _daily(monkeypatch, entries, LISTED)

    def install(app, stack, parts):
        if app == "kuma":
            raise elevation_password.PasswordNeeded(["privileged"])
        installed.append(app)

    monkeypatch.setattr(au, "_install", install)
    res = au.daily()
    # the run went on past kuma, which waits for an admin's password
    assert res == {"installed": ["quiet"], "told": ["kuma"], "waiting_password": ["kuma"]}
    assert sent and "kuma" in sent[0]["message"]
    assert (files / "announced.json").exists()


def test_a_whole_app_update_needing_an_admin_ends_and_goes_back(monkeypatch, tmp_path):
    from backend.services import app_backup, app_way_back
    from backend.services.jobs import job_manager

    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(tmp_path / "wb.json"))
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-db-1", "shop-web-1"])
    monkeypatch.setattr(
        app_backup, "create_stack_backup", lambda stack, reason="", data_only=False, **_kw: {"id": "abk_shop_1"}
    )

    monkeypatch.setattr(
        "backend.services.safe_update.inspect", lambda n: {"Id": n, "Name": "/" + n, "Config": {"Image": "test:1"}}
    )
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **k: True)
    monkeypatch.setattr(docker_updates, "_pulled_id", lambda img: "downloaded")

    def update(name, keep_backup=False, **kw):
        if name == "shop-web-1":
            raise elevation_password.PasswordNeeded(["the Docker socket"])
        return {"target_name": name, "old_id": f"old-{name}", "new_id": f"new-{name}"}

    monkeypatch.setattr(docker_updates, "update_single_container", update)
    put_back = []
    monkeypatch.setattr(whole_app, "put_back", lambda done: put_back.extend(d["target_name"] for d in done) or [])
    finished, seen = threading.Event(), {}
    real = job_manager.finish

    def finish(jid, status="done", error=None, **kw):
        seen.update(status=status, error=error)
        real(jid, status, error, **kw)
        finished.set()

    monkeypatch.setattr(job_manager, "finish", finish)
    assert whole_app.start_app_update("shop")["status"] == "started"
    assert finished.wait(5) and seen["status"] == "error"
    assert "an administrator must update it" in seen["error"] and put_back == ["shop-db-1"]
    # and the app is free to be updated again
    assert docker_updates.claim_update("app:shop") is True
    docker_updates.release_update("app:shop")


def test_the_update_button_asks_for_a_password_and_passes_it_on(client, auth_headers, monkeypatch):
    from backend.api import elevation_auth

    seen = []

    monkeypatch.setattr("backend.services.safe_update.inspect", lambda n: {"Id": "old", "Name": "/portainer"})
    monkeypatch.setattr("backend.services.safe_update.guard_data", lambda *a, **k: {"kind": "none"})

    def update(cid, keep_backup=False, reauth=None):
        seen.append(reauth)
        if reauth is None:
            raise elevation_password.PasswordNeeded(["privileged"])
        return {"status": "success"}

    monkeypatch.setattr(docker_updates, "update_single_container", update)
    r = client.post("/api/docker/containers/portainer/update-image", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == elevation_password.ERROR
    monkeypatch.setattr(elevation_auth, "check_person", lambda p, pw, code, **_kw: elevation_password.Reauth("u1", pw))
    r = client.post(
        "/api/docker/containers/portainer/update-image", json={"current_password": "pw"}, headers=auth_headers
    )
    assert r.status_code == 200 and seen[-1] is not None and seen[-1].user_id == "u1"


def test_an_update_keeps_what_the_container_set_not_what_the_old_image_did(monkeypatch):
    image_cfg = {
        "Env": ["PATH=/usr/local/sbin:/usr/bin", "APP_VERSION=1.2"],
        "Cmd": ["serve"],
        "Entrypoint": ["/entry.sh"],
        "WorkingDir": "/app",
        "Labels": {"org.opencontainers.image.version": "1.2"},
    }
    monkeypatch.setattr(cm, "_docker_request", lambda m, p, timeout=0: (200, {"Config": image_cfg}))
    config = {
        "Image": "app:1.2",
        "Env": ["PATH=/usr/local/sbin:/usr/bin", "APP_VERSION=1.2", "TZ=Europe/Berlin"],
        "Cmd": ["serve"],
        "Entrypoint": ["/entry.sh"],
        "WorkingDir": "/app",
        "User": "1000",
        "Labels": {"org.opencontainers.image.version": "1.2", "com.docker.compose.service": "web"},
        "Healthcheck": {"Test": ["CMD", "curl", "-f", "http://localhost"]},
        "Hostname": "web",
        "Tty": True,
    }
    inspect = {"Id": "abcdef123456", "Image": "sha256:old", "Config": config, "HostConfig": {}, "Mounts": []}
    body = cm._build_recreate_create_body(
        inspect_data=inspect,
        config=config,
        host_config={},
        env=None,
        binds=None,
        port_bindings=None,
        network_mode=None,
        restart_policy=None,
        target_image="app:1.3",
    )
    assert body["Env"] == ["TZ=Europe/Berlin"]  # the new image brings its own PATH and version
    assert "Cmd" not in body and "Entrypoint" not in body and "WorkingDir" not in body
    assert body["User"] == "1000"  # set by the container, not the image
    assert body["Labels"] == {"com.docker.compose.service": "web"}
    assert body["Healthcheck"]["Test"][0] == "CMD" and body["Tty"] is True and body["Hostname"] == "web"


def test_an_image_s_unnamed_volumes_go_with_the_new_container(monkeypatch):
    monkeypatch.setattr(cm, "_docker_request", lambda m, p, timeout=0: (404, {}))  # image config unknown
    vol = "a" * 64
    inspect = {
        "Id": "c1",
        "Config": {"Image": "mysql:8"},
        "Mounts": [
            {"Type": "volume", "Name": vol, "Destination": "/var/lib/mysql"},
            {"Type": "bind", "Source": "/mnt/x", "Destination": "/backup"},
            {"Type": "volume", "Name": "named_data", "Destination": "/data"},
        ],
    }
    host = {"Binds": ["/mnt/x:/backup"]}
    body = cm._build_recreate_create_body(
        inspect_data=inspect,
        config=inspect["Config"],
        host_config=host,
        env=None,
        binds=None,
        port_bindings=None,
        network_mode=None,
        restart_policy=None,
        target_image="mysql:8.4",
    )
    assert body["HostConfig"]["Binds"] == ["/mnt/x:/backup", f"{vol}:/var/lib/mysql"]


def test_a_second_update_of_the_same_container_is_refused(monkeypatch):
    monkeypatch.setattr(
        "backend.services.compose_synthesizer.fetch_container_raw_inspect",
        lambda cid: {"Name": "/kuma", "Config": {"Image": "kuma:1"}},
    )
    assert docker_updates.claim_update("container:kuma")
    try:
        with pytest.raises(docker_updates.UpdateRunning):
            docker_updates.update_single_container("kuma")
    finally:
        docker_updates.release_update("container:kuma")


def test_a_second_update_of_the_same_app_is_refused(monkeypatch):
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-web-1"])
    assert docker_updates.claim_update("app:shop")
    try:
        assert whole_app.start_app_update("shop")["status"] == "already_updating"
    finally:
        docker_updates.release_update("app:shop")
