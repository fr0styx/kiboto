"""Another person's private folder is shut to administrators too, until they give their own password
(FM-25a): one entry opens that one person's folder for 15 minutes in that browser session, and each
entry is in the security log (who, whose folder, when)."""

import json
import os

import pytest
from fastapi import HTTPException

from backend import config
from backend.auth import AuthenticatedPrincipal, get_current_session
from backend.services import private_pass
from backend.users_db import create_user, get_user_by_username, users_db_session


@pytest.fixture
def ann_home():
    if not get_user_by_username("pf_ann"):
        create_user("pf_ann", "Ann", "Ann-Pass-123!", role_id="share_user")
    home = os.path.join(config.POOL_PATH, "homes", "pf_ann")
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, "diary.txt"), "w", encoding="utf-8") as f:
        f.write("mine")
    return home


def _events(kind):
    with users_db_session() as conn:
        rows = conn.execute(
            "SELECT actor_username, details_json, timestamp FROM security_audit_log WHERE event_type = ?", (kind,)
        ).fetchall()
    return [(r[0], json.loads(r[1] or "{}"), r[2]) for r in rows]


def _session_principal(headers):
    sess = get_current_session(headers["Authorization"].split(" ", 1)[1])
    return AuthenticatedPrincipal(sess)


def test_an_administrator_gives_their_password_once_for_15_minutes(client, auth_headers, ann_home):
    shut = client.get(f"/api/browse?path={ann_home}", headers=auth_headers)
    assert shut.status_code == 403, shut.text
    body = shut.json()
    assert body["error"] == "private_folder_password" and body["owner"] == "pf_ann" and body["minutes"] == 15
    assert body["text"]["msg_key"] == "srv.private_folder_password"
    homes = client.get(f"/api/browse?path={os.path.dirname(ann_home)}", headers=auth_headers)
    assert homes.status_code == 200  # the folder holding everyone's only lists names
    wrong = client.post(
        "/api/auth/private-folder-pass", json={"path": ann_home, "current_password": "nope"}, headers=auth_headers
    )
    assert wrong.status_code == 403 and wrong.json()["error"] == "invalid_credentials"
    assert _events("files.private_folder.refused")[-1][1]["owner"] == "pf_ann"
    ok = client.post(
        "/api/auth/private-folder-pass", json={"path": ann_home, "current_password": "admin"}, headers=auth_headers
    )
    assert ok.status_code == 200 and ok.json()["owner"] == "pf_ann" and ok.json()["minutes"] == 15
    who, details, when = _events("files.private_folder.opened")[-1]
    assert who == "admin" and details["owner"] == "pf_ann" and when
    assert client.get(f"/api/browse?path={ann_home}", headers=auth_headers).status_code == 200
    # another browser session of the same administrator asks again
    token = client.post("/api/auth/login", json={"username": "admin", "password": "admin"}).json()["token"]
    other = {"Authorization": f"Bearer {token}"}
    assert client.get(f"/api/browse?path={ann_home}", headers=other).status_code == 403
    # after 15 minutes it asks again
    for key in list(private_pass._passes):
        private_pass._passes[key] = 1.0
    assert client.get(f"/api/browse?path={ann_home}", headers=auth_headers).status_code == 403


def test_a_ticket_belongs_to_the_session_that_asked_for_it(client, auth_headers, ann_home):
    admin = _session_principal(auth_headers)
    private_pass.grant(admin, "pf_ann")
    ticket = client.post("/api/auth/ticket", headers=auth_headers).json()["ticket"]
    sess = get_current_session(ticket)
    assert sess["session_created"] and private_pass.has(AuthenticatedPrincipal(sess), "pf_ann")


def test_tokens_never_open_another_persons_folder_and_kibotos_own_work_is_not_asked(client, ann_home):
    token = AuthenticatedPrincipal(user_id="a", username="admin", scopes=["*"], is_api_token=True)
    assert private_pass.shut_to(os.path.join(ann_home, "diary.txt"), token) == "pf_ann"
    with pytest.raises(ValueError):
        private_pass.grant(token, "pf_ann")
    own_work = AuthenticatedPrincipal(user_id="a", username="admin", scopes=["*"])
    assert private_pass.shut_to(ann_home, own_work) == ""
    system = AuthenticatedPrincipal(user_id="s", username="system", scopes=["*"], is_system=True, created_at=1.0)
    assert private_pass.shut_to(ann_home, system) == ""


def test_the_own_folder_and_other_places_stay_open(client, auth_headers, ann_home):
    admin = _session_principal(auth_headers)
    own = os.path.join(config.POOL_PATH, "homes", "admin", "x")
    assert private_pass.shut_to(own, admin) == "" and private_pass.shut_to(config.POOL_PATH, admin) == ""
    r = client.post(
        "/api/auth/private-folder-pass",
        json={"path": config.POOL_PATH, "current_password": "admin"},
        headers=auth_headers,
    )
    assert r.status_code == 400 and r.json()["error"] == "not_private"


def test_search_and_lists_leave_the_folder_out_until_it_is_open(client, auth_headers, ann_home):
    from backend.services.path_access import indexed_path_checker

    admin = _session_principal(auth_headers)
    diary = os.path.join(os.path.normpath(ann_home), "diary.txt")
    assert not indexed_path_checker(admin)(diary)
    assert indexed_path_checker(admin)(os.path.join(config.POOL_PATH, "media", "a.mp4"))
    private_pass.grant(admin, "pf_ann")
    assert indexed_path_checker(admin)(diary)


def test_snapshots_of_the_folder_ask_the_same_way(client, auth_headers, ann_home, monkeypatch):
    from backend.services import snapshot_service as ss

    admin = _session_principal(auth_headers)
    monkeypatch.setattr(ss, "_through_door", lambda: False)
    monkeypatch.setattr(ss, "listing_here", lambda *a, **_kw: {"path": "", "entries": []})
    monkeypatch.setattr(ss, "_pal", lambda: None)
    monkeypatch.setattr(ss, "_pool_of", lambda name, pal: "tank")
    monkeypatch.setattr(ss, "_live_root", lambda name, pal, pool: ann_home)
    for call in (
        lambda: ss.browse("homes.pf_ann@auto", "", principal=admin),
        lambda: ss.may_restore_into("homes.pf_ann@auto", "diary.txt", admin),
    ):
        with pytest.raises(HTTPException) as e:
            call()
        assert getattr(e.value, "error", "") == "private_folder_password"
    private_pass.grant(admin, "pf_ann")
    assert ss.browse("homes.pf_ann@auto", "", principal=admin)["entries"] == []
    ss.may_restore_into("homes.pf_ann@auto", "diary.txt", admin)
