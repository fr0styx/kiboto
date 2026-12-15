"""A11-SEC-9: one e-mail address names one person. My account, an administrator's edit and a new
account refuse an address another active account carries (any case), in plain words. Addresses two
accounts already share are left as they are; invitations sent to such an address reach neither, and
the administrators are told once."""

import secrets

from backend.services import calendar_invites
from backend.users_db import create_user, get_user_by_username, update_user_profile

PASSWORD = "GoodPass123!"


def _login(client, username, email=""):
    if not get_user_by_username(username):
        create_user(username, username.title(), PASSWORD, role_id="share_user", email=email)
    r = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _mail():
    return f"mum-{secrets.token_hex(3)}@example.org"


def test_my_account_refuses_an_address_another_person_uses(client):
    mum_mail = _mail()
    create_user(f"mum{secrets.token_hex(2)}", "Mum", PASSWORD, role_id="share_user", email=mum_mail)
    headers = _login(client, f"teen{secrets.token_hex(2)}")
    body = {"display_name": "Teen", "email": mum_mail.upper(), "current_password": PASSWORD}
    r = client.put("/api/auth/me/profile", json=body, headers=headers)
    assert r.status_code == 409 and r.json()["error"] == "email_taken"
    assert "Another person at home uses this address." in r.text
    body["email"] = _mail()
    assert client.put("/api/auth/me/profile", json=body, headers=headers).status_code == 200


def test_an_administrator_cannot_give_two_people_one_address(client, auth_headers):
    mum_mail = _mail()
    mum = create_user(f"mum{secrets.token_hex(2)}", "Mum", PASSWORD, role_id="share_user", email=mum_mail)
    teen = create_user(f"teen{secrets.token_hex(2)}", "Teen", PASSWORD, role_id="share_user")
    r = client.put(f"/api/users/{teen['id']}", json={"email": mum_mail}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "email_taken"
    assert not get_user_by_username(teen["username"])["email"]
    # the person's own address again is no clash
    r = client.put(f"/api/users/{mum['id']}", json={"email": mum_mail, "display_name": "Mum L"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    new = {"username": f"kid{secrets.token_hex(2)}", "password": "An0ther-Good-Pass!", "role_id": "share_user"}
    r = client.post("/api/users", json={**new, "email": mum_mail}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "email_taken"
    assert get_user_by_username(new["username"]) is None


def test_a_shared_address_invites_neither_and_the_admins_are_told(monkeypatch):
    told = []
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: told.append(a))
    shared = _mail()
    a = create_user(f"ana{secrets.token_hex(2)}", "Ana", PASSWORD, role_id="share_user")
    b = create_user(f"den{secrets.token_hex(2)}", "Den", PASSWORD, role_id="share_user")
    update_user_profile(a["id"], email=shared)  # as an older Kiboto let it be
    update_user_profile(b["id"], email=shared.upper())
    mine = _mail()
    c = create_user(f"sam{secrets.token_hex(2)}", "Sam", PASSWORD, role_id="share_user", email=mine)
    by_mail = calendar_invites.emails()
    assert shared not in by_mail  # neither gets the invitations
    assert by_mail[mine] == c["id"]
    uids, outside = calendar_invites.resolve([f"mailto:{shared}"], {a["id"]: "Ana", b["id"]: "Den"}, by_mail)
    assert uids == [] and outside == [shared]  # mailed, never routed to one of them
    mine_told = [t for t in told if a["username"] in t[2]]
    assert len(mine_told) == 1 and b["username"] in mine_told[0][2]
    calendar_invites.emails()
    assert len([t for t in told if a["username"] in t[2]]) == 1  # told once
