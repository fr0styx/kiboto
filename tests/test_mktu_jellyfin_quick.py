"""mkt-u: sign in on a TV with Kiboto, through Jellyfin's own Quick Connect. A household switch (off by
default) turns Quick Connect on in Jellyfin and keeps one account per person who may watch, with a long
random password kept sealed; a person types the code their TV shows and Kiboto, signed in to Jellyfin
as that person only, approves it with POST /QuickConnect/Authorize. Codes are checked for shape, wrong
ones are limited, approvals are logged, accounts follow people, and turning it off leaves the accounts.
Jellyfin is the mkt-i stand-in (httpx.MockTransport) with Quick Connect added; nothing real is reached."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from backend import rate_limit, secret_box
from backend.services import jellyfin_quick, jellyfin_tv, jellyfin_watch
from tests.test_mkti_jellyfin_tv import ADMIN_PW, FakeJellyfin, jf  # noqa: F401  (jf: the mkt-i fixture)

REAL_LOG = jellyfin_quick._log

PEOPLE = {
    "qcadmin": {"id": "q1", "username": "qcadmin", "display_name": "Sam", "role_id": "superadmin", "status": "active"},
    "qcalex": {"id": "q2", "username": "qcalex", "display_name": "Alex", "role_id": "share_user", "status": "active"},
    "qcana": {"id": "q3", "username": "qcana", "display_name": "Ana", "role_id": "kid", "status": "active"},
    "qcguest": {"id": "q4", "username": "qcguest", "display_name": "Guest", "role_id": "guest", "status": "active"},
    "qcden": {"id": "q5", "username": "qcden", "display_name": "Den", "role_id": "share_user", "status": "active"},
    "qchelp": {"id": "q6", "username": "qchelp", "display_name": "Fixer", "role_id": "helper", "status": "active"},
}


class FakeQuick(FakeJellyfin):
    """The mkt-i stand-in, plus the server configuration, Quick Connect and deleting an account."""

    def __init__(self):
        super().__init__()
        self.config = {"ServerName": "Home", "QuickConnectAvailable": True, "EnableMetrics": False}
        self.pending: dict[str, str | None] = {}  # code -> the account it signed in as
        self.add_user("qcden", "den's own pw")  # an account of the same name, there before

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/QuickConnect/Authorize":
            return super().handler(request)
        params = dict(request.url.params)
        self.calls.append((request.method, request.url.path, params, None))
        who = self._who(request)
        if who is None or who == "key" or not self.config["QuickConnectAvailable"]:
            return httpx.Response(401)
        code = params["code"]
        if code not in self.pending:
            return httpx.Response(404)
        if self.pending[code]:
            return httpx.Response(500)  # already let in
        self.pending[code] = params.get("userId") or who
        return httpx.Response(200, json=True)

    def route(self, method, path, params, body, who):
        if path == "/System/Configuration" and method == "GET":
            return httpx.Response(200, json=self.config)
        if path == "/System/Configuration" and method == "POST":
            self.config = dict(body)
            return httpx.Response(204)
        parts = path.strip("/").split("/")
        if parts[0] == "Users" and len(parts) == 2 and method == "DELETE":
            self.users.pop(parts[1], None)
            return httpx.Response(204)
        return super().route(method, path, params, body, who)

    def uid(self, name):
        return next(u for u, d in self.users.items() if d["Name"] == name)


@pytest.fixture
def qc(jf, monkeypatch):  # noqa: F811
    jf["fake"] = FakeQuick()
    jf["people"] = {k: dict(v) for k, v in PEOPLE.items()}
    monkeypatch.setattr(rate_limit, "_hits", {})
    monkeypatch.setattr(jellyfin_quick, "_log", lambda *a, **k: jf.setdefault("log", []).append(a))
    jellyfin_tv.connect("root", ADMIN_PW, "qcadmin")
    return jf


def _kept(tmp_path):
    return json.loads((tmp_path / "jellyfin_tv.json").read_text())


def _jf(qc, name):
    return qc["fake"].users[jellyfin_tv.person(name)["jf_id"]]


# --- the household switch ----------------------------------------------------------------------------


def test_off_by_default_nothing_changes(qc):
    fake = qc["fake"]
    before = dict(fake.users)
    assert jellyfin_quick.household() == {"quick": False, "quick_left": 0}
    jellyfin_tv.keep_everyone()
    assert fake.users == before  # nobody got an account without turning it on
    assert not any(p == "/System/Configuration" for _m, p, _q, _b in fake.calls)
    assert jellyfin_quick.mine("qcalex") == {"quick": False, "quick_ready": False}
    with pytest.raises(PermissionError, match="administrator turns on"):
        jellyfin_quick.approve("qcalex", "123456")


def test_turning_it_on_turns_quick_connect_on_and_keeps_an_account_per_person(qc, tmp_path, caplog):
    fake = qc["fake"]
    fake.config["QuickConnectAvailable"] = False
    with caplog.at_level(logging.DEBUG):
        jellyfin_quick.set_household(True, "qcadmin")
    assert fake.config["QuickConnectAvailable"] is True and fake.config["EnableMetrics"] is False
    names = {u["Name"] for u in fake.users.values()}
    assert {"qcadmin", "qcalex", "qcden"} <= names
    assert not names & {"qcana", "qcguest", "qchelp"}  # a kid only once an adult turns it on; guests, helpers never
    kept = _kept(tmp_path)
    alex = kept["people"]["qcalex"]
    assert alex["qc"] is True and alex["made"] is True and secret_box.is_sealed(alex["qc_pw"])
    password = secret_box.unseal(alex["qc_pw"])
    assert len(password) >= 32 and fake.passwords[fake.uid("qcalex")] == password
    assert password not in caplog.text and password not in (tmp_path / "jellyfin_tv.json").read_text()
    den = kept["people"]["qcden"]  # there before: linked, its password left as it was
    assert den["made"] is False and not den.get("qc_pw") and fake.passwords[fake.uid("qcden")] == "den's own pw"
    assert _jf(qc, "qcalex")["Policy"]["EnabledFolders"] == ["lib-films"]  # the libraries mkt-i gives
    assert qc["log"][0][:2] == ("videos.tv.quick_on", "qcadmin")
    assert jellyfin_quick.mine("qcalex") == {"quick": True, "quick_ready": True}
    assert jellyfin_quick.mine("qcden") == {"quick": True, "quick_ready": False}

    jellyfin_tv.set_kid("qcana", True, "qcalex")  # an adult turns it on for the kid: kept too
    assert _kept(tmp_path)["people"]["qcana"]["qc_pw"]

    users = json.dumps(fake.users, sort_keys=True)
    jellyfin_quick.set_household(False, "qcadmin")
    assert fake.config["QuickConnectAvailable"] is False  # put back as Kiboto found it
    jellyfin_tv.keep_everyone()
    assert json.dumps(fake.users, sort_keys=True) == users  # the accounts stay, still on
    assert jellyfin_quick.household() == {"quick": False, "quick_left": 3}
    assert jellyfin_quick.mine("qcalex")["quick"] is False
    assert [e[0] for e in qc["log"]][-1] == "videos.tv.quick_off"


def test_quick_connect_already_on_in_jellyfin_is_left_on(qc):
    jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_quick.set_household(False, "qcadmin")
    assert qc["fake"].config["QuickConnectAvailable"] is True
    assert not any(m == "POST" and p == "/System/Configuration" for m, p, _q, _b in qc["fake"].calls)


def test_it_needs_kibotos_connection_and_a_readable_configuration(qc, monkeypatch):
    jellyfin_tv.disconnect("qcadmin")
    with pytest.raises(jellyfin_tv.Refused):
        jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_tv.connect("root", ADMIN_PW, "qcadmin")
    monkeypatch.setattr(FakeQuick, "route", lambda self, *a: httpx.Response(200, json=[]))
    with pytest.raises(jellyfin_tv.JellyfinError, match="settings could not be read"):
        jellyfin_quick.set_household(True, "qcadmin")
    assert not jellyfin_tv.quick_on()


def test_accounts_wait_for_the_next_round_when_jellyfin_stops_answering(qc, monkeypatch):
    def gone():
        raise jellyfin_tv.JellyfinError("Jellyfin does not answer.")

    monkeypatch.setattr(jellyfin_tv, "keep_everyone", gone)
    jellyfin_quick.set_household(True, "qcadmin")
    assert jellyfin_tv.quick_on()


def test_turning_it_off_when_jellyfin_does_not_answer_still_turns_it_off(qc, monkeypatch):
    qc["fake"].config["QuickConnectAvailable"] = False
    jellyfin_quick.set_household(True, "qcadmin")
    qc["listed"] = []  # Jellyfin is gone
    jellyfin_quick.set_household(False, "qcadmin")
    assert not jellyfin_tv.quick_on() and not jellyfin_tv.settings()["quick_was_off"]


def test_who_uses_it_with_the_switch_on(qc):
    jellyfin_quick.set_household(True, "qcadmin")
    people = qc["people"]
    assert jellyfin_tv.wanted("qcalex", people["qcalex"])
    jellyfin_tv.set_own("qcalex", "share_user", False)  # an adult who turns it off keeps it off
    assert not jellyfin_tv.wanted("qcalex", people["qcalex"])
    assert _jf(qc, "qcalex")["Policy"]["IsDisabled"] is True
    assert not jellyfin_tv.wanted("qcana", people["qcana"])
    assert not jellyfin_tv.wanted("qchelp", people["qchelp"])
    with pytest.raises(PermissionError):
        jellyfin_tv.set_own("qchelp", "helper", True)


# --- signing a TV in ---------------------------------------------------------------------------------


def test_a_code_signs_the_tv_in_as_that_person_and_only_them(qc):
    fake = qc["fake"]
    jellyfin_quick.set_household(True, "qcadmin")
    fake.pending["123456"] = None
    jellyfin_quick.approve("qcalex", " 123 456 ")
    assert fake.pending["123456"] == fake.uid("qcalex")
    (call,) = [c for c in fake.calls if c[1] == "/QuickConnect/Authorize"]
    assert call[2] == {"code": "123456"}  # no userId: Jellyfin takes the person from their own sign-in
    assert fake.tokens == {}  # Kiboto's sign-in as the person was ended
    assert qc["log"][-1][:2] == ("videos.tv.quick_code", "qcalex")


def test_codes_are_checked_for_shape_and_wrong_ones_are_limited(qc):
    fake = qc["fake"]
    jellyfin_quick.set_household(True, "qcadmin")
    calls = len(fake.calls)
    for bad in ("12345", "abcdef", "1234567", "", "12 34 5x"):
        with pytest.raises(ValueError, match="6 digits"):
            jellyfin_quick.approve("qcalex", bad)
    assert len(fake.calls) == calls  # Jellyfin is not asked about a code of the wrong shape
    for _ in range(jellyfin_quick.FAILS):
        with pytest.raises(jellyfin_quick.WrongCode):
            jellyfin_quick.approve("qcalex", "654321")
    assert qc["log"][-1][:3] == ("videos.tv.quick_code_wrong", "qcalex", "failure")
    fake.pending["111111"] = None
    with pytest.raises(jellyfin_quick.TooMany) as e:
        jellyfin_quick.approve("qcalex", "111111")
    assert e.value.wait > 0 and fake.pending["111111"] is None
    fake.pending["111111"] = None
    jellyfin_quick.approve("qcadmin", "111111")  # the limit is the person's own
    with pytest.raises(jellyfin_tv.JellyfinError, match="500"):
        jellyfin_quick.approve("qcadmin", "111111")  # already let in: not a second time


def test_an_account_that_was_there_before_needs_the_persons_click(qc, tmp_path):
    fake = qc["fake"]
    jellyfin_quick.set_household(True, "qcadmin")
    fake.pending["222222"] = None
    with pytest.raises(jellyfin_quick.NeedsCodes):
        jellyfin_quick.approve("qcden", "222222")
    jellyfin_quick.use_codes("qcden")
    kept = secret_box.unseal(_kept(tmp_path)["people"]["qcden"]["qc_pw"])
    assert fake.passwords[fake.uid("qcden")] == kept != "den's own pw"
    assert qc["log"][-1][:2] == ("videos.tv.quick_ready", "qcden")
    jellyfin_quick.approve("qcden", "222222")
    assert fake.pending["222222"] == fake.uid("qcden")


def test_a_jellyfin_administrators_account_is_never_changed(qc):
    fake = qc["fake"]
    fake.add_user("qcadmin", "their own", admin=True)
    jellyfin_quick.set_household(True, "qcadmin")
    with pytest.raises(PermissionError, match="administrator's account"):
        jellyfin_quick.use_codes("qcadmin")
    with pytest.raises(PermissionError, match="administrator's account"):
        jellyfin_quick.approve("qcadmin", "333333")
    assert fake.passwords[fake.uid("qcadmin")] == "their own"


def test_a_password_changed_in_jellyfin_is_forgotten_and_not_counted(qc):
    fake = qc["fake"]
    jellyfin_quick.set_household(True, "qcadmin")
    fake.passwords[fake.uid("qcalex")] = "changed in jellyfin"
    with pytest.raises(jellyfin_quick.NeedsCodes, match="changed in Jellyfin"):
        jellyfin_quick.approve("qcalex", "444444")
    assert jellyfin_quick.mine("qcalex")["quick_ready"] is False
    assert rate_limit.waiting("jtv-code-fail:qcalex", 1, 600) == 0


def test_the_persons_own_tv_password_replaces_the_kept_one(qc):
    jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_tv.set_password("qcalex", "my own tv password")
    assert jellyfin_quick.mine("qcalex")["quick_ready"] is False
    with pytest.raises(jellyfin_quick.NeedsCodes):
        jellyfin_quick.approve("qcalex", "555555")


def test_quick_connect_turned_off_in_jellyfin_is_said(qc):
    jellyfin_quick.set_household(True, "qcadmin")
    qc["fake"].config["QuickConnectAvailable"] = False
    with pytest.raises(jellyfin_tv.JellyfinError, match="Quick Connect is off"):
        jellyfin_quick.approve("qcalex", "666666")
    assert qc["fake"].tokens == {}


def test_a_sign_in_as_someone_else_is_refused(qc, monkeypatch):
    fake = qc["fake"]
    jellyfin_quick.set_household(True, "qcadmin")
    alex = fake.uid("qcalex")
    real = FakeQuick.handler

    def other(self, request):
        r = real(self, request)
        if request.url.path == "/Users/AuthenticateByName" and r.status_code == 200:
            return httpx.Response(200, json={**r.json(), "User": {"Id": "someone-else"}})
        return r

    monkeypatch.setattr(FakeQuick, "handler", other)
    fake.pending["777777"] = None
    with pytest.raises(jellyfin_tv.JellyfinError, match="did not sign in"):
        jellyfin_quick.approve("qcalex", "777777")
    assert fake.pending["777777"] is None and alex and fake.tokens == {}  # that sign-in was ended too


def test_a_turned_off_account_or_one_never_turned_on_is_refused(qc):
    jellyfin_quick.set_household(True, "qcadmin")
    with pytest.raises(PermissionError, match="Use on the TV"):
        jellyfin_quick.approve("qcguest", "888888")
    _jf(qc, "qcalex")["Policy"]["IsDisabled"] = True
    with pytest.raises(PermissionError, match="turned off"):
        jellyfin_quick.approve("qcalex", "888888")


def test_a_kept_password_that_cannot_be_opened_reads_as_none(qc, tmp_path):
    jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_tv._set_person("qcalex", {"qc_pw": "enc2:broken"})
    assert jellyfin_quick._kept_password("qcalex") == ""
    with pytest.raises(jellyfin_quick.NeedsCodes):
        jellyfin_quick.approve("qcalex", "999999")


# --- accounts follow people --------------------------------------------------------------------------


def test_a_removed_or_turned_off_persons_account_is_turned_off(qc):
    jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_quick.use_codes("qcden")  # linked, not made: turned off too once Kiboto keeps it
    qc["people"]["qcalex"]["status"] = "disabled"
    del qc["people"]["qcden"]
    jellyfin_tv.keep_everyone()
    assert _jf(qc, "qcalex")["Policy"]["IsDisabled"] is True
    assert _jf(qc, "qcden")["Policy"]["IsDisabled"] is True
    assert jellyfin_tv.person("qcalex")["qc_pw"]  # turned off, may come back
    assert jellyfin_tv.person("qcden")["qc_pw"] == ""  # removed: the kept password goes


def test_the_minute_after_sync_follows_accounts_kept_for_codes(qc, monkeypatch):
    started = []

    class Timer:
        def __init__(self, _s, _fn, args):
            self.args, self.daemon = args, False

        def start(self):
            started.append(self.args)

        def cancel(self):
            pass

    monkeypatch.setattr(jellyfin_watch.threading, "Timer", Timer)
    monkeypatch.setattr(jellyfin_watch, "_timers", {})
    jellyfin_watch.soon("qcalex")
    assert started == []
    jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_watch.soon("qcalex")
    assert started == [("qcalex",)]


def test_an_administrator_removes_the_accounts_only_the_switch_kept(qc):
    fake = qc["fake"]
    jellyfin_tv.set_own("qcadmin", "superadmin", True)  # turned on by themselves: never removed
    jellyfin_quick.set_household(True, "qcadmin")
    with pytest.raises(PermissionError, match="Turn off"):
        jellyfin_quick.remove_left("qcadmin")
    alex = fake.uid("qcalex")
    jellyfin_quick.set_household(False, "qcadmin")
    assert jellyfin_quick.household()["quick_left"] == 2  # qcalex, qcden
    assert jellyfin_quick.remove_left("qcadmin") == 1
    assert alex not in fake.users  # made for the switch: deleted
    assert fake.uid("qcden") and fake.uid("qcadmin")  # there before, or turned on: stays
    assert jellyfin_tv.person("qcden")["jf_id"] == "" and jellyfin_quick.household()["quick_left"] == 0
    assert qc["log"][-1][0] == "videos.tv.quick_removed" and qc["log"][-1][3] == {"accounts": 1}
    assert jellyfin_quick.remove_left("qcadmin") == 0


def test_removing_skips_an_account_already_gone_in_jellyfin(qc):
    fake = qc["fake"]
    jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_quick.set_household(False, "qcadmin")
    fake.users.pop(fake.uid("qcalex"))
    assert jellyfin_quick.remove_left("qcadmin") == 1  # qcadmin's; qcalex's was gone already
    assert jellyfin_tv.person("qcalex")["qc"] is False


def test_removing_stops_when_kiboto_is_refused(qc, monkeypatch):
    jellyfin_quick.set_household(True, "qcadmin")
    jellyfin_quick.set_household(False, "qcadmin")
    qc["fake"].keys = []  # Kiboto's key taken back in Jellyfin
    with pytest.raises(jellyfin_tv.Refused):
        jellyfin_quick.remove_left("qcadmin")


# --- the routes and the log --------------------------------------------------------------------------


def test_the_routes(client, auth_headers, qc, monkeypatch):
    fake = qc["fake"]
    qc["people"]["admin"] = {"id": "a0", "username": "admin", "role_id": "superadmin", "status": "active"}
    st = client.get("/api/videos/tv", headers=auth_headers).json()
    assert st["quick"] is False and st["quick_left"] == 0
    me = client.get("/api/videos/tv/me", headers=auth_headers).json()
    assert me["quick"] is False and me["quick_ready"] is False
    assert client.post("/api/videos/tv/me/quick", headers=auth_headers, json={"code": "123456"}).status_code == 403
    r = client.put("/api/videos/tv/quick", headers=auth_headers, json={"on": True})
    assert r.status_code == 200 and r.json()["quick"] is True
    me = client.get("/api/videos/tv/me", headers=auth_headers).json()
    assert me["quick"] is True and me["quick_ready"] is True and me["on"] is True
    assert client.post("/api/videos/tv/me/quick", headers=auth_headers, json={"code": "12ab"}).status_code == 400
    fake.pending["246810"] = None
    r = client.post("/api/videos/tv/me/quick", headers=auth_headers, json={"code": "246 810"})
    assert r.status_code == 200 and fake.pending["246810"] == fake.uid("admin")
    for _ in range(jellyfin_quick.FAILS):
        assert client.post("/api/videos/tv/me/quick", headers=auth_headers, json={"code": "135791"}).status_code == 400
    r = client.post("/api/videos/tv/me/quick", headers=auth_headers, json={"code": "135791"})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    r = client.post("/api/videos/tv/me/quick/codes", headers=auth_headers)
    assert r.status_code == 200 and r.json()["quick_ready"] is True
    r = client.post("/api/videos/tv/quick/remove", headers=auth_headers)
    assert r.status_code == 403  # only once it is off
    r = client.put("/api/videos/tv/quick", headers=auth_headers, json={"on": False})
    assert r.status_code == 200 and r.json()["quick"] is False and r.json()["quick_left"] >= 1
    r = client.post("/api/videos/tv/quick/remove", headers=auth_headers)
    assert r.status_code == 200 and r.json()["quick_left"] == 0
    jellyfin_tv.disconnect("admin")
    r = client.put("/api/videos/tv/quick", headers=auth_headers, json={"on": True})
    assert r.status_code == 400
    r = client.post("/api/videos/tv/me/quick/codes", headers=auth_headers)
    assert r.status_code == 400


def test_a_code_needs_codes_first_says_so_through_the_route(client, auth_headers, qc):
    qc["people"]["admin"] = {"id": "a0", "username": "admin", "role_id": "superadmin", "status": "active"}
    qc["fake"].add_user("admin", "the admin's own jellyfin pw")
    client.put("/api/videos/tv/quick", headers=auth_headers, json={"on": True})
    r = client.post("/api/videos/tv/me/quick", headers=auth_headers, json={"code": "112233"})
    assert r.status_code == 409 and "Use codes for TVs" in r.json()["detail"]


def test_a_kid_and_a_non_administrator_reach_only_their_own(client, auth_headers, qc):
    made = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": "qcroutekid", "display_name": "Kid", "password": "P@ssword123!", "role_id": "kid"},
    )
    assert made.status_code == 200, made.text
    tok = client.post("/api/auth/login", json={"username": "qcroutekid", "password": "P@ssword123!"}).json()["token"]
    as_kid = {"Authorization": f"Bearer {tok}"}
    assert client.put("/api/videos/tv/quick", headers=as_kid, json={"on": True}).status_code == 403
    assert client.post("/api/videos/tv/quick/remove", headers=as_kid).status_code == 403
    me = client.get("/api/videos/tv/me", headers=as_kid).json()
    assert me["quick"] is False
    assert client.post("/api/videos/tv/me/quick", headers=as_kid, json={"code": "123456"}).status_code == 403


def test_the_real_log_writes_the_security_log_and_never_stops_the_change(client, monkeypatch):
    from backend.users_db import log_security_event

    REAL_LOG("videos.tv.quick_code_wrong", "qcalexlog", "failure", {"why": "test"})

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("backend.users_db.log_security_event", broken)
    REAL_LOG("videos.tv.quick_code", "", "success")
    monkeypatch.setattr("backend.users_db.log_security_event", log_security_event)
