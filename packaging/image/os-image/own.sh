#!/bin/sh
# Kiboto's own questions inside Debian's installer (docs/adr/0027-fast-os-install.md, "Kiboto's own
# questions, as a Preview"). Only the start menu's Preview entry uses them (kiboto/face=own on the kernel's
# line); with every other entry each step here ends at once and Debian's installer asks as before.
#
# The questions are a program in the finished system on the stick (backend/os_installer), which "start"
# opens read-only. This script stands between it and Debian's partitioner, and the two talk through files in
# one folder in memory (backend/os_installer/handover.py says which). Every step here waits until its file is
# whole. A program that ends early therefore leaves the installer waiting, never going on with half an answer.
#
#   own.sh start      the installer's start: opens the system and keeps the program running
#   own.sh partman    in the place of Debian's partitioner: runs it, and again from its start when asked to
#   own.sh checked    partitioning, first: how the check of the stick ended (os-image.sh before)
#   own.sh answers    partitioning, next: waits for the answers and gives them to Debian's installer
#   own.sh guard      before every write of the partitioner: the program looks at the disk once more
#   own.sh late       the installer's end, before late.sh: the keyboard, for the start-up file
#   own.sh end        the installer's very end: says so, and waits for "restart" or "off"
#   own.sh mark ...   something the page shows
set -eu
I=${KIBOTO_INSTALLER_ROOT:-}  # the installer's own root ("" = /); tests point it elsewhere
T=${KIBOTO_TARGET:-/target}
MEDIUM=${KIBOTO_MEDIUM:-/cdrom}
D=$I/var/lib/kiboto-own         # the folder both sides see
SYSTEM=$I/var/lib/kiboto-face   # the system on the stick, opened
STEPS=$I/usr/lib/kiboto/os-image.sh
CONSOLE=8

say() { logger -t kiboto "$*" 2>/dev/null || true; }
nap() { sleep 0.3 2>/dev/null || sleep 1; }
word() { tr ' ' '\n' < "$I/proc/cmdline" | sed -n "s|^$1=||p" | head -n 1; }
on() { [ "$(word kiboto/face)" = own ]; }
mark() { printf '%s\n' "$*" >> "$D/marks"; }
# only this script and the program write in the folder; a line that is not whole counts as not there
whole() { [ -f "$D/$1" ] && [ "$(tail -n 1 "$D/$1" 2>/dev/null)" = "${2:-}" ]; }
forever() { while :; do sleep 60; done; }

start() {
  on || return 0
  rm -rf "$D"
  mkdir -p "$SYSTEM"
  mkdir -m 700 "$D"
  : > "$D/marks"
  keep </dev/null >/dev/null 2>&1 3>&- 4>&- 5>&- 6>&- &
}

# The disk this install comes from, as a whole: sdb for sdb1
stick() {
  dev=$(awk -v at="$MEDIUM" '$2 == at { print $1; exit }' "$I/proc/mounts")
  name=$(basename "$(readlink -f "$dev" 2>/dev/null || echo "$dev")")
  up=$(readlink -f "$I/sys/class/block/$name/.." 2>/dev/null) || up=""
  if [ -f "$I/sys/class/block/$name/partition" ] && [ -n "$up" ]; then name=$(basename "$up"); fi
  printf '/dev/%s\n' "$name"
}

open_system() {
  [ -f "$MEDIUM/live/filesystem.squashfs" ] || return 1
  # the installer brings these in one of its first steps; until then this fails and is tried again
  modprobe -a loop squashfs 2>/dev/null || return 1
  mount -t squashfs -o ro,loop "$MEDIUM/live/filesystem.squashfs" "$SYSTEM" || return 1
  mount -t tmpfs -o size=32m,mode=755 tmpfs "$SYSTEM/tmp" || return 1
  mkdir "$SYSTEM/tmp/own" "$SYSTEM/tmp/home" || return 1
  mount --bind "$D" "$SYSTEM/tmp/own" || return 1
  mount --bind /dev "$SYSTEM/dev" || return 1
  mount --bind /sys "$SYSTEM/sys" || return 1
  mount -t proc proc "$SYSTEM/proc" || return 1
  mkdir -p "$SYSTEM/run" && mount --bind /run "$SYSTEM/run" || return 1  # what udev knows of the disks
}
close_system() {
  for at in run proc sys dev tmp/own tmp ""; do umount "$SYSTEM/$at" 2>/dev/null || true; done
}

# The program, for as long as the installer runs. When it ends it is started again, and finds out from the
# folder how far things were; what was typed is asked again. As text when the picture does not work out.
keep() {
  exec 2>>"$D/log"
  tries=0
  until open_system; do
    close_system
    tries=$((tries + 1))
    if [ "$tries" -gt 600 ]; then sorry; return; fi
    nap
  done
  watch &
  how=picture
  [ -c "$I/dev/fb0" ] || how=text
  tty=tty$CONSOLE
  line=$(word kiboto/screen)  # a serial line, for a machine without a screen
  case $line in ttyS[0-9] | ttyS[0-9][0-9] | ttyAMA[0-9]) tty=$line how=text ;; esac
  from=$(stick)
  ends=0
  while [ "$ends" -lt 6 ]; do
    [ "$ends" -lt 3 ] || how=text
    chroot "$SYSTEM" /usr/bin/env -i PATH=/usr/sbin:/usr/bin LC_ALL=C.UTF-8 HOME=/tmp/home TMPDIR=/tmp DATA_DIR=/tmp/home \
      python3 -I -c 'import sys
at = "/var/cache/kiboto/image-bundle"
sys.path[:0] = [at, at + "/site-packages"]
from backend.os_installer.program import main
sys.exit(main())' /tmp/own "$from" "$how" <"/dev/$tty" >"/dev/$tty" 2>>"$D/log" || true
    ends=$((ends + 1))
    say "Kiboto's questions ended and are started again ($ends)"
    sleep 1
  done
  sorry
}

# Nothing more can be shown: the installer's steps wait, no disk is written to without an answer
sorry() {
  say "Kiboto's questions can't be shown"
  tty=tty$((CONSOLE + 1))
  line=$(word kiboto/screen)
  case $line in ttyS[0-9] | ttyS[0-9][0-9] | ttyAMA[0-9]) tty=$line ;; esac
  printf '\r\n  Kiboto'"'"'s own questions can'"'"'t be shown on this machine.\r\n\r\n  Restart it and choose "Install Kiboto" in the start menu.\r\n' > "/dev/$tty"
  chroot "$SYSTEM" /usr/bin/chvt $((CONSOLE + 1)) 2>/dev/null || chvt $((CONSOLE + 1)) 2>/dev/null || true
}

# What Debian's installer writes to its log, for the page: which step it is at, and that one failed. And
# "Switch off", which works at any time before the installer's last step. Debian shows its own questions and
# errors where nobody looks now: when nothing at all goes on for ten minutes the page says that it is stuck.
# Not while it waits for a person: before the answers, and while the program has not said yes to a write.
watch() {
  log=$I/var/log/syslog
  seen="" failed=0 had="" quiet=0
  while [ ! -e "$D/ending" ]; do
    if [ -f "$D/end" ]; then
      say "switched off, as chosen"
      sync
      poweroff || poweroff -f
      return
    fi
    at=$(sed -n "s/.*main-menu\[[0-9]*\]: INFO: Menu item '\([a-z-]*\)' selected.*/\1/p" "$log" 2>/dev/null | tail -n 1)
    if [ "$at" != "$seen" ]; then
      seen=$at
      case $at in
        apt-setup-udeb | apt-mirror-setup) mark start; mark share 50 ;;
        pkgsel) mark start; mark share 150 ;;
        grub-installer) mark start; mark share 400 ;;
        finish-install) mark start; mark share 500 ;;
      esac
    fi
    bad=$(grep -c "main-menu\[[0-9]*\]: WARNING \*\*: Menu item '[a-z-]*' failed" "$log" 2>/dev/null) || bad=0
    if [ "$bad" -gt "$failed" ]; then failed=$bad; mark failed installer; fi
    have=$(cat "$log" "$D/marks" 2>/dev/null | wc -c)
    if [ ! -e "$D/used" ] || { [ -e "$D/number" ] && ! whole yes "$(cat "$D/number")"; }; then quiet=0; fi
    if [ "$have" = "$had" ]; then quiet=$((quiet + 1)); else had=$have quiet=0; fi
    if [ "$quiet" = "${KIBOTO_QUIET:-600}" ]; then say "nothing has gone on for a long time"; mark failed installer; fi
    sleep 1
  done
}

checked() {
  while :; do
    rc=0
    sh "$STEPS" before || rc=$?
    case $rc in
      0) mark checked ok; return 0 ;;
      14)
        rm -f "$D/accept"
        mark checked 14
        until whole accept go; do nap; done
        if sh "$STEPS" accept; then mark checked ok; return 0; fi
        mark checked 13; forever ;;
      11 | 12) mark checked "$rc"; forever ;;
      *) mark checked 13; forever ;;
    esac
  done
}

# Debian's own way to answer its questions ahead (preseeding), by its shell library: what is set goes to
# debconf over an open file, never into a command's arguments.
debconf() {
  set +u  # Debian's library reads variables that may not be set
  . "$I/usr/share/debconf/confmodule"
}
answer() {
  db_set "$1" "$2" || { db_register debian-installer/dummy "$1"; db_set "$1" "$2"; }
  db_fset "$1" seen true || true
}
# One that is a secret: only to a question that Debian has. One made up for it would be kept as plain text
secret() {
  if ! db_set "$1" "$2"; then
    say "Debian's installer has no question $1: nothing is written"
    mark failed installer
    forever
  fi
  db_fset "$1" seen true || true
}

# One line for each answer, each exactly once, and "whole yes" as the last. Anything else is no answer
take() {
  language="" keyboard="" name="" disk="" serial="" encrypt="" root="" passphrase="" got=""
  while IFS= read -r line; do
    key=${line%% *} value=${line#* }
    case $key in
      language) language=$value ;; keyboard) keyboard=$value ;; name) name=$value ;; disk) disk=$value ;;
      serial) serial=$value ;; encrypt) encrypt=$value ;; root) root=$value ;; passphrase) passphrase=$value ;;
      whole) ;;
      *) return 1 ;;
    esac
    got="$got $key"
  done < "$D/answers"
  [ "$got" = " language keyboard name disk serial encrypt root passphrase whole" ] || return 1
  case $disk in /dev/*) ;; *) return 1 ;; esac
  case ${disk#/dev/} in "" | *[!a-z0-9]*) return 1 ;; esac
  [ -b "$disk" ] || [ -n "$I" ] || return 1
  case $name in "" | *[!a-z0-9-]*) return 1 ;; esac
  case $keyboard in "" | *[!a-z]*) return 1 ;; esac
  case $root in '$y$'*) ;; *) return 1 ;; esac
  case $encrypt in yes) [ -n "$passphrase" ] || return 1 ;; no) [ -z "$passphrase" ] || return 1 ;; *) return 1 ;; esac
  [ -n "$serial" ]
}

# Debian's partitioner, which its own step starts by its name: this is found first. It partitions by itself
# only once, and with encryption the first write is deep inside of that. So "look at the disks again" does not
# go on in it: it is ended while it waits for the guard, when nothing was written and it asks nothing, what
# it knew of the disks goes with it, and it starts anew. For every other entry it is run as it is.
partitioner() {
  real=$I/usr/bin/partman
  on || exec "$real" "$@"
  echo $$ > "$D/partman"
  while :; do
    rm -f "$D/again"
    rc=0
    "$real" "$@" || rc=$?
    [ -e "$D/again" ] || return "$rc"
    if [ -s "$I/var/run/parted_server.pid" ]; then kill -9 "$(cat "$I/var/run/parted_server.pid")" 2>/dev/null || true; fi
    rm -f "$I/var/run/parted_server.pid"
    for old in "$I"/var/lib/partman/*; do
      case ${old##*/} in loaded-extra) ;; *) rm -rf "$old" ;; esac
    done
    say "partitioning begins anew"
  done
}

# Ends everything between this step and the one above, from the top, so that none goes on without the other
begin_anew() {
  top=$(cat "$D/partman" 2>/dev/null) || top=""
  at=$PPID all=""
  while [ -n "$at" ] && [ "$at" != "$top" ] && [ "$at" -gt 1 ]; do
    all="$at $all"
    at=$(sed -n 's/^PPid:[^0-9]*//p' "$I/proc/$at/status" 2>/dev/null) || at=""
  done
  if [ -z "$top" ] || [ "$at" != "$top" ]; then
    say "the partitioner can't begin anew: it stays stopped"
    mark failed installer
    forever
  fi
  : > "$D/again"
  # shellcheck disable=SC2086
  kill -9 $all
}

answers() {
  # partman begins again after it has set up encryption: everything is answered then
  if [ -e "$D/used" ]; then return 0; fi
  debconf
  while :; do
    until whole answers "whole yes"; do nap; done
    if take; then break; fi
    say "the answers are not whole: they are not used"
    rm -f "$D/answers"
  done
  rm -f "$D/answers"
  only_this
  answer partman-auto/disk "$disk"
  if [ "$encrypt" = yes ]; then
    answer partman-auto/method crypto
    answer partman-auto/init_automatically_partition some_device_crypto
    secret partman-crypto/passphrase "$passphrase"
    secret partman-crypto/passphrase-again "$passphrase"
  else
    answer partman-auto/method regular
    answer partman-auto/init_automatically_partition some_device
  fi
  # Debian's own questions about the same: they lose their answers once they were asked
  for yes in partman/confirm partman/confirm_nooverwrite partman-lvm/confirm partman-lvm/confirm_nooverwrite; do answer "$yes" true; done
  answer partman/choose_partition finish
  answer partman-auto-lvm/guided_size max
  answer grub-installer/bootdev "$disk"  # a machine that starts by BIOS would else get it on its first disk
  secret passwd/root-password-crypted "$root"
  root="" passphrase=""
  answer netcfg/get_hostname "$name"
  answer netcfg/hostname "$name"
  printf '%s\n' "$name" > "$I/etc/hostname"
  hostname "$name" 2>/dev/null || true
  if [ -f "$I/etc/hosts" ]; then
    hosts=$(sed "s/^\(127\.0\.1\.1[[:space:]]*\).*/\1$name/" "$I/etc/hosts")
    printf '%s\n' "$hosts" > "$I/etc/hosts"
  fi
  printf '%s\n' "$keyboard" > "$D/keyboard"
  printf '%s %s\n' "$disk" "$serial" > "$D/used"
  mark disk
  say "the questions are answered: the system goes on $disk"
}

# The other disks stay out of it. They are switched to read-only already (backend/os_installer/disks.py);
# this keeps them so when one is taken out and put back in or a new one appears, keeps the partitioner from
# listing them, and leaves RAID arrays and volume groups on them stopped.
only_this() {
  mkdir -p "$I/etc/udev/rules.d" "$I/var/lib/partman"
  own=${disk#/dev/}
  printf 'ACTION=="add|change", SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", KERNEL=="sd*|vd*|nvme*|mmcblk*|xvd*", KERNEL!="%s", RUN+="/bin/sh /usr/lib/kiboto/own.sh shut %%k"\n' \
    "$own" > "$I/etc/udev/rules.d/01-kiboto-own.rules"
  udevadm control --reload 2>/dev/null || true
  modprobe dm-mod 2>/dev/null || true
  : > "$I/var/lib/partman/md"
  : > "$I/var/lib/partman/lvm"
  # its letter stays this disk's, also when the program ends
  if [ -s "$D/holder" ]; then kill "$(cat "$D/holder")" 2>/dev/null || true; fi
  ( exec 9< "$disk" 3>&- 4>&- 5>&- 6>&- </dev/null >/dev/null 2>&1; forever ) &
  echo $! > "$D/holder"
  list=$I/bin/parted_devices
  if [ -x "$list" ] && [ ! -e "$list.debian" ]; then mv "$list" "$list.debian"; fi
  printf '#!/bin/sh\n# Kiboto: only the disk that was chosen\n%s.debian "$@" | awk -v own="%s" -F "\\t" '"'"'$1 == own'"'"'\n' "$list" "$disk" > "$list"
  chmod 755 "$list"
}

shut() {  # by udev: a disk that was not there when the question was answered
  case ${1:-} in "" | *[!a-z0-9]*) return 1 ;; esac
  [ "/dev/$1" != "$(stick)" ] || return 0
  echo "/dev/$1" >> "$D/shut-later"  # known before it is done, as with the others: the program opens them again
  chroot "$SYSTEM" /usr/sbin/blockdev --setro "/dev/$1" && say "$1 appeared after the question: it is read-only"
}

# Before every write of the partitioner. The question names the disk that the partitioner was given; there is
# an answer only when that is the one chosen on the page, and the program found it as it was shown. "no" is
# for "look at the disks again": partitioning begins at its start.
guard() {
  [ -e "$D/used" ] || { say "refused: the partitioner wants to write without an answer"; forever; }
  # what the partitioner itself says it works on: the chosen disk and, with encryption, what lies on it
  used=$(cat "$D/used")
  for one in "$I"/var/lib/partman/devices/*/device; do
    [ -e "$one" ] || continue
    dev=$(cat "$one")
    case $dev in
      "${used%% *}" | /dev/mapper/*) ;;
      *)
        say "refused: the partitioner has another disk than the chosen one: $dev"
        mark failed installer
        forever ;;
    esac
  done
  n=$(cat "$D/number" 2>/dev/null) || n=0
  n=$((n + 1))
  echo "$n" > "$D/number"
  printf '%s %s\n' "$n" "$(cat "$D/used")" > "$D/.ask.new"
  mv "$D/.ask.new" "$D/ask"
  while :; do
    if whole yes "$n"; then mark written; say "the disk is as it was shown"; return 0; fi
    if whole no "$n"; then
      rm -f "$D/used" "$I/etc/udev/rules.d/01-kiboto-own.rules"  # disks that come now are not closed any more
      udevadm control --reload 2>/dev/null || true
      say "stopped before anything was written, as chosen"
      begin_anew
      return 1
    fi
    nap
  done
}

# Debian's live-installer copies the system: how far it is, from what is on the disk
copying() {
  on || return 0
  mark copy
  all=$(cat "$I/usr/lib/kiboto/filesystem.kb" 2>/dev/null) || all=""
  case $all in "" | *[!0-9]* | 0) return 0 ;; esac
  : > "$D/copying"
  (
    told=""
    while [ -e "$D/copying" ]; do
      have=$(df -k "$T" 2>/dev/null | awk 'NR > 1 { v = $(NF - 3) } END { print v + 0 }')
      share=$((have * 1000 / all))
      [ "$share" -le 990 ] || share=990
      if [ "$share" != "$told" ]; then told=$share; mark share "$share"; fi
      sleep 2
    done
  ) </dev/null >/dev/null 2>&1 3>&- 4>&- 5>&- 6>&- &
}
copied() {
  on || return 0
  rm -f "$D/copying"
  mark start
}
damaged() {  # the copy is not whole: the page says so, and this step waits for "off"
  on || return 1
  rm -f "$D/copying"
  mark failed damaged
  forever
}

late() {
  on || return 0
  layout=$(cat "$D/keyboard")
  # as Debian's keyboard step writes it; the start-up file is built after this and asks for the passphrase
  # with it
  printf 'XKBMODEL="pc105"\nXKBLAYOUT="%s"\nXKBVARIANT=""\nXKBOPTIONS=""\n\nBACKSPACE="guess"\n' "$layout" > "$T/etc/default/keyboard"
}

end() {
  on || return 0
  debconf
  : > "$D/ending"
  mark restart
  mark done
  until whole end restart || whole end off; do nap; done
  if whole end off; then answer debian-installer/exit/poweroff true; fi
}

step=${1:-}
[ $# = 0 ] || shift
case $step in
  on) on ;;
  partman) partitioner "$@" ;;
  start) start ;;
  watch) watch ;;
  checked) checked ;;
  answers) if on; then answers; fi ;;
  guard) if on; then guard; fi ;;
  shut) shut "$@" ;;
  copying) copying ;;
  copied) copied ;;
  damaged) damaged ;;
  late) late ;;
  end) end ;;
  mark) if on; then mark "$@"; fi ;;
  *) echo "usage: own.sh on|start|partman|checked|answers|guard|shut|copying|copied|damaged|late|end|mark" >&2; exit 2 ;;
esac
