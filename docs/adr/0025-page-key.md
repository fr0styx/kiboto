# ADR 0025: The sign-in cookie alone is not enough; Kiboto's own page also sends a page key

- **Status:** Accepted. Step 1 built (5 Dec 2026): changes (/api writes) and WebSockets. Step 2
  built (6 Dec 2026): reads, downloads, live streams and media
- **Date:** 2026-12-05
- **Decides:** what a request made with Kiboto's session cookie must also carry, so that a program
  at another port of the same address can't act as the signed-in person

## Problem

Kiboto's web UI signs in with an HttpOnly cookie (`kiboto_session`). Browsers keep cookies per
host name, not per port: every request the person's browser makes to `http://den.local:8080` (an
app the household runs in a container) carries Kiboto's cookie from `https://den.local`. The app's
own server sees it and can send it back to Kiboto from the server side, where it can also set the
`Origin` header to anything, so the existing cross-site check (SEC-17) doesn't stop it. With the
cookie it could do anything the person may do: change settings, delete files, start a container
with the host's disk.

`SameSite` doesn't help (another port of the same host is the same site), and `__Host-` cookies are
still sent to every port. What the browser does keep apart by port is the origin: page storage
(`localStorage`, `sessionStorage`) and JavaScript memory belong to `https://den.local` alone.

## Options

| | What it is | For | Against |
| --- | --- | --- | --- |
| **A. Page key in a header** | The sign-in answer also gives the page a key; the page keeps it in its storage and sends it as `X-Kiboto-Page` with every call; the cookie alone is refused | Another port can't read the storage; works with every browser; API tokens untouched | Every way the page reaches Kiboto must carry it, including URLs the browser fetches by itself (images, video, downloads) |
| B. Bearer token in page storage | Drop the cookie; the page sends the session token itself | One credential | Undoes FE-05 (page scripts would hold the session itself); every image and download URL needs another way in |
| C. Kiboto on its own host name | Ask people to reach Kiboto at a name no app uses | No code | Can't be enforced; most homes use one address for everything |
| D. Refuse requests whose Origin isn't Kiboto's | Already done (SEC-17) | | A server, not a browser, replays the cookie and sets any header |

**Chosen: A.**

## Design

- **Keyed sessions.** Every session made since this change has a token starting `zks_`. Its page
  key is `HMAC-SHA256(secret key, "kiboto-page-key:" + token)` (`backend/page_key.py`): worked out
  again on each request, never stored. A program that holds the cookie can't work it out without
  Kiboto's secret key. A new secret key (rare: it also seals two-step secrets) makes every page sign
  in again.
- **Handing it to the page.** Every sign-in answer (password, two-step code, passkey, a passkey
  on the lock screen) includes `page_key`. Single sign-on ends with a redirect, so the key goes in
  the URL fragment (`/#kiboto-page=...`), which the browser never sends to any server; the page
  takes it and removes it from the address bar at once.
- **Keeping it.** The page keeps it in `localStorage` under its own origin, so every tab of Kiboto
  has it and a reload keeps it; signing out, or any 401, removes it. Kiboto's phone pages are the
  same page and work the same way.
- **Sending it.** `api.js` adds `X-Kiboto-Page` to every call; the few calls made without it (the
  account's desktop settings, uploads by XHR, the AI chat stream, the lock screen, the film player's
  probes and subtitles) add it through `pageHeaders()`. Addresses the browser loads by itself carry
  a signature instead (step 2).
- **The service worker** (files shared from a phone's share sheet) can't read the page's storage,
  so the page keeps a copy in this origin's cache storage, which the worker reads; another port
  can't read it either. Signing out removes it.
- **When it's missing.** A call refused with `page_key_missing` is handled like a session that ran
  out: the sign-in screen opens and a change the person made is sent again after they sign in.
- **Sessions from before the change** have no `zks_` prefix and no key. They keep working by the
  cookie (or the same token in a Bearer header) until they end (30 days at most for "keep me signed
  in"); no session is cut off by the update.

### What is checked (step 1, built)

- Every `/api` (and `/redfish`) call that changes something (POST, PUT, PATCH, DELETE) with a keyed
  session's token must carry that session's page key, or it is refused with 403 `page_key_missing`.
  It makes no difference whether the token comes as the cookie or as `Authorization: Bearer`: a
  program that received the cookie can copy its value into a header. Only the token's kind decides
  (`zks_` is a session; API tokens, tickets and the internal token have other prefixes). Signing out is the one exception, so a page that lost its key can still
  sign out (all a program could do with it is end the session).
- WebSockets: a keyed session's cookie opens no WebSocket (container terminal, VM console and serial
  console). Kiboto's pages open them with a single-use ticket (`POST /api/auth/ticket` or the
  console's own ticket), which is itself a change and needs the page key.
- The WebDAV portal's browser pages only read; writes there need a WebDAV client's own sign-in, which
  the cookie never was.

### What is not touched

- **API tokens** (`Authorization: Bearer zat_...`) and the LCD renderer's internal token: they are
  never a cookie a browser hands to other ports. A session token sent as Bearer is not one of these;
  scripts that sign in with a password and call the API send the sign-in answer's `page_key` in the
  `X-Kiboto-Page` header, as the page does.
- **Tickets** (`zst_`, console, desktop): single-use and short-lived, asked for with the key.
- **Outsider pages**: share links, the family portal, console share links and watch-together links
  carry their own credential in the link or their own cookie, never Kiboto's session.
- **Reverse-proxy single sign-on** (`Remote-User`): the proxy adds the header for every request it
  passes, so it isn't a cookie a program at another port could pass on; it keeps its Origin check.

### What is checked (step 2, built)

The browser fetches some URLs by itself, without page script: `<img>`, `<video>`, `<a download>`,
a new tab, an `<iframe>` (a PDF), a CSS background, `EventSource`. It can't add a header to those.

- **Every other `/api` call** (GET, HEAD, OPTIONS: reads, downloads, live streams, pictures, films)
  with a keyed session's token, as the cookie or as Bearer, needs the page key in the header or a
  valid signed address, or it is refused with 403 `page_key_missing` (and the
  `X-Kiboto-Page-Refused` header), the same answer a change gets. The page handles it as in step 1:
  the sign-in screen opens; a read is not sent again.
- **Signed addresses.** The page adds `kv=<expiry>.<mac>` to each such URL (`signedUrl()` in
  `frontend/src/signed-url.js`). `mac` is the first 32 hex digits of
  `HMAC-SHA256(page key, "kv1\n" + expiry + "\n" + target)`, where `target` is the decoded path,
  then `?` and the raw query without `kv` when there is one. The page holds the key, so it signs
  without a round trip (a small synchronous SHA-256, `frontend/src/sha256.js`: WebCrypto only
  answers later, and markup is built at once). The server works the page key out from the session's
  token and checks the mac and the expiry (`page_key.url_signed`). A signed address therefore opens
  only that path with that query, only for reads (a change with one is still refused), only for the
  session that signed it, and only until it expires. A program at another port never sees these
  URLs: they are requests to Kiboto, and Kiboto's pages send other origins their origin only
  (`Referrer-Policy: strict-origin-when-cross-origin`).
- **How long.** A picture, a film, a live stream or a page in a frame is signed up to the next half
  day (12 to 24 hours), so a picture keeps one address the browser can cache for that long and a
  film being watched keeps seeking (Range requests reuse the address). A download or a new tab is
  signed for ten minutes. The server refuses an expiry more than 25 hours ahead. The page reads the
  server's clock from the `Date` of its answers, so a device whose clock is off still signs
  addresses the server accepts.
- **Sign last.** An address is signed where it is handed to the browser (or by the function that
  builds a picture's address); a change after signing breaks it. `signedUrl` leaves other origins,
  non-`/api` addresses and pages without a key (a session from before, the LCD screen) alone.
- **Live streams (SSE)** are signed addresses too (the system stats, the transfers, an app's live
  log). Each reconnect of the page's own signs anew.
- **A film converted for Safari (HLS).** The browser asks for the pieces the playlist lists, by
  itself; the playlist a keyed session receives lists each piece with its own server-made signature
  (`page_key.signature`), for 12 hours.
- **The WebDAV portal's pages** (`/webdav/`) are opened by the browser itself, without the key, so a
  keyed session's cookie no longer opens them: they ask for the portal's own sign-in. WebDAV clients
  sign in as before.
- **Share pages** (share links, albums, the family portal, watch-together, console share links)
  never used the person's session: they are untouched.
- **A guard test** (`frontend/src/__tests__/page_key_urls_guard.test.js`) fails when a line puts a
  raw `/api/` address into `src=`, `href=`, a new tab, an `EventSource`, a background or an image's
  fallback without `signedUrl`, apart from the few addresses that need no session.

## Consequences

- A program at another port that receives the cookie can no longer change anything, open a
  terminal or a console, read through `/api`, download the person's files, watch their films or
  follow their live streams.
- A signed address that the person copies out of the page (Kib's "copy link") or that leaks some
  other way opens that one address, for this session, until it expires (half a day at most); the
  cookie is needed with it.
- After the update, pages signed in before it keep working; a new sign-in gets a key.
- A page whose storage was cleared while the cookie stayed (site data partly cleared, some private
  modes) asks the person to sign in again on its first change.
- Scripts that drive Kiboto with the browser's cookie or a session token (rather than an API
  token) must send the page key with every call, reads included, or move to an API token, which is
  what tokens are for.
- A page left open for more than a day shows pictures it signed earlier only from the browser's
  cache; a new view signs anew.
- An injected script on Kiboto's own page (XSS) can read the key; it could already act through the
  page. The key guards against other origins, not against Kiboto's own page.

## Kiboto's page has one address on a machine (the short address)

The key is safe from other programs because it belongs to an origin no other program can have: the
port is Kiboto's. Kiboto OS also answers at 80 and 443, so that people can type `den.local` without a
number (`backend/services/short_address.py`), and those two ports are not Kiboto's: any app may take
them, now or later. A page of Kiboto at `https://den.local` would leave its key, its service worker and
its caches there for that app's pages to read or to be hidden behind.

So nothing of Kiboto is served at the short address. `web_front.RedirectToHttps`, outside every other
layer, answers each request that came in on 80 or 443 with a 307 to the same name, path and query at
the web port: no page, no API answer, no cookie, no HSTS, `Cache-Control: no-store`; WebSockets are
closed. Which port a connection came in on is asked of the kernel (`SO_ORIGINAL_DST`), never read from
a header. So on Kiboto OS the web port is always opened by `web_front.listen`, also with built-in HTTPS
off or without a certificate (80 then redirects to `http://`, 443 is closed): uvicorn's own listener
cannot tell. If the kernel cannot say where a visitor was going (the connection's record is gone; not
seen), the page is served as at the web port. The visible `:8082` in the address bar is the price, and it is wanted. Serving the page there
"because it looks nicer" gives a household app the second half of a sign-in.
`tests/test_osaddr1_short_address.py` asks every route of the API there and fails if one answers.

## As built (step 1)

`backend/page_key.py` (the key and the rules), `backend/users_db.py` (keyed tokens),
`backend/auth.py` (the check in the auth middleware), `backend/api/auth.py` (the key in sign-in
answers), `backend/api/oidc.py` (the fragment), `backend/api/docker.py` and `backend/api/vms.py`
(WebSockets), `frontend/src/api.js` (keeping and sending it), the raw calls in the page, and the
container terminal's ticket. Tests: `tests/test_appsvm1_page_key.py`,
`frontend/src/__tests__/api_page_key.test.js`. Other tests treat the key as sent unless marked
`real_page_key`.

## As built (step 2)

`backend/page_key.py` (`read_refused`, `url_signed`, `signature`), `backend/auth.py`
(`page_key_refusal` in the auth middleware), `backend/api/files/media_player.py` (the HLS
playlist's signed pieces), `backend/api/webdav.py` (the portal), `frontend/src/signed-url.js` and
`frontend/src/sha256.js`, every place in the page that hands the browser an `/api` address, and the
service worker's read of the Phone uploads folder. Tests: `tests/test_appsvm1_page_key_reads.py`,
`frontend/src/__tests__/api_page_key_urls.test.js` (the same signature vectors on both sides),
`frontend/src/__tests__/page_key_urls_guard.test.js`. Other tests treat reads as keyed too unless
marked `real_page_key`.
