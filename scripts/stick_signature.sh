#!/bin/sh
# The signature on the list of the stick's files (kiboto/stick.sums on the image-based install image, ADR
# 0027), for the release that makes it. This script signs nothing:
#
#   sh scripts/stick_signature.sh list <install image> <the list>                  what is to be signed
#   sh scripts/stick_signature.sh add <install image> <signature> <new image>      the image with it
#   sh scripts/stick_signature.sh check <install image> <v2.1.7>                   what a machine will find
#
# The new image is the old one and one file more, kiboto/stick.sums.sigstore.json, and starts as before.
# "check" ends with 0 when Kiboto's build service signed the list for that very version, every file on the
# image is as the list says and none was added to the folders the machine looks at, and the installer on it
# is that version's, for that system. The job that calls it can sign and publish, so it runs nothing that
# is on the image and needs no root: files are only read, by cosign, sha256sum and cpio. The machine's own
# check (packaging/image/os-image/stick.py) runs where nothing can be written, in promote.yml.
# Needs xorriso; "check" also cosign, cpio and gzip.
set -eu
usage() { echo "usage: stick_signature.sh list <install image> <file> | add <install image> <signature> <new image> | check <install image> <version>" >&2; exit 2; }
die() { printf 'stick_signature.sh: %s\n' "$*" >&2; exit 1; }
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
  check)
    tag=${3:-}
    printf '%s' "$tag" | tr '\n' ' ' | grep -Eqx 'v[0-9]+\.[0-9]+\.[0-9]+' || usage
    work=$(mktemp -d)
    trap 'chmod -R u+rwX "$work" 2>/dev/null; rm -rf "${work:?}"' EXIT
    xorriso -osirrox on -indev "$iso" -extract / "$work/stick" >/dev/null 2>&1 || die "$iso could not be read"
    for folder in kiboto live; do
      if [ -L "$work/stick/$folder" ] || [ ! -d "$work/stick/$folder" ]; then die "the install image has no folder $folder"; fi
    done
    cd "$work/stick"
    [ -f kiboto/stick.sums ] && [ -f kiboto/stick.sums.sigstore.json ] || die "the install image has no signed list of its files"
    cosign verify-blob kiboto/stick.sums --bundle kiboto/stick.sums.sigstore.json \
      --certificate-identity "https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/$tag" \
      --certificate-oidc-issuer https://token.actions.githubusercontent.com >&2 \
      || die "the list of its files is not signed by Kiboto's build service for $tag"
    sha256sum -c --strict --quiet kiboto/stick.sums >&2 || die "a file is not as the signed list says"
    sed 's/^[0-9a-f]\{64\}  //' kiboto/stick.sums | grep -E '^(kiboto|live)/' | LC_ALL=C sort > "$work/listed"
    find kiboto live ! -type d ! -path kiboto/stick.sums ! -path kiboto/stick.sums.sigstore.json | LC_ALL=C sort > "$work/there"
    cmp -s "$work/listed" "$work/there" || die "the image's files and the signed list are not the same ones"

    # what the installer on it will ask for. It is several cpio archives one after the other, as the kernel
    # takes them; a file in a later one is the one that counts
    mkdir "$work/installer"
    gzip -dc kiboto/brand.cpio.gz > "$work/parts" || die "the installer's part cannot be unpacked"
    (cd "$work/installer" && while cpio -idmu --quiet --no-absolute-filenames 'usr/lib/kiboto/*' 2>/dev/null; do :; done) < "$work/parts"
    kb=$work/installer/usr/lib/kiboto
    says=$(cat "$kb/release" 2>/dev/null) || says=nothing
    [ "$says" = "$tag" ] || die "its installer is for $says, not for $tag"
    for f in filesystem.squashfs:filesystem.sha256 filesystem.sums:filesystem.sums.sha256; do
      printf '%s  live/%s\n' "$(cat "$kb/${f#*:}" 2>/dev/null)" "${f%%:*}" > "$work/line"
      grep -qxF -f "$work/line" kiboto/stick.sums || die "its installer is not for the system on it (${f%%:*})"
    done
    echo "the image-based install image is signed for $tag, and its $(wc -l < kiboto/stick.sums | tr -d ' ') listed files are as listed" ;;
  *) usage ;;
esac
