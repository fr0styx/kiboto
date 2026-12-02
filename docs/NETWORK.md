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

