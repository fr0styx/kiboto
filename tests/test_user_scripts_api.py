"""Scheduled scripts over the API: the full administrator only, their password asked again where a
script could be planted, logged."""

import json
import logging
import time

import pytest

from backend.services import jobs
from backend.services import user_scripts as us


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(us, "STATE_FILE", str(tmp_path / "scripts.json"))
    monkeypatch.setattr(us, "RUNS_FILE", str(tmp_path / "runs.json"))
    monkeypatch.setattr(us, "WORK_DIR", str(tmp_path))
    share = tmp_path / "share"
    share.mkdir()
    monkeypatch.setattr(us, "ALLOWED_BROWSE_ROOTS", [str(share)])
    monkeypatch.setattr(us, "limit_available", lambda now=None: True)
    us.reset_for_tests()
    yield share
    for sid in list(us.running()):
        us.stop(sid)
    us.reset_for_tests()


@pytest.fixture(autouse=True)
def own_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "HISTORY_FILE", str(tmp_path / "jobs_history.json"))
    monkeypatch.setattr(jobs, "CLEARED_FILE", str(tmp_path / "jobs_cleared.json"))
    manager = jobs.JobManager()
    monkeypatch.setattr(jobs, "job_manager", manager)
    return manager


BODY = {"name": "Tidy up", "body": "echo hello", "schedule": {"kind": "daily", "at": "03:30"}}
PW = {"current_password": "admin"}  # the test administrator's password (conftest)


def _other(monkeypatch, scopes):
    monkeypatch.setattr(
        "backend.auth.get_current_session",
        lambda tok: {"user_id": "u_sam", "username": "sam", "role_id": "storage_admin", "scopes": scopes},
    )
    return {"Authorization": "Bearer x"}


def test_only_the_full_administrator_reaches_any_of_it(client, monkeypatch):
    h = _other(monkeypatch, ["system:config", "storage:admin", "shares:manage", "system:view"])
    for method, path, body in [
        ("get", "/api/scripts", None),
        ("put", "/api/scripts/enabled", {"enabled": True}),
        ("post", "/api/scripts", {**BODY, **PW}),
        ("put", "/api/scripts/abc", {**BODY, **PW}),
        ("put", "/api/scripts/abc/paused", {"paused": True}),
        ("delete", "/api/scripts/abc", None),
        ("post", "/api/scripts/abc/run", None),
        ("post", "/api/scripts/abc/stop", None),
        ("get", "/api/scripts/abc/runs", None),
    ]:
        res = client.request(method, path, json=body, headers=h)
        assert res.status_code == 403, (method, path, res.status_code)
    assert client.get("/api/scripts").status_code in (401, 403)
    assert us.scripts() == []


def test_the_whole_life_of_a_script(client, auth_headers, fresh, monkeypatch):
    logged = []
    from backend import users_db

    monkeypatch.setattr(
        users_db, "log_security_event", lambda event, status, **k: logged.append((event, k.get("details")))
    )
    view = client.get("/api/scripts", headers=auth_headers).json()
    assert view == {"can_limit": True, "max_scripts": 20, "max_timeout_min": 720, "scripts": []}

    made = client.post("/api/scripts", json={**BODY, **PW, "limit_folder": str(fresh)}, headers=auth_headers).json()
    one = made["scripts"][0]
    assert one["name"] == "Tidy up" and one["limit_folder"] == str(fresh) and one["timeout_min"] == 30
    assert one["next_run"] > time.time() and one["last_run"] is None and one["running"] is None
    assert one["enabled"] is True and "current_password" not in one  # it runs on its schedule at once
    sid = one["id"]

    paused = client.put(f"/api/scripts/{sid}/paused", json={"paused": True}, headers=auth_headers)
    assert paused.status_code == 200 and paused.json()["scripts"][0]["enabled"] is False  # no password
    assert paused.json()["scripts"][0]["next_run"] is None
    # a new name or time limit needs no password, and leaves the pause as it was
    renamed = client.put(
        f"/api/scripts/{sid}", json={**BODY, "name": "Tidy", "limit_folder": str(fresh)}, headers=auth_headers
    )
    assert renamed.status_code == 200 and renamed.json()["scripts"][0]["name"] == "Tidy"
    assert renamed.json()["scripts"][0]["enabled"] is False
    changed = client.put(
        f"/api/scripts/{sid}", json={**BODY, **PW, "body": "echo changed", "limit_folder": ""}, headers=auth_headers
    )
    assert changed.status_code == 200 and changed.json()["scripts"][0]["body"] == "echo changed"
    back = client.put(f"/api/scripts/{sid}/paused", json={"paused": False}, headers=auth_headers)
    assert back.status_code == 200 and back.json()["scripts"][0]["enabled"] is True
    assert client.post(f"/api/scripts/{sid}/run", headers=auth_headers).json()["status"] == "started"
    end = time.time() + 20
    # the result is kept a moment before the script stops counting as running: wait for both
    while time.time() < end and (not us.last_run(sid) or sid in us.running()):
        time.sleep(0.05)
    runs = client.get(f"/api/scripts/{sid}/runs", headers=auth_headers).json()
    assert runs["running"] is None and runs["runs"][0]["output"] == "changed\n" and runs["runs"][0]["how"] == "by_hand"
    listed = client.get("/api/scripts", headers=auth_headers).json()["scripts"][0]["last_run"]
    assert listed["ok"] is True and "output" not in listed  # the list stays small; the output is asked for

    assert client.post(f"/api/scripts/{sid}/stop", headers=auth_headers).json() == {"stopped": False}
    assert client.delete(f"/api/scripts/{sid}", headers=auth_headers).json()["scripts"] == []
    for method, path in [
        ("delete", f"/api/scripts/{sid}"),
        ("post", f"/api/scripts/{sid}/run"),
        ("get", f"/api/scripts/{sid}/runs"),
    ]:
        gone = client.request(method, path, headers=auth_headers)
        assert gone.status_code == 404 and gone.json()["error"] == "script_not_found"
    assert client.put(f"/api/scripts/{sid}", json={**BODY, **PW}, headers=auth_headers).status_code == 404
    assert client.put(f"/api/scripts/{sid}/paused", json={"paused": True}, headers=auth_headers).status_code == 404
    assert client.post(f"/api/scripts/{sid}/stop", headers=auth_headers).status_code == 404
    own = [(e, d) for e, d in logged if e.startswith("scripts.")]
    assert [e for e, _ in own] == [
        "scripts.save",
        "scripts.pause",
        "scripts.save",
        "scripts.save",
        "scripts.resume",
        "scripts.run",
        "scripts.delete",
    ]
    assert own[0][1] == {"script": "Tidy up", "new": True, "limited_to": str(fresh)}
    checked = [d for e, d in logged if e == "docker.elevation_allowed"]
    assert len(checked) == 2  # the new script and the new text; not the name, the pause or the resume
    assert "admin" not in json.dumps(own)  # the password is never in the log


def test_saving_asks_for_the_password_and_refuses_without_it(client, auth_headers, caplog):
    caplog.set_level(logging.DEBUG)
    asked = client.post("/api/scripts", json=BODY, headers=auth_headers)
    body = asked.json()
    assert asked.status_code == 409 and body["error"] == "elevation_needs_password"
    assert body["text"] == {"msg_key": "srv.script_needs_password", "params": {}}
    assert body["admin_name_needed"] is False and body["reasons"] == []
    secret = "Wrong-Pass-4711"  # gitleaks:allow (a wrong password on purpose)
    wrong = client.post("/api/scripts", json={**BODY, "current_password": secret}, headers=auth_headers)
    assert wrong.status_code == 403 and wrong.json()["error"] == "reauth_failed"
    assert us.scripts() == []
    # what is wrong with the script is said before the password is asked
    bad = client.post("/api/scripts", json={**BODY, "name": ""}, headers=auth_headers)
    assert bad.status_code == 400 and bad.json()["error"].startswith("script_")
    made = client.post("/api/scripts", json={**BODY, **PW}, headers=auth_headers).json()["scripts"][0]
    sid = made["id"]
    for change in ({"body": "echo planted"}, {"schedule": {"kind": "hourly", "minute": 5}}):
        res = client.put(f"/api/scripts/{sid}", json={**BODY, **change}, headers=auth_headers)
        assert res.status_code == 409 and res.json()["error"] == "elevation_needs_password", change
        res = client.put(
            f"/api/scripts/{sid}", json={**BODY, **change, "current_password": secret}, headers=auth_headers
        )
        assert res.status_code == 403, change
    assert us.get(sid)["body"] == "echo hello" and us.get(sid)["schedule"] == BODY["schedule"]
    with open(us.STATE_FILE, encoding="utf-8") as f:
        kept = f.read()
    assert "admin" not in kept and secret not in kept and "current_password" not in kept
    assert secret not in caplog.text and secret not in asked.text + wrong.text


def test_an_api_token_cannot_save_a_script_without_the_password(client, auth_headers):
    from backend.api import auth as auth_api
    from backend.users_db import create_scoped_api_token

    raw, _ = create_scoped_api_token(auth_api.ADMIN_USER_ID, "scripts", ["*"])
    tok = {"Authorization": f"Bearer {raw}"}
    res = client.post("/api/scripts", json=BODY, headers=tok)
    assert res.status_code == 409 and res.json()["error"] == "elevation_needs_password" and us.scripts() == []
    assert client.post("/api/scripts", json={**BODY, **PW}, headers=tok).status_code == 200


def test_a_script_off_before_the_update_runs_again_only_with_the_password(client, auth_headers):
    with open(us.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"enabled": False, "scripts": [{"id": "old1", "created": 1.0, "timeout_min": 30, "limit_folder": "",
                                                  "enabled": True, **BODY}]}, f)  # fmt: skip
    one = client.get("/api/scripts", headers=auth_headers).json()["scripts"][0]
    assert one["held"] is True and one["enabled"] is False and one["next_run"] is None
    refused = client.post("/api/scripts/old1/run", headers=auth_headers)
    assert refused.status_code == 409 and refused.json()["error"] == "script_held"
    assert refused.json()["text"]["msg_key"] == "srv.script_held"
    # staying paused needs nothing; a change of name keeps it held
    assert client.put("/api/scripts/old1/paused", json={"paused": True}, headers=auth_headers).status_code == 200
    assert client.put("/api/scripts/old1", json={**BODY, "name": "Old"}, headers=auth_headers).status_code == 200
    assert us.get("old1")["held"] is True
    asked = client.put("/api/scripts/old1/paused", json={"paused": False}, headers=auth_headers)
    assert asked.status_code == 409 and asked.json()["error"] == "elevation_needs_password"
    back = client.put("/api/scripts/old1/paused", json={"paused": False, **PW}, headers=auth_headers).json()
    assert back["scripts"][0]["enabled"] is True and "held" not in back["scripts"][0]


def test_the_switch_for_all_scripts_is_gone(client, auth_headers):
    gone = client.put("/api/scripts/enabled", json={"enabled": True}, headers=auth_headers)
    assert gone.status_code == 410 and gone.json()["error"] == "removed"
    from backend.confirmations import ACTIONS

    assert "scripts.enable" not in ACTIONS and "scripts.save" not in ACTIONS


def test_what_is_wrong_is_said_in_the_readers_language(client, auth_headers):
    bad = client.post("/api/scripts", json={**BODY, "name": "x" * 80}, headers=auth_headers)
    body = bad.json()
    assert bad.status_code == 400 and body["error"] == "script_bad_name"
    assert body["text"] == {"msg_key": "srv.script_bad_name", "params": {"value": us.MAX_NAME}}
    late = client.post("/api/scripts", json={**BODY, "timeout_min": 100000}, headers=auth_headers).json()
    assert late["text"]["params"] == {"value": us.MAX_TIMEOUT_MIN}
    assert (
        client.post(
            "/api/scripts", json={**BODY, "schedule": {"kind": "weekly", "at": "03:30"}}, headers=auth_headers
        ).json()["error"]
        == "script_no_days"
    )


def test_the_sentences_are_there_in_every_language():
    import json
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for lang in ("en", "de", "es", "fr", "zh"):
        text = (root / "frontend" / "src" / "locales" / f"{lang}.js").read_text(encoding="utf-8")
        keys = set(re.findall(r'^  "([^"]+)":', text, flags=re.M))
        for key in ("bad_name", "empty", "too_long", "bad_timeout", "bad_schedule", "bad_time", "no_days", "bad_folder",
                    "too_many", "held", "needs_password", "running", "busy", "no_limit", "not_found", "bad"):  # fmt: skip
            assert f"srv.script_{key}" in keys, (lang, key)
        for why in ("code", "timeout", "limit"):
            assert f"ev.script_failed_{why}.title" in keys and f"ev.script_failed_{why}.msg" in keys, (lang, why)
        sent = json.loads((root / "backend" / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        assert "ev.script_failed_code.msg" in sent, lang  # the server's own copy, for alerts it words itself
