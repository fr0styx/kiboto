# ADR 0017: Sound and smooth video for a machine's desktop in the browser

- **Status:** Accepted and built (3 Dec 2026, with the owner's answers below): the guacd service, the
  tunnel, the browser's side of Remote desktop (`guacamole-common-js`, vendored) and the native SPICE
  file (see "As built"). Not yet tried on a real machine.
- **Date:** 2026-12-03
- **Decides:** which remote desktop protocol Kiboto adds next to its VNC console, what it ships,
  and when each is used

## Problem

The browser console is noVNC (`@novnc/novnc` 1.7, `frontend/src/components/vm/console.js`) over
QEMU's VNC server on a unix socket (`vm_qemu.py:780`), bridged by `console_proxy`. It always works,
from firmware to installer to desktop, but it has **no sound**, video is choppy, and the screen is
scaled, not resized to the browser (`rfb.resizeSession = false`, `console.js:708`). The create
dialog offers "QXL (SPICE…)" while no SPICE server runs (`create-modal.js:272`).

What ships: Kiboto's image installs `qemu-system-modules-spice` (`Dockerfile:126`); Kiboto OS
installs `qemu-system-x86` with `--no-install-recommends` (`packaging/install.sh:37`), so the SPICE
module is likely missing there. Neither ships a SPICE web client or an RDP gateway.

## What others do

- **Proxmox:** noVNC by default; SPICE through a downloaded `.vv` file for the desktop
  `virt-viewer` (sound, USB redirection); no SPICE in the browser.
- **Unraid:** noVNC; a "SPICE" option for a native client.
- **Synology VMM:** its own HTML5 console (VNC); RDP to Windows guests.
- **Guacamole:** a browser gateway (`guacd`) for RDP, VNC and SSH, with sound and clipboard over
  RDP; used by many self-hosters for exactly this.

## Options

| | Sound | Video | Works before the OS boots | Browser side | Server side |
|---|---|---|---|---|---|
| **noVNC (today)** | no | fair | yes | in Kiboto already | QEMU's VNC |
| **spice-html5** | weak (partly) | fair | yes | an old, little-maintained client | QEMU SPICE module + a WebSocket bridge |
| **RDP through guacd** | yes | good (RDP's own codecs, re-sent as images) | no: needs the guest's RDP server | `guacamole-common-js` | `guacd` (a C daemon) |
| **SPICE file for virt-viewer** | yes | good | yes | none (a native app) | QEMU SPICE module, one TCP port |

## Proposed design

1. **noVNC stays the console**, always there and the only thing that works before the guest's
   own desktop runs. The phase 2 work (resize, clipboard through the guest agent, on-screen keys)
   stays on it.
2. **"Remote desktop" through the browser, for guests that run an RDP server** (Windows Pro and
   later, Linux with `xrdp`): Kiboto starts `guacd` in a container of its own, only while turned on
   (like `kiboto-clamav`, `services/malware_scan.py`), reachable only from Kiboto. Kiboto speaks the
   Guacamole protocol to `guacd` itself over a WebSocket tunnel (the browser never talks to
   `guacd`), with `guacamole-common-js` loaded lazily in the console window, so the first-load
   budget is untouched. The console window gets a switch: **Console (VNC)** / **Remote desktop
   (sound)**. Sound, clipboard, and resize to the window come from RDP.
3. **Fix the false label now:** "QXL (SPICE…)" becomes "QXL" until SPICE is real.
4. **SPICE for a native client, later and optional:** an "Open in a desktop app" button that hands
   out a one-time `.vv` file, with SPICE on a password-protected port for that machine, home
   network and tailnet only. Kiboto OS would need `qemu-system-modules-spice` added.
   **spice-html5 is not chosen:** little maintained, weak sound, and a second web console to keep
   safe.

### How the RDP connection is made

- The guest's address comes from the guest agent or DHCP (phase 2 fixes the stale address).
- The person types the guest account's name and password in the console window each time, or
  saves them for that machine (sealed with `secret_box`, used only by Kiboto to open the
  session). Kiboto never makes accounts inside the guest.
- For a guest on Kiboto's private network (NAT), `guacd` reaches it through Kiboto's own
  forwarding; for a bridged guest, directly.

### Data and APIs

Per machine: `desktop` (`vnc`|`rdp`), `rdp_port` (3389), `rdp_user`, `rdp_secret` (sealed,
optional), `rdp_audio` (on). `POST /api/vms/{id}/desktop/ticket` (single-use, like the console
ticket), `WS /api/vms/{id}/desktop/ws` (Kiboto's tunnel to `guacd`), `PUT /api/vms/desktop`
`{on}` (starts or removes the `guacd` container, confirmed). Console share links (ADR 0016) stay
VNC-only.

### Bandwidth (to measure on a VM before shipping)

Expected order of magnitude: an office desktop well under 1 Mbit/s for either; a playing video
several to tens of Mbit/s (VNC sends changed areas, RDP through guacd re-sends images); sound
about 0.1 to 0.2 Mbit/s. Over the tailnet from outside, a quality setting (image quality, colour
depth, frame rate cap) keeps it usable.

## Safety and privacy

- Off by default: no `guacd` until turned on; per machine, Remote desktop is offered only when the
  machine's RDP port answers.
- `guacd` gets no published port, no host network, all capabilities dropped; only Kiboto connects
  to it. The tunnel opens with a single-use ticket and the same origin checks as the console
  (`api/vms.py:1135-1170`).
- Guest passwords are typed per session or sealed per machine; never logged.
- No root work on the host; nothing touches the pools or wakes drives.

## Editions

Same on Kiboto OS and Companion (both run `guacd` as a container). The native SPICE option needs
`qemu-system-modules-spice` on Kiboto OS; Companion's image has it.

## Effort

**L** (`guacd` lifecycle S, the Guacamole tunnel and its tests M, console window switch and
lazy client M, credentials S). The native SPICE file alone would be **S** to **M**.

## Risks

- A second protocol to keep safe. Mitigation: Kiboto owns the tunnel; `guacd` is unreachable
  otherwise; its image is pinned by digest.
- Windows Home has no RDP server. Mitigation: the page says so; VNC stays.
- `guacamole-common-js` size. Mitigation: loaded only when Remote desktop opens.

## What to test on a VM

- Windows 11 Pro guest (or Debian with `xrdp`): Remote desktop opens in the browser with sound
  (a test tone), clipboard both ways, and resize to the window.
- `guacd` container: no published port; another container on the same host can't reach it.
- The ticket is single-use; a replay is refused.
- Bandwidth: measure a desktop and a playing video with VNC and RDP, at home and over the tailnet.
- Turning it off removes the container; the console still works.

## Owner's answers (3 Dec 2026)

1. RDP through `guacd` first.
2. Kiboto OS adds `qemu-system-modules-spice` (`packaging/install.sh`).
3. Guest passwords are asked each time; "Remember for this machine" is offered, off, and keeps them
   sealed.

## As built

- **guacd:** `services/vm_desktop.py` starts `kiboto-guacd` (`guacamole/guacd:1.6.0`, Apache-2.0,
  the release of the vendored browser client; `scripts/pin_catalog_images.py` lists it, so
  `image_ref.pinned` uses its digest once the release script has recorded it) only while turned on
  (`PUT /api/vm-desktop`, confirmed): no published port (Kiboto's own Docker network; on Docker's
  default bridge a small network, `kiboto-tools`, that Kiboto joins, see `services/tool_network.py`;
  the host's loopback only where Kiboto runs on the machine itself or the host's network). The
  status says "running" only when Kiboto can open a connection to it. All capabilities dropped, `no-new-privileges`, 1 GB memory cap, a
  small `/tmp` in memory. The same container on Kiboto OS and the Companion.
- **Tunnel:** `services/guac_protocol.py` and `services/guac_tunnel.py`: Kiboto selects RDP,
  answers guacd's `args` with its own values (drive, printing, SFTP, uploads and downloads off;
  the guest's certificate is not checked: it is the guest's own), sends the tunnel id the way
  guacamole-common-js's WebSocketTunnel expects, answers its pings, cuts guacd's output at whole
  instructions, and passes on from the browser only input, size, clipboard and acknowledgements.
  `POST /api/vms/{id}/desktop/ticket` (`zdt_`, single use, 60 s; refused by `get_current_session`)
  and `WS /api/vms/{id}/desktop/ws`.
- **Only for bridged machines:** a machine on the private network (QEMU user networking) has no
  address guacd can reach, and C3-1/SET-07 removed every port into such machines, so Remote
  desktop answers "needs the machine on the home network". Forwarding for private-network
  machines needs its own decision.
- **Credentials:** `vm_desktop.json` keeps `user` and `secret` (sealed with `secret_box`, resealed by
  key rotation like every sealed value in the data folder's JSON files); forgotten on request or
  with the machine. A ticked "Remember" is sealed only once the session has opened: the tunnel
  waits for guacd's first `sync` (the first frame, when guacamole-common-js calls the session
  connected) with no `error` before it, so a password the machine refused never replaces a kept
  one. A guest without NLA (xrdp, Windows with NLA off) draws its own login screen before it
  refuses, so a ticket with "Remember" ticked asks guacd for `security: nla`: the machine checks
  the password before anything is drawn, and a machine without NLA cannot remember one (the form
  says so). The remembered account is per machine, so only `vms:manage` or `system:config` may
  open a session with it; anyone else who may use the desktop types the password
  (`remembered_usable` in `GET /api/vms/{id}/desktop`). (4 Dec re-audit, SE-7 and SE-8.)
- **Browser side:** Apache Guacamole's `guacamole-common-js` 1.6.0 (Apache-2.0; the owner agreed to
  add it on 3 Dec) is kept as published in `frontend/vendor/guacamole-common-js/` with its `LICENSE`
  and `NOTICE`: the npm package's `dist/esm/guacamole-common.js`, which is the project's 1.6.0
  sources joined in order with an export added (compared file by file with the `1.6.0` tag of
  apache/guacamole-client). It makes no request of its own besides the tunnel it is given and runs
  no code it receives. Its name, version, licence and SHA-256 are in `scripts/third_party.py`
  (`VENDORED`, checked by `tests/test_third_party.py`) and so in the image's
  `third-party-licences.txt`. Lint, formatting and CodeQL skip `frontend/vendor/`; the type check
  reads `guacamole-common.d.ts` beside it instead. A 1.6 client speaks to guacd 1.5.5 through
  Kiboto's tunnel, which makes the handshake itself.
- **Remote desktop (RDP)** in a machine's console (`vm/rdp-offer.js`): shown when the server says the
  service is on, or to someone who may turn it on (`system:config`). It opens a window of its own
  (`vm/remote-desktop.js`, loaded on the press; the library loads when the window opens, never on
  the first page load): with the service off, an admin's **Turn on Remote desktop** (confirmed);
  for a machine on the private network, what to change; else the account form (asked each time;
  **Remember for this machine** off until ticked; **Forget it** when one is kept). Connect asks
  for a ticket with the window's size, the browser's time zone and the sound formats it plays (when
  the machine's sound is on), then opens `WebSocketTunnel` on the ticket's `ws_path`. Keyboard
  (on the screen while it has focus), mouse and touch go to the machine; Ctrl+Alt+Del has a button;
  text the machine copies goes to this computer's clipboard and **Send my clipboard** hands text
  the other way; the screen scales to the window at once and asks the machine for the new size
  once the window settles (display-update). Errors in words: the service not running, the ticket
  run out, a wrong account or password, no answer on the machine's RDP port, a refused or taken-over
  session, the machine not on the home network (the server's own words). `GET /api/vm-desktop`
  answers `browser_client: true`.
- **SPICE file:** `services/vm_spice.py`, per machine (`PUT /api/vms/{id}/desktop {spice}`, used
  from the next start): `-spice port=61000+n` with no password at all (QEMU refuses every client),
  a sound card (`intel-hda`/`ich9-intel-hda` + `hda-duplex` on a SPICE audiodev) and the SPICE
  agent channel unless the clipboard channel already uses that port name. **Desktop app** in the
  console hands out a `.vv` file (`POST /api/vms/{id}/spice/file`, home network and tailnet only)
  after setting a password that expires in 60 seconds (QMP `set_password`, `expire_password`).
  The SPICE traffic itself is not encrypted (no TLS): the tailnet encrypts it, the home network
  does not. As a Companion the port is reachable only when Kiboto's container uses the host's
  network.
  **Changed by ADR 0031 (21 Dec 2026):** SPICE now listens on a unix socket, not a port; Remote
  Viewer reaches it through Kiboto's web port (CONNECT, TLS from the local authority) on every
  edition, and a browser view with spice-html5 follows, so "spice-html5 is not chosen" above no
  longer holds.
