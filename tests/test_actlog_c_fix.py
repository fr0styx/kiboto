"""Activity log audit fixes: a home folder's file names never show, even with spaces, commas or
quotes in them; a deleted or moved shared folder's recording setting does not carry over; a change
is hidden only behind a security line that names the same person; a search never looks inside a
home folder in any store."""

import csv
import io
import json
import os
import time

import pytest

from backend import db
from backend.services import activity_timeline as tl
from backend.services import change_record, samba_engine, share_activity, smb_audit
from backend.services.samba_engine import SambaShareConfig
from backend.users_db import log_security_event, users_db_session

HOMES = "/mnt/user/homes"
NOW = time.time()
SECRETS = ("Divorce papers", "papers.pdf", "Taxes 2026", "return.pdf", "secret.txt", "a,b", "draft", "v2.txt")


@pytest.fixture(autouse=True)
def _fresh(tmp_path, monkeypatch):
    db.init_db()
    change_record._reset_for_tests()
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: HOMES)
    monkeypatch.setattr(share_activity, "_file", lambda: str(tmp_path / "share_activity.json"))
    share_activity._reset_for_tests()
    with db.db_session() as conn:
        for table in ("change_record", "file_activity", "events"):
            conn.execute(f"DELETE FROM {table}")
    with users_db_session() as conn:
        conn.execute("DELETE FROM security_audit_log")
    yield
    change_record._reset_for_tests()
    share_activity._reset_for_tests()


def _event(eid, ts, title, message):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO events (id, ts, last_ts, level, kind, link, title, message, details, count)"
            " VALUES (?, ?, ?, 'info', 'fm_copy_done', '', ?, ?, ?, 1)",
            (eid, int(ts), int(ts), title, message, json.dumps({"from": f"{HOMES}/sam/Divorce papers.pdf"})),
        )


def _security(ts, event, details, uid="u_kim", user="kim"):
    with users_db_session() as conn:
        conn.execute(
            "INSERT INTO security_audit_log (event_type, actor_id, actor_username, actor_ip, actor_user_agent, status,"
            " details_json, timestamp) VALUES (?, ?, ?, '192.0.2.21', '', 'success', ?, ?)",
            (event, uid, user, json.dumps(details), ts),
        )


def _change(ts, path, uid="u_kim", user="kim", linked=""):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO change_record (ts, user_id, username, role, origin, via, ip, device, method, route, path,"
            " label, area, category, status, result, cid, linked) VALUES"
            " (?, ?, ?, 'admin', 'person', '', '192.0.2.21', '', 'POST', '/api/x', ?, '', 'x', 'settings', 200,"
            " 'ok', '', ?)",
            (ts, uid, user, path, linked),
        )


def _seed_home_names():
    _event(1, NOW - 1, "Copied", f"Deleted {HOMES}/sam/Taxes 2026/return.pdf from bin")
    _event(2, NOW - 2, "Copied", f"Copied {HOMES}/sam/a,b/secret.txt to /mnt/user/Docs")
    _security(
        NOW - 3,
        "worm_break_glass_delete",
        {
            "path": f"{HOMES}/sam/Divorce papers.pdf",
            "note": f"moved '{HOMES}/sam/Sam's draft, v2.txt' away",
            "list": [f'"{HOMES}/kim/a "b" c.txt"'],
        },
    )


# ---- 1. home file names with spaces, commas and quotes


def test_mask_text_hides_the_whole_name_whatever_it_holds():
    assert tl.mask_text(f"{HOMES}/sam/Divorce papers.pdf", HOMES) == f"{HOMES}/sam/…"
    assert tl.mask_text(f"Deleted {HOMES}/sam/Taxes 2026/return.pdf from bin", HOMES) == f"Deleted {HOMES}/sam/…"
    assert tl.mask_text(f"{HOMES}/sam/a,b/secret.txt", HOMES) == f"{HOMES}/sam/…"
    quoted = tl.mask_text(f"{{'path': '{HOMES}/sam/Sam's draft, v2.txt', 'size': 4}}", HOMES)
    assert quoted == f"{{'path': '{HOMES}/sam/…', 'size': 4}}"
    escaped = tl.mask_text(json.dumps({"p": f'{HOMES}/sam/a "b" c.txt', "q": "kept"}), HOMES)
    assert escaped == json.dumps({"p": f"{HOMES}/sam/…", "q": "kept"}, ensure_ascii=False)
    assert tl.mask_text(f"Copied {HOMES}/sam/x y.pdf\nnext line", HOMES) == f"Copied {HOMES}/sam/…\nnext line"
    assert tl.mask_text(f"{HOMES}/sam/…", HOMES) == f"{HOMES}/sam/…"  # masked once is masked
    assert tl.mask_text("/mnt/user/Docs/a b.pdf", HOMES) == "/mnt/user/Docs/a b.pdf"
    assert tl.mask_text("nothing here", "") == "nothing here"


def test_a_value_that_is_a_home_path_is_masked_whole():
    got = tl._mask_value({"p": f"{HOMES}/sam/Divorce papers.pdf", "l": [f"x {HOMES}/kim/a b"], "n": 3}, HOMES)
    assert got == {"p": f"{HOMES}/sam/…", "l": [f"x {HOMES}/kim/…"], "n": 3}


def test_the_screen_and_the_syslog_copy_show_whose_home_only():
    _seed_home_names()
    text = json.dumps(tl.page(tl.Filters(homes=HOMES))["items"], ensure_ascii=False)
    rows, _marks = tl.newer({}, 100, HOMES)  # what syslog and the alerts are given
    copy = json.dumps(rows, ensure_ascii=False)
    for name in SECRETS:
        assert name not in text and name not in copy
    assert f"{HOMES}/sam/…" in text and f"{HOMES}/sam/…" in copy


def test_the_export_shows_whose_home_only(client, auth_headers):
    _seed_home_names()
    r = client.get("/api/activity/export?format=csv&since=0", headers=auth_headers)
    assert r.status_code == 200
    body = "\n".join(",".join(row) for row in csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    j = client.get("/api/activity/export?format=json&since=0", headers=auth_headers).text
    for name in SECRETS:
        assert name not in body and name not in j
    assert f"{HOMES}/sam/…" in body


# ---- 10. a search never looks inside a home folder


def test_a_search_never_matches_inside_a_home_path_in_any_store():
    _event(3, NOW - 1, "Copied", f"Copied {HOMES}/sam/divorce.pdf to the bin")
    _security(NOW - 2, "worm_break_glass_delete", {"path": f"{HOMES}/sam/divorce.pdf"})
    _change(NOW - 3, f"/api/x{HOMES}/sam/divorce")
    assert tl.page(tl.Filters(homes=HOMES, q="divorce"))["items"] == []
    assert tl.groups(tl.Filters(homes=HOMES, q="divorce"), "person") == []
    # outside a home the same words are found
    _event(4, NOW - 4, "Copied", "Copied /mnt/user/Docs/divorce.pdf")
    _security(NOW - 5, "worm_break_glass_delete", {"path": "/mnt/user/Docs/divorce.pdf"})
    _change(NOW - 6, "/api/x/divorce")
    found = tl.page(tl.Filters(homes=HOMES, q="divorce"))["items"]
    assert sorted(i["source"] for i in found) == ["change", "event", "security"]


# ---- 3. a change is hidden only behind a line naming the same person


def _scope(uid, user):
    return {
        "method": "POST",
        "path": "/api/watch/sessions",
        "state": {"session": {"user_id": uid, "username": user}},
        "route": None,
        "headers": [],
    }


def test_a_security_line_without_the_person_does_not_hide_their_change(monkeypatch):
    monkeypatch.setattr("backend.request_metrics.route_template", lambda s: "/api/watch/sessions")
    token = change_record.begin()
    log_security_event("watch.start", "success", actor_username="sam")  # no actor_id
    log_security_event("other.thing", "success", actor_id="u_other", actor_username="other")
    assert change_record.note(_scope("u_sam", "sam"), 200, change_record.end(token))
    token = change_record.begin()
    log_security_event("user.created", "success", actor_id="u_sam", actor_username="sam")
    assert change_record.note(_scope("u_sam", "sam"), 200, change_record.end(token))
    change_record.flush()
    with db.db_read_session() as conn:
        linked = [r[0] for r in conn.execute("SELECT linked FROM change_record ORDER BY id")]
    assert linked == ["", "user.created"]
    mine = tl.page(tl.Filters(user_id="u_sam", username="sam", sources=("change", "security", "file")))["items"]
    kinds = [(i["source"], i["kind"]) for i in mine]
    assert ("security", "user.created") in kinds  # the linked change shows as its own line
    assert sum(1 for s, _k in kinds if s == "change") == 1  # the Watch together change still shows


def test_a_change_without_a_person_links_nothing(monkeypatch):
    monkeypatch.setattr("backend.request_metrics.route_template", lambda s: "/api/watch/sessions")
    assert change_record._linked([("a", ""), ("b", "u1")], "") == ""
    assert change_record._linked([("a", ""), ("b", "u1"), ("c", "u1")], "u1") == "b,c"
    token = change_record.begin()
    change_record.unchanged()
    change_record.unchanged()
    assert change_record.note(_scope("u1", "kim"), 200, change_record.end(token)) is False


def test_the_share_recording_line_names_the_real_address(client, auth_headers, monkeypatch, tmp_path):
    from backend.api import share_activity as api

    monkeypatch.setattr(api, "_share_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(api, "_reload_samba", lambda name: False)
    monkeypatch.setattr("backend.auth.is_ip_in_trusted_proxies", lambda host: host == "testclient")
    r = client.put(
        "/api/storage/shares/Docs/activity",
        json={"on": True},
        headers={**auth_headers, "X-Forwarded-For": "192.0.2.77"},
    )
    assert r.status_code == 200, r.text
    with users_db_session(readonly=True) as conn:
        ip = conn.execute("SELECT actor_ip FROM security_audit_log WHERE event_type = 'share.activity_recording'")
        assert ip.fetchone()[0] == "192.0.2.77"  # not the proxy's own address


# ---- 2. a deleted or moved share's recording setting does not carry over


def test_forgetting_a_share_removes_only_its_settings(tmp_path):
    assert share_activity.forget("Family") is False  # nothing saved yet
    share_activity.put("Family", str(tmp_path / "Family"), True, False, [])
    share_activity.put("Docs", str(tmp_path / "Docs"), True, False, [])
    assert share_activity.forget("Nope") is False
    assert share_activity.forget("Family") is True
    assert share_activity.on_names() == ["Docs"] and share_activity.get("Family")["on"] is False
    assert share_activity.forget_unless_at("Docs", str(tmp_path / "Docs") + "/") is False  # same folder
    assert share_activity.forget_unless_at("Docs", str(tmp_path / "Elsewhere")) is True
    assert share_activity.forget_unless_at("Docs", str(tmp_path / "Docs")) is False  # nothing left
    assert share_activity.on_names() == []


def test_a_share_of_the_same_name_on_another_folder_is_not_recorded(tmp_path):
    old, new = str(tmp_path / "Family"), str(tmp_path / "Other")
    share_activity.put("Family", old, True, False, [])
    assert share_activity.on_for_share("Family", f"{old}/a.txt")
    assert share_activity.on_for_share("Family", f"{new}/a.txt") is None
    assert share_activity.note("smb", "write", f"{new}/a.txt", "ann", share="Family") is False
    assert share_activity.note("smb", "write", f"{old}/a.txt", "ann", share="Family") is True


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    monkeypatch.setattr(samba_engine, "SAMBA_SHARES_FILE", str(tmp_path / "shares.json"))
    monkeypatch.setattr(samba_engine, "validate_share", lambda s: None)
    monkeypatch.setattr(samba_engine, "access_lines", lambda share: [])
    monkeypatch.setattr(samba_engine, "_serves_files", lambda: False)
    monkeypatch.setattr(samba_engine.samba_host, "active", lambda: False)
    monkeypatch.setattr(samba_engine.SambaEngine, "reload_service", lambda self: True)
    monkeypatch.setattr(smb_audit, "support", lambda: (True, ""))
    made = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    made._shares = {"Family": SambaShareConfig(name="Family", path=str(tmp_path / "Family"))}
    return made


def test_deleting_a_share_clears_its_recording_and_a_new_one_starts_off(engine, tmp_path):
    share_activity.put("Family", str(tmp_path / "Family"), True, False, [])
    assert "full_audit" in engine.generate_and_save_conf()
    assert engine.remove_share("Family") is True
    assert share_activity.on_names() == []
    assert share_activity.on_for_path(str(tmp_path / "Family" / "a.txt")) is None  # WebDAV stops too
    engine.add_or_update_share(SambaShareConfig(name="Family", path=str(tmp_path / "New")))
    assert "full_audit" not in engine.generate_and_save_conf()
    assert share_activity.note("smb", "write", str(tmp_path / "New" / "a.txt"), "ann", share="Family") is False


def test_moving_a_share_to_another_folder_turns_its_recording_off(engine, tmp_path):
    share_activity.put("Family", str(tmp_path / "Family"), True, False, [])
    engine.add_or_update_share(SambaShareConfig(name="Family", path=str(tmp_path / "Family")))
    assert share_activity.on_names() == ["Family"]  # saved again on the same folder: still on
    engine.add_or_update_share(SambaShareConfig(name="Family", path=str(tmp_path / "Moved")))
    assert share_activity.on_names() == []
    assert share_activity.on_for_path(str(tmp_path / "Family" / "a.txt")) is None


def test_samba_records_a_share_only_on_the_folder_it_was_turned_on_for(engine, tmp_path):
    share_activity.put("Family", str(tmp_path / "Elsewhere"), True, False, [])  # a stale saved path
    assert samba_engine._audited(engine._shares) == set()
    assert samba_engine._audited() == {"Family"}  # without the shares, as before
    assert "full_audit" not in engine.generate_and_save_conf()
    assert not os.path.exists(tmp_path / "Elsewhere")


def test_a_failing_settings_file_never_stops_a_share_change(engine, monkeypatch):
    def broken(name):
        raise OSError("disk full")

    monkeypatch.setattr(share_activity, "forget", broken)
    assert engine.remove_share("Family") is True


# ---- FM-21: file rows past 90 days, and searches against homes kept elsewhere


def _file_row(ts, path):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO file_activity (ts, username, ip, action, path, target, detail) VALUES (?, 'sam', '', 'upload', ?, '', '')",
            (ts, path),
        )


def test_file_rows_past_the_keep_time_never_show_and_are_pruned_on_read(monkeypatch):
    from backend.services import file_activity

    old = NOW - (file_activity.RETENTION_DAYS + 1) * 86400
    _file_row(old, "/mnt/user/Docs/old.pdf")
    _file_row(NOW - 5, "/mnt/user/Docs/new.pdf")
    monkeypatch.setattr(file_activity, "_last_prune", [time.time()])  # pruned just now: not again yet
    shown = json.dumps(tl.page(tl.Filters(homes=HOMES, sources=("file",)))["items"])
    assert "new.pdf" in shown and "old.pdf" not in shown
    monkeypatch.setattr(file_activity, "_last_prune", [0.0])
    file_activity.prune_if_due()
    with db.db_session() as conn:
        left = [r[0] for r in conn.execute("SELECT path FROM file_activity").fetchall()]
    assert left == ["/mnt/user/Docs/new.pdf"]


def test_groups_count_only_file_rows_within_the_keep_time(client, auth_headers, monkeypatch):
    """T20-4: the counts by person or address match what the list shows, not rows past the keep time."""
    from backend.services import file_activity

    monkeypatch.setattr(file_activity, "_last_prune", [time.time()])  # not pruned on read here
    for days in (file_activity.RETENTION_DAYS + 1, file_activity.RETENTION_DAYS + 30):
        _file_row(NOW - days * 86400, "/mnt/user/Docs/old.pdf")
    _file_row(NOW - 5, "/mnt/user/Docs/new.pdf")
    people = tl.groups(tl.Filters(homes=HOMES, sources=("file",)), "person")
    assert [(g["key"], g["count"]) for g in people] == [("sam", 1)]
    r = client.get("/api/activity/groups?by=person", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert {g["key"]: g["count"] for g in r.json()["groups"]}.get("sam") == 1


def test_a_search_never_matches_inside_a_home_kept_elsewhere(monkeypatch):
    from backend.services import file_activity

    monkeypatch.setattr(file_activity, "other_homes", lambda homes=None: (("/mnt/disk2/sam-home", False),))
    _event(5, NOW - 1, "Copied", "Copied /mnt/disk2/sam-home/divorce.pdf to the bin")
    assert tl.page(tl.Filters(homes=HOMES, q="divorce"))["items"] == []


def test_a_file_row_search_never_matches_inside_a_home_kept_elsewhere(monkeypatch):
    """T36-7: the file rows' search skips homes kept outside the homes root, as the event search does."""
    from backend.services import file_activity

    monkeypatch.setattr(file_activity, "_last_prune", [time.time()])
    monkeypatch.setattr(file_activity, "other_homes", lambda homes=None: (("/mnt/disk2/sam-home", False),))
    _file_row(NOW - 5, "/mnt/disk2/sam-home/divorce.pdf")
    _file_row(NOW - 4, HOMES + "/sam/divorce-root.pdf")
    _file_row(NOW - 3, "/mnt/user/Docs/divorce-shared.pdf")
    shown = json.dumps(tl.page(tl.Filters(homes=HOMES, q="divorce", sources=("file",)))["items"])
    assert "divorce-shared.pdf" in shown
    assert "sam-home" not in shown and "divorce-root" not in shown
