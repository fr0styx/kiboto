"""Storage re-audit 4 Dec: app restores stay inside the apps' folders (ST-1), shared folders are left
to the share backups (ST-6), a whole-box restore replaces the apps' folders instead of overlaying
them (ST-5), backup-job snapshots and off-site versions from before a freeze stay kept (ST-8)."""

import io
import json
import os
import tarfile
import time

import pytest

from backend import config
from backend.fsutil import reset_protected_dirs
from backend.services import app_backup, box_restore_apps, box_restore_swap, kept_copies

# ---- a crafted app backup archive ----


def _archive(path, mounts):
    """A .tar.gz like an app backup: manifest.json plus data/mount_N/<files> for each (source, files)."""
    manifest = {
        "app_name": "evil",
        "containers": [],
        "mounts": [{"source": src, "archive_prefix": f"data/mount_{i}"} for i, (src, _) in enumerate(mounts)],
    }
    with tarfile.open(path, "w:gz") as tar:
        for name, data in [("manifest.json", json.dumps(manifest).encode())] + [
            (f"data/mount_{i}/{fname}", body.encode())
            for i, (_, files) in enumerate(mounts)
            for fname, body in files.items()
        ]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


@pytest.fixture
def box(tmp_path, monkeypatch):
    """Kiboto's data folder, an apps' folder, a person's folder in a share, and an archive store."""
    tmp = tmp_path.resolve()
    data, apps, homes, backups = tmp / "data", tmp / "pool" / "appdata", tmp / "pool" / "homes" / "alice", tmp / "bk"
    for d in (data, apps / "myapp", homes, backups):
        d.mkdir(parents=True, exist_ok=True)
    (data / "users.db").write_text("the real people")
    (homes / "diary.txt").write_text("alice's own")
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(tmp / "pool")])
    monkeypatch.setattr(app_backup, "restore_roots", lambda: [str(apps)])
    # the configured shares and the people's folders (only these are "shared folders", R5-SECSTORE-1)
    monkeypatch.setattr("backend.services.app_catalog.share_mounts", lambda: {"Media": str(tmp / "pool" / "Media")})
    monkeypatch.setattr("backend.places.homes_root", lambda: str(tmp / "pool" / "homes"))
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: str(backups))
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(tmp / "reg.json"))
    monkeypatch.setattr(app_backup, "_docker_request", lambda *a, **k: (404, {}))
    monkeypatch.setattr(kept_copies, "_in_background", lambda fn, *a: fn(*a))
    reset_protected_dirs()
    yield {"tmp": tmp, "data": data, "apps": apps, "homes": homes, "backups": backups}
    reset_protected_dirs()


def _record(box, mounts, backup_id="abk_evil_1"):
    path = box["backups"] / f"{backup_id}.tar.gz"
    _archive(path, mounts)
    app_backup.save_app_backup_record({"id": backup_id, "app_name": "evil", "filepath": str(path)})
    return backup_id


# ---- ST-1: where an app restore may write ----


def test_a_restore_target_must_be_inside_an_apps_folder(box):
    staged = box["data"] / ".restore-staged"
    assert app_backup.restore_target(str(box["apps"] / "myapp"))[0] == str(box["apps"] / "myapp")
    assert app_backup.restore_target(str(box["apps"] / "new-one"))[1] == ""  # made by the restore
    assert app_backup.restore_target(str(box["data"]))[1] == "kiboto_data"
    assert app_backup.restore_target(str(staged))[1] == "kiboto_data"
    assert app_backup.restore_target(str(box["homes"]))[1] == "shared_folder"
    assert app_backup.restore_target(str(box["apps"]))[1] == "outside_apps_folder"  # never the whole folder
    assert app_backup.restore_target("/etc/kiboto")[1] == "system_folder"
    assert app_backup.restore_target("relative/path")[1] == "system_folder"
    assert app_backup.restore_target(str(box["apps"] / ".." / "homes"))[1] == "shared_folder"


def test_a_link_inside_the_apps_folder_does_not_lead_out(box):
    os.symlink(box["data"], box["apps"] / "sneaky")
    assert app_backup.restore_target(str(box["apps"] / "sneaky"))[1] == "kiboto_data"
    assert app_backup.restore_target(str(box["apps"] / "sneaky" / ".restore-staged"))[1] == "kiboto_data"
    os.symlink(box["homes"], box["apps"] / "to-alice")
    assert app_backup.restore_target(str(box["apps"] / "to-alice"))[1] == "shared_folder"


def test_kiboto_data_inside_an_apps_folder_is_refused_too(box, monkeypatch):
    """Companion: the apps' folder (/mnt/user/appdata) holds Kiboto's own data folder."""
    data = box["apps"] / "kiboto" / "data"
    data.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    reset_protected_dirs()
    assert app_backup.restore_target(str(data))[1] == "kiboto_data"
    assert app_backup.restore_target(str(data / ".restore-staged"))[1] == "kiboto_data"
    # a folder that holds the data folder would move it away
    assert app_backup.restore_target(str(box["apps"] / "kiboto"))[1] == "kiboto_data"
    monkeypatch.setattr(app_backup, "restore_roots", lambda: [str(box["tmp"])])
    assert app_backup.restore_target(str(box["backups"]))[1] == "kiboto_data"  # the archives themselves
    assert app_backup.restore_target(str(box["backups"] / "evil"))[1] == "kiboto_data"


def test_a_crafted_archive_never_writes_into_kiboto_data_or_a_persons_folder(box):
    staged = box["data"] / ".restore-staged"
    bid = _record(
        box,
        [
            (str(staged), {"users.db": "attacker", "staged.json": "{}"}),
            (str(box["data"]), {"users.db": "attacker"}),
            (str(box["homes"]), {"diary.txt": "overwritten"}),
            (str(box["apps"] / "myapp"), {"app.db": "restored"}),
        ],
    )
    res = app_backup.restore_app_backup(bid, recreate_container=False)
    assert not staged.exists()
    assert (box["data"] / "users.db").read_text() == "the real people"
    assert (box["homes"] / "diary.txt").read_text() == "alice's own"
    assert not [n for n in os.listdir(box["homes"].parent) if ".before-restore-" in n]
    assert (box["apps"] / "myapp" / "app.db").read_text() == "restored"
    assert res["restored_mounts"] == [str(box["apps"] / "myapp")]
    assert [r["reason"] for r in res["refused_mounts"]] == ["kiboto_data", "kiboto_data", "shared_folder"]
    assert "Not put back" in res["message"]


def test_the_app_name_from_an_archive_cannot_leave_the_stacks_folder(box):
    assert app_backup._app_name({"app_name": "../../etc"}) == "app"
    assert app_backup._app_name({"app_name": ".."}) == "app"
    assert app_backup._app_name({"app_name": "kuma"}) == "kuma"


def _role_headers(client, role):
    from tests.test_rbac_phase2 import _create_user_with_role

    admin = client.post("/api/auth/login", json={"password": "admin"}).json()["token"]
    return {"Authorization": f"Bearer {_create_user_with_role(client, admin, f'rv4_{role}', role)}"}


@pytest.mark.parametrize("role", ["app_operator", "backup_operator"])
def test_operators_cannot_reach_kiboto_data_through_an_app_restore(client, box, role):
    headers = _role_headers(client, role)
    staged = box["data"] / ".restore-staged"
    bid = _record(box, [(str(staged), {"users.db": "attacker"}), (str(box["data"]), {"users.db": "x"})], f"abk_{role}")
    # the old way to name any folder is gone: such a request is refused outright
    r = client.post(
        f"/api/backup/apps/{bid}/restore",
        headers=headers,
        json={"recreate_container": False, "target_mount_overrides": {str(box["apps"]): str(staged)}},
    )
    assert r.status_code == 422
    r = client.post(f"/api/backup/apps/{bid}/restore", headers=headers, json={"recreate_container": False})
    assert r.status_code == 200, r.text
    assert len(r.json()["result"]["refused_mounts"]) == 2
    assert not staged.exists() and (box["data"] / "users.db").read_text() == "the real people"


# ---- ST-6: shared folders an app reads ----


def test_a_shared_folder_is_left_out_of_an_app_backup(box, tmp_path):
    media = box["tmp"] / "pool" / "Media"
    media.mkdir()
    inspect = {
        "Mounts": [
            {"Type": "bind", "Source": str(media), "Destination": "/media"},
            {"Type": "bind", "Source": str(box["apps"] / "myapp"), "Destination": "/config"},
        ]
    }
    kept, skipped = app_backup._sort_mounts([inspect], folder_of=lambda n: "")
    assert [m["source"] for m in kept] == [str(box["apps"] / "myapp")]
    assert skipped == [{"source": str(media), "destination": "/media", "reason": "shared_folder"}]
    assert app_backup.is_shared_folder(str(media)) and not app_backup.is_shared_folder(str(box["apps"] / "x"))
    assert not app_backup.is_shared_folder(str(tmp_path / "elsewhere"))  # not on the storage at all


def test_an_old_archive_with_a_shared_folder_does_not_swap_the_share(box):
    media = box["tmp"] / "pool" / "Media"
    media.mkdir()
    (media / "new-photo.jpg").write_text("added since")
    bid = _record(box, [(str(media), {"old.jpg": "from last month"})])
    res = app_backup.restore_app_backup(bid, recreate_container=False)
    assert os.listdir(media) == ["new-photo.jpg"]
    assert res["refused_mounts"] == [{"source": str(media), "reason": "shared_folder"}]


def test_a_restore_lists_what_it_kept(box):
    (box["apps"] / "myapp" / "app.db").write_text("live")
    bid = _record(box, [(str(box["apps"] / "myapp"), {"app.db": "restored"})])
    res = app_backup.restore_app_backup(bid, recreate_container=False)
    [kept] = res["kept_before"]
    rows = kept_copies.listing()["copies"]
    assert [(r["path"], r["origin"], r["label"]) for r in rows] == [(kept, "app_restore", "evil")]
    assert rows[0]["size"] == len("live") and rows[0]["files"] == 1


# ---- ST-5: the apps' folders of a whole-box restore ----


@pytest.fixture
def restore_flag(tmp_path, monkeypatch):
    from backend.services import box_restore_flag

    monkeypatch.setattr(box_restore_flag, "FLAG_FILE", str(tmp_path / "box_restore.json"))
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(kept_copies, "_in_background", lambda fn, *a: fn(*a))
    box_restore_apps.begin("/l", "s1")
    return tmp_path


def _docker(containers, stops, status=204):
    def request(method, path, body=None, timeout=15.0, headers=None):
        if method == "GET":
            return 200, containers
        stops.append(path)
        return status, {}

    return request


def test_a_stray_wal_from_an_early_app_does_not_survive_the_restore(restore_flag, monkeypatch):
    from backend import docker_client

    folder = restore_flag / "appdata"
    (folder / "vault").mkdir(parents=True)
    (folder / "vault" / "app.db").write_text("made by the early app")
    (folder / "vault" / "app.db-wal").write_text("stray wal")
    stops = []
    running = [
        {"Id": "a" * 64, "Names": ["/vault"], "Labels": {box_restore_swap.COMPOSE_DIR_LABEL: str(folder / "vault")}},
        {"Id": "b" * 64, "Names": ["/db"], "Mounts": [{"Source": str(folder / "vault" / "pg")}]},
        {"Id": "c" * 64, "Names": ["/other"], "Mounts": [{"Source": str(restore_flag / "elsewhere")}]},
        {"Id": "d" * 64, "Names": ["/kiboto"], "Mounts": [{"Source": str(folder)}]},  # Kiboto itself
    ]
    monkeypatch.setattr(docker_client, "request", _docker(running, stops))

    def restore_into(stage):
        os.makedirs(os.path.join(stage, "vault"))
        with open(os.path.join(stage, "vault", "app.db"), "w") as f:
            f.write("from the backup")

    res = box_restore_swap.replace_folder(str(folder), restore_into)
    assert sorted(os.listdir(folder / "vault")) == ["app.db"]
    assert (folder / "vault" / "app.db").read_text() == "from the backup"
    with open(os.path.join(res["kept"], "vault", "app.db-wal")) as f:
        assert f.read() == "stray wal"  # kept, not deleted
    assert stops == [f"/containers/{'a' * 64}/stop?t=30", f"/containers/{'b' * 64}/stop?t=30"]
    assert res["stopped"] == ["vault", "db"]
    assert box_restore_swap.replaced() == [str(folder)]
    assert [r["origin"] for r in kept_copies.listing()["copies"]] == ["box_restore"]
    assert not [n for n in os.listdir(folder) if n.startswith(box_restore_swap.STAGE_PREFIX)]


def test_a_restore_that_fails_or_an_app_that_will_not_stop_changes_nothing(restore_flag, monkeypatch):
    from backend import docker_client

    folder = restore_flag / "appdata"
    folder.mkdir()
    (folder / "app.db").write_text("live")

    def broken(stage):
        open(os.path.join(stage, "half"), "w").close()
        raise OSError("restic: no space left")

    monkeypatch.setattr(docker_client, "request", _docker([], []))
    with pytest.raises(OSError):
        box_restore_swap.replace_folder(str(folder), broken)
    assert os.listdir(folder) == ["app.db"]
    stuck = [{"Id": "e" * 64, "Names": ["/stuck"], "Labels": {box_restore_swap.COMPOSE_DIR_LABEL: str(folder / "x")}}]
    monkeypatch.setattr(docker_client, "request", _docker(stuck, [], status=500))
    with pytest.raises(RuntimeError, match="could not be stopped"):
        box_restore_swap.replace_folder(str(folder), lambda stage: open(os.path.join(stage, "x"), "w").close())
    assert os.listdir(folder) == ["app.db"] and box_restore_swap.replaced() == []


def test_an_unfinished_stage_from_before_is_cleared_and_docker_away_stops_nothing(restore_flag, monkeypatch):
    from backend import docker_client

    folder = restore_flag / "appdata"
    (folder / f"{box_restore_swap.STAGE_PREFIX}old").mkdir(parents=True)

    def away(*a, **k):
        raise docker_client.DockerUnavailable(0, "no socket")

    monkeypatch.setattr(docker_client, "request", away)
    res = box_restore_swap.replace_folder(str(folder), lambda stage: open(os.path.join(stage, "a"), "w").close())
    assert os.listdir(folder) == ["a"] and res == {"kept": "", "stopped": [], "restarted": []}


def test_kiboto_own_folder_inside_the_apps_folder_is_never_swapped(restore_flag, monkeypatch):
    """Companion keeps its data folder in the apps' folder (/mnt/user/appdata/kiboto/data)."""
    folder = restore_flag / "appdata"
    data = folder / "kiboto" / "data"
    data.mkdir(parents=True)
    (data / "users.db").write_text("live people")
    (folder / "kuma").mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(box_restore_swap, "stop_apps_in", lambda p: [])
    reset_protected_dirs()
    try:
        assert box_restore_swap.kiboto_entries(str(folder)) == ("kiboto",)

        def restore_into(stage):
            os.makedirs(os.path.join(stage, "kiboto", "data"))
            with open(os.path.join(stage, "kiboto", "data", "users.db"), "w") as f:
                f.write("old people")
            os.makedirs(os.path.join(stage, "kuma"))

        res = box_restore_swap.replace_folder(str(folder), restore_into)
        assert (data / "users.db").read_text() == "live people"
        assert sorted(n for n in os.listdir(folder) if n[0] != ".") == ["kiboto", "kuma"]
        assert os.listdir(res["kept"]) == ["kuma"]
        with pytest.raises(RuntimeError, match="Kiboto's own data"):
            box_restore_swap.replace_folder(str(data), restore_into)
    finally:
        reset_protected_dirs()


def test_the_files_step_restores_an_apps_folder_into_a_stage_once(restore_flag, monkeypatch):
    from backend.services import box_restore
    from backend.services import offsite_backup as ob

    apps, family = str(restore_flag / "appdata"), str(restore_flag / "family")
    os.makedirs(apps)
    monkeypatch.setattr(box_restore_apps, "_apps_root", lambda: apps)
    monkeypatch.setattr(ob, "_in_storage", lambda p: True)
    monkeypatch.setattr(ob, "get_repo", lambda rid: {"id": "usb", "name": "USB", "location": "/l"})
    monkeypatch.setattr(ob, "snapshots", lambda rid: [{"id": "abcd1234", "time": "t", "paths": [family, apps]}])
    monkeypatch.setattr(ob, "_start", lambda rid, fn, *a, **k: fn(*a, **k))
    monkeypatch.setattr(box_restore_swap, "stop_apps_in", lambda p: [])
    box_restore_apps.mark("files_pending", apps_overwrite="always")
    targets = []

    def run(repo, args, **kw):
        target = args[args.index("--target") + 1]
        targets.append((args[2], target))
        if target != family:
            open(os.path.join(target, "restored"), "w").close()
        return 0, ""

    monkeypatch.setattr(ob, "_run", run)
    box_restore.start_files_restore("usb")
    (src, stage), (src2, target2) = targets
    assert src == f"abcd1234:{apps}" and os.path.dirname(stage) == apps
    assert os.path.basename(stage).startswith(box_restore_swap.STAGE_PREFIX)
    assert (src2, target2) == (f"abcd1234:{family}", family)
    assert os.listdir(apps) == ["restored"]
    # a files step run again does not replace the apps' folder a second time
    box_restore_apps.mark("files_pending")
    assert box_restore_apps.overwrite_modes([apps, family]) == {apps: "never", family: "never"}


# ---- ST-8: copies from before a freeze ----


class _Pal:
    def __init__(self, names):
        self.names = list(names)
        self.deleted = []

    def list_snapshots(self, pool_id):
        return [{"name": n} for n in self.names]

    def delete_snapshot(self, pool_id, name):
        self.deleted.append(name)
        return {"status": "ok"}


def _job_names(stamps):
    return [f"photos@backup-{time.strftime('%Y%m%d-%H%M%S', time.localtime(s))}" for s in stamps]


def test_job_snapshots_from_before_a_freeze_stay_kept_after_it_is_lifted(tmp_path, monkeypatch):
    from backend.services import backup_engine, restore_pins

    monkeypatch.setattr(restore_pins, "DATA_DIR", str(tmp_path))
    now = time.time()
    stamps = [now - h * 3600 for h in (50, 40, 30, 20, 10)]  # oldest first
    names = _job_names(stamps)
    pal = _Pal(names)
    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: pal)
    restore_pins.record_freeze(now - 25 * 3600)  # between the third and the fourth
    restore_pins.record_release(now - 3600)
    pruned = backup_engine.prune_job_snapshots("pool", "photos", 2)
    assert names[2] not in pruned  # the newest from before the freeze
    assert pruned == names[:2]
    # without a freeze, only the count counts
    os.remove(restore_pins.pins_file())
    pal2 = _Pal(names)
    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: pal2)
    assert backup_engine.prune_job_snapshots("pool", "photos", 2) == names[:3]


def test_a_job_snapshots_time_is_read_from_its_name():
    from backend.services import backup_engine

    t = time.mktime(time.strptime("20261204-101500", "%Y%m%d-%H%M%S"))
    assert backup_engine._job_snapshot_time("photos@backup-20261204-101500") == t
    assert backup_engine._job_snapshot_time("photos_20261204_101500") == t
    assert backup_engine._job_snapshot_time("photos@manual") is None
    assert backup_engine._job_snapshot_time("photos@backup-20261399-999999") is None


def test_off_site_versions_are_not_forgotten_while_a_freeze_is_remembered(tmp_path, monkeypatch):
    from backend.services import offsite_backup as ob
    from backend.services import ransomware_guard, restore_pins

    monkeypatch.setattr(restore_pins, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ransomware_guard.RansomwareGuard, "frozen", property(lambda self: False))
    ran = []
    monkeypatch.setattr(ob, "run_restic", lambda repo, args, **kw: ran.append(args) or "")
    assert ob._pruning_held() is False
    ob._forget_settings({"id": "r"})
    assert len(ran) == 1
    restore_pins.record_freeze(time.time() - 60)
    restore_pins.record_release()
    assert ob._pruning_held() is True
    ob._forget_settings({"id": "r"})
    assert len(ran) == 1  # nothing forgotten for PIN_DAYS after the freeze
