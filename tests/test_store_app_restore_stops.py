"""An app restore always stops the app's containers first and starts them again after, also when its
containers are not to be recreated and also when the restore fails (3 Dec)."""

import tarfile

import pytest

from backend.services import app_backup
from tests.test_app_backups import mock_container_inspect  # noqa: F401  (the fixture)
from tests.test_ra_app_restore_keeps import app  # noqa: F401  (the fixture)


def _verbs(app):  # noqa: F811
    return [p.rsplit("/", 1)[1] for m, p in app["calls"] if m == "POST"]


def test_files_only_restore_still_stops_the_app_first(app):  # noqa: F811
    (app["folder"] / "kuma.db").write_text("written after the backup")
    res = app_backup.restore_app_backup(app["record"]["id"], recreate_container=False)
    assert (app["folder"] / "kuma.db").read_text() == "good"
    assert _verbs(app) == ["stop", "start"] and res["outcome"] == "running_again"


def test_files_only_restore_that_fails_starts_the_app_again(app, monkeypatch):  # noqa: F811
    def full(self, path=".", *a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tarfile.TarFile, "extractall", full)
    with pytest.raises(OSError, match="No space"):
        app_backup.restore_app_backup(app["record"]["id"], recreate_container=False)
    assert _verbs(app) == ["stop", "start"]


def test_an_app_that_will_not_stop_is_not_restored_under(app, monkeypatch, mock_container_inspect):  # noqa: F811
    (app["folder"] / "kuma.db").write_text("live data")

    def docker(method, path, **kwargs):
        app["calls"].append((method, path.split("?")[0]))
        if method == "GET":
            return 200, {**mock_container_inspect, "State": {"Running": True}}
        return (500, {}) if "/stop" in path else (204, {})

    monkeypatch.setattr(app_backup, "_docker_request", docker)
    with pytest.raises(RuntimeError, match="could not be stopped, so nothing was restored"):
        app_backup.restore_app_backup(app["record"]["id"], recreate_container=False)
    assert (app["folder"] / "kuma.db").read_text() == "live data"
