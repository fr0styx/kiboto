"""Phones and computers sync contacts at /dav/addressbooks/ (CardDAV, RFC 6352; mkt-c), beside the calendars.

    /.well-known/carddav                            -> /dav/ (RFC 6764)
    /dav/principals/<account id>/                   names addressbook-home-set too (backend/api/caldav.py)
    /dav/addressbooks/<account id>/                 their address book home
    /dav/addressbooks/<account id>/contacts/        My contacts: theirs alone
    /dav/addressbooks/<account id>/household/       Household: shared at home, kids look only
    /dav/addressbooks/<account id>/<book>/<name>    one contact (GET, HEAD, PUT, DELETE)

Read: PROPFIND (Depth 0 or 1), REPORT (addressbook-multiget, addressbook-query, sync-collection), GET
and HEAD. Write: PUT and DELETE of one contact in a book the person may change, with If-Match and
If-None-Match. Every other write answers 403.

Everything before a request reaches here is Calendar's /dav/ (backend/api/caldav.py): the household
switch (here "Let phones sync contacts": off, every address here answers 404), HTTPS only, only from
the home network and Tailscale, and a phone password per phone (never the account password), with
wrong tries counted per address. A contact is kept as the exact vCard a client sent
(services/contacts_store.py, services/vcard.py), so 3.0 and 4.0 cards and every property one client
wrote come back unchanged to the others. The text of contacts is never logged.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from typing import Any

from fastapi import Request
from fastapi.responses import Response

from backend.services import caldav_xml as X
from backend.services import calendar_store as cs
from backend.services import contacts_store as ct
from backend.services import ical, vcard
from backend.services.calendar_store import Who

HOME = "/dav/addressbooks/"
XML_TYPE = 'application/xml; charset="utf-8"'
CARD_TYPE = "text/vcard; charset=utf-8"
CARD_TYPES = ("text/vcard", "text/x-vcard")
MAX_HREFS = 500
MAX_RESULTS = 1000
Props = dict[tuple[str, str], Callable[[], str]]

READ = X.prop(X.DAV, "privilege", X.prop(X.DAV, "read")) + X.prop(
    X.DAV, "privilege", X.prop(X.DAV, "read-current-user-privilege-set")
)
READ_WRITE = READ + "".join(
    X.prop(X.DAV, "privilege", X.prop(X.DAV, p)) for p in ("write", "write-content", "bind", "unbind")
)
REPORTS = "".join(
    X.prop(X.DAV, "supported-report", X.prop(X.DAV, "report", X.prop(ns, name)))
    for ns, name in ((X.CARDDAV, "addressbook-multiget"), (X.CARDDAV, "addressbook-query"), (X.DAV, "sync-collection"))
)
ADDRESS_DATA = "".join(f'<card:address-data-type content-type="text/vcard" version="{v}"/>' for v in ("3.0", "4.0"))


def is_books(path: str) -> bool:
    return path.rstrip("/") + "/" == HOME or path.startswith(HOME)


class Ctx:
    """One request: the person, their language and name."""

    def __init__(self, request: Request, who: Who, lang: str, me: str) -> None:
        self.request, self.who, self.lang, self.me = request, who, lang, me

    @property
    def principal(self) -> str:
        return f"/dav/principals/{self.who.uid}/"

    @property
    def home(self) -> str:
        return f"{HOME}{self.who.uid}/"

    def book_path(self, book: str) -> str:
        return f"{self.home}{book}/"

    def card_path(self, book: str, name: str) -> str:
        return self.book_path(book) + urllib.parse.quote(name, safe="@:+,;=-._~!$&'()*")

    def book_name(self, book: str) -> str:
        from backend import i18n

        if book == ct.HOUSEHOLD:
            return i18n.t("calx.household_book", "Household", lang=self.lang)
        return i18n.t("calx.my_contacts", "My contacts", lang=self.lang)


def _xml(body: bytes, status: int = 207) -> Response:
    return Response(body, status_code=status, media_type=XML_TYPE)


def _refused(status: int, ns: str = "", name: str = "", said: tuple[str, str] = ("", ""), lang: str = "en") -> Response:
    if not name:
        return Response(status_code=status)
    message = ""
    if said[1]:
        from backend import i18n

        message = i18n.t(said[0], said[1], lang=lang)
    return _xml(X.error(ns, name, message), status)


def _valid_name(name: str) -> bool:
    return 0 < len(name) <= 255 and name not in (".", "..") and not any(ord(c) < 32 or c in "/\\" for c in name)


def where(ctx: Ctx, path: str) -> tuple[str, str, str] | None:
    """What a path names: ("home"|"book"|"card", book, card name), or None. A card is named whether
    or not it exists yet (PUT makes it)."""
    parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
    if parts[:2] != ["dav", "addressbooks"] or len(parts) < 3 or parts[2] != ctx.who.uid:
        return None
    if ctx.who.kind == "guest":
        return None
    if len(parts) == 3:
        return "home", "", ""
    if parts[3] not in ct.BOOKS:
        return None
    if len(parts) == 4:
        return "book", parts[3], ""
    if len(parts) == 5 and _valid_name(parts[4]):
        return "card", parts[3], parts[4]
    return None


# --- properties ----------------------------------------------------------------------------------


def _props(ctx: Ctx, kind: str, book: str, row: dict[str, Any] | None = None) -> Props:
    """The properties a resource has, each worked out only when asked for."""
    rights = READ_WRITE if book and ct.can_change(ctx.who, book) else READ
    props: Props = {
        (X.DAV, "current-user-principal"): lambda: X.href(ctx.principal),
        (X.DAV, "current-user-privilege-set"): lambda: rights,
        (X.DAV, "owner"): lambda: X.href(ctx.principal),
    }
    key = ct.key_of(ctx.who, book) or ""
    if kind == "home":
        props[(X.DAV, "resourcetype")] = lambda: X.prop(X.DAV, "collection")
        props[(X.DAV, "displayname")] = lambda: X.text(ctx.me)
    elif kind == "book":
        props[(X.DAV, "resourcetype")] = lambda: X.prop(X.DAV, "collection") + X.prop(X.CARDDAV, "addressbook")
        props[(X.DAV, "displayname")] = lambda: X.text(ctx.book_name(book))
        props[(X.CS, "getctag")] = lambda: X.text(ct.ctag(key))
        props[(X.DAV, "sync-token")] = lambda: X.text(ct.sync_token())
        props[(X.DAV, "supported-report-set")] = lambda: REPORTS
        props[(X.CARDDAV, "supported-address-data")] = lambda: ADDRESS_DATA
        props[(X.CARDDAV, "max-resource-size")] = lambda: str(vcard.MAX_BYTES)
    elif kind == "card" and row:
        props[(X.DAV, "resourcetype")] = lambda: ""
        props[(X.DAV, "getetag")] = lambda: X.text(row["etag"])
        props[(X.DAV, "getcontenttype")] = lambda: CARD_TYPE
        # carriage returns as character references, so an XML reader keeps the card's CRLF line ends
        props[(X.CARDDAV, "address-data")] = lambda: X.text(_text_of(key, row)).replace("\r", "&#13;")
    return props


def _text_of(key: str, row: dict[str, Any]) -> str:
    if "text" in row:
        return str(row["text"])
    found = ct.card(key, row["name"])
    return str(found["text"]) if found else ""


ALLPROP_SKIP = {(X.CARDDAV, "address-data")}


def _propstat(path: str, props: Props, wanted: list[tuple[str, str]] | None, names_only: bool = False) -> str:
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
    if root is None or root.find(X.DAV, "allprop") is not None:
        return None, False
    if root.find(X.DAV, "propname") is not None:
        return None, True
    prop = root.find(X.DAV, "prop")
    return ([(c.ns, c.name) for c in prop.children] if prop else []), False


def _wants_text(wanted: list[tuple[str, str]] | None) -> bool:
    return wanted is not None and (X.CARDDAV, "address-data") in wanted


def _rows(ctx: Ctx, book: str, wanted: list[tuple[str, str]] | None, names: list[str] | None = None) -> list[dict]:
    key = ct.key_of(ctx.who, book) or ""
    if _wants_text(wanted):
        return ct.cards(key, names)
    rows = ct.listing(key)
    return rows if names is None else [r for r in rows if r["name"] in set(names)]


def _card_answers(ctx: Ctx, book: str, rows: list[dict], wanted: list[tuple[str, str]] | None) -> list[str]:
    return [_propstat(ctx.card_path(book, r["name"]), _props(ctx, "card", book, r), wanted) for r in rows]


def propfind(ctx: Ctx, path: str, kind: str, book: str, name: str, root: X.Node | None, depth: str) -> Response:
    wanted, names_only = _wanted(root)
    if kind == "card":
        rows = _rows(ctx, book, wanted, [name])
        if not rows:
            return Response(status_code=404)
        return _xml(X.multistatus([_propstat(ctx.card_path(book, name), _props(ctx, "card", book, rows[0]), wanted)]))
    own = ctx.home if kind == "home" else ctx.book_path(book)
    answers = [_propstat(own, _props(ctx, kind, book), wanted, names_only)]
    if depth == "1" and kind == "home":
        for b in ct.BOOKS:
            answers.append(_propstat(ctx.book_path(b), _props(ctx, "book", b), wanted, names_only))
    elif depth == "1":
        for r in _rows(ctx, book, wanted):
            answers.append(_propstat(ctx.card_path(book, r["name"]), _props(ctx, "card", book, r), wanted, names_only))
    return _xml(X.multistatus(answers))


# --- reports -------------------------------------------------------------------------------------


def multiget(ctx: Ctx, root: X.Node) -> Response:
    wanted, _ = _wanted(root)
    hrefs = [h.text.strip() for h in root.all(X.DAV, "href")]
    if len(hrefs) > MAX_HREFS:
        return _refused(403, X.DAV, "number-of-matches-within-limits")
    answers = []
    for raw in hrefs:
        path = urllib.parse.urlsplit(raw).path
        found = where(ctx, path)
        rows = _rows(ctx, found[1], wanted, [found[2]]) if found and found[0] == "card" else []
        if found and rows:
            answers.append(_propstat(path, _props(ctx, "card", found[1], rows[0]), wanted))
        else:
            answers.append(X.gone(path))
    return _xml(X.multistatus(answers))


COLLATIONS = ("i;unicode-casemap", "i;ascii-casemap", "i;octet")


def _text_match(node: X.Node, values: list[str]) -> bool | None:
    """Whether any value matches a text-match (RFC 6352 §10.5.4); None for an unknown collation."""
    collation = node.attrs.get("collation", "i;unicode-casemap")
    if collation not in COLLATIONS:
        return None
    how = node.attrs.get("match-type", "contains")
    want = node.text
    if collation != "i;octet":
        want = want.casefold()
        values = [v.casefold() for v in values]
    tests = {
        "equals": lambda v: v == want,
        "starts-with": lambda v: v.startswith(want),
        "ends-with": lambda v: v.endswith(want),
    }
    hit = any(tests.get(how, lambda v: want in v)(v) for v in values)
    return hit != (node.attrs.get("negate-condition", "no") == "yes")


def _prop_filter(node: X.Node, card: vcard.Card) -> bool | None:
    props = card.props_named(node.attrs.get("name", ""))
    if node.find(X.CARDDAV, "is-not-defined") is not None:
        return not props
    if not props:
        return False
    tests: list[bool | None] = []
    for match in node.all(X.CARDDAV, "text-match"):
        tests.append(_text_match(match, [ical.unescape(p.value) for p in props]))
    for param in node.all(X.CARDDAV, "param-filter"):
        values = [v for p in props for v in p.param_values(param.attrs.get("name", ""))]
        if param.find(X.CARDDAV, "is-not-defined") is not None:
            tests.append(not values)
        else:
            inner = param.find(X.CARDDAV, "text-match")
            tests.append(bool(values) if inner is None else _text_match(inner, values))
    if any(t is None for t in tests):
        return None
    if not tests:
        return True
    return all(tests) if node.attrs.get("test", "anyof") == "allof" else any(tests)


def _matches(top: X.Node | None, card: vcard.Card) -> bool | None:
    filters = top.all(X.CARDDAV, "prop-filter") if top is not None else []
    if not filters:
        return True
    results = [_prop_filter(f, card) for f in filters]
    if any(r is None for r in results):
        return None
    return all(results) if top is not None and top.attrs.get("test", "anyof") == "allof" else any(results)


def query(ctx: Ctx, book: str, root: X.Node) -> Response:
    """addressbook-query: the cards whose properties match the filter, at most `limit` of them (the
    rest answer 507 on the book, RFC 6352 §8.6.1)."""
    wanted, _ = _wanted(root)
    top = root.find(X.CARDDAV, "filter")
    limit_node = root.find(X.CARDDAV, "limit")
    n_node = limit_node.find(X.CARDDAV, "nresults") if limit_node is not None else None
    limit = int(n_node.text) if n_node is not None and n_node.text.strip().isdigit() else MAX_RESULTS
    key = ct.key_of(ctx.who, book) or ""
    hits = []
    for row in ct.cards(key):
        try:
            hit = _matches(top, vcard.parse(row["text"]))
        except vcard.VCardError:  # kept before a stricter check: never in a search
            continue
        if hit is None:
            return _refused(403, X.CARDDAV, "supported-collation")
        if hit:
            hits.append(row)
    answers = _card_answers(ctx, book, hits[: min(limit, MAX_RESULTS)], wanted)
    if len(hits) > min(limit, MAX_RESULTS):
        answers.append(X.gone(ctx.book_path(book), "507 Insufficient Storage"))
    return _xml(X.multistatus(answers))


def sync_collection(ctx: Ctx, book: str, root: X.Node) -> Response:
    wanted, _ = _wanted(root)
    token_node = root.find(X.DAV, "sync-token")
    token = token_node.text.strip() if token_node is not None else ""
    key = ct.key_of(ctx.who, book) or ""
    if not token:
        answers = _card_answers(ctx, book, _rows(ctx, book, wanted), wanted)
    else:
        found = ct.changes(key, token)
        if found is None:
            return _refused(403, X.DAV, "valid-sync-token")
        changed, went = found
        answers = _card_answers(ctx, book, _rows(ctx, book, wanted, changed), wanted)
        answers += [X.gone(ctx.card_path(book, n)) for n in went]
    after = X.prop(X.DAV, "sync-token", X.text(ct.sync_token()))
    return _xml(X.multistatus(answers, after))


def report(ctx: Ctx, kind: str, book: str, root: X.Node | None) -> Response:
    if root is None:
        return _refused(400)
    if root.ns == X.CARDDAV and root.name == "addressbook-multiget" and kind in ("home", "book"):
        return multiget(ctx, root)
    if kind == "book" and root.ns == X.CARDDAV and root.name == "addressbook-query":
        return query(ctx, book, root)
    if kind == "book" and root.ns == X.DAV and root.name == "sync-collection":
        return sync_collection(ctx, book, root)
    return _refused(403, X.DAV, "supported-report")


# --- one contact ---------------------------------------------------------------------------------


def get_card(ctx: Ctx, book: str, name: str, head: bool) -> Response:
    found = ct.card(ct.key_of(ctx.who, book) or "", name)
    if not found:
        return Response(status_code=404)
    tag = str(found["etag"])
    if ctx.request.headers.get("if-none-match", "").strip() in (tag, "*"):
        return Response(status_code=304, headers={"ETag": tag})
    body = str(found["text"]).encode("utf-8")
    headers = {"ETag": tag}
    if head:
        headers["Content-Length"] = str(len(body))
        return Response(status_code=200, media_type=CARD_TYPE, headers=headers)
    return Response(body, status_code=200, media_type=CARD_TYPE, headers=headers)


def change(ctx: Ctx, method: str, book: str, name: str, body: bytes) -> Response:
    """PUT makes or changes a contact; DELETE deletes it (kept 30 days, out of every client's view)."""
    if_match = ctx.request.headers.get("if-match", "").strip()
    try:
        if method == "DELETE":
            ct.delete(ctx.who, book, name, if_match)
            return Response(status_code=204)
        kind = ctx.request.headers.get("content-type", "text/vcard").split(";")[0].strip().lower()
        if kind not in CARD_TYPES:
            return _refused(415, X.CARDDAV, "supported-address-data")
        none_match = ctx.request.headers.get("if-none-match", "").strip()
        saved = ct.put(ctx.who, book, name, body, if_match, none_match)
    except ct.Refused as e:
        ns = X.DAV if e.name in ("need-privileges", "quota-not-exceeded") else X.CARDDAV
        return _refused(e.status, ns, e.name, e.said, ctx.lang)
    return Response(status_code=saved.status, headers={"ETag": saved.etag})


def answer(
    request: Request, who: Who, person: dict[str, Any], method: str, path: str, body: bytes, depth: str
) -> Response:
    """A request under /dav/addressbooks/ that /dav/ let through (switch, HTTPS, home, phone password)."""
    from backend.services import outside_page

    ctx = Ctx(request, who, outside_page.language(request.headers, person["username"]), cs.names().get(who.uid, ""))
    found = where(ctx, path)
    if found is None:
        return Response(status_code=404)
    kind, book, name = found
    if method in ("PUT", "DELETE"):
        return change(ctx, method, book, name, body) if kind == "card" else _refused(405)
    if method in ("GET", "HEAD"):
        if kind != "card":
            return Response(status_code=405, headers={"Allow": "OPTIONS, PROPFIND, REPORT"})
        return get_card(ctx, book, name, method == "HEAD")
    if method not in ("PROPFIND", "REPORT"):
        return _refused(403, X.DAV, "need-privileges")
    try:
        root = X.parse(body)
    except X.XmlError:
        return _refused(400)
    if method == "PROPFIND":
        return propfind(ctx, path, kind, book, name, root, depth)
    return report(ctx, kind, book, root)
