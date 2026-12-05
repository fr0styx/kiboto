"""What the desktop sends by itself at sign-in is nobody's change: the Activity record leaves it out.

A browser trial found "Changed system settings" (/api/system/identity/detected-timezone) after
every administrator's sign-in. The route now has words of its own and is recorded only the once
it sets the server's time zone; every other write the desktop makes at sign-in is on SKIP.
"""

import os
import re

import pytest

from backend import db
from backend.services import change_labels, change_record, identity

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (method, route, a body like the desktop's, the frontend files that send it at sign-in)
SIGN_IN_WRITES = [
    ("POST", "/api/auth/login", {"password": "admin"}, ["components/auth.js"]),
    ("POST", "/api/auth/mfa/challenge", {"mfa_token": "x", "code": "000000"}, ["components/auth.js"]),
    ("POST", "/api/auth/passkey/login/options", {}, ["passkeys.js"]),
    ("POST", "/api/auth/passkey/login", {"ticket": "x", "credential": {}}, ["passkeys.js"]),
    ("POST", "/api/auth/unlock", {"password": "admin"}, ["components/auth.js"]),
    # the look, Advanced, what was seen, the desktop's own settings: each follows the account
    (
        "PUT",
        "/api/auth/me/preferences",
        {"events_seen": 1, "advanced": False},
        ["look.js", "advanced.js", "components/events.js", "account-desktop-prefs.js"],
    ),
    ("POST", "/api/system/identity/detected-timezone", {"timezone": "Asia/Tokyo"}, ["time-zone-prefs.js"]),
]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    db.init_db()
    change_record._reset_for_tests()
    with db.db_session() as conn:
        conn.execute("DELETE FROM change_record")
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)  # the test flushes itself
    monkeypatch.setattr(identity, "IDENTITY_FILE", str(tmp_path / "identity.json"))
    monkeypatch.delenv("TZ", raising=False)
    applied: list[str] = []
    monkeypatch.setattr(identity, "apply_timezone", lambda tz: applied.append(tz) or True)
    yield applied
    change_record._reset_for_tests()


def _rows():
    change_record.flush()
    with db.db_read_session() as conn:
        return [
            {"method": r[0], "route": r[1], "label": r[2]}
            for r in conn.execute("SELECT method, route, label FROM change_record ORDER BY id")
        ]


@pytest.mark.parametrize(("method", "route", "_body", "files"), SIGN_IN_WRITES)
def test_the_list_is_what_the_desktop_sends(method, route, _body, files):
    for name in files:
        with open(os.path.join(ROOT, "frontend", "src", name), encoding="utf-8") as fh:
            assert re.search(rf"['\"`]{re.escape(route)}['\"`]", fh.read()), (name, route)
    # each is either never a change, or a route that says itself when it changed nothing
    assert change_labels.skipped(method, route) or (method, route) == (
        "POST",
        "/api/system/identity/detected-timezone",
    )


def test_a_sign_in_on_a_server_with_a_time_zone_records_nothing(client, auth_headers):
    identity.set_identity(timezone="Europe/Berlin")
    for method, route, body, _files in SIGN_IN_WRITES:
        client.request(method, route, json=body, headers=auth_headers)
    assert _rows() == []


def test_the_time_zone_taken_from_the_browser_is_recorded_once_with_its_words(client, auth_headers, _fresh):
    url = "/api/system/identity/detected-timezone"
    r = client.post(url, json={"timezone": "Asia/Tokyo"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["timezone_source"] == "browser"
    assert _fresh == ["Asia/Tokyo"]
    # the next administrator's sign-in, another browser elsewhere, a zone the server does not know
    assert client.post(url, json={"timezone": "America/New_York"}, headers=auth_headers).json()["timezone"] == (
        "Asia/Tokyo"
    )
    assert client.post(url, json={"timezone": "Nope/No"}, headers=auth_headers).status_code == 400
    assert _rows() == [{"method": "POST", "route": url, "label": "tz_detected"}]
    assert change_labels.english("tz_detected", "system") == "Set the time zone from the browser"


def test_unchanged_outside_a_request_does_nothing_and_a_real_change_is_still_recorded(client, auth_headers):
    change_record.unchanged()  # no request running: nothing to mark, nothing raised
    assert client.put("/api/activity/alerts", json={"alerts": {}}, headers=auth_headers).status_code == 200
    assert [r["route"] for r in _rows()] == ["/api/activity/alerts"]
    assert change_record.note({"method": "POST", "path": "/api/x"}, 200, ["~unchanged"]) is False


def test_every_label_has_words_in_every_language():
    keys = sorted(k for k, _t in change_labels.LABELS.values())
    for lang in ("en", "de", "es", "fr", "zh"):
        with open(os.path.join(ROOT, "frontend", "src", "locales", f"{lang}.js"), encoding="utf-8") as fh:
            text = fh.read()
        assert [k for k in keys if f'"actlog.l.{k}":' not in text] == [], lang
