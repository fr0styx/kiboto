"""C2: on Kiboto OS a Compose file's named volumes keep their files in the app's own folder on its
pool, so snapshots, backups and a new system disk keep them; app backups follow such a volume."""

import os

from backend import runtime
from backend.hardware.pal import system_disk
from backend.services import app_backup, compose_apply

YAML = """
services:
  db:
    image: postgres:16
    volumes:
      - pgdata:/var/lib/postgresql/data
volumes:
  pgdata:
"""


class Docker:
    def __init__(self, existing=()):
        self.calls, self.existing = [], set(existing)

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path.startswith("/volumes/"):
            return (200 if path.rsplit("/", 1)[1] in self.existing else 404), {}
        if method == "GET":
            return 200, {}
        return 201, {}


def _on_pool(monkeypatch, managed=True, on_system_disk=False):
    monkeypatch.setattr(runtime, "managed_host", lambda: managed)
    monkeypatch.setattr(system_disk, "on_it", lambda path, rows=None: on_system_disk)


def test_named_volumes_get_a_folder_of_the_apps_on_kiboto_os(tmp_path, monkeypatch):
    _on_pool(monkeypatch)
    base = str(tmp_path / "appdata" / "db")
    built = compose_apply.build(YAML, None, "db", base)
    assert built["volume_dir"] == os.path.join(base, "volumes")
    docker = Docker()
    compose_apply._ensure_network(docker, built)
    create = next(b for m, p, b in docker.calls if p == "/volumes/create")
    folder = os.path.join(base, "volumes", "pgdata")
    assert create["DriverOpts"] == {"type": "none", "o": "bind", "device": folder}
    assert create["Labels"][compose_apply.VOLUME_LABEL] == folder and os.path.isdir(folder)
    assert create["Name"] == "db_pgdata"  # the service still mounts the volume by its name


def test_an_existing_volume_keeps_its_files_where_they_are(tmp_path, monkeypatch):
    _on_pool(monkeypatch)
    built = compose_apply.build(YAML, None, "db", str(tmp_path / "db"))
    docker = Docker(existing={"db_pgdata"})
    compose_apply._ensure_network(docker, built)
    assert not any(p == "/volumes/create" for _, p, _ in docker.calls)


def test_elsewhere_volumes_stay_dockers_own(tmp_path, monkeypatch):
    for managed, on_disk, base in ((False, False, str(tmp_path)), (True, True, str(tmp_path)), (True, False, "/")):
        _on_pool(monkeypatch, managed, on_disk)
        built = compose_apply.build(YAML, None, "db", base)
        assert built["volume_dir"] == ""
        docker = Docker()
        compose_apply._ensure_network(docker, built)
        create = next(b for m, p, b in docker.calls if p == "/volumes/create")
        assert "DriverOpts" not in create


def test_an_app_backup_follows_a_volume_to_its_folder(tmp_path):
    folder = tmp_path / "volumes" / "pgdata"
    folder.mkdir(parents=True)
    inspect = {
        "Mounts": [
            {
                "Type": "volume",
                "Name": "db_pgdata",
                "Source": "/var/lib/docker/volumes/db_pgdata/_data",
                "Destination": "/data",
            },
            {"Type": "volume", "Name": "dockers_own", "Source": "/var/lib/docker/volumes/x/_data", "Destination": "/x"},
        ]
    }
    keep, skipped = app_backup._sort_mounts([inspect], lambda name: str(folder) if name == "db_pgdata" else "")
    assert [m["source"] for m in keep] == [str(folder)] and skipped == []


def test_the_volume_folder_is_read_from_docker(monkeypatch):
    answers = {
        "/volumes/a": (
            200,
            {"Options": {"type": "none", "o": "bind", "device": "/mnt/storage/tank/appdata/db/volumes/a"}},
        ),
        "/volumes/b": (200, {"Options": {}}),
    }
    monkeypatch.setattr(app_backup, "_docker_request", lambda method, path: answers.get(path, (404, {})))
    assert app_backup.volume_folder("a") == "/mnt/storage/tank/appdata/db/volumes/a"
    assert (
        app_backup.volume_folder("b") == ""
        and app_backup.volume_folder("c") == ""
        and app_backup.volume_folder("") == ""
    )
