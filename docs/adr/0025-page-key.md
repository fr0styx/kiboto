# ADR 0025: The sign-in cookie alone is not enough; Kiboto's own page also sends a page key

- **Status:** Accepted. Step 1 built (5 Dec 2026): changes (/api writes) and WebSockets. Step 2
  (reads, downloads, live streams, media) is designed below and not built yet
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
  account's desktop settings, uploads by XHR, the AI chat stream, the lock screen) add it through
  `pageHeaders()`.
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

### Step 2 (designed, not built): reads, downloads, live streams and media

The browser fetches some URLs by itself, without page script: `<img>`, `<video>`, `<a download>`,
`EventSource`. It can't add a header to those. About 140 places in the page build such URLs. The
plan:

- **Signed URLs.** The page adds `kv=<expiry>.<mac>` to each such URL, where `mac` is an HMAC of the
  path and expiry under the page key (the page holds the key, so it signs on its own without a round
  trip). The server works the page key out from the cookie's session and checks the mac and the
  expiry (a few minutes for API reads, hours for a video being watched). A program at another port
  never sees these URLs: they are requests to Kiboto, and Kiboto's pages send other origins their
  origin only, never a path or query (`Referrer-Policy: strict-origin-when-cross-origin`).
- **Reads by fetch** already carry the header (step 1 added it to every `api.js` call). Step 2 then
  refuses a keyed cookie on every `/api` GET without either the header or a valid `kv`.
- **Live streams (SSE)** move to the single-use ticket the WebSockets already use, or a signed URL.
- **Share pages that use the person's own session** (opening a shared item while signed in) get the
  same signed URLs.
- One helper in `api.js` builds every such URL, with a ratchet test that counts raw `/api/` URLs in
  `src=` and `href=` so new ones can't be added without it.

## Consequences

- A program at another port that receives the cookie can no longer change anything, open a
  terminal or a console. Until step 2 it can still read what the person can read through `/api`
  GET calls and download their files; that is the next step.
- After the update, pages signed in before it keep working; a new sign-in gets a key.
- A page whose storage was cleared while the cookie stayed (site data partly cleared, some private
  modes) asks the person to sign in again on its first change.
- Scripts that drive Kiboto with the browser's cookie (rather than an API token) must send the page
  key, or move to an API token, which is what tokens are for.
- An injected script on Kiboto's own page (XSS) can read the key; it could already act through the
  page. The key guards against other origins, not against Kiboto's own page.

## As built (step 1)

`backend/page_key.py` (the key and the rules), `backend/users_db.py` (keyed tokens),
`backend/auth.py` (the check in the auth middleware), `backend/api/auth.py` (the key in sign-in
answers), `backend/api/oidc.py` (the fragment), `backend/api/docker.py` and `backend/api/vms.py`
(WebSockets), `frontend/src/api.js` (keeping and sending it), the raw calls in the page, and the
container terminal's ticket. Tests: `tests/test_appsvm1_page_key.py`,
`frontend/src/__tests__/api_page_key.test.js`. Other tests treat the key as sent unless marked
`real_page_key`.
