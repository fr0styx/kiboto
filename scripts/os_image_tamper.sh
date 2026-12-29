#!/bin/sh
# Spoils an image-based install image in one way, to see its installer refuse it (scripts/
# iso_install_check.sh, KB_ISO_TAMPER). For tests only:
#
#   sh scripts/os_image_tamper.sh <install image> <case> <out.iso> [<folder with a release's SHA256SUMS and its signature>]
#
# On an image of one's own:
#   system      one byte in the middle of the finished system changed
#   late        one byte of kiboto/late.sh changed (it runs with full rights at the installer's end)
#   added       a file put in the kiboto folder: an SSH key that would be let in as root
#   missing     kiboto/check.sh taken away
#   ask         nothing changed but the start menu's answer to the installer's question about such an image
#
# As a release's image, with the signed checksum list of a real release (v2.1.6, the fourth argument) in
# the place of the stick's own list, so that nothing has to be signed for this:
#   unsigned    no signature
#   list        one byte of the list changed
#   signature   one byte of the signature changed
#   version     the right signature, but of another version than the stick says it is
#   other-list  the right signature for this version, of a list that is not this stick's
# Needs xorriso, and cpio and gzip for the second kind.
set -eu
iso=${1:-} case=${2:-} out=${3:-} rel=${4:-}
RELEASE=v2.1.6
[ -f "$iso" ] && [ -n "$out" ] || { echo "usage: os_image_tamper.sh <install image> <case> <out.iso> [<release files>]" >&2; exit 2; }
die() { printf 'os_image_tamper.sh: %s\n' "$*" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT

# one byte of a file on the image, at <offset> in it, is made another one
flip() {  # flip <path on the image> [<offset>, else its middle]
  # "File data lba:  0 , <first block> , <blocks> , <bytes> , '<path>'"
  place=$(xorriso -indev "$out" -find "$1" -exec report_lba 2>/dev/null | sed -n 's/^File data lba: *//p' | tr -d ' ')
  block=$(printf '%s' "$place" | cut -d, -f2) size=$(printf '%s' "$place" | cut -d, -f4)
  [ -n "$block" ] && [ -n "$size" ] || die "$1 is not on the install image"
  at=$((block * 2048 + ${2:-$((size / 2))}))
  was=$(dd if="$out" bs=1 skip="$at" count=1 2>/dev/null | od -An -tu1 | tr -d ' ')
  # shellcheck disable=SC2059
  printf "\\$(printf '%03o' "$((was ^ 1))")" | dd of="$out" bs=1 seek="$at" conv=notrunc 2>/dev/null
}
again() { rm -f "$out"; xorriso -indev "$iso" -outdev "$out" "$@" -boot_image any replay >/dev/null 2>&1; }

as_release() {  # as_release <version the stick says it is> [<signature>]
  xorriso -osirrox on -indev "$iso" -extract /kiboto/brand.cpio.gz "$work/brand.cpio.gz" >/dev/null 2>&1
  chmod u+w "$work/brand.cpio.gz"
  mkdir -p "$work/rd/usr/lib/kiboto"
  printf '%s\n' "$1" > "$work/rd/usr/lib/kiboto/release"  # a later archive wins
  (cd "$work/rd" && find . | cpio -o -H newc -R 0:0 --quiet) | gzip -9n >> "$work/brand.cpio.gz"
  if [ -n "${2:-}" ]; then
    again -map "$work/brand.cpio.gz" /kiboto/brand.cpio.gz -map "$work/list" /kiboto/stick.sums -map "$2" /kiboto/stick.sums.sigstore.json
  else
    again -map "$work/brand.cpio.gz" /kiboto/brand.cpio.gz
  fi
}

case $case in
  system | late) cp "$iso" "$out"; chmod u+w "$out" ;;
  list | signature | version | other-list)
    [ -s "$rel/SHA256SUMS" ] && [ -s "$rel/SHA256SUMS.sigstore.json" ] || die "$case needs $RELEASE's SHA256SUMS and SHA256SUMS.sigstore.json"
    cp "$rel/SHA256SUMS" "$work/list"
    cp "$rel/SHA256SUMS.sigstore.json" "$work/signature" ;;
esac
case $case in
  system) flip /live/filesystem.squashfs ;;
  late) flip /kiboto/late.sh 40 ;;  # in its first comment
  added)
    echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA somebody" > "$work/key"
    again -map "$work/key" /kiboto/slipped_in_keys ;;
  missing) again -rm /kiboto/check.sh -- ;;
  ask)
    xorriso -osirrox on -indev "$iso" -extract /boot/grub/grub.cfg "$work/grub.cfg" -extract /isolinux/kiboto.cfg "$work/kiboto.cfg" >/dev/null 2>&1
    chmod u+w "$work"/*.cfg
    sed -i 's# kiboto/own-build=go##' "$work/grub.cfg" "$work/kiboto.cfg"
    again -map "$work/grub.cfg" /boot/grub/grub.cfg -map "$work/kiboto.cfg" /isolinux/kiboto.cfg ;;
  unsigned) as_release "$RELEASE" ;;
  list)
    sed -i '1s/^0/x/; 1s/^[1-9a-f]/0/; 1s/^x/1/' "$work/list"
    as_release "$RELEASE" "$work/signature" ;;
  signature)
    # the 20th letter of the signature itself (base64)
    sed -i 's/\("signature": *"[A-Za-z0-9+/]\{19\}\)A/\1_/; s/\("signature": *"[A-Za-z0-9+/]\{19\}\)[B-Za-z0-9+/]/\1A/; s/\("signature": *"[A-Za-z0-9+/]\{19\}\)_/\1B/' "$work/signature"
    if cmp -s "$rel/SHA256SUMS.sigstore.json" "$work/signature"; then die "the signature was not changed"; fi
    as_release "$RELEASE" "$work/signature" ;;
  version) as_release v2.1.7 "$work/signature" ;;
  other-list) as_release "$RELEASE" "$work/signature" ;;
  *) die "no such case: $case" ;;
esac
[ -s "$out" ] || die "the install image was not written"
if cmp -s "$iso" "$out"; then die "the install image was not changed"; fi
