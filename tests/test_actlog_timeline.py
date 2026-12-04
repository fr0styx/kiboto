"""Activity log: one timeline of the change record, the security log, File activity and the event
log; filters, paging, groups and exports on the server; nothing from a private home folder; My
activity shows a person their own entries only, whatever they ask for."""

import csv
import io
import json
import time

import pytest

from backend import db
from backend.services import activity_timeline as tl
from backend.services import change_record
from backend.users_db import (
    create_scoped_api_token,
    create_user,
    create_user_session,
    get_user_by_username,
    log_security_event,
    users_db_session,
)

HOMES = "/mnt/user/homes"
NOW = time.time()


@pytest.fixture(autouse=True)
def _fresh_stores(monkeypatch):
    db.init_db()
    change_record._reset_for_tests()
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: HOMES)
    with db.db_session() as conn:
        for table in ("change_record", "file_activity", "events"):
            conn.execute(f"DELETE FROM {table}")
    with users_db_session() as conn:
        conn.execute("DELETE FROM security_audit_log")
    yield
    change_record._reset_for_tests()


def _change(
    ts, user="kim", uid="u_kim", ip="192.0.2.21", device="Firefox on Windows", route="/api/storage/pools", **kw
):
    label, area, category = __import__("backend.services.change_labels", fromlist=["x"]).describe("POST", route)
    row = {
        "ts": ts,
        "user_id": uid,
        "username": user,
        "role": kw.get("role", "share_user"),
        "origin": kw.get("origin", "person"),
        "via": kw.get("via", ""),
        "ip": ip,
        "device": device,
        "method": "POST",
        "route": route,
        "path": kw.get("path", route),
        "label": label,
        "area": area,
        "category": category,
        "status": 200,
        "result": "ok",
        "cid": kw.get("cid", ""),
        "linked": kw.get("linked", ""),
    }
    with db.db_session() as conn:
        conn.execute(
            f"INSERT INTO change_record ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values())
        )


def _security(
    ts,
    event,
    user="kim",
    uid="u_kim",
    ip="192.0.2.21",
    ua="Mozilla/5.0 (Windows NT 10.0) Firefox/133.0",
    details=None,
    status="success",
):
    with users_db_session() as conn:
        conn.execute(
            "INSERT INTO security_audit_log (event_type, actor_id, actor_username, actor_ip, actor_user_agent, status,"
            " details_json, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (event, uid, user, ip, ua, status, json.dumps(details or {}), ts),
        )


def _file(ts, action, path, user="kim", ip="192.0.2.21", target="", via=""):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO file_activity (ts, username, ip, action, path, target, via) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ts, user, ip, action, path, target, via),
        )


def _event(eid, ts, kind, title, message="", level="info"):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO events (id, ts, last_ts, level, kind, link, title, message, details, count)"
            " VALUES (?, ?, ?, ?, ?, '', ?, ?, '', 1)",
            (eid, int(ts), int(ts), level, kind, title, message),
        )


def _seed():
    _change(NOW - 10)
    _security(NOW - 20, "auth.login.success")
    _file(NOW - 30, "delete", "/mnt/user/Docs/old.pdf")
    _event(7, NOW - 40, "backup_done", "Backup finished", "The nightly copy is done.")
    _change(
        NOW - 50,
        user="sam",
        uid="u_sam",
        ip="198.51.100.7",
        device="Safari on iPhone",
        route="/api/docker/catalog/{app_id}/deploy",
    )
    _security(
        NOW - 60,
        "auth.login.failure",
        user="sam",
        uid="u_sam",
        ip="198.51.100.7",
        status="failure",
        ua="Mozilla/5.0 (iPhone) Safari/605",
    )


def _keys(items):
    return [i["key"].split(":")[0] for i in items]


def test_one_list_newest_first_across_the_four_stores():
    _seed()
    items = tl.page(tl.Filters(homes=HOMES))["items"]
    assert _keys(items) == ["c", "s", "f", "e", "c", "s"]
    assert items[3]["trigger"] == "schedule" and items[3]["category"] == "storage"
    assert items[0]["text"] == "Made a storage pool" and items[0]["device"] == "Firefox on Windows"
    assert items[1]["category"] == "signins" and items[1]["device"] == "Firefox on Windows"


def test_paging_goes_on_exactly_where_the_page_ended():
    for n in range(7):
        _change(NOW - n)  # same second in two stores: the store breaks the tie
        _security(NOW - n, "auth.login.success")
    seen, cursor = [], ""
    while True:
        got = tl.page(tl.Filters(), limit=3, cursor=cursor)
        seen += [i["key"] for i in got["items"]]
        if not got["next"]:
            break
        cursor = got["next"]
    assert len(seen) == 14 and len(set(seen)) == 14
    assert tl.parse_cursor("nonsense") is None


def test_filters_person_address_device_category_trigger_and_text():
    _seed()

    def keys(**kw):
        return [i["key"][0] for i in tl.page(tl.Filters(homes=HOMES, **kw))["items"]]

    assert keys(person="SAM") == ["c", "s"]  # no event: it names no one
    assert keys(address="198.51.100") == ["c", "s"]
    assert keys(address="iPhone") == ["c", "s"]
    assert keys(address="Safari on iPhone") == ["c", "s"]
    assert keys(category="signins") == ["s", "s"]
    assert keys(category="files") == ["f"]
    assert keys(category="apps") == ["c"]
    assert keys(trigger="schedule") == ["e"]
    assert keys(trigger="person") == ["c", "s", "f", "c", "s"]
    assert keys(q="installed an app") == ["c"]  # the plain words count
    assert keys(q="nightly") == ["e"]
    assert keys(since=NOW - 35, until=NOW - 15) == ["s", "f"]


def test_a_linked_change_shows_once_as_its_security_event():
    _change(NOW - 1, linked="user.created", cid="c1")
    _security(NOW - 1, "user.created")
    assert _keys(tl.page(tl.Filters())["items"]) == ["s"]


def test_nothing_from_a_private_home_folder_shows_or_is_searched():
    _file(NOW - 1, "rename", f"{HOMES}/sam/diary-2026.txt", target=f"{HOMES}/sam/secret-plans.txt", user="sam")
    _event(3, NOW - 2, "fm_copy_done", "Copied", f"Copied {HOMES}/sam/tax-return.pdf to /mnt/user/Docs")
    _security(NOW - 3, "worm_break_glass_delete", details={"path": f"{HOMES}/sam/medical/scan.pdf"})
    items = tl.page(tl.Filters(homes=HOMES))["items"]
    text = json.dumps(items, ensure_ascii=False)
    for name in ("diary-2026", "secret-plans", "tax-return", "medical", "scan.pdf"):
        assert name not in text
    assert f"{HOMES}/sam/…" in text
    assert tl.page(tl.Filters(homes=HOMES, q="diary"))["items"] == []


def test_groups_by_person_and_by_address():
    _seed()
    people = {g["key"]: g["count"] for g in tl.groups(tl.Filters(), "person")}
    assert people == {"kim": 3, "sam": 2}
    addresses = tl.groups(tl.Filters(category="signins"), "address")
    assert {g["key"] for g in addresses} == {"192.0.2.21", "198.51.100.7"}


def test_new_entries_since_the_last_look():
    _seed()
    marks = tl.newest_ids()
    _change(NOW, route="/api/security/firewall")
    _file(NOW, "upload", "/mnt/user/Docs/new.pdf")
    rows, newer = tl.newer(marks, 100, HOMES)
    assert [r["source"] for r in rows] == ["change", "file"] or [r["source"] for r in rows] == ["file", "change"]
    assert tl.newer(newer, 100, HOMES)[0] == []


# ---- the API


def _signed_in(client, name, role="share_user"):
    user = get_user_by_username(name) or create_user(name, name, "GoodPass123!", role_id=role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.30", user_agent="Mozilla/5.0 Firefox/133.0")
    return user, {"Authorization": f"Bearer {token}"}


def test_the_activity_screen_is_for_administrators_and_auditors(client, auth_headers):
    _seed()
    _u, kid = _signed_in(client, "tl_kid")
    assert client.get("/api/activity", headers=kid).status_code == 403
    _a, auditor = _signed_in(client, "tl_auditor", role="auditor")
    r = client.get("/api/activity?category=signins&limit=1", headers=auditor)
    assert r.status_code == 200 and len(r.json()["items"]) == 1 and r.json()["next"]
    assert client.get("/api/activity?category=nonsense", headers=auth_headers).status_code == 400
    assert client.get("/api/activity/groups?by=address", headers=auth_headers).json()["groups"]


def test_export_holds_exactly_what_is_filtered_and_is_recorded(client, auth_headers):
    _seed()
    r = client.get("/api/activity/export?format=csv&person=sam", headers=auth_headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert rows[0][0] == "time_utc" and len(rows) == 3 and all(row[5] == "sam" for row in rows[1:])
    j = client.get("/api/activity/export?format=json&category=files", headers=auth_headers).json()
    assert j["filters"] == {"category": "files"} and [i["store"] for i in j["items"]] == ["file"]
    with users_db_session(readonly=True) as conn:
        logged = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE event_type = 'activity.exported' ORDER BY id"
        ).fetchall()
    assert [json.loads(x[0])["format"] for x in logged] == ["csv", "json"]


def test_my_activity_is_mine_whatever_is_asked(client):
    lee, headers = _signed_in(client, "tl_lee")
    other, _h = _signed_in(client, "tl_other")
    _change(NOW - 1, user="tl_lee", uid=lee["id"])
    _security(NOW - 2, "auth.login.success", user="tl_lee", uid=lee["id"])
    _file(NOW - 3, "upload", "/mnt/user/Docs/lee.pdf", user="tl_lee")
    _change(NOW - 4, user="tl_other", uid=other["id"])
    _security(NOW - 5, "auth.login.success", user="tl_other", uid=other["id"])
    _file(NOW - 6, "upload", "/mnt/user/Docs/other.pdf", user="tl_other")
    _event(9, NOW - 7, "backup_done", "Backup finished")
    mine = client.get("/api/activity/mine", headers=headers).json()["items"]
    assert len(mine) == 3 and {i["person"] for i in mine} == {"tl_lee"}
    for trick in (
        f"?person=tl_other&user_id={other['id']}",
        "?username=tl_other&address=192.0.2.21",
        f"?user={other['id']}&sources=event",
    ):
        got = client.get("/api/activity/mine" + trick, headers=headers).json()["items"]
        assert {i["person"] for i in got} == {"tl_lee"} and len(got) == 3


def test_my_activity_needs_a_person_not_a_token(client):
    admin = get_user_by_username("admin")
    raw, _m = create_scoped_api_token(admin["id"], "script", scopes=["*"])
    assert client.get("/api/activity/mine", headers={"Authorization": f"Bearer {raw}"}).status_code == 403
