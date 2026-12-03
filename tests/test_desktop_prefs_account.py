"""A person's desktop (dock, widgets and the weather place, glass...) is kept with their account, so
every browser and every address of the NAS shows it; only known names are kept, and not too much."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.api.auth import MyPreferences
from backend.services import desktop_prefs
from backend.users_db import create_user, get_user_by_username

PLACE = '{"weatherCity":"Oslo","weatherLat":59.91,"weatherLon":10.75}'
JS_LIST = Path(__file__).resolve().parents[1] / "frontend" / "src" / "account-desktop-prefs.js"


def _sign_in(client, name: str) -> dict[str, str]:
    if not get_user_by_username(name):
        create_user(name, name.title(), "GoodPass123!", role_id="share_user")
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_the_browser_and_the_server_keep_the_same_names():
    block = re.search(r"export const DESKTOP_KEYS = \[(.*?)\];", JS_LIST.read_text(), re.S)
    assert block, "DESKTOP_KEYS not found in account-desktop-prefs.js"
    assert set(re.findall(r"'([a-z0-9_]+)'", block.group(1))) == desktop_prefs.DESKTOP_KEYS


@pytest.mark.parametrize("name", ["kiboto_token", "kiboto_signed_in", "kiboto_window_bounds_v2", "anything"])
def test_a_name_that_is_not_a_desktop_setting_is_refused(name):
    with pytest.raises(ValidationError, match="Not a desktop setting"):
        MyPreferences(desktop={name: "1"})


def test_too_much_in_one_save_is_refused():
    with pytest.raises(ValidationError, match="too large"):
        MyPreferences(desktop={"kiboto_widgets_config": "x" * (desktop_prefs.DESKTOP_MAX_BYTES + 1)})


def test_merge_changes_only_the_names_sent_and_null_forgets():
    current = {"kiboto_dock_size": "large", "kiboto_glass_blur": "20", "kiboto_gone": "1"}
    merged = desktop_prefs.merge(current, {"kiboto_glass_blur": None, "kiboto_eco_mode": "true"})
    assert merged == {"kiboto_dock_size": "large", "kiboto_eco_mode": "true"}  # an unknown kept name is dropped


def test_the_desktop_is_kept_with_the_account_and_follows_to_a_new_sign_in(client):
    headers = _sign_in(client, "desk_dana")
    r = client.put(
        "/api/auth/me/preferences",
        json={"desktop": {"kiboto_widgets_config": PLACE, "kiboto_dock_size": "large"}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    r = client.put("/api/auth/me/preferences", json={"desktop": {"kiboto_dock_size": None}}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["preferences"]["desktop"] == {"kiboto_widgets_config": PLACE}
    # another browser: a new sign-in carries the settings, and so does the account read
    again = client.post("/api/auth/login", json={"username": "desk_dana", "password": "GoodPass123!"}).json()
    assert again["user"]["preferences"]["desktop"] == {"kiboto_widgets_config": PLACE}
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {again['token']}"}).json()
    assert me["preferences"]["desktop"]["kiboto_widgets_config"] == PLACE


def test_other_settings_stay_when_the_desktop_changes(client):
    headers = _sign_in(client, "desk_dev")
    assert client.put("/api/auth/me/preferences", json={"clock_format": "12"}, headers=headers).status_code == 200
    r = client.put("/api/auth/me/preferences", json={"desktop": {"kiboto_eco_mode": "true"}}, headers=headers)
    prefs = r.json()["preferences"]
    assert prefs["clock_format"] == "12"
    assert prefs["desktop"] == {"kiboto_eco_mode": "true"}


def test_an_unknown_name_is_refused_by_the_api(client):
    headers = _sign_in(client, "desk_dora")
    r = client.put("/api/auth/me/preferences", json={"desktop": {"kiboto_token": "x"}}, headers=headers)
    assert r.status_code == 422


def test_the_kept_total_stays_under_the_limit(client):
    headers = _sign_in(client, "desk_dax")
    half = "x" * (desktop_prefs.DESKTOP_MAX_BYTES // 2 + 100)
    r = client.put("/api/auth/me/preferences", json={"desktop": {"kiboto_widgets_config": half}}, headers=headers)
    assert r.status_code == 200, r.text
    r = client.put(
        "/api/auth/me/preferences", json={"desktop": {"kiboto_desktop_icon_positions_v3": half}}, headers=headers
    )
    assert r.status_code == 400
    assert r.json()["error"] == "desktop_too_large"
    me = client.get("/api/auth/me", headers=headers).json()
    assert set(me["preferences"]["desktop"]) == {"kiboto_widgets_config"}


def test_an_administrator_sees_no_ones_desktop_and_keeps_it_when_changing_the_account(client, auth_headers):
    headers = _sign_in(client, "desk_dina")
    client.put("/api/auth/me/preferences", json={"desktop": {"kiboto_widgets_config": PLACE}}, headers=headers)
    uid = get_user_by_username("desk_dina")["id"]
    detail = client.get(f"/api/users/{uid}", headers=auth_headers)
    assert detail.status_code == 200, detail.text
    assert "desktop" not in (detail.json().get("preferences") or {})
    r = client.put(f"/api/users/{uid}", json={"preferences": {"advanced": True}}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert get_user_by_username("desk_dina")["preferences"]["desktop"] == {"kiboto_widgets_config": PLACE}
