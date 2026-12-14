#!/bin/sh
# Fetches Chromaprint's fpcalc, the version pinned in pin.env, from its makers' release and keeps it
# only when the archive's SHA-256 is the pinned one and the program says it is that version.
#
#   sh fetch-fpcalc.sh <folder> [amd64|arm64]   puts the checked program at <folder>/fpcalc and its
#                                               licence in <folder>/licences/chromaprint
#
# Runs on the processor the image is for (the Dockerfile's media-tools stage is not cross-built), so
# the version check always runs the program. Needs curl, tar and sha256sum; exits non-zero on any
# mismatch, and nothing is kept then.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/pin.env"

out=${1:?the folder to put fpcalc in}
arch=${2:-$(dpkg --print-architecture)}
case "$arch" in
  amd64) name=x86_64 want=$FPCALC_SHA256_AMD64 ;;
  arm64) name=arm64 want=$FPCALC_SHA256_ARM64 ;;
  *) echo "no pinned fpcalc for $arch" >&2; exit 2 ;;
esac
version=${FPCALC_VERSION#v}
dir="chromaprint-fpcalc-$version-linux-$name"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --retry 3 -o "$work/$dir.tar.gz" \
  "https://github.com/acoustid/chromaprint/releases/download/$FPCALC_VERSION/$dir.tar.gz"
printf '%s  %s\n' "$want" "$work/$dir.tar.gz" | sha256sum -c - >/dev/null 2>&1 \
  || { echo "$dir.tar.gz does not match its pinned checksum" >&2; exit 1; }

tar -xzf "$work/$dir.tar.gz" -C "$work"
said=$("$work/$dir/fpcalc" -version 2>/dev/null | head -1 || true)
case "$said" in
  "fpcalc version $version" | "fpcalc version $version "*) ;;
  *) echo "the program says '$said', not fpcalc $version" >&2; exit 1 ;;
esac
mkdir -p "$out/licences/chromaprint"
install -m 755 "$work/$dir/fpcalc" "$out/fpcalc"
cp "$here/licences/chromaprint-LICENSE.md" "$out/licences/chromaprint/LICENSE.md"
echo "fpcalc $FPCALC_VERSION ($arch) checked: sha256 $want"
