"""Headscale H5: the own remote access server's state in a settings backup (stop, copy, start; a copy
sealed with the install's key, put back after a restore) and the pinned upgrade with its way back
(the new version checked first, the old one kept, a failed start going back by itself and saying why).
Docker is a fake that keeps the server's containers by name and serves lib's files as Docker would."""

import io
import json
import os
import tarfile
import zipfile

import pytest

from backend import config, secret_box
from backend.services import (
    backup_engine,
    ddns,
    elevation_password,
    firewall,
    headscale_api,
    headscale_copy,
    headscale_server,
    headscale_state,
    headscale_upgrade,
    nas_name,
    scheduler,
)

NAME = "home.duckdns.org"
C = headscale_api.CONTAINER
OLD_IMAGE = "ghcr.io/juanfont/headscale@sha256:" + "1" * 64
NOISE = b"privkey:0123456789abcdef0123456789abcdef0123456789abcdef0123456789ab"  # made up
OLD_CONFIG = "# old config for 0.29.7\n"


class Box:
    """Docker: the server's containers by name; lib is the folder Kiboto made (Docker reads it as root)."""

    def __init__(self, home):
        self.home = home
        self.containers = {}
        self.calls = []
        self.digests = {headscale_server.IMAGE: [headscale_server.IMAGE]}
        self.pinned_starts = True  # a container of the pinned image keeps running once started
        self.pinned_answers = True
        self.said_version = headscale_server.VERSION
        self.renames_ok = True
        self.archive_status = 200
        self.broken_archive = False
        self.log = "2026-12-21T10:00:00Z INF starting\n"

    def add(self, name=C, image=OLD_IMAGE, version="0.29.7", running=True):
        self.containers[name] = {"image": image, "version": version, "running": running, "exit": 0}

    def request(self, method, path, body=None, timeout=15.0, headers=None):
        self.calls.append((method, path))
        base, _, query = path.partition("?")
        parts = base.strip("/").split("/")
        if parts[0] == "images":
            image = base[len("/images/") : -len("/json")]
            found = self.digests.get(image)
            return (200, {"RepoDigests": found}) if found is not None else (404, {})
        if base == "/containers/create":
            name = query.split("name=", 1)[1]
            version = body["Labels"]["kiboto.headscale.version"]
            self.add(name, body["Image"], version, running=False)
            return 201, {"Id": "new"}
        name = parts[1]
        c = self.containers.get(name)
        if c is None:
            return 404, {"message": "No such container"}
        action = parts[2] if len(parts) > 2 else ""
        if method == "GET" and action == "json":
            labels = {"kiboto.headscale.version": c["version"]}
            state = {"Running": c["running"], "ExitCode": c["exit"], "Error": ""}
            return 200, {"State": state, "Config": {"Image": c["image"], "Labels": labels}}
        if action == "stop":
            c["running"] = False
            return 204, {}
        if action in ("start", "restart"):
            return self._start(name, c)
        if action == "rename":
            if not self.renames_ok:
                return 500, {"message": "no"}
            self.containers[query.split("name=", 1)[1]] = self.containers.pop(name)
            return 204, {}
        if method == "DELETE":
            del self.containers[name]
            return 204, {}
        return 200, {}

    def _start(self, name, c):
        if c["image"] != headscale_server.IMAGE:
            c["running"] = True
            return 204, {}
        lib = self.home / "lib"  # a newer Headscale changes its database as it starts
        (lib / "db.sqlite").write_bytes(b"migrated by the new version")
        (lib / "db.sqlite-wal").write_bytes(b"new wal")
        if not self.pinned_starts:
            c["running"], c["exit"] = False, 1
            self.log += f'2026-12-21T10:00:01Z FTL migration failed for {NOISE.decode()} error="no such column"\n'
            return 204, {}
        c["running"] = True
        return 204, {}

    def raw(self, method, path, body=None, timeout=15.0, headers=None):
        self.calls.append((method, path))
        if "/archive" in path:
            if self.archive_status != 200:
                return self.archive_status, b""
            if self.broken_archive:
                return 200, b"not a tar" * 100
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tar:
                tar.addfile(tarfile.TarInfo("headscale/"))  # the folder itself
                for f in sorted((self.home / "lib").iterdir()):
                    info = tarfile.TarInfo(f"headscale/{f.name}")
                    data = f.read_bytes()
                    info.size, info.mode = len(data), 0o600
                    tar.addfile(info, io.BytesIO(data))
            return 200, buf.getvalue()
        if "/logs" in path:
            out = b""
            for line in self.log.encode().splitlines(keepends=True):
                out += bytes([2, 0, 0, 0]) + len(line).to_bytes(4, "big") + line
            return 200, out
        return 404, b""

    def exec(self, name, argv):
        if argv == ["headscale", "version"]:
            return {"success": True, "exit_code": 0, "output": f"headscale version v{self.said_version}\n"}
        return {"success": False}

    def stops(self):
        return [p for m, p in self.calls if p.endswith("/stop?t=10")]


class Adapter:
    def __init__(self, box):
        self.box = box

    def ping(self):
        c = self.box.containers.get(C)
        if not c or not c["running"]:
            return False
        return c["image"] != headscale_server.IMAGE or self.box.pinned_answers


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "data" / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    monkeypatch.setattr(firewall, "STATE_FILE", str(tmp_path / "firewall.json"))
    monkeypatch.setattr(firewall, "keep_current", lambda: None)
    monkeypatch.setattr(config, "SECRET_KEY", "the-install-key-" + "x" * 32)
    monkeypatch.setattr(config, "SECRET_KEY_FILE", str(tmp_path / "no-secret.key"))
    box = Box(home)
    from backend import docker_client

    monkeypatch.setattr(docker_client, "docker_request", box.request)
    monkeypatch.setattr(docker_client, "raw_request", box.raw)
    monkeypatch.setattr(docker_client, "execute_in_container", box.exec)
    monkeypatch.setattr(headscale_api, "adapter", lambda minor, socket_path="": Adapter(box))
    monkeypatch.setattr(headscale_server.runtime, "in_container", lambda: False)
    monkeypatch.setattr(ddns, "public_state", lambda: {"hostname": NAME, "token_set": True})
    monkeypatch.setattr(nas_name, "config", lambda: {"name": "den"})
    monkeypatch.setattr(elevation_password, "enforced", lambda: False)
    monkeypatch.setattr(headscale_upgrade, "sleep", lambda s: None)
    audits = []
    from backend import users_db

    monkeypatch.setattr(
        users_db, "log_security_event", lambda event, outcome, **kw: audits.append((event, kw["details"]))
    )

    def pull(image, timeout=0):
        box.digests.setdefault(image, [image])
        return True

    from backend.services import container_mutator

    monkeypatch.setattr(container_mutator, "pull_container_image", pull)
    return {"box": box, "home": home, "audits": audits}


def _ran_before(env, running=True):
    """A server of the version before: its folders, certificate, state and container."""
    home = env["home"]
    for part, mode in headscale_state.FOLDERS.items():
        (home / part).mkdir(parents=True, exist_ok=True)
        os.chmod(home / part, mode)
    (home / "etc" / "tls").mkdir(exist_ok=True)
    (home / "etc" / "config.yaml").write_text(OLD_CONFIG)
    (home / "etc" / "policy.hujson").write_text('{"grants": []}\n')
    (home / "tls" / "cert.pem").write_text("CERT")
    (home / "tls" / "key.pem").write_text("TLSKEY")
    (home / "lib" / "db.sqlite").write_bytes(b"the household's devices")
    (home / "lib" / "noise_private.key").write_bytes(NOISE)
    (home / "lib" / "derp_server_private.key").write_bytes(b"privkey:relay")
    headscale_state.update(
        enabled=running, hostname=NAME, cert_not_after=4_000_000_000.0, cert_last_try=1.0, staging=False
    )
    env["box"].add(running=running)


# --------------------------------------------------------------------------------- the sealed copy
def test_a_copy_stops_reads_through_docker_seals_and_starts_again(env):
    _ran_before(env)
    box = env["box"]
    assert headscale_copy.keep_fresh(now=1000.0) is True
    order = [p for _m, p in box.calls if "/stop" in p or "/archive" in p or "/start" in p]
    assert order == [
        f"/containers/{C}/stop?t=10",
        f"/containers/{C}/archive?path=/var/lib/headscale",
        f"/containers/{C}/start",
    ]
    assert box.containers[C]["running"] is True
    path = headscale_copy.copy_path()
    assert os.stat(path).st_mode & 0o777 == 0o600
    with open(path, "rb") as f:
        raw = f.read()
    assert raw.startswith(secret_box.PREFIX.encode()) and b"privkey" not in raw and b"devices" not in raw
    copy = headscale_copy.opened()
    assert copy["version"] == "0.29.7" and copy["files"]["lib/noise_private.key"] == NOISE
    assert copy["files"]["tls/key.pem"] == b"TLSKEY" and copy["files"]["etc/config.yaml"] == OLD_CONFIG.encode()
    assert "etc/tls" not in copy["files"]  # the mount point is a folder, never a file of the copy
    st = headscale_state.state()
    assert st["copy_at"] == 1000.0 and st["copy_error"] == ""


def test_a_recent_or_unchanged_copy_is_used_again(env):
    _ran_before(env)
    box = env["box"]
    headscale_copy.keep_fresh(now=1000.0)
    box.calls.clear()
    assert headscale_copy.keep_fresh(now=1000.0 + 600) is True and box.stops() == []  # within the hour
    made = os.path.getmtime(headscale_copy.copy_path())
    for f in (env["home"] / "lib").iterdir():
        os.utime(f, (made - 10, made - 10))
    for part in ("etc", "tls"):
        for f in (env["home"] / part).iterdir():
            os.utime(f, (made - 10, made - 10))
    assert headscale_copy.keep_fresh(now=1000.0 + 7200) is True and box.stops() == []  # nothing changed
    os.utime(env["home"] / "lib" / "db.sqlite", (made + 10, made + 10))
    assert headscale_copy.keep_fresh(now=1000.0 + 7200) is True and len(box.stops()) == 1


def test_a_server_that_never_ran_costs_nothing(env):
    assert headscale_copy.keep_fresh(now=1.0) is False
    assert env["box"].calls == [] and not env["home"].exists()


def test_a_failed_copy_is_said_and_the_server_runs_again(env):
    _ran_before(env)
    box = env["box"]
    box.archive_status = 500  # Docker can't read it: Kiboto reads lib itself (the Companion runs as root)
    assert headscale_copy.keep_fresh(now=10.0) is True
    assert headscale_copy.opened()["files"]["lib/noise_private.key"] == NOISE
    os.remove(headscale_copy.copy_path())
    os.chmod(env["home"] / "lib" / "noise_private.key", 0o000)
    if os.access(env["home"] / "lib" / "noise_private.key", os.R_OK):
        pytest.skip("root reads any file")
    assert headscale_copy.keep_fresh(now=20.0) is False
    assert "could not be read" in headscale_state.state()["copy_error"]
    assert box.containers[C]["running"] is True


def test_a_server_that_does_not_stop_is_not_copied(env, monkeypatch):
    _ran_before(env)
    monkeypatch.setattr(headscale_copy, "stop", lambda: False)
    assert headscale_copy.keep_fresh(now=10.0) is False
    assert "could not be stopped" in headscale_state.state()["copy_error"]
    assert not any("/archive" in p for _m, p in env["box"].calls)


def test_a_backup_waits_for_an_update_then_takes_the_copy_before(env, monkeypatch):
    _ran_before(env)
    headscale_copy.keep_fresh(now=10.0)
    monkeypatch.setattr(headscale_copy, "WAIT_SECS", 0.01)
    os.utime(env["home"] / "lib" / "db.sqlite", (1e10, 1e10))
    with headscale_copy.LOCK:
        assert headscale_copy.keep_fresh(now=1e9) is True  # the copy there goes
    assert headscale_state.state()["copy_at"] == 10.0


def test_the_copy_is_refused_when_unsealed_damaged_or_from_another_install(env, monkeypatch):
    _ran_before(env)
    headscale_copy.keep_fresh(now=10.0)
    with open(headscale_copy.copy_path(), encoding="ascii") as f:
        good = f.read()
    monkeypatch.setattr(config, "SECRET_KEY", "another-install-" + "y" * 32)
    with pytest.raises(headscale_copy.CopyError, match="encrypted settings backup"):
        headscale_copy.opened()
    monkeypatch.undo()
    monkeypatch.setattr(config, "SECRET_KEY", "the-install-key-" + "x" * 32)
    monkeypatch.setattr(headscale_state, "HOME", str(env["home"]))
    plain = json.dumps({"format": 1, "files": {"lib/db.sqlite": "eA=="}})
    for text, why in (
        (plain, "not sealed"),
        (secret_box.seal(json.dumps({"format": 9, "files": {}})), "does not know"),
        (secret_box.seal(json.dumps({"format": 1, "files": {"../x": "eA=="}})), "damaged"),
        (secret_box.seal(json.dumps({"format": 1, "files": {"lib/x": "%%"}})), "damaged"),
        (secret_box.seal("not json"), "damaged"),
    ):
        with open(headscale_copy.copy_path(), "w", encoding="ascii") as f:
            f.write(text)
        with pytest.raises(headscale_copy.CopyError, match=why):
            headscale_copy.opened()
    with open(headscale_copy.copy_path(), "w", encoding="ascii") as f:
        f.write(good)
    assert headscale_copy.opened()["files"]["lib/db.sqlite"] == b"the household's devices"


# ------------------------------------------------------------------------------ the settings backup
def test_a_settings_backup_carries_the_sealed_copy_and_never_the_live_files(env, monkeypatch):
    _ran_before(env)
    data = env["home"].parent
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(data))
    (env["home"] / headscale_state.RESTORED_MARK).write_text("")
    (env["home"] / "before-upgrade.sealed").write_text("x")
    os.remove(env["home"] / headscale_state.RESTORED_MARK)
    with zipfile.ZipFile(backup_engine.generate_backup_zip_stream()) as z:
        names = {n for n in z.namelist() if n.startswith("headscale/")}
        sealed = z.read("headscale/copy.sealed")
    assert names == {"headscale/state.json", "headscale/copy.sealed"}
    assert b"privkey" not in sealed and len(env["box"].stops()) == 1
    for rel, kept in (
        ("headscale/state.json", True),
        ("headscale/copy.sealed", True),
        ("headscale/lib/db.sqlite", False),
        ("headscale/lib/noise_private.key", False),
        ("headscale/tls/key.pem", False),
        ("headscale/etc/config.yaml", False),
        ("headscale/.restored", False),
        ("headscale/before-upgrade.sealed", False),
        ("headscale/state.json/x", False),
    ):
        assert backup_engine._wanted(rel.replace("/", os.sep), 10) is kept, rel


def test_a_backup_goes_on_when_the_copy_fails(env, monkeypatch):
    def broken(now=None):
        raise RuntimeError("docker went away")

    monkeypatch.setattr(headscale_copy, "keep_fresh", broken)
    backup_engine._copy_headscale()  # said in the log, never raised


# --------------------------------------------------------------------------------- after a restore
def test_a_restored_copy_is_put_in_place_at_the_next_look(env, monkeypatch):
    _ran_before(env)
    headscale_copy.keep_fresh(now=10.0)
    lib = env["home"] / "lib"
    (lib / "db.sqlite").write_bytes(b"changed after the backup")
    (lib / "db.sqlite-wal").write_bytes(b"a newer write-ahead log")
    (lib / "noise_private.key").write_bytes(b"another key")
    backup_engine._headscale_restored(["users.db"], str(env["home"].parent))
    assert not headscale_copy.restore_waiting()  # no copy came back: nothing to do
    backup_engine._headscale_restored([os.path.join("headscale", "copy.sealed")], str(env["home"].parent))
    assert headscale_copy.restore_waiting()
    ran = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append(name) or fn(*a))
    monkeypatch.setattr(scheduler, "_HEADSCALE", {"at": 0.0})
    env["box"].calls.clear()
    scheduler._maybe_sync_headscale(500.0)
    assert ran == ["remote access server copy"] and not headscale_copy.restore_waiting()
    assert sorted(p.name for p in lib.iterdir()) == ["db.sqlite", "derp_server_private.key", "noise_private.key"]
    assert (lib / "db.sqlite").read_bytes() == b"the household's devices" and (
        lib / "noise_private.key"
    ).read_bytes() == NOISE
    assert os.stat(lib / "noise_private.key").st_mode & 0o777 == 0o660
    assert os.stat(env["home"] / "tls" / "key.pem").st_mode & 0o777 == 0o640
    calls = [p for _m, p in env["box"].calls if "/stop" in p or "/start" in p]
    assert calls == [f"/containers/{C}/stop?t=10", f"/containers/{C}/start"]
    st = headscale_state.state()
    assert st["restore_error"] == "" and st["restored_at"] > 0


def test_on_new_hardware_the_copy_waits_for_no_container(env):
    _ran_before(env)
    headscale_copy.keep_fresh(now=10.0)
    import shutil

    for part in ("lib", "tls", "etc"):
        shutil.rmtree(env["home"] / part)
    env["box"].containers.clear()
    headscale_copy.mark_restored(str(env["home"].parent))
    assert headscale_copy.keep_fresh(now=20.0) is True  # a backup before it is in place keeps the restored copy
    assert headscale_copy.after_restore("0.29.8", now=30.0) == ""
    assert (env["home"] / "lib" / "noise_private.key").read_bytes() == NOISE
    assert os.stat(env["home"] / "lib").st_mode & 0o777 == 0o770 and os.path.isdir(env["home"] / "etc" / "tls")


def test_a_copy_that_does_not_open_or_is_newer_is_said(env, monkeypatch):
    _ran_before(env)
    headscale_copy.keep_fresh(now=10.0)
    headscale_copy.mark_restored(str(env["home"].parent))
    assert "newer than the 0.29.6" in headscale_copy.after_restore("0.29.6", now=20.0)
    assert not headscale_copy.restore_waiting() and "update Kiboto" in headscale_state.state()["restore_error"]
    assert (env["home"] / "lib" / "db.sqlite").read_bytes() == b"the household's devices"
    headscale_copy.mark_restored(str(env["home"].parent))
    monkeypatch.setattr(config, "SECRET_KEY", "another-install-" + "y" * 32)
    assert "encrypted settings backup" in headscale_copy.after_restore("0.29.8", now=30.0)
    assert headscale_copy.newer("0.30.0", "0.29.8") and not headscale_copy.newer("", "0.29.8")


def test_a_restore_waits_while_the_server_does_not_stop(env, monkeypatch):
    _ran_before(env)
    headscale_copy.keep_fresh(now=10.0)
    headscale_copy.mark_restored(str(env["home"].parent))
    monkeypatch.setattr(headscale_copy, "stop", lambda: False)
    assert "could not be stopped" in headscale_copy.after_restore("0.29.8")
    assert headscale_copy.restore_waiting()  # tried again at the next look
    with headscale_copy.LOCK:
        assert headscale_copy.after_restore("0.29.8") == "busy"


# ------------------------------------------------------------------------------------- the upgrade
def test_status_says_an_update_is_ready(env):
    _ran_before(env)
    st = headscale_server.status()
    assert st["update"] is True and st["running_version"] == "0.29.7" and st["current_image"] is False
    assert st["copy"] == {"at": 0.0, "error": ""} and st["upgrade"] == {} and st["restore_error"] == ""


def test_the_upgrade_keeps_the_old_one_until_the_new_one_answers(env):
    _ran_before(env)
    box = env["box"]
    st = headscale_upgrade.upgrade(actor="sam", ip="192.0.2.5")
    assert st["state"] == "running" and st["update"] is False and st["running_version"] == headscale_server.VERSION
    assert set(box.containers) == {C} and box.containers[C]["image"] == headscale_server.IMAGE
    methods = [(m, p.split("?")[0]) for m, p in box.calls]
    rename = methods.index(("POST", f"/containers/{C}/rename"))
    create = methods.index(("POST", "/containers/create"))
    assert methods.index(("GET", f"/images/{headscale_server.IMAGE}/json")) < methods.index(
        ("POST", f"/containers/{C}/stop")
    )
    assert rename < create and ("DELETE", f"/containers/{headscale_upgrade.PREVIOUS}") in methods[create:]
    assert "Headscale 0.29" in (env["home"] / "etc" / "config.yaml").read_text()
    up = headscale_state.state()["upgrade"]
    assert up["from"] == "0.29.7" and up["to"] == headscale_server.VERSION and up["error"] == "" and not up["back"]
    before = headscale_copy.opened(str(env["home"] / headscale_upgrade.BEFORE))
    assert before["files"]["lib/db.sqlite"] == b"the household's devices" and before["version"] == "0.29.7"
    assert env["audits"] == [("headscale.upgraded", {"version": headscale_server.VERSION, "before": "0.29.7"})]


@pytest.mark.parametrize(
    "listing",
    [
        {"Names": ["/" + headscale_upgrade.PREVIOUS]},
        {"Names": ["/" + C]},  # listed before the rename, still deleted by the same ID
        {"Names": ["/moved"], "Labels": {"kiboto.part": "headscale"}},
        {"Names": ["/alias", "/" + headscale_upgrade.PREVIOUS]},
        {},
    ],
)
def test_cleanup_cannot_take_the_old_server_during_upgrade(env, monkeypatch, listing):
    from backend.services import docker_cleanup

    _ran_before(env)
    box = env["box"]
    box.pinned_starts = False
    previous = headscale_upgrade.PREVIOUS
    cid = "a" * 64
    pruned = []
    start = headscale_upgrade._start_and_check

    def request(method, path, **kwargs):
        if method == "GET" and path.startswith("/containers/json?"):
            return 200, [{"Id": cid, "State": "exited", **listing}]
        assert method == "DELETE" and path == f"/containers/{cid}?v=false"
        return box.request("DELETE", f"/containers/{previous}")

    def start_after_cleanup():
        assert previous in box.containers
        pruned.append(docker_cleanup.prune_stopped_containers())
        return start()

    monkeypatch.setattr(docker_cleanup, "_docker_request", request)
    monkeypatch.setattr(headscale_upgrade, "_start_and_check", start_after_cleanup)
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.upgrade()
    assert pruned == [([], 0)]
    assert exc.value.code == "upgrade_failed"
    assert set(box.containers) == {C} and box.containers[C]["image"] == OLD_IMAGE and box.containers[C]["running"]
    assert (env["home"] / "lib" / "db.sqlite").read_bytes() == b"the household's devices"


@pytest.mark.parametrize("name", [C, headscale_upgrade.PREVIOUS, "moved"])
def test_direct_removal_by_id_cannot_destroy_either_server(monkeypatch, name):
    from backend.services import docker_cleanup

    def inspect(method, path, **kwargs):
        assert method == "GET"
        labels = {"kiboto.part": "headscale"} if name == "moved" else {}
        return 200, {"Name": "/" + name, "Config": {"Labels": labels}}

    monkeypatch.setattr(docker_cleanup, "_docker_request", inspect)
    with pytest.raises(ValueError, match="Headscale"):
        docker_cleanup.destroy_container("a" * 64, force=True, archive_data=False)


@pytest.mark.parametrize("bad_inspect", [{}, {"Name": ""}, {"Name": "/"}, {"Name": None}, None, []])
def test_direct_removal_requires_verified_container_name(monkeypatch, bad_inspect):
    from backend.services import docker_cleanup

    def inspect(method, path, **kwargs):
        assert method == "GET"
        return 200, bad_inspect

    monkeypatch.setattr(docker_cleanup, "_docker_request", inspect)
    with pytest.raises(ValueError, match="container name"):
        docker_cleanup.destroy_container("a" * 64, force=True, archive_data=False)


def test_a_new_version_that_stops_goes_back_and_says_why(env):
    _ran_before(env)
    box = env["box"]
    box.pinned_starts = False
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    said = str(e.value)
    assert e.value.code == "upgrade_failed" and "went back to 0.29.7" in said and "exit code 1" in said
    assert "no such column" in said and "privkey" not in said and NOISE.decode()[8:40] not in said
    assert set(box.containers) == {C} and box.containers[C]["image"] == OLD_IMAGE and box.containers[C]["running"]
    lib = env["home"] / "lib"
    assert (lib / "db.sqlite").read_bytes() == b"the household's devices" and not (lib / "db.sqlite-wal").exists()
    assert (env["home"] / "etc" / "config.yaml").read_text() == OLD_CONFIG  # the old version's settings
    up = headscale_state.state()["upgrade"]
    assert up["back"] is True and "exit code 1" in up["error"]
    assert headscale_server.status()["update"] is True  # still offered
    assert env["audits"][-1][0] == "headscale.upgrade_failed"


def test_a_new_version_that_does_not_answer_or_says_another_version_goes_back(env, monkeypatch):
    _ran_before(env)
    box = env["box"]
    box.pinned_answers = False
    now = [0.0]
    monkeypatch.setattr(headscale_upgrade, "clock", lambda: now[0])
    monkeypatch.setattr(headscale_upgrade, "sleep", lambda delay: now.__setitem__(0, now[0] + delay))
    with pytest.raises(headscale_server.HeadscaleError, match="did not answer within 90 seconds"):
        headscale_upgrade.upgrade()
    assert box.containers[C]["image"] == OLD_IMAGE
    box.pinned_answers, box.said_version = True, "0.29.1"
    with pytest.raises(headscale_server.HeadscaleError, match="says it is version 0.29.1"):
        headscale_upgrade.upgrade()
    assert box.containers[C]["image"] == OLD_IMAGE and box.containers[C]["running"]


def test_version_must_be_confirmed_while_the_new_server_answers(env, monkeypatch):
    _ran_before(env)
    box = env["box"]
    probes = []

    def version():
        assert headscale_upgrade.PREVIOUS in box.containers
        probes.append(True)
        return "" if len(probes) == 1 else headscale_server.VERSION

    monkeypatch.setattr(headscale_upgrade, "_reported_version", version)
    headscale_upgrade.upgrade()
    assert len(probes) == 2
    assert set(box.containers) == {C} and box.containers[C]["image"] == headscale_server.IMAGE


@pytest.mark.parametrize(
    "result",
    [
        {"success": False},
        {"success": True, "exit_code": 0, "output": ""},
        {"success": True, "exit_code": 1, "output": headscale_server.VERSION},
        {"success": True, "exit_code": 0, "output": f"headscale version v{headscale_server.VERSION}-rc.1"},
        {"success": True, "exit_code": 0, "output": f"could not load {headscale_server.VERSION}"},
    ],
)
def test_an_unverified_version_times_out_and_restores_the_server(env, monkeypatch, result):
    from backend import docker_client

    _ran_before(env)
    box = env["box"]
    probes = []

    def version(name, argv):
        assert headscale_upgrade.PREVIOUS in box.containers
        probes.append(True)
        return result

    monkeypatch.setattr(docker_client, "execute_in_container", version)
    with pytest.raises(headscale_server.HeadscaleError, match="confirm.*version") as exc:
        headscale_upgrade.upgrade()
    assert exc.value.code == "upgrade_failed" and len(probes) == headscale_upgrade.VERSION_ATTEMPTS
    assert set(box.containers) == {C} and box.containers[C]["image"] == OLD_IMAGE and box.containers[C]["running"]
    assert (env["home"] / "lib" / "db.sqlite").read_bytes() == b"the household's devices"
    assert headscale_state.state()["upgrade"]["back"] is True
    assert [event for event, _ in env["audits"]] == ["headscale.upgrade_failed"]


@pytest.mark.parametrize("failure", ["disconnected", "delete_refused", "still_present", "inspection_lost"])
def test_rollback_preserves_files_without_confirmed_removal(env, monkeypatch, failure):
    from backend import docker_client

    _ran_before(env)
    box = env["box"]
    previous = headscale_upgrade.PREVIOUS
    checked = False
    deleted = False

    def version(name, argv):
        nonlocal checked
        assert box.containers[C]["running"]  # the new server answered the health check
        checked = True
        return {"success": False}

    def request(method, path, *args, **kwargs):
        nonlocal deleted
        if checked:
            if failure == "disconnected":
                raise RuntimeError("Docker unavailable")
            if method == "DELETE" and path.startswith(f"/containers/{C}?"):
                deleted = True
                if failure == "delete_refused":
                    return 409, {}
                if failure == "still_present":
                    return 204, {}
            if deleted and failure == "inspection_lost" and path == f"/containers/{C}/json":
                return 503, {}
        return box.request(method, path, *args, **kwargs)

    monkeypatch.setattr(docker_client, "execute_in_container", version)
    monkeypatch.setattr(docker_client, "docker_request", request)
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.upgrade()
    assert checked and exc.value.code == "upgrade_back_failed"
    if failure == "disconnected":
        assert box.containers[C]["running"]
    assert box.containers[previous]["image"] == OLD_IMAGE and not box.containers[previous]["running"]
    assert not any(path.startswith(f"/containers/{previous}/rename") for _, path in box.calls)
    assert (env["home"] / "lib/db.sqlite").read_bytes() == b"migrated by the new version"
    assert (env["home"] / "lib/db.sqlite-wal").read_bytes() == b"new wal"
    sealed = headscale_copy.opened(str(env["home"] / headscale_upgrade.BEFORE))
    assert sealed["files"]["lib/db.sqlite"] == b"the household's devices"
    assert headscale_state.state()["upgrade"]["back"] is False


@pytest.mark.parametrize("other", ["turn_on", "renew"])
def test_upgrade_excludes_competing_starts_even_when_container_is_absent(env, monkeypatch, other):
    from concurrent.futures import ThreadPoolExecutor

    _ran_before(env)
    box = env["box"]
    box.pinned_starts = False
    monkeypatch.setattr(headscale_copy, "WAIT_SECS", 0.01)
    observed = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        if other == "turn_on":
            restore = headscale_copy.put_back

            def put_back(kept):
                assert C not in box.containers
                with pytest.raises(headscale_server.HeadscaleError) as exc:
                    pool.submit(headscale_upgrade.turn_on).result(timeout=3)
                observed.append(exc.value.code)
                assert C not in box.containers
                restore(kept)

            monkeypatch.setattr(headscale_copy, "put_back", put_back)
        else:
            gather = headscale_copy.gather
            monkeypatch.setattr(headscale_server, "issue_cert", lambda *args: pytest.fail("renewal during swap"))

            def copy(exists):
                assert not box.containers[C]["running"]
                renewed = pool.submit(headscale_server.renew_if_due, 4_000_000_000.0).result(timeout=3)
                assert not renewed and not box.containers[C]["running"]
                observed.append("busy")
                return gather(exists)

            monkeypatch.setattr(headscale_copy, "gather", copy)
        with pytest.raises(headscale_server.HeadscaleError) as exc:
            headscale_upgrade.upgrade()
    assert exc.value.code == "upgrade_failed" and observed == ["busy"]
    assert box.containers[C]["running"] and box.containers[C]["image"] == OLD_IMAGE
    assert (env["home"] / "lib/db.sqlite").read_bytes() == b"the household's devices"


@pytest.mark.parametrize("action", ["start", "stop", "restart", "pause", "unpause"])
def test_generic_actions_cannot_restart_either_server_during_rollback(env, monkeypatch, action):
    from backend.hardware import docker_stats

    _ran_before(env)
    env["box"].pinned_starts = False
    restore = headscale_copy.put_back
    monkeypatch.setattr(docker_stats, "docker_sock", lambda: str(env["home"]))
    monkeypatch.setattr(docker_stats, "UnixHTTPConnection", lambda *a, **kw: pytest.fail("generic Docker start"))
    monkeypatch.setattr(docker_stats, "_CACHED_CONTAINERS", [])
    seen = []

    def put_back(kept):
        for name in (C, headscale_upgrade.PREVIOUS):
            monkeypatch.setattr(docker_stats, "_fetch_container_inspect", lambda cid, n=name: {"Name": "/" + n})
            for ref in (name, "a" * 12, "a" * 64):
                result = docker_stats.container_action(ref, action)
                assert not result["success"] and "Headscale" in result["error"]
        moved = {"Name": "/moved", "Config": {"Labels": {"kiboto.part": "headscale"}}}
        monkeypatch.setattr(docker_stats, "_fetch_container_inspect", lambda cid: moved)
        assert not docker_stats.container_action("moved", action)["success"]
        monkeypatch.setattr(docker_stats, "_fetch_container_inspect", lambda cid: {})
        assert not docker_stats.container_action("a" * 12, action)["success"]
        seen.append(True)
        restore(kept)

    monkeypatch.setattr(headscale_copy, "put_back", put_back)
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.upgrade()
    assert exc.value.code == "upgrade_failed" and seen == [True]


@pytest.mark.parametrize(
    ("ref", "name", "labels"),
    [
        (C, C, {}),
        ("a" * 12, C, {}),
        (headscale_upgrade.PREVIOUS, headscale_upgrade.PREVIOUS, {}),
        ("a" * 12, headscale_upgrade.PREVIOUS, {}),
        ("moved", "moved", {"kiboto.part": "headscale"}),
        ("a" * 12, "moved", {"kiboto.part": "headscale"}),
    ],
)
def test_generic_update_paths_refuse_headscale_before_backup_or_pull(monkeypatch, ref, name, labels):
    from backend.services import app_backup, compose_synthesizer, docker_updates, safe_update

    info = {
        "Id": "a" * 64,
        "Name": "/" + name,
        "State": {"Running": True, "StartedAt": "2027-01-01T00:00:00Z"},
        "Config": {"Image": OLD_IMAGE, "Labels": labels},
    }
    monkeypatch.setattr(compose_synthesizer, "fetch_container_raw_inspect", lambda cid: info)
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: pytest.fail("guarded Headscale"))
    monkeypatch.setattr(safe_update, "restore_data", lambda *a, **kw: pytest.fail("restored Headscale"))
    monkeypatch.setattr(app_backup, "create_app_backup", lambda *a, **kw: pytest.fail("backed up Headscale"))
    monkeypatch.setattr(docker_updates, "pull_container_image", lambda *a, **kw: pytest.fail("pulled Headscale"))
    monkeypatch.setattr(docker_updates, "recreate_container", lambda *a, **kw: pytest.fail("recreated Headscale"))

    with pytest.raises(ValueError, match="Headscale"):
        safe_update.update_container_safely(ref)
    with pytest.raises(ValueError, match="Headscale"):
        docker_updates.update_single_container(ref)
    other = {"Id": "b" * 64, "Name": "/other", "Config": {"Image": "nginx:latest", "Labels": {}}}
    with pytest.raises(ValueError, match="Headscale"):
        docker_updates.pull_app_images(["other", name], [other, info], False, lambda *a: None)


@pytest.mark.parametrize("ref", [C, headscale_upgrade.PREVIOUS])
def test_safe_update_refuses_absent_headscale_by_name(monkeypatch, ref):
    from backend.services import app_backup, compose_synthesizer, docker_updates, safe_update

    monkeypatch.setattr(compose_synthesizer, "fetch_container_raw_inspect", lambda cid: {})
    monkeypatch.setattr(safe_update, "guard_data", lambda *a, **kw: pytest.fail("guarded Headscale"))
    monkeypatch.setattr(app_backup, "_docker_request", lambda *a, **kw: pytest.fail("touched Docker"))
    with pytest.raises(ValueError, match="Headscale"):
        safe_update.update_container_safely(ref)
    with pytest.raises(ValueError, match="Headscale"):
        docker_updates.update_single_container(ref)
    with pytest.raises(ValueError, match="Headscale"):
        app_backup._hold_app(ref)


def _write_test_backup(tmp_path, backup_id, manifest, inspect_doc=None):
    archive = tmp_path / f"{backup_id}.tar.gz"
    entries = [("manifest.json", manifest)]
    if inspect_doc is not None:
        entries.append(("container_inspect.json", inspect_doc))
    with tarfile.open(archive, "w:gz") as tar:
        for fname, doc in entries:
            raw = json.dumps(doc).encode("utf-8")
            ti = tarfile.TarInfo(name=fname)
            ti.size = len(raw)
            tar.addfile(ti, io.BytesIO(raw))
    return str(archive)


@pytest.mark.parametrize(
    ("ref", "name", "labels"),
    [
        (C, C, {}),
        ("a" * 12, C, {}),
        (headscale_upgrade.PREVIOUS, headscale_upgrade.PREVIOUS, {}),
        ("a" * 12, headscale_upgrade.PREVIOUS, {}),
        ("moved", "moved", {"kiboto.part": "headscale"}),
        ("a" * 12, "moved", {"kiboto.part": "headscale"}),
    ],
)
def test_app_backup_refuses_headscale_without_pausing_or_archiving(monkeypatch, tmp_path, ref, name, labels):
    from backend.services import app_backup, docker_stacks

    info = {
        "Id": "a" * 64,
        "Name": "/" + name,
        "State": {"Running": True},
        "Config": {"Image": OLD_IMAGE, "Labels": labels},
        "Mounts": [],
    }
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(tmp_path / "app_backups.json"))
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: pytest.fail("touched backup dir"))

    def request(method, path, **kw):
        assert method == "GET", f"unexpected Docker write: {method} {path}"
        return 200, info

    monkeypatch.setattr(app_backup, "_docker_request", request)
    with pytest.raises(ValueError, match="Headscale"):
        app_backup.create_app_backup(ref)

    monkeypatch.setattr(docker_stacks, "app_details", lambda stack: {"containers": [{"id": "a" * 64}]})
    with pytest.raises(ValueError, match="Headscale"):
        app_backup.create_stack_backup("mesh-stack")


@pytest.mark.parametrize(
    ("manifest", "inspect_doc", "docker_info"),
    [
        ({"app_name": C, "container_name": C, "mounts": []}, None, None),
        (
            {"app_name": headscale_upgrade.PREVIOUS, "containers": [headscale_upgrade.PREVIOUS], "mounts": []},
            None,
            None,
        ),
        (
            {"app_name": "moved", "container_name": "moved", "mounts": []},
            {"Name": "/moved", "Config": {"Labels": {"kiboto.part": "headscale"}}},
            None,
        ),
        (
            {"app_name": "moved", "container_name": "moved", "mounts": []},
            None,
            {"Name": "/moved", "State": {"Running": True}, "Config": {"Labels": {"kiboto.part": "headscale"}}},
        ),
    ],
)
def test_app_restore_refuses_headscale_without_stopping_or_starting(
    monkeypatch, tmp_path, manifest, inspect_doc, docker_info
):
    from backend.services import app_backup

    bid = "abk_headscale_test"
    archive = _write_test_backup(tmp_path, bid, manifest, inspect_doc)
    reg = tmp_path / "app_backups.json"
    reg.write_text(json.dumps([{"id": bid, "filepath": archive, "app_name": manifest["app_name"]}]), encoding="utf-8")
    monkeypatch.setattr(app_backup, "APP_BACKUPS_REGISTRY_FILE", str(reg))
    monkeypatch.setattr(app_backup, "_put_back", lambda *a, **kw: pytest.fail("unpacked Headscale backup"))
    monkeypatch.setattr(app_backup, "_bring_back", lambda *a, **kw: pytest.fail("recreated Headscale"))

    def request(method, path, **kw):
        assert method == "GET", f"unexpected Docker write: {method} {path}"
        return (200, docker_info) if docker_info is not None else (404, {})

    monkeypatch.setattr(app_backup, "_docker_request", request)
    with pytest.raises(ValueError, match="Headscale"):
        app_backup.restore_app_backup(bid, recreate_container=True)


@pytest.mark.parametrize("name", [C, headscale_upgrade.PREVIOUS])
def test_catalog_reserves_both_server_names_even_while_absent(monkeypatch, name):
    from backend.services import app_catalog

    monkeypatch.setattr(app_catalog, "_app_to_deploy", lambda *args: ({"name": "Test"}, None))
    monkeypatch.setattr(app_catalog, "_docker_request", lambda *args: pytest.fail("changed server"))
    step = next(app_catalog._deploy_steps("example", container_name=name, replace_existing=True))
    assert step["step"] == "error" and "Headscale" in step["message"]
    for ref in (name, "a" * 12, "moved"):
        assert (
            app_catalog._set_aside(ref, {"Name": "/" + name, "Config": {"Labels": {"kiboto.part": "headscale"}}})
            is None
        )


@pytest.mark.parametrize("replace", [True, False])
def test_companion_cannot_use_a_renamed_headscale_server(monkeypatch, tmp_path, replace):
    from backend.services import app_catalog

    def request(method, path):
        assert method == "GET"
        if path.startswith("/networks/"):
            return 200, {}
        assert path == "/containers/example_db/json"
        return 200, {"Name": "/example_db", "Config": {"Labels": {"kiboto.part": "headscale"}}}

    monkeypatch.setattr(app_catalog, "_docker_request", request)
    monkeypatch.setattr(app_catalog, "_pull_image_blocking", lambda image: (True, ""))
    app = {"stack_services": {"db": {"image": "example"}}}
    steps = list(app_catalog._deploy_companions(app, "example", str(tmp_path), {}, replace))
    assert steps[-1]["step"] == "error" and "Headscale" in steps[-1]["message"]


def test_generic_edits_cannot_recreate_a_server_while_its_database_is_restored(env, monkeypatch):
    from backend.services import container_mutator

    _ran_before(env)
    env["box"].pinned_starts = False
    restore = headscale_copy.put_back
    seen = []

    def put_back(kept):
        for name in (C, headscale_upgrade.PREVIOUS, "moved"):
            labels = {"kiboto.part": "headscale"} if name == "moved" else {}
            info = {"Name": "/" + name, "Config": {"Labels": labels}}
            monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda cid, data=info: data)
            with pytest.raises(ValueError, match="Headscale"):
                container_mutator.recreate_container("a" * 12)
        seen.append(True)
        restore(kept)

    monkeypatch.setattr(headscale_copy, "put_back", put_back)
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.upgrade()
    assert exc.value.code == "upgrade_failed" and seen == [True]


def test_rollback_restores_when_the_new_container_was_never_created(env, monkeypatch):
    _ran_before(env)

    def refused(body):
        raise headscale_server.HeadscaleError("creation failed", "create_failed")

    monkeypatch.setattr(headscale_server, "create_container", refused)
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.upgrade()
    assert exc.value.code == "upgrade_failed"
    assert env["box"].containers[C]["image"] == OLD_IMAGE and env["box"].containers[C]["running"]
    assert (env["home"] / "etc/config.yaml").read_text() == OLD_CONFIG


def test_version_report_after_the_readiness_deadline_is_too_late(env, monkeypatch):
    _ran_before(env)
    now = [0.0]

    def late_version():
        now[0] += headscale_upgrade.READY_SECS + 1
        return headscale_server.VERSION

    monkeypatch.setattr(headscale_upgrade, "clock", lambda: now[0])
    monkeypatch.setattr(headscale_upgrade, "_reported_version", late_version)
    with pytest.raises(headscale_server.HeadscaleError, match="confirm.*version"):
        headscale_upgrade.upgrade()
    assert env["box"].containers[C]["image"] == OLD_IMAGE


@pytest.mark.parametrize(
    ("start", "inspect", "doc", "ok"),
    [
        (500, 200, {"Running": False, "ExitCode": 0}, False),
        (200, 500, {}, False),
        (200, 200, {"Running": False}, False),
        (200, 200, {"ExitCode": 0}, False),
        (200, 200, {"Running": True, "ExitCode": 0}, False),
        (200, 200, {"Running": False, "ExitCode": False}, False),
        (200, 200, {"Running": False, "ExitCode": 0}, True),
    ],
)
def test_real_docker_exec_must_confirm_probe_completion(monkeypatch, tmp_path, start, inspect, doc, ok):
    from unittest.mock import MagicMock

    from backend import docker_client

    now = [1.0]
    timeouts = []

    def connection(path, timeout):
        conn = MagicMock(timeout=timeout)
        responses = []

        def request(method, path, **kw):
            timeouts.append((conn.timeout, 5.0 - now[0]))
            now[0] += 0.05
            if path.endswith("/exec"):
                conn.version = json.loads(kw["body"])["Cmd"] == ["headscale", "version"]
                status, body = 201, b'{"Id":"probe"}'
            elif path.endswith("/start"):
                status, body = (start, headscale_server.VERSION.encode()) if conn.version else (200, b"[]")
            else:
                status, body = (
                    (inspect, json.dumps(doc).encode()) if conn.version else (200, b'{"Running":false,"ExitCode":0}')
                )
            response = MagicMock(status=status)
            response.read.return_value = body
            responses.append(response)

        conn.request.side_effect = request
        conn.getresponse.side_effect = lambda: responses.pop(0)
        return conn

    monkeypatch.setattr(docker_client, "docker_sock", lambda: str(tmp_path))
    monkeypatch.setattr(docker_client, "UnixHTTPConnection", connection)
    monkeypatch.setattr(headscale_copy, "container_info", lambda: {"running": True})
    monkeypatch.setattr(headscale_upgrade, "clock", lambda: now[0])
    monkeypatch.setattr(headscale_upgrade, "sleep", lambda delay: None)
    why = headscale_upgrade._answers(4, headscale_server.VERSION)
    assert (why == "") is ok
    assert timeouts and all(0 < timeout <= left for timeout, left in timeouts)


def test_probe_budget_covers_inspection_and_expires_between_exec_requests(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from backend import docker_client

    conn = MagicMock(timeout=15.0)
    inspect = MagicMock(status=200)
    inspect.read.return_value = b'{"State":{"Running":true}}'
    create = MagicMock(status=201)
    time_left = [0.25]

    def created():
        time_left[0] = 0.0
        return b'{"Id":"probe"}'

    create.read.side_effect = created
    conn.getresponse.side_effect = [inspect, create]
    monkeypatch.setattr(docker_client, "docker_sock", lambda: str(tmp_path))
    monkeypatch.setattr(docker_client, "UnixHTTPConnection", lambda *args, **kw: conn)
    with docker_client.verified_probes(lambda: time_left[0]):
        assert headscale_copy.container_info()["running"]
        conn.sock.settimeout.assert_called_with(0.25)
        assert not headscale_upgrade._reported_version()
    assert [call.args[0] for call in conn.request.call_args_list] == ["GET", "POST"]
    # The exhausted budget cannot leak to later work on the same worker.
    conn.getresponse.side_effect = [inspect]
    assert headscale_copy.container_info()["running"]


@pytest.mark.parametrize("expires_during", ["container", "ping", "sleep"])
def test_no_readiness_probe_starts_after_deadline(env, monkeypatch, expires_during):
    now = [0.0]
    calls = []

    def container():
        calls.append("container")
        if expires_during == "container":
            now[0] = 1.0
        return {"running": True}

    def ping(self):
        calls.append("ping")
        if expires_during == "ping":
            now[0] = 1.0
        return expires_during != "sleep"

    def sleep(delay):
        now[0] += delay

    monkeypatch.setattr(headscale_upgrade, "clock", lambda: now[0])
    monkeypatch.setattr(headscale_upgrade, "sleep", sleep)
    monkeypatch.setattr(headscale_copy, "container_info", container)
    monkeypatch.setattr(Adapter, "ping", ping)
    monkeypatch.setattr(headscale_upgrade, "_reported_version", lambda: calls.append("version") or "")
    assert headscale_upgrade._answers(1, headscale_server.VERSION)
    assert calls == (["container"] if expires_during == "container" else ["container", "ping"])


@pytest.mark.parametrize("response", [(503, {}), (404, {}), (200, {}), (200, {"State": {"Running": "false"}})])
def test_upgrade_requires_confirmed_original_state(env, monkeypatch, response):
    _ran_before(env)
    box = env["box"]
    home = env["home"]
    previous = home / headscale_upgrade.BEFORE
    previous.write_bytes(b"prior recovery point")
    box.pinned_starts = False
    docker = headscale_copy.docker
    checked = failed = False

    def request(method, path):
        nonlocal checked, failed
        if path == f"/images/{headscale_server.IMAGE}/json":
            checked = True
        if checked and not failed and path == f"/containers/{C}/json":
            failed = True
            return response
        return docker(method, path)

    monkeypatch.setattr(headscale_copy, "docker", request)
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.upgrade()
    assert failed and exc.value.code == "inspect_failed"
    assert box.stops() == [] and set(box.containers) == {C}
    assert box.containers[C]["running"] and box.containers[C]["image"] == OLD_IMAGE
    assert previous.read_bytes() == b"prior recovery point"
    assert (home / "lib/db.sqlite").read_bytes() == b"the household's devices"
    assert (home / "etc/config.yaml").read_text() == OLD_CONFIG


@pytest.mark.parametrize("response", [(503, {}), (200, {}), (404, {}), None])
def test_locked_inspection_cannot_turn_an_upgrade_into_an_install(env, monkeypatch, response):
    _ran_before(env)
    box = env["box"]
    assert headscale_server.status()["update"]
    request = headscale_server._docker

    def inspect(method, path, **kwargs):
        if path == f"/containers/{C}/json" and headscale_copy.LOCK.locked():
            if response is None:
                raise headscale_server.HeadscaleError("Disconnected", "no_docker")
            return response
        return request(method, path, **kwargs)

    monkeypatch.setattr(headscale_server, "_docker", inspect)
    with pytest.raises(headscale_server.HeadscaleError):
        headscale_upgrade.upgrade()
    assert all(method == "GET" for method, path in box.calls)
    assert box.containers[C]["running"] and box.containers[C]["image"] == OLD_IMAGE
    assert (env["home"] / "etc/config.yaml").read_text() == OLD_CONFIG


def test_turn_on_requires_confirmed_absence_before_install(env, monkeypatch):
    _ran_before(env)
    monkeypatch.setattr(headscale_server, "_docker", lambda *a, **kw: (503, {}))
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.turn_on()
    assert exc.value.code == "inspect_failed"
    assert (env["home"] / "etc/config.yaml").read_text() == OLD_CONFIG


def test_upgrade_respects_turn_off_before_lock(env, monkeypatch):
    _ran_before(env)
    turn_on = headscale_server.turn_on

    def after_turn_off(*args, **kwargs):
        headscale_server.turn_off()
        return turn_on(*args, **kwargs)

    monkeypatch.setattr(headscale_server, "turn_on", after_turn_off)
    with pytest.raises(headscale_server.HeadscaleError) as exc:
        headscale_upgrade.upgrade()
    assert exc.value.code == "headscale_off"
    assert not headscale_state.state()["enabled"] and not env["box"].containers[C]["running"]
    assert (env["home"] / "etc/config.yaml").read_text() == OLD_CONFIG


def test_nothing_stops_when_the_new_version_is_not_the_pinned_one(env, monkeypatch):
    _ran_before(env)
    box = env["box"]
    box.digests[headscale_server.IMAGE] = ["ghcr.io/juanfont/headscale@sha256:" + "2" * 64]
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "not_pinned" and box.stops() == [] and box.containers[C]["image"] == OLD_IMAGE
    from backend.services import container_mutator

    box.digests.pop(headscale_server.IMAGE)
    monkeypatch.setattr(container_mutator, "pull_container_image", lambda image, timeout=0: False)
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "pull_failed" and box.stops() == []


def test_without_a_copy_or_a_rename_nothing_is_updated(env, monkeypatch):
    _ran_before(env)
    box = env["box"]
    box.broken_archive = True  # Docker's copy of lib can't be read
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "copy_failed" and "could not be read" in str(e.value) and box.containers[C]["running"]
    box.broken_archive = False
    box.renames_ok = False
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "rename_failed" and box.containers[C]["image"] == OLD_IMAGE and box.containers[C]["running"]
    monkeypatch.setattr(headscale_copy, "stop", lambda: False)
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "stop_failed"
    with headscale_copy.LOCK, pytest.raises(headscale_server.HeadscaleError) as e:
        monkeypatch.setattr(headscale_copy, "WAIT_SECS", 0.01)
        headscale_upgrade.upgrade()
    assert e.value.code == "busy"


def test_a_way_back_that_fails_is_said_plainly(env, monkeypatch):
    _ran_before(env)
    box = env["box"]
    box.pinned_starts = False
    real = box.request

    def no_rename_back(method, path, body=None, timeout=15.0, headers=None):
        if path.startswith(f"/containers/{headscale_upgrade.PREVIOUS}/rename"):
            return 500, {}
        return real(method, path, body, timeout, headers)

    from backend import docker_client

    monkeypatch.setattr(docker_client, "docker_request", no_rename_back)
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "upgrade_back_failed" and "did not work either" in str(e.value)
    assert headscale_state.state()["last_error"] == str(e.value)
    assert headscale_state.state()["upgrade"]["back"] is False


def test_turning_on_a_server_of_the_version_before_goes_through_the_upgrade(env):
    _ran_before(env, running=False)
    box = env["box"]
    box.pinned_starts = False
    with pytest.raises(headscale_server.HeadscaleError, match="went back"):
        headscale_upgrade.turn_on(now=5.0)
    assert box.containers[C]["image"] == OLD_IMAGE and box.containers[C]["running"] is False  # as it was
    assert headscale_state.state()["enabled"] is False
    box.pinned_starts = True
    st = headscale_upgrade.turn_on(now=6.0)
    assert st["state"] == "running" and st["enabled"] is True and box.containers[C]["image"] == headscale_server.IMAGE


def test_the_upgrade_asks_first_and_only_when_there_is_one(env, monkeypatch):
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "headscale_off"
    _ran_before(env)
    monkeypatch.setattr(elevation_password, "enforced", lambda: True)
    with pytest.raises(elevation_password.PasswordNeeded):
        headscale_upgrade.upgrade()
    assert env["box"].stops() == []
    monkeypatch.setattr(elevation_password, "enforced", lambda: False)
    headscale_upgrade.upgrade()
    with pytest.raises(headscale_server.HeadscaleError) as e:
        headscale_upgrade.upgrade()
    assert e.value.code == "up_to_date"


def test_a_log_line_never_carries_a_key():
    line = "FTL node nodekey:abc123 mkey:def456 tskey-auth-kXYZ and " + "A" * 40 + " failed"
    said = headscale_upgrade._scrubbed(line)
    assert "abc123" not in said and "def456" not in said and "kXYZ" not in said and "A" * 40 not in said
    assert said.startswith("FTL node") and said.endswith("failed")


# ------------------------------------------------------------------------------------------ routes
def test_the_update_route(client, auth_headers, monkeypatch):
    from backend.services import peer_listener

    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: False)
    seen = []
    monkeypatch.setattr(
        headscale_upgrade, "upgrade", lambda reauth, now, actor, ip: seen.append(actor) or {"state": "running"}
    )
    r = client.post("/api/network/headscale/upgrade", json={}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"state": "running"} and seen
    for code, status in (("up_to_date", 409), ("upgrade_failed", 400)):

        def fails(reauth, now, actor, ip, code=code):
            raise headscale_server.HeadscaleError("no", code)

        monkeypatch.setattr(headscale_upgrade, "upgrade", fails)
        r = client.post("/api/network/headscale/upgrade", json={}, headers=auth_headers)
        assert r.status_code == status and r.json()["error"] == code

    def asks(reauth, now, actor, ip):
        raise elevation_password.PasswordNeeded(["NetworkMode=host"])

    monkeypatch.setattr(headscale_upgrade, "upgrade", asks)
    r = client.post("/api/network/headscale/upgrade", json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == elevation_password.ERROR

    def refused(reauth, now, actor, ip):
        raise elevation_password.PasswordRefused("wrong")

    monkeypatch.setattr(headscale_upgrade, "upgrade", refused)
    assert client.post("/api/network/headscale/upgrade", json={}, headers=auth_headers).status_code == 403
    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: True)
    r = client.post("/api/network/headscale/upgrade", json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "from_tailnet"
