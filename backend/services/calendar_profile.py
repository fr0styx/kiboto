"""The iPhone set-up file for Kiboto's own calendars (ADR 0026 step 5, the owner's answer 15).

A configuration profile (.mobileconfig) with one CalDAV account: this server's address as the
browser reached it, HTTPS on, the person's user name and /dav/. It holds no password: on installing,
the iPhone asks for one, and the person types a phone password made in Calendar's Settings. It is
not signed, so iOS shows it as "Not signed", and it carries no certificate: a phone that does not
trust this server's certificate yet is trusted the way Settings › HTTPS explains.

    ios_profile(host, port, user, uid) -> the profile's bytes (the same for the same person and address)
    valid_address(host)                -> the host name or address, or "" when it cannot go in a profile
"""

from __future__ import annotations

import ipaddress
import plistlib
import re
import uuid
from typing import Any

DAV_PATH = "/dav/"
NAME = "Kiboto calendars"
_HOST = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*$"
)


def valid_address(host: str | None) -> str:
    """A host name or an IP address a phone can be given, else ""."""
    host = str(host or "").strip().strip("[]")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return host if _HOST.match(host) else ""


def ios_profile(host: str, port: int | None, user: str, uid: str) -> bytes:
    """The set-up file for one person at one address. Its identifiers come from the address and the
    person, so installing it again replaces the earlier one instead of adding a second account."""
    ident = f"kiboto.calendars.{host}.{uid}"
    account: dict[str, Any] = {
        "PayloadType": "com.apple.caldav.account",
        "PayloadIdentifier": f"{ident}.caldav",
        "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ident}.caldav")).upper(),
        "PayloadVersion": 1,
        "PayloadDisplayName": NAME,
        "CalDAVAccountDescription": NAME,
        "CalDAVHostName": host,
        "CalDAVPort": int(port or 443),
        "CalDAVUseSSL": True,
        "CalDAVUsername": user,
        "CalDAVPrincipalURL": DAV_PATH,
    }
    return plistlib.dumps(
        {
            "PayloadType": "Configuration",
            "PayloadVersion": 1,
            "PayloadIdentifier": ident,
            "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, ident)).upper(),
            "PayloadDisplayName": NAME,
            "PayloadDescription": "Adds your Kiboto calendars and tasks. Type a phone password from Calendar when asked.",
            "PayloadRemovalDisallowed": False,
            "PayloadContent": [account],
        }
    )
