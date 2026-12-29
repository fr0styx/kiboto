#!/bin/sh
# The image-based install image's steps inside Debian's installer (prototype, docs/adr/0027-fast-os-
# install.md, option 7). Debian's live-installer copies a finished system (live/filesystem.squashfs on
# the stick, scripts/os_image_root.sh) to the disk where Debian's base-installer would unpack packages.
# Everything else of the installer stays: its questions, the disk's set-up, the boot loader, late.sh.
#
#   installer.sh start      at the installer's start: live-installer is put in place
#   installer.sh before     before the disk is touched: the system on the stick is the one this
#                           install image was built with, and Kiboto's build service signed it and
#                           everything else Kiboto put on the stick, or the installer goes no further
#   installer.sh accept     after "before" said that Kiboto did not make this image: go on, as asked
#   installer.sh checked    before the copy: that check was made and passed (made now if it was not)
#   installer.sh copied     after the copy: every file on the disk is as it was built, and what must
#                           differ between machines is made; the installer stops when either fails
#   installer.sh settled    at the installer's end, before late.sh builds the start-up file: what
#                           Debian's packages and base-installer make from the machine's own disks
#
# It comes in Kiboto's own part of the installer's initrd (kiboto/brand.cpio.gz), which only Kiboto's
# entries of the start menu load; Debian's own entries under "More options" install as Debian does.
# live-installer is not on Debian's netinst image. Its package comes the same way: it was fetched from
# Debian's archive when the system was built, checked there with Debian's keys. The lists on the stick,
# Debian's and their signatures, stay as Debian made them, and no check of the installer is turned off.
set -eu
T=${KIBOTO_TARGET:-/target}
I=${KIBOTO_INSTALLER_ROOT:-}  # the installer's own root ("" = /); tests point it elsewhere
MEDIUM=${KIBOTO_MEDIUM:-/cdrom}

say() { printf 'Kiboto: %s\n' "$*"; logger -t kiboto "$*" 2>/dev/null || true; }

start() {
  udpkg --unpack "$I/usr/lib/kiboto/live-installer.udeb"
  # what it needs from the stick, which the installer loads once it has found the stick
  anna-install attr-udeb loop-modules squashfs-modules || true
}

# The check of the stick. Partitioning starts with it (refused.sh, partman's init.d, before Debian's own
# steps), so whatever is wrong is found while the disk is still as it was. In this order:
#
#   1. the system on the stick against the checksum built into the installer
#   2. the machine's clock: earlier than the day this image was made, it is set to that day (a stick
#      cannot be older than itself, and Kiboto's signature cannot be checked before its keys existed).
#      It is never set back, and Debian's installer does not write it to the machine's own clock
#   3. the system, which has just passed, is opened from the stick, read-only, and stick.py in it checks
#      that Kiboto's build service signed the list of the stick's files (kiboto/stick.sums) for exactly
#      this version, with the code Kiboto checks each of its updates with
#   4. that list against the stick: the system, and every file of its kiboto and live folders. A file
#      that changed, is missing or was added is refused
#
# The checksum comes first because the checker comes out of the system: before it, a changed system
# would answer for itself. With the Preview entry Kiboto's questions already run out of that system by then;
# they have no part in this check, and the disk stays untouched until it has passed (own.sh, checked).
#
# This finds a damaged stick, a mix-up and an image that is not a release. It does not protect against
# somebody who changes the stick on purpose: the installer and this check come from the same stick, and
# scripts of its kiboto folder run before the check (boot-files.sh and stick-source.sh, preseed.cfg's
# early_command), so one changed file is enough to get round it. The check of the download, before the
# stick is written, protects against that (docs/KIBOTO_OS.md).
#
# Anything that fails, is missing or takes too long is a refusal. How it ends is told by the exit status,
# for the page that is shown:
DAMAGED=11      # the stick is not as it was made
NOT_SIGNED=12   # Kiboto's build service did not sign it for this version
NOT_CHECKED=13  # the check could not be made
OWN_BUILD=14    # whole, but an image somebody built: the person decides
#
# Once is enough: partman runs its steps again after it has set up encryption, when the disk is no
# longer as it was, and the copy is checked by itself (copied).
KB=$I/usr/lib/kiboto
CHECKED=$I/var/lib/kiboto-checked
WHOLE=$I/var/lib/kiboto-whole
SYSTEM=$I/var/lib/kiboto-system  # where the system is opened
LIMIT=${KIBOTO_CHECK_SECONDS:-1800}  # a slow stick is no reason to refuse; one that never answers is
refuse() { say "refused: $2"; return "$1"; }

whole() {
  want=$(cat "$KB/filesystem.sha256") || want=""
  release=$(cat "$KB/release") || release=""  # v2.1.7, or "own" for an image Kiboto did not release
  if [ "${#want}" != 64 ] || [ ! -f "$MEDIUM/live/filesystem.squashfs" ]; then
    refuse "$DAMAGED" "the system on the install stick is not the one this install image was built with"; return
  fi
  if ! have=$(sha256sum "$MEDIUM/live/filesystem.squashfs"); then
    refuse "$NOT_CHECKED" "the system on the install stick could not be read"; return
  fi
  if [ "$want" != "${have%% *}" ]; then
    refuse "$DAMAGED" "the system on the install stick is not the one this install image was built with"; return
  fi
  say "the system on the install stick is whole"
  clock || { refuse "$NOT_CHECKED" "this machine's clock could not be set to the day of the install image"; return; }
  signed || return
  mkdir -p "${CHECKED%/*}"
  if [ "$release" = own ]; then
    printf '%s\n' "$want" > "$WHOLE"
    say "this install image was not made by Kiboto"
    return "$OWN_BUILD"
  fi
  printf '%s\n' "$want" > "$CHECKED"
}

clock() {
  made=$(cat "$KB/made") || return 1  # seconds since 1970
  case $made in "" | *[!0-9]*) return 1 ;; esac
  now=$(date +%s) || return 1
  if [ "$now" -ge "$made" ]; then return 0; fi
  date -u -s "@$made" >/dev/null || return 1
  now=$(date +%s) || return 1
  [ "$now" -ge "$made" ] || return 1
  say "this machine's clock was behind the day this install image was made: set to that day"
}

# Kiboto's own check, run in the system on the stick. Its answer counts only when the program ended well
# and its last line says so
signed() {
  close
  if ! open_system; then
    close
    refuse "$NOT_CHECKED" "the system on the install stick could not be opened"; return
  fi
  rc=0
  within "$LIMIT" chroot "$SYSTEM" python3 -I /tmp/stick.py /tmp/stick "$release" "$want" "$(cat "$KB/filesystem.sums.sha256")" \
    > "$SYSTEM/tmp/said" 2>"$SYSTEM/tmp/errors" || rc=$?
  said=$(tail -n 1 "$SYSTEM/tmp/said") || said=""
  why=$(tail -n 1 "$SYSTEM/tmp/errors") || why=""
  close
  case $rc in
    0)
      if [ "$release" = own ]; then ok="whole: "; else ok="signed for $release: "; fi
      case $said in "$ok"*) say "$said"; return 0 ;; esac
      refuse "$NOT_CHECKED" "the check of the install stick gave no answer" ;;
    "$DAMAGED" | "$NOT_SIGNED") refuse "$rc" "$said" ;;
    124) refuse "$NOT_CHECKED" "the check of the install stick took too long" ;;
    *) refuse "$NOT_CHECKED" "the check of the install stick failed ($rc: $why)" ;;
  esac
}
open_system() {
  mkdir -p "$SYSTEM" || return 1
  modprobe -a loop squashfs 2>/dev/null || true  # when they are missing the next line fails
  mount -t squashfs -o ro,loop "$MEDIUM/live/filesystem.squashfs" "$SYSTEM" || return 1
  mount -t tmpfs -o size=16m tmpfs "$SYSTEM/tmp" || return 1
  mount --bind /dev "$SYSTEM/dev" || return 1
  mkdir "$SYSTEM/tmp/stick" || return 1
  mount --bind "$MEDIUM" "$SYSTEM/tmp/stick" || return 1
  cp "$KB/stick.py" "$SYSTEM/tmp/stick.py" || return 1
}
# what a check that hangs still holds is let go of later (umount -l): the next try starts afresh
close() {
  for at in "$SYSTEM/tmp/stick" "$SYSTEM/dev" "$SYSTEM/tmp" "$SYSTEM"; do
    umount "$at" 2>/dev/null || umount -l "$at" 2>/dev/null || true
  done
}
# Debian's installer has no "timeout". The program does not get the installer's own channels (debconf's
# are 3 and up)
within() {
  secs=$1; shift
  "$@" </dev/null 3>&- 4>&- 5>&- 6>&- &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$secs" -le 0 ]; then kill -9 "$pid" 2>/dev/null || true; return 124; fi
    secs=$((secs - 1))
    sleep 1
  done
  wait "$pid"
}

checked() {
  if [ -s "$CHECKED" ] && [ "$(cat "$CHECKED")" = "$(cat "$KB/filesystem.sha256")" ]; then return 0; fi
  whole
}
# Partitioning cannot begin before this has passed once, and after that it passes: a refusal here
# always finds the disk as it was
before() {
  rc=0
  checked || rc=$?
  if [ "$rc" != 0 ] && [ "$rc" != "$OWN_BUILD" ]; then say "no disk was changed"; fi
  return "$rc"
}
# "Install anyway" on the page of an image somebody built. Only for such an image, and only when all of
# it was found whole just before
accept() {
  if [ "$(cat "$KB/release")" != own ] || [ ! -s "$WHOLE" ] || [ "$(cat "$WHOLE")" != "$(cat "$KB/filesystem.sha256")" ]; then
    refuse "$NOT_CHECKED" "nothing to go on with"; return
  fi
  mv "$WHOLE" "$CHECKED"
  say "going on with an install image that Kiboto did not make, as chosen"
}

# The files on the disk against the list made when the system was built (the stick was read twice: for
# the check, then for the copy). The list is on the stick, its checksum in the installer.
copied() {
  list=$MEDIUM/live/filesystem.sums
  want=$(cat "$I/usr/lib/kiboto/filesystem.sums.sha256") || want=""
  have=$(sha256sum "$list" | cut -d' ' -f1) || have=""
  if [ "${#want}" != 64 ] || [ "$want" != "$have" ]; then say "refused: the list of the system's files is not this install image's"; return 1; fi
  # by the new system's own tools, on every processor
  if ! chroot "$T" sh -c 'cd / && split -n "r/$(nproc)" --filter="sha256sum -c --quiet --strict -" -' < "$list" >&2; then
    say "refused: the system on the disk is not the one on the install stick"
    return 1
  fi
  say "every file of the system is on the disk as it was built"
  identity
}

identity() {
  # the image has none (the build checks it): systemd makes this machine's own, as its package does
  # when Debian's installer sets it up
  rm -f "$T/etc/machine-id" "$T/var/lib/dbus/machine-id"
  chroot "$T" systemd-machine-id-setup
  chroot "$T" dbus-uuidgen --ensure
  # nvme-cli's name for this machine, at random as on a machine Debian's packages set up. Not with
  # "nvme gen-hostnqn" here: it takes the mainboard's id, which some boards leave empty or share, and
  # two machines with one name are one machine to storage on the network
  if [ -x "$T/usr/sbin/nvme" ]; then
    own=$(cat "$I/proc/sys/kernel/random/uuid")
    [ "${#own}" = 36 ]
    mkdir -p "$T/etc/nvme"
    printf 'nqn.2014-08.org.nvmexpress:uuid:%s\n' "$own" > "$T/etc/nvme/hostnqn"
    printf '%s\n' "$own" > "$T/etc/nvme/hostid"
    chmod 0644 "$T/etc/nvme/hostnqn" "$T/etc/nvme/hostid"
  fi
  say "this machine's own ids were made"
}

settled() {
  # The swap a machine wakes from: live-installer names it by its id, base-installer names one on LVM or
  # on an encrypted disk by its place under /dev/mapper (a snapshot has the same id). As base-installer
  conf=$T/etc/initramfs-tools/conf.d/resume
  id=$(sed -n 's/^RESUME=UUID=//p' "$conf" 2>/dev/null) || id=""
  if [ -n "$id" ]; then
    for dev in $(awk '$2 == "partition" { print $1 }' "$I/proc/swaps"); do
      [ "$(block-attr --uuid "$dev")" = "$id" ] || continue
      name=$(mapdevfs "$dev")
      case $name in /dev/mapper/*) printf 'RESUME=%s\n' "$name" > "$conf"; say "the swap is named $name" ;; esac
      break
    done
  fi
  # LVM's note of how the disk is divided (/etc/lvm/backup): its package writes it when it is set up,
  # which was at the build, on no such disk. The same command, and as there no reason to stop
  if [ -x "$T/usr/sbin/vgcfgbackup" ]; then in-target vgcfgbackup || say "LVM's note of the disk was not written"; fi
}

case "${1:-}" in
  start) start ;;
  before) before ;;
  accept) accept ;;
  checked) checked ;;
  copied) copied ;;
  settled) settled ;;
  *) echo "usage: installer.sh start|before|accept|checked|copied|settled" >&2; exit 2 ;;
esac
