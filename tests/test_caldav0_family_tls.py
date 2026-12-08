"""caldav0-3: the family calendar set-up never sends the Kiboto password unencrypted. Phones get the office
suite's HTTPS address in the private network, or no set-up at all (backend/services/family_dav.py)."""

import plistlib

import pytest

from backend.services import family_dav

OFFICE = {"name": "office-suite", "running": True, "port": 8093}
TS = "den.example.ts.net"


def _remote(monkeypatch, apps):
    monkeypatch.setattr(
        "backend.services.remote_access.status", lambda: {"state": "Running", "addresses": {"apps": apps}}
    )


def test_secure_address_is_the_private_network_https_one(monkeypatch):
    _remote(
        monkeypatch,
        [{"name": "jellyfin", "url": f"https://{TS}:18096/"}, {"name": "office-suite", "url": f"https://{TS}:18093/"}],
    )
    assert family_dav.secure_address(OFFICE) == (TS, 18093)
    # served over plain http in the tailnet (no certificates there), or not served: none
    _remote(monkeypatch, [{"name": "office-suite", "url": f"http://{TS}:8093/"}])
    assert family_dav.secure_address(OFFICE) is None
    _remote(monkeypatch, [{"name": "jellyfin", "url": f"https://{TS}:18096/"}])
    assert family_dav.secure_address(OFFICE) is None
    _remote(monkeypatch, [{"name": "office-suite", "url": f"https://{TS}:99999/"}])
    assert family_dav.secure_address(OFFICE) is None

    def down():
        raise OSError("no tailscale")

    monkeypatch.setattr("backend.services.remote_access.status", down)
    assert family_dav.secure_address(OFFICE) is None


def _occ(monkeypatch, answers):
    ran = []
    replies = iter(answers)

    def exec_in(container, cmd, user="", timeout=300, **_kw):
        ran.append((container, cmd[2:], user))
        return next(replies)

    monkeypatch.setattr("backend.services.app_after_start.exec_in", exec_in)
    return ran


def test_trust_adds_the_name_once(monkeypatch):
    ran = _occ(monkeypatch, [(0, "localhost\nnas.local\n"), (0, "System config value trusted_domains => 2 set")])
    assert family_dav.trust(OFFICE, TS) is True
    assert ran == [
        ("office-suite", ["config:system:get", "trusted_domains"], "www-data"),
        ("office-suite", ["config:system:set", "trusted_domains", "2", f"--value={TS}"], "www-data"),
    ]
    assert family_dav.trust(OFFICE, TS) is True and len(ran) == 2  # remembered for this run


def test_trust_when_known_or_failing(monkeypatch):
    ran = _occ(monkeypatch, [(0, f"localhost\n{TS}\n")])
    assert family_dav.trust(OFFICE, TS) is True and len(ran) == 1
    monkeypatch.setattr(family_dav, "_TRUSTED", set())
    _occ(monkeypatch, [(None, "could not run it (500)")])
    assert family_dav.trust(OFFICE, TS) is False
    _occ(monkeypatch, [(0, "localhost"), (1, "boom")])
    assert family_dav.trust(OFFICE, TS) is False
    assert not family_dav._TRUSTED


def test_status_secure_and_plain(monkeypatch):
    monkeypatch.setattr(family_dav, "office_container", lambda: OFFICE)
    _remote(monkeypatch, [{"name": "office-suite", "url": f"https://{TS}:18093/"}])
    _occ(monkeypatch, [(0, f"localhost\n{TS}")])
    assert family_dav.status("nas.local") == {
        "installed": True,
        "running": True,
        "secure": True,
        "server": f"{TS}:18093",
        "caldav": f"https://{TS}:18093/remote.php/dav",
        "carddav": f"https://{TS}:18093/remote.php/dav",
    }
    # the suite refused the name: no encrypted address after all
    monkeypatch.setattr(family_dav, "_TRUSTED", set())
    _occ(monkeypatch, [(1, "occ failed")])
    plain = family_dav.status("nas.local")
    assert plain["secure"] is False and plain["caldav"] == "http://nas.local:8093/remote.php/dav"
    # stopped: nothing is asked of it
    monkeypatch.setattr(family_dav, "office_container", lambda: {**OFFICE, "running": False})
    monkeypatch.setattr(family_dav, "secure_address", lambda o: pytest.fail("asked a stopped suite"))
    assert family_dav.status("nas.local")["secure"] is False


def test_no_profile_over_plain_http(client, auth_headers, monkeypatch):
    monkeypatch.setattr(family_dav, "office_container", lambda: OFFICE)
    monkeypatch.setattr(family_dav, "_tailnet", lambda: {})
    with pytest.raises(ValueError, match="plain HTTP"):
        family_dav.ios_profile_for("nas.local")
    res = client.get("/api/docker/catalog/office-suite/family/profile", headers=auth_headers)
    assert res.status_code == 409
    assert res.json()["detail"] == family_dav.PLAIN_HTTP and "Tailscale" in res.json()["detail"]
    st = client.get("/api/docker/catalog/office-suite/family", headers=auth_headers).json()
    assert st["secure"] is False and st["caldav"].startswith("http://")


def test_profile_over_the_private_network(client, auth_headers, monkeypatch):
    monkeypatch.setattr(family_dav, "office_container", lambda: OFFICE)
    _remote(monkeypatch, [{"name": "office-suite", "url": f"https://{TS}:18093/"}])
    _occ(monkeypatch, [(0, "localhost"), (0, "")])
    res = client.get("/api/docker/catalog/office-suite/family/profile", headers=auth_headers)
    assert res.status_code == 200
    accounts = plistlib.loads(res.content)["PayloadContent"]
    assert {(a["PayloadType"].split(".")[2], a.get("CalDAVUseSSL", a.get("CardDAVUseSSL"))) for a in accounts} == {
        ("caldav", True),
        ("carddav", True),
    }
    assert accounts[0]["CalDAVHostName"] == TS and accounts[0]["CalDAVPort"] == 18093
    text = res.content.decode()
    assert "Password" not in text and "Username" not in text
