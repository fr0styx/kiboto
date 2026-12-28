#!/bin/sh
# Checks a release's image-based install image (ADR 0027) the way the machine that installs from it does,
# before it is published: what a machine could not read or would refuse stops the image here, and not a
# person at home.
#
#   sudo sh scripts/os_image_selfcheck.sh <install image> <v2.1.7>
#
# Everything comes out of the image itself: the installer's part is unpacked, its own step before
# partitioning is run (packaging/image/os-image/installer.sh before) with the image opened as the install
# medium, and that opens the finished system and has its Kiboto check the signature and every file. Only
# the installer's kernel and small tools are not the ones of an install. Needs root for the mounts, cpio
# and gzip. Exit status 0: a machine would install from it.
set -eu
iso=${1:-} release=${2:-}
[ -f "$iso" ] && [ -n "$release" ] || { echo "usage: os_image_selfcheck.sh <install image> <version>" >&2; exit 2; }
die() { printf 'os_image_selfcheck.sh: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "root is needed, to open the image"
work=$(mktemp -d)
leave() { umount "$work/cdrom" 2>/dev/null || umount -l "$work/cdrom" 2>/dev/null || true; rm -rf --one-file-system "${work:?}"; }
trap leave EXIT
mkdir "$work/cdrom" "$work/di"
mount -t iso9660 -o ro,loop "$iso" "$work/cdrom" || die "the install image could not be opened"

# the installer's part is several cpio archives one after the other, as the kernel takes them; a file in a
# later one is the one that counts
gzip -dc "$work/cdrom/kiboto/brand.cpio.gz" > "$work/parts"
(cd "$work/di" && while cpio -idmu --quiet --no-absolute-filenames 2>/dev/null; do :; done) < "$work/parts"
rm -f "$work/parts"
kb=$work/di/usr/lib/kiboto
[ -f "$kb/os-image.sh" ] || die "the install image has no check of its own"
[ "$(cat "$kb/release")" = "$release" ] || die "the install image says it is $(cat "$kb/release"), not $release"

rc=0
KIBOTO_INSTALLER_ROOT=$work/di KIBOTO_MEDIUM=$work/cdrom sh "$kb/os-image.sh" before || rc=$?
[ "$rc" = 0 ] || die "a machine would refuse to install from this image ($rc)"
# what the installer looks for before it copies the system
[ "$(cat "$work/di/var/lib/kiboto-checked")" = "$(cat "$kb/filesystem.sha256")" ] || die "the check left no answer"
echo "a machine installs from this image: $release, signed"
