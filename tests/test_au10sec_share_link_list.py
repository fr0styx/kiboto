"""OS10-SEC-11: an administrator's list of share links shows no working address for a link into
another person's private folder while that folder is shut to them; Stop sharing still works."""

import json

import pytest

from backend import places
from backend.api.files import share_links


@pytest.fixture
def links(tmp_path, monkeypatch):
    homes = tmp_path / "pool" / "homes"
    monkeypatch.setattr(places, "homes_root", lambda: str(homes))
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "links.json"))
    now = 1_900_000_000.0  # a fixed time: only the order of the two links matters
    data = {
        "tok-bob": {
            "token": "tok-bob",
            "path": str(homes / "bob" / "tax.pdf"),
            "label": "tax.pdf",
            "created_by": "bob",
            "created_at": now,
        },
        "tok-media": {
            "token": "tok-media",
            "path": str(tmp_path / "pool" / "Media" / "film.mkv"),
            "label": "film",
            "created_by": "admin",
            "created_at": now - 1,
        },
    }
    (tmp_path / "links.json").write_text(json.dumps(data))
    return tmp_path / "links.json"


def test_the_list_hides_the_address_of_a_link_into_a_shut_private_folder(client, auth_headers, links):
    rows = {r["label"]: r for r in client.get("/api/fs/share-links", headers=auth_headers).json()}
    bob = rows["tax.pdf"]
    assert bob["sealed"] is True and bob["url"] is None and bob["public_url"] is None and bob["path"] == ""
    assert bob["token"] == share_links.sealed_id("tok-bob") and "tok-bob" not in json.dumps(bob)
    assert bob["created_by"] == "bob"  # maker, label and end are still listed
    media = rows["film"]
    assert media["url"] == "/api/fs/shared/tok-media" and not media.get("sealed")


def test_stop_sharing_works_with_the_sealed_id(client, auth_headers, links):
    sealed = share_links.sealed_id("tok-bob")
    res = client.delete(f"/api/fs/share-links/{sealed}", headers=auth_headers)
    assert res.status_code == 200 and res.json()["revoked"] == sealed
    assert "tok-bob" not in json.loads(links.read_text())
    assert client.delete("/api/fs/share-links/sealed:nothing", headers=auth_headers).status_code == 404


def test_an_open_folder_or_ones_own_shows_the_address(monkeypatch, links):
    from backend.services import private_pass

    item = {"path": str(places.homes_root()) + "/bob/tax.pdf"}
    admin = type("P", (), {"username": "admin", "user_id": "a1", "raw_data": {}})()
    assert share_links._sealed_for(item, admin) is True
    monkeypatch.setattr(private_pass, "has", lambda principal, owner: owner == "bob")
    assert share_links._sealed_for(item, admin) is False  # opened with the admin's password
    bob = type("P", (), {"username": "bob", "user_id": "b1", "raw_data": {}})()
    monkeypatch.setattr(private_pass, "has", lambda principal, owner: False)
    assert share_links._sealed_for(item, bob) is False  # one's own folder
