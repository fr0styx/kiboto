"""Helper accounts (mkt-g): a sign-in for a limited time, with limits the server keeps on every request.

The walk: every route of the app that changes something is asked by a signed-in helper; each one
answers 403 helper_refused unless it is on helper_access.ALLOWED_CHANGES (those are checked with
refusal() and never sent: they would touch the machine). Every read outside the helper's areas is
asked as well. Then: the end time (sign-in, sessions already open, streams), the administrator's
routes, no network-folder account, the sign-in notice and the marks in Activity.
"""

import time
import types

import pytest

from backend import helper_access, users_db
from backend.auth import is_public_path
from backend.services import activity_timeline, helper_accounts
from tests.test_b11_write_scopes import _routes

READS = {"GET", "HEAD", "OPTIONS"}
# outside /api: WebDAV and CalDAV (their own sign-in), and pages opened with a link of their own
OWN_SIGN_IN = (
    "/webdav",
    "/dav",
    "/.well-known/",
    "/portal/api/",
    "/watch/api/",
    "/console-share/",
    "/share-target",
    "/rest/",  # music players: a music phone password, never a helper's (music_phones.NOT_USERS)
    # sign-in to apps: a helper is refused by role (sso_provider.refusal, test_sso1_provider); "Not you?"
    # and "Sign out of Kiboto" there end only the caller's own session
    "/sso/",
)


@pytest.fixture
def helper():
    made = helper_accounts.add("Den Fixer", "24h", note="router trouble", made_by="admin")
    row = made["helper"]
    tok = users_db.create_user_session(row["id"], row["username"], ip="192.0.2.40")
    return {**row, "password": made["password"], "token": tok, "h": {"Authorization": f"Bearer {tok}"}}


def _filled(path: str) -> str:
    out = []
    for part in path.split("/"):
        if part.startswith("{") and part.endswith(":path}"):
            out.append("x/y")
        elif part.startswith("{"):
            out.append("x1")
        else:
            out.append(part)
    return "/".join(out)


def _all_routes():
    from app import app

    seen = set()
    for path, route, _extra in _routes(app.routes):
        for method in sorted(route.methods or ()):
            if (method, path) not in seen:
                seen.add((method, path))
                yield method, path


def _changes():
    return [(m, p) for m, p in _all_routes() if m not in READS]


def test_the_walk_every_change_is_refused_unless_it_is_on_the_small_list(client, helper, webdav_on):
    changes = _changes()
    assert len(changes) > 600  # the walk found the app's routes (both /api and /api/v1, WebDAV, CalDAV)
    allowed, refused, elsewhere = [], [], []
    for method, path in changes:
        url = _filled(path)
        if not url.startswith("/api/"):
            # pages with a sign-in or a link of their own, which never take a helper's session
            assert url.startswith(OWN_SIGN_IN), f"review {method} {path} for helpers"
            if url.startswith(("/webdav/", "/dav", "/.well-known/")) and url != "/webdav/auth/login":
                # a WebDAV program's request goes to the WebDAV server (not running here: 503), whose
                # sign-in refuses a helper (test_the_file_servers_refuse_a_helpers_password)
                r = client.request(method, url, headers=helper["h"])
                assert r.status_code in (401, 403, 404, 405, 503), (method, path, r.status_code)
            elsewhere.append(path)
            continue
        if is_public_path(url):
            continue  # no sign-in at all (sign-in, invite and share links): nothing more for a helper there
        if helper_access.refusal(method, url) is None:
            allowed.append((method, helper_access.normal(path)))
            continue
        r = client.request(method, url, headers=helper["h"], json={})
        assert r.status_code == 403 and r.json().get("error") == helper_access.REFUSED, (method, path, r.text[:200])
        refused.append(path)
    assert len(refused) > 600 and len(elsewhere) > 20
    # what was let through is exactly the list, under /api and /api/v1 alike
    assert set(allowed) == set(helper_access.ALLOWED_CHANGES)
    assert len(allowed) == 2 * len(helper_access.ALLOWED_CHANGES)


def test_the_list_holds_no_deletion_and_nothing_about_people_or_sign_in():
    routes = {(m, helper_access.normal(p)) for m, p in _changes()}
    assert len(helper_access.ALLOWED_CHANGES) <= 32
    for method, path in helper_access.ALLOWED_CHANGES:
        assert (method, path) in routes, f"stale entry {method} {path}"
        assert method != "DELETE"
        assert not helper_access.never(path), path
        for word in ("users", "roles", "password", "tokens", "helpers", "security", "restore", "update", "terminal"):
            assert word not in path.split("/"), path


def test_reads_outside_the_helpers_areas_are_refused(client, helper):
    reads = [(m, p) for m, p in _all_routes() if m == "GET" and p.startswith("/api/")]
    asked = 0
    for method, path in reads:
        url = _filled(path)
        if is_public_path(url) or helper_access.refusal(method, url) is None:
            continue
        r = client.get(url, headers=helper["h"])
        assert r.status_code == 403 and r.json().get("error") == helper_access.REFUSED, (path, r.text[:200])
        asked += 1
    assert asked > 250
    for area in helper_access.READ_AREAS:  # each area still names something there
        assert any(helper_access.normal(p) == area or helper_access.normal(p).startswith(area + "/") for _m, p in reads)


@pytest.mark.parametrize(
    "path",
    [
        "/api/fs/list",
        "/api/v1/photos/timeline",
        "/api/users",
        "/api/tokens",
        "/api/security/firewall",
        "/api/system/settings-copy",
        "/api/vms/vm1/screenshot",
        "/api/docker/containers/c1/details",
        "/api/docker/containers/c1/terminal/ws",
        "/api/calendar/events",
        "/api/ai/conversations",
        "/webdav/homes/sam/notes.txt",
        "/redfish/v1/Systems",
        "/api/ups/nut-server/client",
        "/api/v1/{x}",
    ],
)
def test_private_places_are_never_open_to_a_helper(path):
    assert helper_access.refusal("GET", path) is not None
    assert helper_access.refusal("POST", path) is not None


def test_the_helpers_own_page_reads_and_a_refused_change_is_logged(client, helper):
    me = client.get("/api/auth/me", headers=helper["h"])
    assert me.status_code == 200 and me.json()["role_id"] == helper_access.ROLE
    assert me.json()["helper_ends"] == pytest.approx(helper["ends_at"])
    r = client.delete("/api/v1/users/someone", headers=helper["h"])
    assert r.status_code == 403 and r.json()["text"]["msg_key"] == "srv.helper_refused"
    # the whole log: other tests may leave lines dated later (a moved clock); look for this one
    log = users_db.query_security_audit_logs(limit=100000)
    want = {"helper": True, "method": "DELETE", "area": "/api/users", "why": "never"}
    assert any(
        e["event_type"] == "helper.refused" and e["actor_username"] == helper["username"] and e["details"] == want
        for e in log
    ), [e for e in log if e["event_type"] == "helper.refused"]


def test_every_websocket_is_refused_to_a_helper():
    import asyncio

    from app import app
    from backend.auth import WS_HELD_CODE, websocket_held_back

    def walk(routes, prefix=""):
        for r in routes:
            if hasattr(r, "include_context") and hasattr(r, "original_router"):
                yield from walk(r.original_router.routes, prefix + (r.include_context.prefix or ""))
            elif type(r).__name__ in ("APIWebSocketRoute", "WebSocketRoute"):
                yield prefix + r.path

    sockets = list(walk(app.routes))
    assert len(sockets) >= 10  # app terminals, VM screens and consoles, under /api and /api/v1
    for path in sockets:
        ws = types.SimpleNamespace(url=types.SimpleNamespace(path=_filled(path)))
        held = asyncio.run(websocket_held_back(ws, {"role_id": helper_access.ROLE, "user_id": "h"}))
        assert held == (WS_HELD_CODE, helper_access.REFUSED), path


def test_settings_pages_read_with_a_lent_right_that_the_role_does_not_hold(client, helper):
    assert "system:config" not in users_db.get_role(helper_access.ROLE)["scopes_json"]
    r = client.get("/api/notifications/config", headers=helper["h"])
    assert r.status_code == 200  # system:config, lent on a page a helper may read
    auditor = users_db.create_user("aud-mktg", "Aud", "Pw-for-tests-only-1", role_id="auditor")
    tok = users_db.create_user_session(auditor["id"], "aud-mktg")
    assert client.get("/api/notifications/config", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
    sess = {"role_id": helper_access.ROLE}
    assert helper_access.lends(sess, ("system:config",), "PUT", "/api/system/machine/ntp")
    assert not helper_access.lends(sess, ("system:config",), "PUT", "/api/system/identity")
    assert not helper_access.lends(sess, ("system:power",), "PUT", "/api/system/machine/ntp")
    assert not helper_access.lends({"role_id": "auditor"}, ("system:config",), "PUT", "/api/system/machine/ntp")


def test_a_helper_starts_and_restarts_apps_and_nothing_more(client, helper, monkeypatch):
    from backend.api import docker as docker_api

    done = []
    monkeypatch.setattr(
        docker_api, "_resolve_container_action", lambda: lambda cid, act: done.append(act) or {"success": True}
    )
    url = "/api/docker/containers/jellyfin/action"
    assert client.post(url, headers=helper["h"], json={"action": "restart"}).status_code == 200
    assert client.post(url, headers=helper["h"], json={"action": "start"}).status_code == 200
    for act in ("stop", "pause"):
        r = client.post(url, headers=helper["h"], json={"action": act})
        assert r.status_code == 403 and r.json()["error"] == helper_access.REFUSED
    assert done == ["restart", "start"]


def test_the_end_time_holds_for_open_sessions_and_new_sign_ins(client, helper, monkeypatch):
    h = helper["h"]
    assert client.get("/api/auth/me", headers=h).status_code == 200  # now in the session cache
    later = helper["ends_at"] + 1
    monkeypatch.setattr(users_db, "time", types.SimpleNamespace(time=lambda: later))
    assert client.get("/api/auth/me", headers=h).status_code == 401  # the cached session ended by itself
    monkeypatch.undo()
    r = client.post("/api/auth/login", json={"username": helper["username"], "password": helper["password"]})
    assert r.status_code == 200  # the end has not come in real time
    users_db.set_helper(helper["id"], time.time() - 1)
    r = client.post("/api/auth/login", json={"username": helper["username"], "password": helper["password"]})
    assert r.status_code == 403 and r.json()["error"] == helper_access.ENDED
    # several log lines can share one timestamp (fast machines): look for the line, not the newest one
    assert any(e["event_type"] == "helper.signin_ended" for e in users_db.query_security_audit_logs(limit=100000))
    fresh = users_db.create_user_session(helper["id"], helper["username"])
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh}"}).status_code == 401


def test_a_helper_without_an_end_or_with_an_api_key_never_gets_in(client, helper):
    raw, _meta = users_db.create_scoped_api_token(helper["id"], "Mine", scopes=["system:view"])
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {raw}"}).status_code == 401
    with users_db.users_db_session() as conn:
        conn.execute("DELETE FROM helpers WHERE user_id = ?", (helper["id"],))
    users_db.forget_cached_sessions(helper["id"])
    assert client.get("/api/auth/me", headers=helper["h"]).status_code == 401


def test_a_stream_stops_when_the_helpers_time_is_over(monkeypatch):
    import asyncio

    from backend import auth

    ends = {"at": time.time() + 3600}
    monkeypatch.setattr(users_db, "helper_ends", lambda _uid: ends["at"])
    monkeypatch.setattr(auth, "HELPER_STREAM_CHECK_SECS", 0.0)
    closed = []

    async def body():
        try:
            for n in range(5):
                if n == 2:
                    ends["at"] = time.time() - 1  # an administrator ended it while the stream ran
                yield f"chunk {n}"
        finally:
            closed.append(True)

    async def read():
        return [c async for c in auth._until_helper_ends(body(), "h1")]

    assert asyncio.run(read()) == ["chunk 0", "chunk 1"]
    assert closed == [True]


def test_administrators_add_give_more_time_and_end(client, auth_headers, helper):
    r = client.post("/api/helpers", headers=auth_headers, json={"name": "Alex  Repair", "length": "1h", "note": "fan"})
    assert r.status_code == 200, r.text
    made = r.json()
    row = made["helper"]
    assert row["username"] == "helper-alex-repair" and row["display_name"] == "Alex Repair"
    assert abs(row["ends_at"] - (time.time() + 3600)) < 60 and not row["ended"] and row["note"] == "fan"
    assert len(made["password"]) == 29
    again = client.post("/api/helpers", headers=auth_headers, json={"name": "Alex repair"}).json()["helper"]
    assert again["username"] == "helper-alex-repair-2" and again["ends_at"] - time.time() > 23 * 3600
    listed = client.get("/api/helpers", headers=auth_headers).json()["helpers"]
    assert {h["username"] for h in listed} >= {"helper-alex-repair", helper["username"]}
    people = client.get("/api/users", headers=auth_headers).json()["users"]
    alex = next(u for u in people if u["username"] == "helper-alex-repair")
    assert alex["helper_ends"] == pytest.approx(row["ends_at"]) and alex["helper_note"] == "fan"
    assert "helper_ends" not in next(u for u in people if u["role_id"] == "superadmin")

    more = client.post(f"/api/helpers/{row['id']}/more-time", headers=auth_headers, json={"length": "7d"}).json()
    assert 7 * 24 * 3600 - 60 < more["ends_at"] - time.time() <= 7 * 24 * 3600
    ended = client.post(f"/api/helpers/{helper['id']}/end", headers=auth_headers).json()
    assert ended["ended"] is True
    assert client.get("/api/auth/me", headers=helper["h"]).status_code == 401  # signed out at once
    back = client.post(f"/api/helpers/{helper['id']}/more-time", headers=auth_headers, json={"length": "1h"})
    assert back.json()["ended"] is False  # more time lets the helper sign in again
    assert client.post("/api/helpers/nobody/end", headers=auth_headers).status_code == 404
    assert client.post("/api/helpers", headers=auth_headers, json={"name": "  "}).json()["error"] == "helper_invalid"
    kinds = [e["event_type"] for e in users_db.query_security_audit_logs(limit=100000)]
    assert {"helper.added", "helper.extended", "helper.ended"} <= set(kinds)


def test_no_account_becomes_or_stops_being_a_helper_through_people(client, auth_headers, helper):
    r = client.post(
        "/api/users",
        headers=auth_headers,
        json={"username": "never-a-helper", "password": "Pw-for-tests-only-1", "role_id": helper_access.ROLE},
    )
    assert r.status_code == 400 and r.json()["error"] == "helper_role"
    r = client.put(f"/api/users/{helper['id']}", headers=auth_headers, json={"role_id": "share_user"})
    assert r.status_code == 400 and r.json()["error"] == "helper_role"
    same = client.put(f"/api/users/{helper['id']}", headers=auth_headers, json={"role_id": helper_access.ROLE})
    assert same.status_code == 200  # the person page sends the role it has: nothing changes
    for path in ("/api/helpers", f"/api/helpers/{helper['id']}/end"):
        assert client.post(path, headers=helper["h"], json={"name": "x"}).json()["error"] == helper_access.REFUSED


def test_a_helper_gets_no_network_folder_account(monkeypatch, helper):
    from backend.services import samba_engine

    eng = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    handed = []
    monkeypatch.setattr(eng, "_sync_samba_user", lambda name, **kw: handed.append(name) or True, raising=False)
    assert eng.sync_samba_user(helper["username"], password="x") is False
    assert eng.sync_samba_user("someone-else-mktg", password="x") is True
    assert handed == ["someone-else-mktg"]
    share = types.SimpleNamespace(
        guest_ok=False, valid_users="", read_list="", write_list="", name="family", read_only=False
    )
    monkeypatch.setattr(samba_engine, "role_caps", lambda: {"superadmin": "write", helper_access.ROLE: "read"})
    lines = "\n".join(samba_engine.access_lines(share))
    assert helper["username"] not in lines


def test_the_file_servers_refuse_a_helpers_password(tmp_path, monkeypatch):
    import json
    import os
    import subprocess
    import sys

    from backend import config

    db = str(tmp_path / "u.db")
    monkeypatch.setattr(config, "USERS_DB_PATH", db)
    # Create homes on the same private pool as the proxy subprocess.
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))
    users_db.init_users_db(db)
    (tmp_path / "data" / "sftp").mkdir(parents=True)
    pw = "Pw-for-tests-only-1"
    users_db.create_user("helper-ana", "Ana", pw, role_id=helper_access.ROLE, db_path=db)
    users_db.create_user("ana", "Ana", pw, role_id="share_user", db_path=db)
    for name in ("ana", "helper-ana"):  # homes as Kiboto makes them
        os.makedirs(users_db.get_user_by_username(name, db_path=db)["home_directory"], exist_ok=True)
    uid = users_db.get_user_by_username("helper-ana", db_path=db)["id"]
    users_db.set_helper(uid, time.time() + 3600, db_path=db)
    proxy = os.path.join(os.path.dirname(os.path.dirname(__file__)), "backend", "services", "rclone_auth_proxy.py")
    env = {**os.environ, "USERS_DB_PATH": db, "DATA_DIR": str(tmp_path / "data"), "POOL_PATH": str(tmp_path)}

    def signin(user):
        args = [sys.executable, proxy]
        p = subprocess.run(args, input=json.dumps({"user": user, "pass": pw}), text=True, capture_output=True, env=env)
        return p.returncode == 0

    assert signin("ana") is True  # the same password works for an ordinary account
    assert signin("helper-ana") is False


def test_webdav_refuses_a_helpers_password(client, helper, webdav_on):
    r = client.post(
        "/webdav/auth/login",
        data={"username": helper["username"], "password": helper["password"]},
        follow_redirects=False,
    )
    assert r.status_code != 303  # no portal cookie


def test_a_helpers_sign_in_tells_the_administrators_once(client, helper, monkeypatch):
    from backend.services import notifications

    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda *a, **k: sent.append((a, k)))
    r = client.post("/api/auth/login", json={"username": helper["username"], "password": helper["password"]})
    assert r.status_code == 200
    ((args, kw),) = sent
    assert args[0] == "A helper signed in" and kw["event_type"] == "security"
    assert kw["text"]["title_key"] == "alert.helper_signin.title" and kw["text"]["params"]["name"] == "Den Fixer"
    logins = [e for e in users_db.query_security_audit_logs(limit=100000) if e["event_type"] == "auth.login.success"]
    # the helper's own sign-in line (an administrator's may share its timestamp on fast machines)
    assert any((e.get("details") or {}).get("helper") is True for e in logins), logins


def test_activity_marks_what_a_helper_did():
    row = (1, 1.0, "h1", "helper-den", "helper", "person", "", "192.0.2.4", "", "PUT", "/api/fans/board")
    row += ("/api/fans/board", "", "hardware", "hardware", 200, "ok", "", "{}")
    assert activity_timeline._change_row(row, "")["helper"] is True
    other = (1, 1.0, "u1", "sam", "share_user") + row[5:]
    assert activity_timeline._change_row(other, "")["helper"] is False
    sec = {
        "id": 2,
        "timestamp": 1.0,
        "event_type": "helper.refused",
        "status": "blocked",
        "actor_username": "helper-den",
    }
    assert activity_timeline._security_row({**sec, "details_json": '{"helper": true}'}, "")["helper"] is True
    assert activity_timeline._security_row({**sec, "details_json": '{"helper": "helper-den"}'}, "")["helper"] is False


def test_rules_read_addresses_as_the_router_does():
    assert helper_access.normal("/api/v1/fans/") == "/api/fans"
    assert helper_access.normal("/api/v1") == "/api"
    assert helper_access.area("/api/v1/fs/homes/sam/secret.txt") == "/api/fs"
    assert helper_access.refusal("put", "/api/v1/fans/board") is None
    assert helper_access.refusal("PATCH", "/api/fans/board") == "change"
    assert helper_access.refusal("GET", "/api/somewhere-new") == "read"
    assert (
        helper_access.time_over(None)
        and helper_access.time_over("soon")
        and not helper_access.time_over(time.time() + 9)
    )
    with pytest.raises(ValueError):
        helper_access.length_secs("30d")
    assert helper_access.is_helper(types.SimpleNamespace(role_id=helper_access.ROLE))


def test_the_role_is_seeded_and_reads_only():
    role = users_db.get_role(helper_access.ROLE)
    assert role and role["name"] == "Helper"
    assert all(s.endswith((":read", ":view")) for s in helper_access.SCOPES)


def test_no_read_a_helper_may_make_shows_a_stored_password_on_purpose():
    """Pages that reveal a stored secret (show_password=True and the like) stay closed to helpers,
    even inside an area they may read with a lent right."""
    import glob
    import re

    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    found = []
    for f in sorted(glob.glob(str(root / "backend" / "api" / "*.py"))):
        src = __import__("pathlib").Path(f).read_text(encoding="utf-8")
        for m in re.finditer(r'@router\.get\(\s*"([^"]+)"', src):
            body = src[m.end() : m.end() + 1500]
            nxt = body.find("@router.")
            body = body[: nxt if nxt > 0 else 1500]
            if re.search(r"show_password=True|show_secret|include_secret|reveal_secret", body):
                path = "/api" + m.group(1)
                if helper_access.refusal("GET", path) is None:
                    found.append(path)
    assert found == [], found
