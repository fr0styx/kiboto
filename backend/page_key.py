"""The page key: a second secret, held only by Kiboto's own page, that a sign-in cookie needs (ADR 0025).

Browsers send cookies to every port of an address, so a program at another port of the same
address (an app the household runs, say) receives Kiboto's session cookie with each request the
person's browser makes to it, and could send that cookie back to Kiboto from its own server, with
any header it likes. The cookie alone must therefore not be enough.

Every session made since this change has a token that starts with PREFIX, and with it a page key:
an HMAC of the token under Kiboto's secret key. The sign-in answer hands the key to the page, which
keeps it in its own storage (another port is another origin and can't read it) and sends it in the
HEADER with every call. A program that holds only the cookie can't work the key out.

It is checked wherever the session token alone would let a program in:

- every /api call that changes something (POST, PUT, PATCH, DELETE), apart from signing out,
  however the session token arrives: as the cookie or in an Authorization header. A program that
  copied the cookie can put the same token in a header, so the header is no way around the key;
- WebSockets: a keyed session's cookie opens none; Kiboto's pages open them with a single-use
  ticket asked for with the key (asking for a ticket is a change, so it needs the key too);
- every other /api call (reads, file downloads, live streams, pictures and films), which needs the
  key in the HEADER or a signed address: the browser loads some addresses by itself (a picture's
  src, a film, a download link, an EventSource), without page script and so without a header. For
  those the page adds URL_PARAM=<expiry>.<mac> to the address, the mac an HMAC of the address under
  the page key, so it signs without asking the server. Such an address opens only that address
  (path and query), only for reads, only for this session and only until it expires. A program at
  another port never sees it: Kiboto's pages send other origins their origin only.

API tokens (zat_), tickets, the LCD screen's internal token and outsider pages (share links, the
family portal) carry their own credential and are not touched: only a session token starts with PREFIX.
A session made before the change has no key and keeps working, by its cookie or in a header, until
it ends (30 days at most)."""

import hashlib
import hmac
import secrets
import time

from backend import config

PREFIX = "zks_"
HEADER = "X-Kiboto-Page"
REFUSED = "page_key_missing"
REFUSED_HEADER = "X-Kiboto-Page-Refused"
_LABEL = b"kiboto-page-key:"
_WRITES = ("POST", "PUT", "PATCH", "DELETE")
# signing out stays possible for a page that lost its key (all it can do is end the session)
_ANY_PAGE = {"/api/auth/logout", "/api/v1/auth/logout"}


def new_token() -> str:
    """A new session token; sessions made with it need the page key beside their cookie."""
    return PREFIX + secrets.token_urlsafe(32)


def keyed(token: str) -> bool:
    return bool(token) and token.startswith(PREFIX)


def for_session(token: str) -> str:
    """The page key of a session ("" for one made before page keys)."""
    if not keyed(token):
        return ""
    return hmac.new(config.SECRET_KEY.encode("utf-8"), _LABEL + token.encode("utf-8"), hashlib.sha256).hexdigest()


def holds(token: str, given: str) -> bool:
    """Whether `given` is this session's page key (always true for a session without one)."""
    want = for_session(token)
    return not want or hmac.compare_digest(want, (given or "").strip())


def write_refused(method: str, path: str, token: str, headers) -> bool:
    """An /api write made with a keyed session's token (cookie or header) but without its page key."""
    if not keyed(token) or method.upper() not in _WRITES or path in _ANY_PAGE:
        return False
    return not holds(token, headers.get(HEADER, ""))


def read_refused(method: str, path: str, query: str, token: str, headers) -> bool:
    """Any other /api call made with a keyed session's token without its page key in the header
    and without a valid signed address (`query` is the raw query string)."""
    if not keyed(token) or method.upper() in _WRITES:
        return False
    given = headers.get(HEADER, "")
    if given and holds(token, given):
        return False
    return not url_signed(token, path, query)


# --- signed addresses (ADR 0025 step 2) ---------------------------------------------------------
URL_PARAM = "kv"
_URL_LABEL = "kv1"
URL_SECS = 12 * 3600  # what the server signs for (a film's pieces in its playlist)
URL_MAX_SECS = 25 * 3600  # the page signs up to the next half day (12-24 h); an hour more for a clock a little off
_MAC_LEN = 32


def _split_query(query: str) -> tuple[str, str]:
    """(the raw query without the signature, the signature's value)."""
    keep, mark = [], ""
    for part in (query or "").split("&"):
        if part.startswith(URL_PARAM + "="):
            mark = part[len(URL_PARAM) + 1 :]
        elif part:
            keep.append(part)
    return "&".join(keep), mark


def url_mac(key: str, expires: int, target: str) -> str:
    """The mac of an address (decoded path, then ? and the raw query when there is one)."""
    msg = f"{_URL_LABEL}\n{expires}\n{target}".encode()
    return hmac.new(key.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:_MAC_LEN]


def url_signed(token: str, path: str, query: str, now: float | None = None) -> bool:
    """Whether the address carries a valid signature of this session's page key."""
    key = for_session(token)
    rest, mark = _split_query(query)
    expires, _, mac = mark.partition(".")
    if not key or not expires.isdigit() or len(mac) != _MAC_LEN:
        return False
    at = time.time() if now is None else now
    if not at < int(expires) <= at + URL_MAX_SECS:
        return False
    target = path + ("?" + rest if rest else "")
    return hmac.compare_digest(url_mac(key, int(expires), target), mac)


def signed_secs_left(token: str, path: str, query: str, now: float | None = None) -> int | None:
    """Seconds until a signed address's signature runs out; None when the address carries no valid one."""
    if f"{URL_PARAM}=" not in (query or ""):  # most calls: no hmac to work out
        return None
    at = time.time() if now is None else now
    if not url_signed(token, path, query, now=at):
        return None
    return max(0, int(_split_query(query)[1].partition(".")[0]) - int(at))


_CACHE_AGES = ("max-age", "s-maxage")
_CACHE_REPLACED = (*_CACHE_AGES, "immutable", "public", "private")


def cache_for_signed(value: str, secs: int) -> str:
    """A signed answer's Cache-Control, kept no longer than its signature lives (PK-1): the browser
    must not show a picture or a file from its cache once the address no longer opens it. An answer
    that may not be kept (no-store, no-cache) stays as it is; "immutable" and "public" go. One that
    said nothing is checked with the server each time, so no browser guesses a lifetime of its own."""
    parts = [p.strip() for p in (value or "").split(",") if p.strip()]
    if not parts:
        return "private, no-cache"
    names = {p.partition("=")[0].strip().lower() for p in parts}
    if names & {"no-store", "no-cache"}:
        return value
    ages = [
        int(v.strip())
        for p in parts
        for k, _, v in [p.partition("=")]
        if k.strip().lower() in _CACHE_AGES and v.strip().isdigit()
    ]
    keep = [p for p in parts if p.partition("=")[0].strip().lower() not in _CACHE_REPLACED]
    return ", ".join(["private", f"max-age={min([max(0, secs), *ages])}", *keep])


def signature(token: str, target: str, now: float | None = None) -> str:
    """URL_PARAM's value for an address the server itself hands a keyed session's page ("" for
    other sessions): the pieces of a film's playlist, which the browser asks for by itself."""
    key = for_session(token)
    if not key:
        return ""
    expires = int((time.time() if now is None else now) + URL_SECS)
    return f"{expires}.{url_mac(key, expires, target)}"


def websocket_refused(token: str, from_cookie: bool) -> bool:
    """A WebSocket opened by a keyed session's cookie: Kiboto's pages use a ticket instead."""
    return from_cookie and keyed(token)
