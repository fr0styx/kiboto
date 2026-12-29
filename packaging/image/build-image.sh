#!/bin/sh
# Builds Kiboto's install image from Debian's official netinst image:
#
#   sh packaging/image/build-image.sh <debian-13-netinst.iso> <kiboto image>@sha256:<digest> <out.iso> [extra preseed lines]
#
# The image boots into Kiboto's own menu: "Install Kiboto" (Debian's installer with
# packaging/image/preseed.cfg, which asks only for the root password and the system disk), the same
# with an encrypted system disk or with speech, and "More options" holding Debian's own menu entries.
# Kiboto's look comes from packaging/brand: the menus' pictures and themes, and a second initrd
# (/kiboto/brand.cpio.gz, loaded after Debian's own, which stays untouched) with the installer's banner,
# colours and font. The release's install.sh, stamped with the given image digest, goes on the image
# and runs at the first start; KIBOTO_NATIVE_BUNDLE and KIBOTO_NATIVE_BUNDLE_SHA256 name the release's
# native bundle in it too. KIBOTO_ROOT_KEYS=<file> puts SSH public keys on the image that may sign
# in as root on the installed machine; KIBOTO_EXTRA_ARGS adds to the installer's kernel line (a test
# sends its screen to the serial console). KIBOTO_OFFLINE_DIR=<folder> goes on the image as kiboto/offline,
# for the first start: Debian's packages with their signed lists (scripts/offline_pool.sh), which the
# installer offers before Debian's servers (stick-source.sh), and Kiboto's native bundle with its
# signature. KIBOTO_OWN_QUESTIONS=1 adds the entry "Preview" with Kiboto's own questions, for an image whose
# installer has them (scripts/build_os_image.sh). Needs xorriso, cpio and gzip.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
brand=$(cd "$here/../brand" && pwd)
iso=$1 image=$2 out=$3 extra=${4:-}
[ -f "$iso" ] || { echo "no such image: $iso" >&2; exit 2; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# the release's native bundle, when it has one (ADR 0027): its address (or its name, when it travels in
# the offline folder) and its checksum, written in beside the image's digest
if [ -n "${KIBOTO_NATIVE_BUNDLE:-}" ]; then
  sh "$here/../../scripts/stamp_installer.sh" "$image" "$KIBOTO_NATIVE_BUNDLE" "${KIBOTO_NATIVE_BUNDLE_SHA256:-}" > "$work/install.sh"
else
  sh "$here/../../scripts/stamp_installer.sh" "$image" > "$work/install.sh"
fi
cp "$here/preseed.cfg" "$work/preseed.cfg"
[ -n "$extra" ] && cat "$extra" >> "$work/preseed.cfg"
cp "$here/preseed-mirror-luks.cfg" "$work/preseed-mirror-luks.cfg"
own=""
if [ "${KIBOTO_OWN_QUESTIONS:-0}" = 1 ]; then
  cat "$work/preseed.cfg" "$here/os-image/preseed-own.cfg" > "$work/preseed-own.cfg"
  [ -n "${KIBOTO_OWN_PRESEED:-}" ] && cat "$KIBOTO_OWN_PRESEED" >> "$work/preseed-own.cfg"  # a check's, never a release's
  own="-map $work/preseed-own.cfg /kiboto/preseed-own.cfg"
fi
cp "$here/late.sh" "$work/late.sh"
cp "$here/boot-files.sh" "$work/boot-files.sh"
cp "$here/stick-source.sh" "$work/stick-source.sh"
# apt-cdrom (Debian's installer adds the install medium as a package source with it) searches the
# whole medium for package lists, and takes kiboto/offline's for its own: they are not the medium's,
# it fails, and the installer stops at a question. .aptignr is apt-cdrom's own mark for a folder it
# does not look into; stick-source.sh adds those lists the right way, checked with Debian's keys.
: > "$work/aptignr"
debian=$(basename "$iso")
version=$(echo "$debian" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
sed -e "s|@DEBIAN_IMAGE@|$debian|g" -e "s|@DEBIAN_VERSION@|${version:-13}|g" "$here/NOTICE.txt" > "$work/NOTICE.txt"
xorriso -osirrox on -indev "$iso" \
  -extract /boot/grub/grub.cfg "$work/grub.cfg" \
  -extract /isolinux/isolinux.cfg "$work/isolinux.cfg" \
  -extract /isolinux/menu.cfg "$work/menu.cfg" \
  -extract /isolinux/gtk.cfg "$work/gtk.cfg" \
  -extract /isolinux/spkgtk.cfg "$work/spkgtk.cfg" >/dev/null 2>&1
chmod u+w "$work"/*.cfg

# The installer's look: a second initrd the kernel unpacks over Debian's (later files win), so
# Debian's own initrd and its checksum stay as they are. Secure Boot checks the kernel, not the initrd.
rd=$work/rd
mkdir -p "$rd/usr/share/graphics" "$rd/usr/share/themes/Kiboto/gtk-2.0" "$rd/etc/gtk-2.0" "$rd/usr/share/fonts/truetype/kiboto"
cp "$brand/installer/logo_debian.png" "$brand/installer/logo_debian_dark.png" "$brand/installer/logo_debian.ini" "$rd/usr/share/graphics/"
cp "$brand/installer/gtkrc" "$rd/usr/share/themes/Kiboto/gtk-2.0/gtkrc"
# gtk-set-font rewrites the font line for the chosen language; theme=dark (high contrast) still switches theme
printf 'gtk-theme-name = "Kiboto"\ngtk-font-name="DejaVu Sans 9"\n' > "$rd/etc/gtk-2.0/gtkrc"
cp "$brand/fonts/AtkinsonHyperlegibleNext.ttf" "$rd/usr/share/fonts/truetype/kiboto/"
(cd "$rd" && find . | LC_ALL=C sort | cpio -o -H newc -R 0:0 --quiet) | gzip -9n > "$work/brand.cpio.gz"

args="auto=true priority=high preseed/file=/cdrom/kiboto/preseed.cfg${KIBOTO_EXTRA_ARGS:+ $KIBOTO_EXTRA_ARGS}"
mirror_args="auto=true priority=high preseed/file=/cdrom/kiboto/preseed-mirror-luks.cfg${KIBOTO_EXTRA_ARGS:+ $KIBOTO_EXTRA_ARGS}"
# Kiboto's program draws on the screen itself: Debian's own pages stay plain, without a picture mode of theirs
own_args="auto=true priority=critical DEBIAN_FRONTEND=newt fb=false kiboto/face=own preseed/file=/cdrom/kiboto/preseed-own.cfg${KIBOTO_EXTRA_ARGS:+ $KIBOTO_EXTRA_ARGS}"
initrds="/install.amd/gtk/initrd.gz /kiboto/brand.cpio.gz"

# UEFI: Debian's start (fonts, screen mode, the beep), Kiboto's menu, then Debian's whole menu under
# "More options". Kiboto's three entries come first; "Install Kiboto" starts after 10 seconds.
awk '/^set theme=/{exit} {print}' "$work/grub.cfg" > "$work/grub.head"
awk 'f{print} /^set theme=/{f=1}' "$work/grub.cfg" > "$work/grub.debian"
entry() {  # entry <hotkey> <label> <kernel args>
  printf "menuentry --hotkey=%s '%s' {\n    set background_color=black\n" "$1" "$2"
  printf '    linux    /install.amd/vmlinuz vga=788 %s --- quiet\n' "$3"
  printf '    initrd   %s\n}\n' "$initrds"
}
{
  cat "$work/grub.head"
  # the menu's own ground behind GRUB's text window, so an entry starts on a plain screen
  printf 'insmod gfxterm_background\nif background_color "#0d2e2b"; then\n    clear\nfi\n'
  printf 'set theme=/boot/grub/theme/kiboto\nset default=0\nset timeout=10\n'
  entry k "Install Kiboto" "$args"
  # not e or c: GRUB keeps those for its entry editor and command line, so the hotkey never fired
  entry l "Install Kiboto with an encrypted system disk" "$mirror_args"
  entry s "Install Kiboto with speech (screen reader)" "$args speakup.synth=soft"
  if [ -n "$own" ]; then entry p "Preview: Kiboto asks the questions itself" "$own_args"; fi
  printf "submenu --hotkey=m 'More options: rescue, expert, high contrast' {\n    set theme=/boot/grub/theme/kiboto-more\n"
  entry h "Install Kiboto with high contrast" "$args theme=dark"
  cat "$work/grub.debian"
  printf '}\n'
} > "$work/grub.new"

# BIOS: the same three entries in Kiboto's colours, Debian's menu under "More options"
bios() {  # bios <label name> <menu label> <kernel args> [default]
  printf 'label %s\n\tmenu label %s\n' "$1" "$2"
  [ -n "${4:-}" ] && printf '\tmenu default\n'
  printf '\tkernel /install.amd/vmlinuz\n\tappend vga=788 initrd=/install.amd/gtk/initrd.gz,/kiboto/brand.cpio.gz %s --- quiet\n' "$3"
}
{
  bios kiboto "^Install Kiboto" "$args" default
  bios kibotocrypt "Install Kiboto with an ^encrypted system disk" "$mirror_args"
  bios kibotospeech "Install Kiboto with ^speech (screen reader)" "$args speakup.synth=soft"
  if [ -n "$own" ]; then bios kibotoown "^Preview: Kiboto asks the questions itself" "$own_args"; fi
} > "$work/kiboto.cfg"
{
  printf 'menu hshift 4\nmenu width 70\n\nmenu title Install Kiboto OS\ninclude stdmenu.cfg\ninclude kiboto.cfg\n'
  printf 'menu begin more\n\tmenu label ^More options: rescue, expert, high contrast\n'
  printf "\tmenu title More options: Debian's own installer entries\n\tinclude stdmenu.cfg\n"
  printf '\tlabel mainmenu\n\t\tmenu label ^Back..\n\t\tmenu exit\n'
  bios kibotodark "Install Kiboto with ^high contrast" "$args theme=dark" | sed 's/^/\t/'
  awk 'f{print "\t" $0} /^include stdmenu.cfg/{f=1}' "$work/menu.cfg"
  printf 'menu end\n'
} > "$work/menu.new"
sed 's/^timeout 0$/timeout 100/' "$work/isolinux.cfg" > "$work/isolinux.new"
# Debian's graphical entry stays (under More options), but no longer as the one started by itself
sed -e '/^default /d' -e '/menu default/d' "$work/gtk.cfg" > "$work/gtk.new"
# and Debian's speech entry no longer starts by itself after its own 30 seconds
sed -e '/^timeout /d' -e '/^ontimeout /d' -e '/^menu autoboot/d' -e '/^# timeout to speech/d' "$work/spkgtk.cfg" > "$work/spkgtk.new"

keys=""
[ -n "${KIBOTO_ROOT_KEYS:-}" ] && keys="-map $KIBOTO_ROOT_KEYS /kiboto/authorized_keys"
offline=""
[ -n "${KIBOTO_OFFLINE_DIR:-}" ] && [ -d "${KIBOTO_OFFLINE_DIR:-}" ] && offline="-map $KIBOTO_OFFLINE_DIR /kiboto/offline"
rm -f "$out"
# shellcheck disable=SC2086
xorriso -indev "$iso" -outdev "$out" $keys $offline $own \
  -map "$here/../../scripts/usb_check.sh" /kiboto/check.sh \
  -map "$work/preseed.cfg" /kiboto/preseed.cfg \
  -map "$work/preseed-mirror-luks.cfg" /kiboto/preseed-mirror-luks.cfg \
  -map "$work/late.sh" /kiboto/late.sh \
  -map "$work/boot-files.sh" /kiboto/boot-files.sh \
  -map "$work/stick-source.sh" /kiboto/stick-source.sh \
  -map "$work/aptignr" /kiboto/.aptignr \
  -map "$work/install.sh" /kiboto/install.sh \
  -map "$work/NOTICE.txt" /kiboto/NOTICE.txt \
  -map "$work/brand.cpio.gz" /kiboto/brand.cpio.gz \
  -map "$brand/grub" /kiboto/brand/grub \
  -map "$brand/plymouth" /kiboto/brand/plymouth \
  -map "$brand/fonts" /kiboto/brand/fonts \
  -map "$brand/apply.sh" /kiboto/brand/apply.sh \
  -map "$work/grub.new" /boot/grub/grub.cfg \
  -map "$brand/iso/kiboto" /boot/grub/theme/kiboto \
  -map "$brand/iso/kiboto-more" /boot/grub/theme/kiboto-more \
  -map "$brand/iso/kiboto-head.png" /boot/grub/theme/kiboto-head.png \
  -map "$brand/iso/kiboto-lockup.png" /boot/grub/theme/kiboto-lockup.png \
  -map "$brand/iso/kbhl_nw.png" /boot/grub/theme/kbhl_nw.png \
  -map "$brand/iso/kbhl_n.png" /boot/grub/theme/kbhl_n.png \
  -map "$brand/iso/kbhl_ne.png" /boot/grub/theme/kbhl_ne.png \
  -map "$brand/iso/kbhl_w.png" /boot/grub/theme/kbhl_w.png \
  -map "$brand/iso/kbhl_c.png" /boot/grub/theme/kbhl_c.png \
  -map "$brand/iso/kbhl_e.png" /boot/grub/theme/kbhl_e.png \
  -map "$brand/iso/kbhl_sw.png" /boot/grub/theme/kbhl_sw.png \
  -map "$brand/iso/kbhl_s.png" /boot/grub/theme/kbhl_s.png \
  -map "$brand/iso/kbhl_se.png" /boot/grub/theme/kbhl_se.png \
  -map "$brand/iso/splash.png" /isolinux/splash.png \
  -map "$brand/iso/stdmenu.cfg" /isolinux/stdmenu.cfg \
  -map "$work/kiboto.cfg" /isolinux/kiboto.cfg \
  -map "$work/menu.new" /isolinux/menu.cfg \
  -map "$work/spkgtk.new" /isolinux/spkgtk.cfg \
  -map "$work/isolinux.new" /isolinux/isolinux.cfg \
  -map "$work/gtk.new" /isolinux/gtk.cfg \
  -boot_image any replay >/dev/null 2>&1
echo "$out"
