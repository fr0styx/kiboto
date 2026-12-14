"""App Center's Settings and Ask to install (appui-b).

The household's default for new versions is kept as stored and only defaults to "tell me only" for
a household that never chose; a registry password is never sent back; an app's own "Update
automatically" can be turned off again so it follows the household; the access overview is for
administrators only; adults ask for an app and whoever installs apps approves or declines, while
kids and guests can do neither; one open request per app and person, gone after 30 days."""

from __future__ import annotations

import json
import time

import pytest

from backend.services import app_center_settings as acs
from backend.services import app_registries as areg
from backend.services import app_requests as ar
from backend.services import docker_updates as du
from backend.users_db import create_user, get_user_by_username


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(acs, "SETTINGS_FILE", str(tmp_path / "app_center.json"))
    monkeypatch.setattr(areg, "REGISTRIES_FILE", str(tmp_path / "app_registries.json"))
    monkeypatch.setattr(ar, "REQUESTS_FILE", str(tmp_path / "app_requests.json"))
    monkeypatch.setattr(du, "DOCKER_POLICIES_FILE", str(tmp_path / "policies.json"))
    monkeypatch.setattr(du, "_host_auths", lambda: {})
    return tmp_path


@pytest.fixture
def told(monkeypatch):
    sent: dict[str, list] = {"household": [], "person": []}
    monkeypatch.setattr(
        "backend.services.notifications.send_notification",
        lambda *a, **k: sent["household"].append((a, k)) or {"dispatched": True},
    )
    monkeypatch.setattr(
        "backend.services.notifications.notify_person",
        lambda who, title, msg, **k: sent["person"].append((who, title, k)) or True,
    )
    return sent


def _login(client, username, role_id, password="GoodPass123!"):
    if not get_user_by_username(username):  # the users database outlives a test
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# --- household settings -----------------------------------------------------------------------------


def test_a_household_that_never_chose_gets_tell_me_only():
    v = acs.view()
    assert (v["default_policy"], v["default_chosen"], v["check_hour"]) == ("notify", False, None)
    assert v["way_back_days"] == 7


def test_the_stored_household_default_is_kept(files, client, auth_headers):
    (files / "policies.json").write_text(json.dumps({"default": "auto", "jellyfin": "off"}))
    assert acs.default_policy() == ("auto", True)
    res = client.put("/api/docker/app-center/settings", json={"check_hour": 4}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["default_policy"] == "auto" and res.json()["check_hour"] == 4
    assert json.loads((files / "policies.json").read_text()) == {"default": "auto", "jellyfin": "off"}
    res = client.put("/api/docker/app-center/settings", json={"default_policy": "off"}, headers=auth_headers)
    assert res.json()["default_policy"] == "off" and res.json()["check_hour"] == 4
    res = client.put("/api/docker/app-center/settings", json={"every_day": True}, headers=auth_headers)
    assert res.json()["check_hour"] is None


def test_bad_settings_are_refused():
    with pytest.raises(ValueError):
        acs.change({"default_policy": "always"})
    with pytest.raises(ValueError):
        acs.change({"check_hour": 24})


def test_the_daily_look_runs_in_the_chosen_hour(monkeypatch):
    assert acs.daily_look_due(100000.0, 0.0, 86400) is True
    assert acs.daily_look_due(100000.0, 99000.0, 86400) is False
    acs.change({"check_hour": 4})
    monkeypatch.setattr("time.localtime", lambda t=None: time.struct_time((2026, 12, 9, 4, 5, 0, 2, 343, 0)))
    assert acs.daily_look_due(100000.0, 0.0, 86400) is True
    assert acs.daily_look_due(100000.0, 99000.0, 86400) is False  # ran within the hour already
    monkeypatch.setattr("time.localtime", lambda t=None: time.struct_time((2026, 12, 9, 9, 5, 0, 2, 343, 0)))
    assert acs.daily_look_due(100000.0, 0.0, 86400) is False


def test_a_registry_password_is_never_sent_back(files, client, auth_headers):
    body = {"registry": "https://GHCR.io/", "username": "sam", "password": "pw-never-shown-1"}
    res = client.put("/api/docker/app-center/registries", json=body, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json() == {"registries": [{"registry": "ghcr.io", "username": "sam", "saved": True}]}
    shown = client.get("/api/docker/app-center/settings", headers=auth_headers)
    assert "pw-never-shown-1" not in shown.text and shown.json()["registries"][0]["saved"] is True
    assert "pw-never-shown-1" not in (files / "app_registries.json").read_text()  # sealed on disk
    # an empty password keeps the one saved; pulls get it in Docker's form
    client.put(
        "/api/docker/app-center/registries", json={**body, "password": "", "username": "alex"}, headers=auth_headers
    )
    import base64

    auth = du.load_docker_host_credentials()["ghcr.io"]["auth"]
    assert base64.b64decode(auth).decode() == "alex:pw-never-shown-1"
    gone = client.delete("/api/docker/app-center/registries/ghcr.io", headers=auth_headers)
    assert gone.json() == {"registries": []}
    assert client.delete("/api/docker/app-center/registries/ghcr.io", headers=auth_headers).status_code == 404


def test_registry_sign_ins_need_a_password_and_an_address():
    with pytest.raises(ValueError):
        areg.save_registry("ghcr.io", "sam", "")
    with pytest.raises(ValueError):
        areg.save_registry("not a host!", "sam", "x")
    areg.save_registry("docker.io", "sam", "x")
    assert "https://index.docker.io/v1/" in areg.docker_auths()


def test_an_apps_own_update_automatically_can_follow_the_household_again(files, client, auth_headers):
    acs.change({"default_policy": "off"})
    res = client.post("/api/docker/updates/policies", json={"name": "jellyfin", "policy": "auto"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert du.get_container_update_policy("jellyfin") == "auto"
    client.post("/api/docker/updates/policies", json={"name": "jellyfin", "policy": "follow"}, headers=auth_headers)
    assert du.get_container_update_policy("jellyfin") == "off"  # the household's
    assert "jellyfin" not in du.get_container_update_policies()
    with pytest.raises(ValueError):
        du.set_container_update_policy("default", "follow")


def test_the_apps_view_is_saved_with_the_account(client, auth_headers):
    res = client.put("/api/auth/me/preferences", json={"apps_view": "cards"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["preferences"]["apps_view"] == "cards"
    assert client.put("/api/auth/me/preferences", json={"apps_view": "grid"}, headers=auth_headers).status_code == 422


# --- the access overview ----------------------------------------------------------------------------


def test_the_access_overview_is_for_administrators(files, client, auth_headers, monkeypatch):
    from backend.services import app_access_store

    monkeypatch.setattr(app_access_store, "STATE_FILE", str(files / "app_access.json"))
    app_access_store.share("jellyfin", {"mode": "everyone"}, {}, False, None, "admin")
    res = client.get("/api/docker/app-center/access", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["apps"]["jellyfin"]["who"] == "everyone"
    assert res.json()["default"]["who"] == "admins"
    op = _login(client, "denops", "app_operator")
    assert client.get("/api/docker/app-center/access", headers=op).status_code == 403


# --- Ask to install ---------------------------------------------------------------------------------


def test_an_adult_asks_and_the_household_is_told(client, auth_headers, told):
    jo = _login(client, "joasks", "share_user")
    mine = client.get("/api/apps/requests/mine", headers=jo)
    assert mine.status_code == 200 and mine.json() == {"can_ask": True, "can_install": False, "requests": []}
    listed = client.get("/api/apps/requests/catalog", headers=jo).json()["apps"]
    jf = next(a for a in listed if a["id"] == "jellyfin")
    assert set(jf) == {"id", "name", "description", "category", "self_install"}
    res = client.post("/api/apps/requests", json={"app_id": "jellyfin", "note": "for  movies"}, headers=jo)
    assert res.status_code == 200, res.text
    req = res.json()["request"]
    assert (req["who"], req["status"], req["note"]) == ("joasks", "open", "for movies")
    ((args, kw),) = told["household"]
    assert kw["text"]["title_key"] == "alert.app_ask.title" and kw["text"]["params"] == {
        "who": "joasks",
        "app": "Jellyfin",
    }
    again = client.post("/api/apps/requests", json={"app_id": "jellyfin"}, headers=jo)
    assert again.status_code == 409 and again.json()["error"] == "app_request_open"
    waiting = client.get("/api/apps/requests", headers=auth_headers).json()["requests"]
    assert [r["id"] for r in waiting] == [req["id"]]
    assert client.get("/api/apps/requests", headers=jo).status_code == 403


def test_approving_tells_the_asker_and_declining_too(client, auth_headers, told):
    jo = _login(client, "joasks", "share_user")
    a = client.post("/api/apps/requests", json={"app_id": "jellyfin"}, headers=jo).json()["request"]
    ok = client.post(f"/api/apps/requests/{a['id']}/approve", headers=auth_headers)
    assert ok.status_code == 200 and ok.json()["request"]["status"] == "approved"
    assert told["person"][0][0] == "joasks" and told["person"][0][2]["text"]["title_key"] == "alert.app_ask_yes.title"
    assert client.post(f"/api/apps/requests/{a['id']}/decline", headers=auth_headers).status_code == 409
    b = client.post("/api/apps/requests", json={"app_id": "jellyfin"}, headers=jo).json()["request"]
    no = client.post(f"/api/apps/requests/{b['id']}/decline", headers=auth_headers)
    assert no.json()["request"]["status"] == "declined"
    assert told["person"][1][2]["text"]["title_key"] == "alert.app_ask_no.title"
    seen = client.get("/api/apps/requests/mine", headers=jo).json()["requests"]
    assert [r["status"] for r in seen] == ["declined", "approved"]
    assert client.post("/api/apps/requests/0123456789abcdef/approve", headers=auth_headers).status_code == 404
    assert client.post("/api/apps/requests/nope/approve", headers=auth_headers).status_code == 400


def test_kids_and_guests_can_neither_ask_nor_see(client, told):
    for name, role in (("kidasks", "kid"), ("guestasks", "guest")):
        h = _login(client, name, role)
        assert client.post("/api/apps/requests", json={"app_id": "jellyfin"}, headers=h).status_code == 403
        assert client.get("/api/apps/requests/mine", headers=h).status_code == 403
        assert client.get("/api/apps/requests/catalog", headers=h).status_code == 403
    assert told["household"] == []


def test_someone_who_installs_does_not_ask(client, auth_headers, told):
    assert client.get("/api/apps/requests/mine", headers=auth_headers).json()["can_ask"] is False
    res = client.post("/api/apps/requests", json={"app_id": "jellyfin"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "app_request_installs"
    jo = _login(client, "joasks", "share_user")
    assert client.post("/api/apps/requests", json={"app_id": "no-such-app"}, headers=jo).status_code == 404
    assert client.post("/api/apps/requests", json={"app_id": "../x"}, headers=jo).status_code == 400


def test_requests_expire_after_thirty_days(files, told, monkeypatch):
    first = ar.ask("jo", "jellyfin")
    assert ar.ask("alex", "jellyfin")["id"] != first["id"]  # one per app AND person
    later = time.time() + 31 * 86400
    monkeypatch.setattr(ar.time, "time", lambda: later)
    assert ar.open_requests() == [] and ar.mine("jo") == []
    assert ar.ask("jo", "jellyfin")["status"] == "open"  # asking again is allowed once it expired
    with pytest.raises(ar.RequestError):
        ar.decide(first["id"], True, "admin")


def test_a_request_needs_a_person():
    with pytest.raises(ar.RequestError) as e:
        ar.ask("", "jellyfin")
    assert e.value.status == 403
