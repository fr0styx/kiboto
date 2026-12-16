#!/bin/sh
# Builds Kiboto's install image for a release, from Debian's current official netinst image:
#
#   sh scripts/build_release_image.sh <kiboto image>@sha256:<digest> <out.iso>
#
# Debian's checksum file is checked against Debian's CD signing key (its fingerprint is pinned here,
# from https://www.debian.org/CD/verify), and the netinst image against that checksum file, before
# anything is built from it. The image carries, in its offline folder, Debian's own packages for the
# install with Debian's signed lists of the same moment (scripts/offline_pool.sh), beside what
# KIBOTO_OFFLINE_DIR already holds (the native bundle and the image's signature);
# KIBOTO_OFFLINE_POOL=0 leaves them out (an image that needs the network, as before).
# Needs curl, gpg and xorriso, and Docker unless this is Debian 13 run as root.
set -eu
image=$1 out=$2
case $out in /*) ;; *) out=$PWD/$out ;; esac  # written here, not in the work folder deleted at the end
case ${KIBOTO_OFFLINE_DIR:-} in "" | /*) ;; *) KIBOTO_OFFLINE_DIR=$PWD/$KIBOTO_OFFLINE_DIR ;; esac
BASE=https://cdimage.debian.org/debian-cd/current/amd64/iso-cd
DEBIAN_CD_KEY=DF9B9C49EAA9298432589D76DA87E80D6294BE9B  # Debian CD signing key, a public fingerprint gitleaks:allow
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fsSL -o SHA256SUMS "$BASE/SHA256SUMS"
curl -fsSL -o SHA256SUMS.sign "$BASE/SHA256SUMS.sign"
export GNUPGHOME="$work/gnupg"
mkdir -m 700 "$GNUPGHOME"
gpg -q --keyserver hkps://keyring.debian.org --recv-keys "$DEBIAN_CD_KEY"
gpg -q --status-fd 1 --verify SHA256SUMS.sign SHA256SUMS 2>/dev/null | grep -q "VALIDSIG $DEBIAN_CD_KEY" \
  || { echo "Debian's checksum file is not signed by the Debian CD key" >&2; exit 1; }
name=$(grep -oE 'debian-13\.[0-9]+\.[0-9]+-amd64-netinst\.iso' SHA256SUMS | head -1)
[ -n "$name" ] || { echo "no Debian 13 netinst image is listed" >&2; exit 1; }
curl -fsSL -o "$name" "$BASE/$name"
grep " $name\$" SHA256SUMS | sha256sum -c --quiet
if [ "${KIBOTO_OFFLINE_POOL:-1}" != 0 ]; then
  offline=${KIBOTO_OFFLINE_DIR:-$work/offline}
  mkdir -p "$offline"
  # the packages Debian's image carries itself: those its installer always installs from there are
  # not put on it twice
  xorriso -indev "$work/$name" -find /pool -type f -name '*.deb' 2>/dev/null | sed "s/^'//; s/'\$//; s#.*/##" > "$work/netinst-debs"
  sh "$here/scripts/offline_pool.sh" "$offline" "$work/netinst-debs"
  KIBOTO_OFFLINE_DIR=$offline
  export KIBOTO_OFFLINE_DIR
fi
# KIBOTO_EXTRA_PRESEED: answers added for a test (scripts/iso_install_check.sh); never for a release
sh "$here/packaging/image/build-image.sh" "$work/$name" "$image" "$out" "${KIBOTO_EXTRA_PRESEED:-}"
mb() { du -sm "$1" | cut -f1; }
if [ -n "${KIBOTO_OFFLINE_DIR:-}" ] && [ -d "${KIBOTO_OFFLINE_DIR:-}" ]; then
  echo "size: install image $(mb "$out") MB, Debian's netinst image $(mb "$work/$name") MB, offline folder $(mb "$KIBOTO_OFFLINE_DIR") MB"
fi
echo "built $out from $name"
