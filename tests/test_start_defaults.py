"""The household's Start menu settings (stage 6b): default pins per role, and the group of Start an
installed app is listed in. Each person reads their own role's pins; only an administrator changes
them or moves an app; ids and groups are checked; choices are kept in the data folder."""

from __future__ import annotations

import json
import os

import pytest

from backend.services import app_access_store as store
from backend.services import app_use, start_defaults
from tests.app_access_fakes import gated, row


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Both files in a folder of the test's own."""
    monkeypatch.setattr(start_defaults.config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(store, "STATE_FILE", str(tmp_path / "app_access.json"))
    return tmp_path


def _login(client, username, role_id):
    from backend.users_db import create_user

    create_user(username, username, "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# --- the store ----------------------------------------------------------------------------------


def test_pins_are_checked_kept_in_order_once_and_capped(data):
    assert start_defaults.pins_for("kid") is None  # Kiboto's own until the household chooses
    kept = start_defaults.set_pins("kid", ["photos", "docker:jellyfin", "photos", "vm:win11", "fm"], "admin")
    assert kept == ["photos", "docker:jellyfin", "vm:win11", "fm"]
    assert start_defaults.pins_for("kid") == kept
    on_disk = json.loads((data / "start_defaults.json").read_text())
    assert on_disk["roles"] == {"kid": kept} and on_disk["by"] == "admin"
    for bad in (["../etc"], ["Photos"], [""], ["docker:"], [1], "fm", None, ["x" * 41]):
        with pytest.raises(ValueError):
            start_defaults.set_pins("kid", bad)
    with pytest.raises(ValueError):
        start_defaults.set_pins("kid", [f"app-{i}" for i in range(start_defaults.MAX_PINS + 1)])
    with pytest.raises(ValueError):
        start_defaults.set_pins("../kid", ["fm"])
    assert start_defaults.pins_for("kid") == kept  # nothing refused was written


def test_reset_gives_kiboto_defaults_back_and_a_spoiled_file_reads_as_none(data):
    start_defaults.set_pins("kid", ["photos"])
    start_defaults.set_pins("guest", ["fm"])
    start_defaults.reset("kid")
    start_defaults.reset("nobody")  # nothing to reset: the file stays as it was
    assert start_defaults.pins_for("kid") is None and start_defaults.all_pins() == {"guest": ["fm"]}
    (data / "start_defaults.json").write_text(json.dumps({"roles": {"kid": "fm", "guest": ["fm", 3]}}))
    from backend import fsutil

    fsutil.clear_json_cache()
    assert start_defaults.pins_for("kid") is None and start_defaults.all_pins() == {}
    (data / "start_defaults.json").write_text("[]")
    fsutil.clear_json_cache()
    assert start_defaults.all_pins() == {}


def test_the_roles_come_with_their_names_and_scopes():
    roles = {r["id"]: r for r in start_defaults.roles()}
    assert {"superadmin", "share_user", "kid", "guest"} <= set(roles)
    assert roles["superadmin"]["scopes"] == ["*"] and roles["kid"]["name"]


def test_an_app_moves_to_another_group_and_back(data):
    assert store.start_group(store.record("jellyfin")) == "installed"
    store.set_start_group("jellyfin", "tools", "admin")
    assert store.start_group(store.record("jellyfin")) == "tools"
    assert store.record("jellyfin")["mode"] == "home"  # an app never set gets a record of its own
    store.put("jellyfin", "private", None, "admin")  # its reach changes: where Start lists it does not
    store.set_in_start("jellyfin", False, "admin")
    store.put("jellyfin", "home", None, "admin")
    rec = store.record("jellyfin")
    assert store.start_group(rec) == "tools" and store.in_start(rec) is False
    store.set_start_group("jellyfin", "installed")
    assert "start_group" not in store._read()["apps"]["jellyfin"]
    assert store.start_group({"start_group": "nowhere"}) == "installed"
    for name, group in (("..bad", "tools"), ("jellyfin", "games")):
        with pytest.raises(ValueError):
            store.set_start_group(name, group)


def test_the_group_is_in_each_persons_list(tmp_path, monkeypatch):
    rows = [row("jellyfin", 8096)]
    gated(monkeypatch, tmp_path, rows, [])
    monkeypatch.setattr("backend.users_db.list_users", lambda: [])
    store.share("jellyfin", {"mode": "everyone"}, {}, False, None, "admin")
    kid = {"id": "u-kid", "username": "kid", "scopes": ["files:read"], "groups": []}
    assert [a["group"] for a in app_use.mine(kid, rows)] == ["installed"]
    store.set_start_group("jellyfin", "files", "admin")
    assert [a["group"] for a in app_use.mine(kid, rows)] == ["files"]


def test_the_groups_match_the_route_and_the_front_end():
    from typing import get_args

    from backend.api.app_access import AppStartGroupIn

    assert get_args(AppStartGroupIn.model_fields["group"].annotation) == store.START_GROUPS
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "frontend", "src", "app-registry.js"), encoding="utf-8") as f:
        src = f.read()
    assert "export const APP_GROUPS = ['" + "', '".join(store.START_GROUPS) + "'];" in src


# --- the routes ---------------------------------------------------------------------------------


def test_each_person_reads_their_own_roles_pins_and_only_an_administrator_all(client, auth_headers, data):
    kid = _login(client, "stdef_kid", "kid")
    start_defaults.set_pins("kid", ["photos", "fm"])
    mine = client.get("/api/start/defaults", headers=kid)
    assert mine.status_code == 200
    assert mine.json() == {"role": "kid", "pins": ["photos", "fm"], "max": start_defaults.MAX_PINS}
    admin = client.get("/api/start/defaults", headers=auth_headers).json()
    assert admin["role"] == "superadmin" and admin["pins"] is None
    roles = {r["id"]: r for r in admin["roles"]}
    assert roles["kid"]["pins"] == ["photos", "fm"] and roles["guest"]["pins"] is None
    assert roles["superadmin"]["kib"] is True and roles["kid"]["scopes"]
    client.cookies.clear()  # the sign-ins above left their cookie
    assert client.get("/api/start/defaults").status_code == 401


def test_only_an_administrator_changes_the_pins(client, auth_headers, data):
    member = _login(client, "stdef_member", "share_user")
    assert client.put("/api/start/defaults/kid", json={"pins": ["fm"]}, headers=member).status_code == 403
    assert client.delete("/api/start/defaults/kid", headers=member).status_code == 403
    assert start_defaults.pins_for("kid") is None
    res = client.put("/api/start/defaults/kid", json={"pins": ["videos", "photos", "videos"]}, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"role": "kid", "pins": ["videos", "photos"]}
    assert start_defaults.pins_for("kid") == ["videos", "photos"]
    bad = client.put("/api/start/defaults/kid", json={"pins": ["<script>"]}, headers=auth_headers)
    assert bad.status_code == 400 and bad.json()["error"] == "start_pins_invalid"
    many = {"pins": [f"a{i}" for i in range(start_defaults.MAX_PINS + 1)]}
    assert client.put("/api/start/defaults/kid", json=many, headers=auth_headers).status_code == 422
    missing = client.put("/api/start/defaults/no-such-role", json={"pins": []}, headers=auth_headers)
    assert missing.status_code == 404 and missing.json()["error"] == "start_role_not_found"
    assert client.put("/api/start/defaults/bad%20role", json={"pins": []}, headers=auth_headers).status_code == 400
    res = client.delete("/api/start/defaults/kid", headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"role": "kid", "pins": None}
    assert start_defaults.pins_for("kid") is None


def test_only_an_administrator_moves_an_app(client, auth_headers, data):
    member = _login(client, "stdef_member2", "share_user")
    path = "/api/docker/apps/jellyfin/start/group"
    assert client.put(path, json={"group": "tools"}, headers=member).status_code == 403
    res = client.put(path, json={"group": "tools"}, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"name": "jellyfin", "group": "tools"}
    assert store.start_group(store.record("jellyfin")) == "tools"
    assert client.put(path, json={"group": "games"}, headers=auth_headers).status_code == 422
    bad = client.put("/api/docker/apps/..bad/start/group", json={"group": "tools"}, headers=auth_headers)
    assert bad.status_code == 400
