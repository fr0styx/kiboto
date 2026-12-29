# Network: is it fast enough?

Settings → Network answers two different questions.

## Speed between this device and the NAS

**Test the speed** measures the link between the device in your hand and the NAS: the browser
fetches test data from the NAS for up to 4 seconds, sends some back for up to 4 seconds, and
times five small requests. You get both directions in Mbit/s, the answer time, and one sentence
on what the slower direction is good for.

Nothing leaves your network (or, away from home, the connection you are already using), nothing
is stored, and every signed-in person may run it. A slow result at home nearly always means
Wi-Fi: move closer to the router or use a cable and test again.

## Speed of the internet line

**Test the internet line** measures your home's connection itself, from the NAS. It asks a
service outside your home (Cloudflare's speed test, which sees your home's internet address and
nothing else), so it is off until an administrator turns it on under Settings → Security →
Checks that use the internet. It runs only when you press the button and keeps the last result.

Which one do you need? Films stutter on the sofa but the NAS is at home: the first. Files load
slowly when you are away, or a cloud backup takes days: the second.

## The address without a number (Kiboto OS)

On Kiboto OS, typing `kiboto.local` (or the machine's address) opens Kiboto; no `:8082` is needed. The
browser is sent on to `https://kiboto.local:8082`, and the address bar then shows that. The address
with the number always works, and it is the one to give to other devices and apps.

- **Where:** Settings, Network, Home network, "Open it without a number", under this Kiboto's name.
  On from the start on a new machine; on a machine that already runs Kiboto OS an administrator turns
  it on, and no update ever does. Kiboto Companion does not have it: there the ports belong to the
  system Kiboto runs on.
- **An app always comes first.** Kiboto listens on neither port 80 nor 443. An app or program that
  uses one of them gets its visitors, and Settings and the machine's own screen then say which app it
  is and show the address with the number again.
- **Home network and tailnet only.** From the internet the two ports lead nowhere, also when the
  firewall lets Kiboto's own page through.
- **How:** `kiboto-address.service` loads one rule into the machine's firewall at each start and ends;
  no program of it keeps running. The rule comes and goes with Kiboto itself, and stays away after going
  back to a version from before it. IPv4 only. `systemctl disable --now kiboto-address.service` turns it
  off by hand.

Why the page does not stay at the address without a number, although it could: a browser keeps things
for each address and port, among them the key that goes with a sign-in
([ADR 0025](adr/0025-page-key.md)). An app may take port 80 or 443 tomorrow, and its pages would then
be at that same address and could read what the browser kept there. So nothing of Kiboto is ever served
at it: every request, whatever it asks for, is answered with the same address and `:8082`, in an
answer the browser does not keep. Please leave it that way. With built-in HTTPS off, or while no
certificate can be made, port 80 leads to `http://` and `:8082`, and 443 is closed.

## HTTPS

The web port (8082) answers both `https://` and `http://`. A browser opening a page over plain
`http://` from another device is sent on to `https://` on the same port. Everything else stays on
`http://`: the machine's own calls (the front panel, health checks), curl and scripts, apps and
integrations calling the API, and requests through a proxy. The redirect can
be switched off in Settings, Away from home; HTTPS itself stays on (`KIBOTO_BUILTIN_HTTPS=false`
turns it off for an install behind its own TLS proxy).

The certificate comes from a certificate authority the NAS makes itself, for kiboto.local and its
other `.local` names, its host name, localhost and its home-network addresses (more names with
`KIBOTO_TLS_NAMES`). It lasts 390 days and is made again by itself when the names or addresses
change and 30 days before it runs out. Until a device trusts the authority, its browser says once
that the connection is not private. To stop that, download the authority's certificate from
Settings, Away from home, "Trust this NAS on your devices", and follow the steps there for Windows,
macOS, iPhone and iPad, Android, Linux or Firefox. The authority can vouch only for home-network
names and addresses (name constraints), never for a site on the internet.

With a Let's Encrypt certificate (HTTPS at home, on the same page), the web port serves that
certificate for its name and the machine's own certificate for every other name; the separate
HTTPS port (`KIBOTO_HTTPS_PORT`, 8443) keeps working as before.

