"""Review of the 4 Dec fixes (R5-SECSTORE-1, R5-APPSVM-1, R5-SECSTORE-11): one rule for an app's own
folders, the same for a backup, the copy before an update and a restore. Data in an app's own Compose
folder and in a pool's or disk's appdata (/mnt/<pool>/appdata) is backed up and put back; only a
configured share or a person's folder is "a shared folder"; a restore writes only through the folder
it checked."""

import io
import json
import os
import tarfile

import pytest

from backend import config
from backend.fsutil import reset_protected_dirs
from backend.services import app_backup, kept_copies

WORKING_DIR = "com.docker.compose.project.working_dir"


@pytest.fixture
def mnt(tmp_path, monkeypatch):
    """An Unraid-like /mnt: the user share folder with appdata, a Compose stack inside the "stacks"
    share, a Photos share, a person's folder, and two pools' appdata (cache, nvme)."""
    t = tmp_path.resolve()
    root = t / "mnt"
    user = root / "user"
    d = {
        "t": t,
        "mnt": root,
        "user": user,
        "appdata": user / "appdata",
        "stack": user / "stacks" / "immich",
        "photos": user / "Photos",
        "homes": user / "homes",
        "nvme": root / "nvme" / "appdata" / "plex",
        "cache": root / "cache" / "appdata" / "kuma",
        "data": t / "data",
        "bk": t / "bk",
    }
    for p in ("appdata", "photos", "nvme", "cache", "data", "bk"):
        d[p].mkdir(parents=True, exist_ok=True)
    (d["stack"] / "postgres").mkdir(parents=True)
    (d["stack"] / "compose.yaml").write_text("services: {}\n")
    (d["stack"] / "postgres" / "PG_VERSION").write_text("16")
    (d["homes"] / "alice").mkdir(parents=True)
    (d["nvme"] / "library.db").write_text("plex library")
    (d["cache"] / "kuma.db").write_text("kuma")
    (d["photos"] / "beach.jpg").write_text("family photo")
    monkeypatch.setattr(app_backup, "MNT", str(root), raising=False)
    monkeypatch.setattr(app_backup, "POOL_PATH", str(user))
    monkeypatch.setattr(config, "DATA_DIR", str(d["data"]))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(user), str(root)])
    monkeypatch.setattr("backend.services.apps_place.roots", lambda: [str(d["appdata"])])
    monkeypatch.setattr("backend.services.app_catalog.default_storage_root", lambda: str(d["appdata"]))
    shares = {"stacks": str(user / "stacks"), "Photos": str(d["photos"])}
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: shares)
    monkeypatch.setattr("backend.places.homes_root", lambda: str(d["homes"]))
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: str(d["bk"]))
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(t / "reg.json"))
    monkeypatch.setattr(kept_copies, "_in_background", lambda fn, *a: fn(*a))
    reset_protected_dirs()
    yield d
    reset_protected_dirs()


def _bind(src, dst):
    return {"Type": "bind", "Source": str(src), "Destination": dst, "RW": True}


def _inspect(name, mounts, working_dir=""):
    labels = {WORKING_DIR: str(working_dir)} if working_dir else {}
    return {
        "Id": f"{name}-id",
        "Name": f"/{name}",
        "Config": {"Image": f"{name}:1", "Labels": labels},
        "State": {"Running": False},
        "Mounts": mounts,
    }


def _docker(monkeypatch, info):
    def request(method, path, *a, **k):
        if method == "GET" and path.startswith("/containers/"):
            return 200, info
        return 204, {}

    monkeypatch.setattr(app_backup, "_docker_request", request)


def _immich(mnt):
    return _inspect(
        "immich-db",
        [_bind(mnt["stack"] / "postgres", "/var/lib/postgresql/data"), _bind(mnt["photos"], "/photos")],
        mnt["stack"],
    )


# ---- R5-SECSTORE-1: backed up ----


def test_a_compose_folder_bind_is_backed_up_and_a_real_share_is_left_out(mnt, monkeypatch):
    _docker(monkeypatch, _immich(mnt))
    rec = app_backup.create_app_backup("immich-db")
    assert [m["source"] for m in rec["mounts"]] == [str(mnt["stack"] / "postgres")]
    assert rec["skipped"] == [{"source": str(mnt["photos"]), "destination": "/photos", "reason": "shared_folder"}]
    with tarfile.open(rec["filepath"]) as tar:
        manifest = json.load(tar.extractfile("manifest.json"))
        assert manifest["compose_dirs"] == [str(mnt["stack"])]
        assert tar.extractfile("data/mount_0/PG_VERSION").read() == b"16"


def test_a_named_pools_appdata_is_backed_up(mnt, monkeypatch):
    _docker(monkeypatch, _inspect("plex", [_bind(mnt["nvme"], "/config")]))
    rec = app_backup.create_app_backup("plex")
    assert [m["source"] for m in rec["mounts"]] == [str(mnt["nvme"])] and rec["skipped"] == []


# ---- R5-SECSTORE-1: put back ----


def test_the_compose_folder_and_the_pools_appdata_are_restored(mnt, monkeypatch):
    info = _inspect(
        "immich-db",
        [_bind(mnt["stack"] / "postgres", "/var/lib/postgresql/data"), _bind(mnt["nvme"], "/x")],
        mnt["stack"],
    )
    _docker(monkeypatch, info)
    rec = app_backup.create_app_backup("immich-db")
    (mnt["stack"] / "postgres" / "PG_VERSION").write_text("broken by an update")
    (mnt["nvme"] / "library.db").write_text("broken")
    res = app_backup.restore_app_backup(rec["id"], recreate_container=False)
    assert res["refused_mounts"] == []
    assert sorted(res["restored_mounts"]) == sorted([str(mnt["stack"] / "postgres"), str(mnt["nvme"])])
    assert (mnt["stack"] / "postgres" / "PG_VERSION").read_text() == "16"
    assert (mnt["nvme"] / "library.db").read_text() == "plex library"
    assert len(res["kept_before"]) == 2


def _old_archive(mnt, manifest_extra, inspects=None):
    """An archive made before compose_dirs was recorded."""
    path = mnt["bk"] / "old.tar.gz"
    manifest = {"app_name": "immich", "containers": [], **manifest_extra}
    manifest["mounts"] = [{"source": str(mnt["stack"] / "postgres"), "archive_prefix": "data/mount_0"}]
    files = [("manifest.json", json.dumps(manifest).encode()), ("data/mount_0/PG_VERSION", b"15")]
    if inspects is not None:
        files.append(("container_inspect.json", json.dumps(inspects).encode()))
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    app_backup.save_app_backup_record({"id": "abk_old", "app_name": "immich", "filepath": str(path)})
    return "abk_old"


def test_an_archive_from_before_puts_the_compose_folder_back(mnt, monkeypatch):
    """An older backup's Compose folder is its container's as it is now (never the archive's own
    manifest or labels, which a changed archive could fill in)."""
    stack = str(mnt["stack"])
    bid = _old_archive(mnt, {"working_dir": stack}, [{"Config": {"Labels": {WORKING_DIR: stack}}}])
    app_backup.save_app_backup_record(
        {"id": bid, "app_name": "immich", "filepath": str(mnt["bk"] / "old.tar.gz"), "containers": ["immich-db"]}
    )
    _docker(monkeypatch, _inspect("immich-db", [], stack))
    res = app_backup.restore_app_backup(bid, recreate_container=False)
    assert res["restored_mounts"] == [str(mnt["stack"] / "postgres")] and res["refused_mounts"] == []
    assert (mnt["stack"] / "postgres" / "PG_VERSION").read_text() == "15"


def test_without_a_known_compose_folder_an_old_archive_still_refuses_it(mnt):
    bid = _old_archive(mnt, {})
    res = app_backup.restore_app_backup(bid, recreate_container=False)
    assert res["refused_mounts"] == [{"source": str(mnt["stack"] / "postgres"), "reason": "shared_folder"}]
    assert (mnt["stack"] / "postgres" / "PG_VERSION").read_text() == "16"


def test_a_real_share_is_never_restored(mnt):
    target, why = app_backup.restore_target(str(mnt["photos"] / "album"), [str(mnt["stack"])])
    assert (target, why) == ("", "shared_folder")
    assert app_backup.is_shared_folder(str(mnt["photos"]))
    assert not app_backup.is_shared_folder(str(mnt["stack"] / "postgres"), [str(mnt["stack"])])
    assert not app_backup.is_shared_folder(str(mnt["nvme"]))
    assert not app_backup.is_shared_folder(str(mnt["t"] / "elsewhere"))  # not on the storage at all


# ---- ST-1's protections still hold with Compose folders from an archive ----


def test_a_compose_folder_from_an_archive_cannot_widen_what_a_restore_reaches(mnt, monkeypatch):
    alice = mnt["homes"] / "alice"
    (alice / "compose.yaml").write_text("services: {}\n")
    (mnt["user"] / "loose").mkdir()
    for wd, target in [
        (alice, alice / "diary"),  # a person's folder, even with a Compose file in it
        (mnt["photos"], mnt["photos"] / "album"),  # a share itself
        (mnt["user"] / "stacks", mnt["user"] / "stacks" / "x"),  # a share that holds stacks
        (mnt["user"], mnt["user"] / "Photos"),  # the storage folder
        (mnt["mnt"] / "nvme", mnt["mnt"] / "nvme" / "media"),  # a pool's top
        (mnt["user"] / "loose", mnt["user"] / "loose" / "x"),  # no Compose file: not a Compose folder
        (mnt["t"] / "gone", mnt["t"] / "gone" / "x"),  # gone and not on the storage
    ]:
        assert app_backup.restore_target(str(target), [str(wd)])[0] == "", wd
    # a folder that is gone but was on the storage may be made again
    gone = mnt["user"] / "stacks" / "old-app"
    assert app_backup.restore_target(str(gone / "db"), [str(gone)]) == (str(gone / "db"), "")
    # Kiboto's own data is refused whatever the Compose folder
    monkeypatch.setattr(config, "DATA_DIR", str(mnt["stack"] / "data"))
    reset_protected_dirs()
    assert app_backup.restore_target(str(mnt["stack"] / "data"), [str(mnt["stack"])])[1] == "kiboto_data"
    # a fixed apps' folder itself is never replaced whole; a link out of the Compose folder is resolved
    assert app_backup.restore_target(str(mnt["appdata"]))[1] == "outside_apps_folder"
    assert app_backup.restore_target(str(mnt["mnt"] / "cache" / "appdata"))[1] == "outside_apps_folder"
    os.symlink(mnt["photos"], mnt["stack"] / "pics")
    assert app_backup.restore_target(str(mnt["stack"] / "pics"), [str(mnt["stack"])])[1] == "shared_folder"


# ---- R5-APPSVM-1: the copy before an update uses the same rule ----


def test_the_update_guard_keeps_a_pools_appdata_and_the_compose_folder(mnt):
    kuma = _inspect("kuma", [_bind(mnt["cache"], "/app/data"), _bind(mnt["photos"], "/photos")])
    kept, skipped = app_backup.guard_folders([kuma])
    assert kept == [str(mnt["cache"])]
    assert skipped == [{"source": str(mnt["photos"]), "destination": "/photos", "reason": "kept_as_is"}]
    kept, _ = app_backup.guard_folders([_immich(mnt)])
    assert kept == [str(mnt["stack"] / "postgres")]
    assert str(mnt["stack"]) in app_backup.data_roots([_immich(mnt)])
    assert str(mnt["user"] / "stacks") not in app_backup.data_roots([_immich(mnt)])


def test_a_pool_or_person_bound_whole_is_left_as_it_is_before_an_update(mnt):
    info = _inspect("files", [_bind(mnt["mnt"] / "nvme", "/pool"), _bind(mnt["homes"] / "alice", "/home")])
    kept, skipped = app_backup.guard_folders([info])
    assert kept == [] and [s["reason"] for s in skipped] == ["kept_as_is", "kept_as_is"]


# ---- R5-SECSTORE-11: the restore writes only through the folder it checked ----


def test_a_folder_swapped_for_a_link_after_the_check_is_not_written(mnt):
    app = mnt["appdata"] / "vault"
    (app / "db").mkdir(parents=True)
    elsewhere = mnt["t"] / "elsewhere"
    (elsewhere / "db").mkdir(parents=True)
    (elsewhere / "db" / "keep.txt").write_text("not the app's")
    target, why = app_backup.restore_target(str(app / "db"))
    assert why == ""
    os.rename(app, mnt["appdata"] / "vault.moved")
    os.symlink(elsewhere, app)  # an app that binds appdata swaps a part of the path
    data = b"from the archive"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo("data/mount_0/new.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    buf.seek(0)
    with tarfile.open(fileobj=buf) as tar, pytest.raises(OSError):
        app_backup._restore_mount(tar, "data/mount_0", target)
    assert os.listdir(elsewhere / "db") == ["keep.txt"]
    assert not [n for n in os.listdir(elsewhere) if ".before-restore-" in n]


@pytest.mark.parametrize("root_service", [False, True])
def test_restore_refreshes_the_directory_listing_after_extraction(tmp_path, monkeypatch, root_service):
    """A directory FD opened before extraction can still list the empty stage on some filesystems."""
    from backend.services import app_folders_root

    target = tmp_path / "db"
    stage = target / "stage"
    stage.mkdir(parents=True)
    parent_fd, target_fd = app_backup._pin(str(target.resolve()))
    stage_fd = os.open("stage", os.O_RDONLY | os.O_DIRECTORY, dir_fd=target_fd)
    try:
        (target / "old").write_text("before")
        (stage / "current").write_text("from backup")
        listdir = os.listdir

        def stale(path="."):
            return [] if path in (target_fd, stage_fd) else listdir(path)

        with monkeypatch.context() as patch:
            patch.setattr(os, "listdir", stale)
            if root_service:
                kept = app_folders_root._swap_entries(target_fd, stage_fd, "stage", str(target), str(tmp_path), "db")
            else:
                kept = app_backup._swap_pinned(parent_fd, target_fd, stage_fd, "stage", str(target))
        assert (target / "current").read_text() == "from backup"
        assert not (target / "old").exists()
        assert (tmp_path / kept / "old").read_text() == "before"
    finally:
        for fd in (stage_fd, target_fd, parent_fd):
            os.close(fd)
