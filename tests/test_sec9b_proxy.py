"""OS9-SECURITY-5 and -7: the web server keeps the address that connected, so Kiboto's own proxy checks
judge the real peer; a container bridge's address is never blocked or locked out, and the catalog's
tunnel container alone may name its visitor."""

import ipaddress

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend import bridge_peers, config, ip_block
from backend.auth import client_ip, counter_ip, request_base_url
from backend.services import console_shares

TAILNET_PHONE = "100.101.102.103"
BRIDGE_NET = ipaddress.ip_network("172.30.0.0/16")
TUNNEL = "172.30.0.5"
OTHER_APP = "172.30.0.9"


def _served(app):
    """`app` wrapped the way the web server serves it (backend.main.server_config)."""
    from backend.main import server_config

    cfg = server_config(app, 0)
    cfg.load()
    return cfg.loaded_app


def _scope(peer: str, headers: dict[str, str]) -> dict:
    return {
        "type": "http",
        "method": "GET",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "scheme": "http",
        "server": ("nas.lan", 8082),
        "client": (peer, 40000),
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }


@pytest.fixture
def trusted_loopback(monkeypatch):
    monkeypatch.setattr(config, "TRUSTED_PROXIES", ["127.0.0.1", "::1"])


@pytest.fixture
def bridges(monkeypatch):
    monkeypatch.setattr(
        bridge_peers, "_cache", {"at": float("inf"), "nets": (BRIDGE_NET,), "tunnels": frozenset({TUNNEL})}
    )


# ---- SEC-5 ---------------------------------------------------------------------------------------


def test_the_server_does_not_rewrite_the_peer(trusted_loopback):
    seen = {}

    async def probe(scope, receive, send):
        seen["client"] = scope["client"]
        seen["home"] = console_shares.request_from_home(Request(scope))
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    res = TestClient(_served(probe), client=("127.0.0.1", 40000)).get("/", headers={"X-Forwarded-For": TAILNET_PHONE})
    assert res.status_code == 204
    assert seen["client"][0] == "127.0.0.1"  # Tailscale Serve on loopback, not the phone behind it
    assert seen["home"] is True  # a tailnet phone through Remote access counts as home


def test_an_untrusted_peers_forwarded_for_is_ignored(trusted_loopback):
    req = Request(_scope("198.51.100.7", {"X-Forwarded-For": "10.0.0.5", "X-Forwarded-Proto": "https"}))
    assert client_ip(req) == "198.51.100.7"
    assert counter_ip(req) == "198.51.100.7"
    assert console_shares.request_from_home(req) is False
    assert request_base_url(req) == "http://nas.lan:8082"


def test_a_trusted_proxy_names_the_visitor_and_https(trusted_loopback):
    req = Request(_scope("127.0.0.1", {"X-Forwarded-For": TAILNET_PHONE, "X-Forwarded-Proto": "https"}))
    assert client_ip(req) == TAILNET_PHONE
    assert request_base_url(req) == "https://nas.lan:8082"


def test_proxy_sign_in_from_a_trusted_proxy_with_forwarded_for(client, trusted_loopback, monkeypatch):
    import app as app_module

    monkeypatch.setattr(config, "ENABLE_PROXY_SSO", True)
    served = TestClient(_served(app_module.app), client=("127.0.0.1", 40000))
    headers = {"X-Forwarded-For": "192.0.2.10", "Remote-User": "proxy_cam", "Remote-Name": "Cam"}
    res = served.get("/api/auth/me", headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["username"] == "proxy_cam"
    # the same headers from a device at home that is not the proxy sign nobody in
    stranger = TestClient(_served(app_module.app), client=("192.0.2.10", 40000))
    assert stranger.get("/api/auth/me", headers=headers).status_code == 401


def test_sso_cookie_is_secure_behind_an_https_proxy(client, trusted_loopback, monkeypatch):
    import app as app_module
    from backend.services import oidc

    seen = {}

    def start(base):
        seen["base"] = base
        return "https://idp.example/auth?state=s1"

    monkeypatch.setattr(oidc, "start_login", start)
    served = TestClient(_served(app_module.app), client=("127.0.0.1", 40000))
    res = served.get("/api/auth/oidc/login", headers={"X-Forwarded-Proto": "https"}, follow_redirects=False)
    assert res.status_code == 303
    assert "secure" in res.headers["set-cookie"].lower()
    assert seen["base"].startswith("https://")


# ---- SEC-7 ---------------------------------------------------------------------------------------


def test_a_bridge_address_is_never_blocked(bridges):
    ip_block._reset_for_tests()
    for _ in range(ip_block.FAIL_LIMIT + 2):
        assert ip_block.record_auth_failure(OTHER_APP) is False
    assert ip_block.block(OTHER_APP, "test") is False
    assert not ip_block.is_blocked(OTHER_APP)


def test_a_bridge_address_never_keys_a_sign_in_lockout(client, bridges):
    from backend.api import auth as auth_api

    for _ in range(auth_api._FREE_ATTEMPTS_IP + 5):
        auth_api._register_failure(OTHER_APP, is_ip=True)
        auth_api._register_failure(f"user:admin@{OTHER_APP}")
    assert auth_api._lockout_remaining(OTHER_APP) == 0
    assert auth_api._lockout_remaining(f"user:admin@{OTHER_APP}") == 0
    # the account's own lockout still counts
    for _ in range(auth_api._FREE_ATTEMPTS_ACCOUNT + 1):
        auth_api._register_failure("account:admin")
    assert auth_api._lockout_remaining("account:admin") > 0


def test_the_tunnel_container_names_its_visitor(bridges):
    req = Request(_scope(TUNNEL, {"CF-Connecting-IP": "198.51.100.20"}))
    assert counter_ip(req) == "198.51.100.20"
    assert client_ip(req) == TUNNEL  # only the counters believe it


def test_the_visitor_header_from_anything_else_is_ignored(bridges):
    assert counter_ip(Request(_scope(OTHER_APP, {"CF-Connecting-IP": "198.51.100.20"}))) == OTHER_APP
    assert counter_ip(Request(_scope("198.51.100.30", {"CF-Connecting-IP": "198.51.100.20"}))) == "198.51.100.30"
    assert counter_ip(Request(_scope(TUNNEL, {"CF-Connecting-IP": "not an address"}))) == TUNNEL


def test_a_tunnel_visitor_is_blocked_on_its_own(client, bridges):
    ip_block._reset_for_tests()
    for _ in range(ip_block.FAIL_LIMIT):
        ip_block.record_auth_failure("198.51.100.20")
    assert ip_block.is_blocked("198.51.100.20")
    import app as app_module

    tunnel = TestClient(app_module.app, client=(TUNNEL, 40000))
    assert tunnel.get("/api/health", headers={"CF-Connecting-IP": "198.51.100.20"}).status_code == 403
    assert tunnel.get("/api/health", headers={"CF-Connecting-IP": "198.51.100.21"}).status_code != 403
    ip_block._reset_for_tests()


def test_tunnel_containers_are_found_by_image(monkeypatch):
    from backend import docker_client

    rows = [
        {"Image": "cloudflare/cloudflared:latest", "NetworkSettings": {"Networks": {"n": {"IPAddress": TUNNEL}}}},
        {"Image": "docker.io/cloudflare/cloudflared:2024.1@sha256:ab", "NetworkSettings": {"Networks": {}}},
        {"Image": "example/cloudflared-lookalike", "NetworkSettings": {"Networks": {"n": {"IPAddress": OTHER_APP}}}},
    ]
    monkeypatch.setattr(docker_client, "request", lambda method, path: (200, rows))
    monkeypatch.setattr(bridge_peers, "_networks", [lambda: [BRIDGE_NET]])
    bridge_peers._reset_for_tests()
    assert bridge_peers.on_bridge(OTHER_APP) and not bridge_peers.on_bridge("8.8.8.8")
    assert not bridge_peers.on_bridge("127.0.0.1") and not bridge_peers.on_bridge("nonsense")
    assert bridge_peers._state()["tunnels"] == frozenset({TUNNEL})
    assert bridge_peers._image_repo("docker.io/cloudflare/cloudflared:2024.1@sha256:ab") == "cloudflare/cloudflared"


def test_no_docker_means_no_tunnel(monkeypatch):
    from backend import docker_client

    def down(method, path):
        raise docker_client.DockerUnavailable(0, "no socket")

    monkeypatch.setattr(docker_client, "request", down)
    assert bridge_peers._tunnel_addresses() == frozenset()


def test_the_app_reads_the_bridges_from_the_address_guard(monkeypatch):
    import backend.main  # noqa: F401  (the wiring happens at import)
    from backend.services import ssrf_guard

    seen = object()
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: seen)
    assert bridge_peers._networks[0]() is seen  # read through the guard at each call, not a copy taken at import
