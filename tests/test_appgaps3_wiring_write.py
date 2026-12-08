"""P2-6: "Connect" writes the address and key into the other app where it has a documented API for
it (Prowlarr's applications, the *arr download clients for SABnzbd), only after the person saw
exactly what goes where; elsewhere the copy-these-details view stays. A failed write changes nothing
(the network joined for it is left again) and says why; keys are never logged or shown in full."""

import json
import logging

import httpx
import pytest

from backend.services import app_wiring
from backend.services import app_wiring_write as ww

SONARR_KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
PROWLARR_KEY = "fedcba9876543210fedcba9876543210"
SAB_KEY = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def apps(monkeypatch, tmp_path):
    from backend.services import app_catalog, container_mutator

    def folder(name, file, text):
        d = tmp_path / name
        d.mkdir()
        (d / file).write_text(text)
        return [{"Destination": "/config", "Source": str(d)}]

    def box(cid, name, image, mounts=(), ip="", mode="bridge"):
        nets = {"host": {}} if mode == "host" else {"bridge": {"IPAddress": ip, "Gateway": "172.17.0.1"}}
        return {
            "Id": cid,
            "Names": [f"/{name}"],
            "Image": image,
            "State": "running",
            "HostConfig": {"NetworkMode": mode},
            "NetworkSettings": {"Networks": nets},
            "Mounts": list(mounts),
            "Ports": [],
        }

    listed = [
        box(
            "s1",
            "sonarr",
            "lscr.io/linuxserver/sonarr:latest",
            folder("sonarr", "config.xml", f"<ApiKey>{SONARR_KEY}</ApiKey>"),
            "172.17.0.3",
        ),
        box(
            "p1",
            "prowlarr",
            "lscr.io/linuxserver/prowlarr:latest",
            folder("prowlarr", "config.xml", f"<ApiKey>{PROWLARR_KEY}</ApiKey>"),
            "172.17.0.4",
        ),
        box(
            "z1",
            "sabnzbd",
            "lscr.io/linuxserver/sabnzbd:latest",
            folder("sab", "sabnzbd.ini", f"[misc]\napi_key = {SAB_KEY}\n"),
            "172.17.0.5",
        ),
        box("r1", "radarr", "lscr.io/linuxserver/radarr:latest", (), "172.17.0.6"),  # no settings file yet
        box("j1", "jellyfin", "jellyfin/jellyfin:latest", (), "172.17.0.7"),
        box("h1", "lidarr", "lscr.io/linuxserver/lidarr:latest", (), mode="host"),
        box("g1", "kiboto-guacd", "guacamole/guacd:1.6.0"),
    ]
    calls: list = []

    def docker(method, path, body=None, **_kw):
        calls.append((method, path, body))
        if path.startswith("/containers/json"):
            return 200, listed
        if path.startswith("/networks/kiboto-link") and method == "GET":
            return 404, {}
        return 200, {}

    monkeypatch.setattr(container_mutator, "docker_request", docker)
    monkeypatch.setattr(app_catalog, "get_all_catalog_apps", lambda: app_catalog.CURATED_APP_CATALOG)
    monkeypatch.setattr(ww, "_me", lambda: None)  # Kiboto as a service of the machine: it reaches every bridge
    return calls


class Prowlarr:
    """Prowlarr's applications API, as far as a write needs it."""

    def __init__(self, listed=None, post_status=201, post_body=None):
        self.listed, self.post_status, self.post_body = listed or [], post_status, post_body
        self.posted: list = []
        self.keys: set = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.keys.add(request.headers.get("X-Api-Key"))
        assert str(request.url).startswith("http://172.17.0.4:9696/api/v1/applications")
        if request.method == "GET" and request.url.path.endswith("/schema"):
            fields = [{"name": n, "value": None} for n in ("prowlarrUrl", "baseUrl", "apiKey", "syncCategories")]
            fields[3]["value"] = [5000]
            return httpx.Response(
                200,
                json=[
                    {"implementation": "Radarr", "fields": []},
                    {
                        "implementation": "Sonarr",
                        "configContract": "SonarrSettings",
                        "syncLevel": "fullSync",
                        "id": 0,
                        "fields": fields,
                    },
                ],
            )
        if request.method == "GET":
            return httpx.Response(200, json=self.listed)
        self.posted.append(json.loads(request.content))
        return httpx.Response(self.post_status, json=self.post_body if self.post_body is not None else {"id": 7})


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_which_pairs_have_an_api_to_write_with():
    assert ww.rule_for("sonarr", "prowlarr")["target"] == "prowlarr"
    assert ww.rule_for("prowlarr", "lidarr")["implementation"] == "Lidarr"
    sab = ww.rule_for("sabnzbd", "radarr")
    assert (sab["target"], sab["path"], sab["implementation"]) == ("radarr", "/api/v3/downloadclient", "Sabnzbd")
    assert ww.rule_for("prowlarr", "sabnzbd")["path"] == "/api/v1/downloadclient"
    assert ww.rule_for("sonarr", "qbittorrent") is None  # a password Kiboto doesn't have
    assert ww.rule_for("sonarr", "jellyfin") is None and ww.rule_for("seerr", "radarr") is None


def test_the_plan_says_what_goes_where_and_never_the_key_in_full(apps):
    plan = ww.plan("sonarr", "prowlarr")
    assert plan["can_write"] is True and plan["kind"] == "application"
    assert (plan["target"], plan["source"]) == ("prowlarr", "sonarr")
    assert plan["target_address"] == "http://prowlarr:9696" and plan["via"] == "http://172.17.0.4:9696"
    assert plan["sends"] == [
        {"key": "address", "value": "http://sonarr:8989"},
        {"key": "api_key", "value": "a1b2••••••••", "masked": True},
    ]
    text = json.dumps(plan)
    assert SONARR_KEY not in text and PROWLARR_KEY not in text and not any(k.startswith("_") for k in plan)
    assert ww.plan("prowlarr", "sonarr")["plan_id"] == plan["plan_id"]  # the same whichever way round
    assert not [c for c in apps if c[0] != "GET"]  # a plan changes nothing


@pytest.mark.parametrize(
    ("app", "to", "reason"),
    [("sonarr", "jellyfin", "no_api"), ("radarr", "prowlarr", "no_key"), ("lidarr", "prowlarr", "host_network")],
)
def test_without_an_api_or_a_key_the_copy_view_stays(apps, app, to, reason):
    plan = ww.plan(app, to)
    assert plan["can_write"] is False and plan["reason"] == reason and "sends" not in plan


def test_kibotos_own_parts_and_oneself_are_refused(apps):
    with pytest.raises(app_wiring.OwnPart):
        ww.plan("sonarr", "kiboto-guacd")
    with pytest.raises(ValueError):
        ww.plan("sonarr", "sonarr")


def test_a_confirmed_plan_is_written_into_prowlarr(apps, caplog):
    caplog.set_level(logging.DEBUG)
    app = Prowlarr()
    plan = ww.plan("sonarr", "prowlarr")
    res = ww.write("sonarr", "prowlarr", plan["plan_id"], _client(app))
    assert res == {"target": "prowlarr", "source": "sonarr", "kind": "application", "written": True, "already": False}
    assert app.keys == {PROWLARR_KEY}  # Prowlarr's own key opens Prowlarr; Sonarr's is only sent to it
    body = app.posted[0]
    assert body["implementation"] == "Sonarr" and body["name"] == "sonarr" and "id" not in body
    fields = {f["name"]: f["value"] for f in body["fields"]}
    assert fields == {
        "prowlarrUrl": "http://prowlarr:9696",
        "baseUrl": "http://sonarr:8989",
        "apiKey": SONARR_KEY,
        "syncCategories": [5000],  # Prowlarr's own default stays
    }
    net = app_wiring.pair_network("prowlarr", "sonarr")
    assert ("POST", f"/networks/{net}/connect", {"Container": "s1"}) in apps
    assert SONARR_KEY not in caplog.text and PROWLARR_KEY not in caplog.text


def test_sabnzbd_goes_into_the_arrs_download_clients(apps):
    seen = {}

    def radarr_like(request: httpx.Request) -> httpx.Response:
        seen.setdefault("urls", []).append(str(request.url))
        if request.url.path.endswith("/schema"):
            fields = [{"name": n} for n in ("host", "port", "apiKey", "useSsl", "movieCategory")]
            return httpx.Response(200, json=[{"implementation": "Sabnzbd", "fields": fields, "enable": False}])
        if request.method == "GET":
            return httpx.Response(200, json=[])
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={})

    plan = ww.plan("sabnzbd", "sonarr")
    assert plan["target"] == "sonarr" and plan["kind"] == "download_client" and plan["via"] == "http://172.17.0.3:8989"
    assert ww.write("sabnzbd", "sonarr", plan["plan_id"], _client(radarr_like))["written"] is True
    assert seen["urls"][0] == "http://172.17.0.3:8989/api/v3/downloadclient"
    fields = {f["name"]: f.get("value") for f in seen["body"]["fields"]}
    assert fields == {"host": "sabnzbd", "port": 8080, "apiKey": SAB_KEY, "useSsl": False, "movieCategory": None}
    assert seen["body"]["enable"] is True


def test_an_entry_that_is_there_already_is_not_written_twice(apps):
    there = [{"implementation": "Sonarr", "fields": [{"name": "baseUrl", "value": "http://sonarr:8989/"}]}]
    app = Prowlarr(listed=there)
    plan = ww.plan("sonarr", "prowlarr")
    assert ww.write("sonarr", "prowlarr", plan["plan_id"], _client(app))["already"] is True
    assert app.posted == [] and not any(c[1].endswith("/connect") for c in apps)


def test_a_refused_write_changes_nothing_and_says_why_without_the_key(apps):
    app = Prowlarr(post_status=400, post_body=[{"errorMessage": f"Unable to connect to Sonarr with key {SONARR_KEY}"}])
    plan = ww.plan("sonarr", "prowlarr")
    with pytest.raises(ww.WriteError) as err:
        ww.write("sonarr", "prowlarr", plan["plan_id"], _client(app))
    assert "Unable to connect to Sonarr" in str(err.value) and SONARR_KEY not in str(err.value)
    net = app_wiring.pair_network("prowlarr", "sonarr")
    assert ("POST", f"/networks/{net}/disconnect", {"Container": "s1", "Force": True}) in apps
    assert ("DELETE", f"/networks/{net}", None) in apps  # made for this write, so taken away again


def test_an_app_that_cannot_be_reached_or_refuses_the_key_changes_nothing(apps):
    def down(_request):
        raise httpx.ConnectError("refused")

    plan = ww.plan("sonarr", "prowlarr")
    with pytest.raises(ww.WriteError, match="could not be reached at http://172.17.0.4:9696"):
        ww.write("sonarr", "prowlarr", plan["plan_id"], _client(down))
    with pytest.raises(ww.WriteError, match=r"refused Kiboto's request \(HTTP 401\)"):
        ww.write("sonarr", "prowlarr", plan["plan_id"], _client(lambda r: httpx.Response(401)))
    with pytest.raises(ww.WriteError, match="can't read"):
        ww.write("sonarr", "prowlarr", plan["plan_id"], _client(lambda r: httpx.Response(200, content=b"<html>")))
    assert not any(c[1].endswith("/connect") for c in apps)


def test_a_plan_that_changed_since_it_was_shown_is_refused(apps):
    with pytest.raises(ww.Stale):
        ww.write("sonarr", "prowlarr", "0" * 24, _client(Prowlarr()))
    with pytest.raises(ww.WriteError, match="copy the details"):
        ww.write("sonarr", "jellyfin", "0" * 24, _client(Prowlarr()))


def test_a_schema_without_the_entry_is_said(apps):
    def no_sonarr(request):
        if request.url.path.endswith("/schema"):
            return httpx.Response(200, json=[{"implementation": "Radarr"}])
        return httpx.Response(200, json=[])

    plan = ww.plan("sonarr", "prowlarr")
    with pytest.raises(ww.WriteError, match="does not offer Sonarr"):
        ww.write("sonarr", "prowlarr", plan["plan_id"], _client(no_sonarr))


def test_where_kiboto_reaches_the_apps_api():
    app = {
        "NetworkSettings": {
            "Networks": {"kiboto-app-x": {"IPAddress": "10.9.0.2"}, "bridge": {"IPAddress": "172.17.0.9"}}
        },
        "Ports": [{"PrivatePort": 9696, "PublicPort": 19696, "Type": "tcp"}],
    }
    shared = {"NetworkSettings": {"Networks": {"kiboto-app-x": {"Gateway": "10.9.0.1"}}}}
    other = {"NetworkSettings": {"Networks": {"kiboto_default": {"Gateway": "172.20.0.1"}}}, "HostConfig": {}}
    hostnet = {"NetworkSettings": {"Networks": {"host": {}}}, "HostConfig": {"NetworkMode": "host"}}
    assert ww.api_base(app, 9696, shared) == "http://10.9.0.2:9696"  # a network both are on
    assert ww.api_base(app, 9696, None) == "http://10.9.0.2:9696"  # Kiboto on the machine itself
    assert ww.api_base(app, 9696, hostnet) == "http://10.9.0.2:9696"
    assert ww.api_base(app, 9696, other) == "http://172.20.0.1:19696"  # through the port it publishes
    assert ww.api_base({**app, "Ports": []}, 9696, other) == ""
    assert ww.api_base({"NetworkSettings": {"Networks": {"host": {}}}}, 9696, None) == "http://127.0.0.1:9696"


def test_the_routes_plan_and_write(client, auth_headers, apps, monkeypatch):
    r = client.post("/api/docker/apps/sonarr/wire/plan", json={"to": "prowlarr"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["can_write"] is True and SONARR_KEY not in r.text
    assert (
        client.post("/api/docker/apps/sonarr/wire/plan", json={"to": "ghost"}, headers=auth_headers).status_code == 404
    )
    assert (
        client.post("/api/docker/apps/sonarr/wire/plan", json={"to": "kiboto-guacd"}, headers=auth_headers).status_code
        == 403
    )
    r = client.post(
        "/api/docker/apps/sonarr/wire/write", json={"to": "prowlarr", "plan_id": "0" * 24}, headers=auth_headers
    )
    assert r.status_code == 409 and r.json()["error"] == "wire_plan_changed"

    def refuse(*_a, **_kw):
        raise ww.WriteError("Prowlarr did not take it: no")

    monkeypatch.setattr(ww, "write", refuse)
    r = client.post(
        "/api/docker/apps/sonarr/wire/write", json={"to": "prowlarr", "plan_id": "0" * 24}, headers=auth_headers
    )
    assert r.status_code == 400 and r.json()["error"] == "wire_refused" and "did not take it" in r.json()["detail"]
    monkeypatch.setattr(ww, "write", lambda *_a, **_kw: {"written": True})
    r = client.post(
        "/api/docker/apps/sonarr/wire/write", json={"to": "prowlarr", "plan_id": "0" * 24}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json() == {"written": True}
