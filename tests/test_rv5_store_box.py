"""R5-SECSTORE-4: a whole-box restore that replaces the apps' folder swaps only the apps the backup
holds; apps installed since keep their folders and keep running, and what was replaced is kept in a
hidden folder inside the apps' folder (never a new top-level share beside it)."""

import os

import pytest

from backend import config
from backend.services import box_restore_apps, box_restore_swap, kept_copies


@pytest.fixture
def restore_flag(tmp_path, monkeypatch):
    from backend.services import box_restore_flag

    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(tmp_path / "box_restore.json"))
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(kept_copies, "_in_background", lambda fn, *a: fn(*a))
    box_restore_apps.begin("/l", "s1")
    return tmp_path


def test_apps_installed_after_the_backup_keep_their_folders_and_keep_running(restore_flag, monkeypatch):
    from backend import docker_client

    folder = restore_flag / "appdata"
    (folder / "vault").mkdir(parents=True)
    (folder / "vault" / "app.db-wal").write_text("stray wal")
    (folder / "nextcloud").mkdir()
    (folder / "nextcloud" / "config.php").write_text("installed after the backup")
    (folder / "notes.txt").write_text("a file the backup does not hold")
    running = [
        {"Id": "a" * 64, "Names": ["/vault"], "Mounts": [{"Source": str(folder / "vault")}]},
        {"Id": "n" * 64, "Names": ["/nextcloud"], "Mounts": [{"Source": str(folder / "nextcloud")}]},
        {"Id": "f" * 64, "Names": ["/files"], "Mounts": [{"Source": str(folder)}]},  # binds the whole folder
    ]
    stops = []

    def request(method, path, body=None, timeout=15.0, headers=None):
        if method == "GET":
            return 200, running
        stops.append(path)
        return 204, {}

    monkeypatch.setattr(docker_client, "request", request)

    def restore_into(stage):
        os.makedirs(os.path.join(stage, "vault"))
        with open(os.path.join(stage, "vault", "app.db"), "w") as f:
            f.write("from the backup")

    res = box_restore_swap.replace_folder(str(folder), restore_into)
    # vault stays stopped for the apps step; files, which writes into the whole folder, stops for
    # the swap only and starts again right after
    assert stops == [
        f"/containers/{'a' * 64}/stop?t=30",
        f"/containers/{'f' * 64}/stop?t=30",
        f"/containers/{'f' * 64}/start",
    ]
    assert res["stopped"] == ["vault"] and res["restarted"] == ["files"]
    assert os.listdir(folder / "vault") == ["app.db"]
    assert (folder / "nextcloud" / "config.php").read_text() == "installed after the backup"
    assert (folder / "notes.txt").exists()
    kept = res["kept"]
    assert os.path.dirname(kept) == str(folder) and os.path.basename(kept).startswith(".kiboto.before-restore-")
    assert os.listdir(kept) == ["vault"] and (folder / "vault").exists()
    assert not [n for n in os.listdir(restore_flag) if ".before-restore-" in n]  # nothing beside the folder
    assert [r["path"] for r in kept_copies.listing()["copies"]] == [os.path.realpath(kept)]
