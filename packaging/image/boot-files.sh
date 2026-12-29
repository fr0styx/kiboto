#!/bin/sh
# The new system's start-up files (its initramfs) are built once, at the end of Debian's installer,
# for one kernel. Left to Debian, every package that adds to them asks for a new build: about eleven
# during an install, most of them for two kernels, because the full-upgrade brings a newer kernel
# beside the one on the install image (docs/adr/0027-fast-os-install.md, options 1 and 2).
# Run by Kiboto's install image only, inside Debian's installer:
#
#   boot-files.sh hooks   preseed/early_command: puts the steps below in the installer's own hooks
#   boot-files.sh later   once the base system is unpacked, before its kernel: builds wait
#   boot-files.sh now     late.sh, at the end: the older kernel goes, then one build, checked
#   boot-files.sh after   once Debian's installer has run its own last steps: update-initramfs as Debian ships it
#   boot-files.sh disk    right before Debian's boot loader step: which disk the boot loader goes to
#
# The boot loader's disk: "default" is, in Debian's installer, the first disk of the machine by name (sda),
# whatever the new system was put on. A machine that starts by BIOS and whose pool disks come first would get
# GRUB written to one of those, and not start from its own disk. So Kiboto's answers leave the question open,
# and this step answers it with the disk that holds the new system's /boot, read from what is mounted. If it
# can't, or fails anywhere, the question stays open and the installer asks.
#
# update-initramfs.conf (update_initramfs=no) cannot do this here: it belongs to initramfs-tools,
# which is installed only with the kernel, after the base system. So Debian's update-initramfs is
# moved aside with dpkg-divert for the time of the install (as pkgsel does with fc-cache), and a
# stand-in lets a build or an update wait while the installer runs. It looks for a mark that lives
# in the installer's own memory (/run, seen from inside the new system through /proc/1/root): on
# the installed machine the stand-in, should it ever be left behind, does what it is asked.
set -eu
T=${KIBOTO_TARGET:-/target}
I=${KIBOTO_INSTALLER_ROOT:-}  # the installer's own root ("" = /); tests point it elsewhere
TOOL=/usr/sbin/update-initramfs
REAL=$TOOL.kiboto-real
SYS=${KIBOTO_SYS:-/sys}
MOUNTS=${KIBOTO_MOUNTS:-/proc/mounts}
CONFMODULE=${KIBOTO_CONFMODULE:-/usr/share/debconf/confmodule}
MARK=/run/kiboto-initramfs-later
STAND_IN="# Written by Kiboto's install image (boot-files.sh), for the time of the install"

say() { printf 'Kiboto: %s\n' "$*"; }
stop() { printf "Kiboto's install could not finish the start-up files: %s\n" "$*" >&2; exit 1; }

hooks() {
  mkdir -p "$I/usr/lib/base-installer.d" "$I/usr/lib/finish-install.d"
  cp "$0" "$I/usr/lib/kiboto-boot-files.sh"
  # base-installer runs these once the base system is unpacked, before the kernel is installed
  printf '#!/bin/sh\nexec sh /usr/lib/kiboto-boot-files.sh later\n' > "$I/usr/lib/base-installer.d/50kiboto-boot-files"
  # finish-install runs these in order: 07preseed (late.sh), 10update-initramfs (Debian's own last
  # build, which waits too), then this one
  printf '#!/bin/sh\nexec sh /usr/lib/kiboto-boot-files.sh after\n' > "$I/usr/lib/finish-install.d/15kiboto-boot-files"
  # the installer's search path has /usr/sbin before /usr/bin, where Debian's boot loader step is: this
  # one is called in its place, and hands over to it whatever it found
  mkdir -p "$I/usr/sbin"
  cat > "$I/usr/sbin/grub-installer" <<'FRONT'
#!/bin/sh
sh /usr/lib/kiboto-boot-files.sh disk || true
exec /usr/bin/grub-installer "$@"
FRONT
  chmod 755 "$I/usr/lib/base-installer.d/50kiboto-boot-files" "$I/usr/lib/finish-install.d/15kiboto-boot-files" \
    "$I/usr/sbin/grub-installer"
}

later() {
  [ -d "$T/var/lib/dpkg" ] || { say "no base system in $T: start-up files are built as Debian builds them"; return 0; }
  mkdir -p "$I/run"
  : > "$I$MARK"
  chroot "$T" dpkg-divert --quiet --local --rename --divert "$REAL" --add "$TOOL"
  mkdir -p "$T/usr/sbin"
  cat > "$T$TOOL" <<WAIT
#!/bin/sh
$STAND_IN: Debian's
# update-initramfs is $REAL until the installer's end. While the installer runs, a build (-c) or an
# update (-u) waits for the one build at the end; anything else (-d, --version) runs as asked.
if [ -e /proc/1/root$MARK ]; then
  for a in "\$@"; do
    case \$a in -c | -u) echo "update-initramfs: waits for the end of the install (Kiboto builds it once)"; exit 0 ;; esac
  done
fi
exec $REAL "\$@"
WAIT
  chmod 755 "$T$TOOL"
  # the manual pages' index too: man-db/auto-update is false in the installer's answers, and a
  # base system that brought man-db along stops updating it now; late.sh indexes them once
  rm -f "$T/var/lib/man-db/auto-update"
  say "start-up files wait for the end of the install"
}

# the kernel versions in the new system, newest last
kernels() { chroot "$T" linux-version list | chroot "$T" linux-version sort; }
owner() { chroot "$T" dpkg-query -S "/boot/vmlinuz-$1" 2>/dev/null | sed -n '1s/:.*//p'; }

now() {
  # only inside Debian's installer: on a machine that runs, a kernel is never removed here
  command -v in-target >/dev/null 2>&1 || stop "this runs only inside Debian's installer."
  newest=$(kernels | tail -n 1)
  [ -n "$newest" ] || stop "the new system has no kernel."
  # One kernel: the image's own goes when the full-upgrade brought a newer one. Debian's kernel
  # package (linux-image-amd64) stays, and only when it names the newest kernel.
  keep=$(chroot "$T" dpkg-query -W -f='${Depends}' linux-image-amd64 2>/dev/null | sed 's/[ ,|(].*//')
  old=""
  if [ -n "$keep" ] && [ "$(owner "$newest")" = "$keep" ]; then
    for v in $(kernels); do
      [ "$v" = "$newest" ] && continue
      p=$(owner "$v")
      [ -n "$p" ] && [ "$p" != "$keep" ] && old="$old $p"
    done
  else
    say "kept every kernel: linux-image-amd64 does not name the newest one ($newest)"
  fi
  if [ -n "$old" ]; then
    say "one kernel ($newest): removing$old"
    # shellcheck disable=SC2086
    in-target apt-get -y -q purge $old || stop "the older kernel could not be removed ($old)."
  fi
  # what Debian's own last build (finish-install's 10update-initramfs) adds before it builds: the
  # drivers of the virtual graphics cards the installer ran on
  for m in bochs cirrus; do
    if lsmod 2>/dev/null | grep -qs "^$m "; then
      grep -qsx "$m" "$T/etc/initramfs-tools/modules" || echo "$m" >> "$T/etc/initramfs-tools/modules"
    fi
  done
  build=update-initramfs
  [ -e "$T$REAL" ] && build=$REAL
  for v in $(kernels); do
    rm -f "$T/boot/initrd.img-$v"
    in-target "$build" -c -k "$v" || stop "update-initramfs failed for $v."
    [ -s "$T/boot/initrd.img-$v" ] || stop "no start-up file was made for $v (/boot/initrd.img-$v)."
  done
  # the boot menu once more: it was written while the kernel had no start-up file yet
  in-target update-grub || stop "update-grub failed."
  grep -qs "initrd.img-$newest" "$T/boot/grub/grub.cfg" || stop "the boot menu does not load /boot/initrd.img-$newest."
  # the manual pages' index, once (see later)
  if [ -x "$T/usr/bin/mandb" ]; then
    echo "man-db man-db/auto-update boolean true" | chroot "$T" debconf-set-selections || true
    mkdir -p "$T/var/lib/man-db"
    : > "$T/var/lib/man-db/auto-update"
    in-target mandb -q || say "the manual pages' index is built by man-db's own daily run instead"
  fi
  say "start-up files built once, for $newest"
}

after() {
  rm -f "$I$MARK"
  [ -e "$T$REAL" ] || return 0
  if grep -qs "^$STAND_IN" "$T$TOOL"; then rm -f "$T$TOOL"; fi
  chroot "$T" dpkg-divert --quiet --local --rename --remove "$TOOL"
  # late.sh did not run (an install image whose late_command left it out): a kernel without its
  # start-up file would not start, so Debian's way, now
  made=""
  for v in $(kernels); do
    [ -s "$T/boot/initrd.img-$v" ] && continue
    in-target update-initramfs -c -k "$v" && made=1
  done
  [ -z "$made" ] || in-target update-grub
}

# The whole disks under a block device, one name a line: a part's disk, and whatever an encrypted, LVM or
# RAID device lies on. Fails when one of them cannot be told.
disks_under() {
  at=$(readlink -f "$SYS/class/block/$1") && [ -d "$at" ] || return 1
  if [ -e "$at/partition" ]; then
    at=${at%/*}
    disks_under "${at##*/}"
    return
  fi
  if [ -n "$(ls "$at/slaves" 2>/dev/null)" ]; then
    # (each in a shell of its own: "at" is one name for all)
    for lower in "$at"/slaves/*; do (disks_under "${lower##*/}") || return 1; done
    return 0
  fi
  [ -e "$at/device" ] || return 1  # not a disk: a loop device, memory
  echo "${at##*/}"
}

# The disk that holds the new system's /boot. With several (RAID, LVM or btrfs over more than one) the first
# by name, which is the one Debian's own "default" is when they are the machine's first disks.
boot_disk() {
  own="" root=""
  while read -r from place rest; do
    case $place in "$T/boot") own=$from ;; "$T") root=$from ;; esac
  done < "$MOUNTS"
  from=${own:-$root} name=""
  case $from in
    /dev/mapper/*)
      for dm in "$SYS"/class/block/dm-*; do
        if [ "$(cat "$dm/dm/name" 2>/dev/null)" = "${from#/dev/mapper/}" ]; then name=${dm##*/}; fi
      done ;;
    /dev/*) name=$(readlink -f "$from" || echo "$from") name=${name##*/} ;;
  esac
  [ -n "$name" ] || return 1
  # btrfs names one of its devices as the mounted one: all of them
  for one in "$SYS"/fs/btrfs/*/devices/"$name"; do
    if [ -e "$one" ]; then name=$(ls "${one%/*}"); fi
  done
  found=""
  for one in $name; do
    under=$(disks_under "$one") && [ -n "$under" ] || return 1
    found="$found $under"
  done
  # shellcheck disable=SC2086
  printf '%s\n' $found | LC_ALL=C sort | sed -n 1p
}

# Runs inside the installer's own questions (debconf): nothing may be printed but to its log
disk() {
  # a machine that starts by UEFI has no use for the answer (partman's mark: it installs for BIOS all the same)
  if [ -d "$SYS/firmware/efi" ] && [ ! -e "$I/var/lib/partman/ignore_uefi" ]; then return 0; fi
  set +u  # debconf's own part asks for variables that may not be set
  # shellcheck disable=SC1090
  . "$CONFMODULE"
  given=$I/run/kiboto-boot-disk  # what this step answered at an earlier try
  db_get grub-installer/bootdev || return 0
  case $RET in
    "" | default) ;;
    *) if [ ! -e "$given" ] || [ "$RET" != "$(cat "$given")" ]; then return 0; fi ;;  # somebody's own answer
  esac
  db_fset grub-installer/bootdev seen false  # until it is answered below: a failure from here on is a question
  mkdir -p "$I/run"
  if to=$(boot_disk) && [ -n "$to" ]; then
    to=/dev/$to
    db_set grub-installer/bootdev "$to"
    db_fset grub-installer/bootdev seen true
    logger -t kiboto "the boot loader goes to $to, which holds the new system's /boot" || true
  else
    # not known: Debian's installer asks, with its list of the disks
    to=""
    db_set grub-installer/bootdev ""
    db_fset grub-installer/bootdev seen false
    logger -t kiboto "which disk holds the new system's /boot is not known: the installer asks where the boot loader goes" || true
  fi
  printf '%s\n' "$to" > "$given"
}

case "${1:-}" in
  hooks) hooks ;;
  later) later ;;
  now) now ;;
  after) after ;;
  disk) disk ;;
  *) echo "usage: boot-files.sh hooks|later|now|after|disk" >&2; exit 2 ;;
esac
