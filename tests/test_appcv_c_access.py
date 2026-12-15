"""App Center access settings (appcv-c): who may install, and what a new app is open to.

Every choice not saved keeps what Kiboto did before: administrators and App managers install, a new
app is for administrators until shared and reachable at home only; Kiboto's sign-in in front of new
apps is on (the safest). Only administrators change these. Apps installed before keep what they have;
a new app gets the choices however it was installed; an adult installs only while adults may, only
plain apps of Kiboto's catalog, and never through Compose, a template, a link or a "docker run" line."""

from __future__ import annotations

import types

import pytest

from backend.services import app_access as aa
from backend.services import app_access_new as new
from backend.services import app_access_store as store
from backend.services import app_catalog, app_gate, app_self_install, firewall
from backend.services import app_center_prefs as prefs
from backend.users_db import create_user, get_user_by_username
from tests.app_access_fakes import Gates, gated, row

T0 = 1_800_000_000.0


def _login(client, username, role_id, password="GoodPass123!"):
    if not get_user_by_username(username):
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A NAS with two apps from before, Kiboto's firewall on and Kiboto on the host's network."""
    calls: list = []
    rows = [
        {**row("jellyfin", 8096), "created": T0 - 500},
        {**row("paperless", 8000), "created": T0 - 400},
        {**row("kiboto-id", 1411), "kiboto_own": True, "created": T0 + 50},
    ]
    gated(monkeypatch, tmp_path, rows, calls)
    home = Gates(calls)
    home.ports = lambda: sorted(home.on)  # type: ignore[attr-defined]
    monkeypatch.setattr(app_gate, "HOME_GATES", home)
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: True)
    monkeypatch.setattr(aa, "sync_tailnet", lambda: calls.append(["sync_tailnet"]) or "")
    monkeypatch.setattr(firewall, "keep_current", lambda: calls.append(["firewall_reload"]) or True)
    assert new.apply(rows, T0) == []  # the first look: the apps here now stay as they are
    return {"rows": rows, "calls": calls, "home": home}


def _install(box, name, port, at=T0 + 100, **kw):
    box["rows"].append({**row(name, port), "created": at, **kw})


# --- the choices --------------------------------------------------------------------------------------


def test_choices_never_saved_are_the_safest_and_what_kiboto_did_before():
    got = prefs.read()
    assert (got["install_by"], got["new_open"], got["new_reach"], got["new_sign_in"]) == (
        "admins",
        "admins",
        "home",
        True,
    )
    out = prefs.save({"install_by": "adults", "new_open": "everyone", "new_reach": "private", "new_sign_in": False})
    assert (out["install_by"], out["new_open"], out["new_reach"], out["new_sign_in"]) == (
        "adults",
        "everyone",
        "private",
        False,
    )
    for bad in ({"install_by": "kids"}, {"new_open": "some"}, {"new_reach": "public"}, {"new_sign_in": "yes"}):
        with pytest.raises(ValueError):
            prefs.checked(bad)


def test_never_the_internet_from_the_settings_page(client, auth_headers):
    res = client.put("/api/docker/app-center/settings", json={"new_reach": "public"}, headers=auth_headers)
    assert res.status_code == 422


def test_only_administrators_change_them(client, auth_headers):
    op = _login(client, "opsets", "app_operator")
    for field, value in (("install_by", "adults"), ("new_open", "everyone"), ("new_reach", "private")):
        res = client.put("/api/docker/app-center/settings", json={field: value}, headers=op)
        assert res.status_code == 403 and res.json()["error"] == "app_center_admins_only"
    assert client.put("/api/docker/app-center/settings", json={"new_sign_in": False}, headers=op).status_code == 403
    assert client.put("/api/docker/app-center/settings", json={"keep_days": 30}, headers=op).status_code == 200
    assert prefs.read()["install_by"] == "admins"
    res = client.put("/api/docker/app-center/settings", json={"install_by": "adults"}, headers=auth_headers)
    assert res.status_code == 200 and res.json()["install_by"] == "adults"
    got = client.get("/api/docker/app-center/settings", headers=op).json()
    assert (got["install_by"], got["new_open"], got["new_reach"], got["new_sign_in"]) == (
        "adults",
        "admins",
        "home",
        True,
    )


# --- who may install ------------------------------------------------------------------------------------

INSTALL_PATHS = [
    ("/api/docker/catalog/jellyfin/deploy", {}),
    ("/api/docker/catalog/sideload", {"url": "https://example.org/template.xml"}),
    ("/api/docker/convert/run", {"command": "docker run -d nginx"}),
    ("/api/docker/convert/link", {"url": "https://example.org/compose.yaml"}),
    ("/api/docker/stacks/mine/create", {"content": "services: {}"}),
    ("/api/docker/stacks/mine/apply", {"content": "services: {}"}),
    ("/api/docker/catalog/bundles/media/prepare", {}),
    ("/api/docker/apps/mine/git", {"url": "https://example.org/x.git"}),
]


@pytest.mark.parametrize("who", ["admins", "adults"])
@pytest.mark.parametrize("path, body", INSTALL_PATHS)
def test_an_adult_never_installs_through_compose_templates_links_or_the_catalog_page(client, who, path, body):
    prefs.save({"install_by": who})
    jo = _login(client, "jonoinst", "share_user")
    assert client.post(path, json=body, headers=jo).status_code == 403


@pytest.fixture
def adult_install(client, monkeypatch):
    """The install itself stubbed: the deploy says it made the container, at once in this thread."""
    ran: list = []

    def deploy(app_id, **kw):
        ran.append((app_id, kw))
        yield {"step": "pull", "percent": 50, "message": "Pulling"}
        yield {"step": "success", "percent": 100, "container_name": app_id, "done": True}

    class Now:
        def __init__(self, target, **_kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr("backend.api.pool_first.system_disk.waits_for_pool", lambda: False)
    monkeypatch.setattr(app_catalog, "stream_deploy_catalog_app", deploy)
    monkeypatch.setattr(app_catalog, "default_storage_root", lambda: "/srv/apps")
    monkeypatch.setattr(app_catalog, "password_reasons", lambda app: [])
    monkeypatch.setattr(
        app_catalog,
        "resolve_app_port_conflict",
        lambda app_id: {"suggested_port": 8097, "existing_container": None},
    )
    monkeypatch.setattr(app_self_install, "threading", types.SimpleNamespace(Thread=Now))
    adopted: list = []
    monkeypatch.setattr(
        "backend.services.app_access_new.adopt", lambda name, installer=None, **_kw: adopted.append((name, installer))
    )
    return {"ran": ran, "adopted": adopted}


def test_while_administrators_install_an_adult_asks_instead(client, adult_install):
    jo = _login(client, "joadult", "share_user")
    mine = client.get("/api/apps/requests/mine", headers=jo).json()
    assert mine["can_ask"] is True and mine["can_install"] is False
    res = client.post("/api/apps/install", json={"app_id": "vaultwarden"}, headers=jo)
    assert res.status_code == 403 and res.json()["error"] == "app_install_not_yours"
    assert adult_install["ran"] == []


def test_kids_and_guests_never_install(client, adult_install):
    prefs.save({"install_by": "adults"})
    for name, role in (("kidinst", "kid"), ("guestinst", "guest")):
        h = _login(client, name, role)
        assert client.post("/api/apps/install", json={"app_id": "vaultwarden"}, headers=h).status_code == 403
    assert adult_install["ran"] == []


def test_when_adults_may_an_adult_installs_a_plain_catalog_app_with_the_defaults(client, adult_install):
    prefs.save({"install_by": "adults"})
    jo = _login(client, "joinstalls", "share_user")
    mine = client.get("/api/apps/requests/mine", headers=jo).json()
    assert mine["can_install"] is True and mine["can_ask"] is True  # the rest are still asked for
    listed = {a["id"]: a for a in client.get("/api/apps/requests/catalog", headers=jo).json()["apps"]}
    assert listed["vaultwarden"]["self_install"] is True
    assert listed["wg-easy"]["self_install"] is False and listed["minidlna"]["self_install"] is False
    res = client.post("/api/apps/install", json={"app_id": "vaultwarden"}, headers=jo)
    assert res.status_code == 202, res.text
    assert res.json()["started"] is True
    [(app_id, kw)] = adult_install["ran"]
    assert app_id == "vaultwarden" and kw == {"host_port": 8097, "storage_root": "/srv/apps"}
    [(name, installer)] = adult_install["adopted"]
    assert name == "vaultwarden" and installer["username"] == "joinstalls" and installer["id"]


@pytest.mark.parametrize(
    "app_id, setup, status, code",
    [
        ("wg-easy", None, 403, "app_install_needs_admin"),  # extra powers (NET_ADMIN)
        ("minidlna", None, 403, "app_install_needs_admin"),  # the host's network
        ("vaultwarden", "password", 403, "app_install_needs_admin"),  # Kiboto OS asks an admin's password
        ("vaultwarden", "there", 409, "app_install_there"),
        ("no-such-app", None, 404, "app_request_no_app"),
    ],
)
def test_an_adult_never_installs_more_than_a_plain_app(client, adult_install, monkeypatch, app_id, setup, status, code):
    prefs.save({"install_by": "adults"})
    if setup == "password":
        monkeypatch.setattr(app_catalog, "password_reasons", lambda app: ["a device"])
    if setup == "there":
        monkeypatch.setattr(
            app_catalog, "resolve_app_port_conflict", lambda a: {"suggested_port": 1, "existing_container": {"id": "x"}}
        )
    jo = _login(client, "joplain", "share_user")
    res = client.post("/api/apps/install", json={"app_id": app_id}, headers=jo)
    assert res.status_code == status and res.json()["error"] == code
    assert adult_install["ran"] == []


def test_an_app_of_another_source_is_for_an_administrator(monkeypatch):
    prefs.save({"install_by": "adults"})
    monkeypatch.setattr(app_catalog, "get_catalog_app", lambda a: {"id": a, "source_id": "community"})
    adult = types.SimpleNamespace(username="jo", has_any_scope=lambda *s: False, has_scope=lambda s: s == "system:view")
    with pytest.raises(app_self_install.InstallRefused) as e:
        app_self_install.start(adult, "community_thing")
    assert e.value.code == "app_install_needs_admin"


def test_app_managers_install_in_app_center_not_from_my_apps(client):
    prefs.save({"install_by": "adults"})
    op = _login(client, "opmine", "app_operator")
    assert client.get("/api/apps/requests/mine", headers=op).json()["can_install"] is False


# --- what a new app starts with -------------------------------------------------------------------------


def test_apps_from_before_keep_what_they_have(box):
    box["rows"][0] = {**box["rows"][0], "created": T0 + 200}  # an update recreated it later
    _install(box, "old-one", 7000, at=T0 - 50)  # made before the first look (Docker did not answer then)
    assert new.apply(box["rows"], T0 + 300) == []
    assert store.records() == {}


def test_a_new_app_starts_for_administrators_at_home_behind_kibotos_sign_in(box):
    _install(box, "immich", 2283)
    assert new.apply(box["rows"], T0 + 160) == ["immich"]
    rec = store.record("immich")
    assert rec["mode"] == "home" and rec["who"]["mode"] == "admins"
    assert rec["sign_in_only"] is True and rec["gate_port"] and box["home"].on == {rec["gate_port"]: "immich"}
    assert firewall.sign_in_only_apps() and ["sync_tailnet"] in box["calls"]
    assert "kiboto-id" not in store.records()  # Kiboto's own never
    assert new.apply(box["rows"], T0 + 220) == []  # once


def test_the_household_can_open_new_apps_to_everyone_and_the_private_network(box):
    prefs.save({"new_open": "everyone", "new_reach": "private", "new_sign_in": False})
    _install(box, "mealie", 9925)
    box["calls"].clear()
    assert new.apply(box["rows"], T0 + 160) == ["mealie"]
    rec = store.record("mealie")
    assert (rec["mode"], rec["who"]["mode"], rec["sign_in_only"]) == ("private", "everyone", False)
    assert "sign_in_wanted" not in rec and box["home"].on == {}
    assert ["sync_tailnet"] in box["calls"]


def test_without_kibotos_firewall_the_sign_in_is_left_off_and_says_why(box, monkeypatch):
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: False)
    _install(box, "immich", 2283)
    new.apply(box["rows"], T0 + 160)
    rec = store.record("immich")
    assert rec["sign_in_only"] is False and rec["sign_in_skipped"] == "no_firewall" and box["home"].on == {}
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: True)
    new.apply(box["rows"], T0 + 220)
    assert store.record("immich")["sign_in_only"] is False  # turning the firewall on later changes nothing


def test_an_app_still_starting_gets_the_sign_in_once_it_answers(box, monkeypatch):
    answer = {"web": None}
    monkeypatch.setattr(aa, "probe", lambda port: answer["web"])
    _install(box, "immich", 2283)
    new.apply(box["rows"], T0 + 160)
    assert store.record("immich")["sign_in_only"] is False and store.record("immich")["sign_in_wanted"]
    answer["web"] = "http"
    new.apply(box["rows"], T0 + 220)
    rec = store.record("immich")
    assert rec["sign_in_only"] is True and not rec.get("sign_in_wanted")


def test_an_app_that_never_answers_is_given_up_on(box, monkeypatch):
    monkeypatch.setattr(aa, "probe", lambda port: None)
    _install(box, "immich", 2283)
    new.apply(box["rows"], T0 + 160)
    new.apply(box["rows"], T0 + 160 + new.PENDING_SECS + 1)
    rec = store.record("immich")
    assert rec["sign_in_only"] is False and rec["sign_in_skipped"] == "not_http" and not rec.get("sign_in_wanted")


def test_an_app_without_a_web_page_keeps_its_ports(box):
    _install(box, "mosquitto", 1883, primary_port=None, webui_url="")
    box["rows"][-1]["ports"][0]["public_port"] = 1883
    new.apply(box["rows"], T0 + 160)
    assert store.record("mosquitto")["sign_in_skipped"] == "no_web_page"


def test_the_person_who_installed_it_may_open_it_while_new_apps_are_for_administrators(box):
    assert new.adopt("vaultwarden", installer={"id": "u-jo", "username": "jo"}, now=T0 + 160)
    assert store.record("vaultwarden")["who"] == {"mode": "some", "people": ["u-jo"], "groups": []}
    prefs.save({"new_open": "everyone"})
    assert new.adopt("mealie", installer={"id": "u-jo", "username": "jo"}, now=T0 + 160)
    assert store.record("mealie")["who"]["mode"] == "everyone"
    assert not new.adopt("jellyfin")  # here before: never adopted
    assert not new.adopt("vaultwarden")  # has a choice of its own


def test_a_damaged_record_of_what_was_here_makes_nothing_new(box):
    data = store._read()
    data["existing"] = "broken"
    from backend.fsutil import atomic_write_json

    atomic_write_json(store.STATE_FILE, data)
    _install(box, "immich", 2283)
    assert new.apply(box["rows"], T0 + 160) == [] and store.existing() == (set(), 0.0)


def test_no_answer_from_docker_adopts_nothing(box):
    assert new.apply([], T0 + 160) == []


def test_an_install_from_app_center_adopts_its_app_at_once(client, auth_headers, monkeypatch):
    adopted: list = []

    def deploy(app_id, **kw):
        yield {"step": "success", "percent": 100, "container_name": "vaultwarden", "done": True}

    async def no_password(*_a, **_kw):
        return None, None

    monkeypatch.setattr("backend.api.pool_first.system_disk.waits_for_pool", lambda: False)
    monkeypatch.setattr("backend.api.catalog._install_reauth", no_password)
    monkeypatch.setattr(app_catalog, "stream_deploy_catalog_app", deploy)
    monkeypatch.setattr("backend.services.app_access_new.adopt", lambda name, **_kw: adopted.append(name))
    res = client.post("/api/docker/catalog/vaultwarden/deploy", json={}, headers=auth_headers)
    assert res.status_code == 200 and '"success"' in res.text
    assert adopted == ["vaultwarden"]
