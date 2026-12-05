"""The DLNA media server as a service of Kiboto: off by default, the administrator's switch and folder
picks (confirmed), home-network-only answers, the firewall keeping it at home, how it runs where
Kiboto shares the host's network (its own announcer and server per home address) and in a
Companion on Docker's own network (a helper on the host's network), and stopping with a goodbye.
No real socket, multicast, Docker or system command is reached: each is stubbed here."""

import os
import threading
import time

import pytest

from backend.services import dlna, dlna_server, dlna_ssdp, firewall


@pytest.fixture(autouse=True)
def _nothing_real(monkeypatch):
    """Fresh module state, and no socket, Docker call or address lookup of the machine."""
    monkeypatch.setattr(dlna, "_seen", {})
    monkeypatch.setattr(dlna, "_secret", {})
    monkeypatch.setattr(
        dlna, "_run", {"mode": "", "ips": [], "servers": [], "links": [], "threads": [], "stop": None, "error": ""}
    )
    monkeypatch.setattr(firewall, "recorded", lambda: ())
    monkeypatch.setattr(dlna_ssdp, "lan_ips", lambda: ["192.168.1.10", "100.64.5.6"])

    def no_docker(*a, **k):
        raise AssertionError("a test reached Docker")

    monkeypatch.setattr(dlna, "_docker", no_docker)

    def no_socket(*a, **k):
        raise AssertionError("a test opened a real socket")

    monkeypatch.setattr(dlna_ssdp, "Link", no_socket)
    monkeypatch.setattr(dlna_server, "Server", no_socket)
    yield
    dlna._stop_here()


class FakeLink:
    def __init__(self, ip):
        self.ip = ip
        self.sent = []
        self.closed = False
        self.wake = threading.Event()

    def sendto(self, data, addr):
        self.sent.append(data)
        return len(data)

    def recvfrom(self, size):
        self.wake.wait(0.05)
        raise TimeoutError

    def settimeout(self, value):
        pass

    def close(self):
        self.closed = True


class FakeServer:
    made = []

    def __init__(self, address, app, secret="", public_port=0):
        self.server_address = address
        self.app = app
        self.secret = secret
        self.closed = False
        FakeServer.made.append(self)

    def serve_forever(self, poll_interval=0.5):
        pass

    def shutdown(self):
        self.closed = True

    def server_close(self):
        pass


@pytest.fixture
def host_network(monkeypatch):
    links = []

    def link(ip):
        links.append(FakeLink(ip))
        return links[-1]

    FakeServer.made = []
    monkeypatch.setattr(dlna_ssdp, "Link", link)
    monkeypatch.setattr(dlna_server, "Server", FakeServer)
    monkeypatch.setattr(dlna, "on_host_network", lambda: True)
    return links


def _soon(check, within: float = 5.0) -> bool:
    """True as soon as check() is, False if it is not within `within` seconds."""
    end = time.monotonic() + within
    while not check():
        if time.monotonic() > end:
            return False
        threading.Event().wait(0.01)
    return True


@pytest.fixture
def storage(tmp_path, monkeypatch):
    from backend import config

    root = tmp_path / "storage"
    (root / "Films").mkdir(parents=True)
    (root / "Home videos").mkdir()
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    return os.path.realpath(root)


# ------------------------------------------------------------------------------- off by default
def test_it_is_off_and_shows_nothing_until_an_administrator_says_so(monkeypatch):
    assert dlna.settings() == {"enabled": False, "folders": [], "uuid": "", "update": 1}
    called = []
    monkeypatch.setattr(dlna, "apply", lambda *a: called.append(a))
    dlna.start_soon()
    for t in threading.enumerate():
        if t.name == "dlna":
            t.join(10)
    assert called == []
    st = dlna.status()
    assert st["enabled"] is False and st["running"] is False and st["folders"] == [] and st["port"] == 8202


def test_the_api_reads_off_by_default(client, auth_headers, monkeypatch):
    monkeypatch.setattr(dlna, "suggested", lambda: [{"path": "/mnt/user/Films", "name": "Films", "videos": 3}])
    r = client.get("/api/dlna", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False and body["folders"] == [] and body["running"] is False
    assert body["suggested"][0]["name"] == "Films"


@pytest.mark.real_confirmations
def test_turning_it_on_and_adding_a_folder_are_confirmed(client, auth_headers, storage, host_network):
    r = client.put("/api/dlna", json={"enabled": True}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "network.dlna"
    tok = client.post("/api/confirmations", json={"action": "network.dlna", "target": ""}, headers=auth_headers)
    ok = client.put(
        "/api/dlna", json={"enabled": True}, headers={**auth_headers, "X-Confirm-Token": tok.json()["token"]}
    )
    assert ok.status_code == 200 and ok.json()["enabled"] is True and ok.json()["running"] is True
    films = os.path.join(storage, "Films")
    r = client.put("/api/dlna", json={"folders": [films]}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "network.dlna_folders" and r.json()["target"] == films
    tok = client.post(
        "/api/confirmations", json={"action": "network.dlna_folders", "target": films}, headers=auth_headers
    )
    ok = client.put(
        "/api/dlna", json={"folders": [films]}, headers={**auth_headers, "X-Confirm-Token": tok.json()["token"]}
    )
    assert ok.status_code == 200 and ok.json()["folders"] == [{"path": films, "name": "Films"}]
    # taking a folder away, or keeping the same ones, asks nothing
    assert client.put("/api/dlna", json={"folders": [films]}, headers=auth_headers).status_code == 200
    assert client.put("/api/dlna", json={"folders": []}, headers=auth_headers).json()["folders"] == []
    off = client.put("/api/dlna", json={"enabled": False}, headers=auth_headers)
    assert off.json()["enabled"] is False and off.json()["running"] is False


def test_a_folder_outside_storage_or_an_app_folder_is_refused(client, auth_headers, storage, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for bad in (str(elsewhere), "relative/path", os.path.join(storage, "missing"), os.path.join(storage, "..")):
        r = client.put("/api/dlna", json={"folders": [bad]}, headers=auth_headers)
        assert r.status_code == 400 and r.json()["error"] == "dlna_folder", bad
    hidden = os.path.join(storage, ".secrets")
    os.mkdir(hidden)
    assert client.put("/api/dlna", json={"folders": [hidden]}, headers=auth_headers).status_code == 400
    from backend import fsutil

    monkeypatch.setattr(fsutil, "protected_dirs", lambda: [os.path.join(storage, "Films")])
    with pytest.raises(ValueError):
        dlna.checked_folders([os.path.join(storage, "Films")])
    many = []
    for n in range(dlna.MAX_FOLDERS + 1):
        many.append(os.path.join(storage, f"f{n}"))
        os.mkdir(many[-1])
    assert len(dlna.checked_folders(many[:-1] + many[:3])) == dlna.MAX_FOLDERS  # the same folder twice counts once
    with pytest.raises(ValueError, match="up to 32"):
        dlna.checked_folders(many)


def test_folders_are_kept_as_their_real_paths_and_bump_the_update_id(storage, host_network):
    films = os.path.join(storage, "Films")
    link = os.path.join(storage, "films-link")
    os.symlink(films, link)
    dlna.save(folders=[link, films])
    st = dlna.settings()
    assert st["folders"] == [films] and st["update"] == 2 and len(st["uuid"]) == 36
    dlna.save(folders=[films])
    assert dlna.settings()["update"] == 2  # unchanged folders: TVs keep their lists


# ------------------------------------------------------------------------------- home only
@pytest.mark.parametrize(
    ("address", "home"),
    [
        ("192.168.1.50", True),
        ("10.0.0.7", True),
        ("172.16.4.4", True),
        ("::ffff:192.168.1.50", True),
        ("8.8.8.8", False),
        ("203.0.113.9", False),
        ("127.0.0.1", False),
        ("100.101.102.103", False),  # a Tailscale address, whether or not it came through the mesh
        ("fd00::5", False),  # IPv6 is not served
        ("garbage", False),
    ],
)
def test_only_home_addresses_are_answered(monkeypatch, address, home):
    monkeypatch.setattr(firewall, "_via_mesh", lambda a, run=None: True)
    assert dlna.allowed(address) is home


def test_a_home_network_recorded_at_the_first_start_counts(monkeypatch):
    monkeypatch.setattr(firewall, "recorded", lambda: ("100.70.0.0/16",))
    assert dlna.allowed("100.70.3.4") and not dlna.allowed("100.71.3.4")
    assert "100.70.0.0/16" in dlna.home_networks()


def test_an_outside_device_gets_403_from_the_running_server(tmp_path):
    app = dlna_server.App(dlna.current, dlna.allowed)
    assert app.allowed("8.8.8.8") is False and app.allowed("100.100.1.1") is False and app.allowed("192.168.0.4")


def test_the_firewall_keeps_dlna_at_home():
    rules = firewall.ruleset({"enabled": True, "outside": dict.fromkeys(firewall.SERVICE_IDS, True)}, onlink=())
    assert 'iifname { "tailscale*", "wt*" } tcp dport 8202 drop  # DLNA: devices at home only, not mesh peers' in rules
    assert 'iifname { "tailscale*", "wt*" } udp dport 1900 drop  # DLNA: devices at home only, not mesh peers' in rules
    lines = rules.splitlines()
    drop = next(i for i, ln in enumerate(lines) if "tcp dport 8202 drop" in ln)
    mesh = next(i for i, ln in enumerate(lines) if "# mesh VPN peers" in ln)
    home = next(i for i, ln in enumerate(lines) if "# the home network" in ln)
    assert home < drop < mesh  # home reaches it, mesh peers are stopped before they are let in
    assert "dlna" not in firewall.SERVICE_IDS and "dlna" not in firewall.services()
    assert not [ln for ln in lines if "8202" in ln and "accept" in ln]
    assert not [ln for ln in lines if "1900" in ln and "accept" in ln]


# ------------------------------------------------------------------------------- the name on TVs
def test_tvs_list_it_with_the_machines_name(monkeypatch):
    from backend.services import nas_name

    monkeypatch.setattr(nas_name, "config", lambda: {"name": "ark"})
    assert dlna.friendly_name() == "Kiboto (ark)"
    monkeypatch.setattr(nas_name, "config", lambda: {"name": nas_name.DEFAULT_NAME})
    assert dlna.friendly_name() == "Kiboto"


def test_devices_that_asked_recently_are_counted_and_bounded(monkeypatch):
    for n in range(dlna.MAX_DEVICES + 10):
        dlna.saw(f"192.168.1.{n}")
    assert len(dlna._seen) == dlna.MAX_DEVICES
    assert dlna.recent_devices() == dlna.MAX_DEVICES
    assert dlna.recent_devices(now=10**12) == 0


# ------------------------------------------------------------------------------- on the host's network
def test_it_serves_and_announces_on_each_home_address_and_says_goodbye(storage, host_network):
    dlna.save(enabled=True)
    st = dlna.status()
    assert st["running"] and st["how"] == "self" and st["addresses"] == ["192.168.1.10"]  # never the mesh address
    assert [s.server_address for s in FakeServer.made] == [("192.168.1.10", 8202)]
    link = host_network[0]
    assert link.ip == "192.168.1.10"
    # the announcements go out from the SSDP thread: wait for them instead of looking at once
    assert _soon(lambda: any(b"NTS: ssdp:alive" in d for d in link.sent))
    dlna.save(enabled=False)
    assert _soon(lambda: any(b"NTS: ssdp:byebye" in d for d in link.sent) and link.closed)
    assert FakeServer.made[0].closed and dlna.status()["running"] is False


def test_a_taken_port_is_said(storage, host_network, monkeypatch):
    def taken(*a, **k):
        raise OSError("address in use")

    monkeypatch.setattr(dlna_server, "Server", taken)
    st = dlna.save(enabled=True)
    assert "8202" in st["error"] and st["addresses"] == []
    dlna.stop()

    monkeypatch.setattr(dlna_server, "Server", FakeServer)
    monkeypatch.setattr(dlna_ssdp, "Link", taken)
    st = dlna.apply(restart=True)
    assert "1900" in st["error"] and st["addresses"] == ["192.168.1.10"]


def test_no_home_address_is_said(storage, host_network, monkeypatch):
    monkeypatch.setattr(dlna_ssdp, "lan_ips", lambda: [])
    assert "No home network port" in dlna.save(enabled=True)["error"]


def test_new_addresses_start_it_again(monkeypatch):
    monkeypatch.setattr(dlna, "CHECK_PORTS_S", 0.0)
    restarted = threading.Event()
    monkeypatch.setattr(dlna, "apply", lambda restart=False: restarted.set() if restart else None)
    dlna._watch_ports(threading.Event(), ["192.168.1.99"])
    assert restarted.wait(10)


def test_stopping_kiboto_says_goodbye(storage, host_network):
    dlna.save(enabled=True)
    dlna.stop()
    assert any(b"NTS: ssdp:byebye" in d for d in host_network[0].sent)


# ------------------------------------------------------------------------------- Docker's own network
@pytest.fixture
def bridge(monkeypatch):
    calls = []

    def docker(method, path, body=None, headers=None):
        calls.append((method, path, body, headers))
        if path.endswith("/json"):
            return 200, {}
        if "/containers/create" in path:
            return 201, {"Id": "abc"}
        return 204, None

    me = {
        "Config": {"Image": "ghcr.io/fr0styx/kiboto:2.1.2"},
        "HostConfig": {"NetworkMode": "bridge"},
        "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "172.17.0.5"}}},
    }
    FakeServer.made = []
    monkeypatch.setattr(dlna, "_docker", docker)
    monkeypatch.setattr(dlna, "_self", lambda: me)
    monkeypatch.setattr(dlna_server, "Server", FakeServer)
    return calls


def test_on_dockers_own_network_a_helper_announces_and_relays(storage, bridge):
    st = dlna.save(enabled=True)
    assert st["how"] == "helper" and st["running"] and st["error"] == ""
    server = FakeServer.made[0]
    assert server.server_address == ("0.0.0.0", 8202) and len(server.secret) >= 24
    create = next(c for c in bridge if "/containers/create" in c[1])
    spec, headers = create[2], create[3]
    assert headers == {"X-Kiboto-Elevated": "1"}
    assert spec["HostConfig"]["NetworkMode"] == "host" and spec["HostConfig"]["CapDrop"] == ["ALL"]
    assert spec["User"] == "65534:65534" and spec["HostConfig"]["ReadonlyRootfs"] is True
    assert spec["Image"] == "ghcr.io/fr0styx/kiboto:2.1.2"
    assert spec["Env"] == [f"{dlna_ssdp.RELAY_ENV}={server.secret}"]
    cmd = spec["Cmd"]
    assert cmd[0] == dlna.HELPER_SCRIPT and cmd[cmd.index("--relay-to") + 1] == "172.17.0.5:8202"
    assert [cmd[i + 1] for i, c in enumerate(cmd) if c == "--home"] == list(firewall.LAN4)
    assert "Mounts" not in spec and "Binds" not in spec["HostConfig"]
    bridge.clear()
    dlna.save(enabled=False)
    assert ("POST", f"/containers/{dlna.HELPER}/stop?t=3", None, None) in bridge
    assert server.closed


def test_without_docker_it_says_so(storage, bridge, monkeypatch):
    monkeypatch.setattr(dlna, "_self", lambda: {})
    st = dlna.save(enabled=True)
    assert st["running"] is False and st["error"] == dlna.NO_DOCKER


def test_a_helper_that_wont_start_is_said(storage, bridge, monkeypatch):
    monkeypatch.setattr(dlna, "_docker", lambda method, path, body=None, headers=None: (500, {"message": "no"}))
    st = dlna.save(enabled=True)
    assert st["running"] is False and "helper" in st["error"]


def test_where_it_runs(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(dlna, "_self", lambda: {"HostConfig": {"NetworkMode": "host"}})
    assert dlna.on_host_network() is True
    monkeypatch.setattr(dlna, "_self", lambda: {"HostConfig": {"NetworkMode": "bridge"}})
    assert dlna.on_host_network() is False
    monkeypatch.setattr(runtime, "native", lambda: True)
    assert dlna.on_host_network() is True
    assert (
        dlna.own_address({"NetworkSettings": {"Networks": {"a": {"IPAddress": ""}, "b": {"IPAddress": "1.2.3.4"}}}})
        == "1.2.3.4"
    )


def test_the_picker_suggests_kibs_folders(monkeypatch):
    from backend.services import rag_engine

    class Engine:
        def get_config(self):
            return {"watched_paths": ["/mnt/user/Films/", "/mnt/user/.hidden"]}

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Engine())
    monkeypatch.setattr(dlna, "Library", lambda folders: type("L", (), {"suggested": lambda self, w: w})())
    assert dlna.suggested() == ["/mnt/user/Films"]
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)
    assert dlna.suggested() == []
