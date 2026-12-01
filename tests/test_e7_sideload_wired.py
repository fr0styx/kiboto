"""E7: apps added from a link are all marked as not reviewed, and can leave the catalog again;
built-in and source apps cannot be removed this way."""

import json

import pytest

from backend.services import app_catalog as ac


@pytest.fixture
def side(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "SIDELOADED_APPS_FILE", str(tmp_path / "sideloaded_apps.json"))
    return tmp_path


COMPOSE = "services:\n  web:\n    image: nginx:1.27\n    ports:\n      - '8088:80'\n"


def test_an_app_from_a_file_is_marked_untested_too(side):
    res = ac.sideload_app_manifest(manifest_content=COMPOSE)
    assert res["app"]["untested"] is True
    assert ac.get_sideloaded_apps()[0]["id"] == res["app"]["id"]


def test_it_can_be_removed_and_nothing_else_can(client, auth_headers, side):
    app_id = ac.sideload_app_manifest(manifest_content=COMPOSE)["app"]["id"]
    assert any(a["id"] == app_id for a in ac.get_all_catalog_apps())
    assert client.delete("/api/docker/catalog/sideload/jellyfin", headers=auth_headers).status_code == 404
    r = client.delete(f"/api/docker/catalog/sideload/{app_id}", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"removed": True}
    assert not any(a["id"] == app_id for a in ac.get_all_catalog_apps())
    assert json.loads((side / "sideloaded_apps.json").read_text()) == []
    assert client.delete(f"/api/docker/catalog/sideload/{app_id}", headers=auth_headers).status_code == 404
