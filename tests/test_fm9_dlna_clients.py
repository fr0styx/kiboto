"""OS9-FILESMEDIA-20: the media server answers devices at home only: never this machine itself nor
an address on one of its container or VM bridges (an app there, or a tunnel app, would otherwise
read every picked folder without a sign-in)."""

from backend.services import console_shares, dlna, mdns_responder


def test_bridges_and_own_addresses_are_refused(monkeypatch):
    asked = []
    monkeypatch.setattr(dlna, "allowed", lambda a: a.startswith(("192.168.", "172.17.")))
    monkeypatch.setattr(mdns_responder, "lan_ips", lambda *a, **k: ["192.168.1.2"])
    monkeypatch.setattr(console_shares, "on_app_bridge", lambda a: asked.append(a) or a.startswith("172.17."))
    ok = dlna.client_check()
    assert ok("192.168.1.40")  # the TV
    assert not ok("172.17.0.5")  # an app container
    assert not ok("192.168.1.2")  # the machine itself
    assert not ok("10.9.9.9")  # not home at all: the bridges are not even read
    assert ok("192.168.1.40") and asked.count("192.168.1.40") == 1  # a TV asks often: decided once


def test_the_verdict_is_read_again_after_a_while(monkeypatch):
    monkeypatch.setattr(dlna, "allowed", lambda a: True)
    monkeypatch.setattr(mdns_responder, "lan_ips", lambda *a, **k: [])
    bridge = {"on": False}
    monkeypatch.setattr(console_shares, "on_app_bridge", lambda a: bridge["on"])
    ok = dlna.client_check(ttl=0.0)
    assert ok("192.168.1.50")
    bridge["on"] = True  # a new container network took that range
    assert not ok("192.168.1.50")


def test_the_server_uses_the_check(monkeypatch):
    monkeypatch.setattr(dlna, "allowed", lambda a: True)
    monkeypatch.setattr(mdns_responder, "lan_ips", lambda *a, **k: [])
    monkeypatch.setattr(console_shares, "on_app_bridge", lambda a: a.startswith("172.17."))
    app = dlna._app()
    assert app.allowed("192.168.1.40") and not app.allowed("172.17.0.9")
