"""mkt-l: Music on your phone with Navidrome. Kiboto connects to the catalog's Navidrome with an
administrator's one-time sign-in (made first while Navidrome has no account), keeps only the sealed
password of an account of its own, links one Navidrome account per adult who turns it on, sets the
person's player password without keeping it, and closes an account it made when the person stops.
Navidrome is a fake at the HTTP boundary (httpx.MockTransport); nothing real is ever reached."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from backend.services import navidrome_phone as nd

ADMIN_PW = "navi admin pw"
# the helpers the fixture stands in for, kept here to try them on the real users database
REAL_USERS, REAL_AUDIT, REAL_ADDRESS, REAL_ME = nd._users, nd._audit, nd._nas_address, nd._me


class FakeNavidrome:
    """Navidrome's own API, as far as Kiboto uses it."""

    def __init__(self, libraries: bool = True):
        self.users: dict[str, dict] = {}
        self.passwords: dict[str, str] = {}
        self.tokens: dict[str, str] = {}
        self.calls: list[tuple[str, str, object]] = []
        self.libraries = libraries
        self.fail_put = False

    def add(self, name, password, admin=False, display=""):
        uid = f"id{len(self.users) + 1}"
        self.users[uid] = {"id": uid, "userName": name, "name": display or name, "isAdmin": admin}
        self.passwords[uid] = password
        return uid

    def by_name(self, name):
        return next((u for u, d in self.users.items() if d["userName"] == name), None)

    def _signin(self, uid):
        token = f"jwt{len(self.tokens) + 1}"
        self.tokens[token] = uid
        return httpx.Response(200, json={"id": uid, "token": token, "isAdmin": self.users[uid]["isAdmin"]})

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.calls.append((request.method, path, body))
        if path == "/auth/createAdmin":
            if self.users:
                return httpx.Response(403, json={"error": "Cannot create another first admin"})
            return self._signin(self.add(body["username"], body["password"], admin=True))
        if path == "/auth/login":
            uid = self.by_name(body["username"])
            if not uid or self.passwords[uid] != body["password"]:
                return httpx.Response(401)
            return self._signin(uid)
        auth = request.headers.get("X-ND-Authorization", "")
        who = self.tokens.get(auth.removeprefix("Bearer "))
        if not who or not self.users[who]["isAdmin"]:
            return httpx.Response(401 if not who else 403)
        parts = path.strip("/").split("/")
        if path == "/api/library":
            return httpx.Response(200, json=[{"id": 1, "name": "Music"}]) if self.libraries else httpx.Response(404)
        if path == "/api/user" and request.method == "GET":
            return httpx.Response(200, json=list(self.users.values()))
        if path == "/api/user" and request.method == "POST":
            if self.libraries:
                assert body["libraryIds"] == [1]
            uid = self.add(body["userName"], body["password"], admin=body["isAdmin"], display=body["name"])
            return httpx.Response(200, json={"id": uid})
        if parts[:2] == ["api", "user"] and len(parts) == 3:
            if parts[2] not in self.users:
                return httpx.Response(404)
            if request.method == "GET":
                return httpx.Response(200, json=self.users[parts[2]])
            if self.fail_put:
                return httpx.Response(500)
            assert body["userName"] == self.users[parts[2]]["userName"]  # the whole account goes back
            self.passwords[parts[2]] = body["newPassword"]
            return httpx.Response(200, json=self.users[parts[2]])
        return httpx.Response(404)


def _box(state="running", ports=True):
    return {
        "Id": "n1",
        "Names": ["/navidrome"],
        "Image": "deluan/navidrome:latest",
        "State": state,
        "HostConfig": {"NetworkMode": "bridge"},
        "NetworkSettings": {
            "Networks": {"bridge": {"IPAddress": "192.0.2.31", "Gateway": "192.0.2.1"}} if ports else {}
        },
        "Ports": [{"PrivatePort": 4533, "PublicPort": 4533, "Type": "tcp"}] if ports else [],
    }


PEOPLE = {
    "sam": {"id": "1", "username": "sam", "display_name": "Sam", "role_id": "admin", "status": "active"},
    "alex": {"id": "2", "username": "alex", "display_name": "Alex", "role_id": "share_user", "status": "active"},
    "ana": {"id": "3", "username": "ana", "display_name": "Ana", "role_id": "kid", "status": "active"},
    "den": {"id": "5", "username": "den", "display_name": "Den", "role_id": "share_user", "status": "active"},
}


@pytest.fixture
def navi(monkeypatch, tmp_path):
    """A fake Navidrome in a container Docker lists; Kiboto runs on the machine itself."""
    from backend import config, docker_client

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    state = {"fake": FakeNavidrome(), "listed": [{"Id": "x1", "Image": "nginx:latest", "State": "running"}, _box()]}
    state["people"] = {k: dict(v) for k, v in PEOPLE.items()}

    def docker(method, path, body=None, **_kw):
        assert (method, path) == ("GET", "/containers/json?all=1")
        return 200, state["listed"]

    monkeypatch.setattr(docker_client, "docker_request", docker)
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: state["fake"].handler(r)))
    monkeypatch.setattr(nd, "_me", lambda: None)
    monkeypatch.setattr(nd, "_nas_address", lambda: "192.0.2.10")
    monkeypatch.setattr(nd, "_users", lambda: state["people"])
    monkeypatch.setattr(nd, "_audit", lambda *a, **k: state.setdefault("audit", []).append(a))
    monkeypatch.setitem(nd._LAST, "at", 0.0)
    return state


# --- connecting ------------------------------------------------------------------------------------


def test_a_new_navidrome_gets_its_first_administrator_and_kibotos_own_account(navi, tmp_path, caplog):
    fake = navi["fake"]
    before = nd.status()
    assert before == {
        "installed": True,
        "running": True,
        "address": "http://192.0.2.10:4533",
        "connected": False,
        "problem": "",
    }
    with caplog.at_level(logging.DEBUG):
        after = nd.connect("root", ADMIN_PW, "sam")
    assert after["connected"] and after["problem"] == ""
    root, own = fake.by_name("root"), fake.by_name("kiboto")
    assert fake.users[root]["isAdmin"] and fake.passwords[root] == ADMIN_PW
    assert fake.users[own]["isAdmin"] and fake.passwords[own] == nd._own_password()
    kept = (tmp_path / "navidrome_phone.json").read_text()
    assert ADMIN_PW not in kept and nd._own_password() not in kept and json.loads(kept)["own_id"] == own
    assert ADMIN_PW not in caplog.text and nd._own_password() not in caplog.text
    assert navi["audit"][0] == ("music.phone.connect", "sam", {"first_admin": True})


def test_an_existing_navidrome_asks_an_administrator_and_a_kiboto_account_is_taken_over(navi):
    fake = navi["fake"]
    fake.add("root", ADMIN_PW, admin=True)
    fake.add("den", "dens pw")
    old = fake.add("kiboto", "old pw", admin=True)
    with pytest.raises(nd.Refused, match="name and password"):
        nd.connect("root", "wrong", "sam")
    with pytest.raises(nd.Refused, match="not an administrator"):
        nd.connect("den", "dens pw", "sam")
    with pytest.raises(ValueError, match="Kiboto's own"):
        nd.connect("Kiboto", "x")
    with pytest.raises(ValueError):
        nd.connect(" ", "x")
    assert not nd.connected()
    nd.connect("root", ADMIN_PW, "sam")
    assert fake.passwords[old] == nd._own_password() != "old pw"
    assert navi["audit"][-1] == ("music.phone.connect", "sam", {"first_admin": False})


def test_a_stopped_missing_or_unreachable_navidrome_is_said(navi, monkeypatch):
    from backend import docker_client

    navi["listed"] = [_box(state="exited")]
    st = nd.status()
    assert st["installed"] and not st["running"]
    with pytest.raises(nd.NavidromeError, match="not running"):
        nd.connect("root", ADMIN_PW)
    navi["listed"] = [_box(ports=False)]
    assert nd.status()["address"] == ""
    with pytest.raises(nd.NavidromeError, match="can't reach"):
        nd.connect("root", ADMIN_PW)
    navi["listed"] = [{**_box(), "HostConfig": {"NetworkMode": "host"}}]
    assert nd.status()["address"] == "http://192.0.2.10:4533"
    navi["listed"] = [{**_box(), "Ports": [{"PrivatePort": 80, "PublicPort": 8080, "Type": "tcp"}]}]
    assert nd.status()["address"] == ""
    navi["listed"] = []
    assert nd.status()["installed"] is False
    assert nd.mine("sam", "admin")["installed"] is False

    def down(*a, **k):
        raise RuntimeError("socket")

    monkeypatch.setattr(docker_client, "docker_request", down)
    assert "Docker does not answer" in nd.status()["problem"]
    assert nd.mine("sam", "admin")["installed"] is False
    monkeypatch.setattr(docker_client, "docker_request", lambda *a, **k: (500, None))
    assert "Docker does not answer" in nd.status()["problem"]


def test_kibotos_account_changed_in_navidrome_asks_to_connect_again_and_disconnect_forgets_it(navi):
    nd.connect("root", ADMIN_PW, "sam")
    fake = navi["fake"]
    fake.passwords[fake.by_name("kiboto")] = "changed there"
    assert "Connect again" in nd.status()["problem"]
    after = nd.disconnect("sam")
    assert not after["connected"] and nd._own_password() == ""
    assert navi["audit"][-1][0] == "music.phone.disconnect"
    with pytest.raises(nd.Refused, match="not connected"):
        nd.signed_in()


def test_a_sealed_password_that_no_longer_opens_is_treated_as_none(navi, monkeypatch):
    from backend import secret_box

    nd._update({"sealed": "garbage"})

    def broken(value):
        raise secret_box.SecretBoxError("no")

    monkeypatch.setattr(secret_box, "unseal", broken)
    assert nd.connected() and nd._own_password() == ""


def test_navidrome_not_answering_or_answering_nonsense(navi, monkeypatch):
    def boom(request):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(boom))
    with pytest.raises(nd.NavidromeError, match="does not answer"):
        nd.connect("root", ADMIN_PW)
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, content=b"<html>")))
    with pytest.raises(nd.NavidromeError, match="could not be read"):
        nd.Client("http://x").call("GET", "/api/user")
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(nd.NavidromeError, match="answered 500"):
        nd.Client("http://x").call("GET", "/api/user")
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, json={"id": ""})))
    with pytest.raises(nd.NavidromeError, match="did not make"):
        nd._new_account(nd.Client("http://x", "t"), "x", "", "pw", admin=False)
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with pytest.raises(nd.Refused):
        nd._login("http://x", "a", "b")
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(204)))
    assert nd.Client("http://x").call("POST", "/x") is None
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(nd.Refused):
        nd._library_ids(nd.Client("http://x", "t"))


def test_connected_but_navidrome_failing_is_said_and_never_stops_the_connect(navi, monkeypatch):
    def waits():
        raise nd.NavidromeError("busy")

    monkeypatch.setattr(nd, "keep_everyone", waits)
    assert nd.connect("root", ADMIN_PW, "sam")["connected"]
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(502)))
    assert nd.status()["problem"] == "Navidrome answered 502."
    nd._set_person("den", {"on": False, "made": True, "nd_id": "id9"})

    def refused(*a):
        raise nd.Refused("no")

    monkeypatch.setattr(nd, "_new_password", refused)
    with pytest.raises(nd.Refused):
        nd.keep_person(nd.Client("http://x"), "den", None)


# --- people ----------------------------------------------------------------------------------------


def test_an_adult_turns_it_on_gets_an_account_and_sets_the_player_password(navi, caplog):
    fake = navi["fake"]
    nd.connect("root", ADMIN_PW, "sam")
    me = nd.mine("alex", "share_user")
    assert me["connected"] and not me["on"] and me["can_turn_on"] and me["address"] == "http://192.0.2.10:4533"
    me = nd.set_own("Alex", "share_user", True)
    uid = fake.by_name("alex")
    assert me["on"] and me["linked"] and me["name"] == "alex" and uid
    assert fake.users[uid]["name"] == "Alex" and not fake.users[uid]["isAdmin"]
    with pytest.raises(ValueError, match="at least 8"):
        nd.set_password("alex", "short")
    with caplog.at_level(logging.DEBUG):
        nd.set_password("alex", "alex player pw")
    assert fake.passwords[uid] == "alex player pw" and "alex player pw" not in caplog.text
    assert "alex player pw" not in json.dumps(nd.settings())
    assert navi["audit"][-1] == ("music.phone.password", "alex", {})
    rows = {r["username"]: r["on"] for r in nd.people_rows(navi["people"])}
    assert rows == {"sam": False, "alex": True, "den": False}  # kids are not listed


def test_kids_and_guests_cant_turn_it_on_and_nobody_sets_a_password_before_turning_it_on(navi):
    nd.connect("root", ADMIN_PW, "sam")
    with pytest.raises(PermissionError):
        nd.set_own("ana", "kid", True)
    with pytest.raises(PermissionError):
        nd.set_own("gus", "guest", True)
    assert nd.mine("ana", "kid")["can_turn_on"] is False
    with pytest.raises(PermissionError, match="Turn on"):
        nd.set_password("den", "den player pw")


def test_turning_it_off_closes_an_account_kiboto_made_once_and_on_again_keeps_it(navi):
    fake = navi["fake"]
    nd.connect("root", ADMIN_PW, "sam")
    nd.set_own("alex", "share_user", True)
    nd.set_password("alex", "alex player pw")
    uid = fake.by_name("alex")
    nd.set_own("alex", "share_user", False)
    assert fake.passwords[uid] != "alex player pw" and nd.person("alex")["locked"]
    puts = len([c for c in fake.calls if c[0] == "PUT"])
    assert nd.keep_everyone() == 0
    assert len([c for c in fake.calls if c[0] == "PUT"]) == puts  # closed once, not every round
    me = nd.set_own("alex", "share_user", True)
    assert me["linked"] and fake.by_name("alex") == uid and len(fake.users) == 3  # the same account
    nd.set_password("alex", "new player pw")
    assert fake.passwords[uid] == "new player pw" and not nd.person("alex")["locked"]


def test_a_person_no_longer_an_active_adult_is_closed_in_the_hourly_round(navi):
    fake = navi["fake"]
    nd.connect("root", ADMIN_PW, "sam")
    nd.set_own("den", "share_user", True)
    nd.set_password("den", "den player pw")
    navi["people"]["den"]["status"] = "disabled"
    assert nd.due(10_000.0) and not nd.due(10_001.0)  # once an hour
    nd.tick()
    assert fake.passwords[fake.by_name("den")] != "den player pw"
    assert nd.due(10_000.0 + nd.EVERY_S)
    nd.disconnect()
    assert not nd.due(10_000.0 + 3 * nd.EVERY_S)


def test_a_same_named_or_administrators_account_is_linked_but_never_closed_or_changed(navi):
    fake = navi["fake"]
    fake.add("root", ADMIN_PW, admin=True)
    sams = fake.add("sam", "sams own", admin=True)
    dens = fake.add("den", "dens own")
    nd.connect("root", ADMIN_PW, "sam")
    me = nd.set_own("sam", "admin", True)
    assert me["linked"] and me["own_admin"] and nd.person("sam")["nd_id"] == sams
    with pytest.raises(PermissionError, match="administrator"):
        nd.set_password("sam", "a new password")
    nd.set_own("sam", "admin", False)
    nd.set_own("den", "share_user", True)
    nd.set_own("den", "share_user", False)
    assert fake.passwords[sams] == "sams own" and fake.passwords[dens] == "dens own"
    assert not nd.person("den")["made"]


def test_turning_it_on_before_connecting_waits_and_navidrome_down_never_stops_the_switch(navi, monkeypatch):
    fake = navi["fake"]
    me = nd.set_own("alex", "share_user", True)
    assert me["on"] and not me["linked"] and not me["connected"]
    nd.connect("root", ADMIN_PW, "sam")  # the people waiting are linked at once
    assert nd.mine("alex", "share_user")["linked"] and fake.by_name("alex")
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(502)))
    assert nd.set_own("den", "share_user", True)["on"]
    nd.tick()  # logged, never raised
    monkeypatch.setattr(nd, "TRANSPORT", httpx.MockTransport(lambda r: fake.handler(r)))
    fake.fail_put = True
    nd.set_own("alex", "share_user", False)  # closing waits for the next round
    assert not nd.person("alex").get("locked")


def test_an_older_navidrome_without_libraries_and_one_person_failing_does_not_stop_the_others(navi, monkeypatch):
    fake = navi["fake"]
    fake.libraries = False
    nd.connect("root", ADMIN_PW, "sam")
    nd.set_own("alex", "share_user", True)
    assert "libraryIds" not in next(
        b for m, p, b in fake.calls if m == "POST" and p == "/api/user" and b["userName"] == "alex"
    )
    nd._set_person("ghost", {"on": False, "made": True, "nd_id": "gone"})
    nd._set_person("zed", {"on": True})
    navi["people"]["zed"] = {"username": "zed", "role_id": "share_user", "status": "active"}
    real = nd._new_account

    def picky(client, name, *a, **k):
        if name == "zed":
            raise nd.NavidromeError("no")
        return real(client, name, *a, **k)

    monkeypatch.setattr(nd, "_new_account", picky)
    assert nd.keep_everyone() == 1  # alex; zed waits, the removed account is left alone
    monkeypatch.setattr(nd, "_new_account", lambda *a, **k: (_ for _ in ()).throw(nd.Refused("x")))
    with pytest.raises(nd.Refused):
        nd.keep_everyone()


# --- the install gives it the Music folder, read only ---------------------------------------------


def test_navidromes_install_binds_the_music_share_read_only(monkeypatch, tmp_path):
    import types

    from backend.hardware import pal_storage
    from backend.services import app_catalog

    music = tmp_path / "Music"
    music.mkdir()
    media = tmp_path / "Media"
    media.mkdir()
    shares = [
        types.SimpleNamespace(name="Media", mountpoint=str(media)),
        types.SimpleNamespace(name="Music", mountpoint=str(music)),
    ]
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: types.SimpleNamespace(list_shares=lambda: shares))
    navidrome = app_catalog.get_catalog_app("navidrome")
    assert app_catalog.media_library_bind(navidrome) == f"{music}:/music:ro"
    binds = app_catalog.app_binds(navidrome, str(tmp_path / "app"), {})
    assert f"{music}:/music:ro" in binds and any(b.endswith(":/data:rw") for b in binds)
    assert app_catalog.media_library_bind(app_catalog.get_catalog_app("jellyfin")) == f"{media}:/media:ro"


def test_the_music_share_wins_over_an_old_empty_music_one(monkeypatch, tmp_path):
    """Share names tie when lower-cased: the one spelled as Kiboto names it first, then the one with files."""
    import types

    from backend.hardware import pal_storage
    from backend.services import app_catalog

    def folder(name, files=False):
        path = tmp_path / name
        path.mkdir()
        if files:
            (path / "song.flac").write_bytes(b"x")
        return path

    old, music, upper = folder("docs-music"), folder("tank-Music", True), folder("MUSIC", True)
    shares = [types.SimpleNamespace(name="music", mountpoint=str(old))]
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: types.SimpleNamespace(list_shares=lambda: shares))
    navidrome = app_catalog.get_catalog_app("navidrome")
    assert app_catalog.media_library_bind(navidrome) == f"{old}:/music:ro"  # the only one
    shares.append(types.SimpleNamespace(name="Music", mountpoint=str(music)))
    assert app_catalog.media_library_bind(navidrome) == f"{music}:/music:ro"  # listed first, still not chosen
    shares[1] = types.SimpleNamespace(name="MUSIC", mountpoint=str(upper))
    assert app_catalog.media_library_bind(navidrome) == f"{upper}:/music:ro"  # neither spelled so: the one with files
    shares.append(types.SimpleNamespace(name="Audio", mountpoint=str(music)))
    assert app_catalog.media_library_bind(navidrome) == f"{upper}:/music:ro"  # a better rank still wins
    assert app_catalog._library_pick([(0, True, str(tmp_path / "gone")), (0, True, str(old))]) == str(tmp_path / "gone")


# --- the routes --------------------------------------------------------------------------------------


def test_the_routes(client, auth_headers, navi):
    r = client.get("/api/music/phone", headers=auth_headers)
    assert r.status_code == 200 and r.json()["admin"] is True and r.json()["installed"] is True
    r = client.post("/api/music/phone/connect", headers=auth_headers, json={"name": "kiboto", "password": "x"})
    assert r.status_code == 400
    r = client.post("/api/music/phone/connect", headers=auth_headers, json={"name": "root", "password": ADMIN_PW})
    assert r.status_code == 200 and r.json()["connected"] is True
    assert ADMIN_PW not in r.text and nd._own_password() not in r.text
    assert {p["username"] for p in r.json()["people"]} == {"sam", "alex", "den"}
    me = client.get("/api/music/phone/me", headers=auth_headers).json()
    assert me["connected"] is True and me["on"] is False
    r = client.post("/api/music/phone/me/password", headers=auth_headers, json={"password": "my player pw"})
    assert r.status_code == 403
    navi["people"]["admin"] = {"username": "admin", "role_id": "admin", "status": "active"}
    r = client.put("/api/music/phone/me", headers=auth_headers, json={"on": True})
    assert r.status_code == 200 and r.json()["linked"] is True
    r = client.post("/api/music/phone/me/password", headers=auth_headers, json={"password": "my player pw"})
    assert r.status_code == 200
    navi["fake"].fail_put = True
    r = client.post("/api/music/phone/me/password", headers=auth_headers, json={"password": "my player pw"})
    assert r.status_code == 409
    r = client.post("/api/music/phone/disconnect", headers=auth_headers)
    assert r.status_code == 200 and r.json()["connected"] is False

    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": "kidnd", "display_name": "Kid", "password": "P@ssword123!", "role_id": "kid"},
    )
    assert made.status_code == 200, made.text
    kid = client.post("/api/auth/login", json={"username": "kidnd", "password": "P@ssword123!"}).json()["token"]
    as_kid = {"Authorization": f"Bearer {kid}"}
    assert client.get("/api/music/phone", headers=as_kid).status_code == 403
    assert (
        client.post("/api/music/phone/connect", headers=as_kid, json={"name": "a", "password": "b"}).status_code == 403
    )
    assert client.put("/api/music/phone/me", headers=as_kid, json={"on": True}).status_code == 403
    assert client.get("/api/music/phone/me", headers=as_kid).json()["can_turn_on"] is False


def test_a_non_administrator_adult_sees_the_state_without_people_or_problems(navi):
    import types

    from backend.api import navidrome_phone as route

    adult = types.SimpleNamespace(is_system=False, has_any_scope=lambda *s: False)
    navi["listed"] = []
    out = route._view(adult)
    assert out["admin"] is False and out["people"] == [] and out["problem"] == ""


def test_the_real_helpers_read_the_people_the_log_and_the_address(client, auth_headers, monkeypatch):
    """The fixture stands in for these: here they read the real users database and security log."""
    from backend.hardware import network
    from backend.services import app_networks
    from backend.users_db import log_security_event

    assert REAL_USERS()["admin"]["username"] == "admin"
    REAL_AUDIT("music.phone.connect", "admin", {"first_admin": False})

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("backend.users_db.log_security_event", broken)
    REAL_AUDIT("music.phone.connect", "", {})  # a log that can't be written never stops the change
    monkeypatch.setattr("backend.users_db.log_security_event", log_security_event)
    monkeypatch.setattr(network, "read_ip", lambda: "192.0.2.10")
    assert REAL_ADDRESS() == "192.0.2.10"
    monkeypatch.setattr(network, "read_ip", lambda: None)
    assert REAL_ADDRESS() == ""
    monkeypatch.setattr(app_networks, "_me", lambda: {"Id": "me"})
    assert REAL_ME() == {"Id": "me"}


def test_the_scheduler_runs_the_hourly_round_on_its_own_and_logs_a_failure(navi, monkeypatch, caplog):
    from backend.services import scheduler

    ran = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append((name, fn)))
    scheduler._run_music_accounts(1.0)
    assert "Music accounts" not in [name for name, _fn in ran]  # not connected: not this round
    nd.connect("root", ADMIN_PW, "sam")
    scheduler._run_music_accounts(nd.EVERY_S * 2)
    assert ran == [("Music accounts", nd.tick)]

    def broken(now):
        raise OSError("data folder")

    monkeypatch.setattr(nd, "due", broken)
    with caplog.at_level(logging.WARNING):
        scheduler._run_music_accounts(3.0)  # logged, never raised
    assert "Music accounts failed" in caplog.text
