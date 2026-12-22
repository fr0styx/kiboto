# ADR 0010: Who can see, open and manage each app

- **Status:** Accepted, built. The owner's answers, 3 Dec 2026: a new app is seen by administrators
  only until it is shared with people or groups; the levels are hidden / Open / Look after
  (restart, logs, update); "Only through Kiboto's sign-in" is offered per app, off, with a warning
  about app clients; apps already connected to family sign-in keep letting the family group in,
  apps connected from now on follow the app's lists.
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

## As built (3 Dec 2026)

- **One record, one gate.** The lists live in the per-app access record that public links already
  use (`data/app_access.json`, `services/app_access_store.py`), by container name like the rest of
  that record (a stack name finds its container with the web page). "Who can open it" is the same
  list the public link's sign-in already checked (`who`: administrators / everyone with an account
  / the people and groups picked); "Who can look after it" (`look_after`: people and groups) is
  new. The gate (`services/app_gate.py`) lets in both lists; there is no second mechanism.
  Administrators and those who manage every app (`containers:manage`) count as administrators.
- **Levels** (`services/app_use.py`): hidden (default), open, look after, admin. Look after means
  restart (every container of the app; a stopped one starts), logs and the safe update as a job;
  an update that needs an administrator's password or moves a database to a new major version is
  skipped and said so. Nothing else: the Apps window and every `/api/docker/*` route keep their
  scopes.
- **Routes**, each checking the level itself and answering 404 for an app that is not theirs:
  `GET /api/apps/mine`, `POST /api/apps/{name}/restart`, `GET /api/apps/{name}/logs`,
  `POST /api/apps/{name}/update`, `GET /api/apps/{name}/update/{job_id}`. An API token counts only
  when it manages every app. The lists are set with `PUT /api/docker/apps/{name}/access`
  (`who`, `look_after`, `sign_in_only`; what is not sent stays) and written to the security log
  (`app_access.share`). Removing a person or a group takes them off every app's lists.
- **"Only through Kiboto's sign-in"** (`sign_in_only`, off for every app): offered only where
  Kiboto runs the firewall and it is on (Kiboto OS), Kiboto runs on the host's network, and the app
  has a web page and runs. Turning it on starts a gate at home for the app on a port of its own
  (47120-47199, every address of the machine), then the firewall (`services/firewall.py`) sends a
  connection to the app's web port there before Docker's own forwarding sees it (a nat chain at
  priority -101) and drops any connection that still reaches the app's published ports, from
  every network; apps in other containers still reach it. The ports seen when it was turned on are
  kept, so a stopped app is closed the moment it starts. The app keeps its address; in the private
  network Tailscale serves the gate, not the app. Turning it off opens the address first, then
  stops the gate. The page shows when the firewall is off ("not enforced") or the gate is down.
- **Pages.** The access dialog has "Who can open it" for every reach, "Who can look after it" and
  the switch with its warning. "My apps" is a window of its own (`components/my-apps.js`): the
  person's apps with Open (and "Open from anywhere" for a public link), plus Restart, Logs and
  Update for those they look after. It is put in the dock once an app is shared with someone who
  doesn't manage every app, and opening Apps sends such a person there.
- **Kiboto's own containers** (`kiboto*`, family sign-in `kiboto-id`) are never in anyone's list,
  can't be shared, and are never closed off or put in the firewall's lists.
- **Pocket ID (point 3)** (`services/family_signin.py`): apps already connected to family sign-in
  keep letting the whole family group in, so nobody is locked out: the first look of this version
  (`mark_connected_apps`, run by `reconcile()` and before any connect or sync) records them as
  "family", and reconnecting such an app keeps that. An app connected from now on is "shared": it
  gets a Pocket ID group of its own (`kiboto-app-<key>`) holding the administrators and the people
  who can open or look after it (`app_use.allowed_people`), and its client is limited to that
  group; the group follows each change of the app's sharing and every "Update people now". The
  app is found by its preset key (its container or Compose project). The family sign-in status
  says per app which way it lets people in (`lets_in`).
- **"Share with…" after an install (A8, 4 Dec 2026)** (`frontend/src/components/app-share-after.js`):
  when an install finishes, the install window offers "Share it with people or groups?" for a new
  app that only administrators can open, to someone who may change who reaches an app
  (`system:config`). "Share with people or groups…" opens the app's own "Who can reach it" dialog
  (the same `GET/PUT /api/docker/apps/{name}/access`); "Not now" leaves it admins-only. Nothing is
  shared by itself, and an app already shared, or a server without per-person apps, is not offered.
- **Header sign-in (sso-7, 22 Dec 2026):** with "Only through Kiboto's sign-in" on, an administrator
  can turn on "Tell <app> who signed in" (`headers` in the app's record, `PUT .../access`): the gate
  then tells the app who came in (`Remote-User` and the like), always drops such headers from
  visitors, and sends people to Kiboto's "Continue as" page at the app's known addresses. What it can
  and can't close is in docs/SSO.md, "Header sign-in".
- **Not built yet:** Users → a person → Apps, and the Security advisor line about shared apps that
  still publish a LAN port.

## Open questions for the owner (answered 3 Dec 2026)

1. Default for a new app: admins only (proposed) or the family group? **Admins only until shared.**
2. Is "Look after" wanted in phase 3, or Open only at first? **Yes: hidden / Open / Look after
   (restart, logs, update).**
3. Should "Only through Kiboto's sign-in" be offered, given it can break apps' own clients?
   **Offered per app, off, with a warning about app clients.**
