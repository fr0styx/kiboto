#!/bin/sh
# The signature on the list of the stick's files (kiboto/stick.sums on the image-based install image, ADR
# 0027), for the release that makes it. This script signs nothing:
#
#   sh scripts/stick_signature.sh list <install image> <the list>                  what is to be signed
#   sh scripts/stick_signature.sh add <install image> <signature> <new image>      the image with it
#
# The new image is the old one and one file more, kiboto/stick.sums.sigstore.json, and starts as before.
# Whether the signature is a good one is not looked at here: os_image_selfcheck.sh does that. Needs xorriso.
set -eu
usage() { echo "usage: stick_signature.sh list <install image> <file> | add <install image> <signature> <new image>" >&2; exit 2; }
iso=${2:-}
[ -f "$iso" ] || usage
case ${1:-} in
  list)
    [ -n "${3:-}" ] || usage
    rm -f "$3"
    xorriso -osirrox on -indev "$iso" -extract /kiboto/stick.sums "$3" >/dev/null 2>&1 && [ -s "$3" ] \
      || { echo "stick_signature.sh: $iso holds no list of its files" >&2; exit 1; }
    chmod 644 "$3" ;;
  add)
    [ -s "${3:-}" ] && [ -n "${4:-}" ] && [ "$4" != "$iso" ] || usage
    rm -f "$4"
    xorriso -indev "$iso" -outdev "$4" -map "$3" /kiboto/stick.sums.sigstore.json -boot_image any replay >/dev/null 2>&1 && [ -s "$4" ] \
      || { rm -f "$4"; echo "stick_signature.sh: the install image could not be written" >&2; exit 1; } ;;
  *) usage ;;
esac
