"""Updates that wait for the person (services/update_holds).

- On Kiboto OS an app the elevation policy gates (full control of the machine, the Docker socket)
  needs an admin's password to change: it is never updated by itself, not even tried, and the
  person is told once per new version.
- A database image moves by itself only within its major version; a major jump (postgres 15 ->
  16, mongo 7 -> 8, a tag like "lts" whose major can't be read) waits and asks, with a backup
  offered first."""

import json
import os

import pytest

from backend.services import app_updates as au
from backend.services import docker_updates, elevation_password, image_ref, update_holds, whole_app
from tests.test_e2e3_app_updates import LISTED, _daily

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64


# ---- reading majors from real catalog tags -------------------------------------------------------


@pytest.mark.parametrize(
    "tag,major",
    [
        ("16-alpine", 16),
        ("17", 17),
        ("14-vectorchord0.4.3-pgvectors0.2.0", 14),  # Immich's postgres
        ("pg16", 16),
        ("pg14-v0.2.0", 14),  # tensorchord/pgvecto-rs
        ("7.0.14", 7),
        ("7.2-alpine", 7),
        ("8-bookworm", 8),
        ("11", 11),
        ("v8.1", 8),
        ("lts", None),
        ("latest", None),
        ("alpine", None),
    ],
)
def test_the_major_a_tag_names(tag, major):
    assert update_holds.major_of(tag) == major


def test_every_catalog_database_is_known_and_its_major_read():
    with open(os.path.join(os.path.dirname(image_ref.__file__), "catalog_digests.json"), encoding="utf-8") as f:
        catalog = json.load(f)
    databases = {ref for ref in catalog if update_holds.is_database_image(ref)}
    for ref in (
        "postgres:16-alpine",
        "postgres:17",
        "ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0",
        "mariadb:11",
        "mongo:7",
        "docker.io/library/redis:7",
        "docker.io/valkey/valkey:8-bookworm",
        "influxdb:2",
    ):
        assert ref in databases, ref
        assert update_holds.major_of(image_ref.split_ref(ref)[2]) is not None, ref
    assert "mariadb:lts" in databases  # "lts" names no major: its moves always ask
    assert not update_holds.is_database_image("nocodb/nocodb:latest")
    assert not update_holds.is_database_image("drakkan/sftpgo:latest")


@pytest.mark.parametrize(
    "old,new,jump",
    [
        ("postgres:15", "postgres:16", True),
        ("postgres:16", "postgres:16-alpine", False),
        ("postgres:16.4-alpine", "postgres:16.6-alpine", False),
        ("mongo:7", "mongo:8", True),
        ("mariadb:10.11", "mariadb:11", True),
        ("docker.io/library/redis:7", "docker.io/library/redis:8", True),
        ("redis:7.2-alpine", "redis:7.4-alpine", False),
        ("mariadb:lts", "mariadb:lts", True),  # unknown major: ask
        ("postgres:latest", "postgres:latest", True),
        ("ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0", "ghcr.io/immich-app/postgres:14", False),
        ("ghcr.io/immich-app/postgres:14-vectorchord0.4.3", "ghcr.io/immich-app/postgres:15-vectorchord0.4.3", True),
        ("tensorchord/pgvecto-rs:pg14-v0.2.0", "ghcr.io/immich-app/postgres:14-vectorchord0.4.3", True),  # new repo
        ("nginx:1", "nginx:2", False),  # not a database
        ("linuxserver/jellyfin:latest", "linuxserver/jellyfin:latest", False),
    ],
)
def test_database_jumps(old, new, jump):
    assert update_holds.database_jump(old, new) is jump


# ---- the elevation policy decides what needs a password -------------------------------------------


def test_the_password_hold_asks_the_elevation_policy(monkeypatch):
    inspect = {"Config": {"Image": "portainer/portainer-ce:2"}, "HostConfig": {"Privileged": True}}
    monkeypatch.setattr(elevation_password, "enforced", lambda: False)
    assert update_holds.password_reasons(inspect) == []  # the Companion: no password anywhere
    monkeypatch.setattr(elevation_password, "enforced", lambda: True)
    assert update_holds.password_reasons(inspect) == ["privileged"]
    plain = {"Config": {"Image": "nginx:1"}, "HostConfig": {"NetworkMode": "bridge"}}
    assert update_holds.password_reasons(plain) == []
    # whatever the policy gates holds the update (host network, NET_ADMIN ... once it gates them)
    seen = []
    monkeypatch.setattr(elevation_password, "needs", lambda bodies: seen.extend(bodies) or ["host network"])
    assert update_holds.password_reasons(plain) == ["host network"]
    assert seen[0]["HostConfig"] == {"NetworkMode": "bridge"} and seen[0]["Image"] == "nginx:1"


def test_the_check_marks_both_holds(monkeypatch):
    from backend.services import compose_synthesizer

    monkeypatch.setattr(elevation_password, "enforced", lambda: True)
    monkeypatch.setattr(
        compose_synthesizer,
        "fetch_container_raw_inspect",
        lambda cid: {"Config": {"Image": "postgres:15"}, "HostConfig": {"Binds": ["/var/run/docker.sock:/s"]}},
    )
    entry = {"name": "db", "has_update": True}
    update_holds.mark(entry, {"Id": "c1", "Image": f"postgres:15@{DIGEST_A}"}, f"postgres:16@{DIGEST_B}")
    assert entry["needs_password"] is True and entry["password_reasons"]
    assert entry["database_upgrade"] == {"from": "postgres:15", "to": "postgres:16"}
    assert update_holds.held(entry) == "password"
    assert update_holds.held({"database_upgrade": {"from": "a", "to": "b"}}) == "database"
    assert update_holds.held({"has_update": True}) == ""


# ---- unattended updates never try a held app -------------------------------------------------------


def test_the_auto_policy_in_the_check_leaves_held_containers_alone(monkeypatch):
    monkeypatch.setattr(
        docker_updates,
        "_docker_request",
        lambda *a, **k: (200, [{"Id": "1", "Names": ["/portainer"]}, {"Id": "2", "Names": ["/db"]}]),
    )
    found = {
        "portainer": {
            "id": "1",
            "name": "portainer",
            "has_update": True,
            "update_policy": "auto",
            "needs_password": True,
        },
        "db": {
            "id": "2",
            "name": "db",
            "has_update": True,
            "update_policy": "auto",
            "database_upgrade": {"from": "mongo:7", "to": "mongo:8"},
        },
    }
    monkeypatch.setattr(docker_updates, "_check_container_image_update", lambda c: dict(found[c["Names"][0][1:]]))
    tried = []
    monkeypatch.setattr(docker_updates, "update_single_container", lambda name, *a, **k: tried.append(name))
    res = docker_updates.check_all_container_updates(force=True)
    assert tried == []
    assert res["containers"]["portainer"]["has_update"] and res["updates_available_count"] == 2


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(au, "ANNOUNCED_FILE", str(tmp_path / "announced.json"))
    return tmp_path


def test_daily_never_tries_an_app_needing_a_password_and_tells_once_per_version(files, monkeypatch):
    entries = {
        "kuma": {"name": "kuma", "has_update": True, "update_policy": "auto", "remote_digest": "sha:k"},
        "quiet": {
            "name": "quiet",
            "has_update": True,
            "update_policy": "auto",
            "remote_digest": "sha:q",
            "needs_password": True,
        },
    }
    sent, installed = _daily(monkeypatch, entries, LISTED)
    assert au.daily() == {"installed": ["kuma"], "told": ["quiet"], "waiting_password": ["quiet"]}
    assert installed == [("kuma", "")]  # quiet was not even tried
    assert len(sent) == 1 and sent[0]["text"]["title_key"] == "alert.app_updates_password.title"
    assert "quiet" in sent[0]["message"] and "password" in sent[0]["message"]
    sent.clear()
    assert au.daily()["told"] == [] and sent == []  # the same version: not told again
    entries["quiet"]["remote_digest"] = "sha:q2"
    assert au.daily()["waiting_password"] == ["quiet"]  # a newer one is


def test_daily_holds_a_database_major_jump(files, monkeypatch):
    entries = {
        "photos-web": {"name": "photos-web", "has_update": True, "update_policy": "auto", "remote_digest": "sha:w"},
        "photos-db": {
            "name": "photos-db",
            "has_update": True,
            "update_policy": "auto",
            "remote_digest": "sha:d",
            "database_upgrade": {"from": "postgres:15", "to": "postgres:16"},
        },
    }
    sent, installed = _daily(monkeypatch, entries, LISTED)
    assert au.daily() == {"installed": [], "told": ["photos"], "waiting_database": ["photos"]}
    assert installed == []  # the whole app waits, its web part too
    assert sent[0]["text"]["title_key"] == "alert.app_updates_database.title"


# ---- an update the person starts asks before a database's major jump ------------------------------


def _pinned_db(monkeypatch, old_tag):
    from backend import product
    from backend.services import compose_synthesizer

    inspect = {
        "Id": "c-db",
        "Name": "/shop-db",
        "Config": {"Image": f"postgres:{old_tag}@{DIGEST_A}", "Labels": product.follow_tag_labels()},
        "State": {"Running": True},
    }
    monkeypatch.setattr(compose_synthesizer, "fetch_container_raw_inspect", lambda cid: inspect)
    monkeypatch.setattr(image_ref, "_lock", lambda: {"postgres:16": DIGEST_B})  # this Kiboto ships 16
    pulled = []

    def pull(img, timeout=0):
        pulled.append(img)
        raise RuntimeError("stop here")

    monkeypatch.setattr(docker_updates, "pull_container_image", pull)
    return pulled


def test_a_database_major_jump_is_refused_before_anything_is_pulled(monkeypatch):
    pulled = _pinned_db(monkeypatch, "15")
    with pytest.raises(docker_updates.DatabaseUpgradeWaiting) as e:
        docker_updates.update_single_container("shop-db")
    assert (e.value.old, e.value.new) == ("postgres:15", "postgres:16") and pulled == []
    with pytest.raises(RuntimeError, match="stop here"):  # confirmed: it goes ahead
        docker_updates.update_single_container("shop-db", database_ok=True)
    assert pulled == [f"postgres:16@{DIGEST_B}"]


def test_the_same_major_moves_by_itself(monkeypatch):
    pulled = _pinned_db(monkeypatch, "16")
    with pytest.raises(RuntimeError, match="stop here"):
        docker_updates.update_single_container("shop-db")
    assert pulled == [f"postgres:16@{DIGEST_B}"]


def test_a_whole_app_update_waits_for_a_database_jump(monkeypatch):
    monkeypatch.setattr(whole_app, "parts_with_updates", lambda stack: ["shop-db", "shop-web"])
    cache = {"containers": {"shop-db": {"database_upgrade": {"from": "mongo:7", "to": "mongo:8"}}}}
    monkeypatch.setattr(docker_updates, "get_cached_update_status", lambda: cache)
    res = whole_app.start_app_update("shop")
    assert res["status"] == "database_upgrade_waiting"
    assert res["databases"] == [{"name": "shop-db", "from": "mongo:7", "to": "mongo:8"}]


def test_the_update_buttons_ask_and_pass_the_confirmation_on(client, auth_headers, monkeypatch):
    seen = []

    monkeypatch.setattr("backend.services.safe_update.inspect", lambda n: {"Id": "old", "Name": "/shop-db"})
    monkeypatch.setattr("backend.services.safe_update.guard_data", lambda *a, **k: {"kind": "none"})

    def update(cid, keep_backup=False, reauth=None, database_ok=False):
        seen.append(database_ok)
        if not database_ok:
            raise docker_updates.DatabaseUpgradeWaiting(cid, "mongo:7", "mongo:8")
        return {"status": "success"}

    monkeypatch.setattr(docker_updates, "update_single_container", update)
    r = client.post("/api/docker/containers/shop-db/update-image", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "database_upgrade_waiting"
    assert r.json()["databases"] == [{"name": "shop-db", "from": "mongo:7", "to": "mongo:8"}]
    assert r.json()["text"]["msg_key"] == "srv.database_upgrade_waiting"
    r = client.post(
        "/api/docker/containers/shop-db/update-image", json={"confirm_database_upgrade": True}, headers=auth_headers
    )
    assert r.status_code == 200 and seen == [False, True]

    asked = []

    def start(stack, owner=None, database_ok=False):
        asked.append(database_ok)
        if database_ok:
            return {"status": "started", "job": "job:1", "parts": ["shop-db"]}
        return {"status": "database_upgrade_waiting", "databases": [{"name": "shop-db", "from": "a", "to": "b"}]}

    monkeypatch.setattr(whole_app, "start_app_update", start)
    r = client.post("/api/docker/stacks/shop/update", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "database_upgrade_waiting"
    r = client.post("/api/docker/stacks/shop/update", json={"confirm_database_upgrade": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["job"] == "job:1" and asked == [False, True]


def test_update_all_skips_a_database_jump(monkeypatch):
    monkeypatch.setattr(
        docker_updates,
        "check_all_container_updates",
        lambda force=False: {"containers": {"db": {"name": "db", "has_update": True}}},
    )

    def update(name):
        raise docker_updates.DatabaseUpgradeWaiting(name, "redis:7", "redis:8")

    monkeypatch.setattr(docker_updates, "update_single_container", update)
    res = docker_updates.update_all_containers()
    assert res["updated"] == [] and res["failed"] == []
    assert res["skipped"][0]["database_upgrade"] == {"from": "redis:7", "to": "redis:8"}
