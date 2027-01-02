"""An app whose folder on the storage is gone is not started on an empty one.

Docker makes a missing -v bind source itself, empty and as root:root 755, and the start "works":
the app ran without its data. Docker refuses a bind mount whose source is missing, but keeps no
State.Error for it, so the details said "It did its job and ended". Kiboto now checks the app's bind
folders under the storage root before a start (one app, and each part of a whole app), refuses with
the same folder_missing cause as Docker's refusal, and remembers why for the details window."""

import json
import os
from unittest.mock import MagicMock

import pytest

from backend import config, runtime
from backend.hardware import docker_condition as dc
from backend.hardware import docker_stats as ds

CID = "c73e8561f1fe"


@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path / "storage"
    (root / "pool" / "appdata" / "web" / "etc").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(dc, "_stopped", set())
    monkeypatch.setattr(runtime, "native", lambda: True)
    monkeypatch.setattr(ds, "docker_sock", lambda: str(tmp_path / "docker.sock"))
    (tmp_path / "docker.sock").write_text("")
    monkeypatch.setattr(ds, "_CACHED_CONTAINERS", [])
    monkeypatch.setattr(ds, "read_docker_containers", lambda **_kw: [])
    return root


def _inspect(store, binds=(), mounts=(), started="2026-12-08T14:08:45.6Z"):
    return {
        "Id": CID + "a" * 52,
        "Name": "/web",
        "Config": {"Image": "ntfy:1", "Labels": {}},
        "HostConfig": {"Binds": list(binds), "Mounts": list(mounts), "RestartPolicy": {"Name": "no"}},
        "State": {
            "Status": "exited",
            "ExitCode": 0,
            "Error": "",
            "StartedAt": started,
            "FinishedAt": "2026-12-08T14:08:48.6Z",
        },
    }


def _docker(monkeypatch, info, status=204):
    """Docker answering the inspect with `info` and every other request with `status`; the requests made."""
    asked = []

    def conn_factory(*_a, **_kw):
        conn = MagicMock()

        def request(method, path, *_a, **_kw):
            asked.append((method, path))
            res = MagicMock()
            res.status = 200 if method == "GET" else status
            res.read.return_value = json.dumps(info if method == "GET" else {}).encode()
            conn.getresponse.return_value = res

        conn.request.side_effect = request
        return conn

    monkeypatch.setattr(ds, "UnixHTTPConnection", conn_factory)
    return asked


def test_a_start_is_refused_while_a_bind_folder_on_the_storage_is_gone(store, monkeypatch):
    gone = str(store / "pool" / "appdata" / "web" / "cache")
    info = _inspect(store, binds=[f"{gone}:/var/cache/ntfy:rw", f"{store}/pool/appdata/web/etc:/etc/ntfy:rw"])
    asked = _docker(monkeypatch, info)
    res = ds.container_action(CID, "start")
    assert res["success"] is False
    assert res["why"] == {"kind": "folder_missing", "path": gone, "text": f"bind source path does not exist: {gone}"}
    assert res["error"] == f"The folder {gone} it uses is not there. Make the folder, or pick another one."
    assert ("POST", f"/containers/{CID}/start") not in asked and not os.path.exists(gone)
    assert ds.container_action(CID, "restart")["why"]["path"] == gone  # a restart would make it as well


def test_a_bind_mount_source_counts_too_and_every_folder_there_starts(store, monkeypatch):
    gone = str(store / "pool" / "appdata" / "web" / "data")
    mount = {"Type": "bind", "Source": gone, "Target": "/data"}
    _docker(monkeypatch, _inspect(store, mounts=[mount, {"Type": "volume", "Source": "named"}]))
    assert ds.container_action(CID, "start")["why"]["path"] == gone
    os.makedirs(gone)
    asked = _docker(monkeypatch, _inspect(store, mounts=[mount]))
    assert ds.container_action(CID, "start") == {"success": True, "action": "start", "id": CID}
    assert ("POST", f"/containers/{CID}/start") in asked


@pytest.mark.parametrize(
    "source",
    ["/var/lib/elsewhere/data", "named-volume", "/etc/localtime"],  # outside the storage, or not a folder path
)
def test_only_folders_under_the_storage_root_are_checked(store, monkeypatch, source):
    asked = _docker(monkeypatch, _inspect(store, binds=[f"{source}:/x"]))
    assert ds.container_action(CID, "start")["success"] is True
    assert ("POST", f"/containers/{CID}/start") in asked


def test_a_folder_kiboto_may_not_look_into_counts_as_there(store, monkeypatch):
    hidden = str(store / "pool" / "appdata" / "web" / "private" / "db")
    real_stat = os.stat

    def stat(path, *a, **kw):
        if str(path) == hidden:
            raise PermissionError(13, "Permission denied", path)
        return real_stat(path, *a, **kw)

    monkeypatch.setattr(ds.os, "stat", stat)
    assert ds.missing_bind_folder(_inspect(store, binds=[f"{hidden}:/db"])) == ""


def test_in_a_container_only_identity_is_checked(store, monkeypatch):
    """There Kiboto does not see the host's folders by their own names."""
    monkeypatch.setattr(runtime, "native", lambda: False)
    asked = _docker(monkeypatch, _inspect(store, binds=[f"{store}/pool/appdata/web/gone:/x"]))
    assert ds.container_action(CID, "start")["success"] is True
    assert asked == [("GET", f"/containers/{CID}/json"), ("POST", f"/containers/{CID}/start")]
    assert ds.missing_bind_folder(_inspect(store, binds=[f"{store}/pool/gone:/x"])) == ""


def test_a_whole_apps_start_refuses_the_part_whose_folder_is_gone(store, monkeypatch):
    from backend.services import docker_stacks

    gone = str(store / "pool" / "appdata" / "web" / "cache")
    _docker(monkeypatch, _inspect(store, binds=[f"{gone}:/var/cache/ntfy"]))
    monkeypatch.setattr(
        docker_stacks,
        "get_stack_details",
        lambda _name, **_kw: {"containers": [{"id": CID, "name": "web"}], "compose_yaml": ""},
    )
    posted = []
    monkeypatch.setattr(docker_stacks, "_docker_request", lambda *a, **_kw: posted.append(a) or (204, b""))
    res = docker_stacks.execute_stack_action("web", "start")
    assert res["success"] is False and res["why"]["kind"] == "folder_missing" and res["why"]["path"] == gone
    assert res["part"] == {"id": CID, "name": "web"} and posted == []


def test_the_details_say_why_the_last_start_was_refused(store, monkeypatch):
    gone = str(store / "pool" / "appdata" / "web" / "cache")
    info = _inspect(store, binds=[f"{gone}:/x"])
    _docker(monkeypatch, info)
    ds.container_action("web", "start")
    cond = dc.of_inspect(info)
    assert cond["start_error"] == {
        "kind": "folder_missing",
        "path": gone,
        "text": f"bind source path does not exist: {gone}",
    }
    later = _inspect(store, started="2999-01-01T00:00:00Z")  # started again since: no longer the reason
    assert dc.of_inspect(later)["start_error"] is None
    dc.note_started(CID, info["Id"], "web")  # Kiboto started it: forgotten
    assert dc.of_inspect(info)["start_error"] is None


def test_a_start_docker_refused_without_a_state_error_is_remembered_too(store, monkeypatch):
    """Docker answers a missing bind mount source with a 400 but leaves State.Error empty."""
    info = _inspect(store)
    text = f'invalid mount config for type "bind": bind source path does not exist: {store}/x'
    asked = _docker(monkeypatch, info, status=400)
    monkeypatch.setattr(ds, "_CACHED_CONTAINERS", [{"id": CID, "full_id": info["Id"], "name": "web"}])

    def refusing(*_a, **_kw):
        conn = MagicMock()
        res = MagicMock()
        res.status = 400
        res.read.return_value = json.dumps({"message": text}).encode()
        conn.getresponse.return_value = res
        return conn

    monkeypatch.setattr(runtime, "native", lambda: False)
    monkeypatch.setattr(ds, "_fetch_container_inspect", lambda cid: info)
    monkeypatch.setattr(ds, "UnixHTTPConnection", refusing)
    assert ds.container_action(CID, "start")["why"]["kind"] == "folder_missing"
    assert dc.of_inspect(info)["start_error"]["path"] == f"{store}/x"
    assert asked == []
    dc.forget_missing({"someone-else"})  # the app is gone: its refusal is not kept
    assert dc.of_inspect(info)["start_error"] is None
