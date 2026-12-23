"""
Kiboto - Outbound Server-Side Request Forgery (SSRF) Guard
Provides context-aware validation for outbound HTTP/HTTPS and webhook calls.
Adheres strictly to AGENTS.md §1.4 Cryptographic Security and Homelab Architecture Invariants.
"""

import contextlib
import ipaddress
import re
import socket
from typing import Any, Union
from urllib.parse import urlparse

# Cloud metadata addresses to strictly reject across all contexts
CLOUD_METADATA_IPS = {
    "169.254.169.254",  # AWS / GCP / Azure IMDS
    "100.100.100.200",  # Alibaba Cloud IMDS
    "169.254.170.2",  # AWS ECS task metadata
}


def _resolve_host_ips(hostname: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Resolves a hostname to a list of IP address objects."""
    ips = []
    with contextlib.suppress(socket.gaierror, socket.herror, OSError):
        addrinfo = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
        for _family, _, _, _, sockaddr in addrinfo:
            ip_str = sockaddr[0]
            with contextlib.suppress(ValueError):
                ips.append(ipaddress.ip_address(ip_str))
    return ips


def is_loopback_or_metadata(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Checks if an IP is loopback, unspecified, or cloud metadata."""
    if str(ip) in CLOUD_METADATA_IPS:
        return True
    if ip.is_loopback or ip.is_unspecified:
        return True
    return bool(ip.is_link_local)


def validate_public_url(url: str) -> tuple[bool, str]:
    """
    Validates outbound URLs for untrusted/public callers (e.g. AI Chat web browsing).
    Strictly blocks loopback, cloud metadata, link-local, and RFC-1918 private IPs.
    """
    if not url or not isinstance(url, str):
        return False, "URL is empty or invalid"

    try:
        parsed = urlparse(url.strip())
    except Exception as e:
        return False, f"Malformed URL: {e}"

    if parsed.scheme.lower() not in ("http", "https"):
        return False, f"Unsupported scheme: {parsed.scheme}"

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False, "URL missing hostname"

    if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return False, "Loopback destination prohibited"

    # Resolve IP addresses
    resolved_ips = _resolve_host_ips(hostname)
    if not resolved_ips:
        try:
            resolved_ips = [ipaddress.ip_address(hostname)]
        except ValueError:
            return False, f"Could not resolve host: {hostname}"

    for ip in resolved_ips:
        if is_loopback_or_metadata(ip):
            return False, f"Prohibited address (loopback/metadata): {ip}"
        if ip.is_private:
            return False, f"Private network address prohibited in public context: {ip}"

    return True, ""


def validate_notification_url(url: str) -> tuple[bool, str]:
    """
    Validates outbound URLs for Admin notifications (Apprise, webhooks, ntfy).
    Allows RFC-1918 private subnets for local homelab notifications (e.g. 192.168.x.x, Home Assistant).
    Strictly blocks loopback (127.0.0.1, ::1) and cloud metadata (169.254.169.254).
    """
    if not url or not isinstance(url, str):
        return False, "URL is empty or invalid"

    try:
        parsed = urlparse(url.strip())
    except Exception as e:
        return False, f"Malformed URL: {e}"

    # If scheme is a known apprise non-http scheme (mailto, slack, telegram, etc.), allow
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return True, ""

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False, "URL missing hostname"

    if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return False, "Loopback destination prohibited in notification targets"

    resolved_ips = _resolve_host_ips(hostname)
    if not resolved_ips:
        try:
            resolved_ips = [ipaddress.ip_address(hostname)]
        except ValueError:
            # If DNS cannot resolve immediately at save time, allow save
            return True, ""

    for ip in resolved_ips:
        if is_loopback_or_metadata(ip):
            return False, f"Prohibited notification destination (loopback/metadata): {ip}"

    return True, ""


# Apprise schemes whose address names a server the alert is sent to (self-hosted services, plain
# JSON/form/XML posts, mail): that server must not be this machine or a cloud's metadata service.
# Other schemes (tgram://, discord://, slack://...) carry tokens where a host would be, and Apprise
# sends them to the service's own address.
_APPRISE_HOST_NAMES = (
    "json form xml ntfy gotify apprise mmost rocket matrix hassio nctalk ncloud kodi xbmc emby enigma2 "
    "synology mqtt signal mailto growl rsyslog pjet parsep bark misskey mastodon toot lametric pushdeer"
)
APPRISE_HOST_SCHEMES = frozenset(n + tls for n in _APPRISE_HOST_NAMES.split() for tls in ("", "s"))


def _host_refusal(host: str) -> str:
    """Why a server a notification goes to may not be used ('' when it may): loopback, unspecified,
    link-local or a cloud metadata address, by name or once resolved. A name that can't be found
    now is let through, as validate_notification_url does at save time."""
    name = str(host or "").strip().strip("[]").lower().rstrip(".")
    if not name:
        return ""
    if name == "localhost" or name.endswith(".localhost"):
        return "Loopback destination prohibited in notification targets"
    try:
        ips = [ipaddress.ip_address(name.split("%")[0])]
    except ValueError:
        ips = _resolve_host_ips(name)
    for ip in ips:
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if is_loopback_or_metadata(ip):
            return f"Prohibited notification destination (loopback/metadata): {ip}"
    return ""


def validate_mail_host(host: str) -> tuple[bool, str]:
    """The mail server alerts are sent through (smtp_host, a name or an address, maybe with a
    port): the same loopback and metadata check as notification addresses."""
    name = str(host or "").strip()
    if name.count(":") == 1:  # host:port; an IPv6 address has more colons
        name = name.split(":", 1)[0]
    why = _host_refusal(name)
    return (not why), why


def validate_apprise_url(url: str) -> tuple[bool, str]:
    """validate_notification_url, and for Apprise's own schemes that name a server (json://,
    form://, xml://, mailto://, ntfy://...) the same loopback and metadata check on that server,
    and on a mailto URL's smtp= server."""
    ok, why = validate_notification_url(url)
    if not ok:
        return ok, why
    try:
        parsed = urlparse(str(url).strip())
        host = parsed.hostname or ""
    except ValueError as e:
        return False, f"Malformed URL: {e}"
    scheme = parsed.scheme.lower()
    if scheme in ("http", "https"):
        return True, ""
    hosts = [host] if scheme in APPRISE_HOST_SCHEMES else []
    if scheme.startswith("mailto"):
        from urllib.parse import parse_qs

        hosts += parse_qs(parsed.query).get("smtp", [])
    for h in hosts:
        why = _host_refusal(h)
        if why:
            return False, why
    return True, ""


def _ip_links(run=None) -> list[dict]:
    """`ip -j addr show` as a list of links ([] when it cannot be read)."""
    import json
    import subprocess

    run = run or subprocess.run
    try:
        res = run(["ip", "-j", "addr", "show"], capture_output=True, text=True, timeout=10)
        links = json.loads(res.stdout or "[]") if res.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [link for link in links if isinstance(link, dict)] if isinstance(links, list) else []


def own_addresses(run=None) -> set[str]:
    """Every address this machine's own interfaces have (`ip -j addr`), any family; empty when it
    cannot be read."""
    found = set()
    for link in _ip_links(run):
        for a in link.get("addr_info") or []:
            if isinstance(a, dict) and a.get("local"):
                found.add(str(a["local"]).split("%")[0])
    return found


# the bridges containers and VMs sit on (Docker's docker0 and br-<id>, libvirt, CNI, Podman); never
# a home network bridge such as Unraid's br0
_CONTAINER_BRIDGE = re.compile(r"^(docker\d+|br-[0-9a-f]{12}|virbr\d+|cni\d+|podman\d+)$")


def _bridge_networks(links: list[dict]) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    out = []
    for link in links:
        if not _CONTAINER_BRIDGE.match(str(link.get("ifname") or "")):
            continue
        for a in link.get("addr_info") or []:
            with contextlib.suppress(ValueError, TypeError, KeyError):
                out.append(ipaddress.ip_network(f"{a['local']}/{int(a['prefixlen'])}", strict=False))
    return out


def _docker_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """The subnets of Docker's bridge networks (where apps published only to Docker answer)."""
    from backend import docker_client

    try:
        status, nets = docker_client.request("GET", "/networks")
    except (docker_client.DockerUnavailable, OSError, ValueError):
        return []
    out = []
    for net in nets if status == 200 and isinstance(nets, list) else []:
        if not isinstance(net, dict) or net.get("Driver") != "bridge":
            continue
        for cfg in ((net.get("IPAM") or {}).get("Config") or []) if isinstance(net.get("IPAM"), dict) else []:
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                out.append(ipaddress.ip_network(str(cfg.get("Subnet")), strict=False))
    return out


def container_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """The subnets of the bridges this machine's containers and VMs sit on, and of Docker's bridge
    networks."""
    return _bridge_networks(_ip_links()) + _docker_networks()


def _host_addresses(run=None) -> set[str]:
    """In a container: the host's own addresses, where every port it publishes listens: the
    default gateway (the host on Docker's bridge) and the host's addresses in Unraid's network
    settings. Empty outside a container (own_addresses has them there)."""
    import json
    import subprocess

    from backend import runtime

    if not runtime.in_container():
        return set()
    found: set[str] = set()
    run = run or subprocess.run
    try:
        res = run(["ip", "-j", "route", "show", "default"], capture_output=True, text=True, timeout=10)
        routes = json.loads(res.stdout or "[]") if res.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        routes = []
    for r in routes if isinstance(routes, list) else []:
        if isinstance(r, dict) and r.get("gateway"):
            found.add(str(r["gateway"]))
    try:
        from backend.hardware.net import unraid_cfg

        cfg = unraid_cfg._parse_unraid_network_cfg()
    except (OSError, ImportError, ValueError):
        cfg = {}
    found |= {v for k, v in cfg.items() if k.upper().startswith("IPADDR") and v}
    return found


class _Here:
    """What counts as this machine, read once per check: its own addresses, the host's when Kiboto
    runs in a container, and the subnets of the bridges its containers and VMs sit on."""

    def __init__(self) -> None:
        self.addresses = own_addresses() | _host_addresses()
        self.networks = container_networks()

    def holds(self, ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
        if str(ip) in self.addresses:
            return "self"
        return "apps" if any(ip.version == n.version and ip in n for n in self.networks) else ""


def resolve_away_from_here(host: str) -> tuple[list[str], str]:
    """Resolves `host` once and checks every resolved IP against loopback, link-local,
    unspecified, cloud metadata, this machine's own/host addresses, and container/VM bridge
    subnets. Returns (pinned_ips, '') when safe, or ([], refusal_reason) when refused."""
    name = str(host or "").strip().strip("[]").lower().rstrip(".")
    if not name:
        return [], "Host is empty."
    if name == "localhost" or name.endswith(".localhost"):
        return [], f"{host} is this machine itself. Use the address of the server on the internet or the home network."
    try:
        ips = [ipaddress.ip_address(name.split("%")[0])]
    except ValueError:
        ips = _resolve_host_ips(name)
    if not ips:
        return [], f"{host} could not be found. Check the address."
    here = None
    pinned: list[str] = []
    seen: set[str] = set()
    for raw_ip in ips:
        mapped = getattr(raw_ip, "ipv4_mapped", None)
        ip = mapped or raw_ip
        if is_loopback_or_metadata(ip):
            return [], f"{host} is this machine itself or a reserved address, which your own cloud accounts cannot use."
        here = _Here() if here is None else here
        what = here.holds(ip)
        if what == "self":
            return (
                [],
                f"{host} is this machine itself. Use the address of the server on the internet or the home network.",
            )
        if what == "apps":
            return (
                [],
                f"{host} is an app or a virtual machine on this machine, which your own cloud accounts cannot use.",
            )
        ip_str = str(raw_ip)
        if ip_str not in seen:
            seen.add(ip_str)
            pinned.append(ip_str)
    return pinned, ""


def this_machine(host: str) -> str:
    """Why a server named in a person's own cloud account may not be used ('' when it may): it is
    this machine (loopback, one of its own addresses, or the host's when Kiboto runs in a
    container), an app or VM on one of its container bridges or Docker networks (R5-SECSTORE-7),
    link-local, a cloud's metadata service, or a name that cannot be found now."""
    name = str(host or "").strip().strip("[]").lower().rstrip(".")
    if not name:
        return ""
    _, why = resolve_away_from_here(host)
    return why


def on_this_machine(url: str) -> str:
    """Why a server that must run on this machine may not be used ('' when it may): the opposite of
    this_machine(). Allowed: loopback, one of this machine's own addresses (the host's too when
    Kiboto runs in a container), or an app or VM on one of its container bridges or Docker networks.
    Every address a name has must be here; a name that cannot be found now, a link-local or cloud
    metadata address, or anything else is refused. Checked at each use: a name can change."""
    try:
        parsed = urlparse(str(url or "").strip())
        host = parsed.hostname or ""
    except ValueError:
        return "The address is not a web address."
    if parsed.scheme.lower() not in ("http", "https") or not host:
        return "The address is not an http(s) address."
    name = host.strip("[]").lower().rstrip(".")
    if name == "localhost" or name.endswith(".localhost"):
        return ""
    try:
        ips = [ipaddress.ip_address(name.split("%")[0])]
    except ValueError:
        ips = _resolve_host_ips(name)
    if not ips:
        return f"{host} could not be found."
    here = None
    for ip in ips:
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.is_loopback:
            continue
        if str(ip) in CLOUD_METADATA_IPS or ip.is_link_local or ip.is_unspecified:
            return f"{host} is a reserved address."
        here = _Here() if here is None else here
        if not here.holds(ip):
            return f"{host} is not on this machine."
    return ""


HOST_SETTINGS = frozenset({"url", "endpoint", "host", "server"})  # and every *_url and *_endpoint


def hosts_in(parameters: dict[str, Any]) -> list[str]:
    """The servers a cloud drive's settings name (webdav's url, s3's endpoint, smb's and sftp's
    host, an OAuth drive's token_url or auth_url)."""
    from urllib.parse import urlsplit

    out = []
    for key, value in (parameters or {}).items():
        k = str(key).lower()
        text = str(value or "").strip()
        if text and (k in HOST_SETTINGS or k.endswith(("_url", "_endpoint"))):
            try:
                out.append(urlsplit(text if "://" in text else "//" + text).hostname or text)
            except ValueError:
                out.append(text)
    return out


def away_from_here(parameters: dict[str, Any]) -> None:
    """ValueError when a cloud drive's settings name this machine, an app or VM on it, a link-local
    address or a cloud's metadata service (this_machine): for a person's own account, not an admin's."""
    for host in hosts_in(parameters):
        why = this_machine(host)
        if why:
            raise ValueError(why)
