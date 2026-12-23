"""Several Kiboto boxes from one place (ADR 0030), batch M4: Open Box B.

The console box asks the managed box for a single-use pass (`manage.pass`) for the person's linked
account there and opens that box's page with it in the fragment; the page posts it to /api/auth/box-pass.
The pass lasts a minute, is used once and is checked again when used; it counts as the managed box's second
sign-in step only when the person finished one on the console box in the last 12 hours. The session it
makes is not remembered, ends within 8 hours and asks that box's own password before its sensitive pages
(backend/box_session.py). Two boxes live in one test, as in tests/test_multi3_boxes.py."""

import json
import time

import pytest

from backend import box_session, users_db
from backend.services import boxes, boxes_act, boxes_ask, boxes_pass, peer_link
from tests.test_multi1_boxes import PASSWORD, A, B
from tests.test_multi2_boxes import readings, said  # noqa: F401  (fixtures)
from tests.test_multi3_boxes import ACTOR, ADMIN_ID, _linked, _refused, _user, at_once, logged, two  # noqa: F401

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture(autouse=True)
def fresh():
    boxes_pass.forget()
    yield
    boxes_pass.forget()


@pytest.fixture
def home(monkeypatch):
    """Requests come from the home network (the test client's address is no real one)."""
    monkeypatch.setattr(boxes, "from_home_or_tailnet", lambda address: True)


def _pass(url):
    assert "#kb-box-pass=" in url and "?" not in url  # in the fragment: no server, proxy or Referer sees it
    return url.split("#kb-box-pass=", 1)[1]


def _opened(two, user=None, stepped=False):
    """Sam on A is linked to `user` on B; A asks B for a pass. Returns (pass, user)."""
    two.managed()
    user = _linked(two, user)
    two.be(A)
    return _pass(boxes_ask.open_box(B, ACTOR, stepped)["url"]), user


# --- the operation ------------------------------------------------------------------------------------
def test_the_pass_operation_needs_manage():
    assert peer_link.OPS["manage.pass"][1] == "manage"


def test_a_pass_opens_the_linked_account_once(two, logged):
    value, user = _opened(two)
    assert len(value) >= 43  # 256 bits
    two.be(B)
    found = boxes_pass.use(value)
    assert found["user"]["id"] == user["id"] and found["their_name"] == "sam" and found["stepped"] is False
    assert found["box"]["name"] == "attic" and found["box"]["id"] == A
    assert found["box"]["fingerprint"].startswith("kb-")
    with pytest.raises(boxes_pass.PassRefused) as e:
        boxes_pass.use(value)
    assert e.value.key == "no_pass"
    opened = [d for ev, _a, d in logged if ev == "boxes.opened"]
    assert opened and opened[0]["box"] == "cellar" and opened[0]["result"] == "opened"
    assert value not in json.dumps(logged)  # the pass never reaches a log


def test_the_second_step_goes_along(two):
    value, _ = _opened(two, stepped=True)
    two.be(B)
    assert boxes_pass.use(value)["stepped"] is True


def test_a_pass_lasts_a_minute(two, monkeypatch):
    value, _ = _opened(two)
    two.be(B)
    later = time.time() + boxes_pass.PASS_SECS + 1
    monkeypatch.setattr(boxes_pass.time, "time", lambda: later)
    with pytest.raises(boxes_pass.PassRefused) as e:
        boxes_pass.use(value)
    assert e.value.key == "no_pass"


def test_everything_is_checked_again_when_the_pass_is_used(two):
    value, user = _opened(two)
    two.be(B)
    boxes.set_grants(A, True, True, True, "sam")  # paused meanwhile
    with pytest.raises(boxes_pass.PassRefused) as e:
        boxes_pass.use(value)
    assert e.value.key == "not_allowed"

    boxes.set_grants(A, True, True, False, "sam")
    two.be(A)
    value = _pass(boxes_ask.open_box(B, ACTOR, False)["url"])
    two.be(B)
    with users_db.users_db_session(None) as conn:
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (user["id"],))
    with pytest.raises(boxes_pass.PassRefused) as e:
        boxes_pass.use(value)
    assert e.value.key == "account_off"

    with users_db.users_db_session(None) as conn:
        conn.execute("UPDATE users SET status = 'active' WHERE id = ?", (user["id"],))
    two.be(A)
    value = _pass(boxes_ask.open_box(B, ACTOR, False)["url"])
    two.be(B)
    other = _user()
    boxes_act._edit(  # linked to another account meanwhile  # noqa: SLF001
        boxes_act.ACCOUNTS_FILE, lambda data: data[A][ADMIN_ID].update(local=other["id"])
    )
    with pytest.raises(boxes_pass.PassRefused) as e:
        boxes_pass.use(value)
    assert e.value.key == "not_linked_account"

    two.be(A)
    value = _pass(boxes_ask.open_box(B, ACTOR, False)["url"])
    two.be(B)
    boxes_act.drop_mapping(A, ADMIN_ID, tell=False)  # unlinked meanwhile
    with pytest.raises(boxes_pass.PassRefused) as e:
        boxes_pass.use(value)
    assert e.value.key == "not_linked_account"


def test_a_removed_account_is_unlinked(two):
    two.managed()
    user = _linked(two)
    two.be(B)
    with users_db.users_db_session(None) as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user["id"],))
    two.be(A)
    e = _refused(boxes_ask.open_box, B, ACTOR, False)
    assert e.key == "boxes_not_linked_account" and e.status == 403
    two.be(B)
    assert boxes_act.mapping(A, ADMIN_ID) is None


def test_no_pass_without_a_link_or_manage(two):
    two.managed()
    e = _refused(boxes_ask.open_box, B, ACTOR, False)
    assert e.key == "boxes_not_linked_account" and e.status == 403
    two.be(B)
    boxes.set_grants(A, True, False, False, "sam")
    two.be(A)
    e = _refused(boxes_ask.open_box, B, ACTOR, False)
    assert e.key == "boxes_not_allowed"
    two.be(A)
    e = _refused(boxes_ask.open_box, B, {"uid": "no such one!", "username": "x"}, False)
    assert e.key in ("boxes_not_allowed", "boxes_bad_request")


@pytest.mark.parametrize("role", ["kid", "guest"])
def test_a_kid_or_guest_account_there_is_never_opened(two, role):
    two.managed()
    user = _linked(two)
    two.be(B)
    with users_db.users_db_session(None) as conn:
        conn.execute("UPDATE users SET role_id = ? WHERE id = ?", (role, user["id"]))
    two.be(A)
    assert _refused(boxes_ask.open_box, B, ACTOR, False).key == "boxes_account_off"


def test_a_friends_box_never_gets_a_pass(two):
    two.managed()
    _linked(two)
    two.friends_on(A, B)
    two.be(B)
    two.write_link(B, A, origin="federation", grants=["manage"])  # by hand: still nothing
    two.be(A)
    assert _refused(boxes_ask.open_box, B, ACTOR, False).key == "boxes_not_allowed"


def test_the_op_refuses_what_the_link_check_would_miss(two):
    """The handler checks the household and the switch itself too (a bug elsewhere gives nothing)."""
    two.managed()
    two.be(B)
    rec = dict(peer_link.link(A) or {})
    with pytest.raises(peer_link.LinkError) as e:
        boxes_pass._op_pass(A, {"actor": ACTOR}, {**rec, "origin": "federation"})  # noqa: SLF001
    assert e.value.key == "not_household"
    boxes.set_enabled(False, "sam")
    with pytest.raises(peer_link.LinkError) as e:
        boxes_pass._op_pass(A, {"actor": ACTOR}, rec)  # noqa: SLF001
    assert e.value.key == "off"


def test_ten_passes_a_minute(two):
    two.managed()
    _linked(two)
    two.be(A)
    for _ in range(boxes_pass.PASSES_PER_MIN):
        boxes_ask.open_box(B, ACTOR, False)
    e = _refused(boxes_ask.open_box, B, ACTOR, False)
    assert e.key == "boxes_busy" and e.status == 429


def test_passes_kept_are_bounded(two, monkeypatch):
    monkeypatch.setattr(boxes_pass, "PASSES_MAX", 2)
    monkeypatch.setattr(boxes_pass, "PASSES_PER_MIN", 99)
    first, _ = _opened(two)
    two.be(A)
    for _ in range(2):
        boxes_ask.open_box(B, ACTOR, False)
    two.be(B)
    with pytest.raises(boxes_pass.PassRefused):
        boxes_pass.use(first)  # the oldest went first


def test_a_box_that_gives_no_pass(two, monkeypatch):
    two.managed()
    _linked(two)
    two.be(A)
    monkeypatch.setattr(peer_link, "call", lambda peer, op, args=None: {"pass": "short"})
    e = _refused(boxes_ask.open_box, B, ACTOR, False)
    assert e.key == "boxes_refused"


# --- box_session -------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "path", "held"),
    [
        ("GET", "/api/users", False),
        ("POST", "/api/users", True),
        ("PUT", "/api/v1/users/u1", True),
        ("GET", "/api/terminal/sessions", True),
        ("GET", "/api/system/machine/key", True),
        ("GET", "/api/vms/v1/console/token", True),
        ("POST", "/api/vms/v1/console/token", True),
        ("POST", "/api/storage/pools/tank/erase", True),
        ("DELETE", "/api/storage/shares/photos", True),
        ("PUT", "/api/security/firewall", True),
        ("POST", "/api/boxes/managers/eeeeeeeeeeeeeeee", True),
        ("POST", "/api/boxes/eeeeeeeeeeeeeeee/open", True),
        ("POST", "/api/boxes/eeeeeeeeeeeeeeee/actions", False),
        ("GET", "/api/storage/pools", False),
        ("POST", "/api/docker/containers/immich/action", False),
        ("POST", "/api/auth/box-session/confirm", False),
        ("GET", "/api/auth/me", False),
        ("POST", "/api/fs/upload", False),
        ("POST", "/api/music/own/passwords", True),
        ("POST", "/api/v1/calendar/phones", True),
        ("POST", "/api/videos/tv/me/password", True),
        ("POST", "/api/storage/replication/jobs/j1/forget-host-key", True),
    ],
)
def test_what_asks_the_password_here(method, path, held):
    assert box_session.sensitive(method, path) is held
    sess = {"from_box": A}
    assert box_session.refused(method, path, sess) is held
    assert box_session.refused(method, path, {"from_box": ""}) is False
    assert box_session.refused("OPTIONS", path, sess) is False


def test_which_sessions_finished_a_second_step():
    now = time.time()
    assert box_session.stepped({"stepped_at": now - 60}, now) is True
    assert box_session.stepped({"stepped_at": now - box_session.STEPPED_SECS - 1}, now) is False
    assert box_session.stepped({"stepped_at": 0}, now) is False
    assert box_session.stepped({"stepped_at": "x"}, now) is False
    assert box_session.stepped({"stepped_at": now + 600}, now) is False  # a clock that jumped
    assert box_session.stepped({"stepped_at": now, "from_box": A}, now) is False  # never passed on
    assert box_session.stepped(None, now) is False
    assert box_session.opened_from(None) == "" and box_session.normal("/api/v1") == "/api"


def test_a_sessions_row_from_before_the_columns():
    assert users_db._column({}, "from_box", "") == ""  # noqa: SLF001
    assert users_db._column({"from_box": A}, "from_box", "") == A  # noqa: SLF001
    assert users_db.confirm_box_session("") is False


def test_old_session_tables_get_the_columns(tmp_path):
    import sqlite3

    from backend import db_schema

    conn = sqlite3.connect(tmp_path / "users.db")
    conn.execute("CREATE TABLE sessions (session_id_hash TEXT PRIMARY KEY, locked_at REAL DEFAULT 0)")
    added = db_schema.ensure_columns(conn, "users.db")
    assert "sessions.from_box" in added and "sessions.stepped_at" in added


# --- the routes ----------------------------------------------------------------------------------------
def _session(token):
    return {"Authorization": f"Bearer {token}"}


def test_open_box_b_end_to_end(client, auth_headers, two, home, logged):
    two.managed()
    user = _linked(two)
    two.be(A)
    r = client.post(f"/api/boxes/{B}/open", headers=auth_headers)
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith("https://cellar.tail1234.ts.net/#kb-box-pass=")
    value = _pass(url)
    two.be(B)
    r = client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["id"] == user["id"] and body["token"] and body["page_key"]
    cookie = r.headers["set-cookie"]
    assert f"Max-Age={box_session.SECS}" in cookie and "HttpOnly" in cookie
    with users_db.users_db_session(None) as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE user_id = ? ORDER BY created_at DESC LIMIT 1", (user["id"],)
        ).fetchone()
    assert row["from_box"] == A and row["is_remembered"] == 0 and row["stepped_at"] == 0
    assert row["expires_at"] - row["created_at"] == pytest.approx(box_session.SECS, abs=5)
    me = client.get("/api/auth/me", headers=_session(body["token"])).json()
    assert me["id"] == user["id"] and me["opened_from"] == "attic"
    with users_db.users_db_session(None) as conn:
        found = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE actor_id = ? AND event_type = 'auth.login.success' "
            "ORDER BY id DESC LIMIT 1",
            (user["id"],),
        ).fetchone()
    signed = json.loads(found[0])
    assert signed["method"] == "box_pass" and signed["from_box"] == "attic" and value not in found[0]
    r = client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN)
    assert r.status_code == 401 and r.json()["error"] == "box_pass_no_pass"
    assert value not in json.dumps(logged)


def test_the_sensitive_pages_ask_the_password_here(client, two, home):
    value, user = _opened(two, _user())
    two.be(B)
    token = client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN).json()["token"]
    h = _session(token)
    assert client.get("/api/users", headers=h).status_code == 200  # reading a page is fine
    r = client.post("/api/users", json={"username": "x"}, headers=h)
    assert r.status_code == 403 and r.json()["error"] == box_session.CONFIRM
    assert client.get("/api/system/machine/key", headers=h).json()["error"] == box_session.CONFIRM
    r = client.post("/api/auth/box-session/confirm", json={}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed"
    r = client.post("/api/auth/box-session/confirm", json={"current_password": "nope"}, headers=h)
    assert r.status_code == 403
    r = client.post("/api/auth/box-session/confirm", json={"current_password": "Den-Pass-12345"}, headers=h)
    assert r.json() == {"ok": True, "confirmed": True}
    r = client.post("/api/users", json={"username": "x"}, headers=h)
    assert r.json().get("error") != box_session.CONFIRM
    assert client.get("/api/auth/me", headers=h).json()["opened_from"] == ""
    # a session signed in here never asks
    r = client.post("/api/auth/box-session/confirm", json={}, headers=h)
    assert r.json() == {"ok": True, "confirmed": False}


def test_the_password_holds_after_a_restart(client, two, home):
    value, _ = _opened(two, _user())
    two.be(B)
    token = client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN).json()["token"]
    with users_db._SESSION_CACHE_LOCK:  # noqa: SLF001
        users_db._SESSION_CACHE.clear()  # noqa: SLF001
    r = client.post("/api/users", json={"username": "x"}, headers=_session(token))
    assert r.json()["error"] == box_session.CONFIRM  # read again from the table


def test_a_second_step_here_needs_one_there(client, two, home, logged):
    value, user = _opened(two, _user())
    two.be(B)
    with users_db.users_db_session(None) as conn:
        conn.execute("UPDATE users SET mfa_enabled = 1 WHERE id = ?", (user["id"],))
    r = client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN)
    assert r.status_code == 401 and r.json()["error"] == "box_pass_second_step" and r.json()["box"] == "attic"
    assert [d["reason"] for ev, _a, d in logged if ev == "boxes.pass_refused"] == ["second_step"]
    two.be(A)
    value = _pass(boxes_ask.open_box(B, ACTOR, True)["url"])
    two.be(B)
    assert client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN).status_code == 200


def test_box_pass_only_from_home_and_this_page(client, two, monkeypatch):
    value, _ = _opened(two, _user())
    two.be(B)
    monkeypatch.setattr(boxes, "from_home_or_tailnet", lambda address: False)
    r = client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN)
    assert r.status_code == 403 and r.json()["error"] == "box_pass_outside"
    monkeypatch.setattr(boxes, "from_home_or_tailnet", lambda address: True)
    r = client.post("/api/auth/box-pass", json={"pass": value}, headers={"Origin": "https://elsewhere.example"})
    assert r.status_code == 403 and r.json()["error"] == "csrf_blocked"
    assert client.post("/api/auth/box-pass", json={"pass": value}, headers=ORIGIN).status_code == 200


def test_box_pass_ten_a_minute(client, two, home):
    two.be(B)
    codes = [client.post("/api/auth/box-pass", json={"pass": "z" * 43}, headers=ORIGIN).status_code for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429


def test_open_route_second_step_and_who_may(client, two, monkeypatch):
    from tests.test_docker_unmask import _token_for

    two.managed()
    _linked(two)
    two.be(A)
    token = users_db.create_user_session(ADMIN_ID, "admin", stepped_at=time.time())
    r = client.post(f"/api/boxes/{B}/open", headers=_session(token))
    assert r.status_code == 200, r.text
    two.be(B)
    assert boxes_pass.use(_pass(r.json()["url"]))["stepped"] is True
    two.be(A)
    kid = _token_for(client, "kid" + str(int(time.time() * 1000) % 100000), "kid")
    assert client.post(f"/api/boxes/{B}/open", headers=kid).status_code == 403
    assert client.post("/api/boxes/nope/open", headers=_session(token)).status_code == 404
    monkeypatch.setattr(
        peer_link, "_post", lambda url, env: (_ for _ in ()).throw(peer_link.LinkError("unreachable", "x"))
    )
    r = client.post(f"/api/boxes/{B}/open", headers=_session(token))
    assert r.status_code == 503 and r.json()["error"] == "boxes_not_sure"


def test_a_second_step_sign_in_is_noted_on_the_session(client, monkeypatch):
    """The sign-in with a code marks the session (what Open Box B reads); a password alone does not."""
    from starlette.requests import Request

    from backend.api.auth import build_session_response

    scope = {"type": "http", "method": "POST", "path": "/api/auth/login", "headers": [], "client": ("192.0.2.4", 1)}
    user = users_db.get_user_by_id(ADMIN_ID)
    for method, stepped in (("totp", True), ("password", False)):
        out = build_session_response(user, True, Request(scope), method)
        token = json.loads(out.body)["token"]
        sess = users_db.validate_user_session(token)
        assert (sess["stepped_at"] > 0) is stepped and sess["from_box"] == ""
        assert sess["is_remembered"] is True


def test_the_new_routes_are_described(client, auth_headers):
    r = client.post("/api/auth/box-pass", json={}, headers=ORIGIN)
    assert r.status_code == 422
    client.cookies.clear()
    assert client.post("/api/auth/box-session/confirm", json={}, headers=ORIGIN).status_code == 401
    assert PASSWORD


def test_box_session_covers_light_containers_and_locked_notes():
    sess = {"from_box": "box-a"}
    # ANY: container screen and desktop refused for all methods
    for method in ("GET", "POST", "DELETE"):
        assert box_session.refused(method, "/api/containers/dev/screen", sess) is True
        assert box_session.refused(method, "/api/containers/dev/screen/token", sess) is True
        assert box_session.refused(method, "/api/containers/dev/screen/ws", sess) is True
        assert box_session.refused(method, "/api/containers/dev/desktop", sess) is True
    # CHANGES: container mutations and locked notes mutations refused, container list read allowed
    assert box_session.refused("GET", "/api/containers", sess) is False
    assert box_session.refused("POST", "/api/containers", sess) is True
    assert box_session.refused("DELETE", "/api/containers/dev", sess) is True
    assert box_session.refused("POST", "/api/notes/locked/nb1/open", sess) is True
    assert box_session.refused("POST", "/api/notes/locked/nb1/lock", sess) is True
