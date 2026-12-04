# ADR 0016: Console share links that expire

- **Status:** Accepted, built (3 Dec 2026, with the owner's answers below; not yet tried on a real machine)
- **Date:** 2026-12-03
- **Decides:** how a person can let someone else see (or use) one machine's screen for a while,
  without an account, and what keeps that link from being more than that

## Problem

Helping a relative with a machine on the NAS ("look at this error"), or letting a child use a
game machine's screen, needs a Kiboto account with `vms:*` today. The console opens with a
single-use ticket (`zct_`, 60 seconds, held in memory) that only an admin's session can ask for
(`api/vms.py:1046-1075`); the main API refuses `zct_` tokens (`auth.py:92`). That is the right
base, but there is no way to hand someone a link that works for an hour and then stops.

## What others do

- **Guacamole:** sharing profiles: a link to a running connection, read-only or full, valid while
  the owner stays connected.
- **VMware / oVirt:** short-lived console tickets for signed-in users only.
- **Proxmox, Unraid, Synology VMM:** no share links.

## Proposed design

### What a link is

A row in a new table `console_shares` (in the accounts database, beside API tokens):

`id`, `vm_id`, `token_hash` (SHA-256 of the token; the token itself is shown once), `mode`
(`view` or `control`), `created_by`, `created_at`, `expires_at` (1 hour by default; at most
24 hours), `max_devices` (1 by default: the first browser that opens it keeps it), `pin_hash`
(optional 6-digit PIN), `revoked_at`, `opened_at`, `last_seen_at`, `opens`.

The token is 32 random bytes with its own prefix, `zcs_`, which `get_current_session` refuses like
`zct_` and `zpt_` (`auth.py:92-96`): it opens one machine's screen and nothing else.

### How it opens

1. The link is `https://<nas>/console-share/#zcs_…`: the token is in the **fragment**, which
   browsers never send to the server, put in logs or pass on in `Referer`.
2. The page (a small page of its own, not the desktop) posts the token, and the PIN when there is
   one, to `POST /api/console-share/open`. Kiboto checks it (hash, not revoked, not expired, device
   limit) and answers with a cookie `kiboto_cshare` (`Path=/api/console-share`, HttpOnly, Secure,
   SameSite=Strict, ending with the link) bound to this browser, then clears the fragment.
3. For each screen connection the page asks `POST /api/console-share/ticket` and gets a normal
   single-use `zct_` ticket marked with the share's id and mode. The WebSocket proxy
   (`api/vms.py:1153`) accepts it as today.
4. The proxy re-checks the share every 30 seconds and closes the connection the moment it expires
   or is revoked.

### View only means view only

`view` is enforced in the proxy, not by noVNC's own view-only flag: after the RFB handshake the
proxy (`services/console_proxy.py`) reads the browser's messages and passes on only screen
requests (SetPixelFormat, SetEncodings, FramebufferUpdateRequest); key, pointer, clipboard and
QEMU's extended messages are dropped. `control` passes keys and pointer; clipboard from the guest
to the viewer only in `control`. The serial console is never shared (it is often a root shell),
and the shared page has no power, snapshot, ISO or settings buttons.

### Revoking, and the record

- The machine's console menu → **Share screen…**: mode, how long, PIN, and the link to copy.
  Below it, the live links: who made them, until when, opened or not, from which address, and
  **Stop sharing** (revokes; open connections close within a second through the live
  connection list).
- Every create, open (with address and browser), refusal (wrong PIN, second device) and revoke is
  written to the security log (`users_db.log_security_event`). The maker gets a notification at the
  first open.
- Deleting a machine, or its console being unavailable, revokes its links.

### Where it can be opened from

On the home network and the tailnet only, as the rest of Kiboto. A later step could publish
`/console-share` through Funnel on its own path, like the family portal (ADR 0007): not part of
this design without a separate decision.

### APIs (new)

`POST /api/vms/{id}/console-shares` `{mode, hours, pin}` (needs `vms:manage` or `vms:console`),
`GET /api/vms/{id}/console-shares`, `DELETE /api/vms/{id}/console-shares/{share}`,
`POST /api/console-share/open`, `POST /api/console-share/ticket`.

## Safety and privacy

- Off by default: a setting "Allow console share links" (Security) must be on, confirmed; while on,
  the Security advisor lists live links.
- A link gives one machine's screen, one browser, for a limited time; never the host, never
  another machine, never an API session. Guessing is limited per address (`ip_block`).
- The share page warns the maker that the viewer sees whatever is on that screen (a signed-in
  desktop, an open password manager).
- No root work at all; nothing touches the pools or wakes drives.

## Editions

Same on Kiboto OS and Companion.

## Effort

**M** (table, routes and cookie S; proxy filter and live revocation M; page and UI S).

## Risks

- The RFB filter must parse messages exactly; a mistake could let input through or break the
  screen. Mitigation: a small parser with tests per message type, and `view` falls back to closing
  the connection on anything it does not know.
- A link sent to the wrong person. Mitigation: one device, short life, optional PIN, the first-open
  notification and Stop sharing.

## What to test on a VM

- Make a view link; open it in a private window: the screen shows; typing and clicking do nothing
  in the guest (check inside the guest).
- A second browser with the same link is refused and logged.
- Revoke while open: the screen closes within a second; expiry does the same.
- The token never appears in Kiboto's access log or in a request's `Referer`.
- `zcs_` sent as a bearer token to `/api/vms` is refused.

## Owner's answers (3 Dec 2026)

1. A link lives 24 hours at most.
2. A `control` link needs the maker's password again.
3. Not from outside the home network now.

## As built

- `services/console_shares.py` (the `console_shares` table, created on first use in the accounts
  database; the setting in `console_shares.json`), `services/rfb_filter.py` (the viewer's half of
  the RFB stream), `api/console_share.py` (the routes above, plus `GET`/`PUT
  /api/console-share/settings`; the page's own routes are `POST /console-share/open` and `POST
  /console-share/ticket`, outside `/api`, so the link's cookie reaches nothing else), the page
  `frontend/console-share/index.html`, and **Share screen** in the console window.
- Lengths offered: 15 minutes, 1, 4 and 24 hours. A PIN is 6 digits; ten wrong PINs stop the link.
- The control password is checked with its own lockout per account. Directory (LDAP) accounts,
  which have no local password, can make view links only.
- The proxy also rewrites the viewer's ClientInit to shared, so a viewer can't push the machine's
  owner off the screen, and never starts a stopped machine for a link. Clipboard in `control`: the
  viewer may ask for the machine's text (extended clipboard request), never send its own.
- "Opened from" shows the browser and system named by the viewer's browser, else its address. The
  Security advisor does not list live links yet; `GET /api/console-share/settings` counts them.
