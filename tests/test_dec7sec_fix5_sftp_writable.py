"""An SFTP account's own folder is written to by what serves it.

SFTP's rclone runs as Kiboto's own user in the shared folders' group. The own folder was made
root's (0755) like a bare share folder and never handed over, so every upload was refused in
rclone's background write while the client was told it had worked. The folder now goes to the
file server's user and group as a shared folder does (owned.to_people, through the host door on
Kiboto OS), and rclone writes an upload into the folder before it answers the client's close."""

from backend import config, fsutil, owned, places, runtime
from backend.hardware.pal import system_disk
from backend.services import sftp_engine, sftp_front, webdav_front


def _host(tmp_path, monkeypatch, managed=True):
    storage, p1 = tmp_path / "storage", tmp_path / "pools" / "p1"
    (p1 / "homes").mkdir(parents=True)
    storage.mkdir()
    monkeypatch.setattr(config, "POOL_PATH", str(storage))
    monkeypatch.setattr(runtime, "managed_host", lambda: managed)
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: [{"mountpoint": str(p1)}])
    monkeypatch.setattr(system_disk, "first_pool", lambda: str(p1))
    monkeypatch.setattr(places, "recorded", lambda kind: str(p1 / "homes") if kind == "homes" else "")
    fsutil.reset_protected_dirs()
    return storage, p1


def _platform(monkeypatch, made):
    from backend.hardware import pal_storage

    def make(_self, path, **_kw):
        made.append(path)
        __import__("os").makedirs(path)

    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda **_kw: type("P", (), {"make_share_folder": make})())


def _handed(monkeypatch):
    handed = []
    monkeypatch.setattr(
        owned,
        "to_people",
        lambda folder, user="nobody", group="users", **_kw: handed.append((folder, user, group)) or True,
    )
    return handed


def test_a_new_own_folder_goes_to_the_file_servers_user_and_group(tmp_path, monkeypatch):
    storage, p1 = _host(tmp_path, monkeypatch)
    made = []
    _platform(monkeypatch, made)
    handed = _handed(monkeypatch)
    path = sftp_engine.make_own_folder("bob", str(storage))
    assert made == [str(p1 / "sftp" / "bob")]
    assert handed == [(path, "nobody", "users")]


def test_it_goes_through_the_host_door_as_a_shared_folder_does(tmp_path, monkeypatch):
    storage, p1 = _host(tmp_path, monkeypatch)
    _platform(monkeypatch, [])
    asked = []
    monkeypatch.setattr(owned, "_through_door", lambda: True)
    monkeypatch.setattr(owned, "_door", lambda op, **kw: asked.append((op, kw)) or True)
    sftp_engine.make_own_folder("bob", str(storage))
    assert asked == [
        ("files.to_people", {"folder": str(p1 / "sftp" / "bob"), "user": "nobody", "group": "users", "mode": 0o775})
    ]


def test_an_own_folder_made_before_is_handed_over_too(tmp_path, monkeypatch):
    storage, p1 = _host(tmp_path, monkeypatch)
    (p1 / "sftp" / "bob").mkdir(parents=True)
    _platform(monkeypatch, made := [])
    handed = _handed(monkeypatch)
    sftp_engine.make_own_folder("bob", str(storage))
    assert made == [] and handed == [(str(p1 / "sftp" / "bob"), "nobody", "users")]


def test_off_kiboto_os_the_folder_is_handed_over_as_well(tmp_path, monkeypatch):
    storage, _ = _host(tmp_path, monkeypatch, managed=False)
    handed = _handed(monkeypatch)
    path = sftp_engine.make_own_folder("bob", str(storage))
    assert path == str(storage / "sftp" / "bob") and handed == [(path, "nobody", "users")]


def test_a_folder_that_is_not_handed_over_still_lands_the_account(tmp_path, monkeypatch):
    storage, _ = _host(tmp_path, monkeypatch, managed=False)
    monkeypatch.setattr(owned, "to_people", lambda *_a, **_kw: False)
    assert sftp_engine.make_own_folder("bob", str(storage)) == str(storage / "sftp" / "bob")


def test_rclone_writes_an_upload_before_it_answers_the_close(tmp_path, monkeypatch):
    from backend import rclone_bin

    monkeypatch.setattr(rclone_bin, "path", lambda: "rclone")
    cmd = sftp_front.rclone_command(12222, str(tmp_path / "cache"))
    at = cmd.index("--vfs-write-back")
    assert cmd[at + 1] == "0s"
    assert cmd[cmd.index("--vfs-cache-mode") + 1] == "writes"
    assert "--vfs-write-back" in webdav_front.SERVE_CACHE_FLAGS


def test_at_start_an_own_folder_made_before_is_handed_over(tmp_path, monkeypatch):
    import json

    storage, p1 = _host(tmp_path, monkeypatch)
    data = tmp_path / "data" / "sftp"
    data.mkdir(parents=True)
    (data / "users.json").write_text(
        json.dumps([{"username": "bob", "shares": [], "own_folder": True}, {"username": "pics", "shares": ["photos"]}])
    )
    monkeypatch.setattr(sftp_engine, "SFTP_USERS_FILE", str(data / "users.json"))
    (p1 / "sftp" / "bob").mkdir(parents=True)
    handed = _handed(monkeypatch)
    sftp_engine._make_missing_own_folders()
    assert handed == [(str(p1 / "sftp" / "bob"), "nobody", "users")]
