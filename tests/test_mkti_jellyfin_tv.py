"""mkt-i: seamless Jellyfin for the TV. Kiboto connects to the catalog's Jellyfin with an administrator's
one-time sign-in (its own API key, sealed), links one Jellyfin account per person who uses it on the TV
(libraries as in Kiboto, an age limit as Jellyfin's rating limit), keeps watched and where each person
stopped the same both ways (newest change wins, by path, never on a sleeping drive), and offers
Videos' shared folders (and Music) read only when Jellyfin is installed. Jellyfin is a fake at the HTTP
boundary (httpx.MockTransport); nothing real is ever reached."""

from __future__ import annotations

import json
import logging
import os
import types

import httpx
import pytest

from backend.services import jellyfin_tv, jellyfin_watch, watch_progress

NOW = 1_800_000_000.0
TICKS = 10_000_000
ADMIN_PW = "jelly admin pw"
# the helpers the fixture stands in for, kept here to try them on the real users database
REAL_USERS, REAL_PRINCIPAL, REAL_AUDIT, REAL_ADDRESS = (
    jellyfin_tv._users,
    jellyfin_tv.principal_of,
    jellyfin_tv._audit,
    jellyfin_tv._nas_address,
)


class FakeJellyfin:
    """Jellyfin's API, as far as Kiboto uses it."""

    def __init__(self, old_routes: bool = False, wizard_done: bool = True):
        self.users: dict[str, dict] = {}
        self.passwords: dict[str, str] = {}
        self.tokens: dict[str, str] = {}  # sign-in sessions: token -> user id
        self.keys: list[dict] = [{"AccessToken": "other-app-key", "AppName": "Seerr"}]
        self.items: list[dict] = []
        self.data: dict[tuple[str, str], dict] = {}
        self.folders = [
            {"Name": "Films", "ItemId": "lib-films", "Locations": ["/shares/Media/Films"]},
            {"Name": "Sam's", "ItemId": "lib-sam", "Locations": ["/shares/Homes/sam"]},
            {"Name": "Inside", "ItemId": "lib-inside", "Locations": ["/config/extra"]},
        ]
        self.plugins: list[dict] = []
        self.packages: list[dict] | None = []  # None: the package list fails
        self.sso: dict = {}
        self.calls: list[tuple[str, str, dict, object]] = []
        self.old_routes = old_routes
        self.wizard_done = wizard_done
        self.add_user("root", ADMIN_PW, admin=True)
        self.add_user("den", "dens pw", admin=False)

    def add_user(self, name, password, admin=False, uid=None):
        uid = uid or f"u{len(self.users) + 1}"
        self.users[uid] = {
            "Id": uid,
            "Name": name,
            "Policy": {
                "IsAdministrator": admin,
                "IsDisabled": False,
                "EnableAllFolders": True,
                "EnabledFolders": [],
                "MaxParentalRating": None,
                "BlockUnratedItems": [],
                "AuthenticationProviderId": "default",
            },
        }
        self.passwords[uid] = password
        return uid

    def item(self, iid, path, secs=3600):
        self.items.append({"Id": iid, "Path": path, "RunTimeTicks": secs * TICKS, "Type": "Movie"})

    def _who(self, request):
        auth = request.headers.get("Authorization", "")
        assert auth.startswith('MediaBrowser Client="Kiboto"')
        if 'Token="' not in auth:
            return None
        token = auth.split('Token="', 1)[1].split('"', 1)[0]
        if any(k["AccessToken"] == token for k in self.keys):
            return "key"
        return self.tokens.get(token)

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        params = dict(request.url.params)
        path = request.url.path
        self.calls.append((request.method, path, params, body))
        if path == "/System/Info/Public":
            return httpx.Response(
                200,
                json={
                    "Id": "srv1",
                    "ServerName": "Home",
                    "Version": "10.11.0",
                    "StartupWizardCompleted": self.wizard_done,
                },
            )
        if path == "/Users/AuthenticateByName":
            uid = next((u for u, d in self.users.items() if d["Name"] == body["Username"]), None)
            if not uid or self.passwords[uid] != body["Pw"]:
                return httpx.Response(401)
            token = f"tok{len(self.tokens) + 1}"
            self.tokens[token] = uid
            return httpx.Response(200, json={"AccessToken": token, "User": self.users[uid]})
        who = self._who(request)
        if who is None:
            return httpx.Response(401)
        if path == "/Sessions/Logout":  # anyone signed in ends their own sign-in
            self.tokens = {t: u for t, u in self.tokens.items() if u != who}
            return httpx.Response(204)
        admin = who == "key" or self.users[who]["Policy"]["IsAdministrator"]
        if not admin:
            return httpx.Response(403)
        return self.route(request.method, path, params, body, who)

    def route(self, method, path, params, body, who):
        parts = path.strip("/").split("/")
        if path == "/Auth/Keys" and method == "GET":
            return httpx.Response(200, json={"Items": self.keys})
        if path == "/Auth/Keys" and method == "POST":
            self.keys.append({"AccessToken": f"key{len(self.keys)}", "AppName": params["app"]})
            return httpx.Response(204)
        if parts[:2] == ["Auth", "Keys"] and method == "DELETE":
            self.keys = [k for k in self.keys if k["AccessToken"] != parts[2]]
            return httpx.Response(204)
        if path == "/Users" and method == "GET":
            return httpx.Response(200, json=list(self.users.values()))
        if path == "/Users/New":
            uid = self.add_user(body["Name"], body.get("Password", ""))
            return httpx.Response(200, json=self.users[uid])
        if path == "/Users/Password" and not self.old_routes:
            self.passwords[params["userId"]] = body["NewPw"]
            return httpx.Response(204)
        if parts[0] == "Users" and len(parts) == 3 and parts[2] == "Password" and parts[1] in self.users:
            self.passwords[parts[1]] = body["NewPw"]
            return httpx.Response(204)
        if parts[0] == "Users" and len(parts) == 3 and parts[2] == "Policy":
            self.users[parts[1]]["Policy"] = body
            return httpx.Response(204)
        if parts[0] == "Users" and len(parts) == 2 and method == "GET":
            found = self.users.get(parts[1])
            return httpx.Response(200, json=found) if found else httpx.Response(404)
        if path == "/Library/VirtualFolders":
            return httpx.Response(200, json=self.folders)
        if path == "/Plugins":
            return httpx.Response(200, json=self.plugins)
        if path == "/Packages":
            return httpx.Response(200, json=self.packages) if self.packages is not None else httpx.Response(500)
        if parts[:2] == ["Packages", "Installed"] and method == "POST":
            self.plugins.append({"Name": parts[2], "Id": params["assemblyGuid"], "Status": "Restart"})
            return httpx.Response(204)
        if path == "/sso/OID/Add/kiboto":
            self.sso = body
            return httpx.Response(204)
        if path == "/Items":
            return self.list_items(params)
        if parts[0] == "UserItems" and parts[2] == "UserData" and not self.old_routes:
            return self.set_data(params["userId"], parts[1], body)
        if parts[0] == "Users" and len(parts) == 5 and parts[4] == "UserData":
            return self.set_data(parts[1], parts[3], body)
        return httpx.Response(404)

    def list_items(self, params):
        uid, start, limit = params["userId"], int(params["StartIndex"]), int(params["Limit"])
        assert params["Fields"] == "Path" and params["EnableUserData"] == "true"
        page = [
            {**it, "UserData": self.data.get((uid, it["Id"]), {"PlaybackPositionTicks": 0, "Played": False})}
            for it in self.items[start : start + limit]
        ]
        return httpx.Response(200, json={"Items": page, "TotalRecordCount": len(self.items)})

    def set_data(self, uid, iid, body):
        self.data[(uid, iid)] = dict(body)
        return httpx.Response(200, json=body)

    def played(self, uid, iid, secs=0.0, done=False, at="2027-01-15T08:00:00.1234567Z"):
        self.data[(uid, iid)] = {"PlaybackPositionTicks": int(secs * TICKS), "Played": done, "LastPlayedDate": at}

    def writes(self):
        return [(p, b) for m, p, _q, b in self.calls if m == "POST" and "UserData" in p]


def _box(media: str, state="running"):
    return {
        "Id": "j1",
        "Names": ["/jellyfin"],
        "Image": "jellyfin/jellyfin:latest",
        "State": state,
        "HostConfig": {"NetworkMode": "bridge"},
        "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "192.0.2.30", "Gateway": "192.0.2.1"}}},
        "Ports": [{"PrivatePort": 8096, "PublicPort": 8096, "Type": "tcp"}],
        "Mounts": [
            {"Type": "bind", "Source": "/mnt/user/appdata/jellyfin/config", "Destination": "/config", "RW": True},
            {"Type": "bind", "Source": media, "Destination": "/shares/Media", "RW": False},
            {"Type": "bind", "Source": "/mnt/user/homes", "Destination": "/shares/Homes", "RW": False},
        ],
    }


PEOPLE = {
    "sam": {"id": "1", "username": "sam", "display_name": "Sam", "role_id": "admin", "status": "active"},
    "alex": {"id": "2", "username": "alex", "display_name": "Alex", "role_id": "share_user", "status": "active"},
    "ana": {"id": "3", "username": "ana", "display_name": "Ana", "role_id": "kid", "status": "active"},
    "gus": {"id": "4", "username": "gus", "display_name": "Guest", "role_id": "guest", "status": "active"},
    "den": {"id": "5", "username": "den", "display_name": "Den", "role_id": "share_user", "status": "active"},
}


@pytest.fixture
def jf(monkeypatch, tmp_path):
    """A fake Jellyfin in a container Docker lists; Kiboto runs on the machine itself. Everyone may
    open Media; only Sam their own home; every drive is awake unless a test says otherwise."""
    from backend import config, docker_client
    from backend.services import path_access, video_library, video_ratings

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    media = tmp_path / "Media"
    (media / "Films").mkdir(parents=True)
    fake = FakeJellyfin()
    state = {"fake": fake, "listed": [{"Id": "x1", "Image": "nginx:latest", "State": "running"}, _box(str(media))]}
    state.update(media=media, asleep=set(), limits={}, unreadable=set(), people=dict(PEOPLE))

    def docker(method, path, body=None, **_kw):
        assert (method, path) == ("GET", "/containers/json?all=1")
        return 200, state["listed"]

    def checker(principal, write=False):
        name = principal.username
        return lambda p: p not in state["unreadable"] and (str(media) in p or f"/homes/{name}" in p)

    monkeypatch.setattr(docker_client, "docker_request", docker)
    monkeypatch.setattr(jellyfin_tv, "TRANSPORT", httpx.MockTransport(lambda r: state["fake"].handler(r)))
    monkeypatch.setattr(jellyfin_tv, "_me", lambda: None)
    monkeypatch.setattr(jellyfin_tv, "_nas_address", lambda: "192.0.2.10")
    monkeypatch.setattr(jellyfin_tv, "_users", lambda: state["people"])
    monkeypatch.setattr(jellyfin_tv, "principal_of", lambda u: types.SimpleNamespace(username=u["username"]))
    monkeypatch.setattr(jellyfin_tv, "_audit", lambda *a, **k: state.setdefault("audit", []).append(a))
    monkeypatch.setattr(path_access, "indexed_path_checker", checker)
    monkeypatch.setattr(video_library, "asleep", lambda folder: any(folder.startswith(s) for s in state["asleep"]))
    monkeypatch.setattr(video_ratings, "limit_for", lambda name: state["limits"].get(name))
    monkeypatch.setattr(video_ratings, "path_check", lambda name: None)
    return state


def _connect(jf):
    return jellyfin_tv.connect("root", ADMIN_PW, "sam")


# --- connecting ------------------------------------------------------------------------------------


def test_connect_makes_kibotos_own_key_and_forgets_the_password(jf, tmp_path, caplog):
    fake = jf["fake"]
    before = jellyfin_tv.status()
    assert before["installed"] and before["running"] and not before["connected"]
    assert before["address"] == "http://192.0.2.10:8096"
    with caplog.at_level(logging.DEBUG):
        after = _connect(jf)
    assert after["connected"] and after["version"] == "10.11.0" and after["problem"] == ""
    key = jellyfin_tv._key()
    assert key and [k["AppName"] for k in fake.keys] == ["Seerr", "Kiboto"] and fake.keys[-1]["AccessToken"] == key
    kept = (tmp_path / "jellyfin_tv.json").read_text()
    assert key not in kept and ADMIN_PW not in kept and json.loads(kept)["server_id"] == "srv1"
    assert key not in caplog.text and ADMIN_PW not in caplog.text
    assert fake.tokens == {}  # the administrator's sign-in was ended
    assert jf["audit"][0][0] == "videos.tv.connect"


def test_connect_is_refused_for_a_wrong_password_a_non_administrator_and_an_unfinished_jellyfin(jf):
    with pytest.raises(jellyfin_tv.Refused, match="name and password"):
        jellyfin_tv.connect("root", "wrong", "sam")
    with pytest.raises(jellyfin_tv.Refused, match="not an administrator"):
        jellyfin_tv.connect("den", "dens pw", "sam")
    assert jf["fake"].tokens == {}  # the non-administrator's sign-in was ended too
    with pytest.raises(ValueError):
        jellyfin_tv.connect(" ", "x")
    jf["fake"].wizard_done = False
    with pytest.raises(jellyfin_tv.JellyfinError, match="first steps"):
        _connect(jf)
    assert not jellyfin_tv.connected()


def test_a_stopped_or_missing_jellyfin_is_said(jf, monkeypatch):
    from backend import docker_client

    jf["listed"] = [_box(str(jf["media"]), state="exited")]
    st = jellyfin_tv.status()
    assert st["installed"] and not st["running"]
    with pytest.raises(jellyfin_tv.JellyfinError, match="not running"):
        _connect(jf)
    jf["listed"] = []
    assert jellyfin_tv.status()["installed"] is False

    def down(*a, **k):
        raise RuntimeError("socket")

    monkeypatch.setattr(docker_client, "docker_request", down)
    assert "Docker does not answer" in jellyfin_tv.status()["problem"]


def test_a_key_taken_back_in_jellyfin_asks_to_connect_again(jf):
    _connect(jf)
    jf["fake"].keys = []
    assert "Connect again" in jellyfin_tv.status()["problem"]


def test_disconnect_takes_kibotos_key_back_and_keeps_the_accounts(jf):
    _connect(jf)
    jellyfin_tv.set_own("alex", "share_user", True)
    users = dict(jf["fake"].users)
    after = jellyfin_tv.disconnect("sam")
    assert not after["connected"] and [k["AppName"] for k in jf["fake"].keys] == ["Seerr"]
    assert jf["fake"].users == users and jellyfin_tv._key() == ""


def test_a_sealed_key_that_cannot_be_opened_reads_as_none(jf, tmp_path):
    (tmp_path / "jellyfin_tv.json").write_text(json.dumps({"key": "enc2:broken"}))
    assert jellyfin_tv._key() == ""
    with pytest.raises(jellyfin_tv.Refused):
        jellyfin_tv.signed_in()


# --- people ------------------------------------------------------------------------------------------


def _account(fake, name):
    return next(u for u in fake.users.values() if u["Name"] == name)


def test_an_adult_who_turns_it_on_gets_an_account_with_the_libraries_they_may_open(jf):
    _connect(jf)
    rec = jellyfin_tv.set_own("alex", "share_user", True)
    acc = _account(jf["fake"], "alex")
    assert rec["made"] is True and rec["jf_id"] == acc["Id"]
    pol = acc["Policy"]
    assert pol["EnableAllFolders"] is False and pol["EnabledFolders"] == ["lib-films"]
    assert pol["MaxParentalRating"] is None and pol["IsAdministrator"] is False
    assert pol["AuthenticationProviderId"] == "default"  # the rest of Jellyfin's policy is kept
    new = next(b for m, p, _q, b in jf["fake"].calls if p == "/Users/New")
    assert len(new["Password"]) >= 24 and new["Password"] not in json.dumps(jellyfin_tv.settings())
    # Sam (an administrator here) may open their own home too
    jellyfin_tv.set_own("sam", "admin", True)
    assert _account(jf["fake"], "sam")["Policy"]["EnabledFolders"] == ["lib-films", "lib-sam"]
    mine = jellyfin_tv.mine("alex", "share_user")
    assert mine["on"] and mine["linked"] and mine["address"] == "http://192.0.2.10:8096"


def test_a_same_named_account_is_linked_and_a_jellyfin_administrator_is_never_changed(jf):
    _connect(jf)
    rec = jellyfin_tv.set_own("den", "share_user", True)
    assert rec["made"] is False and rec["jf_id"] == "u2"
    assert jf["fake"].users["u2"]["Policy"]["EnabledFolders"] == ["lib-films"]
    jf["fake"].add_user("sam", "x", admin=True, uid="u9")
    jellyfin_tv.set_own("sam", "admin", True)
    assert jf["fake"].users["u9"]["Policy"]["EnableAllFolders"] is True
    with pytest.raises(PermissionError, match="administrator"):
        jellyfin_tv.set_password("sam", "a long password")


def test_kids_only_by_an_adult_with_the_age_limit_and_guests_never(jf):
    _connect(jf)
    with pytest.raises(PermissionError):
        jellyfin_tv.set_own("ana", "kid", True)
    with pytest.raises(PermissionError):
        jellyfin_tv.set_own("gus", "guest", True)
    assert jellyfin_tv.mine("ana", "kid")["kid_waits"] is True
    jf["limits"]["ana"] = {"country": "US", "max_age": 13, "unrated": False}
    jellyfin_tv.set_kid("ana", True, "alex")
    pol = _account(jf["fake"], "ana")["Policy"]
    assert pol["MaxParentalRating"] == 13 and pol["BlockUnratedItems"] == jellyfin_tv.UNRATED_BLOCKED
    assert jellyfin_tv.person("ana")["by"] == "alex"
    assert ("videos.tv.kid", "alex", {"kid": "ana", "on": True}) in jf["audit"]
    with pytest.raises(KeyError):
        jellyfin_tv.set_kid("alex", True, "sam")  # an adult is not a kid
    rows = jellyfin_tv.people_rows(jf["people"], kids_only=True)
    assert rows == [{"username": "ana", "display_name": "Ana", "kid": True, "on": True, "linked": True}]
    every = {r["username"] for r in jellyfin_tv.people_rows(jf["people"], kids_only=False)}
    assert every == {"sam", "alex", "ana", "den"}  # never a guest


def test_turning_it_off_turns_off_the_account_kiboto_made_and_never_deletes_it(jf):
    _connect(jf)
    jellyfin_tv.set_own("alex", "share_user", True)
    jellyfin_tv.set_own("den", "share_user", True)
    jellyfin_tv.set_own("alex", "share_user", False)
    jellyfin_tv.set_own("den", "share_user", False)
    assert _account(jf["fake"], "alex")["Policy"]["IsDisabled"] is True
    assert _account(jf["fake"], "den")["Policy"]["IsDisabled"] is False  # not Kiboto's: left as it was
    assert not any(m == "DELETE" and p.startswith("/Users") for m, p, _q, _b in jf["fake"].calls)
    jellyfin_tv.set_own("alex", "share_user", True)  # on again: the same account, turned on
    assert _account(jf["fake"], "alex")["Policy"]["IsDisabled"] is False
    assert len([u for u in jf["fake"].users.values() if u["Name"] == "alex"]) == 1
    # a person no longer active: their account is turned off in the next round
    jf["people"]["alex"] = {**jf["people"]["alex"], "status": "disabled"}
    assert jellyfin_tv.keep_everyone() == []
    assert _account(jf["fake"], "alex")["Policy"]["IsDisabled"] is True


def test_turning_it_on_before_connecting_waits_for_the_connection(jf):
    jellyfin_tv.set_own("alex", "share_user", True)
    assert jellyfin_tv.person("alex") == {"on": True, "by": ""}
    _connect(jf)
    assert jellyfin_tv.keep_everyone() == ["alex"]
    assert _account(jf["fake"], "alex")["Policy"]["EnabledFolders"] == ["lib-films"]


def test_the_person_sets_their_own_jellyfin_password_which_kiboto_never_keeps(jf, tmp_path, caplog):
    _connect(jf)
    with pytest.raises(PermissionError):
        jellyfin_tv.set_password("alex", "a long password")
    jellyfin_tv.set_own("alex", "share_user", True)
    with pytest.raises(ValueError, match="at least 8"):
        jellyfin_tv.set_password("alex", "short")
    with caplog.at_level(logging.DEBUG):
        jellyfin_tv.set_password("alex", "my tv password")
    uid = jellyfin_tv.person("alex")["jf_id"]
    assert jf["fake"].passwords[uid] == "my tv password"
    assert "my tv password" not in (tmp_path / "jellyfin_tv.json").read_text()
    assert "my tv password" not in caplog.text


def test_an_older_jellyfin_takes_the_password_and_watch_state_on_its_older_routes(jf):
    jf["fake"].old_routes = True
    _connect(jf)
    jellyfin_tv.set_own("alex", "share_user", True)
    jellyfin_tv.set_password("alex", "my tv password")
    assert jf["fake"].passwords[jellyfin_tv.person("alex")["jf_id"]] == "my tv password"


def test_kibotos_sign_in_goes_into_jellyfins_sso_plugin_only_when_it_is_there(jf, monkeypatch):
    from backend.services import family_signin

    _connect(jf)
    with pytest.raises(jellyfin_tv.JellyfinError, match="not installed"):
        jellyfin_tv.wire_signin("sam")
    jf["fake"].plugins = [{"Name": "SSO Authentication", "Id": "505ce9d1"}]
    monkeypatch.setattr(family_signin, "config", lambda: {"enabled": False})
    with pytest.raises(jellyfin_tv.JellyfinError, match="family sign-in"):
        jellyfin_tv.wire_signin("sam")
    monkeypatch.setattr(family_signin, "config", lambda: {"enabled": True})
    creds = {"issuer": "https://nas.example.com:11411", "client_id": "cid", "client_secret": "csecret"}
    monkeypatch.setattr(family_signin, "connect_app", lambda key, actor="": creds if key == "jellyfin" else None)
    st = jellyfin_tv.wire_signin("sam")
    assert st["signin"] and st["sso_plugin"]
    sso = jf["fake"].sso
    assert (sso["OidEndpoint"], sso["OidClientId"], sso["OidSecret"]) == (
        "https://nas.example.com:11411",
        "cid",
        "csecret",
    )
    assert sso["EnableAuthorization"] is False  # the plugin changes nobody's rights
    assert "csecret" not in json.dumps(jellyfin_tv.settings())

    def refused(key, actor=""):
        raise family_signin.SignInError("needs its HTTPS address first")

    monkeypatch.setattr(family_signin, "connect_app", refused)
    with pytest.raises(jellyfin_tv.JellyfinError, match="HTTPS"):
        jellyfin_tv.wire_signin("sam")


def test_paths_inside_jellyfin_are_read_as_they_are_on_the_nas():
    box = {
        "Mounts": [
            {"Type": "bind", "Source": "/mnt/user/Media", "Destination": "/shares/Media"},
            {"Type": "bind", "Source": "/mnt/user/Media/Films", "Destination": "/shares/Media/Films"},
            {"Type": "volume", "Source": "/var/lib/docker/v", "Destination": "/cache"},
        ]
    }
    table = jellyfin_tv.mounts(box)
    assert jellyfin_tv.to_nas("/shares/Media/Films/a.mkv", table) == "/mnt/user/Media/Films/a.mkv"
    assert jellyfin_tv.to_nas("/shares/Media", table) == "/mnt/user/Media"
    assert jellyfin_tv.to_nas("/shares/MediaX/a.mkv", table) == ""
    assert jellyfin_tv.to_nas("/cache/a.mkv", table) == ""
    assert jellyfin_tv.published({"HostConfig": {"NetworkMode": "host"}}) == 8096
    assert jellyfin_tv._when("2027-01-15T08:00:00.1234567Z") == pytest.approx(1_800_000_000.123456)
    assert jellyfin_tv._when("0001-01-01T00:00:00Z") == 0.0 and jellyfin_tv._when("junk") == 0.0


# --- watch state -------------------------------------------------------------------------------------


@pytest.fixture
def films(jf):
    """Alex uses Jellyfin on the TV; three films both see."""
    media = jf["media"]
    for name in ("a.mkv", "b.mkv", "c.mkv"):
        (media / "Films" / name).write_bytes(os.urandom(2048))
    fake = jf["fake"]
    for n, name in enumerate(("a.mkv", "b.mkv", "c.mkv")):
        fake.item(f"i{n}", f"/shares/Media/Films/{name}")
    fake.item("i9", "/config/inside.mkv")  # not on the NAS's shared folders: never matched
    _connect(jf)
    jellyfin_tv.set_own("alex", "share_user", True)
    jf["uid"] = jellyfin_tv.person("alex")["jf_id"]
    jf["path"] = lambda name: str(media / "Films" / name)
    return jf


def test_a_place_in_kiboto_goes_to_jellyfin_and_back_nothing_more(films):
    fake, path, uid = films["fake"], films["path"], films["uid"]
    watch_progress.put("alex", path("a.mkv"), 1200.0, 3600.0)
    watch_progress.mark("alex", [path("b.mkv")], "watched")
    got = jellyfin_watch.sync_all(NOW)
    assert got == {"people": 1, "to_kiboto": 0, "to_jellyfin": 2, "waiting": 0}
    assert fake.data[(uid, "i0")]["PlaybackPositionTicks"] == 1200 * TICKS and fake.data[(uid, "i0")]["Played"] is False
    assert fake.data[(uid, "i1")]["Played"] is True and "LastPlayedDate" in fake.data[(uid, "i1")]
    assert (uid, "i2") not in fake.data  # never played on either side
    assert set(jellyfin_watch.agreed("alex")) == {path("a.mkv"), path("b.mkv")}
    writes = len(fake.writes())
    assert jellyfin_watch.sync_all(NOW + 300)["to_jellyfin"] == 0 and len(fake.writes()) == writes


def test_jellyfin_played_and_a_place_come_to_kiboto(films):
    fake, path, uid = films["fake"], films["path"], films["uid"]
    fake.played(uid, "i0", secs=600)
    fake.played(uid, "i1", done=True)
    got = jellyfin_watch.sync_all(NOW)
    assert got["to_kiboto"] == 2 and got["to_jellyfin"] == 0
    ours = jellyfin_watch.kiboto_states("alex")
    assert ours[path("a.mkv")]["position"] == pytest.approx(600) and not ours[path("a.mkv")]["finished"]
    assert ours[path("b.mkv")]["finished"] is True
    # marked not played in Jellyfin later (it keeps no time for that): Kiboto follows
    fake.data[(uid, "i1")] = {"PlaybackPositionTicks": 0, "Played": False}
    assert jellyfin_watch.sync_all(NOW + 300)["to_kiboto"] == 1
    assert jellyfin_watch.kiboto_states("alex")[path("b.mkv")]["finished"] is False


def test_when_both_changed_the_newest_change_wins(films, monkeypatch):
    fake, path, uid = films["fake"], films["path"], films["uid"]
    watch_progress.put("alex", path("a.mkv"), 100.0, 3600.0)
    watch_progress.put("alex", path("b.mkv"), 100.0, 3600.0)
    jellyfin_watch.sync_all(NOW)
    # a: the TV is newer; b: Kiboto is newer
    monkeypatch.setattr(watch_progress.time, "time", lambda: 1_799_000_000.0)
    watch_progress.put("alex", path("a.mkv"), 300.0, 3600.0)
    monkeypatch.setattr(watch_progress.time, "time", lambda: 1_800_100_000.0)
    watch_progress.put("alex", path("b.mkv"), 900.0, 3600.0)
    fake.played(uid, "i0", secs=2000, at="2027-01-15T08:00:00Z")  # 1_800_000_000
    fake.played(uid, "i1", secs=50, at="2027-01-15T08:00:00Z")
    got = jellyfin_watch.sync_all(NOW + 300)
    assert (got["to_kiboto"], got["to_jellyfin"]) == (1, 1)
    assert jellyfin_watch.kiboto_states("alex")[path("a.mkv")]["position"] == pytest.approx(2000)
    assert fake.data[(uid, "i1")]["PlaybackPositionTicks"] == 900 * TICKS


def test_a_sleeping_drive_is_never_woken_its_videos_wait(films, monkeypatch):
    fake, path, uid = films["fake"], films["path"], films["uid"]
    fake.played(uid, "i0", secs=600)
    films["asleep"].add(str(films["media"]))
    opened = []
    real = watch_progress.fingerprint
    monkeypatch.setattr(watch_progress, "fingerprint", lambda p: opened.append(p) or real(p))
    got = jellyfin_watch.sync_all(NOW)
    assert got["waiting"] == 1 and got["to_kiboto"] == 0 and opened == []
    assert jellyfin_watch.agreed("alex") == {}
    films["asleep"].clear()
    assert jellyfin_watch.sync_all(NOW + 300)["to_kiboto"] == 1 and opened == [path("a.mkv")]


def test_only_videos_the_person_may_open_and_watch_are_touched(films, monkeypatch):
    from backend.services import video_ratings

    fake, path, uid = films["fake"], films["path"], films["uid"]
    fake.played(uid, "i0", done=True)
    fake.played(uid, "i1", done=True)
    films["unreadable"].add(path("a.mkv"))
    monkeypatch.setattr(video_ratings, "path_check", lambda name: lambda p: not p.endswith("b.mkv"))
    got = jellyfin_watch.sync_all(NOW)
    assert got["to_kiboto"] == 0 and jellyfin_watch.kiboto_states("alex") == {}


def test_a_jellyfin_that_stops_answering_waits_for_the_next_round(films, monkeypatch):
    watch_progress.put("alex", films["path"]("a.mkv"), 1200.0, 3600.0)

    def down(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(jellyfin_tv, "TRANSPORT", httpx.MockTransport(down))
    assert jellyfin_watch.sync_all(NOW) == {"people": 0, "to_kiboto": 0, "to_jellyfin": 0, "waiting": 0}
    assert jellyfin_watch.agreed("alex") == {}


def test_a_write_jellyfin_refuses_waits_and_is_tried_again(films, monkeypatch):
    fake = films["fake"]
    watch_progress.put("alex", films["path"]("a.mkv"), 1200.0, 3600.0)
    real = fake.route

    def no_userdata(method, path, params, body, who):
        return httpx.Response(500) if "UserData" in path else real(method, path, params, body, who)

    monkeypatch.setattr(fake, "route", no_userdata)
    assert jellyfin_watch.sync_all(NOW)["waiting"] == 1 and jellyfin_watch.agreed("alex") == {}
    monkeypatch.setattr(fake, "route", real)
    assert jellyfin_watch.sync_all(NOW + 300)["to_jellyfin"] == 1


def test_nothing_runs_while_kiboto_is_not_connected(jf):
    assert jellyfin_watch.due(NOW) is False
    assert jellyfin_watch.sync_all(NOW)["people"] == 0
    assert jf["fake"].calls == []


def test_the_sync_comes_round_every_few_minutes(films, monkeypatch):
    monkeypatch.setattr(jellyfin_watch, "_LAST", {"at": 0.0})
    assert jellyfin_watch.due(NOW) is True
    assert jellyfin_watch.due(NOW + 60) is False
    assert jellyfin_watch.due(NOW + jellyfin_watch.SYNC_EVERY_S) is True


def test_a_minute_after_a_video_stops_its_place_goes_to_jellyfin(films, monkeypatch):
    started: list = []

    class Timer:
        def __init__(self, secs, fn, args=()):
            self.secs, self.fn, self.args, self.cancelled = secs, fn, args, False
            started.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(jellyfin_watch.threading, "Timer", Timer)
    jellyfin_watch.soon("den")  # not using it: nothing
    jellyfin_watch.soon("Alex")
    jellyfin_watch.soon("alex")  # a newer place starts the minute again
    assert len(started) == 2 and started[0].cancelled and not started[1].cancelled
    assert started[1].secs == jellyfin_watch.AFTER_STOP_S
    watch_progress.put("alex", films["path"]("c.mkv"), 1500.0, 3600.0)
    started[1].fn(*started[1].args)
    assert films["fake"].data[(films["uid"], "i2")]["PlaybackPositionTicks"] == 1500 * TICKS


def test_the_decision_rules():
    e = dict(jellyfin_watch.EMPTY)
    k = {"position": 100.0, "finished": False, "at": 10.0, "duration": 0}
    j = {"position": 300.0, "finished": False, "at": 20.0, "duration": 0}
    assert jellyfin_watch.decide(k, e, None, NOW) == "to_jellyfin"  # only Kiboto has one
    assert jellyfin_watch.decide(e, j, None, NOW) == "to_kiboto"
    assert jellyfin_watch.decide(k, j, None, NOW) == "to_kiboto"  # both: the newer
    assert jellyfin_watch.decide(k, {**j, "at": 0.0}, k, NOW) == "to_kiboto"  # only Jellyfin changed
    assert jellyfin_watch.decide({**k, "at": NOW + 1}, {**j, "at": 0.0}, e, NOW) == "to_jellyfin"
    assert jellyfin_watch.decide(k, {**k, "position": 101.0}, None, NOW) == "agree"
    assert jellyfin_watch.decide(k, k, k, NOW) == "keep"


# --- the install offers Videos' folders, read only ---------------------------------------------------


def test_jellyfins_install_offers_the_videos_folders_and_music_read_only(monkeypatch, tmp_path):
    from backend import config
    from backend.services import app_catalog, apps_new_place, media_folders, video_sources
    from backend.services.catalog_templates import CURATED_APP_CATALOG

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    have = {n: f"/mnt/user/{n}" for n in ("Media", "Films", "Music", "Downloads", "Photos", "Docs")}
    monkeypatch.setattr(app_catalog, "media_library_bind", lambda app: None)
    watched = ["/mnt/user/Films/Kids", "/mnt/user/Photos/Phone", "/mnt/user/Docs"]
    monkeypatch.setattr(video_sources, "kib_config", lambda: {"watched_paths": watched})
    media_folders.set_apps("/mnt/user/Photos/Phone", "photos")
    jellyfin = next(e for e in CURATED_APP_CATALOG if e["id"] == "jellyfin")
    got = {o["name"]: o["read_only"] for o in apps_new_place.offers_for(jellyfin, have)}
    # Media (ro) and Downloads (rw) as for every app; Films and Docs hold Videos folders, Music: read only
    assert got == {"Media": True, "Downloads": False, "Films": True, "Docs": True, "Music": True}
    other = next(e for e in CURATED_APP_CATALOG if e["id"] == "urbackup")
    assert {o["name"] for o in apps_new_place.offers_for(other, have)} == {"Media", "Downloads"}


# --- the routes --------------------------------------------------------------------------------------


def test_the_routes(client, auth_headers, jf, monkeypatch):
    r = client.get("/api/videos/tv", headers=auth_headers)
    assert r.status_code == 200 and r.json()["admin"] is True and r.json()["installed"] is True
    r = client.post("/api/videos/tv/connect", headers=auth_headers, json={"name": "root", "password": "wrong"})
    assert r.status_code == 400
    r = client.post("/api/videos/tv/connect", headers=auth_headers, json={"name": "root", "password": ADMIN_PW})
    assert r.status_code == 200 and r.json()["connected"] is True
    assert ADMIN_PW not in r.text and jellyfin_tv._key() not in r.text
    me = client.get("/api/videos/tv/me", headers=auth_headers).json()
    assert me["connected"] is True and me["on"] is False
    r = client.post("/api/videos/tv/me/password", headers=auth_headers, json={"password": "my tv password"})
    assert r.status_code == 403
    r = client.put("/api/videos/tv/kids/nobody", headers=auth_headers, json={"on": True})
    assert r.status_code == 404
    r = client.post("/api/videos/tv/sync", headers=auth_headers)
    assert r.status_code == 200 and r.json()["people"] == 0
    r = client.post("/api/videos/tv/signin", headers=auth_headers)
    assert r.status_code == 409 and "plugin" in r.text
    r = client.post("/api/videos/tv/signin/plugin", headers=auth_headers)
    assert r.status_code == 409 and "official plugin repository" in r.text
    jf["fake"].packages = [_sso_package(OFFICIAL)]
    assert client.get("/api/videos/tv", headers=auth_headers).json()["sso_offered"] is True
    r = client.post("/api/videos/tv/signin/plugin", headers=auth_headers)
    assert r.status_code == 200 and r.json()["sso_restart"] is True and r.json()["sso_plugin"] is False
    r = client.post("/api/videos/tv/disconnect", headers=auth_headers)
    assert r.status_code == 200 and r.json()["connected"] is False

    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": "kidtv", "display_name": "Kid", "password": "P@ssword123!", "role_id": "kid"},
    )
    assert made.status_code == 200, made.text
    kid = client.post("/api/auth/login", json={"username": "kidtv", "password": "P@ssword123!"}).json()["token"]
    as_kid = {"Authorization": f"Bearer {kid}"}
    assert client.get("/api/videos/tv", headers=as_kid).status_code == 403
    assert client.post("/api/videos/tv/signin/plugin", headers=as_kid).status_code == 403
    assert client.post("/api/videos/tv/connect", headers=as_kid, json={"name": "a", "password": "b"}).status_code == 403
    assert client.put("/api/videos/tv/me", headers=as_kid, json={"on": True}).status_code == 403
    assert client.get("/api/videos/tv/me", headers=as_kid).json()["kid_waits"] is True


def test_the_real_helpers_read_the_people_their_rights_and_the_log(client, auth_headers, monkeypatch):
    """The fixture stands in for these: here they read the real users database and security log."""
    from backend.hardware import network
    from backend.users_db import log_security_event

    people = REAL_USERS()
    admin = people["admin"]
    who = REAL_PRINCIPAL(admin)
    assert who.username == "admin" and who.role_id == admin["role_id"] and who.scopes
    nobody = REAL_PRINCIPAL({"username": "x", "role_id": "no-such-role"})
    assert nobody.scopes == [] and nobody.user_id == ""

    REAL_AUDIT("videos.tv.connect", admin["username"], {"server": "s1"})

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("backend.users_db.log_security_event", broken)
    REAL_AUDIT("videos.tv.connect", "", {})  # a log that can't be written never stops the change
    monkeypatch.setattr("backend.users_db.log_security_event", log_security_event)

    monkeypatch.setattr(network, "read_ip", lambda: "192.0.2.10")
    assert REAL_ADDRESS() == "192.0.2.10"
    monkeypatch.setattr(network, "read_ip", lambda: None)
    assert REAL_ADDRESS() == ""


# --- mkt-r: the sign-in plugin, from Jellyfin's official repository on an administrator's click -----

OFFICIAL = "https://repo.jellyfin.org/files/plugin/manifest.json"
SSO_GUID = "505ce9d1-d916-42fa-86ca-673ef241d7df"


def _sso_package(*repos):
    versions = [{"version": f"4.0.0.{i}", "repositoryUrl": r, "repositoryName": "x"} for i, r in enumerate(repos)]
    return {"name": "SSO Authentication", "guid": SSO_GUID, "versions": versions}


def _installs(fake):
    return [c for c in fake.calls if c[0] == "POST" and c[1].startswith("/Packages/Installed/")]


def test_the_sign_in_plugin_is_offered_only_from_jellyfins_official_repository(jf):
    _connect(jf)
    fake = jf["fake"]
    assert jellyfin_tv.status()["sso_offered"] is False  # the repositories offer none
    for repo in (
        "https://raw.githubusercontent.com/9p4/jellyfin-plugin-sso/manifest-release/manifest.json",
        "http://repo.jellyfin.org/files/plugin/manifest.json",
        "https://repo.jellyfin.org.example.com/manifest.json",
    ):
        fake.packages = [_sso_package(repo), {"name": "Lessons", "guid": "g2", "versions": [{"version": "1"}]}]
        assert jellyfin_tv.status()["sso_offered"] is False, repo
        with pytest.raises(jellyfin_tv.JellyfinError, match="official plugin repository has no SSO plugin"):
            jellyfin_tv.install_sso("sam")
    assert _installs(fake) == []
    fake.packages = None  # Jellyfin's package list fails: the section still shows
    st = jellyfin_tv.status()
    assert st["sso_offered"] is False and st["problem"] == ""
    fake.packages = [_sso_package("https://example.com/m.json", OFFICIAL)]
    assert jellyfin_tv.official_sso(jellyfin_tv.signed_in()[0])["repo"] == OFFICIAL
    assert jellyfin_tv.status(plugins=False)["sso_offered"] is False  # asked for administrators only
    assert jellyfin_tv.status()["sso_offered"] is True
    assert _installs(fake) == []  # nothing installs without the click


def test_the_click_installs_it_through_jellyfin_then_the_sign_in_setup_goes_on(jf, monkeypatch):
    from backend.services import family_signin

    _connect(jf)
    fake = jf["fake"]
    fake.packages = [_sso_package(OFFICIAL)]
    st = jellyfin_tv.install_sso("sam")
    ((_m, path, params, _body),) = _installs(fake)
    assert path == "/Packages/Installed/SSO Authentication"  # the name, quoted on the way
    assert params == {"assemblyGuid": SSO_GUID, "version": "4.0.0.0", "repositoryUrl": OFFICIAL}
    assert ("videos.tv.sso_install", "sam", {"plugin": "SSO Authentication", "version": "4.0.0.0"}) in jf["audit"]
    assert st["sso_restart"] and not st["sso_plugin"] and not st["sso_offered"]
    with pytest.raises(jellyfin_tv.JellyfinError, match="already installed"):
        jellyfin_tv.install_sso("sam")
    with pytest.raises(jellyfin_tv.JellyfinError, match="restart"):
        jellyfin_tv.wire_signin("sam")  # it starts when Jellyfin restarts
    fake.plugins[0]["Status"] = "Active"
    monkeypatch.setattr(family_signin, "config", lambda: {"enabled": True})
    creds = {"issuer": "https://nas.example.com:11411", "client_id": "cid", "client_secret": "csecret"}
    monkeypatch.setattr(family_signin, "connect_app", lambda key, actor="": creds)
    st = jellyfin_tv.wire_signin("sam")
    assert st["signin"] and st["sso_plugin"] and not st["sso_restart"]
    assert fake.sso["OidClientId"] == "cid"
