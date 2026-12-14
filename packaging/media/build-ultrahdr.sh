#!/bin/sh
# Builds Google's libultrahdr, the release pinned in pin.env, into one program, ultrahdr_app, and
# keeps it only when the source archive's SHA-256 is the pinned one and the program says it is that
# version.
#
#   sh build-ultrahdr.sh <folder>    puts the program at <folder>/ultrahdr_app and the licences of
#                                    what is in it in <folder>/licences/libultrahdr
#
# The library and Debian's libjpeg-turbo are linked into the program (libultrahdr's own static build),
# so it needs nothing else to run, in the image or on a machine of its own. HEIF and AVIF are left
# out (they would bring libheif); with UHDR_BUILD_DEPS off the build downloads nothing more.
# Needs curl, tar, sha256sum, cmake, make, a C++17 compiler and libjpeg62-turbo-dev.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/pin.env"

out=${1:?the folder to put ultrahdr_app in}
version=${ULTRAHDR_VERSION#v}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --retry 3 -o "$work/source.tar.gz" \
  "https://github.com/google/libultrahdr/archive/refs/tags/$ULTRAHDR_VERSION.tar.gz"
printf '%s  %s\n' "$ULTRAHDR_SHA256" "$work/source.tar.gz" | sha256sum -c - >/dev/null 2>&1 \
  || { echo "libultrahdr $ULTRAHDR_VERSION's source does not match its pinned checksum" >&2; exit 1; }

tar -xzf "$work/source.tar.gz" -C "$work"
src="$work/libultrahdr-$version"
cmake -S "$src" -B "$work/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
  -DUHDR_BUILD_EXAMPLES=ON -DUHDR_BUILD_DEPS=OFF -DUHDR_BUILD_TESTS=OFF -DUHDR_BUILD_BENCHMARK=OFF \
  -DUHDR_BUILD_FUZZERS=OFF -DUHDR_BUILD_JAVA=OFF -DUHDR_ENABLE_HEIF=OFF -DUHDR_ENABLE_GLES=OFF \
  -DUHDR_ENABLE_INSTALL=OFF -DFETCHCONTENT_FULLY_DISCONNECTED=ON
cmake --build "$work/build" --target ultrahdr_app --parallel "$(nproc)"
strip "$work/build/ultrahdr_app"

# with no arguments it prints its usage, which names the library's version, and ends non-zero
said=$("$work/build/ultrahdr_app" 2>&1 | sed -n 's/.*lib version: v\([0-9.]*\).*/\1/p' | head -1)
if [ "$said" != "$version" ]; then
  echo "the program says '$said', not libultrahdr $version" >&2
  exit 1
fi
mkdir -p "$out/licences/libultrahdr"
install -m 755 "$work/build/ultrahdr_app" "$out/ultrahdr_app"
cp "$src/LICENSE" "$out/licences/libultrahdr/LICENSE"
cp "$src/adobe-hdr-gain-map-license/NOTICE" "$out/licences/libultrahdr/NOTICE"
cp "$src/third_party/image_io/LICENSE" "$out/licences/libultrahdr/image_io-LICENSE"
cp "$src/third_party/image_io/src/modp_b64/LICENSE" "$out/licences/libultrahdr/modp_b64-LICENSE"
cp /usr/share/doc/libjpeg62-turbo/copyright "$out/licences/libultrahdr/libjpeg-turbo-copyright"
echo "libultrahdr $ULTRAHDR_VERSION built: source sha256 $ULTRAHDR_SHA256"
