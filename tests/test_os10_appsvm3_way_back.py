"""OS10-APPSVM-3: Docker cleanup keeps the old containers an app's "Go back" needs and the
kiboto-rollback images; put_back keeps the new container when the old one is gone; the way back
forgets an app whose old containers are gone."""

import json
import urllib.parse

import pytest

from backend import legacy_names
from backend.services import app_way_back
from backend.services import docker_cleanup as dc

OLD = "0" * 64
NEW = "1" * 64
STRAY = "2" * 64
OWN = "3" * 64
PROXY = "4" * 64


@pytest.fixture
def way_back_file(tmp_path, monkeypatch):
    path = tmp_path / "way_back.json"
    monkeypatch.setattr(app_way_back, "WAY_BACK_FILE", str(path))
    record = {
        "jellyfin": {"at": 1, "until": 9e12, "parts": [{"target_name": "jellyfin", "old_id": OLD, "new_id": NEW}]}
    }
    path.write_text(json.dumps(record))
    return path


def test_stopped_containers_go_one_by_one_but_not_the_ones_kept_for_going_back(way_back_file, monkeypatch):
    listed = [
        {"Id": OLD, "Names": ["/jellyfin.backup.1"], "State": "exited", "SizeRw": 5},
        {"Id": STRAY, "Names": ["/stray"], "State": "exited", "SizeRw": 7},
        {"Id": OWN, "Names": ["/kiboto"], "State": "exited"},
        {"Id": PROXY, "Names": ["/kiboto-fan-watchdog"], "State": "exited"},
        {"Id": NEW, "Names": ["/jellyfin"], "State": "running"},
    ]
    asked = []

    def fake(method, path, **_kw):
        asked.append((method, path))
        return (200, listed) if method == "GET" else (204, None)

    monkeypatch.setattr(dc, "_docker_request", fake)
    monkeypatch.setattr("backend.runtime.own_container_hostname", lambda: "")
    deleted, freed = dc.prune_stopped_containers()
    assert deleted == [STRAY] and freed == 7
    assert [p for m, p in asked if m == "DELETE"] == [f"/containers/{STRAY}?v=false"]
    filters = json.loads(urllib.parse.unquote(asked[0][1].split("filters=")[1]))
    assert filters == {"status": ["exited", "created", "dead"]}


def test_a_failed_listing_is_said(monkeypatch):
    monkeypatch.setattr(dc, "_docker_request", lambda *_a, **_kw: (500, {}))
    with pytest.raises(RuntimeError, match="stopped containers"):
        dc.prune_stopped_containers()


def test_rollback_images_are_never_unused(monkeypatch):
    images = [
        {"Id": "sha256:rb", "RepoTags": ["kiboto-rollback:2.1.3_abc"], "Created": 3},
        {"Id": "sha256:rbold", "RepoTags": [legacy_names.OLD_ROLLBACK_REPO + ":2.0.1"], "Created": 2},
        {"Id": "sha256:gone", "RepoTags": ["jellyfin:10.8"], "Created": 1},
    ]
    monkeypatch.setattr(dc, "_docker_request", lambda m, p, **_kw: (200, images if p.startswith("/images") else []))
    assert [i["Id"] for i in dc.unused_images(True)] == ["sha256:gone"]


def test_the_sweep_after_all_unused_images_takes_only_untagged_ones(monkeypatch):
    asked = []

    def fake(method, path, **_kw):
        asked.append((method, path))
        if path.startswith("/images/json"):
            return 200, [{"Id": "sha256:rb", "RepoTags": ["kiboto-rollback:x"]}]
        if path.startswith("/containers/json"):
            return 200, []
        return 200, {"ImagesDeleted": [], "SpaceReclaimed": 0}

    monkeypatch.setattr(dc, "_docker_request", fake)
    monkeypatch.setattr(dc, "add_event", lambda *_a, **_kw: None)
    dc.prune_docker_system(prune_containers=False, all_images=True, prune_networks=False, prune_build_cache=False)
    sweeps = [p for m, p in asked if p.startswith("/images/prune")]
    assert sweeps and all(
        json.loads(urllib.parse.unquote(p.split("filters=")[1])) == {"dangling": ["true"]} for p in sweeps
    )
    assert not [p for m, p in asked if m == "DELETE"]


def test_put_back_keeps_the_new_container_when_the_old_one_is_gone(monkeypatch):
    asked = []

    def fake(method, path, **_kw):
        asked.append((method, path))
        return (404, {}) if method == "GET" else (204, {})

    monkeypatch.setattr("backend.services.container_mutator.docker_request", fake)
    stuck = app_way_back.put_back([{"target_name": "jellyfin", "old_id": OLD, "new_id": NEW}])
    assert stuck == ["jellyfin"]
    assert asked == [("GET", f"/containers/{OLD}/json")]


def test_the_way_back_forgets_an_app_whose_old_container_is_gone(way_back_file, monkeypatch):
    asked = []

    def fake(method, path, **_kw):
        asked.append((method, path))
        return (200, [{"Id": NEW}]) if path.startswith("/containers/json") else (204, {})

    monkeypatch.setattr("backend.services.container_mutator.docker_request", fake)
    assert app_way_back.way_back() == {}
    assert json.loads(way_back_file.read_text()) == {}
    assert app_way_back.kept_old_ids() == set()


def test_the_way_back_stays_while_the_old_container_is_there(way_back_file, monkeypatch):
    monkeypatch.setattr(
        "backend.services.container_mutator.docker_request", lambda *_a, **_kw: (200, [{"Id": OLD}, {"Id": NEW}])
    )
    assert list(app_way_back.way_back()) == ["jellyfin"]
    assert app_way_back.kept_old_ids() == {OLD}


def test_the_way_back_stays_when_docker_does_not_answer(way_back_file, monkeypatch):
    def down(*_a, **_kw):
        raise RuntimeError("Docker socket not reachable")

    monkeypatch.setattr("backend.services.container_mutator.docker_request", down)
    assert list(app_way_back.way_back()) == ["jellyfin"]
    monkeypatch.setattr("backend.services.container_mutator.docker_request", lambda *_a, **_kw: (500, {}))
    assert list(app_way_back.way_back()) == ["jellyfin"]
