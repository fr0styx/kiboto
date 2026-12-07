"""OS10-OS-5: Make permanent puts every account and key back as the copy had them, and Bring back moves
people's private folders: both are confirmed by the server (428, an entry in the audit log), as
Delete copy is, and neither is open to an API token, only to a person's own sign-in."""

import pytest

from backend import door, machine_key, users_db
from backend.confirmations import ACTIONS
from backend.services import boot_environments as be

ADMIN_ID = "admin-00000000-0000-0000-0000-000000000001"
NAME = "@kiboto-pre-2.1.1-20261201-010203"
PROMOTE = "/api/system/machine/boot-environments/promote"
BRING = "/api/system/machine/boot-environments/bring-back"


@pytest.fixture
def boot(monkeypatch):
    asked = []
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(be, "running_from_copy", lambda: False)
    monkeypatch.setattr(be, "boot_environment_status", lambda **_kw: {"root_fs": "btrfs", "snapshots": []})
    monkeypatch.setattr(door, "via", lambda op, fn, **kw: asked.append(op) or {"ok": True})
    return asked


def test_both_actions_are_known():
    assert "{target}" in ACTIONS["system.boot_promote"] and "{target}" in ACTIONS["system.boot_bring_back"]


@pytest.mark.real_confirmations
def test_make_permanent_and_bring_back_ask_first(client, auth_headers, boot):
    for url, action in ((PROMOTE, "system.boot_promote"), (BRING, "system.boot_bring_back")):
        r = client.post(url, json={"name": NAME}, headers=auth_headers)
        assert r.status_code == 428, r.text
        assert r.json()["action"] == action and r.json()["target"] == NAME
    assert boot == []  # nothing reached root before the confirmation
    # with the token the page fetches after asking, it goes through
    for url, action, op in (
        (PROMOTE, "system.boot_promote", "boot.promote_copy"),
        (BRING, "system.boot_bring_back", "boot.bring_back"),
    ):
        tok = client.post("/api/confirmations", json={"action": action, "target": NAME}, headers=auth_headers)
        assert tok.status_code == 200, tok.text
        r = client.post(url, json={"name": NAME}, headers={**auth_headers, "X-Confirm-Token": tok.json()["token"]})
        assert r.status_code == 200, r.text
        assert boot[-1] == op


def test_an_api_token_cannot_make_a_copy_permanent_or_bring_folders_back(client, boot):
    raw, _ = users_db.create_scoped_api_token(ADMIN_ID, "os10 script", ["*"])
    bearer = {"Authorization": f"Bearer {raw}"}
    for url in (PROMOTE, BRING):
        r = client.post(url, json={"name": NAME}, headers=bearer)
        assert r.status_code == 403 and r.json()["error"] == "session_required", r.text
    assert boot == []
