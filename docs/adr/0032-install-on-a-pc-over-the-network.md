# ADR 0032: Install on a PC over the network (PXE network boot)

- **Status:** Accepted (owner's answers of 21 Dec 2026 below). N1 built (21 Dec 2026): Kiboto OS
  installs Kiboto OS on a PC at home over the network (see *N1 as built*). N2 built (21 Dec 2026):
  catalog systems over the network (see *N2 as built*). Network card firmware built (21 Dec 2026,
  see *Network card firmware as built*). The other batches are listed at the end.
- **Date:** 2026-12-21
- **Decides:** how a PC on the home network starts from the network and gets a system from
  Kiboto, and how no family PC can ever be reinstalled by accident

## Problem

Installing Kiboto OS, or another system, on a PC at home takes a USB stick written on another
computer. A PC can start from the network instead (PXE), but a network starter that answers any PC
is dangerous in a home: a PC set to try the network first could be reinstalled by a wrong click.
Nothing in Kiboto did network boot before.

## Decisions (owner, 21 Dec 2026)

| # | Question | Chosen |
| --- | --- | --- |
| 1 | What must happen at the PC to erase a disk | **A person at the PC**: the installer's own questions (or typing ERASE for the disk writer); fully unattended only for PCs an administrator marked "may be erased without asking" (a later batch). |
| 2 | Secure Boot on the PC | **Debian's signed files only**: Debian's Microsoft-signed shim and Debian-signed GRUB start Kiboto OS (and later the disk writer) with Secure Boot on; other systems say to turn it off. No iPXE shim from GitHub. |
| 3 | Editions | **Kiboto OS first**; both Companions later as a small helper container. |
| 4 | A virtual machine's disk onto a real PC | Linux machines and ready-made disks only (a later batch). |
| 5 | Windows over the network | Not in this plan (no wimboot). |
| 6 | Catalog systems without a tested network recipe | Not offered over the network: "use a USB stick". |
| 7 | Network card firmware for the installer | **Not added yet** (Debian's non-free firmware is outside the approved packages): open, asked again. PCs whose card needs it use a USB stick. **Asked again and approved (21 Dec 2026):** Debian's non-free network card firmware (about 9 MB) is fetched with the installer's files; see *Network card firmware as built*. |
| 8 | How long a readied PC is answered | **30 minutes and one start only.** |

The owner approved Debian's `dnsmasq-base` and `ipxe` packages and the host door operations
`packages.netboot`, `netboot.apply` and `netboot.status` (administrators only, logged, fixed
argument shapes, off by default).

## Design

- **dnsmasq in proxy-DHCP mode** (`dhcp-range=<network>,proxy`): the router keeps handing out
  addresses; Kiboto only tells a PC where to start. It answers **only PCs on its list**
  (`dhcp-hostsfile` plus `dhcp-ignore=tag:!known`), which holds only PCs an administrator readied.
- **A PC is readied** in *Install on a PC* by its network card address, with the administrator's
  password (and second-step code) and a confirmation naming the PC. At most four at a time.
- **One start**: the readied PC is answered until it fetches its own menu; fetching the menu takes
  it off the list (dnsmasq rereads the list on SIGHUP) and hands it a token for its files. A PC
  nobody started is taken off after 30 minutes; the service (a transient systemd unit) ends after
  2 hours whatever happens.
- **Every menu's first entry is "Start from this PC's own disk"**, chosen by itself after 30
  seconds. *Install Kiboto OS* runs the same installer as the USB stick, which asks which disk to
  use and asks again before writing.
- **The start chain**: UEFI PCs get Debian's signed shim and GRUB over TFTP (Secure Boot on or
  off); GRUB fetches the PC's menu over HTTP. BIOS PCs get iPXE (`undionly.kpxe`), which fetches
  one first script over HTTP and then the PC's menu. The kernel, Debian's installer and Kiboto's
  extra initrd come over HTTP from Kiboto's own web port, under `/api/netboot/pc/`, plain HTTP
  (iPXE and GRUB can't check the box's certificate), answered only to an address in the home
  network the service runs on, from the socket's own peer, with nothing that says a proxy passed it
  on; menus only to the readied PC asking from its own address (the box's neighbour table), files
  only with the token its menu carried, to the address that started.
- **Debian's files** (kernel, installer initrd, shim, GRUB: about 55 MB; since pxefw-1 also about
  9 MB of Debian's network card firmware) are downloaded only when
  an administrator turns the feature on, and kept only after Debian's chain is checked: the
  release file's signature with Debian's archive keyring (gpgv), the SHA-256 of the installer's
  list in the signed part, each file's SHA-256 in that list.
- **Kiboto's extra initrd** holds the stick's answers (`preseed.cfg`, its paths under `/kiboto`),
  `late.sh` and its helpers, the brand files and the release's `install.sh`, whose checksum is
  read from the release's signed checksum list (Sigstore, Kiboto's build service for that very
  release). `late.sh` reads its files from `/kiboto` when the marker `from-network` is there.
- **Root**: the web process asks the host door. `netboot.apply` checks every argument again (the
  port is one of the box's own home ports, the network is that port's, the box's address is that
  port's own, the PCs are network card addresses, at most four) and writes dnsmasq's settings only
  from them into `/run/kiboto-netboot`; dnsmasq binds as root, then runs as Kiboto's user with
  `tftp-secure` (only that user's own files), `NoNewPrivileges` and a read-only system.
- **Firewall**: its block (DHCP 67 and PXE 4011 from the chosen home port only; never over the
  mesh) is in the rules only while the service runs, read from a root-owned mark; while off the
  rules are the same text as without the feature.
- **Look for PCs**: the service runs for five minutes answering nobody, and lists the network card
  addresses of PCs that asked (from this run's own log lines), so the administrator can add one.

## N1 as built

`backend/services/netboot_rules.py` (checked values and the texts dnsmasq, iPXE and GRUB read),
`netboot_host.py` (root side), `netboot_debian.py` (Debian's chain), `netboot_initrd.py` (the
extra initrd and the release's install script), `netboot.py` (state, PCs, jobs, the PCs' menus and
files), `backend/api/netboot.py`, the firewall block, `packaging/image/late.sh`'s source folder,
the *Install on a PC* window (`frontend/src/components/netboot/`), its words in five languages, the
feature matrix row and Q110.

Choices made while building, beyond the design:

- The TFTP folder is in Kiboto's data folder, written by Kiboto's user (dnsmasq serves only that
  user's files), so root never reads a file the web process chose and 55 MB stay out of `/run`.
- *Look for PCs* uses dnsmasq itself (answering none) rather than a listener in the web process:
  the firewall would drop the PCs' broadcasts without the service's block.
- Kiboto OS jobs always take Debian's signed path on UEFI (Secure Boot on or off), so one path is
  tested; iPXE's `snponly.efi` stays for later batches on UEFI PCs with Secure Boot off.
- A main build (not a release) has no signed install script to hand out, so readying a PC there
  says so.
- GRUB names the box's web port as `(http,host:port)`: Debian's GRUB 2.12 opens no connection for
  the `(http,host,port)` form, so the TFTP menu asks with the colon form only (`grub-colon.cfg`).
- A QEMU check in a throwaway container confirmed the BIOS chain: dnsmasq in proxy mode answers a
  listed PC and ignores others ("proxy-ignored"), iPXE fetches the first script and its own menu by
  its address, and the PC is answered no more after that, with no loop. The UEFI chain (Debian's
  shim and GRUB, with and without Secure Boot) could not be checked there: the test image's OVMF
  did not start from the network. It is checked in trial Q110 on a test machine or a real PC.

Fixed after the first run on a test machine (pxefix-1):

- dnsmasq stopped right after it started: proxy-DHCP leases nothing, but dnsmasq still opened its
  lease file under `/var/lib/misc`, which the unit's protections make read-only. It now runs with
  `leasefile-ro`, and `netboot.apply` checks the unit is still active two seconds after starting
  it; if not, readying the PC fails with that message instead of showing it as readied.
- GRUB's http reads the length only from a header line that starts exactly `Content-Length: `.
  With the name in small letters it waited for the connection to close and read the menu again
  with a byte range 31 seconds later, which the one-start rule answered with 404. The PCs' menus
  and files are sent with `Content-Length` (uvicorn's h11 keeps a header name as given), and the
  same menu is given again to the same address and loader for two minutes while its job is the
  started one (it starts nothing new).
- The light machines' bridge (`lxcbr0`) was offered as a home port: `lxcbr` joined the firewall's
  list of ports that are not the home network.
- That run's facts: a BIOS PC reached the menu and started its own disk after the wait. Debian's
  OVMF has no UEFI network stack, so the UEFI chain cannot be tried in QEMU, and shim started from
  iPXE stops with "Invalid Parameter": the UEFI start still needs a real PC (Q110).

## N2 as built

`backend/services/netboot_systems.py` (the recipes, the signature checks, what the page offers), the
catalog jobs in `netboot.py`, two routes for the PCs (`/api/netboot/pc/t/<token>/iso/<path>` and
`/disc.iso`), two for the page (`GET /api/netboot/systems`, `POST /api/netboot/systems/<id>/check`),
*Install another system* under each PC in the window (`netboot-systems.js`, words of its own),
`scripts/netboot_recipe_check.py` with its weekly workflow, the feature matrix row, the privacy row
and Q110.

| System (catalog id) | Kernel and initrd | How the installer finds the rest | Secure Boot | Memory shown |
| --- | --- | --- | --- | --- |
| Debian 13 (`debian-13`) | Debian's netboot files N1 keeps (Debian's archive key) | Debian's mirror, as Debian's own netboot does | on or off (Debian's shim and GRUB) | 1 GB |
| Ubuntu Server 24.04, 26.04, Ubuntu Desktop 26.04 | `casper/vmlinuz`, `casper/initrd` from the disc | `url=` the whole disc (casper loads it into memory), `cloud-config-url=/dev/null` as Ubuntu's netboot guide says | off | 7, 5, 10 GB |
| Fedora Server 45 (`fedora-45`) | `images/pxeboot/` from the disc | `inst.repo=` the disc as a folder (`.treeinfo`, `install.img`, the packages) | off | 3 GB |
| Fedora Workstation 45 | `boot/x86_64/loader/` from the disc | `root=live:` the disc's `LiveOS/squashfs.img` (dracut's livenet, in the disc's initrd) | off | 6 GB |
| Alpine 3.24 (`alpine-324`) | `boot/vmlinuz-lts`, `boot/initramfs-lts` | `alpine_repo=` the disc's `apks`, `modloop=` its `boot/modloop-lts` (checked by the initrd's own key) | off | 1 GB |
| Arch (`arch`) | `arch/boot/x86_64/` from the disc | `archiso_http_srv=` the disc as a folder, `cms_verify=y` as Arch's own PXE menu, `BOOTIF=` the PC's card | off | 3 GB |

Each path was read from the very disc the catalog pins (its directory, through byte ranges of the
vendor's file), not from older releases' documentation.

**No unchecked disc is served.** Before a PC can be readied for a system from a disc, an
administrator presses *Check the disc*; Kiboto checks it along the distribution's own signed chain,
as N1 checks Debian's files:

- Ubuntu: `SHA256SUMS` with its detached signature by Ubuntu's CD image key
  (`8439 38DF 228D 22F7 B374 2BC0 D94A A3F0 EFE2 1092`);
- Fedora: the release's `CHECKSUM` file, clear-signed by Fedora 45's key
  (`4F50 A611 4CD5 C697 6A7F 1179 655A 4B02 F577 861E`); only the signed part is read;
- Alpine: the disc's own signature (`.asc`) by Alpine's release key
  (`0482 D840 22F5 2DF1 C4E7 CD43 293A CD09 07D9 495A`);
- Arch: the disc's own signature (`.sig`) by Arch's release key
  (`3E80 CA1A 8B89 F69C BA57 D98A 76A5 EF90 5444 9A5C`).

Each fingerprint was read from the signature itself and matched against the distribution's own
download or security page. gpgv checks with a keyring holding that one key (fetched once from
keyserver.ubuntu.com and kept only when its fingerprint is the pinned one) and the signature must be
that key's (VALIDSIG). The disc's SHA-256 must then be the one the signed list names and always the
one Kiboto's catalog pins. The check is kept with the file's device, inode, size and both change
times; every request a PC makes checks them again, so a disc written or replaced after its check is
not served until it is checked again. One check runs at a time (each reads the whole disc).

Choices made while building:

- The recipes live in their own module beside the catalog rather than as a field of each catalog
  entry; a test keeps them in step (each recipe's checksum list is the one its pin was read from).
- A system from a disc always starts with iPXE: Debian's signed GRUB would only start Debian-signed
  kernels, so a GRUB request for such a job gets no menu and does not use up its one start. With
  Secure Boot on, the PC's firmware refuses iPXE and starts its own disk: harmless. The window says
  to turn Secure Boot off for these on any PC not known to be BIOS.
- The disc's folder route has its own rate limit (2,000 requests in 10 seconds per address), since
  Fedora's and Alpine's installers ask for each package; everything else keeps N1's limits and the
  hour's block for unknown tokens.
- Not offered (no recipe yet: a USB stick): the catalog's other installers, among them Kubuntu,
  Xubuntu, Fedora KDE and Silverblue, Mint, Pop!_OS, openSUSE, Rocky, NixOS, Kali and the BSDs.
  Every distribution in this batch publishes a signature Kiboto can check, so none was left out
  for want of one.
- Not run before shipping: a QEMU start of each recipe. `scripts/netboot_recipe_check.py` (weekly,
  and by hand, in `.github/workflows/netboot-recipes.yml`) downloads one pinned disc, checks it the
  same way, serves it as Kiboto does and starts its kernel in QEMU until the installer has fetched
  the rest of itself; Q110 tries them on a real PC.

## Network card firmware as built (pxefw-1)

Debian 13's netboot initrd carries no non-free firmware: since Debian 12 the install discs carry
it (in their `firmware/` folder), but the netboot files do not, and Debian's guide says to add its
firmware archive to the netboot initrd for a PC that needs it. Debian's ready-made archive
(`cdimage.debian.org/cdimage/firmware/trixie/current/firmware.cpio.gz`) holds every non-free
firmware package, about 474 MB, and is signed with Debian's CD key rather than the archive key, so
Kiboto builds the same thing from the archive itself, for wired network cards only:

- When an administrator turns Install on a PC on, `netboot_debian.refresh` also reads
  `non-free-firmware/binary-amd64/Packages.gz` and `non-free-firmware/Contents-all.gz` from
  deb.debian.org, each checked against its SHA-256 and size in the same InRelease whose signature
  gpgv checks with Debian's archive keyring, and then four packages from `pool/non-free-firmware/`,
  each checked against its SHA-256 and size in that Packages list: `firmware-realtek` (Realtek
  r8169/r8125 cards, the most common in home PCs), `firmware-misc-nonfree` (Broadcom tg3, Chelsio
  and others), `firmware-bnx2` and `firmware-bnx2x` (Broadcom NetXtreme II). About 9 MB in all
  (Debian 13.8: 9.1 MB).
- They go into `firmware.cpio` in the checked set, as debian-cd's `make-firmware-image` lays out
  the discs' firmware folder: the packages, unchanged, under `/firmware`, with a
  `Contents-firmware` index (one line per firmware file: its path, the package file, the section).
  The installer's hw-detect greps that index for the file a network card asked for, installs that
  package in the installer, and installs it again on the PC with Debian's non-free-firmware section
  turned on there (Kiboto's answers already turn that section on), so the PC keeps getting its
  updates from Debian.
- Menus for Kiboto OS and for Debian 13 from the catalog give it as one more initrd after Debian's
  (GRUB and iPXE join them in memory), served like Debian's files: only with the job's token, to
  the address that started. It is not one of the files the page counts. Systems from a disc never
  get it.
- A set kept before this has no `firmware.cpio`; its menus stay as they were until the feature is
  turned off and on again, which fetches a new set with it. A package Debian's list no longer names
  is left out (and logged); a package or list that fails a check keeps nothing of the new set, as
  for the installer's files.
- The firmware is non-free: each package's licence is inside it
  (`/usr/share/doc/<package>/copyright` on the PC). Debian's non-free-firmware section holds only
  firmware that may be passed on unchanged; Kiboto passes it on unchanged, to PCs on the home
  network only, and never puts it in its own image.

## Later batches

N3 the disk writer (ready-made disks and Linux machines'
disks), N4 unattended installs for PCs marked so, N5 the Companions' helper container.
