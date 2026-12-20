"""Named volumes in off-site backups. The mount's Source belongs to Docker, not the backup."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import config
from backend.services import app_backup, backup_apps, backup_hooks, docker_client


@pytest.fixture
def database(monkeypatch, tmp_path):
    root = tmp_path / "storage" / "apps"
    folder = root / "wiki" / "volumes" / "database"
    folder.mkdir(parents=True)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root.parent)])
    monkeypatch.setattr(backup_apps, "_roots", lambda: [str(root)])
    monkeypatch.setattr(backup_apps, "_root", lambda: str(root))
    monkeypatch.setattr(backup_apps, "_managed_host", lambda: True)
    monkeypatch.setattr(backup_apps, "SETTINGS_FILE", str(tmp_path / "apps.json"))
    mount = {
        "Type": "volume",
        "Name": "wiki_db",
        "Source": "/var/lib/docker/volumes/wiki_db/_data",
        "Destination": "/var/lib/postgresql/data",
        "RW": True,
    }
    row = {
        "Id": "db",
        "Image": "postgres:17",
        "ImageID": "",
        "Names": ["/wiki_db"],
        "Labels": {backup_apps._PROJECT: "wiki", backup_apps._WORKDIR: str(root / "wiki")},
        "Mounts": [mount],
    }
    state = SimpleNamespace(
        root=str(root),
        folder=str(folder),
        mount=mount,
        row=row,
        volume={"Driver": "local", "Options": {"o": "bind", "device": str(folder)}},
        executed=[],
    )

    def request(method, path, **kwargs):
        assert method == "GET"
        if path.startswith("/containers/json"):
            return 200, [row]
        assert path == "/volumes/wiki_db"
        if state.volume is None:
            raise docker_client.DockerUnavailable(503, "unreachable")
        return 200, state.volume

    monkeypatch.setattr(docker_client, "request", request)
    monkeypatch.setattr(app_backup, "_docker_request", request)
    monkeypatch.setattr(backup_hooks, "_exec", lambda cid, cmd, dest: state.executed.append((cid, dest)))
    return state


@pytest.mark.parametrize(
    "image,kind,dest",
    [("postgres:17", "postgres", "/var/lib/postgresql/data"), ("mariadb:11", "mysql", "/var/lib/mysql")],
)
def test_pool_volume_dump_uses_container_path_and_inventory_uses_host_path(database, image, kind, dest):
    database.row["Image"] = image
    database.mount["Destination"] = dest
    database.volume["Options"]["o"] = "rw,bind"
    assert backup_hooks.run_dumps([database.root]) == [{"name": "wiki_db", "kind": kind, "ok": True}]
    assert database.executed == [("db", dest)]
    assert app_backup.volume_folder("wiki_db") == database.folder
    manifest = backup_apps.manifest([database.root])
    assert manifest["apps"][0]["folders"] == [database.folder]
    assert backup_apps.outside_lines(manifest) == []


@pytest.mark.parametrize("case", ["docker", "offline", "remote", "relative", "sibling", "link", "not_bind"])
def test_uncovered_volumes_stay_visible_without_widening_the_backup(database, case, tmp_path):
    # Even a misleading mount source inside the backup is not evidence of coverage.
    database.mount["Source"] = database.folder
    if case == "docker":
        database.volume["Options"] = None
    elif case == "offline":
        database.volume = None
    elif case == "remote":
        database.volume["Driver"] = "plugin"
    elif case == "relative":
        database.volume["Options"]["device"] = "wiki/volumes/database"
    elif case == "link":
        link = tmp_path / "storage" / "apps" / "linked"
        link.symlink_to(tmp_path / "storage" / "other")
        database.volume["Options"]["device"] = str(link)
    elif case == "sibling":
        database.volume["Options"]["device"] = database.root + "-other/database"
    else:
        database.volume["Options"]["o"] = "nobind"
    dumps = backup_hooks.run_dumps([database.root])
    if case == "offline":
        assert dumps[0]["kind"] == "inventory" and dumps[0]["ok"] is False
    else:
        assert dumps == []
    assert database.executed == []
    assert backup_apps.outside_lines(backup_apps.manifest([database.root])) == [
        {"app": "wiki", "folders": [], "volumes": ["wiki_db"]}
    ]


def test_prefer_writable_mount_for_dump(database):
    database.row["Mounts"].insert(
        0, {"Type": "bind", "Source": database.root + "/config", "Destination": "/etc/config", "RW": False}
    )
    assert backup_hooks.run_dumps([database.root])[0]["ok"]
    assert database.executed == [("db", database.mount["Destination"])]


def test_inventory_failure_is_distinct_from_no_installed_apps(database, monkeypatch):
    monkeypatch.setattr(docker_client, "request", lambda *args: (503, {}))
    assert backup_apps.manifest([database.root])["error"]
    assert backup_hooks.run_dumps([database.root])[0]["ok"] is False
    monkeypatch.setattr(docker_client, "request", lambda *args: (200, []))
    assert "error" not in backup_apps.manifest([database.root])
    assert backup_hooks.run_dumps([database.root]) == []


@pytest.mark.parametrize("other_type", ["bind", "volume"])
def test_overlapping_exports_are_rejected_before_writing_either_dump(database, monkeypatch, other_type):
    # A second database can see the same pool folder through a different mount.
    original = docker_client.request
    other_mount = dict(database.mount, Destination="/var/lib/mysql", Type=other_type, Source=database.folder)
    other = dict(database.row, Id="second", Names=["/second"], Image="mariadb:11", Mounts=[other_mount])
    separate = dict(
        other, Id="third", Names=["/third"], Mounts=[dict(other_mount, Type="bind", Source=database.root + "/third")]
    )

    def request(method, path):
        if path == "/containers/json":
            return 200, [database.row, other, separate]
        return original(method, path)

    monkeypatch.setattr(docker_client, "request", request)
    results = backup_hooks.run_dumps([database.root])
    assert {d["name"]: d["ok"] for d in results} == {"wiki_db": False, "second": False, "third": True}
    assert database.executed == [("third", "/var/lib/mysql")]


@pytest.mark.parametrize("case", ["external", "escape", "internal_link", "missing"])
def test_writable_data_bind_must_actually_be_copied(database, case, tmp_path):
    root = tmp_path / "storage" / "apps"
    outside = tmp_path / "private"
    outside.mkdir()
    folder = outside
    if case in ("escape", "internal_link"):
        folder = root / "alias"
        folder.symlink_to(outside if case == "escape" else Path(database.folder))
    src = "" if case == "missing" else str(folder)
    database.mount.update(Type="bind", Source=src)
    issues = []
    assert not backup_hooks.targets([database.root], issues=issues)
    assert issues and issues[0]["kind"] == "inventory"
    manifest = backup_apps.manifest([database.root])
    assert manifest["apps"][0]["in_copy"]
    assert backup_apps.outside_lines(manifest) == [
        {"app": "wiki", "folders": [src or database.mount["Destination"]], "volumes": []}
    ]
    assert not database.executed


def test_system_metadata_and_read_only_external_binds_are_not_app_writes(database):
    database.row["Mounts"] += [
        {"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock", "RW": True},
        {"Type": "bind", "Source": "/etc/timezone", "Destination": "/etc/timezone"},
        {"Type": "bind", "Source": "/opt/static", "Destination": "/read", "RW": False},
    ]
    assert not backup_apps.outside_lines(backup_apps.manifest([database.root]))
    assert backup_hooks.run_dumps([database.root])[0]["ok"]
