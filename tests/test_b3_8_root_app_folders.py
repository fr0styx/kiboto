"""B3-8: a database app's folder the web process can't read is archived and restored by the root
service with its owners, only for an app's own folder, with parts only in the app backups' folder."""

import io
import os
import tarfile

import pytest

from backend.services import app_backup
from backend.services import app_folders_root as afr


@pytest.fixture
def place(tmp_path, monkeypatch):
    apps = tmp_path / "pool" / "appdata"
    db = apps / "nextcloud" / "db"
    db.mkdir(parents=True)
    (db / "PG_VERSION").write_text("16\n")
    (db / "base").mkdir()
    (db / "base" / "1").write_text("rows")
    os.symlink("PG_VERSION", db / "link")
    backups = tmp_path / "backups"
    backups.mkdir()
    monkeypatch.setattr(afr, "_apps_roots", lambda: [os.path.realpath(apps)])
    monkeypatch.setattr(afr, "_mounted_folders", lambda: {os.path.realpath(db)})
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: str(backups))
    return {"apps": apps, "db": db, "backups": backups, "tmp": tmp_path}


def test_an_apps_folder_is_archived_with_its_links(place):
    part = place["backups"] / "x.mount_0.root.tar"
    assert afr.archive_here(str(place["db"]), str(part))["bytes"] > 0
    with tarfile.open(part) as tar:
        names = {m.name: m for m in tar.getmembers()}
    assert {"./PG_VERSION", "./base/1"} <= set(names)
    assert names["./link"].issym() and names["./link"].linkname == "PG_VERSION"  # a link, never followed
    assert names["./PG_VERSION"].uid == os.getuid()  # owners are written down


@pytest.mark.parametrize("folder", ["/etc", "relative/db", ""])
def test_nothing_outside_the_apps_folder(place, folder):
    with pytest.raises(PermissionError):
        afr.archive_here(folder, str(place["backups"] / "x.root.tar"))


def test_an_unmounted_folder_is_not_read(place, monkeypatch):
    monkeypatch.setattr(afr, "_mounted_folders", lambda: set())
    with pytest.raises(PermissionError, match="No app"):
        afr.archive_here(str(place["db"]), str(place["backups"] / "x.root.tar"))


def test_a_link_into_the_apps_folder_does_not_lead_out(place):
    os.symlink("/etc", place["apps"] / "sneaky")
    with pytest.raises(PermissionError):
        afr.archive_here(str(place["apps"] / "sneaky"), str(place["backups"] / "x.root.tar"))


@pytest.mark.parametrize("name", ["elsewhere/x.root.tar", "backups/x.tar", "backups/../x.root.tar"])
def test_parts_only_in_the_backups_folder(place, name):
    with pytest.raises(PermissionError):
        afr.archive_here(str(place["db"]), str(place["tmp"] / name))


def test_a_part_is_never_written_over(place):
    part = place["backups"] / "x.root.tar"
    part.write_text("someone's file")
    with pytest.raises(FileExistsError):
        afr.archive_here(str(place["db"]), str(part))
    assert part.read_text() == "someone's file"


def test_a_part_comes_back_into_the_apps_folder(place):
    part = place["backups"] / "x.root.tar"
    afr.archive_here(str(place["db"]), str(part))
    target = place["apps"] / "nextcloud" / "db-restored"
    assert afr.restore_here(str(part), str(target))["entries"] >= 4
    assert (target / "base" / "1").read_text() == "rows" and os.path.islink(target / "link")
    with pytest.raises(PermissionError):
        afr.restore_here(str(part), "/etc/kiboto-test")


def _part_with(member_name, data=b"x", linkname=""):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(member_name)
        if linkname:
            info.type, info.linkname = tarfile.SYMTYPE, linkname
        else:
            info.size = len(data)
        tar.addfile(info, None if linkname else io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize("name,link", [("../../escape", ""), ("out", "/etc/passwd")])
def test_a_planted_part_cannot_write_outside(place, name, link):
    part = place["backups"] / "bad.root.tar"
    part.write_bytes(_part_with(name, linkname=link))
    with pytest.raises(tarfile.FilterError):
        afr.restore_here(str(part), str(place["apps"] / "nextcloud" / "db"))
    assert not (place["tmp"] / "escape").exists()


def test_an_absolute_name_lands_inside_the_folder(place):
    part = place["backups"] / "abs.root.tar"
    part.write_bytes(_part_with("/abs/file"))
    target = place["apps"] / "nextcloud" / "db"
    afr.restore_here(str(part), str(target))
    assert (target / "abs" / "file").exists() and not os.path.exists("/abs/file")


# --- the backup's side ---------------------------------------------------------------------------
def test_an_unreadable_folder_goes_to_the_root_service(monkeypatch, tmp_path):
    folder = tmp_path / "db"
    folder.mkdir()
    monkeypatch.setattr(app_backup, "_readable", lambda src: False)
    monkeypatch.setattr(app_backup, "_root_reads", lambda: True)
    monkeypatch.setattr("backend.services.apps_place.roots", lambda: [str(tmp_path.resolve())])
    inspect = {"Mounts": [{"Type": "bind", "Source": str(folder), "Destination": "/var/lib/postgresql/data"}]}
    kept, skipped = app_backup._sort_mounts([inspect], folder_of=lambda n: "")
    assert kept[0]["root"] is True and skipped == []
    # outside the apps' folders the root service would refuse it: named as left out, the rest backed up
    monkeypatch.setattr("backend.services.apps_place.roots", lambda: [str(tmp_path.resolve() / "apps")])
    kept, skipped = app_backup._sort_mounts([inspect], folder_of=lambda n: "")
    assert kept == [] and skipped[0]["reason"] == "not_readable_here"
    monkeypatch.setattr("backend.services.apps_place.roots", lambda: [str(tmp_path.resolve())])
    monkeypatch.setattr(app_backup, "_root_reads", lambda: False)
    kept, skipped = app_backup._sort_mounts([inspect], folder_of=lambda n: "")
    assert kept == [] and skipped[0]["reason"] == "not_readable_here"


def test_the_part_goes_into_the_backup_and_back(monkeypatch, tmp_path):
    from backend import door

    calls = []

    def call(op, **kw):
        calls.append((op, kw))
        if op == "apps.archive_folder":
            with open(kw["part"], "wb") as f:
                f.write(_part_with("./PG_VERSION", b"16\n"))
        return {}

    monkeypatch.setattr(door, "call", call)
    archive = tmp_path / "app.tar.gz"
    mounts = [{"source": "/apps/db", "archive_prefix": "data/mount_0", "root": True}]
    with tarfile.open(archive, "w:gz") as tar:
        app_backup._add_mounts(tar, mounts, str(tmp_path), "abk_x")
    assert not list(tmp_path.glob(".abk_x*"))  # the part does not stay beside the backup
    with tarfile.open(archive, "r:gz") as tar:
        assert tar.getnames() == ["data/mount_0.root.tar"]
        # restored, and nothing was there to keep
        assert app_backup._restore_root_part(tar, "data/mount_0", "/apps/db", str(tmp_path)) == ""
        assert app_backup._restore_root_part(tar, "data/mount_9", "/apps/db", str(tmp_path)) is None
    assert calls[-1][0] == "apps.restore_folder" and calls[-1][1]["target"] == "/apps/db"
    assert not list(tmp_path.glob(".restore-*"))


def test_a_refusal_from_the_root_service_fails_the_backup(monkeypatch, tmp_path):
    from backend import door

    def refused(op, **kw):
        raise door.DoorError("That is not a folder of an app.")

    monkeypatch.setattr(door, "call", refused)
    with tarfile.open(tmp_path / "a.tar.gz", "w:gz") as tar, pytest.raises(OSError, match="did not archive"):
        app_backup._add_mounts(
            tar, [{"source": "/x", "archive_prefix": "data/mount_0", "root": True}], str(tmp_path), "b"
        )


def test_the_door_knows_both_operations():
    from backend.services import host_door

    assert set(host_door.OPERATIONS["apps.archive_folder"].args) == {"folder", "part"}
    assert set(host_door.OPERATIONS["apps.restore_folder"].args) == {"part", "target"}


def test_the_apps_folder_is_where_apps_keep_their_data(monkeypatch, tmp_path):
    from backend.services import apps_place

    monkeypatch.setattr(apps_place, "recorded", lambda: str(tmp_path / "pool" / "appdata"))
    monkeypatch.setattr(apps_place, "root", lambda: (str(tmp_path / "pool" / "appdata"), True))
    monkeypatch.setattr("backend.config.POOL_PATH", str(tmp_path / "main"))
    roots = afr._apps_roots()
    assert os.path.realpath(tmp_path / "pool" / "appdata") in roots
    assert os.path.realpath(tmp_path / "main" / "appdata") in roots and len(roots) == 2


def test_docker_says_which_folders_apps_mount(monkeypatch):
    answers = {
        "/containers/json?all=1": (200, [{"Id": "a"}, {"Id": "b"}, {"Id": "gone"}]),
        "/containers/a/json": (200, {"Mounts": [{"Type": "bind", "Source": "/pool/appdata/nc/html"}]}),
        "/containers/b/json": (
            200,
            {"Mounts": [{"Type": "volume", "Name": "db"}, {"Type": "volume", "Name": "dockers-own"}]},
        ),
        "/containers/gone/json": (404, None),
        "/volumes/db": (200, {"Options": {"o": "bind", "device": "/pool/appdata/nc/db"}}),
        "/volumes/dockers-own": (200, {"Options": {}}),
    }
    monkeypatch.setattr("backend.docker_client.docker_request", lambda method, path: answers[path])
    assert afr._mounted_folders() == {
        os.path.realpath("/pool/appdata/nc/html"),
        os.path.realpath("/pool/appdata/nc/db"),
    }
    monkeypatch.setattr("backend.docker_client.docker_request", lambda method, path: (500, None))
    with pytest.raises(RuntimeError):
        afr._mounted_folders()


def test_a_file_is_not_an_apps_folder_to_archive(place):
    (place["apps"] / "nextcloud" / "notes.txt").write_text("x")
    afr_mounted = {os.path.realpath(place["apps"] / "nextcloud" / "notes.txt")}
    afr._mounted_folders = lambda: afr_mounted  # restored by the fixture's monkeypatch afterwards
    with pytest.raises(ValueError):
        afr.archive_here(str(place["apps"] / "nextcloud" / "notes.txt"), str(place["backups"] / "n.root.tar"))


def test_an_unfinished_part_is_removed(place, monkeypatch):
    def cannot(path, uid, gid):
        raise PermissionError("chown refused")

    monkeypatch.setattr(afr.os, "fchown", cannot)
    part = place["backups"] / "y.root.tar"
    with pytest.raises(PermissionError):
        afr.archive_here(str(place["db"]), str(part))
    assert not part.exists()


def test_the_door_runs_the_root_side(place):
    from backend.services import host_door

    part = place["backups"] / "z.root.tar"
    out = host_door.OPERATIONS["apps.archive_folder"].run(folder=str(place["db"]), part=str(part))
    assert out["bytes"] > 0
    target = place["apps"] / "nextcloud" / "db2"
    assert host_door.OPERATIONS["apps.restore_folder"].run(part=str(part), target=str(target))["entries"] > 0


def test_modes_come_back_as_they_were_without_special_bits(place):
    os.chmod(place["db"], 0o700)
    os.chmod(place["db"] / "PG_VERSION", 0o600)
    part = place["backups"] / "m.root.tar"
    afr.archive_here(str(place["db"]), str(part))
    target = place["apps"] / "nextcloud" / "db-modes"
    afr.restore_here(str(part), str(target))
    assert oct(os.stat(target).st_mode & 0o7777) == "0o700"  # not the default 0755
    assert oct(os.stat(target / "PG_VERSION").st_mode & 0o7777) == "0o600"
    info = tarfile.TarInfo("./suid")
    info.mode = 0o4755
    assert afr._keep_owner(info, str(target)).mode == 0o755  # setuid is never put back


def test_a_restore_is_staged_inside_the_target_not_in_memory(place, monkeypatch):
    """Staged on the target's own filesystem (a big database never goes through /run), and the
    staging folder is gone afterwards, also after a refused part."""
    part = place["backups"] / "x.root.tar"
    afr.archive_here(str(place["db"]), str(part))
    target = place["apps"] / "nextcloud" / "db-restored"
    seen = []
    real_extractall = tarfile.TarFile.extractall

    def spy(self, path=".", *a, **kw):
        seen.append((os.path.realpath(path), oct(os.stat(path).st_mode & 0o777)))
        return real_extractall(self, path, *a, **kw)

    monkeypatch.setattr(tarfile.TarFile, "extractall", spy)
    afr.restore_here(str(part), str(target))
    staged, mode = seen[0]
    assert os.path.dirname(staged) == os.path.realpath(target) and "/run/" not in staged and mode == "0o700"
    assert not [n for n in os.listdir(target) if n.startswith(".kiboto-")]
    bad = place["backups"] / "bad.root.tar"
    bad.write_bytes(_part_with("../../escape"))
    with pytest.raises(tarfile.FilterError):
        afr.restore_here(str(bad), str(target))
    assert not [n for n in os.listdir(target) if n.startswith(".kiboto-")]


def test_a_failed_copy_across_filesystems_keeps_what_was_there(tmp_path, monkeypatch):
    dest = tmp_path / "dest"
    (dest / "data").mkdir(parents=True)
    (dest / "data" / "old").write_text("old rows")
    src = tmp_path / "src"
    (src / "data").mkdir(parents=True)
    (src / "data" / "new").write_text("new rows")
    real_rename = os.rename

    def cross(a, b, *args, **kw):
        if str(a).startswith(str(src)):
            raise OSError(18, "Invalid cross-device link")  # EXDEV
        return real_rename(a, b, *args, **kw)

    def broken_copy(src_path, dir_fd, name):
        os.mkdir(name, dir_fd=dir_fd)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(afr.os, "rename", cross)
    monkeypatch.setattr(afr, "_copy_into_dirfd", broken_copy)
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError, match="No space"):
            afr._place_into_dirfd(str(src / "data"), fd, "data")
    finally:
        os.close(fd)
    assert (dest / "data" / "old").read_text() == "old rows"
    assert sorted(os.listdir(dest)) == ["data"]  # no half copy, nothing left aside


def test_an_entry_is_replaced_only_once_the_new_one_is_in(tmp_path):
    dest = tmp_path / "dest"
    (dest / "data").mkdir(parents=True)
    (dest / "data" / "old").write_text("old rows")
    src = tmp_path / "stage"
    (src / "data").mkdir(parents=True)
    (src / "data" / "new").write_text("new rows")
    fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY)
    try:
        afr._place_into_dirfd(str(src / "data"), fd, "data")
    finally:
        os.close(fd)
    assert os.listdir(dest / "data") == ["new"] and sorted(os.listdir(dest)) == ["data"]
