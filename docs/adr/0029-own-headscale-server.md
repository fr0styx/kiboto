# ADR 0029: This NAS's own remote access server (Headscale)

- **Status:** Accepted (owner's answers of 20 Dec 2026 below). H1 to H6 built (20-21 Dec 2026),
  off by default: see *As built*. The other batches are listed at the end.
- **Date:** 2026-12-21
- **Decides:** how Kiboto runs its own Headscale control server with its own relay, how its name,
  certificate and router ports are set up and tested, who on the tailnet reaches what, and the
  order it is built in

## Problem

"Use from anywhere" works today through Tailscale's own service, a Headscale server somewhere
else, or NetBird. A household that wants no outside account for its private network needs the
sign-in server on the NAS itself. That server is reached from the internet (TCP 443, and UDP 3478
for its relay's STUN), so it needs a public name with a certificate, two router ports, and a way to
tell whether those ports really reach the NAS, without sending the home's address to a third party.

Earlier decisions that bind this one (15 Dec 2026): Headscale on the box with its embedded relay
(DERP), off by default; setup explains and tests the router ports and falls back to Tailscale's
public relays; federation (ADR 0028) reaches other boxes only through Headscale; new dependencies,
containers or root (door) operations need the owner's OK.

## Decisions (owner, 20 Dec 2026)

| # | Question | Chosen |
| --- | --- | --- |
| 1 | How it is delivered | **The official image** `ghcr.io/juanfont/headscale` (BSD-3), pinned by digest in each Kiboto release, made into a container only when turned on; host network and `NET_BIND_SERVICE`, after an admin's password on Kiboto OS. A new container, approved; **no new door operation**. |
| 2 | Which Headscale version | **Build on 0.29.8** with calls that also exist on 0.30 (`/api/v1`-shaped), a config written per minor version; move to 0.30 when it is final (batch H8). |
| 3 | Name and certificate | **The Dynamic DNS name on port 443**, with a **second Let's Encrypt certificate** (its own key) from Kiboto's own DNS-01 client. A Dynamic DNS name is required. |
| 4 | Tailscale's public relays | **Always listed** beside the box's own relay; the own region is preferred. |
| 5 | Who reaches what | Admins everything; adults the NAS's web, apps and files plus their own devices; kids the NAS's web and apps only; guests no devices. Subnet router and exit node off, admin-only when turned on. |
| 6 | A NAS already on a Tailscale account | **Switch as a second Tailscale profile**, after listing what stops (Funnel share links, family portal, apps from anywhere, share invites, `ts.net` HTTPS), with a one-tap way back. |
| 7 | How the router ports are tested from outside | **The phone test** (no third party): a page opened at home, Wi-Fi turned off, Test tapped; plus the checks the box makes by itself. |
| 8 | How long devices stay signed in | **No forced re-login** (`expiry 0`), with "last seen", a warning after 90 days unseen and one-tap remove. |

## Why

- **A container, not a package.** One path for both editions: the Companion (Kiboto in a
  container beside another NAS system) cannot install host packages, and a binary inside Kiboto's
  image would cost everyone ~50 MB. The container gets nothing it does not need: every capability
  dropped but binding 443, a read-only root, no new privileges, 256 MiB, its own four folders and
  never the Docker socket. Headscale signs nothing; the digest pin inside Kiboto's own signed
  release is the trust, reviewed when it moves.
- **Kiboto's own certificate client.** The certificate exists before any router port is opened,
  so the port test runs against a real certificate, and failed setups never burn Let's Encrypt's
  failed-validation limit. The web page's key is never mounted into the container.
- **Kiboto reaches the server only on this machine.** 0.29: its command line inside the container
  (gRPC over the unix socket); 0.30: its API on the same socket. There is no API key to leak.
- **The phone test.** An outside probe needs a server on the internet that Kiboto runs, or a
  third-party port-check site: either learns the home's address. A phone on mobile data is outside
  already. It only has to be told when to look.

## How the router step works (H2)

The setup window on *Away from home* has three steps: **Your address** (Dynamic DNS), **The server**
(its certificate, then its container) and **Your router**. Nothing reaches the internet until the
person allows the two ports in Kiboto's firewall (the `headscale` service, which counts only while
the server is on) and forwards them on the router.

What the NAS checks by itself (`services/headscale_checks.py`, `GET /api/network/headscale/checks`),
each with a verdict (works, look at this, fix this, not checked):

1. **The server** answers on this machine at `https://<name>/health` with a certificate phones trust
   (from a Companion on Docker's own network, through the host's gateway), and its STUN answers on
   UDP 3478 (a Binding Request, RFC 5389, read with every length checked).
2. **The firewall** lets the outside reach both ports, is off, or is not Kiboto's (then the page
   says to allow them there).
3. **No other program** holds 443 or 3478 while the server does not answer.
4. **The address:** the home's internet address (what Dynamic DNS published) is not a carrier's
   shared address (100.64.0.0/10), and is the router's own internet address, read from the router
   over UPnP-IGD (`GetExternalIPAddress`, `services/upnp_wan.py`). A shared or private router
   address means CGNAT or a second router: forwarding cannot work over IPv4, said plainly, with the
   NAS's own global IPv6 address offered where it has one. The UPnP read is read only: Kiboto never
   adds a port mapping. Only a router at a home address is asked, and only at addresses on that
   router; descriptions with a DOCTYPE are refused, answers are capped in size and time.
5. **Tailscale's own report** (`tailscale netcheck`), where Tailscale runs on the NAS: UDP out, and
   a "hard" NAT warns that relays carry more.
6. **NAT loopback:** the NAS reaches itself at the home's internet address on 443 and 3478. Failing
   is not fatal; phones at home then need a local DNS answer for the name.

**The phone test** (`/port-test/`): the window shows a QR code of this NAS's own address. The
phone, at home and signed in as an administrator, opens the page, which learns the name. With Wi-Fi
off (the page first checks the NAS no longer answers, or the test would only test home), Test runs:

- `fetch("https://<name>/health", {mode: "no-cors"})` resolves: TCP 443 reaches the server and the
  certificate is trusted (a refused connection or a bad certificate rejects; an opaque answer is
  enough). The page is served with its own content policy, which adds exactly `https://<name>` to
  `connect-src`.
- `RTCPeerConnection` with only `stun:<name>:3478` gathers a server-reflexive (`srflx`) candidate:
  UDP 3478 answers.

The result is kept in the tab and sent (`POST /api/network/headscale/port-test`) once Wi-Fi is back;
the setup window shows it (kept a day). The page signs in like any Kiboto page (cookie and page
key), so no new public route or token exists.

## How the NAS joins its own network (H3)

The setup window's last step, **This NAS**, and a choice in *Use from anywhere* ("This NAS's own
server"), for administrators, while the server runs (`services/headscale_join.py`,
`/api/network/headscale/join` and `/back`):

- **Its own identity.** The NAS joins as a **tagged** device (`tag:nas`), never as a person's
  account: a single-use key that lasts five minutes, made on this machine, pre-approved. Tagged
  devices do not expire.
- **The key never shows.** It is written as a file (0600) into Tailscale's own state folder and
  handed over as `--auth-key=file:<path>`; the file is removed at once and the key expired after
  use. It is in no command line, environment, setting, log, error or answer (tests check each).
- **Reaching itself.** Tailscale's container gets `ExtraHosts <name>:127.0.0.1`, so the NAS signs in
  and relays over its own loopback with the real certificate, whatever the router does. Only a
  container Kiboto made is made again for this (the same image, folders, device and powers; an old
  `TS_AUTHKEY` left out; on Kiboto OS after an admin's password), and it then signs in at start only
  when signed out (`TS_AUTH_ONCE`), so a restart keeps the profile it was switched to. A container
  someone else made is left alone (NAT loopback must work then); a Tailscale of the host's own
  (Unraid's plugin) is never touched: the step shows the one command instead. Where Tailscale is not
  here yet, Kiboto puts its container here first, already with the loopback name.
- **An existing login is never changed.** Joining is `tailscale login`, which always starts a new
  profile; the old one is kept. **Go back to Tailscale** (one tap, in the step and on the card) is
  `tailscale switch` to it, with its login server and its two kept switches; joining again only
  switches back. Turning the server off takes a NAS that is on it back the same way. Before
  switching, the step lists what stops while the NAS is on its own server, each marked when in use
  now (read live): Funnel share links, the family portal, apps from anywhere, Tailscale share
  invites, the `ts.net` HTTPS addresses, and devices still on the Tailscale account.
- **Asked from home only.** Switching moves the NAS to another private network, so a request that
  came over a private network is refused (it would cut itself off). Both switches are in the
  security log.
- **Words elsewhere.** Family access and Funnel's steps say that share invites and Funnel are
  Tailscale's services while the NAS is on its own server, and where to go back. Pairing boxes
  (fleet) accepts the own network's names (`<box>.<nas>.internal`) while the server is on.

No new container image, package or root operation: the Tailscale image is the one Kiboto already
uses; recreating it goes through the existing Docker guard and admin-password flow.

## People and their devices (H4)

`services/headscale_policy.py`, `services/headscale_devices.py`, `/api/network/headscale/devices`:

- **One Headscale user per person**, `kb-<Kiboto user id>` (a rename changes nothing), made on their
  first device. Kiboto is the only writer: at start, every 15 minutes and after every change to the
  people it makes Headscale match. A person removed from Kiboto loses their devices and their
  Headscale user; a person turned off, or given a role without devices (guest, helper), has their
  devices signed out at once.
- **Access rules by role** (decision 5), written by Kiboto into `policy.hujson`:

  | Group | Roles | Reaches |
  | --- | --- | --- |
  | admins | superadmin, admin | everything on the network |
  | adults | every other role with devices | the NAS's web page (443, Kiboto's ports), its apps (each app the private network may reach, through its sign-in gate where it has one; Immich), its files (SMB, NFS, WebDAV, SFTP); their own other devices |
  | kids | kid (and a role Kiboto does not know) | the NAS's web page and apps; not each other |
  | none | guest, helper | no devices |

  The NAS (`tag:nas`, owned by the admins' group) reaches nothing. The home network and the exit
  node stay off until an administrator turns one on (batch H6); the generator then grants them to the
  admins' group only, with `autoApprovers` for `tag:nas`.
- **The rules test themselves.** Each group with a person who has a device gets a `tests` entry
  (once the NAS is on the network): a kid reaches the web page and is refused SMB and SSH, an
  adult reaches SMB and is refused SSH, an admin reaches all three. A refusal is never one the
  grants would allow (an app on port 22 stays reachable). Kiboto writes the rules beside the live
  ones, has Headscale check them (`policy check`), and only then puts them in place and tells the
  server (SIGHUP). Refused rules leave the old ones in force and are shown on the person's page.
  Each write keeps the friends' boxes of the live rules exactly as Friends' Kiboto wrote them (their
  `tag:kb-fed-*` owners and grants, ADR 0028 F3), and nothing more: a device sync never cuts a friend's
  box off and never brings back one that was removed. The two writers share one lock on the file.
- **Add a device** (My account › Devices away from home for adults and administrators; People › a
  person for administrators, the only way for a kid's): a 15-minute window with a single-use,
  pre-approved key of that person's. The key is in the answer that opened the window only (no-store),
  never kept (only its id), logged, in the security log or in an error; closing the window, or its
  end, expires an unused key, and a new window closes the old one. The window shows the server's
  address as a QR code and text, steps for Android, iPhone/iPad, Mac, Windows, Linux and Apple TV, the
  command with the key for computers, and the key's QR code on the person's own screen only. A device
  that signs in on a web page (iPhone, Apple TV) shows a link: pasted into the open window, Kiboto
  registers that device to the person (a link to another server is refused). The window sees the
  device that joins and closes.
- **Devices stay signed in** (decision 8): each shows when it was last seen; one not seen for 90
  days is marked; Remove (one device, or all of a person's for an administrator) deletes it.
- **Security log:** a window opened, a device joined, added by link, removed; devices signed out or
  deleted when a person was turned off or removed.

## Backups and upgrades (H5)

`services/headscale_copy.py`, `services/headscale_upgrade.py`, `POST /api/network/headscale/upgrade`:

- **Stop, copy, start.** Before a settings backup Kiboto stops the server for a moment, copies its
  settings (`etc`), its certificate (`tls`) and its database with its noise and relay keys (`lib`), and
  starts it again; devices' tunnels keep running. `lib`'s files are the server's own (root in its
  container, keys 0600), so they are read through Docker's archive of the container's folder, which
  works while it is stopped. A copy made within the hour, or one nothing changed since, is used again:
  the nightly backups stop the server once at most. A copy that fails is said on the server's step and
  the backup goes on with the copy before it.
- **Sealed in the settings backup.** The copy is sealed with the install's key (`secret_box`) into
  `headscale/copy.sealed`. A settings backup carries only that and `state.json` from the server's
  folder, never its live files, and a restore takes back only those two: a plain backup holds none of
  the server's keys in the clear, and an encrypted one carries the install's key that opens the copy.
  Before H5 the live files went into backups, and on Kiboto OS the server's 0600 keys could not be read,
  so a backup failed once the server had run.
- **Restored with the settings.** A restore that brings the copy back leaves a mark; the scheduler's next
  look stops the server, empties `lib` (a newer write-ahead log must not be read into the copy's
  database), writes the copy's files readable (and in `lib` writable) by the server's group only, and
  starts it again if it ran. On new hardware the files wait in place and the server's step starts it
  again. A copy sealed by another install (a plain backup) or made by a newer Headscale than this Kiboto
  pins is not put in place, and the step says why.
- **The pinned upgrade.** A Kiboto release that moves the pin changes nothing by itself: the server's
  step offers **Update** (on Kiboto OS after an admin's password; asked from home only), and turning it
  on again takes the same path. The new version is checked first (its image downloaded by its digest
  must be exactly the pinned one; Kiboto's settings for its minor version pass their check); then the
  server is stopped, its state copied and sealed (also kept as `before-upgrade.sealed`), and its
  container renamed, not removed. The new container is made from the same request as turning it on and
  must answer within 90 seconds and say the pinned version. If it does not, it goes back by itself: the
  new container removed, the copy put back (the new version may have changed the database already), the
  old container named again and started. The step says why: the exit code and the last error line, with
  anything like a key taken out. Both outcomes are in the security log (`headscale.upgraded`,
  `headscale.upgrade_failed`). On success the old container is removed; its image stays until Docker's
  own clean-up.

## Rejected

- A bundled binary or `.deb` (Companion gets nothing; +50 MB for everyone, or a new door op for a
  systemd unit).
- Headscale's own ACME (TLS-ALPN-01 needs 443 forwarded first; HTTP-01 needs port 80 as well;
  0.30's DNS-01 leaves DuckDNS out and puts the provider token into the container).
- An outside port probe on kiboto.net or a third-party site (the home's address leaves the house).
- Adding port mappings over UPnP (a NAS that opens its own router is a door nobody watches).
- A test link token for the phone page (a new public route; the page asks the normal sign-in).

## As built

- **H1** (20 Dec 2026): the container (pin, mounts, caps, password flow), the config writer for
  0.29 and 0.30 with a refusal check, its state folders, start, stop and health, the local
  adapter, the second certificate and its renewal, the firewall's `headscale` service id, the
  exposure summary's row. Off by default.
- **H2** (21 Dec 2026): the setup window (card on *Away from home*, administrators only), the
  box-side checks above, the UPnP read, NAT loopback, the phone test and its page, words in five
  languages (a locale part of their own, `hsetup`).
- **H3** (21 Dec 2026): the NAS joins as a tagged device with a key handed over as a file, the
  loopback name on Tailscale's container, Tailscale profiles with one-tap going back, what stops
  listed before switching, "This NAS's own server" in Use from anywhere, the Funnel and share-invite
  words, fleet names (see *How the NAS joins its own network*). Words in a locale part of their own,
  `hsjoin`.
- **H4** (21 Dec 2026): people and their devices (see *People and their devices*): user sync,
  access rules by role with their own tests, Add a device with a one-time key or a pasted sign-in
  link, My account's list and a person's page in People, remove, the 90-day mark, security-log
  lines. Words in a locale part of their own, `hsdev`.
- **H5** (21 Dec 2026): backups and upgrades (see *Backups and upgrades*): stop, copy, start; the sealed
  copy in the settings backup and put back after a restore; the pinned upgrade with its checks, the old
  container and copy kept, and going back by itself. Words in a locale part of their own, `hskeep`.
- **H6** (21 Dec 2026): the home network (subnet router) and the home internet (exit node) for
  administrators, each off until an administrator turns it on from the server's card in *Away from
  home* (`POST /api/network/headscale/offer`). The switches are kept beside the server's address in
  Tailscale's settings (`own_server`), so they count only while Tailscale is signed in to this server:
  `tailscale set --advertise-routes --advertise-exit-node` on turning and after each restart, and the
  Tailscale account's own kept routes and exit node are not applied there. The home networks offered
  are the NAS's own private IPv4 networks (never the tailnet's range). The rules grant them to the
  admins' group only (adults, kids and guests unchanged) and Kiboto approves exactly what is on with
  `headscale nodes approve-routes` (an empty list takes them away), again at each device sync; a NAS
  device of an earlier join loses its approvals. Turning the server off turns both off and withdraws
  them at once. While the NAS is on its own server, the Tailscale card's own route and exit switches
  answer 409 (`own_server`). The card also lists the MagicDNS names (`<device>.<nas name>.internal`,
  the NAS first, eight others at most). Words in a locale part of their own, `hsoffer`.
- **Pin move** (22 Dec 2026): the pin moved from 0.29.8 to the patch release 0.29.9 (a newer Go and
  dependencies, no database or config change), by its image index digest as before. A server made from
  0.29.8 keeps running it until an administrator taps Update, which takes the H5 path with its way back.

## Still to build

| Batch | What |
| --- | --- |
| H7 | Federation hooks: built with ADR 0028 F3 (21 Dec 2026) as `tag:kb-fed-<8 hex>`, its two grants on the federation port and single-use keys for it, written by `services/fed_headscale.py` after `headscale policy check` |
| H8 | The move to 0.30 (its API on the socket, pending sign-ins, certificate reload by SIGHUP) |

H1 to H4 ship together as "Remote access server (Beta)", off by default; H5 (built) lands before it
leaves Beta. A trial on a real router (forwarding, NAT loopback, the phone test over mobile data, the NAS
joining and switching back) is OS qualification row Q103.
