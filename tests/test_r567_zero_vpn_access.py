"""Regression tests for Batch 4.2 (r567): zero-VPN family remote access plan (Tailscale Funnel & Cloudflare Tunnel)."""

from __future__ import annotations

from backend.services import zero_vpn_access


def test_build_zero_vpn_plan_recommends_funnel_when_tailscale_connected() -> None:
    plan = zero_vpn_access.build_zero_vpn_plan(
        ts_state={"installed": True, "connected": True, "dns_name": "nas.tail1234.ts.net."},
        cloudflared_active=False,
        apps=[{"id": "family_portal", "name": "Family Portal", "port": 8082, "always_available": True}],
        tailscale_bin="/usr/bin/tailscale",
        funnel={"ready": True},
    )
    assert plan["zero_cloud_relay"] is True
    assert plan["recommended"] == "tailscale_funnel"
    providers = {p["id"]: p for p in plan["providers"]}
    assert providers["tailscale_funnel"]["ready"] is True
    assert providers["tailscale_funnel"]["public_url"] == "https://nas.tail1234.ts.net:8443/portal"
    assert providers["tailscale_funnel"]["requires_client_vpn"] is False
    assert providers["cloudflare_tunnel"]["ready"] is False


def test_build_zero_vpn_plan_recommends_cloudflare_when_tailscale_off() -> None:
    plan = zero_vpn_access.build_zero_vpn_plan(
        ts_state={},
        cloudflared_active=True,
        apps=[],
        tailscale_bin=None,
        funnel={},
    )
    assert plan["recommended"] == "cloudflare_tunnel"
    providers = {p["id"]: p for p in plan["providers"]}
    assert providers["cloudflare_tunnel"]["ready"] is True
    assert providers["tailscale_funnel"]["ready"] is False


def test_get_zero_vpn_access_plan_endpoint(monkeypatch) -> None:
    from backend.api.network import get_zero_vpn_access_plan

    monkeypatch.setattr(zero_vpn_access, "_tailscale_state", lambda: {"connected": False})
    monkeypatch.setattr(zero_vpn_access, "_cloudflared_running", lambda: False)
    monkeypatch.setattr(zero_vpn_access, "_family_apps", lambda: [])
    monkeypatch.setattr(zero_vpn_access, "_funnel_readiness", lambda: {})
    res = get_zero_vpn_access_plan()
    assert res["status"] == "ok"
    assert res["zero_cloud_relay"] is True
    assert len(res["providers"]) == 2


def test_zero_vpn_access_helper_paths(monkeypatch) -> None:
    from backend.hardware import docker_stats
    from backend.hardware.net import tailscale
    from backend.services import remote_access

    monkeypatch.setattr(tailscale, "installed", lambda: True)
    monkeypatch.setattr(tailscale, "container_info", lambda: {"running": True})
    st = zero_vpn_access._tailscale_state()
    assert st["installed"] is True and st["running"] is True

    monkeypatch.setattr(tailscale, "container_info", lambda: (_ for _ in ()).throw(OSError("err")))
    assert zero_vpn_access._tailscale_state() == {}

    monkeypatch.setattr(
        docker_stats,
        "read_docker_containers",
        lambda: [{"name": "cloudflared", "image": "cloudflare/cloudflared", "state": "running"}],
    )
    assert zero_vpn_access._cloudflared_running() is True

    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda: [{"name": "other", "state": "running"}])
    assert zero_vpn_access._cloudflared_running() is False

    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda: (_ for _ in ()).throw(RuntimeError("err")))
    assert zero_vpn_access._cloudflared_running() is False

    monkeypatch.setattr(remote_access, "web_apps", lambda: [{"id": "immich", "name": "Immich", "port": 2283}])
    apps = zero_vpn_access._family_apps()
    assert any(a["id"] == "immich" and a["port"] == 2283 for a in apps)

    monkeypatch.setattr(remote_access, "web_apps", lambda: (_ for _ in ()).throw(ValueError("err")))
    assert len(zero_vpn_access._family_apps()) == 1
    assert zero_vpn_access._family_apps()[0]["port"] == 8443  # the portal's port, not Kiboto's page


def test_funnel_is_ready_only_when_tailscale_allows_it() -> None:
    ts = {"connected": True, "dns_name": "nas.tail1234.ts.net."}
    plan = zero_vpn_access.build_zero_vpn_plan(ts_state=ts, cloudflared_active=False, apps=[], funnel={"ready": False})
    assert {p["id"]: p for p in plan["providers"]}["tailscale_funnel"]["ready"] is False


def test_steps_arrive_as_keys_the_page_translates() -> None:
    plan = zero_vpn_access.build_zero_vpn_plan(ts_state={}, cloudflared_active=False, apps=[], funnel={})
    for p in plan["providers"]:
        assert [k["text"] for k in p["step_keys"]] == p["steps"]
        assert all(k["key"].startswith("zvpn.") for k in p["step_keys"])
    hostname = plan["providers"][1]["step_keys"][2]
    assert hostname["params"]["path"] == "^/(api/fs/shared|portal)(/|$)"


def test_readiness_failure_counts_as_not_ready(monkeypatch) -> None:
    from backend.services import public_links

    monkeypatch.setattr(public_links, "funnel_readiness", lambda: (_ for _ in ()).throw(OSError("no tailscale")))
    assert zero_vpn_access._funnel_readiness() == {}
