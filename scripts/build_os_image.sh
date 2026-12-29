#!/bin/sh
# Builds the image-based install image of Kiboto OS (prototype, docs/adr/0027-fast-os-install.md,
# option 7), beside scripts/build_release_image.sh, which builds the release's and is not changed by it:
#
#   sh scripts/build_os_image.sh <kiboto image>@sha256:<digest> <out.iso>
#
# KIBOTO_OS_ROOT names the folder scripts/os_image_root.sh made for that image and its native bundle.
# The install image is the release's own (Debian's netinst image, checked with Debian's CD key, with
# Kiboto's menu, answers and scripts: the same files), plus:
#   live/filesystem.squashfs   the finished system, which Debian's live-installer copies to the disk
#   kiboto/brand.cpio.gz       Kiboto's part of the installer's initrd, with live-installer's package
#                              from Debian's archive and the steps of os-image/installer.sh
#   live/filesystem.sums       the checksum of each of its files, to check the copy on the disk
#   kiboto/install.sh          the release's, which finds Kiboto's files in the system already
#   kiboto/NOTICE.txt          what is on this image, its licences and where the sources are
# The offline folder keeps, of Debian's packages, those the finished system does not hold at that very
# version: what one machine needs and another does not (its boot loader, encryption, RAID, microcode),
# systemd-resolved, and whatever is newer than the system. It has Debian's own signed lists as before.
#   kiboto/stick.sums          the checksum of every file in the kiboto and live folders, and of what the
#                              stick starts from and Debian's packages (scripts/stick_sums.sh): the
#                              machine checks the two folders against it before it touches a disk
#                              (os-image/stick.py)
# KIBOTO_OS_RELEASE=v2.1.7 makes it that release's image: the machine then installs from it only when
# Kiboto's build service has signed kiboto/stick.sums for that version, and there is no way round. The
# signature is not made here; without it (kiboto/stick.sums.sigstore.json) such an image installs nowhere.
# A release's image holds no key and no answer of somebody's: those are for an image of one's own.
# Without KIBOTO_OS_RELEASE it is such an image, and the installer says so and asks before it goes on.
# KIBOTO_NATIVE_BUNDLE and KIBOTO_NATIVE_BUNDLE_SHA256 name the bundle, as for the release's.
# KIBOTO_OFFLINE_DIR's other files (the image's signature) go along; the bundle itself does not.
# It has one entry more in its start menu, a preview: the same install with Kiboto's own questions
# (packaging/image/os-image/own.sh, backend/os_installer).
# Needs what build_release_image.sh needs, and cpio.
set -eu
umask 022
image=${1:-} out=${2:-}
[ -n "$out" ] || { echo "usage: build_os_image.sh <image>@sha256:<digest> <out.iso>" >&2; exit 2; }
case $out in /*) ;; *) out=$PWD/$out ;; esac
here=$(cd "$(dirname "$0")/.." && pwd)
die() { printf 'build_os_image.sh: %s\n' "$*" >&2; exit 1; }
# a value that goes into another file or a command is what it should be, and nothing else (tr: a second
# line in it makes it none)
is() { printf '%s' "$2" | tr '\n' ' ' | grep -Eqx "$1"; }
root=${KIBOTO_OS_ROOT:-}
for f in filesystem.squashfs filesystem.sums filesystem.packages filesystem.built filesystem.record live-installer.udeb; do
  [ -s "$root/$f" ] || die "KIBOTO_OS_ROOT ($root) has no $f: make it with scripts/os_image_root.sh"
  if [ -L "$root/$f" ] || [ ! -f "$root/$f" ]; then die "$root/$f is not a plain file"; fi
done
release=${KIBOTO_OS_RELEASE:-own}
if [ "$release" != own ]; then
  is 'v[0-9]+\.[0-9]+\.[0-9]+' "$release" || die "KIBOTO_OS_RELEASE is a version like v2.1.7, not $release"
  [ -z "${KIBOTO_ROOT_KEYS:-}${KIBOTO_EXTRA_PRESEED:-}${KIBOTO_EXTRA_ARGS:-}${KIBOTO_OWN_PRESEED:-}" ] \
    || die "a release's install image carries no keys and no answers (KIBOTO_ROOT_KEYS, KIBOTO_EXTRA_PRESEED, KIBOTO_EXTRA_ARGS, KIBOTO_OWN_PRESEED)"
fi
for t in xorriso cpio gzip; do command -v "$t" >/dev/null 2>&1 || die "$t is missing"; done
built() { sed -n "s/^$1=//p" "$root/filesystem.built"; }
is '[0-9]{8}T[0-9]{6}Z' "$(built SNAPSHOT)" || die "$root/filesystem.built names no moment of Debian's archive (SNAPSHOT)"
for name in BUNDLE_SHA256 READY_SHA256 SHA256 SUMS_SHA256; do
  is '[0-9a-f]{64}' "$(built "$name")" || die "$root/filesystem.built has no checksum $name"
done
bundle=${KIBOTO_NATIVE_BUNDLE:-} sum=${KIBOTO_NATIVE_BUNDLE_SHA256:-}
[ -n "$bundle" ] && [ -n "$sum" ] || die "name the native bundle (KIBOTO_NATIVE_BUNDLE, KIBOTO_NATIVE_BUNDLE_SHA256)"
[ "$(built IMAGE)" = "$image" ] || die "the system in $root was built for $(built IMAGE), not for $image"
[ "$(built BUNDLE_SHA256)" = "$sum" ] || die "the system in $root was built from another native bundle"
printf '%s  %s\n' "$(built SHA256)" "$root/filesystem.squashfs" | sha256sum -c --status || die "$root/filesystem.squashfs is not the one that was built"
printf '%s  %s\n' "$(built SUMS_SHA256)" "$root/filesystem.sums" | sha256sum -c --status || die "$root/filesystem.sums is not the one that was built"

work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT
offline=$work/offline
mkdir -p "$offline"
if [ -n "${KIBOTO_OFFLINE_DIR:-}" ] && [ -d "$KIBOTO_OFFLINE_DIR" ]; then
  for f in "$KIBOTO_OFFLINE_DIR"/*; do
    if [ -f "$f" ] && [ "${f##*/}" != "${bundle##*/}" ]; then cp "$f" "$offline/"; fi
  done
fi
if [ "${KIBOTO_OFFLINE_POOL:-1}" != 0 ]; then
  sh "$here/scripts/offline_pool.sh" "$offline"
  # a package the system holds at this version is not needed on the stick (an epoch is not in a file's name)
  sed 's/ [0-9]*:/ /; s/ /_/g; s/$/.deb/' "$root/filesystem.packages" | LC_ALL=C sort > "$work/held"
  find "$offline/debian/pool" "$offline/debian-security/pool" -type f -name '*.deb' 2>/dev/null > "$work/debs"
  left=0 kept=0
  while IFS= read -r deb; do
    if grep -qxF "${deb##*/}" "$work/held"; then rm -f "$deb"; left=$((left + 1)); else kept=$((kept + 1)); fi
  done < "$work/debs"
  echo "Debian's packages beside the finished system: $kept files ($left left out: the system holds them)"
fi
KIBOTO_OWN_QUESTIONS=1 KIBOTO_OFFLINE_DIR=$offline KIBOTO_OFFLINE_POOL=0 sh "$here/scripts/build_release_image.sh" "$image" "$work/base.iso"

# the install image's files as they will be, but for the system: what stick_sums.sh lists
stick=$work/stick
mkdir "$stick"
xorriso -osirrox on -indev "$work/base.iso" -extract /kiboto "$stick/kiboto" -extract /boot "$stick/boot" -extract /EFI "$stick/EFI" \
  -extract /isolinux "$stick/isolinux" -extract /install.amd "$stick/install.amd" \
  -extract /pool "$stick/pool" -extract /dists "$stick/dists" -extract /.disk "$stick/.disk" >/dev/null 2>&1
chmod -R u+w "$stick"
mv "$stick/kiboto/brand.cpio.gz" "$work/brand.cpio.gz"
mv "$stick/kiboto/install.sh" "$work/stamped.sh"
mv "$stick/kiboto/NOTICE.txt" "$work/release-notice.txt"
sh "$here/scripts/os_image_installer.sh" "$work/stamped.sh" "$(built READY_SHA256)" > "$stick/kiboto/install.sh"
# Debian's image is named as on the release's
debian=$(sed -n "s/^This image is Debian's official installer image \(.*\), unchanged, with Kiboto's files\$/\1/p" "$work/release-notice.txt")
version=$(sed -n 's/^  - the source images for Debian \([^:]*\): .*/\1/p' "$work/release-notice.txt")
[ -n "$debian" ] && [ -n "$version" ] || die "NOTICE.txt changed: it no longer says which Debian image this is"
sed -e "s|@DEBIAN_IMAGE@|$debian|g" -e "s|@DEBIAN_VERSION@|$version|g" -e "s|@SNAPSHOT@|$(built SNAPSHOT)|g" \
  "$here/packaging/image/os-image/NOTICE.txt" > "$stick/kiboto/NOTICE.txt"
cp "$root/filesystem.record" "$stick/kiboto/system.record"
gzip -dc "$work/brand.cpio.gz" 2>/dev/null | cpio -t --quiet 2>/dev/null | grep -q logo_debian.png || die "Kiboto's part of the installer's initrd is not on the install image"

# the kernel unpacks one archive after the other: Kiboto's look, then these steps
# (everything under usr/: /lib is a link to it there, and a folder of that name would take its place)
rd=$work/rd
mkdir -p "$rd/usr/lib/kiboto" "$rd/usr/lib/debian-installer-startup.d" "$rd/usr/lib/live-installer"
cp "$here/packaging/image/os-image/installer.sh" "$rd/usr/lib/kiboto/os-image.sh"
cp "$here/packaging/image/os-image/stick.py" "$rd/usr/lib/kiboto/stick.py"
printf '%s\n' "$release" > "$rd/usr/lib/kiboto/release"
date +%s > "$rd/usr/lib/kiboto/made"  # a machine whose clock is before this is set to it
cp "$root/live-installer.udeb" "$rd/usr/lib/kiboto/live-installer.udeb"
built SHA256 > "$rd/usr/lib/kiboto/filesystem.sha256"
built SUMS_SHA256 > "$rd/usr/lib/kiboto/filesystem.sums.sha256"
printf '#!/bin/sh\nexec sh /usr/lib/kiboto/os-image.sh start\n' > "$rd/usr/lib/debian-installer-startup.d/S95kiboto-os-image"
# before partitioning, ahead of partman's own steps: the system is checked before a disk is touched
mkdir -p "$rd/usr/lib/partman/init.d"
cp "$here/packaging/image/os-image/refused.sh" "$rd/usr/lib/partman/init.d/00kiboto-copy"
cp "$here/packaging/image/os-image/refused.templates" "$rd/usr/lib/kiboto/os-image.templates"
# Kiboto's own questions (own.sh), for the entry of the start menu that asks for them: the answers go in
# right after that check, and the disk is looked at once more before each write of the partitioner
cp "$here/packaging/image/os-image/own.sh" "$rd/usr/lib/kiboto/own.sh"
# The trial's native bundle is the current published image. It may predate the installer.
# Carry the questions and their matching drawing and password helpers in the initrd only.
face=$rd/usr/lib/kiboto/face
mkdir -p "$face/os_installer" "$face/machine_screen" "$face/resources"
cp "$here"/backend/os_installer/*.py "$face/os_installer/"
cp "$here"/backend/machine_screen/*.py "$face/machine_screen/"
cp "$here/backend/password_policy.py" "$face/"
cp "$here/backend/resources/common-passwords.txt" "$face/resources/"

mkdir -p "$rd/usr/lib/partman/commit.d" "$rd/usr/lib/finish-install.d" "$rd/usr/sbin"
printf '#!/bin/sh\nexec sh /usr/lib/kiboto/own.sh partman "$@"\n' > "$rd/usr/sbin/partman"  # found before Debian's in usr/bin
printf '#!/bin/sh\nexec sh /usr/lib/kiboto/own.sh answers\n' > "$rd/usr/lib/partman/init.d/00kiboto-own"
printf '#!/bin/sh\nexec sh /usr/lib/kiboto/own.sh guard\n' > "$rd/usr/lib/partman/commit.d/00kiboto-own"
# The preview needs its consoles, /proc and the paired phone until the last choice. Ask before Debian 95umount.
printf '#!/bin/sh\nexec sh /usr/lib/kiboto/own.sh end\n' > "$rd/usr/lib/finish-install.d/94kiboto-own"
chmod 755 "$rd/usr/sbin/partman" "$rd/usr/lib/partman/init.d/00kiboto-own" "$rd/usr/lib/partman/commit.d/00kiboto-own" "$rd/usr/lib/finish-install.d/94kiboto-own"
is '[1-9][0-9]*' "$(built SIZE_KB)" && built SIZE_KB > "$rd/usr/lib/kiboto/filesystem.kb"  # for the page's bar
# live-installer reads every file of this folder, in the order of their names, before it copies: this one
# is the last. An exit in it stops the installer
cp "$here/packaging/image/os-image/copy.sh" "$rd/usr/lib/live-installer/zz-kiboto"
# finish-install runs these in order: this one, then 07preseed (late.sh, which builds the start-up file)
mkdir -p "$rd/usr/lib/finish-install.d"
printf '#!/bin/sh\nexec sh /usr/lib/kiboto/os-image.sh settled\n' > "$rd/usr/lib/finish-install.d/06kiboto-os-image"
chmod 755 "$rd/usr/lib/debian-installer-startup.d/S95kiboto-os-image" "$rd/usr/lib/partman/init.d/00kiboto-copy" \
  "$rd/usr/lib/finish-install.d/06kiboto-os-image"
# partman passes over a step it cannot run: without this one a changed system would only be found later
[ -x "$rd/usr/lib/partman/init.d/00kiboto-copy" ] || die "the check before partitioning cannot run"
[ -x "$rd/usr/lib/partman/commit.d/00kiboto-own" ] || die "the look at the disk before a write cannot run"
[ "$(ls -A "$rd")" = usr ] || die "the installer steps must lie under usr/"
(cd "$rd" && find . | LC_ALL=C sort | cpio -o -H newc -R 0:0 --quiet) | gzip -9n >> "$work/brand.cpio.gz"
mv "$work/brand.cpio.gz" "$stick/kiboto/brand.cpio.gz"
sh "$here/scripts/stick_sums.sh" "$stick" "$(built SHA256)" "$(built SUMS_SHA256)" > "$work/stick.sums" || die "the stick's files could not be listed"

rm -f "$out"
xorriso -indev "$work/base.iso" -outdev "$out" \
  -map "$root/filesystem.squashfs" /live/filesystem.squashfs \
  -map "$root/filesystem.sums" /live/filesystem.sums \
  -map "$stick/kiboto/brand.cpio.gz" /kiboto/brand.cpio.gz \
  -map "$stick/kiboto/NOTICE.txt" /kiboto/NOTICE.txt \
  -map "$stick/kiboto/install.sh" /kiboto/install.sh \
  -map "$stick/kiboto/system.record" /kiboto/system.record \
  -map "$work/stick.sums" /kiboto/stick.sums \
  -boot_image any replay >/dev/null 2>&1
mb() { du -sm "$1" | cut -f1; }
echo "size: install image $(mb "$out") MB, the finished system $(mb "$root/filesystem.squashfs") MB, offline folder $(mb "$offline") MB"
echo "built $out: Debian as of $(built SNAPSHOT)"
if [ "$release" = own ]; then echo "an image of your own: its installer says that Kiboto did not make it, and asks"
else echo "for $release: it installs nowhere until kiboto/stick.sums on it is signed"; fi
