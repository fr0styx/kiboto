# ADR 0029: This NAS's own remote access server (Headscale)

- **Status:** Accepted (owner's answers of 20 Dec 2026 below). H1 and H2 built (20-21 Dec 2026),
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

## Still to build

| Batch | What |
| --- | --- |
| H3 | The NAS joins its own tailnet (tagged key, loopback name), Tailscale profiles and switching back, "This Kiboto" in Use from anywhere |
| H4 | People and devices: user sync, the policy with its own tests, Add a device, My devices, remove and expire |
| H5 | Backups and upgrades (stop, copy, start; sealed copy in the settings backup; pinned upgrade with rollback) |
| H6 | Subnet router and exit node (admin-only), MagicDNS names on the card |
| H7 | Federation hooks (`tag:fed-*`, its grants, the federation port) with ADR 0028 |
| H8 | The move to 0.30 (its API on the socket, pending sign-ins, certificate reload by SIGHUP) |

H1 to H4 ship together as "Remote access server (Beta)", off by default; H5 lands before it leaves
Beta. A trial on a real router (forwarding, NAT loopback, the phone test over mobile data) is
OS qualification row Q103.
