"""An app restore never loses what the app's folder held: it is unpacked whole first, what was there
is kept in a folder beside it (listed in the answer), the app runs again even when the restore
fails, and a damaged archive changes nothing (storage re-audit, 3 Dec)."""

import os
import tarfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.services import app_backup
from backend.services import app_folders_root as afr
from tests.test_app_backups import mock_container_inspect  # noqa: F401  (the fixture)
from tests.test_b3_8_root_app_folders import place  # noqa: F401  (the fixture)


@pytest.fixture
def app(tmp_path, mock_container_inspect):  # noqa: F811
    folder = tmp_path / "appdata" / "test-app"
    folder.mkdir(parents=True)
    (folder / "kuma.db").write_text("good")
    mock_container_inspect["Mounts"] = mock_container_inspect["Mounts"][:1]
    mock_container_inspect["Mounts"][0]["Source"] = str(folder)
    (tmp_path / "backups").mkdir()
    calls = []

    def docker(method, path, **kwargs):
        calls.append((method, path.split("?")[0]))
        if method == "GET":
            return 200, mock_container_inspect
        return 204, {}

    with ExitStack() as stack:
        for target, value in (
            ("backend.services.app_backup.get_app_backup_base_dir", {"return_value": str(tmp_path / "backups")}),
            ("backend.services.app_backup.APP_BACKUPS_REGISTRY_FILE", str(tmp_path / "reg.json")),
            ("backend.services.app_backup._docker_request", {"side_effect": docker}),
            ("backend.config.DATA_DIR", str(tmp_path / "data")),
        ):
            stack.enter_context(patch(target, **value) if isinstance(value, dict) else patch(target, value))
        record = app_backup.create_app_backup("test-app", reason="on-demand")
        calls.clear()
        yield {"folder": folder, "record": record, "calls": calls, "tmp": tmp_path}


def _kept(app):
    return [p for p in os.listdir(app["tmp"] / "appdata") if p.startswith("test-app.before-restore-")]


def test_what_the_folder_held_is_kept_beside_it_and_named(app):
    (app["folder"] / "kuma.db").write_text("written after the backup")
    (app["folder"] / "new.log").write_text("made after the backup")
    res = app_backup.restore_app_backup(app["record"]["id"])
    assert (app["folder"] / "kuma.db").read_text() == "good" and not (app["folder"] / "new.log").exists()
    [kept] = _kept(app)
    kept_path = app["tmp"] / "appdata" / kept
    assert (kept_path / "kuma.db").read_text() == "written after the backup"
    assert (kept_path / "new.log").read_text() == "made after the backup"
    assert res["kept_before"] == [str(kept_path)] and str(kept_path) in res["message"]
    assert not [n for n in os.listdir(app["folder"]) if n.startswith(".kiboto-")]  # no staging left


def test_a_damaged_archive_changes_nothing_and_leaves_the_app_alone(app):
    path = app["record"]["filepath"]
    with open(path, "rb") as f:
        whole = f.read()
    with open(path, "wb") as f:
        f.write(whole[: len(whole) // 2])  # cut short
    (app["folder"] / "kuma.db").write_text("live data")
    with pytest.raises(ValueError, match="damaged"):
        app_backup.restore_app_backup(app["record"]["id"])
    assert (app["folder"] / "kuma.db").read_text() == "live data" and _kept(app) == []
    assert not any(m == "POST" for m, _ in app["calls"])  # never stopped


def test_a_restore_that_fails_half_way_puts_the_folder_back_and_starts_the_app(app, monkeypatch):
    (app["folder"] / "kuma.db").write_text("live data")

    def full(self, path=".", *a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tarfile.TarFile, "extractall", full)
    with pytest.raises(OSError, match="No space"):
        app_backup.restore_app_backup(app["record"]["id"])
    assert (app["folder"] / "kuma.db").read_text() == "live data"
    assert not [n for n in os.listdir(app["folder"]) if n.startswith(".kiboto-")]
    verbs = [p.rsplit("/", 1)[1] for m, p in app["calls"] if m == "POST"]
    assert verbs == ["stop", "start"]  # the app runs again, in a finally


def test_a_rename_that_fails_during_the_swap_puts_everything_back(tmp_path, monkeypatch):
    src, stage = tmp_path / "app", tmp_path / "app" / ".kiboto-restore-x"
    stage.mkdir(parents=True)
    (src / "a").write_text("live a")
    (src / "b").write_text("live b")
    (stage / "a").write_text("backup a")
    (stage / "b").write_text("backup b")
    real = os.rename
    parent_fd, dir_fd = app_backup._pin(str(src.resolve()))
    stage_fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY)

    def rename(s, d, *a, **kw):
        if s == "b" and kw.get("src_dir_fd") == stage_fd:
            raise OSError("busy")
        real(s, d, *a, **kw)

    monkeypatch.setattr(app_backup.os, "rename", rename)
    try:
        with pytest.raises(OSError):
            app_backup._swap_pinned(parent_fd, dir_fd, stage_fd, stage.name, str(src.resolve()))
    finally:
        for fd in (stage_fd, dir_fd, parent_fd):
            os.close(fd)
    assert (src / "a").read_text() == "live a" and (src / "b").read_text() == "live b"
    assert not [n for n in os.listdir(tmp_path) if ".before-restore-" in n]  # the empty kept folder is gone


def test_the_root_service_keeps_what_the_folder_held_too(place):  # noqa: F811
    part = place["backups"] / "x.root.tar"
    afr.archive_here(str(place["db"]), str(part))
    (place["db"] / "PG_VERSION").write_text("17\n")  # changed after the backup
    (place["db"] / "postmaster.pid").write_text("123")
    res = afr.restore_here(str(part), str(place["db"]))
    assert (place["db"] / "PG_VERSION").read_text() == "16\n" and not (place["db"] / "postmaster.pid").exists()
    kept = res["kept"]
    assert os.path.dirname(kept) == os.path.realpath(place["db"].parent)
    assert os.path.basename(kept).startswith("db.before-restore-")
    assert Path(kept, "PG_VERSION").read_text() == "17\n"
    assert os.path.exists(os.path.join(kept, "postmaster.pid"))
    assert not [n for n in os.listdir(place["db"]) if n.startswith(".kiboto-")]


def test_a_part_that_fails_to_unpack_leaves_the_folder_as_it_was(place, monkeypatch):  # noqa: F811
    part = place["backups"] / "x.root.tar"
    afr.archive_here(str(place["db"]), str(part))

    def full(self, path=".", *a, **kw):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tarfile.TarFile, "extractall", full)
    with pytest.raises(OSError, match="No space"):
        afr.restore_here(str(part), str(place["db"]))
    assert (place["db"] / "base" / "1").read_text() == "rows"
    assert not [n for n in os.listdir(place["db"].parent) if ".before-restore-" in n]
    assert not [n for n in os.listdir(place["db"]) if n.startswith(".kiboto-")]
