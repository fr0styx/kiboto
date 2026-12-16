"""Kiboto picks (mkt-p): a second catalog of hand-reviewed community apps, off until turned on."""

import json

import pytest

from backend.services import app_catalog, apps_new_place, catalog_picks, catalog_trust


@pytest.fixture
def sources(tmp_path, monkeypatch):
    monkeypatch.setattr(app_catalog, "CATALOG_SOURCES_FILE", str(tmp_path / "sources.json"))
    monkeypatch.setattr(app_catalog, "CATALOG_CACHE_DIR", str(tmp_path / "cache"))
    return tmp_path


def _entries():
    with open(catalog_picks.PICKS_FILE, encoding="utf-8") as f:
        return json.load(f)


def test_ten_reviewed_apps_each_with_its_review():
    doc = _entries()
    assert len(doc["apps"]) == 10
    builtin = {a["id"] for a in app_catalog.CURATED_APP_CATALOG}
    ids = [e["id"] for e in doc["apps"]]
    assert len(set(ids)) == 10 and not builtin & set(ids)
    for e in doc["apps"]:
        assert catalog_picks.problems(e) == [], e["id"]
        review = e["review"]
        assert review["image"] == f"{e['image']}@{e['digest']}"
        assert all(
            s.startswith(("https://github.com/getumbrel/", "https://github.com/IceWhaleTech/"))
            for s in review["sources"]
        )
        for k in ("privileged", "host_network", "docker_socket", "devices"):
            assert review["checks"][k] == "no"
    assert all(r["reason"] and r["source"].startswith("https://") for r in doc["refused"])


@pytest.mark.parametrize(
    "change",
    [
        {"privileged": True},
        {"network_mode": "host"},
        {"devices": ["/dev/dri"]},
        {"cap_add": ["NET_ADMIN"]},
        {"docker_socket": True},
        {"volumes": {"data": "/var/run/docker.sock:/var/run/docker.sock"}},
        {"volumes": {"../up": "/data"}},
        {"volumes": {"data": "/app/../etc"}},
        {"digest": ""},
        {"image": "example/app"},
        {"stack_services": {"db": {}}},
        {"ports": ["80"]},
        {"volume_owner": "root"},
        {"review": {}},
    ],
)
def test_an_entry_that_asks_for_more_is_refused(change):
    entry = {**_entries()["apps"][0], **change}
    assert catalog_picks.problems(entry)


def test_a_review_that_says_yes_to_a_power_is_refused():
    entry = json.loads(json.dumps(_entries()["apps"][0]))
    entry["review"]["checks"]["host_network"] = "yes"
    assert catalog_picks.problems(entry) == ["review checks"]
    assert catalog_picks.problems("x") == ["not an entry"]


def test_off_by_default_and_listed_once_turned_on(sources):
    src = next(s for s in app_catalog.get_catalog_sources() if s["id"] == "picks")
    assert src["enabled"] is False and src["item_count"] == 10 and src["reviewed"] is True
    assert not [a for a in app_catalog.get_all_catalog_apps() if a.get("source_id") == "picks"]
    app_catalog.toggle_catalog_source("picks", True)
    picks = [a for a in app_catalog.get_all_catalog_apps() if a.get("source_id") == "picks"]
    assert len(picks) == 10 and all("review" not in a and "digest" not in a for a in picks)
    assert all(a["logo"].startswith(catalog_picks.ICON_URL.split("{")[0]) for a in picks)
    assert app_catalog.sync_catalog_source("picks")["item_count"] == 10  # nothing fetched
    assert len([s for s in app_catalog.get_catalog_sources() if s["id"] == "picks"]) == 1


def test_installed_at_the_reviewed_digest_with_its_trust(sources):
    app_catalog.toggle_catalog_source("picks", True)
    app = app_catalog.get_catalog_app("pick-jackett")
    assert app is not None
    assert app["image"] == "linuxserver/jackett:0.25.164@" + catalog_picks.digest_of("pick-jackett")
    trust = catalog_trust.trust_of(
        {"id": "pick-jackett", "source_id": "picks", "image": "linuxserver/jackett:0.25.164"}
    )
    assert trust["source"] == "picks" and trust["catalog_version"].startswith("0.25.164@348514e4f7f2")
    assert catalog_picks.digest_of("pick-none") == ""


def test_picks_get_the_offered_folders_and_community_apps_do_not(monkeypatch):
    monkeypatch.setattr(
        apps_new_place,
        "offered",
        lambda: [{"name": "Media", "read_only": True}, {"name": "Downloads", "read_only": False}],
    )
    have = {"Media": "/mnt/pool/Media", "Downloads": "/mnt/pool/Downloads"}
    monkeypatch.setattr(app_catalog, "media_library_bind", lambda app: None)
    got = apps_new_place.offers_for({"id": "pick-mstream", "source_id": "picks"}, have)
    assert [(o["name"], o["read_only"]) for o in got] == [("Media", True), ("Downloads", False)]
    assert apps_new_place.offers_for({"id": "x", "source_id": "community_portainer"}, have) == []


def test_a_pick_never_gets_host_level_access(monkeypatch):
    from backend import docker_proxy

    monkeypatch.setattr(docker_proxy, "reasons_here", lambda path, body: ["privileged"])
    _reasons, refusal = app_catalog._host_access_check({"id": "pick-jackett", "source_id": "picks"}, {})
    assert refusal and refusal["error"] == "Template needs host-level access"
