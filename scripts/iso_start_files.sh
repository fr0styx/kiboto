#!/bin/sh
# What a virtual machine starts a published install image with, the image itself left as it is
# (scripts/iso_install_check.sh, KB_ISO_FILE):
#
#   sh scripts/iso_start_files.sh <install image> <plain|luks> <folder with the answers> <new folder>
#
# An install in a virtual machine needs answers to what a person is asked. On the image they cannot go:
# the check is of the file people download, and the image-based one would refuse a changed file. So the
# machine gives them to the installer as one more archive beside the installer's own, as the image's start
# menu gives it Kiboto's (/kiboto-answers, from answers.cfg and what lies beside it), and the start line
# names the answers after the image's. The new folder gets:
#   vmlinuz, initrd, args   the kernel, the archives and the line of the image's own menu entry (the first,
#                           or the encrypted one), with the answers added
#   packaging/              the image's install.sh and image/boot-files.sh, and the answers of that entry
#                           as image/preseed.cfg
#   kind                    "image" for the image-based one, "usual" for the other
# In answers.cfg, @FIRST@ stands for the image's own first step (preseed/early_command), which an answer
# would otherwise put out of use.
# Needs xorriso, cpio and gzip.
set -eu
iso=${1:-} disk=${2:-} answers=${3:-} out=${4:-}
[ -f "$iso" ] && [ -s "$answers/answers.cfg" ] && [ -n "$out" ] \
  || { echo "usage: iso_start_files.sh <install image> <plain|luks> <answers folder> <new folder>" >&2; exit 2; }
case $disk in
  plain) entry="Install Kiboto" ;;
  luks) entry="Install Kiboto with an encrypted system disk" ;;
  *) echo "iso_start_files.sh: plain or luks, not $disk" >&2; exit 2 ;;
esac
die() { printf 'iso_start_files.sh: %s\n' "$*" >&2; exit 1; }
rm -rf "$out"
mkdir -p "$out/image" "$out/packaging/image"
take() { xorriso -osirrox on -indev "$iso" -extract "$1" "$2" >/dev/null 2>&1 && [ -s "$2" ] || die "$1 is not on $iso"; }

take /boot/grub/grub.cfg "$out/image/grub.cfg"
line() { awk -v e="'$entry'" -v w="$1" 'index($0, "menuentry ") && index($0, e) { on = 1 } on && $1 == w { $1 = ""; sub(/^ /, ""); print; exit }' "$out/image/grub.cfg"; }
start=$(line linux) archives=$(line initrd)
[ -n "$start" ] && [ -n "$archives" ] || die "the start menu has no entry $entry"
# names out of the image go into commands here: a file's path and nothing else (a space between archives)
plain() { case $2 in *[!A-Za-z0-9._/"$1"-]*) die "a path in the start menu is not a plain one: $2" ;; esac; }
plain "" "${start%% *}"
plain " " "$archives"
take "${start%% *}" "$out/vmlinuz"

: > "$out/initrd"
for a in $archives; do
  take "$a" "$out/image/part"
  cat "$out/image/part" >> "$out/initrd"
  rm -f "$out/image/part"
done
args=${start#* }
own=$(printf '%s\n' "$args" | tr ' ' '\n' | sed -n 's/^preseed\/file=//p')
case $own in /cdrom/kiboto/*.cfg) ;; *) die "the entry's answers are not where they were: ${own:-none named}" ;; esac
plain "" "$own"
take "${own#/cdrom}" "$out/packaging/image/preseed.cfg"
take /kiboto/install.sh "$out/packaging/install.sh"
# (what the check looks into for what this image's installer does; an old image may have none)
(take /kiboto/boot-files.sh "$out/packaging/image/boot-files.sh") 2>/dev/null || rm -f "$out/packaging/image/boot-files.sh"
if [ -n "$(xorriso -indev "$iso" -find /live/filesystem.squashfs 2>/dev/null)" ]; then echo image; else echo usual; fi > "$out/kind"

mkdir -p "$out/image/rd"
cp -R "$answers" "$out/image/rd/kiboto-answers"
first=$(sed -n 's/^d-i preseed\/early_command string //p' "$out/packaging/image/preseed.cfg" | tail -1)
awk -v first="${first:-true}" '{ i = index($0, "@FIRST@"); if (i) $0 = substr($0, 1, i - 1) first substr($0, i + 7); print }' \
  "$answers/answers.cfg" > "$out/image/rd/kiboto-answers/answers.cfg"
(cd "$out/image/rd" && find . | LC_ALL=C sort | cpio -o -H newc -R 0:0 --quiet) | gzip -9n >> "$out/initrd"

# "preseed/file" takes several files, each read after the one before; the screen goes to the serial line
printf '%s\n' "$args" | sed -e "s|preseed/file=$own|preseed/file=\"file://$own file:///kiboto-answers/answers.cfg\" console=ttyS0,115200|" > "$out/args"
rm -rf "$out/image"
