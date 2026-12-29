#!/bin/sh
# Writes the install script of the image-based install image (prototype, ADR 0027 option 7) to
# standard output: the release's own (scripts/stamp_installer.sh), with two things added. The image's
# system already holds the release's native bundle, unpacked when it was built after its checksum was
# checked (scripts/os_image_root.sh); the script takes Kiboto's files from there when they are of the
# very bundle and image it names, and each is as it was then. Otherwise it goes on as the release's
# does. It works on a copy, and the bundle goes last, once Kiboto runs: a first start that stopped
# finds it again at the next, without the network too.
#   sh scripts/os_image_installer.sh <stamped install.sh> <sha256 of the bundle's list of files>  > install.sh
# Kept apart while the image is a prototype, so that the release's install script stays as it is.
set -eu
src=${1:-} list=${2:-}
# (it is written into a script that runs as root on every machine; tr: a second line in it makes it none)
[ -f "$src" ] && printf '%s' "$list" | tr '\n' ' ' | grep -Eqx '[0-9a-f]{64}' || { echo "usage: os_image_installer.sh <stamped install.sh> <sha256 of the list>" >&2; exit 2; }
after='  name=${KIBOTO_BUNDLE##*/}'
[ "$(grep -cxF "$after" "$src")" = 1 ] || { echo "install.sh changed: bundle_unpacked no longer has the line this goes after" >&2; exit 1; }
[ "$(tail -n 1 "$src")" = esac ] || { echo "install.sh changed: it no longer ends with its steps" >&2; exit 1; }
grep -qE '^KIBOTO_BUNDLE_SHA256="[0-9a-f]{64}"$' "$src" || { echo "that install script names no native bundle" >&2; exit 1; }
at=$(grep -nxF "$after" "$src" | cut -d: -f1)
head -n "$at" "$src"
cat <<MORE
  # the image-based install image: the bundle is in the system already, unpacked when the image was
  # built, with a list of its files; the list's checksum came with this script
  ready_list=$list
MORE
cat <<'MORE'
  ready=${KIBOTO_IMAGE_BUNDLE:-/var/cache/kiboto/image-bundle}
  rm -rf "$ready.copy"
  if [ "$(cat "$ready/image-bundle.from" 2>/dev/null)" = "$KIBOTO_BUNDLE_SHA256 $1" ]; then
    # (a copy on the same btrfs disk takes no room of its own)
    if cp -a "$ready" "$ready.copy" && [ "$(sha256sum < "$ready.copy/image-bundle.sums")" = "$ready_list  -" ] \
      && (cd "$ready.copy" && sha256sum -c --quiet --strict image-bundle.sums >/dev/null 2>&1); then
      BUNDLE_DIR=$ready.copy
      say "Kiboto's files: from the native bundle $name, unpacked when the install image was built (its checksum was checked then, and each file again now)."
      return 0
    fi
    rm -rf "$ready.copy"
    say "Kiboto's files in the installed system are not whole: they are not used."
  fi
MORE
tail -n +"$((at + 1))" "$src"
cat <<'MORE'
# Kiboto runs (a step that fails ends this script before here): the image's bundle is not needed again
case "${1:-}" in "" | --image) rm -rf "${KIBOTO_IMAGE_BUNDLE:-/var/cache/kiboto/image-bundle}" ;; esac
MORE
