"""P1-2: "Why it stopped" names a taken port (and the app that holds it) and a missing folder, read
from Docker's own start error (State.Error, and the answer to a refused start). The strings below
are Docker's, as Docker 20 to 28 and Docker Desktop word them."""

import json
from unittest.mock import MagicMock

import pytest

from backend import config
from backend.hardware import docker_condition as dc
from backend.hardware import docker_start_error as se
from backend.hardware import docker_stats as ds
from backend.services import compose_synthesizer as cs

# recorded Docker messages (endpoint ids shortened)
ALLOCATED = (
    "driver failed programming external connectivity on endpoint web (3f1a9c): "
    "Bind for 0.0.0.0:8080 failed: port is already allocated"
)
USERLAND = (
    "driver failed programming external connectivity on endpoint web (3f1a9c): "
    "Error starting userland proxy: listen tcp4 0.0.0.0:8080: bind: address already in use"
)
DOCKER28 = (
    "failed to set up container networking: driver failed programming external connectivity on endpoint "
    "web (3f1a9c): failed to bind host port for 0.0.0.0:1900:172.18.0.2:1900/udp: address already in use"
)
DESKTOP = (
    "Ports are not available: exposing port TCP 0.0.0.0:8443 -> 0.0.0.0:0: "
    "listen tcp 0.0.0.0:8443: bind: Only one usage of each socket address is normally permitted."
)
IPV6 = "Error starting userland proxy: listen tcp6 [::]:8096: bind: address already in use"
NO_SOURCE = 'invalid mount config for type "bind": bind source path does not exist: /mnt/disk3/media'
NOT_MADE = "error while creating mount source path '/mnt/disks/usb1/photos': mkdir /mnt/disks/usb1: permission denied"
OTHER = 'failed to create task for container: OCI runtime create failed: exec: "/init": permission denied'


@pytest.mark.parametrize(
    ("text", "port", "proto"),
    [
        (ALLOCATED, 8080, ""),
        (USERLAND, 8080, "tcp"),
        (DOCKER28, 1900, "udp"),
        (DESKTOP, 8443, "tcp"),
        (IPV6, 8096, "tcp"),
    ],
)
def test_every_wording_of_a_taken_port_is_read(text, port, proto):
    why = se.explain(text)
    assert why is not None
    assert (why["kind"], why["port"], why["proto"], why["holder"]) == ("port_in_use", port, proto, "")
    assert why["text"] == text[: se.MAX_TEXT]


@pytest.mark.parametrize(("text", "path"), [(NO_SOURCE, "/mnt/disk3/media"), (NOT_MADE, "/mnt/disks/usb1/photos")])
def test_a_missing_folder_is_read_with_its_path(text, path):
    assert se.explain(text) == {"kind": "folder_missing", "path": path, "text": text}


def test_other_errors_are_kept_as_docker_wrote_them_and_none_is_none():
    assert se.explain(OTHER) == {"kind": "other", "text": OTHER}
    assert se.explain("x" * 900)["text"] == "x" * se.MAX_TEXT
    assert se.explain("") is None and se.explain(None) is None and se.explain("   ") is None
    assert se.explain("Bind for 0.0.0.0:99999 failed: port is already allocated")["kind"] == "other"


ROWS = [
    {"id": "me", "name": "web", "state": "exited", "ports": [{"public_port": 8080, "type": "tcp"}]},
    {"id": "s1", "name": "old", "state": "exited", "ports": [{"public_port": 8080, "type": "tcp"}]},
    {"id": "d1", "name": "dlna", "state": "running", "stack": "", "ports": [{"public_port": 1900, "type": "udp"}]},
    {
        "id": "q1",
        "full_id": "q" * 64,
        "name": "qbittorrent-app-1",
        "stack": "media",
        "state": "running",
        "ports": [{"public_port": 8080, "type": "tcp"}],
    },
]


def test_the_holder_is_the_running_app_that_publishes_the_port():
    assert se.holder_of(8080, "tcp", ROWS, ("me", "web")) == "media"  # its stack's name
    assert se.holder_of(8080, "", ROWS) == "media"  # Docker did not say which protocol
    assert se.holder_of(1900, "udp", ROWS) == "dlna"
    assert se.holder_of(1900, "tcp", ROWS) == ""  # a tcp port of the same number is free
    assert se.holder_of(9000, "tcp", ROWS) == ""  # none of Kiboto's apps: another program
    assert se.holder_of(8080, "tcp", ROWS, ("q1",)) == ""  # never the app itself
    why = se.with_holder(se.explain(USERLAND), ROWS, ("me",))
    assert why is not None and why["holder"] == "media"
    folder = se.explain(NO_SOURCE)
    assert se.with_holder(folder, ROWS) is folder and se.with_holder(None, ROWS) is None


def test_the_sentence_names_the_holder_or_another_program():
    assert se.sentence({"kind": "port_in_use", "port": 8080, "holder": "media"}) == (
        "Port 8080 is already used by media. Change this app's port, or stop media first."
    )
    assert se.sentence({"kind": "port_in_use", "port": 81, "holder": ""}) == (
        "Port 81 is already used by another program on this machine. "
        "Change this app's port, or stop the program that uses it."
    )
    assert se.sentence(se.explain(NO_SOURCE)).startswith("The folder /mnt/disk3/media it uses is not there.")
    assert se.sentence(se.explain(OTHER)) == "" and se.sentence(None) == ""


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(dc, "_stopped", None)
    from backend import fsutil

    fsutil.clear_json_cache()
    yield tmp_path
    monkeypatch.setattr(dc, "_stopped", None)


def _inspect(status, error="", code=128):
    return {
        "Name": "/web",
        "Id": "e" * 64,
        "Config": {"Image": "nginx:1", "Labels": {}},
        "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
        "RestartCount": 0,
        "State": {"Status": status, "ExitCode": code, "Error": error, "FinishedAt": "0001-01-01T00:00:00Z"},
    }


def test_the_condition_carries_the_start_error_never_an_old_one_of_a_running_app(data):
    never = dc.of_inspect(_inspect("created", USERLAND))
    assert never["kind"] == "never_started" and never["start_error"]["port"] == 8080
    again = dc.of_inspect(_inspect("exited", NO_SOURCE))
    assert again["start_error"]["kind"] == "folder_missing"
    assert dc.of_inspect(_inspect("running", USERLAND, 0))["start_error"] is None
    assert dc.of_inspect(_inspect("exited", "", 1))["start_error"] is None


def test_the_details_window_names_the_app_that_holds_the_port(data, monkeypatch):
    asked = []

    def rows(**kw):
        asked.append(kw)
        return ROWS

    monkeypatch.setattr(ds, "read_docker_containers", rows)
    cond = cs._with_port_holder(dc.of_inspect(_inspect("created", USERLAND)), ("e" * 12, "web"))
    assert cond["start_error"]["holder"] == "media"
    folder = dc.of_inspect(_inspect("created", NO_SOURCE))
    assert cs._with_port_holder(folder, ("e" * 12, "web")) is folder
    assert asked == [{"force": True}]  # read fresh, and only for a taken port


def _refusing(message, status=500):
    def conn_factory(*_a, **_k):
        conn = MagicMock()
        res = MagicMock()
        res.status = status
        res.read.return_value = json.dumps({"message": message}).encode()

        def request(method, path):
            if method == "GET":
                res.status = 200
                res.read.return_value = json.dumps(_inspect("created")).encode()

        conn.request.side_effect = request
        conn.getresponse.return_value = res
        return conn

    return conn_factory


@pytest.fixture
def sock(data, monkeypatch):
    monkeypatch.setattr(ds, "docker_sock", lambda: "/var/run/docker.sock")
    monkeypatch.setattr(ds.os.path, "exists", lambda _p: True)
    monkeypatch.setattr(ds, "_CACHED_CONTAINERS", [])
    monkeypatch.setattr(ds, "read_docker_containers", lambda **_kw: ROWS)


def test_a_refused_start_says_the_port_and_its_holder(sock, monkeypatch):
    monkeypatch.setattr(ds, "UnixHTTPConnection", _refusing(USERLAND))
    res = ds.container_action("web", "start")
    assert res["success"] is False and res["why"]["holder"] == "media" and res["why"]["port"] == 8080
    assert res["error"] == "Port 8080 is already used by media. Change this app's port, or stop media first."


def test_a_refused_start_for_another_reason_keeps_dockers_words(sock, monkeypatch):
    monkeypatch.setattr(ds, "UnixHTTPConnection", _refusing(OTHER))
    assert ds.container_action("web", "start") == {"success": False, "error": OTHER}
    monkeypatch.setattr(ds, "UnixHTTPConnection", _refusing(USERLAND))
    assert ds.container_action("web", "pause") == {"success": False, "error": USERLAND}  # not a start


def test_the_route_sends_the_cause_beside_the_sentence(client, auth_headers, monkeypatch):
    why = {"kind": "folder_missing", "path": "/mnt/x", "text": NO_SOURCE}
    fake = lambda *_a, **_k: {"success": False, "error": "words", "why": why}  # noqa: E731
    monkeypatch.setattr("backend.api.system.container_action", fake, raising=False)
    r = client.post("/api/docker/containers/web/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 400
    assert r.json()["error"] == "start_failed" and r.json()["detail"] == "words" and r.json()["why"] == why
    plain = lambda *_a, **_k: {"success": False, "error": "nope"}  # noqa: E731
    monkeypatch.setattr("backend.api.system.container_action", plain, raising=False)
    r = client.post("/api/docker/containers/web/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 400 and "why" not in r.json()


@pytest.fixture
def stack(sock, monkeypatch):
    """A one-part catalog app whose Start goes through the stack action, as the Apps list does."""
    from backend.services import docker_stacks

    monkeypatch.setattr(
        docker_stacks,
        "get_stack_details",
        lambda _name, **_kw: {"containers": [{"id": "e" * 12, "name": "web"}], "compose_yaml": ""},
    )
    return docker_stacks


def test_a_stack_start_docker_refuses_says_the_port_its_holder_and_the_part(stack, monkeypatch):
    monkeypatch.setattr(stack, "_docker_request", lambda *_a, **_kw: (500, json.dumps({"message": USERLAND}).encode()))
    res = stack.execute_stack_action("web", "start")
    assert res["success"] is False and res["why"]["kind"] == "port_in_use" and res["why"]["holder"] == "media"
    assert res["error"] == "Port 8080 is already used by media. Change this app's port, or stop media first."
    assert res["part"] == {"id": "e" * 12, "name": "web"}
    assert res["details"][0]["why"] == res["why"] and "success" in res["details"][0]


def test_a_stack_start_refused_for_another_reason_keeps_dockers_words(stack, monkeypatch):
    monkeypatch.setattr(stack, "_docker_request", lambda *_a, **_kw: (500, json.dumps({"message": OTHER}).encode()))
    res = stack.execute_stack_action("web", "restart")
    assert res["success"] is False and res["error"] == OTHER and "why" not in res
    monkeypatch.setattr(stack, "_docker_request", lambda *_a, **_kw: (500, b"plain words"))
    assert stack.execute_stack_action("web", "start")["error"] == "plain words"
    monkeypatch.setattr(stack, "_docker_request", lambda *_a, **_kw: (500, b""))
    assert stack.execute_stack_action("web", "start")["error"] == "HTTP 500"
    monkeypatch.setattr(stack, "_docker_request", lambda *_a, **_kw: (500, "text, not bytes"))
    assert stack.execute_stack_action("web", "start")["error"] == "text, not bytes"
    monkeypatch.setattr(stack, "_docker_request", lambda *_a, **_kw: (500, b"[1]"))
    assert stack.execute_stack_action("web", "start")["error"] == "[1]"
    monkeypatch.setattr(stack, "_docker_request", lambda *_a, **_kw: (500, b'{"message": ""}'))
    assert stack.execute_stack_action("web", "stop") == {
        "success": False,
        "action": "stop",
        "details": [{"id": "e" * 12, "name": "web", "success": False}],
    }


def test_the_stack_route_sends_start_failed_with_the_why_and_the_part(client, auth_headers, monkeypatch):
    from backend.services import docker_stacks

    why = {"kind": "folder_missing", "path": "/mnt/x", "text": NO_SOURCE}
    part = {"id": "e" * 12, "name": "web"}
    monkeypatch.setattr(
        docker_stacks,
        "execute_stack_action",
        lambda *_a, **_kw: {"success": False, "error": "words", "why": why, "part": part},
    )
    r = client.post("/api/docker/stacks/web/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 400
    body = r.json()
    assert (body["error"], body["detail"], body["why"], body["part"]) == ("start_failed", "words", why, part)
    monkeypatch.setattr(docker_stacks, "execute_stack_action", lambda *_a, **_kw: {"success": False})
    r = client.post("/api/docker/stacks/web/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["detail"] == "Stack action 'start' failed" and "why" not in r.json()


def test_a_refused_start_reads_the_apps_fresh_so_a_holder_started_moments_ago_is_named(data, monkeypatch):
    """The kept list (up to 30 s old while nobody watches) did not have the app that had just taken
    the port, and the holder was called "another program on this machine"."""
    stale = [r for r in ROWS if r["name"] != "qbittorrent-app-1"]
    monkeypatch.setattr(ds, "docker_sock", lambda: "/var/run/docker.sock")
    monkeypatch.setattr(ds.os.path, "exists", lambda _p: True)
    monkeypatch.setattr(ds, "_CACHED_CONTAINERS", [])
    monkeypatch.setattr(ds, "read_docker_containers", lambda force=False, **_kw: ROWS if force else stale)
    monkeypatch.setattr(ds, "UnixHTTPConnection", _refusing(ALLOCATED))
    assert ds.container_action("web", "start")["why"]["holder"] == "media"
    cond = cs._with_port_holder(dc.of_inspect(_inspect("created", ALLOCATED)), ("e" * 12, "web"))
    assert cond["start_error"]["holder"] == "media"


def test_a_stack_start_leaves_an_update_s_kept_copy_stopped(sock, monkeypatch):
    # the old version an update kept keeps its Compose labels: started, it took its app's ports
    from backend.services import docker_stacks

    parts = [{"id": "e" * 12, "name": "web"}, {"id": "f" * 12, "name": "web.backup.1800000000"}]
    monkeypatch.setattr(docker_stacks, "get_stack_details", lambda _n, **_k: {"containers": parts, "compose_yaml": ""})
    monkeypatch.setattr(docker_stacks, "folder_refusal", lambda cid: None)
    calls = []
    monkeypatch.setattr(docker_stacks, "_docker_request", lambda m, p, *a, **k: calls.append(p) or (204, b""))
    for action in ("start", "restart", "redeploy"):
        calls.clear()
        assert docker_stacks.execute_stack_action("web", action)["success"] is True
        assert calls and all("/containers/" + "e" * 12 in p for p in calls), (action, calls)
    calls.clear()
    docker_stacks.execute_stack_action("web", "stop")  # stopping one is harmless: both are asked
    assert len(calls) == 2
