# ADR 0028: Kiboto-to-Kiboto federation ("Friends' Kiboto")

- **Status:** Accepted (owner's answers of 20 Dec 2026 below). F1 built (20 Dec 2026): the
  switch, box keys, the sealed link with sequence numbers on disk and the daily rekey, the 8095
  listener, and RES-9 pairs moved onto the link (see *F1 as built*). F2 built (21 Dec 2026): the
  pairing ceremony and the Friends' Kiboto card (see *F2 as built*). F3 built (21 Dec 2026):
  friends on another network through the host's own Headscale (see *F3 as built*). F8 built (21 Dec
  2026): calendars shared with friends' boxes, busy only or full details, to look at or to change
  (see *F8 as built*). F4 built (22 Dec 2026): friend backups with a quota (see *F4 as built*).
  F5 built (22 Dec 2026): the friend backup code and restoring from a friend (see *F5 as built*).
  F6 built (22 Dec 2026): shared folders, live, to a friend's box (see *F6 as built*). F7 built
  (22 Dec 2026): a friend's folder kept in step here (see *F7 as built*). F9 built (22 Dec 2026):
  albums shared with friends' boxes, to view or to view and add (see *F9 as built*). fed-10 built
  (22 Dec 2026): friends' calendars finished: invitations answered from the friend's box, tasks
  and day notes, Move to calendar (see *fed-10 as built*). The other batches are listed at the end.
- **Date:** 2026-12-20
- **Decides:** how two Kiboto boxes of two households pair, reach each other, keep each other's
  encrypted off-site backups, and share folders, calendars and albums; and what is built first

## Problem

A household wants its backups off site without a cloud account, and wants to share a holiday
folder, a calendar or an album with friends or relatives who run Kiboto too. Today two boxes can
pair only on the same tailnet (`services/fleet.py`, RES-9: a 16-sign code and bearer tokens, a
read-only summary, "buddy backup" space on the catalog's append-only restic REST server), and two
boxes of one household can stand in for each other (`services/ha_link.py`, high availability: a
code-authenticated X25519 key and AES-GCM sealed messages, one peer only). Two different owners
run two different Headscale servers, and Headscale has one tailnet per server and cannot share a
node into another one.

Earlier decisions that bind this one (15 Dec 2026): Kiboto-to-Kiboto only at first, in the order
pairing, then the friend's box as an encrypted off-site backup, then shared folders, then
calendars and albums; Open Cloud Mesh maybe later. Boxes reach each other **only through
Headscale** (Kiboto's own tailnet), never through a public HTTPS path. Everything is off by
default.

## Decisions (owner, 20 Dec 2026)

| # | Question | Chosen |
| --- | --- | --- |
| 1 | How a friend's box reaches mine across two Headscale servers | **A tagged tunnel node**: the friend's box joins my Headscale as one tagged node from a small separate userspace Tailscale ("federation tunnel", one port). Only one of the two owners needs Kiboto's Headscale. |
| 2 | How pairing starts | **A text or QR invite** (about 150 signs), sent privately, single use, valid 24 hours, then **check numbers** (4 groups of 3 digits) read aloud on a call; both owners confirm. |
| 3 | What a person keeps to restore when their box is gone | **One printed friend backup code** per box (8 groups of 4 signs), from which the backup password and the restore proof come. The per-backup recovery kit stays downloadable as well. |
| 4 | Removing old versions from a friend's box (append-only grows) | **A monthly 2-hour tidy window**, opened only after the friend's box took a snapshot of that backup (kept 30 days, so a ransomware prune can be undone); refused without snapshots unless the friend allows it. |
| 5 | Shared folders: live or copied | **Live access first**, with an optional *keep it in step here* (the existing two-way sync; conflicts keep both, named after the box). |
| 6 | Who on the other box gets a shared folder | **The box**: its admin picks its people and groups; each person gets the lower of both levels. |
| 7 | Calendars and albums in the first build | **Read and write from the start** (not view only). |
| 8 | A friend's backup on my box after unpairing | **Kept 30 days** (the friend is told and can fetch it or take it on a disk), then deleted. *Block*, for a stolen box, locks it at once in every case. |

Answer 7 departs from the design's recommendation (view only first). What it changes is
described under *Calendars and albums*; the extra risk and how it is held is under *Security*.

## Design

### One master switch

Everything sits behind one household switch, **Friends' Kiboto** (Settings → Remote access),
**off** by default and on upgrade. While it is off: no federation listener runs, the firewall opens
nothing for it, no box key is made, and pairs made with RES-9 behave exactly as before. Every
capability per friend is off until turned on for that friend.

### Box identity

- Each box gets a **box key** (Ed25519), made when the switch is first turned on, sealed with
  `secret_box` in `data/federation/`, resealed by `key_rotation` like fleet and HA.
- Its **fingerprint** is the first 100 bits of SHA-256 of the public key, in base32, shown as
  `kb-XXXX-XXXX-XXXX-XXXX-XXXX` so two owners can compare it on a call at any time.
- The box key and the link state are **never in settings backups or settings copies**. A box
  restored on new hardware is a new box to its friends and pairs again through the restore flow;
  that is what lets a friend block a stolen box without blocking its owner's replacement.
- `box_id` stays the 16-hex id fleet already uses, so existing pairs keep their names; the box
  key is what is trusted.

### One link for fleet, HA and federation: `services/peer_link.py`

`ha_link`'s sealed messages, generalised to many peers:

- Pairing gives, per peer: their box public key (pinned), a long-term **link key** (X25519 and
  HKDF, as HA) and a **sequence counter** per direction, kept on disk.
- A call is an envelope `{v, from, to, seq, e, n, c}`, AES-256-GCM, with the additional data
  `kiboto-fed-v1|from|to|seq|e|reply_to`; the sealed text carries the time. It is accepted only
  when the key opens it, `to` is this box, the time is within ±120 s and `seq` was not seen from
  that peer (a window of 64 for messages that arrive out of order). The counter is on disk, so a
  captured message is refused after a restart too. This closes the gap in HA's link, whose
  "seen once" set is in memory; HA can adopt the same counter later.
- **Daily rekey**: once a day the box with the lower id sends a fresh X25519 key signed with its
  box key, and the other answers in kind; the day's traffic key is HKDF of the link key and that
  exchange. Old day keys are dropped, so a copied data folder reads at most the current day's
  traffic, not the history.
- What a peer may ask for is a fixed table of operations, each with the trust it needs, checked
  before it runs. Bodies are capped (1 MB; 4 MB for folder pieces later); messages that cannot be
  read are counted per address and refused for a while past 30 a minute, as HA does.
- Existing RES-9 pairs move onto the link by themselves once **both** boxes have the switch on:
  on the next contact one box offers a link over the existing bearer-token route, bound to both
  boxes' pairing tokens; from then on their summary, backup space and unpairing travel sealed.
  If either side turns the switch off, or does not know the link (a restored box), the pair falls
  back to the bearer tokens, exactly as before. The token routes stay for one release after
  federation ships.

### Two ways to reach a box

1. **Same tailnet** (both boxes sign in to the same Headscale or Tailscale account: two boxes of
   one family, or a relative made a user there): direct, as fleet does today.
2. **Across two owners' Headscale servers** (decision 1). The *host* is a box whose owner runs
   Kiboto's Headscale. The *guest* box joins the host's Headscale as **one tagged node** from a
   separate small tailscaled, the **federation tunnel**: a container from the `tailscale/tailscale`
   image Kiboto already uses, one per host tailnet, `TS_USERSPACE=true` (no `/dev/net/tun`, no root
   operation, no routes added to the box), its own state volume, `--accept-dns=false`,
   `--accept-routes=false`, no exit node, no subnet routes, shields up except the one served
   port. **In:** `tailscale serve --tcp 8095` to the federation listener and nothing else.
   **Out:** the container's HTTP and SOCKS5 proxy on the Docker network, used by the link, restic
   and rclone for that peer only. At most 8 friends, so at most 8 tunnels (30-50 MB of memory each).
   The guest's own tailnet, phones and remote access are untouched.

   On the host's Headscale, per pairing, through the Headscale feature's admin interface (no new
   root operation): `tag:kb-fed-<8 hex>` in `tagOwners`; a single-use pre-auth key for that tag
   that expires with the invite; grants only from that tag to the host node on the federation,
   backup and folder ports, and from the host node to that tag on 8095. Never an ACL `*`. The
   household's own rules must use `autogroup:member` (never `"*"`, which would include tagged
   guest nodes) and the policy is never empty (empty means allow all). Unpairing deletes the node,
   revokes the key and removes the tag and its grants.

### The federation listener

A second, small ASGI app on **port 8095** that routes only `/fed/v1/*`. The sign-in pages, the API
and the desktop are not on it; any other path answers 404. It answers only addresses of the
tailnet ranges (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) that came in through the mesh VPN's own
port. The firewall opens 8095 to the tailnet ranges only, and only while the switch is on; from the
home network and the outside it is dropped. The tunnel's Docker network is added in the batch that
builds the tunnel.

### The pairing ceremony (decision 2)

1. **The host makes an invite** (Settings → Friends' Kiboto → *Invite a friend's box*), a
   superadmin with their password. It is shown as text and as a QR code: `kbinv1:` and base32 of
   the Headscale address, the host node's address, the host's box fingerprint, the pre-auth key,
   a 128-bit invite secret and the expiry. Same-tailnet invites have no Headscale part. The page
   says: send it privately, it works once, for 24 hours.
2. **The guest pastes it** (or scans the QR on the phone page with the browser's own
   `BarcodeDetector` where it has one; no new library), starts its tunnel and reaches 8095.
3. **Handshake**, HA's scheme: each side sends its box public key and a fresh X25519 key with an
   HMAC proof keyed from the invite secret; the link key is HKDF of the exchange with both ids. The
   guest checks the host's fingerprint from the invite.
4. **Check numbers**: both screens show 4 groups of 3 digits from the transcript hash. The owners
   read them to each other on a call and both press *They match*. Digits read the same in every
   language Kiboto speaks.
5. Both owners choose what they allow, all off but *See that it is online*. The host's Headscale
   node is approved, the pre-auth key revoked and the invite secret forgotten.
6. The security log on both sides records `federation.invited`, `.paired` and `.trust_changed`,
   with the other box's name and fingerprint.

A leaked invite cannot be used silently: it works once and expires, and whoever uses it first
fails the check numbers on the real call (or the real friend finds it used).

### Trust, per direction, set by the box that gives

| What the other box may do here | Default |
| --- | --- |
| **Known**: see that this box is online and its version (and, if they back up here, their own usage). No storage sizes, backup names, people or addresses: the fleet summary is reduced for friends. | on once paired |
| **Keep backups**: store encrypted backups in its own account, within the quota set here. | off |
| **Sharing**: see the folders, calendars and albums shared with that box, each one shared on its own. | off |
| **Household**: the full fleet summary (storage, backup results), as RES-9 pairs see today. | off (on for pairs moved over from RES-9) |

Giving more needs the admin's password and a confirmation; giving less is immediate.

### Unpairing, blocking, keys

- **Unpair** on either side: the other box is told when it can be reached; the host removes the
  Headscale node, key, tag and grants; the guest removes its tunnel; shares and calendar and album
  subscriptions go; mounts are let go. A backup kept for the other box is **kept 30 days**
  (decision 8): its owner is told and can fetch it or take it on a disk; then it is deleted.
- **Block** (a stolen or misbehaving box): its box key can never pair again and its backup account
  is locked at once.
- **New box key**: the new public key goes to every peer signed by the old one; a box that was
  away gets it at its next contact (the old key is accepted for that message only, for 30 days).
- **Renew the link**: a full new handshake on demand; the daily rekey runs by itself.

### Off-site backup to a friend

Reuses `fleet_buddy`, `offsite_backup` and the catalog's restic REST server (append-only, private
repositories). The friend's box never holds a key: restic encrypts and authenticates on the
owner's box. Added:

- **Quota set by the friend**: a folder per guest under `<pool>/kiboto-friends/` with the existing
  folder-limit host operations (never the system disk); where a pool has no folder limits, that
  guest gets its own REST server with `--max-size`. Both sides see used and limit and are warned at
  80 % and 95 %, once per crossing.
- **Bandwidth and a time window**: upload and download limits and a nightly window on the guest
  (restic stops at the window's end and goes on the next night); the friend's own *Accept between*
  and *At most N Mbit/s* are sent over the link and the lower applies. *Pause* locks the account.
- **Tidy window** (decision 4): once a month, or at 90 % full, the host snapshots the account's
  folder (kept 30 days), then opens a second REST server without `--append-only` for that account
  only, for at most 2 hours, reachable only by that peer. The guest prunes with its own retention.
  A malicious prune is undone from the snapshot (*Put back Sam's backup as it was on ...*).
- **Watching the friend**: alerts when no backup succeeded for 3 days, the friend's box was away 7
  days, the weekly check (2 % of the data) failed, the newest snapshot the guest remembers is
  missing (a rollback), or the quota is near.
- **Seeding by disk**: the first large backup can be made to a USB disk at home, carried over and
  taken in by the friend; afterwards only changes travel.

### The friend backup code and restore (decision 3)

- One **friend backup code** per box: 160 random bits as 8 groups of 4 Crockford base32 signs and
  a check group, shown once, with *Print* and *I wrote it down* (nagged until done). Kept sealed on
  the box; never sent anywhere.
- From it, with HKDF and distinct labels: each friend repository's **restic password** (added as a
  second restic key beside the repository's random key), a **restore proof key** the host keeps
  sealed, and the **account name**, so a new box can find its account knowing only the code and
  the friend. The printed sheet also names the friend's box and fingerprint, and says to call the
  friend for a restore invite.
- **Restore when the box is gone**: the new box takes a restore invite from the friend (*Sam lost
  her box: make a restore invite*) and the code; the same ceremony; then proves the code with an
  HMAC over the transcript. The friend confirms, the old box key is blocked, and the account now
  belongs to the new box, which runs the existing whole-box restore from it. Without a network
  path the friend can hand the backup over on a disk (still encrypted).
- **Rotating the code**: a new code, `restic key add` new and `key remove` old, a new restore proof
  for the host; the old sheet becomes useless.

### Shared folders (decisions 5 and 6)

- **Live**: the sharing box runs one `rclone serve webdav` per share and peer, rooted at that
  folder, on a loopback port behind the listener, with a random password and TLS whose
  certificate is signed by the sharing box's box key; the other box pins it, so even a
  compromised Headscale cannot sit in between. The other box adds it as an ADR 0021 server
  folder (mounted when opened, let go when idle, listings guarded against hangs), under
  *Friends' folders → Den's box → Holiday 2026*. Deletes from the other box go to the sharing
  box's Recycle Bin, never straight out.
- **Keep it in step here** (optional, per share, on the receiving box): the existing two-way sync
  (dry run first, conflicts keep both, max delete, ransomware pause, bandwidth limit); conflict
  copies are named after the box, e.g. `report (Den's box, 2026-12-20).odt`. A read-only share
  is a one-way pull.
- **Rights**: the sharing box grants read or write to the **box**; the receiving box's admin picks
  people and groups; each gets the lower of both levels; kids get at most read and guests nothing
  unless the receiving admin raises them. The acting person's name travels with each write and is
  recorded on the sharing box ("sam on Den's box"); it is recorded, not trusted for access.
- **Never shareable**: homes, encrypted folders, system and app data, VM and backup folders,
  anything in a recycle bin; links are not followed.
- **Away**: a live folder of a box that is away says so and lists nothing; a synced copy stays
  usable and catches up.

### Calendars and albums (decision 7: read and write)

- **Calendars**: the Family calendar or a household shared calendar is shared with a box as
  *full details* or *busy only*, at *read* or *read and write* (busy only is always read). A
  person's own calendar can only be shared by that person (admins never read them). The receiving
  box shows it to the people its admin picks, in the Calendar window and on phones over CalDAV.
  Changes travel over the link from the calendar store's change journal (every 15 minutes and on
  a nudge). With *read and write*, the receiving box's people add, change and delete events and
  answer invitations; the sharing box applies each change through its own CalDAV write path, as
  "sam on Den's box", with the event's version checked so a stale edit is refused rather than
  overwriting a newer one. Events deleted from the other box are kept 30 days and can be put back
  on the sharing box.
- **Albums**: an album's maker shares it with a box at *view* or *view and add*. The receiving
  box's people see the photos its maker may share, as screen-size copies without metadata
  (location stripped), with thumbnails cached on the receiving box so browsing wakes neither the
  sharing box's drives nor the link; *Download original* is a choice per share, off by default.
  With *view and add*, the receiving box's people add photos into `<album folder>/From Den's box/`
  on the sharing box, within a size limit the sharing box sets, and may remove only what their box
  added (removals go to the sharing box's Recycle Bin).

## Security

| Threat | What stops it |
| --- | --- |
| A friend's box reads my backup | restic encrypts on my box; the key never leaves it; the friend holds ciphertext, sizes and timing. |
| ... deletes or withholds it | Append-only; tidy only in a snapshot-protected window. Withholding is detected by checks and drills and alerted; a second off-site place is recommended. |
| ... rolls it back | The guest remembers its newest snapshot per repository and alerts when it is missing; restic's authenticated encryption catches altered data. |
| ... probes my box | Its tunnel node reaches only 8095 and the backup and folder ports, by Headscale grants; the listener has only `/fed/v1/*`; every operation checks the trust and the item's own grant; bodies capped and rate-limited; paths checked (no homes, encrypted, system folders, no links). |
| ... reaches my tailnet | Its tunnel is userspace, with no routes, serving one port; the host's policy has no `*`; the guest's own tailnet is not involved. |
| ... changes my calendar or album (decision 7) | Write is a level per share, read by default; the lower of both boxes' levels applies; busy-only shares are read-only; every change is recorded with the person and box; stale edits are refused; deletes are kept 30 days (events) or go to the Recycle Bin (photos); album adds land in their own folder within a size limit. |
| A malicious or compromised Headscale | Every federation message is sealed with keys pinned at pairing, independent of WireGuard; shared folders are TLS with a pinned certificate; backups are encrypted. A Headscale compromise gives denial of service and metadata, not data. |
| A stolen box | Append-only: it cannot wipe the friend's copy. Its owner asks friends to *Block* it, or restores from a friend, which blocks the old key. Friends see "this box key changed" warnings. |
| Replay | Per-peer sequence numbers kept on disk and ±120 s (across restarts); single-use expiring invites and pre-auth keys; the restore proof is bound to the pairing transcript; WireGuard's own replay protection underneath. |
| A leaked invite | Single use, 24 hours, check numbers read on a call, both owners confirm. |
| A copied data folder | Link keys sealed with the install key; the daily rekey limits what a copy reads; the box key is not in backups. |
| Clock skew between homes | ±120 s, as HA; the card says the two boxes do not agree on the time. |
| Downgrade | The version is in every envelope and handshake; v1 only. |

A friend learns: the box's name, fingerprint, version, whether it is online, and their own usage
on this box. Not: storage sizes, backup names, people, addresses or app lists (the full fleet
summary only at *Household*).

## Delivery

No new package (`cryptography`, restic, rclone, the `restic/rest-server` and `tailscale/tailscale`
images are already used) and no new host-door operation are expected; if the friends' folder is
refused by the existing folder-limit operations, F4 asks for one small operation. Headscale
actions go through the Headscale feature's admin interface. Each batch is off by default.

| Batch | What | Needs |
| --- | --- | --- |
| F0 | This ADR and a feature-matrix row | answers |
| F1 | `peer_link` (box key, sealed envelopes for many peers, sequence numbers on disk, daily rekey), the 8095 listener, RES-9 pairs moved onto the link, the reduced friend summary, the master switch | — |
| F2 | Pairing ceremony (invites as text and QR, check numbers, trust, unpair, block, new box key) and the Friends' Kiboto page | F1 |
| F3 | Across Headscale: host-side tags, keys and grants; the guest's tunnel container; a health card | F2, Kiboto's Headscale |
| F4 | Friend backup: quota folders, accounts, pause, cooperative limits and window, tidy window with snapshot, watching, seeding by disk, 30 days after unpairing | F2 (F3 for two owners) |
| F5 | Friend backup code and restore from a friend | F4 |
| F6 | Shared folders, live (pinned TLS WebDAV, ADR 0021 mount, rights, activity names) | F2 |
| F7 | Keep a friend's folder in step (two-way sync, box-named conflicts) | F6 |
| F8 | Calendars, read and write (full or busy only, on phones too, changes applied as the other box's person, deletes kept 30 days) | F2 |
| F9 | Albums, view and add (screen-size copies, cached thumbnails, no metadata; adds into their own folder within a limit) | F2 |
| F10 | Two-VM trial and the guides (`docs/FEDERATION.md`, the backup guide's friend section) | all |

F1, F2, F4 and F5 work for the same-tailnet case before F3, so the 15 Dec order holds and the
two-owner path lands with Kiboto's Headscale. Open Cloud Mesh, if ever, would be a second
transport under the same share records (each share records `via`: `kiboto` for now).

## F1 as built

- `services/peer_link.py`: the switch (`data/federation.json`, in settings backups), the box key
  (`data/federation/identity.json`), the links (`links.json`) and the box key each peer last linked
  with (`pins.json`, so a changed key is logged as `federation.key_changed` even after a dropped
  link). `data/federation/` is this machine's alone: settings backups leave it out and a restore
  never puts it back. Sending numbers are set aside on disk 256 at a time, so a restarted box never
  sends a number twice; numbers seen are written before the answer is sealed.
- The day key: the box with the lower id starts a new one when its key is a day old, looking once
  an hour; the link's first key comes from the link key alone, so it is replaced at the first look. The other box answers and keeps the
  new key waiting until a message under it arrives; the old key is kept 10 minutes for messages on
  the way, then dropped. A lost answer is tried again at the next look.
- RES-9 pairs: both boxes need the switch on. The offer goes over `POST /api/fleet/peer/link` with
  the pairing token, its link key is bound to both tokens' hashes, and the answer is proved with
  an HMAC keyed by the hash of the answering box's own token. Their sealed calls go to
  `POST /api/fleet/peer/call` on the address they were paired with (the web port, as before), so
  nothing about how they reach each other changes; the 8095 listener is for friends' boxes (F2 on).
  Moved pairs keep *Household* (the full summary). A refusal because the switch is off, the box is
  older, or it lost its side sends the call over the tokens, as before.
- The listener: `POST /fed/v1/call` only; every other path is 404. Addresses outside Tailscale's
  ranges, or inside them but not through the mesh VPN's own port, get 403; bodies over 1 MB, 413.
  The firewall names port 8095 only while the switch is on: from `tailscale*` in Tailscale's IPv4
  and IPv6 ranges accepted, from anywhere else dropped (before the home network's rules, since the
  home IPv6 range holds Tailscale's).
- Port 8095 is also the default of two catalog apps (Music Assistant on the host network, SFTPGo).
  Turning the switch on while another program holds the port is refused and the switch stays off.
- The switch is `PUT /api/federation` (administrators); its page comes with F2.
- High availability keeps its own link for now; moving it onto `peer_link` (and so onto sequence
  numbers on disk) is a follow-up.

## F2 as built

- `services/fed_pairing.py`. An invite is `kbinv1:` and base32 of 44 bytes for the same tailnet:
  version, transport, expiry, the 128-bit secret, the first 13 bytes of the hash of the host's box
  key, the host's tailnet address and port, what a transport adds (nothing yet) and 2 check bytes,
  so a mistyped or cut invite is said at once (under 80 signs). The guest asks only a tailnet
  address for a same-tailnet invite. The host keeps it sealed in
  `data/federation/pairing.json` by an id derived from the secret; it never shows it again. At most
  3 open invites, 8 friends' boxes. Making one needs a superadmin signed in as a person and their own
  password (wrong ones count toward the account's lock and are logged).
- The guest asks `POST /fed/v1/pair` on the host's listener (16 kB at most, the tailnet only). Both
  sides send their box key and a fresh X25519 key; the guest signs its offer with its box key and
  proves the invite with an HMAC keyed by HKDF of the secret; the host answers with its proof and a
  signature over the transcript hash. The guest checks the host's key against the invite. The invite
  is used up by the first right request; 5 wrong ones spend it; 20 failed requests from one address
  in 10 minutes are refused for a while. A blocked key, the box itself or a box already paired is
  refused.
- Check numbers: the first 40 bits of the transcript hash as 4 groups of 3 digits. The pairing waits
  30 minutes for the owners. *They match* keeps the link on that box (origin `friend`, trust *Known*)
  and tells the other box over it; the other box answers once its owner confirmed too, and both show
  the friend as paired. *They don't match* drops it.
- Trust: what the friend's box may do here (`backups`, `sharing`, `household`) is set on this box.
  Giving more needs the superadmin's password, giving less does not. Each change is logged.
- Unpair tells the other box over the link when it answers, then both forget the link and run the
  hooks later batches add (`ON_UNPAIR`: F3's tunnel and Headscale node, F4's 30-day keeping). Block
  does not tell it; the box key's fingerprint goes into `data/federation/blocked.json` and that key
  can never link here again, as friend or as a pair made with a code.
- Renew the link: a new link key over the existing link, offered and answered with the box keys as
  pinned and bound to the old link key; trust is kept.
- A new box key (superadmin's password): each linked box is told over the link, signed by the old
  key and the new one, and pins the new one (`federation.key_changed` there). Boxes that are away are
  told at the hourly look; until then the old key signs the day keys for them, for 30 days. A second
  new key waits until every box was told of the first.
- The transport seam for F3: an invite names its transport by number, and `TRANSPORTS` maps it to
  how the guest reaches the host. F2 knows the same tailnet; an invite of another transport is
  refused with "needs a newer Kiboto". F3 adds the Headscale tunnel and its invite bytes.
- The card is on Settings → Away from home, under what can be reached from outside: the switch,
  this box's fingerprint, the check numbers, each friend with its trust and Renew, Unpair, Block,
  inviting (text, Copy, QR code), taking an invite (paste, or the browser's own `BarcodeDetector`
  where it has one; no new library) and the blocked boxes. Its words are a locale part of their own.
- Security log: `federation.invited`, `.invite_withdrawn`, `.invite_used`, `.invite_taken`,
  `.paired`, `.pair_refused`, `.trust_changed`, `.unpaired`, `.blocked`, `.renewed`,
  `.box_key_new`, `.key_changed`, `.password_refused`. No secret, key or invite text reaches the
  page, the logs or the security log.

## F3 as built

- Only one of the two owners needs Kiboto's Headscale. A box *can host* a friend on another network
  when its own remote access server (ADR 0029) is on, running, and this NAS has joined it as
  `tag:nas` (H3); the card says which of the three is missing. Where it can host, a new invite goes
  that way unless the owner picks *On the same tailnet*.
- The invite (transport 1) carries, after the host's `tag:nas` address and port, the server's name
  and a single-use pre-auth key for `tag:kb-fed-<first 8 hex of the invite id>`, made through
  `headscale preauthkeys create --tags` and expiring with the invite (24 h at most). About 150
  bytes, so the text is longer than a same-tailnet invite; the QR code holds it. The host keeps only
  the key's id, never the key; it expires the key as soon as the invite is used, withdrawn or spent.
- The host's policy (`services/fed_policy.py`, `services/fed_headscale.py`): the friend's tag in
  `tagOwners` with no owner (only keys made by Kiboto can carry it), and two grants: from the tag to
  `tag:nas` on `tcp:8095`, and from `tag:nas` to the tag on `tcp:8095`. Later batches add their own
  ports to the first (F4 backup, F6 folders). Kiboto writes the policy file next to the live one,
  has `headscale policy check` read it, then swaps it in and makes Headscale read it again (SIGHUP,
  as 0.29 does in file mode); a policy that would let a tagged node in wider (no grants and no
  ACLs, or a household rule with `*` or `autogroup:tagged` as its source) is refused before
  Headscale is asked, and a hand-written file Kiboto cannot read is never overwritten. Removing a
  friend always works. The hourly look drops tags nothing holds (an open invite, a pairing waiting
  for the check numbers, a paired friend) and deletes the nodes that carry only such tags; never
  `tag:nas` or a person's device.
- The guest's tunnel (`services/fed_tunnel.py`): the official `tailscale/tailscale` image pinned by
  digest (v1.106.6), pulled and created only when such an invite is taken. One per friend's box
  (not per host tailnet as first planned: each pairing has its own tag and node), named
  `kiboto-fed-<8 hex>`, on its own Docker network whose bridge is `kbfed<8 hex>`, its state in its
  own volume. `TS_USERSPACE` (no `/dev/net/tun`, no route on the box), every capability dropped,
  read-only root, no new privileges, 96 MiB, 128 processes, `--accept-dns=false`,
  `--accept-routes=false`; no password is asked since nothing in it is elevated. In: `serve`
  forwards TCP 8095 to the federation listener (the network's gateway on Kiboto OS and the plain
  Linux install, Kiboto's own address on that network for the Companion app, which joins it).
  Out: its HTTP proxy, which listens only on the container's address on its own network, so the
  friend's tailnet cannot use it (in userspace mode a tailnet connection reaches anything that
  listens on every address); no SOCKS5 until a batch needs it. Shields up is not used: it would
  also close the served port, and nothing else in the container listens.
- The key reaches the tunnel as a file in its own volume, written through Docker's archive upload
  (never a command line, an environment, a log or an answer); containerboot signs in with it once
  (`TS_AUTH_ONCE`) and Kiboto deletes the file as soon as the tunnel is up. A tunnel that does not
  sign in within 30 seconds is removed with its volume.
- The link: a friend's link records its transport (`headscale`) and, on the host, the friend's tag
  (`fed_tag`), on the guest its tunnel (`fed_tunnel`); renewing keeps them. The guest's calls to
  that friend go through its tunnel's proxy (`peer_link.SENDERS`); the host calls the friend's
  tagged node directly over its own tailnet. The listener also answers the tunnels' own addresses,
  and the firewall (Kiboto OS) lets `kbfed*` bridges reach 8095 and nothing else, only while the
  switch is on.
- Unpair or block removes the tunnel, the tag and grants and the friend's node; the hourly look also
  removes a tunnel nothing holds (after 15 minutes, so an invite being taken keeps its own).
  Turning Friends' Kiboto off stops the tunnels; turning it on (and Kiboto's start) brings them
  back, joining their networks again after Kiboto's container was made anew by an update.
- The card shows, on a box that hosts, each friend's node (online, last seen); on a guest each
  tunnel (up, starting, signed out, stopped, gone) with whether the friend's box is online, and
  *Restart the tunnel*. `GET /api/federation/tunnels`,
  `POST /api/federation/friends/{peer}/tunnel/restart`; the invite takes `how`. Its words are a
  locale part of their own (`fedtun`).
- A trial between two real networks is OS qualification row Q104.

## F8 as built

- `services/fed_calendar.py`, routes under `/api/calendar/friends` (`api/fed_calendar.py`), a card
  in Calendar's Settings. Nothing runs while Friends' Kiboto is off; a box shares nothing until a
  person shares a calendar, and a friend's calendar is seen by nobody until an administrator picks
  its people.
- Who shares what: a person shares their own calendars (adults; kids and guests share nothing,
  administrators never share someone else's own calendar); an administrator shares Family and the
  household shared calendars. A share names one friend's box, a name to show there, *busy only*
  (the default) or *full details*, and *read* (the default) or *read and write*; busy only is always
  read. At most 40 shares on a box, 20 calendars from one friend's box. Shares are kept in
  `data/federation/calendars.json`, not in settings backups. Security log:
  `federation.calendar_shared`, `.calendar_unshared`, `.calendar_changed`.
- The link: four ops on the sealed link, `cal.list`, `cal.pull`, `cal.write` (all need the trust
  *Sharing* this box gives the friend's box, F2) and `cal.nudge`. The receiving box asks every
  15 minutes, and within a minute after the sharing box nudges it (a share made, changed or
  stopped, or the calendar's events changed: each share keeps the digest last told). `cal.pull`
  sends the whole calendar (repeating events first, then the newest, at most 3000 events and 3 MB)
  with a digest, and only "same" when the digest did not change. This replaces the change journal
  the design named: one answer, no history to keep per friend.
- Busy only: the sharing box sends an event's id, version, date and times, its repeat rule and
  dates left out, and the moved dates' times; never its title, place, notes, people, files,
  reminders, who made it or its UID. The receiving box strips the same fields again from what it is
  sent. Full details add title, place and notes only; people, files and reminders never leave.
  Phones and the window show a busy-only event as "Busy".
- The receiving box keeps each calendar as a calendar of kind `friend` in its own calendar file:
  shown in the window and the phones' CalDAV list as "<name> (<box>)", in search, never in day
  notes or tasks. Its administrator sets who sees it (people or everyone at home) and whether they
  may change it. Each person gets the lower of the sharing box's level and this box's level; kids
  only look; guests never see it. Everything the friend's box sends is checked (ids, dates, times,
  rules, text sizes) before it is kept; a bad event is left out.
- Writes are never made on the copy first. Adding, changing or deleting an event of a friend's
  calendar (in the window or from a phone) is sent with `cal.write`; the sharing box checks the
  share (full details, read and write), the trust, and the fields (only title, place, notes, dates,
  times and repeating; no people, files or reminders), refuses a change made from an older version
  of the event ("changed"), and makes it through its own calendar store as "Den on cellar". Events
  deleted from the friend's box go to its Recently deleted for 30 days. A friend's box may make at
  most 2000 events on a box. Then the copy is read again. When the sharing box is away, the change
  is refused ("<box> can't be reached just now"), and the copy says since when it is away.
- Trust taken away, a share stopped, unpairing or blocking: the sharing box refuses the ops, and the
  receiving box drops its copies at the next look (unpairing at once on both boxes, `ON_UNPAIR`).
- Not built in F8: answering invitations from the friend's box (its people are not invitees on the
  sharing box), tasks and day notes in a friend's calendar, moving an event between a box's own
  calendar and a friend's one. All three were built in fed-10 (see *fed-10 as built*).

## F4 as built

- `services/fed_backup.py` (the box that gives space), `fed_backup_server.py` (its REST servers),
  `fed_backup_proxy.py` (the listener's way to them), `fed_backup_guest.py` (the box that backs up),
  routes under `/api/federation/backups` (`api/fed_backup.py`), a *Friends' backups* section in the
  Friends' Kiboto card. Nothing runs while Friends' Kiboto is off; nothing is given until an
  administrator gives a friend's box space, and the friend's box must have the trust *Keep backups*
  (F2). Records: `data/federation/backups_given.json` and `backups_to.json`, not in settings backups.
- The friend's folder is `<pool>/kiboto-friend-<8 hex>` at the top of the pool, not
  `<pool>/kiboto-friends/<guest>`: the existing host operations take a snapshot of, and roll back,
  only a folder at the top of a pool, so the top keeps F4 inside the existing operations (no new
  one). It is made with the existing shared-folder operation (`storage.share_folder`: a dataset or
  subvolume where the pool makes them, never on the system disk) with the size as its folder limit
  where the filesystem keeps one (`storage.share_limit` for a new size).
- The server is the official `restic/rest-server` image, version 0.15.0, pinned by the digest of its
  image index (the image the ADR names; no new download source). One container per friend's box,
  made only when space is given: `--append-only --private-repos --max-size <size>`, so a full
  account refuses more even where no folder limit is kept; every capability dropped, read-only root,
  no new privileges, 128 MiB, on Kiboto's own Docker network `kiboto-fedbk` with no published port
  (Kiboto's container joins it on Companion). The account (`kbf<8 hex>`) has a 32-byte random
  password, sealed in the record; the server's password file holds only its `{SHA}` hash. Kiboto
  writes it into the account's own folder in its data (`federation/backup-keys/<8 hex>`, 0640,
  never through a link), mounted read only into the server, which runs as root without any
  capability in Kiboto's group; never a command line or an environment. Writing into a container
  stays refused on Kiboto OS (SEC-25); its Docker proxy lets that one mount through for exactly this
  locked-down server (`docker_proxy._kiboto_fed_backup`, as for the app scan's Trivy run). The
  password goes to the friend's box only in the sealed answer of `fbk.open`.
- Reachability: no own port. The listener on 8095 forwards `/fed/v1/backup/<account>/...` to the
  account's server and `/fed/v1/tidy/<account>/...` to its tidy server, from the tailnet or a
  friend's tunnel only (the F1 rule). The path must start with the account itself; the server's own
  password check stays. The listener also refuses: everything while the switch is off or the
  account is locked (blocked), everything while paused, writes after the space ended or the trust
  was taken back (reads stay, so the friend can fetch it), writes outside *Accept between*, and more
  than 512 MiB in one request; it paces each account to *At most N Mbit/s*. The friend's box uses
  `rest:http://<friend>:8095/fed/v1/backup/<account>/`; across two Headscale servers restic goes out
  only through the F3 tunnel's proxy (kept in the backup's record; the root service's backup run
  takes it, and the speed limits, from the same record: no new argument).
- The link: `fbk.open` (place, account, password, terms), `fbk.state` (terms, no password),
  `fbk.tidy`, `fbk.tidy_done` (all need *Keep backups*), and `fbk.ended` (the giving box tells the
  other its space ended; needs nothing more than the link). Terms: size, used, hours, speed, paused,
  last tidy, whether snapshots are kept, the end.
- Cooperative limits: the backing-up box's own hours and speed meet the friend's: the lower speed
  (restic `--limit-upload/--limit-download`) and the longest run of hours both allow (the friend's
  when they do not meet). `offsite_backup.run_due` starts such a backup only inside its hours and
  stops a running one at their end; it goes on the next night. The weekly check reads 2 %.
- Used and warnings: the giving box measures the account (inside its server) at the first look and
  after the listener saw writes, never by waking drives on a timer; administrators are told once at
  80 % and once at 95 %, and the friend's box sees the same through `fbk.state`.
- Tidy (decision 4): the backing-up box asks once a month or at 90 % full. The giving box takes a
  snapshot of the folder first, held 30 days (governance), then starts a second server for that
  account without `--append-only`, closed after two hours or when told done. A pool that keeps no
  snapshots refuses unless its administrator ticked *Allow tidying without a snapshot*. The
  backing-up box prunes with its own rules, only after a verified complete backup and not while
  pruning is held (ST-8). *Put back as it was on ...* rolls the folder back to such a snapshot
  (`snapshots.rollback`) in a job, with the servers stopped.
- Watching (the backing-up box, hourly): no backup in 3 days, the friend's box away 7 days, the
  weekly check failed, the newest version it remembers missing there, the space nearly full, the
  space ended; each told once until it clears (event kinds `backup_friend_*`, on the Backup page).
- Seeding by disk: the first copy goes to `/mnt/disks/<disk>/kiboto-friend-seed-<8 hex>` with the
  same key; on the giving box *Take in a disk* copies it into the account (only while it holds no
  backup) with a short-lived container of the same image, no network; then the backing-up box moves
  the backup to the friend's address by itself (or with *It was taken in*).
- The end (decision 8): unpairing, or *Stop giving space*, keeps the backup 30 days read only and
  tells the owner (the friend's box is told when it can be reached, and stops sending); blocking
  locks it at once. The administrator may *Copy to a disk* (still encrypted) or *Delete now*; after
  30 days it is deleted and the server and its password folder go. *Delete now* says so when the
  backup could not be deleted. *Stop backing up* on the backing-up box
  forgets the backup there; its key stays here and the recovery kit opens it.
- Not built in F4: restoring on a fresh box from the friend backup code (F5), several accounts per
  friend's box, choosing another pool for a space already given.

## F5 as built

- `services/fed_code.py` (the code, on the box that backs up), `fed_restore_host.py` (the box that
  keeps a friend's backup), `fed_restore.py` (a new box bringing its backup back), routes under
  `/api/federation/code` and `/api/federation/restore` (`api/fed_restore.py`), a part of its own on Away
  from home under the page's two columns, drawn while Friends' Kiboto is on: two cards side by side on a
  wide page, one column below that (`friends-restore.js`, words in the locale part `fedcode`). No new package,
  container, door operation or download source: restic and the F2 ceremony do it.
- The code: 20 random bytes as 8 groups of 4 Crockford base32 signs and a check group (20 bits of a
  SHA-256 of the bytes), typed with or without dashes, O read as 0, I and L as 1. Made only by a
  superadmin with their own password, only once this box backs up to a friend's box; the answer that
  makes it is the only one that carries it. Kept sealed in `data/federation/friend_code.json` (this
  machine's alone, resealed when the install's key is replaced), never logged, never in a command
  line or an environment, never sent. A notification (`backup_friend_code_unwritten`) comes weekly
  until someone presses *I wrote it down*. Printing draws the sheet in a frame of its own: the code,
  this box and its fingerprint, the friends' boxes and theirs, and what to do.
- HKDF-SHA256 with the friend's box id in the salt and the labels `restic`, `proof` and `find`: the
  restic password of a second key (`restic key add --host kiboto-friend-code`, the password from a
  0600 file), the proof key and a lookup id. Set up at each friend's box in the background and then
  hourly where it is not yet (once the backup is there and not on a seeding disk): the backup's own
  random key goes into the backup once as a version of its own (tag `kiboto-friend-key`, left alone
  by forget, never shown as a version), so the code alone also opens the settings copies sealed with
  it; then the key is added, and `fbk.code` (needs *Keep backups*) gives the friend's box the lookup
  id and the proof key, which it keeps sealed beside the space. The friend's box never gets the code
  and never reads the backup.
- A new code replaces the old: its key is added and its proof sent; the old key is removed in the
  next tidy window (`fed_backup_guest.AFTER_TIDY`), since the friend's server only adds outside it.
  A friend's box that refuses the proof leaves the new key queued for removal the same way.
- The restore invite: on the friend's box, a superadmin (own password) presses *Make a restore
  invite* beside a space whose code is set up. It is an F2 invite (works once, 24 hours, tailnet or
  Headscale) that carries `restore_for` into the pairing, and the pairing keeps the transcript hash.
  The new box takes it under *Restore from a friend's box* (Friends' Kiboto on), both owners compare
  the check numbers, then the code is typed. `fbk.claim` (needs only the link) sends the lookup id
  and an HMAC of `kiboto-fbk-claim-v1|<transcript hash>|<new box id>` keyed by the proof key; within a
  day of pairing, five wrong tries end the pairing's right to claim. When it fits, the space moves to
  the new box (the same folder, server and account, a new account password so the lost box no
  longer signs in, a lock or end lifted), the new box may keep backups there, and the old box key is
  blocked (unpaired at once when it still was, else by the fingerprint kept with the space).
- The new box connects the backup as a friend backup of its own (no schedule until its owner sets
  one), opened with the code's key, then swaps in the backup's own key read from the kept version
  (only when that opens it). The whole-box restore (`openRestoreBox`) brings back the settings (the
  restore permit's password on Kiboto OS: unchanged), then the files and apps. *Bring back folders*
  restores ticked folders of a version into `<a shared folder>/Restored from <box> <date>` by
  default (never into a folder that is there), or back where they were (`--overwrite never`, only
  into folders that are there, inside a shared folder) in one job. For 30 days the new box puts the
  friend's current sign-in back into the backup's record if the old settings brought back the old.
- Not built in F5: a setup-wizard entry for restoring from a friend (the card is on Away from home
  once Friends' Kiboto is on), handing the backup over on a disk without a network path.

## F6 as built

- `services/fed_folders.py` (the sharing box: shares, tickets, this run's certificate),
  `fed_folders_dav.py` (the folder server friends' boxes reach, and the listener's way in),
  `fed_folders_in.py` (the box a folder is shared with), `fed_folders_relay.py` (that box's relay),
  `fed_folders_who.py` (who changed what there), `fed_folders_pipe.py` (unix-socket servers and the
  byte pumps), routes under `/api/federation/folders` (`api/fed_folders.py`), a *Shared folders with
  friends* section in the Friends' Kiboto card (`friends-folders.js`, locale part `fedfold`). Nothing
  runs while Friends' Kiboto is off; nothing is shared until an administrator shares a folder, and the
  friend's box must have the trust *See what is shared with it* (F2). Records:
  `data/federation/folders.json` and `folders_in.json`, not in settings backups.
- Differs from the design above: no `rclone serve webdav` per share and peer and no loopback port.
  The folder server is Kiboto's own (Python, in the web process), on a unix socket in
  `data/federation/run` (0700): no new process to count, no new port, no new package. It speaks the
  part of WebDAV rclone's client uses: OPTIONS, PROPFIND depth 0 and 1, GET/HEAD with one range, PUT
  (to a temporary file, then put in place), MKCOL, DELETE, MOVE inside the same share; COPY,
  PROPPATCH, LOCK and UNLOCK answer 501. Request bodies are never parsed as XML.
- Reachability and pinned TLS: the friend's box asks over the sealed link for a ticket (`fold.open`:
  ticket id, a secret, this run's certificate and the box key's signature over its SHA-256 with the
  prefix `kiboto-fed-v1|fold-tls|`). It then opens a WebSocket to `/fed/v1/fold/<ticket>` on the 8095
  listener (the tailnet or a friend's tunnel only, the F1 rule), which carries a TLS 1.3 connection to
  the folder server; the friend's box trusts that one certificate and nothing else (no names, no
  public CAs), so a compromised Headscale or tunnel sees only TLS. The certificate (ECDSA P-256) is
  made when it is first needed after Kiboto starts, and again after a new box key; its key is in a
  file only for as long as loading it takes. Tickets last 30 minutes and live in memory only, at most
  48 per friend's box (its own oldest goes first, never another box's); their secrets are kept as
  hashes, compared in constant time, and never logged or written down.
- Room: one friend's box carries at most 8 connections at once and all of them together 48; the
  listener has that much more room than calls, pairing and backups (32), so full folders never take
  theirs. The folder server closes a connection whose request headers have not all come within 20
  seconds, and one idle 15 seconds between requests; the relay on the friend's box opens no more than
  8 at once to one box (more wait).
- Every request is checked again inside TLS: the switch on, the friend's box linked with *See what is
  shared with it*, the share there and its folder still the same shared folder, writing only on a
  share to read and change, not while the ransomware guard holds writes. Paths: every part checked
  with lstat, none may be a link (files opened with O_NOFOLLOW), no `..`, the Recycle Bin, a pool's
  snapshot folders (`.zfs`, `.snapshot`, `.snapshots`, in any case: they hold past versions) and
  anything inside an encrypted folder refused. A save without a length stops before the last 64 MB of
  the disk, its part removed. Deletes, a file replaced by a save and a file a move
  replaces go to this box's Recycle Bin with "Jo at Sam's Kiboto" as who deleted them. New files and
  folders are made like the folder they are in (`owned.like_folder`). Each change goes to the shared
  folder's activity record (when that is on, as for SMB and WebDAV; protocol `webdav`, the friend's
  box as the device), always as "<person> at <box>" ("someone at <box>" without a person) and never
  left out by the folder's list of this box's people; the card shows the last one. The ransomware
  guard counts the friend's box itself, whatever person name its requests carry.
- Never shareable: the private folders (homes), an encrypted folder or one holding one, `appdata`,
  `system`, `domains`, `isos`, `kiboto-*` (a friend's backup space included) and Kiboto's protected
  folders.
- Stop sharing, a share made read only, unpairing and blocking (`fed_pairing.ON_UNPAIR`) drop the
  tickets and close the open connections at once; taking the trust back refuses the next request.
  The friend's box is nudged (`fold.nudge`, needs only the link) and lets go of a folder no longer
  shared within a minute; it reads the list (`fold.list`) every 15 minutes otherwise.
- The box a folder is shared with: each folder is one of its cloud folders (ADR 0021), an rclone
  WebDAV remote whose only way out is the relay's unix socket (rclone's `unix_socket` option; its
  password random, obscured in rclone's settings as for every remote, a hash in `folders_in.json`).
  It shows in Files under Cloud as "Holiday 2026 (Den's box)", not under its own *Friends' folders*
  heading; deletes say they go to that box's bin. Nobody may open it until an administrator picks
  people and groups (*Who can open it…* in the card, the cloud folder's access record); not mounted
  again at start. Each person gets the lower of both boxes' levels (`remote_meta.friend_level`); kids
  read at most; guests only when named, to read. A folder given to read is mounted read only. Its
  mount keeps a folder's listing 5 seconds (other cloud folders 30), since the sharing box tells it
  nothing when a file changes there.
- A file changed on the sharing box while rclone still holds its old size: rclone refuses a range
  whose Content-Range names another complete length, asks again for about 40 seconds and then fails
  the read. The relay sends ranges as `bytes a-b/*`, so such a file reads at once as far as rclone
  knows it (whole once the listing is fresh); a file that shrank comes without a Content-Range and
  rclone sees the short read at once. Only a PUT's body goes on through the relay: rclone's PROPFIND
  body is left out together with its Content-Length (the folder server gives every listing the same
  properties).
- The relay asks for tickets as needed (again before one runs out, and after the friend's box
  restarted), checks the certificate's signature against the box key pinned at pairing, and names
  the person of this box who changed a path (`path_access` notes it for 10 minutes once a write is
  allowed) with each change; the sharing box records it, never trusts it. A box that is away answers 502 at
  once; its folders stay, marked away in the card.
- Not built in F6: *Keep it in step here* (F7), COPY and locks, folders shared by name with a
  person rather than a box, more than 40 shares.

## F7 as built

- `services/fed_folders_sync.py` (the box a folder is shared with), routes under
  `/api/federation/folders/in/<id>/sync` (set up or change: PUT; the dry run: POST `/preview`; start:
  POST `/start`; a run now: POST `/run`, a job; stop: DELETE), all for administrators
  (`system:config`); a *Keep it in step here…* part inside each friend's folder in the card
  (`friends-sync.js`, locale part `fedsync`). Off by default: nothing changes on upgrade and nothing
  runs until an administrator sets it up, sees its dry run and starts it. Record:
  `data/federation/folders_sync.json` (not in settings backups); the run history is two-way sync's.
- It reuses the existing two-way sync (`two_way_sync.py`: its command, the dry run, max delete, the
  ransomware pause, Sync Hub's bandwidth limit, its history and notices) against F6's remote and
  relay: no second transport, no new process kind, no new port, no new package. A friend's pair is
  kept in its own record, not in Sync Hub's list, so Sync Hub never edits or runs it.
- Where: a folder inside one of this box's shared folders (by default named "Holiday 2026 (Den's
  box)"); never a private, encrypted or system folder, never through a link (held open as
  below), never inside or around another friend's copy. Everyone who may open that shared folder sees
  the copy, whoever the friend's box lets open the live folder: the form says so.
- A folder given to read and change is a two-way sync; one given to read is a one-way pull
  (`rclone sync` friend → here) that deletes here at most max delete per cent of the files here: the
  dry run stops above it, and each run carries `--max-delete` with that number.
- Conflicts keep both, named after the box: before each run, every file changed on both boxes (the
  dry run's "changed in both paths"; on the first run, the same name with a different size) is kept
  twice. The friend's version is fetched here as `report (Den's box, 2026-12-20).odt` (`, 2` and on
  when that name is taken), then this box's version is sent over the friend's, whose old version goes
  to the Recycle Bin there; the sync then finds both sides the same. Not bisync's own
  `--conflict-suffix`: rclone 1.76 always puts a dot before the suffix and splits it at commas, so
  it can't make these names, and renaming after the run counts as deletes against max delete. The
  first two-way run compares by size only (`--size-only`): a file with the same name and size on both
  boxes is the same file. bisync's own `.path1`/`.path2` copies stay the fallback for anything left.
- File times: each rclone run of a friend's pair says `--webdav-vendor=rclone`, so rclone sends
  `X-OC-Mtime` with each upload; the relay passes it and the folder server sets the file's time
  (whole seconds) before it puts the file in place, answering `X-OC-Mtime: accepted`. Without it each
  upload would take the friend's clock and every run would copy back what it just sent.
- Stopping at once: each run's requests carry `X-Kiboto-Sync: friend-<id>`; the relay refuses those
  of a stopped sync (409 `sync_stopped`, in memory) and never passes the header on. Stopping the
  share, making it read only (for a two-way sync), the folder gone, unpairing and blocking stop it at
  once (`fed_folders_in.CHANGED`, `fed_pairing.ON_UNPAIR`) and the card says why; a stopped one
  keeps its copy here and is set up again (a new dry run first) or removed. A sync that waits (the
  switch off, the friend's box away) says so and catches up later. Cancelling its job stops the run
  the same way. A pull whose box now allows changes says it can be set up again both ways.
- Jobs: each run (every 1, 6, 24 hours or once a week, or *Run now*) is a `cloud_sync` job of the
  normal shape ("Keep Holiday 2026 in step with Den's box", `jobs.t.fedsync`), cancellable. Audit:
  `federation.folder_sync_on`, `_started`, `_off`. The friend's box records each change as
  "someone at <box>" (no person rides with a sync's requests) in the shared folder's activity record,
  friend-marked as for F6. Speed: its own limit (MB/s) or Sync Hub's, the lower wins.
- Hardening (security review, 22 Dec 2026):
  - The folder here is held, not trusted by its path. Setup makes it one folder at a time from the
    shared folder without following a link (`dir_fds.open_dir_nofollow`, each new folder like the one
    it is in). Every dry run and run opens it the same way and checks what it holds: a folder inside
    a shared folder, at the very path recorded (`/proc/self/fd` says where it is), and the same
    folder that path reaches now. A folder moved, replaced or made a link since then stops the sync
    at once (`moved`, said in the card: set it up again) before rclone starts, and a run whose
    folder was swapped while it ran stops the same way when it ends.
  - The two copies kept twice go through that held folder, never through a link: this box's version
    is opened with `O_NOFOLLOW` (a file only) and sent from that open file (`rclone rcat`, its time
    then set to the one the friend's box gave its copy, so the sync finds them equal); the friend's
    version is written into a file this process made there (`O_CREAT|O_EXCL|O_NOFOLLOW`, the folder's
    group and right to write) from `rclone cat`, and removed when the fetch fails. A folder on the
    way that became a link refuses the file, and the run stops before the sync.
  - rclone's answers are read as they come, at most 64 MB of output (1 MB of errors) per command: a
    listing or a dry run past it is ended and says the friend's folder lists more than a run can
    take; a real run goes on with the rest of its output left unread.
  - `X-OC-Mtime` is ASCII digits only (a superscript digit is a refused header, not a server error)
    and never later than a day from now.
  - What a friend sync deletes or replaces here goes to that shared folder's Recycle Bin: bisync
    `--backup-dir1` (a pull: `sync --backup-dir`; the first run's catch-up copy too) into a folder of
    its own there, `<time>_Holiday 2026 (kept in step with Den's box)`, with the bin's note, so the
    bin lists, restores and empties it like any other item. A friend's pair never carries a
    `.RecycleBin` across. The card and the form say so in one line.
- Not built in F7: a sync started from the sharing box, a pair of more than one folder, per-file
  choices in the dry run, more than 500 files kept twice in one run (the rest wait for the next).

## F9 as built

- `services/fed_albums.py` (the sharing box), `services/fed_albums_add.py` (photos a friend's box
  adds), `services/fed_albums_in.py` (the receiving box), routes under `/api/photos/friends`
  (`api/fed_albums.py`). Photos: *With a friend's box* on an album's page (its maker), *From friends'
  boxes* on Albums, a friend's album's page; words in their own locale part (`fedalb`). Nothing runs
  while Friends' Kiboto is off; a box shares nothing until an album's maker shares it, and a
  friend's album is seen by nobody until an administrator picks its people.
- Who shares: only the album's maker (adults and administrators with write rights; kids and guests
  share nothing, an administrator never shares someone else's album), with one friend's box this
  box allows *Sharing* (F2), at *view* or *view and add*. With add, the maker picks the folder for
  added photos (in a shared folder they may change; no links, no private, encrypted or system
  folders) and the room per share: *small* 100 photos / 500 MB, *medium* (the default) 500 photos /
  2 GB, *large* 2000 photos / 10 GB. At most 40 shares on a box, 20 albums from one friend's box.
  Shares in `data/federation/albums.json`, not in settings backups. Security log:
  `federation.album_shared`, `.album_changed`, `.album_unshared`, `.album_photo_added`,
  `.album_photo_removed`.
- What a friend's box sees: the photos the maker could put on a link for outsiders (the ones they
  added and may still open and change, never from another person's private folder; photo access
  on the sharing box still follows file permissions) and the photos that box added; at most 2000.
  Each photo is an opaque id (a salted hash per share): no name, path, date, place or person goes
  over the link, only "added by <person>" for that box's own adds. Pictures are 320 px thumbnails
  and screen-size copies (at most 2048 px, 1600 px when over 2 MB), both decoded to pixels and
  written again as WebP, so no EXIF, GPS, XMP, ICC or face tags leave the box; the receiving box
  checks each picture (WebP, JPEG or PNG, at most 4096 px) and writes it again the same way before
  keeping it. *Download original* is not built.
- The link: `alb.list`, `alb.pull` (the album's items and a digest; "same" when unchanged),
  `alb.thumbs` (12 at a time), `alb.photo` (one screen copy), `alb.put_start`, `alb.put_part`,
  `alb.put_end`, `alb.remove` (all need *Sharing*) and `alb.nudge`. The receiving box asks every
  15 minutes and within a minute after a nudge (a share made, changed or stopped, the album
  changed); it keeps the thumbnails (240 per look, 256 KB each, 600 MB for all friends' albums) so
  browsing wakes neither the sharing box's drives nor the link. Screen copies are asked for when a
  photo is opened and never kept. Away: the album stays with its thumbnails and says since when.
- The receiving box: an administrator sets who sees each album (people or everyone at home) and
  whether they may add; each person gets the lower of both boxes' levels; kids only look; guests
  only when named, and only to look.
- Adding (view and add): a job on the receiving box (*Send photos to <album> on <box>*, at most 50
  photos a time) reads each photo the person may open and sends it in 480 KB pieces with its
  SHA-256 (at most 50 MB a photo, 4 uploads a box, 16 in all, parts kept 10 minutes in
  `data/federation/album_parts`). The sharing box checks the share, its level, the room and the
  ransomware guard at the start and again at the end, then opens the file as a picture: JPEG, PNG,
  WebP or HEIF only, at most 120 megapixels read from its header before anything is decoded (a
  decompression bomb is refused), and verified. It lands in `<add folder>/From <box>'s box/` under
  a cleaned name that never replaces a file: the add folder is opened one component at a time
  without following links and held by descriptor, the box's folder made or opened inside it the
  same way, the file created there exclusively, so a link swapped in leads nowhere. The album item
  is recorded friend-marked (`fed:<box>`, "Den on cellar"); the ransomware guard sees the write as
  the friend's box. A full room refuses the photo and moves the file to the Recycle Bin.
- Taking out: a friend's box takes out only the photos it added (the sharing box checks each id
  against that box's own adds); they go to the sharing box's Recycle Bin.
- Stop sharing, trust taken back, unpairing or blocking: the sharing box refuses the ops at once;
  the receiving box drops the album and its thumbnails at the next look (unpairing at once on both
  boxes, `ON_UNPAIR`), and parts not finished are dropped.
- Not built in F9: *Download original*, albums of the receiving box shared back, moving photos
  between a friend's album and the box's own, editing a friend's photos.

## fed-10 as built

- Finishes friend calendars (F8's "Not built" list). `services/fed_calendar.py` and
  `api/calendar_app.py`; in the window, `cal-fedx.js` with words in their own locale part
  (`fedcalx`), loaded only while a friend's calendar is here or a calendar here is shared with a
  friend's box to change. Nothing changes while Friends' Kiboto is off or nothing is shared, and
  nothing changes on upgrade: an event invites no box until its organizer adds one.
- Invitations: an event of a calendar shared with a friend's box *full details, read and write* may
  invite that box (`boxes` on the event, at most 20; only boxes the calendar is shared with that
  way, refused `fedcal_bad_box` otherwise; picked in the invite list as "Everyone on <box>"). Only
  that box is told the event asks (`ask`), with the answers of its own people, never another box's
  nor anyone's at home. On the friend's box, a person who may change the friend's calendar there
  answers going, maybe or can't come in the event's drawer (`POST /events/{id}/answer`); kids and
  people who only look see the answers and cannot answer. The answer goes over `cal.write`
  (`do: answer`): the sharing box checks the share (full details, read and write; busy only and read
  only are refused as `read_only`) and that the event invites that box (`calendar_not_invited`), and
  keeps it on the event with the person's name, their box and an opaque mark (a hash of their
  account id on their box, never the id), one per person, at most 50 per box. An answer does not
  change the event's version. The organizer sees each box with its people's answers. Answers are
  not sent to phones as attendees.
- Tasks and day notes: a calendar shared with *full details* also sends its tasks (open ones first,
  then the newest; title, notes, due day, done) and day notes (newest days first; day and words),
  at most 1000 of each within the 3 MB a pull may send; never who made them. Busy only sends none.
  The receiving box keeps them on the copy like events (each checked, a bad one left out) and shows
  them in the Tasks list and the day's notes, named with the box. With *read and write*, the people
  this box lets change the calendar add, tick, change and delete them (in the window; tasks also
  from a phone's reminders list), sent with `cal.write` (`kind: task | note`): the sharing box
  checks the share and the fields (tasks: title, notes, due day, done; notes: day and words),
  refuses a change made from an older version ("changed"), and makes it through its own calendar
  store, recorded `fed:<box>` with the person's name; deleted ones go to its Recently deleted for
  30 days. Events, tasks and notes a friend's box made count together against its 2000. A task
  added in the window picks its calendar only while a friend's calendar may be changed. Tasks move
  only between a box's own calendars (`fedcal_move_task`).
- Move to calendar: an event that is there already shows its calendar list as *Move to
  calendar*. Between a box's own calendars it is a change of the event, as before (its invited
  boxes kept when the new calendar is shared with them to change). Into or out of a friend's
  calendar it is a step of its own (`POST /events/{id}/move`; a calendar change across boxes in a
  plain change is refused `fedcal_move`): the drawer saves the other changes first, then moves the
  whole event. It is made in the calendar it goes to (its words, times and repeat; reminders stay
  behind, which the drawer says), then deleted where it was, kept 30 days in that box's Recently
  deleted. Both sides must allow changes for the person; the version the drawer opened is checked
  (409 when it changed since); an event that invites people, boxes or has files is refused
  (`fedcal_move_people`) until they are taken off. When the delete is refused (changed meanwhile, or
  the box can't be reached), the event just made is taken away again and the refusal said.
- Security log: answers and task or note changes from a friend's box are
  `federation.calendar_changed` ("answered an invitation", "add a task", ...), as events are.
- Not built in fed-10: answers from a phone on the friend's box (the window only), a friend's
  event's reminders, moving tasks or day notes across boxes.

## Consequences

- Two boxes trust each other only through keys pinned at pairing, not through the network they
  share; Headscale can be replaced or compromised without exposing data.
- The friend's box is a backup place that cannot delete or read what it keeps, at the cost of a
  monthly tidy window and a snapshot on the friend's side.
- Read and write calendars and albums from the start make F8 and F9 larger than a view-only first
  build, and make the change journal, version checks and the 30-day keeping of deleted events part
  of their first batch rather than a later one.
- RES-9 pairs keep working unchanged while the switch is off; with it on at both ends they move to
  sealed messages without the owners doing anything.
