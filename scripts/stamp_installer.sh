#!/bin/sh
# Writes the install script of a release to standard output: packaging/install.sh with the
# release's image written in by its digest, so that the script installs exactly that version.
#   sh scripts/stamp_installer.sh ghcr.io/fr0styx/kiboto@sha256:<digest>  > install.sh
# With the release's native bundle (ADR 0027) too: where it is (its address on the release, or only
# its name when it travels in the install medium's folder) and its checksum, which install.sh
# checks before anything of it is unpacked.
#   sh scripts/stamp_installer.sh <image>@sha256:<digest> <bundle address or name> <sha256>  > install.sh
set -eu
image=${1:-}
bundle=${2:-}
sum=${3:-}
case "$image" in
  *@sha256:????????????????????????????????????????????????????????????????) ;;
  *) echo "give the image by its digest: name@sha256:<64 characters>" >&2; exit 2 ;;
esac
case "$image" in *[!A-Za-z0-9@:./_-]*) echo "that is not an image name" >&2; exit 2 ;; esac
if [ -n "$bundle" ] || [ -n "$sum" ]; then
  case "$bundle" in
    "" | *[!A-Za-z0-9:./_-]* | *..*) echo "that is not a bundle's address or name" >&2; exit 2 ;;
  esac
  case "$bundle" in */*) case "$bundle" in https://*) ;; *) echo "a bundle's address starts with https://" >&2; exit 2 ;; esac ;; esac
  case "$sum" in
    *[!0-9a-f]* | "") echo "give the bundle's checksum: 64 characters 0-9a-f" >&2; exit 2 ;;
  esac
  [ "${#sum}" = 64 ] || { echo "give the bundle's checksum: 64 characters 0-9a-f" >&2; exit 2; }
fi
here=$(dirname "$0")
src="$here/../packaging/install.sh"
[ "$(grep -c '^KIBOTO_IMAGE=""$' "$src")" = 1 ] || { echo "install.sh has no empty KIBOTO_IMAGE line" >&2; exit 1; }
if [ -n "$bundle" ]; then
  [ "$(grep -c '^KIBOTO_BUNDLE=""$' "$src")" = 1 ] && [ "$(grep -c '^KIBOTO_BUNDLE_SHA256=""$' "$src")" = 1 ] \
    || { echo "install.sh has no empty KIBOTO_BUNDLE lines: it takes no native bundle" >&2; exit 1; }
fi
sed -e "s|^KIBOTO_IMAGE=\"\"\$|KIBOTO_IMAGE=\"$image\"|" \
  -e "s|^KIBOTO_BUNDLE=\"\"\$|KIBOTO_BUNDLE=\"$bundle\"|" \
  -e "s|^KIBOTO_BUNDLE_SHA256=\"\"\$|KIBOTO_BUNDLE_SHA256=\"$sum\"|" "$src"
