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
#   own.sh lists ...  the partitioner's list of disks: only the lines of the chosen one and of what lies on it
#   own.sh late       the installer's end, before late.sh: the keyboard, for the start-up file
#   own.sh end        the installer's very end: says so, and waits for "restart" or "off"
#   own.sh mark ...   something the page shows
#   own.sh broken ... the same, for an end nobody can go on from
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
# The page says that it stopped; where there is no page any more, a few plain lines do
broken() { mark failed "$1"; [ ! -e "$D/alone" ] || lost; }

start() {
  on || return 0
  rm -rf "$D"
  mkdir -p "$SYSTEM"
  mkdir -m 700 "$D"
  : > "$D/marks"
  # "exec", and not redirections behind the function's name: for those the shell keeps the old output open
  # to put it back later, and the installer's step, which reads until its end, would wait for ever
  ( exec </dev/null >/dev/null 2>&1 3>&- 4>&- 5>&- 6>&-; keep ) &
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
  # A private tmpfs. Load only the reviewed payload from the installer, never from answers.
  cp -R "$I/usr/lib/kiboto/face" "$SYSTEM/tmp/face" || return 1
  ln -s /var/cache/kiboto/image-bundle/packaging "$SYSTEM/tmp/packaging" || return 1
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
  tty=$(screen "$CONSOLE")
  hello 0
  tries=0
  until open_system; do
    close_system
    tries=$((tries + 1))
    # the installer brings what this needs a while after its start, later from a slow stick. Once it has
    # checked the stick everything is there, and what fails then will go on failing
    if grep -q '^checked' "$D/marks" && [ "$tries" -lt 5000 ]; then tries=5000; fi
    if [ "$tries" -gt 5060 ]; then why; sorry; return; fi
    [ "$tries" -ge 5000 ] || hello "$tries"
    nap
  done
  say "the system on the stick is open: Kiboto's questions start"
  watch &
  how=picture
  [ -c "$I/dev/fb0" ] || how=text
  [ "$tty" = "tty$CONSOLE" ] || how=text
  from=$(stick)
  ends=0
  while [ "$ends" -lt 6 ]; do
    [ "$ends" -lt 3 ] || how=text
    # (in their folder: Debian's last step but one unmounts everything that nobody is in)
    # Console reads and writes descriptor 0. A separate read-only redirect cannot draw the first page.
    chroot "$SYSTEM" /usr/bin/env -i -C /tmp/own PATH=/usr/sbin:/usr/bin LC_ALL=C.UTF-8 HOME=/tmp/home TMPDIR=/tmp DATA_DIR=/tmp/home \
      python3 -I -c 'import sys
at = "/var/cache/kiboto/image-bundle"
sys.path[:0] = [at, at + "/site-packages"]
import backend
backend.__path__.insert(0, "/tmp/face")
from backend.os_installer.program import main
sys.exit(main())' /tmp/own "$from" "$how" 0<>"$I/dev/$tty" 1>&0 2>>"$D/log" || true
    ends=$((ends + 1))
    why
    say "Kiboto's questions ended and are started again ($ends)"
    sleep 1
  done
  sorry
}

# Where a page goes: the console with this number, or the serial line of a machine without a screen
screen() {
  line=$(word kiboto/screen)
  case $line in ttyS[0-9] | ttyS[0-9][0-9] | ttyAMA[0-9]) echo "$line" ;; *) echo "tty$1" ;; esac
}

# From the first moment, while the installer still loads what opening the system takes: a minute from a slow
# stick. Debian's own pages lie behind, with what they are at and any question of theirs
hello() {
  case $1 in
    0) printf '\r\n  Kiboto is getting ready. This can take a minute or two.\r\n\r\n  ' > "$I/dev/$tty" || true
      [ "$tty" != "tty$CONSOLE" ] || chvt "$CONSOLE" 2>/dev/null || true ;;
    400) printf '\r\n\r\n  Alt+F1 shows what the installer is doing, Alt+F%s leads back here.\r\n  ' "$CONSOLE" > "$I/dev/$tty" || true ;;
    *) [ $(($1 % 10)) != 0 ] || printf . > "$I/dev/$tty" || true ;;
  esac
}

# Why it ended, for the installer's log: only what can't hold anything that was typed, so an error by its
# kind and its places in the program, without its words
why() {
  sed -n -E -e 's/^  File "([^"]*)", line ([0-9]+), in .*/\1:\2/p' -e 's/^([A-Za-z_.]*(Error|Exception|Interrupt))(:.*)?$/\1/p' \
    -e '/^(kiboto|mount|chroot|env|python3): /p' "$D/log" | tail -n 8 | while read -r row; do say "its log: $row"; done
}

# Nothing more can be shown: the installer's steps wait, no disk is written to without an answer. What was
# allowed before goes on, and the machine then restarts without being asked
sorry() {
  say "Kiboto's questions can't be shown"
  : > "$D/alone"
  lost
}
lost() {
  tty=$(screen $((CONSOLE + 1)))
  if ! grep -q '^written' "$D/marks"; then
    printf '\r\n  Kiboto'"'"'s own questions can'"'"'t be shown on this machine.\r\n\r\n  Restart it and choose "Install Kiboto" in the start menu.\r\n'
  elif grep -q '^failed' "$D/marks"; then
    printf '\r\n  The installation stopped. The chosen disk is erased already.\r\n\r\n  Start from the stick again and choose "Install Kiboto" in the start menu.\r\n'
  else
    printf '\r\n  Kiboto'"'"'s page can'"'"'t be shown any more. The installer goes on without it\r\n  and restarts the machine when it is done.\r\n\r\n  Alt+F1 shows what it is doing.\r\n'
  fi > "$I/dev/$tty" || true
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
    if [ "$bad" -gt "$failed" ]; then failed=$bad; broken installer; fi
    have=$(cat "$log" "$D/marks" 2>/dev/null | wc -c)
    # Once the answers are sent, a hidden prompt can stall the installer even before it takes them.
    # Keep waiting without a time limit only when our own pages need an answer.
    if [ ! -e "$D/used" ] && [ ! -e "$D/said" ] && [ ! -e "$D/answers" ]; then
      quiet=0
    elif grep -q '^checked 14$' "$D/marks" 2>/dev/null && ! whole accept go; then
      quiet=0
    elif [ -e "$D/number" ] && ! whole yes "$(cat "$D/number")"; then
      quiet=0
    elif [ "$have" = "$had" ]; then
      quiet=$((quiet + 1))
    else
      had=$have quiet=0
    fi
    if [ "$quiet" = "${KIBOTO_QUIET:-600}" ]; then say "nothing has gone on for a long time"; broken installer; fi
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
    broken installer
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
    broken installer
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
  # netcfg/dhcp_options is only a fallback for failed DHCP. Apt checks the answer
  # itself, even when DHCP succeeded. Leave it set only if no route was obtained.
  if [ -r "$I/proc/net/route" ] && awk '$2 == "00000000" { found=1 } END { exit !found }' "$I/proc/net/route"; then
    answer netcfg/dhcp_options ""
  fi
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
  if ! udevadm control --reload 2>/dev/null; then
    say "disk protection could not be loaded"
    broken installer
    forever
  fi
  modprobe dm-mod 2>/dev/null || true
  : > "$I/var/lib/partman/md"
  : > "$I/var/lib/partman/lvm"
  # its letter stays this disk's, also when the program ends
  if [ -s "$D/holder" ]; then kill "$(cat "$D/holder")" 2>/dev/null || true; fi
  ( exec 9< "$disk" 3>&- 4>&- 5>&- 6>&- </dev/null >/dev/null 2>&1; forever ) &
  echo $! > "$D/holder"
  list=$I/bin/parted_devices
  if [ -x "$list" ] && [ ! -e "$list.debian" ]; then mv "$list" "$list.debian"; fi
  printf '#!/bin/sh\n# Kiboto: only the disk that was chosen, and what lies on it\n%s.debian "$@" | sh %s lists %s\n' "$list" "$0" "$disk" > "$list"
  chmod 755 "$list"
}

# The disks under a device of the kernel, by its name there: through partitions, encryption and volumes
under() (
  at=$(readlink -f "$I/sys/class/block/$1") && [ -d "$at" ] || return 1
  if [ -e "$at/partition" ]; then
    at=${at%/*}
    under "${at##*/}"
    return
  fi
  if [ -n "$(ls "$at/slaves" 2>/dev/null)" ]; then
    for lower in "$at"/slaves/*; do under "${lower##*/}" || return 1; done
    return 0
  fi
  [ -e "$at/device" ] || return 1  # not a disk
  echo "${at##*/}"
)
# Whether a device the partitioner names is this disk, or lies on it and on no other. In doubt it does not
lies_on() (
  [ "$1" != "$2" ] || return 0
  case $1 in /dev/mapper/?*) ;; *) return 1 ;; esac
  name=""
  for dm in "$I"/sys/class/block/dm-*; do
    if [ "$(cat "$dm/dm/name" 2>/dev/null)" = "${1#/dev/mapper/}" ]; then name=${dm##*/}; fi
  done
  [ -n "$name" ] && disks=$(under "$name") && [ -n "$disks" ] || return 1
  for one in $disks; do [ "/dev/$one" = "$2" ] || return 1; done
)
# Encryption and volumes make devices of their own, and the partitioner lists everything anew after that: it
# forgets what is not in its list, and with it where the system goes
lists() {
  tab=$(printf '\t')
  while IFS= read -r row; do
    if lies_on "${row%%"$tab"*}" "$1"; then printf '%s\n' "$row"; fi
  done
}

shut() {  # by udev: a disk that was not there when the question was answered
  case ${1:-} in "" | *[!a-z0-9]*) return 1 ;; esac
  [ -e "$D/used" ] || return 0
  [ "/dev/$1" != "$(stick)" ] || return 0
  at="$I/sys/class/block/$1"
  seq=$(cat "$at/diskseq" 2>/dev/null) || seq=""
  ro=$(cat "$at/ro" 2>/dev/null) || ro=""
  [ "$ro" != 1 ] || return 0  # by itself, or closed and noted already
  chroot "$SYSTEM" /usr/sbin/blockdev --setro "/dev/$1" || return 1
  say "$1 appeared after the question: it is read-only"
  # Only undo a change on a disk known to have been writable. A reused letter is not proof of identity.
  case $seq in "" | 0 | *[!0-9]*) return 0 ;; esac
  if [ "$ro" = 0 ] && [ "$(cat "$at/diskseq" 2>/dev/null)" = "$seq" ]; then
    echo "/dev/$1:$seq" >> "$D/shut-later"
  fi
}

# Before every write of the partitioner. The question names the disk that the partitioner was given; there is
# an answer only when that is the one chosen on the page, and the program found it as it was shown. "no" is
# for "look at the disks again": partitioning begins at its start.
guard() {
  [ -e "$D/used" ] || { say "refused: the partitioner wants to write without an answer"; forever; }
  # what the partitioner itself says it works on: the chosen disk and, with encryption, what lies on it
  used=$(cat "$D/used") own="" wrong=""
  for one in "$I"/var/lib/partman/devices/*/device; do
    [ -e "$one" ] || continue
    dev=$(cat "$one")
    if [ "$dev" = "${used%% *}" ]; then own=$dev; elif ! lies_on "$dev" "${used%% *}"; then wrong=${dev:-one without a name}; fi
  done
  if [ -n "$wrong" ] || [ -z "$own" ]; then
    say "refused: the partitioner has another disk than the chosen one: ${wrong:-none}"
    broken installer
    forever
  fi
  n=$(cat "$D/number" 2>/dev/null) || n=0
  n=$((n + 1))
  echo "$n" > "$D/number"
  printf '%s %s\n' "$n" "$(cat "$D/used")" > "$D/.ask.new"
  mv "$D/.ask.new" "$D/ask"
  while :; do
    if whole yes "$n"; then mark written; say "the disk is as it was shown"; return 0; fi
    if [ -e "$D/alone" ]; then broken installer; forever; fi  # nobody is left to answer
    if whole no "$n"; then
      if grep -q '^written' "$D/marks"; then broken installer; forever; fi  # too late to begin anew
      rm -f "$I/etc/udev/rules.d/01-kiboto-own.rules"  # disks that come now are not closed any more
      udevadm control --reload 2>/dev/null || true
      holder=$(cat "$D/holder" 2>/dev/null) || holder=""
      case $holder in "" | *[!0-9]*) ;; *) kill "$holder" 2>/dev/null || true ;; esac
      rm -f "$D/holder" "$D/used"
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
      have=$(df -Pk "$T" 2>/dev/null | awk 'NR > 1 && NF >= 4 { v = $(NF - 3) } END { print v + 0 }')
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
  broken damaged
  forever
}

late() {
  on || return 0
  # as Debian's keyboard step writes it; the start-up file is built after this and asks for the passphrase
  # with it. With other keys the passphrase could not be typed, so without them it does not go on
  if ! { layout=$(cat "$D/keyboard") && [ -n "$layout" ] &&
    printf 'XKBMODEL="pc105"\nXKBLAYOUT="%s"\nXKBVARIANT=""\nXKBOPTIONS=""\n\nBACKSPACE="guess"\n' "$layout" > "$T/etc/default/keyboard"; }; then
    say "the keyboard could not be set"
    broken installer
    forever
  fi
}

end() {
  on || return 0
  debconf
  : > "$D/ending"
  mark restart
  mark done
  until whole end restart || whole end off || [ -e "$D/alone" ]; do nap; done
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
  lists) lists "$@" ;;
  copying) copying ;;
  copied) copied ;;
  damaged) damaged ;;
  late) late ;;
  end) end ;;
  mark) if on; then mark "$@"; fi ;;
  broken) if on; then broken "$@"; fi ;;
  *) echo "usage: own.sh on|start|partman|checked|answers|guard|shut|lists|copying|copied|damaged|late|end|mark|broken" >&2; exit 2 ;;
esac
