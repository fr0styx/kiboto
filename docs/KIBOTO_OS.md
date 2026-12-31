# Kiboto OS: a machine of its own

Here Kiboto is the system of the machine instead of an app on another NAS system: it makes the
storage pools, shares the folders, runs the apps and updates itself. Underneath is a plain
Debian 13, which keeps doing what it does (boot, drivers, its own updates with `apt`).

Kiboto OS is in beta. It is tested on its reference box and on a Debian 13 virtual machine with
real disks handed to it, not yet on a range of real hardware. Use it on a machine whose disks hold
nothing you need. Every build is also installed in a fresh Debian 13 virtual machine, and looked at
before and after a restart, before it is signed or published.

What it can do today, beside what Kiboto Companion (the container) can do, is in the
[feature list](FEATURES.md). For your first machine, follow the
[installation and support checklist](OS_SUPPORT.md).

1. [What it runs on](#what-it-runs-on)
2. [What we promise while it is in beta](#what-we-promise-while-it-is-in-beta)
3. [Install from the USB image](#install-from-the-usb-image)
4. [Check the download](#check-the-download)
5. [Install on a Debian you set up yourself](#install-on-a-debian-you-set-up-yourself)
6. [The first sign-in](#the-first-sign-in)
7. [What it changes on the machine](#what-it-changes-on-the-machine)
8. [The firewall](#the-firewall)
9. [Updates](#updates)
10. [Starting from before an update](#starting-from-before-an-update)
11. [Encrypted pools](#encrypted-pools)
12. [Locking encrypted pools to Secure Boot (PCR 7)](#locking-encrypted-pools-to-secure-boot-pcr-7)
13. [A new system disk](#a-new-system-disk)
14. [Taking it off again](#taking-it-off-again)

Already running Kiboto Companion? [CHOOSE_AND_MOVE.md](CHOOSE_AND_MOVE.md) says how to move, with your pools
and a settings backup.

## What it runs on

| Part | What Kiboto needs | Good to know |
| --- | --- | --- |
| Processor | A 64-bit PC (amd64: Intel or AMD) | ARM boards are not supported as a machine of their own; the container runs on them. Virtual machines need Intel VT-x or AMD-V turned on in the firmware. |
| Memory | 4 GB or more | 8 GB or more for apps, virtual machines or local AI. ZFS uses free memory as a read cache and gives it back when apps need it. |
| System disk | A disk of its own, 64 GB or more recommended; an SSD is best | Only Debian, Kiboto and your apps' Docker images live there: a fresh install uses about 5 GB, and an image is not downloaded while less than 4 GB is free. The installer allows down to 16 GB (for small test VMs) and warns below 64 GB. It never holds your files, and setup never offers it as storage. |
| Storage drives | SATA or NVMe drives on the board, or on a controller in HBA (IT) mode | ZFS, btrfs and ext4 want to see each drive as it is: a RAID card that hides the drives behind its own volumes is the wrong kind. USB drives are fine for backups; in a pool they are slow and can drop off, so they are not recommended there. |
| Network | A wired Ethernet port Debian has a driver for | Wi-Fi is not set up by the installer or by Kiboto. VLANs, bonds, packet size, IPv6 and further routes are set under **Settings → Network**. |
| Firmware | UEFI or the older BIOS mode, Secure Boot on or off | With Secure Boot on, ZFS is signed with a key of the machine's own, which the firmware learns once: at the restart after ZFS is added, at the machine's screen (see below). In BIOS mode Kiboto's boot loader is on the system disk only, so that disk has to come first in the BIOS's start order. |
| Security chip | Optional: a TPM 2.0 | With one, the key for the AI chats and search index is sealed to the machine; without one, to its system disk. |
| Fans, front screen, light bar | Fans on boards whose fan chip Debian's drivers know; the screen and light bar on Zettlab machines | On any other PC the fans stay with the board, and Kiboto shows their speeds, until you turn fan control on under **Settings → Hardware & power → Cooling** and choose which fans cool the drives. When Kiboto stops, each fan gets the board's own settings back. |

**Before you buy or wipe anything**, check the [hardware matrix](HARDWARE_MATRIX.md) for your
model and release. For a local inventory draft on a Debian 13 live USB, run the following from
the repository root as an ordinary user.

```sh
sh scripts/hardware_report.sh | python3 scripts/hardware_matrix.py draft
```

The draft lists the boot mode and recognized storage buses and network drivers.
Keep the raw output of `hardware_report.sh` private. Device names and logs may identify the machine.
[Create a report for review](HARDWARE_RUNNER.md#physical-test-reports) to share what you tested.

## What we promise while it is in beta

- **Tested on one model, community elsewhere.** Other 64-bit PCs will most likely work, because the
  drivers are Debian's.
- **Debian fixes the base, Kiboto fixes the app.** The kernel, the drivers and the system packages
  get their fixes from Debian, through `apt`: its security fixes are installed by themselves every
  day, the kernel included. Kiboto fixes Kiboto, its install script and how it drives the machine,
  and holds ZFS at the version it was tested with until a release moves it.
- **No response time while in beta.** Issues are read and fixed as time allows. Security reports
  follow [SECURITY.md](../SECURITY.md).
- **The source of everything on the image.** The install image is Debian's own netinst image with
  Kiboto's files added; `kiboto/NOTICE.txt` on it says where Debian publishes the source of its
  software and offers that source on request for three years after each release.

## Install from the USB image

From 2.0.8 on, each release carries the image as `kiboto-<version>-install.iso` (about 1.4 GB for v2.1.5)
beside `install.sh`, while Kiboto OS is in beta on the
[releases page](https://github.com/fr0styx/kiboto/releases) (2.0.7 was not published).

Initial installation from USB requires a monitor and keyboard attached to the machine (or a serial console).

### 5-Minute USB Flashing & BIOS Cheat-Sheet

- **Verify before flashing:** Check `SHA256SUMS` and `SHA256SUMS.sigstore.json` first ([Check the download](#check-the-download)).
- **Write raw bytes, never unpack:** Use **Rufus** in **DD Image** mode on Windows (never ISO mode), **balenaEtcher** on Windows/macOS/Linux, or `dd` on Linux/macOS.
- **Do not use Ventoy:** Booting the Kiboto OS ISO through Ventoy alters USB device topology and breaks the installer's stick verification and disk safety checks.
- **OEM NAS BIOS settings (UGREEN DXP, TerraMaster, AOOSTAR):**
  - Disable the OEM watchdog timer and built-in eMMC boot-first override so the internal NVMe/SATA system SSD boots first.
  - Enable **Intel VT-x / VT-d** (or **AMD-V / IOMMU**) in BIOS if you plan to run virtual machines or device passthrough.
  - Leave **Secure Boot** on if desired: when ZFS is first added, confirm the one-time blue **MOK management** screen at the next boot with the enrollment code shown on the console.

### Step-by-step install

1. Download the image, `SHA256SUMS` and `SHA256SUMS.sigstore.json` from the release page, and
   [check them](#check-the-download).
2. Write the image to a USB stick larger than the image (at least 2 GB for v2.1.5). balenaEtcher (Windows, Mac, Linux) or Rufus in
   "DD image" mode (Windows) do it in a few clicks. On Linux:
   `sudo dd if=kiboto-<version>-install.iso of=/dev/sdX bs=4M conv=fsync status=progress`, where
   `/dev/sdX` is the stick (everything on it is lost).
3. Secure Boot may stay on. A fresh install has no ZFS, so nothing is asked then. When ZFS is added
   for the first ZFS pool, Kiboto signs it with a key of the machine's own, and one step is left: at
   the next start a blue screen asks to "Perform MOK management"; press a key, choose Enroll MOK,
   Continue, Yes, type the code shown on the machine's screen above the sign-in prompt and choose
   Reboot. ZFS is ready after that, and About in Kiboto says when the step is still open. A machine
   that already had ZFS when Kiboto was installed asks at the next start after the install, as before.
4. Start the machine from the stick (the firmware's boot menu, often F12, F11 or Esc at power-on).
   "Install Kiboto" is chosen after ten seconds.
   At the keyboard question press Ctrl+Alt+F2 and Enter, then run
   `sh /cdrom/kiboto/check.sh` for a read-only check before choosing a disk. Append
   `de`, `es`, `fr` or `zh` for another language. Return with Ctrl+Alt+F5 for the graphical
   installer. On older media without the check, run `sh scripts/usb_check.sh` from a Debian
   live session. An exclamation mark means a requirement needs review. Drivers may still be
   loading. Check again at disk selection. The count includes disks with data and says
   nothing about whether a disk can be erased.
   At disk selection, run `sh /cdrom/kiboto/check.sh en details` in the same shell to
   compare the device name, capacity, model and last four serial characters against
   the drive label. Dashes mean the identifier is unavailable. If two drives still
   look alike, stop. Shut down and disconnect the data drives before starting again.
   Device names can change on restart. Check again before accepting the disk overview.
5. Debian's own installer asks three things only: your keyboard (so the passwords you type next are
   the ones you mean), which disk becomes the system disk (it shows them with size and model, then
   asks before writing) and a root password. No other disk is touched.
6. When the machine starts again, Kiboto installs itself (a few minutes) and the screen shows the
   code for the first sign-in. ZFS is not installed then: btrfs is the default pool, and ZFS is
   added the first time you choose it for a pool, a ZFS pool is found on the drives, or restored
   settings bring ZFS pools back (a few minutes, shown step by step, administrators only). The
   image does not carry ZFS, so a machine installed without internet adds it once it has the
   network.
   If setup stops, sign in locally as root and run `sh /root/kiboto-check.sh en details`.
   For an unplugged port, check both ends of the cable. With a link but no IPv4 address,
   check the router’s DHCP leases. With an address but no default route, check the
   gateway. These are local observations only. They do not test DNS or internet access
   and an offline or IPv6-only installation may still work. Put it right and restart the
   machine to try again. The whole log is in `/var/log/kiboto-install.log`.

Root may sign in over SSH with that password from the home network (an address of a private network,
or a global IPv6 address inside a prefix the machine's own network card is on; any other global
address is refused) until the first sign-in to Kiboto's page; a key, or the machine's own screen,
signs in from anywhere. A small timer, `kiboto-ssh-lan.timer`, keeps that list of the machine's own
IPv6 prefixes current every five minutes and turns itself off after the first sign-in. That turns
password sign-in over SSH off; keys put on the image still sign in, and Settings → Security → Remote shell (SSH) has
the switch to turn passwords back on. **SSH keys** on the same card puts your public keys on an
administrator account of their own, `kibadmin` (no password, may use `sudo`), never on root's;
saving them asks for your password and your second sign-in step again. The firewall starts on: devices at home reach everything,
the outside reaches nothing until you tick it (see [the firewall](#the-firewall)).

To build the image yourself: `sh packaging/image/build-image.sh debian-13-netinst.iso <kiboto
image>@sha256:<digest> kiboto.iso` turns Debian's official 13 netinst image into Kiboto's install
image (needs `xorriso`). `KIBOTO_ROOT_KEYS=<file>` puts SSH keys on the image that may sign in as
root too.

## Check the download

Each release lists the SHA-256 of `install.sh`, of its native bundle and of the install image in
`SHA256SUMS`, signed by this project's build service with Sigstore (no key to trust by hand). In the folder you downloaded
them to:

```sh
sha256sum -c SHA256SUMS --ignore-missing
cosign verify-blob SHA256SUMS --bundle SHA256SUMS.sigstore.json \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/fr0styx/kiboto/\.github/workflows/ci\.yml@refs/tags/v'
```

The first says each file you have is the one the release made; the second that `SHA256SUMS` was
made by this repository's release workflow for a version tag, which waits for the maintainer's
approval.

### Who checks what

- **The download (`SHA256SUMS` and `SHA256SUMS.sigstore.json`):** Checked by you before you write
  the USB stick. This is what proves the image came from this project's signed release workflow
  and was not altered.
- **The normal install image (`kiboto-<version>-install.iso`):** Debian's official netinst base is
  checked against Debian's CD signing key when Kiboto builds the image. Every Debian package added
  during setup is checked on your machine against Debian's signed package lists, and Kiboto's own
  files are checked against the release checksum.
- **The image-based install image (`kiboto-<version>-install-fast.iso`, carried beside the normal
  image on releases and not yet the default):** Kiboto's build checks every Debian package in the
  finished system (`live/filesystem.squashfs`, including network card firmware from Debian's
  `non-free-firmware`) against Debian's signed package lists and records every package and
  checksum in `kiboto/system.record`. Before changing a disk, your machine checks Kiboto's
  Sigstore signature on `kiboto/stick.sums` (`kiboto/stick.sums.sigstore.json`) for that release
  version and verifies every file in `kiboto/` and `live/`; after copying, it checks every file on
  the disk against `live/filesystem.sums`. Packages that vary per machine (boot loader, encryption
  and processor microcode) are still checked on your machine against Debian's signed lists.
- **What the stick check does and does not stop:** Checking the stick during setup catches a
  damaged or half-written USB stick, accidental changes, or an unofficial build. It does **not**
  protect against someone who changes the stick on purpose, because the installer scripts on the
  stick run before the check; checking `SHA256SUMS` before writing the stick is what protects
  against tampering.
- **Updates after the install:** Checked on your machine against Debian's and Kiboto's signatures,
  the same on both install images.

## Install on a Debian you set up yourself

You need a fresh, minimal Debian 13 on the machine's own system disk: in the Debian installer,
choose "SSH server" and "standard system utilities" only. No Samba, NFS server or containers set
up on it yet: the install script stops if it finds them, because Kiboto writes those settings
itself.

Every release from 2.0.6 on carries an `install.sh` that names that release's image by its digest.
Download it from the release page, [check it](#check-the-download), read it if you like, then run it
as root:

```bash
sh install.sh
```

It installs the tools Kiboto drives (btrfs and ext4 tools, Samba, the NFS server, Docker, QEMU),
takes Kiboto's own files out of the release image, checks that Kiboto's own build service signed
that image (against the public Sigstore log), and starts Kiboto as a service. A version that is not
signed is taken out again and nothing changes; `--unsigned` after the image installs a build of your
own without that check. ZFS is installed only where it is already, or where a ZFS pool is on the
drives or in Kiboto's settings kept from before (building its module takes most of the time then);
anywhere else Kiboto adds ZFS the first time it is needed, and nothing of an installed ZFS is ever
removed.

## The first sign-in

At the end of the install the script prints the address to open and a one-time code. The same code
is on the machine's own screen and in its SSH greeting until you have chosen your password. Open the
address from another computer, enter the code, and choose the administrator's password. Setup then
helps you make a pool from the other drives; the system disk is never offered.

On a new machine the address needs no number: `kiboto.local` opens Kiboto, and the address bar then
shows `kiboto.local:8082` ([The address without a number](NETWORK.md#the-address-without-a-number-kiboto-os)).

Write down the recovery key under Settings → Storage → Drive care (`#/settings/storage/care`): with it
a new system disk can open the encrypted AI chats and search index again, and the encrypted pools
that unlock by themselves. Without it, a new system disk can't open the AI chats or the search index
(the chats are lost and the index has to be made again), and each pool that unlocked by itself
then opens only with that pool's own recovery key, shown when the pool was made.

Locked out of the administrator account (a forgotten password, a lost phone for two-factor
sign-in)? With a monitor and a keyboard, **2, I forgot the password** in [Help and repair](#help-and-repair)
makes a one-time password. Or type it at the machine's console, over SSH as root (with a password or a key put
on the image), or as `kibadmin` with a key:

    sudo kiboto reset-admin                 # the only administrator
    sudo kiboto reset-admin --user anna     # one of several
    sudo kiboto reset-admin --clear-2fa     # also remove the authenticator, recovery codes and passkeys

It prints a one-time password; sign in with it and Kiboto asks for a new one. The account's
sessions and API tokens end, and the security log records the reset. Without `--clear-2fa` it names
the second sign-in steps that stay; a passkey is asked for like a code, and also signs in alone.

## What it changes on the machine

- A Debian installed with Debian's own installer runs its network with ifupdown. At the end of the
  install the script moves the same settings to systemd-networkd, so Kiboto can change the address
  under Network. The new setup counts as working when the port has its address (from the router,
  or the fixed one) and the router answers on the local network (ARP); an answer to ping is not
  needed, as some routers ignore ping. Without that within a minute it goes back to ifupdown by
  itself; ifupdown's file is kept as `/etc/network/interfaces.kiboto-before`.
- Under Network, Kiboto changes each port's address (from the router or fixed), its DNS servers
  (IPv4 or IPv6), IPv6 (from the router, off or fixed), further routes through other routers, VLANs,
  the packet size, a bond of ports, Wake-on-LAN and a bridge for virtual machines. Each change is a
  trial: unless you keep it within the time shown, the machine puts the old settings back by itself.
  Kiboto writes only its own systemd-networkd files (`/etc/systemd/network/05-kiboto-*` and
  `10-kiboto-*.link`); a port run by any other file is shown and left alone.
- Kiboto's files are in `/opt/kiboto`, its settings in `/var/lib/kiboto`, and
  `/etc/kiboto/kiboto.env` takes extra settings (one `NAME=value` per line).
- Three services: `kiboto`, `kiboto-pools`, which brings your pools back at start before anything
  that uses them, and `kiboto-door`, the only part that runs as root: it changes the machine for
  Kiboto from a fixed list of operations. Kiboto itself runs as the user `kiboto`
  (`python -m backend.services.web_user off` in `/opt/kiboto/current` runs it as root again), and
  virtual machines, scripts and the machine's own screen run as users of their own, `kiboto-vm`,
  `kiboto-script` and `kiboto-screen`.
- Pools are mounted under `/mnt/storage`.
- ZFS is Debian 13's own (2.3), and Kiboto makes ZFS pools limited to its features
  (`compatibility=openzfs-2.3-linux`), so a pool opens on any Debian 13 and on every later ZFS. A
  machine installed by an earlier version keeps the newer ZFS from Debian's backports.
- ZFS (its module, its tools and its event daemon `zfs-zed`, which starts a hot spare when a drive
  fails), once installed, is held at the versions Kiboto was tested with (`apt-mark showhold` lists them). Docker and
  the kernel take Debian's security fixes (see Updates). Everything else updates with `apt` as on any
  Debian, and you can install your own packages.
- While a pool is missing, or an encrypted ZFS pool is locked, its empty folder under `/mnt/storage`
  cannot be written to, so nothing fills the system disk in its place.
- Debian's own monthly ZFS scrub (`/etc/cron.d/zfsutils-linux`) is turned off on Kiboto's pools
  (`org.debian:periodic-scrub=disable`): scrubs run as set under **Settings → Storage**, on the
  **Monthly health check** card.
- `/etc/samba/smb.conf` is replaced by a line that points at Kiboto's own settings; the file Debian
  shipped is kept beside it as `smb.conf.debian`.
- The key that encrypts the AI chats and search index is made at the first start and sealed to the
  machine's security chip (or its system disk without one), in `/etc/kiboto/keys`.
- A copy of the settings, encrypted, is kept on every pool (`.kiboto` at the pool's root), and apps
  keep their data on the first pool.

## The firewall

On a machine installed from the USB image it starts on; on one set up with `install.sh` it is off
until you turn it on (Settings → Security → **Firewall**). When it is on:

- **Your home network reaches everything on the machine**, whatever is ticked: this page, shared
  folders, every app. Nothing at home stops working because a port was missing from a list.
- **The outside reaches only what you tick**: this page, SSH, shared folders (Windows and Mac, or
  NFS), WebDAV (using your configured port), SFTP, iSCSI, Tailscale, and **Apps** for the ports
  apps publish. Nothing is ticked at first, and unsolicited traffic arriving from Docker bridge
  interfaces (`docker0`, `br-*`) is dropped before home-network rules.

The home network is the private address ranges (10.x, 172.16 to 172.31, 192.168.x), Tailscale's
addresses, and the IPv6 network the machine is on. On a machine installed from the USB image it also
takes in the IPv4 networks the machine's own ports were on at its first start (not those of apps,
virtual machines or VPNs), so a home network on 100.64.x or on public addresses is not shut out;
they are kept in `/etc/kiboto/home-networks`. Kiboto looks at that IPv6 network again every
quarter of an hour, because an internet provider changes it now and then.

Turning the firewall on while you are connected from outside the home network is refused unless
this page is ticked, so you cannot shut yourself out. Kiboto keeps one table of its own
(`inet kiboto`; the short address has its own small one, `ip kiboto_address`) and leaves every other rule on the machine alone, Docker's included (but for the
lines for machines below); the page shows the exact rules under **Show the rules**.

Docker sets the machine's forwarding policy (iptables' `FORWARD` chain) to drop, and with it frames
between machines on one bridge and light machines' traffic to the internet would be dropped too. So,
with the firewall on or off, Kiboto keeps a few lines of its own at the top of Docker's
`DOCKER-USER` chain, for IPv4 and IPv6, each marked `kiboto-machines`: frames that come in and go
out on the same bridge, for each bridge a machine is on, and what light machines on `lxcbr0` send
out, with the answers to it (not to Docker's own networks, which Docker still judges). They let
nothing from outside in. They follow the machines' bridges, and are put back within a minute when
Docker or a restart drops them.

If the machine's network uses public addresses rather than the home ranges (some offices do), its
page cannot be reached with the firewall on. At the machine itself, **1** in
[Help and repair](#help-and-repair) finds that and lets this page alone in, only from the network the
machine is on and only until the next restart; at the next sign-in Kiboto asks which network is home.
Once an administrator has answered, or the machine is on another network, that opening is closed as well.

Most homes sit behind a router that already lets nothing in from the internet. The firewall matters
when the machine has an address the internet can reach: a public IPv6 address, a port forwarded on
the router, or a network you share with people you do not know.

## Updates

Kiboto updates itself from Settings → System → Updates, as it does elsewhere. A new version is put beside the
running one and switched to; if it does not start, the machine goes back to the version before and
says so. Running `install.sh` again on a machine Kiboto already runs does the same: it hands the
version to Kiboto's updater and says how it ended. `--force` reinstalls instead, without the copy
of Kiboto's data first (for a machine whose root service no longer runs). "Revert" goes back to the version before the last update, and restores the saved settings.
A settings file first made since then can stay. Who may sign in stays as it is today: passwords, second steps, passkeys and API tokens, the
people added or removed since and the accounts switched off since; the same goes for an update that
did not hold. If today's accounts cannot be read, that day's come back, and `sudo kiboto
update-status` says so: change again any password you changed since. ZFS (and the kernel and Docker while the automatic security fixes are off) moves only when a
Kiboto release was tested with a newer version: Updates then offers it. A version's Python packages come out of its own image, the one whose signature was checked, so
an update downloads nothing from the Python package index; only a version whose image has none for
the machine's Python installs them with `pip`, from the hashes the version names.

A release also carries Kiboto as a native bundle, `kiboto-vX.Y.Z-native-amd64.tar.zst`: the same
files and Python packages as its image, in about a quarter of the download. The install and the
updates from Settings take it on a 64-bit PC when the release has one, and only when the release's
`SHA256SUMS` is signed by this project's build service for that very version and the file has the
checksum listed there; both are checked before anything of it is unpacked. Otherwise, and for any
release from before it, Kiboto comes out of its image as before.

For several machines, try the release on one before offering it on the others.
Leave the first machine on Stable with the usual immediate offers. On the others set
`KIBOTO_STABLE_DELAY_HOURS=24` or `72` in `/etc/kiboto/kiboto.env` and restart the
Kiboto service. Valid delays run from 1 to 168 hours after the release was published,
including its time as a pre-release. With no setting or an invalid value there is no delay.
Settings shows when the offer opens. Kiboto checks again before announcing it. Urgent
security releases bypass the delay. This stages offers only. Kiboto OS follows Stable
only: Preview and Edge are builds of `main`, and it installs only released versions (a
Beta choice from before is read as Stable there).
Installing still requires approval and an administrator can still request a named version.

If power fails while Kiboto is going back, the next start resumes the rollback. Once
rollback has begun it no longer tries to accept the failed release. If a revert stops
partway through copying old settings, Kiboto tries to restore the copy it made just
before the revert. If the helper cannot stop the service or finish the restore,
it keeps the recovery record and does not request a restart with incomplete data.
Check disk space and the service logs. Do not start a second update, delete the
recovery record or force a restart. If power fails during a restore, the web service
waits at boot while the recovery helper puts the release and its settings back together.
Older releases may lack this safeguard.

If the page does not come back after an update, use the machine's console (its own screen, or SSH as root or
`kibadmin`): `sudo kiboto update-status` says how the last update or revert ended, and `sudo kiboto revert` goes back
to the version before the last update, with its settings as they were then and today's people and passwords. (The
version before does this work itself. 2.1.6 and older put the people and passwords of that day back too, and that
day's lists of encrypted folders and of virtual machines: a shared folder encrypted since then can't be opened any
more, one encrypted inside a shared folder has to be added again with its password, a machine made since then is off
the list, and one moved since then looks for its disk at the old place.) It says which version it goes to. From the
next version on it also asks for a typed `yes` before one older than the lowest version Kiboto installs without a
password: such a version may have security faults that were fixed since. (2.1.6 and older do not ask.)
The command in `/usr/local/sbin` is the one the machine was first installed with. On a machine first installed with 2.1.3
or older it is missing, or cannot go back when the version in use is broken: type
`sudo sh /opt/kiboto/current/packaging/kiboto-cli.sh revert` there.
With a monitor and a keyboard, **5** in [Help and repair](#help-and-repair) goes back too.

Going back under Updates is done by the version gone back to only when it has all of today's checks. Otherwise, as with
2.1.6 and older, the version being left does it. If that one is too broken to do it, `sudo kiboto revert` at the
console remains, and so does a copy of the system from the start menu
([Starting from before an update](#starting-from-before-an-update)).

Debian's security fixes are installed by themselves every day (Debian's `unattended-upgrades`, set
to Debian's security archive only, in `/etc/apt/apt.conf.d/52kiboto-security`), the kernel included.
Updates says when a restart finishes one, and offers it for now or for 03:00 (below). A new kernel
starts only once ZFS is built for it: until then a hook (`/etc/kernel/postinst.d/zzz-kiboto-zfs`)
keeps GRUB on the kernel that runs now, and Updates says which kernel waits. The switch on the
Updates page turns the automatic fixes off (the kernel is then held again); `KIBOTO_SECURITY_UPDATES=0`
does the same where no choice was made on the page. Debian's point releases (fixes to Samba, systemd,
firmware and the rest that are not security fixes) are counted on the Updates page: **Install them**
keeps a copy of the system first, leaves the held packages where they are, keeps configuration files
you changed, and does not restart the machine. `apt` works as on any Debian too.

**Tonight at 03:00**, beside **Restart now**, plans that one restart. **Restart when an update needs
it** on the same page plans it every time, always at least three hours ahead with a note in the bell;
it is off until an administrator turns it on. Until 03:00 either can be called off on that page. At
03:00 Kiboto looks first: while a backup, a copy, a drive check or an installation runs (Debian's own
nightly one included), it waits, until 05:00 at the latest, and then leaves it for that night and says
why. Files another computer or phone sends to Kiboto, a file open for writing in a Windows or Mac
shared folder (a Mac's backup, but an open document too), a copy in the machine's own terminal and a
command in a terminal Kiboto keeps count as well. What cannot be read counts as work. Copies over NFS,
SFTP or iSCSI cannot be told from an open connection: where one of them is on, the card says so. Virtual and light machines are shut down cleanly, never by force: if one does not stop, the
restart is left out, the ones already stopped start again, and the note names the machine. A restart
that was missed (Kiboto was not running at 03:00) is not made up for. It is not offered when the
machine would then wait for a person: a system disk that asks for its passphrase, a pool or an open
encrypted folder that stays locked, another copy of the system chosen for the next start, a step at
the screen for Secure Boot, or ZFS not built for the new kernel. A system disk that the machine's own
security chip (TPM) opens counts as one that asks: it may want a PIN as well. After a night on which a
machine did not shut down or the restart did not start, the switch plans none for a week, unless
another update needs one. Where the power schedule switches the machine off that night, nothing
extra is planned: that start finishes the updates too.

The machine stays on Debian 13. Kiboto's Python environment, its root service and its updater are
made for Debian 13's Python, and a move to Debian 14 would stop all three at once, with nothing left
in the browser to repair it. So a file of apt's, `/etc/apt/preferences.d/kiboto-debian13.pref`,
keeps apt from installing packages of any other Debian release; Debian 13's own updates, backports
and other sources are not affected. A Kiboto release made for Debian 14 will move the machine
itself. To let apt move it anyway, set `KIBOTO_KEEP_DEBIAN=0` in `/etc/kiboto/kiboto.env` and
restart Kiboto: the file is then taken away. If the machine was moved and Kiboto no longer starts,
running the install script again puts Kiboto back on the new Python.

## Starting from before an update

A machine installed from the USB image has a btrfs system disk. Before each Kiboto update, and
before Debian's packages change (at most one copy every 12 hours), Kiboto keeps a copy of the system.
The five newest copies stay, and the newest one made before a Kiboto update is always among them.
To use one, choose **Kiboto as it was before the last update** in the menu shown when the machine
starts; the older copies are under **More**, then **Kiboto: start from before an update**. That start
uses the copy, and the next ordinary start is the current system again. After a copy was made permanent
the first entry is left out until the next update: a copy may then be of a newer system than the one that
runs. All copies stay under **More**, which also has the machine's other kernels and recovery mode. On a small screen a bar beside the list says that there is more below.
The menu waits five seconds. The very first start after an install shows none: to open it there, press
**F4** repeatedly from the moment the machine starts. **Esc** works too, but only once, right after the
maker's own logo is gone: before that, many machines open their own settings with it, and a second
press can leave the menu for a command line (`grub>`; switch the machine off and on again).
**Settings → System → Start from before an update** lists them, and **Start from this copy once**
there chooses one for the next start without the menu: restart the machine when you are ready (Kiboto
never restarts it), and the start after that is the current system again. What you change while the
copy runs is not kept. The choice is kept on the EFI partition, where the boot menu can clear it
before it starts the copy. A machine installed on a Debian you set up yourself, with an ext4 system
disk, has no copies; going back to the version before is under Updates, or `sudo kiboto revert` at
the console when the page does not open.

## Room on the system disk

**Settings → System → System disk** shows how full the disk Kiboto and Debian are on is, and what a
clean-up would remove: update packages that are installed already, old system logs, and versions beyond
the ones kept for going back. The size beside each is what really comes free; what a copy of the system
still holds is said apart, since that room returns only with the copy. Files, apps and settings are never
part of it. It removes nothing while an update runs, or while the machine was started from a copy. Once
the disk is 85 % full it runs by itself (the switch is on the same page) and says in a note what went.

## The machine's own screen

With a screen connected, a machine installed from the USB image shows where to open Kiboto (with a
code to scan), whether it runs, how full the storage is, the network, when the last backup was, the
sizes of the drives, and how many things need a look. Anyone standing there can read it, so it names no
person, shared folder, app or device; what needs a look is said in Kiboto, after signing in. While the
first sign-in waits, its code is there too, as on the login prompt, and the screen stays lit until it is used.

- **T** opens the login prompt, on the second console. **Alt+F2** does the same, always, and
  **Alt+F1** comes back.
- **H** opens [Help and repair](#help-and-repair) for when Kiboto's page does not open on your phone or computer.
- **R**, and **R** again, restarts the machine the same way as Restart in Kiboto: virtual machines are closed
  first, and it says why when it has to wait (updates being installed, a copy or a backup running).
  While Kiboto itself does not answer, R opens Help and repair instead.
- After ten minutes without a key the screen goes dark. The key that lights it does nothing else.

The picture is drawn by a small service, `kiboto-screen`, that runs as a user of its own, also called
`kiboto-screen`, and not as root. Of the machine's devices it can open the first console and the picture device; it
has no network, may change nothing, and asks Kiboto over a socket that only the two of them can use. Kiboto's web
process can neither read what is typed on that console nor write on it. Without a screen it does not run. When it
fails or hangs it is started again (a hung one after two and a half minutes), and after five times the
login prompt comes back to the first console by itself (`journalctl -u kiboto-screen` says why). Alt+F2
works all the while. Recovery mode and a serial console never have the picture. To keep the login
prompt there instead, run `systemctl disable --now kiboto-screen.timer` and `systemctl stop
kiboto-screen`; updates leave it so.

A machine set up with the install script on your own Debian, one with a desktop, and one with a
front panel that Kiboto draws on keep the screen they have.

### Help and repair

**H** on the machine's own screen, or **Alt+F6** at any time, opens a small menu on the sixth console. It
works when Kiboto does not run. Looking and restarting need no password; a new password for an administrator,
changing the network or the firewall, making room on the system disk and going back a version do.

- **1, The page does not open**, looks at four things: whether Kiboto and its root service run, whether the system
  disk has room and can be written, whether a cable is in and the router answers, and whether the
  firewall lets your own network in. Looking changes nothing. Then it says what is wrong and what you can
  do. When it is Kiboto itself, Enter starts it again: files, apps and virtual machines are left alone, a copy,
  backup or restore that runs at that moment is cut short. When it is the firewall, because the machine's
  network does not count as home, Enter lets Kiboto's page in from that network, with a password, until the
  next restart; Enter on the same page later closes it again. No setting is changed, everything else stays
  closed, and the Security page says that it is open. When the system disk is full, Enter makes room, with a
  password: it removes downloaded update packages that are no longer needed and old system logs, by the same
  rules as [the clean-up](#room-on-the-system-disk), and leaves the old versions alone. It works with no byte
  free, and says what went and whether that was enough.
- **2, I forgot the password**, gives an administrator a one-time password, with which they sign in and choose
  their own. It asks for the password of root on this machine, or for another administrator's and the code of
  their authenticator, if they have one (a recovery code is used up, as at a sign-in). Only then it lists the
  administrators who are turned on, says what goes, and asks whether the phone or security key is lost too: a yes
  also takes away the authenticator, its recovery codes and all passkeys of that one account; with a no they stay.
  Nobody can take away their own second step here, or a password somebody saw would be enough to get in without
  the phone; root and any other administrator can. An administrator who signs in with a security key only cannot
  open this with their own password, as this screen cannot ask for the key. The one-time password is on the
  screen once: it goes with Esc, on another console and after ten minutes. A password counts for one minute here,
  and for one more after the right code. This is what `kiboto reset-admin` does, and the typed command stays.
- **3, Put the network back to automatic**, is for a fixed address, a bond, a VLAN or a bridge that no longer
  fits, after a new router for example. It says what goes, asks for a password, and lets the router give the
  machine an address, which appears on the screen. If no router answers within 90 seconds, the settings from
  before come back; the machine does that by itself, also after a power cut. Virtual machines on a bridge
  have no network until the bridge is made again in Kiboto. What was set before stays in
  `/var/lib/kiboto-door/network-before.json`, which only root can read, so that a bond or a bridge can be made
  again; the next such change takes its place, and it goes when the menu puts the settings back.
- **4, Restart the machine**, closes virtual machines and apps and starts everything again. While Kiboto
  answers, it points to R on the first screen, where Kiboto also waits for a copy or a backup.
- **5, Go back to the version before**, is there when the version from before the last update is still kept,
  and names it and the day of its settings. The page explains which changes you may lose. Kiboto restores saved settings, shared folders,
  calendar, contacts, photo albums and chats with Kib from that day. A settings file first made since
  then can stay. Files, photos, people and passwords stay. Apps and virtual machines run on. Virtual
  machines have the settings of that day and keep today's disks. One made since then stays on the list, one
  whose memory is saved in its disk stays as it is today, and one deleted since then is on the list again,
  switched off. An encrypted folder that was no longer shared is shared again, locked. The page also says when
  that version is older than the lowest one Kiboto installs without a password, and when it is from before
  encrypted shared folders (2.1.5 and older): it can't open them, and they open again after the next update.
  With 2.1.2 and older the tokens of apps and phones go: those have to sign in again. It asks for a password
  and then goes back to the version it named, or to none; it shows how far it is, and goes on without the
  screen. This version does that work itself: where it is too broken for that, `kiboto revert` at the console
  stays, and the page gives the line that works on this machine. If that version does not start, today's comes
  back with today's settings. On a full system disk it does not begin. Afterwards Kiboto does not update
  itself: the newer version waits under Updates.

The password is that of an administrator of Kiboto, or root's on this machine; one password allows one change.
Kiboto's check of the administrators' passwords is one that root keeps, so it works while Kiboto is down. Tab
shows what you type, and the page names the keyboard's layout. After five wrong passwords or codes within 15
minutes it waits; a right one in between does not free the others. What was typed is gone with Esc, after a minute without a key, and when you go to another console;
it is never written down. Each change, and each wrong password, is one line in the root service's log
(`/var/lib/kiboto/door-audit.log`), a change with the name of whose password it was.

Nothing is restarted or changed while an update or Debian's packages are being installed, or while the system disk is cleaned up. After an update that was cut
off, Enter lets Kiboto finish it or go back to the version before. For a disk that is
still full after making room it shows the lines to type after signing in as root. **Esc** goes back, **T** opens the
login prompt. The menu closes after three minutes without a key, a result after ten. A photo of a result
shows no names of people, folders or apps, except for the one-time password's own page; it does show the
machine's address at home and Kiboto's version.

The menu is the one part of the screen that runs as root, because it starts Kiboto's services again. It
opens only from a key at the machine: it listens on no port, and on no socket another program could reach. Of
root's rights it keeps the reading of files. A second process, which reads no keys, has the right to change the
network: it lists the firewall's rules, checks the password and makes the change, nothing without the right
password. The menu can write Kiboto's own network files, its records of the change and of wrong passwords, and
the line in the log, and nothing else. For a one-time password the second process has systemd run Kiboto's own
programs beside it: one that says which administrators are turned on and checks the code, and `kiboto
reset-admin`; to go back a version, `kiboto revert`, which gets the version it named only to compare it. The menu itself sees neither the accounts nor anybody's second step. If the version of
Kiboto in use cannot even start it, the version before is tried, and after that a page of text says what you can
do. It comes and goes with the machine's own screen; going back to a version without it, or uninstalling
Kiboto, gives the sixth console its login prompt back. To do without it,
run `ln -sf /dev/null /etc/systemd/system/autovt@tty6.service` and `systemctl daemon-reload` as root: updates
leave it so, and the sixth console then stays empty.

## Services and logs

**Settings › System › Services and logs** is for administrators, for the day something does not work. Normally
nobody needs it.

- **Services** lists the parts Kiboto is made of. One that failed, or that starts and stops again and again,
  stands first: since when, what does not work meanwhile, its last error lines, and what helps where the
  error makes that certain. Restart asks first where somebody notices it, such as shared folders with devices
  connected. The root service, the pools and the firewall have no Restart: restarting them would cut off more
  than it repairs. Restarting Kiboto is there too.
- **Logs** shows what these parts, the kernel and whatever has failed wrote down, out of systemd's journal. It starts with today's problems, the same
  message once with how often it came; Everything shows each line. Choose a part and a time, look for a word, tap a
  line to see what happened around it, or turn on Live. One look reads for about three seconds: on a
  machine that wrote a lot, the page says how far back it came, and **Look further** goes on.
- **Save…** makes a text file of what is shown, or of everything of that time (up to the newest 50,000 lines).
  After five minutes of looking it ends and says so.

Passwords, keys and tokens that Kiboto recognizes are replaced by `[REDACTED]` before a line leaves the root service, also
in the file; a search cannot find them. A secret in a form nobody knows stays readable, and so do names, addresses
and file names: read the file before you give it to anyone.

The page, its search and the file hold the own lines of the services in the list, what systemd says about them, the
kernel's own lines, and, as long as they are failed, the other units of Debian that have failed. SSH is on the list, so
sign-ins over SSH are in it, with the names that were tried. Everything else in the journal is left out by the root
service: what other programs and scheduled jobs write, also from the Terminal app, what an app logs through Docker,
who opened which shared file (the Activity app has that), sign-ins at the machine, commands typed with `sudo`, and
audit records. Of a failed unit that runs what somebody typed or scheduled (cron, a sign-in, a command started with
`systemd-run`), the page says only that it failed. On the machine itself `journalctl` shows everything, to root.

## When a disk fills up

Kiboto sends an alert when a pool or its own disk is nearly full. On a full pool, new files and
copies fail until there is room again: empty Trash in Files (deleted files still take
space there), delete snapshots you no longer need under Storage, move files to another pool, or add
a drive. A full system disk can stop Kiboto itself. At the console, `sudo apt clean` and
`sudo journalctl --vacuum-size=200M` free space Debian keeps for itself. Kiboto keeps only the five
newest copies of the system, so they do not grow without end. Never put your own files on the
system disk: it is not storage.

### Encrypted system disk caveats

The USB stick's second entry installs onto an encrypted system disk (LUKS under LVM). Before choosing it, note its current limitations:

- **Console passphrase on every boot (no TPM auto-unlock yet):** The passphrase must be typed at the machine's physical screen and keyboard at every start. TPM 2.0 auto-unlock currently applies to encrypted *data* pools, not the system disk.
- **No GRUB boot-menu rollback:** The system disk is btrfs so snapshots are kept, but kernels live on a separate unencrypted `/boot` area, so the boot menu cannot switch copies automatically.
- **No system-disk mirror or live move:** Adding a second system disk (btrfs RAID1 mirror) and live system-disk moves require an unencrypted UEFI btrfs system disk.
- **Monitor and keyboard required:** Initial USB installation and every encrypted reboot require local console access. The screen that asks for the passphrase names
the keyboard layout it is typed with. **Esc** there changes to a plain text screen that asks the same.
Should a file of that screen be damaged, the machine asks in plain text by itself. It chooses Debian's guided encrypted LVM by itself
(the method menu is not shown) and asks before it writes to the disk, as the first entry does; No
there goes back to the overview of the disk. On a disk that still carries parts of a RAID array or a
volume group (drives from an old NAS), both entries ask before taking them apart: they may span other
disks.

A release's install image carries what the install needs: Debian's own packages with Debian's
signed package lists of the day it was built, Kiboto itself, and its signature. The packages are
checked with Debian's keys, as when they come from Debian's servers, and anything newer still comes
from those servers. Debian's installer itself still asks for a network connection; Kiboto's first
start installs from the stick. After the install, the machine's package sources are Debian's
servers, and Debian's security fixes arrive as before.

## Encrypted pools

A new pool can be encrypted whatever it is made of. A ZFS pool uses ZFS's own encryption; a btrfs
or ext4 pool is made on LUKS2-encrypted drives. Either way the key is one recovery key, shown once
when the pool is made, and with automatic unlock on, the machine opens the pool at start with a key
sealed to it. Without Kiboto, any Linux opens such a pool with the recovery key: `zpool import` and
`zfs load-key` for ZFS, `cryptsetup open /dev/sdX name` on each drive for btrfs and ext4. Changing
the recovery key of a btrfs or ext4 pool needs automatic unlock on, since its drives take a new key
only with the current one. For now an encrypted btrfs or ext4 pool takes no added drive, and it
can't be renamed, ejected or disconnected (lock it instead). A mirror still opens and mounts with
one drive gone; a dead drive is then replaced from Replace a drive (with the pool's recovery key or
the machine's), and a failing one that still reads can be copied to a spare first.

## Locking encrypted pools to Secure Boot (PCR 7)

Encrypted ZFS pools can unlock by themselves at start with the machine's TPM 2.0 chip. With the
**Encryption** button on the pool's card (Settings → Storage → Drives and pools) you can also lock that to Secure Boot (**Strict Secure Boot lock, PCR
7**) once your 120-bit recovery key is kept somewhere safe. PCR 7 measures the Secure Boot settings
and keys, so a change to them (Secure Boot turned off, new keys, an updated list of refused
signatures) stops the automatic unlock: type the recovery key once, and the pool is sealed again.

## A new system disk

If the system disk dies, put in a new one, install again from the USB image, and choose "Look on
this machine's drives" in setup: Kiboto finds the settings copy on your pools, asks for the recovery
key, brings the pools back and restarts with your people, shares and apps as they were. Type the
recovery key before you look, and encrypted pools that unlocked by themselves are looked into too:
each carries a key box that the recovery key opens (pools made, unlocked or set to unlock by
themselves from 1 Dec 2026 on). The same recovery key also unlocks such a pool afterwards under
Storage, besides the pool's own key. A pool that asks for its key at every start, or is tied to
Secure Boot (PCR 7), carries no box: only its own recovery key opens it, as before.

The settings Kiboto keeps on the system disk itself (a fixed address, VLANs, a bond or the bridge for
virtual machines, time servers, the ZFS memory limit and the power profile) are written down in the
settings copy too. They are not put back by themselves: Settings → System → Updates then shows them, with what
each would change on this machine, and **Put them back** sets them. The network settings are tried
first, with the usual way back, so a fixed address that does not fit this network is undone by
itself. A port this machine does not have is named and left out.

What does not come back that way yet:

- Data an app keeps in a Docker named volume made before 1 Dec 2026. Since then, a Compose file's
  named volumes keep their files in the app's own folder on its pool (`<app folder>/volumes`), so
  snapshots, app backups and a new system disk keep them; a volume that was there already stays
  where Docker keeps it. Back those older apps up before, from inside the app.

## Taking it off again

```bash
sh /opt/kiboto/current/packaging/install.sh --uninstall
```

Kiboto's service and files go; your pools, shared folders and apps are not touched, and the packages
stay installed. Add `--purge` to remove Kiboto's settings as well.
