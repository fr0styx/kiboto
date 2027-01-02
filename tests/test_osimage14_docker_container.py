"""OSIMAGE-14: in the Companion's install files only the kiboto-docker container has the Docker socket.

It runs Kiboto's allow-list proxy (backend/docker_proxy.py) on a socket in a folder both containers
share; Kiboto's own container gets that folder and KIBOTO_DOCKER_SOCK, never /var/run/docker.sock."""

import asyncio
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET

import pytest
import yaml

from backend import docker_proxy, main
from backend.services import docker_box, self_updater

ROOT = pathlib.Path(__file__).resolve().parents[1]
SHARED = "/run/kiboto-docker"
SOCK = "/run/kiboto-docker/docker.sock"


def _services(name: str) -> dict:
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))["services"]


def _target(volume: str) -> str:
    # Keep Compose's variable expression intact so the target can be compared with POOL_PATH.
    return re.split(r":(?!-)", volume, maxsplit=2)[1]


def _env(service: dict) -> dict:
    env = service.get("environment") or []
    return dict(e.split("=", 1) for e in env) if isinstance(env, list) else dict(env)


def test_kibotos_own_container_has_no_docker_socket():
    for name in ("docker-compose.yml", "docker-compose.linux.yml"):
        kiboto = _services(name)["kiboto"]
        assert not [v for v in kiboto["volumes"] if "docker.sock" in v], name
        assert f"{SHARED}:{SHARED}" in kiboto["volumes"], name
        assert _env(kiboto)["KIBOTO_DOCKER_SOCK"] == SOCK, name
        assert "kiboto-docker" in kiboto["depends_on"], name


def test_the_kiboto_docker_container_holds_it_and_only_proxies():
    for name in ("docker-compose.yml", "docker-compose.linux.yml"):
        services = _services(name)
        proxy = services["kiboto-docker"]
        assert proxy["command"] == ["python3", "-m", "backend.docker_proxy"], name
        assert "/var/run/docker.sock:/var/run/docker.sock" in proxy["volumes"], name
        assert f"{SHARED}:{SHARED}" in proxy["volumes"], name
        assert _env(proxy)["KIBOTO_DOCKER_PROXY_SOCK"] == SOCK, name
        # no network, nothing written but its socket and its own log, no capabilities
        assert proxy["network_mode"] == "none" and proxy["read_only"] is True and proxy["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in proxy["security_opt"], name
        assert f"kiboto-docker-audit:{docker_proxy.AUDIT_DIR}" in proxy["volumes"], name
        # Kiboto's data and the storage, read only, at the paths Kiboto has them: the proxy judges binds by them
        kiboto = services["kiboto"]
        data = next(v for v in kiboto["volumes"] if _target(v) == "/app/data")
        assert f"{data.split(':')[0]}:/app/data:ro" in proxy["volumes"], name
        pool = _env(kiboto)["POOL_PATH"]
        assert _env(proxy)["POOL_PATH"] == pool, name
        assert [v for v in proxy["volumes"] if _target(v) == pool and ":ro" in v], name
        # nothing else gets the socket
        others = [s for n, s in services.items() if n != "kiboto-docker"]
        assert not [v for s in others for v in (s.get("volumes") or []) if "docker.sock" in v], name


def _configs(path: str) -> dict[str, ET.Element]:
    tree = ET.parse(ROOT / path)
    return {c.get("Target"): c for c in tree.getroot().iter("Config")}


def test_the_unraid_templates_split_it_the_same_way():
    kiboto = _configs("unraid/kiboto.xml")
    assert kiboto["/var/run/docker.sock"].get("Default") == "" and not (kiboto["/var/run/docker.sock"].text or "")
    assert kiboto[SHARED].get("Default") == SHARED and kiboto["KIBOTO_DOCKER_SOCK"].get("Default") == SOCK
    proxy_root = ET.parse(ROOT / "unraid/kiboto-docker.xml").getroot()
    assert proxy_root.findtext("PostArgs") == "python3 -m backend.docker_proxy"
    assert proxy_root.findtext("Network") == "none"
    extra = proxy_root.findtext("ExtraParams") or ""
    assert "--read-only" in extra and "--cap-drop ALL" in extra
    proxy = _configs("unraid/kiboto-docker.xml")
    assert proxy["/var/run/docker.sock"].get("Default") == "/var/run/docker.sock"
    assert proxy[SHARED].get("Default") == SHARED and proxy["KIBOTO_DOCKER_PROXY_SOCK"].get("Default") == SOCK
    assert proxy["/app/data"].get("Mode") == "ro" and proxy["/mnt/user"].get("Mode") == "ro"
    assert proxy["/app/data"].get("Default") == kiboto["/app/data"].get("Default")


def test_the_guides_say_what_access_remains():
    guide = (ROOT / "docs" / "INSTALLATION.md").read_text(encoding="utf-8")
    assert "### Docker access: the kiboto-docker container" in guide
    assert "can still become root on this machine" in guide
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "kiboto-docker" in security and "it is\nnot a sandbox" in security
    assert "kiboto-docker" in (ROOT / "README.md").read_text(encoding="utf-8")


# --- Kiboto finds the proxy container's socket ------------------------------------------------
def test_kiboto_uses_the_proxy_containers_socket(tmp_path, monkeypatch):
    sock = tmp_path / "docker.sock"
    sock.write_text("")  # stands for the socket: only its presence is looked at
    monkeypatch.setenv("KIBOTO_DOCKER_SOCK", str(sock))
    asked = []
    monkeypatch.setattr(docker_box, "check", lambda at, data_dir, **_kw: asked.append(at) or "ok")
    assert main._proxy_container(wait=0) is True
    assert asked == [str(sock)]  # and it asks that container which version it runs


def test_without_its_socket_kiboto_says_so(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("KIBOTO_DOCKER_SOCK", str(tmp_path / "missing.sock"))
    assert main._proxy_container(wait=0) is False
    assert "kiboto-docker" in caplog.text
    monkeypatch.delenv("KIBOTO_DOCKER_SOCK")
    assert main._proxy_container(wait=0) is False


# --- its own record ---------------------------------------------------------------------------
def test_in_its_own_container_the_audit_goes_to_its_own_folder_and_log(tmp_path, monkeypatch, capsys):
    own = tmp_path / "own-log"
    own.mkdir()
    monkeypatch.setattr(docker_proxy, "AUDIT_DIR", str(own))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    body = json.dumps({"Image": "x:1", "HostConfig": {"Privileged": True}}).encode()
    docker_proxy._audit("POST", "/containers/create", ["privileged"], body)
    entry = json.loads((own / "docker-proxy-audit.log").read_text().splitlines()[0])
    assert entry["reasons"] == ["privileged"] and entry["image"] == "x:1"
    assert "[DockerProxy] elevated" in capsys.readouterr().out
    assert not (tmp_path / "data" / "docker-proxy-audit.log").exists()


def test_beside_kiboto_the_audit_stays_in_its_data_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(docker_proxy, "AUDIT_DIR", str(tmp_path / "not-here"))
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("DATA_DIR", str(data))
    docker_proxy._audit("POST", "/containers/create", ["privileged"], b"{}")
    assert os.path.exists(data / "docker-proxy-audit.log")
    assert "[DockerProxy] elevated" not in capsys.readouterr().out


# --- the two containers stay one version ------------------------------------------------------
@pytest.fixture
def short_dir():
    """A folder with a short path: a Unix socket's path has a small limit (104 bytes on a Mac)."""
    d = tempfile.mkdtemp(prefix="kb", dir="/tmp")
    yield d
    for name in os.listdir(d):
        os.unlink(os.path.join(d, name))
    os.rmdir(d)


def test_the_proxy_answers_its_own_version_without_docker(short_dir, monkeypatch):
    monkeypatch.setenv("BUILD_COMMIT", "0123456789abcdef")
    sock = os.path.join(short_dir, "p.sock")

    async def ask():
        # no Docker behind it: a question passed on would get "docker daemon unreachable"
        server = await docker_proxy.serve(listen=sock, upstream=os.path.join(short_dir, "none.sock"))
        async with server:
            return await asyncio.to_thread(docker_box.ask_version, sock)

    said = asyncio.run(ask())
    assert said == docker_proxy.own_version() and said.endswith("+0123456789ab")


def _answering(short_dir: str, reply: bytes) -> str:
    sock = os.path.join(short_dir, "old.sock")

    async def one(r, w):
        await r.readuntil(b"\r\n\r\n")
        w.write(reply)
        await w.drain()
        w.close()

    async def ask():
        server = await asyncio.start_unix_server(one, path=sock)
        async with server:
            return await asyncio.to_thread(docker_box.ask_version, sock)

    return asyncio.run(ask())


def test_a_proxy_that_does_not_know_the_question_is_an_older_one(short_dir):
    refused = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
    assert _answering(short_dir, refused) == docker_box.OLDER


def test_no_answer_is_not_a_version(short_dir, monkeypatch):
    monkeypatch.setattr(docker_box, "STATE", {"check": "ok", "theirs": "", "ours": ""})
    assert docker_box.ask_version(os.path.join(short_dir, "nobody.sock"), timeout=1) is None
    slept = []
    monkeypatch.setattr(docker_box.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setenv("KIBOTO_DOCKER_SOCK", os.path.join(short_dir, "nobody.sock"))
    assert docker_box.check(os.path.join(short_dir, "nobody.sock"), short_dir) == "failed"
    assert len(slept) == docker_box.ASK_TRIES - 1  # a just recreated container gets a moment
    assert docker_box.health_check() == "failed"
    monkeypatch.delenv("KIBOTO_DOCKER_SOCK")
    assert docker_box.health_check() == ""


def test_late_proxy_and_docker_recovery_are_visible_in_health(short_dir, monkeypatch):
    from backend.api import system

    sock = os.path.join(short_dir, "proxy.sock")
    upstream = os.path.join(short_dir, "engine.sock")
    monkeypatch.setattr(docker_box, "STATE", {"check": "", "theirs": "", "ours": ""})
    monkeypatch.setattr(docker_box, "_checked_at", 0.0)
    monkeypatch.setattr(docker_box, "PROBE_INTERVAL", 0)
    monkeypatch.setattr(system, "_PROCESS_STARTED", system.time.time())
    monkeypatch.setattr(system, "_DB_CHECK", {"state": "ok", "at": system.time.time()})
    monkeypatch.setattr(system.Z_STATE, "collector_heartbeat", system.time.time())
    assert "docker_box" not in system._health_checks()
    monkeypatch.setenv("KIBOTO_DOCKER_SOCK", sock)
    assert not main._proxy_container(wait=0)
    assert system._health_checks()["docker_box"] == "starting"
    monkeypatch.setattr(system, "_PROCESS_STARTED", system.time.time() - 120)
    assert system.health().status_code == 503
    assert system._health_checks()["docker_box"] == "failed"

    async def engine(reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        assert request.startswith(b"GET /_ping ")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK")
        await writer.drain()
        writer.close()

    async def probe():
        # Execute the updater's exact in-container probe against the same socket.
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            self_updater._BOX_PROBE,
            env={**os.environ, "KIBOTO_DOCKER_PROXY_SOCK": sock},
            stdout=asyncio.subprocess.PIPE,
        )
        out, _ = await proc.communicate()
        assert proc.returncode == 0
        return json.loads(out)["status"]

    async def exercise():
        async with await docker_proxy.serve(listen=sock, upstream=upstream):
            assert await asyncio.to_thread(docker_box.ask_version, sock) == docker_proxy.own_version()
            assert await probe() == "failed"
            assert (await asyncio.to_thread(system.health)).status_code == 503
            async with await asyncio.start_unix_server(engine, path=upstream):
                assert await probe() == "ok"
                response = await asyncio.to_thread(system.health)
                assert response.status_code == 200
                assert json.loads(response.body)["checks"]["docker_box"] == "ok"
            assert (await asyncio.to_thread(system.health)).status_code == 503

    asyncio.run(exercise())


@pytest.fixture
def said(monkeypatch):
    events, alerts = [], []
    import backend.services.notifications as notifications
    import backend.state as state

    monkeypatch.setattr(state, "add_event", lambda *a, **_kw: events.append(a))
    monkeypatch.setattr(notifications, "send_notification", lambda *a, **_kw: alerts.append((a, _kw)))
    monkeypatch.setattr(docker_box.time, "sleep", lambda s: None)
    monkeypatch.setattr(docker_box, "STATE", {"check": "", "theirs": "", "ours": ""})
    monkeypatch.setenv("KIBOTO_DOCKER_SOCK", "/x.sock")
    monkeypatch.setattr(docker_box, "_get", lambda *args: (200, b"OK"))
    monkeypatch.setattr(docker_box, "_checked_at", 0.0)
    return events, alerts


def test_the_same_version_is_ok_and_says_nothing(tmp_path, monkeypatch, said):
    monkeypatch.setattr(docker_box, "ask_version", lambda sock, **_kw: docker_proxy.own_version())
    assert docker_box.check("/x.sock", str(tmp_path)) == "ok"
    assert docker_box.health_check() == "ok" and said == ([], [])


def test_another_version_is_said_once_with_the_fix_and_kiboto_keeps_working(tmp_path, monkeypatch, said, caplog):
    events, alerts = said
    monkeypatch.setattr(docker_box, "ask_version", lambda sock, **_kw: "2.1.2+abc1234")
    assert docker_box.check("/x.sock", str(tmp_path)) == "other_version"
    assert docker_box.check("/x.sock", str(tmp_path)) == "other_version"  # the next start
    assert len(events) == 1 and len(alerts) == 1  # once for this pair of versions
    level, title, message, text = events[0]
    assert level == "warning" and "2.1.2+abc1234" in message and docker_proxy.own_version() in message
    assert "docker compose pull" in message and "Docker tab" in message and "keeps working" in message
    assert text["title_key"] == "ev.docker_box_version.title" and text["params"]["theirs"] == "2.1.2+abc1234"
    assert "kiboto-docker" in caplog.text
    # health: the check says so, and a different version is not a failed part
    from backend.api import system

    other = json.loads(system.health().body)
    assert other["checks"]["docker_box"] == "other_version"
    monkeypatch.setattr(docker_box, "STATE", {**docker_box.STATE, "check": "ok"})
    same = json.loads(system.health().body)
    assert same["checks"]["docker_box"] == "ok" and other["status"] == same["status"]


def test_a_new_pair_of_versions_is_said_again(tmp_path, monkeypatch, said):
    events, _ = said
    for theirs in ("2.1.2+aaa", "2.1.3+bbb"):
        monkeypatch.setattr(docker_box, "ask_version", lambda sock, v=theirs, **_kw: v)
        docker_box.check("/x.sock", str(tmp_path))
    assert len(events) == 2


def test_the_words_are_in_every_language():
    for lang in ("en", "de", "fr", "es", "zh"):
        text = (ROOT / "frontend" / "src" / "locales" / f"{lang}.js").read_text(encoding="utf-8")
        for key in ("ev.docker_box_version.title", "ev.docker_box_version.msg"):
            assert f'"{key}"' in text, (lang, key)
        msg = re.search(r'"ev\.docker_box_version\.msg": (".*"),', text).group(1)
        assert "{theirs}" in msg and "{ours}" in msg and "docker compose pull" in msg, lang


# --- the in-app update takes kiboto-docker along -----------------------------------------------
NEW = "ghcr.io/fr0styx/kiboto:2.1.4"


class Docker:
    """Just enough of Docker for the updater: the kiboto and kiboto-docker containers, by name."""

    def __init__(self, box_image="sha256:old", box_start=204, box_runs=True, kiboto_runs=True):
        self.calls: list[tuple[str, str, object]] = []
        self.probes = ["ok"]
        self.client_ping = "ok"
        self.original = {"box": "ok", "app": "ok", "client": "ok"}
        self.names = {"kiboto": "sha256:old"}
        if box_image:
            self.names["kiboto-docker"] = box_image
        self.box_start, self.box_runs, self.kiboto_runs = box_start, box_runs, kiboto_runs
        self.ids = {name: f"id-{name}" for name in self.names}
        self.running = set(self.ids.values())
        self.labels = {}
        self.lost = ""
        self.guest = False
        self.shutdown = "off"
        self.timeouts = {}

    def _inspect(self, name):
        cfg = {"Image": "ghcr.io/fr0styx/kiboto:latest", "Env": ["BUILD_COMMIT=old", "POOL_PATH=/mnt/user"]}
        if name == "kiboto" and "kiboto-docker" in self.names:
            cfg["Env"].append(f"KIBOTO_DOCKER_SOCK={SOCK}")
        host = {"NetworkMode": "none"} if name.startswith("kiboto-docker") else {"NetworkMode": "bridge"}
        cid = self.ids[name]
        cfg["Labels"] = self.labels.get(cid, {})
        state = (
            {"Running": True, "Health": {"Status": "healthy"}}
            if cid in self.running
            else {"Running": False, "Status": "exited"}
        )
        return {
            "Id": cid,
            "Name": "/" + name,
            "State": state,
            "Image": self.names[name],
            "Config": cfg,
            "HostConfig": host,
        }

    def __call__(self, method, path, body=None, timeout=30.0, **_kw):
        self.calls.append((method, path, body))
        self.timeouts[path] = timeout
        answer = self.apply(method, path, body)
        if self.lost == path:
            self.lost = ""
            raise RuntimeError("response lost after Docker applied the change")
        return answer

    def apply(self, method, path, body):
        ref = path.split("/")[2].split("?")[0]
        name = next((key for key, cid in self.ids.items() if cid == ref), ref)
        if method == "GET" and path.startswith("/containers/") and path.endswith("/json"):
            return (200, self._inspect(name)) if name in self.names else (404, {})
        if method == "GET" and path.startswith("/images/"):
            image = path[len("/images/") : -len("/json")]
            return 200, {"Id": "sha256:new" if image == NEW else image, "Config": {"Env": ["BUILD_COMMIT=old"]}}
        if method == "POST" and "/rename?name=" in path:
            dest = path.split("?name=")[1]
            if dest in self.ids:
                return 409, {}
            self.names[dest] = self.names.pop(name)
            self.ids[dest] = self.ids.pop(name)
            return 204, {}
        if method == "POST" and path.startswith("/containers/create?name="):
            dest = path.split("?name=")[1]
            cid = f"new-{dest}"
            self.names[dest] = "sha256:new"
            self.ids[dest] = cid
            self.labels[cid] = body["Labels"]
            return 201, {"Id": cid}
        if method == "POST" and "/stop?" in path and name in self.ids:
            if self.ids[name] == "new-kiboto" and self.guest:
                if self.shutdown == "busy":
                    raise TimeoutError("the monitor owner is still waiting")
                if self.shutdown == "unsupported":
                    return 500, {}
                if self.shutdown == "still_running":
                    return 204, {}  # even a positive acknowledgement needs verification
            self.running.discard(self.ids[name])
            return 204, {}
        if method == "POST" and path.startswith("/containers/") and path.endswith("/start"):
            cid = self.ids[name]
            if cid == "new-kiboto-docker" and self.box_start != 204:
                return self.box_start, {}
            if (cid != "new-kiboto-docker" or self.box_runs) and (cid != "new-kiboto" or self.kiboto_runs):
                self.running.add(cid)
            return 204, {}
        if method == "DELETE":
            if name not in self.ids:
                return 404, {}
            if self.ids[name] in self.running:
                return 409, {}
            self.ids.pop(name)
            self.names.pop(name)
            return 204, {}
        if path.startswith("/containers/id-kiboto/top?"):
            return 200, {"Processes": [["1", "python3"]]}
        if path.startswith("/containers/new-kiboto/top"):
            if self.shutdown == "lingering" and self.guest:
                return 200, {"Titles": ["PID", "COMMAND"], "Processes": [["23", "qemu-system-x86"]]}
            if "new-kiboto" not in self.running or self.shutdown == "unknown":
                return 409, {}
            rows = [["1", "python3"]]
            if self.guest:
                rows.append(["23", "qemu-system-x86"])
            return 200, {"Titles": ["PID", "COMMAND"], "Processes": rows}
        if path == "/containers/id-kiboto-docker/exec":
            assert body["Cmd"][-1] == self_updater._BOX_PROBE
            return 201, {"Id": "box"}
        if path == "/containers/id-kiboto/exec":
            assert body["Cmd"][-1] in (self_updater._CLIENT_PROBE, self_updater._HEALTH_PROBE)
            return 201, {"Id": "client" if body["Cmd"][-1] == self_updater._CLIENT_PROBE else "app"}
        if path.startswith("/exec/") and ref in self.original:
            return 200, {"status": self.original[ref]}
        if path == "/containers/new-kiboto/exec" and body["Cmd"][-1] == self_updater._CLIENT_PROBE:
            return 201, {"Id": "client-ping"}
        if path == "/exec/client-ping/start":
            return 200, {"status": self.client_ping}
        if path == "/containers/new-kiboto-docker/exec":
            assert body["Cmd"] == ["python3", "-c", self_updater._BOX_PROBE]
            return 201, {"Id": "ping"}
        if path == "/exec/ping/start":
            return 200, {"status": self.probes.pop(0) if len(self.probes) > 1 else self.probes[0]}
        if method == "POST" and path.endswith("/exec"):
            return 404, {}  # the app can't be asked: its steady run decides
        return 204, {}

    def paths(self):
        return [(m, p) for m, p, _ in self.calls]

    def created(self, name):
        return next(b for m, p, b in self.calls if p == f"/containers/create?name={name}")


@pytest.fixture
def docker(monkeypatch):
    monkeypatch.setattr(main.Z_STATE, "shutting_down", False)
    clock = {"t": 1000.0}
    monkeypatch.setattr(self_updater.time, "time", lambda: clock["t"])
    monkeypatch.setattr(self_updater.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))

    def make(**kw):
        fake = Docker(**kw)
        monkeypatch.setattr(self_updater, "_docker_request", fake)
        return fake

    return make


def _update(tmp_path):
    self_updater.apply_update_from_helper("kiboto", NEW, delay=0.0, data_dir=str(tmp_path), ok_dwell=10)


def _result(tmp_path):
    return json.loads((tmp_path / self_updater.RESULT_FILE).read_text())


def test_the_update_recreates_kiboto_docker_on_the_same_image_first(tmp_path, docker, monkeypatch):
    monkeypatch.setattr("backend.services.data_snapshot.take_snapshot", lambda *a, **_kw: None)
    fake = docker()
    _update(tmp_path)
    paths = fake.paths()
    box = fake.created("kiboto-docker")
    assert box["Image"] == NEW and fake.created("kiboto")["Image"] == NEW
    assert box["HostConfig"]["NetworkMode"] == "none"
    assert not [e for e in box["Env"] if e.startswith("BUILD_COMMIT=")]  # the new image says its own
    # kiboto-docker first, so the new Kiboto finds its own version there at start
    assert paths.index(("POST", "/containers/create?name=kiboto-docker")) < paths.index(
        ("POST", "/containers/create?name=kiboto")
    )
    assert ("DELETE", "/containers/id-kiboto-docker?v=false") in paths
    assert _result(tmp_path)["result"] == "updated"


def test_a_kiboto_docker_on_that_image_already_is_left_alone(tmp_path, docker, monkeypatch):
    monkeypatch.setattr("backend.services.data_snapshot.take_snapshot", lambda *a, **_kw: None)
    fake = docker(box_image="sha256:new")
    _update(tmp_path)
    assert ("POST", "/containers/create?name=kiboto-docker") not in fake.paths()
    assert _result(tmp_path)["result"] == "updated"


def test_without_kiboto_docker_only_kiboto_is_recreated(tmp_path, docker, monkeypatch):
    monkeypatch.setattr("backend.services.data_snapshot.take_snapshot", lambda *a, **_kw: None)
    fake = docker(box_image="")
    _update(tmp_path)
    assert not [p for m, p in fake.paths() if "kiboto-docker" in p and m != "GET"]
    assert _result(tmp_path)["result"] == "updated"


@pytest.mark.parametrize("kw", [{"box_start": 500}, {"box_runs": False}])
def test_a_kiboto_docker_that_does_not_start_stops_the_update(tmp_path, docker, monkeypatch, kw):
    monkeypatch.setattr("backend.services.data_snapshot.take_snapshot", lambda *a, **_kw: None)
    fake = docker(**kw)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    paths = fake.paths()
    assert ("POST", "/containers/create?name=kiboto") not in paths  # Kiboto itself was not touched
    assert ("POST", "/containers/id-kiboto-docker/rename?name=kiboto-docker") in paths
    assert fake.names["kiboto-docker"] == "sha256:old"
    assert paths.index(("POST", "/exec/box/start")) < paths.index(("POST", "/containers/id-kiboto/start"))
    assert ("POST", "/exec/app/start") in paths
    assert ("POST", "/exec/client/start") in paths
    said = _result(tmp_path)
    assert said["result"] == "not_applied" and "kiboto-docker" in said["reason"]
    assert self_updater.reason_words(said["reason"])["key"].startswith("ev.update_reason.box_")


def test_an_update_that_does_not_hold_takes_kiboto_docker_back_too(tmp_path, docker, monkeypatch):
    monkeypatch.setattr("backend.services.data_snapshot.take_snapshot", lambda *a, **_kw: None)
    fake = docker(kiboto_runs=False)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    paths = fake.paths()
    assert ("POST", "/containers/id-kiboto-docker/rename?name=kiboto-docker") in paths
    assert ("POST", "/containers/id-kiboto/rename?name=kiboto") in paths
    assert fake.names["kiboto-docker"] == "sha256:old" and fake.names["kiboto"] == "sha256:old"
    assert _result(tmp_path)["result"] == "rolled_back"


def test_running_proxy_must_reach_docker_before_update(tmp_path, docker):
    from backend.services import data_snapshot

    settings = tmp_path / "settings.json"
    settings.write_text("earlier")
    old = data_snapshot.take_snapshot(str(tmp_path), "previous")
    settings.write_text("current")
    fake = docker()
    fake.probes = ["failed"]
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper("kiboto", NEW, delay=0.0, data_dir=str(tmp_path), restore_from=old)
    assert fake.names == {"kiboto": "sha256:old", "kiboto-docker": "sha256:old"}
    assert ("POST", "/containers/create?name=kiboto") not in fake.paths()
    assert settings.read_text() == "current"
    assert _result(tmp_path)["result"] == "not_applied"


def test_running_proxy_can_take_a_moment_to_serve_docker(tmp_path, docker):
    fake = docker()
    fake.probes = ["failed", "", "ok"]
    _update(tmp_path)
    assert fake.paths().count(("POST", "/exec/ping/start")) == 3
    assert _result(tmp_path)["result"] == "updated"


def test_healthy_replacement_must_reach_the_proxy_on_its_own_mount(tmp_path, docker):
    fake = docker()
    fake.client_ping = "failed"
    with pytest.raises(SystemExit):
        _update(tmp_path)
    assert ("POST", "/exec/client-ping/start") in fake.paths()
    assert fake.names == {"kiboto": "sha256:old", "kiboto-docker": "sha256:old"}
    assert _result(tmp_path)["result"] == "rolled_back"


@pytest.mark.parametrize("name", ["kiboto", "kiboto-docker"])
@pytest.mark.parametrize("action", ["stop", "rename", "create", "start", "trial_stop", "remove", "put_back", "restart"])
def test_lost_docker_response_after_mutation(tmp_path, docker, name, action):
    from backend.services import data_snapshot

    settings = tmp_path / "settings.json"
    settings.write_text("earlier")
    earlier = data_snapshot.take_snapshot(str(tmp_path), "previous")
    settings.write_text("current")
    fake = docker()
    fake.client_ping = "failed"  # also exercise lost replies during recovery
    fake.lost = {
        "stop": f"/containers/id-{name}/stop?t={'-1&signal=SIGTERM' if name == 'kiboto' else 10}",
        "rename": f"/containers/id-{name}/rename?name={name}-rollback",
        "create": f"/containers/create?name={name}",
        "start": f"/containers/new-{name}/start",
        "trial_stop": f"/containers/new-{name}/stop?t={'-1&signal=SIGTERM' if name == 'kiboto' else 10}",
        "remove": f"/containers/new-{name}?v=false",
        "put_back": f"/containers/id-{name}/rename?name={name}",
        "restart": f"/containers/id-{name}/start",
    }[action]
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper("kiboto", NEW, delay=0.0, data_dir=str(tmp_path), restore_from=earlier)
    assert not fake.lost
    assert fake.ids == {"kiboto": "id-kiboto", "kiboto-docker": "id-kiboto-docker"}
    assert fake.running == set(fake.ids.values())
    assert settings.read_text() == "current"
    assert _result(tmp_path)["result"] in ("rolled_back", "not_applied")
    assert not _result(tmp_path).get("rollback_failed")


@pytest.mark.parametrize("fault", ["rejected", "lost", "exited", "unknown", "started", "restarting", "pid"])
def test_rejected_trial_with_guests_needs_proof_it_never_started(tmp_path, docker, monkeypatch, fault):
    from backend.services import data_snapshot

    settings = tmp_path / "settings.json"
    settings.write_text("earlier")
    (tmp_path / "vms.json").write_text('[{"id": "router", "autostart": true}]')
    earlier = data_snapshot.take_snapshot(str(tmp_path), "previous")
    settings.write_text("current")
    fake = docker()
    apply = fake.apply
    state = {"Status": "created", "Running": False, "StartedAt": "0001-01-01T00:00:00Z", "Pid": 0}
    if fault == "exited":
        state["Status"] = "exited"
    elif fault == "unknown":
        state.pop("StartedAt")
    elif fault == "started":
        state["StartedAt"] = "2026-01-01T00:00:00Z"
    elif fault == "restarting":
        state["Restarting"] = True
    elif fault == "pid":
        state["Pid"] = 271

    def reject(method, path, body):
        if path == "/containers/new-kiboto/start":
            if fault == "lost":
                raise TimeoutError("start may still be pending")
            return 500, {"message": "invalid runtime"}
        status, info = apply(method, path, body)
        if path == "/containers/new-kiboto/json":
            info["State"] = state
        return status, info

    monkeypatch.setattr(fake, "apply", reject)
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper("kiboto", NEW, delay=0, data_dir=str(tmp_path), restore_from=earlier)
    assert not any("/containers/new-kiboto/stop" in p or "force=true" in p for _, p in fake.paths())
    if fault == "rejected":
        assert _result(tmp_path)["result"] == "rolled_back"
        assert fake.ids == {"kiboto": "id-kiboto", "kiboto-docker": "id-kiboto-docker"}
        assert fake.running == set(fake.ids.values())
        assert settings.read_text() == "current"
    else:
        assert _result(tmp_path)["rollback_failed"]
        assert fake.ids["kiboto"] == "new-kiboto" and "id-kiboto" not in fake.running
        assert settings.read_text() == "earlier"


@pytest.mark.parametrize(
    "fault", ["box_exit", "box_ping", "app_exit", "degraded", "client_ping", "unchanged", "no_health"]
)
def test_restart_acknowledgement_is_not_recovery(tmp_path, docker, monkeypatch, fault):
    fake = docker(kiboto_runs=False)
    if fault == "box_ping":
        fake.original["box"] = "failed"
    if fault == "client_ping":
        fake.original["client"] = "failed"
    if fault == "degraded":
        fake.original["app"] = "degraded"
    if fault == "unchanged":
        fake.lost = "/containers/id-kiboto/stop?t=-1&signal=SIGTERM"
    apply = fake.apply

    def exit_after_start(method, path, body):
        if fault == "no_health" and path == "/containers/id-kiboto/exec":
            return 404, {}
        result = apply(method, path, body)
        if fault == "no_health" and path == "/containers/id-kiboto/json":
            result[1]["State"].pop("Health", None)
        if path == "/containers/id-kiboto/start" and fault in ("app_exit", "unchanged"):
            fake.running.remove("id-kiboto")
        if path == "/containers/id-kiboto-docker/start" and fault == "box_exit":
            fake.running.remove("id-kiboto-docker")
        return result

    monkeypatch.setattr(fake, "apply", exit_after_start)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    outcome = _result(tmp_path)
    assert outcome["result"] == "not_applied" and outcome["rollback_failed"]
    if fault.startswith("box_"):
        assert ("POST", "/containers/id-kiboto/start") not in fake.paths()
    if fault != "unchanged":
        assert (tmp_path / "backups" / "pre-update").is_dir()


@pytest.mark.parametrize("trial", ["older", "never_running", "created_empty_registry"])
def test_empty_vm_registry_allows_rollback_without_a_receipt(tmp_path, docker, monkeypatch, trial):
    registry = tmp_path / "vms.json"
    settings = tmp_path / "settings.json"
    settings.write_text("original")
    if trial != "created_empty_registry":
        registry.write_text("[]")
    fake = docker(kiboto_runs=trial != "never_running")
    fake.client_ping = "failed"
    apply = fake.apply

    def deliver(method, path, body):
        if path == "/containers/new-kiboto/start":
            settings.write_text("trial")
        if path.startswith("/containers/new-kiboto/stop?") and trial == "created_empty_registry":
            registry.write_text("[ ]\n")
        return apply(method, path, body)  # an older trial never writes a receipt

    monkeypatch.setattr(fake, "apply", deliver)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    assert _result(tmp_path)["result"] == "rolled_back"
    assert settings.read_text() == "original"
    assert fake.ids["kiboto"] == "id-kiboto" and "id-kiboto" in fake.running


@pytest.mark.parametrize("content", ["null", "{}", "[", "link", "unreadable"])
def test_uncertain_vm_registry_still_requires_a_receipt(tmp_path, docker, monkeypatch, content):
    from backend import fsutil

    registry = tmp_path / "vms.json"
    if content == "link":
        (tmp_path / "empty").write_text("[]")
        registry.symlink_to("empty")
    else:
        registry.write_text(content)
    if content == "unreadable":
        read = fsutil.read_data_file

        def unreadable(folder, name, limit):
            if name == "vms.json":
                raise PermissionError("registry unavailable")
            return read(folder, name, limit)

        monkeypatch.setattr(fsutil, "read_data_file", unreadable)
    fake = docker()
    fake.client_ping = "failed"
    with pytest.raises(SystemExit):
        _update(tmp_path)
    assert ("POST", "/containers/new-kiboto/stop?t=-1&signal=SIGTERM") in fake.paths()
    assert _result(tmp_path)["rollback_failed"]
    assert fake.ids["kiboto"] == "new-kiboto" and "id-kiboto" not in fake.running


def test_update_without_a_data_mount_cannot_launch_the_helper(docker):
    fake = docker()
    assert not self_updater.spawn_self_updater(NEW)
    assert not any(path.startswith("/containers/create") for _, path in fake.paths())


@pytest.mark.parametrize("missing", [None, "absent"])
def test_helper_without_the_data_folder_leaves_the_original_running(tmp_path, docker, missing):
    fake = docker()
    folder = str(tmp_path / missing) if missing else None
    with pytest.raises(SystemExit):
        self_updater.apply_update_from_helper("kiboto", NEW, delay=0, data_dir=folder)
    assert not any(method != "GET" for method, _ in fake.paths())
    assert fake.ids["kiboto"] == "id-kiboto" and "id-kiboto" in fake.running


def test_existing_unmounted_helper_directory_is_not_an_empty_registry(tmp_path, docker, monkeypatch):
    fake = docker()
    monkeypatch.setattr(self_updater, "HELPER_DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit):
        _update(tmp_path)
    assert not any(method != "GET" for method, _ in fake.paths())
    assert "id-kiboto" in fake.running
    with pytest.raises(self_updater._UpdateFailed):
        self_updater._vm_registry_empty(str(tmp_path))


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "source",
        "nested",
        "delay",
        "before_stop",
        "during_stop",
        "rollback",
        "replaced",
        "read",
        "tenant",
        "trial_tenant",
        "explicit_root",
    ],
)
def test_real_helper_requires_the_same_data_mount_through_rollback(tmp_path, docker, monkeypatch, fault):
    from backend import fsutil, runtime
    from backend.hardware import blockdev

    folder = tmp_path / "helper"
    folder.mkdir()
    monkeypatch.setattr(self_updater, "HELPER_DATA_DIR", str(folder))
    if fault in ("tenant", "trial_tenant"):
        (folder / "tenant").mkdir()
        (folder / "tenant/vms.json").write_text('[{"id": "late", "autostart": true}]')
        assert not (folder / "vms.json").exists()
    helper_id = "a" * 64
    monkeypatch.setattr(runtime, "own_container_hostname", lambda: helper_id[:12])
    fake = docker()
    fake.client_ping = "failed"
    apply = fake.apply
    # A bind mount can have the same device as its parent. Only the exact
    # mountpoint, not a parent or similarly named mount, identifies this bind.
    mountinfo = tmp_path / "mountinfo"
    parent = f"20 1 8:1 / / rw - ext4 /dev/test rw\n21 20 8:1 /other {folder}-old rw - ext4 /dev/test rw\n"
    mountinfo.write_text(parent + f"22 20 8:1 /data {folder} rw - ext4 /dev/test rw\n")
    read_mounts = blockdev.read_mounts
    monkeypatch.setattr(blockdev, "read_mounts", lambda: read_mounts(str(mountinfo)))

    if fault == "read":
        read = fsutil.read_data_file

        def missing_registry(data, name, limit):
            if name == "vms.json":
                mountinfo.write_text(parent)
                raise FileNotFoundError(name)
            return read(data, name, limit)

        monkeypatch.setattr(fsutil, "read_data_file", missing_registry)

    def respond(method, path, body):
        mount = {"Type": "bind", "Source": "/host/data", "RW": True, "Destination": "/app/data"}
        if path == f"/containers/{helper_id[:12]}/json":
            mount["Destination"] = str(folder)
            if fault == "source":
                mount["Source"] = "/wrong/data"
            return 200, {"Id": helper_id, "Mounts": [mount]}
        status, info = apply(method, path, body)
        if path in ("/containers/kiboto/json", "/containers/new-kiboto/json"):
            info["Mounts"] = [mount]
            if fault == "explicit_root":
                info["Config"]["Env"].append("DATA_DIR=/app/data/")
            if (fault == "tenant" and path == "/containers/kiboto/json") or (
                fault == "trial_tenant" and path == "/containers/new-kiboto/json"
            ):
                info["Config"]["Env"].append("DATA_DIR=/app/data/tenant")
            if fault == "nested":
                info["Mounts"].append({"Destination": "/app/data/vms.json", "Source": "/elsewhere"})
        if fault == "before_stop" and path == "/containers/kiboto/json":
            mountinfo.write_text(parent)
        if fault == "during_stop" and path.startswith("/containers/id-kiboto/stop"):
            mountinfo.write_text(parent)
        if path == "/containers/new-kiboto/start" and fault == "rollback":
            mountinfo.write_text(parent)
        if (fault == "delay" and path == "/containers/kiboto/json") or (
            fault == "replaced" and path == "/containers/new-kiboto/start"
        ):
            folder.rename(tmp_path / "previous")
            folder.mkdir()
        return status, info

    monkeypatch.setattr(fake, "apply", respond)
    with pytest.raises(SystemExit):
        _update(folder)
    if fault == "trial_tenant":
        assert ("POST", "/containers/new-kiboto/start") not in fake.paths()
        assert "id-kiboto" in fake.running
    elif fault in ("none", "explicit_root"):
        assert ("POST", "/containers/new-kiboto/start") in fake.paths()
        assert _result(folder)["result"] == "rolled_back" and "id-kiboto" in fake.running
    elif fault in ("rollback", "replaced", "read"):
        assert not (folder / self_updater.RESULT_FILE).exists()
        assert fake.ids["kiboto"] == "new-kiboto" and "id-kiboto" not in fake.running
        assert not any(path.startswith("/containers/new-kiboto/stop") for _, path in fake.paths())
    else:
        assert "id-kiboto" in fake.running
        assert not any(path.startswith("/containers/create") for _, path in fake.paths())
        if fault != "during_stop":
            assert not any(method != "GET" for method, _ in fake.paths())


def test_data_folder_lost_during_stop_restarts_the_original_without_a_trial(tmp_path, docker, monkeypatch):
    fake = docker()
    folder = tmp_path / "mounted"
    folder.mkdir()
    apply = fake.apply

    def stop(method, path, body):
        if path.startswith("/containers/id-kiboto/stop?"):
            folder.rmdir()
        return apply(method, path, body)

    monkeypatch.setattr(fake, "apply", stop)
    with pytest.raises(SystemExit):
        _update(folder)
    assert not folder.exists()
    assert fake.ids["kiboto"] == "id-kiboto" and "id-kiboto" in fake.running
    assert not any(path.startswith("/containers/create") for _, path in fake.paths())


def test_lost_helper_mount_blocks_cleanup_even_with_zero_qemu_processes(docker):
    fake = docker()
    fake.ids["kiboto"] = "new-kiboto"
    fake.running = {"new-kiboto"}
    app = self_updater._Swap("kiboto", replacement="new-kiboto", attempted_start=True)
    with pytest.raises(self_updater._UpdateFailed):
        app.remove_trial(companion=True, data_dir=None)
    assert not any(method != "GET" for method, _ in fake.paths())
    assert "new-kiboto" in fake.running


@pytest.mark.parametrize("initial_guests", [0, 1])
def test_delayed_autostart_cannot_race_the_trial_receipt(tmp_path, docker, monkeypatch, initial_guests):
    from unittest.mock import Mock

    from backend.api import vms
    from backend.services import vm_qemu, vm_store

    fake = docker()
    fake.guest = bool(initial_guests)
    fake.client_ping = "failed"
    delayed = {"id": "late", "start_again": True, "autostart_delay_s": 123}
    (tmp_path / "vms.json").write_text(json.dumps([delayed]))
    processes = {"router": {"proc": Mock(poll=Mock(side_effect=[None, 0]))}} if initial_guests else {}
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", processes)
    monkeypatch.setattr(main, "_MACHINES_ON_EXIT", None)
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(vms, "_is_qemu_process_alive", lambda vm_id: False)
    started, saved = [], []
    monkeypatch.setattr(main, "start_vm_now", lambda vm, vms: started.append(vm["id"]) or "")
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: saved.append(a))
    sleeping, wake = threading.Event(), threading.Event()
    sleep = self_updater.time.sleep

    def delay(seconds):
        if seconds == 123:
            sleeping.set()
            wake.wait(5)
        else:
            sleep(seconds)

    monkeypatch.setattr(self_updater.time, "sleep", delay)
    sleeper = threading.Thread(target=main._autostart_one, args=(delayed, [delayed]))
    apply = fake.apply

    def shutdown(**kwargs):
        wake.set()
        sleeper.join(5)
        fake.guest = False
        return {"shut_down": ["router"] if initial_guests else [], "turned_off": []}

    def deliver(method, path, body):
        if path.startswith("/containers/new-kiboto/stop?"):
            main.Z_STATE.shutting_down = True
            main.machines_on_exit()
            main._MACHINES_ON_EXIT.join(5)
        return apply(method, path, body)

    monkeypatch.setattr(vm_qemu, "shut_down_all", shutdown)
    monkeypatch.setattr(fake, "apply", deliver)
    sleeper.start()
    try:
        assert sleeping.wait(5)
        with pytest.raises(SystemExit):
            _update(tmp_path)
        assert wake.is_set() and not sleeper.is_alive()
        assert not started and not saved  # retain the start_again request
        assert ("POST", "/containers/new-kiboto/stop?t=-1&signal=SIGTERM") in fake.paths()
        assert _result(tmp_path)["result"] == "rolled_back"
    finally:
        wake.set()
        sleeper.join(5)


@pytest.mark.parametrize("registry_at_stop", [False, True])
def test_older_trial_with_delayed_guests_needs_confirmation_even_when_top_is_empty(
    tmp_path, docker, monkeypatch, registry_at_stop
):
    fake = docker()
    fake.client_ping = "failed"
    registry = tmp_path / "vms.json"
    apply = fake.apply

    def deliver(method, path, body):
        if path.startswith("/containers/new-kiboto/stop?"):
            registry.write_text('[{"id": "late", "autostart": true}]')
        return apply(method, path, body)

    if not registry_at_stop:
        registry.write_text('[{"id": "late", "autostart": true}]')
    monkeypatch.setattr(fake, "apply", deliver)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    assert _result(tmp_path)["rollback_failed"]
    assert fake.ids["kiboto"] == "new-kiboto" and "id-kiboto" not in fake.running
    assert ("DELETE", "/containers/new-kiboto?v=false") not in fake.paths()


@pytest.mark.parametrize("source", ["autostart", "api"])
def test_trial_shutdown_waits_for_a_launch_in_progress(tmp_path, monkeypatch, source):
    from unittest.mock import Mock

    from backend.api import vms
    from backend.errors import ShownServerError
    from backend.services import vm_qemu, vm_start_checks, vm_store

    vm = {"id": "late", "name": "Late"}
    launching, finish, inspected = threading.Event(), threading.Event(), threading.Event()
    processes = {}
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", processes)
    monkeypatch.setattr(main.Z_STATE, "shutting_down", False)
    monkeypatch.setattr(main, "_MACHINES_ON_EXIT", None)
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(vms, "_start_checks", lambda *a: None)
    monkeypatch.setattr(vms, "_load_vms", lambda: [vm])
    monkeypatch.setattr(vms, "_get_qemu_vnc_port", lambda *a: 5901)
    monkeypatch.setattr(vm_start_checks, "start_problem", lambda *a: None)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a: None)
    calls = []

    def launch(*args):
        calls.append("start")
        launching.set()
        finish.wait(5)
        processes["late"] = {"proc": Mock(poll=Mock(side_effect=[None, 0]))}
        return True, None

    def shutdown(**kwargs):
        calls.extend(processes)
        inspected.set()
        return {"shut_down": list(processes), "turned_off": []}

    monkeypatch.setattr(vm_qemu, "_start_qemu", launch)
    monkeypatch.setattr(vms, "_start_qemu", launch)
    monkeypatch.setattr(vm_qemu, "shut_down_all", shutdown)
    message = tmp_path / self_updater._TRIAL_SHUTDOWN
    message.write_text(json.dumps({"request": "b" * 32, "guests": 0}))

    def start():
        if source == "api":
            asyncio.run(vms._start("late", vm, 5901))
        else:
            main.start_vm_now(vm, [vm])

    worker = threading.Thread(target=start)
    worker.start()
    try:
        assert launching.wait(5)
        main.Z_STATE.shutting_down = True
        main.machines_on_exit()
        assert not inspected.wait(0.1)
    finally:
        finish.set()
        worker.join(5)
        main._MACHINES_ON_EXIT.join(5)
    assert inspected.is_set() and calls == ["start", "late"]
    assert "confirmed" not in json.loads(message.read_text())  # the count changed, leave recovery to the user
    assert main.start_vm_now(vm, [vm])
    with pytest.raises(ShownServerError) as refused:
        asyncio.run(vms._start("late", vm, 5901))
    assert refused.value.status_code == 409 and calls == ["start", "late"]


@pytest.mark.parametrize(
    ("lost_response", "exit_code"),
    [(False, 0), (True, 0), (False, -9), (False, 1), (False, None), (False, "missing")],
    ids=["clean", "lost-reply", "killed", "crashed", "unknown-code", "missing-handle"],
)
def test_trial_shutdown_reuses_the_monitor_owner_before_restore(
    tmp_path, short_dir, docker, monkeypatch, lost_response, exit_code
):
    """A powerdown acknowledgement can be followed by a crash. Only a clean exit permits restore."""
    from backend.services import data_snapshot, vm_household, vm_qemu, vm_store
    from tests.test_vm_engine import FakeQemu

    fake = docker()
    fake.guest = True
    fake.client_ping = "failed"
    settings = tmp_path / "settings.json"
    settings.write_text("before")
    path = os.path.join(short_dir, "router.sock")
    monitor = FakeQemu(path)
    owner = vm_qemu._QMP_ENGINE
    monkeypatch.setattr(owner, "_sock_path_fn", lambda vm_id: path)
    monkeypatch.setattr(main, "_MACHINES_ON_EXIT", None)
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(vm_household, "saves_at_shutdown", lambda: False)
    monkeypatch.setattr(vm_household, "shutdown_wait", lambda: 1)
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [{"id": "router", "state": "running"}])
    monkeypatch.setattr(vm_qemu, "_pid_file", lambda vm_id: None)

    class Process:
        def poll(self):
            return exit_code if ("system_powerdown", None) in monitor.commands else None

    def alive(vm_id):
        if ("system_powerdown", None) not in monitor.commands:
            return True
        vm_store._RUNNING_QEMU_PROCS.pop(vm_id, None)  # the normal liveness probe forgets an exited guest
        return False

    proc = None if exit_code == "missing" else Process()
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {"router": {"proc": proc, "pid": 4321}})
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", alive)
    monkeypatch.setattr(vm_qemu, "in_own_unit", lambda pid: False)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, *a, **kw: {"id": vm_id, **fields})
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda *a, **kw: None)
    apply = fake.apply
    restore = data_snapshot.restore_snapshot
    stop = "/containers/new-kiboto/stop?t=-1&signal=SIGTERM"
    if lost_response:
        fake.lost = stop
    restored = []

    def deliver(method, path, body):
        if path == stop:
            # Docker signals Companion, which runs this handler in the watcher's process.
            settings.write_text("trial")
            main.machines_on_exit()
            main._MACHINES_ON_EXIT.join(5)
            assert not main._MACHINES_ON_EXIT.is_alive()
            fake.guest = vm_qemu.is_machine_running("router")
        return apply(method, path, body)

    def put_back(source, folder):
        restored.append((fake.guest, "new-kiboto" in fake.running))
        return restore(source, folder)

    monkeypatch.setattr(fake, "apply", deliver)
    monkeypatch.setattr(data_snapshot, "restore_snapshot", put_back)
    try:
        owner.watch("router")
        assert "return" in owner.execute("router", "query-status")
        with pytest.raises(SystemExit):
            _update(tmp_path)
        assert not fake.lost and monitor.connections == 1
        assert [cmd for cmd, _ in monitor.commands] == ["qmp_capabilities", "query-status", "system_powerdown"]
        assert not (tmp_path / self_updater._TRIAL_SHUTDOWN).exists()
        assert fake.timeouts[stop] > 660
        paths = fake.paths()
        if exit_code != 0:
            assert not restored
            assert ("DELETE", "/containers/new-kiboto?v=false") not in paths
            assert fake.ids["kiboto"] == "new-kiboto" and "id-kiboto" not in fake.running
            assert _result(tmp_path)["rollback_failed"]
            assert settings.read_text() == "trial"
            (snapshot,) = (tmp_path / "backups" / "pre-update").glob("*/settings.json")
            assert snapshot.read_text() == "before"
            return
        assert settings.read_text() == "before"
        assert restored == [(False, False)]
        assert _result(tmp_path)["result"] == "rolled_back"
        after = paths[paths.index(("POST", stop)) + 1 : paths.index(("DELETE", "/containers/new-kiboto?v=false"))]
        assert ("GET", "/containers/new-kiboto/json") in after
        assert any(path.startswith("/containers/new-kiboto/top") for _, path in after)
    finally:
        owner.close("router")
        monitor.close()


@pytest.mark.parametrize(
    ("outcome", "second_guest"),
    [
        ({"shut_down": [], "turned_off": [], "still_running": ["router"]}, False),
        ({"shut_down": [], "turned_off": []}, False),  # an older owner silently skipped the guest
        ({"shut_down": ["other"], "turned_off": [], "still_running": ["router"]}, False),
        ({"shut_down": ["other"], "turned_off": []}, True),  # only one of two guests acknowledged
        (None, False),  # a trial without the acknowledgement protocol
    ],
)
def test_normal_trial_exit_cannot_confirm_an_ignored_guest_shutdown(
    tmp_path, docker, monkeypatch, outcome, second_guest
):
    from unittest.mock import Mock

    from backend.services import data_snapshot, vm_qemu, vm_store

    # Even if every process exits with zero, the monitor owner must also confirm every guest.
    guests = ["router", "other"] if second_guest else ["router"]
    processes = {name: {"proc": Mock(poll=Mock(side_effect=[None, 0]))} for name in guests}
    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", processes)
    fake = docker()
    fake.guest = True
    fake.client_ping = "failed"
    monkeypatch.setattr(main, "_MACHINES_ON_EXIT", None)
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(vm_qemu, "shut_down_all", lambda **kw: outcome)
    monkeypatch.setattr(data_snapshot, "restore_snapshot", lambda *a: pytest.fail("restored without confirmation"))
    apply = fake.apply
    stop = "/containers/new-kiboto/stop?t=-1&signal=SIGTERM"

    message = tmp_path / self_updater._TRIAL_SHUTDOWN
    message.write_text(json.dumps({"confirmed": "a" * 32}))  # leftover from a previous update

    def deliver(method, path, body):
        if second_guest and path.startswith("/containers/new-kiboto/top") and "new-kiboto" in fake.running:
            status, top = apply(method, path, body)
            top["Processes"].append(["24", "qemu-kvm"])
            return status, top
        if path == stop and outcome is not None:
            main.machines_on_exit()
            main._MACHINES_ON_EXIT.join(5)
            assert not main._MACHINES_ON_EXIT.is_alive()
        return apply(method, path, body)  # Docker returns 204, and top no longer has process information

    monkeypatch.setattr(fake, "apply", deliver)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    assert ("POST", stop) in fake.paths()
    assert not message.exists()
    assert "new-kiboto" not in fake.running
    assert ("DELETE", "/containers/new-kiboto?v=false") not in fake.paths()
    assert fake.ids["kiboto"] == "new-kiboto" and "id-kiboto" not in fake.running
    assert _result(tmp_path)["rollback_failed"]
    assert (tmp_path / "backups" / "pre-update").is_dir()


@pytest.mark.parametrize("shutdown", ["busy", "unsupported", "still_running", "lingering", "unknown", "already_exited"])
def test_unconfirmed_guest_shutdown_preserves_the_trial_and_snapshot(tmp_path, docker, shutdown, monkeypatch):
    from backend.services import data_snapshot

    fake = docker(kiboto_runs=shutdown != "already_exited")
    fake.guest = True
    fake.shutdown = shutdown
    fake.client_ping = "failed"
    if shutdown in ("lingering", "still_running"):
        # Even a valid receipt cannot override evidence Docker still sees live processes.
        apply = fake.apply

        def acknowledged(method, path, body):
            if path == "/containers/new-kiboto/stop?t=-1&signal=SIGTERM":
                message = tmp_path / self_updater._TRIAL_SHUTDOWN
                token = json.loads(message.read_text())["request"]
                message.write_text(json.dumps({"confirmed": token, "starts_blocked": True}))
            return apply(method, path, body)

        monkeypatch.setattr(fake, "apply", acknowledged)
    if shutdown != "still_running":
        (tmp_path / "vms.json").write_text('[{"id": "router", "start_again": true}]')
    monkeypatch.setattr(data_snapshot, "restore_snapshot", lambda *a: pytest.fail("restore before confirmed shutdown"))
    with pytest.raises(SystemExit):
        _update(tmp_path)
    paths = fake.paths()
    assert not any("force=true" in p for _, p in paths)
    assert not any(m == "DELETE" and p.startswith("/containers/new-kiboto?") for m, p in paths)
    assert "id-kiboto" not in fake.running and fake.ids["kiboto"] == "new-kiboto"
    assert _result(tmp_path)["rollback_failed"]
    assert (tmp_path / "backups" / "pre-update").is_dir()
    if shutdown in ("unknown", "already_exited"):
        assert not any(p.startswith("/containers/new-kiboto/stop") for _, p in paths)
    else:
        assert ("POST", "/containers/new-kiboto/stop?t=-1&signal=SIGTERM") in paths


def test_ambiguous_create_never_removes_an_unrelated_container(tmp_path, docker, monkeypatch):
    fake = docker()
    apply = fake.apply

    def taken(method, path, body):
        if path == "/containers/create?name=kiboto":
            fake.names["kiboto"] = "sha256:unrelated"
            fake.ids["kiboto"] = "bystander"
            fake.running.add("bystander")
            raise RuntimeError("Docker connection closed")
        return apply(method, path, body)

    monkeypatch.setattr(fake, "apply", taken)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    assert fake.ids == {"kiboto": "bystander", "kiboto-rollback": "id-kiboto", "kiboto-docker": "id-kiboto-docker"}
    assert fake.running == {"bystander", "id-kiboto-docker"}
    assert _result(tmp_path)["rollback_failed"]
    assert not any("/containers/bystander" in p and m != "GET" for m, p in fake.paths())
