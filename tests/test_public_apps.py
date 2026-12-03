"""RES-6: chosen apps on the internet through Tailscale Funnel, never Kiboto's own page, and since
per-app access always behind Kiboto's sign-in: the card's publish sets the app's access to public
(the gate first, Funnel to the gate), and an app an older version published straight onto Funnel
is moved behind the gate once, or taken off the internet."""

import json

import pytest

from backend import legacy_names
from backend.services import app_access as aa
from backend.services import app_access_card as card
from backend.services import app_access_store as store
from backend.services import app_gate, public_links
from backend.services import public_apps as pa
from tests.app_access_fakes import funnel_targets, gated, row

DNS = "attic.example-tailnet.ts.net"
CONTAINERS = [
    {
        "Names": [f"/{legacy_names.OLD_APP_CONTAINER}"],
        "Image": f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:latest",
        "Ports": [{"Type": "tcp", "PublicPort": 8082, "IP": "0.0.0.0"}],
    },
    {"Names": ["/kiboto-sftp"], "Image": "atmoz/sftp", "Ports": [{"Type": "tcp", "PublicPort": 2222, "IP": "0.0.0.0"}]},
    {
        "Names": ["/immich_server"],
        "Image": "ghcr.io/immich-app/immich-server",
        "Ports": [{"Type": "tcp", "PublicPort": 2283, "IP": "0.0.0.0"}, {"Type": "tcp", "PrivatePort": 3001}],
    },
    {"Names": ["/dozzle"], "Image": "amir20/dozzle", "Ports": [{"Type": "tcp", "PublicPort": 9999, "IP": "::"}]},
    {"Names": ["/local-only"], "Image": "x/y", "Ports": [{"Type": "tcp", "PublicPort": 7000, "IP": "127.0.0.1"}]},
    {"Names": ["/same-port"], "Image": "x/z", "Ports": [{"Type": "tcp", "PublicPort": 8082, "IP": "0.0.0.0"}]},
    {"Names": ["/dns"], "Image": "pihole", "Ports": [{"Type": "udp", "PublicPort": 53, "IP": "0.0.0.0"}]},
]
ROWS = [row("immich_server", 2283, "ghcr.io/immich-app/immich-server"), row("dozzle", 9999, "amir20/dozzle")]
GATE = f"http://127.0.0.1:{app_gate.GATE_PORTS[10000]}"


@pytest.fixture
def ts(tmp_path, monkeypatch):
    """A fake Tailscale whose serve config remote access already uses on 443 and 8443."""
    calls = []
    web = {
        f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8082"}}},
        f"{DNS}:8443": {"Handlers": {"/": {}}},
    }
    allow = {}
    box = {"refuse": ""}

    def fake(args, timeout=8.0):
        calls.append(args)
        if args[:2] == ["status", "--json"]:
            return 0, json.dumps(
                {
                    "Self": {
                        "DNSName": DNS + ".",
                        "ID": "nTestNode1CNTRL",
                        "CapMap": {"funnel": None, "https://tailscale.com/cap/funnel-ports?ports=443,8443,10000": None},
                    },
                    "CertDomains": [DNS],
                }
            )
        if args[:3] == ["funnel", "status", "--json"]:
            return 0, json.dumps({"Web": web, "AllowFunnel": allow})
        if args[0] == "funnel" and args[-1].startswith("http://"):
            if box["refuse"]:
                return 1, box["refuse"]
            host = f"{DNS}:{args[3].split('=')[1]}"
            web[host] = {"Handlers": {"/": {"Proxy": args[-1]}}}
            allow[host] = True
            return 0, ""
        if args[0] == "funnel" and args[-1] == "off":
            host = f"{DNS}:{args[1].split('=')[1]}"
            web.pop(host, None)
            allow.pop(host, None)
            return 0, ""
        return 1, "unexpected"

    monkeypatch.setattr(public_links, "_ts", fake)
    monkeypatch.setattr(public_links, "tailscale", fake)
    monkeypatch.setattr(pa, "_docker", lambda path: CONTAINERS)
    monkeypatch.setattr(pa, "_own_port", lambda: 8082)
    monkeypatch.setattr(pa, "STATE_FILE", str(tmp_path / "public_apps.json"))
    monkeypatch.setattr(pa, "PENDING_FILE", str(tmp_path / "public_apps_pending.json"))
    monkeypatch.setattr(pa, "_audit", lambda *a: calls.append(["audit", *a]))
    gates = gated(monkeypatch, tmp_path, ROWS, calls)
    notices = []
    monkeypatch.setattr(
        "backend.services.notifications.send_notification", lambda *a, **k: notices.append((a, k)) or {}
    )
    return {"calls": calls, "web": web, "allow": allow, "box": box, "gates": gates, "notices": notices}


def _older(ts, name, host_port, funnel_port=10000):
    """An app published the way the card did before this version: Funnel straight to its port."""
    with open(pa.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({str(funnel_port): {"name": name, "host_port": host_port, "controls_server": False}}, f)
    host = f"{DNS}:{funnel_port}"
    ts["web"][host] = {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{host_port}"}}}
    ts["allow"][host] = True


def test_only_other_apps_with_a_public_tcp_port_are_offered(ts):
    names = {a["name"]: a for a in pa.apps()}
    assert set(names) == {"immich_server", "dozzle"}  # never Kiboto, its sidecars or Kiboto's port
    assert names["immich_server"]["ports"] == [2283]
    assert names["dozzle"]["controls_server"] and not names["immich_server"]["controls_server"]


def test_ports_remote_access_serves_are_not_offered(ts):
    st = card.status()
    assert st["tailscale"] and st["free_ports"] == [10000]  # 443 serves Kiboto on the tailnet
    with pytest.raises(aa.AccessError) as e:
        card.publish("immich_server", 2283, 443)
    assert e.value.code == "port_taken" and funnel_targets(ts["calls"]) == []


def test_the_card_publishes_behind_the_sign_in_and_takes_it_off_again(ts):
    st = card.publish("immich_server", 2283, 10000, actor="ann")
    assert funnel_targets(ts["calls"]) == [GATE]  # the gate, never http://127.0.0.1:2283
    order = [c[0] for c in ts["calls"] if isinstance(c, tuple) or c[:1] == ["funnel"] and c[-1].startswith("http")]
    assert order.index("gate") < order.index("funnel")
    [p] = st["published"]
    assert p["name"] == "immich_server" and p["url"] == f"https://{DNS}:10000" and p["live"] and p["sign_in"]
    assert st["free_ports"] == [] and store.record("immich_server")["port"] == 2283
    with pytest.raises(aa.AccessError) as e:
        card.publish("dozzle", 9999, 10000)
    assert e.value.code == "no_free_port"  # 10000 is immich's, 443 serves Kiboto in the tailnet
    st = card.unpublish(10000, actor="ann")
    assert ["funnel", "--https=10000", "off"] in ts["calls"] and ("gate_stop", 10000) in ts["calls"]
    assert st["published"] == [] and st["free_ports"] == [10000] and store.mode_of("immich_server") == "home"
    with pytest.raises(KeyError):
        card.unpublish(10000)


def test_taking_it_off_returns_an_app_to_the_private_network_it_was_in(ts):
    store.put("immich_server", "private")
    card.publish("immich_server", 2283, 10000)
    card.unpublish(10000)
    assert store.mode_of("immich_server") == "private"


@pytest.mark.parametrize(
    "name,port,funnel,code",
    [
        ("immich_server", 2283, 8443, "port_taken"),
        (legacy_names.OLD_APP_CONTAINER, 8082, 10000, "not_offered"),
        ("same-port", 8082, 10000, "not_offered"),
        ("local-only", 7000, 10000, "not_offered"),
        ("immich_server", 3001, 10000, "not_offered"),
        ("bad name!", 1, 10000, "not_offered"),
    ],
)
def test_what_is_refused(ts, name, port, funnel, code):
    with pytest.raises(aa.AccessError) as e:
        card.publish(name, port, funnel)
    assert e.value.code == code and funnel_targets(ts["calls"]) == []


def test_an_approval_link_is_kept_and_a_refusal_leaves_nothing_on_the_internet(ts):
    ts["box"]["refuse"] = "Funnel is not enabled on your tailnet. https://login.tailscale.com/f/funnel?node=abc"
    st = card.publish("immich_server", 2283, 10000)
    assert st["published"][0]["approval_url"].startswith("https://login.tailscale.com/f/funnel")
    card.unpublish(10000)
    ts["box"]["refuse"] = "boom"
    with pytest.raises(aa.AccessError, match="boom"):
        card.publish("immich_server", 2283, 10000)
    assert ts["gates"].on == {} and store.mode_of("immich_server") == "home"


def test_without_tailscale_nothing_is_offered(ts, monkeypatch):
    monkeypatch.setattr(public_links, "_ts", lambda args, timeout=8.0: (1, "Tailscale container is stopped"))
    monkeypatch.setattr(public_links, "tailscale", lambda args, timeout=8.0: (1, "Tailscale container is stopped"))
    ts["gates"].box["state"] = "Stopped"
    st = card.status()
    assert {k: st[k] for k in ("tailscale", "published", "free_ports", "apps", "pending")} == {
        "tailscale": False,
        "published": [],
        "free_ports": [10000, 443],
        "apps": [],
        "pending": None,
    }
    assert st["funnel"]["ready"] is False
    with pytest.raises(aa.AccessError) as e:
        card.publish("immich_server", 2283, 10000)
    assert e.value.code == "no_tailscale"


def test_an_app_published_the_older_way_goes_behind_the_sign_in_once(ts):
    _older(ts, "immich_server", 2283)
    assert card.status()["published"][0]["sign_in"] is False
    assert card.move_older_once() == ["immich_server"]
    assert ts["web"][f"{DNS}:10000"]["Handlers"]["/"]["Proxy"] == GATE  # same address, now the gate
    assert pa.records() == {} and store.mode_of("immich_server") == "public"
    assert store.record("immich_server")["who"]["mode"] == "admins"
    (args, kwargs) = ts["notices"][0]
    assert (
        kwargs["text"]["title_key"] == "ev.app_behind_signin.title"
        and kwargs["text"]["params"]["name"] == "immich_server"
    )
    assert card.move_older_once() == []  # once
    assert len(ts["notices"]) == 1


def test_an_older_app_that_cant_go_behind_the_sign_in_leaves_the_internet(ts, monkeypatch):
    monkeypatch.setattr(aa, "probe", lambda port: None)  # does not speak HTTP
    _older(ts, "immich_server", 2283)
    assert card.move_older_once() == ["immich_server"]
    assert f"{DNS}:10000" not in ts["allow"] and pa.records() == {} and ts["gates"].on == {}
    assert store.mode_of("immich_server") == "home"
    assert ts["notices"][0][1]["text"]["title_key"] == "ev.app_off_internet.title"


def test_while_tailscale_does_not_answer_the_older_app_waits(ts):
    _older(ts, "immich_server", 2283)
    ts["gates"].box["state"] = "Stopped"
    assert card.move_older_once() == [] and not store.flag(card.MOVED_FLAG)
    ts["gates"].box["state"] = "Running"
    assert card.move_older_once() == ["immich_server"]


def test_a_request_made_before_funnel_was_allowed_waits_and_goes_behind_the_sign_in(ts, monkeypatch):
    ready = {"ready": False, "connected": True, "https": False, "funnel": False, "ports": [], "headscale": False}
    monkeypatch.setattr(public_links, "funnel_readiness", lambda doc=None: dict(ready))
    st = card.publish("immich_server", 2283, 10000, "ann")
    assert st["pending"] == {"name": "immich_server", "funnel_port": 10000} and funnel_targets(ts["calls"]) == []
    ready["ready"] = True
    assert card.status()["published"] == []  # a reader does not finish it (SET-02)
    st = card.status(finish_pending=True)
    assert [p["name"] for p in st["published"]] == ["immich_server"] and funnel_targets(ts["calls"]) == [GATE]
    assert st["pending"] is None


def test_a_waiting_request_can_be_withdrawn_and_expires(ts, monkeypatch):
    monkeypatch.setattr(public_links, "funnel_readiness", lambda doc=None: {"ready": False, "ports": []})
    card.publish("immich_server", 2283, 10000)
    assert card.unpublish(10000)["pending"] is None
    card.publish("immich_server", 2283, 10000)
    monkeypatch.setattr(public_links, "PENDING_SECONDS", -1)
    assert card.status()["pending"] is None


@pytest.mark.real_confirmations
def test_the_routes_confirm_first(client, auth_headers, ts):
    res = client.post(
        "/api/network/public-apps",
        json={"name": "immich_server", "host_port": 2283, "funnel_port": 10000},
        headers=auth_headers,
    )
    assert res.status_code == 428 and funnel_targets(ts["calls"]) == []
    assert client.get("/api/network/public-apps", headers=auth_headers).json()["free_ports"] == [10000]
    assert client.delete("/api/network/public-apps/10000", headers=auth_headers).status_code == 404


def test_the_route_publishes_behind_the_sign_in(client, auth_headers, ts):
    res = client.post(
        "/api/network/public-apps",
        json={"name": "immich_server", "host_port": 2283, "funnel_port": 10000},
        headers=auth_headers,
    )
    assert res.status_code == 200 and res.json()["published"][0]["sign_in"] is True
    assert funnel_targets(ts["calls"]) == [GATE]
    bad = client.post(
        "/api/network/public-apps", json={"name": "dns", "host_port": 53, "funnel_port": 443}, headers=auth_headers
    )
    assert bad.status_code == 400 and bad.json()["error"] == "app_access_not_offered"


def test_while_docker_does_not_answer_the_older_app_waits(ts, monkeypatch):
    _older(ts, "immich_server", 2283)
    monkeypatch.setattr(aa, "_containers", lambda: [])
    assert card.move_older_once() == [] and pa.records() and f"{DNS}:10000" in ts["allow"]
