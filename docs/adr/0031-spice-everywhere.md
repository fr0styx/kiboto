# ADR 0031: SPICE everywhere (Remote Viewer through the web port, and in the browser)

- **Status:** Accepted (owner's answers of 21 Dec 2026 below). Amends ADR 0017, whose "spice-html5
  is not chosen" no longer holds. Batch B1 built (21 Dec 2026): SPICE on a unix socket, the
  session gate, Remote Viewer through the web port with TLS, the new `.vv` file (see *B1 as
  built*). B2 (the browser view), B3 (the SPICE guest agent's hints), B4 (USB devices from
  the viewer's computer, more screens), B5 (copy and paste of text in the browser) and B6 (the
  Clipboard panel, also in the console) are built too.
  The batches are listed at the end. Not yet tried on real hardware (OS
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

## B2 as built (21 Dec 2026)

- spice-html5 0.3.0 (the freedesktop.org tag `spice-html5-0.3.0`; the Debian orig tarball's SHA-256
  checked and its contents identical to the tag's) is kept unmodified in
  `frontend/vendor/spice-html5-0.3.0/`: `src/` with `src/thirdparty/`, `COPYING`,
  `COPYING.LESSER` and `README`. The build copies it as it is to `static/vendor/` (a small plugin in
  `vite.config.mjs`); it is never bundled, and
  `frontend/vendor/spice-html5-0.3.0.sha256` lists every file's SHA-256 (a test checks them). The
  module loads with `import()` only when the window connects.
- `POST /api/vms/{id}/spice/ticket` (the console's rights, 10 a minute per person like the file)
  issues a `browser` session in `spice_gate` and answers the ticket, the WebSocket path and the
  session's password (in the answer, never in an address). A machine still on its old TCP port says
  "restart once". `WS /api/vms/{id}/spice/ws?ticket=zsp_…` checks the ticket's machine and kind
  (a browser ticket opens no CONNECT, an app ticket no WebSocket), the page's origin and the address,
  accepts the `binary` subprotocol and hands each channel to `spice_gate.attach`; a refusal closes
  with 1008 and the gate's reason.
- QEMU's SPICE gets `image-compression=auto_lz,jpeg-wan-compression=auto,
  zlib-glz-wan-compression=never,playback-compression=on` (spice-html5 has no GLZ), and a machine
  with SPICE on gets a USB tablet after its USB controller, so the pointer is absolute.
- `components/vm/spice-view.js`: Screen with sound in the console's More (shown when SPICE is on, or
  to `vms:manage` to turn it on), one window at a time, Connect / Ctrl+Alt+Del / Full screen /
  Disconnect, the screen at the machine's own size (no scaling, so the pointer lands true; a larger
  screen scrolls) and following the window through the guest agent, words for each way it can end.
  Its words are the `vmspice` locale part.

## B3 as built (21 Dec 2026)

- `vm_guest_tools.spice_agent(vm)` says how the SPICE guest agent goes in: for Linux the one line
  for the machine's family (`spice-vdagent` on apt, dnf, zypper, apk and pacman; Debian and Ubuntu
  start it with each desktop session, the others enable `spice-vdagentd`), every family's line when
  the family is not known, and for Windows the guest tools disc's `virtio-win-guest-tools.exe`
  (which also brings the QXL display driver). BSD and other systems get none.
- `GET /api/vms/{id}/desktop` carries it as `spice_agent`, and the browser ticket's answer as
  `agent`. Neither names anything secret.
- Screen with sound shows it under its toolbar when no agent has answered 10 seconds after the
  screen opened, with a Copy for each line; the Desktop app dialog shows it while SPICE is on. The
  dialog also says Remote Viewer is for Windows and Linux and that a Mac uses the browser view.
- The words are a locale part of their own (`vmspx`, `components/vm/spice-extras.js`), shared by
  both windows.

## B4 as built (21 Dec 2026)

- Two settings per machine in `vm_desktop.json`, set in the Desktop app dialog by those who manage
  machines (`PUT /api/vms/{id}/desktop`, audited `vm_desktop.spice_options`), used from the next
  start, and carried by the machine's backup: `spice_usb` 0 (the default), 2 or 4, and
  `spice_screens` 1 (the default) to 4. The API refuses any other value; a kept value outside them
  reads as 0 or 1. Nothing is added to a machine unless SPICE is on and QEMU has its SPICE module.
- **USB redirection:** per slot `-chardev spicevmc,id=kbusbr<i>,name=usbredir` and
  `-device usb-redir,chardev=kbusbr<i>,id=kbusbrd<i>,bus=xhci.0`, after the controller and the
  tablet. `qemu-xhci` has 4 ports (its `p2` and `p3` share them); `vm_usb.controller` keeps the plain
  controller while the machine's passthrough entries, the tablet and the slots fit, and otherwise
  gives it two more ports than they need, at least 8 and at most 15. The `.vv` file of a machine
  running with slots (`query-chardev` names them) says `enable-usbredir=1` and
  `enable-usb-autoshare=0`, so only a device the viewer picks goes to the machine. The browser view
  has no USB (spice-html5 has no usbredir channel) and says so.
- **Screens** (`vm_spice.screen_layout`): a Linux machine on virtio gets
  `-vga none -device virtio-vga,id=kbvga0,max_outputs=<n>`, on QXL
  `-vga none -device qxl-vga,id=kbvga0,max_outputs=<n>`; Windows on QXL keeps its `-vga qxl` and
  gets one more `qxl` card per further screen (`vgamem_mb=16`; QXL-WDDM-DOD drives one head per
  card), whose memory (128 MB each) the start check counts. Standard VGA, no display, Windows on
  virtio (its driver shows one screen) and a machine whose screen is its own graphics card keep
  their display as it was; the dialog says why. The browser view and the console show the first
  screen, and the browser view says so for a machine with more.

## B5 as built (21 Dec 2026)

- Copy and paste of text in Screen with sound, Kiboto's own add-on
  (`components/vm/spice-clipboard.js`); spice-html5's files stay unmodified (their SHA-256 list is
  unchanged). On the one connection it is given (never the library's prototypes) it replaces
  `announce_agent_capabilities`, so the browser announces clipboard by demand beside the library's
  three capabilities, and puts itself in front of `process_channel_message` for the main channel's
  agent data: GRAB, REQUEST, CLIPBOARD and RELEASE of `VD_AGENT_CLIPBOARD_UTF8_TEXT` only, put
  together again when the agent sends them in pieces (2 KB each); the library's own agent messages
  go on to it as before, and the rest of a long one no longer reaches it as a message. Pictures and
  the primary selection are never asked for (no selection capability).
- **Text only, at most 256 KB of UTF-8 each way.** An agent that can (`VD_AGENT_CAP_MAX_CLIPBOARD`)
  is told the cap; more from the machine is dropped as it arrives and the window says so; more from
  the browser is refused with words. Windows guests (`GUEST_LINEEND_CRLF`) get CRLF line ends and
  give back plain ones.
- **Browser to machine, only on a press.** The toolbar's *Paste text* (shown where the browser has
  `navigator.clipboard.readText`, so HTTPS or the computer's own address) reads the clipboard and
  offers it to the machine; a toast says to paste with Ctrl+V there. Ctrl+V (Ctrl+Shift+V too) on
  the screen is held back from the library; the browser's own paste event then hands its text over
  (also on plain HTTP), the machine takes it, and 150 ms later V goes to the machine with Ctrl still
  held. A Mac's Cmd+V does the same with the Windows key let go and Ctrl+V pressed (the machine is a
  PC). When the browser sends no paste event within 400 ms, the key goes on as typed and the machine
  pastes what it has, as before.
- **Machine to browser.** What the machine copies is fetched into the window and written to the
  computer's clipboard only while this window has the focus and the browser grants
  `clipboard-write` (Chrome does on HTTPS); otherwise the toolbar says the machine copied text and
  offers *Copy to this computer* (a press, so it also works on plain HTTP). Nothing is read or
  written in the background, and the text goes with the connection.
- **Who:** only people with the scopes that open the screen (`vms:write`, `vms:manage`,
  `vms:console`, `system:config`); anyone else's session never announces the clipboard, so the agent
  sends nothing. No setting, nothing on the server: the clipboard travels inside the SPICE channel
  the gate already pipes, and a machine without the guest agent (or one without clipboard by
  demand) behaves as before.
- Its words are a locale part of their own (`vmclip`). The guest agent hints now say "copy and
  paste" without "in Remote Viewer".

## B6: the Clipboard panel, and the console's clipboard (vmclip-1, 22 Dec 2026)

- A browser lets a page read or write this computer's clipboard only on a press, so B5's toolbar
  parts (a note, *Copy to this computer*, *Paste text*) became one **Clipboard** button with a small
  panel (`components/vm/clip-panel.js`, its words the `vmcpan` locale part): the text the machine
  copied last (read-only) with **Copy**, and a box to paste or type text into with **Send** (Ctrl+Enter
  too). A dot on the button says the machine copied text that is not on this computer yet. Ctrl+V on
  the screen and the automatic write while the window has the focus stay as B5 built them.
- **The console (VNC) gets the same panel.** With the machine's clipboard channel on (QEMU's
  `qemu-vdagent`, used from its next start) and spice-vdagent or the Windows guest tools in it, QEMU
  sends what the machine copies to its screen's clients: noVNC's `clipboard` event keeps it for the
  panel, and Send goes as noVNC's cut text (UTF-8 through the extended clipboard). The text travels
  inside the screen's own connection; the server never reads it. The console's More no longer has
  *Copy from the VM* (the server can't read a clipboard on demand) or *Send my clipboard*.
- **When the machine has no clipboard agent the panel says so:** "Install the guest tools to share
  the clipboard", with Copy and Send off. For the console, `GET /api/vms/{id}/desktop` now carries
  `clipboard: {channel, agent}`: for a running machine with the channel on, read once when the panel
  opens from QEMU's chardev list (`query-chardev`: the channel's `frontend-open`, i.e. an agent in the
  machine has it open; `vm_clipboard.running_channel`). A channel turned on since the machine started
  reads as off; `agent` is null while the machine is off or QEMU does not answer. A machine whose
  clipboard channel is on gives its agent to the console, so Screen with sound says the clipboard is
  in the console.
- Text only, at most 256 KB of UTF-8 either way (more is refused with words, or not kept); only
  those with the scopes that open the screen see the button; nothing is logged or kept, and nothing is
  sent until used. No new package, route, door operation or container.

## Batches

| # | What | State |
| --- | --- | --- |
| B1 | SPICE on a unix socket, the gate, CONNECT + TLS on the web port, the new `.vv` file | built |
| B2 | Browser "Screen with sound": spice-html5 0.3.0 vendored, WebSocket path, window, absolute pointer, LZ | built |
| B3 | Guest tools hints (`spice-vdagent`, Windows disc) | built |
| B4 | USB redirect slots, more screens | built |
| B5 | Copy and paste in the browser (Kiboto's own add-on) | built |
| B6 | The Clipboard panel in both screens' toolbars, the console's clipboard over VNC | built |

## Consequences

- The Companion's standard setup gets a working Remote Viewer, encrypted, through the port it
  already publishes.
- Remote Viewer for macOS has no maintained build; the browser view (B2) is the answer there.
- SPICE traffic passes through Kiboto's Python process (64 KB reads, nothing parsed after the link
  header); its cost at 1080p is measured in the trial.
