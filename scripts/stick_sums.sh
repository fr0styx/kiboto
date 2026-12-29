#!/bin/sh
# Lists the files of the image-based install image with their checksums (kiboto/stick.sums on it, ADR
# 0027), as sha256sum writes them:
#
#   sh scripts/stick_sums.sh <folder with the image's files> <the system's sha256> <its list's sha256>
#
# Every file of the kiboto folder and the two of the live folder: the installing machine checks these, and
# refuses a file that is not listed (packaging/image/os-image/stick.py). Then what the stick starts from
# (its start menus, Debian's kernel and installer) and Debian's own packages, lists and description of the
# medium (pool, dists, .disk): these are for a check from another computer, with "sha256sum -c
# kiboto/stick.sums" on the stick, and do not stop an install, since some programs that write sticks change
# them. Left out are the two files that xorriso itself writes anew for each image (isolinux.bin with its
# place on the medium, and boot.cat), and the links among Debian's own files (dists/stable): what they lead
# to is listed.
# The live folder's files are not in the folder: they are large, and their checksums are known.
set -eu
folder=${1:-} system=${2:-} list=${3:-}
[ -d "$folder/kiboto" ] && [ "${#system}" = 64 ] && [ "${#list}" = 64 ] \
  || { echo "usage: stick_sums.sh <folder> <the system's sha256> <its list's sha256>" >&2; exit 2; }
cd "$folder"
work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT
found=""
for part in kiboto boot EFI isolinux install.amd pool dists .disk; do
  if [ -d "$part" ]; then found="$found $part"; fi
done
# shellcheck disable=SC2086
find $found ! -type d ! \( -type l \( -path 'pool/*' -o -path 'dists/*' -o -path '.disk/*' \) \) ! -path isolinux/isolinux.bin ! -path isolinux/boot.cat \
  ! -path kiboto/stick.sums ! -path kiboto/stick.sums.sigstore.json | LC_ALL=C sort > "$work/files"
# a link, or a name the list cannot hold on one line, would be refused by every machine
while IFS= read -r f; do
  if [ -L "$f" ] || [ ! -f "$f" ]; then echo "stick_sums.sh: not a plain file: $f" >&2; exit 1; fi
  case $f in *\\*) echo "stick_sums.sh: a name with a backslash: $f" >&2; exit 1 ;; esac
done < "$work/files"
{
  tr '\n' '\0' < "$work/files" | xargs -0 sha256sum
  printf '%s  live/filesystem.squashfs\n%s  live/filesystem.sums\n' "$system" "$list"
} > "$work/sums"
[ "$(wc -l < "$work/sums")" -eq "$(($(wc -l < "$work/files") + 2))" ] || { echo "stick_sums.sh: not every file has its checksum" >&2; exit 1; }
cat "$work/sums"
