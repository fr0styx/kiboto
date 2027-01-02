"""Revert to the previous version (OPS-01/02/04 follow-up)."""

import sqlite3
from pathlib import Path

import pytest

from backend import config
from backend.services import data_snapshot, self_updater


def _db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
    conn.execute("DELETE FROM t")
    conn.executemany("INSERT INTO t VALUES (?)", [(r,) for r in rows])
    conn.commit()
    conn.close()


def _rows(path):
    with sqlite3.connect(path) as conn:
        return [r[0] for r in conn.execute("SELECT v FROM t")]


class FakeDocker:
    def __init__(self, health="healthy", image_present=True):
        self.calls = []
        self.health = health
        self.image_present = image_present
        self.original_running = False

    def __call__(self, method, path, body=None, timeout=30.0):
        self.calls.append((method, path, body))
        if method == "GET" and path.endswith("-self-updater/json"):
            return 404, {}
        if method == "GET" and path == "/containers/kiboto-toolkit/json":
            return 200, {
                "Id": "cur123",
                "Image": "sha256:new",
                "Config": {"Env": [], "Image": "ghcr.io/x:latest"},
                "HostConfig": {},
                "Mounts": [{"Destination": "/app/data", "Source": "/host/data", "RW": True, "Type": "bind"}],
            }
        if method == "POST" and path == "/containers/cur123/start":
            self.original_running = True
        if method == "GET" and path == "/containers/cur123/json":
            return 200, {"Id": "cur123", "Name": "/kiboto-toolkit", "State": {"Running": self.original_running}}
        if path == "/containers/cur123/exec" and body["Cmd"] == ["python3", "-c", self_updater._HEALTH_PROBE]:
            return 201, {"Id": "check-original"}
        if path == "/exec/check-original/start":
            return 200, {"status": "ok" if self.original_running else "starting"}
        if path.startswith("/containers/cur123/top?"):
            return 200, {"Processes": [["1", "python3"]]}
        if method == "GET" and path.startswith("/images/"):
            if "sha256:old" in path and not self.image_present:
                return 404, {}
            return 200, {"Config": {"Labels": {"org.opencontainers.image.version": "1.9.3"}}}
        if method == "POST" and path.startswith("/containers/create"):
            return 201, {"Id": "new123456789"}
        if method == "GET" and path == "/containers/new123456789/json":
            return 200, {"State": {"Running": True, "Health": {"Status": self.health}}}
        return 204, {}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    # sleeping moves a fake clock, so the health dwell (OPS-6) passes instantly
    clock = {"t": 1000.0}
    monkeypatch.setattr(self_updater.time, "time", lambda: clock["t"])
    monkeypatch.setattr(self_updater.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))


def test_revert_restores_old_data_and_keeps_a_safety_snapshot(tmp_path, monkeypatch):
    _db(tmp_path / "users.db", ["v1.9.2 data"])
    old = data_snapshot.take_snapshot(
        str(tmp_path), "from-1.9.2", extra={"from_version": "1.9.2", "from_image": "sha256:old"}
    )
    _db(tmp_path / "users.db", ["v1.9.3 data"])
    fake = FakeDocker()
    monkeypatch.setattr(self_updater, "_docker_request", fake)

    self_updater.apply_update_from_helper("kiboto-toolkit", "sha256:old", 0.0, data_dir=str(tmp_path), restore_from=old)

    assert _rows(tmp_path / "users.db") == ["v1.9.2 data"]
    create = next(b for m, p, b in fake.calls if p == "/containers/create?name=kiboto-toolkit")
    assert create["Image"] == "sha256:old"
    kinds = [s.get("kind") for s in data_snapshot.list_snapshots(str(tmp_path))]
    assert "revert" in kinds  # the 1.9.3 data was saved before restoring


@pytest.mark.parametrize(
    "fault, result",
    [
        ("partial_restore", "not_applied"),
        ("rename", "not_applied"),
        ("create", "rolled_back"),
        ("create_exception", "rolled_back"),
        ("network", "rolled_back"),
        ("start", "rolled_back"),
        ("health", "rolled_back"),
        ("undo", "not_applied"),
        ("restart", "not_applied"),
        ("rename_back", "not_applied"),
    ],
)
def test_failed_revert_puts_the_current_data_back(tmp_path, monkeypatch, fault, result):
    db = tmp_path / "users.db"
    _db(db, ["earlier"])
    retired = tmp_path / "retired.json"
    retired.write_text("previous settings")
    old = data_snapshot.take_snapshot(str(tmp_path), "from-1.9.2", extra={"from_image": "sha256:old"})
    retired.unlink()
    _db(db, ["current"])
    fake = FakeDocker(health="unhealthy")
    starts = []
    restore = data_snapshot.restore_snapshot

    def put_back(source, folder):
        if source != old and fault == "undo":
            raise OSError("cannot write")
        items = restore(source, folder)
        if source == old and fault == "partial_restore":
            raise OSError("restore interrupted")
        return items

    def docker(method, path, body=None, timeout=30.0):
        if path == "/containers/cur123/rename?name=kiboto-toolkit-rollback":
            assert _rows(db) == ["earlier"]
            if fault == "rename":
                return 409, {}
        if path == "/containers/create?name=kiboto-toolkit":
            if fault == "create_exception":
                raise RuntimeError("Docker is unavailable")
            if fault in ("create", "undo", "restart", "rename_back"):
                return 500, {}
        if path == "/containers/cur123/json" and fault == "rename_back":
            return 200, {"Id": "cur123", "Name": "/kiboto-toolkit-rollback", "State": {"Running": False}}
        if path == "/containers/cur123/rename?name=kiboto-toolkit" and fault == "rename_back":
            return 409, {}
        if path == "/containers/new123456789/start":
            _db(db, ["trial migration"])
            if fault == "start":
                return 500, {}
        if path == "/containers/cur123/start":
            starts.append(_rows(db))
            if fault == "restart":
                return 500, {}
        if path == "/networks/extra/connect" and fault == "network":
            return 500, {}
        status, info = fake(method, path, body, timeout)
        if path == "/containers/kiboto-toolkit/json":
            info["NetworkSettings"] = {"Networks": {"bridge": {}, "extra": {}}}
        return status, info

    monkeypatch.setattr(data_snapshot, "restore_snapshot", put_back)
    monkeypatch.setattr(self_updater, "_docker_request", docker)
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper(
            "kiboto-toolkit", "sha256:old", 0.0, data_dir=str(tmp_path), restore_from=old
        )
    assert starts == ([] if fault in ("undo", "rename_back") else [["current"]])
    assert _rows(db) == (["earlier"] if fault == "undo" else ["current"])
    copies = data_snapshot.list_snapshots(str(tmp_path))
    safety = next(s["path"] for s in copies if s.get("kind") == "revert")
    assert _rows(Path(safety) / db.name) == ["current"]
    assert _rows(Path(old) / db.name) == ["earlier"]
    assert not retired.exists()
    assert (Path(old) / retired.name).read_text() == "previous settings"
    outcome = self_updater.last_update_result(str(tmp_path))
    assert outcome["result"] == result
    if fault in ("undo", "restart", "rename_back"):
        assert outcome["rollback_failed"] and "rollback" in outcome["reason"]
        events = []
        monkeypatch.setattr("backend.state.add_event", lambda *args: events.append(args))
        monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **kw: None)
        self_updater.report_last_update_result(str(tmp_path))
        assert "previous version is running" not in events[0][2]
        assert events[0][3]["msg_key"] == "ev.update_not_applied_short.msg"


def test_snapshot_being_restored_is_never_pruned(tmp_path):
    first = data_snapshot.take_snapshot(str(tmp_path), "a0")
    for i in range(data_snapshot.KEEP + 2):
        data_snapshot.take_snapshot(str(tmp_path), f"b{i}", protect=first)
    assert any(s["path"] == first for s in data_snapshot.list_snapshots(str(tmp_path)))


def test_revert_api_needs_password_and_a_present_image(client, auth_headers, token, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    # no light machines here: the check would read this machine's (macOS temp folders are under a link)
    monkeypatch.setattr("backend.services.lxc_host.companion_records", lambda: [])
    data_snapshot.take_snapshot(
        str(tmp_path), "from-1.9.2", extra={"from_version": "1.9.2", "from_image": "sha256:old"}
    )
    fake = FakeDocker(image_present=False)
    monkeypatch.setattr("backend.services.container_mutator._docker_request", fake)
    spawned = []
    monkeypatch.setattr(self_updater, "spawn_self_updater", lambda *a, **k: spawned.append(a) or True)

    prev = client.get("/api/system/updates/previous", headers=auth_headers).json()["previous"]
    assert prev and prev[0]["version"] == "1.9.2" and prev[0]["image_available"] is False

    body = {"snapshot_id": prev[0]["id"], "current_password": "wrong"}
    assert client.post("/api/system/updates/revert", json=body, headers=auth_headers).status_code == 403
    body["current_password"] = "admin"
    assert client.post("/api/system/updates/revert", json=body, headers=auth_headers).status_code == 409
    fake.image_present = True
    res = client.post("/api/system/updates/revert", json=body, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert spawned and spawned[0][0] == "sha256:old" and spawned[0][3] == prev[0]["id"]
    bad = {"snapshot_id": "../../etc", "current_password": "admin"}
    assert client.post("/api/system/updates/revert", json=bad, headers=auth_headers).status_code == 404


def test_going_back_waits_for_work_that_a_restart_would_cut_off(client, auth_headers, monkeypatch, tmp_path):
    """A11: a backup, restore or replication running was cut off by a Revert without a word."""
    from backend.api import system

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    data_snapshot.take_snapshot(
        str(tmp_path), "from-1.9.2", extra={"from_version": "1.9.2", "from_image": "sha256:old"}
    )
    monkeypatch.setattr("backend.services.container_mutator._docker_request", FakeDocker(image_present=True))
    monkeypatch.setattr(system, "busy_work", lambda: ["Backing up Photos"])
    prev = client.get("/api/system/updates/previous", headers=auth_headers).json()["previous"]
    body = {"snapshot_id": prev[0]["id"], "current_password": "admin"}
    r = client.post("/api/system/updates/revert", json=body, headers=auth_headers)
    assert r.status_code == 409 and "Backing up Photos" in r.text


def test_going_back_can_be_asked_anyway_and_never_from_a_copy(client, auth_headers, monkeypatch, tmp_path):
    """Review: a job stuck after a broken update blocked Revert for good; from a boot copy it vanished."""
    # no light machines here: the check would read this machine's (macOS temp folders are under a link)
    monkeypatch.setattr("backend.services.lxc_host.companion_records", lambda: [])
    from backend.api import system
    from backend.services import boot_environments

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    data_snapshot.take_snapshot(
        str(tmp_path), "from-1.9.2", extra={"from_version": "1.9.2", "from_image": "sha256:old"}
    )
    monkeypatch.setattr("backend.services.container_mutator._docker_request", FakeDocker(image_present=True))
    monkeypatch.setattr(self_updater, "spawn_self_updater", lambda *a, **k: True)
    monkeypatch.setattr(system, "busy_work", lambda: ["Backing up Photos"])
    prev = client.get("/api/system/updates/previous", headers=auth_headers).json()["previous"]
    body = {"snapshot_id": prev[0]["id"], "current_password": "admin", "anyway": True}
    assert client.post("/api/system/updates/revert", json=body, headers=auth_headers).status_code == 200
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: True)
    r = client.post("/api/system/updates/revert", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.system_from_copy"


@pytest.mark.parametrize("kind", ["update", "revert", "unhealthy", "wrong_mount"])
def test_companion_keeps_guest_data_through_updates_and_rollback(tmp_path, monkeypatch, kind):
    from backend.services import lxc_update
    from backend.services.lxc_rules import Refused

    disk = tmp_path / "lxc" / "web-1" / "rootfs"
    disk.mkdir(parents=True)
    guest = disk / "orders"
    guest.write_text("before")
    old = data_snapshot.take_snapshot(str(tmp_path), "before")
    guest.write_text("orders after the snapshot")
    inode = guest.stat().st_ino
    fake = FakeDocker(health="unhealthy" if kind == "unhealthy" else "healthy")

    def docker(method, path, body=None, timeout=30.0):
        status, info = fake(method, path, body, timeout)
        if path == "/containers/cur123/exec" and body["Cmd"] != ["python3", "-c", self_updater._HEALTH_PROBE]:
            assert body["Cmd"] == ["python3", "-c", self_updater._LXC_PROBE]
            return 201, {"Id": "check-machines"}
        if path == "/exec/check-machines/start":
            return 200, {"status": "off"}
        if path == "/containers/new123456789/json":
            info["Mounts"] = [
                {
                    "Destination": "/app/data",
                    "Source": "/wrong" if kind == "wrong_mount" else "/host/data",
                    "RW": True,
                    "Type": "bind",
                }
            ]
        if path == "/containers/new123456789/start":
            with pytest.raises(Refused), lxc_update.disk_lock(str(tmp_path), exclusive=False):
                pytest.fail("trial container could start a guest")
        return status, info

    monkeypatch.setattr(self_updater, "_docker_request", docker)

    def apply():
        self_updater.apply_update_from_helper(
            "kiboto-toolkit", "sha256:old", 0.0, data_dir=str(tmp_path), restore_from=old if kind == "revert" else None
        )

    if kind in ("unhealthy", "wrong_mount"):
        with pytest.raises(SystemExit):
            apply()
        assert any(path == "/containers/cur123/start" for _, path, _ in fake.calls)
    else:
        apply()
    if kind == "wrong_mount":
        assert all(path != "/containers/new123456789/start" for _, path, _ in fake.calls)
    with lxc_update.disk_lock(str(tmp_path), exclusive=False):
        assert guest.stat().st_ino == inode and guest.read_text() == "orders after the snapshot"
        assert not list((tmp_path / "backups" / "pre-update").glob("*/lxc"))


@pytest.mark.parametrize("bad", ["lxc/", "./lxc/", "lxc/web-1/", "./"])
def test_revert_cannot_clear_guest_disks_even_with_a_bad_manifest(tmp_path, bad):
    import json
    from pathlib import Path

    disk = tmp_path / "lxc"
    disk.mkdir()
    (disk / "data").write_text("new")
    snap = Path(data_snapshot.take_snapshot(str(tmp_path), "before"))
    (snap / "manifest.json").write_text(json.dumps({"files": [bad]}))
    with pytest.raises(ValueError):
        data_snapshot.restore_snapshot(str(snap), str(tmp_path))
    assert (disk / "data").read_text() == "new"


@pytest.mark.parametrize(
    "host",
    [
        {},
        {"Binds": ["/app/data"]},
        {"Mounts": [{"Target": "/app/data", "Type": "volume"}]},
        {"Binds": ["saved:/app/data:rw"]},
    ],
)
def test_replacement_reattaches_the_actual_data_volume(host):
    import copy

    info = {
        "HostConfig": host,
        "Mounts": [
            {
                "Destination": "/app/data",
                "Source": "/docker/volumes/saved/_data",
                "Name": "saved",
                "Type": "volume",
                "RW": True,
            }
        ],
    }
    before = copy.deepcopy(info)
    plan, _ = self_updater.build_recreate_plan(info, {}, "new")
    assert info == before
    cfg = plan["HostConfig"]
    if "Mounts" in host:
        assert cfg["Mounts"][0]["Source"] == "saved"
    else:
        assert len(cfg["Binds"]) == 1 and cfg["Binds"][0].startswith("saved:/app/data")


@pytest.mark.parametrize("fault", ["bind", "volume", "detached", "tmpfs", "readonly", "nested", "unknown"])
def test_light_machines_require_a_persistent_writable_data_mount(fault, monkeypatch):
    mount = {"Destination": "/app/data", "Source": "/host/data", "Type": "bind", "RW": True}
    mounts = [mount]
    if fault == "volume":
        mount.update(Type="volume", Name="saved")
    if fault == "detached":
        mounts.clear()
    if fault == "tmpfs":
        mount["Type"] = "tmpfs"
    if fault == "readonly":
        mount["RW"] = False
    if fault == "nested":
        mounts.append({"Destination": "/app/data/lxc", "Source": "/other"})
    status = 404 if fault == "unknown" else 200
    monkeypatch.setattr(self_updater, "_docker_request", lambda *args: (status, {"Mounts": mounts}))
    assert self_updater.persistent_data("companion") == ("/host/data" if fault in ("bind", "volume") else None)


@pytest.mark.parametrize("state", ["busy", "", None])
def test_new_helper_protects_first_update_from_an_older_companion(tmp_path, monkeypatch, state):
    (tmp_path / "lxc").mkdir()
    fake = FakeDocker()
    monkeypatch.setattr(self_updater, "_docker_request", fake)
    monkeypatch.setattr(self_updater, "_probe_status", lambda target, program: state)
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper("kiboto-toolkit", "new", data_dir=str(tmp_path))
    assert not any(path.startswith("/containers/kiboto-toolkit/stop") for _, path, _ in fake.calls)
    assert not any(path.startswith("/containers/create") for _, path, _ in fake.calls)
    assert (tmp_path / self_updater.RESULT_FILE).is_file()


def test_reverting_light_machines_keeps_the_protected_helper_but_installs_the_old_image(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(self_updater, "_docker_request", fake)
    assert self_updater.spawn_self_updater("sha256:old", "kiboto-toolkit", 2.5, "saved", verified_data="/host/data")
    create = next(body for _, path, body in fake.calls if path == "/containers/create?name=kiboto-self-updater")
    assert create["Image"] == "sha256:new"
    assert create["Cmd"][create["Cmd"].index("--image") + 1] == "sha256:old"
    assert create["Cmd"][-2:] == ["--restore-from", "/kiboto-data/backups/pre-update/saved"]
    assert "/host/data:/kiboto-data" in create["HostConfig"]["Binds"]
    fake.calls.clear()
    assert not self_updater.spawn_self_updater("old", "missing", 2.5, "saved", verified_data="/host/data")
    assert not any(path.startswith("/containers/create") for _, path, _ in fake.calls)


def test_docker_must_confirm_stop_before_snapshot_or_replacing_companion(tmp_path, monkeypatch):
    fake = FakeDocker()

    def refuse(method, path, body=None, timeout=30.0):
        if path == "/containers/cur123/stop?t=-1&signal=SIGTERM":
            return 500, {}
        return fake(method, path, body, timeout)

    (tmp_path / "lxc").mkdir()
    monkeypatch.setattr(self_updater, "_docker_request", refuse)
    monkeypatch.setattr(self_updater, "_probe_status", lambda target, program: "off")
    monkeypatch.setattr(data_snapshot, "take_snapshot", lambda *a, **kw: pytest.fail("snapshot before stop"))
    monkeypatch.setattr(data_snapshot, "restore_snapshot", lambda *a, **kw: pytest.fail("restore before stop"))
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper("kiboto-toolkit", "old", data_dir=str(tmp_path), restore_from="previous")
    assert not any("/rename" in path or "/create" in path for _, path, _ in fake.calls)
