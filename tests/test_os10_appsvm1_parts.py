"""OS10-APPSVM-1: kiboto-docker (the Docker allow-list proxy Kiboto reaches Docker through) and
kiboto-fan-watchdog ship with Kiboto. The list of apps never stops, pauses, removes, recreates or
updates them, and "Update all" and scheduled update runs leave them out."""

from unittest.mock import patch

import pytest

from backend import product
from backend.hardware import docker_stats
from backend.services import container_mutator, docker_box, docker_cleanup, docker_updates, update_runs

PROXY_ID = "a" * 64


def test_the_proxy_name_is_the_one_docker_box_starts():
    assert docker_box.CONTAINER in product.PART_CONTAINERS
    assert product.is_part("/kiboto-docker") and product.is_part("Kiboto-Fan-Watchdog")
    assert not product.is_part("kiboto-ollama") and not product.is_part("") and not product.is_part(None)


def test_parts_are_kibotos_own_in_the_list(monkeypatch):
    monkeypatch.setattr(docker_stats.socket, "gethostname", lambda: "abcdef123456")
    assert docker_stats.is_kiboto_own("ffff", "/kiboto-docker")
    assert docker_stats.is_kiboto_own("ffff", "kiboto-fan-watchdog")
    assert not docker_stats.is_kiboto_own("ffff", "jellyfin")


@pytest.mark.parametrize("action", ["stop", "restart", "pause"])
def test_stop_restart_and_pause_are_refused_by_name_and_by_id(monkeypatch, action):
    monkeypatch.setattr(
        docker_stats, "_CACHED_CONTAINERS", [{"id": PROXY_ID[:12], "full_id": PROXY_ID, "name": "kiboto-docker"}]
    )
    with patch.object(docker_stats, "UnixHTTPConnection") as conn:
        for ref in ("kiboto-docker", PROXY_ID[:12], "kiboto-fan-watchdog"):
            res = docker_stats.container_action(ref, action)
            assert res == {"success": False, "error": product.PART_OF_KIBOTO}
        conn.assert_not_called()


def test_start_is_still_allowed(monkeypatch):
    monkeypatch.setattr(docker_stats, "_CACHED_CONTAINERS", [])
    monkeypatch.setattr(docker_stats.os.path, "exists", lambda _p: True)
    with patch.object(docker_stats, "UnixHTTPConnection") as conn:
        conn.return_value.getresponse.return_value.status = 204
        conn.return_value.getresponse.return_value.read.return_value = b""
        assert docker_stats.container_action("kiboto-docker", "start")["success"] is True


def test_remove_is_refused_before_anything_is_archived_or_deleted(monkeypatch):
    calls = []

    def fake(method, path, **_kw):
        calls.append((method, path))
        return 200, {"Name": "/kiboto-fan-watchdog", "Id": "b" * 64, "Config": {"Image": "x"}}

    monkeypatch.setattr(docker_cleanup, "_docker_request", fake)
    monkeypatch.setattr(docker_cleanup, "is_self_container", lambda *_a, **_kw: False)
    with pytest.raises(ValueError, match="Part of Kiboto"):
        docker_cleanup.destroy_container("kiboto-fan-watchdog")
    assert [c for c in calls if c[0] != "GET"] == []


def test_recreate_and_update_are_refused(monkeypatch):
    inspect = {"Name": "/kiboto-docker", "Id": PROXY_ID, "Config": {"Image": product.IMAGE + ":latest", "Env": []}}
    monkeypatch.setattr(container_mutator, "fetch_container_raw_inspect", lambda _cid: inspect)
    monkeypatch.setattr("backend.runtime.own_container_hostname", lambda: "")
    with pytest.raises(ValueError, match="Part of Kiboto"):
        container_mutator.recreate_container("kiboto-docker", image="x:2")
    with pytest.raises(ValueError, match="Part of Kiboto"):
        docker_updates._update_claimed(PROXY_ID, inspect, "kiboto-docker", False, None)


def test_the_check_never_offers_an_update_for_a_part(monkeypatch):
    monkeypatch.setattr(docker_updates, "get_container_update_policy", lambda _n: "manual")
    asked = []
    monkeypatch.setattr(docker_updates, "_docker_request", lambda *a, **_kw: asked.append(a) or (200, {}))
    res = docker_updates._check_image_of(
        {"Names": ["/kiboto-docker"], "Id": PROXY_ID, "Image": product.IMAGE + ":latest"}
    )
    assert res["has_update"] is False and res["status"] == "with_kiboto"
    assert asked == []


def test_update_all_skips_parts(monkeypatch):
    entries = {
        "a": {"name": "kiboto-docker", "has_update": True},
        "b": {"name": "jellyfin", "has_update": True},
    }
    monkeypatch.setattr(docker_updates, "check_all_container_updates", lambda force=False: {"containers": entries})
    updated = []
    monkeypatch.setattr(
        docker_updates, "update_single_container", lambda name, **_kw: updated.append(name) or {"new_id": "n"}
    )
    res = docker_updates.update_all_containers()
    assert updated == ["jellyfin"]
    assert {"name": "kiboto-docker", "reason": product.PART_OF_KIBOTO} in res["skipped"]


def test_scheduled_runs_leave_parts_out(monkeypatch):
    status = {
        "checked_at": 1,
        "containers": {
            "a": {"name": "kiboto-fan-watchdog", "has_update": True},
            "b": {"name": "jellyfin", "has_update": True},
        },
    }
    monkeypatch.setattr(docker_updates, "get_cached_update_status", lambda: status)
    monkeypatch.setattr(container_mutator, "docker_request", lambda *_a, **_kw: (200, []))
    names = [a for a, _info in update_runs.candidates()]
    assert names == ["jellyfin"]
