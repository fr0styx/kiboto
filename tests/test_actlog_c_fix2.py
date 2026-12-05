"""Activity log audit fixes, part 2: File activity has a size cap with an alert first; the settings
card is told what went missing; the export says when it stopped at its row limit; the syslog copy
goes on from where it got to after a restart; home folders outside the homes root stay private."""

import csv
import io
import json
import os
import time

import pytest

from backend import db
from backend.services import activity_timeline as tl
from backend.services import activity_watch, audit_export, change_record, file_activity, share_activity, table_cap
from backend.services.syslog_forward import Sender
from backend.users_db import users_db_session

HOMES = "/mnt/user/homes"


@pytest.fixture(autouse=True)
def _fresh(tmp_path, monkeypatch):
    db.init_db()
    change_record._reset_for_tests()
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: HOMES)
    monkeypatch.setattr(file_activity, "_homes", lambda: HOMES)
    monkeypatch.setattr(file_activity, "_last_prune", [0.0])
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


def _rows(n, start=0):
    return [
        {"ts": time.time(), "username": "kim", "action": "upload", "path": f"/mnt/user/Docs/f{start + i}"}
        for i in range(n)
    ]


# ---- 4. File activity's size cap


def test_file_activity_alerts_before_it_drops_anything(monkeypatch):
    calls = []
    monkeypatch.setattr(file_activity, "MAX_ROWS", 10)
    monkeypatch.setattr(file_activity, "_alert_nearly_full", lambda rows, dropping: calls.append((rows, dropping)))
    assert file_activity.add_rows(_rows(9)) == 9  # 9 rows: at 90 %, the alert, nothing dropped
    assert calls == [(9, False)] and file_activity.status() == {"rows": 9, "cap": 10, "dropped_early": 0}
    file_activity._last_prune[0] = 0.0
    assert file_activity.add_rows(_rows(3, start=9)) == 3  # 12 rows: alerted today already; two go
    assert calls == [(9, False)] and file_activity.status()["dropped_early"] == 2
    paths = [r["path"] for r in file_activity.search(limit=50)]
    assert len(paths) == 10 and "/mnt/user/Docs/f0" not in paths and "/mnt/user/Docs/f11" in paths


def test_a_cap_reached_at_once_still_alerts_first(monkeypatch):
    order = []
    monkeypatch.setattr(file_activity, "MAX_ROWS", 2)
    monkeypatch.setattr(file_activity, "_alert_nearly_full", lambda rows, dropping: order.append(dropping))
    file_activity.add_rows(_rows(5))
    assert order == [True] and file_activity.status()["dropped_early"] == 3


def test_the_file_activity_alert_has_its_own_words(monkeypatch):
    sent = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **k: sent.append((a, k)))

    class Now:
        def __init__(self, target, name, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(table_cap.threading, "Thread", Now)
    file_activity._alert_nearly_full(1_900_000, dropping=False)
    (args, kw) = sent[0]
    assert "File activity is nearly full" in args[0] and kw["text"]["title_key"] == "ev.file_activity_full.title"
    assert kw["text"]["params"] == {"rows": 1_900_000, "cap": file_activity.MAX_ROWS}

    def broken(*_a, **_k):
        raise RuntimeError("no channel")

    monkeypatch.setattr("backend.services.notifications.send_notification", broken)
    file_activity._alert_nearly_full(1, dropping=True)  # logged, never raised


# ---- 5. what went missing, on the settings card


def test_the_settings_card_is_told_what_went_missing(monkeypatch):
    monkeypatch.setattr(share_activity, "_queue", type(share_activity._queue)(maxlen=1))
    share_activity.put("Docs", "/mnt/user/Docs", True, False, [])
    assert share_activity.note("webdav", "mkdir", "/mnt/user/Docs/a", "ann")
    assert share_activity.note("webdav", "mkdir", "/mnt/user/Docs/b", "ann")  # the oldest goes
    st = activity_watch.public_state()
    assert st["files"]["not_recorded"] == 1 and st["files"]["cap"] == file_activity.MAX_ROWS
    assert "dropped_early" in st["files"] and "lost" in st["record"] and "dropped" in st["syslog"]["status"]
    share_activity.flush()
    assert share_activity.dropped() == 1  # writing does not forget it


# ---- 8. the export says when it stopped


def _security(n):
    with users_db_session() as conn:
        for i in range(n):
            conn.execute(
                "INSERT INTO security_audit_log (event_type, actor_id, actor_username, actor_ip, actor_user_agent,"
                " status, details_json, timestamp) VALUES ('auth.login.success', 'u', 'kim', '192.0.2.9', '',"
                " 'success', '{}', ?)",
                (time.time() - i,),
            )


def test_the_export_says_when_it_stopped_at_the_row_limit(client, auth_headers, monkeypatch):
    monkeypatch.setattr(audit_export, "MAX_ROWS", 3)
    _security(5)
    r = client.get("/api/activity/export?format=csv&category=signins", headers=auth_headers)
    assert r.status_code == 200 and r.headers["x-kiboto-truncated"] == "3"
    rows = list(csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert len(rows) == 1 + 3 + 1 and rows[-1][0] == "# 3" and "Stopped at 3 entries" in rows[-1][3]
    j = client.get("/api/activity/export?format=json&category=signins", headers=auth_headers).json()
    assert j["truncated"] is True and j["limit"] == 3 and j["count"] == 3 and "Stopped at 3" in j["note"]
    with users_db_session(readonly=True) as conn:
        logged = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE event_type = 'activity.exported' ORDER BY id DESC"
        ).fetchone()[0]
    assert json.loads(logged)["truncated"] is True


def test_an_export_that_holds_everything_says_nothing_more(client, auth_headers):
    _security(2)
    r = client.get("/api/activity/export?format=csv&category=signins", headers=auth_headers)
    assert "x-kiboto-truncated" not in r.headers and "Stopped at" not in r.text
    j = client.get("/api/activity/export?format=json&category=signins", headers=auth_headers).json()
    assert j["truncated"] is False and "limit" not in j


# ---- 9. the syslog copy across restarts


class _Sock:
    sent: list[bytes] = []

    def send(self, data):
        self.sent.append(data)
        return len(data)

    def close(self):
        pass


class _NoThread:
    def __init__(self, alive=True):
        self.alive = alive

    def is_alive(self):
        return self.alive


@pytest.fixture
def watcher(monkeypatch):
    fresh = Sender()
    monkeypatch.setattr(Sender, "_ensure_thread", lambda self: None)
    monkeypatch.setattr(Sender, "_connect", lambda self, cfg: _Sock())  # no network in tests
    monkeypatch.setattr(activity_watch, "SENDER", fresh)
    monkeypatch.setattr(activity_watch, "_spawn", lambda stop_event: _NoThread())
    monkeypatch.setattr(activity_watch, "STATE_FILE", activity_watch.MARKS_FILE.replace("marks", "settings"))
    monkeypatch.setattr(activity_watch, "_state", {**activity_watch._state, "thread": None, "last": {}, "saved": {}})
    return fresh


def _signin(event="auth.login.success"):
    with users_db_session() as conn:
        conn.execute(
            "INSERT INTO security_audit_log (event_type, actor_username, status, details_json, timestamp)"
            " VALUES (?, 'kim', 'success', '{}', ?)",
            (event, time.time()),
        )


def test_a_restart_goes_on_from_where_the_copy_got_to(watcher, monkeypatch):
    activity_watch.save_syslog({"enabled": True, "host": "192.0.2.20", "categories": ["signins"]})
    _signin()
    assert activity_watch.poll_once() == 1 and len(watcher.queue) == 1
    _signin()  # written as Kiboto shuts down: sent before the watcher stops
    activity_watch.stop()
    with open(activity_watch.MARKS_FILE, encoding="utf-8") as fh:
        saved = json.load(fh)
    assert saved["security"] == tl.newest_ids()["security"]
    assert watcher.status()["sent"] == 2 and len(watcher.queue) == 0  # both went before the stop
    _signin()  # while Kiboto was down (an update, say)
    fresh = Sender()
    monkeypatch.setattr(activity_watch, "SENDER", fresh)
    activity_watch.apply()  # the next start
    assert len(fresh.queue) == 1 and b"auth.login.success" in fresh.queue[0]


def test_turning_it_off_forgets_the_place(watcher):
    activity_watch.save_syslog({"enabled": True, "host": "192.0.2.20", "categories": ["signins"]})
    _signin()
    activity_watch.poll_once()
    activity_watch._save_marks(force=True)
    assert os.path.exists(activity_watch.MARKS_FILE)
    activity_watch.save_syslog({"enabled": False})
    assert not os.path.exists(activity_watch.MARKS_FILE)
    activity_watch.SENDER.queue.clear()  # what went before it was turned off
    _signin()  # while it was off
    activity_watch.save_syslog({"enabled": True})
    assert len(activity_watch.SENDER.queue) == 0  # turned on again: from then, not from the gap


def test_marks_are_written_only_when_they_moved_and_at_most_every_half_minute(watcher):
    activity_watch._state["last"] = {"change": 1, "security": 2, "file": 0, "event": 0}
    activity_watch._save_marks(now=1000.0)
    assert activity_watch._state["saved_at"] == 1000.0
    activity_watch._state["last"]["security"] = 3
    activity_watch._save_marks(now=1010.0)  # too soon
    assert activity_watch._state["saved"]["security"] == 2
    activity_watch._save_marks(now=1040.0)
    assert activity_watch._state["saved"]["security"] == 3
    activity_watch._save_marks(now=2000.0)  # nothing moved: nothing written
    assert activity_watch._state["saved_at"] == 1040.0


def test_a_saved_place_never_runs_past_the_stores_or_skips_one(watcher):
    newest = tl.newest_ids()
    with open(activity_watch.MARKS_FILE, "w", encoding="utf-8") as fh:
        json.dump({"security": newest["security"] + 1000, "change": "x"}, fh)
    assert activity_watch._resume_marks() == newest  # a store made again, a bad value, a store not named
    with open(activity_watch.MARKS_FILE, "w", encoding="utf-8") as fh:
        fh.write("[]")
    assert activity_watch._resume_marks() == {}


# ---- 6. home folders outside the homes root


@pytest.fixture
def other_home(monkeypatch):
    monkeypatch.setattr(
        file_activity, "other_homes", lambda homes=None: (("/mnt/disk1/sam-home", False), ("/mnt/old/homes", True))
    )


def test_a_home_kept_elsewhere_is_private_and_masked(other_home):
    assert file_activity.in_private("/mnt/disk1/sam-home/Divorce papers.pdf")
    assert file_activity.in_private("/mnt/old/homes/ben/tax.pdf")
    assert not file_activity.in_private("/mnt/disk1/sam-home2/x")
    assert (
        file_activity.add_rows(
            [
                {"ts": time.time(), "username": "sam", "action": "write", "path": "/mnt/disk1/sam-home/a b.txt"},
                {
                    "ts": time.time(),
                    "username": "sam",
                    "action": "move",
                    "path": "/mnt/user/Docs/x.pdf",
                    "target": "/mnt/old/homes/ben/in",
                },
                {
                    "ts": time.time(),
                    "username": "sam",
                    "action": "move",
                    "path": "/mnt/disk1/sam-home/y z.pdf",
                    "target": "/mnt/user/Docs",
                },
            ]
        )
        == 2
    )
    got = {(r["path"], r["target"]) for r in file_activity.search()}
    assert got == {("/mnt/user/Docs/x.pdf", "/mnt/old/homes/ben/…"), ("/mnt/disk1/sam-home/…", "/mnt/user/Docs")}


def test_the_timeline_masks_a_home_kept_elsewhere(other_home):
    text = "Deleted /mnt/disk1/sam-home/Divorce papers.pdf and '/mnt/old/homes/ben/a, b.txt', done"
    assert tl.mask_text(text, HOMES) == "Deleted /mnt/disk1/sam-home/…"
    assert tl.mask_text("'/mnt/old/homes/ben/a, b.txt', done", HOMES) == "'/mnt/old/homes/ben/…', done"
    assert tl._mask_value({"p": "/mnt/disk1/sam-home/x y.pdf"}, HOMES) == {"p": "/mnt/disk1/sam-home/…"}
    assert tl._mask_value("/mnt/disk1/sam-home", HOMES) == "/mnt/disk1/sam-home"


@pytest.fixture
def accounts():
    from backend.users_db import create_user

    def make(name, home):
        create_user(name, name, "GoodPass123!", role_id="share_user", home_directory=home)

    yield make
    with users_db_session() as conn:  # their homes would count as private in later tests
        conn.execute("DELETE FROM users WHERE username LIKE 'oh\\_%' ESCAPE '\\'")


def test_other_homes_come_from_the_accounts_and_the_pool(monkeypatch, accounts):
    from backend import config

    monkeypatch.setattr(config, "POOL_PATH", "/mnt/pool/main")
    accounts("oh_sam", "/mnt/disk1/oh_sam")
    accounts("oh_kim", f"{HOMES}/oh_kim")
    accounts("oh_all", "/mnt/pool")
    found = dict(file_activity.other_homes(HOMES))
    assert found["/mnt/disk1/oh_sam"] is False and found["/mnt/pool/main/homes"] is True
    assert f"{HOMES}/oh_kim" not in found  # inside the homes root already
    assert "/mnt/pool" not in found  # never a folder that holds the pool: nothing would be recorded
    assert file_activity.other_homes(HOMES) is file_activity.other_homes(HOMES)  # read once a minute
