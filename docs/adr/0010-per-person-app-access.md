# ADR 0010: Who can see, open and manage each app

- **Status:** Proposed (Apps phase 3, design only; nothing here is built)
- **Date:** 2026-12-03
- **Decides:** a per-app list of people and groups who may see an app, open it, or look after it,
  and where that list is enforced

## Problem

Apps are all or nothing today. The Apps window needs `containers:read` or `containers:manage`
(`api/docker.py`), which only admins and the AppOperator role have (`users_db.DEFAULT_ROLES`,
`users_db.py:71`). A family member has no list of "my apps" at all, and there is no way to say
"the kids may open Jellyfin but not Paperless", or "my partner may restart Home Assistant but not
change the other apps". Meanwhile:

- Groups exist and already give shared-folder levels (`services/people_groups.py`).
- Family sign-in runs Pocket ID, and connected apps become OIDC clients limited to the group
  `kiboto-family` (`services/family_signin.py`, `docs/FAMILY_SIGNIN.md`).
- Phase 2 builds per-app access (home / private network / public link) with Kiboto's sign-in in
  front of public links (the "gate").

## What others do

- **Synology DSM:** Application Privileges: allow or deny each user or group per app.
- **Authentik / Authelia / Cosmos Cloud:** access policies per app and group, enforced by a proxy.
- **umbrelOS, CasaOS, TrueNAS, Unraid:** one admin; every app visible to whoever reaches it.

## Proposed design

### Three levels per app

| Level | Can |
|---|---|
| **Open** | see the app in their own Apps list and open it; through the gate when it is gated |
| **Look after** | Open, plus start, stop, restart, update (safe update), read its logs |
| **Admin** | everything, as today (`containers:*`); not given per app |

"Look after" never includes editing the Compose file, changing folders, devices, ports or
access, the terminal, or anything that asks for host-level access: those stay admin-only, so a
delegated person can't turn an app into root on the machine.

### Data

`data/app_access.json`, keyed by app (the Compose project name, as the Apps window groups rows):

```json
{"jellyfin": {"open": {"groups": ["family"], "people": []},
              "look_after": {"groups": [], "people": ["partner"]}}}
```

Kept beside `groups.json`; removing a person or group removes them here too
(`people_groups.without_person`, `delete_group`), and an app removed is dropped.

**Default for a new app: admins only.** A "Share with…" step after install offers the family
group in one tap. Existing installs keep today's behaviour for admins and gain nothing for others
until shared.

### Where it is enforced

1. **Kiboto's own pages (always).** A new `GET /api/apps/mine` returns, for any signed-in person,
   only their apps: name, icon, the address to open. No container details. Actions go through
   `POST /api/apps/{app}/actions/{start|stop|restart|update}`, checked by one function
   `app_access.may(principal, app, level)`; admins pass as today.
2. **The gate (phase 2).** When an app is reached through Kiboto's sign-in in front (public link,
   tailnet HTTPS), the gate asks `may(principal, app, "open")` after sign-in and refuses others
   with a plain page. This is real enforcement.
3. **Pocket ID.** For an app connected to family sign-in, Kiboto keeps a Pocket ID group per app
   (`kiboto-app-<name>`) filled from the Open list, and limits that OIDC client to it instead of
   `kiboto-family`. The app's own sign-in then refuses people not on the list.
4. **The home network (not enforceable by Kiboto).** An app that publishes a port on the LAN is
   reachable by anyone on the LAN, whatever the list says. The access page says so in one line and
   offers **"Only through Kiboto's sign-in"**: the port is no longer published on the LAN (bound
   to the host's loopback or Kiboto's Docker network only) and the gate is the only way in. It
   warns that apps with their own clients (TV apps, phone apps, DLNA) may stop working.

### UI flow

- App inspector → **Who can use this**: two rows (Open, Look after), each a people-and-groups
  picker, and the "Only through Kiboto's sign-in" switch with its warning.
- Users → a person → **Apps**: the same, seen from the person.
- For non-admins, the desktop's Apps window becomes **My apps**: their cards (icon, name, Open;
  Start/Stop/Update when they look after it). Kids and guests see only what was shared.

## Safety and privacy

- Off by default: nothing changes for anyone until an admin shares an app.
- Changes are written to the security log (who changed whose access to which app).
- The gate logs refusals, not every visit; Kiboto does not record what people do inside an app.
- "Look after" can't reach host-level settings, so it adds no root path. On Kiboto OS the
  elevation password (`services/elevation_password.py`) still applies to any change that needs it.
- The page never claims more than it enforces (point 4).

## Editions

- **Kiboto OS and Companion alike** for points 1 to 3. "Only through Kiboto's sign-in" works for
  apps Kiboto manages; apps the host manages are shown read-only.

## Effort

**L** (access file and checks S, the `/mine` list and actions M, gate hook S once the gate
exists, Pocket ID groups M, the port switch M, UI M).

## Risks

- People read "not shared" as "can't reach". Mitigation: point 4's sentence on the page and in
  the Security advisor while any shared app still publishes a LAN port.
- Pocket ID group sync drift. Mitigation: synced on each change and on "Update people now", as
  people are today.
- Per-app actions widen the API surface. Mitigation: one check function, tests per level.

## What to test on a VM

- A kid account sees only Jellyfin in My apps; `GET /api/docker/containers` is still refused.
- A "look after" person restarts and updates one app; editing its Compose file is refused.
- Gate: a person not on the list signs in and is refused; added, they get in without signing in
  again.
- Pocket ID: an app's client refuses a family member removed from its Open list.
- "Only through Kiboto's sign-in": the LAN port is closed (a port scan from another VM), the app
  still opens through the gate.

## Open questions for the owner

1. Default for a new app: admins only (proposed) or the family group?
2. Is "Look after" wanted in phase 3, or Open only at first?
3. Should "Only through Kiboto's sign-in" be offered, given it can break apps' own clients?
