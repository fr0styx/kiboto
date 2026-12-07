"""The page key: a second secret, held only by Kiboto's own page, that a sign-in cookie needs (ADR 0025).

Browsers send cookies to every port of an address, so a program at another port of the same
address (an app the household runs, say) receives Kiboto's session cookie with each request the
person's browser makes to it, and could send that cookie back to Kiboto from its own server, with
any header it likes. The cookie alone must therefore not be enough.

Every session made since this change has a token that starts with PREFIX, and with it a page key:
an HMAC of the token under Kiboto's secret key. The sign-in answer hands the key to the page, which
keeps it in its own storage (another port is another origin and can't read it) and sends it in the
HEADER with every call. A program that holds only the cookie can't work the key out.

Step 1 (this module) checks it where the session token alone could change something:

- every /api call that changes something (POST, PUT, PATCH, DELETE), apart from signing out,
  however the session token arrives: as the cookie or in an Authorization header. A program that
  copied the cookie can put the same token in a header, so the header is no way around the key;
- WebSockets: a keyed session's cookie opens none; Kiboto's pages open them with a single-use
  ticket asked for with the key (asking for a ticket is a change, so it needs the key too).

Reads, file downloads, live streams (SSE) and media are the next step (see the ADR). API tokens
(zat_), tickets, the LCD screen's internal token and outsider pages (share links, the family
portal) carry their own credential and are not touched: only a session token starts with PREFIX.
A session made before the change has no key and keeps working, by its cookie or in a header, until
it ends (30 days at most)."""

import hashlib
import hmac
import secrets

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


def websocket_refused(token: str, from_cookie: bool) -> bool:
    """A WebSocket opened by a keyed session's cookie: Kiboto's pages use a ticket instead."""
    return from_cookie and keyed(token)
