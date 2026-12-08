"""NFEAT-7: the family calendar and contacts as an iPhone profile (encrypted addresses only, caldav0-3)."""

import plistlib

from backend.services import family_dav


def test_profile_holds_both_accounts_and_no_credentials():
    data = plistlib.loads(family_dav.ios_profile("den.example.ts.net", 18093))
    assert data["PayloadType"] == "Configuration"
    kinds = {p["PayloadType"]: p for p in data["PayloadContent"]}
    cal, card = kinds["com.apple.caldav.account"], kinds["com.apple.carddav.account"]
    assert cal["CalDAVHostName"] == "den.example.ts.net" and cal["CalDAVPort"] == 18093
    assert cal["CalDAVPrincipalURL"] == "/remote.php/dav" and cal["CalDAVUseSSL"] is True
    assert card["CardDAVHostName"] == "den.example.ts.net" and card["CardDAVPort"] == 18093
    assert card["CardDAVUseSSL"] is True
    text = plistlib.dumps(data).decode()
    assert "Username" not in text and "Password" not in text
    # the same profile each time, so installing it again replaces it
    assert family_dav.ios_profile("h.ts.net", 18093) == family_dav.ios_profile("h.ts.net", 18093)
    assert plistlib.loads(family_dav.ios_profile("h", None))["PayloadContent"][0]["CalDAVPort"] == 443


def _secure(monkeypatch, office, address=("den.example.ts.net", 18093)):
    monkeypatch.setattr(family_dav, "office_container", lambda: office)
    monkeypatch.setattr(family_dav, "secure_address", lambda o: address)
    monkeypatch.setattr(family_dav, "trust", lambda o, host: True)


def test_profile_for_this_server(monkeypatch):
    monkeypatch.setattr(family_dav, "office_container", lambda: None)
    assert family_dav.ios_profile_for("nas.local") is None
    _secure(monkeypatch, {"name": "o", "running": True, "port": 8093})
    data = plistlib.loads(family_dav.ios_profile_for("nas.local"))
    assert data["PayloadContent"][0]["CalDAVHostName"] == "den.example.ts.net"
    assert data["PayloadContent"][0]["CalDAVUseSSL"] is True


def test_profile_endpoint(client, auth_headers, monkeypatch):
    url = "/api/docker/catalog/office-suite/family/profile"
    monkeypatch.setattr(family_dav, "office_container", lambda: None)
    assert client.get(url, headers=auth_headers).status_code == 404
    _secure(monkeypatch, {"name": "o", "running": True, "port": 8093})
    res = client.get(url, headers=auth_headers)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/x-apple-aspen-config")
    assert "mobileconfig" in res.headers["content-disposition"]
    assert plistlib.loads(res.content)["PayloadContent"][1]["CardDAVPort"] == 18093
