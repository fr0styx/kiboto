"""One Kiboto box for tests/test_multi7_two_boxes.py (ADR 0030 M7): the real app on a real port.

tests/test_multi7_two_boxes.py starts this file twice, each time as a pytest run of its own, so each box
has its own process, its own data folder (tests/conftest.py's sandbox) and every guard conftest puts
around a test: no door, no Docker, no outside name lookups, nothing that powers the machine off. The
pytest run's one "test" serves the app until its standard input closes. Not a test of its own: its name
does not start with test_, so the suite never collects it.

Both boxes run on this one machine, so the only thing set here is the network they share: 127.0.0.1
stands for the home network (Kiboto pairs a household box at a home network address, never a loopback
one) and for the tailnet a friend's box is reached on (port 8095 is the friend listener on every box;
here each listens on a port of its own, and a box's own friend port in another box's address means that
box's). The sealed link, the pairing ceremony, the rights and both records are Kiboto's own code."""

import ipaddress
import json
import os
import socket
import threading

import pytest

from backend.services import peer_listener

REAL_START = peer_listener.start  # tests/conftest.py stubs it in every test; the box's friend listener is real
ENV = "KIBOTO_TWO_BOXES_SERVE"  # {"name": the box's name, "friend": its friend port, "peer_friend": the other's}


def _loopback(ip) -> bool:
    try:
        addr = ipaddress.ip_address(str(ip).split("%")[0].strip("[]"))
    except ValueError:
        return False
    return (getattr(addr, "ipv4_mapped", None) or addr).is_loopback


def _the_test_network(monkeypatch, friend: int, peer_friend: int) -> None:
    from backend.services import boxes_pair, fed_pairing, peer_link

    # the home network: a household box is paired at a home network address
    home = fed_pairing.household_address
    monkeypatch.setattr(fed_pairing, "household_address", lambda ip: _loopback(ip) or home(ip))
    monkeypatch.setattr(boxes_pair, "household_address", fed_pairing.household_address)
    # the tailnet a friend's box is reached on, and its listener (8095 on every box)
    monkeypatch.setattr(fed_pairing, "my_address", lambda: "127.0.0.1")
    tailnet = fed_pairing.TRANSPORTS[fed_pairing.TAILNET]
    monkeypatch.setitem(
        fed_pairing.TRANSPORTS,
        fed_pairing.TAILNET,
        lambda inv: fed_pairing._url(inv["ip"], inv["port"]) if _loopback(inv["ip"]) else tailnet(inv),
    )
    from_tailnet = peer_listener.from_tailnet
    monkeypatch.setattr(peer_listener, "from_tailnet", lambda host: _loopback(host) or from_tailnet(host))
    monkeypatch.setattr(peer_link, "PORT", friend)
    url = fed_pairing._url
    monkeypatch.setattr(
        fed_pairing, "_url", lambda ip, port: url(ip, peer_friend if _loopback(ip) and port == friend else port)
    )

    def listen(port: int) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(64)
        return sock

    monkeypatch.setattr(peer_listener, "_socket", listen)
    monkeypatch.setattr(peer_listener, "start", lambda port=friend: REAL_START(friend))


@pytest.mark.real_confirmations
@pytest.mark.real_page_key
def test_serve_one_box(monkeypatch):
    said = os.environ.get(ENV)
    if not said:
        pytest.skip("started by tests/test_multi7_two_boxes.py only")
    box = json.loads(said)
    import uvicorn

    import app as app_module
    from backend import config
    from backend.services import nas_name
    from tests.conftest import _reset_admin_password, get_cached_admin_hash

    monkeypatch.setattr(config, "STORED_PASSWORD_HASH", get_cached_admin_hash())
    _reset_admin_password()
    with open(nas_name.STATE_FILE, "w") as f:
        json.dump({"name": box["name"]}, f)
    _the_test_network(monkeypatch, int(box["friend"]), int(box["peer_friend"]))
    from backend.hardware.net import tailscale

    # neither box is on a tailnet: the machine's own Tailscale (a developer's computer may have one) is never asked
    monkeypatch.setattr(tailscale, "_run_tailscale_cmd", lambda args, timeout=10.0: (127, "tailscale not found"))

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    server = uvicorn.Server(
        uvicorn.Config(app_module.app, lifespan="off", log_level="warning", access_log=False, timeout_keep_alive=5)
    )

    def until_told() -> None:
        while os.read(0, 4096):  # the starting test closes it at the end (or is gone)
            pass
        server.should_exit = True

    threading.Thread(target=until_told, daemon=True).start()
    print(f"KB-BOX-PORT {sock.getsockname()[1]}", flush=True)
    try:
        server.run(sockets=[sock])
    finally:
        peer_listener.stop()
        sock.close()
