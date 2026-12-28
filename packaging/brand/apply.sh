#!/bin/sh
# apply.sh <brand folder>: puts Kiboto's start-up look in place on a machine installed from Kiboto's
# install image: the boot menu's theme and the name "Kiboto OS" on its entry, the splash (where
# Plymouth is installed), and the console's font. Run as root by the install image (late.sh, inside
# the new system) and by Kiboto at its starts (boot_look.py) with the running release's folder; only
# what differs is written, and update-grub / update-initramfs run only when something changed.
set -eu
B=$1
grub=0 initramfs=0 console=0
put() {  # put <source> <destination> <mode>: true when the destination was written
  if [ -f "$2" ] && cmp -s "$1" "$2"; then return 1; fi
  mkdir -p "$(dirname "$2")"
  cp "$1" "$2.part" && chmod "$3" "$2.part" && mv -f "$2.part" "$2"
}

# The boot menu: theme, five seconds, splash and console colours on the kernel line
# (the highlight bar is GRUB's nine-piece styled box: kbhl_nw.png ... kbhl_se.png, GRUB needs all nine)
for f in theme.txt kiboto-ground.png kiboto-lockup.png kbhl_nw.png kbhl_n.png kbhl_ne.png kbhl_w.png \
  kbhl_c.png kbhl_e.png kbhl_sw.png kbhl_s.png kbhl_se.png; do
  put "$B/grub/$f" "/boot/grub/themes/kiboto/$f" 644 && grub=1
done
put "$B/grub/kiboto-look.cfg" /etc/default/grub.d/91-kiboto-look.cfg 644 && grub=1
# an empty text screen on BIOS machines; the ground from the menu to the splash, and no menu at the
# very first start
put "$B/grub/00_a_kiboto" /etc/grub.d/00_a_kiboto 755 && grub=1
put "$B/grub/06_kiboto" /etc/grub.d/06_kiboto 755 && grub=1

# The entry's name: Debian's /etc/grub.d/10_linux, moved aside with dpkg-divert (a grub update then
# writes Debian's new copy there, never over Kiboto's), with "Debian GNU/Linux" named "Kiboto OS" in
# each branch that sets it (Debian 13 takes the whole name from os-release: "Debian GNU/Linux").
# GRUB_DISTRIBUTOR is left alone: grub-install names the EFI folder after it.
# Its first entry starts without a word (quiet_boot, Debian's own switch for that) on a cleared
# screen; the entries under "Advanced options" still say what they load.
debian=/usr/lib/kiboto/grub/10_linux.debian
if [ -e /etc/grub.d/10_linux ] || [ -e "$debian" ]; then
  if [ "$(dpkg-divert --truename /etc/grub.d/10_linux)" != "$debian" ]; then
    mkdir -p "$(dirname "$debian")"
    dpkg-divert --local --rename --divert "$debian" --add /etc/grub.d/10_linux >/dev/null
  fi
  tmp=$(mktemp)
  sed -e 's|OS="${GRUB_DISTRIBUTOR}[^"]*"|OS="Kiboto OS"|' -e 's|^\([[:space:]]*\)OS=GNU/Linux$|\1OS="Kiboto OS"|' \
    -e 's|^quiet_boot="0"$|quiet_boot="1"|' -e "s|^[[:space:]]*echo \"menuentry .*'gnulinux-simple-.*|&; echo '	clear'|" "$debian" > "$tmp"
  put "$tmp" /etc/grub.d/10_linux 755 && grub=1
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
  for f in "$B"/plymouth/kiboto/*; do
    put "$f" "/usr/share/plymouth/themes/kiboto/$(basename "$f")" 644 && initramfs=1
  done
  put "$B/fonts/AtkinsonHyperlegibleNext.ttf" /usr/share/fonts/truetype/kiboto/AtkinsonHyperlegibleNext.ttf 644 && initramfs=1
  put "$B/plymouth/kiboto-font.hook" /etc/initramfs-tools/hooks/kiboto-plymouth-font 755 && initramfs=1
  if [ "$(plymouth-set-default-theme 2>/dev/null)" != kiboto ]; then
    plymouth-set-default-theme kiboto && initramfs=1
  fi
fi

# The console: Terminus 12x24 with the characters Kiboto's screen draws (block elements, box lines)
cs=/etc/default/console-setup
if [ -f "$cs" ]; then
  tmp=$(mktemp)
  sed -e 's/^CODESET=.*/CODESET="Uni2"/' -e 's/^FONTFACE=.*/FONTFACE="Terminus"/' -e 's/^FONTSIZE=.*/FONTSIZE="12x24"/' "$cs" > "$tmp"
  put "$tmp" "$cs" 644 && console=1
  rm -f "$tmp"
fi

[ "$grub" = 1 ] && { update-grub >/dev/null 2>&1 || echo "update-grub failed" >&2; }
[ "$console" = 1 ] && { setupcon --save >/dev/null 2>&1 || true; initramfs=1; }
[ "$initramfs" = 1 ] && { update-initramfs -u >/dev/null 2>&1 || echo "update-initramfs failed" >&2; }
echo "grub=$grub initramfs=$initramfs console=$console"
