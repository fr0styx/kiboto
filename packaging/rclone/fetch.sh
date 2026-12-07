#!/bin/sh
# Fetches Kiboto's own rclone, the version pinned in pin.env, and checks it before anything of it
# is used: the release's checksums file must be signed by rclone's release key (the fingerprint in
# pin.env, checked with gpgv against signing-key.asc), the zip's SHA-256 must be the one that signed
# file lists AND the one pinned here, and the program must say it is that version.
#
#   sh fetch.sh <amd64|arm64> <folder>     puts the checked program at <folder>/rclone
#
# Needs curl, gpgv, unzip and sha256sum. Exits non-zero on any mismatch; nothing is kept then.
#
# rclone's release key is an old DSA key and signs the checksums with SHA-1. Debian 13's gpgv takes
# both (it refuses only MD5 for signed data); the Debian 13 CI job runs that gpgv on the kept copy of
# the pinned release's SHA256SUMS (tests/fixtures/rclone) and fails if it stops naming the key. If a
# later gpgv refuses them, this script stops the build: the check is never skipped. The pinned zip
# hashes in pin.env fix the exact bytes either way, so the fallback is to keep them as the check and
# verify the signature with a tool that still takes the key.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/pin.env"
base="https://github.com/rclone/rclone/releases/download/$RCLONE_VERSION"

arch=${1:?amd64 or arm64}
out=${2:?the folder to put rclone in}
case "$arch" in
  amd64) want=$RCLONE_SHA256_AMD64 ;;
  arm64) want=$RCLONE_SHA256_ARM64 ;;
  *) echo "no pinned rclone for $arch" >&2; exit 2 ;;
esac
zip="rclone-$RCLONE_VERSION-linux-$arch.zip"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL --retry 3 -o "$work/$zip" "$base/$zip"
curl -fsSL --retry 3 -o "$work/SHA256SUMS" "$base/SHA256SUMS"

# 1. the checksums file is signed by rclone's release key: gpgv knows only that key, and the
# signature's primary key fingerprint (the last field of VALIDSIG) must be the pinned one
gpg_home="$work/gnupg"
mkdir -m 700 "$gpg_home"
# gpgv reads a binary keyring: the armour taken off (headers, the checksum line and the markers out)
awk '/^-----BEGIN/{inb=1; body=0; next} /^-----END/{inb=0; next} inb && !body {if ($0 == "") body=1; next} inb && !/^=/' \
  "$here/signing-key.asc" | base64 -d > "$work/signing-key.gpg"
gpgv --homedir "$gpg_home" --keyring "$work/signing-key.gpg" --status-fd 3 "$work/SHA256SUMS" \
  3>"$work/status" 2>"$work/gpgv.txt" || { cat "$work/gpgv.txt" >&2; echo "rclone's checksums are not signed by its release key" >&2; exit 1; }
signer=$(sed -n 's/^\[GNUPG:\] VALIDSIG .* \([0-9A-F]\{40\}\)$/\1/p' "$work/status" | head -1)
if [ "$signer" != "$RCLONE_SIGNER" ]; then
  echo "rclone's checksums are signed by $signer, not by $RCLONE_SIGNER" >&2
  exit 1
fi

# 2. the signed file lists the pinned hash for this zip (read between the clearsign markers only)
signed=$(sed -n '/^-----BEGIN PGP SIGNED MESSAGE-----$/,/^-----BEGIN PGP SIGNATURE-----$/p' "$work/SHA256SUMS" \
  | sed -n "s/^\([0-9a-f]\{64\}\)  $zip\$/\1/p")
if [ "$signed" != "$want" ]; then
  echo "the signed checksums give '$signed' for $zip, the pin says $want" >&2
  exit 1
fi

# 3. what arrived is that zip
printf '%s  %s\n' "$want" "$work/$zip" | sha256sum -c - >/dev/null || { echo "$zip does not match its checksum" >&2; exit 1; }

unzip -q "$work/$zip" -d "$work/x"
said=$("$work/x/rclone-$RCLONE_VERSION-linux-$arch/rclone" version 2>/dev/null | head -1 || true)
if [ "$said" != "rclone $RCLONE_VERSION" ]; then
  # an arm64 program on an amd64 build machine can't run: the hashes above are what counts then
  [ "$(uname -m)" = x86_64 ] && [ "$arch" = arm64 ] || { echo "the program says '$said', not rclone $RCLONE_VERSION" >&2; exit 1; }
fi
mkdir -p "$out"
install -m 755 "$work/x/rclone-$RCLONE_VERSION-linux-$arch/rclone" "$out/rclone"
echo "rclone $RCLONE_VERSION ($arch) checked: signed by $RCLONE_SIGNER, sha256 $want"
