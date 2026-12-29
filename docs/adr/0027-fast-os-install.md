# ADR 0027: A faster Kiboto OS install

- **Status:** Accepted (decisions of 16 and 27 Dec 2026 below; options 1, 2, 3, 4 and 5 built, option 7
  as a prototype beside the release's install image)
- **Date:** 2026-12-15
- **Decides:** where the install time of Kiboto OS goes, what to change first, and which choices
  (ZFS packaging, an image-based install) the owner has to make

## Question

Omarchy, an Arch Linux setup, installs from its USB stick in seconds to a few minutes. Kiboto OS,
on Debian 13, takes about ten minutes after the person has answered the installer's questions.
Why is the gap so large, and what would make Kiboto OS install fast?

## How Kiboto OS installs today

The install image is Debian's official netinst image with Kiboto's files added
(`packaging/image/build-image.sh`, built for a release by `scripts/build_release_image.sh`). It
runs in two parts.

**Part 1: Debian's installer (d-i)**, answered by `packaging/image/preseed.cfg` (or
`preseed-mirror-luks.cfg` for the encrypted entry, which builds no mirror):

1. Hardware detection, network, preseed, then partitioning: btrfs with the system in `@rootfs`
   (or LUKS under LVM with btrfs on top, and a separate `/boot`).
2. The base system, unpacked from the netinst image (debootstrap), with the kernel that is on the
   image.
3. `apt-setup` against `deb.debian.org` and the security archive.
4. `pkgsel`: `pkgsel/upgrade full-upgrade`, tasksel `standard, ssh-server`, and Plymouth for the
   splash.
5. GRUB, then `preseed/late_command` runs `packaging/image/late.sh`. It makes the `@docker`
   subvolume, writes SSH and firewall settings, puts the branding in place, and adds
   `kiboto-firstboot.service`.

**Part 2: the first start** runs `packaging/install.sh` through `kiboto-firstboot`:

1. Waits for the network, then `apt-get update`.
2. Installs `linux-headers-$(uname -r)`, `linux-headers-amd64` and the `TOOLS` list: about 160
   packages with their dependencies (Samba, NFS, Docker, QEMU, OVMF, VA-API drivers and others).
   The kernel headers also pull in a compiler, for the ZFS build.
3. Installs `zfs-dkms`. DKMS compiles ZFS from source for each kernel whose headers are installed.
   With Secure Boot on, it signs the module with a key made on this machine, and `mokutil` queues
   that key for the firmware.
4. Installs `zfsutils-linux` and `zfs-zed`, and holds them.
5. Configures Docker, then pulls the Kiboto container image (`docker pull`, or `docker load` from
   an offline folder if one is on the stick).
6. Copies Kiboto's own files and its Python packages out of that image into `/opt/kiboto`, checks
   the signature, and starts `kiboto-door` and `kiboto`. The image itself is then deleted.
7. Moves the network from ifupdown to systemd-networkd, with a timed way back.

The release ISO carries no packages beyond the netinst image and no Kiboto image.
`build-image.sh` and `install.sh` already support an offline folder (`KIBOTO_OFFLINE_DIR`,
`/var/cache/kiboto/offline`), but the release build does not fill it.

### Where the time goes

Two complete installs were timed from their logs. One was a test virtual machine, read from
`/var/log/installer/syslog`, apt's history, `dpkg.log` and the journal. The other was the public
CI log of `promote.yml` run 48425534421 on a GitHub-hosted runner.

On the runner, d-i took 284 s and the first start took 332 s to a healthy Kiboto: about ten
minutes. On the test machine the split was the same, 45% and 55%.

Time the installer spent waiting for a person (keyboard, disk, root password, "Write the changes
to disks?") is left out of the shares below. The shares are from the test machine.

| # | Phase | Share |
|---|---|---|
| 1 | d-i: detection, network, preseed, partitioning | 7.5% |
| 2 | d-i: base system from the image, first kernel | 12% |
| 3 | d-i: mirror set-up | 1% |
| 4 | d-i: full-upgrade (brings a second, newer kernel), standard task, SSH, Plymouth | 14% |
| 5 | d-i: GRUB | 3% |
| 6 | d-i: finish (late.sh, branding) | 5% |
| 7 | Restart | 2% |
| 8 | First start: package lists, kernel headers, compiler, `TOOLS` (download and dpkg) | 15% |
| 9 | First start: `zfs-dkms` (the DKMS build is almost all of it) | 28.5% |
| 10 | First start: ZFS tools, event daemon, Docker restart | 2% |
| 11 | First start: Kiboto image download and copy-out | 6.5% |
| 12 | First start: Kiboto files, signature, services, health | 1.5% |
| 13 | First start: network move to systemd-networkd | 2% |

The same time, grouped by cause (the causes cut across phases):

| Cause | Share | Why |
|---|---|---|
| **ZFS compiled on the machine** | about 28%, about 32% with the compiler and headers | Debian ships ZFS only as DKMS source, so every machine compiles it. When the running kernel is not the newest one installed, it is built twice: an `install.sh` run on a cloud image built it for two kernels, one after the other. |
| **Package-by-package install with maintainer scripts** | about 28% | debootstrap, pkgsel and the first start's `TOOLS` together unpack and configure about 540 packages one by one. Each `apt-get` run processes its own triggers. |
| **initramfs rebuilt again and again** | about 14% | 11 initramfs builds in d-i and 3 at the first start. The full-upgrade adds a second kernel, so most triggers build two initramfs images. pkgsel makes separate `apt-get` calls (upgrade, standard, ssh-server, Plymouth), and each call ends with its own trigger run. Plymouth's theme and `late.sh` add more. |
| **Downloads** | about 8% on the measured fast line; estimated 20–35% on a 20–50 Mbit/s home line | About 160 MB in d-i, about 230 MB of `.deb` files at the first start, and 667 MB (gzip) for the Kiboto image. About 1.06 GB in all. |
| **The Kiboto container image used only to carry files** | 6.5% (more on slow lines) | 667 MB is downloaded and about 1.9 GB unpacked. That is done to copy out about 155 MB (zstd) of code and Python packages, and then the image is deleted. |

Everything else (restart, network move, GRUB) is small and mostly needed.

Some causes were checked and are not large. dpkg's per-file `fsync` already costs little in d-i,
because `base-installer` writes a `force-unsafe-io` setting for the duration of the install. At
the first start it would apply to about 7% of the install time (the dpkg part of phase 8), so it
can save only a fraction of that. The standard task is about 4%.

## Why Arch and Omarchy install fast

- **Omarchy does not install packages at install time; it writes an image.** The current Omarchy
  ISO writes a pre-built btrfs root image (`omarchy-root.sfs`) to disk with its own multi-threaded
  writer (`omarchy-image-write`). The writer decodes zstd blocks in parallel and writes them with
  `O_DIRECT`. Only per-machine packages are then installed, from an offline mirror on the stick.
  Medium checks, LUKS key calibration and boot set-up run in the background or in parallel. Its
  README says the install "takes seconds on fast modern hardware and up to 5 minutes on an older
  computer".
- **The earlier Omarchy ISO (2025) also never downloaded anything.** It ran `archinstall` from a
  JSON config, against an offline package repository built into the ISO with `pacman -Syw` and
  `repo-add`, with `ParallelDownloads`.
- **Omarchy builds no kernel module at install, and asks for Secure Boot to be off.** It has no
  ZFS. Its README tells people to turn Secure Boot off. Kiboto supports Secure Boot and ZFS, and
  both cost time.
- **pacman's design keeps package installs cheap:**
  - Arch packages have been zstd since 2019–2020. Arch reported decompression about 13 times
    faster than xz, for about 0.8% larger packages.
  - Install scripts (`install=` in a PKGBUILD) are optional per package.
  - ALPM hooks run once per transaction for all matching packages. mkinitcpio's hook builds each
    kernel's initramfs once per transaction, however many kernel, firmware or systemd packages
    triggered it.
  - pacman does not `fsync` each file. Arch rejected that as too slow, and left it to a hook.
  - `ParallelDownloads` opens several download streams. APT uses one connection per host, with
    pipelining.
- **Debian's equivalents exist but are not on by default in d-i.** `eatmydata-udeb` can wrap dpkg
  during pkgsel, but it is opt-in. pkgsel once ran `update-initramfs` only once at the end (0.46,
  2017), then went back to normal triggers (0.61, 2018). On debian-boot in 2021, a proposal to turn
  eatmydata on by default reported large gains on VMs without a write cache. It was not adopted.

The main lesson is about where the work happens, not about Arch against Debian. Omarchy builds the
system once, in CI, and copies it. Kiboto builds it on every machine: from packages in d-i, then
from packages again at the first start, and from source for ZFS.

## Options, ranked by gain against effort and risk

Gains are shares of today's install time, estimated from the table above. Each option can ship on
its own. Options 1, 2 and 6 need no decision. Options 3 and 4 need a yes (decisions 4 and 3).
Options 5, 7 and 8 need a real choice (decisions 1 and 2).

### 1. One initramfs build at the end (small effort, low risk) — gain about 10%

- **What changes:**
  - `preseed.cfg` and `preseed-mirror-luks.cfg`: `preseed/early_command` runs
    `packaging/image/boot-files.sh hooks`, which puts two steps into the installer's own hook folders.
  - Once the base system is unpacked and before its kernel is installed (`base-installer.d`),
    `boot-files.sh later` moves Debian's `update-initramfs` aside with `dpkg-divert` and puts a
    stand-in in its place. While the installer runs, the stand-in lets a build (`-c`) or an update
    (`-u`) wait; anything else (`-d`, `--version`) runs as asked.
    `update-initramfs.conf` cannot do this in the installer: it belongs to `initramfs-tools`, which is
    installed only with the kernel, after the base system. pkgsel uses the same `dpkg-divert` pattern
    for `fc-cache`. The stand-in looks for a mark in the installer's own memory (`/run`, seen from the
    new system through `/proc/1/root`), so a stand-in left behind on an installed machine does what it
    is asked.
  - `late.sh` ends with `boot-files.sh now`: option 2's kernel removal, then one build for the kernel
    that stays, checked (the file exists and is not empty), then `update-grub`, checked (the boot menu
    loads that file). A failure stops the installer with an error. It also adds the drivers that
    finish-install's own last build (`10update-initramfs`) would add (`bochs`, `cirrus`), because
    that build waits too.
  - After the installer's own last steps, `boot-files.sh after` gives Debian its `update-initramfs`
    back. If `late.sh` did not run, it builds what is missing then.
  - `install.sh`, on a machine it installs (never on an update, which goes to Kiboto's own updater
    first): `update_initramfs=no` from before `packages()` until after the network move, then `yes`
    and one `update-initramfs -u`. A mark in `/etc/kiboto` makes a run stopped by a power cut give the
    setting back at its next try, and a stop with an error gives it back and builds on the way out.
    A setting of the person's own (`no`, `all`) is left alone. It also puts back a stand-in an
    installer left behind.
  - Also in the same hooks: preseed `man-db/auto-update false` during the install, then one
    `mandb` run in `late.sh`, with `auto-update` turned back on.
- **Stays the same:** the packages, the layout, the boot menu.
- **Impacts:**
  - Secure Boot, LUKS, boot environments, update and revert: none.
  - The LUKS entry needs its `cryptsetup` hooks in the final initramfs. The final build comes after
    every package and setting, so it has them.
- **Risk:** if the final run is skipped, the machine boots with an initramfs that lacks the
  Plymouth theme, the `.link` file or the `cryptsetup` hooks. `late.sh` fails loudly, not silently.
- **Proof:** `scripts/iso_install_check.sh` (boots, restarts, everything healthy) now also checks one
  kernel, exactly one `update-initramfs: Generating` line in the installer's log, the splash and the
  network port's `.link` file in the initramfs, and Debian's `update-initramfs` back with
  `update_initramfs=yes`. The encrypted entry in a VM, and `scripts/os_install_check.sh` with and
  without `KB_OS_SECURE_BOOT`.

### 2. One kernel (small effort, low risk) — gain about 3–6%

- **What changes:**
  - `late.sh` (`boot-files.sh now`): after the full-upgrade, purge the image's older `linux-image-*`
    when a newer one is installed, before GRUB's last update. This leaves one kernel to build
    initramfs and ZFS for. Debian's `linux-image-amd64` stays, and the purge happens only when it
    names the newest kernel. It runs only inside Debian's installer (`in-target`), so the running
    kernel of an installed machine is never removed.
  - `install.sh` keeps building ZFS for two kernels when a machine runs an older kernel than the
    newest one installed. ZFS must load now and also after the next restart. On a Debian set up by
    hand, the guide can suggest `apt full-upgrade` and a restart before `install.sh`, which saves
    that second build.
- **Stays the same:** `pkgsel/upgrade full-upgrade`, so the machine still starts with Debian's
  security fixes.
- **Impacts:** the GRUB menu lists one kernel fewer. Boot environments and revert are not affected,
  because they work on btrfs copies and not on old kernels.
- **Proof:** the same checks, plus a look at the installed machine: one `vmlinuz-*` in `/boot`
  and one kernel folder under `/var/lib/dkms/zfs/*/`.

### 3. Kiboto as a signed native bundle, not a container image (medium effort, low risk) — gain about 5% on a fast line, more on slow lines

- **What changes:**
  - CI makes a second release asset, `kiboto-<version>-native-amd64.tar.zst`. It holds `backend`,
    `static`, `app.py`, `requirements.lock`, `packaging` and the Python 3.13 site-packages. That is
    about 155 MB, against 667 MB to download and 1.9 GB to unpack for the image.
  - The asset is listed in `SHA256SUMS` and signed with cosign like the ISO.
  - `install.sh` (`code_from_image`) and `backend/services/native_update.py` (`extract`) take the
    bundle when one is published. Otherwise they fall back to the image.
- **Stays the same:** the container image stays the product for Kiboto Companion. The update,
  revert and copy-before-update steps are unchanged.
- **Impacts:**
  - The signature check moves from "image digest signed by CI" to "bundle checksum signed by CI".
    It must stay as strict: the same identity regexp, and tags only.
  - Docker is still installed for apps.
- **Proof:** `os_install_check.sh` and `os-upgrade` (`KB_OS_FROM`) with the bundle. The ISO
  check. A test that a tampered bundle is refused before anything is unpacked.

### 4. Everything on the stick: an offline package pool and the bundle (medium effort, low risk) — gain about 8% on a fast line, estimated 20–35% on a slow one

- **What changes:**
  - `scripts/build_release_image.sh` fills `KIBOTO_OFFLINE_DIR`. It holds the `.deb` files the
    first start needs (headers, compiler, `TOOLS`, ZFS) and the d-i upgrade, with Debian's own
    signed `InRelease` and `Packages` files from the same day, plus the native bundle and cosign.
  - `install.sh` then uses that source without `[trusted=yes]`, checked against
    `debian-archive-keyring`. Whether the security suite's `Valid-Until` needs
    `check-valid-until=no` for this one source must be tried.
- **Stays the same:** online installs still work. Debian's daily security fixes still arrive after
  the install.
- **Impacts:**
  - The ISO grows by roughly 0.4–0.6 GB (estimate).
  - It also delivers the "installer that works without internet" that `docs/KIBOTO_OS.md` lists as
    planned.
  - Packages on the stick are as old as the release. The machine catches up through
    `unattended-upgrades`.
- **Proof:** the ISO check run with QEMU's network cut after d-i. The normal ISO check.

### 5. Lazy ZFS: build it when the first ZFS pool is made (medium effort, medium risk; owner decision 1) — gain about 30% for machines without ZFS

- **What changes:**
  - `install.sh` stops installing `zfs-dkms`, the headers and the compiler at install time.
    `HELD` stays as it is for machines that have ZFS.
  - Storage set-up offers ZFS with a note that it takes a few minutes. The door gets an operation
    that installs ZFS and shows progress.
  - `pool_probe`/"Look on this machine's drives" sees ZFS members by their `blkid` type without
    the module, and offers to install ZFS before importing.
  - `pools_at_boot.py`, `secure_boot.py`, `host_set.py` and `kiboto-kernel-zfs.sh` already handle
    a machine without `zfs-dkms`.
- **Stays the same:** btrfs remains the default. ZFS pools work exactly as today once ZFS is
  there.
- **Impacts:**
  - **Secure Boot:** the key enrolment at the firmware moves to the moment of the first ZFS pool,
    with a restart then. A machine that never uses ZFS never sees the blue MOK screen.
  - Later kernel updates also skip the DKMS build on machines without ZFS.
  - LUKS, boot environments, update and revert: none.
- **Proof:** `os_install_check.sh` (ZFS absent after install, present after the first ZFS pool).
  `os-upgrade` already makes a ZFS mirror through the API, so it covers the install-on-demand path.
  `os-secure-boot` must queue the key when the pool is made, not at the install.

### 6. Smaller trims (small effort, low risk) — gain about 2–6%

- Unsafe dpkg I/O during the first start only: `force-unsafe-io` in `/etc/dpkg/dpkg.cfg.d/`,
  removed again with a `sync` at the end. A power cut in that window already leads to a retry
  (`dpkg --configure -a`).
- Drop or trim the standard task (about 4%). This changes which console tools people find, so it
  is a small owner choice. The recommendation is to keep it.

### 7. Image-based install with Debian's own installer (large effort, medium risk; owner decision 2) — estimated total 2–4 minutes plus ZFS as decided

- **What changes:**
  - CI builds the Kiboto OS root filesystem once per release. It uses mmdebstrap or live-build from
    a pinned `snapshot.debian.org` date, and adds the `TOOLS`, Docker, Plymouth, the branding and
    Kiboto's files and venv. It is packed as `live/filesystem.squashfs` (zstd).
  - d-i's own `live-installer` udeb (in trixie, version 58) copies that file to the target in
    place of debootstrap and pkgsel. It is made for live media: it looks for
    `/cdrom/live/filesystem.*`, the layout live-build produces.
  - The preseed keeps the same three questions and the same partman recipes. `late.sh` keeps its
    per-machine work: SSH keys, machine id, `@docker`, the firstboot unit, and one initramfs build.
  - The first start then only starts Kiboto and moves the network.
- **Stays the same:**
  - It is still Debian's installer, so this is not an "own installer".
  - The dpkg database is complete, so `apt` works as on any Debian.
  - `install.sh` stays the path for a Debian set up by hand, and its CI check stays.
- **Impacts:**
  - **btrfs and boot environments:** the copy goes into `@rootfs`, which partman creates, so
    copies before updates and the GRUB rollback entry work as today.
  - **LUKS:** partman's guided crypto is unchanged, because the copy happens after it.
  - **Secure Boot:** Debian's signed shim, GRUB and kernel come in the image unchanged. ZFS follows
    decision 1.
  - **Update and revert:** unchanged, because they work on the installed machine.
  - **Freshness:** the image is as old as the release. Rebuilding it on each release, and nightly
    for `main`, keeps the gap small.
- **Effort:**
  - A reproducible root build in CI.
  - Roughly 1 GB more on the ISO (estimate).
  - Getting the udeb into the installer. Either d-i loads it from the stick, which must be done
    without breaking the checks on Debian's signed indexes, or the whole ISO is built with
    live-build. This is the first question for the prototype.
  - If ZFS is built into the image, that is a binary module, and option 8's licence question
    applies.
- **Proof:** `iso_install_check.sh` unchanged, which is the point: the same 15 checks.
  `os_install_check.sh` unchanged for the `install.sh` path. Add a check that `dpkg --audit` and
  `apt-get check` are clean on the installed machine.

### 8. ZFS built in CI and shipped as a binary module (large effort, licence question; owner decision 1) — gain about 28% for everyone, ZFS users included

- **What changes:**
  - CI builds `zfs-modules-<kernel ABI>` for each Debian 13 kernel ABI. Debian's `zfs-linux` source
    has a binary-modules target, and OpenZFS documents `native-deb-kmod`.
  - The modules are published in a Kiboto apt repository signed by a Kiboto key. With option 7,
    they are already inside the image.
  - DKMS stays as a fallback for a kernel CI has not built yet. `kiboto-kernel-zfs.sh` already
    keeps GRUB on a kernel that has ZFS until the new one has it.
- **Impacts:**
  - **Secure Boot:** modules are signed by a Kiboto key kept in CI. Each machine enrols that
    public key once, the same blue screen as today. After that, new kernels need no new step.
  - The key becomes a project-wide secret. A leak affects every machine.
  - Debian ships ZFS only as source in `contrib`.
- **Licence:** this is a binary distribution of a CDDL module for a GPL kernel. Canonical (Ubuntu),
  Proxmox and TrueNAS ship such binaries. Debian does not. Software Freedom Conservancy calls it a
  GPL violation. SFLC calls it defensible in practice. This ADR records the positions only. It is
  not legal advice.

### Ranking

| Rank | Option | Gain (est.) | Effort | Risk |
|---|---|---|---|---|
| 1 | One initramfs build | ~10% | small | low |
| 2 | One kernel | ~3–6% | small | low |
| 3 | Native bundle | ~5% (fast line), more on slow | medium | low |
| 4 | Offline pool on the stick | ~8% (fast), 20–35% (slow) | medium | low |
| 5 | Lazy ZFS | ~30% without ZFS | medium | medium |
| 6 | Smaller trims | ~2–6% | small | low |
| 7 | Image-based install | to an estimated 2–4 min | large | medium |
| 8 | Prebuilt ZFS | ~28% for all | large | licence, key custody |

Options 1 to 4 and 6 together save an estimated quarter to a third of today's time on a fast line,
and more on a slow one. Adding option 5 brings a machine without ZFS to well under half of today's
time. Option 7 comes closest to Omarchy's way of installing. Options 5 and 7 do not depend on each
other.

## Decisions for the owner

1. **How ZFS reaches the machine.**
   - (a) As today: DKMS at the install.
   - (b) Lazy: DKMS when the first ZFS pool is made or a ZFS pool is found.
   - (c) Prebuilt in CI and shipped as a binary.

   (a) is the slowest. (b) keeps Debian's source-only route and moves the wait, and the Secure Boot
   step, to the people who choose ZFS. (c) is fastest for everyone. It needs the owner's own view of
   the licence question and a CI signing key.
   **Recommendation: (b) now; (c) only after the owner has settled the licence question with their
   own advice.**
2. **Image-based install.**
   - (a) Keep installing from packages, with options 1–6.
   - (b) Build the root filesystem in CI and copy it with d-i's `live-installer`.

   (b) changes how releases are built, but keeps Debian's installer and its questions.
   **Recommendation: (b), after a prototype has passed `iso_install_check.sh`.** It is not a new
   installer of Kiboto's own: Debian's installer stays.
3. **Offline stick.** A larger download (roughly 1.2–1.4 GB instead of about 800 MB) in exchange
   for an install that needs no network.
   **Recommendation: yes.**
4. **Native bundle as a release asset.** A second signed file per release.
   **Recommendation: yes.**
5. **Standard task.** Keep it or trim it.
   **Recommendation: keep it.** The gain is small and people use those tools at the console.

## Decisions (16 Dec 2026)

1. **ZFS:** built only when needed (lazy, option 5): at the first ZFS pool, or when a ZFS pool is
   found. The Secure Boot key step moves there. ZFS prebuilt in CI (option 8) was not chosen.
2. **Quick wins:** all four are built now: one initramfs build (option 1), one kernel (option 2),
   the signed native bundle (option 3) and the offline package pool on the stick (option 4).
3. **Image-based install (option 7):** prototyped after the quick wins. It replaces the package
   install only if `iso_install_check.sh` passes with LUKS, the mirror and the boot snapshots.
4. **Standard task:** kept.

## Decisions (27 Dec 2026)

1. **Mirror:** a mirrored system disk is no longer a condition for option 7 to replace the package
   install. No entry of the start menu builds one today, so there was nothing to compare with. It
   becomes a feature of its own later. Encryption and the start-up snapshots must still pass, with
   the checks unchanged.
2. **Network firmware:** goes on every install, for wired and Wi-Fi cards, from Debian's
   `non-free-firmware` section. A card added or swapped later then works without the network it
   would need to fetch its firmware. `firmware-netronome` stays out: 141 MB, for cards used only in data
   centres.
3. **Trust:** Kiboto's build checks Debian's signature on every package once and packs the finished
   system. The machine then checks that finished copy, and no longer each package. Updates after the
   install are checked against Debian as before. Before this becomes the normal install, the machine
   must check Kiboto's signature on the finished system, not only a checksum on the same stick.

### Who checks what

| What | The release's install image today | The image-based one |
|---|---|---|
| Debian's base system | Kiboto's build, as part of Debian's netinst image, whose signature it checks; Debian's installer trusts the packages on its own medium | Kiboto's build, each package, against lists Debian signed; what went in is written down with its checksum |
| The packages Kiboto adds | the machine being installed, each one, against lists Debian signed | Kiboto's build, as the base system |
| The finished system | does not exist | the machine being installed: as a whole before it touches a disk, and each file once it is on the disk |
| Everything Kiboto put on the stick (its `kiboto` and `live` folders) | nobody, file by file | the machine being installed, before it touches a disk: each file against a list on the stick, and for a release that Kiboto's build service signed the list for exactly that version |
| The few packages one machine needs and another does not (boot loader, encryption, microcode) | from Debian's medium: as its base system; from Kiboto's offline folder or the network: the machine, against the signed lists | the same |
| Kiboto's own files | the machine, against the checksum its install script names | Kiboto's build, against the same checksum, then as part of the finished system |
| The install image itself | the person, as the install guide says | the same |
| Updates after the install | the machine, against Debian's and Kiboto's signatures | the same |

Debian's installer never checked a signature on each package of its own medium (it sets
`APT::Authentication::TrustCDROM`, which counts for a `cdrom:` source only; the installed machine has
none): there the signature on the whole netinst image counts, which Kiboto's build checks. What moves
from the machine to the build is the check of the packages Kiboto adds. The build has no way round it:
it stops when a list is not signed by Debian, when a package is not the one the list names, and when a
package in the system is in none of the lists.

The machine's check starts with a checksum built into the installer on the same stick, and goes on with
Kiboto's signature ("The signature on the stick's files" below). It finds a damaged stick, a file changed,
added or taken away by accident, a system of another version, and an image that is not a Kiboto release.

**It does not protect against somebody who changes the stick on purpose.** The installer and the check come
from that same stick, and two scripts of its `kiboto` folder run before the check does (`boot-files.sh` and
`stick-source.sh`, at the installer's start): one changed file is enough to get round it. As today, what
protects against that is the signed checksum of the install image, which the person checks after the download
and before the stick is written.

The stick is read twice, for that checksum and for the copy, and a failing stick can read differently
the second time. The files on the disk are therefore checked against a list of their checksums made when
the system was built, by the new system's own `sha256sum`, before the install goes on.

In the install guide (`docs/KIBOTO_OS.md`, under *Check the download → Who checks what*, covering both `install.iso` and the side-by-side `install-fast.iso`):

> Kiboto OS comes as a finished system. When we build it, every Debian package in it is checked against
> Debian's signature. Before the installer changes a disk, your machine checks that the copy on the stick
> is not damaged. That the download comes from us is what the signed checksum shows: check it before you
> write the stick. Updates later on are checked against Debian's and Kiboto's signatures, as always.

### Built: options 1 and 2

Counted from the logs of earlier installs (see "Where the time goes") and of check runs of this
batch: the install image check (`iso-check.yml`, run 49716537026 on a GitHub-hosted runner) and
`os_install_check.sh` on a test machine for `install.sh` on plain Debian.

| | Before | After |
|---|---|---|
| initramfs builds in Debian's installer | 11 (two kernels) | 1 (checked by the install image check) |
| kernels installed by the install image | 2 | 1 (checked by the install image check) |
| initramfs builds when `install.sh` installs Kiboto on plain Debian | 3 | 2 (measured) |
| ZFS DKMS builds on the install image's machine | 2 when the second kernel's headers come too | 1 |

On plain Debian one build is still extra: a newly installed kernel makes its own first build
(`update-initramfs -c`), which `update_initramfs=no` does not hold back. Holding it too would touch
the path installed machines use for updates, so it is left as it is.

Time on the GitHub-hosted runner, public runs: Debian's installer 284 s before (promote run
48425534421), 288 s after; the first start 332 s before, about 304 s after. That runner has fast
disks and CPUs, so each initramfs build costs it little and the difference is within the runner's
spread. The gain shows on slower machines, where one build takes several seconds; the share in
"Where the time goes" (about 14%) comes from such a machine.

### Built: option 3

- **Made:** `scripts/native_bundle.sh` packs the bundle from the full amd64 image the same CI run
  built: the five parts `code_from_image` copies (`backend`, `static`, `app.py`,
  `requirements.lock`, `packaging`), the image's build values, its Python site-packages, and
  `native.env` (the Python version the packages are for, and the image it came from). The `ci.yml`
  job `native-bundle` keeps it as the run's artifact `native-bundle` on every image build.
- **Released:** a version tag's release carries it as `kiboto-<tag>-native-amd64.tar.zst`. It is
  listed in the release's `SHA256SUMS`, which CI signs keyless as before
  (`SHA256SUMS.sigstore.json`). The release's `install.sh` and its install image name the bundle by
  its address and checksum, beside the image's digest (`scripts/stamp_installer.sh`).
- **Install (`install.sh`):** the bundle is taken only when the script names one for the very image
  it installs. Its checksum must be the one written in before anything of it is unpacked, from the
  install medium's folder or from the release; `--unsigned` does not skip that. Anything else
  (no bundle named, another image, no zstd, a failed download, another checksum, a part missing)
  installs from the image as before, with a line saying why.
- **Update (`native_update`):** the root service takes the bundle only for a release version, on a
  64-bit PC with zstd, when the image was not downloaded for this update. The release's
  `SHA256SUMS` must verify against the Sigstore trust root and be signed by `ci.yml` of this
  repository for exactly that tag (`image_signature.IDENTITY_RE`, then the tag; a main build's
  signature or another version's does not count). The download must have the signed checksum, which
  is checked again before zstd runs. The unpacked version must be the tag's. A bundle that fails any
  of this is removed and nothing of it is unpacked; the page's update then pulls the image and checks
  its signature as before. `install.sh`'s own update and the `os-upgrade` check still pull the image,
  so they keep the image path.
- **Checks:** `iso_install_check.sh` (`KB_ISO_BUNDLE`) and `os_install_check.sh` (`KB_OS_BUNDLE`)
  take a CI-built bundle and say which path installed Kiboto's files ("bundle" or "image").
  `iso-check.yml` takes the bundle of the CI run that built the main image, or packs it from that
  image.

| | Before | After, with a bundle |
|---|---|---|
| container images downloaded to install Kiboto's own files | 1 | 0 |
| container images downloaded for an update from the page | 1 | 0 |
| download for Kiboto's files, share of the image's | 100% | about 23% (the 155 MB estimate above against 667 MB) |
| checks before anything of the release is unpacked, at install | image signature or stamped digest | stamped bundle checksum (the image's own check unchanged) |
| checks before anything is unpacked, at update | image signature | release signature for that tag, bundle checksum, checksum again |
| files a release carries beside its notes | 4 | 5 |

The share is the estimate from option 3, not a measurement of a release. No install times are given
here: the first release with a bundle and its install image check measure them.

### Built: option 4

- **Made:** `scripts/offline_pool.sh` fills the install image's offline folder with Debian's own
  packages, in Debian's own layout (`debian/` and `debian-security/`, each with `dists/` and
  `pool/`). It runs Debian 13's apt with nothing of the building machine's settings and asks it, in
  one set, for what the first start installs (`install.sh`'s `TOOLS` and `FIRST_START`: the
  kernel's headers, ZFS as today, `systemd-resolved`), what Debian's installer adds (the kernel,
  GRUB with Secure Boot's shim, SSH, the splash, the encrypted entry's tools) and Debian's standard
  system, with everything they need. Debian's signed `InRelease` files are copied as they are, and
  each `Packages.xz` is fetched by the checksum its `InRelease` names. Packages that Debian's netinst
  image carries at the same version and that its installer always installs from there (priority
  required or important, and the kernel) are left out. Before the build goes on, apt reads the
  folder as the machine will, and every package the first start installs must be there.
  `scripts/build_release_image.sh` runs it unless `KIBOTO_OFFLINE_POOL=0`; a pool that cannot be
  made stops the image build, so a release never carries a half pool.
- **Also on the stick:** the native bundle (as in option 3) and the image's Sigstore signature
  (`kiboto-image.sigstore.json`, fetched and verified by `scripts/offline_signature.sh` with the
  image's own signature code). With it the first start checks the image's signature without the
  network, against the trust root Kiboto carries; the check is the same. A signature that cannot
  be fetched is left out, and the first start checks online as before. cosign is not put on the
  stick: a release's install script names its image by digest and never runs cosign, and its
  146 MB would take the image past the size decision 3 allows.
- **Debian's installer:** `packaging/image/stick-source.sh` adds an apt-setup step that runs before
  Debian's own. It copies the folder into the new system and puts three lines first in its package
  sources, `signed-by` Debian's archive keyring. apt-setup checks each line with `apt-get update`;
  a line that fails is written commented out, so a changed stick is not used and Debian's servers
  are. At the end of the install the lines go again, and a line in
  `/var/log/kiboto-install-medium.log` says whether the installer used the stick. The image's
  `kiboto` folder carries an empty `.aptignr`: apt-setup's own step for the install medium
  (`apt-cdrom add`) searches the whole medium for package lists, would take the stick's for the
  medium's own, fail, and stop the installer at a question.
- **First start (`install.sh`):** with Debian's lists in the folder, apt reads the stick alone
  first: its lists must pass Debian's keys, or it is not used at all. Then the stick comes first,
  before the machine's own sources, for the install only (`-o Dir::Etc::sourcelist`); apt takes a
  package from the first source that has that very version, so nothing on the stick is downloaded,
  and anything newer still comes from Debian's servers. A line says how many packages came from
  the stick and how many from the network. The stick's source goes after the network move (which
  installs `systemd-resolved`), or however the install ends. The old unsigned `[trusted=yes]` source
  for this folder is gone.
- **Valid-Until:** Debian's `InRelease` for `trixie` has no end date. Those for `trixie-updates` and
  `trixie-security` are valid for seven days after they are made, and apt refuses an expired one.
  An install image older than a week would lose both, so the stick's lines for these two suites
  carry `check-valid-until=no`. Their signature and every checksum are still checked. The machine's
  own sources keep the end date.
- **Stays the same:** a stick without the folder, or an older release's image, installs as before.
  After the install the package sources are Debian's servers only, and `unattended-upgrades` brings
  security fixes as before.
- **Checks:** `iso-check.yml` runs the install image check twice on a push: with the network, and
  with no way out from the machine's first start, as a home network without internet: QEMU runs in
  a container with no network, so its user network still hands out an address, a router that
  answers and a name server, but nothing gets beyond them (SSH comes in through the container).
  QEMU's own `restrict=on` is not used: with it QEMU's DHCP hands out no router, so the machine has
  no default route, which no home network looks like.
  Without the network, every check must still pass, and a check says the packages came from the
  stick with none from the network. Debian's installer itself still uses the network; an install
  with no network at all is not tried. `build_release_image.sh` prints a size line (install image,
  Debian's netinst image, offline folder), which the release and the check show in the run's summary.

| | Before | After |
|---|---|---|
| Debian packages the first start downloads | all it installs | none when the stick is as new as Debian's servers; only newer ones otherwise |
| check of the stick's packages | unsigned (`[trusted=yes]`), and no image put a folder there | Debian's keys and checksums, as for Debian's servers |
| image's signature check at the first start | online | from the stick (online when the release has no signature file) |
| install image size | Debian's netinst (759 MB) | 1402 MB: an offline folder of 645 MB, of which Debian's packages are 483 MB (473 files) and the rest the native bundle |

Measured on the GitHub runner by `iso-check.yml` with this batch, 16 Dec 2026: the install image is
1402 MB against Debian's netinst of 759 MB, about 85% larger. In that run the first start installed
205 of Debian's packages from the stick, with internet and with the outside network cut, and every
check passed in both.

### Built: option 5

- **The install:** `install.sh` installs ZFS only where it is or is needed now (`zfs_here`): a ZFS
  package already installed (an earlier install, or a Debian set up by hand), a ZFS pool in
  Kiboto's own pool list (settings kept from before), or a drive whose type is `zfs_member`. There
  everything stays as before: the running kernel's headers, Debian's headers package, the module,
  its tools and its event daemon, held at the tested version. Anywhere else no ZFS package, kernel
  headers, DKMS or compiler is installed, and the install says ZFS comes with the first ZFS pool.
  `FIRST_START` keeps only `systemd-resolved`, so the install image carries no ZFS either
  (`offline_pool.sh` reads it). `contrib` stays in the package sources for later.
- **Without the network:** ZFS is not on the install image. A machine installed without internet
  runs, makes btrfs pools and imports nothing of ZFS until it has the network; adding ZFS then
  downloads it from Debian's servers. A machine that would get ZFS at the install only for a ZFS
  pool on its drives or in Kiboto's list, and cannot reach Debian's servers, installs without ZFS
  and says so; it no longer stops there.
- **Adding it:** one new host-door operation, `packages.zfs`, with no argument
  (`backend/services/zfs_add.py`). It refuses off Kiboto OS, while a Kiboto update runs, from a
  copy of the system, and while other package work runs (Debian's updates, the held-set step,
  Debian's daily fixes, or dpkg's lock held); it does nothing when ZFS is loaded, and answers
  "running" when it already runs. Its unit installs what `install.sh` installed, in the same order
  (headers, `zfs-dkms`, `zfsutils-linux`, `zfs-zed` at exactly the tools' version), holds them as
  `install.sh` holds them, loads the module and brings back the ZFS pools in Kiboto's list. Each
  step is written to a record the page and the Jobs centre read. Nothing of ZFS is ever removed,
  here or by the install. A Kiboto update is refused while ZFS is being added.
- **Secure Boot:** a fresh install queues no key. When ZFS is added and does not load, the unit
  queues the machine's DKMS key under a one-time code as the installer did (`secure_boot`), keeps
  a code already waiting, and ends asking for a restart with the firmware's key screen. The page
  says so, and the pool is made after that restart.
- **The page:** btrfs stays the default for a new pool. Choosing ZFS on a machine without it says
  "ZFS is added first; it takes a few minutes"; Create then adds it, shows its steps in the form,
  and makes the pool. Look for pools, and the settings copy's "Look on the drives", show ZFS
  pools found by their drive type with "Add ZFS, then import", and look again once it is there.
  ZFS pools that came back with restored settings show a note with "Add ZFS" on the Storage page
  and the settings copy card. Adding ZFS is for administrators (`storage:admin` and
  `system:config`). The API refuses to make or import a ZFS pool before ZFS is there
  (`zfs_needed`).
- **Checks:** `os_install_check.sh` and `iso_install_check.sh` check that a fresh install has no
  ZFS package, kernel headers, DKMS or module (and, from the install image, no compiler). On plain
  Debian the check then adds ZFS through the API and checks it loads and is held. The update check
  adds ZFS through the API before its ZFS mirror where the earlier release has no ZFS, and checks
  ZFS stays as it was. The Secure Boot check finds no key queued at the install, adds ZFS through
  the root service, and expects the key queued, the restart, and ZFS loaded after the firmware's
  key screen.

| | Before | After, machine without ZFS | After, machine with ZFS |
|---|---|---|---|
| ZFS packages, kernel headers, DKMS, compiler at the install | installed, ZFS built | none | as before |
| ZFS on the install image's offline folder | yes | no | no (downloaded, as before the stick) |
| Secure Boot key at the install | queued | not queued | queued, as before |
| ZFS built on later kernel updates | yes | no | yes |

The gain is the ZFS build's share in "Where the time goes" (about 30% on a machine without ZFS).
The install image check on the GitHub runner, 16 Dec 2026, with and without the outside network,
passed every check including "ZFS is not installed". The stick's Debian packages fell from 473
files (483 MB) to 426 files (403 MB), the offline folder from 645 MB to 566 MB (about 12% smaller)
and the install image from 1402 MB to 1324 MB. The first start installed 158 of Debian's packages
from the stick instead of 205. Adding ZFS on demand (the door operation, the DKMS build and the
Secure Boot key) is checked by the Kiboto OS jobs of CI on main, which use an image with this code.

### Built: option 7, as a prototype

Beside the release's install image, which is built, checked and published as before. Nothing of it is
released, and no required check depends on it.

- **How the installer gets `live-installer`** (the first question of this option): live-build is not
  needed. Debian's netinst image carries everything `live-installer` needs except that one installer
  package. It is fetched with apt from Debian's archive when the system is built, checked with Debian's
  keys, and travels in Kiboto's own part of the installer's initrd, which only Kiboto's menu entries
  load. Debian's lists on the medium stay as Debian made them, and no check of the installer is off.
  `live-installer` comes before `bootstrap-base` in the installer's menu and provides the same thing, so
  the installer takes it by itself.
- **The finished system** (`scripts/os_image_root.sh`): Debian 13 of one moment of snapshot.debian.org
  (`packaging/image/os-image/snapshot`), built with mmdebstrap in a plain container without extra
  rights: Debian's standard system, one kernel, `install.sh`'s `TOOLS`, network firmware, the start-up
  look, and Kiboto's native bundle, unpacked. It has no ZFS. `filesystem.record` names Debian's signed
  lists and each package with its checksum, and goes on the stick.
- **The install image** (`scripts/build_os_image.sh`): the release's own, with the finished system beside
  it. The start menu, the questions, the disk layouts and `late.sh` are the release's files, unchanged.
  The offline folder keeps only what one machine needs and another does not.
- **Nothing of one machine is in the image:** the build stops when it finds a machine id, SSH host keys,
  a random seed, a password or a private key, and when everyone may write to a file. The machine makes its
  own. Checked by comparing every file of two installs from the same image, and of two of the release's:
  what differs between machines there differs here too, and so do the ids of the disk and its partitions.
  The name NVMe storage on the network knows a machine by (`/etc/nvme/hostnqn`) is random, as Debian's
  package makes it during an install: `nvme gen-hostnqn` on a running system takes the mainboard's id,
  which some boards leave empty or share.
- **The start-up look** (`packaging/brand/apply.sh`) runs twice. The build puts its files in place and no
  more (`apply.sh <folder> files`): a system without a disk of its own can have no boot menu yet. What is
  still to be written is noted in the system, and `late.sh`'s usual run at the installer's end writes the
  menu and clears the notes. The start-up file is built once, at that end, as on every install.
- **What Debian makes from the machine's own disks** is made at the installer's end (`installer.sh
  settled`, before `late.sh` builds the start-up file). On an encrypted disk live-installer names the swap
  by its id where base-installer writes its place under `/dev/mapper`, and LVM's note of how the disk is
  divided (`/etc/lvm/backup`) comes from the set-up of its package, which the build ran on no such disk.
- **Kiboto's compiled Python files** are made on the machine at its first start, as on every Kiboto OS
  (`prepared_code.py`), not in the image: that step replaces any it finds.
- **Kiboto's own files** lie in the finished system as the unpacked bundle. The first start checks each
  of them against a list made at the build and works on a copy. The bundle goes once Kiboto runs, so a
  first start that was cut short finds it at the next, without the network too.
- **A failed step stops the install.** `live-installer` and `base-installer` only log what fails in their
  hook folders. The check of the copy and the machine's own ids are therefore part of the copy step
  itself, and the installer says what is wrong and goes no further.
- **Debian's lists are fetched over https** and must have been the current ones at the pinned moment: an
  older list, which Debian signed once too, stops the build.
- **The network move stays in the first start.** `systemd-resolved` could be in the image, but the move
  keeps its way back to ifupdown only when it installs it itself, and the move is a small part of the
  first start.
- **The mirror** was left out (decision 1 of 27 Dec).

#### The signature on the stick's files

`kiboto/stick.sums` lists the files Kiboto put on the stick with their checksums, as `sha256sum` writes
them (`scripts/stick_sums.sh`). Before partitioning, the installer (`packaging/image/os-image/installer.sh`,
`stick.py`) checks, in this order:

1. The finished system against the checksum built into the installer.
2. The machine's clock. When it is before the day the image was made, it is set to that day: the keys the
   signature is checked against are only valid from their own day on, and an empty battery puts many boards
   years back. It is never set back, and the machine's own clock is not written.
3. The system, which has just passed, is opened from the stick read-only, and Kiboto's own code in it checks
   the signature of the list: `native_bundle.verify_sums`, the check of every update. It must be Kiboto's
   `ci.yml`, for exactly the version the installer was built for. It needs no network and no new program.
4. Every file of the stick's `kiboto` and `live` folders against the list. One that is missing, changed or
   not on the list is refused, and so is a stick whose `kiboto` or `live` is itself a link. The start menus,
   Debian's kernel and installer, and Debian's packages and lists (`pool`, `dists`, `.disk`) are on the list
   too, for a check from another computer, and are not compared here: some programs that write sticks change
   such files.

- **Every doubt is a refusal:** a tool that is missing, an error, a time limit (30 minutes) or no clear answer
  counts as "not checked", and no disk is touched. The page says which it was: the stick is damaged or was
  changed, it is not a Kiboto release, or the check could not be made. Each is in the five languages.
- **An image somebody built themselves** has no signature. The build notes that in the installer
  (`KIBOTO_OS_RELEASE` not set), the list is still checked, and the installer asks: Stop, which is the default,
  or Install anyway. For an install without questions, `kiboto/own-build=go` in the start menu or
  `d-i kiboto/own-build select go` in the preseed answers it. The answer opens nothing on a release's image.
- **Once per install:** partman runs its first steps again after it has set up encryption. The disk has been
  written by then, so the check is not made again; the copy on the disk is checked file by file as before.
- **The checksum comes first** because the checker comes out of the system it checks. It protects against a
  mix-up in Kiboto's build, a damaged or half-written stick, and an image that is not a release. It does not
  protect against somebody who changes the stick on purpose, even a single file ("Who checks what" above):
  checking the download does.

Checked in virtual machines with `iso_install_check.sh`, every check as for a release: plain (BIOS),
encrypted (BIOS and UEFI), start-up copies (UEFI: a copy is kept, started once from the boot menu and left
again), without the outside network, and encrypted without it. Also checked: `dpkg --audit` and `apt-get check` are clean, and no file or
folder is open for everyone to write to. With the stick changed in
each of the ways `scripts/os_image_tamper.sh` knows (`KB_ISO_TAMPER=all`), the installer refuses before
partitioning with the right page, and a disk that held data is the same afterwards, byte for byte. The
build was tried with a key that is not Debian's and with one byte of one package changed on the way: it
stopped both times.

Tried by hand on such machines: a first start without the network, cut off once while Kiboto's files were
put in place and once more after Kiboto had started, finished at the third; a German keyboard with y and
z in the passphrase; one file changed on the disk after the copy, at which the installer stopped; and a
newer kernel, a restart, and the way back to the copy kept before it, with nothing for
`apt autoremove` to remove at any point.

**The two installs compared** (both encrypted, UEFI, the same answers; a second install of the release's
kind shows what differs from machine to machine anyway):

| | The release's | The image-based one | |
|---|---|---|---|
| Packages | 528 | 537 | 16 firmware packages more; without the spelling dictionaries (`ispell` and what belongs to it, 6) and `laptop-detect` |
| Marked manual / auto | 252 / 276 | 228 / 309 | 49 libraries and tools are auto here and manual there, 10 packages the other way round |
| `apt autoremove` would remove | nothing | nothing | |
| Units and whether they are enabled, users, groups, file capabilities | 364, 33, 60, 1 | the same | |
| Files on both, content compared | 32572 | 32572 | 65 differ |
| Rights, owners, link targets | 40958 | 40958 | 3 links differ: two timers' (`/lib` and `/usr/lib`, the same file) and the word list's |

Of the 65 files, 43 also differ between two installs of the release's kind (ids, keys, logs, times). The
other 22 are dpkg's, apt's and ucf's own records and package lists, the group and locale files (the same
entries), the certificates (the same 148 in another order), the swap partition's id and Kiboto's install
script. Debian's compiled Python files are the same, byte for byte.

The workflow makes this comparison itself where it installs both kinds (`scripts/os_image_compare.py`):
`/etc`, `/boot`, the start-up look, dpkg's diversions, the packages, the services, and each file inside
the start-up file. Anything that differs and is not on its list of known differences fails the run. The
swap's name, among the 22 above, is the same since. A copy of the system that the first start may have
kept is deleted first, on both: Kiboto puts in its hook for copies in the same second in which the first
start installs its last package, so whether there is one is chance, with either kind of image.

Time against the release's install image, in the same virtual machine, each pair run close together
(plain: three pairs; encrypted, UEFI: two pairs; the sums compared). The machine under it was busy for
some of them, and single pairs were between 20% and 28% shorter:

| | Plain disk | Encrypted disk |
|---|---|---|
| Debian's installer | about 19% shorter | about 24% shorter |
| The first start | about 36% shorter | about 19% shorter |
| Both together | about 24% shorter | about 22% shorter |

The install image is about 18% larger (1585 MB, was 1342 MB); half of that is network firmware.

What is left of the installer's time is mostly the installer itself (hardware, network, questions, the
boot loader). The copy of the system is about a sixth of it, and the check of each file a few seconds.

**Network firmware.** From Debian's `non-free-firmware`, about 360 MB by Debian's own package sizes
(the built system grew by 324 MB) and about 130 MB on the stick. The packages are listed in
`packaging/image/os-image/firmware`, with those left out and why. Their licences allow passing the files
on unchanged with the licence beside them, and the build stops if a licence is missing. Left out for their licence: `firmware-ipw2x00`, which Intel allows to be passed on
only under an agreement each person accepts, and `firmware-zd1211`, which is under the GPL while its
source does not exist. Both are for Wi-Fi cards of about 2005. Left out for its size:
`firmware-netronome` (decision 2).

**Before it can replace the release's install image:**

- The signature has been through a release: `ci.yml` builds the finished system in a job that cannot sign,
  signs the list of the stick's files in the release job, checks there with cosign and `sha256sum` that the
  signature and every file are right, and publishes the image beside the usual one
  (`kiboto-vX.Y.Z-install-fast.iso`). The release job runs nothing out of the finished system: it can sign and
  publish, and one bad package in it could otherwise change what every machine gets. No release has done so
  yet.
- `install.sh` takes the unpacked bundle itself. Today `scripts/os_image_installer.sh` adds that block to
  the image's copy of the script, so that the release's stays as it is.
- The installer's language. Its pages about the stick are there in all five languages, but the start menu's
  answers set English for the installer's own questions, as on the release's install image, so a person sees
  them in English.
- An install on real machines: network cards that need firmware, NVMe disks, Secure Boot, and a stick at
  the speed of a real one.
- The pinned day moves with each release, and Kiboto's build runs on a container named by its digest.
- It passes on a few releases next to the current install image (delivery plan, item 7).

### Kiboto's own questions, as a Preview

The image-based install has the parts for a much shorter conversation: nothing is fetched, and Debian's
packages are not chosen one by one. This adds a second face to the same install stick, the entry "Preview:
Kiboto asks the questions itself": four questions in Kiboto's own look. "Install Kiboto" with Debian's pages
stays, stays the first entry, and stays the way for speech and braille. The Preview is only on sticks with
the system image.

**It stays Debian's installer.** The entry starts the same signed kernel and the same initial system as the
others, so Secure Boot needs nothing new. Debian's partitioner, its encryption, its boot loader step and
Kiboto's own `copy.sh` and `late.sh` do all of the writing. What is new only asks, checks and shows: a
program on the stick, run inside the read-only system image before the disk is chosen. It draws with the
same code as the machine's own screen (`backend/machine_screen`), without a browser, and
asks the same questions as text where no picture can be drawn. So there is one installer with two faces, not
two installers, and what lands on the disk is compared with the other entry's result.

The stick carries its matching question pages, screen helpers and password policy in the installer's
initial filesystem. This lets a preview use a native bundle published before the questions were added.
The installer copies those files to private memory and uses the bundle for its Python libraries and fonts.
The preview uses Debian’s hybrid-media setting. This keeps the installer’s existing bind mount available
to apt while the questions are still running from the stick, including on a virtual CD. The system copied
to disk stays the same.

**Programs started on the stick (ADR 0006).** Before the system is installed, Kiboto's host service does
not exist. Only this installer starts the disk readers, the phone service and the picture renderer directly.
The phone service gives up its rights before answering requests. The renderer reads the page from a private
pipe in a new interpreter because a disk scan can be running in a background thread. If the renderer fails
or times out, the installer continues as text. The installed application doesn't use these entry points.

**Before the stick is checked.** This program starts with the installer, as root and out of the system on
the stick, while the check above only comes when partitioning starts. So here a part of the system runs
before its checksum was made. That doesn't weaken the refusal of a damaged stick. The check is made by the
installer's own script against the checksum built into the installer. It is the first step of partitioning,
before any answer is taken over, and the program has no part in it. Until it has passed, the partitioner has
no disk. A damaged system can keep the questions from coming up or make them end early, and
then the installer waits. Against somebody who changes the stick on purpose this entry protects as little as
the other ones, whose scripts also run from the stick before the check: that is what the check of the
download is for.

**The disk.** The program refuses in every doubt and says why. It takes only a whole, fixed disk of 16 GB or
more with a serial number of its own. It never takes the stick, a disk in use, a disk that is locked, a disk
of a pool (ZFS, btrfs, RAID, LVM and others, by their marks and by the kinds of their partitions) or a disk
with content it doesn't know. "Install Kiboto" can still erase those, with Debian's own questions. Where it
finds no mark, it reads the first and the last 16 MiB and about a thousand places between; a disk with
something there is refused too. Even so it says "nothing recognized on it" and never "empty", because it did
not read all of it. The disks are read again when their page opens and whenever one is added or pulled, and
a choice only stays while that disk reads the same. Four things keep the answer true until the first write:

1. The program keeps the chosen disk open, so the kernel can't give its letter to another one.
2. Every other disk is switched to read-only in the kernel, also one that appears later. This stops a
   program that opens such a disk or a part of it to write. It is no lock: root can switch it back, and what
   had the disk open before is not stopped. So the partitioner is also given a list with only the chosen
   disk. Going back to the disk list reopens only disks that Kiboto changed from writable to read-only.
   The installer records their kernel disk sequence numbers, including disks marked by udev. Before making
   one writable it checks the sequence on the same open file descriptor used to make that change. If the
   disk was replaced or the installer lost the evidence, it leaves the disk alone until the next boot.
3. Right before Debian's partitioner writes, it says which disk it was given. That has to be the one from
   the page, everything the partitioner works on has to be this disk or lie on it, and the disk is read again: its serial
   number, size and every mark on it have to be as they were shown. If not, the partitioner stays stopped
   and the page says what changed.
4. The partitioner gets no answer at all until the last page was confirmed. If the program ends early, the
   partitioner waits; it never goes on with half of the answers.

**The phone.** The same questions can be answered from a phone at home, offered on the first page and never
needed. A stick has no certificate a browser trusts, so the limits are written down here:

- The page is served over TLS with a certificate made at that start. Someone who only listens on the network
  learns that a Kiboto is being installed, and nothing of the answers, the code or the passwords.
- Someone who can change the traffic of the home network can put himself in between, because nothing on the
  phone can tell the two certificates apart. Comparing words or colours made from the certificate would not
  help: the one in between shows the right ones. The page therefore says next to the picture to scan that on
  a network shared with strangers the questions belong at the machine.
- A code of six characters stands on the machine's screen. It is typed by hand and is never part of an
  address. After five wrong tries there is a new one, and after three of those phones are off until F2 is
  pressed at the machine. A code only counts while it stands on the screen. One phone at a time; any key at
  the machine takes the questions back.
- The last button carries a sum of the disk and all answers that stood beside it. If one of them was changed
  since on a second page of the same phone, encryption for example, nothing is erased and the page comes
  again as it is now. After a key at the machine the phone reads that the questions are answered there.
- The phone's pages run as a process without rights, which gets finished pages and hands back what was
  typed. A disk only counts when the machine's program offered it, and everything is checked again there.
- Only addresses of the home network are answered.

**The boot loader** is given the chosen disk by name. Debian's own default is the machine's first disk,
which on a machine that starts by BIOS can be one of a pool.

Not part of it: skipping the restart, a second copy on another disk, and encryption that opens by itself.

## Delivery plan (small batches, each shippable alone)

1. **Measure in CI.**
   - `install.sh` prints the elapsed seconds with each step it already names.
   - `iso_install_check.sh` writes a per-phase table to the step summary, from the installed
     machine's `/var/log/installer/syslog` and the journal (`scripts/install_phases.sh`). The
     moment the page first answers has a row of its own, apart from the setup's end. Built.
   - The ISO check also runs in `ci.yml` when `packaging/image/**` or `packaging/install.sh`
     change. Today it runs only in `promote.yml`.
   - No behaviour changes. This is the baseline every later batch is compared with.
2. **One initramfs build and one kernel** (options 1 and 2). Preseed, `late.sh`, `install.sh`.
   Proven by the ISO check, the encrypted entry in a VM, and `os-secure-boot`. Built (fi-1).
3. **Smaller trims** (option 6, without the standard task).
4. **Native bundle** (option 3): CI asset and signature first, then `install.sh`, then
   `native_update.extract`. Built (fi-2).
5. **Offline stick** (option 4), after decision 3. Built (fi-3).
6. **Lazy ZFS** (option 5), after decision 1. Storage set-up flow, door operation, restore path,
   tests, and the Secure Boot step moved to pool creation. Built (fi-4).
7. **Image-based install prototype** (option 7), after decision 2. First a CI job that builds the
   root filesystem and an ISO with `live-installer`, checked by `iso_install_check.sh`. Built
   (osimg-1): `.github/workflows/os-image-prototype.yml`, started by hand. It then
   becomes the release ISO once it has passed on a few releases next to the current one.
8. **Prebuilt ZFS** (option 8), only if decision 1 is (c).

Every batch keeps these checks green:

- `os_install_check.sh` (CI `os-install`), the `install.sh` path on plain Debian.
- `os-upgrade`, the update from the last release that keeps a ZFS mirror, a share and a file.
- `os-secure-boot`.
- `iso_install_check.sh`.

## What stays the same in every option

- Debian 13 underneath, `apt` usable for the person's own packages, and the Debian 13 pin.
- The three questions asked at install: keyboard, system disk, root password.
- The system disk is never storage, and no other disk is touched.
- The btrfs system disk with copies before updates and the GRUB entry to start from one.
- Kiboto's update with its copy first, its health check and its way back.
- The signature check before anything of a release is unpacked.

## Sources

Omarchy and Arch:

- Omarchy ISO README (root image, offline mirror, install time, Secure Boot off): https://github.com/omacom-io/omarchy-iso
- Omarchy image writer: https://github.com/omacom-io/omarchy-iso/blob/quattro/builder/omarchy-image-write.c
- Omarchy ISO of 2025 (archinstall, configurator, offline repository): https://github.com/omacom-io/omarchy-iso/tree/7598e58d0bcf15989e333f720dc28a984bfa7ab3
- Omarchy manual, getting started: https://github.com/basecamp/omarchy/blob/quattro/manual/02-getting-started.md
- Arch news, zstd packages: https://archlinux.org/news/now-using-zstandard-instead-of-xz-for-package-compression/
- PKGBUILD(5): https://man.archlinux.org/man/PKGBUILD.5
- alpm-hooks(5): https://man.archlinux.org/man/alpm-hooks.5
- mkinitcpio ALPM hook: https://github.com/archlinux/mkinitcpio/blob/master/libalpm/hooks/90-mkinitcpio-install.hook
- pacman.conf(5), ParallelDownloads: https://man.archlinux.org/man/pacman.conf.5
- Arch FS#38044, sync left to a hook: https://bugs.archlinux.org/task/38044
- archinstall(1): https://man.archlinux.org/man/archinstall.1.en

Debian installer, dpkg and APT:

- netinst: https://www.debian.org/CD/netinst/
- Trixie example preseed: https://www.debian.org/releases/trixie/example-preseed.txt
- pkgsel source and changelog: https://sources.debian.org/src/pkgsel/0.85/debian/
- tasksel standard task: https://sources.debian.org/src/tasksel/3.81/tasks/standard/
- base-installer, unsafe-io during the install: https://sources.debian.org/src/base-installer/1.226/library.sh/
- dpkg(1), `--force-unsafe-io`: https://manpages.debian.org/trixie/dpkg/dpkg.1.en.html
- dpkg fsync code: https://salsa.debian.org/dpkg-team/dpkg/-/blob/main/src/main/archives.c
- Debian bug 613428 (eatmydata timing): https://bugs.debian.org/613428
- libeatmydata, including eatmydata-udeb: https://sources.debian.org/src/libeatmydata/131-2/debian/
- debian-boot, eatmydata by default (2021): https://lists.debian.org/debian-boot/2021/03/msg00121.html
- deb-triggers(5): https://manpages.debian.org/trixie/dpkg-dev/deb-triggers.5.en.html
- initramfs-tools, `update_initramfs=no`: https://sources.debian.org/src/initramfs-tools/0.148.4/conf/update-initramfs.conf
- man-db triggers and auto-update: https://sources.debian.org/src/man-db/2.13.1-1/debian/
- apt.conf(5), Queue-Mode: https://manpages.debian.org/trixie/apt/apt.conf.5.en.html
- live-installer udeb: https://sources.debian.org/src/live-installer/58/
- partman-base, the order of its steps: https://sources.debian.org/src/partman-base/237/
- Debian's snapshot archive: https://snapshot.debian.org/
- Licences of Debian's firmware packages: https://sources.debian.org/src/firmware-nonfree/20250410-2/debian/copyright/
- Debian live images: https://www.debian.org/CD/live/
- mmdebstrap: https://manpages.debian.org/trixie/mmdebstrap/mmdebstrap.1.en.html

ZFS, licence and Secure Boot:

- zfs-dkms in trixie contrib: https://packages.debian.org/trixie/zfs-dkms
- Debian on ZFS in contrib (2016): https://publicity-team.pages.debian.net/bits/2016/05/what-does-it-mean-that-zfs-is-in-debian.html
- Debian zfs packaging, binary-modules target: https://salsa.debian.org/zfsonlinux-team/zfs/-/raw/master/debian/rules
- Canonical, ZFS in Ubuntu 16.04: https://ubuntu.com/blog/zfs-is-the-fs-for-containers-in-ubuntu-16-04
- Canonical, ZFS licensing and Linux: https://ubuntu.com/blog/zfs-licensing-and-linux
- SFLC, The Linux Kernel, CDDL and Related Issues: https://softwarefreedom.org/resources/2016/linux-kernel-cddl.html
- Software Freedom Conservancy, GPL violations related to combining ZFS and Linux: https://sfconservancy.org/blog/2016/feb/25/zfs-and-linux/
- Proxmox VE, ZFS on Linux: https://pve.proxmox.com/wiki/ZFS_on_Linux
- TrueNAS SCALE build manifest: https://raw.githubusercontent.com/truenas/scale-build/master/conf/build.manifest
- OpenZFS custom packages (kmod and DKMS): https://openzfs.github.io/openzfs-docs/Developer%20Resources/Custom%20Packages.html
- OpenZFS issue 9446, build time: https://github.com/openzfs/zfs/issues/9446
- Debian wiki, Secure Boot and DKMS keys: https://wiki.debian.org/SecureBoot

Image-based installs elsewhere:

- curtin sources (`squashfs://`, `fsimage-layered://`): https://curtin.readthedocs.io/en/latest/topics/config.html
- subiquity autoinstall: https://canonical-subiquity.readthedocs-hosted.com/en/latest/reference/autoinstall-reference.html
- Fedora kickstart `liveimg`: https://pykickstart.readthedocs.io/en/latest/kickstart-docs.html
- Calamares unpackfs: https://raw.githubusercontent.com/calamares/calamares/calamares/src/modules/unpackfs/unpackfs.conf
- systemd-repart (`CopyFiles=`, `Encrypt=`, `Subvolumes=`): https://www.freedesktop.org/software/systemd/man/latest/repart.d.html
- mkosi: https://raw.githubusercontent.com/systemd/mkosi/main/mkosi/resources/man/mkosi.1.md

Docker:

- containerd image store: https://docs.docker.com/engine/storage/containerd/
- Storage drivers: https://docs.docker.com/engine/storage/drivers/select-storage-driver/
- skopeo copy: https://github.com/containers/skopeo/blob/main/docs/skopeo-copy.1.md

This project:

- `promote.yml` run 48425534421, ISO install timing on a GitHub-hosted runner: https://github.com/fr0styx/kiboto/actions/runs/48425534421
- [ADR 0001](0001-native-os.md), the earlier image plan with mkosi and A/B slots, still Proposed.
