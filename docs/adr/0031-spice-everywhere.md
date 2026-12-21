# ADR 0031: SPICE everywhere (Remote Viewer through the web port, and in the browser)

- **Status:** Accepted (owner's answers of 21 Dec 2026 below). Amends ADR 0017, whose "spice-html5
  is not chosen" no longer holds. Batch B1 built (21 Dec 2026): SPICE on a unix socket, the
  session gate, Remote Viewer through the web port with TLS, the new `.vv` file (see *B1 as
  built*). The other batches are listed at the end. Not yet tried on real hardware (OS
  qualification Q047).
- **Date:** 2026-12-21
- **Decides:** how a machine's SPICE is reached on every edition, how it is kept safe, and what a
  complete SPICE offers (browser view, guest agent, USB, screens, TLS)

## Problem

ADR 0017 added SPICE for a desktop app: the machine listened on `0.0.0.0:61000+n` with a one-minute
password, and Kiboto handed out a `.vv` file pointing at that port. Three gaps followed:

- **Companion:** the port is inside the container and not published, so the file connected only
  when the container used the host's network, which the standard setup does not.
- **Reachability:** QEMU's SPICE listened on every address, loopback included. A guest on private
  networking (slirp) reaches the host's loopback as `10.0.2.2`, and so every other machine's SPICE
  port (password-gated, but listening). C3-1 removed exactly this for VNC.
- **No encryption** on the home network, and no browser client.

## Decisions (owner, 21 Dec 2026; all as recommended)

| # | Question | Chosen |
| --- | --- | --- |
| 1 | How Remote Viewer reaches a machine on every edition | **Through Kiboto's own web port** (8082), TLS, Proxmox-style HTTP CONNECT; no new port. |
| 2 | How the browser library is shipped | **spice-html5 0.3.0, unmodified**, served as separate files, loaded only when opened, with its licence and source link. |
| 3 | Who may open the browser view, from where | **The same people and places as today's VNC console.** |
| 4 | Copy and paste in the browser view | **Yes, text both ways**, Kiboto's own add-on, as the last batch. |
| 5 | USB devices from the viewer's computer | **Off per machine**; whoever manages it can turn on 2 or 4 slots (Remote Viewer only). |
| 6 | More than one screen | **1 to 4 screens per machine**, from its next start (Remote Viewer only). |
| 7 | 3D (GL/virgl) | **Not offered**; 3D stays with passing a whole graphics card. |
| 8 | Image compression | **LZ for all SPICE machines** (the browser library can't read GLZ). |

## Design

### SPICE on a unix socket

A machine with SPICE on starts with `-spice unix=on,addr=<socket dir>/<id>-spice.sock` next to its
VNC socket (`vm_spice.spice_socket`), and no password at all: QEMU refuses every SPICE link until
Kiboto sets one. No TCP listener is left, so neither a slirp guest nor the home network reaches
SPICE except through Kiboto. A machine still running from before keeps its TCP port until it
restarts and gets the old direct file meanwhile (`vm_spice.running_spice` tells the two apart by
`query-spice`).

### Sessions (`services/spice_gate.py`)

- **A ticket** (`zsp_` + 32 hex) is valid 60 seconds until first use. Issuing it sets a fresh QEMU
  password that expires in 60 seconds (`set_password` with `connected=keep`, `expire_password +60`)
  and closes the machine's older session: SPICE serves one viewer, the newest wins ("taken over").
- **The first connection** with the ticket must be SPICE's main channel (`REDQ`, then the link
  message's channel type 1, read from the first 22 bytes before anything is piped). The ticket then
  is the session; the password stops expiring (`expire_password never`), since sound, display and
  USB channels join later.
- **More connections** join only while the main channel lives, only from the session's address, at
  most 24, and never a second main channel.
- **When main closes**, every other channel closes, the password is replaced by one nobody knows
  (already expired) unless a newer session holds the machine, and `vm_desktop.spice_session` is
  audited with kind, address and seconds. The machine's page names who has it open
  (`vm_viewers`). A machine that stops ends its pipes.
- Tickets and passwords are never logged; the password travels only inside TLS or HTTPS.

### Remote Viewer through the web port

- `web_front.DualListener` peeks at each new connection: a first byte `C` followed by `CONNECT `
  (looked at for up to 2 seconds) goes to `spice_gate.connect_handler`; anything else to uvicorn as
  before (uvicorn refused CONNECT, so nothing is lost).
- The handler reads at most 4 KB in 5 seconds, accepts only
  `CONNECT kb-<32 hex>[:port] HTTP/1.0|1.1` from the home network or the tailnet (judged on the
  socket's own peer: a CONNECT never comes through Kiboto's reverse-proxy chain), answers 200, and
  speaks TLS (1.2 or later, 15-second handshake) with **its own certificate** `CN=Kiboto SPICE`
  from the machine's local authority (`local_tls.ensure_spice`, made again when the authority
  changes or 30 days before it ends). The target is always that ticket's machine's socket; the host
  and port in the line are never dialled. Refusals answer 400, 403, 410 or 503; 20 refusals from an
  address in 5 minutes refuse it for 10.
- The `.vv` file (`POST /api/vms/{id}/spice/file`, home network and tailnet only, 10 per minute per
  person) carries `host=kb-<ticket>`, `proxy=http://<the address the browser used>:<its port>`,
  `ca=` the authority's certificate, `host-subject=CN=Kiboto SPICE`, `secure-channels=all` and the
  one-time password. An IPv6 address becomes the home IPv4 (Remote Viewer can't read IPv6 in
  `proxy=`). Through someone's own reverse proxy the file is refused with words (a CONNECT can't pass
  it), and so it is while built-in HTTPS is off (no CONNECT on a plain port).

### What stays as it was

Nothing turns on by itself; machines with SPICE on use the socket from their next start. No new
port, package, container, host-door operation or outside service. The compose files and the Unraid
template are unchanged.

## B1 as built (21 Dec 2026)

`vm_spice` (socket, `running_spice`, password keep and drop, `vv_through_kiboto`), `spice_gate`
(tickets, sessions, the CONNECT handler, TLS), `local_tls.ensure_spice`, `web_front` (the CONNECT
hand-over), the `.vv` route, words for the two new refusals in five languages, and tests
(`tests/test_spice_gate.py`: link parsing, ticket life, one viewer, the password's life, a real
CONNECT and TLS handshake through the listener checked against the authority and the name, a wrong
authority refused, never a general proxy, the failure limit, the file's contents).

## Batches

| # | What | State |
| --- | --- | --- |
| B1 | SPICE on a unix socket, the gate, CONNECT + TLS on the web port, the new `.vv` file | built |
| B2 | Browser "Screen with sound": spice-html5 0.3.0 vendored, WebSocket path, window, absolute pointer, LZ | next |
| B3 | Guest tools hints (`spice-vdagent`, Windows disc) | later |
| B4 | USB redirect slots, more screens | later |
| B5 | Copy and paste in the browser (Kiboto's own add-on) | later |

## Consequences

- The Companion's standard setup gets a working Remote Viewer, encrypted, through the port it
  already publishes.
- Remote Viewer for macOS has no maintained build; the browser view (B2) is the answer there.
- SPICE traffic passes through Kiboto's Python process (64 KB reads, nothing parsed after the link
  header); its cost at 1080p is measured in the trial.
