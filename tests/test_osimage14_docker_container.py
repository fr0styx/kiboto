"""OSIMAGE-14: in the Companion's install files only the kiboto-docker container has the Docker socket.

It runs Kiboto's allow-list proxy (backend/docker_proxy.py) on a socket in a folder both containers
share; Kiboto's own container gets that folder and KIBOTO_DOCKER_SOCK, never /var/run/docker.sock."""

import asyncio
import json
import os
import pathlib
import re
import tempfile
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
    assert docker_box.check(os.path.join(short_dir, "nobody.sock"), short_dir) == ""
    assert len(slept) == docker_box.ASK_TRIES - 1  # a just recreated container gets a moment
    assert docker_box.health_check() == ""


@pytest.fixture
def said(monkeypatch):
    events, alerts = [], []
    import backend.services.notifications as notifications
    import backend.state as state

    monkeypatch.setattr(state, "add_event", lambda *a, **_kw: events.append(a))
    monkeypatch.setattr(notifications, "send_notification", lambda *a, **_kw: alerts.append((a, _kw)))
    monkeypatch.setattr(docker_box.time, "sleep", lambda s: None)
    monkeypatch.setattr(docker_box, "STATE", {"check": "", "theirs": "", "ours": ""})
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
        self.names = {"kiboto": "sha256:old"}
        if box_image:
            self.names["kiboto-docker"] = box_image
        self.box_start, self.box_runs, self.kiboto_runs = box_start, box_runs, kiboto_runs

    def _inspect(self, name):
        cfg = {"Image": "ghcr.io/fr0styx/kiboto:latest", "Env": ["BUILD_COMMIT=old", "POOL_PATH=/mnt/user"]}
        host = {"NetworkMode": "none"} if name.startswith("kiboto-docker") else {"NetworkMode": "bridge"}
        return {"Id": f"id-{name}", "Image": self.names[name], "Config": cfg, "HostConfig": host}

    def __call__(self, method, path, body=None, timeout=30.0, **_kw):
        self.calls.append((method, path, body))
        m = re.fullmatch(r"/containers/([^/?]+)/json", path)
        if method == "GET" and m:
            name = m.group(1)
            if name in self.names:
                return 200, self._inspect(name)
            if name.startswith("new-"):
                runs = self.box_runs if name == "new-kiboto-docker" else self.kiboto_runs
                state = {"Running": True, "Health": {"Status": "healthy"}} if runs else {"Status": "exited"}
                return 200, {"State": state}
            return 404, {}
        if method == "GET" and path.startswith("/images/"):
            ref = path[len("/images/") : -len("/json")]
            return 200, {"Id": "sha256:new" if ref == NEW else ref, "Config": {"Env": ["BUILD_COMMIT=old"]}}
        m = re.fullmatch(r"/containers/([^/?]+)/rename\?name=(.+)", path)
        if method == "POST" and m:
            self.names[m.group(2)] = self.names.pop(m.group(1))
            return 204, {}
        m = re.fullmatch(r"/containers/create\?name=(.+)", path)
        if method == "POST" and m:
            self.names[m.group(1)] = "sha256:new"
            return 201, {"Id": f"new-{m.group(1)}"}
        if method == "POST" and path == "/containers/new-kiboto-docker/start":
            return self.box_start, {}
        m = re.fullmatch(r"/containers/([^/?]+)\?.*", path)
        if method == "DELETE" and m:
            self.names.pop(m.group(1), None)
            return 204, {}
        if method == "POST" and path.endswith("/exec"):
            return 404, {}  # the app can't be asked: its steady run decides
        return 204, {}

    def paths(self):
        return [(m, p) for m, p, _ in self.calls]

    def created(self, name):
        return next(b for m, p, b in self.calls if p == f"/containers/create?name={name}")


@pytest.fixture
def docker(monkeypatch):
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
    assert ("DELETE", "/containers/kiboto-docker-rollback?v=false") in paths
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
    assert ("POST", "/containers/kiboto-docker-rollback/rename?name=kiboto-docker") in paths
    assert fake.names["kiboto-docker"] == "sha256:old" and paths[-1] == ("POST", "/containers/kiboto/start")
    said = _result(tmp_path)
    assert said["result"] == "not_applied" and "kiboto-docker" in said["reason"]
    assert self_updater.reason_words(said["reason"])["key"].startswith("ev.update_reason.box_")


def test_an_update_that_does_not_hold_takes_kiboto_docker_back_too(tmp_path, docker, monkeypatch):
    monkeypatch.setattr("backend.services.data_snapshot.take_snapshot", lambda *a, **_kw: None)
    fake = docker(kiboto_runs=False)
    with pytest.raises(SystemExit):
        _update(tmp_path)
    paths = fake.paths()
    assert ("POST", "/containers/kiboto-docker-rollback/rename?name=kiboto-docker") in paths
    assert ("POST", "/containers/kiboto-rollback/rename?name=kiboto") in paths
    assert fake.names["kiboto-docker"] == "sha256:old" and fake.names["kiboto"] == "sha256:old"
    assert _result(tmp_path)["result"] == "rolled_back"
