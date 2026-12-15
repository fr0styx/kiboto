"""The family calendar and address book (NFEAT-7): Nextcloud's Calendar and Contacts apps in the
office suite, so the phones sync a shared calendar and contacts kept at home.

New installs of the office suite add them as part of their set-up (catalog_templates, its
"after_start"); an office suite installed before can add them with one click (add_apps). The
phones reach them at Nextcloud's DAV address, signing in with their Kiboto account.

The office suite answers plain HTTP on its home port, so a phone signing in there would send the
person's Kiboto name and password unencrypted. The set-up (address, iPhone profile, DAVx5 code) is
therefore offered only for an encrypted address: the suite's HTTPS address in the private network,
which remote access (Tailscale, with its real certificate) serves at <name>.<tailnet>.ts.net:<port +
10000> when the suite's access is "Your private network". Kiboto adds that name to the suite's
trusted addresses once. Without it the card says how to get there and the profile is refused, never
a silent fall back to plain HTTP.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

from backend import legacy_names, product
from backend.config import logger

OCC = "php /var/www/html/occ"
STEPS = [
    {
        "label": "Adding the family calendar",
        "cmd": ["sh", "-c", f"{OCC} app:install calendar || {OCC} app:enable calendar"],
        "user": "www-data",
        "tries": 2,
        "every": 15,
        "timeout": 300,
    },
    {
        "label": "Adding the family address book",
        "cmd": ["sh", "-c", f"{OCC} app:install contacts || {OCC} app:enable contacts"],
        "user": "www-data",
        "tries": 2,
        "every": 15,
        "timeout": 300,
    },
]


def office_container() -> dict[str, Any] | None:
    """The office suite Kiboto installed: its container name, whether it runs, its web port."""
    from backend.services import docker_client

    found: list = []
    for label in legacy_names.with_old_label(product.MANAGED_LABEL):  # made before the rebrand: only the old one
        query = urllib.parse.quote(json.dumps({"label": [f"{label}=1"]}))
        try:
            status, some = docker_client.request("GET", f"/containers/json?all=1&filters={query}")
        except (OSError, ValueError, docker_client.DockerUnavailable):
            logger.debug("family_dav: containers unknown", exc_info=True)
            return None
        if status == 200 and isinstance(some, list):
            found += [c for c in some if c.get("Id") not in {f.get("Id") for f in found}]
    if not found:
        return None
    for c in found:
        if not str(c.get("Image") or "").startswith("nextcloud"):
            continue
        port = next(
            (p.get("PublicPort") for p in c.get("Ports") or [] if p.get("PrivatePort") == 80 and p.get("PublicPort")),
            None,
        )
        names = [n.lstrip("/") for n in c.get("Names") or []]
        return {
            "name": names[0] if names else c.get("Id", "")[:12],
            "running": c.get("State") == "running",
            "port": port,
        }
    return None


_SHARED_CALENDAR = re.compile(r"/remote\.php/dav/public-calendars/([A-Za-z0-9]{8,64})/?")


def family_calendar_url(url: str) -> str | None:
    """The address Kiboto reads a family calendar from, for the office suite's own subscription link.

    In the office suite's Calendar, Share → Copy subscription link gives
    webcal://<this NAS>:<its port>/remote.php/dav/public-calendars/<token>?export. That is a
    home address, which calendar feeds may not use; this link alone may, only on the port the
    office suite answers on (NFEAT-7), and only when its host is this NAS: every address the name
    has is one of this NAS's own (or, in a container, the host's), so the link never reaches
    another machine at home (A11-SEC-7). It is read from the address checked here, not the name,
    so the name cannot change between the check and the read; the read follows no redirect
    (calendar_feeds.fetch_text). Anything else gives None.
    """
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        return None
    found = _SHARED_CALENDAR.fullmatch(parts.path)
    if parts.scheme not in ("webcal", "http", "https") or not parts.hostname or not found or not port:
        return None
    office = office_container()
    if not office or office.get("port") != port:
        return None
    ip = this_nas(parts.hostname)
    if not ip:
        return None
    host = f"[{ip}]" if ":" in ip else ip
    return f"http://{host}:{port}/remote.php/dav/public-calendars/{found.group(1)}?export"


def own_ips() -> set[str]:
    """This NAS's own addresses, and the host's when Kiboto runs in a container."""
    from backend.services import ssrf_guard

    return ssrf_guard.own_addresses() | ssrf_guard._host_addresses()


def this_nas(host: str) -> str:
    """The address `host` names when every address it has is this NAS's own, else ""."""
    import ipaddress

    from backend.services import ssrf_guard

    name = str(host or "").strip().strip("[]").lower().rstrip(".")
    try:
        ips = [ipaddress.ip_address(name.split("%")[0])]
    except ValueError:
        ips = ssrf_guard._resolve_host_ips(name) if name else []
    ips = [getattr(ip, "ipv4_mapped", None) or ip for ip in ips]
    if not ips:
        return ""
    own = own_ips()
    return str(ips[0]) if all(str(ip) in own for ip in ips) else ""


PLAIN_HTTP = (
    "The office suite answers only over plain HTTP here, so a phone would send the Kiboto name and password "
    "unencrypted. Connect Tailscale (Use from anywhere) on this NAS and on the phone and set the office suite's "
    "access to Your private network; then set up the phone with its encrypted address."
)


def addresses(host: str, port: int | None, secure: bool = False) -> dict[str, str]:
    """Where phones find the calendar and contacts (one DAV address serves both)."""
    base = f"{host}:{port}" if port else host
    dav = f"{'https' if secure else 'http'}://{base}/remote.php/dav"
    return {"server": base, "caldav": dav, "carddav": dav}


def _tailnet() -> dict[str, Any]:
    from backend.services import remote_access

    try:
        return remote_access.status()
    except (OSError, RuntimeError, ValueError):
        logger.debug("family_dav: remote access unknown", exc_info=True)
        return {}


def secure_address(office: dict[str, Any]) -> tuple[str, int] | None:
    """The office suite's HTTPS address in the private network as (name, port), None when there is none."""
    for app in (_tailnet().get("addresses") or {}).get("apps") or []:
        if app.get("name") != office.get("name"):
            continue
        try:
            parts = urllib.parse.urlsplit(str(app.get("url") or ""))
            port = parts.port
        except ValueError:
            return None
        if parts.scheme == "https" and parts.hostname and port:
            return parts.hostname, port
    return None


_TRUSTED: set[tuple[str, str]] = set()  # (container, name) the suite was seen to accept, this run


def trust(office: dict[str, Any], host: str) -> bool:
    """Adds `host` to the office suite's trusted addresses (it refuses requests for any other name).
    Asked once per run and name: the answer is kept in the suite's own config, which updates keep."""
    from backend.services import app_after_start

    if (office["name"], host) in _TRUSTED:
        return True

    occ = OCC.split()
    code, out = app_after_start.exec_in(office["name"], [*occ, "config:system:get", "trusted_domains"], "www-data", 60)
    if code != 0:
        return False
    names = [line.strip() for line in (out or "").splitlines() if line.strip()]
    if host in names:
        _TRUSTED.add((office["name"], host))
        return True
    code, out = app_after_start.exec_in(
        office["name"],
        [*occ, "config:system:set", "trusted_domains", str(len(names)), f"--value={host}"],
        "www-data",
        60,
    )
    if code != 0:
        logger.warning("[family_dav] the private network's name was not added: %s", (out or "")[-200:])
        return False
    _TRUSTED.add((office["name"], host))
    return True


def _secure(office: dict[str, Any]) -> tuple[str, int] | None:
    """The encrypted address phones may use, once the suite accepts its name."""
    found = secure_address(office) if office.get("running") else None
    return found if found and trust(office, found[0]) else None


def status(host: str) -> dict[str, Any]:
    office = office_container()
    if not office:
        return {"installed": False}
    from backend.services.app_after_start import valid_host

    found = _secure(office)
    where = addresses(*found, secure=True) if found else addresses(valid_host(host) or "localhost", office["port"])
    return {"installed": True, "running": office["running"], "secure": bool(found), **where}


def ios_profile(host: str, port: int | None) -> bytes:
    """A configuration profile that adds the family calendar and contacts to an iPhone or iPad
    (NFEAT-7): a CalDAV and a CardDAV account at the office suite's encrypted address. It holds no
    name or password; the phone asks for the person's Kiboto name and password, so one profile
    serves everyone. The address has a certificate phones already trust (Tailscale's), so the
    profile carries no certificate of Kiboto's own."""
    import plistlib
    import uuid

    ident = f"kiboto.family.{host}"

    def account(kind: str, prefix: str, label: str) -> dict[str, Any]:
        return {
            "PayloadType": f"com.apple.{kind}.account",
            "PayloadIdentifier": f"{ident}.{kind}",
            "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ident}.{kind}")).upper(),
            "PayloadVersion": 1,
            "PayloadDisplayName": label,
            f"{prefix}AccountDescription": label,
            f"{prefix}HostName": host,
            f"{prefix}Port": int(port or 443),
            f"{prefix}PrincipalURL": "/remote.php/dav",
            f"{prefix}UseSSL": True,
        }

    return plistlib.dumps(
        {
            "PayloadType": "Configuration",
            "PayloadVersion": 1,
            "PayloadIdentifier": ident,
            "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, ident)).upper(),
            "PayloadDisplayName": "Kiboto family calendar and contacts",
            "PayloadDescription": "Adds the family calendar and contacts kept on Kiboto.",
            "PayloadContent": [
                account("caldav", "CalDAV", "Family calendar"),
                account("carddav", "CardDAV", "Family contacts"),
            ],
        }
    )


def ios_profile_for(host: str) -> bytes | None:
    """The profile for the office suite on this server, None when it isn't installed. Raises
    ValueError (PLAIN_HTTP) when it has no encrypted address: a profile for plain HTTP is never made."""
    office = office_container()
    if not office:
        return None
    found = _secure(office)
    if not found:
        raise ValueError(PLAIN_HTTP)
    return ios_profile(*found)


def add_apps() -> dict[str, Any]:
    """Adds Calendar and Contacts to an office suite installed before they were part of it."""
    from backend.services import app_after_start

    office = office_container()
    if not office or not office["running"]:
        raise ValueError("Start the office suite first, then add the calendar and contacts.")
    added, failed = [], []
    for step in STEPS:
        code, out = app_after_start.exec_in(office["name"], step["cmd"], step["user"], step["timeout"])
        (added if code == 0 else failed).append(step["label"])
        if code != 0:
            logger.warning("[family_dav] %s didn't finish: %s", step["label"], (out or "")[-300:])
    return {"added": added, "failed": failed}
