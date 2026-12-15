"""The owner's six security answers of 14 Dec (secfix1):

1. a new account password (their own change, an administrator's reset, the console's recovery) removes
   the person's phone passwords, so their phones ask again; the same password stored with a newer hash
   at sign-in keeps them;
2. removing a phone password writes a security-log line, as making one does;
3. an address in Tailscale's ranges counts only when it came in through a mesh VPN: Tailscale's or
   NetBird's own port, or on Companion (in a container) a host that is itself on Tailscale;
4. at most cs.MAX_ITEMS events and tasks each: past it a phone's new item is refused with the quota
   precondition and a sentence, and the Calendar window refuses with the same reason;
5. with "Ask for my password first" on, API keys (audit:read included) are refused for the household's
   activity; signed-in sessions are asked for their password as before;
6. the iPhone set-up file carries no certificate.
"""

import io
import json
import os
import plistlib
import secrets
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from backend import activity_options, rate_limit
from backend.api import activity as activity_api
from backend.services import calendar_devices as cd
from backend.services import calendar_office_copy, calendar_profile, firewall, ical, ssrf_guard
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who
from backend.users_db import (
    create_scoped_api_token,
    create_user,
    create_user_session,
    get_user_by_id,
    update_user_password,
    users_db_session,
)
from tests.test_caldav1_server import PROPS, _basic, _dav, _discover, _hrefs, _phone_client, _prop

PW = "GoodPass123!"
NEW_PW = "Another-Good-Pass-77"
ICS = "text/calendar; charset=utf-8"
CAME_BY_MESH = firewall.came_by_mesh  # the real check; the tests' phones are stubbed below


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24",), ()))
    monkeypatch.setattr(firewall, "came_by_mesh", lambda *_a, **_kw: False)
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    from backend.services import web_push

    monkeypatch.setattr(web_push, "notify", lambda *a, **k: {})
    rate_limit.reset()
    yield
    rate_limit.reset()


def _person(client, role="share_user"):
    name = f"sf{secrets.token_hex(3)}"
    user = create_user(name, name, PW, role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": PW})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _phones_on(client, admin):
    assert client.patch("/api/calendar/phones/household", json={"on": True}, headers=admin).status_code == 200


def _phone_password(client, h, name="Phone"):
    r = client.post("/api/calendar/phones", json={"name": name}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["password"]


def _tokens(user_id):
    with users_db_session(readonly=True) as conn:
        rows = conn.execute("SELECT scopes_json FROM api_tokens WHERE user_id = ?", (user_id,)).fetchall()
    return sorted(json.loads(r[0])[0] for r in rows)


# --- 1. a new password removes the phone passwords ---------------------------------------------------


def test_changing_your_own_password_removes_your_phone_passwords_and_keeps_other_keys(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, h = _person(client)
    password = _phone_password(client, h)
    create_scoped_api_token(sam["id"], "Scripts", scopes=["shares:read"])
    _alex, alex_h = _person(client)
    alex_pw = _phone_password(client, alex_h)
    assert cd.check(sam["username"], password)
    r = client.post(
        f"/api/users/{sam['id']}/password", json={"new_password": NEW_PW, "current_password": PW}, headers=h
    )
    assert r.status_code == 200, r.text
    assert cd.check(sam["username"], password) is None  # the phone asks again
    assert client.get("/api/calendar/phones", headers=h).json()["passwords"] == []
    assert _tokens(sam["id"]) == ["shares:read"]  # an API key goes only when asked (SEC-36)
    assert cd.check(_alex["username"], alex_pw)  # nobody else's
    # the phone that knew the old one is refused at /dav/
    r = _dav(_phone_client(), "PROPFIND", "/dav/", _basic(sam["username"], password), PROPS)
    assert r.status_code == 401


def test_an_administrators_reset_removes_the_persons_phone_passwords(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, h = _person(client)
    password = _phone_password(client, h)
    r = client.post(f"/api/users/{sam['id']}/password", json={"new_password": NEW_PW}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert cd.check(sam["username"], password) is None and _tokens(sam["id"]) == []


def test_an_administrator_changing_their_own_password_in_security_removes_their_phone_passwords(client, auth_headers):
    _phones_on(client, auth_headers)
    boss, h = _person(client, role="superadmin")
    password = _phone_password(client, h)
    r = client.post("/api/security", json={"current_password": PW, "new_password": NEW_PW}, headers=h)
    assert r.status_code == 200 and r.json().get("own_account") is True, r.text
    assert cd.check(boss["username"], password) is None


def test_the_same_password_stored_anew_at_sign_in_keeps_the_phone_passwords(client, auth_headers, monkeypatch):
    from backend.api import auth as auth_api

    _phones_on(client, auth_headers)
    sam, h = _person(client)
    password = _phone_password(client, h)
    monkeypatch.setattr(auth_api, "needs_rehash", lambda _stored: True)
    before = get_user_by_id(sam["id"])["password_hash"]
    r = client.post("/api/auth/login", json={"username": sam["username"], "password": PW})
    assert r.status_code == 200, r.text
    assert get_user_by_id(sam["id"])["password_hash"] != before  # it was stored again
    assert cd.check(sam["username"], password)
    assert update_user_password(sam["id"], PW, same_password=True) and cd.check(sam["username"], password)
    assert update_user_password(sam["id"], NEW_PW) and cd.check(sam["username"], password) is None


@pytest.fixture
def own_db(tmp_path, monkeypatch):
    """A users database of its own for the console's recovery (as tests/test_e4_reset_admin.py)."""
    from backend import config, users_db

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "USERS_DB_PATH", str(data / "users.db"))
    users_db.init_users_db(str(data / "users.db"))
    return users_db


def test_the_consoles_recovery_removes_the_administrators_phone_passwords(own_db):
    from backend import reset_admin

    (admin,) = [u for u in own_db.list_users() if u.get("role_id") in reset_admin.ADMIN_ROLES]
    password, _row = cd.make(admin["id"], "Admin's phone")
    assert cd.check(admin["username"], password)
    code = reset_admin.run([], out=io.StringIO(), err=io.StringIO(), euid=os.getuid())
    assert code == 0
    assert cd.check(admin["username"], password) is None


# --- 2. removing one is in the security log ----------------------------------------------------------


def test_removing_a_phone_password_writes_a_security_log_line_like_making_one(client, auth_headers):
    _phones_on(client, auth_headers)
    sam, h = _person(client)
    item = client.post("/api/calendar/phones", json={"name": "Sam's iPad"}, headers=h).json()["item"]
    assert client.delete(f"/api/calendar/phones/{item['token_id']}", headers=h).status_code == 200
    with users_db_session(readonly=True) as conn:
        rows = conn.execute(
            "SELECT event_type, status, details_json FROM security_audit_log WHERE actor_id = ? ORDER BY id",
            (sam["id"],),
        ).fetchall()
    kinds = [(r[0], r[1], json.loads(r[2])) for r in rows if r[0].startswith("api_token.")]
    assert kinds == [
        ("api_token.created", "success", {"name": "Sam's iPad", "scopes": ["calendar:dav"]}),
        ("api_token.removed", "success", {"name": "Sam's iPad", "scopes": ["calendar:dav"]}),
    ]
    # nothing is written for one that is not there
    assert client.delete(f"/api/calendar/phones/{item['token_id']}", headers=h).status_code == 404
    with users_db_session(readonly=True) as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM security_audit_log WHERE actor_id = ? AND event_type = 'api_token.removed'",
            (sam["id"],),
        ).fetchone()[0]
    assert n == 1


# --- 3. Tailscale's range counts only when it came in through a mesh VPN -----------------------------


def _route(dev, code=0):
    return lambda cmd, **_kw: SimpleNamespace(returncode=code, stdout=json.dumps([{"dst": cmd[-1], "dev": dev}]))


def _gone(*_a, **_kw):
    raise FileNotFoundError("ip")


def test_on_kiboto_os_the_mesh_port_is_read_from_the_way_back(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "in_container", lambda: False)
    monkeypatch.setattr(firewall, "host_tailnets", lambda *_a, **_kw: pytest.fail("not asked natively"))
    assert CAME_BY_MESH("100.101.102.103", run=_route("tailscale0")) is True
    assert CAME_BY_MESH("fd7a:115c:a1e0::5", run=_route("tailscale0")) is True
    assert CAME_BY_MESH("100.101.102.103", run=_route("wt0")) is True  # NetBird counts as the firewall counts it
    assert CAME_BY_MESH("100.101.102.103", run=_route("eth0")) is False  # a provider's shared address
    assert CAME_BY_MESH("100.101.102.103", run=_route("docker0")) is False
    assert CAME_BY_MESH("100.101.102.103", run=_route("tailscale0", code=2)) is False
    assert CAME_BY_MESH("100.101.102.103", run=_gone) is False


def _host(tmp_path, ports=(("tailscale0", "0x1091"),), v6=True, v4=True):
    """A host's /proc and /sys as Companion sees them mounted: its ports, their IPv6 addresses, its
    own IPv4 addresses."""
    net = tmp_path / "sys" / "class" / "net"
    for name, flags in (("eth0", "0x1003"), *ports):
        (net / name).mkdir(parents=True)
        (net / name / "flags").write_text(flags + "\n")
    proc = tmp_path / "proc" / "1" / "net"
    proc.mkdir(parents=True)
    rows = ["fe800000000000000000000000000001 02 40 20 80 eth0"]
    if v6:
        rows += [f"fd7a115ca1e000000000000000000042 {i + 3:02x} 80 00 80 {name}" for i, (name, _f) in enumerate(ports)]
    (proc / "if_inet6").write_text("\n".join(rows) + "\n")
    trie = ["Local:", "  +-- 0.0.0.0/0 3 0 5", "     |-- 192.0.2.10", "        /32 host LOCAL"]
    if v4:
        trie += ["     |-- 100.101.1.2", "        /32 host LOCAL"]
    (proc / "fib_trie").write_text("\n".join(trie) + "\n")
    return str(tmp_path / "proc"), str(net)


def test_on_companion_a_host_on_tailscale_lets_tailscale_devices_in(tmp_path, monkeypatch):
    from backend import config, runtime

    proc, sys_dir = _host(tmp_path)
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.setattr(config, "HOST_PROC", proc)
    monkeypatch.setattr(config, "HOST_SYS", str(tmp_path / "sys"))
    monkeypatch.setattr(firewall, "mesh_peer_ips", lambda **_kw: frozenset({"100.101.102.103"}))  # A11-SEC-10
    assert [str(n) for n in firewall.host_tailnets(proc, sys_dir)] == ["fd7a:115c:a1e0::/48", "100.64.0.0/10"]
    # the way back is Docker's bridge; the host itself is on Tailscale
    assert CAME_BY_MESH("100.101.102.103", run=_route("eth0")) is True
    assert CAME_BY_MESH("fd7a:115c:a1e0::5", run=_route("eth0")) is True
    assert CAME_BY_MESH("100.101.102.103", run=_gone) is True
    assert CAME_BY_MESH("not-an-address", run=_gone) is False
    assert CAME_BY_MESH("fd00::5", run=_gone) is False  # outside both ranges


def test_on_companion_without_tailscale_on_the_host_the_range_is_outside(tmp_path, monkeypatch):
    from backend import config, runtime

    monkeypatch.setattr(runtime, "in_container", lambda: True)
    # no Tailscale port on the host
    proc, sys_dir = _host(tmp_path / "a", ports=())
    monkeypatch.setattr(config, "HOST_PROC", proc)
    monkeypatch.setattr(config, "HOST_SYS", str(tmp_path / "a" / "sys"))
    assert firewall.host_tailnets() == []
    assert CAME_BY_MESH("100.101.102.103", run=_route("eth0")) is False
    # a Tailscale port that is down
    proc, sys_dir = _host(tmp_path / "b", ports=(("tailscale0", "0x1090"),))
    assert firewall.host_tailnets(proc, sys_dir) == []
    # NetBird on the host is not Tailscale; an address in the range alone is not either
    proc, sys_dir = _host(tmp_path / "c", ports=(("wt0", "0x1091"),))
    assert firewall.host_tailnets(proc, sys_dir) == []
    # Tailscale without an IPv4 address: only its IPv6 range
    proc, sys_dir = _host(tmp_path / "d", v4=False)
    assert [str(n) for n in firewall.host_tailnets(proc, sys_dir)] == ["fd7a:115c:a1e0::/48"]
    # the host's files are not mounted
    assert firewall.host_tailnets(str(tmp_path / "none"), str(tmp_path / "none")) == []


def test_a_phone_in_tailscales_range_is_answered_only_on_tailscales_port(client, auth_headers, monkeypatch):
    _phones_on(client, auth_headers)
    sam, h = _person(client)
    auth = _basic(sam["username"], _phone_password(client, h))
    asked = []

    def via(address, *_a, **_kw):
        asked.append(address)
        return address in ("100.101.102.103", "fd7a:115c:a1e0::5")

    monkeypatch.setattr(firewall, "came_by_mesh", via)
    for address in ("100.101.102.103", "fd7a:115c:a1e0::5"):
        assert _dav(_phone_client(address), "PROPFIND", "/dav/", auth, PROPS).status_code == 207, address
    # the same range anywhere else is outside: a provider's shared address, another VPN
    assert _dav(_phone_client("100.64.0.9"), "PROPFIND", "/dav/", auth, PROPS).status_code == 403
    assert _phone_client("100.64.0.9").get("/.well-known/caldav", follow_redirects=False).status_code == 403
    assert "100.64.0.9" in asked
    # home is home without asking the routes; a home network on that range included
    asked.clear()
    assert _dav(_phone_client("192.0.2.20"), "PROPFIND", "/dav/", auth, PROPS).status_code == 207
    monkeypatch.setattr(firewall, "home", lambda *_a, **_kw: (("192.0.2.0/24", "100.64.0.0/24"), ()))
    assert _dav(_phone_client("100.64.0.9"), "PROPFIND", "/dav/", auth, PROPS).status_code == 207
    assert asked == []


def test_the_set_up_file_follows_the_same_rule(client, auth_headers, monkeypatch):
    _phones_on(client, auth_headers)
    _sam, h = _person(client)
    away = _phone_client("100.64.0.9")
    r = away.get("/api/calendar/phones/profile", headers=h)
    assert r.status_code == 409 and r.json()["error"] == "calendar_profile_where"
    monkeypatch.setattr(firewall, "came_by_mesh", lambda *_a, **_kw: True)
    assert away.get("/api/calendar/phones/profile", headers=h).status_code == 200


# --- 4. at most MAX_ITEMS events and tasks each -------------------------------------------------------


def _vevent(uid):
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Phone//EN\r\nBEGIN:VEVENT\r\n"
        f"UID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261208T180000Z\r\nDTEND:20261208T190000Z\r\n"
        "SUMMARY:Swim\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )


def test_past_the_cap_a_phone_is_refused_with_the_quota_precondition_and_the_reason(client, auth_headers, monkeypatch):
    _phones_on(client, auth_headers)
    sam, h = _person(client)
    auth = _basic(sam["username"], _phone_password(client, h))
    phone = _phone_client()
    _p, home, tree = _discover(phone, auth)
    mine = next(x for x in _hrefs(tree) if x != home and _prop(tree, x, "d:displayname").text == "My calendar")
    monkeypatch.setattr(cs, "MAX_ITEMS", 2)
    first, second = f"SF-{secrets.token_hex(4)}", f"SF-{secrets.token_hex(4)}"
    put = lambda uid, text: phone.put(f"{mine}{uid}.ics", content=text.encode(), headers={**auth, "Content-Type": ICS})  # noqa: E731
    assert put(first, _vevent(first)).status_code == 201
    r = client.post("/api/calendar/tasks", json={"title": "Bins"}, headers=h)
    assert r.status_code == 200, r.text
    r = put(second, _vevent(second))
    assert r.status_code == 507
    body = ET.fromstring(r.content)
    assert body.tag == "{DAV:}error" and body.find("{DAV:}quota-not-exceeded") is not None
    assert body.find(f"{{{'https://kiboto.net/ns/caldav'}}}message").text == cs.FULL
    # in the phone's language
    r = phone.put(
        f"{mine}{second}.ics",
        content=_vevent(second).encode(),
        headers={**auth, "Content-Type": ICS, "Accept-Language": "de-DE"},
    )
    said = ET.fromstring(r.content).find("{https://kiboto.net/ns/caldav}message").text
    assert r.status_code == 507 and said.startswith("Höchstens 20.000")
    # changing what is there is never refused
    assert put(first, _vevent(first).replace("Swim", "Swim, later")).status_code == 204
    # the Calendar window gives the same reason
    for url, body in (
        ("/api/calendar/events", {"title": "Dentist", "date": "2026-12-09", "time": "09:00"}),
        ("/api/calendar/tasks", {"title": "Post"}),
    ):
        r = client.post(url, json=body, headers=h)
        assert r.status_code == 409 and r.json()["error"] == "calendar_full", r.text
        assert r.json()["detail"] == cs.FULL
    # someone else has room of their own
    _alex, alex_h = _person(client)
    assert client.post("/api/calendar/tasks", json={"title": "Post"}, headers=alex_h).status_code == 200
    # deleting makes room again
    assert phone.delete(f"{mine}{first}.ics", headers=auth).status_code == 204
    assert put(second, _vevent(second)).status_code == 201


def test_room_counts_what_the_person_made_in_every_calendar():
    store = {
        "events": [{"by": "u1"}, {"by": "u2"}, {"by": "u1"}],
        "tasks": [{"by": "u1"}, {}],
        "day_notes": [{"by": "u1"}],
    }
    assert cs.room_for(store, "u1") == cs.MAX_ITEMS - 3
    assert cs.room_for({}, "u1") == cs.MAX_ITEMS
    cs.room_or_refuse(store, "u2")


def test_the_office_copy_stops_at_the_persons_cap(monkeypatch):
    from tests.test_caldav3_setup_and_copy import _family_items, _ics

    admin = Who(f"admin-{secrets.token_hex(3)}", "admin", True)
    monkeypatch.setattr(cs, "MAX_ITEMS", 1)
    tag = secrets.token_hex(4)
    got = calendar_office_copy.copy(ical.parse(_ics(tag), ical.FEED_LIMITS, lenient=True), admin)
    assert got.events + got.tasks == 1 and len(_family_items(tag)) == 1
    again = calendar_office_copy.copy(ical.parse(_ics(tag), ical.FEED_LIMITS, lenient=True), admin)
    assert again.events + again.tasks == 0 and len(_family_items(tag)) == 1


# --- 5. API keys and "Ask for my password first" -----------------------------------------------------


def test_api_keys_are_refused_for_the_households_activity_while_it_asks_for_a_password(client, monkeypatch):
    name = f"aud{secrets.token_hex(3)}"
    user = create_user(name, name, PW, role_id="auditor")
    raw, _meta = create_scoped_api_token(user["id"], "Report", scopes=["audit:read"])
    key = {"Authorization": f"Bearer {raw}"}
    session = {"Authorization": f"Bearer {create_user_session(user['id'], name, ip='192.0.2.31')}"}
    monkeypatch.setattr(activity_options, "ask_password", lambda: False)
    assert client.get("/api/activity", headers=key).status_code == 200  # as before while it is off
    monkeypatch.setattr(activity_options, "ask_password", lambda: True)
    for url in ("/api/activity", "/api/activity/groups", "/api/activity/summary", "/api/activity/export"):
        r = client.get(url, headers=key)
        assert r.status_code == 403 and r.json()["error"] == "session_required", url
        assert r.json()["detail"] == activity_api.NO_KEYS
    # a signed-in session is asked for the password, as today, and reads once it gave it
    from backend.services import activity_unlock

    assert client.get("/api/activity", headers=session).json()["error"] == activity_unlock.ERROR
    assert client.post("/api/activity/unlock", json={"current_password": PW}, headers=session).status_code == 200
    assert client.get("/api/activity", headers=session).status_code == 200
    assert client.get("/api/activity", headers=key).status_code == 403  # the key still not


# --- 6. the iPhone set-up file carries no certificate -------------------------------------------------


def _all_values(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k, v
            yield from _all_values(v)
    elif isinstance(value, list):
        for v in value:
            yield from _all_values(v)


def test_the_iphone_set_up_file_holds_no_certificate():
    data = plistlib.loads(calendar_profile.ios_profile("nas.example.test", 443, "sam", "u1"))
    payloads = data["PayloadContent"]
    assert [p["PayloadType"] for p in payloads] == ["com.apple.caldav.account"]
    pairs = list(_all_values(data))
    assert not [v for _k, v in pairs if isinstance(v, bytes | bytearray)]  # no certificate data of any kind
    assert not [k for k, _v in pairs if "Certificate" in k or k in ("PayloadCertificateUUID", "Password")]
    types = [v for k, v in pairs if k == "PayloadType"]
    assert not [t for t in types if "security" in t or "pkcs" in t.lower() or "root" in t.lower()]
