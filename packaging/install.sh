#!/bin/sh
# Kiboto on a machine of its own: turns a fresh, minimal Debian 13 into a Kiboto-managed host.
#
#   sh install.sh                                         install the version this script was released with
#   sh install.sh --image <image>@sha256:<digest>         install that published version (its signature is checked)
#   sh install.sh --image <image>@sha256:<digest> --unsigned   install a build of your own, without that check
#   sh install.sh --from <folder with Kiboto's code>      install from a folder (for development)
#   sh install.sh --uninstall [--purge]                   take Kiboto off again (--purge: its settings too)
#   ... --force                                           reinstall over a Kiboto that runs here (a repair)
# Run again where Kiboto runs, it updates Kiboto through Kiboto's own updater, as the page does.
#
# Debian keeps doing what it does: boot, drivers, and its own updates through apt, which stays yours
# to use. Kiboto adds its service, the storage and sharing tools it drives, and Docker for apps.
# Debian's security fixes are installed by themselves, the kernel included, and Kiboto never restarts
# the machine for them, nor Docker. ZFS is not installed on a machine that has none: Kiboto adds it the
# first time a ZFS pool is made or found (ADR 0027). Where it is, ZFS is held at the version Kiboto was
# tested with and moves only with a Kiboto update (`apt-mark showhold` lists it; `apt-mark unhold`
# gives it back).
# Storage pools and what is on them are never touched by this script, in either direction.
set -eu
# Kiboto runs as its own user and reads what this script puts in place, whatever umask called it
umask 022

# The version this script installs when it is given none: written in when a version is released,
# with its digest, so what is installed is exactly what the release named.
KIBOTO_IMAGE=""
# The same version as one file, its native bundle (ADR 0027): where it is (the release's address, or
# its name in the install medium's folder) and its checksum, written in with the release beside the
# image's digest. Taken for that image only, and only with that checksum (bundle_unpacked).
KIBOTO_BUNDLE=""
KIBOTO_BUNDLE_SHA256=""
PREFIX=/opt/kiboto
DATA=/var/lib/kiboto
ETC=/etc/kiboto
# zfs-zed is ZFS's event daemon (it starts a hot spare when a drive fails), always at the version of
# zfsutils-linux, so it is held with it
HELD="zfs-dkms zfsutils-linux zfs-zed"
# Docker follows Debian's security fixes since 2.1.1 (the host door unholds it on older installs)
FOLLOWS="docker.io"
# held by versions before 2.0.7, and again with KIBOTO_SECURITY_UPDATES=0: given back on uninstall
KERNEL="linux-image-amd64 linux-headers-amd64"
# what Kiboto drives: disks and SMART, the three kinds of pool, sharing, apps, virtual machines, and
# videos on the GPU (the image's VA-API drivers with vainfo: Intel's non-free driver with Quick Sync's
# runtime, and Mesa's for AMD and others), NIC/GPU/CPU microcode firmware from non-free-firmware,
# RAW photos developed with LibRaw's dcraw_emu (libraw-bin), JPEG XL photos read with libjxl0.11 (by the
# web process, backend/services/jxl_image.py), and media pools' safety copy (snapraid;
# mergerfs, already here for merged folders, joins their drives; xfsprogs for drives made XFS).
# rclone is not Debian's: Kiboto brings its own, checked, in packaging/bin of its version (SFTP-1).
# zstd unpacks a version's native bundle, at the install and at each update (ADR 0027).
# virtiofsd shares NAS folders with new virtual machines over virtiofs (vfs-1; 9p stays for the rest).
# Light machines (LXC containers, off until turned on): lxc, uidmap for the containers' own account
# numbers, gpgv to check the LXC image server's signed list (backend/services/lxc_images.py), and xz-utils:
# lxc-create's local template unpacks the .tar.xz images with xz.
# tmux holds Terminal's kept host shells in a service of their own, so they outlive a Kiboto restart or
# update (backend/services/term_tmux.py; only while "Keep sessions running" is on).
# btrfs-compsize (the compsize program) measures what compression saves on a btrfs pool, only when an
# administrator asks (the host door's storage.btrfs_compsize).
TOOLS="mokutil smartmontools hdparm nvme-cli sg3-utils usbutils btrfs-progs btrfs-compsize e2fsprogs parted gdisk cryptsetup-bin fuse3 gocryptfs mergerfs \
restic samba nfs-kernel-server nfs-common docker.io docker-cli qemu-system-x86 qemu-system-modules-spice qemu-utils ovmf swtpm virtiofsd \
systemd-timesyncd tgt nftables libtss2-esys-3.0.2-0t64 libtss2-rc0t64 libtss2-mu-4.0.1-0t64 \
python3-venv ca-certificates curl acl sudo unattended-upgrades pciutils \
vainfo intel-media-va-driver-non-free libmfx-gen1.2 libvpl2 mesa-va-drivers libraw-bin libjxl0.11 snapraid xfsprogs lxc uidmap gpgv xz-utils tmux \
firmware-realtek firmware-intel-misc firmware-misc-nonfree firmware-bnx2 firmware-bnx2x firmware-qlogic firmware-intel-graphics firmware-amd-graphics intel-microcode amd64-microcode zstd"
# What else the first start installs: systemd-resolved for the network move. A release's install image
# carries it and TOOLS with all they need, as Debian's own packages (scripts/offline_pool.sh reads both
# lists from here).
FIRST_START="systemd-resolved"
# ZFS, the kernel's headers and the compiler they bring are not installed on a machine that has no ZFS
# (ADR 0027): Debian ships ZFS only as source, and building it was about a third of the install. Kiboto
# adds them the first time a ZFS pool is made or found (backend/services/zfs_add.py, through the host
# door). They are not on the install image either, so a machine without internet adds ZFS later, once
# it has the network. A machine that has ZFS or needs it now (zfs_here) gets and keeps it as before:
# Debian's headers package (each new kernel's headers come with it, and DKMS builds ZFS for each),
# the module, its tools and its event daemon.
ZFS="linux-headers-amd64 zfs-dkms zfsutils-linux zfs-zed"

say() { printf '%s\n' "$*"; }
die() { printf 'Kiboto was not installed: %s\n' "$*" >&2; exit 1; }
# Debian runs its own package jobs right after a machine starts (apt-daily, unattended-upgrades):
# apt waits up to 10 minutes for their lock instead of failing. APT_FROM: the install medium's package
# source first, for the install only (stick_sources)
APT_FROM=""
# shellcheck disable=SC2086
apt_get() { apt-get -o DPkg::Lock::Timeout=600 $APT_FROM "$@"; }
# apt-mark hands its work to dpkg, which does not wait for a lock another apt holds: tried again
apt_mark() {
  n=0
  until apt-mark "$@" >/dev/null 2>&1; do
    n=$((n + 1))
    [ "$n" -lt 60 ] || { apt-mark "$@" >/dev/null; return; }
    sleep 10
  done
}

# Debian's daily package jobs (apt-daily reads the package lists, apt-daily-upgrade installs the
# security fixes) are held while Kiboto installs. unattended-upgrade ends with an error when another
# apt holds dpkg's lock, and that failure stayed on the machine: a red service, and Kiboto's own
# "security fixes did not install" warning on a machine just installed. Stopping the timers is not
# enough: apt restarts both when it is itself updated, which the install may do, and a daily run the
# machine missed while it was off (Persistent=true) then starts at once, in the middle of the install.
# Masked for this start only (--runtime: a power cut gives them back), given back at the end, also
# when the install stops; only a timer that ran before is started again.
DEBIAN_JOBS="apt-daily.timer apt-daily-upgrade.timer"
DEBIAN_RUNS="apt-daily.service apt-daily-upgrade.service"
JOBS_SINCE=""  # when the hold began (seconds since 1970); empty while nothing is held
JOBS_HELD=""   # the timers that ran before the hold
hold_debian_jobs() {
  [ -z "$JOBS_SINCE" ] || return 0
  command -v systemctl >/dev/null 2>&1 || return 0
  JOBS_SINCE=$(date +%s)
  JOBS_HELD=""
  for t in $DEBIAN_JOBS; do
    if systemctl is-active -q "$t" 2>/dev/null; then JOBS_HELD="$JOBS_HELD $t"; fi
  done
  trap at_exit EXIT
  # shellcheck disable=SC2086
  systemctl mask --runtime -q --now $DEBIAN_JOBS >/dev/null 2>&1 || true
  # a run that started before the hold finishes first (it holds dpkg's lock, or takes it soon)
  i=0
  # shellcheck disable=SC2086
  while systemctl is-active -q $DEBIAN_RUNS 2>/dev/null && [ "$i" -lt "${KIBOTO_JOBS_WAIT:-120}" ]; do
    [ "$i" = 0 ] && say "Waiting for Debian's daily package job to finish..."
    i=$((i + 1))
    sleep 5
  done
}

# The timers back as they were. A daily run that failed while the install held apt is cleared, with
# what it logged said in the install's output; a failure from before the hold stays for everyone to see.
release_debian_jobs() {
  [ -n "$JOBS_SINCE" ] || return 0
  # shellcheck disable=SC2086
  systemctl unmask --runtime -q $DEBIAN_JOBS >/dev/null 2>&1 || true
  for u in $DEBIAN_RUNS; do
    systemctl is-failed -q "$u" 2>/dev/null || continue
    at=$(systemctl show -p InactiveEnterTimestamp --timestamp=unix --value "$u" 2>/dev/null | tr -dc 0-9)
    if [ -n "$at" ] && [ "$at" -ge "$JOBS_SINCE" ]; then
      say "Debian's $u failed while Kiboto was being installed (apt was busy with the install); it runs again on its own timer. What it logged:"
      journalctl -u "$u" -n 15 --no-pager 2>/dev/null | sed 's/^/  /' || true
      systemctl reset-failed "$u" 2>/dev/null || true
    fi
  done
  # shellcheck disable=SC2086
  [ -z "$JOBS_HELD" ] || systemctl start $JOBS_HELD >/dev/null 2>&1 || true
  JOBS_SINCE=""
}

# The start-up files (initramfs) are built once, at the end of the install, and not again after each
# step that adds to them (Debian's packages, the network move's .link file): update_initramfs=no in
# update-initramfs.conf while the install runs, then yes and one update-initramfs -u (ADR 0027). A
# mark in Kiboto's settings folder says the setting is Kiboto's for now, so a run stopped by a power
# cut gives it back at its next try (the first start tries again by itself). A setting of the
# person's own (no, all) is left as it is, and so are Debian's builds then.
INITRAMFS_CONF=${KIBOTO_INITRAMFS_CONF:-/etc/initramfs-tools/update-initramfs.conf}
BOOT_TOOL=${KIBOTO_BOOT_TOOL:-/usr/sbin/update-initramfs}
INITRAMFS_LATER=""
# update_initramfs=<$1> in place of =<$2>, in the same file (dpkg's own, with its owner and mode)
initramfs_setting() {
  sed "s/^update_initramfs=$2\$/update_initramfs=$1/" "$INITRAMFS_CONF" > "$INITRAMFS_CONF.kiboto" \
    && cat "$INITRAMFS_CONF.kiboto" > "$INITRAMFS_CONF" && rm -f "$INITRAMFS_CONF.kiboto"
}
initramfs_later() {
  image_boot_files_back
  if [ -e "$ETC/initramfs-later" ]; then
    :  # a run before this one stopped part way: the setting is still Kiboto's
  elif grep -qx 'update_initramfs=yes' "$INITRAMFS_CONF" 2>/dev/null; then
    mkdir -p "$ETC"
    : > "$ETC/initramfs-later"
  else
    return 0
  fi
  initramfs_setting no yes
  INITRAMFS_LATER=1
  trap at_exit EXIT
}
# yes again; succeeds when the setting was Kiboto's to give back
initramfs_back() {
  [ -n "$INITRAMFS_LATER" ] || return 1
  initramfs_setting yes no
  rm -f "$ETC/initramfs-later"
  INITRAMFS_LATER=""
}
initramfs_now() {
  initramfs_back || return 0
  say "Building the start-up files (initramfs) once, with everything the install added..."
  update-initramfs -u || die "the start-up files could not be built (update-initramfs -u); run it by hand to see why."
}
# A machine from the install image whose installer stopped between its last two steps: Debian's
# update-initramfs is still moved aside for the install's stand-in (packaging/image/boot-files.sh),
# which does what it is asked outside the installer. Put back as Debian ships it.
image_boot_files_back() {
  [ -e "$BOOT_TOOL.kiboto-real" ] || return 0
  if grep -qs "^# Written by Kiboto's install image (boot-files.sh)" "$BOOT_TOOL"; then rm -f "$BOOT_TOOL"; fi
  dpkg-divert --quiet --local --rename --remove "$BOOT_TOOL" || say "update-initramfs is still moved aside: $BOOT_TOOL.kiboto-real"
}

# however the install ends: the install medium's package source is no longer used, the start-up
# files are built with what was installed, Debian's timers come back
at_exit() {
  stick_done
  if initramfs_back; then update-initramfs -u >/dev/null 2>&1 || true; fi
  release_debian_jobs
}

# Secure Boot: the firmware's own switch (an EFI variable whose last byte is 1 when it is on)
secure_boot_on() {
  v=$(ls "${KIBOTO_EFIVARS:-/sys/firmware/efi/efivars}"/SecureBoot-* 2>/dev/null | head -1)
  [ -n "$v" ] || return 1
  [ "$(od -An -t u1 "$v" 2>/dev/null | awk '{print $NF}')" = 1 ]
}

must_be_this_machine() {
  [ "$(id -u)" = 0 ] || die "run this as root."
  [ -f /etc/os-release ] || die "this is not a Debian system."
  . /etc/os-release
  [ "${ID:-}" = debian ] && [ "${VERSION_ID:-}" = 13 ] || die "this is ${PRETTY_NAME:-not Debian 13}; Kiboto is installed on Debian 13."
  [ "$(dpkg --print-architecture)" = amd64 ] || die "this machine is not a 64-bit PC (amd64)."
  [ ! -e /.dockerenv ] && [ ! -e /run/.containerenv ] || die "this is a container; Kiboto needs the machine itself."
  command -v systemctl >/dev/null || die "systemd is not running here."
  # Secure Boot on: where ZFS is built here, it is signed with this machine's own key (DKMS makes one);
  # the firmware learns that key once, from the person at the screen, at the next start (secure_boot_key)
}

# Secure Boot: ZFS is signed with this machine's DKMS key, which the firmware does not know yet. The
# key is queued (mokutil) under a one-time code; at the next start the firmware's key manager asks
# the person at the screen to enroll it with that code. Until then ZFS cannot load, so pools wait;
# Kiboto itself runs. kiboto-pools.service tidies up once the key is known (services/secure_boot.py).
SB_KEY=/var/lib/dkms/mok.pub
secure_boot_key() {
  [ -f "$SB_KEY" ] || dkms generate_mok >/dev/null 2>&1 || die "Secure Boot is on, and no key could be made to sign ZFS with (dkms generate_mok)."
  if mokutil --test-key "$SB_KEY" 2>/dev/null | grep -q "already enrolled"; then
    die "ZFS was built and signed with this machine's key, which the firmware knows, but it still does not load on this kernel."
  fi
  # this script run again in the same start (a retry after a failed download): the key is already
  # waiting for the firmware under the code shown the first time. A new code over it left the
  # firmware asking for the old one while the screen showed the new one, and ZFS never loaded.
  sb_code=$(cat "$ETC/secure-boot-code" 2>/dev/null | tr -dc 0-9)
  if [ "${#sb_code}" = 8 ] && mokutil --test-key "$SB_KEY" 2>/dev/null | grep -q "enrollment request"; then
    sb_pending=1
  else
    sb_pending=""
    # a request waiting under a code no longer known: withdrawn, so only the new one is asked for
    mokutil --test-key "$SB_KEY" 2>/dev/null | grep -q "enrollment request" && mokutil --revoke-import >/dev/null 2>&1
    sb_code=$(od -An -N8 -tu8 /dev/urandom | tr -dc 0-9 | cut -c1-8)
  fi
  [ "${#sb_code}" = 8 ] || die "no code could be made for the Secure Boot key."
  if [ -z "$sb_pending" ]; then
    ( umask 077; mkdir -p "$ETC" && printf '%s\n' "$sb_code" > "$ETC/secure-boot-code" )
    mokutil --generate-hash="$sb_code" > "$ETC/secure-boot.hash" 2>/dev/null \
      && mokutil --import "$SB_KEY" --hash-file "$ETC/secure-boot.hash" >/dev/null 2>&1 \
      || { rm -f "$ETC/secure-boot.hash" "$ETC/secure-boot-code"; die "Secure Boot is on, and the key ZFS is signed with could not be handed to the firmware (mokutil). Turn Secure Boot off in the firmware settings and run this again."; }
    rm -f "$ETC/secure-boot.hash"
  fi
  mkdir -p /etc/issue.d
  cat > /etc/issue.d/kiboto-secure-boot.issue <<ISSUE

  Kiboto: one step left for Secure Boot, at this screen.
  Restart this machine. When a blue screen asks to "Perform MOK management",
  press a key, choose "Enroll MOK", then "Continue", then "Yes", type $sb_code
  and choose "Reboot". Storage pools are ready after that.

ISSUE
  say ""
  say "Secure Boot is on. One step is left, at this machine's own screen:"
  say "  restart it; when a blue screen asks to \"Perform MOK management\", press a key,"
  say "  choose Enroll MOK, Continue, Yes, type $sb_code and choose Reboot."
  say "  The code is also shown on this machine's screen until then. Pools are ready after that."
  say ""
}

# Kiboto already runs this machine (an install that finished). Running this script again used to
# switch versions with no copy of Kiboto's data first, no check that the new version starts and no
# way back. The version goes to Kiboto's own updater instead, through Kiboto's root service as the
# page's update does: the copy first, the new version started and checked, and the version before
# put back with its data when it does not start. --force reinstalls as before (a repair).
already_managed() {
  [ -e "$ETC/managed" ] && [ ! -e "$ETC/install-started" ] && [ -x "$PREFIX/current/venv/bin/python" ]
}

not_updated() { printf 'Kiboto was not updated: %s\n' "$*" >&2; exit 1; }

# $1: --from or --image, $2: the folder or image, $3: --unsigned or nothing
hand_off_if_managed() {
  [ "$FORCE" = 1 ] && return 0
  already_managed || return 0
  [ "$1" = --from ] \
    && not_updated "Kiboto already runs this machine, and its updater takes a published version, not a folder. To put this code in place without a copy of Kiboto's data first, run this again with --force."
  [ "${3:-}" = --unsigned ] \
    && not_updated "Kiboto already runs this machine, and its updater installs only versions signed for a release. To put this build in place without that check and without a copy of Kiboto's data first, run this again with --force."
  update_in_place "$2"
}

# How the update ended, from Kiboto's update_result.json: its result and reason on two lines, or
# nothing while it holds only an earlier one (written before $2, the hand-over's time)
update_outcome() {
  python3 -I -c 'import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        d = json.load(f)
except (OSError, ValueError):
    sys.exit(0)
if isinstance(d, dict) and float(d.get("at") or 0) >= float(sys.argv[2]):
    print(d.get("result") or "unknown")
    print(" ".join(str(d.get("reason") or "").split()))' "$1" "$2" 2>/dev/null || true
}

update_in_place() {
  image=$1
  say "Kiboto already runs this machine: updating it the way its page does. A copy of Kiboto's data is"
  say "kept first, the new version must start and answer, and the version before comes back with its"
  say "data if it does not. (To reinstall instead, without that copy, run this again with --force.)"
  systemctl is-active -q kiboto-door.service \
    || not_updated "Kiboto's root service (kiboto-door) is not running, and the update goes through it. Start it with systemctl start kiboto-door, or run this again with --force to reinstall."
  say "Fetching Kiboto ($image)..."
  pull_image "$image" || not_updated "that version could not be downloaded."
  t0=$(date +%s)
  say "Handing it to Kiboto's updater, which checks its signature and makes it ready beside the running version..."
  said=$(cd "$PREFIX/current" && DATA_DIR="$DATA" ./venv/bin/python -c '# Hands an update to the root service of the installed Kiboto, run with the Python of the installed version.
# In 2.1.4 update.start also takes user_id and password (an older version needs an administrator
# password); 2.1.3 and before take only image and version. Sent the new way first, then the old way
# only when the root service says update.start takes fewer arguments.
import sys

from backend import door

kw = {"image": sys.argv[1], "version": sys.argv[2] if len(sys.argv) > 2 else ""}
try:
    door.call("update.start", user_id="", password="", timeout=900, **kw)
except door.DoorError as e:
    if "update.start takes" not in str(e) or "password" in str(e):
        raise
    door.call("update.start", timeout=900, **kw)' "$image" 2>&1) \
    || not_updated "$(printf '%s\n' "$said" | tail -1). Nothing was changed."
  say "Kiboto restarts on the new version and is checked; this takes a few minutes..."
  i=0
  until out=$(update_outcome "$DATA/update_result.json" "$t0") && [ -n "$out" ]; do
    i=$((i + 1))
    [ "$i" -lt 1200 ] || not_updated "the update has not finished after 40 minutes; kiboto update-status says how it ends."
    sleep 2
  done
  result=$(printf '%s\n' "$out" | head -1)
  why=$(printf '%s\n' "$out" | sed -n 2p)
  case "$result" in
    updated) say "Updated: Kiboto runs the new version." ;;
    rolled_back) not_updated "the new version did not start, so the version before runs again, with its data (${why:-no reason given})." ;;
    *) not_updated "${why:-the update did not go through}." ;;
  esac
  exit 0
}

# A machine that already serves files or runs containers has settings Kiboto would write over.
must_be_fresh() {
  [ -e "$ETC/managed" ] && return 0   # Kiboto's own earlier install: this run updates it
  # an earlier run of this script stopped part way (no network, an unsigned version): the Samba,
  # Docker and NFS here are what it installed, and the first start of the install image tries again
  [ -e "$ETC/install-started" ] && return 0
  if [ -s /etc/samba/smb.conf ] && dpkg -s samba >/dev/null 2>&1; then
    die "Samba is already set up here (/etc/samba/smb.conf). Kiboto writes that file itself; install on a fresh Debian."
  fi
  if command -v docker >/dev/null 2>&1 && [ -n "$(docker ps -aq 2>/dev/null | head -1)" ]; then
    die "Docker already has containers here. Kiboto manages Docker itself; install on a fresh Debian."
  fi
  if [ -s /etc/exports ] && grep -qv '^[[:space:]]*\(#\|$\)' /etc/exports 2>/dev/null; then
    die "NFS exports are already set up here (/etc/exports). Install on a fresh Debian."
  fi
}

# Written once the machine passed must_be_fresh, removed when Kiboto runs: a second run after a
# failure is then not taken for a machine someone else set up.
mark_started() { mkdir -p "$ETC"; : > "$ETC/install-started"; }
# A --force run over a Kiboto that runs here marks the machine only right before Kiboto's own files
# are replaced: a run refused before that (the signature, no network) leaves the mark off, or the
# next run without --force would skip the updater and reinstall with no copy of Kiboto's data first.
mark_started_if_new() { already_managed || mark_started; }

# A first install, and no other run: no Kiboto was ever finished here and none of its data is here. The
# mark stays through a run that stopped before service() and goes there, once what is on from the start
# on new machines only (the short address) is on; an update never makes it
mark_first_install() {
  [ -e "$ETC/managed" ] && return 0
  [ -n "$(ls -A "$DATA" 2>/dev/null)" ] && return 0
  mkdir -p "$ETC"; : > "$ETC/first-install"
}

# Whether this machine has ZFS or needs it now: a ZFS package installed (an install before this one,
# or a Debian set up by hand), a ZFS pool in Kiboto's own pool list (its settings kept from before), or
# a ZFS pool's drive attached (the drives' own type, as lsblk reads it from blkid). ZFS is then
# installed and kept exactly as before; nothing of it is ever removed. Without any of these it is
# added when the first ZFS pool is made.
POOLS_LIST=${KIBOTO_POOLS_LIST:-$DATA/storage/pools.json}
zfs_here() {
  for p in $HELD; do
    dpkg -s "$p" 2>/dev/null | grep -q '^Status: .* installed$' && return 0
  done
  grep -qs '"fs_type": *"zfs"' "$POOLS_LIST" && return 0
  lsblk -nro FSTYPE 2>/dev/null | grep -qx zfs_member
}

# the packages of a list that are not installed
missing() {
  for p in "$@"; do
    dpkg -s "$p" 2>/dev/null | grep -q '^Status: .* installed$' || printf '%s ' "$p"
  done
}

# This machine stays on Debian 13: the same file as packaging/kiboto-debian13.pref (a test keeps the
# two alike), which Kiboto then keeps at each start (native_update.keep_debian)
stay_on_debian13() {
  mkdir -p /etc/apt/preferences.d
  cat > /etc/apt/preferences.d/kiboto-debian13.pref <<'PIN'
Explanation: Written by Kiboto. This machine stays on Debian 13 (trixie): Kiboto's Python environment,
Explanation: its root service and its updater are made for Debian 13's Python, and a move to another
Explanation: Debian release would stop all three at once. Debian 13's own packages and updates install
Explanation: as usual; backports and other sources are not touched by this file. To let apt move the
Explanation: machine anyway, set KIBOTO_KEEP_DEBIAN=0 in /etc/kiboto/kiboto.env and restart Kiboto, which
Explanation: then removes this file.
Package: *
Pin: release o=Debian, n=/^trixie(-.*)?$/
Pin-Priority: 500

Explanation: Every other Debian release (Debian 14 and later, testing, unstable) is never installed.
Package: *
Pin: release o=Debian
Pin-Priority: -1
PIN
  chmod 644 /etc/apt/preferences.d/kiboto-debian13.pref
}

# 64 GB is the system disk's minimum since apps' images live there (C9): a smaller one is said, not
# refused (Kiboto itself needs about 5 GB; the image downloads are refused while 4 GB is not free)
disk_note() {
  kb=$(df -Pk / 2>/dev/null | awk 'NR == 2 {print $2}')
  [ -n "$kb" ] && [ "$kb" -lt 60000000 ] \
    && say "The system disk is $((kb / 1024 / 1024)) GB. 64 GB or more is advised: your apps' images are kept there."
  return 0
}

# ZFS is in Debian's "contrib" part, Intel's non-free VA-API driver in "non-free", and NIC/GPU/CPU
# microcode firmware in "non-free-firmware". A fresh Debian may list main (and non-free-firmware) only,
# in a deb822 file or a one-line sources.list: any missing component comes from a file of Kiboto's own,
# and the person's files stay as they are. contrib_sources [<apt folder>]
contrib_sources() {
  apt_dir=${1:-/etc/apt}
  need_comp=""
  for c in contrib non-free non-free-firmware; do
    found=""
    for f in "$apt_dir/sources.list" "$apt_dir"/sources.list.d/*.sources "$apt_dir"/sources.list.d/*.list; do
      [ -f "$f" ] || continue
      case ${f##*/} in
        kiboto-contrib.sources | kiboto-nvidia.sources) continue ;;
      esac
      if grep -qsE "^[[:space:]]*(Components:|deb[[:space:]]).*[[:space:]]${c}([[:space:]]|$)" "$f"; then
        found=1
        break
      fi
    done
    [ -n "$found" ] || need_comp="${need_comp:+$need_comp }$c"
  done
  [ -n "$need_comp" ] || return 0
  mkdir -p "$apt_dir/sources.list.d"
  cat > "$apt_dir/sources.list.d/kiboto-contrib.sources" <<SRC
# Written by Kiboto's install script: ZFS (contrib), Intel media driver (non-free), firmware (non-free-firmware)
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: $need_comp
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: $need_comp
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
SRC
}

# Debian's packages on the install medium (ADR 0027 option 4): a release's install image carries, in
# its offline folder, what this script installs with all it needs, and Debian's own signed lists of
# the day it was built (InRelease and Packages, in Debian's layout). They are a package source like
# any other, never [trusted=yes]: apt checks the lists with Debian's keys and every package against
# them. For the install only they come first, before the machine's own sources (apt takes a package
# from the first source that has that very version, and the newest version from wherever it is), so
# nothing that is on the medium is downloaded. Debian's lists of the security and updates parts are
# valid for a week only (Valid-Until); for the medium's copies of these two apt does not hold their
# age against them, and their signature and checksums are checked as always. Afterwards the machine's
# sources are its own again: Debian's servers, with its security fixes as before.
APT_ETC=${KIBOTO_APT_ETC:-/etc/apt}
STICK_LIST=/run/kiboto-install-medium.sources
STICK_PARTS=/run/kiboto-install-medium.d
stick_sources() {
  off=$1
  [ -f "$off/debian/dists/trixie/InRelease" ] && [ -f "$off/debian/dists/trixie-updates/InRelease" ] \
    && [ -f "$off/debian-security/dists/trixie-security/InRelease" ] || return 1
  case $off in /*) ;; *) return 1 ;; esac
  case $off in *[!A-Za-z0-9/._-]*) say "The install medium's folder ($off) has a name apt options cannot carry: its Debian packages are not used."; return 1 ;; esac
  rm -rf "$STICK_PARTS"
  mkdir -p "$STICK_PARTS"
  # the machine's own sources, after the medium's (copies: apt reads one sources folder)
  [ -f "$APT_ETC/sources.list" ] && cp "$APT_ETC/sources.list" "$STICK_PARTS/machine.list"
  for f in "$APT_ETC"/sources.list.d/*.list "$APT_ETC"/sources.list.d/*.sources; do
    [ -f "$f" ] && cp "$f" "$STICK_PARTS/"
  done
  cat > "$STICK_LIST" <<SRC
# Written by Kiboto's install script for this install only: Debian's packages on the install medium
Types: deb
URIs: file:$off/debian
Suites: trixie
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
By-Hash: no
Languages: none

Types: deb
URIs: file:$off/debian
Suites: trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
By-Hash: no
Languages: none
Check-Valid-Until: no

Types: deb
URIs: file:$off/debian-security
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
By-Hash: no
Languages: none
Check-Valid-Until: no
SRC
  APT_FROM="-o Dir::Etc::sourcelist=$STICK_LIST -o Dir::Etc::sourceparts=$STICK_PARTS"
}
# The install medium's source no longer used: the machine's own sources from here on
stick_done() {
  APT_FROM=""
  rm -rf "$STICK_LIST" "$STICK_PARTS"
}
# How many of the packages still to install come from the install medium and how many from Debian's
# servers (the install image check reads this line)
stick_count() {
  [ -n "$APT_FROM" ] && [ $# -gt 0 ] || return 0
  uris=$(apt_get install --print-uris -y -q --no-install-recommends "$@" 2>/dev/null | grep "^'") || return 0
  medium=$(printf '%s\n' "$uris" | grep -c "^'file:") || true
  servers=$(printf '%s\n' "$uris" | grep -vc "^'file:") || true
  say "Debian's packages: $medium from the install medium, $servers from the network."
}

packages() {
  disk_note
  ZFS_NOW=""
  if zfs_here; then
    ZFS_NOW=1
    say "Installing the tools Kiboto drives (this takes a few minutes; ZFS is built for this kernel)..."
  else
    say "Installing the tools Kiboto drives (this takes a few minutes)..."
  fi
  export DEBIAN_FRONTEND=noninteractive
  # a restart in the middle of this step (a power cut while ZFS builds) left dpkg half way: finished
  # first, or every try after it stops at "dpkg was interrupted"
  dpkg --configure -a >/dev/null 2>&1 || true
  apt-get check >/dev/null 2>&1 || apt_get -f install -y -qq >/dev/null 2>&1 || true
  # ZFS is in Debian's "contrib" part, as source that is built on this machine: now, or when Kiboto
  # adds it for the first ZFS pool
  contrib_sources
  if stick_sources "${KIBOTO_OFFLINE_CACHE:-/var/cache/kiboto/offline}"; then
    trap at_exit EXIT
    # the medium alone first: its lists must pass Debian's keys, or it is not used at all
    if apt_get -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=false update -qq; then
      say "Using Debian's packages from the install medium, checked with Debian's keys; anything newer comes from Debian's servers."
      # then with the machine's own sources: without a network they are left out, with a warning only
      apt_get update -qq || say "  Debian's servers did not answer as they should: the install medium's packages are used."
    else
      say "The install medium's Debian packages did not pass apt's checks against Debian's keys: they are not used, and Debian's servers are used instead."
      stick_done
      apt_get update -qq
    fi
  else
    apt_get update -qq
  fi
  # apt-get update reports a server it could not reach as a warning only; without the contrib list
  # ZFS is then "not found" further down, which says nothing about the network
  # shellcheck disable=SC2086
  # A machine that needs ZFS only for a pool on its drives or in Kiboto's list (nothing of ZFS
  # installed yet) is not stopped by that: it installs without ZFS, as an install without the
  # network does, and Kiboto adds ZFS once Debian's servers answer.
  if [ -n "$ZFS_NOW" ] && [ -n "$(missing zfs-dkms)" ] && ! apt-cache $APT_FROM policy zfs-dkms 2>/dev/null | grep -q 'Candidate: [0-9]'; then
    say "Debian's package servers could not be reached, or the contrib part is missing from the package sources (ZFS is in contrib): ZFS is not installed now. Kiboto adds it from Storage once the network is there."
    ZFS_NOW=""
  fi
  # Only what is not there yet is installed: a second run of this script leaves the held
  # packages at the version they have, as the hold promises.
  if [ -z "$ZFS_NOW" ]; then
    # shellcheck disable=SC2046,SC2086
    stick_count $(missing $TOOLS $FIRST_START)
    # shellcheck disable=SC2086
    need=$(missing $TOOLS)
    # shellcheck disable=SC2086
    [ -z "$need" ] || apt_get install -y -qq --no-install-recommends $need >/dev/null
    say "ZFS is not installed now: Kiboto adds it when the first ZFS pool is made (Storage), which takes a few minutes then."
    # Debian starts its own iSCSI service with the package; Kiboto starts tgtd itself, only when turned on
    systemctl disable -q --now tgt.service 2>/dev/null || true
    return 0
  fi
  # ZFS is built against the headers of the kernel that is running, not of the newest one.
  headers="linux-headers-$(uname -r)"
  # shellcheck disable=SC2046,SC2086
  stick_count $(missing "$headers" $TOOLS $FIRST_START $ZFS)
  if ! dpkg -s "$headers" >/dev/null 2>&1; then
    apt_get install -y -qq --no-install-recommends "$headers" >/dev/null 2>&1 \
      || die "Debian no longer offers the files for the kernel this machine is running ($(uname -r)). Update Debian (apt full-upgrade), restart, and run this again."
  fi
  # shellcheck disable=SC2086
  need=$(missing linux-headers-amd64 $TOOLS)
  # shellcheck disable=SC2086
  [ -z "$need" ] || apt_get install -y -qq --no-install-recommends $need >/dev/null
  # The module first, then the tools: neither package needs the other, so in one go dpkg may set up
  # the tools first, and their service tries to load a module that is not built yet (a red FAILED
  # on the screen during the first start).
  # ZFS is Debian 13's own (2.3), not the backport: Kiboto makes pools limited to its features, so a
  # pool opens on any Debian 13 and on every later ZFS.
  for pkg in zfs-dkms zfsutils-linux; do
    need=$(missing "$pkg")
    [ -n "$need" ] || continue
    # unquoted: missing() ends each name with a space, and "zfs-dkms " is no package
    # shellcheck disable=SC2086
    apt_get install -y -qq --no-install-recommends $need >/dev/null
  done
  # ZFS's event daemon starts a hot spare when a drive fails: zfsutils-linux only recommends it, so
  # --no-install-recommends left it out. Exactly the tools' version (a run over an older install has
  # them held below Debian's newest, which zfs-zed's own newest would need); without it Kiboto runs on
  # and the next update or start tries again.
  if [ -n "$(missing zfs-zed)" ]; then
    zv=$(dpkg-query -W -f='${Version}' zfsutils-linux 2>/dev/null || true)
    [ -n "$zv" ] && apt_get install -y -qq --no-install-recommends --allow-change-held-packages "zfs-zed=$zv" >/dev/null 2>&1 \
      || say "ZFS's event daemon (hot spares) could not be installed now; Kiboto tries again at its next start."
  fi
  if ! modprobe zfs 2>/dev/null; then
    secure_boot_on || die "ZFS was built but does not load on this kernel."
    secure_boot_key
  fi
  systemctl reset-failed zfs-load-module.service 2>/dev/null || true
  # Debian starts its own iSCSI service with the package; Kiboto starts tgtd itself, only when turned on
  systemctl disable -q --now tgt.service 2>/dev/null || true
  # shellcheck disable=SC2086
  apt_mark hold $HELD
}

docker_setup() {
  # an address range no home network uses, and logs that cannot fill the system disk
  mkdir -p /etc/docker
  [ -f /etc/docker/daemon.json ] || cat > /etc/docker/daemon.json <<JSON
{
  "bip": "10.212.0.1/24",
  "default-address-pools": [{"base": "10.213.0.0/16", "size": 24}],
  "log-driver": "json-file",
  "log-opts": {"max-size": "10m", "max-file": "3"},
  "live-restore": true
}
JSON
  systemctl enable -q docker
  systemctl restart docker
}

# Root runs this code: a copy is root's from the first byte, and nobody else may write in it, whoever owns
# the folder it comes from (--from <folder>)
copy_as_roots() {
  cp -a --no-preserve=ownership "$1" "$2"
  [ -L "$2" ] || chmod -R go-w "$2"
}

code() {
  src=$1
  [ -d "$src/backend" ] && [ -f "$src/requirements.lock" ] || die "$src does not hold Kiboto's code."
  [ -f "$src/static/index.html" ] || die "$src has no built interface (static/index.html)."
  version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$src/backend/__init__.py" | head -1)
  rel="$PREFIX/releases/${version:-dev}-$(date +%Y%m%d%H%M%S)"
  say "Putting Kiboto ${version:-} in $rel..."
  mkdir -p "$rel"
  for part in backend static app.py requirements.lock packaging build.env; do
    [ -e "$src/$part" ] && copy_as_roots "$src/$part" "$rel/$part"
  done
  [ -x "$rel/packaging/bin/rclone" ] || say "This version brings no rclone of its own (packaging/bin/rclone): cloud drives, WebDAV and SFTP need it."
  # the Python environment is kept by its requirements, as an update keeps it (native_update.lock_key):
  # versions with the same requirements share one
  key=$( (cat "$rel/requirements.lock"; printf '|py%s' "$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')") | sha256sum | cut -c1-16)
  venv="$PREFIX/venvs/$key"
  if [ ! -f "$venv/.ready" ]; then
    rm -rf "$venv"
    python3 -m venv "$venv"
    pyv=$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
    if [ -d "$src/site-packages" ]; then  # from the image: the packages it was built and checked with
      say "Python packages: taken from the $CODE_FROM."
      rm -rf "$venv/lib/python$pyv/site-packages"
      copy_as_roots "$src/site-packages" "$venv/lib/python$pyv/site-packages"
    else
      say "Python packages: downloading them (the image has none for this machine's Python)..."
      "$venv/bin/python" -m pip -q install --no-compile --require-hashes -r "$rel/requirements.lock"
    fi
    date > "$venv/.ready"
  fi
  ln -sfn "$venv" "$rel/venv"
  previous=$(readlink "$PREFIX/current" 2>/dev/null || true)
  ln -sfn "$rel" "$PREFIX/current"
  [ -n "$previous" ] && printf '%s\n' "$previous" > "$PREFIX/previous"
  return 0
}

# Kiboto's own files out of a published image. The image is named by its digest, so Docker itself
# checks that what arrives is what was named; nothing of the image runs.
must_be_a_digest() {
  case "$1" in
    *@sha256:*) ;;
    *) die "name the version by its digest (image@sha256:...), so that exactly that version is installed." ;;
  esac
}

# The image `docker load` gave ($2) is the one named by digest ($1): kiboto-image.manifest.json
# hashes to that digest (or kiboto-image.index.json does and lists that manifest for this machine's
# processor), and the manifest's config is the loaded image's ID.
offline_image_is() {
  [ -n "$2" ] && [ -f "$OFFLINE_CACHE/kiboto-image.manifest.json" ] || return 1
  loaded_id=$(docker image inspect --format '{{.Id}}' "$2" 2>/dev/null) || return 1
  python3 -I - "${1##*@}" "$OFFLINE_CACHE/kiboto-image.manifest.json" "$OFFLINE_CACHE/kiboto-image.index.json" \
    "$loaded_id" "$(dpkg --print-architecture 2>/dev/null || uname -m)" <<'PY'
import hashlib, json, os, sys
want, manifest, index, loaded, arch = sys.argv[1:6]
def digest(path):
    with open(path, "rb") as f:
        return "sha256:" + hashlib.sha256(f.read()).hexdigest()
got = digest(manifest)
if got != want:
    if not os.path.isfile(index) or digest(index) != want:
        sys.exit(1)
    with open(index, encoding="utf-8") as f:
        listed = json.load(f).get("manifests") or []
    if not any(m.get("digest") == got and (m.get("platform") or {}).get("architecture") == arch for m in listed):
        sys.exit(1)
with open(manifest, encoding="utf-8") as f:
    config = (json.load(f).get("config") or {}).get("digest") or ""
sys.exit(0 if config and config == loaded else 1)
PY
}

# Downloads the image, tried three times
pull_image() {
  for _try in 1 2 3; do
    docker pull -q "$1" >/dev/null && return 0
    sleep 3
  done
  return 1
}

code_from_image() {
  image=$1
  OFFLINE_CACHE="${KIBOTO_OFFLINE_CACHE:-/var/cache/kiboto/offline}"
  say "Fetching Kiboto ($image)..."
  loaded=0
  loaded_ref=""
  for tarfile in "$OFFLINE_CACHE/kiboto-image.tar" "$OFFLINE_CACHE/kiboto-image.tar.gz" "$OFFLINE_CACHE/image.tar"; do
    if [ -f "$tarfile" ]; then
      say "Loading Kiboto image from offline cache ($tarfile)..."
      if out=$(docker load -i "$tarfile" 2>/dev/null); then
        loaded=1
        loaded_ref=$(printf '%s\n' "$out" | sed -n 's/^Loaded image\( ID\)\{0,1\}: //p' | tail -1)
        break
      fi
    fi
  done
  if [ "$loaded" != 1 ]; then
    pull_image "$image" || die "that version could not be downloaded."
  fi
  create_ref="$image"
  if [ "$loaded" = 1 ] && ! docker image inspect "$image" >/dev/null 2>&1; then
    # Docker's classic store keeps no digest for a loaded image: the cache's manifest (and index)
    # must hash to the digest named, and name the config that was loaded, or nothing is unpacked
    offline_image_is "$image" "$loaded_ref" \
      || die "the image in the offline cache is not the version named ($image)."
    create_ref="$loaded_ref"
  fi
  cid=$(docker create "$create_ref" true) || die "that version could not be opened."
  tmp=$(mktemp -d)
  for part in backend static app.py requirements.lock packaging; do
    if ! docker cp "$cid:/app/$part" "$tmp/" 2>/dev/null; then
      docker rm "$cid" >/dev/null; rm -rf "$tmp"
      die "that image is not a Kiboto version for a machine of its own (it has no $part)."
    fi
  done
  docker inspect "$cid" --format '{{range .Config.Env}}{{println .}}{{end}}' \
    | grep -E '^(BUILD_COMMIT|BUILD_DATE|KIBOTO_IMAGE_VARIANT|KIBOTO_CHANNEL)=' > "$tmp/build.env" || true
  # the image's own Python packages, when they are for this machine's Python: nothing is downloaded
  site=$(docker inspect "$cid" --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^KIBOTO_SITE=//p')
  pyv=$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
  case "$site" in
    /opt/kiboto/*/python"$pyv"/site-packages) docker cp "$cid:$site" "$tmp/site-packages" 2>/dev/null || rm -rf "$tmp/site-packages" ;;
  esac
  docker rm "$cid" >/dev/null
  say "Kiboto's files: from the image."
  code "$tmp"
  rm -rf "$tmp"
}

# Where Kiboto's files and Python packages come from: the image, or the release's native bundle
CODE_FROM=image

# The release's native bundle (ADR 0027 option 3): the same files and Python packages as the image
# gives, in one file of about a quarter of its download, with no Docker image to unpack first. Taken
# only when this script names one for the image it installs: written in with the release by its
# checksum, as the image is by its digest (SHA256SUMS lists this script and is signed by Kiboto's
# build service). It comes from the install medium's folder or from the release, and its checksum must
# be the one written here before anything of it is unpacked; --unsigned does not change that. A bundle
# not taken leaves nothing behind, and the image is installed as before. Unpacked into $BUNDLE_DIR;
# fails when the image is to be taken. Each step is checked here: this runs as an if's condition,
# where set -e does not stop it.
BUNDLE_DIR=""
BUNDLE_DOWNLOADS=${KIBOTO_BUNDLE_DOWNLOADS:-/var/cache/kiboto/download}
bundle_unpacked() {
  [ -n "$KIBOTO_BUNDLE" ] && [ -n "$KIBOTO_BUNDLE_SHA256" ] && [ -n "$KIBOTO_IMAGE" ] && [ "$1" = "$KIBOTO_IMAGE" ] || return 1
  if ! command -v zstd >/dev/null 2>&1; then
    say "zstd is missing, so Kiboto's native bundle cannot be unpacked: the image is taken instead."
    return 1
  fi
  OFFLINE_CACHE="${KIBOTO_OFFLINE_CACHE:-/var/cache/kiboto/offline}"
  name=${KIBOTO_BUNDLE##*/}
  fetched=""  # a download of this run, removed again whatever happens
  if [ -f "$OFFLINE_CACHE/$name" ]; then
    say "Fetching Kiboto (its native bundle, from the install medium)..."
    file=$OFFLINE_CACHE/$name
  else
    case "$KIBOTO_BUNDLE" in
      https://*) ;;
      *) say "Kiboto's native bundle ($name) is not on this machine: the image is taken instead."; return 1 ;;
    esac
    say "Fetching Kiboto (its native bundle, $name)..."
    file=$BUNDLE_DOWNLOADS/$name
    fetched=$file
    rm -f "$fetched"
    if ! (umask 077 && mkdir -p "$BUNDLE_DOWNLOADS") \
      || ! curl -fsSL --proto '=https' --retry 3 -o "$fetched" "$KIBOTO_BUNDLE"; then
      rm -f "$fetched"
      say "  The native bundle could not be downloaded: the image is taken instead."
      return 1
    fi
  fi
  if ! printf '%s  %s\n' "$KIBOTO_BUNDLE_SHA256" "$file" | sha256sum -c --status; then
    rm -f "$fetched"
    say "  The native bundle is not the one this release names (its checksum differs): it is not used, and the image is taken instead."
    return 1
  fi
  if ! BUNDLE_DIR=$(mktemp -d) || ! zstd -dcq -- "$file" | tar -x -C "$BUNDLE_DIR" --no-same-owner -f -; then
    rm -f "$fetched"; rm -rf "$BUNDLE_DIR"; BUNDLE_DIR=""
    say "  The native bundle could not be unpacked: the image is taken instead."
    return 1
  fi
  rm -f "$fetched"
  for part in backend static app.py requirements.lock packaging; do
    if [ ! -e "$BUNDLE_DIR/$part" ]; then
      rm -rf "$BUNDLE_DIR"; BUNDLE_DIR=""
      say "  The native bundle has no $part: the image is taken instead."
      return 1
    fi
  done
  # its Python packages when they are for this machine's Python, as from the image
  pyv=$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
  [ "$(sed -n 's/^PYTHON=//p' "$BUNDLE_DIR/native.env" 2>/dev/null)" = "$pyv" ] || rm -rf "$BUNDLE_DIR/site-packages"
  rm -f "$BUNDLE_DIR/native.env"
  say "Kiboto's files: from the native bundle $name, its checksum the one this release names."
  return 0
}

# Kiboto's own files: from the release's native bundle when this script names one, else out of the
# image, as before
code_of_release() {
  if bundle_unpacked "$1"; then
    CODE_FROM="native bundle"
    code "$BUNDLE_DIR"
    rm -rf "$BUNDLE_DIR"
  else
    code_from_image "$1"
  fi
}

# An image this script does not name is checked before anything of it is unpacked, with a cosign
# release pinned here by version and checksum: the check after unpacking runs the image's own code,
# which an image from somewhere else could have changed to say yes.
COSIGN_VERSION=v3.1.4
COSIGN_SHA256_AMD64=424e2c97d0b45fd7a6b608a87f090f35633f4c23ece5f092d48bba11aaf4bbfa
COSIGN_SHA256_ARM64=ade83b7aac62e131cacfe96d958948b2150cc9efec46a570a2649b8e27dedad2
SIGNER='^https://github\.com/fr0styx/kiboto/\.github/workflows/ci\.yml@refs/'
must_be_signed_before_unpacking() {
  image=$1
  [ "${2:-}" = "--unsigned" ] && return 0
  [ -n "$KIBOTO_IMAGE" ] && [ "$image" = "$KIBOTO_IMAGE" ] && return 0  # released with this script
  case "$(dpkg --print-architecture)" in
    amd64) arch=amd64 sum=$COSIGN_SHA256_AMD64 ;;
    arm64) arch=arm64 sum=$COSIGN_SHA256_ARM64 ;;
    *) die "this machine's kind of processor has no cosign to check the signature with; use --unsigned for a build of your own." ;;
  esac
  say "Checking that Kiboto's own build service signed $image..."
  cdir=$(mktemp -d)
  OFFLINE_CACHE="${KIBOTO_OFFLINE_CACHE:-/var/cache/kiboto/offline}"
  if [ -f "$OFFLINE_CACHE/cosign-linux-$arch" ]; then
    cp "$OFFLINE_CACHE/cosign-linux-$arch" "$cdir/cosign"
  else
    curl -fsSL --proto '=https' --retry 3 -o "$cdir/cosign" \
      "https://github.com/sigstore/cosign/releases/download/$COSIGN_VERSION/cosign-linux-$arch" \
      || { rm -rf "$cdir"; die "cosign, to check the signature with, could not be downloaded. Kiboto was not installed."; }
  fi
  if ! printf '%s  %s\n' "$sum" "$cdir/cosign" | sha256sum -c --status; then
    rm -rf "$cdir"
    die "the cosign downloaded is not the one this script names. Kiboto was not installed."
  fi
  chmod 755 "$cdir/cosign"
  # a release only, signed for its version tag; KIBOTO_ACCEPT_MAIN_BUILDS=1 takes a main build too
  ref='tags/v[0-9][^/]*$'
  [ "${KIBOTO_ACCEPT_MAIN_BUILDS:-0}" = "1" ] && ref='(heads/main|tags/v[0-9][^/]*)$'
  offline_bundle=""
  for bfile in "$OFFLINE_CACHE/kiboto-image.sigstore.json" "$OFFLINE_CACHE/image.sigstore.json"; do
    [ -f "$bfile" ] && offline_bundle="$bfile" && break
  done
  if [ -n "$offline_bundle" ]; then
    verify_ok=0
    "$cdir/cosign" verify "$image" --offline --bundle "$offline_bundle" \
      --certificate-identity-regexp "$SIGNER$ref" \
      --certificate-oidc-issuer https://token.actions.githubusercontent.com > /dev/null 2> "$cdir/said" && verify_ok=1
  else
    verify_ok=0
    "$cdir/cosign" verify "$image" --certificate-identity-regexp "$SIGNER$ref" \
      --certificate-oidc-issuer https://token.actions.githubusercontent.com > /dev/null 2> "$cdir/said" && verify_ok=1
  fi
  if [ "$verify_ok" != 1 ]; then
    said=$(grep -m1 -i 'error' "$cdir/said" | cut -c1-300)
    rm -rf "$cdir"
    die "this version is not signed by Kiboto's build service for a release (${said:-no answer}). Kiboto was not installed."
  fi
  rm -rf "$cdir"
  say "  signed by Kiboto's build service"
}

# The version just unpacked must be signed by Kiboto's own CI (checked with its own code, against the
# public Sigstore log). If it is not, it is taken out again and the machine stays as it was.
must_be_signed() {
  image=$1
  [ "${2:-}" = "--unsigned" ] && { say "Not checking the signature of $image, as asked."; return 0; }
  say "Checking that Kiboto's own build service signed this version..."
  # verify_image, not the module run as a program: a release from before that entry would end with 0 unasked
  # a release only, signed for its version tag; KIBOTO_ACCEPT_MAIN_BUILDS=1 takes a main build too
  check='import inspect, sys
from backend.services.image_signature import verify_image as v
main_too = sys.argv[2] == "1"
new = "tags_only" in inspect.signature(v).parameters
bundle = sys.argv[3] if len(sys.argv) > 3 else ""
has_bundle = "bundle_path" in inspect.signature(v).parameters
r = v(sys.argv[1], tags_only=not main_too, bundle_path=bundle) if (new and has_bundle) else (v(sys.argv[1], tags_only=not main_too) if new else v(sys.argv[1]))
ok = r.ok and (main_too or new or "@refs/tags/v" in r.identity)
print(r.reason if ok or not r.ok else "signed for the main branch, not for a release")
sys.exit(0 if ok else 1)'
  OFFLINE_CACHE="${KIBOTO_OFFLINE_CACHE:-/var/cache/kiboto/offline}"
  offline_bundle=""
  for bfile in "$OFFLINE_CACHE/kiboto-image.sigstore.json" "$OFFLINE_CACHE/image.sigstore.json"; do
    [ -f "$bfile" ] && offline_bundle="$bfile" && break
  done
  if said=$(cd "$PREFIX/current" && ./venv/bin/python -c "$check" "${image#*@}" "${KIBOTO_ACCEPT_MAIN_BUILDS:-0}" "$offline_bundle" 2>&1); then
    say "  $(printf '%s\n' "$said" | tail -1)"
    return 0
  fi
  said=$(printf '%s\n' "$said" | tail -1)  # its last line says why (no pipe above: it would hide the answer)
  rel=$(readlink "$PREFIX/current")
  if [ -s "$PREFIX/previous" ]; then
    ln -sfn "$(cat "$PREFIX/previous")" "$PREFIX/current"
  else
    rm -f "$PREFIX/current"
  fi
  rm -rf "$rel"
  die "this version is not signed by Kiboto's build service ($said). Nothing was changed."
}

service() {
  src=$1
  mkdir -p "$DATA" "$ETC" /mnt/storage /mnt/disks
  chmod 700 "$DATA"
  # what smbd logs for Kiboto (failed sign-ins, recorded changes): root's, entered by the web
  # process's group; the door hands it to that group at its start once the user kiboto exists
  install -d -m 750 /var/log/kiboto
  if getent group kiboto >/dev/null; then chgrp kiboto /var/log/kiboto; fi
  [ -f "$ETC/kiboto.env" ] || printf '# Settings for Kiboto as a service, one NAME=value per line. Kept across updates.\n' > "$ETC/kiboto.env"
  date -u +%Y-%m-%dT%H:%M:%SZ > "$ETC/managed"
  printf 'enabled\n' > "$ETC/require-elevation-ticket"
  install -m 644 "$src/packaging/kiboto.service" "$src/packaging/kiboto-pools.service" "$src/packaging/kiboto-door.service" /etc/systemd/system/
  # the firewall before the network (versions from before it have no such file)
  early=""
  if [ -f "$src/packaging/kiboto-firewall.service" ]; then
    install -m 644 "$src/packaging/kiboto-firewall.service" /etc/systemd/system/
    early=kiboto-firewall.service
  fi
  # the console commands (kiboto reset-admin), root only
  install -m 755 "$src/packaging/kiboto-cli.sh" /usr/local/sbin/kiboto
  systemctl daemon-reload
  # shellcheck disable=SC2086
  systemctl enable -q $early kiboto-pools.service kiboto-door.service kiboto.service
  # this machine's name without :8082 behind it (docs/NETWORK.md): on from the start on a new machine.
  # Everywhere else an administrator turns it on, and nothing here touches what they chose
  if [ -e "$ETC/first-install" ] && [ -f "$src/packaging/kiboto-address.service" ]; then
    install -m 644 "$src/packaging/kiboto-address.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable -q --now kiboto-address.service || say "  The short address did not start. The address with :8082 works."
  fi
  rm -f "$ETC/first-install"  # once: a second run, when this one stops below, leaves the switch as it is then
  # Kiboto stopped while the door starts: the door's unit hands the data folder to the user
  # kiboto then (web_user default), which it skips while Kiboto runs
  systemctl stop kiboto.service 2>/dev/null || true
  systemctl restart kiboto-door.service
  systemctl start kiboto.service
}

# What stands behind the address people are told: nothing where the short address is on
address_number() {
  if systemctl is-active -q kiboto-address.service; then return 0; fi
  printf ':8082'
}

wait_up() {
  i=0
  # 200 is "ok"; 503 is "degraded" (Kiboto answers, with a part that failed). curl -f took a 503
  # for no answer and, two minutes later, said Kiboto did not start.
  until st=$(curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:8082/api/health) \
    && { [ "$st" = 200 ] || [ "$st" = 503 ]; }; do
    i=$((i + 1))
    [ "$i" -gt 60 ] && die "Kiboto did not start. Look at: journalctl -u kiboto -n 50"
    sleep 2
  done
  addr=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)
  say ""
  [ "$st" = 503 ] && say "Kiboto is running, and reports a part that did not start: see its Health page, or journalctl -u kiboto -n 50."
  say "Kiboto is running. Open https://${addr:-this-machine}$(address_number) in a browser (it warns once: this NAS makes its own certificate)."
  [ -n "$(address_number)" ] || say "The browser's address bar then shows :8082; that address always works."
  if [ -r "$DATA/initial-admin-password" ]; then
    say "The first sign-in is the user  admin  with this code:"
    say ""
    say "    $(cat "$DATA/initial-admin-password")"
    say ""
    say "You then choose your own password. Until then this machine also shows the code on its"
    say "own screen and to whoever signs in to it over SSH."
  fi
}

# The address again after the network moved to networkd: should the router have handed out
# another one, the address wait_up printed would lead nowhere
say_where() {
  now=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)
  [ -n "$now" ] && [ "$now" != "${addr:-}" ] && say "This machine's address changed with the network move: open https://$now$(address_number)"
  return 0
}

# Whether the port is a plain wired one networkd can take over as it is: a real card (a device
# behind it), not Wi-Fi, a bond, a bridge or a VLAN, and with nothing of those in ifupdown's stanza
# for it. Those keep running through the move (wpa_supplicant, the bond's driver), so the trial
# passed, and after the next restart nothing brought them up: no network at all.
plain_wired_port() {
  pw_net="${KIBOTO_SYS_NET:-/sys/class/net}/$1"
  pw_ifs="${KIBOTO_IFUPDOWN:-/etc/network/interfaces}"
  [ -e "$pw_net/device" ] || return 1
  [ -e "$pw_net/wireless" ] || [ -e "$pw_net/phy80211" ] || [ -e "$pw_net/bonding" ] || [ -e "$pw_net/bridge" ] && return 1
  case "$1" in *.*) return 1 ;; esac  # eth0.10: a VLAN
  # the options of this port's stanza in ifupdown's files: none of Wi-Fi, bonds, bridges or VLANs
  for pw_f in "$pw_ifs" "$pw_ifs".d/*; do
    [ -f "$pw_f" ] || continue
    awk -v ifc="$1" '
      $1 == "iface" { inside = ($2 == ifc); next }
      $1 ~ /^(auto|allow-|mapping|source)/ { inside = 0; next }
      inside && $1 ~ /^(wpa-|wireless-|bond-|bond_|bridge_|bridge-|vlan-|vlan_raw_device)/ { found = 1 }
      END { exit found ? 0 : 1 }
    ' "$pw_f" && return 1
  done
  return 0
}

# Whether the network works on networkd: the port has an address (the DHCP lease, or the static
# one) and the router answers ARP for its own address. Some routers drop ping, and the move then
# always went back: a ping answer counts too, but is not needed. The ping is sent anyway, as it makes
# the kernel ask for the router's card by ARP (a UDP packet does that where ping is missing); the
# port's neighbours were flushed at the move, so an entry is a fresh answer, never ifupdown's.
router_answers() {
  ra_if=$1
  ra_gw=$(ip -4 route show default dev "$ra_if" 2>/dev/null | sed -n 's/^default via \([0-9.]*\).*/\1/p' | head -1)
  ra_gw=${ra_gw:-$2}
  ip -4 -o addr show dev "$ra_if" scope global 2>/dev/null | grep -q " inet " || return 1
  [ -n "$ra_gw" ] || return 1
  ping -c1 -W2 "$ra_gw" >/dev/null 2>&1 && return 0
  if ! command -v ping >/dev/null 2>&1; then
    python3 -c 'import socket, sys; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"", (sys.argv[1], 9))' "$ra_gw" 2>/dev/null || true
    sleep 1
  fi
  ip neigh show "$ra_gw" dev "$ra_if" 2>/dev/null | grep -Eq 'lladdr .*(REACHABLE|STALE|DELAY|PROBE)'
}

# A Debian set up with Debian's own installer runs its network with ifupdown. Kiboto changes the
# network only through systemd-networkd, so the same settings move there, as a trial: a timer of the
# machine puts ifupdown back after a while unless this script still reaches the router afterwards.
network_to_networkd() {
  systemctl is-active -q networking 2>/dev/null || return 0
  iface=$(ip -4 route show default | sed -n 's/.* dev \([^ ]*\).*/\1/p' | head -1)
  [ -n "$iface" ] || { say "The network was left with ifupdown: no default route to move."; return 0; }
  plain_wired_port "$iface" || {
    say "The network was left with ifupdown: $iface is not a plain wired port (Wi-Fi, a bond, a bridge or a VLAN)."
    return 0
  }
  # networkd may run without managing anything (it starts when anything asks it): what counts is
  # whether it manages the port the default route goes through
  [ "$(networkctl list --no-legend "$iface" 2>/dev/null | awk '{print $NF}')" = configured ] && return 0
  gw=$(ip -4 route show default dev "$iface" | sed -n 's/^default via \([0-9.]*\).*/\1/p' | head -1)
  say "Moving this machine's network ($iface) to systemd-networkd, so Kiboto can change it..."
  # what ifupdown has, kept before anything changes: installing systemd-resolved replaces resolv.conf
  cp -L /etc/network/interfaces /etc/network/interfaces.kiboto-before
  [ -f /etc/resolv.conf.kiboto-before ] || cp -L /etc/resolv.conf /etc/resolv.conf.kiboto-before 2>/dev/null || true
  apt_get install -y -qq --no-install-recommends systemd-resolved >/dev/null 2>&1 \
    || { say "  systemd-resolved could not be installed; the network stays with ifupdown."; return 0; }
  file="/etc/systemd/network/05-kiboto-$iface.network"
  mkdir -p /etc/systemd/network "$ETC"
  {
    printf '# Written by Kiboto at install: the settings ifupdown had for %s.\n[Match]\nName=%s\n\n[Network]\n' "$iface" "$iface"
    if grep -Eqs "^iface[[:space:]]+$iface[[:space:]]+inet[[:space:]]+dhcp" /etc/network/interfaces /etc/network/interfaces.d/*; then
      # ifupdown's dhclient asked by the card's address; networkd would ask by a machine id, and
      # the router could hand out a new address: asked by the card's address here too
      printf 'DHCP=yes\n\n[DHCPv4]\nClientIdentifier=mac\n'
    else
      ip -4 -o addr show dev "$iface" scope global | awk '{print "Address=" $4}' | head -1
      [ -n "$gw" ] && printf 'Gateway=%s\n' "$gw"
      sed -n 's/^nameserver[[:space:]]\{1,\}\([0-9.]\{7,15\}\)$/DNS=\1/p' /etc/resolv.conf.kiboto-before /etc/resolv.conf 2>/dev/null | grep -v '=127\.' | sort -u | head -3
    fi
  } > "$file"
  # the port keeps its name in any slot (the same file Kiboto writes, managed.pin_text); Debian's
  # start-up image names the ports first, from its own copy of the .link files (while the install
  # holds the start-up files, this waits for its one build at the end: initramfs_now)
  mac=$(cat "/sys/class/net/$iface/address" 2>/dev/null)
  if [ -e "/sys/class/net/$iface/device" ] && [ -n "$mac" ]; then
    printf '# Written by Kiboto: the network card %s keeps the name %s in any slot, so the\n# settings Kiboto keeps for that port still find it after the card moved.\n[Match]\nPermanentMACAddress=%s\n\n[Link]\nName=%s\n' \
      "$mac" "$iface" "$mac" "$iface" > "/etc/systemd/network/10-kiboto-$iface.link"
    update-initramfs -u >/dev/null 2>&1 || true
  fi
  # a wired port no file names (the card moved to another slot, or was replaced) still gets an
  # address, so the machine can be reached; the same file Kiboto keeps (hardware/net/managed.py)
  cat > /etc/systemd/network/99-kiboto-any-wired.network <<'ANY'
# Written by Kiboto: a wired port that no other file names gets an address by DHCP, so the machine
# can still be reached after its network card moved to another slot or was replaced (the port then
# has a new name, and the file with its settings no longer matches it).
[Match]
Type=ether
Kind=!*

[Link]
RequiredForOnline=no

[Network]
DHCP=yes

[DHCPv4]
RouteMetric=2048
ANY
  cat > "$ETC/network-back.sh" <<BACK
#!/bin/sh
# Written by Kiboto's install script: ifupdown back, as it was before the move.
systemctl disable -q --now systemd-networkd.service systemd-networkd.socket systemd-resolved.service 2>/dev/null
rm -f "$file" "/etc/systemd/network/10-kiboto-$iface.link"
cp /etc/network/interfaces.kiboto-before /etc/network/interfaces
[ -f /etc/resolv.conf.kiboto-before ] && { rm -f /etc/resolv.conf; cp /etc/resolv.conf.kiboto-before /etc/resolv.conf; }
ip addr flush dev "$iface" scope global
systemctl enable -q networking; systemctl restart networking
ifup "$iface"  # an allow-hotplug port (what Debian's installer writes) is not brought up by the restart
BACK
  chmod 700 "$ETC/network-back.sh"
  systemd-run --quiet --collect --unit kiboto-network-back --on-active=120 sh "$ETC/network-back.sh" \
    || { rm -f "$file"; say "  No way back could be set up; the network stays with ifupdown."; return 0; }
  printf 'auto lo\niface lo inet loopback\n' > /etc/network/interfaces
  systemctl disable -q networking
  ip addr flush dev "$iface" scope global
  ip neigh flush dev "$iface" 2>/dev/null || true  # what ifupdown learned is not the router answering now
  systemctl enable -q --now systemd-networkd systemd-resolved
  ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
  networkctl reconfigure "$iface" 2>/dev/null || true
  # the router is tried for a minute at most, well inside the way back's two minutes: slow DHCP (a
  # switch port with STP takes 30-50 s) succeeded after the timer had fired, and "Done" was said
  # while network-back.sh put ifupdown back
  t0=$(date +%s)
  until router_answers "$iface" "$gw"; do
    if [ $(($(date +%s) - t0)) -ge 60 ]; then
      say "  The router did not answer on systemd-networkd: going back to ifupdown now."
      systemctl stop kiboto-network-back.timer 2>/dev/null
      sh "$ETC/network-back.sh"
      return 0
    fi
    sleep 2
  done
  if ! systemctl is-active -q kiboto-network-back.timer 2>/dev/null; then
    say "  The way back to ifupdown already ran: the network stays with ifupdown."
    return 0
  fi
  systemctl stop kiboto-network-back.timer 2>/dev/null
  say "  Done: Kiboto can now change this machine's address under Network. ifupdown's settings are kept in /etc/network/interfaces.kiboto-before."
}

uninstall() {
  must_be_this_machine
  # the machine's own screen first: when it stops, the login prompt is back on the first console
  systemctl disable -q --now kiboto-screen.timer 2>/dev/null || true
  systemctl stop kiboto-screen.service 2>/dev/null || true
  rm -f /etc/systemd/system/kiboto-screen.service /etc/systemd/system/kiboto-screen.timer /etc/udev/rules.d/70-kiboto-screen.rules
  # and Help and repair: the sixth console has a login prompt again
  systemctl stop autovt@tty6.service 2>/dev/null || true
  rm -f /etc/systemd/system/autovt@tty6.service /usr/lib/kiboto/help.sh
  # its user owns no file; an account someone made with that name stays
  case $(getent passwd kiboto-screen) in *:/nonexistent:/usr/sbin/nologin) userdel kiboto-screen 2>/dev/null || true ;; esac
  systemctl disable -q --now kiboto.service kiboto-pools.service kiboto-door.service kiboto-firewall.service 2>/dev/null || true
  rm -f /etc/systemd/system/kiboto.service /etc/systemd/system/kiboto-pools.service /etc/systemd/system/kiboto-door.service \
    /etc/systemd/system/kiboto-firewall.service
  # the short address: its rule goes when it stops
  systemctl disable -q --now kiboto-address.service 2>/dev/null || true
  rm -f /etc/systemd/system/kiboto-address.service
  nft delete table ip kiboto_address 2>/dev/null || true
  rm -f /usr/local/sbin/kiboto
  systemctl daemon-reload
  rm -rf "$PREFIX" "$ETC/managed" "$ETC/first-install" /run/kiboto-screen
  # shellcheck disable=SC2086
  apt-mark unhold $HELD $KERNEL $FOLLOWS >/dev/null 2>&1 || true
  # what Kiboto wrote into the system itself: the Debian 13 pin (apt never moved on after it), its apt
  # hooks, its boot-menu entries, the SSH admin's sudo rule, its SSH settings and its USB rule
  rm -f /etc/apt/preferences.d/kiboto-debian13.pref /etc/apt/apt.conf.d/51kiboto-boot-env /etc/apt/apt.conf.d/52kiboto-security
  rm -f /etc/kernel/postinst.d/zzz-kiboto-zfs /etc/kernel/header_postinst.d/zzz-kiboto-zfs
  rm -f /etc/default/grub.d/90-kiboto.cfg /etc/grub.d/42_kiboto_boot_envs
  # Kiboto's start-up look (packaging/brand/apply.sh): Debian's own boot menu scripts back in their place
  # in one step (without 10_linux the next menu has no Linux in it), and only then the diversion goes
  # (grub updates go there again). Where it stays, dpkg still writes into the folder: so does that
  diverted=''
  for script in 10_linux 30_uefi-firmware; do
    there=/etc/grub.d/$script kept=/usr/lib/kiboto/grub/$script.debian
    to=$(dpkg-divert --truename "$there" 2>/dev/null) || to=$there
    if [ -s "$kept" ] && { [ "$to" = "$kept" ] || [ ! -s "$there" ] || grep -q kiboto "$there"; }; then
      mv -f "$kept" "$there" || true
    fi
    if [ "$to" = "$kept" ]; then
      dpkg-divert --local --no-rename --remove "$there" >/dev/null 2>&1 || diverted=1
    elif [ -s "$there" ]; then
      rm -f "$kept"
    fi
  done
  rm -f /usr/lib/kiboto/grub/more /etc/grub.d/99_kiboto
  [ -n "$diverted" ] || rmdir /usr/lib/kiboto/grub 2>/dev/null || true
  # the splash: Plymouth's own plain text one, which asks for an encrypted disk's passphrase too. Kiboto's
  # files and their check go together, once it is no longer the one in use
  splash=$(plymouth-set-default-theme 2>/dev/null) || splash=''
  if [ "$splash" != kiboto ] || plymouth-set-default-theme text >/dev/null 2>&1; then
    rm -rf /usr/share/plymouth/themes/kiboto /usr/share/fonts/truetype/kiboto
    rm -f /etc/initramfs-tools/hooks/kiboto-plymouth /etc/initramfs-tools/hooks/kiboto-plymouth-font /usr/lib/kiboto/splash.sums
    if [ "$splash" = kiboto ]; then update-initramfs -u >/dev/null 2>&1 || true; fi
  fi
  rmdir /usr/lib/kiboto 2>/dev/null || true
  rm -rf /etc/default/grub.d/91-kiboto-look.cfg /etc/grub.d/00_a_kiboto /etc/grub.d/06_kiboto /boot/grub/themes/kiboto /var/lib/kiboto-brand
  rm -f /etc/systemd/system/getty@.service.d/kiboto-issue.conf /etc/issue.d/00-kiboto.issue
  systemctl daemon-reload
  # the firewall's rules stay loaded after its unit stops
  nft delete table inet kiboto 2>/dev/null || true
  if [ -s /etc/grub.d/10_linux ] && command -v update-grub >/dev/null 2>&1; then update-grub >/dev/null 2>&1 || true; fi
  systemctl disable --now kiboto-ssh-lan.timer 2>/dev/null || true
  rm -f /etc/systemd/system/kiboto-ssh-lan.timer /etc/systemd/system/kiboto-ssh-lan.service /usr/local/sbin/kiboto-ssh-lan
  rm -f /etc/sudoers.d/kiboto-admin /etc/ssh/sshd_config.d/kiboto.conf /etc/issue.d/kiboto-secure-boot.issue
  if [ -f /etc/ssh/sshd_config.d/00-kiboto-sign-in.conf ]; then
    rm -f /etc/ssh/sshd_config.d/00-kiboto-sign-in.conf
    say "SSH takes passwords again, as Debian's own settings say (Kiboto had turned them off)."
  fi
  systemctl reload ssh 2>/dev/null || true
  rm -f /etc/udev/rules.d/71-kiboto-vm-usb.rules
  # Debian's own Samba settings back in place of the pointer to Kiboto's
  if [ -f /etc/samba/smb.conf.debian ] && grep -q "Written by Kiboto" /etc/samba/smb.conf 2>/dev/null; then
    mv -f /etc/samba/smb.conf.debian /etc/samba/smb.conf
  fi
  if [ "${1:-}" = "--purge" ]; then
    if id kibadmin >/dev/null 2>&1; then userdel -r kibadmin 2>/dev/null || true; fi
    rm -rf "$DATA" "$ETC"
    say "Kiboto and its settings are gone."
  else
    say "Kiboto is gone. Its settings stay in $DATA (remove them with --uninstall --purge)."
    if id kibadmin >/dev/null 2>&1; then say "The kibadmin account stays, without sudo; --uninstall --purge removes it."; fi
  fi
  say "Your storage pools, shared folders and apps were not touched; Docker, Samba and the other packages stay installed."
}

# --force, wherever it is given, reinstalls over a Kiboto that runs here; the other words keep their places
FORCE=0
for arg in "$@"; do
  shift
  if [ "$arg" = --force ]; then FORCE=1; else set -- "$@" "$arg"; fi
done

case "${1:-}" in
  --from)
    [ -n "${2:-}" ] || die "say where Kiboto's code is: --from <folder>"
    must_be_this_machine; hand_off_if_managed --from "$2"; must_be_fresh; mark_first_install; mark_started_if_new; stay_on_debian13
    hold_debian_jobs; initramfs_later; packages; docker_setup; mark_started; code "$2"
    service "$PREFIX/current"; wait_up; network_to_networkd; stick_done; say_where; initramfs_now; release_debian_jobs
    rm -f "$ETC/install-started" ;;
  --image | "")
    image=${2:-$KIBOTO_IMAGE}
    [ -n "$image" ] || { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
    must_be_a_digest "$image"; must_be_this_machine; hand_off_if_managed --image "$image" "${3:-}"
    must_be_fresh; mark_first_install; mark_started_if_new; stay_on_debian13
    hold_debian_jobs; initramfs_later; packages; docker_setup; must_be_signed_before_unpacking "$image" "${3:-}"
    mark_started; code_of_release "$image"; must_be_signed "$image" "${3:-}"
    service "$PREFIX/current"; wait_up; network_to_networkd; stick_done; say_where; initramfs_now
    # Kiboto runs from the files copied out of the image: the image itself (about 1.9 GB) can go
    docker rmi "$image" >/dev/null 2>&1 || true
    release_debian_jobs
    rm -f "$ETC/install-started" ;;
  --uninstall) uninstall "${2:-}" ;;
  *) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
