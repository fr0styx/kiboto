"""Phones read and change the calendars at /dav/ (CalDAV, RFC 4791; ADR 0026, steps 2 and 4).

    /.well-known/caldav                          -> /dav/ (RFC 6764)
    /dav/                                        who is signed in (current-user-principal)
    /dav/principals/<account id>/                the person: their calendar home
    /dav/calendars/<account id>/                 their calendar home: one calendar each
    /dav/calendars/<account id>/<calendar id>/   a calendar: its events and tasks, ctag, sync-token
    /dav/calendars/<account id>/<calendar id>/<item id>.ics   one event or task (GET, PUT, DELETE)
    /dav/calendars/<account id>/invited/         Invitations: events of calendars they do not read
    /dav/calendars/<account id>/inbox/ and outbox/   RFC 6638's scheduling inbox and outbox

Read: OPTIONS, PROPFIND (Depth 0 or 1), REPORT (calendar-query with a time-range,
calendar-multiget, sync-collection), GET and HEAD. Write: PUT and DELETE of one event or task in a
calendar the person may change (services/caldav_write.py), with If-Match / If-None-Match; PROPPATCH
of a calendar's colour and order (Apple's calendar-color and calendar-order), kept for that person
alone (services/calendar_looks.py), on a calendar they may change: anywhere else each property is
refused inside the multistatus (403 need-privileges), all or nothing (RFC 4918 §9.2). Every other
write (MKCALENDAR, MOVE, COPY) answers 403.

Invitations (RFC 6638, as far as iPhone and DAVx5 need it; ADR 0026 step 8): Kiboto schedules
itself (DAV: calendar-auto-schedule), so a phone only writes the event with its ATTENDEEs and Kiboto
tells the people at home and e-mails the others (calendar_invites). The principal names its addresses
(calendar-user-address-set: the address at home, the account e-mail, the principal) and an inbox and
outbox; the inbox stays empty (invitations are delivered straight into Invitations or the calendar
they are in), and the outbox answers a free-busy question with "not supported" for everyone.

Contacts (CardDAV, backend/api/carddav.py) share all of this: /dav/addressbooks/ and
/.well-known/carddav, under their own household switch "Let phones sync contacts".

Before anything else: while the household switch "Let phones sync calendars" is off every calendar
address here answers 404 (and /dav/ itself while contacts are off too); it answers over HTTPS only, and only to the home network and Tailscale (403
otherwise). A phone signs in with HTTP Basic: the user name and one of the person's phone passwords
(services/calendar_devices.py), never the account password; wrong tries count per address and never
lock the account. Each person sees exactly what the Calendar window shows them. The text of events
is never logged. Files attached to an event come as links to Kiboto that ask the person to sign in,
for the files their account may open (the name only for the others; services/calendar_files.py).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import datetime as dt
import ipaddress
import types
import urllib.parse
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

import backend.api.carddav as carddav
from backend import rate_limit
from backend.config import logger
from backend.services import (
    caldav_view,
    caldav_write,
    calendar_devices,
    calendar_files,
    calendar_invites,
    calendar_looks,
    contacts_store,
    fed_calendar,
    ical_items,
    ical_tz,
)
from backend.services import caldav_xml as X
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who

router = APIRouter(include_in_schema=False)

ROOT = "/dav/"
READS = ("OPTIONS", "GET", "HEAD", "PROPFIND", "REPORT")
SCHEDULING = ("inbox", "outbox")
CHANGES = ("PUT", "DELETE")
LOOKS = "PROPPATCH"  # a calendar's colour and order, the person's own
WRITES = ("PUT", "DELETE", "PROPPATCH", "MKCALENDAR", "MKCOL", "MOVE", "COPY", "POST", "LOCK", "UNLOCK", "ACL")
MAX_BODY = 1024 * 1024
MAX_HREFS = 500
FAILS, FAIL_WINDOW = 10, 600.0
TAILNET4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
XML_TYPE = 'application/xml; charset="utf-8"'
ICS_TYPE = "text/calendar; charset=utf-8"
REALM = 'Basic realm="Kiboto calendars", charset="UTF-8"'


def _xml(body: bytes, status: int = 207, headers: dict[str, str] | None = None) -> Response:
    return Response(body, status_code=status, media_type=XML_TYPE, headers=headers)


def _refused(status: int, ns: str = "", name: str = "", headers: dict[str, str] | None = None) -> Response:
    if name:
        return _xml(X.error(ns, name), status, headers)
    return Response(status_code=status, headers=headers)


# --- who may reach it ------------------------------------------------------------------------------


def from_home_or_tailnet(request: Request) -> bool:
    """The home network (the firewall's home ranges) or Tailscale, reached straight or through a
    trusted proxy; never the internet (Funnel, Cloudflare, an untrusted proxy or a tunnel). An address
    in Tailscale's ranges counts only when it came in through a mesh VPN (firewall.came_by_mesh:
    Tailscale's or NetBird's own port; on Companion, a host that is itself on Tailscale): the same
    range is also providers' shared addresses, which are outside."""
    from backend.auth import client_ip
    from backend.services import firewall, home_address

    ip = client_ip(request)
    peer = request.client.host if request.client else ""
    if not home_address.straight(ip, request.headers, peer):
        return False
    try:
        addr = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    addr = getattr(addr, "ipv4_mapped", None) or addr
    if addr.is_loopback:
        return True
    v4, v6 = firewall.home()
    if any(addr in ipaddress.ip_network(net) for net in (v4 if addr.version == 4 else v6)):
        return True
    return addr in (TAILNET4 if addr.version == 4 else TAILNET6) and firewall.came_by_mesh(str(addr))


def secure_request(request: Request) -> bool:
    from backend.auth import request_is_https

    peer = request.client.host if request.client else ""
    return request_is_https(request) or peer in ("127.0.0.1", "::1")


def open_to(request: Request, on: bool) -> Response | None:
    """None when the request may go on: 404 while the switch is off, 403 over plain HTTP or from
    outside home and Tailscale."""
    if not on:
        return Response(status_code=404)
    if not secure_request(request) or not from_home_or_tailnet(request):
        return Response(status_code=403)
    return None


def _gate(request: Request, store: dict[str, Any]) -> Response | None:
    return open_to(request, cs.phones_on(store) or contacts_store.contacts_on(store))


def _credentials(request: Request) -> tuple[str, str] | None:
    value = request.headers.get("authorization", "")
    if value[:6].lower() != "basic ":
        return None
    try:
        raw = base64.b64decode(value[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
    user, sep, password = raw.partition(":")
    return (user, password) if sep else None


def _sign_in(request: Request) -> tuple[dict[str, Any] | None, Response | None]:
    """The person a phone signs in as, or the answer for one that does not: 401 asks for the user
    name and phone password; 429 after FAILS wrong tries from the address in FAIL_WINDOW."""
    from backend.auth import counter_ip
    from backend.users_db import note_token_use, renew_token_if_due

    ip = counter_ip(request)
    key = f"caldav.fail:{ip}"
    wait = rate_limit.waiting(key, FAILS, FAIL_WINDOW)
    if wait:
        return None, Response(status_code=429, headers={"Retry-After": str(wait)})
    creds = _credentials(request)
    person = calendar_devices.check(*creds) if creds else None
    if person is None:
        if creds:
            wait = rate_limit.hit(key, FAILS, FAIL_WINDOW)
            logger.info("[CalDAV] a wrong phone password from %s", ip)
            if wait:
                return None, Response(status_code=429, headers={"Retry-After": str(wait)})
        return None, Response(status_code=401, headers={"WWW-Authenticate": REALM})
    note_token_use(person["token_id"], ip)
    renew_token_if_due(person)
    return person, None


def _who(person: dict[str, Any]) -> Who:
    from backend.auth import has_scope

    scopes = list(person.get("role_scopes") or [])
    principal = types.SimpleNamespace(
        user_id=person["user_id"], role_id=person["role_id"], has_scope=lambda s: has_scope(scopes, s)
    )
    return cs.who_of(principal)


# --- the paths -----------------------------------------------------------------------------------


class Ctx:
    """One request: the person, the store, the household's zone, their language."""

    def __init__(
        self, request: Request, who: Who, store: dict[str, Any], lang: str, person: dict[str, Any] | None = None
    ) -> None:
        self.request, self.who, self.store, self.lang = request, who, store, lang
        self.zone = ical_tz.household_zone_name()
        self.names = cs.names()
        self.person = person or {}
        self._can_open: Callable[[str], bool] | None = None
        self.cals, self.books = cs.phones_on(store), contacts_store.contacts_on(store)

    def can_open(self, path: str) -> bool:
        """Whether the person's account (not the phone password, which opens calendars only) may open
        a file: what a link to it would let them do once signed in. Asked once per request."""
        if self._can_open is None:
            from backend.auth import AuthenticatedPrincipal

            p = self.person
            account = {"user_id": p.get("user_id", ""), "username": p.get("username", "")}
            account.update(role_id=p.get("role_id", ""), scopes=list(p.get("role_scopes") or []))
            # a request with a token: another person's private folder stays shut (no password given)
            account["is_api_token"] = True
            self._can_open = calendar_files.readable_by(AuthenticatedPrincipal(account))
        return self._can_open(path)

    def file_lines(self, item: dict[str, Any]) -> list[tuple[str, str]]:
        return calendar_files.phone_lines(item.get("files"), self.can_open, str(self.request.base_url))

    @property
    def principal(self) -> str:
        return f"{ROOT}principals/{self.who.uid}/"

    @property
    def home(self) -> str:
        return f"{ROOT}calendars/{self.who.uid}/"

    def cal_path(self, cal_id: str) -> str:
        return f"{self.home}{cal_id}/"

    def cal_name(self, cal: dict[str, Any]) -> str:
        from backend import i18n

        if cal.get("kind") == caldav_view.INVITED:
            return i18n.t("alert.cal_dav_invited", "Invitations", lang=self.lang)
        if cal.get("main"):
            return i18n.t("calx.my_calendar", "My calendar", lang=self.lang)
        if cal.get("family"):
            return i18n.t("calx.family", "Family", lang=self.lang)
        if cal.get("kind") == fed_calendar.KIND and cal.get("box"):  # whose box it comes from
            return f"{cal.get('name') or ''} ({cal['box']})"
        return str(cal.get("name") or "")


def _ctx(request: Request, person: dict[str, Any], store: dict[str, Any]) -> Ctx:
    """The request's context; names follow the phone's language, else the one the person chose."""
    from backend.services import outside_page

    who = _who(person)
    own = any(c.get("main") and c.get("owner") == who.uid for c in store.get("calendars") or [])
    if cs.phones_on(store) and (not own or not any(c.get("family") for c in store.get("calendars") or [])):
        # as the Calendar window does: My calendar and Family exist from the first look
        store = cs.transact(lambda s: (cs.personal_of(s, who.uid), cs.family_of(s), s)[2])
    return Ctx(request, who, store, outside_page.language(request.headers, person["username"]), person)


def _where(ctx: Ctx, path: str) -> tuple[str, list[str]] | None:
    """What a path names: ("root"|"principal"|"home"|"calendar"|"item", its parts), or None."""
    parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
    if parts and parts[0] == "dav":
        parts = parts[1:]
    if not parts:
        return "root", []
    if len(parts) == 2 and parts[0] == "principals" and parts[1] == ctx.who.uid:
        return "principal", parts
    if not ctx.cals or len(parts) < 2 or parts[0] != "calendars" or parts[1] != ctx.who.uid:
        return None
    if len(parts) == 2:
        return "home", parts
    if len(parts) == 3 and parts[2] in SCHEDULING:
        return parts[2], parts
    if not caldav_view.readable(ctx.store, ctx.who, parts[2]):
        return None
    if len(parts) == 3:
        return "calendar", parts
    if len(parts) == 4 and parts[3].endswith(".ics"):
        found = caldav_view.find(ctx.store, ctx.who, parts[2], parts[3][: -len(".ics")])
        return ("item", parts) if found else None
    return None


# --- properties ----------------------------------------------------------------------------------

READ_ONLY = X.prop(X.DAV, "privilege", X.prop(X.DAV, "read")) + X.prop(
    X.DAV, "privilege", X.prop(X.DAV, "read-current-user-privilege-set")
)
# events and tasks may be made, changed and deleted, and the person's own colour and order of the
# calendar set (DAV:write holds write-properties); its name and the rest of it are not changed
READ_WRITE = READ_ONLY + "".join(
    X.prop(X.DAV, "privilege", X.prop(X.DAV, p)) for p in ("write", "write-content", "bind", "unbind")
)
REPORTS = "".join(
    X.prop(X.DAV, "supported-report", X.prop(X.DAV, "report", X.prop(ns, name)))
    for ns, name in ((X.CALDAV, "calendar-multiget"), (X.CALDAV, "calendar-query"), (X.DAV, "sync-collection"))
)
COMPONENTS = '<c:comp name="VEVENT"/><c:comp name="VTODO"/>'
Props = dict[tuple[str, str], Callable[[], str]]


# Invitations: an invited person answers there (write-content, unbind), never adds (no bind)
ANSWER_ONLY = READ_ONLY + "".join(
    X.prop(X.DAV, "privilege", X.prop(X.DAV, p)) for p in ("write", "write-content", "unbind")
)


def _rights(ctx: Ctx, cal: dict[str, Any] | None) -> str:
    if cal and cal.get("kind") == caldav_view.INVITED:
        return ANSWER_ONLY
    return READ_WRITE if cal and cs.can_change(cal, ctx.who) else READ_ONLY


def _common(ctx: Ctx, cal: dict[str, Any] | None = None) -> Props:
    """What every resource answers; a calendar and its items say write where the person may change it."""
    rights = _rights(ctx, cal)
    return {
        (X.DAV, "current-user-principal"): lambda: X.href(ctx.principal),
        (X.DAV, "current-user-privilege-set"): lambda: rights,
        (X.DAV, "owner"): lambda: X.href(ctx.principal),
    }


def _props(ctx: Ctx, kind: str, parts: list[str]) -> Props:
    """The properties a resource has, each worked out only when asked for."""
    cal = caldav_view.readable(ctx.store, ctx.who, parts[2]) if kind in ("calendar", "item") else None
    props = _common(ctx, cal)
    me = X.text(ctx.names.get(ctx.who.uid, ""))
    if kind in SCHEDULING:
        return {**props, **_scheduling_props(ctx, kind)}
    if kind == "root":
        props[(X.DAV, "resourcetype")] = lambda: X.prop(X.DAV, "collection")
        props[(X.DAV, "displayname")] = lambda: "Kiboto"
    elif kind == "principal":
        props[(X.DAV, "resourcetype")] = lambda: X.prop(X.DAV, "principal") + X.prop(X.DAV, "collection")
        props[(X.DAV, "displayname")] = lambda: me
        props[(X.DAV, "principal-URL")] = lambda: X.href(ctx.principal)
        if ctx.cals:
            props.update(_calendar_principal(ctx))
        if ctx.books:
            props[(X.CARDDAV, "addressbook-home-set")] = lambda: X.href(f"{carddav.HOME}{ctx.who.uid}/")
    elif kind == "home":
        props[(X.DAV, "resourcetype")] = lambda: X.prop(X.DAV, "collection")
        props[(X.DAV, "displayname")] = lambda: me
    elif kind == "calendar":
        cal = cal or {}
        props[(X.DAV, "resourcetype")] = lambda: X.prop(X.DAV, "collection") + X.prop(X.CALDAV, "calendar")
        props[(X.DAV, "displayname")] = lambda: X.text(ctx.cal_name(cal))
        props[(X.APPLE, "calendar-color")] = lambda: calendar_looks.colour(ctx.store, ctx.who.uid, cal)
        props[(X.APPLE, "calendar-order")] = lambda: str(_order(ctx, cal.get("id", "")))
        props[(X.CALDAV, "supported-calendar-component-set")] = lambda: COMPONENTS
        props[(X.CS, "getctag")] = lambda: X.text(_ctag(ctx, cal.get("id", "")))
        props[(X.DAV, "sync-token")] = lambda: X.text(_sync_token(ctx, cal.get("id", "")))
        props[(X.DAV, "supported-report-set")] = lambda: REPORTS
        props[(X.CALDAV, "max-resource-size")] = lambda: str(MAX_BODY)
    elif kind == "item":
        found = caldav_view.find(ctx.store, ctx.who, parts[2], parts[3][: -len(".ics")])
        item_kind, item = found or ("event", {})
        props[(X.DAV, "resourcetype")] = lambda: ""
        props[(X.DAV, "getetag")] = lambda: X.text(caldav_view.etag(item, item_kind, ctx.zone))
        comp = "VTODO" if item_kind == "task" else "VEVENT"
        props[(X.DAV, "getcontenttype")] = lambda: f"text/calendar; charset=utf-8; component={comp}"
        props[(X.CALDAV, "calendar-data")] = lambda: X.text(_object_text(ctx, item, item_kind))
    return props


def _calendar_principal(ctx: Ctx) -> Props:
    """The principal's calendar properties, while phones sync calendars."""
    return {
        (X.CALDAV, "calendar-home-set"): lambda: X.href(ctx.home),
        (X.CALDAV, "calendar-user-address-set"): lambda: "".join(X.href(a) for a in _addresses(ctx)),
        (X.CALDAV, "calendar-user-type"): lambda: "INDIVIDUAL",
        (X.CALDAV, "schedule-inbox-URL"): lambda: X.href(f"{ctx.home}inbox/"),
        (X.CALDAV, "schedule-outbox-URL"): lambda: X.href(f"{ctx.home}outbox/"),
    }


def _object_text(ctx: Ctx, item: dict[str, Any], kind: str) -> str:
    if item.get("busy"):  # a friend's box shares only when it is busy: the word in the phone's language
        from backend import i18n

        item = {**item, "title": i18n.t("calx.busy", "Busy", lang=ctx.lang)}
    people = caldav_view.people_of(item, ctx.names) if kind == "event" else None
    files = ctx.file_lines(item) if kind == "event" and item.get("files") else None
    if not files:
        return ical_items.object_text(item, kind, ctx.zone, people)
    from backend import i18n

    header = i18n.t(calendar_files.HEADER, calendar_files.HEADER_EN, lang=ctx.lang)
    return ical_items.object_text(item, kind, ctx.zone, people, files, header)


def _addresses(ctx: Ctx) -> list[str]:
    """The person's calendar addresses: at home first (what Kiboto names them by), their account
    e-mail, their principal."""
    from backend.services import calendar_imip
    from backend.users_db import get_user_by_id

    out = [calendar_invites.address(ctx.who.uid)]
    mail = calendar_imip.clean_email((get_user_by_id(ctx.who.uid) or {}).get("email"))
    if mail:
        out.append(f"mailto:{mail}")
    return [*out, ctx.principal]


def _scheduling_props(ctx: Ctx, kind: str) -> Props:
    """The scheduling inbox and outbox (RFC 6638): collections that hold nothing."""
    box = "schedule-inbox" if kind == "inbox" else "schedule-outbox"
    privilege = "schedule-deliver" if kind == "inbox" else "schedule-send"
    return {
        (X.DAV, "resourcetype"): lambda: X.prop(X.DAV, "collection") + X.prop(X.CALDAV, box),
        (X.DAV, "displayname"): lambda: kind,
        (X.DAV, "current-user-privilege-set"): lambda: (
            READ_ONLY + X.prop(X.DAV, "privilege", X.prop(X.CALDAV, privilege))
        ),
        (X.CS, "getctag"): lambda: "0",
        (X.DAV, "sync-token"): lambda: X.text(f"{caldav_view.SYNC_NS}{kind}-0"),
    }


def _order(ctx: Ctx, cal_id: str) -> int:
    """The person's own order of a calendar, else where Kiboto lists it (Invitations last)."""
    ids = [c["id"] for c in caldav_view.calendars(ctx.store, ctx.who)] + [caldav_view.INVITED]
    return calendar_looks.order(ctx.store, ctx.who.uid, cal_id, ids.index(cal_id) if cal_id in ids else len(ids))


def _ctag(ctx: Ctx, cal_id: str) -> str:
    if cal_id == caldav_view.INVITED:
        return caldav_view.invited_tag(ctx.store, ctx.who, ctx.zone)
    return caldav_view.ctag(ctx.store, cal_id)


def _sync_token(ctx: Ctx, cal_id: str) -> str:
    if cal_id == caldav_view.INVITED:
        return f"{caldav_view.SYNC_NS}{caldav_view.INVITED}-{caldav_view.invited_tag(ctx.store, ctx.who, ctx.zone)}"
    return caldav_view.sync_token(ctx.store)


ALLPROP_SKIP = {(X.CALDAV, "calendar-data")}


def _propstat(path: str, props: Props, wanted: list[tuple[str, str]] | None, names_only: bool = False) -> str:
    """One resource's answer: the properties asked for (all but calendar data for allprop)."""
    names = [k for k in props if k not in ALLPROP_SKIP] if wanted is None else wanted
    found, missing = [], []
    for ns, name in names:
        make = props.get((ns, name))
        if make is None:
            missing.append((ns, name))
        else:
            found.append(X.prop(ns, name, "" if names_only else make()))
    return X.response(path, found, missing)


def _wanted(root: X.Node | None) -> tuple[list[tuple[str, str]] | None, bool]:
    """The properties a PROPFIND or REPORT asks for: a list, or None for all; and whether only
    their names are wanted (propname)."""
    if root is None or root.find(X.DAV, "allprop") is not None:
        return None, False
    if root.find(X.DAV, "propname") is not None:
        return None, True
    prop = root.find(X.DAV, "prop")
    return ([(c.ns, c.name) for c in prop.children] if prop else []), False


def _members(ctx: Ctx, kind: str, parts: list[str]) -> list[tuple[str, str, list[str]]]:
    """(path, kind, parts) of what a collection holds, for Depth: 1."""
    if kind == "root":
        return [(ctx.principal, "principal", ["principals", ctx.who.uid])]
    if kind == "home":
        cals = [c["id"] for c in caldav_view.calendars(ctx.store, ctx.who)]
        if caldav_view.invited(ctx.store, ctx.who):  # Invitations shows while it holds something
            cals.append(caldav_view.INVITED)
        return [(ctx.cal_path(c), "calendar", ["calendars", ctx.who.uid, c]) for c in cals]
    if kind == "calendar":
        return [
            (f"{ctx.cal_path(parts[2])}{i['id']}.ics", "item", [*parts[:3], f"{i['id']}.ics"])
            for _k, i in caldav_view.items_for(ctx.store, ctx.who, parts[2])
        ]
    return []


def propfind(ctx: Ctx, path: str, kind: str, parts: list[str], root: X.Node | None, depth: str) -> Response:
    wanted, names_only = _wanted(root)
    own = path if path.endswith("/") or kind == "item" else path + "/"
    answers = [_propstat(own, _props(ctx, kind, parts), wanted, names_only)]
    if depth == "1":
        for sub_path, sub_kind, sub_parts in _members(ctx, kind, parts):
            answers.append(_propstat(sub_path, _props(ctx, sub_kind, sub_parts), wanted, names_only))
    return _xml(X.multistatus(answers))


# --- reports -------------------------------------------------------------------------------------


def _utc_day(value: str, zone: str, end: bool) -> dt.date | None:
    """A time-range bound (20261201T000000Z) as a day of the household's zone; the end rounded up."""
    try:
        when = dt.datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.UTC)
    except ValueError:
        return None
    local = when.astimezone(ical_tz.iana_zone(zone) or dt.UTC)
    return local.date() + dt.timedelta(days=1) if end else local.date()


def _query_filter(root: X.Node, zone: str) -> tuple[set[str], dt.date | None, dt.date | None]:
    """The kinds a calendar-query asks for (event, task) and its time-range in days."""
    kinds, lo, hi = {"event", "task"}, None, None
    top = root.find(X.CALDAV, "filter")
    cal = top.find(X.CALDAV, "comp-filter") if top else None
    inner = cal.find(X.CALDAV, "comp-filter") if cal else None
    if inner is not None:
        kinds = {"VEVENT": {"event"}, "VTODO": {"task"}}.get(inner.attrs.get("name", "").upper(), set())
        rng = inner.find(X.CALDAV, "time-range")
        if rng is not None:
            lo = _utc_day(rng.attrs.get("start", ""), zone, False) if rng.attrs.get("start") else None
            hi = _utc_day(rng.attrs.get("end", ""), zone, True) if rng.attrs.get("end") else None
    return kinds, lo, hi


def _item_answers(ctx: Ctx, cal_id: str, ids: list[str] | None, wanted: list[tuple[str, str]] | None) -> list[str]:
    out = []
    for _k, item in caldav_view.items_for(ctx.store, ctx.who, cal_id):
        if ids is None or item["id"] in ids:
            parts = ["calendars", ctx.who.uid, cal_id, f"{item['id']}.ics"]
            out.append(_propstat(f"{ctx.cal_path(cal_id)}{item['id']}.ics", _props(ctx, "item", parts), wanted))
    return out


def calendar_query(ctx: Ctx, parts: list[str], root: X.Node) -> Response:
    wanted, _ = _wanted(root)
    kinds, lo, hi = _query_filter(root, ctx.zone)
    ids = [
        i["id"]
        for k, i in caldav_view.items_for(ctx.store, ctx.who, parts[2])
        if k in kinds and caldav_view.in_range(i, k, lo, hi)
    ]
    return _xml(X.multistatus(_item_answers(ctx, parts[2], ids, wanted)))


def calendar_multiget(ctx: Ctx, root: X.Node) -> Response:
    wanted, _ = _wanted(root)
    hrefs = [h.text.strip() for h in root.all(X.DAV, "href")]
    if len(hrefs) > MAX_HREFS:
        return _refused(403, X.DAV, "number-of-matches-within-limits")
    answers = []
    for raw in hrefs:
        path = urllib.parse.urlsplit(raw).path
        where = _where(ctx, path)
        if where and where[0] == "item":
            answers.append(_propstat(path, _props(ctx, "item", where[1]), wanted))
        else:
            answers.append(X.gone(path))
    return _xml(X.multistatus(answers))


def sync_collection(ctx: Ctx, parts: list[str], root: X.Node) -> Response:
    wanted, _ = _wanted(root)
    token_node = root.find(X.DAV, "sync-token")
    token = token_node.text.strip() if token_node is not None else ""
    cal_id = parts[2]
    if not token:
        answers = _item_answers(ctx, cal_id, None, wanted)
    elif cal_id == caldav_view.INVITED:
        # Invitations has no journal of its own: the phone's token is current, or it reads all again
        if token != _sync_token(ctx, cal_id):
            return _refused(403, X.DAV, "valid-sync-token")
        answers = []
    else:
        found = caldav_view.changes(ctx.store, cal_id, token)
        if found is None:
            return _refused(403, X.DAV, "valid-sync-token")
        changed, went = found
        answers = _item_answers(ctx, cal_id, changed, wanted)
        answers += [X.gone(f"{ctx.cal_path(cal_id)}{i}.ics") for i in went]
    after = X.prop(X.DAV, "sync-token", X.text(_sync_token(ctx, cal_id)))
    return _xml(X.multistatus(answers, after))


def report(ctx: Ctx, kind: str, parts: list[str], root: X.Node | None) -> Response:
    if root is None:
        return _refused(400)
    if kind in SCHEDULING:  # nothing is ever delivered to the inbox: every report is empty
        token = X.prop(X.DAV, "sync-token", X.text(f"{caldav_view.SYNC_NS}{kind}-0"))
        return _xml(X.multistatus([], token if root.name == "sync-collection" else ""))
    if root.ns == X.CALDAV and root.name == "calendar-multiget" and kind in ("home", "calendar"):
        return calendar_multiget(ctx, root)
    if kind == "calendar" and root.ns == X.CALDAV and root.name == "calendar-query":
        return calendar_query(ctx, parts, root)
    if kind == "calendar" and root.ns == X.DAV and root.name == "sync-collection":
        return sync_collection(ctx, parts, root)
    return _refused(403, X.DAV, "supported-report")


# --- a calendar's colour and order, the person's own (PROPPATCH) ----------------------------------

LOOK_PROPS = {(X.APPLE, "calendar-color"): "colour", (X.APPLE, "calendar-order"): "order"}
CHECKS: dict[str, Callable[[str], Any]] = {
    "colour": calendar_looks.checked_colour,
    "order": calendar_looks.checked_order,
}


def _asked(root: X.Node | None) -> list[tuple[str, str, str | None]] | None:
    """(ns, name, value; None takes it away) of each property a propertyupdate sets or removes, in
    its order; None when the body is not one."""
    if root is None or root.ns != X.DAV or root.name != "propertyupdate":
        return None
    out: list[tuple[str, str, str | None]] = []
    for step in root.children:
        prop = step.find(X.DAV, "prop") if step.ns == X.DAV and step.name in ("set", "remove") else None
        if prop is None:
            return None
        out += [(p.ns, p.name, p.text if step.name == "set" else None) for p in prop.children]
    return out or None


def _look(ctx: Ctx, cal: dict[str, Any], may: bool, ns: str, name: str, value: str | None) -> tuple[int, str, Any]:
    """(status, precondition broken, (field, value) to keep or None) for one property."""
    field = LOOK_PROPS.get((ns, name))
    if not may:
        return 403, "need-privileges", None
    if field is None:  # the name as it is now is taken as it is (iOS may send it back unchanged)
        same = (ns, name) == (X.DAV, "displayname") and value is not None and value.strip() == ctx.cal_name(cal)
        return (200, "", None) if same else (403, "cannot-modify-protected-property", None)
    if value is None:
        return 200, "", (field, None)
    checked = CHECKS[field](value)
    return (200, "", (field, checked)) if checked is not None else (409, "", None)


def proppatch(ctx: Ctx, path: str, parts: list[str], root: X.Node | None) -> Response:
    """A phone recolours or moves a calendar for its person: all of it is kept, or none of it (the
    rest then answer 424). Kids on Family and shared calendars, and Invitations, answer 403."""
    asked = _asked(root)
    if asked is None:
        return _refused(400)
    cal = caldav_view.readable(ctx.store, ctx.who, parts[2]) or {}
    may = cal.get("kind") != caldav_view.INVITED and cs.can_change(cal, ctx.who)
    answers = [_look(ctx, cal, may, ns, name, value) for ns, name, value in asked]
    whole = all(status == 200 for status, _b, _c in answers)
    changes = [change for _s, _b, change in answers if change is not None]
    if whole and changes:
        whole = cs.transact(lambda s: calendar_looks.keep(s, ctx.who, parts[2], changes))
        if not whole:  # their rights changed in between
            answers = [(403, "need-privileges", None)] * len(asked)
    results = [
        (ns, name, status if status != 200 or whole else 424, broke)
        for (ns, name, _v), (status, broke, _c) in zip(asked, answers, strict=True)
    ]
    own = path if path.endswith("/") else path + "/"
    return _xml(X.multistatus([X.patched(own, results)]))


# --- the routes ----------------------------------------------------------------------------------


def _options(store: dict[str, Any]) -> Response:
    classes = ["1", "3"]
    if cs.phones_on(store):
        classes += ["calendar-access", "calendar-auto-schedule"]  # gitleaks:allow (WebDAV compliance classes)
    if contacts_store.contacts_on(store):
        classes.append("addressbook")
    return Response(
        status_code=200,
        headers={
            "DAV": ", ".join(classes),  # gitleaks:allow (WebDAV compliance classes)
            "Allow": ", ".join((*READS, *CHANGES, LOOKS, "POST")),
            "Content-Length": "0",
        },
    )


def get_item(ctx: Ctx, parts: list[str], head: bool) -> Response:
    found = caldav_view.find(ctx.store, ctx.who, parts[2], parts[3][: -len(".ics")])
    if not found:
        return Response(status_code=404)
    item_kind, item = found
    tag = caldav_view.etag(item, item_kind, ctx.zone)
    if ctx.request.headers.get("if-none-match", "").strip() in (tag, "*"):
        return Response(status_code=304, headers={"ETag": tag})
    body = _object_text(ctx, item, item_kind).encode("utf-8")
    headers = {"ETag": tag}
    if head:
        headers["Content-Length"] = str(len(body))
        return Response(status_code=200, media_type=ICS_TYPE, headers=headers)
    return Response(body, status_code=200, media_type=ICS_TYPE, headers=headers)


async def _body(request: Request) -> bytes | None:
    """The request body, at most MAX_BODY bytes; None when it is longer."""
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > MAX_BODY:
        return None
    out = bytearray()
    async for chunk in request.stream():
        out += chunk
        if len(out) > MAX_BODY:
            return None
    return bytes(out)


def _item_path(ctx: Ctx, path: str) -> tuple[str, str] | None:
    """(calendar id, item name) of an item's path in the person's own calendar home, or None."""
    parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
    if len(parts) != 5 or parts[:2] != ["dav", "calendars"] or parts[2] != ctx.who.uid:
        return None
    if not parts[4].endswith(".ics") or len(parts[4]) <= len(".ics"):
        return None
    return parts[3], parts[4][: -len(".ics")]


def change(ctx: Ctx, method: str, path: str, body: bytes) -> Response:
    """PUT makes or changes an event or task; DELETE moves it to Recently deleted."""
    target = _item_path(ctx, path)
    if target is None:
        return Response(status_code=404) if _where(ctx, path) is None else _refused(405)
    cal_id, name = target
    if fed_calendar.friend_calendar(ctx.store, cal_id) or fed_calendar.friend_event(ctx.store, name):
        # an event of a friend's calendar: made, changed or deleted on the friend's box (ADR 0028 F8)
        heads = {k: ctx.request.headers.get(k, "").strip() for k in ("if-match", "if-none-match")}
        return Response(status_code=fed_calendar.phone_change(ctx.who, cal_id, name, method, body, heads, ctx.zone))
    if_match = ctx.request.headers.get("if-match", "").strip()
    try:
        if method == "DELETE":
            calendar_invites.deliver(caldav_write.delete(ctx.who, cal_id, name, if_match, ctx.zone), ctx.who)
            return Response(status_code=204)
        kind = ctx.request.headers.get("content-type", "text/calendar").split(";")[0].strip().lower()
        if kind != "text/calendar":
            return _refused(415, X.CALDAV, "supported-calendar-data")
        none_match = ctx.request.headers.get("if-none-match", "").strip()
        done = caldav_write.put(ctx.who, cal_id, name, body, if_match, none_match, ctx.zone)
    except caldav_write.Refused as e:
        if e.href:
            return _xml(X.error_href(e.ns, e.name, f"{ctx.cal_path(cal_id)}{e.href}"), e.status)
        if e.name == "quota-not-exceeded":  # the person's MAX_ITEMS: the reason in their words too
            from backend import i18n

            return _xml(X.error(e.ns, e.name, i18n.t("err.calendar_full", cs.FULL, lang=ctx.lang)), e.status)
        if e.said[1]:
            from backend import i18n

            return _xml(X.error(e.ns, e.name, i18n.t(e.said[0], e.said[1], lang=ctx.lang)), e.status)
        return _refused(e.status, e.ns, e.name)
    calendar_invites.deliver(done.work, ctx.who)
    same = caldav_write.same_text(done, body, ctx.zone, ctx.names)
    tag = caldav_view.etag(done.item, done.kind, ctx.zone) if same else ""
    return Response(status_code=done.status, headers={"ETag": tag} if tag else None)


def outbox_post(ctx: Ctx, path: str, body: bytes) -> Response:
    """A phone asks the outbox when people are free (VFREEBUSY): Kiboto keeps no free-busy, so each
    person asked gets "not supported" (RFC 6638 §6.1.4, request status 5.3). Kiboto sends the
    invitations itself (calendar-auto-schedule), so nothing else is posted here."""
    where = _where(ctx, path)
    if where is None or where[0] != "outbox":
        return _refused(403, X.DAV, "need-privileges")
    from backend.services import ical

    try:
        cal = ical.parse(body)
    except ical.ICalError:
        return _refused(400)
    if cal.value("METHOD").upper() != "REQUEST" or not cal.subs("VFREEBUSY"):
        return _refused(403, X.CALDAV, "valid-scheduling-message")
    asked = [p.value for p in cal.subs("VFREEBUSY")[0].all("ATTENDEE")][: calendar_invites.MAX_OUTSIDE]
    answers = "".join(
        X.prop(
            X.CALDAV,
            "response",
            X.prop(X.CALDAV, "recipient", X.href(a)) + X.prop(X.CALDAV, "request-status", "5.3;No scheduling support"),
        )
        for a in asked
    )
    return _xml(
        f'<?xml version="1.0" encoding="utf-8"?><c:schedule-response {X.NAMESPACES}>{answers}</c:schedule-response>'.encode(),
        200,
    )


def _answer(ctx: Ctx, method: str, path: str, body: bytes, depth: str) -> Response:
    if method in CHANGES:
        return change(ctx, method, path, body)
    if method == "POST":
        return outbox_post(ctx, path, body)
    where = _where(ctx, path)
    if where is None:
        return Response(status_code=404)
    kind, parts = where
    if method == LOOKS and kind != "calendar":  # no other resource has properties a phone sets
        return _refused(403, X.DAV, "need-privileges")
    if method in ("GET", "HEAD"):
        if kind != "item":
            return Response(status_code=405, headers={"Allow": "OPTIONS, PROPFIND, REPORT"})
        return get_item(ctx, parts, method == "HEAD")
    try:
        root = X.parse(body)
    except X.XmlError:
        return _refused(400)
    if method == "PROPFIND":
        return propfind(ctx, path, kind, parts, root, depth)
    if method == LOOKS:
        return proppatch(ctx, path, parts, root)
    return report(ctx, kind, parts, root)


async def dav(request: Request, path: str = "") -> Response:
    """Every /dav/ request: the gate, the sign-in, then the read it asks for."""
    store = await asyncio.to_thread(cs.load)
    refused = await asyncio.to_thread(_gate, request, store)
    if refused is not None:
        return refused
    method = request.method.upper()
    if method == "OPTIONS":
        return _options(store)
    person, refused = await asyncio.to_thread(_sign_in, request)
    if person is None:
        return refused or Response(status_code=401, headers={"WWW-Authenticate": REALM})
    if method not in READS and method not in CHANGES and method not in (LOOKS, "POST"):
        return _refused(403, X.DAV, "need-privileges")
    depth = (request.headers.get("depth") or "0").strip().lower()
    if method in ("PROPFIND", "REPORT") and depth not in ("0", "1"):
        return _refused(403, X.DAV, "propfind-finite-depth")
    books = carddav.is_books("/" + path)
    if (books and not contacts_store.contacts_on(store)) or (
        path.startswith("dav/calendars") and not cs.phones_on(store)
    ):
        return Response(status_code=404)
    body = await _body(request)
    if body is None:
        ns = X.CARDDAV if books else X.CALDAV
        return _refused(413, ns, "max-resource-size") if method == "PUT" else Response(status_code=413)
    if books:
        return await asyncio.to_thread(carddav.answer, request, _who(person), person, method, "/" + path, body, depth)
    ctx = await asyncio.to_thread(_ctx, request, person, store)
    return await asyncio.to_thread(_answer, ctx, method, "/" + path, body, depth)


@router.api_route("/.well-known/caldav", methods=[*READS, *WRITES])
async def well_known(request: Request) -> Response:
    """Where a phone looks first (RFC 6764): the calendars are at /dav/."""
    store = await asyncio.to_thread(cs.load)
    refused = await asyncio.to_thread(open_to, request, cs.phones_on(store))
    return refused or Response(status_code=301, headers={"Location": ROOT})


@router.api_route("/.well-known/carddav", methods=[*READS, *WRITES])
async def well_known_contacts(request: Request) -> Response:
    """Where a phone or a computer looks for contacts first (RFC 6764): they are at /dav/ too."""
    store = await asyncio.to_thread(cs.load)
    refused = await asyncio.to_thread(open_to, request, contacts_store.contacts_on(store))
    return refused or Response(status_code=301, headers={"Location": ROOT})


@router.api_route("/dav", methods=[*READS, *WRITES])
async def dav_root(request: Request) -> Response:
    return await dav(request, "dav")


@router.api_route("/dav/{path:path}", methods=[*READS, *WRITES])
async def dav_path(request: Request, path: str) -> Response:
    return await dav(request, "dav/" + path)
