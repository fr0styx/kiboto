"""Activity log: every change made through the API is recorded by itself, without bodies or secrets,
batched off the request path, de-duplicated against hand-written security events, kept a year,
and capped with an alert before anything is dropped early."""

import os
import re
import sqlite3
import sys
import time

import pytest

from backend import config, db
from backend.services import change_labels, change_record
from backend.users_db import create_user, create_user_session, get_user_by_username, users_db_session

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def _fresh_record(monkeypatch):
    db.init_db()
    change_record._reset_for_tests()
    with db.db_session() as conn:
        conn.execute("DELETE FROM change_record")
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)  # the test flushes itself
    # Recording an alert change must not leave a poller reading the next test's databases.
    monkeypatch.setattr("backend.services.activity_watch._spawn", lambda stop_event: None)
    yield
    change_record._reset_for_tests()


def _rows(where="1=1", args=()):
    change_record.flush()
    with db.db_read_session() as conn:
        cols = [c[1] for c in conn.execute("PRAGMA table_info(change_record)")]
        return [
            dict(zip(cols, r, strict=True)) for r in conn.execute(f"SELECT * FROM change_record WHERE {where}", args)
        ]


def _person(name, role="share_user"):
    return get_user_by_username(name) or create_user(name, name, "GoodPass123!", role_id=role)


def _signed_in(client, name, role="share_user", ua="Mozilla/5.0 (Windows NT 10.0) Firefox/133.0"):
    user = _person(name, role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.10", user_agent=ua)
    return user, {"Authorization": f"Bearer {token}", "User-Agent": ua}


def test_a_change_is_recorded_with_who_where_what_and_how_it_ended(client, auth_headers):
    r = client.put(
        "/api/activity/alerts?secret=hunter2",
        json={"alerts": {"block_added": True}},
        headers={**auth_headers, "User-Agent": "Mozilla/5.0 (Macintosh) Safari/605.1", "Cookie": "kb=zzz-cookie"},
    )
    assert r.status_code == 200, r.text
    rows = _rows()
    assert len(rows) == 1
    row = rows[0]
    assert row["method"] == "PUT" and row["route"] == "/api/activity/alerts" and row["path"] == "/api/activity/alerts"
    assert row["username"] == "admin" and row["origin"] == "person" and row["role"] == "admin"
    assert row["device"] == "Safari on Mac" and row["ip"]
    assert (row["label"], row["area"], row["category"]) == ("activity_alerts", "security", "settings")
    assert row["status"] == 200 and row["result"] == "ok"
    assert row["cid"] and row["cid"] == r.headers["X-Correlation-ID"]
    stored = repr(rows)
    for secret in ("hunter2", "zzz-cookie", "block_added", auth_headers["Authorization"][7:]):
        assert secret not in stored  # no query string, cookie, body or token


def test_reads_skipped_routes_and_strangers_are_not_recorded(client, auth_headers):
    client.get("/api/activity/settings", headers=auth_headers)
    client.put("/api/auth/me/preferences", json={"events_seen": 1}, headers=auth_headers)  # on the skip list
    client.post("/api/auth/login", json={"password": "wrong"})  # nobody signed in
    client.put("/api/activity/alerts", json={"alerts": {}})  # refused before a route: 401
    assert _rows() == []


def test_a_refused_change_is_recorded_as_refused_with_secret_path_parts_hidden(client, auth_headers):
    r = client.delete("/api/tokens/zat_abcdefghijklmnopqrstuvwxyz", headers=auth_headers)
    assert r.status_code >= 400
    row = _rows()[0]
    assert row["route"] == "/api/tokens/{token_id}" and row["path"] == "/api/tokens/…"
    assert row["result"] == "refused" and row["label"] == "token_remove"
    assert "zat_abcdef" not in repr(row)


def test_the_v1_alias_is_the_same_route(client, auth_headers):
    client.put("/api/v1/activity/alerts", json={"alerts": {}}, headers=auth_headers)
    assert _rows()[0]["route"] == "/api/activity/alerts"


def test_an_api_token_is_named_and_counts_as_an_app(client):
    from backend.users_db import create_scoped_api_token

    admin = get_user_by_username("admin")
    raw, _meta = create_scoped_api_token(admin["id"], "home-assistant-bridge", scopes=["*"])
    client.put("/api/activity/alerts", json={"alerts": {}}, headers={"Authorization": f"Bearer {raw}"})
    row = _rows()[0]
    assert row["origin"] == "app" and row["via"] == "home-assistant-bridge"
    assert raw not in repr(row)


def test_a_hand_written_security_event_links_its_change(client, auth_headers):
    r = client.post(
        "/api/users",
        json={"username": "linked_lou", "password": "Long-Enough-Pass-41!", "role_id": "share_user"},
        headers=auth_headers,
    )
    assert r.status_code in (200, 201), r.text
    row = _rows("route = '/api/users'")[0]
    assert "user.created" in row["linked"]
    with users_db_session(readonly=True) as conn:
        cid = conn.execute(
            "SELECT correlation_id FROM security_audit_log WHERE event_type = 'user.created' ORDER BY id DESC"
        ).fetchone()[0]
    assert cid == row["cid"]


def test_a_reused_correlation_id_cannot_hide_a_change(client, auth_headers):
    client.post("/api/auth/login", json={"password": "wrong"}, headers={"X-Correlation-ID": "abc123abc123"})
    client.put(
        "/api/activity/alerts", json={"alerts": {}}, headers={**auth_headers, "X-Correlation-ID": "abc123abc123"}
    )
    assert _rows()[0]["linked"] == ""


def test_recording_never_fails_or_holds_up_a_request(client, auth_headers, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(change_labels, "skipped", broken)
    r = client.put("/api/activity/alerts", json={"alerts": {}}, headers=auth_headers)
    assert r.status_code == 200
    assert change_record.note({"method": "POST"}, 200) is False  # nonsense in, nothing out


def test_a_store_error_is_counted_not_raised(monkeypatch):
    change_record._queue.append(
        (time.time(), "u1", "kim", "", "person", "", "192.0.2.4", "", "POST", "/api/x", "/api/x", 200, "", "")
    )

    def broken():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(change_record, "_open", broken)
    assert change_record.flush() == 0
    assert change_record.status()["lost"] == 1


def test_a_full_queue_drops_and_counts(monkeypatch):
    monkeypatch.setattr(change_record, "QUEUE_MAX", 1)
    scope = {
        "method": "POST",
        "path": "/api/x",
        "state": {"session": {"user_id": "u", "username": "kim"}},
        "route": None,
        "headers": [],
    }
    monkeypatch.setattr("backend.request_metrics.route_template", lambda s: "/api/storage/pools")
    assert change_record.note(scope, 200) is True
    assert change_record.note(scope, 200) is False
    assert change_record.status()["lost"] == 1


def test_a_file_path_route_keeps_only_its_template():
    assert (
        change_record._concrete("/api/fs/raw/{path:path}", "/api/fs/raw/homes/sam/diary.txt")
        == "/api/fs/raw/{path:path}"
    )
    assert (
        change_record._concrete("/api/v1/storage/shares/{name}", "/api/v1/storage/shares/media")
        == "/api/storage/shares/media"
    )
    assert change_record._concrete("/api/invite/{token}/accept", "/api/invite/abc/accept") == "/api/invite/…/accept"


def test_entries_past_the_retention_go_at_most_hourly(monkeypatch):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO change_record (ts, method, route) VALUES (?, 'POST', '/api/old')", (time.time() - 400 * 86400,)
        )
    monkeypatch.setattr(config, "AUDIT_RETENTION_DAYS", 365)
    change_record._queue.append(
        (time.time(), "u1", "kim", "", "person", "", "192.0.2.4", "", "POST", "/api/new", "/api/new", 200, "", "")
    )
    assert [r["route"] for r in _rows()] == ["/api/new"]


def test_the_size_cap_alerts_before_it_drops_anything(monkeypatch):
    calls = []
    monkeypatch.setattr(change_record, "MAX_ROWS", 10)
    monkeypatch.setattr(change_record, "_alert_nearly_full", lambda rows, dropping: calls.append(("alert", rows)))
    with db.db_session() as conn:
        conn.executemany(
            "INSERT INTO change_record (ts, method, route) VALUES (?, 'POST', ?)",
            [(time.time() - 100 + n, f"/api/r{n}") for n in range(9)],
        )
    item = (time.time(), "u1", "kim", "", "person", "", "", "", "POST", "/api/new", "/api/new", 200, "", "")
    change_record._queue.append(item)
    change_record.flush()  # 10 rows: at 90 %, the alert, nothing dropped
    assert calls == [("alert", 10)] and change_record.status()["dropped_early"] == 0
    change_record._state["pruned"] = 0.0
    change_record._queue.extend([item, item])
    change_record.flush()  # 12 rows: already alerted today; the two oldest go
    assert change_record.status()["dropped_early"] == 2
    routes = [r["route"] for r in _rows()]
    assert len(routes) == 10 and "/api/r0" not in routes and "/api/r1" not in routes


def test_a_cap_reached_at_once_still_alerts_first(monkeypatch):
    order = []
    monkeypatch.setattr(change_record, "MAX_ROWS", 2)
    monkeypatch.setattr(change_record, "_alert_nearly_full", lambda rows, dropping: order.append(("alert", dropping)))
    item = (time.time(), "u1", "kim", "", "person", "", "", "", "POST", "/api/new", "/api/new", 200, "", "")
    change_record._queue.extend([item] * 5)
    change_record.flush()
    assert order == [("alert", True)] and change_record.status()["dropped_early"] == 3


def test_the_nearly_full_alert_goes_through_the_notifications(monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **k: sent.append((a, k)))

    class Now:
        def __init__(self, target, name, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(change_record.threading, "Thread", Now)
    change_record._alert_nearly_full(950, dropping=False)
    (args, kw) = sent[0]
    assert "nearly full" in args[0] and kw["text"]["title_key"] == "ev.activity_full.title" and kw["level"] == "warning"


def test_erasing_someone_keeps_their_changes_under_a_pseudonym():
    change_record._queue.append(
        (
            time.time(),
            "u_erase",
            "erin",
            "",
            "person",
            "",
            "192.0.2.4",
            "Firefox",
            "POST",
            "/api/x",
            "/api/x",
            200,
            "",
            "",
        )
    )
    change_record.flush()
    assert change_record.forget_user("u_erase", "erased-abc") == 1
    row = _rows()[0]
    assert (row["username"], row["ip"], row["device"]) == ("erased-abc", "", "")


# ---- the label and skip tables


def _real_routes():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import openapi_snapshot

    schema = openapi_snapshot.current()
    routes = set()
    for path, ops in schema["paths"].items():
        for method in ops:
            routes.add((method.upper(), change_labels.route_key(path)))
    with open(os.path.join(ROOT, "backend", "main.py"), encoding="utf-8") as fh:
        for m in re.finditer(r'@app\.(post|put|delete|patch)\(\s*"([^"]+)"', fh.read()):
            routes.add((m.group(1).upper(), m.group(2)))  # routes kept out of the API document
    return routes


def test_every_skipped_and_labelled_route_names_a_real_route():
    routes = _real_routes()
    assert [k for k in change_labels.SKIP if k not in routes] == []
    assert [k for k in change_labels.LABELS if k not in routes] == []
    assert all(why for why in change_labels.SKIP.values())


def test_every_area_of_the_api_has_its_words_and_category():
    segments = {p.split("/")[2] for m, p in _real_routes() if p.startswith("/api/") and m in change_record.METHODS}
    assert sorted(s for s in segments if s not in change_labels.SEGMENTS and "{" not in s) == []
    assert all(cat in change_labels.CATEGORIES for _w, cat in change_labels.AREAS.values())
    assert change_labels.describe("POST", "/api/v1/storage/pools") == ("pool_add", "storage", "storage")
    assert change_labels.describe("POST", "/api/nowhere/x") == ("", "other", "system")
    assert change_labels.english("", "network") == "Changed network settings"
    assert change_labels.describe("POST", "/redfish/v1/Systems/1/Actions") == ("", "hardware", "system")


def test_label_keys_are_unique():
    keys = [k for k, _t in change_labels.LABELS.values()]
    assert len(keys) == len(set(keys))
