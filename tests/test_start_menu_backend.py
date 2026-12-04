"""What the Start menu reads from the server: whether the person may use Kib (/api/auth/me), their
apps with a logo they may load, category and search words (/api/apps/mine), the per-person logo
route, one shared Tailscale lookup for the apps list, and a launcher's list of virtual machines that
reads no disk."""

from __future__ import annotations

import pytest

from backend.auth import AuthenticatedPrincipal
from backend.services import app_access_store as store
from backend.services import app_logos, app_use, catalog_logos, public_links
from tests.app_access_fakes import gated, row

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
CDN = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png"
KID = {"id": "u-kid", "username": "kid", "scopes": ["files:read"], "groups": []}
ADMIN = {"id": "u-admin", "username": "admin", "scopes": ["*"], "groups": []}


@pytest.fixture
def apps(tmp_path, monkeypatch):
    rows = [
        row("jellyfin", 8096, image="jellyfin/jellyfin:10.9"),
        row("paperless", 8000, image="ghcr.io/paperless-ngx/paperless-ngx@sha256:" + "a" * 64),
        {**row("homemade", 8100, image="me/homemade:1"), "logo_label": "https://raw.githubusercontent.com/me/x/a.png"},
        {**row("sneaky", 8200, image="me/sneaky"), "logo_label": "http://192.0.2.7/logo.png"},
        {
            **row("fallback", 8300, image="me/fallback"),
            "logo_label": "https://raw.githubusercontent.com/o/r/main/static/img/icons/fallback.png",
        },
    ]
    gated(monkeypatch, tmp_path, rows, [])
    catalog = [
        {
            "id": "jellyfin",
            "image": "jellyfin/jellyfin:latest",
            "logo": f"{CDN}/jellyfin.png",
            "category": "media",
            "tags": ["movies", "tv", 3],
        },
        {
            "id": "jellyfin-copy",
            "image": "docker.io/jellyfin/jellyfin",
            "logo": f"{CDN}/other.png",
            "category": "other",
        },
        {"id": "paperless", "image": "ghcr.io/paperless-ngx/paperless-ngx:2", "logo": "", "category": "productivity"},
    ]
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: catalog)
    fetched: list[str] = []
    monkeypatch.setattr(catalog_logos, "fetch", lambda url: fetched.append(url) or (PNG, "image/png"))
    monkeypatch.setattr(catalog_logos, "cache_dir", lambda: str(tmp_path / "logos"))
    monkeypatch.setattr("backend.users_db.list_users", lambda: [])
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {})
    return {"rows": rows, "fetched": fetched, "catalog": catalog}


def _by_name(user, apps):
    return {a["name"]: a for a in app_use.mine(user, apps["rows"])}


# --- category, tags and logo in the list --------------------------------------------------------


def test_the_list_carries_the_catalog_category_tags_and_a_logo_address(apps):
    got = _by_name(ADMIN, apps)
    jf = got["jellyfin"]
    assert jf["category"] == "media" and jf["tags"] == ["movies", "tv"]  # the first app of an image wins
    assert jf["logo"].startswith("/api/apps/jellyfin/logo?v=")
    assert got["paperless"]["category"] == "productivity" and got["paperless"]["logo"] == ""  # digest dropped
    assert got["homemade"]["logo"].startswith("/api/apps/homemade/logo?v=")  # from the install's label
    assert got["homemade"]["category"] == "" and got["homemade"]["tags"] == []
    assert got["sneaky"]["logo"] == ""  # a label off the logo hosts is never fetched
    assert got["fallback"]["logo"] == ""  # the install's unpublished fallback icon
    assert apps["fetched"] == []  # listing fetches nothing


def test_the_logo_version_follows_its_source(apps):
    before = _by_name(ADMIN, apps)["jellyfin"]["logo"]
    apps["catalog"][0]["logo"] = f"{CDN}/jellyfin-new.png"
    app_logos._INDEX.clear()
    assert _by_name(ADMIN, apps)["jellyfin"]["logo"] != before


def test_a_catalog_that_cannot_be_read_keeps_the_last_table(apps, monkeypatch):
    assert app_logos.facts(apps["rows"][0])["category"] == "media"
    app_logos._INDEX["at"] = -1e12  # long ago

    def broken():
        raise OSError("gone")

    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", broken)
    assert app_logos.facts(apps["rows"][0])["category"] == "media"


def test_image_repo_matches_the_apps_window():
    assert app_logos.image_repo("docker.io/library/nginx:1.27") == "nginx"
    assert app_logos.image_repo("lscr.io/linuxserver/Jellyfin@sha256:" + "b" * 64) == "lscr.io/linuxserver/jellyfin"
    assert app_logos.image_repo("registry:5000/team/app:tag") == "registry:5000/team/app"


# --- the per-person logo ------------------------------------------------------------------------


def test_a_person_gets_only_the_logos_of_their_own_apps(apps):
    store.share("jellyfin", {"mode": "some", "people": ["u-kid"]}, {}, False, None, "admin")
    assert list(_by_name(KID, apps)) == ["jellyfin"]
    data, ctype = app_use.logo(KID, "jellyfin", apps["rows"])
    assert data == PNG and ctype == "image/png" and apps["fetched"] == [f"{CDN}/jellyfin.png"]
    app_use.logo(KID, "jellyfin", apps["rows"])
    assert len(apps["fetched"]) == 1  # kept after the first fetch
    for other in ("homemade", "paperless", "nothing-here"):
        with pytest.raises(app_use.NotYours):
            app_use.logo(KID, other, apps["rows"])
    with pytest.raises(app_use.NotYours):
        app_use.logo(ADMIN, "paperless", apps["rows"])  # an administrator's app without a logo
    assert app_use.logo(ADMIN, "homemade", apps["rows"])[1] == "image/png"


def test_a_logo_that_is_not_an_image_is_not_served(apps, monkeypatch):
    monkeypatch.setattr(catalog_logos, "fetch", lambda url: (b"<html>", "image/png"))
    with pytest.raises(app_use.NotYours):
        app_use.logo(ADMIN, "jellyfin", apps["rows"])


def _login(client, username, role_id):
    from backend.users_db import create_user

    user = create_user(username, username, "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return str(user["id"]), {"Authorization": f"Bearer {res.json()['token']}"}


def test_the_logo_route_answers_a_family_member_for_their_apps_only(client, apps):
    kid_id, kid = _login(client, "sm_kid", "kid")
    store.share("jellyfin", {"mode": "some", "people": [kid_id]}, {}, False, None, "admin")
    listed = client.get("/api/apps/mine", headers=kid).json()["apps"]
    assert [a["name"] for a in listed] == ["jellyfin"]
    assert set(listed[0]) >= {"logo", "category", "tags"}
    res = client.get(listed[0]["logo"], headers=kid)
    assert res.status_code == 200 and res.content == PNG
    assert res.headers["content-type"] == "image/png" and res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "private, max-age=86400"
    other = client.get("/api/apps/homemade/logo", headers=kid)
    assert other.status_code == 404 and other.json()["error"] == "app_use_not_found"
    assert client.get("/api/apps/..bad/logo", headers=kid).status_code == 400
    client.cookies.clear()
    assert client.get("/api/apps/jellyfin/logo").status_code == 401


def test_the_logo_route_refuses_an_api_token_without_app_rights(client, apps):
    from backend.users_db import create_scoped_api_token, get_user_by_username

    admin = get_user_by_username("admin")
    raw, _m = create_scoped_api_token(admin["id"], "script", scopes=["files:read"])
    res = client.get("/api/apps/jellyfin/logo", headers={"Authorization": f"Bearer {raw}"})
    assert res.status_code == 403


# --- one Tailscale lookup for the list ----------------------------------------------------------


def test_public_apps_share_one_tailscale_lookup(apps, monkeypatch):
    asked: list[int] = []
    monkeypatch.setattr(public_links, "_dns_lookup", lambda: asked.append(1) or "nas.example-tailnet.ts.net")
    for i, name in enumerate(("jellyfin", "homemade", "paperless")):
        store.put(name, "public", {"mode": "everyone"}, "admin", funnel_port=10000 + i)
    for _ in range(3):
        got = _by_name(KID, apps)
    assert got["homemade"]["public_url"] == "https://nas.example-tailnet.ts.net:10001/"
    assert len(asked) == 1


def test_a_failed_lookup_keeps_the_last_good_name(monkeypatch):
    answers = iter(["nas.example-tailnet.ts.net", None])
    monkeypatch.setattr(public_links, "_dns_lookup", lambda: next(answers))
    assert public_links.dns_name_cached() == "nas.example-tailnet.ts.net"
    assert public_links.dns_name_cached(max_age=0) == "nas.example-tailnet.ts.net"  # asked, failed, kept
    monkeypatch.setattr(public_links, "_dns_lookup", lambda: pytest.fail("asked again within the interval"))
    assert public_links.dns_name_cached() == "nas.example-tailnet.ts.net"


def test_the_lookup_tells_a_failure_from_no_name(monkeypatch):
    answers = iter(
        [
            (1, ""),
            (0, "not json"),
            (0, "[1]"),
            (0, '{"Self": {"DNSName": "nas.example-tailnet.ts.net."}}'),
            (0, "{}"),
            (1, ""),
        ]
    )
    monkeypatch.setattr(public_links, "_ts", lambda args, timeout=8.0: next(answers))
    assert [public_links._dns_lookup() for _ in range(5)] == [None, None, None, "nas.example-tailnet.ts.net", ""]
    assert public_links._dns_name() == ""  # a failure, for the callers that ask each time


# --- Kib on /api/auth/me ------------------------------------------------------------------------


@pytest.fixture
def ai_cfg(monkeypatch):
    state: dict = {"ai_role_access": {}}

    class Engine:
        def get_config(self):
            return dict(state)

    monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", lambda: Engine())
    return state


def test_auth_me_says_whether_the_person_may_use_kib(client, ai_cfg):
    _kid_id, kid = _login(client, "sm_kib_kid", "kid")
    _uid, user = _login(client, "sm_kib_user", "share_user")
    assert client.get("/api/auth/me", headers=kid).json()["ai"] == {"chat": False, "search": False}
    assert client.get("/api/auth/me", headers=user).json()["ai"] == {"chat": True, "search": True}
    ai_cfg.update(ai_role_access={"kid": True, "share_user": False}, ai_search_role_access={"kid": False})
    assert client.get("/api/auth/me", headers=kid).json()["ai"] == {"chat": True, "search": False}
    assert client.get("/api/auth/me", headers=user).json()["ai"] == {"chat": False, "search": True}
    # the same answer as Kib's own check
    assert client.get("/api/ai/access/me", headers=kid).json() == {"allowed": True, "search": False}


def test_the_superadmin_always_has_kib_and_unreadable_settings_count_as_off(monkeypatch):
    from backend.services import ai_access

    def broken():
        raise OSError("unreadable")

    monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", broken)
    assert ai_access.for_role("superadmin") == {"chat": True, "search": True}
    assert ai_access.for_role("share_user") == {"chat": False, "search": False}


# --- virtual machines for a launcher ------------------------------------------------------------


@pytest.fixture
def saved_vms(tmp_path, monkeypatch):
    from backend.fsutil import atomic_write_json
    from backend.services import vm_qemu, vm_store

    path = str(tmp_path / "vms.json")
    atomic_write_json(
        path,
        [
            {"id": "vm1", "name": "Den PC", "state": "running", "os_family": "windows", "disk_path": "/x.img"},
            {"id": "vm2", "name": "Lab", "state": "stopped", "mac": "52:54:00:00:00:01"},
            {"name": "no id"},
        ],
    )
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", path)
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: pytest.fail("the launcher list reads only the saved list"))
    return path


def test_the_launcher_list_says_who_may_open_the_console(saved_vms):
    from backend.api import vms

    reader = AuthenticatedPrincipal(user_id="r", username="r", scopes=["vms:read"])
    writer = AuthenticatedPrincipal(user_id="w", username="w", scopes=["vms:write"])
    got = vms.list_vms(launcher=True, principal=reader)
    assert got == [
        {"id": "vm1", "name": "Den PC", "state": "running", "os_family": "windows", "console": False},
        {"id": "vm2", "name": "Lab", "state": "stopped", "os_family": "", "console": False},
    ]
    assert [v["console"] for v in vms.list_vms(launcher=True, principal=writer)] == [True, True]


def test_the_launcher_route_keeps_the_vm_rights(client, auth_headers, saved_vms):
    res = client.get("/api/vms?launcher=1", headers=auth_headers)
    assert res.status_code == 200 and [v["console"] for v in res.json()] == [True, True]
    _kid_id, kid = _login(client, "sm_vm_kid", "kid")
    assert client.get("/api/vms?launcher=1", headers=kid).status_code == 403


def test_no_saved_list_means_no_machines(tmp_path, monkeypatch):
    from backend.api import vms
    from backend.services import vm_store

    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "none.json"))
    principal = AuthenticatedPrincipal(user_id="a", username="a", scopes=["*"])
    assert vms.list_vms(launcher=True, principal=principal) == []
