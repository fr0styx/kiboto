"""An app removed without a copy takes its Compose folder with it: only <apps folder>/<app>, never
through a link, never a folder another container still mounts or Kiboto's own data folder."""

import os

import pytest

from backend import door
from backend.services import app_folder_remove, whole_app


@pytest.fixture
def apps(tmp_path, monkeypatch):
    root = os.path.realpath(tmp_path / "appdata")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("mine")
    app = os.path.join(root, "web")
    os.makedirs(os.path.join(app, "data"))
    with open(os.path.join(app, "docker-compose.yml"), "w", encoding="utf-8") as f:
        f.write("services: {}\n")
    os.symlink(str(outside), os.path.join(app, "data", "link-out"))
    mounted: set[str] = set()
    monkeypatch.setattr(app_folder_remove, "apps_roots", lambda: [root])
    monkeypatch.setattr(app_folder_remove, "mounted_folders", lambda: mounted)
    monkeypatch.setattr(door, "available", lambda *a, **_kw: False)
    return root, app, outside, mounted


def test_the_apps_own_folder_goes_and_a_link_inside_is_not_followed(apps):
    root, app, outside, _mounted = apps
    assert app_folder_remove.remove(app) == {"removed": app}
    assert not os.path.lexists(app) and os.listdir(root) == []
    assert (outside / "keep.txt").read_text() == "mine"


def test_only_an_apps_own_folder_is_removed(apps, tmp_path):
    root, app, outside, mounted = apps
    os.symlink(app, os.path.join(root, "alias"))
    for folder in (
        os.path.join(app, "data"),  # deeper than <apps folder>/<app>
        str(outside),  # outside the apps' folder
        os.path.join(root, "alias"),  # a link
        os.path.join(root, ".hidden"),
        "relative/web",
        root,
    ):
        with pytest.raises((PermissionError, FileNotFoundError)):
            app_folder_remove.remove_here(folder)
    mounted.add(os.path.join(app, "data"))  # another container still keeps data in it
    with pytest.raises(PermissionError):
        app_folder_remove.remove_here(app)
    assert os.path.isdir(app) and (outside / "keep.txt").exists()


def _app(monkeypatch, app):
    from backend.services import docker_cleanup, docker_stacks

    monkeypatch.setattr(docker_stacks, "app_details", lambda stack: {"containers": [{"id": "c1", "name": "web-1"}]})
    monkeypatch.setattr(docker_cleanup, "destroy_container", lambda cid, **_kw: {"ok": True})
    labels = {"com.docker.compose.project.working_dir": app}
    monkeypatch.setattr(
        "backend.docker_client.docker_request", lambda method, path, *a, **_kw: (200, {"Config": {"Labels": labels}})
    )


def test_removing_an_app_without_a_copy_takes_its_compose_folder(apps, monkeypatch):
    _root, app, _outside, _mounted = apps
    _app(monkeypatch, app)
    res = whole_app.remove_app("web", keep_backup=False)
    assert res["success"] and res["folders_removed"] == [app] and not os.path.exists(app)


def test_with_a_copy_the_folder_stays(apps, monkeypatch):
    _root, app, _outside, _mounted = apps
    _app(monkeypatch, app)
    monkeypatch.setattr(
        "backend.services.app_backup.create_stack_backup", lambda stack, **_kw: {"id": "b1", "filename": "web.tar"}
    )
    res = whole_app.remove_app("web", keep_backup=True)
    assert res["folders_removed"] == [] and os.path.isdir(app)
