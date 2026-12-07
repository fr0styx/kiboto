"""Older faults the Kiboto OS test machine showed: a share with no SMB or NFS export snapshotted on
the wrong pool, schedules of deleted shares failing every hour, an app restored under its backup's
label, and the file server's own lines logged as left out at every settings write."""

import io
import json
import logging
import os
import tarfile
from types import SimpleNamespace

import pytest

from backend import config
from backend.hardware.pal import base as pal_base
from backend.hardware.pal import generic_linux as gl
from backend.hardware.pal import pool_registry
from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter
from backend.services import app_backup, samba_trusted
from backend.services import snapshot_service as snaps


# --- 3. a share with no SMB or NFS export ---------------------------------------------------------
@pytest.fixture
def two_pools(tmp_path, monkeypatch):
    main = tmp_path / "storage"
    rows = [{"name": n, "fs_type": "btrfs", "mountpoint": str(main / n), "ejected": False} for n in ("first", "second")]
    for r in rows:
        os.makedirs(r["mountpoint"])
    monkeypatch.setattr(pool_registry, "load", lambda: [dict(r) for r in rows])
    monkeypatch.setattr(pool_registry, "find", lambda n: next((dict(r) for r in rows if r["name"] == n), None))
    monkeypatch.setattr(gl, "fs_of", lambda path: "btrfs")
    monkeypatch.setattr(pal_base, "storage_tools", lambda: {"btrfs": True})
    monkeypatch.setattr(gl, "zfs_mounts", lambda *a, **_kw: {})  # never this machine's mounts
    monkeypatch.setattr(gl, "is_mount_point", lambda p, *a, **_kw: True)  # both pools are mounted
    adapter = GenericLinuxStorageAdapter(pool_path=str(main))
    monkeypatch.setattr(adapter, "list_shares", lambda: [])  # no file server lists it
    ran = []

    def run(cmd):
        ran.append(cmd)
        if cmd[:3] == ["btrfs", "subvolume", "snapshot"]:
            os.makedirs(cmd[-1], exist_ok=True)
        return 0, "", ""

    monkeypatch.setattr(adapter, "_run_cmd", run)
    return SimpleNamespace(main=main, adapter=adapter, ran=ran)


def test_an_unexported_share_is_snapshotted_on_the_pool_its_folder_is_on(two_pools):
    a = two_pools.adapter
    (two_pools.main / "second" / "scans").mkdir()
    (two_pools.main / "second" / "@shares" / "notes").mkdir(parents=True)
    assert a.snapshot_pool_of("scans") == "second" and a.snapshot_pool_of("notes") == "second"
    assert a.snapshot_pool_of("nowhere") == "" and a.snapshot_pool_of("..") == ""
    res = a.create_snapshot("first", "scans", "scans@auto-1")  # the first pool, as the schedule said
    assert res["status"] == "created"
    assert two_pools.ran[-1][-2:] == [
        str(two_pools.main / "second" / "scans"),
        str(two_pools.main / "second" / "@snapshots" / "scans@auto-1"),
    ]


# --- 4. schedules of deleted shares ---------------------------------------------------------------
class Shares:
    def __init__(self, pool, names):
        self.pool, self.names = pool, names

    def list_shares(self):
        if self.names is None:
            raise OSError("no file server answers")
        return [SimpleNamespace(name=n, mountpoint=str(self.pool / n)) for n in self.names]

    def snapshot_pool_of(self, share):
        return ""

    def list_pools(self):
        return [SimpleNamespace(id="tank")]

    def get_pool_path(self, pool_id):
        return str(self.pool)


@pytest.fixture
def schedules(tmp_path, monkeypatch):
    monkeypatch.setattr(snaps, "SCHEDULES_FILE", str(tmp_path / "schedules.json"))
    monkeypatch.setattr(snaps, "_set_previous_versions", lambda share, on: None)
    monkeypatch.setattr("backend.places.recorded", lambda kind: "")
    pool = tmp_path / "tank"
    (pool / "photos").mkdir(parents=True)
    (pool / "scans").mkdir()  # a share with no SMB or NFS export
    names = ("photos", "scans", "gone", "homes")
    snaps.atomic_write_json(snaps.SCHEDULES_FILE, {"schedules": {n: {"share": n, "every": "hourly"} for n in names}})
    return pool


def _left():
    return sorted(s["share"] for s in snaps.list_schedules())


def test_at_start_a_schedule_whose_share_is_gone_is_removed_and_said(schedules, caplog):
    with caplog.at_level(logging.WARNING, logger=snaps.logger.name):
        assert snaps.drop_gone_schedules(Shares(schedules, ["photos"])) == ["gone"]
    assert _left() == ["homes", "photos", "scans"]
    assert "gone" in caplog.text and "no longer exists" in caplog.text


@pytest.mark.parametrize("names", [None, []])
def test_a_share_list_that_cannot_be_read_keeps_every_schedule(schedules, names):
    assert snaps.drop_gone_schedules(Shares(schedules, names)) == []
    assert _left() == ["gone", "homes", "photos", "scans"]


def test_a_folder_that_cannot_be_looked_for_keeps_its_schedule(schedules, monkeypatch):
    def broken(share, pal=None, pool_id=None):
        raise PermissionError("can't look")

    monkeypatch.setattr(snaps, "share_root", broken)
    assert snaps.drop_gone_schedules(Shares(schedules, ["photos"])) == []


def test_deleting_a_share_removes_its_schedule(schedules, monkeypatch):
    from backend.api import storage

    adapter = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False),
        delete_share=lambda name: {"status": "deleted", "name": name},
    )
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr("backend.services.share_access.forget_share", lambda name: False)
    monkeypatch.setattr("backend.services.share_limits.forget", lambda name: None)
    assert storage.delete_storage_share("gone")["status"] == "deleted"
    assert _left() == ["homes", "photos", "scans"]


# --- 5. an app restored under its own name --------------------------------------------------------
def _archive(path, manifest):
    with tarfile.open(path, "w:gz") as tar:
        for name, data in (("manifest.json", json.dumps(manifest).encode()), ("docker-compose.yml", b"services: {}\n")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


@pytest.mark.parametrize(
    ("manifest", "real"),
    [
        ({"app_name": "Before the move", "container_name": "kuma", "containers": []}, "kuma"),
        ({"app_name": "nightly", "stack": "immich", "containers": ["immich_server"]}, "immich"),
        ({"app_name": "kuma"}, "kuma"),  # an archive from before: its app_name is all there is
    ],
)
def test_a_restore_uses_the_apps_own_name_not_the_backups_label(tmp_path, monkeypatch, manifest, real):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(tmp_path / "reg.json"))
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(app_backup, "_docker_request", lambda *a, **k: (404, {}))
    path = tmp_path / "abk_1.tar.gz"
    _archive(path, {**manifest, "mounts": []})
    app_backup.save_app_backup_record({"id": "abk_1", "app_name": manifest["app_name"], "filepath": str(path)})
    res = app_backup.restore_app_backup("abk_1", recreate_container=False)
    assert res["app_name"] == real
    assert os.listdir(data / "stacks") == [real]


# --- 6. the file server's own lines are not "left out" at every write -----------------------------
def _write(tmp_path, monkeypatch, text):
    src, dest = tmp_path / "smb.conf", tmp_path / "etc" / "kiboto.conf"
    src.write_text(text)
    monkeypatch.setattr("backend.places.homes_root", lambda: "/mnt/tank/homes")
    monkeypatch.setattr(samba_trusted, "_inside_storage", lambda p: p)
    samba_trusted.write(str(src), str(dest), ["   private dir = /door/private", "   passdb backend = tdbsam"])
    return dest.read_text()


def test_the_doors_own_global_lines_are_replaced_without_a_word(tmp_path, monkeypatch, caplog):
    conf = "[global]\n   workgroup = HOME\n   private dir = /var/x\n   passdb backend = tdbsam\n   log level = 3\n"
    with caplog.at_level(logging.WARNING, logger=samba_trusted.logger.name):
        out = _write(tmp_path, monkeypatch, conf)
    assert "left out" not in caplog.text
    assert "private dir = /door/private" in out and "/var/x" not in out and "log level" not in out


def test_a_line_left_out_is_said_once_not_at_every_write(tmp_path, monkeypatch, caplog):
    conf = "[global]\n   workgroup = HOME\n   root preexec = /bin/id\n"
    with caplog.at_level(logging.WARNING, logger=samba_trusted.logger.name):
        _write(tmp_path, monkeypatch, conf)
        _write(tmp_path, monkeypatch, conf + "   username map script = /x\n")
    said = [r.getMessage() for r in caplog.records if "left out" in r.getMessage()]
    assert len(said) == 2 and "root preexec" in said[0] and "username map script" in said[1]


def test_kibotos_snapshot_name_format_reaches_samba_and_nothing_else_with_a_percent(tmp_path, monkeypatch):
    share = "[family]\n   path = /mnt/tank/family\n   vfs objects = shadow_copy2\n"
    out = _write(tmp_path, monkeypatch, share + "   shadow:format = family@auto-%Y%m%d-%H%M\n")
    assert "shadow:format = family@auto-%Y%m%d-%H%M" in out
    out = _write(tmp_path, monkeypatch, share + "   shadow:format = family-auto-%Y%m%d-%H%M\n")
    assert "shadow:format = family-auto-%Y%m%d-%H%M" in out
    for bad in ("%S@auto-%Y%m%d-%H%M", "family@auto-%Y%m%d-%H%M %U", "@GMT-%Y.%m.%d-%H.%M.%S"):
        out = _write(tmp_path, monkeypatch, share + f"   shadow:format = {bad}\n")
        assert "shadow:format" not in out
