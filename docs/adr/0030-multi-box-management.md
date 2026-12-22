# ADR 0030: Several Kiboto boxes from one place ("Boxes")

- **Status:** Accepted (owner's answers of 21 Dec 2026 below). M1 built (21 Dec 2026): the
  switch, the grants with their origin checks, and the managed box's side (see *M1 as built*).
  M2 built (21 Dec 2026): the read-only Boxes window, its cache, the away alert and bell entries
  (see *M2 as built*). M3 built (21 Dec 2026): account linking and actions (see *M3 as built*).
  M4 built (21 Dec 2026): Open Box B and the top-bar box switcher (see *M4 as built*). M5 built
  (21 Dec 2026): Kiboto's update, Update all boxes, restart, shut down, Wake-on-LAN, backup now, the
  short self-test and the scrub (see *M5 as built*). M6 built (22 Dec 2026): household pairing on
  the home network or the tailnet with the ADR 0028 ceremony (see *M6 as built*). M7 built (22 Dec
  2026): a test with two real Kiboto processes and the owners' guide `docs/BOXES.md` (see *M7 as
  built*).
- **Date:** 2026-12-21
- **Decides:** how one Kiboto box shows and looks after the household's other Kiboto boxes, who
  may do what on the other box, what can never be done from another box, and the order of work

## Problem

A household with two to four Kiboto boxes (a main box, a second box that keeps a copy, a small
box at a relative's) has to open each one to see whether its drives are well, whether an update
waits or an app stopped. Today:

- RES-9 pairing (`services/fleet.py`) gives a read-only **summary** of a paired box (name,
  version, uptime, storage, off-site backup results), over the tailnet only, shown on Protect NAS
  as a place for backups, not as a view of the box.
- The sealed link of Friends' Kiboto (`services/peer_link.py`, ADR 0028, F1) carries messages
  between linked boxes with pinned box keys, sequence numbers kept on disk and a daily key. RES-9
  pairs move onto it when both boxes have its switch on and keep the grant `household`.
- **Trap in F1:** `peer_link.allowed()` answers yes to *every* need when a link has `household`.
  Any new grant would be given silently to every RES-9 pair that moved onto the link.
- High availability (`services/ha_link.py`) pairs two boxes of one household on the home network
  or the tailnet, one peer only.

Nothing lists another box's apps, machines, drives or alerts, acts on another box, or signs a
person in on another box. What others do (Dec 2026): Synology CMS (one host box, delegated
administrators), TrueNAS Connect (hosted, single sign-on across systems), Proxmox Datacenter
Manager (one API token per remote, shared by every user of the manager), Unraid Connect (cloud
dashboard; start and stop containers, VMs and the array).

## Decisions (owner, 21 Dec 2026: every recommended answer)

| # | Question | Chosen |
| --- | --- | --- |
| 1 | Which box can show and manage the others | **Any household box**; each box itself decides which boxes may manage it. |
| 2 | Whose rights a person uses on the other box | **Their own account there**, linked once by signing in on that box; they get the **lower** of their rights on both boxes. |
| 3 | How two of the household's own boxes pair | **Home network or Tailscale**, with the one-time invite and check numbers read from both screens (the ceremony of ADR 0028). |
| 4 | Does "Open Box B" count as the second sign-in step there | **Yes, if** the person finished a second step on this box in the last 12 hours; sensitive pages there still ask that box's own password. |
| 5 | Which heavy actions the managing box may do | **Kiboto updates and restart** after a confirmation, **shut down** after typing the box's name, **Update all boxes** one at a time, and **Wake**. |
| 6 | Where the other boxes' alerts go | **The Boxes window and the administrators' bell here**, plus an **away** alert after 30 minutes; each box keeps sending its own messages (no doubles). |
| 7 | How the managed box is told | **Every action in its activity log**, plus a message to its administrators for updates, restarts, shut downs, force off and when managing is allowed. |
| 8 | Which switch turns it on | **Its own switch, "Manage several boxes"**, off by default, working without Friends' Kiboto. |

## Design

### The switch

- **Manage several boxes** (Settings › Away from home), for the household, **off** by default
  and on upgrade. Administrators (`system:config`) turn it on with their own password; turning it
  off needs no password and stops everything at once.
- While both this switch and Friends' Kiboto are off, nothing is linked, answered or made:
  `peer_link.enabled()` becomes "either switch on". The 8095 listener and its firewall rule still
  follow Friends' Kiboto only (`peer_link.friends_enabled()`); household calls use the web port.
  Each link follows its own switch (`peer_link.link_on`): a household box's link works while
  either is on, a friend's box (any other link) only while Friends' Kiboto is on. Every friend
  operation (pairing, trust, renewing, unpairing, and whatever a friend's box asks for) needs
  Friends' Kiboto; this switch alone never links, asks or answers a friend's box.
- Turning it on makes the box key if there is none.
- Companion (Unraid, plain Debian) can be a console and can be managed. It tells the console
  what it can do (`manage.caps`): no OS updates and no restart or shut down of the host there.

### Trust: household boxes, never friends

- A link has an `origin`: `fleet` (RES-9), `federation` (a friend's box, ADR 0028), `household`
  (the household pairing below) and `ha` (high availability, once its pair is on the sealed
  link). `fleet`, `household` and `ha` are the household's own boxes.
- Two grants, given **only by the managed box**, per direction:
  - **`watch`**: this box shows its health, drives, storage, apps, machines, updates and alerts to
    that box;
  - **`manage`**: people linked from that box may do the actions of the operation table here.
- `allowed()` changes: `watch` and `manage` hold **only** when they are in the link's grants,
  the link's origin is a household one, and the switch is on; `manage` also not while paused.
  `household` no longer implies them, and implies only the pairing grants (`backups`,
  `sharing`). A `federation` origin can never get them: the setter refuses, and the check
  refuses even when the file says otherwise (a hand-edited file or a bug cannot make a friend a
  manager). Pairing never brings them (the pairing grants are filtered as before).
- Giving `watch` or `manage` (or ending a pause) needs a **SuperAdmin of the managed box, their
  password and a confirmation** (action `boxes.give_manage`). Taking either back, and **Pause**,
  are immediate and need `system:config` only. Pause refuses every `manage` call at once and
  keeps `watch`.
- At most 8 boxes may watch or manage one box.
- The managed box's security log: `boxes.manage_given` (also a security alert to its
  administrators), `boxes.manage_taken`, `boxes.paused`, `boxes.resumed`, `boxes.on`,
  `boxes.off`, with the other box's name and fingerprint.
- **Household calls only from home or the tailnet:** a link that has `watch` or `manage` given
  is answered only when the message comes from the home network or the tailnet; others are
  refused before the message is opened. Links without them behave exactly as before, so a pair
  that works today keeps working after the upgrade.

### Household pairing (decision 3)

From the ADR 0028 ceremony (invite as text or QR, single use, 24 h; X25519 with an HMAC proof
keyed from the invite secret; 4×3 check numbers; both confirm) with one choice at the start:
**Another box of my household** or **A friend's box**. Household needs a SuperAdmin with their
password on **both** boxes. Addresses are home network or tailnet literals (no name lookups but a
`.ts.net` name). Both screens end on *What may this box do here?* with *Show its health here* and
*Manage it from there* unticked. RES-9 pairs need no new pairing.

### Whose rights (decision 2)

- **Linking** once per person and box, started on A: B mints a single-use link request (10 min),
  A opens B's own page in a new tab (`#kb-box-link=<request>`), the person signs in on B the
  normal way and confirms with **B's password**. B keeps `{A's box id, A's user id} → B's user
  id` in `data/federation/box_accounts.json` (this machine's alone, out of settings backups).
  Kids, guests and helper sign-ins cannot be linked.
- **Every action is checked on both sides**: A checks the person holds the op's scope on A and is
  signed in as a person (no API token); B checks the link has `manage`, is not paused, the
  mapping exists, the mapped account is active and holds the op's scope now. A role change or a
  disabled account on either side counts at the next call.
- **Seeing** (`watch`) is box-level: anyone on A with `system:view` sees B's overview, without a
  linked account. The overview carries no file names, no people and no addresses but B's own
  browser addresses.

### The operation set (registered in `peer_link.OPS` on the managed box)

One op name per action; an op's arguments never change once shipped (add `.v2`, as for door
ops); every op answers within 10 s, long ones return a job id; every action carries a 16-byte
`req` id that B keeps for 15 minutes, so a retry after a timeout never runs twice.

| Op | Grant | Scope of the linked account on B | Console confirmation |
| --- | --- | --- | --- |
| `manage.caps` | known | — | — |
| `manage.overview`, `manage.alerts`, `manage.job` | watch | — | — |
| `manage.app.start` / `.stop` / `.restart` | manage | `containers:manage` | stop: plain confirm |
| `manage.app.update`, `manage.apps.check` | manage | `containers:manage` / `containers:read` | update: confirm |
| `manage.vm.start` / `.shutdown` / `.restart` / `.force_off` | manage | `vms:manage` or `system:config` | shutdown, force off: confirm |
| `manage.alert.ack` | manage | `storage:write` | — |
| `manage.update.check` / `.apply` | manage | `system:view` / `system:power` or `system:manage` | apply: confirm with the box's name |
| `manage.power.restart` / `.shutdown` | manage | `system:power` | typed box name (Kiboto OS only) |
| `manage.backup.run`, `manage.drive.smart_short`, `manage.pool.scrub` | manage | `backup:manage` / `storage:admin` | self-test, scrub: confirm |
| `manage.pass`, `manage.link_request`, `manage.linked`, `manage.unlink` | manage | the account must be active | — |

Rate limits per link on B: `watch` 30 a minute, actions 20, passes 10.

**Never in the set** (no op exists, so a console cannot ask): passwords, second steps, passkeys,
recovery codes; encryption keys, unlocking or locking pools and folders; people, roles, groups,
others' linked accounts; firewall, remote access, Headscale, SSO, web-user and door settings;
giving `watch`/`manage`; pool create, erase, delete, grow or import, drive erase or replace,
snapshot delete or rollback, shared folder delete, settings restore, factory reset; file listings
and contents; terminals and VM consoles. These are done on B's own pages. A test walks
`peer_link.OPS` and fails on any op outside the approved table.

### Open Box B (decision 4)

A calls `manage.pass`; B mints a pass (256 bits, single use, 60 s, bound to B's user, A's box and
A's person; only its hash kept, in memory). A opens `https://<B's address>/#kb-box-pass=<pass>`:
the pass is in the fragment, never in a server log, proxy or Referer. B's page removes it and
posts it to `POST /api/auth/box-pass` (10 a minute per address, home network and tailnet only).
B makes a session for the mapped account, not remembered, at most 8 hours, marked as opened from
A. The pass counts as B's second step only when A's session finished one in the last 12 hours;
every sensitive page on B asks B's own password in such a session.

### Offline boxes, waking, versions (decisions 5 and 6)

A keeps the last overview and alerts per box (`data/boxes/cache.json`, no secrets), shown greyed
with the time; actions are disabled and **never queued**. An away alert goes to A's
administrators after 30 minutes without an answer (once, and once when it is back), held after a
restart, shut down or update started from A. **Wake** sends a magic packet when B reported a
Wake-on-LAN address and both share the home network (UDP, no root). A asks `manage.caps` on each
contact and shows only what B lists; an older B shows the summary and "Update Box B to manage it
from here". **Update all boxes** goes one box at a time, the next only after the previous passed
its health gate and answers again, and stops at the first that fails.

### What the person sees

- **Boxes** window (lazy, its own words), for `system:view`, once the switch is on and a box is
  linked: box cards (mark, name, light, version, update waiting, storage, alerts), a page per box
  with Health, Apps, Machines, Updates and Alerts, row actions in a ⋯ menu, Open Box B, Link my
  account, Wake, Restart; All alerts and All updates. A box switcher chip in the top bar, added
  after first paint. Phones: cards and a sheet per box.
- **Bell**: alerts of watched boxes in the administrators' bell with the box's name, not resent
  through this box's channels.
- **On the managed box** (Settings › Away from home › *Manage several boxes*): the switch, and each
  household box with *Show its health there*, *Manage it from there* and *Pause*; later its linked
  accounts and the last 20 actions done from there.

### Data

| File | Box | In settings backups | Content |
| --- | --- | --- | --- |
| `data/boxes.json` | both | yes | the switch (later: away minutes, order, nicknames) |
| `data/federation/links.json` | both | no | grants `watch`/`manage`, `paused` |
| `data/federation/box_accounts.json` | managed | no | linked accounts |
| `data/boxes/cache.json` | console | no | last overview and alerts per box |
| memory | managed | — | passes (hash, 60 s), link requests (10 min), recent `req` ids |

A restored box is a new box (its box key is not in backups): links, grants and linked accounts
are made again.

## Security

| Threat | What holds it |
| --- | --- |
| A friend's box tries to manage | `watch`/`manage` only for household origins, checked on every call against the origin; no friend op in `manage.*`. |
| An upgraded RES-9 pair gains rights | `household` no longer implies `watch`/`manage`; they exist only when the managed box's SuperAdmin gives them. |
| Forged calls on the home network | Sealed link (keys pinned at pairing, sequence numbers on disk, ±120 s); household pairing proven with the invite secret and check numbers. |
| From the internet | Links with `watch`/`manage` answered only from the home network or the tailnet, refused before opening; `/api/auth/box-pass` likewise; rate limits. |
| A compromised console | Acts only as the people linked from it, with their rights on B, within the fixed op table (no passwords, keys, people, destructive storage, files). B logs each action and tells its administrators of heavy ones; Pause or taking `manage` back stops it at once. |
| A stolen pass | Fragment only, single use, 60 s, bound to box and person, home and tailnet only. |
| A low-rights person raising themselves | Lower of both: the scope is needed on A and on B. |
| Replay after a timeout | `req` ids kept 15 minutes. |
| Secrets in logs | Passes, requests, link keys and passwords never logged; logs carry names, ops and targets. |

No new door operation, package, container, outside service or port: every action calls functions
that already exist, and Wake-on-LAN is a UDP broadcast from the web process.

## Delivery

| Batch | What |
| --- | --- |
| M0 | This record, a feature-matrix row and a qualification row (Q107). |
| M1 | The switch; the `allowed()` change and the `watch`/`manage` grants with origin checks; household calls only from home or the tailnet; *Manage several boxes* on the managed box (give with a SuperAdmin's password, take back, pause) for RES-9 pairs on the sealed link. |
| M2 | `manage.caps`, `manage.overview`, `manage.alerts`; the Boxes window read-only (desktop and phone), the cache, the away alert, bell entries. |
| M3 | Account linking; app and machine actions, alert acknowledgement, app updates and checks, jobs, `req` ids; audit and notices on both sides. |
| M4 | Open Box B and the top-bar switcher. |
| M5 | Kiboto update, Update all boxes, restart, shut down, Wake-on-LAN, backup now, short self-test, scrub. |
| M6 | Household pairing on the home network with the ADR 0028 ceremony. |
| M7 | A two-machine trial and `docs/BOXES.md`. |

M1 to M5 work for boxes already paired with RES-9 (tailnet); M6 adds new pairs on the home
network once the friends' pairing ceremony exists.

## M1 as built

- `peer_link`: `friends_enabled()` (Friends' Kiboto, `data/federation.json`) and
  `boxes_enabled()` (Manage several boxes, `data/boxes.json`); `enabled()` is either. The 8095
  listener, its firewall rule and `/api/federation`'s `enabled` follow Friends' Kiboto alone.
  `PAIR_GRANTS` (`backups`, `sharing`) is all `household` implies; `BOX_GRANTS` (`watch`,
  `manage`) hold only through `box_grants()`: a household origin, the grant in the file, the
  switch on, and for `manage` not paused. `set_box_grants()` refuses a link that is not the
  household's (`not_household`), more than `MAX_MANAGERS` (8) boxes (`too_many`), and giving while
  the switch is off (`off`). Pairing still filters grants to `GRANTS`, so neither comes with a
  pairing. `answered_from_anywhere()` is False for a household link given either.
- `services/boxes.py`: the switch (on makes the box key), `status()` (household links only, no
  key or address), `set_grants()` with the security log lines named above, `widens()` (what needs
  a SuperAdmin), `from_home_or_tailnet()` (the tailnet through the mesh, or `firewall.is_home`).
- Routes: `GET /api/boxes/managers` (`system:config`, with `can_give`), `POST /api/boxes/switch`
  (on: the administrator's own password, 409 `admin_password_needed` until it comes; off: at
  once), `POST /api/boxes/managers/{id}` (giving or resuming: a SuperAdmin signed in as a person,
  their password, then confirmation `boxes.give_manage`; taking back and Pause: at once). POST,
  not PUT, so the page's own-password dialog (`admin-password.js`) sends them again.
- `POST /api/fleet/peer/call` refuses a household link given `watch` or `manage` from outside
  the home network and the tailnet (`fed_outside`) before the message is opened; other links are
  answered as before, so existing pairs (a Companion in a Docker bridge network included) keep
  working after the upgrade.
- `boxes.manage_given` is a security alert (`security_alerts.ALERT_EVENTS`), so the
  administrators hear of it through their channels in the household's language.
- Settings › Away from home: the card *Manage several boxes* (`components/boxes-manage.js`, its
  own words in the locale part `boxes`, its own sheet `boxes-lazy.css`), hidden for anyone
  without `system:config`.
- HA pairs are not on the sealed link yet, so only RES-9 pairs are listed for now; the origin `ha`
  is accepted for when they are.

## M2 as built

- `services/boxes_watch.py` (the managed box) registers `manage.caps` (`known`), `manage.overview` and
  `manage.alerts` (`watch`) in `peer_link.OPS`. Each handler refuses a link that is not the household's
  (`not_household`, so a friend's box gets nothing even when its file says `watch`) and answers nothing
  while Manage several boxes is off here (`off`); each box may ask 30 times a minute (`busy`). `caps`
  carries `manage_v` 1, the `manage.*` operations this box knows, its name, edition and version,
  `features` (`vms`, `lxc`, `os_updates`, `power`, `wol`) and `given` (watch, manage, paused) as this
  box holds them for the asking box.
- The overview is read from what the server already keeps: the stats loop's last reading (processor,
  memory, drives with their Drive Health label, bay and temperature, none while asleep; apps), the
  pool check's cache (`pool_alerts.sizes()`, kept beside the problems it already reads), the drive
  list's cached model (`disks.drive_model`), the last app update check, the saved machine list, the
  daily update check, the HA part, and RES-9's summary (uptime, storage, off-site backup results,
  this box's tailnet address). A part that cannot be read is named in `unread`. This box's own
  overview is read at most every 30 seconds. No serial number, file name, person, key, token or
  container setting is in it; apps kept as an update's way back are left out.
- `manage.alerts` is `status_summary.summary()` with each item cut down to `id, level, kind, subject,
  detail, detail_key, detail_params` (plain values) and `open`; a damaged-files item's file names and
  a hot drive's details stay on the box. Drive items carry `acked`: how many findings were
  acknowledged there (serial numbers are looked up there and never sent).
- `peer_link`: a refusal from the other box now names its reason beside the sentence (`unknown_op`,
  `not_allowed`, or the handler's `LinkError` key); `call()` puts it on the error as `theirs`. A box
  from before M2 names none, which the console reads as "old".
- `services/boxes_console.py` (the console) keeps each household box's last `caps` (asked hourly, and
  again until the box answers as watched), overview and alerts in `data/boxes/cache.json` (this
  machine's alone, not in settings backups), each answer bounded (plain values, short texts and
  lists). A card's state: `ok`, `away` (did not answer), `not_watched`, `off`, `old`, `clock`, `busy`,
  `refused`, `new`. Answers older than 30 seconds are asked again when the window asks; the scheduler
  asks every household box every 5 minutes while the switch is on (`on_its_own`, so one box that does
  not answer holds up nothing). What a box showed is kept a week after it stops letting this box
  watch it. Nothing is ever sent to the other box to be done.
- Away alert: a watched box that has not answered for 30 minutes is told once (`ev.boxes_away`,
  through this box's channels: only this box knows it) and once when it answers again
  (`ev.boxes_back`). A box never watched is not told away.
- Bell: alert items of a watched box (warnings and urgent ones) not told yet become one entry in this
  box's event log (`ev.boxes_alert`, `deliver=False`: never through this box's channels, the other
  box sends its own); an item that goes and comes back is told again. Event kinds `boxes_*` lead to
  `#/boxes` (`event_store.LINKS`).
- Routes: `GET /api/boxes` (`system:view`: the switch, this box's own card, every household box as
  last seen, no box asked) and `GET /api/boxes/{id}` (`system:view`: asked again when older than
  30 seconds; 404 for a box that is not the household's or while off). The list of apps is left out
  for a person without `containers:read`/`containers:manage` here, machines without `vms:read`/
  `system:config` (as ADR 0010 does for the stats stream).
- The Boxes window (`components/boxes/boxes-app.js`, its own words in the locale part `boxv`, its own
  sheet `boxes-app-lazy.css`): from Start (System) and `#/boxes`, for `system:view`; a dialog on a
  desktop and a full sheet on a phone. Box cards (each one button, no buttons inside), this box first:
  a light in words (All good, Needs a look, Urgent, Away since, Doesn't show its health here, ...),
  version, Update waiting, storage and the number of alerts; a box's page with Health, Apps,
  Machines, Updates and Alerts tabs; All alerts and All updates. Read-only: no action is offered.
  While the switch is off it says so and leads to Away from home.

## M3 as built

- `services/boxes_act.py` (the managed box) registers the actions, each needing `manage`:
  `manage.app.start|stop|restart|update`, `manage.apps.check`, `manage.vm.start|shutdown|restart|force_off`
  and `manage.alert.ack`; and `manage.job` (`known`: only the asking box's own jobs, and only while it
  may watch or manage), `manage.link_request` (`manage`), `manage.linked` and `manage.unlink` (`known`:
  notes that only show or remove a link). Every handler refuses a link that is not the household's
  (`not_household`) and answers nothing while the switch is off. `tests/test_multi3_boxes.py` walks the
  whole `manage.*` table: a new operation changes that test deliberately. Passwords, people, roles,
  keys, pools, snapshots, shares, files and terminals are not in it.
- Whose rights (decision 2): the managed box keeps `data/federation/box_accounts.json` (the asking
  box's person id → an account here; `federation/` is left out of settings backups). At every action
  it reads that account now: missing or removed (`not_linked_account`: the asking box forgets its note),
  not active (`account_off`), a kid, guest or helper, or without the action's scope here
  (`no_right`: `containers:manage` for apps and the update check, `vms:manage` or `system:config` for
  machines, `storage:write` for a drive finding). The console checks the same scope for the person
  there first (403 `boxes_no_right_here`), so the lower of both rights holds. API tokens never act on
  another box (`refuse_unless_person`).
- Linking: `POST /api/boxes/{id}/link` asks the managed box for a single-use request (32 random bytes,
  10 minutes, in memory only) and answers that box's own page with it in the fragment,
  `#/boxes/link.<request>` (never sent to a server by a browser; the page then drops it from the address
  bar). There the person signs in, sees the asking box's name and fingerprint and the person's name,
  and links with their own password there (`POST /api/boxes/link-accept`, 409 until it comes).
  Kids, guests and helpers are refused on both boxes. The managed box tells the asking box who the
  person acts as (`manage.linked`). Unlinking: from the Boxes window (the person), from Away from
  home on the managed box (an administrator any, a person their own), and when a person is removed on
  either box (the other is told in the background). Every step is in the security log on its box.
- Actions answer at once with a job (`{job, state: running}`; the sealed link's timeout is 10 s) and run
  in the background on the managed box with its own code: apps through `docker_stats.container_action`
  and `update_runs.update_now` (the same safe update as Apps, with its way back; an app that asks a
  password or a database upgrade is refused with `on_the_box`), the update check through
  `docker_updates.check_all_container_updates`, machines through the machine routes'
  `execute_vm_action` (shut down = the power button or guest tools; restart = the reset button), and
  a drive's findings through `drive_acks.acknowledge` from the cached reading, so no drive is woken
  (an urgent finding is never acknowledged from another box). A job is kept 15 minutes; the console
  asks `GET /api/boxes/{id}/jobs/{job}`. What went wrong stays in the managed box's log; the job says
  only `on_the_box`, `busy`, `rolled_back` or `failed`.
- `req` ids: each action carries 32 hex characters; the managed box keeps the answer for an id it saw
  in the last 15 minutes (256 at most) and sends it again instead of doing the action twice. A console
  that got no answer (`boxes_not_sure`, 503) sends the same id once more. Each box may ask 20 actions
  a minute (`boxes_busy`).
- Confirmations on the console: `boxes.app_stop`, `boxes.app_update`, `boxes.vm_shutdown` and
  `boxes.vm_force` (restart and turn off now), each naming "box › item".
- Audit: the console logs `boxes.action` (box, fingerprint, op, target, result) with the person; the
  managed box logs `boxes.remote_action` (op, target, result, from_box, from_fingerprint, from_person)
  with the linked account as the actor, `boxes.remote_refused` with the reason (not linked, paused, not
  allowed, no right, unknown op; a refusal by the sealed link itself is reported through
  `peer_link.NOT_ALLOWED`), and the linking steps. The last 20 actions from each box show on its row on
  Away from home with the people linked from it.
- Notifications on the managed box (security, to its administrators): a machine turned off from
  another box (`ev.boxes_force_off`) and three refused requests from one box within 10 minutes
  (`ev.boxes_refused`). Kiboto's own update, restart and shut down from another box come with those
  actions (M4).
- The Boxes window (`components/boxes/boxes-act.js`, its own words in the locale part `boxa`): once the
  person is linked and that box allows managing (not paused), a box's page offers Start, Stop, Restart
  and Update on apps, Start, Shut down, Restart and Turn off now on machines, Check for updates, and
  I know about this one on a drive's alert, each only when that box says it knows the action; the
  result shows under the page. Without a link it offers Link my account. The overview's machines now
  carry their id.

## M4 as built

- `manage.pass` (needs `manage`, not paused; `backend/services/boxes_pass.py`): the handler checks the
  household link and the switch itself too, 10 passes a minute per box (`boxes_busy`), and that the
  person is linked to an active account here that is not a kid, guest or helper (a removed account is
  unlinked). The pass is `secrets.token_urlsafe(32)`; only its SHA-256 is kept, in memory, at most 64
  at once, with the box, the person there, the account here, whether a second step was done there and
  its end (60 s). The answer carries this box's browser addresses (as the overview gives them).
- The console (`boxes_ask.open_box`, `POST /api/boxes/{id}/open`, `system:view`, people only, as
  linking) sends `stepped`: the session finished a second step (code, recovery code or passkey) in
  the last 12 hours (`sessions.stepped_at`, set at sign-in; a session opened from a box never passes
  it on; a sign-in through an outside provider does not count). It answers `{url}` with the pass in the
  fragment and logs `boxes.opened` (box, fingerprint, second_step, result), never the pass.
- `POST /api/auth/box-pass` (public; `backend/api/boxes.py`): 10 a minute per address, this page only
  (Origin or Referer), home network and tailnet only (`box_pass_outside`). The pass is used up
  and everything is checked again (the link is the household's with `manage`, not paused, the switch
  is on, the same person is linked to the same active account). An account here with a second step and
  a pass without one is refused with `box_pass_second_step`: the page shows the sign-in screen with
  why. Refusals are logged as `boxes.pass_refused` with the reason. Otherwise the answer is a sign-in's
  (`method` `box_pass`, `from_box` and `from_fingerprint` in `auth.login.success`), for a session that
  is not remembered and ends within 8 hours (cookie and row).
- The session carries `sessions.from_box` (a column, so a restart keeps it). `backend/box_session.py`
  lists what such a session may not do before this box's password: changing people, roles, groups,
  invites, helpers, tokens and keys, sign-in steps, passkeys, directory sign-in, private folders and
  encrypted folders, passwords for phones, TVs and calendar apps, security, remote access, outside
  sign-in, SSH, app access, friends and boxes, pools, drives' erase, shares and snapshots, settings
  restores, copies to other machines and off-site repositories; and any request for keys shown,
  terminals and machine screens. `session_hold` answers those 403 `box_session_confirm`; `POST
  /api/auth/box-session/confirm` with the person's own password here (the usual lockout) clears the
  mark for the rest of the session and logs `boxes.session_confirmed`. Reading pages is never asked,
  so background refreshes do not prompt. `/api/auth/me` says `opened_from` (that box's name).
- The page: `components/boxes/box-boot.js` (loaded after the first paint) takes `#kb-box-pass=` out of
  the address at once and hands it to `box-pass.js`, which posts it and starts the page again as that
  account; the 403 above asks this box's password in the own-password dialog and sends the request once
  more. The top bar's box switcher (`box-switcher.js`, words in the locale part `boxs`) loads for people
  who may see Boxes, shows only while the switch is on with a box to list (or in a session opened from
  a box), and offers per box Open (linked, `manage`, not paused, and that box knows `manage.pass`) or
  its page in the Boxes window, then All boxes. A pill with this box's name and the worst light on a
  desktop; the phone top bar's 44 px button and a bottom sheet on a phone. A box's page in Boxes has
  Open beside "You act there as". The new tab opens at once and goes to that box when the pass comes.

## M5 as built

- Six ops on the managed box (`backend/services/boxes_power.py`, registered through
  `boxes_act.register` with `need` `manage`, so the M3 checks hold for each: household link, switch on,
  not paused, `req` kept 15 minutes, 20 actions a minute, the linked account's scopes, both logs with
  the person's name): `manage.update.apply` (`system:power` or `system:manage`), `manage.power.restart`
  and `.shutdown` (`system:power`), `manage.backup.run` (`backup:manage`, the repository's id),
  `manage.drive.smart_short` (`storage:admin`, the drive's device name) and `manage.pool.scrub`
  (`storage:admin`, the pool's name; never a path). Each runs this box's own code: the update check and
  apply of Settings › Updates (`api/boxes_doers.py`; refused with `current` when nothing waits), the
  reboot and shut down routes, `offsite_backup.start_backup`, `disks.run_disk_smart_test(dev, "short")`
  and the scrub route. No `manage.update.check`: the update runs the check first, and the overview's
  "update waiting" is update_watch's own.
- Update, restart and shut down only where Kiboto is the system (Companion answers `on_the_box`);
  restart and shut down happen 8 s after the answer so the job, both logs and the message land first.
  Each sends this box's administrators a security message (`ev.boxes_update`, `ev.boxes_restart`,
  `ev.boxes_shutdown`: who, from which box).
- The console: update, restart, self-test and scrub ask the usual confirmation (`boxes.kiboto_update`,
  `boxes.power_restart`, `boxes.drive_test`, `boxes.pool_scrub`; target the box's or item's name). Shut
  down asks the person to type that box's name first; `POST /api/boxes/{id}/actions` refuses a
  `typed` that is not that name (`boxes_name_mismatch`) before its confirmation (`boxes.power_shutdown`).
  A backup now asks nothing more. The overview now carries each drive's `dev` and each backup's `id`.
- The away alert is held after an update or restart asked from here (30 minutes; the 30-minute count
  starts when the hold ends) and after a shut down until the box answers again; a hold whose box never
  went away ends after 10 minutes. The card says `held` (Updating Kiboto, Restarting, Shut down from
  here) in place of "Away since".
- Wake (`backend/services/boxes_wake.py`): B adds `wake` {mac, net} to `manage.caps` only for a box
  given `manage`, read from `/proc/net/route` and `/sys/class/net` (the default route's port, a real
  port, bridge or bond; no command runs). A keeps it in its cache, never in the card.
  `POST /api/boxes/{id}/wake` (people only, `system:power` here, 6 a minute): the link must be the
  household's, `manage` given and not paused at the last answer, the person linked there, and B's
  network one of this box's own private on-link networks; then a magic packet goes to that network's
  broadcast address on ports 9 and 7 (UDP, no root). Logged as `boxes.action` op `manage.wake`.
- Update all boxes (`backend/services/boxes_update_all.py`, `GET`/`POST /api/boxes/all/update`; start
  needs `system:power` or `system:manage` here and the confirmation `boxes.update_all` with the boxes'
  names; a session opened from another box confirms its password first): the boxes this person may
  update with an update waiting, in name order, never this box itself. One at a time: ask
  `manage.update.apply` (one retry with the same `req`), follow its job until it starts, wait (up to
  30 minutes) until the box answers on another version, read it afresh and check it answers as watched
  with no new urgent alert. The first box that fails stops the run with why (`kept_old`, `not_back`,
  `urgent`, `too_long`, or the box's own refusal); the rest are not started. Logged as
  `boxes.update_all` (started, then done or where it stopped).
- The window (`components/boxes/boxes-power.js`, words in the locale part `boxp`): "The box itself:"
  Restart and Shut down under "You act there as"; Wake it when the box is away and told how to wake
  it; Check for errors, Short self-test and Back up now on Health's rows; Update Kiboto on Updates;
  Update all boxes on All updates with each box's step. Every button follows the M3 rules (linked,
  `manage`, not paused, that box lists the op, and it answers now).

## M6 as built

- One ceremony: `backend/services/fed_pairing.py` takes a `kind`, `friend` (as before; nothing changed
  on the wire) or `household`. A household invite has its own transport (2): the other box's web port at
  a home network or tailnet address literal (private, unique-local or `100.64.0.0/10`; never loopback,
  link-local, a public address or a name), so the request goes to `POST /api/boxes/pairing/answer` and
  the link then to `/api/fleet/peer/call`, never to port 8095. The kind is bound into the proof: the
  transcript's label (`kiboto-boxes-v1-pair`, so the check numbers differ) and the guest's signed offer,
  which also names where the guest is reached (`ip|port`, checked the same way). A household invite is
  refused by the friends' door and the other way round (`friend_invite`, `household_invite`, or
  `no_invite` without spending it); a box already linked in any way is refused (`already`), so a
  friend's box never becomes a household box. `confirm`, `withdraw`, `status` and `unpair` act only on
  their own kind; a household link is never given friend grants, renewed or blocked as a friend's.
- Both boxes need Manage several boxes on (`off` otherwise; Friends' Kiboto plays no part). At most 3
  open invites of each kind and 8 household pairs. The answer route is public (the invite's proof is the
  credential), home network and tailnet only (`fed_outside`), 20 tries per 10 minutes per address, and
  the friends' failed-try hold. The new link has origin `household`, grant `household`, and neither
  `watch` nor `manage`.
- Where this box is reached (`backend/services/boxes_pair.py`): at home, the address the page was
  opened at when it is a home network literal, with its port (so a container's port mapping works);
  otherwise the box's own home address (`headscale_checks.lan_ips`) and web port; on the tailnet, its
  tailnet address and web port. None: `no_home` / `no_tailnet`, said in words.
- Routes in `backend/api/boxes.py` (scope `system:config`): `GET /api/boxes/pairing` (fingerprint, open
  invites with where, pairings waiting with the check numbers, pairs not yet confirmed there,
  `can_pair`); `POST /api/boxes/pairing/invites` and `POST /api/boxes/pairing/join` need a SuperAdmin
  signed in as a person with their own password (409 until it comes, then 403 for a wrong one);
  `POST /api/boxes/pairing/waiting/{id}` (a SuperAdmin person); `DELETE /api/boxes/pairing/invites/{id}`;
  `DELETE /api/boxes/pairing/boxes/{id}` unpairs a box paired as a household box (the other box is
  told when it can be reached; the people linked between the two are dropped on both). A session opened
  from another box confirms its password first. Refusals answer `boxes_pair_<reason>`.
- Both security records: `boxes.invited`, `boxes.invite_withdrawn`, `boxes.invite_used` (host),
  `boxes.invite_taken` (guest), `boxes.paired`, `boxes.pair_refused` (who and why; numbers that do not
  match, wrong proofs, other kinds' invites, the switch off, outside addresses), `boxes.unpaired` (both).
  No invite text, secret or password reaches a log, the records or an answer but the invite's own.
- The window (`components/boxes/boxes-pair.js`, words in the locale part `boxq`): *Pair a box* under the
  Boxes list for a SuperAdmin opens a page in the window: *How does the other box reach this one?*
  (Home network, Tailscale), *Invite another box* (text, Copy, QR code), open invites with Withdraw,
  *Take another box's invite* (paste, or scan with the browser's BarcodeDetector), the check numbers
  with *They match* / *They don't match*, then *What may this box do here?* with *Show its health there*
  and *Manage it from there* unticked (ticking asks the password and the confirmation, as on Away from
  home). The start's choice between a household box and a friend's is where it is done: the page says
  that a friend's box is paired in Friends' Kiboto and opens Away from home. Away from home's
  Manage several boxes offers *Unpair this box* on a box paired here as a household box.

## M7 as built

- `tests/test_multi7_two_boxes.py` starts two Kiboto processes (`tests/two_boxes_server.py`: the real
  app on a port of its own, each run as a pytest session of its own, so each has its own data folder
  and every guard of `tests/conftest.py`) and drives them over HTTP the way their pages do: sign-in with
  the page key, the own-password answers and the real confirmations. Den and Loft turn Manage several
  boxes on, pair on the home network with the invite and the check numbers, Loft gives Den watch and
  then manage, Den's person links their account on Loft and checks for app updates there, both
  security records and Loft's *Done here from there* show it with the other box's fingerprint, Pause
  refuses the next action at once while the health stays visible, and unpairing on Loft ends Den's
  access at once on both boxes. The same two then pair and unpair as friends' boxes, which never lists
  a friend's box among the household's or lets it be given watch or manage. Neither the invite nor the
  link request reaches a log or either box's output.
- The test's network is the only thing set for it: both boxes are on 127.0.0.1, which stands for the
  home network and, for the friends' pairing, the tailnet (each box's friend listener on a port of its
  own); neither box asks the machine's Tailscale.
- `docs/BOXES.md`: what Manage several boxes does, pairing, the two rights, linked accounts, what is
  recorded where, Pause, unpairing and a box that is away, linked from the README.

## Consequences

- The owner of each box decides what other boxes may do there; nothing is given by pairing.
- A console box is trusted for the identity of the person acting; the narrow op table, the
  lower-of-both rights, logs on both sides and Pause hold that.
- Some actions stay on the box's own pages by design; the Boxes window opens them there.
- Background polls (5 minutes per box, 30 s while the window is open) read caches only and wake
  no drive.
