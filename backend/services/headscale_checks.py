"""The router step of setting up Kiboto's own Headscale server (its design, section 2.5): what this
NAS can check by itself, and the phone test's result.

The router has to send TCP 443 and UDP 3478 from the internet to this NAS. Kiboto checks what it can
from here, each check with a plain verdict (ok, warn, fail, or skip when it could not be asked):

- server: the server answers on this machine with a certificate every phone trusts (HTTPS on 443,
  with the Dynamic DNS name), and its relay's STUN answers on 3478;
- firewall: Kiboto's firewall lets the outside reach those two ports (or is off);
- ports: no other program holds 443 or 3478;
- address: the home's internet address (what Dynamic DNS published) is not a carrier's shared one
  (100.64.0.0/10) and is the router's own internet address, read from the router over UPnP (read
  only: Kiboto never adds a port mapping). A shared or private router address means CGNAT or a
  second router: forwarding can't work over IPv4, and the page offers IPv6 when this NAS has its own;
- netcheck: where Tailscale runs on this NAS, its own report says whether UDP gets out and whether
  the router is a "hard" NAT;
- loopback (hairpin): this NAS reaches its own internet address on 443 and 3478. When it can't, the
  router has no NAT loopback: phones at home then need a local DNS answer (not fatal).

The last word is the phone's: a page opened at home (/port-test/, signed in) that, with Wi-Fi off,
reaches https://<name>/health and asks the relay's STUN for the phone's address over mobile data.
No outside service is asked: nothing here sends this home's address to anyone.
"""

from __future__ import annotations

import ipaddress
import json
import os
import secrets
import socket
import ssl
import struct
import time
from collections.abc import Callable
from typing import Any

from backend.services import ddns, headscale_config, headscale_state

TIMEOUT = 3.0
CGNAT = ipaddress.ip_network("100.64.0.0/10")
# a router's internet side on one of these is behind another router or the provider's shared address
NOT_PUBLIC = (CGNAT, *(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
STUN_COOKIE = 0x2112A442
STUN_BINDING, STUN_OK = 0x0001, 0x0101
XOR_MAPPED, MAPPED = 0x0020, 0x0001
RESULT_FOR_S = 24 * 3600  # a phone test's result is shown for a day
MAX_PACKET = 1500

Connect = Callable[..., Any]


# --- probes -----------------------------------------------------------------------------------------
def tls_probe(
    host: str,
    name: str,
    port: int = headscale_config.PORT,
    connect: Connect = socket.create_connection,
    context: ssl.SSLContext | None = None,
    timeout: float = TIMEOUT,
) -> dict[str, Any]:
    """Opens https://<name>/health at `host`: {reached, trusted, status, why}. why: "" (answered 200),
    "no_answer" (nothing listens or nothing gets through), "untrusted" (a certificate phones would
    refuse: a test certificate or another program's), "status" (it answered, not as Headscale does)."""
    ctx = context
    if ctx is None:
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2  # never TLS 1.0 or 1.1, whatever the system's OpenSSL allows
    try:
        raw = connect((host, port), timeout=timeout)
    except OSError:
        return {"reached": False, "trusted": False, "status": 0, "why": "no_answer"}
    try:
        with ctx.wrap_socket(raw, server_hostname=name) as tls:
            tls.settimeout(timeout)
            tls.sendall(f"GET /health HTTP/1.1\r\nHost: {name}\r\nConnection: close\r\n\r\n".encode())
            head = tls.recv(4096).split(b"\r\n", 1)[0].decode("latin-1")
    except ssl.SSLCertVerificationError:
        return {"reached": True, "trusted": False, "status": 0, "why": "untrusted"}
    except (OSError, ValueError):
        return {"reached": False, "trusted": False, "status": 0, "why": "no_answer"}
    finally:
        raw.close()
    parts = head.split()
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    return {"reached": True, "trusted": True, "status": status, "why": "" if status == 200 else "status"}


def stun_request(txid: bytes) -> bytes:
    """A STUN Binding Request (RFC 5389) with no attributes."""
    return struct.pack("!HHI", STUN_BINDING, 0, STUN_COOKIE) + txid


def stun_mapped(data: bytes, txid: bytes) -> str:
    """The address a STUN Binding answer says the asker came from ("ip:port"), or "" for anything
    else. Every length is checked against what arrived."""
    if len(data) < 20 or len(data) > MAX_PACKET:
        return ""
    kind, length, cookie = struct.unpack("!HHI", data[:8])
    if kind != STUN_OK or cookie != STUN_COOKIE or data[8:20] != txid or 20 + length > len(data):
        return ""
    at, end = 20, 20 + length
    while at + 4 <= end:
        atype, alen = struct.unpack("!HH", data[at : at + 4])
        value = data[at + 4 : at + 4 + alen]
        if len(value) < alen:
            return ""
        if atype in (XOR_MAPPED, MAPPED) and alen >= 8 and value[1] == 0x01:  # IPv4
            port = struct.unpack("!H", value[2:4])[0]
            ip = value[4:8]
            if atype == XOR_MAPPED:
                port ^= STUN_COOKIE >> 16
                ip = bytes(a ^ b for a, b in zip(ip, struct.pack("!I", STUN_COOKIE), strict=True))
            return f"{socket.inet_ntoa(ip)}:{port}"
        at += 4 + alen + (-alen % 4)
    return ""


def stun_probe(
    host: str, port: int = headscale_config.STUN_PORT, sock: Any = None, timeout: float = TIMEOUT
) -> dict[str, Any]:
    """{answered, mapped} of a STUN Binding Request to host:port, one request and one wait."""
    txid = secrets.token_bytes(12)
    own = sock is None
    s = sock or socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.sendto(stun_request(txid), (host, port))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data, _src = s.recvfrom(MAX_PACKET)
            mapped = stun_mapped(data, txid)
            if mapped:
                return {"answered": True, "mapped": mapped}
    except OSError:  # no answer in time, or the port refused
        return {"answered": False, "mapped": ""}
    finally:
        if own:
            s.close()
    return {"answered": False, "mapped": ""}


# --- where things are -------------------------------------------------------------------------------
def gateway(route_file: str = "/proc/net/route") -> str:
    """The default route's gateway: from a container on Docker's own network, the host."""
    try:
        with open(route_file, encoding="utf-8") as f:
            for line in f.read().splitlines()[1:]:
                fields = line.split()
                if len(fields) > 2 and fields[1] == "00000000":
                    return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    except (OSError, ValueError, struct.error):
        return ""
    return ""


def on_box() -> str:
    """Where this NAS's own server is reached from Kiboto: its loopback where Kiboto shares the
    machine's network, else the host through Docker's network."""
    from backend.services import dlna

    return "127.0.0.1" if dlna.on_host_network() else gateway()


def lan_ips() -> list[str]:
    """This NAS's home-network IPv4 addresses (for "forward the ports to ..."); none from a container
    on Docker's own network, which can't see them."""
    from backend.services import cast_find, dlna, mdns_responder

    if not dlna.on_host_network():
        return []
    return [ip for ip in mdns_responder.lan_ips() if ":" not in ip and cast_find.home_address(ip)][:4]


def holders(rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """What listens on TCP 443 or UDP 3478 now (service or container name, as the Network page says)."""
    if rows is None:
        from backend.hardware.net.listening_ports import get_active_listening_ports

        rows = get_active_listening_ports()
    wanted = {(headscale_config.PORT, "tcp"), (headscale_config.STUN_PORT, "udp")}
    out = []
    for r in rows:
        key = (int(r.get("port") or 0), str(r.get("protocol") or ""))
        if key in wanted:
            item = {"port": key[0], "protocol": key[1], "name": str(r.get("container") or r.get("service") or "")[:60]}
            if item not in out:
                out.append(item)
    return out


def netcheck() -> dict[str, Any] | None:
    """Tailscale's own report on this NAS's network ({udp, hard_nat}), where Tailscale runs here;
    None where it doesn't or did not say."""
    from backend.hardware.net import tailscale

    if not tailscale.installed():
        return None
    code, out = tailscale.run_cli(["netcheck", "--format=json"], timeout=20.0)
    start = out.find("{") if code == 0 else -1
    if start < 0:
        return None
    try:
        doc = json.loads(out[start:])
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    return {"udp": bool(doc.get("UDP")), "hard_nat": doc.get("MappingVariesByDestIP") is True}


def router() -> dict[str, Any]:
    from backend.services import upnp_wan

    try:
        return upnp_wan.router_wan()
    except OSError:  # no multicast from here (a container on Docker's own network)
        return {"found": False, "address": "", "name": "", "wan_ip": ""}


# --- verdicts ---------------------------------------------------------------------------------------
def _row(check: str, verdict: str, why: str = "", **facts: Any) -> dict[str, Any]:
    return {"id": check, "verdict": verdict, "why": why, **facts}


def _private(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return addr.version == 4 and any(addr in net for net in NOT_PUBLIC)


def server_rows(
    running: bool, name: str, target: str, staging: bool = False, probe=None, stun=None
) -> list[dict[str, Any]]:
    """The server answers here with a trusted certificate; `staging`: it has Let's Encrypt's test one,
    which phones refuse (else an untrusted answer is likely another program on 443)."""
    probe, stun = probe or tls_probe, stun or stun_probe
    if not running:
        return [_row("server", "fail", "off"), _row("stun", "skip", "off")]
    tls = probe(target, name) if target else {"why": "no_answer"}
    if tls["why"] == "":
        first = _row("server", "ok")
    elif tls["why"] == "untrusted":
        first = _row("server", "warn", "staging" if staging else "untrusted")
    else:
        first = _row("server", "fail", tls["why"])
    answered = stun(target)["answered"] if target else False
    return [first, _row("stun", "ok" if answered else "fail", "" if answered else "no_answer")]


def firewall_row(fw: dict[str, Any], possible: bool) -> dict[str, Any]:
    if not possible:
        return _row("firewall", "skip", "not_managed")
    if not fw.get("enabled"):
        return _row("firewall", "ok", "off")
    if (fw.get("outside") or {}).get("headscale"):
        return _row("firewall", "ok")
    return _row("firewall", "fail", "not_allowed")


def ports_row(server_ok: bool, held: list[dict[str, Any]]) -> dict[str, Any]:
    """Another program on 443 or 3478 (told apart only while the server does not answer: once it
    does, it is the one listening there)."""
    if server_ok or not held:
        return _row("ports", "ok")
    return _row("ports", "fail", "held", held=held)


def address_row(public_v4: str, wan: dict[str, Any], ipv6: str) -> dict[str, Any]:
    facts = {"public_ip": public_v4, "wan_ip": wan.get("wan_ip", ""), "ipv6": ipv6, "router": wan.get("name", "")}
    if not public_v4:
        return _row("address", "skip", "unknown", **facts)
    if _private(public_v4):
        return _row("address", "fail", "cgnat", **facts)
    if not wan.get("found"):
        return _row("address", "warn", "no_upnp", **facts)
    if not facts["wan_ip"]:
        return _row("address", "warn", "no_wan", **facts)
    if _private(facts["wan_ip"]) or facts["wan_ip"] != public_v4:
        return _row("address", "fail", "double_nat", **facts)
    return _row("address", "ok", **facts)


def netcheck_row(report: dict[str, Any] | None) -> dict[str, Any]:
    if report is None:
        return _row("netcheck", "skip", "no_tailscale")
    if not report["udp"]:
        return _row("netcheck", "warn", "no_udp")
    if report["hard_nat"]:
        return _row("netcheck", "warn", "hard_nat")
    return _row("netcheck", "ok")


def hairpin_rows(public_v4: str, name: str, probe=None, stun=None) -> list[dict[str, Any]]:
    probe, stun = probe or tls_probe, stun or stun_probe
    if not public_v4 or _private(public_v4):
        return [_row("hairpin", "skip", "unknown"), _row("hairpin_stun", "skip", "unknown")]
    https_ok = probe(public_v4, name)["why"] == ""
    stun_ok = stun(public_v4)["answered"]
    return [
        _row("hairpin", "ok" if https_ok else "warn", "" if https_ok else "no_loopback"),
        _row("hairpin_stun", "ok" if stun_ok else "warn", "" if stun_ok else "no_loopback"),
    ]


def overall(rows: list[dict[str, Any]]) -> str:
    """ready (go on with the phone test), cgnat (forwarding can't work over IPv4) or fix."""
    by = {r["id"]: r for r in rows}
    if by.get("address", {}).get("why") in ("cgnat", "double_nat"):
        return "cgnat"
    if any(r["verdict"] == "fail" for r in rows):
        return "fix"
    return "ready"


def run(now: float | None = None) -> dict[str, Any]:
    """Every box-side check, in the order the page shows them. Takes a few seconds (each probe waits
    at most TIMEOUT; Tailscale's own report up to 20)."""
    from backend.services import firewall, headscale_server

    now = time.time() if now is None else now
    st = headscale_state.state()
    name = st["hostname"]
    running = st["enabled"] and headscale_server.container()["running"] and bool(name)
    target = on_box()
    rows = server_rows(running, name, target, bool(st["staging"]))
    possible = firewall.capability()[0]
    rows.append(firewall_row(firewall.state(), possible))
    rows.append(ports_row(rows[0]["verdict"] == "ok", holders()))
    public_v4 = str(ddns.public_state().get("last_ip") or "")
    rows.append(address_row(public_v4, router(), ddns.own_ipv6() if _native() else ""))
    rows.append(netcheck_row(netcheck()))
    rows += (
        hairpin_rows(public_v4, name)
        if running
        else [_row("hairpin", "skip", "off"), _row("hairpin_stun", "skip", "off")]
    )
    return {
        "hostname": name,
        "lan_ips": lan_ips(),
        "ports": {"tcp": headscale_config.PORT, "udp": headscale_config.STUN_PORT},
        "rows": rows,
        "verdict": overall(rows),
        "at": now,
    }


def _native() -> bool:
    from backend import runtime

    return runtime.native()  # a container's own addresses are not the home's


# --- the phone test ---------------------------------------------------------------------------------
def record_phone(https: bool, stun: bool, now: float | None = None) -> dict[str, Any]:
    """What the phone found over mobile data, kept with its time (shown for a day)."""
    now = time.time() if now is None else now
    result = {"https": bool(https), "stun": bool(stun), "at": float(now)}
    headscale_state.update(port_test=result)
    return result


def phone_result(now: float | None = None) -> dict[str, Any] | None:
    now = time.time() if now is None else now
    found = headscale_state.state().get("port_test")
    if not isinstance(found, dict) or now - float(found.get("at") or 0) > RESULT_FOR_S:
        return None
    return {"https": bool(found.get("https")), "stun": bool(found.get("stun")), "at": float(found.get("at") or 0)}


def page_policy(base: str, hostname: str) -> str:
    """The web UI's content policy with one more address the phone page may reach: https://<name>
    (only a name that passes the server's own check; otherwise none)."""
    try:
        name = headscale_config.checked(headscale_config.Params(hostname, "kiboto")).hostname
    except headscale_config.ConfigRefused:
        return base
    return base.replace("connect-src 'self'", f"connect-src 'self' https://{name}", 1)


def page_file(static_dir: str) -> str:
    return os.path.join(static_dir, "port-test", "index.html")
