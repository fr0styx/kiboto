#!/bin/sh
# The image-based install image's steps inside Debian's installer (prototype, docs/adr/0027-fast-os-
# install.md, option 7). Debian's live-installer copies a finished system (live/filesystem.squashfs on
# the stick, scripts/os_image_root.sh) to the disk where Debian's base-installer would unpack packages.
# Everything else of the installer stays: its questions, the disk's set-up, the boot loader, late.sh.
#
#   installer.sh start      at the installer's start: live-installer is put in place
#   installer.sh before     before the disk is touched: the system on the stick is the one this
#                           install image was built with, or the installer goes no further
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

# The stick's file against the checksum built into the installer. Partitioning starts with this
# (partman's init.d, before Debian's own steps), so a damaged or changed system stops the installer
# while the disk is still as it was. Debian's keys checked each package when the system was built; here
# the finished system is checked as a whole. Once is enough: partman runs its steps again after it has
# set up encryption, when the disk is no longer as it was, and the copy is checked by itself (copied).
CHECKED=$I/var/lib/kiboto-checked
whole() {
  want=$(cat "$I/usr/lib/kiboto/filesystem.sha256") || want=""
  have=$(sha256sum "$MEDIUM/live/filesystem.squashfs" | cut -d' ' -f1) || have=""
  if [ "${#want}" != 64 ] || [ "$want" != "$have" ]; then
    say "refused: the system on the install stick is not the one this install image was built with"
    return 1
  fi
  mkdir -p "${CHECKED%/*}"
  printf '%s\n' "$have" > "$CHECKED"
  say "the system on the install stick is whole"
}
checked() {
  if [ -s "$CHECKED" ] && [ "$(cat "$CHECKED")" = "$(cat "$I/usr/lib/kiboto/filesystem.sha256")" ]; then return 0; fi
  whole
}
# Partitioning cannot begin before this has passed once, and after that it passes: a refusal here
# always finds the disk as it was
before() {
  checked || { say "no disk was changed"; return 1; }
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
  checked) checked ;;
  copied) copied ;;
  settled) settled ;;
  *) echo "usage: installer.sh start|before|checked|copied|settled" >&2; exit 2 ;;
esac
