"""Every Docker app shows its own icon (app_logos): the catalog's app of its image, its label, a catalog
logo named like its image or its container, else its stack's main container's icon. Checked against
Kiboto's own built-in catalog with names as people's stacks really have them."""

from __future__ import annotations

import urllib.parse

import pytest

from backend.services import app_logos, catalog_logos
from backend.services.catalog_templates import CURATED_APP_CATALOG

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
SET = "https://raw.githubusercontent.com/homarr-labs/dashboard-icons/main/png/"
LABEL = "https://raw.githubusercontent.com/someone/icons/main/homemade.png"


def icon(name: str) -> str:
    return f"{SET}{name}.png"


@pytest.fixture(autouse=True)
def catalog(monkeypatch):
    """The real built-in catalog (its logos are addresses in the dashboard-icons set)."""
    apps = [dict(a) for a in CURATED_APP_CATALOG]
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: apps)
    monkeypatch.setattr(app_logos, "_INDEX", {})
    return apps


def c(name, image, stack="", service="", port=0, label=""):
    return {
        "name": name,
        "image": image,
        "stack": stack,
        "service": service,
        "primary_port": port,
        "webui_url": f"http://[HOST]:{port}" if port else "",
        "ports": [{"public_port": port, "private_port": port, "type": "tcp"}] if port else [],
        "logo_label": label,
    }


def icons(rows):
    return {r["name"]: app_logos.source(r, rows) for r in rows}


def test_a_stacks_database_cache_and_worker_wear_the_apps_icon():
    # as Immich's own compose file names them
    rows = [
        c("immich_server", "ghcr.io/immich-app/immich-server:release", "immich", "immich-server", 2283),
        c(
            "immich_machine_learning",
            "ghcr.io/immich-app/immich-machine-learning:release",
            "immich",
            "immich-machine-learning",
        ),
        c("immich_postgres", "ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0", "immich", "database"),
        c("immich_redis", "docker.io/valkey/valkey:8-bookworm@sha256:" + "f" * 64, "immich", "redis"),
    ]
    assert set(icons(rows).values()) == {icon("immich")}


def test_compose_numbered_names_and_plain_database_images_follow_the_main_container():
    rows = [
        c("paperless-webserver-1", "ghcr.io/paperless-ngx/paperless-ngx:latest", "paperless", "webserver", 8000),
        c("paperless-broker-1", "docker.io/library/redis:7", "paperless", "broker"),
        c("paperless-db-1", "docker.io/library/postgres:16", "paperless", "db"),
    ]
    assert set(icons(rows).values()) == {icon("paperless-ngx")}


def test_apps_sharing_one_stack_keep_their_own_icons():
    rows = [
        c("sonarr", "ghcr.io/hotio/sonarr:release", "arr", "sonarr", 8989),  # not the catalog's image
        c("radarr", "lscr.io/linuxserver/radarr:latest", "arr", "radarr", 7878),
        c("downloads-prowlarr-1", "ghcr.io/example/indexer:1", "arr", "prowlarr", 9696),  # its service names it
    ]
    assert icons(rows) == {"sonarr": icon("sonarr"), "radarr": icon("radarr"), "downloads-prowlarr-1": icon("prowlarr")}


@pytest.mark.parametrize(
    "image,want",
    [
        ("ghcr.io/home-assistant/home-assistant:stable", "home-assistant"),  # the catalog's own image
        ("homeassistant/home-assistant:2026.12", "home-assistant"),  # another publisher of it
        ("docker.io/jellyfin/jellyfin:10.11", "jellyfin"),
        ("lscr.io/linuxserver/jellyfin:latest", "jellyfin"),  # the publisher's name says nothing
        ("ghcr.io/paperless-ngx/paperless-ngx@sha256:" + "a" * 64, "paperless-ngx"),
        ("registry.example:5000/team/immich-server:v2", "immich"),  # "-server" comes off
        ("me/vaultwarden-custom:1", "vaultwarden"),
    ],
)
def test_an_app_on_its_own_is_found_by_its_image(image, want):
    assert app_logos.source(c("x1", image)) == icon(want)


def test_a_container_named_like_an_app_gets_its_icon():
    assert app_logos.source(c("jellyfin", "registry.example/me/media:1")) == icon("jellyfin")
    assert app_logos.source(c("my_nextcloud_1", "me/php-fpm:8")) == icon("nextcloud")


def test_the_label_an_install_wrote_wins_over_a_guess_and_odd_labels_are_left_out():
    assert app_logos.source(c("jellyfin", "me/x", label=LABEL)) == LABEL
    assert app_logos.source(c("mystery", "me/mystery", label="http://192.0.2.7/logo.png")) == ""
    # the install's fallback for an app without a logo points at nothing, but still names the app
    fallback = "https://raw.githubusercontent.com/o/r/main/static/img/icons/navidrome.png"
    assert app_logos.source(c("music", "me/music", label=fallback)) == icon("navidrome")


def test_a_standalone_database_is_not_given_a_stacks_icon_and_nothing_known_shows_the_letter():
    assert app_logos.source(c("postgres", "postgres:16")) == ""
    assert app_logos.source(c("mystery", "me/mystery:1")) == ""


def test_a_stack_with_no_main_icon_falls_back_to_its_name():
    rows = [c("app", "me/custom-php:8", "nextcloud", "app", 8080), c("db", "mariadb:11", "nextcloud", "db")]
    assert set(icons(rows).values()) == {icon("nextcloud")}
    alone = [c("one", "me/one", "ourstack"), c("two", "me/two", "ourstack")]
    assert set(icons(alone).values()) == {""}


def test_the_main_container_is_the_catalogs_then_the_one_with_a_page_then_the_one_named_like_the_stack():
    main = c("z-main", "ghcr.io/immich-app/immich-server:release", "s")
    page = c("a-page", "me/page", "s", port=8080)
    named = c("s-server", "me/named", "s")
    assert app_logos.primary([page, named, main], "s") is main
    assert app_logos.primary([named, page], "s") is page
    assert app_logos.primary([c("b", "me/b", "s"), named], "s") is named
    twin = c("s", "me/twin", "s", port=81)
    assert app_logos.primary([page, twin], "s") is twin  # two with a page: the one named like the stack
    assert app_logos.primary([c("b", "me/b", "s")], "s") is None


def test_the_apps_window_gets_kibotos_own_copy_and_the_list_given_is_left_as_it_was():
    rows = [c("immich_server", "ghcr.io/immich-app/immich-server", "immich", port=2283), c("mystery", "me/m")]
    out = app_logos.annotate(rows)
    assert out[0]["logo"] == "/api/docker/catalog/logo?url=" + urllib.parse.quote(icon("immich"), safe="")
    assert "logo" not in out[1] and out[1] is rows[1]
    assert "logo" not in rows[0]


def test_a_label_logo_is_served_only_for_the_exact_address_a_container_names(monkeypatch):
    rows = [c("homemade", "me/homemade", label=LABEL), c("odd", "me/odd", label="http://192.0.2.7/x.png")]
    assert app_logos.labelled(LABEL, rows) == LABEL
    assert app_logos.labelled(LABEL.replace("homemade", "other"), rows) is None
    assert app_logos.labelled("http://192.0.2.7/x.png", rows) is None
    monkeypatch.setattr("backend.services.app_access._containers", lambda: rows)
    assert app_logos.labelled(LABEL) == LABEL


def test_the_logo_route_serves_a_containers_label_logo_and_nothing_else(tmp_path, monkeypatch, client, auth_headers):
    fetched: list[str] = []
    monkeypatch.setattr(catalog_logos, "cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(catalog_logos, "fetch", lambda url: fetched.append(url) or (PNG, "image/png"))
    monkeypatch.setattr(catalog_logos, "_known", {"at": 0.0, "urls": frozenset()})
    monkeypatch.setattr("backend.services.app_access._containers", lambda: [c("homemade", "me/h", label=LABEL)])
    r = client.get("/api/docker/catalog/logo", params={"url": LABEL}, headers=auth_headers)
    assert r.status_code == 200 and r.content == PNG and fetched == [LABEL]
    stray = LABEL.replace("homemade", "elsewhere")
    assert client.get("/api/docker/catalog/logo", params={"url": stray}, headers=auth_headers).status_code == 404
    assert fetched == [LABEL]


def test_the_start_menu_gives_a_stacks_part_the_main_icon():
    rows = [
        c("immich_server", "ghcr.io/immich-app/immich-server", "immich", port=2283),
        c("immich_redis", "valkey/valkey:8", "immich"),
    ]
    assert app_logos.logo_url(rows[1], rows).startswith("/api/apps/immich_redis/logo?v=")
    assert app_logos.source(rows[1], rows) == icon("immich")
    assert app_logos.logo(c("mystery", "me/m")) is None


def test_the_list_and_the_stream_carry_the_icons(monkeypatch, client, auth_headers):
    rows = [
        c("immich_server", "ghcr.io/immich-app/immich-server", "immich", port=2283),
        c("immich_redis", "valkey/valkey", "immich"),
    ]
    monkeypatch.setattr("backend.api.system.read_docker_containers", lambda: rows)
    got = client.get("/api/docker/containers", headers=auth_headers).json()
    assert [bool(r.get("logo")) for r in got] == [True, True]
    from backend.services import stats_collector

    live = stats_collector._with_icons(rows)  # what the live view sends every tick
    assert all(r["logo"].startswith("/api/docker/catalog/logo?url=") for r in live)


def test_an_icon_that_cannot_be_worked_out_never_stops_the_live_view(monkeypatch):
    from backend.services import stats_collector

    def broken(rows):
        raise RuntimeError("catalog in a strange shape")

    monkeypatch.setattr(app_logos, "annotate", broken)
    rows = [c("jellyfin", "jellyfin/jellyfin")]
    assert stats_collector._with_icons(rows) is rows
