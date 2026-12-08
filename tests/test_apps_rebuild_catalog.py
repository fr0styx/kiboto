"""Apps rebuild: the catalog's trust labels and wires, the checks before an install, connecting two
apps, notes and each person's arrangement, and a pasted docker run turned into a Compose file."""

from types import SimpleNamespace

import pytest

from backend.services import app_notes, app_wiring, catalog_precheck, catalog_trust, docker_run_convert

# --- trust ------------------------------------------------------------------------------------


def test_the_powers_an_app_asks_for():
    app = {
        "volumes": {"sock": "/var/run/docker.sock", "config": "/config"},
        "cap_add": ["NET_ADMIN"],
        "devices": ["/dev/dri"],
        "host_network": True,
        "privileged": True,
    }
    assert [p["key"] for p in catalog_trust.privileges(app)] == [
        "docker_socket",
        "privileged",
        "host_network",
        "net_admin",
        "devices",
    ]
    assert catalog_trust.privileges({"volumes": {"/mnt/media": "/media"}})[0] == {
        "key": "host_paths",
        "text_key": "apc.trust.host_paths",
    }
    assert catalog_trust.privileges({"volumes": {"config": "/config"}}) == []
    # a companion's powers count too
    assert catalog_trust.privileges({"stack_services": {"vpn": {"cap_add": ["SYS_ADMIN"]}}})[0]["key"] == "privileged"


def test_trust_says_where_it_comes_from_and_which_versions():
    upstream = catalog_trust.upstream_versions(
        {
            "containers": {
                "a": {
                    "has_update": True,
                    "image": "ghcr.io/x/app:latest",
                    "update": {"to_digest": "sha256:" + "f" * 64},
                },
                "b": {"has_update": True, "image": "postgres:16", "update": {"to_version": "17"}},
                "c": {"has_update": False, "image": "ghcr.io/x/quiet:1"},
            }
        }
    )
    assert upstream == {"ghcr.io/x/app": "f" * 12, "postgres": "17"}
    community = catalog_trust.trust_of({"source_id": "src1", "image": "ghcr.io/x/app:latest"}, upstream)
    assert community == {
        "source": "community",
        "signed": None,
        "signature": None,
        "signature_digest": None,
        "signer": False,
        "catalog_version": "latest",
        "upstream_version": "f" * 12,
        "privileges": [],
    }
    curated = catalog_trust.trust_of({"source_id": "builtin", "image": "adminer:latest"})
    assert curated["source"] == "curated" and curated["catalog_version"].startswith("latest@")


def test_the_catalog_route_carries_trust_and_wires(client, auth_headers):
    data = client.get("/api/docker/catalog", headers=auth_headers).json()
    apps = {a["id"]: a for a in data}
    assert apps["jellyfin"]["trust"]["source"] == "curated"
    assert {"key": "devices", "text_key": "apc.trust.devices"} in apps["jellyfin"]["trust"]["privileges"]
    sonarr = {w["app"]: w for w in apps["sonarr"]["wires"]}
    assert sonarr["prowlarr"]["role"] == "works_with" and sonarr["qbittorrent"]["gives"] == ["address"]
    assert "readarr" not in sonarr  # not in this catalog
    docmost = {w["app"]: w for w in apps["docmost"]["wires"]}
    assert docmost["postgres"] == {"app": "postgres", "role": "needs", "fills": ["DATABASE_URL"], "bundled": True}
    assert docmost["redis"]["fills"] == ["REDIS_URL"]


# --- before an install --------------------------------------------------------------------------


@pytest.fixture
def machine(monkeypatch, tmp_path):
    from backend.services import app_catalog, container_mutator

    state = {
        "taken": {8096},
        "names": ["/jellyfin-old"],
        "platforms": [{"architecture": "amd64"}],
        "free": 10**12,
        "ram": 8000,
    }
    monkeypatch.setattr(
        container_mutator, "check_port_available_detailed", lambda p, proto="tcp": (p not in state["taken"], "plex")
    )

    def docker(method, path, **kw):
        if path.startswith("/distribution/"):
            return 200, {"Platforms": state["platforms"]}
        return 200, [{"Names": state["names"], "Labels": {}}]

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(catalog_precheck.shutil, "disk_usage", lambda p: SimpleNamespace(free=state["free"]))
    monkeypatch.setattr(catalog_precheck, "available_ram_mb", lambda: state["ram"])
    monkeypatch.setattr(catalog_precheck, "machine_arch", lambda: "amd64")
    monkeypatch.setattr(app_catalog, "default_storage_root", lambda: str(tmp_path))
    return state


def test_what_would_stop_an_install(machine):
    res = catalog_precheck.precheck("jellyfin", {})
    assert res["ok"] is False and [p["kind"] for p in res["problems"]] == ["port_in_use"]
    first = res["problems"][0]
    assert first["params"] == {"port": 8096, "proto": "tcp", "by": "plex"}
    assert first["text_key"] == f"apc.pre.{first['kind']}"
    assert catalog_precheck.precheck("jellyfin", {"host_port": 18096}) == {"ok": True, "problems": []}
    machine.update(names=["/jellyfin"], platforms=[{"architecture": "arm64"}], free=10**8, ram=100)
    kinds = [p["kind"] for p in catalog_precheck.precheck("jellyfin", {"host_port": 18096})["problems"]]
    assert kinds == ["name_taken", "arch", "disk", "memory"]
    # immich needs more memory than most
    machine.update(names=[], platforms=[], free=10**12, ram=2000)
    assert [p["kind"] for p in catalog_precheck.precheck("immich", {"host_port": 12283})["problems"]] == ["memory"]
    with pytest.raises(LookupError):
        catalog_precheck.precheck("no-such-app", {})


def test_the_precheck_route(client, auth_headers, machine):
    r = client.post("/api/docker/catalog/jellyfin/precheck", json={"host_port": 8096}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["problems"][0]["kind"] == "port_in_use"
    assert client.post("/api/docker/catalog/nope/precheck", json={}, headers=auth_headers).status_code == 404


def test_extra_ports_count_and_host_network_apps_use_their_own():
    app = {"default_port": 8085, "ports": ["8085:8085", "6881:6881", "6881:6881/udp"]}
    assert catalog_precheck.host_ports(app, {}) == [(8085, "tcp"), (6881, "tcp"), (6881, "udp")]
    assert catalog_precheck.host_ports({"default_port": 8200, "host_network": True}, {"host_port": 1}) == [
        (8200, "tcp")
    ]
    assert catalog_precheck.host_ports({"no_port": True}, {}) == []


# --- connecting two apps ------------------------------------------------------------------------


def test_api_keys_are_read_from_the_apps_own_files():
    assert (
        app_wiring.parse_api_key("xml", "<Config><ApiKey>0123456789abcdef0123</ApiKey></Config>")
        == "0123456789abcdef0123"
    )
    assert app_wiring.parse_api_key("ini", "[misc]\napi_key = abcdefabcdefabcdef12\n") == "abcdefabcdefabcdef12"
    assert (
        app_wiring.parse_api_key("bazarr", "auth:\n  apikey: 'aaaabbbbccccdddd1111'\n  type: null\n")
        == "aaaabbbbccccdddd1111"
    )
    assert app_wiring.parse_api_key("xml", "<Config></Config>") == ""


@pytest.fixture
def two_apps(monkeypatch, tmp_path):
    from backend.services import app_catalog, container_mutator

    cfg = tmp_path / "prowlarr"
    cfg.mkdir()
    (cfg / "config.xml").write_text("<Config><ApiKey>fedcba9876543210fedc</ApiKey></Config>")
    listed = [
        {
            "Id": "s1",
            "Names": ["/sonarr"],
            "Image": "lscr.io/linuxserver/sonarr:latest",
            "HostConfig": {"NetworkMode": "bridge"},
            "NetworkSettings": {"Networks": {"bridge": {}}},
        },
        {
            "Id": "p1",
            "Names": ["/prowlarr"],
            "Image": "lscr.io/linuxserver/prowlarr:latest@sha256:" + "a" * 64,
            "HostConfig": {"NetworkMode": "bridge"},
            "NetworkSettings": {"Networks": {"kiboto-link-prowlarr--sonarr": {}}},
            "Mounts": [{"Destination": "/config", "Source": str(cfg)}],
        },
        {
            "Id": "g1",
            "Names": ["/kiboto-guacd"],
            "Image": "guacamole/guacd:1.6.0",
            "Labels": {"managed-by": "kiboto"},
            "HostConfig": {"NetworkMode": "kiboto_default"},
        },
        {
            "Id": "o1",
            "Names": ["/kiboto-ollama"],
            "Image": "ollama/ollama:latest",
            "HostConfig": {"NetworkMode": "kiboto_default"},
        },
        {
            "Id": "r1",
            "Names": ["/radarr"],
            "Image": "lscr.io/linuxserver/radarr:latest",
            "HostConfig": {"NetworkMode": "bridge"},
            "NetworkSettings": {"Networks": {"bridge": {}}},
        },
        {
            "Id": "q1",
            "Names": ["/qbit"],
            "Image": "lscr.io/linuxserver/qbittorrent:latest",
            "HostConfig": {"NetworkMode": "host"},
        },
    ]
    calls = []

    def docker(method, path, body=None, **kw):
        calls.append((method, path, body))
        if path.startswith("/containers/json"):
            return 200, listed
        if path.startswith("/networks/kiboto-link") and method == "GET":
            return 404, {}
        return 200, {}

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(app_catalog, "get_all_catalog_apps", lambda: app_catalog.CURATED_APP_CATALOG)
    return calls


def test_two_apps_are_connected_as_far_as_kiboto_can(two_apps):
    res = app_wiring.wire("sonarr", "prowlarr")
    filled = {f["key"]: f["value"] for f in res["filled"]}
    # a network of these two only (the same whichever is wired to which)
    net = "kiboto-link-prowlarr--sonarr"
    assert filled == {"network": net, "address": "http://prowlarr:9696", "api_key": "fedc••••••••"}
    assert [n["key"] for n in res["needs_user"]] == ["paste"]
    made = [c[2] for c in two_apps if c[1] == "/networks/create"]
    assert made and made[0]["Name"] == net and made[0]["Labels"]  # marked as Kiboto's
    assert ("POST", f"/networks/{net}/connect", {"Container": "s1"}) in two_apps
    assert not any(c[2] == {"Container": "p1"} for c in two_apps)  # already on it
    assert {f["key"]: f["value"] for f in app_wiring.wire("sonarr", "prowlarr", show_key=True)["filled"]}[
        "api_key"
    ] == "fedcba9876543210fedc"
    # an app on the host's network: no shared network, the address and its password are the person's
    res = app_wiring.wire("sonarr", "qbit")
    assert res["linked"] is False and [n["key"] for n in res["needs_user"]] == ["address", "password", "paste"]
    with pytest.raises(ValueError):
        app_wiring.wire("sonarr", "sonarr")
    with pytest.raises(ValueError):
        app_wiring.wire("sonarr", "nothing")


def test_each_pair_gets_its_own_network_so_a_third_app_reaches_neither(two_apps):
    """Wiring sonarr to prowlarr and radarr to prowlarr must not let sonarr reach radarr: they
    used to share one kiboto-links network."""
    a = {f["key"]: f["value"] for f in app_wiring.wire("sonarr", "prowlarr")["filled"]}["network"]
    b = {f["key"]: f["value"] for f in app_wiring.wire("radarr", "prowlarr")["filled"]}["network"]
    assert a != b and a == app_wiring.pair_network("prowlarr", "sonarr") == app_wiring.pair_network(
        "sonarr", "prowlarr"
    )
    joined = {(c[1], c[2]["Container"]) for c in two_apps if c[1].endswith("/connect")}
    assert (f"/networks/{a}/connect", "r1") not in joined and (f"/networks/{b}/connect", "s1") not in joined
    long = app_wiring.pair_network("a" * 40, "b" * 40)
    assert long.startswith("kiboto-link-") and len(long) <= 63


@pytest.mark.parametrize("own", ["kiboto-guacd", "kiboto-ollama"])
def test_kibotos_own_containers_are_never_wired(two_apps, own):
    with pytest.raises(app_wiring.OwnPart):
        app_wiring.wire("sonarr", own)
    with pytest.raises(app_wiring.OwnPart):
        app_wiring.wire(own, "sonarr")
    assert not any(c[1].endswith("/connect") for c in two_apps)
    assert app_wiring.is_kiboto_own({"Names": ["/kiboto"]}) and not app_wiring.is_kiboto_own({"Names": ["/sonarr"]})


def test_the_wire_route(client, auth_headers, two_apps):
    r = client.post("/api/docker/apps/sonarr/wire", json={"to": "prowlarr"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["to_catalog_id"] == "prowlarr"
    assert client.post("/api/docker/apps/sonarr/wire", json={"to": "ghost"}, headers=auth_headers).status_code == 404
    r = client.post("/api/docker/apps/sonarr/wire", json={"to": "kiboto-guacd"}, headers=auth_headers)
    assert r.status_code == 403


# --- notes and the arrangement ------------------------------------------------------------------


@pytest.fixture
def notes(tmp_path, monkeypatch):
    monkeypatch.setattr(app_notes, "NOTES_FILE", str(tmp_path / "notes.json"))
    monkeypatch.setattr(app_notes, "LAYOUT_FILE", str(tmp_path / "layout.json"))


def test_notes_are_plain_text_up_to_4_kb(notes):
    assert app_notes.set_note("sonarr", "  API key is in Settings\x07 ", by="anna", now=5.0) == {
        "app": "sonarr",
        "text": "API key is in Settings",
        "updated_at": 5.0,
        "by": "anna",
    }
    with pytest.raises(ValueError):
        app_notes.set_note("sonarr", "ü" * 3000)  # 6000 bytes
    assert app_notes.get_note("sonarr")["text"] == "API key is in Settings"
    app_notes.set_note("sonarr", "")
    assert app_notes.get_note("sonarr")["text"] == "" and app_notes.all_notes() == {}


def test_each_person_arranges_the_page_their_way(notes):
    raw = {
        "folders": [
            {"name": " Media ", "apps": ["sonarr", "radarr", "sonarr", "bad name"]},
            {"name": "media"},
            {"name": ""},
            "x",
        ],
        "pinned": ["jellyfin"],
        "order": ["jellyfin", "sonarr"],
        "extra": 1,
    }
    assert app_notes.set_layout("anna", raw) == {
        "folders": [{"name": "Media", "apps": ["sonarr", "radarr"]}],
        "pinned": ["jellyfin"],
        "order": ["jellyfin", "sonarr"],
    }
    assert app_notes.get_layout("ben") == {"folders": [], "pinned": [], "order": []}
    assert app_notes.get_layout("anna")["pinned"] == ["jellyfin"]
    with pytest.raises(ValueError):
        app_notes.clean_layout([1])


def test_the_notes_and_layout_routes(client, auth_headers, notes):
    r = client.put("/api/docker/apps/sonarr/notes", json={"text": "hello"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["text"] == "hello" and r.json()["by"]
    assert client.get("/api/docker/apps/sonarr/notes", headers=auth_headers).json()["text"] == "hello"
    r = client.put("/api/docker/apps/sonarr/notes", json={"text": "x" * 5000}, headers=auth_headers)
    assert r.status_code == 413 and r.json()["error"] == "note_too_long"
    r = client.put(
        "/api/docker/apps/layout",
        json={"folders": [{"name": "Media", "apps": ["sonarr"]}], "pinned": ["sonarr"]},
        headers=auth_headers,
    )
    assert r.status_code == 200 and r.json()["folders"][0]["name"] == "Media"
    assert client.get("/api/docker/apps/layout", headers=auth_headers).json()["pinned"] == ["sonarr"]


# --- a pasted docker run ------------------------------------------------------------------------


def test_a_docker_run_command_becomes_a_compose_file():
    import yaml

    res = docker_run_convert.convert(
        "sudo docker run -d --name=sonarr -e PUID=1000 -e 'TZ=Europe/Berlin' -p 8989:8989 \\\n"
        " -v /srv/appdata/sonarr:/config --restart unless-stopped --pull always -it --rm "
        "--log-opt max-size=10m --health-cmd 'curl -f http://localhost' --gpus all --weird x "
        "lscr.io/linuxserver/sonarr:latest --debug"
    )
    svc = yaml.safe_load(res["compose"])["services"]["sonarr"]
    assert svc["image"] == "lscr.io/linuxserver/sonarr:latest" and svc["container_name"] == "sonarr"
    assert svc["environment"] == ["PUID=1000", "TZ=Europe/Berlin"] and svc["ports"] == ["8989:8989"]
    assert svc["restart"] == "unless-stopped" and svc["tty"] is True and svc["stdin_open"] is True
    assert svc["logging"] == {"options": {"max-size": "10m"}}
    assert svc["healthcheck"] == {"test": ["CMD-SHELL", "curl -f http://localhost"]}
    assert svc["deploy"]["resources"]["reservations"]["devices"][0]["capabilities"] == ["gpu"]
    assert svc["command"] == ["--debug"]
    keys = [w["key"] for w in res["warnings"]]
    assert keys == ["rm_ignored", "unknown_option"] and res["warnings"][1]["params"] == {"option": "--weird"}


def test_risky_options_are_named_and_a_network_must_exist():
    res = docker_run_convert.convert(
        "docker run --privileged -v /var/run/docker.sock:/var/run/docker.sock --network=proxy --cap-add NET_ADMIN "
        "--mount type=bind,source=/srv/a,target=/a,readonly portainer/portainer-ce"
    )
    keys = [w["key"] for w in res["warnings"]]
    assert keys == ["privileged", "docker_socket", "capabilities", "network_external"]
    import yaml

    doc = yaml.safe_load(res["compose"])
    assert (
        doc["networks"] == {"proxy": {"external": True}}
        and "/srv/a:/a:ro" in doc["services"]["portainer-ce"]["volumes"]
    )
    assert "host_network" in [w["key"] for w in docker_run_convert.convert("docker run --net host nginx")["warnings"]]


@pytest.mark.parametrize("bad", ["", "ls -la", "docker run", "docker run -p", "docker run 'unclosed", "x" * 20000])
def test_what_is_refused(bad):
    with pytest.raises(docker_run_convert.ConvertError):
        docker_run_convert.convert(bad)


def test_the_convert_route_never_runs_anything(client, auth_headers, monkeypatch):
    import subprocess

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("ran something"))
    r = client.post("/api/docker/convert/run", json={"command": "docker run -d nginx; rm -rf /"}, headers=auth_headers)
    assert r.status_code == 200 and "nginx;" in r.json()["compose"]  # one odd image name, no shell
    r = client.post("/api/docker/convert/run", json={"command": "ls"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "convert_refused"
