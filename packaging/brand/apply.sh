#!/bin/sh
# apply.sh <brand folder> [files]: puts Kiboto's start-up look in place on a machine installed from Kiboto's
# install image: the boot menu's theme and the name "Kiboto OS" on its entry, the splash (where
# Plymouth is installed), and the console's font. Run as root by the install image (late.sh, inside
# the new system) and by Kiboto at its starts (boot_look.py) with the running release's folder; only
# what differs is written, and update-grub / update-initramfs run only when something changed.
# Ends with an error when one of those two failed or a file could not be written; the machine then
# starts as it did before.
# "files" is for a system that is being built and has no disk of its own (scripts/os_image_root.sh, the
# image-based install image): the files are put in place, and the boot menu and the start-up file are
# left noted as still to be written. The same script without "files" writes both on the machine, at the
# installer's end. A file that cannot be written is an error with "files" too.
set -eu
B=$1
case ${2:-} in '' | files) ;; *) echo "usage: apply.sh <brand folder> [files]" >&2; exit 2 ;; esac
grub=0 initramfs=0 console=0 failed=0
# What is still to be written again, kept on the disk until it is: after a power cut or a failure
# (a full /boot) the files here are the new ones already, and only this says that the start-up file
# is not. Until then the machine starts with the ones it had: update-initramfs puts its new file in
# place only once it is whole. update-grub (Debian's grub-mkconfig) checks its new menu and then writes it
# over the old one, so the menu is only safe on the disk after the `flush` right behind it.
todo=/var/lib/kiboto-brand/todo
mkdir -p "$todo"
[ -e "$todo/grub" ] && grub=1
[ -e "$todo/initramfs" ] && initramfs=1
put() {  # put <source> <destination> <mode> [grub|initramfs]: true when the destination was written
  # (written beside it first, under a name grub-mkconfig skips: it runs every other file in /etc/grub.d)
  if [ -f "$2" ] && cmp -s "$1" "$2"; then return 1; fi
  [ -z "${4:-}" ] || later "$4"
  if mkdir -p "$(dirname "$2")" && cp "$1" "$2.dpkg-kiboto" && chmod "$3" "$2.dpkg-kiboto" && mv -f "$2.dpkg-kiboto" "$2"; then return 0; fi
  echo "$2 could not be written" >&2  # a full disk: said at the end, so that it is tried again
  rm -f "$2.dpkg-kiboto"
  failed=1
  return 1
}
room() {  # room <kB>: that much, and 4 MB for the menu file, is free on /boot. grub-mkconfig writes over
  # the menu in place: on a full disk it would be cut short. (No number from df: not known to be full)
  free=$(df -Pk /boot 2>/dev/null | awk 'NR == 2 { print $4 }') || free=''
  case $free in '' | *[!0-9]*) return 0 ;; esac
  [ "$free" -lt $(($1 + 4096)) ] || return 0
  echo "too little room on /boot ($free kB): the start-up look stays the one it was" >&2
  return 1
}
later() {  # noted on the disk before the first of its files changes
  [ -e "$todo/$1" ] && return 0
  : > "$todo/$1"
  sync "$todo/$1" "$todo" 2>/dev/null || true
}
only() {  # only <folder of ours> <folder in place>: files of an earlier look go
  [ -d "$2" ] || return 0
  for f in "$2"/*; do
    [ -f "$f" ] && [ ! -e "$1/$(basename "$f")" ] && rm -f "$f"
  done
  return 0
}

mine=/usr/lib/kiboto/grub
# A script of Debian's boot menu that an earlier version of this step moved away, and was then cut off
for f in 10_linux 30_uefi-firmware; do
  [ -s "/etc/grub.d/$f" ] || [ ! -s "$mine/$f.debian" ] || ln -f "$mine/$f.debian" "/etc/grub.d/$f" 2>/dev/null || true
done
room "$(du -sk "$B/grub" | cut -f1)" || exit 1  # before anything changes

# The boot menu: the theme with its pictures, five seconds, splash and console colours on the kernel
# line. (Each styled box is nine pictures, and GRUB needs all nine; the pictures of what only this
# machine knows, its version and its newest copy, are Kiboto's own: boot_pictures.py)
themes=/boot/grub/themes/kiboto
for f in "$B"/grub/*.png "$B"/grub/icons/*.png "$B"/grub/theme.txt "$B"/grub/pictures.txt; do
  put "$f" "$themes/${f#"$B"/grub/}" 644 grub && grub=1
done
put "$B/grub/kiboto-look.cfg" /etc/default/grub.d/91-kiboto-look.cfg 644 grub && grub=1
# an empty text screen on BIOS machines; the ground from the menu to the splash, and no menu at the
# very first start; pictures or plain titles
for f in 00_a_kiboto 06_kiboto 99_kiboto; do
  put "$B/grub/$f" "/etc/grub.d/$f" 755 grub && grub=1
done
# "More": every other kernel, recovery mode and the saved copies, in one menu of their own
put "$B/grub/more" "$mine/more" 755 grub && grub=1

debians() { [ -s "$1" ] && ! grep -q kiboto "$1"; }
aside() {  # aside <script of Debian's boot menu>: kept beside Kiboto's, with dpkg-divert, so a grub update
  # writes Debian's new copy there, never over Kiboto's; its place is in $debian (empty: leave it alone).
  # Its place in /etc/grub.d is never empty: without 10_linux a menu is written that has no Linux in it.
  # So Debian's is copied, not moved, and stays there until Kiboto's takes its place in one step
  script=/etc/grub.d/$1 debian=$mine/$1.debian
  place=$(dpkg-divert --truename "$script")
  if debians "$script" && { [ "$place" != "$debian" ] || [ ! -s "$debian" ]; }; then
    put "$script" "$debian" 755 grub || cmp -s "$script" "$debian" || { debian=''; return 0; }
    sync "$debian" "$mine" 2>/dev/null || true
  fi
  [ -s "$debian" ] || { debian=''; return 0; }
  [ "$place" != "$debian" ] || return 0
  later grub
  dpkg-divert --local --no-rename --divert "$debian" --add "$script" >/dev/null && return 0
  echo "$script could not be diverted" >&2
  failed=1 debian=''
}

# The entry's name: Debian's /etc/grub.d/10_linux with "Debian GNU/Linux" named "Kiboto OS" in
# each branch that sets it (Debian 13 takes the whole name from os-release: "Debian GNU/Linux").
# GRUB_DISTRIBUTOR is left alone: grub-install names the EFI folder after it.
# Its first entry has a picture and starts without a word (quiet_boot, Debian's own switch for that)
# on a cleared screen; the others still say what they load, under "More" (or, should that script
# fail, under Debian's "Advanced options").
aside 10_linux
if [ -n "$debian" ]; then
  tmp=$(mktemp)
  sed -e 's|OS="${GRUB_DISTRIBUTOR}[^"]*"|OS="Kiboto OS"|' -e 's|^\([[:space:]]*\)OS=GNU/Linux$|\1OS="Kiboto OS"|' \
    -e 's|^quiet_boot="0"$|quiet_boot="1"|' -e "s|^[[:space:]]*echo \"menuentry .*'gnulinux-simple-.*|&; echo '	clear'|" \
    -e "/'gnulinux-simple-/s|\${CLASS}|--class kiboto-now --class kiboto-main \${CLASS}|" \
    -e "s@^\([[:space:]]*\)\(echo \"submenu '.*'gnulinux-advanced-.*\)@\1/usr/lib/kiboto/grub/more \"\$boot_device_id\" || \2@" "$debian" > "$tmp"
  put "$tmp" "$script" 755 grub && grub=1
  rm -f "$tmp"
fi
# "UEFI Firmware Settings", in words everyone knows and with a picture
aside 30_uefi-firmware
if [ -n "$debian" ]; then
  tmp=$(mktemp)
  sed -e "s|menuentry '\$LABEL'|menuentry \"Open this machine's BIOS\" --class kiboto-bios|" "$debian" > "$tmp"
  put "$tmp" "$script" 755 grub && grub=1
  rm -f "$tmp"
fi

# The console's login prompt shows Kiboto's banner (/etc/issue.d) without Debian's /etc/issue line:
# getty's own start line with --issue-file, in a drop-in (Debian's unit and /etc/issue stay as they are)
unit=/usr/lib/systemd/system/getty@.service
[ -f "$unit" ] || unit=/lib/systemd/system/getty@.service
if [ -f "$unit" ]; then
  start=$(sed -n 's/^ExecStart=//p' "$unit" | head -n 1)
  case $start in
    *--issue-file*) ;;
    *agetty\ *)
      tmp=$(mktemp)
      printf '# Written by Kiboto (packaging/brand/apply.sh): only Kiboto'"'"'s banner above the login prompt\n[Service]\nExecStart=\nExecStart=%s\n' \
        "$(printf '%s' "$start" | sed 's|agetty |agetty --issue-file=/etc/issue.d |')" > "$tmp"
      put "$tmp" /etc/systemd/system/getty@.service.d/kiboto-issue.conf 644 && systemctl daemon-reload 2>/dev/null || true
      # each time the banner is drawn it starts on an empty screen (this file is read first): drawn
      # again for a new state, it stood a second time under the old one
      printf '\033[H\033[2J' > "$tmp"
      put "$tmp" /etc/issue.d/00-kiboto.issue 644 || true
      rm -f "$tmp"
      ;;
  esac
fi

# The splash, where Plymouth is installed (the install image installs it)
if command -v plymouth-set-default-theme >/dev/null 2>&1; then
  # First what looks after the splash, then its files: a start-up file written half way through (by a
  # kernel's update) then gets the plain text prompt. The hook brings the splash's type and the
  # keyboard's name, and no broken splash in front of a locked disk; the sums are what it compares with
  put "$B/plymouth/kiboto-splash.hook" /etc/initramfs-tools/hooks/kiboto-plymouth 755 initramfs && initramfs=1
  tmp=$(mktemp)
  (cd "$B/plymouth/kiboto" && sha256sum ./*) > "$tmp"
  put "$tmp" /usr/lib/kiboto/splash.sums 644 initramfs && initramfs=1
  rm -f "$tmp"
  for f in "$B"/plymouth/kiboto/*; do
    put "$f" "/usr/share/plymouth/themes/kiboto/$(basename "$f")" 644 initramfs && initramfs=1
  done
  only "$B/plymouth/kiboto" /usr/share/plymouth/themes/kiboto
  put "$B/fonts/AtkinsonHyperlegibleNext.ttf" /usr/share/fonts/truetype/kiboto/AtkinsonHyperlegibleNext.ttf 644 initramfs && initramfs=1
  rm -f /etc/initramfs-tools/hooks/kiboto-plymouth-font
  if [ "$(plymouth-set-default-theme 2>/dev/null)" != kiboto ]; then
    later initramfs
    plymouth-set-default-theme kiboto && initramfs=1
  fi
fi

# The console: Terminus 12x24 with the characters Kiboto's screen draws (block elements, box lines)
cs=/etc/default/console-setup
if [ -f "$cs" ]; then
  tmp=$(mktemp)
  sed -e 's/^CODESET=.*/CODESET="Uni2"/' -e 's/^FONTFACE=.*/FONTFACE="Terminus"/' -e 's/^FONTSIZE=.*/FONTSIZE="12x24"/' "$cs" > "$tmp"
  put "$tmp" "$cs" 644 initramfs && console=1
  rm -f "$tmp"
fi

if [ "$console" = 1 ]; then
  setupcon --save >/dev/null 2>&1 || true
  initramfs=1
fi
# Written down in any case; written again only from files that are all there, and with room for them
[ "$grub" = 0 ] || later grub
[ "$initramfs" = 0 ] || later initramfs
if [ "$failed" = 1 ]; then
  echo "the boot menu and the start-up file stay the ones they were" >&2
  exit 1
fi
if [ "${2:-}" = files ]; then
  later grub
  later initramfs
  if command -v plymouth-set-default-theme >/dev/null 2>&1 && [ "$(plymouth-set-default-theme 2>/dev/null)" != kiboto ]; then
    echo "the splash could not be set" >&2
    exit 1
  fi
  echo "the files are in place; the boot menu and the start-up file are still to be written"
  exit 0
fi
flush() { sync -f / /boot 2>/dev/null || true; }  # the system's own disks: a plain sync wakes every drive
flush  # what the two files below are made of, first
if [ "$grub" = 1 ]; then
  room 0 || exit 1
  if [ ! -s /etc/grub.d/10_linux ] || [ ! -x /etc/grub.d/10_linux ]; then
    echo "/etc/grub.d/10_linux is missing: the boot menu stays the one it was" >&2
    failed=1
  elif update-grub >/dev/null 2>&1; then
    only "$B/grub" "$themes"  # the menu no longer names them
    flush
    rm -f "$todo/grub"
  else
    echo "update-grub failed" >&2
    failed=1
  fi
fi
if [ "$initramfs" = 1 ]; then
  if update-initramfs -u >/dev/null 2>&1; then
    flush
    rm -f "$todo/initramfs"
  else
    echo "update-initramfs failed: the start-up file stays the one it was" >&2
    failed=1
  fi
fi
echo "grub=$grub initramfs=$initramfs console=$console"
exit "$failed"  # Kiboto tries again at its next start (boot_look.py)
