"""The iPhone set-up file for Kiboto's own calendars (ADR 0026 step 5, the owner's answer 15) and contacts.

A configuration profile (.mobileconfig) with one CalDAV account, and one CardDAV account while phones
sync contacts (mkt-c): this server's address as the browser reached it, HTTPS on, the person's user
name and /dav/. It holds no password: on installing,
the iPhone asks for one, and the person types a phone password made in Calendar's Settings. It is
not signed, so iOS shows it as "Not signed", and it carries no certificate: a phone that does not
trust this server's certificate yet is trusted the way Settings › HTTPS explains.

    ios_profile(host, port, user, uid, calendars, contacts)
                                       -> the profile's bytes (the same for the same person and address)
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
CONTACTS = "Kiboto contacts"
BOTH = "Kiboto calendars and contacts"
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


def _account(kind: str, ident: str, name: str, host: str, port: int | None, user: str) -> dict[str, Any]:
    """One account payload: kind "CalDAV" or "CardDAV" (the same keys with that prefix)."""
    return {
        "PayloadType": f"com.apple.{kind.lower()}.account",
        "PayloadIdentifier": f"{ident}.{kind.lower()}",
        "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ident}.{kind.lower()}")).upper(),
        "PayloadVersion": 1,
        "PayloadDisplayName": name,
        f"{kind}AccountDescription": name,
        f"{kind}HostName": host,
        f"{kind}Port": int(port or 443),
        f"{kind}UseSSL": True,
        f"{kind}Username": user,
        f"{kind}PrincipalURL": DAV_PATH,
    }


def ios_profile(
    host: str, port: int | None, user: str, uid: str, calendars: bool = True, contacts: bool = False
) -> bytes:
    """The set-up file for one person at one address: the calendars, the contacts, or both. Its
    identifiers come from the address and the person, so installing it again replaces the earlier
    one instead of adding a second account."""
    ident = f"kiboto.calendars.{host}.{uid}"
    accounts = [_account("CalDAV", ident, NAME, host, port, user)] if calendars else []
    if contacts:
        accounts.append(_account("CardDAV", ident, CONTACTS, host, port, user))
    title = BOTH if calendars and contacts else CONTACTS if contacts else NAME
    what = "calendars and tasks" + (" and your contacts" if contacts else "") if calendars else "contacts"
    return plistlib.dumps(
        {
            "PayloadType": "Configuration",
            "PayloadVersion": 1,
            "PayloadIdentifier": ident,
            "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_URL, ident)).upper(),
            "PayloadDisplayName": title,
            "PayloadDescription": f"Adds your Kiboto {what}. Type a phone password from Calendar when asked.",
            "PayloadRemovalDisallowed": False,
            "PayloadContent": accounts,
        }
    )
